# Vole GUI - Analyze: what takes up space, folder by folder.
#
# Sizes come from the engine's analyzer (`analyze --json`), which stays on
# local disks and counts hard links once. places.py turns its answer into
# Items; this page shows them as a list or a map. Things are moved to the
# Trash by the analyzer too, which checks each of them again.
#
# Only the newest measurement matters: going elsewhere stops the one before.

from __future__ import annotations

import os
import time

from gi.repository import GLib, Gtk

from . import places
from .charts import Tile, Treemap
from .engine import NO_REASON
from .places import Folder, Item
from .util import confirm, display_path, human_bytes, open_path, plural, toast
from .widgets import (V, Column, LineIcon, Lock, Meter, Notice, Page, SearchField, Segmented, Table, button, clear,
                      describe, printable, set_class, text)

FIRST_ROWS, MORE_ROWS, BATCH = 100, 400, 25  # rows at first, for each "Show more", built at once
MAX_FILES = 12        # largest files further down
MAX_TILES = 40
SMALLEST_TILE = 0.003  # of the map; anything smaller is only a dot
MAX_CRUMBS = 4
SHOW_WORK_AFTER = 250  # ms; an answer that comes at once needs no page of its own
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
UNKNOWN = {"drive": places.DRIVE, "denied": places.NO_ACCESS, "failed": places.FAILED, "partial": places.PARTLY}


def day(epoch: float | None) -> str:
    """A date as people say it: Today, Yesterday, 18 June, 3 January 2025."""
    if epoch is None:
        return ""
    t, now = time.localtime(epoch), time.localtime()
    if (t.tm_year, t.tm_yday) == (now.tm_year, now.tm_yday):
        return "Today"
    y = time.localtime(time.time() - 86400)
    if (t.tm_year, t.tm_yday) == (y.tm_year, y.tm_yday):
        return "Yesterday"
    return f"{t.tm_mday} {MONTHS[t.tm_mon - 1]}" + (f" {t.tm_year}" if t.tm_year != now.tm_year else "")


def share_text(part: float) -> str:
    return "<1%" if part < 0.01 else f"{min(part, 1.0):.0%}"


def short(name: str, limit: int = 40) -> str:
    """A name for the headline, which must stay a sentence."""
    name = printable(name).replace("\n", " ")
    return name if len(name) <= limit else name[:limit - 12] + "…" + name[-11:]


def listed(names: list[str]) -> str:
    """Home, System and Other programs"""
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))


