# Vole GUI - progress as a list completing itself, and the receipt after it.
#
#   Ledger    a segmented bar, "5 of 11 areas checked", and one row per area:
#             waiting, being worked on, or finished with what was found
#   Receipt   the same rows after the work: what was removed, skipped, failed,
#             and a total
#
# Every number shown is one the caller got from the engine. When the number of
# areas is not known there is no bar and no fraction; nothing here estimates.

from __future__ import annotations

from gi.repository import GLib, Gtk

from . import theme
from .widgets import Column, ItemRow, Table, V, button, describe, loosely, rounded, set_class, text

EASE = 0.15  # seconds a fill takes


class SegmentBar(Gtk.DrawingArea):
    """One segment per area, 6 high. set(done) may be a fraction of an area
    ("2.4 of 11"). It never moves backwards within a run."""

    def __init__(self, total: int = 0):
        super().__init__(hexpand=True)
        self.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self.set_content_height(6)
        self.total, self.value = total, 0.0
        self._shown, self._from, self._since, self._tick = 0.0, 0.0, 0, 0
        self.set_draw_func(loosely(self._draw))
        theme.watch(self)

    def reset(self, total: int):
        self.total, self.value, self._shown = total, 0.0, 0.0
        self.queue_draw()

    def set(self, done: float):
        done = min(float(self.total), float(done))
        if done <= self.value:
            return
        self.value = done
        clock = self.get_frame_clock()
        if clock is None or not self.get_mapped() or theme.reduced_motion():
            self._shown = done
            self.queue_draw()
            return
        self._from, self._since = self._shown, clock.get_frame_time()
        if not self._tick:
            self._tick = self.add_tick_callback(self._ease)

    def _ease(self, _w, clock):
        t = (clock.get_frame_time() - self._since) / 1e6 / EASE
        self._shown = self.value if t >= 1 else self._from + (self.value - self._from) * (1 - (1 - t) ** 2)
        self.queue_draw()
        if t >= 1:
            self._tick = 0
        return t < 1

    def _draw(self, _area, cr, w, h):
        if self.total <= 0:
            return
        gap = 2 if w / self.total >= 8 else 0  # very many areas: one plain bar
        size = (w - gap * (self.total - 1)) / self.total
        rounded(cr, 0, 0, w, h, 2)
        cr.clip()
        track, fill = theme.rgba("track"), theme.rgba("acc")
        for i in range(self.total):
            # Whole pixels, so that gaps are equally sharp.
            x, end = round(i * (size + gap)), round(i * (size + gap) + size)
            cr.set_source_rgba(*track)
            cr.rectangle(x, 0, end - x, h)
            cr.fill()
            part = max(0.0, min(1.0, self._shown - i))
            if part > 0:
                cr.set_source_rgba(*fill)
                cr.rectangle(x, 0, (end - x) * part, h)
                cr.fill()


