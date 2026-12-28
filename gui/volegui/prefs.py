# Vole GUI - preferences: the keep list (clean's whitelist) and the folders
# purge scans. Both are the engine's own plain-text files, which people also
# edit by hand: the app changes single lines and leaves the rest byte for byte
# as it was. The engine reads and enforces them.

from __future__ import annotations

import errno
import os
import re
import stat
import tempfile

from gi.repository import GLib, Gtk, Pango

from .util import display_path
from .widgets import NBSP, Column, Notice, Page, Table, V, button, describe, printable, set_class, text

WHITELIST_HEADER = [
    "# Vole whitelist: rules listed here are never cleaned.",
    "# One rule label per line, or a path or glob starting with / or ~.",
]
PURGE_HEADER = [
    "# Folders vole purge scans for project build output, one per line (~ allowed).",
    "# While no folder is listed, purge uses the folders it finds itself.",
]
# What the engine trims from a line (bash's [[:space:]]), so no name in the
# lists begins or ends with one. Not the no-break spaces str.strip() takes too.
SPACE = " \t\r\v\f\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2008\u2009\u200a\u2028\u2029\u205f\u3000"


# ---- the two files -----------------------------------------------------------
def _xdg(name: str, default: str) -> str:
    base = os.environ.get(name, "")
    if not base.startswith("/"):
        base = os.path.expanduser(default)
    return base.rstrip("/") or "/"


def config_dir() -> str:
    return os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), "vole")


def whitelist_path() -> str:
    return os.path.join(config_dir(), "whitelist")


def purge_paths_path() -> str:
    return os.path.join(config_dir(), "purge_paths")


def _read_lines(path: str) -> list[str]:
    """The file's lines as they are. Only "\\n" ends one, and bytes that are
    not UTF-8 stay in as surrogates, so writing them back changes nothing.
    Raises OSError for a file the engine would refuse too: a list nobody could
    read must not look empty, nor be written over."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise OSError(errno.EINVAL, "it is not a file")
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
            words = f.read()
    except FileNotFoundError:
        if os.path.islink(path):
            raise OSError(errno.ENOENT, "it is a link to a file that does not exist") from None
        return []
    if "\0" in words:
        raise OSError(errno.EINVAL, "it is not plain text")
    lines = words.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def _entry_of(line: str) -> str:
    """What a line lists, or "" for a comment or an empty one."""
    line = line.removeprefix("\ufeff").strip(SPACE)  # some editors begin a file with that mark
    return "" if line.startswith("#") else line


def _write_lines(path: str, lines: list[str]):
    """Replace the file in one rename; a linked file is never written through."""
    if os.path.islink(path):
        raise OSError(errno.ELOOP, "it is a link. Edit the file it points to")
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".vole-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            try:
                os.fchmod(fd, stat.S_IMODE(os.stat(path).st_mode))
            except FileNotFoundError:
                pass
            f.write("".join(line + "\n" for line in lines))
        os.replace(tmp, path)
    except BaseException:  # whatever went wrong, no half-written file stays behind
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_entries(path: str) -> list[str]:
    return [entry for line in _read_lines(path) if (entry := _entry_of(line))]


def add_entry(path: str, header: list[str], entry: str):
    """Add one line at the end, unless the file lists it already."""
    lines = _read_lines(path)
    entry = entry.replace("\n", " ").strip(SPACE)
    if entry and entry not in map(_entry_of, lines):
        _write_lines(path, (lines or list(header)) + [entry])


def remove_entry(path: str, gone) -> bool:
    """Drop the lines whose entry gone() is true for; False if there are none."""
    lines = _read_lines(path)
    kept = [line for line in lines if not ((entry := _entry_of(line)) and gone(entry))]
    if len(kept) == len(lines):
        return False
    _write_lines(path, kept)
    return True


# ---- the keep list, also for Clean ---------------------------------------------
def _is_path(entry: str) -> bool:
    return entry.startswith(("/", "~", "$")) or "/" in entry


def _plain(entry: str) -> str:
    """The engine reads an entry in quotes like one without."""
    return entry[1:-1] if len(entry) > 2 and entry[0] == entry[-1] and entry[0] in "\"'" else entry


def same_rule(a: str, b: str) -> bool:
    """Whether two names mean the same row of Clean, by the engine's rules
    (mole_same_rule in lib/clean/whitelist.sh)."""
    def key(name):
        name = _plain(name).lower()
        for row in ("package cache (apt)", "package cache", "journal logs"):
            if name.startswith(row):
                return row
        return name

    return key(a) == key(b)


# The cache of a Flatpak or Snap app: a row Clean has while the app is there
# (mole_rule_known in lib/clean/whitelist.sh).
APP_CACHE = re.compile(r"[a-z0-9][a-z0-9_-]*\.[a-z0-9._-]* cache|[a-z0-9][a-z0-9-]* snap cache")


def whitelist_add(entry: str):
    if not any(same_rule(entry, e) for e in read_entries(whitelist_path()) if not _is_path(e)):
        add_entry(whitelist_path(), WHITELIST_HEADER, entry)


def whitelist_remove(entry: str) -> bool:
    """Stop keeping a rule, however its name was written. False when no line
    names it: a path in the list may keep it then."""
    return remove_entry(whitelist_path(), lambda e: e == entry or (not _is_path(e) and same_rule(e, entry)))


# ---- paths as people type them ----------------------------------------------------
def expand(path: str) -> str:
    """An entry as the engine reads it: ~ and $HOME are the home folder. Not
    os.path.expanduser: the engine knows no ~user."""
    home = os.path.expanduser("~")
    for word in ("~", "$HOME", "${HOME}"):
        if path == word or path.startswith(word + "/"):
            return home + path[len(word):]
    return path


def short(path: str) -> str:
    """A chosen folder as it is written to the file: ~ for the home folder."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + "/") else path


