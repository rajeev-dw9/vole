# Vole GUI - Startup: what starts when you log in.
#
# Login apps are XDG autostart entries: .desktop files in ~/.config/autostart
# and /etc/xdg/autostart, where a file in the home folder overrides the system
# one of the same name. Switching one off never deletes anything of yours: it
# sets Hidden=true in your own file, or writes a small override in
# ~/.config/autostart for a system entry. That one is marked with what was
# copied, and removed again when you switch the entry back on, unless you
# changed it meanwhile; the system's file applies then, also when an update
# has changed it. Entries that are
# links are listed but not changed. Background services (systemd user units)
# are listed for information only.

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
import tempfile

from gi.repository import GLib, Gtk

from .util import confirm, display_path, plural, toast
from .widgets import Column, LineIcon, Table, detail, set_class, text

GROUP = "Desktop Entry"
MARK = "X-Vole-Override"
COPIED = "X-Vole-Override-Of"  # _fingerprint() of the system's file it was made from
SWITCH_KEYS = (MARK, COPIED, "Hidden", "X-GNOME-Autostart-enabled")


def user_autostart_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME", "")
    if not base.startswith("/"):
        base = os.path.expanduser("~/.config")
    return os.path.join(base.rstrip("/"), "autostart")


def system_autostart_dirs() -> list[str]:
    dirs = [d for d in os.environ.get("XDG_CONFIG_DIRS", "/etc/xdg").split(":") if d.startswith("/")]
    return [os.path.join(d.rstrip("/"), "autostart") for d in (dirs or ["/etc/xdg"])]


# ---- one file ----------------------------------------------------------------
def _load(path: str) -> GLib.KeyFile | None:
    kf = GLib.KeyFile()
    try:
        # Read here and not by GLib: a file name may not be UTF-8.
        with open(path, "rb") as f:
            data = f.read()
        data.decode()  # GLib would only stumble over it later
        kf.load_from_bytes(GLib.Bytes.new(data), GLib.KeyFileFlags.KEEP_COMMENTS | GLib.KeyFileFlags.KEEP_TRANSLATIONS)
    except (OSError, ValueError, GLib.Error):
        return None
    return kf if kf.has_group(GROUP) else None


def _get(kf: GLib.KeyFile, key: str, default: str = "") -> str:
    try:
        return kf.get_locale_string(GROUP, key, None) if key in ("Name", "Comment") else kf.get_string(GROUP, key)
    except GLib.Error:
        return default


def _flag(kf: GLib.KeyFile, key: str, default: bool) -> bool:
    try:
        return kf.get_boolean(GROUP, key)
    except GLib.Error:
        return default


def _desktops(kf: GLib.KeyFile, key: str) -> list[str]:
    return [d for d in _get(kf, key).split(";") if d]


def _is_on(kf: GLib.KeyFile) -> bool:
    return not _flag(kf, "Hidden", False) and _flag(kf, "X-GNOME-Autostart-enabled", True)


def _applies(kf: GLib.KeyFile) -> bool:
    """Whether this desktop starts the entry at all."""
    here = [d for d in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":") if d]
    only, never = _desktops(kf, "OnlyShowIn"), _desktops(kf, "NotShowIn")
    return (not only or any(d in here for d in only)) and not any(d in here for d in never)


def _program_of(exec_line: str) -> str:
    """The program a command runs, without `env`, its options and variables in
    front of it; "" when that cannot be told. The engine reads it the same way
    (mole_desktop_exec_path in lib/uninstall/inventory.sh)."""
    try:
        parts = iter(shlex.split(exec_line))
    except ValueError:
        return ""
    in_env = options = False
    for part in parts:
        if part in ("env", "/usr/bin/env", "/bin/env") and not in_env:
            in_env = options = True
        elif options and part.startswith("-"):
            if part == "--":
                options = False
            elif part in ("-u", "--unset", "-C", "--chdir", "-a", "--argv0"):
                next(parts, None)  # its value
            elif part not in ("-i", "--ignore-environment", "-v", "--debug") and not part.startswith(
                    ("--unset=", "--chdir=", "--argv0=")):
                return ""
        elif not re.match(r"[A-Za-z_][A-Za-z0-9_]*=", part):
            return part
    return ""


def _program_exists(exec_line: str) -> bool:
    prog = _program_of(exec_line)
    if not prog:
        return True
    return os.access(prog, os.X_OK) if prog.startswith("/") else shutil.which(prog) is not None


def _fingerprint(kf: GLib.KeyFile) -> str:
    """The same for two files that differ in nothing but being switched on or
    off."""
    lines = [line for line in kf.to_data()[0].splitlines()
             if line.strip() and line.split("=")[0].strip() not in SWITCH_KEYS]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


