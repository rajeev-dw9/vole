# Vole GUI - Apps: installed apps with size and last use, and their removal;
# and, behind a switch, what starts when you log in (startup.py).
#
# The list and the removal plan come from the engine (`uninstall --list`,
# `uninstall --dry-run`). The removal itself runs in a terminal: Vole asks for
# the last word there, the package manager keeps its own confirmation and sudo
# reads the password, which is the engine's contract for uninstalling.

from __future__ import annotations

import os
import re
import shlex
import shutil
import time

from gi.repository import Gdk, Gio, GLib, Gtk

from . import theme
from .engine import NO_REASON
from .util import ago, human_bytes, human_kb, info_dialog, plural, toast
from .widgets import Column, ItemRow, Notice, Page, SearchField, Segmented, Sheet, Table, button, clear, printable, text

SOURCES = {"apt": "Debian package", "pacman": "Pacman package", "aur": "AUR package", "snap": "Snap",
           "flatpak": "Flatpak", "webapp": "Web app", "tui": "Terminal app", "appimage": "AppImage",
           "orphan": "Leftover data"}
HOW = {"apt": "Removed by apt", "pacman": "Removed by pacman", "aur": "Removed by pacman",
       "snap": "Removed by snap", "flatpak": "Removed by Flatpak"}
TRASH = "Moves to the Trash"  # every other kind is files of the user
STALE = 300  # seconds after which the list is read again when the page is shown


class AppsPage(Page):
    """Installed apps and what starts at login: two views, one skeleton. A
    view is a plain object with a table; only the one on screen writes to the
    band and the status line."""

    def __init__(self, app):
        super().__init__("Apps")
        from .startup import StartupView

        self.app = app
        self.switch = Segmented([("installed", "Installed"), ("startup", "Startup")], lambda _n: self._switched())
        self.search = SearchField("Search apps", self._search)
        self.set_tools(self.switch, self.search)
        self.installed = InstalledView(app, self)
        self.startup = StartupView(app, self)
        self._switched(shown=False)

    def view(self):
        return self.installed if self.switch.current == "installed" else self.startup

    def show_tab(self, name: str):
        self.switch.select(name)
        self._switched()

    def _switched(self, shown: bool = True):
        view = self.view()
        self.set_body(view.table, pin=view.table)
        self.search.set_text(view.needle)
        self.say()
        if shown:
            view.on_shown()

    def say(self):
        """Band, status line and search field say what the view knows."""
        self.view().say()

    def _search(self, needle: str):
        view = self.view()
        needle = needle.casefold()
        if needle != view.needle.casefold():
            view.needle = self.search.get_text().strip()
            search_rows(view.table, view.needle)
            self.scroller.get_vadjustment().set_value(0)
            self.say()

    def keep_place(self, view, rebuild):
        """Run rebuild(), then scroll back to where the reader was and give the
        keyboard back to its row: the one view.key() says is the same, or else
        the one now in its place. Space must not land on another app."""
        place = self.scroller.get_vadjustment()
        at = place.get_value()
        focus = self.get_root().get_focus() if self.get_root() is not None else None
        row = focus if focus is None or isinstance(focus, ItemRow) else focus.get_ancestor(ItemRow)
        held = row is not None and row.table is view.table

        def on_screen():
            return [r for r in view.table.all_rows() if r.get_child_visible()]

        if held:
            key, nth = view.key(row), next((i for i, r in enumerate(on_screen()) if r is row), 0)
        rebuild()
        if held and row.get_parent() is None:
            rows = on_screen()
            again = next((r for r in rows if view.key(r) == key), rows[min(nth, len(rows) - 1)] if rows else None)
            if again is not None:
                again.grab_focus()
        # After the new rows have been laid out; before that the end is near.
        GLib.idle_add(lambda: (place.set_value(at), False)[1])

    def on_shown(self):
        self.view().on_shown()

    def refresh(self):
        self.view().reload()


def search_rows(table: Table, needle: str):
    """Show the rows whose `data["find"]` holds the words. Groups have none."""
    words = needle.casefold().split()
    table.set_placeholder(f"Nothing matches “{needle}”." if words else "")
    table.set_filter((lambda row: row.data is not None and all(w in row.data["find"] for w in words))
                     if words else None)