class AnalyzePage(Page):
    def __init__(self, app):
        super().__init__("Analyze")
        self.app, self.engine = app, app.engine
        self.place: tuple[str | None, int] = (None, 0)  # folder (None: this computer), only what is older
        self.behind: list[tuple[str | None, int]] = []
        self.model: Folder | None = None   # what is on screen
        self.picks: dict[str, Item] = {}
        self.mode, self.query, self.sort, self.limit = "list", "", ("size", True), FIRST_ROWS
        self.job = None
        self.request, self.loading, self.quiet = 0, False, False
        self.started, self.moving, self.came = 0.0, False, None
        self.data: dict | None = None      # the engine's last answer
        self.measured: dict[str | None, float] = {}  # when a place was last measured anew
        self.batch = 0                     # rows being added belong to this list
        self.tables: dict[str, Table] = {}

        # ---- tool row
        self.back_icon = LineIcon("chevron-left", size=14, stroke=1.6)
        self.back = Gtk.Button(child=self.back_icon, tooltip_text="Back (Alt+Left)", valign=Gtk.Align.CENTER)
        self.back.add_css_class("vole-icon")
        self.back.add_css_class("vole-outset")
        describe(self.back, "Back")
        self.back.connect("clicked", lambda *_: self.go_back())
        self.crumbs = Gtk.Box(spacing=2)
        way = Gtk.Box(spacing=4)
        way.append(self.back)
        way.append(self.crumbs)
        self.search = SearchField("Search this folder", self._search)
        self.switch = Segmented([("list", "List"), ("map", "Map")], self._show_as)
        right = Gtk.Box(spacing=12)
        right.append(self.search)
        right.append(self.switch)
        self.set_tools(way, right)

        # ---- buttons
        self.stop_btn = button("Stop", "secondary", self.stop)
        self.folder_btn = button("Open folder", "secondary", lambda: open_path(self.place[0]),
                                 "Show it in the file manager")
        self.again_btn = button("Measure again", "secondary", self.refresh, "Measure without using earlier results")
        self.choose_btn = button("Choose folder…", "primary", self.choose)
        self.trash_btn = button("Move to Trash…", "primary", self.ask_trash)

        # ---- body
        self.treemap = Treemap(self._open_path, self._tick_path)
        self.map_note = text("", "vole-cap", "vole-t2", wrap=True)
        self.map_box = Gtk.Box(orientation=V, spacing=8)
        self.map_box.append(self.treemap)
        self.map_box.append(self.map_note)
        self.note = text("", "vole-cap", "vole-t2", wrap=True)

        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Alt>Left"),
                                           Gtk.CallbackAction.new(lambda *_: self.go_back() or True)))
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Alt>Up"),
                                           Gtk.CallbackAction.new(lambda *_: self.go_up() or True)))
        self.add_controller(keys)
        mouse = Gtk.GestureClick(button=8)  # the thumb button that means Back everywhere
        mouse.connect("pressed", lambda *_: self.go_back())
        self.add_controller(mouse)

    # ---- hooks of the window -----------------------------------------------------
    def on_shown(self):
        if not self.loading and not self.moving and (self.model is None or self._outdated(self.place[0])):
            self.load()

    def on_close(self):
        self.request += 1
        self._cancel()

    def refresh(self):
        if not self.moving:
            self.load(fresh=True)

    def danger(self) -> str:
        return "moving files to the Trash" if self.moving else ""

    # ---- going places --------------------------------------------------------------
    def navigate(self, path: str | None, older: int = 0, remember: bool = True):
        if self.moving:
            return
        if remember and self.model is not None and (path, older) != self.place:
            self.behind.append(self.place)
        self.came, self.place = self.place[0], (path, older)
        self.picks, self.limit, self.query, self.sort = {}, FIRST_ROWS, "", ("size", True)
        self.search.set_text("")
        self.set_notice(None)
        self.load()

    def go_back(self):
        if self.behind:
            self.navigate(*self.behind.pop(), remember=False)

    def go_up(self):
        path, older = self.place
        if older:
            self.navigate(path)
        elif path is not None:
            home = os.path.expanduser("~")
            self.navigate(None if path in ("/", home) else os.path.dirname(path.rstrip("/")) or "/")

    def choose(self):
        dlg = Gtk.FileChooserNative(title="Choose a folder to measure", transient_for=self.get_root(),
                                    action=Gtk.FileChooserAction.SELECT_FOLDER, modal=True)

        def done(d, response):
            f = d.get_file() if response == Gtk.ResponseType.ACCEPT else None
            if f is not None and f.get_path():
                self.navigate(f.get_path())
            self._chooser = None

        dlg.connect("response", done)
        self._chooser = dlg  # GTK does not keep it
        dlg.show()

    def _open(self, item: Item):
        self.navigate(item.path, item.older)

    def _open_path(self, path: str):
        item = next((i for i in self.model.items if i.path == path), None)
        if item is not None and item.opens:
            self._open(item)

    def _name(self) -> str:
        path, older = self.place
        if path is None:
            return "This computer"
        if older:
            return "Old downloads" if os.path.basename(path) == "Downloads" else "Old items"
        if path == os.path.expanduser("~"):
            return "Home"
        if os.path.dirname(path) == "/":
            return path if path != "/" else "The system disk"
        return os.path.basename(path.rstrip("/"))

    def _show_crumbs(self):
        """This computer / Home / Projects / app: each but the last is a link."""
        clear(self.crumbs)
        (path, older), home = self.place, os.path.expanduser("~")
        steps: list[tuple[str, str | None]] = [("This computer", None)]
        if path is not None:
            if places._inside(path, home):
                steps, rest, at = steps + [("Home", home)], path[len(home):], home
            else:
                steps, rest, at = steps + [("System disk", "/")], path, ""
            for name in filter(None, rest.split("/")):
                at = f"{at}/{name}"
                steps.append((name, at))
        if older:
            steps.append((f"Older than {older} days", path))
        if len(steps) > MAX_CRUMBS:  # the levels left out are reached one by one
            steps[1:-MAX_CRUMBS + 2] = [("…", steps[-MAX_CRUMBS + 1][1])]
        for i, (name, target) in enumerate(steps):
            if i:
                self.crumbs.append(text("/", "vole-t3"))
            last = i == len(steps) - 1
            b = button(printable(name).replace("\n", " "), "quiet", lambda t=target: self.navigate(t),
                       name=f"Go to {os.path.basename(target or '')}" if name == "…" else "")
            b.get_child().set_max_width_chars(28)
            set_class(b, "vole-here", last)
            if last:
                b.set_can_target(False)
                b.set_focusable(False)
            self.crumbs.append(b)
        self.back.set_sensitive(bool(self.behind))
        self.back_icon.set_tone("" if self.behind else "disabled")
        self.fit()

    # ---- measuring -------------------------------------------------------------------
    def _outdated(self, path: str | None) -> bool:
        """Whether something was removed since this place was last measured
        anew, by itself or with a folder around it. Measuring the whole
        computer anew makes the engine forget every earlier size."""
        since = self.engine.removed_at
        return since > 0 and not any(
            when > since and (place is None or place == path or path is not None and places._inside(path, place))
            for place, when in self.measured.items())

    def _cancel(self):
        if self.job is not None:
            self.job.cancel()
            self.job = None

    def load(self, fresh: bool = False, quiet: bool = False):
        """Measure the current place. fresh ignores what was measured before,
        as is done for every place after a removal; quiet leaves the page as it
        is until the answer is there."""
        self._cancel()
        self.request += 1
        req, path = self.request, self.place[0]
        fresh = fresh or self._outdated(path)
        self.loading, self.quiet, self.started = True, quiet, time.time()
        args = self.engine.analyze_args(path, fresh)
        if path is None and (fresh or quiet):
            # The first overview gives up on a place after 30 seconds, so that
            # there is something to see; this one lets a large home finish.
            args.append("--wait")
        self.job = self.engine.fetch(args, lambda data, error: self._answered(req, fresh, data, error))
        self._show_crumbs()
        if not quiet:
            GLib.timeout_add(0 if fresh else SHOW_WORK_AFTER, self._show_work, req)

    def _answered(self, req: int, fresh: bool, data, error):
        if req != self.request:
            return  # the user has moved on
        self.job = None
        if error is not None:
            self.loading = False
            self.set_working("")
            if self.quiet and self.model is not None:  # what is on screen is still true
                for item in self.model.items:
                    item.state = "failed" if item.state == "waiting" else item.state
                self.render(keep=True)
            else:
                self._failed(str(error))
            return
        self.data = data
        path, older = self.place
        if fresh:
            self.measured[path] = self.started
        self.engine.call_async(lambda: places.read(data, path, older, fresh),
                               lambda model, problem: self._read(req, model, problem))

    def _read(self, req: int, model: Folder | None, problem):
        if req != self.request:
            return
        self.loading = False
        self.set_working("")
        if model is None:
            self._failed(str(problem))
            return
        first = self.model
        same = first is not None and not first.waiting and (first.path, first.older) == self.place
        self.model = model
        here = {i.path: i for i in model.items + model.files}
        self.picks = {p: here[p] for p in self.picks if p in here and not here[p].lock}
        slow = model.path is None and not model.fresh and any(i.state == "failed" for i in model.items)
        self.render(keep=same)
        # Once, after the plain overview: with places missing it asks again.
        if slow and not same:
            for item in model.items:
                if item.state == "failed":
                    item.state = "waiting"
            self.render(keep=True)
            self.load(quiet=True)

    def _show_work(self, req: int):
        """The page while the engine measures: what is there at once, so that
        it can be read and opened, and the sizes as soon as they are known."""
        if req != self.request or not self.loading:
            return False
        path, older = self.place
        again = self.model is not None and not self.model.waiting and (self.model.path, self.model.older) == self.place
        self.set_working("Measuring")
        self.set_headline(f"Measuring {short(self._name()) if path else 'this computer'}…",
                          "These are the sizes from before." if again else
                          "A large folder can take a few minutes the first time. Nothing is changed.")
        self.set_buttons(self.stop_btn)
        self._tell_time(req)
        if again:
            return False
        self.model = None
        self.set_body()

        def named(model, _problem):
            if req == self.request and self.loading and model is not None:
                self.model = model
                self._draw()

        self.engine.call_async(lambda: places.names(path, older), named)
        return False

    def _tell_time(self, req: int):
        if req != self.request or not self.loading:
            return False
        seconds = int(time.time() - self.started)
        self.set_status("" if seconds < 2 else
                        f"Measuring for {plural(seconds, 'second')}" if seconds < 60 else
                        f"Measuring for {plural(seconds // 60, 'minute')}")
        GLib.timeout_add(1000, self._tell_time, req)
        return False

    def stop(self):
        self._cancel()
        self.request += 1
        self.loading = False
        self.set_working("")
        if self.model is not None and not self.model.waiting:
            self.place = (self.model.path, self.model.older)
            self._show_crumbs()
            self.render(keep=True)
        elif self.behind:
            self.go_back()
        else:
            self._empty("Measuring was stopped", "Measure this place again, or choose a smaller folder.",
                        button("Choose folder…", "secondary", self.choose),
                        button("Measure again", "primary", self.load))

    def _failed(self, why: str):
        path = self.place[0]
        low = why.lower()
        name = short(self._name())
        again = button("Try again", "primary", self.load)
        up = button("Choose folder…", "secondary", self.choose)
        if path and "no such file" in low:
            self._empty(f"{name} is not there anymore", "It was moved, renamed or removed.", up, again)
        elif path and "permission denied" in low:
            self._empty(f"{name} could not be opened", "You do not have permission to look into this folder.",
                        up, again)
        elif path and "not a directory" in low:
            self._empty(f"{name} is not a folder", "Vole measures folders only.", up)
        else:
            words = why.strip().splitlines()[-1] if why.strip() else NO_REASON
            self._empty(f"{name if path else 'This computer'} could not be measured",
                        words[:1].upper() + words[1:] + ("" if words[-1] in ".!?" else "."), up, again)

    def _empty(self, headline: str, line: str, *buttons):
        self.model = None
        self.set_headline(headline, line)
        self.set_buttons(*buttons)
        self.set_body()
        self.set_status()
        self._show_crumbs()
        self._fit_tools()

    # ---- showing it --------------------------------------------------------------------
    def render(self, keep: bool = False):
        """The page for self.model; keep: the same place as before, so it
        stays where it was scrolled to."""
        at = self.scroller.get_vadjustment().get_value() if keep else 0
        focus = self.get_root().get_focus() if self.get_root() is not None else None
        lost = focus is None or any(focus is w or focus.is_ancestor(w) for w in (self.scroller, self.stop_btn))
        self._draw()
        self._words()
        if at:
            GLib.idle_add(lambda: (self.scroller.get_vadjustment().set_value(at), False)[1])
        elif lost:
            self._focus_first()

    def _focus_first(self):
        """The keyboard goes on in the new list, on the folder one came from."""
        if self.mode == "map":
            self.treemap.grab_focus()
            return
        table = self.tables.get(self._kind())
        if table is not None and table.rows and table.get_mapped():
            row = next((r for r in table.rows if r.data and self.came and places._inside(self.came, r.data.path)),
                       table.rows[0])
            row.grab_focus()

    def _words(self):
        """Headline, line and buttons for what was measured."""
        m = self.model
        size, name = human_bytes(m.total), short(self._name())
        least = "at least " if m.partial else ""
        if m.path is None:
            waiting = [i.name for i in m.items if i.state == "waiting"]
            missing = [i.name for i in m.items if i.state == "failed"]
            self.set_headline(f"{'At least ' if waiting or missing else ''}{size} measured on this computer",
                              f"{listed(waiting)} {'is' if len(waiting) == 1 else 'are'} large and still being measured." if waiting else
                              f"{listed(missing)} took too long to measure. Open "
                              f"{'it' if len(missing) == 1 else 'them'} to see what is inside."
                              if missing else
                              "Open a place to see what is inside.")
            self.set_buttons(self.again_btn, self.choose_btn)
        elif not m.items:
            if m.older:
                self.set_headline("No old downloads", f"Nothing in Downloads is older than {m.older} days.")
            elif m.partial:
                self.set_headline(f"{name} could not be read",
                                  "You do not have permission to look at what is in it.")
            else:
                self.set_headline(f"{name} is empty", "There is nothing in this folder.")
            self.set_buttons(self.folder_btn, self.again_btn)
        else:
            number, them = plural(len(m.items), "item"), "it" if len(m.items) == 1 else "them"
            if m.older:
                self.set_headline(f"{name} hold {least}{size}",
                                  f"{number} not changed for {m.older} days. Vole does not know if you still need {them}.")
            else:
                self.set_headline(
                    f"{name} holds {least}{size}",
                    f"{number}. Only an administrator can move things out of this folder." if not m.movable else
                    f"{number}. Some could not be read, so there is more in it." if m.partial else
                    f"{number}. Vole does not know if you still need {them}.")
            self.set_buttons(self.folder_btn, self.trash_btn if self.picks else self.again_btn)
        self._count()

    def _kind(self) -> str:
        """The table for what is on screen, which for a moment after leaving
        is not yet the place one goes to."""
        if self.model.path is None:
            return "places"
        return "folder" if self.model.movable else "fixed"

    def _table(self, kind: str) -> Table:
        """Tables are kept: filled again for each folder, not made anew."""
        if kind in self.tables:
            return self.tables[kind]
        share = Column("share", "Share", 176, optional=True)
        size = Column("size", "Size", 92, "end", sortable=kind in ("folder", "fixed"))
        if kind in ("places", "often"):
            cols = [Column("name", "Place" if kind == "places" else "Often large", 176),
                    Column("note", "What it holds", under=True), share, size]
        elif kind in ("files", "fixed files"):
            cols = [Column("name", "Largest files further down"), Column("note", "In folder", 324, under=True), size]
        else:
            cols = [Column("name", "Name", sortable=True), share,
                    Column("date", "Modified", 132, optional=True, sortable=True), size]
        ticks = kind in ("folder", "files")
        table = Table(cols, checks=ticks, master=kind == "folder", tint=ticks, lead=16, tail=24,
                      on_change=lambda: self._ticked(kind), on_sort=self._sorted, name=cols[0].title)
        self.tables[kind] = table
        return table

    def _draw(self):
        """The list or the map for self.model."""
        m = self.model
        self._fit_tools()
        if self.mode == "map" and not m.waiting and any(i.size for i in m.items):
            self._draw_map()
            self.set_body(self.map_box)
            return
        if not m.items and not m.waiting:
            self.set_body()
            return
        table = self._table(self._kind())
        self._fill(table)
        parts = [table]
        if m.often:
            often = self._table("often")
            often.clear()
            for item in m.often:
                self._row(often, item, {"note": item.note, "share": self._share(item)})
            parts += [often, self.note]
            self.note.set_text("These are part of the places above, so their sizes are already counted there.")
        if m.files:
            parts.append(self._table("files" if m.movable else "fixed files"))
            self._fill_files()
        self.set_body(*parts, pin=table)

    def _fill(self, table: Table):
        """The rows that match the search, sorted, and one row for the rest."""
        self.batch += 1
        m, q = self.model, self.query.casefold()
        items = [i for i in m.items if q in i.name.casefold()]
        if m.path is not None and not m.waiting:
            key, down = self.sort
            table.sort_by(key, down)
            value = {"name": lambda i: i.name.casefold(), "date": lambda i: i.modified, "size": lambda i: i.size}[key]
            known = sorted((i for i in items if value(i) is not None), key=value, reverse=down)
            items = known + [i for i in items if value(i) is None]
        table.clear()
        table.set_placeholder(f"Nothing here is called “{self.query}”." if q else "")
        self._add(table, items[:self.limit])
        self._add_rest(table, items[self.limit:])

    def _add(self, table: Table, items: list[Item]):
        for item in items:
            self._row(table, item, {"note": item.note, "share": self._share(item)} if self.model.path is None else
                      {"share": self._share(item), "date": day(item.modified)})

    def _add_rest(self, table: Table, rest: list[Item]):
        """One row for what is not listed, which lists more of it."""
        if rest:
            less = "smaller item" if self.sort == ("size", True) else "more item"
            size = sum(i.size or 0 for i in rest)
            row = table.add({"name": f"Show {plural(len(rest), less)}", "size": human_bytes(size) if size else ""},
                            on_activate=lambda: self._more(table, rest), tail=LineIcon("chevron-down", size=12))
            row.set_tone("name", "t2")

    def _fill_files(self):
        table, q = self._table("files" if self.model.movable else "fixed files"), self.query.casefold()
        table.clear()
        found = [f for f in self.model.files if q in f.name.casefold()][:MAX_FILES]
        table.set_visible(bool(found))
        for item in found:
            within = os.path.relpath(os.path.dirname(item.path), self.model.path)
            self._row(table, item, {"note": printable(within)})

    def _row(self, table: Table, item: Item, cells: dict):
        waiting = item.state == "waiting"
        size = human_bytes(item.size) if item.size is not None else "Measuring…" if waiting else "Not known"
        # Nearly every place has a corner only an administrator can read: the
        # overview says that once. Where nothing can be moved, no lock is needed.
        words = "" if self.model.path is None and item.state == "partial" else UNKNOWN.get(item.state, "")
        tag = None
        if item.lock and self.model.movable:
            tag = Lock(item.lock)
        elif words or item.link or item.again:
            tag = text(words or ("A link" if item.link else "Can be made again"), "vole-cap", "vole-t2", ellipsize="end")
            if item.again and not words:
                tag.set_tooltip_text("Build tools make this folder again when a project needs it")
        ticks = table.checks and not item.lock and not waiting
        row = table.add({"name": item.name, **cells, "size": size}, check=item.path in self.picks if ticks else None,
                        lead=LineIcon("folder" if item.is_dir else "file", tone="t3"), tag=tag, data=item,
                        tail=LineIcon("chevron-right", size=12) if item.opens else None,
                        on_activate=(lambda: self._open(item)) if item.opens else None,
                        menu=lambda: self._menu(item, ticks))
        if ticks and item.path in self.picks:
            row.set_checked(True)  # the tint comes with it
        if item.size is None:
            row.set_tone("size", "t3")

    def _share(self, item: Item) -> Gtk.Widget | str:
        if not item.size or not self.model.total:
            return ""
        part = item.size / self.model.total
        box = Gtk.Box(spacing=12)
        box.append(Meter(part, width=116))
        box.append(text(share_text(part), "vole-t2", "vole-num", xalign=1.0, width_chars=4))
        box.get_last_child().set_width_chars(4)
        return box

    def _menu(self, item: Item, ticks: bool) -> list:
        out = [("Open", lambda: self._open(item))] if item.opens else []
        out.append(("Show in the file manager",
                    lambda: open_path(item.path if item.is_dir else os.path.dirname(item.path))))
        if ticks and not self._measuring():
            out.append(("Move to Trash…", lambda: self.ask_trash([item])))
        return out

    def _draw_map(self):
        m = self.model
        seen = [i for i in m.items if i.size and not i.covered]
        whole = sum(i.size for i in seen)
        shown = [i for i in seen[:MAX_TILES] if i.size >= whole * SMALLEST_TILE]
        tiles = [Tile(i.name, i.size, human_bytes(i.size), "folder" if i.is_dir else "file", i.path,
                      m.movable and not i.lock) for i in shown]
        rest = seen[len(shown):]
        if rest:
            size = sum(i.size for i in rest)
            tiles.append(Tile(plural(len(rest), "smaller item"), size, human_bytes(size), ""))
        self.treemap.set_tiles(tiles, self.picks, f"{self._name()} as a map, largest first")
        away = len([i for i in m.items if i.size is None])
        self.map_note.set_text(" ".join(filter(None, (
            "Click a folder to open it." if any(i.opens for i in shown) else "",
            "Click a file, or Ctrl+click a folder, to select it." if any(t.ticks for t in tiles) else "",
            f"{plural(away, 'item')} could not be measured and {'is' if away == 1 else 'are'} not on the map."
            if away else ""))))

    # ---- search, order, view -----------------------------------------------------------------
    def _measuring(self) -> bool:
        """The page says so and offers Stop; a quiet measurement does not count."""
        return self.loading and not self.quiet

    def _leaving(self) -> bool:
        """The rows on screen are of the place before: their order and search
        must not be carried over to the next one."""
        return self.model is None or (self.model.path, self.model.older) != self.place

    def _fit_tools(self):
        """What the tool row offers follows what there is to look at."""
        m = self.model
        some = m is not None and bool(m.items)
        self.switch.set_visible(some and not m.waiting)
        self.search.set_visible(some and m.path is not None and self.mode == "list")
        self.fit()

    def _search(self, query: str):
        if query != self.query and not self._leaving():
            self.query, self.limit = query, FIRST_ROWS
            self._refill()

    def _sorted(self, key: str, down: bool):
        if (key, down) != self.sort and not self._leaving():
            self.sort, self.limit = (key, down), FIRST_ROWS
            self._refill()

    def _more(self, table: Table, rest: list[Item]):
        """More rows in place of the one that was clicked, a few at a time: the
        ones that are there stay, and the window stays usable."""
        if self._leaving():
            return
        self.limit += MORE_ROWS
        self.batch += 1
        here, focused = self.batch, table.rows[-1].has_focus()
        table.remove_row(table.rows[-1])
        self._add(table, rest[:BATCH])
        if focused:
            table.rows[-len(rest[:BATCH])].grab_focus()
        coming = iter(range(BATCH, min(len(rest), MORE_ROWS), BATCH))

        def step():
            if here != self.batch or self._leaving():
                return False  # the list was made anew, or is another one
            at = next(coming, None)
            if at is None:
                self._add_rest(table, rest[MORE_ROWS:])
                return False
            self._add(table, rest[at:min(at + BATCH, MORE_ROWS)])
            return True

        GLib.idle_add(step)

    def _refill(self):
        self._fill(self._table(self._kind()))
        if self.model.files:
            self._fill_files()
        self._count()

    def _show_as(self, view: str):
        self.mode = view
        if self.model is not None:
            self._draw()

    # ---- choosing ----------------------------------------------------------------------------
    def _ticked(self, kind: str):
        for row in self.tables[kind].choices():
            if row.checked:
                self.picks[row.data.path] = row.data
            else:
                self.picks.pop(row.data.path, None)
        self._count()

    def _tick_path(self, path: str):
        if self._measuring():
            return
        if self.picks.pop(path, None) is None:
            self.picks[path] = next(i for i in self.model.items if i.path == path)
        self.treemap.set_picked(self.picks)
        self._count()

    def chosen(self) -> list[Item]:
        """What is ticked, largest first; nothing twice when it lies in a
        folder that is ticked too."""
        return places._largest_first(places.alone(list(self.picks.values())))

    def _count(self):
        """The button and the status line follow the ticks. While the page
        measures they stay Stop and the time; render() counts after that."""
        if self._measuring():
            return
        m, items = self.model, self.chosen()
        self.trash_btn.set_label("Moving to Trash…" if self.moving else
                                 f"Move {plural(len(items), 'item')} to Trash…")
        self.trash_btn.set_sensitive(not self.moving)
        if m.items and m.path is not None:
            wanted = self.trash_btn if items or self.moving else self.again_btn
            if wanted.get_parent() is not self.buttons:
                self.set_buttons(self.folder_btn, wanted)
        left = ""
        if items:
            left = (f"{plural(len(items), 'item')} selected, {self._sum(items)}. "
                    f"You can restore {'it' if len(items) == 1 else 'them'} from the Trash.")
            q = self.query.casefold()
            hidden = sum(q not in i.name.casefold() for i in items)
            if hidden:
                left = f"{plural(len(items), 'item')} selected, {self._sum(items)}, {hidden:,} hidden by the search."
        elif m.count:
            left = plural(m.count, "file") + ("" if display_path(m.path or "~") == "~" else f" in {display_path(m.path)}")
        elif m.path:
            left = display_path(m.path)
        elif any(i.state == "partial" for i in m.items):
            left = "Without folders you have no permission to read"
        if m.fresh:
            when = self._stamp[1] if self._stamp and self._stamp[0] == "Measured" else self.started
            self.set_status(left)
            self.set_stamp("Measured", when)
        else:
            # The engine does not say how old a size is, only how old at most.
            self.set_status(left, "Some sizes can be up to 7 days old")
        self.fit()

    @staticmethod
    def _sum(items: list[Item]) -> str:
        known = sum(i.size or 0 for i in items)
        if all(i.size is None for i in items):
            return "size not known"
        return ("at least " if any(i.size is None or i.state == "partial" for i in items) else "") + human_bytes(known)

    # ---- moving to the Trash -------------------------------------------------------------------
    def ask_trash(self, items: list[Item] | None = None):
        items = items or self.chosen()
        if not items or self.moving or self._measuring():
            return
        one, size = len(items) == 1, self._sum(items)
        said = "You can restore it from the Trash. " if one else "You can restore them from the Trash. "
        said += "The space is free once you empty the Trash."
        home = os.path.expanduser("~")
        inside = [os.path.relpath(i.path, home) for i in items if places._inside(i.path, home)]
        if any(p.startswith((".config/", ".local/", ".var/")) for p in inside):
            said = ("Some of this belongs to your apps, which start without their settings or data if it is gone. "
                    if not one else "This belongs to an app, which starts without its settings or data if it is gone. "
                    ) + said
        rows = [(self._called(i), human_bytes(i.size) if i.size is not None else "Not known") for i in items]
        rest = (plural(len(rows) - 3, "more item"), self._sum(items[3:])) if len(rows) > 4 else None
        confirm(self.get_root(), f"Move “{short(items[0].name, 32)}” to the Trash?" if one else
                f"Move {len(items):,} items to the Trash?", said,
                "Move to Trash", lambda: self.trash(items), destructive=False,
                items=rows[:3] if rest else rows if not one or rows[0][0] != printable(items[0].name) else
                [("Size", size)], rest=rest)

    def _called(self, item: Item) -> str:
        """An item's name; for one further down its way from this folder, as
        many files there have the same name. A long one keeps both ends."""
        name = printable(item.name)
        if self.model.path is not None and os.path.dirname(item.path) != self.model.path.rstrip("/"):
            name = printable(os.path.relpath(item.path, self.model.path))
            if len(name) > 48:
                name = name[:18] + "…" + name[-29:]
        return name

    def trash(self, items: list[Item]):
        self._cancel()  # what it finds would be out of date
        self.request += 1
        self.moving, self.loading = True, False
        self.set_notice(None)
        self._count()
        paths, req, place = [i.path for i in items], self.request, self.place[0]

        def look(moved: list[str], errors: list[str]):
            gone = {p for p in paths if not os.path.lexists(p)}
            return len(moved), errors, gone, places.holds_trash(place, gone)

        def moved(done: list[str], errors: list[str]):
            self.engine.call_async(lambda: look(done, errors),
                                   lambda result, error: self._trashed(req, items, result, error))

        # A job of the engine from this moment on, so that closing the window stops it.
        self.engine.trash(paths, moved)

    def _trashed(self, req: int, items: list[Item], result, error):
        self.moving = False
        moved, errors, gone, inside = result or (0, [str(error)], set(), False)
        left = [i for i in items if i.path not in gone]
        if moved:
            done = [i for i in items if i.path in gone]
            what = f"“{short(done[0].name)}”" if moved == 1 and len(done) == 1 else plural(moved, "item")
            toast(self, f"{what} moved to the Trash, {self._sum(done)}")
        if left:
            why = " ".join(dict.fromkeys(places.reason(e) for e in errors)) or "Vole could not find out why."
            self.set_notice(Notice(f"“{short(left[0].name)}” was not moved." if len(left) == 1 else
                                   f"{len(left):,} items were not moved.", why))
        self.picks = {p: i for p, i in self.picks.items() if p not in gone}
        if req != self.request or self.model is None:
            return
        if gone:
            places.without(self.model, gone)
        self.render(keep=True)
        if gone and inside:
            # The Trash is in this folder, so nothing left it: the engine knows
            # the sizes now. It has everything else from before.
            self.load(quiet=True)