class Ledger(Gtk.Box):
    """Progress of a scan or a removal.

        ledger = Ledger()                       # or Ledger(("Area", "Result", "Removed"), done="finished")
        page.set_body(ledger, pin=ledger)
        ledger.begin(["Browsers", "Trash", ...])   # None when not known
        ledger.start("Browsers")
        ledger.say("Checking Firefox")
        ledger.found("1.17 GB")                    # so far, for the current area
        ledger.finish("Browsers", "Firefox, Chromium", "1.17 GB")
        ledger.end()                               # or stop(), fail("reason")

    on_progress(done, total) is called after each area; total is 0 when it is
    not known. Page.set_working() is made for it.
    """

    def __init__(self, columns: tuple[str, str, str] = ("Area", "Found", "Size"), noun: str = "area",
                 done: str = "checked", work: str = "Checking", nothing: str = "Nothing found", on_progress=None):
        super().__init__(orientation=V)
        self.noun, self.done_word, self.work, self.nothing = noun, done, work, nothing
        self.on_progress = on_progress
        self.total, self.current, self._scrolled = 0, "", 0.0
        self.state: dict[str, str] = {}
        self.head = Gtk.Box(orientation=V)
        self.bar = SegmentBar()
        self.bar.set_margin_bottom(8)
        self.head.append(self.bar)
        self.caption = text("", "vole-cap", "vole-t2", "vole-num")
        self.caption.set_margin_bottom(12)
        self.head.append(self.caption)
        self.append(self.head)
        first, middle, last = columns
        self.table = Table([Column("name", first, 184), Column("text", middle, under=True),
                            Column("size", last, 100, "end")], lead=16, name="Progress")
        self.append(self.table)
        self.rows: dict[str, ItemRow] = {}

    def take_head(self) -> Gtk.Widget:
        """The bar, its caption and the column titles, to be kept in place."""
        if self.head.get_parent() is self:
            self.remove(self.head)
            self.head.append(self.table.take_head())
        return self.head

    # ---- one run -----------------------------------------------------------
    def begin(self, areas: list[str] | None = None):
        """All areas appear at once, waiting. None: they are added as they
        start, without a bar."""
        self.table.clear()
        self.rows, self.state, self.current, self._scrolled = {}, {}, "", 0.0
        self.total = len(areas or [])
        self.bar.reset(self.total)
        self.bar.set_visible(self.total > 0)
        for name in areas or []:
            self._add(name)
        self._progress()

    def _add(self, name: str) -> ItemRow:
        row = self.table.add({"name": name, "text": "", "size": "Waiting"}, mark="none")
        row.add_css_class("waiting")
        self.rows[name], self.state[name] = row, "waiting"
        return row

    @property
    def done(self) -> int:
        """Areas that were gone through to the end."""
        return sum(1 for s in self.state.values() if s not in ("waiting", "working", "broken"))

    def start(self, name: str):
        """Work on this area begins; one still open is finished as it is."""
        if self.current and self.current != name:
            self.finish(self.current)
        if name not in self.rows:  # announced late: the plan was not complete
            self._add(name)
            if self.total:
                self.total += 1
                value = self.bar.value
                self.bar.reset(self.total)
                self.bar.value = self.bar._shown = value
        self.current = name
        self._show(name, "working", "ring")
        self.rows[name].set(text="", size="")
        self._progress()
        GLib.idle_add(self._follow)

    def _follow(self):
        """In a low window, scroll to the area being worked on, unless the
        user has scrolled somewhere else."""
        row, scroller = self.rows.get(self.current), self.get_ancestor(Gtk.ScrolledWindow)
        if row is None or scroller is None or not row.get_mapped():
            return False
        slide = scroller.get_vadjustment()
        if slide.get_value() != self._scrolled:
            return False
        spot = row.translate_coordinates(scroller, 0, 0)
        below = spot[1] + 2 * row.get_height() - slide.get_page_size() if spot else 0
        if below > 0:
            slide.set_value(slide.get_value() + below)
            self._scrolled = slide.get_value()
        return False

    def say(self, activity: str):
        """What is being looked at in the current area: "Checking pip cache"."""
        if self.current:
            self.rows[self.current].set(text=activity)

    def found(self, size: str, name: str = ""):
        """The size of an area so far."""
        name = name or self.current
        if name in self.rows:
            self.rows[name].set(size=size)

    def part(self, fraction: float):
        """How much of the current area is done, if the caller really knows
        (rows finished of rows ticked)."""
        self.bar.set(self.done + max(0.0, min(1.0, fraction)))

    def finish(self, name: str = "", words: str = "", size: str = "", state: str = "done"):
        """An area is finished: state done, skipped or failed (words: why).
        Without words and size it says that nothing was found."""
        name = name or self.current
        if name not in self.rows:
            return
        row = self.rows[name]
        size = size or str(row.values.get("size") or "")
        if size == "Waiting":
            size = ""
        self._show(name, state, {"done": "check", "skipped": "dash", "failed": "cross"}[state])
        row.set(text=words or ("" if size else self.nothing), size=size)
        if name == self.current:
            self.current = ""
        self._progress()

    def pause(self):
        """The current area waits again: others come before the rest of it."""
        if self.current:
            row = self.rows[self.current]
            self._show(self.current, "waiting", "none")
            set_class(row, "waiting", True)
            row.set(text="")
            self.current = ""

    def end(self):
        """The run is over: whatever was not reached says so."""
        if self.current:
            self.finish(self.current)
        self._leave("Not " + self.done_word)

    def stop(self, words: str = "Stopped"):
        """The user stopped it. What is finished stays as it is."""
        if self.current:
            self._break(words, "dash")
        self._leave("Not " + self.done_word)

    def fail(self, reason: str):
        """The run broke off in the current area."""
        if self.current:
            self._break(reason, "cross")
        self._leave("Not " + self.done_word)

    def _break(self, words: str, mark: str):
        """The current area was not gone through to the end: not counted."""
        self._show(self.current, "broken", mark)
        self.rows[self.current].set(text=words)
        self.current = ""
        self._progress()

    def _leave(self, words: str):
        for name, state in self.state.items():
            if state == "waiting":
                self.rows[name].set(size=words)

    def _show(self, name: str, state: str, mark: str):
        self.state[name] = state
        row = self.rows[name]
        set_class(row, "waiting", False)
        set_class(row, "working", state == "working")
        row.mark.set_kind(mark)

    def _progress(self):
        done = self.done
        self.bar.set(done)
        many = self.noun if (self.total or done) == 1 else self.noun + "s"
        if self.total:
            words = f"{done} of {self.total} {many} {self.done_word}"
        elif self.current:
            words = f"{self.work} {self.current}" + (f", {done} {many} done" if done else "")
        else:
            words = f"{done} {many} {self.done_word}" if done else ""
        self.caption.set_text(words)
        describe(self.caption, words)
        if self.on_progress is not None:
            self.on_progress(done, self.total)


class Receipt(Gtk.Box):
    """What a removal did, one row per area.

        receipt = Receipt()
        receipt.add("Developer tools", "5 items removed", "4.07 GB")
        receipt.add("Browsers", "Firefox is open", state="skipped")
        receipt.add("Trash", "Permission denied", state="failed", retry=self.again)
        receipt.total("13 items removed", "7.41 GB")
        page.set_body(receipt, pin=receipt)
    """

    def __init__(self, columns: tuple[str, str, str] = ("Area", "Result", "Removed")):
        super().__init__(orientation=V)
        first, middle, last = columns
        self.table = Table([Column("name", first, 184), Column("text", middle, under=True),
                            Column("size", last, 100, "end")], lead=16, name="Result")
        self.append(self.table)

    def take_head(self) -> Gtk.Widget:
        return self.table.take_head()

    def add(self, name: str, words: str, size: str = "", state: str = "done", retry=None, **kw) -> ItemRow:
        """state: done (tick), skipped (dash), failed (red cross); words say
        what happened or why not. retry adds "Try again"."""
        tag = button("Try again", "secondary", retry, small=True, name=f"Try {name} again") if retry else None
        return self.table.add({"name": name, "text": words, "size": size}, tag=tag,
                              mark={"done": "check", "skipped": "dash", "failed": "cross"}[state], **kw)

    def total(self, words: str, size: str) -> ItemRow:
        row = self.table.add({"name": "Total", "text": words, "size": size}, strong=True)
        row.ruled = True
        self.table.list.invalidate_headers()
        return row