# ---- icons -------------------------------------------------------------------
def app_icon(name: str, icon: Gio.Icon | str | None) -> Gtk.Widget:
    """An app's own icon, or its first letter on a tile when it has none:
    a stand-in picture would look like an app that is not there."""
    if isinstance(icon, str) and icon:
        icon = Gio.FileIcon.new(Gio.File.new_for_path(icon)) if icon.startswith("/") else Gio.ThemedIcon.new(icon)
    if isinstance(icon, Gio.FileIcon):
        path = icon.get_file().get_path()
        known = bool(path) and os.path.isfile(path)
    else:
        known = bool(icon) and Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).has_gicon(icon)
    if known:
        return Gtk.Image(gicon=icon, pixel_size=theme.px(24), accessible_role=Gtk.AccessibleRole.PRESENTATION)
    letter = next((c for c in printable(name) if c.isalnum()), "?")
    tile = Gtk.Label(label=letter.upper(), accessible_role=Gtk.AccessibleRole.PRESENTATION)
    tile.add_css_class("vole-letter")
    tile.set_size_request(theme.px(24), theme.px(24))
    return tile


def _icons() -> dict[str, Gio.Icon]:
    """The icon of every launcher, by the names the engine may know it by."""
    out: dict[str, Gio.Icon] = {}
    for info in Gio.AppInfo.get_all():
        icon, file = info.get_icon(), (info.get_id() or "").removesuffix(".desktop")
        if icon is not None:
            for key in (info.get_display_name(), info.get_name(), file, file.split("_")[0]):
                if key:
                    out.setdefault(key.casefold(), icon)
    return out