# Folders the engine takes nothing from (mole_is_protected_path in
# lib/core/delete.sh; test_records.py compares the two): with all below them,
# and only themselves. Those of the second kind are below the home folder.
SYSTEM = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/root", "/run", "/sbin", "/sys", "/usr", "/var",
          "/nix/store", "/snap")
PRIVATE = (".ssh", ".gnupg", ".aws", ".claude/projects", ".claude/file-history", ".claude/plans", ".claude/tasks",
           ".claude/plugins", ".claude/skills", ".codex/sessions", ".codex/archived_sessions")
PARENTS = (".local", ".kube", ".claude", ".codex", ".var", ".var/app")


def _protected(real: str, home_real: str) -> bool:
    """Whether the engine refuses to look in a folder, given without links."""
    home = os.path.expanduser("~").rstrip("/")
    data, config = _xdg("XDG_DATA_HOME", "~/.local/share"), _xdg("XDG_CONFIG_HOME", "~/.config")
    cache, state = _xdg("XDG_CACHE_HOME", "~/.cache"), _xdg("XDG_STATE_HOME", "~/.local/state")
    inside = real.startswith(home_real + "/")
    path = home + real[len(home_real):] if inside else real
    whole = [f"{home}/{name}" for name in PRIVATE] + [f"{data}/keyrings", f"{cache}/doc"]
    if not (inside and home.startswith("/var/home/")):  # where Fedora Atomic has the homes
        whole += SYSTEM
    return (any(path == top or path.startswith(top + "/") for top in whole)
            or path in [f"{home}/{name}" for name in PARENTS]
            or path in (data, config, cache, state, f"{data}/Trash", f"{data}/applications", f"{config}/systemd",
                        f"{config}/systemd/user", f"{config}/autostart"))


def _problem_with(path: str) -> tuple[str, str]:
    """Why the engine would not scan a project folder: as an answer to who
    typed it, and in short for one in the list. Two empty ones if it would."""
    if not path.startswith("/"):
        return "Use the whole path, such as ~/work.", "not a whole path"
    # realpath leaves two slashes at the start as they are.
    real, home = "/" + os.path.realpath(path).lstrip("/"), os.path.realpath(os.path.expanduser("~"))
    if real == home:
        return "Choose a folder inside your home folder, not the home folder itself.", "not only projects"
    if real == "/" or home.startswith(real + "/"):
        return "This folder holds more than projects. Choose one inside your home folder.", "not only projects"
    if not os.path.isdir(real):
        return "There is no such folder.", "not found"
    if _protected(real, home):
        return ("Vole does not look in system folders, or where apps keep keys and settings.",
                "a system or settings folder")
    return "", ""


# ---- the page ----------------------------------------------------------------------
NAME, ACTION = 320, 112  # column widths, the same in every part of the page