# ---- all of them ---------------------------------------------------------------
def list_entries() -> list[dict]:
    """Every autostart entry once, the user's file winning over the system's.

    enabled    what its files say (the switch)
    starts     whether it really starts here: on, for this desktop, program there
    blocked    why Vole cannot switch it, or ""
    component  a part of the desktop, not an app a person would know
    """
    entries: dict[str, dict] = {}
    for folder in reversed(system_autostart_dirs()):
        _scan(folder, entries, user=False)
    _scan(user_autostart_dir(), entries, user=True)
    out = []
    for name, e in entries.items():
        kf = _load(e["path"]) if e["blocked"] != MASKED else None
        if kf is None:
            if not e["user"]:
                continue
            e["blocked"] = e["blocked"] or "Its file cannot be read"
        # A masked or broken entry is still known by what it hides.
        about = kf or (_load(e["system_path"]) if e["system_path"] else None) or GLib.KeyFile()
        program = _get(about, "TryExec")
        e["name"] = _get(about, "Name") or name[: -len(".desktop")]
        e["comment"] = _get(about, "Comment")
        e["exec"] = _get(about, "Exec")
        e["icon"] = _get(about, "Icon")
        e["enabled"] = kf is not None and _is_on(kf)
        e["override"] = kf is not None and e["user"] and _flag(kf, MARK, False)
        e["missing"] = not (_program_exists(e["exec"]) and (not program or _program_exists(shlex.quote(program))))
        e["applies"] = _applies(about)
        e["starts"] = e["enabled"] and e["applies"] and not e["missing"]
        e["component"] = bool(e["system_path"]) and (
            _flag(about, "NoDisplay", False) or bool(_get(about, "X-GNOME-Autostart-Phase")))
        e["find"] = f"{e['name']} {e['comment']} {e['exec']} {display_path(name)}".casefold()
        # What a package brings for another desktop, or for a program that is
        # not installed, never runs. Files of the user are always shown.
        if not e["user"] and (not e["applies"] or (program and e["missing"])):
            continue
        out.append(e)
    return sorted(out, key=lambda e: e["name"].casefold())


MASKED = "Switched off by a link to /dev/null"


def _scan(folder: str, entries: dict, user: bool):
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        if not name.endswith(".desktop"):
            continue
        blocked = ""
        if not os.path.isfile(path):
            # A link of the user's own to nothing still hides the system's entry.
            if not user or not os.path.islink(path):
                continue
            blocked = MASKED if os.path.realpath(path) == os.devnull else "Its file is a link to nothing"
        elif user and os.path.islink(path):
            blocked = "Its file is a link. Change the file it leads to."
        prev = entries.get(name)
        system_path = (prev["system_path"] if prev else None) if user else path
        entries[name] = {"file": name, "path": path, "user": user, "system_path": system_path, "blocked": blocked}


def _mark(kf: GLib.KeyFile):
    """This copy of a system entry is Vole's own."""
    copied = _fingerprint(kf)
    kf.set_boolean(GROUP, MARK, True)
    kf.set_string(GROUP, COPIED, copied)