# ---- installed ---------------------------------------------------------------
class InstalledView:
    def __init__(self, app, page: AppsPage):
        self.app, self.page, self.engine = app, page, app.engine
        self.apps: list[dict] = []
        self.read_at = 0.0           # when the list was read, 0 for never
        self.loading = False
        self.error = ""
        self.needle = ""
        self.outcome = ""            # how the last removal ended
        self.handed: list[dict] = []  # what a terminal window is removing now
        self.before: list[dict] = []  # the list it was chosen from
        self.closed = False          # that window has closed, its result is not read yet
        self.settled = False         # the list being read was asked for after that
        self.table = Table([Column("name", "Name", sortable=True), Column("source", "Installed as", 150, under=True),
                            Column("used", "Last used", 130, optional=True, sortable=True),
                            Column("size", "Size", 92, "end", sortable=True)],
                           checks=True, lead=24, tint=True, on_change=self._changed, name="Installed apps")
        self.table.sort_by("size", True)
        self.remove = button("Uninstall…", "primary", lambda: self.ask([r.data["app"] for r in self.table.picked()]))

    # ---- reading ---------------------------------------------------------------
    def on_shown(self):
        # Apps come and go outside Vole. The list on screen stays until the
        # new one is there, so this is not seen when nothing has changed.
        if time.time() - self.read_at > STALE:
            self.reload()

    def reload(self):
        if self.loading:
            return
        self.loading, self.error, self.settled = True, "", self.closed
        self.page.say()
        self.engine.call_async(self.engine.list_apps, self._loaded)

    def _loaded(self, apps, error):
        self.loading = False
        if self.closed and not self.settled:
            self.reload()  # begun before the terminal closed: it may be older than the removal
            return
        if error is not None:
            self.error = str(error) or NO_REASON
            self._show([])
        else:
            self.read_at = time.time()
            self._show(apps or [])
            if self.closed:
                # What is really gone, whatever the window was closed with.
                self.outcome = outcome(self.handed, self.before, self.apps)
                self.handed, self.before, self.closed = [], [], False
                toast(self.page, self.outcome)
        self.page.say()

    @staticmethod
    def key(row):
        return _ident(row.data["app"])

    def _show(self, apps: list[dict]):
        def same(rows):
            return [(a["uninstall_name"], a.get("kind"), a["name"], a.get("size_kb"), ago(a.get("last_used_epoch")))
                    for a in rows]

        if same(apps) != same(self.apps):
            self.apps = apps
            self.page.keep_place(self, self._fill)

    def _fill(self):
        ticked = {self.key(r) for r in self.table.picked()}
        icons = _icons()
        self.table.clear()
        for a in self.apps:
            name, ident = a["name"], _ident(a)
            size, last = int(a.get("size_kb") or 0), int(a.get("last_used_epoch") or 0)
            source = SOURCES.get(a.get("kind"), a.get("source", ""))
            if ident[1]:  # the same Flatpak for this user and for everybody
                source += f" ({ident[1].partition('//')[0]})"
            row = self.table.add(
                {"name": name, "source": source, "used": ago(last), "size": human_kb(size) if size else "Not known"},
                check=ident in ticked, sort={"name": name, "used": last or None, "size": size or None},
                lead=app_icon(name, icons.get(name.casefold()) or icons.get(ident[2].casefold())),
                data={"app": a, "find": f"{name} {a['uninstall_name']} {source}".casefold()},
                menu=lambda a=a: [] if self.handed else [(f"{_verb([a])}…", lambda: self.ask([a]))])
            for key, known in (("used", last), ("size", size)):
                if not known:
                    row.set_tone(key, "t3")
        self.table.sort_by(*self.table.sorted)

    # ---- what the page says ----------------------------------------------------
    def say(self):
        page = self.page
        if page.view() is not self:
            return
        apps = [a for a in self.apps if a.get("kind") != "orphan"]
        page.search.set_property("placeholder-text", f"Search {plural(len(apps), 'app')}" if apps else "Search apps")
        page.search.set_sensitive(bool(self.apps))
        if self.error:
            page.set_headline("The list of apps could not be read", self.error)
            page.set_buttons(button("Try again", "primary", self.reload))
            page.set_status()
            return
        if not self.apps:
            page.set_buttons()
            page.set_status()
            if self.loading or not self.read_at:
                page.set_headline("Reading the list of apps…", "Names, sizes and when each was last used.")
            else:
                page.set_headline("No apps found", _no_apps())
            return
        known = sum(int(a.get("size_kb") or 0) for a in apps)
        unknown = any(not a.get("size_kb") for a in apps)
        # Short enough to stay on one line when the button appears beside it:
        # rows that move under the pointer get ticked by mistake.
        total = f"At least {human_kb(known)}" if unknown else f"{human_kb(known)} in total"
        line = f"{total}, without your documents and settings." if known else ""
        if _rpm_only():
            line = f"{total}. {RPM_NOTE}" if known else RPM_NOTE
        if self.handed:
            line = ("Looking at what was removed…" if self.closed else
                    "Finish in the terminal window. The list is read again when it closes.")
        page.set_headline(f"{plural(len(apps), 'app')} installed", line)
        self._ticked()

    def _changed(self):
        self.outcome = ""  # the reader has gone on to something else
        self._ticked()

    def _ticked(self):
        """The button is there when it has something to do."""
        page, picked = self.page, [r.data["app"] for r in self.table.picked()]
        if picked:
            self.remove.set_label(f"{_verb(picked)} {_count(picked)}…")
            self.remove.set_sensitive(not self.handed)
            self.remove.set_tooltip_text("Finish in the terminal window first" if self.handed else None)
            sizes = [int(a.get("size_kb") or 0) for a in picked]
            total = f", {human_kb(sum(sizes))}" if all(sizes) else ""
            left = self.outcome or f"{_count(picked)} selected{total}"
        elif self.needle:
            left = f"{self.table.shown():,} of {len(self.apps):,} shown"
        else:
            left = self.outcome or "Select an app to uninstall it"
        if (self.remove.get_parent() is page.buttons) != bool(picked) or not picked:
            page.set_buttons(self.remove if picked else None)
        # In a narrow window the two share too little room: the result comes first.
        page.set_status(left, "" if left == self.outcome else "Vole shows what will be removed before anything happens")
        page.fit()

    # ---- uninstall ---------------------------------------------------------------
    def ask(self, apps: list[dict]) -> "PlanSheet":
        sheet = PlanSheet(self.page.get_root(), self.engine, apps, lambda: self._hand_over(apps))
        sheet.present()
        return sheet

    def _hand_over(self, apps: list[dict]):
        names = [a["uninstall_name"] for a in apps]
        command = f"vole uninstall -- {shlex.join(names)}"

        def done(opened: bool):
            if opened:
                self.closed = True
                self.reload()  # one that is running is followed by another, see _loaded
                return
            self.handed = []
            self.page.say()
            self._no_terminal("No terminal could be opened", command)

        self.handed, self.before = apps, self.apps
        if not self.engine.run_in_terminal(["uninstall", "--", *names], f"{_verb(apps)} {_count(apps)}", done):
            self.handed = []
            self._no_terminal("No terminal found", command)
        self.page.say()

    def _no_terminal(self, title: str, command: str):
        dlg = info_dialog(self.page.get_root(), title, "Nothing was removed. Run this in a terminal instead:")
        dlg.body.append(text(command, "vole-mono", wrap=True, selectable=True))