def section(title: str, words: str, *parts: Gtk.Widget) -> Gtk.Box:
    box = Gtk.Box(orientation=V)
    head = text(title, "vole-b")
    head.set_accessible_role(Gtk.AccessibleRole.HEADING)
    box.append(head)
    lb = text(words, "vole-t2", wrap=True)
    lb.set_max_width_chars(92)
    lb.set_margin_top(2)
    lb.set_margin_bottom(8)
    box.append(lb)
    for part in parts:
        box.append(part)
    return box


class ListEditor(Gtk.Box):
    """One of the two files as a table: an entry per row with "Remove", and a
    field below to add one. What the engine would ignore is not accepted, and
    is marked when the file has it already."""

    def __init__(self, columns: tuple[str, str], path_fn, header: list[str], hint: str, empty: str, check, state,
                 blocked: str, suggest: bool = False):
        """check(value) gives (what to save, why not); state(entry) gives (what
        it does, whether the engine ignores it)."""
        super().__init__(orientation=V)
        self.path_fn, self.header, self.hint_text = path_fn, header, hint
        self.check, self.state, self.blocked_text = check, state, blocked
        self.chooser = None
        self.trouble = Gtk.Box(orientation=V, visible=False, margin_bottom=8)
        self.append(self.trouble)
        self.table = Table([Column("name", columns[0], NAME), Column("state", columns[1], under=True),
                            Column("act", "", ACTION, "end")], name=columns[0])
        self.table.set_placeholder(empty)
        self.append(self.table)

        self.controls = Gtk.Box(spacing=8, margin_top=12)
        self.entry = Gtk.Entry(hexpand=True, max_width_chars=1, width_chars=1)
        describe(self.entry, f"Add to {columns[0]}")
        self.entry.connect("activate", lambda *_: self.add(self.entry.get_text()))
        self.entry.connect("changed", lambda *_: self.say(""))
        self.controls.append(self.entry)
        self.add_button = button("Add", "secondary", lambda: self.add(self.entry.get_text()),
                                 name=f"Add to {columns[0]}")
        self.controls.append(self.add_button)
        self.controls.append(button("Choose folder…", "secondary", self.choose))
        self.append(self.controls)
        self.hint = text("", "vole-cap", wrap=True)
        self.hint.set_margin_top(6)
        self.append(self.hint)
        self.model = None
        if suggest:
            self._complete()
        self.say("")
        self.reload()

    # ---- content ---------------------------------------------------------
    def entries(self) -> list[str]:
        return read_entries(self.path_fn())

    def reload(self):
        """Read the file again; people edit it in other places too."""
        child = self.trouble.get_first_child()
        if child is not None:
            self.trouble.remove(child)
        try:
            entries = self.entries()
        except OSError as e:
            self._block(e)
            return
        self.trouble.set_visible(False)
        for part in (self.table, self.controls, self.hint):
            part.set_visible(True)
        self.table.clear()
        self.controls.set_margin_top(12 if entries else 16)
        for entry in dict.fromkeys(entries):
            words, ignored = self.state(entry)
            remove = button("Take off the list", "link", lambda e=entry: self.remove(e),
                            name=f"Take {entry} off the list")
            row = self.table.add({"name": printable(entry), "state": words, "act": remove}, data=entry,
                                 menu=[("Take off the list", lambda e=entry: self.remove(e))])
            row.button = remove
            if ignored:
                row.set_tone("state", "warn")
                set_class(row.sub, "vole-t2", False)  # the same words in the narrow layout
                set_class(row.sub, "vole-warn", True)
            if _is_path(entry):
                row.labels["name"].add_css_class("vole-mono")
                row.labels["name"].set_ellipsize(Pango.EllipsizeMode.MIDDLE)

    def _block(self, e: OSError):
        """The file cannot be read, so it is not shown as empty and cannot be
        changed here. The engine stops at it too."""
        for part in (self.table, self.controls, self.hint):
            part.set_visible(False)
        self.trouble.append(Notice(f"{display_path(self.path_fn())} cannot be read:",
                                   f"{(e.strerror or str(e)).rstrip('.')}. {self.blocked_text}"))
        self.trouble.set_visible(True)

    def say(self, problem: str):
        """Under the field: what it takes, or why the last one was refused."""
        self.hint.set_text(printable(problem or self.hint_text))
        set_class(self.hint, "vole-redtx", bool(problem))
        set_class(self.hint, "vole-t2", not problem)

    # ---- changes ---------------------------------------------------------
    def _change(self, act) -> bool:
        try:
            act()
        except OSError as e:
            self.say(f"{display_path(self.path_fn())} was not changed: {(e.strerror or str(e)).rstrip('.')}.")
            return False
        self.reload()
        return True

    def add(self, value: str):
        """Add what was typed. It stays in the field when it is refused."""
        value = value.strip(SPACE + "\n")
        if not value:
            return
        entry, problem = self.check(value) if _entry_of(value) else ("", "A line that starts with # is a comment.")
        if not problem and any(row.data == entry for row in self.table.rows):
            problem = f"{entry} is in the list already."
        if problem:
            self.say(problem)
            return
        if self._change(lambda: add_entry(self.path_fn(), self.header, entry)):
            self.entry.set_text("")
            self.entry.grab_focus()

    def remove(self, entry: str):
        rows = self.table.rows
        at = next((i for i, row in enumerate(rows) if row.data == entry), 0)
        if not self._change(lambda: remove_entry(self.path_fn(), lambda e: e == entry)):
            return
        self.say("")
        # The button is gone; the keyboard goes on from where it was.
        rows = self.table.rows
        (rows[min(at, len(rows) - 1)].button if rows else self.entry).grab_focus()

    def choose(self):
        dlg = Gtk.FileChooserNative(title="Choose a folder", transient_for=self.get_root(), modal=True,
                                    action=Gtk.FileChooserAction.SELECT_FOLDER)

        def done(d, response):
            self.chooser = None
            f = d.get_file() if response == Gtk.ResponseType.ACCEPT else None
            if f is not None:
                self.chosen(f.get_path() or "")

        dlg.connect("response", done)
        self.chooser = dlg  # nothing else holds it while it is open
        dlg.show()

    def chosen(self, path: str):
        """A folder from the dialog. Unlike a typed one it can have a name no
        line of the file can hold."""
        if not path:
            self.say("Only folders on this computer can be added.")
        elif "\n" in path or path != path.rstrip(SPACE):
            self.say(f"The name of {display_path(path)} ends in a space or holds a line break. "
                     "The list cannot hold such a name.")
        else:
            self.add(short(path))

    # ---- names while typing ------------------------------------------------
    def _complete(self):
        self.model = Gtk.ListStore(str)
        done = Gtk.EntryCompletion(model=self.model, minimum_key_length=1, popup_completion=True)
        done.set_text_column(0)  # as a property it would show empty rows
        done.set_match_func(lambda _c, typed, it: typed.strip().lower() in self.model[it][0].lower())
        self.entry.set_completion(done)

    def offer(self, names: list[str]):
        """What the field completes to."""
        self.model.clear()
        for name in names:
            self.model.append([name])