def set_enabled(entry: dict, enabled: bool):
    """Switch one entry on or off. Only files in ~/.config/autostart change."""
    if entry["enabled"] == enabled:
        return
    folder = user_autostart_dir()
    target = os.path.join(folder, entry["file"])
    if entry["user"]:
        if os.path.islink(target):
            raise OSError(f"{display_path(target)} is a link. Change the file it leads to.")
        kf = _load(target)
        if kf is None:
            raise OSError(f"{display_path(target)} could not be read")
        # Our own override of a system entry: switching it back on removes it,
        # and the system entry applies again unchanged. Not when someone has
        # edited the file since: then it is theirs and stays.
        if enabled and _flag(kf, MARK, False):
            system = _load(entry["system_path"]) if entry.get("system_path") else None
            # Compared with what was copied: an update may have changed the
            # system's file since. Vole 1 did not write down what it copied.
            ours = system is not None and _fingerprint(kf) == (_get(kf, COPIED) or _fingerprint(system))
            if not ours:
                for key in (MARK, COPIED):
                    if _get(kf, key):
                        kf.remove_key(GROUP, key)
            elif _is_on(system):
                os.unlink(target)
                return
            else:  # shipped switched off: today's file, switched on
                kf = system
                _mark(kf)
    else:
        # The list on screen may be older than a file the user has made since.
        if os.path.lexists(target):
            raise OSError(f"{display_path(target)} is there now. Look at the list again.")
        kf = _load(entry["path"])
        if kf is None:
            raise OSError(f"{display_path(entry['path'])} could not be read")
        _mark(kf)
        os.makedirs(folder, exist_ok=True)
    kf.set_boolean(GROUP, "Hidden", not enabled)
    kf.set_boolean(GROUP, "X-GNOME-Autostart-enabled", enabled)
    # A new file of our own, never one that already stands there, and not read
    # as an entry meanwhile. An Exec line may hold a secret: the mode stays.
    fd, tmp = tempfile.mkstemp(prefix=".vole-", dir=folder)
    try:
        with open(fd, "w", encoding="utf-8") as f:
            f.write(kf.to_data()[0])
        if entry["user"]:
            shutil.copymode(target, tmp)
        else:
            os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except OSError:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def _systemctl(*args: str) -> str:
    """What `systemctl --user` prints, or nothing when it does not answer."""
    try:
        p = subprocess.run(["systemctl", "--user", *args], capture_output=True, timeout=8,
                           env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else ""


def list_user_services() -> list[tuple[str, str]]:
    """Enabled systemd user services, as (unit, description). Read only, and
    slow when the user manager hangs: never call it on the main loop."""
    listed = _systemctl("list-unit-files", "--type=service", "--state=enabled", "--no-legend", "--no-pager")
    units = [line.split()[0] for line in listed.splitlines() if line.strip()]
    units = sorted(u for u in units if u.endswith(".service"))
    # A template (name@.service) is not a unit that can be asked about.
    whole = [u for u in units if "@." not in u]
    about: dict[str, str] = {}
    if whole:
        for block in _systemctl("show", "--property=Id,Description", "--", *whole).split("\n\n"):
            keys = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            about[keys.get("Id", "")] = keys.get("Description", "")
    return [(u, about.get(u, "") if about.get(u) != u else "") for u in units]


# ---- the view --------------------------------------------------------------------
class StartupView:
    """A plain object with a table; the page shows it (see apps.AppsPage)."""

    def __init__(self, app, page):
        self.app, self.page = app, page
        self.needle = ""
        self.entries: list[dict] = []
        self.services: list[tuple[str, str]] = []
        self.loaded = False
        self.asked = 0               # number of the newest question to systemd
        self.groups: dict = {}
        self.table = Table([Column("name", "Name", 270), Column("text", "What it does", under=True),
                            Column("state", "At login", 92, "end")], expand=True, lead=24, name="What starts at login")

    def on_shown(self):
        # Every time: the files belong to other programs too.
        self.reload()

    def reload(self):
        entries = list_entries()
        if not self.loaded or entries != self.entries:
            self.entries = entries
            self.page.keep_place(self, self._fill)
            self.loaded = True
        self.page.say()
        self.asked += 1
        self.app.engine.call_async(list_user_services,
                                   lambda found, _error, nth=self.asked: self._show_services(nth, found or []))

    def _show_services(self, nth: int, services: list):
        """An answer to an older question is dropped. The login apps stay as
        they are: someone may be reading or switching one."""
        if nth == self.asked and services != self.services:
            self.services = services
            self.page.keep_place(self, self._fill_services)

    def key(self, row):
        """What stays the same about a row when the list is made anew."""
        return next((k for k, g in self.groups.items() if g is row), None) or row.data.get("file") or row.data["find"]

    def _fill(self):
        """All rows anew, with the groups open that were open."""
        opened = {key: group.is_open for key, group in self.groups.items()}
        self.table.clear()
        self.groups = {}
        for key, component, name, words, icon, is_open in (
                ("apps", False, "Login apps", "Apps that open or keep running when you log in", "apps", True),
                ("desktop", True, "Part of your desktop",
                 "Sound, passwords or shortcuts may need these", "prefs", False)):
            entries = [e for e in self.entries if e["component"] == component]
            if entries:
                g = self._group(key, name, words, icon, opened.get(key, is_open))
                for e in entries:
                    self._add(g, e)
        self._fill_services(opened.get("services", False))
        self._count()

    def _group(self, key: str, name: str, words: str, icon: str, is_open: bool):
        self.groups[key] = self.table.add_group({"name": name, "text": words}, open=is_open,
                                                lead=LineIcon(icon, tone="t2"))
        return self.groups[key]

    def _fill_services(self, is_open: bool = False):
        """The last group, instead of the one there may be."""
        old = self.groups.pop("services", None)
        if old is not None:
            is_open = old.is_open
            self.table.remove_row(old)
        if self.services:
            g = self._group("services", "Background services",
                            "Listed for information. Vole does not change these.", "optimize", is_open)
            g.set(state=f"{len(self.services):,} on")
            for unit, about in self.services:
                name = unit.removesuffix(".service")
                row = g.add({"name": name, "text": about or "No description", "state": "On"},
                            data={"find": f"{unit} {about}".casefold()},
                            detail=lambda unit=unit: detail(paths=[(f"systemctl --user disable --now {unit}",
                                                                    "Switches it off")]))
                row.set_tone("state", "t2")
                if not about:
                    row.set_tone("text", "t3")

    def _add(self, group, e: dict):
        from .apps import app_icon

        switch = Gtk.Switch(can_target=False, focusable=False, valign=Gtk.Align.CENTER)
        word = text("", "vole-cap", "vole-t2")
        state = Gtk.Box(spacing=8)
        state.append(word)
        state.append(switch)
        # The whole row is the switch, for the mouse and the keyboard alike;
        # the switch itself only shows the state.
        row = group.add({"name": e["name"], "text": "", "state": state}, lead=app_icon(e["name"], e["icon"]), data=e,
                        on_activate=None if e["blocked"] else lambda: self._toggle(e),
                        detail=lambda: _about(e))
        row.switch, row.word = switch, word
        self._show(row)

    def _show(self, row):
        e = row.data
        words, tone = e["comment"] or _program(e["exec"]), "t2"
        if e["blocked"]:
            words = e["blocked"]
        elif e["missing"]:
            words, tone = "Its program is no longer installed", "warn"
        elif not e["applies"]:
            words = "Not used on this desktop"
        row.said = f"starts at login: {'on' if e['enabled'] else 'off'}"
        row.set(text=words)
        row.set_tone("text", tone)
        # The narrow layout shows the same words under the name.
        set_class(row.sub, "vole-warn", tone == "warn")
        set_class(row.sub, "vole-t2", tone != "warn")
        row.switch.set_active(e["enabled"])
        row.switch.set_sensitive(not e["blocked"])
        row.word.set_text("On" if e["enabled"] else "Off")

    def _count(self):
        for key, group in self.groups.items():
            if key != "services":
                on = sum(1 for row in group.items if row.data["enabled"])
                group.set(state=f"{on:,} of {len(group.items):,} on")

    # ---- what the page says ------------------------------------------------------
    def say(self):
        page = self.page
        if page.view() is not self:
            return
        page.set_buttons()
        page.search.set_property("placeholder-text", "Search login apps")
        page.search.set_sensitive(bool(self.entries))
        apps = [e for e in self.entries if not e["component"]]
        on = sum(1 for e in apps if e["starts"])
        idle = [e for e in apps if e["enabled"] and not e["starts"]]
        off = sum(1 for e in apps if not e["enabled"])
        but = f" {len(idle):,} are on but do not start here." if idle else ""
        if len(idle) == 1:
            but = f" {idle[0]['name']} is on, but " + ("its program is gone." if idle[0]["missing"] else
                                                       "not for this desktop.")
        page.set_headline(f"{plural(on, 'app')} {'starts' if on == 1 else 'start'} at login" if on
                          else "No apps start at login",
                          ("Switching one off keeps the app installed." if apps else
                           "Apps that ask to start with your session are listed here.")
                          + but
                          + (f" {off:,} {'is' if off == 1 else 'are'} switched off." if off else ""))
        page.set_status("Changes apply the next time you log in" if self.entries else "")

    # ---- switching ---------------------------------------------------------------
    def _toggle(self, e: dict):
        if e["enabled"] and e["component"]:
            confirm(self.page.get_root(), f"Switch off {e['name']}?",
                    "It is part of your desktop. Without it sound, passwords or shortcuts may stop working. "
                    "You can switch it on again here.", "Switch off", lambda: self._set(e, False), destructive=False)
        else:
            self._set(e, not e["enabled"])

    def _set(self, e: dict, on: bool):
        try:
            set_enabled(e, on)
        except (OSError, GLib.Error) as err:
            toast(self.page, f"Could not change {e['name']}: {err.strerror if getattr(err, 'strerror', None) else err}")
        # Show what is on disk now, in this row only: the list keeps its place
        # and the keyboard stays where it is.
        now = next((n for n in list_entries() if n["file"] == e["file"]), None)
        # The list may have been read again while the question was open.
        row = next((r for g in self.groups.values() for r in g.items if r.data.get("file") == e["file"]), None)
        if now is None or row is None:
            self.reload()
            return
        if now["enabled"] == on:
            toast(self.page, f"{e['name']} no longer starts at login" if not on else
                  f"{e['name']} starts at login" if now["starts"] else
                  f"{e['name']} is switched on, but it does not start here")
        e = row.data
        e.clear()
        e.update(now)
        row.set_detail(lambda: _about(e))
        if row.is_open:
            row.set_open(True)
        self._show(row)
        self._count()
        self.page.say()


def _program(command: str) -> str:
    first = _program_of(command)
    return f"Runs {os.path.basename(first)}" if first else ""


def _about(e: dict) -> list[Gtk.Widget]:
    paths = [(e["exec"], "Command")] if e["exec"] else []
    paths.append((display_path(e["path"]), "File"))
    return detail(e["comment"], paths=paths)