RPM_NOTE = "Apps installed as RPM packages are not listed yet."


def _rpm_only() -> bool:
    """Fedora, openSUSE: the engine has no source for RPM (rpm_apps_note)."""
    return bool(shutil.which("rpm")) and not shutil.which("dpkg-query") and not shutil.which("pacman")


def _no_apps() -> str:
    if _rpm_only():
        return f"{RPM_NOTE} Remove those with dnf or zypper."
    return "Vole lists apps installed with apt, pacman, Snap and Flatpak, and AppImages in your app menu."


def _verb(apps: list[dict]) -> str:
    return "Remove" if any(a.get("kind") == "orphan" for a in apps) else "Uninstall"


def _count(apps: list[dict]) -> str:
    return plural(len(apps), "item" if any(a.get("kind") == "orphan" for a in apps) else "app")


def _ident(a: dict) -> tuple[str, str, str]:
    """Which install this is: kind, Flatpak installation if known (with the
    branch, "user//beta", while there are several), bare ID. The
    engine writes "snap:vlc" only while something else is called vlc too, so
    its name for an app changes when the other one goes."""
    kind, name, scope = a.get("kind") or "", a["uninstall_name"], ""
    if name.startswith(kind + ":"):
        name = name[len(kind) + 1:]
        if kind == "flatpak" and ":" in name:
            scope, _, name = name.partition(":")
            name, _, branch = name.partition("//")  # "id//beta", only while another branch is there too
            scope += f"//{branch}" if branch else ""
    return kind, scope, name


def outcome(handed: list[dict], before: list[dict], now: list[dict]) -> str:
    """What became of the apps handed over, in words: the list they were chosen
    from beside the list read after the terminal closed."""
    def installs(apps, kind, name):
        return [i[1] for i in map(_ident, apps) if (i[0], i[2]) == (kind, name)]

    gone, stay, unsure = [], [], []
    for a in handed:
        kind, scope, name = _ident(a)
        home = scope.partition("//")[0]
        left, were = installs(now, kind, name), installs(before, kind, name)
        others = {s for s in set(were) - set(installs(handed, kind, name))
                  if "" in left or s.partition("//")[0] == home}
        # With one branch left the engine no longer says which: "user//beta" may be "user".
        if not left or (scope and not {scope, home, ""} & set(left)):
            gone.append(a)
        elif not scope or scope in left or len(were) == 1:
            stay.append(a)
        elif others:
            gone.append(a)  # the one Flatpak left, now under a shorter name, was not to go
        else:
            unsure.append(a)

    def names(apps):
        shared = [a["name"] for a in before]
        words = [a["name"] if shared.count(a["name"]) < 2 else
                 f"{a['name']} ({', '.join(filter(None, (SOURCES.get(a.get('kind'), ''), _ident(a)[1].partition('//')[0])))})"
                 for a in apps]
        return words[0] if len(words) == 1 else _count(apps) if len(words) > 3 else (
            f"{', '.join(words[:-1])} and {words[-1]}")

    said = []
    if gone:
        said.append(f"{names(gone)} {'was' if len(gone) == 1 else 'were'} removed.")
        # A Flatpak leaves its folder behind; the engine then lists that.
        kept = [a for a in gone if a.get("kind") == "flatpak" and installs(now, "orphan", _ident(a)[2])]
        if kept:
            said.append(f"{'Its' if len(gone) == 1 else 'Their'} settings and data were kept." if kept == gone else
                        f"The settings and data of {names(kept)} were kept.")
    several = [a["name"].removesuffix(f" ({_ident(a)[1].partition('//')[2]})") for a in unsure]
    for name in dict.fromkeys(several):
        many = several.count(name)
        said.append(f"{many - 1} of the {many} installs of {name} {'was' if many == 2 else 'were'} removed.")
    if stay:
        there = "there" if any(a.get("kind") == "orphan" for a in stay) else "installed"
        said.append(f"{names(stay)} {'is' if len(stay) == 1 else 'are'} still {there}.")
    return " ".join(said)