class PrefsPage(Page):
    """The keep list, the project folders, and keeping the screen on."""

    def __init__(self, app):
        super().__init__("Preferences")
        self.app, self.engine = app, app.engine
        self.rules: list[str] | None = None  # the names Clean knows, once the engine has told them
        self.asked = False
        self.set_headline("What Vole keeps and where it looks", "Changes are saved as you make them.")

        self.keep = ListEditor(
            ("Always kept", "What it covers"), whitelist_path, WHITELIST_HEADER,
            "A name from Clean, such as Thumbnails, or a path such as ~/.cache/pip. In a path, * stands for any text.",
            "Nothing is listed yet. “Always keep” in Clean adds to this list too.",
            self._check_keep, self._keeps, "Clean does not run until this is solved.", suggest=True)
        self.projects = ListEditor(
            ("Folder", "State"), purge_paths_path, PURGE_HEADER,
            "The whole path of a folder, such as ~/work.",
            "None listed: Vole looks in ~/Projects, ~/dev, ~/code and other home folders that hold projects.",
            self._check_project, self._scans, "Build output does not run until this is solved.")

        self.awake = Gtk.Switch(valign=Gtk.Align.CENTER)
        describe(self.awake, "Keep the screen on")
        window = Table([Column("name", "", NAME), Column("state", "", under=True), Column("act", "", ACTION, "end")],
                       name="While Vole is open")
        window.take_head()
        self.awake_word = text("", "vole-cap", "vole-t2")
        both = Gtk.Box(spacing=8)
        both.append(self.awake_word)
        both.append(self.awake)
        self.awake_row = window.add({"name": "Keep the screen on", "state": "The computer stays awake too.",
                                     "act": both}, on_activate=lambda: self.awake.set_active(not self.awake.get_active()))
        self.awake.connect("notify::active", self._awake_shown)
        self._awake_shown()
        action = app.lookup_action("keep-awake")
        if action is not None:
            self.awake.set_active(action.get_state().get_boolean())
            self.awake.connect("state-set", self._awake_set, action)
            action.connect("notify::state", lambda a, _p: self._awake_sync(a))

        self.body.set_spacing(40)
        self.set_body(
            section("Keep list", "Clean never removes what is listed here.", self.keep),
            section("Project folders", "Where Build output looks for node_modules, target and the like. "
                    "With a list, it looks nowhere else.", self.projects),
            section("While Vole is open", "Switched off again when you close Vole.", window))
        version, codename = (self.engine.version(), self.engine.codename()) if self.engine else ("", "")
        self.set_status(f"Saved in {display_path(config_dir())}",
                        f"Vole{NBSP}{version}" + (f" ({codename})" if codename else "") if version else "")

    # ---- hooks -----------------------------------------------------------
    def on_shown(self):
        # Clean's "Always keep" edits the same file.
        self.refresh()
        if self.engine is not None and not self.asked:
            self.asked = True
            self.engine.call_async(lambda: self.engine.run_text(["clean", "--list-rules"], timeout=30), self._told)

    def refresh(self):
        self.keep.reload()
        self.projects.reload()

    def _told(self, result, _error):
        rc, out = result or (1, "")
        if rc != 0:
            self.asked = False  # the next visit asks again; until then no name is called unknown
            return
        self.rules = list(dict.fromkeys(line for line in out.splitlines() if line))
        self.keep.offer(sorted(self.rules, key=str.lower))
        self.keep.reload()

    # ---- keep list ---------------------------------------------------------
    def _rule(self, name: str) -> str:
        """The engine's own spelling of a rule's name, or ""."""
        return next((r for r in self.rules or [] if same_rule(r, name)), "")

    def _check_keep(self, value: str) -> tuple[str, str]:
        if _is_path(_plain(value)):
            path = expand(_plain(value))
            if not path.startswith("/"):
                return "", "Use a name from Clean, or a whole path that starts with / or ~/."
            if not path.strip("/"):
                return "", "This would keep the whole computer. List a folder."
            return value, ""
        name = self._rule(value)
        if not name and self.rules is not None and not APP_CACHE.fullmatch(_plain(value).lower()):
            return "", (f"Clean has nothing called “{value}”. Use a name as Clean shows it, "
                        "or a path that starts with / or ~/.")
        return name or value, ""

    def _keeps(self, entry: str) -> tuple[str, bool]:
        path = _plain(entry)
        if not _is_path(path):
            if self.rules is None or self._rule(path):
                return "This item in Clean", False
            if APP_CACHE.fullmatch(path.lower()):
                return "Not on this computer now. Kept when it is.", False
            return "Ignored: nothing in Clean has this name", True
        path = expand(path)
        if not path.startswith("/") or not path.strip("/"):
            return "Ignored: not a whole path", True
        if os.path.isdir(path):
            return "The folder and everything in it", False
        if os.path.lexists(path):
            return "This file", False
        if any(c in path for c in "*?["):
            return "Everything that matches", False
        return "Not there now. Kept when it is.", False

    # ---- project folders -----------------------------------------------------
    @staticmethod
    def _check_project(value: str) -> tuple[str, str]:
        value = value.rstrip("/") or value
        return value, _problem_with(expand(value))[0]

    @staticmethod
    def _scans(entry: str) -> tuple[str, bool]:
        why = _problem_with(expand(entry))[1]
        return (f"Ignored: {why}", True) if why else ("Part of every scan", False)

    # ---- keep the screen on ----------------------------------------------------
    def _awake_shown(self, *_):
        word = "On" if self.awake.get_active() else "Off"
        self.awake_word.set_text(word)
        self.awake_row.said = word.lower()
        self.awake_row.set()  # says it to a screen reader

    def _awake_set(self, switch, state, action):
        if action.get_state().get_boolean() != state:
            action.change_state(GLib.Variant.new_boolean(state))
        self._awake_sync(action)
        return True  # the action's state is what the switch shows

    def _awake_sync(self, action):
        on = action.get_state().get_boolean()
        self.awake.set_state(on)
        if self.awake.get_active() != on:
            self.awake.set_active(on)