# ---- the plan ----------------------------------------------------------------
PATH_LINE = re.compile(r"^  ([●○]) (.*)  ([\d.,]+ ?[KMGT]?B)(?: \(kept(?:, (.*))?\))?$")
SIZE = re.compile(r"\b([\d.,]+) ?([KMGT]?B)\b")


def _size(s: str) -> str:
    """The engine's 298.1MB as the app writes it, 298 MB."""
    def one(m):
        try:
            return human_bytes(float(m[1].replace(",", "")) * 1000 ** ("B", "KB", "MB", "GB", "TB").index(m[2]))
        except ValueError:
            return m[0]

    return SIZE.sub(one, s)


def read_plan(lines: list[str], apps: list[dict]) -> dict:
    """The engine's dry run as parts: rows [(kind, words, size, note)] where
    kind is app (its note: what happens to it), goes or stays; warnings; notes. A line that is not known is
    kept as a note: nothing the engine says may get lost here."""
    rows, warnings, notes = [], [], []
    left, summary = list(apps), False
    for line in lines:
        path = PATH_LINE.match(line)
        bare = line.strip()
        if not bare or set(bare) == {"="}:
            continue
        if path:
            rows.append(("goes" if path[1] == "●" else "stays", path[2], _size(path[3]), path[4] or ""))
        elif bare.startswith("➤ "):
            a = left.pop(0) if left and bare[2:].startswith(left[0]["name"]) else None
            size = int(a.get("size_kb") or 0) if a else 0
            rows.append(("app", a["name"] if a else bare[2:], human_kb(size) if size else "",
                         HOW.get(a.get("kind"), TRASH) if a else "Removed"))
        elif bare.startswith("◎ "):
            warnings.append(_size(bare[2:]))
        elif bare.startswith("Dry run complete"):
            summary = True
        elif not (summary and bare.startswith("Would remove:")) and not bare.startswith("Leftovers to Trash:"):
            notes.append(_size(bare) + ("" if bare.endswith((".", ":")) else "."))
    return {"rows": rows, "warnings": warnings, "notes": notes}


def _warning(s: str) -> Notice:
    said, _, names = s.partition(": ")
    if said.startswith("apt also removes") and names:
        return Notice("apt removes more than you selected.", f"These packages depend on it: {names}")
    if s.startswith("snap deletes"):
        return Notice("Its data goes too.", s)
    return Notice("Before you continue:", s)


PLAN_SIZE = (600, 440)


class PlanSheet(Sheet):
    """What would be removed, before anything is: the engine's dry run, laid
    out. The button opens the terminal, where Vole asks for the last word."""

    def __init__(self, parent, engine, apps: list[dict], on_yes):
        what = apps[0]["name"] if len(apps) == 1 else _count(apps)
        self.question = f"{_verb(apps)} {what}?"
        self.problem = f"{what} cannot be {'removed' if _verb(apps) == 'Remove' else 'uninstalled'} now"
        super().__init__(parent, self.question, "", width=PLAN_SIZE[0], height=PLAN_SIZE[1], resizable=True)
        self.engine, self.apps, self.lines = engine, apps, []
        self.ended: int | None = None  # the dry run's exit status
        self.sentence.set_max_width_chars(-1)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_end=16)
        self.body.set_margin_end(7)  # with the 16 above: the scrollbar stands beside the sizes, not on them
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      propagate_natural_height=True)
        scroller.set_child(self.content)
        self.body.set_vexpand(True)
        self.body.append(scroller)
        self.buttons.set_spacing(24)
        self.cancel_button = self.add_button("Cancel", "secondary", self.close, default=True)
        self.go = self.add_button("Continue in terminal", "primary", lambda: (self.close(), on_yes()))
        self.again = self.add_button("Try again", "primary", self._ask)
        self._ask()
        self.connect("close-request", self._leave)

    def _ask(self):
        """Have the engine work it out."""
        self.ended, self.lines = None, []
        self._say(self.question, "Nothing is removed until you confirm in a terminal window.", failed=False)
        clear(self.content)
        self.content.append(text("Working out what would be removed. This can take a few seconds.", "vole-t2",
                                 wrap=True))
        self.go.set_sensitive(False)
        self.job = self.engine.stream(
            ["uninstall", "--dry-run", "--", *(a["uninstall_name"] for a in self.apps)],
            on_text=self.lines.append, on_done=self._done, porcelain=False)

    def _say(self, title: str, sentence: str, failed: bool):
        self.set_title(title)
        self.heading.set_text(printable(title))
        self.sentence.set_text(sentence)
        self.sentence.set_visible(True)
        self.go.set_visible(not failed)
        self.again.set_visible(failed)
        # A reason needs less room than a plan.
        self.set_default_size(PLAN_SIZE[0], -1 if failed else PLAN_SIZE[1])

    def _leave(self, *_):
        if self.job.running():
            self.job.cancel()
        return False

    def _done(self, status: int):
        self.ended = status
        clear(self.content)
        if status != 0:
            why = "\n".join(re.sub(r"^[☻◎] ", "", printable(s).strip()) for s in self.lines if s.strip())
            self._say(self.problem, "Vole could not work out what would be removed.", failed=True)
            self.content.append(text(why or NO_REASON, wrap=True, selectable=True))
            self.set_focus(self.cancel_button)
            return
        plan = read_plan(self.lines, self.apps)
        for s in plan["warnings"]:
            self.content.append(_warning(s))
        table = Table([Column("name", "What"), Column("act", "What happens", 190, under=True), Column("size", "Size", 84, "end")],
                      narrow=500, name="What would be removed")
        kept, files = False, [r[0] for r in plan["rows"]]
        for i, (kind, words, size, note) in enumerate(plan["rows"]):
            if kind == "app":
                own = files[i + 1:(files + ["app"]).index("app", i + 1)]
                if note == TRASH and own and "goes" not in own:
                    note = "Stays"  # its own files are held back until chosen in the terminal
                row = table.add({"name": words, "act": note, "size": size}, strong=True)
                row.ruled = i > 0
                continue
            # All of it: two paths cut short can look the same.
            path = text(words, "vole-mono", "vole-t2", wrap=True)
            path.set_width_chars(1)
            path.set_max_width_chars(1)
            path.set_hexpand(True)
            path.set_margin_start(theme.px(16))
            kept = kept or (kind == "stays" and not note)
            row = table.add({"name": path, "act": TRASH if kind == "goes" else
                             f"Stays: {note}" if note else "Stays", "size": size})
            row.set_tone("size", "t2")
            row.sub.set_margin_start(theme.px(16))
        self.content.append(table)
        if kept:
            plan["notes"].insert(0, "Settings and data stay unless you choose them in the terminal.")
        if set(files) == {"app"} and not any(s.startswith("snap deletes") for s in plan["warnings"]):
            plan["notes"].insert(0, "No leftover files were found.")
        for s in plan["notes"]:
            self.content.append(text(s, "vole-cap", "vole-t2", "vole-num", wrap=True))
        self.go.set_sensitive(True)
        self.set_default_widget(self.go)
        self.set_focus(self.go)
