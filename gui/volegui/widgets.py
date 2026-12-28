# Vole GUI - the building blocks every page is made of.
#
#   Page            band (headline, one line, buttons), tool row, notice, body,
#                   status line
#   Table           columns, GroupRow, ItemRow: ticks with three states, rows
#                   that open, sorting, filtering, a narrow layout
#   Notice, Lock, Segmented, SearchField, Meter, Sparkline
#   Sheet, ConfirmDialog   small windows
#   Mark, LineIcon, BrandMark   the drawn glyphs
#
# The progress list and the receipt are in ledger.py. Nothing here knows about
# the engine. gui/README.md lists the whole interface; gui/tests/gallery.py
# shows every widget in use.

from __future__ import annotations

import math
import time
import weakref

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import theme  # noqa: E402

H, V = Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL
NBSP = "\u00a0"
ENTER = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter)


# ---- text and buttons --------------------------------------------------------
def printable(s) -> str:
    """Any string as something GTK can show: file names may hold bytes that
    are not UTF-8 (kept as surrogates elsewhere) and control characters."""
    s = str(s or "").encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return "".join("\ufffd" if ord(c) < 32 and c != "\n" else c for c in s)


def _full_text(label, _x, _y, _keyboard, tip) -> bool:
    """A shortened label tells the rest when pointed at."""
    if not label.get_layout().is_ellipsized():
        return False
    tip.set_text(label.get_text())
    return True


def text(s: str = "", *css: str, xalign: float = 0.0, wrap: bool = False, lines: int = 0,
         selectable: bool = False, ellipsize: str = "", width_chars: int = 0) -> Gtk.Label:
    """A label. Plain text always: nothing is parsed as markup. Classes:
    vole-t1/t2/t3 (tone), vole-cap (caption), vole-b (semibold), vole-num
    (tabular figures), vole-mono, vole-warn, vole-redtx."""
    lb = Gtk.Label(xalign=xalign)
    lb.set_text(printable(s))
    for c in css:
        lb.add_css_class(c)
    if wrap:
        lb.set_wrap(True)
        lb.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        lb.add_css_class("vole-wrap")
        if lines:
            lb.set_lines(lines)
            lb.set_ellipsize(Pango.EllipsizeMode.END)
    elif ellipsize:
        lb.set_ellipsize({"end": Pango.EllipsizeMode.END, "middle": Pango.EllipsizeMode.MIDDLE,
                          "start": Pango.EllipsizeMode.START}[ellipsize])
        lb.set_has_tooltip(True)
        lb.connect("query-tooltip", _full_text)
    if width_chars:
        lb.set_max_width_chars(width_chars)
    if selectable:
        lb.set_selectable(True)
        # GTK selects the whole text when the label gets the focus, which
        # looks like something was chosen.
        lb.connect("notify::has-focus", lambda *_: GLib.idle_add(lambda: (lb.select_region(0, 0), False)[1]))
    return lb


def button(label: str, kind: str = "secondary", on_click=None, tooltip: str = "", small: bool = False,
           name: str = "") -> Gtk.Button:
    """kind: primary (the page's one main action), secondary, destructive (the
    final dialog only), link and quiet (words inside a row). `name` is what a
    screen reader says when the label alone is not enough ("Always keep pip
    cache" for a button that reads "Always keep")."""
    b = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    if kind == "quiet":  # folder names in a breadcrumb give way before the page does
        lb = b.get_child()
        lb.set_ellipsize(Pango.EllipsizeMode.END)
        lb.set_has_tooltip(True)
        lb.connect("query-tooltip", _full_text)
    if kind in ("primary", "secondary", "destructive"):
        b.add_css_class("vole-btn")
        if small:
            b.add_css_class("vole-small-btn")
    b.add_css_class(f"vole-{kind}")
    if tooltip:
        b.set_tooltip_text(tooltip)
    if name:
        describe(b, name)
    if on_click is not None:
        b.connect("clicked", lambda *_: on_click())
    return b


def describe(widget: Gtk.Widget, name: str):
    """The accessible name: without one a screen reader says the class name."""
    widget.update_property([Gtk.AccessibleProperty.LABEL], [printable(name)])


def loosely(method):
    """A callback that does not keep its object alive. GTK holds a callback for
    as long as the widget it was given to lives; when that widget is a part of
    the object, neither would ever go, as Python's collector does not see a
    cycle through GTK. A table that leaves its page must be freed with its rows."""
    ref = weakref.WeakMethod(method)

    def call(*args):
        fn = ref()
        return fn(*args) if fn is not None else None

    return call


def clear(box: Gtk.Widget):
    child = box.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def set_class(widget: Gtk.Widget, name: str, on: bool):
    (widget.add_css_class if on else widget.remove_css_class)(name)


# ---- drawn glyphs ------------------------------------------------------------
# On a 16-unit grid. p: open line, z: closed line, r: rounded box (x, y, w, h,
# radius), c: circle (x, y, radius), a: arc (x, y, radius, from, to in quarter
# turns), d: dot.
ICONS = {
    "clean": (("p", (8, 1.6), (8, 6.2)), ("r", 4.2, 6.2, 7.6, 2.9, 0.7),
              ("p", (4.2, 9.1), (3, 14.3), (13, 14.3), (11.8, 9.1)),
              ("p", (6.4, 14.3), (6.8, 12)), ("p", (9.6, 14.3), (9.2, 12))),
    "apps": (("r", 2, 2, 4.9, 4.9, 1), ("r", 9.1, 2, 4.9, 4.9, 1), ("r", 2, 9.1, 4.9, 4.9, 1),
             ("r", 9.1, 9.1, 4.9, 4.9, 1)),
    "purge": (("z", (8, 1.7), (13.7, 4.7), (13.7, 11.3), (8, 14.3), (2.3, 11.3), (2.3, 4.7)),
              ("p", (2.5, 4.8), (8, 7.7), (13.5, 4.8)), ("p", (8, 7.7), (8, 14.1))),
    "status": (("p", (1.5, 8.5), (4.2, 8.5), (6.2, 3), (9.7, 13), (11.7, 8.5), (14.5, 8.5)),),
    "analyze": (("p", (2, 3.5), (14, 3.5)), ("p", (2, 8), (9.5, 8)), ("p", (2, 12.5), (6, 12.5))),
    "optimize": (("p", (1.9, 4), (3.1, 5.2), (5.3, 2.8)), ("p", (1.9, 11), (3.1, 12.2), (5.3, 9.8)),
                 ("p", (8, 4), (14, 4)), ("p", (8, 11.2), (14, 11.2))),
    "history": (("c", 8, 8, 6.2), ("p", (8, 4.5), (8, 8), (10.4, 9.5))),
    "prefs": (("p", (2.2, 5), (7.4, 5)), ("p", (11.8, 5), (13.8, 5)), ("c", 9.6, 5, 2.0),
              ("p", (2.2, 11), (4.2, 11)), ("p", (8.6, 11), (13.8, 11)), ("c", 6.4, 11, 2.0)),
    "menu": (("p", (2.5, 4.5), (13.5, 4.5)), ("p", (2.5, 8), (13.5, 8)), ("p", (2.5, 11.5), (13.5, 11.5))),
    "more": (("d", 3.4, 8, 1.15), ("d", 8, 8, 1.15), ("d", 12.6, 8, 1.15)),
    "check": (("p", (3.2, 8.3), (6.2, 11.3), (12.8, 4.6)),),
    "dash": (("p", (4, 8), (12, 8)),),
    "cross": (("p", (4.2, 4.2), (11.8, 11.8)), ("p", (11.8, 4.2), (4.2, 11.8))),
    "ring": (("c", 8, 8, 4.4),),
    "chevron-right": (("p", (6, 3.5), (10.5, 8), (6, 12.5)),),
    "chevron-left": (("p", (10, 3.5), (5.5, 8), (10, 12.5)),),
    "chevron-down": (("p", (3.5, 6), (8, 10.5), (12.5, 6)),),
    "chevron-up": (("p", (3.5, 10.5), (8, 6), (12.5, 10.5)),),
    "sort-down": (("p", (5.2, 6.7), (8, 9.5), (10.8, 6.7)),),
    "sort-up": (("p", (5.2, 9.5), (8, 6.7), (10.8, 9.5)),),
    "lock": (("r", 3, 7, 10, 7, 1.2), ("p", (5.2, 7), (5.2, 4.7)), ("a", 8, 4.7, 2.8, 2, 4),
             ("p", (10.8, 4.7), (10.8, 7))),
    "warn": (("z", (8, 2), (14.7, 13.7), (1.3, 13.7)), ("p", (8, 6.3), (8, 9.7)), ("d", 8, 11.7, 0.85)),
    "folder": (("p", (1.7, 12.3), (1.7, 3.7), (2.5, 2.8), (5.9, 2.8), (7.4, 4.5), (13.4, 4.5), (14.3, 5.4),
                (14.3, 12.4), (13.4, 13.3), (2.6, 13.3), (1.7, 12.3)),),
    "file": (("z", (3.5, 1.7), (9.2, 1.7), (12.5, 5), (12.5, 14.3), (3.5, 14.3)),
             ("p", (9, 1.9), (9, 5.2), (12.3, 5.2))),
}


class LineIcon(Gtk.DrawingArea):
    """A line icon. Without a tone it takes the text color of where it stands,
    so it follows hover, selection and disabled states by itself."""

    def __init__(self, name: str, tone: str = "", size: int = 16, stroke: float = 1.4):
        super().__init__(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.name, self.tone, self.stroke = name, tone, stroke
        self.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self.set_content_width(theme.px(size))
        self.set_content_height(theme.px(size))
        self.set_draw_func(lambda area, *a: area._draw(area, *a))
        theme.watch(self)

    def set_tone(self, tone: str):
        if tone != self.tone:
            self.tone = tone
            self.queue_draw()

    def set_icon(self, name: str):
        if name != self.name:
            self.name = name
            self.queue_draw()

    def _draw(self, _area, cr, w, h):
        if self.tone:
            cr.set_source_rgba(*theme.rgba(self.tone))
        else:
            c = self.get_style_context().get_color()
            cr.set_source_rgba(c.red, c.green, c.blue, c.alpha)
        draw_icon(cr, self.name, w, h, self.stroke)


def draw_icon(cr, name: str, w: float, h: float, stroke: float = 1.4):
    k = min(w, h) / 16.0
    cr.save()
    cr.translate((w - 16 * k) / 2, (h - 16 * k) / 2)
    cr.scale(k, k)
    cr.set_line_width(stroke)
    cr.set_line_cap(1)
    cr.set_line_join(1)
    for kind, *a in ICONS.get(name, ()):
        cr.new_path()
        if kind in ("p", "z"):
            for i, point in enumerate(a):
                (cr.line_to if i else cr.move_to)(*point)
            if kind == "z":
                cr.close_path()
            cr.stroke()
        elif kind == "r":
            rounded(cr, *a)
            cr.stroke()
        elif kind == "d":
            cr.arc(a[0], a[1], a[2], 0, 2 * math.pi)
            cr.fill()
        else:
            begin, end = (a[3], a[4]) if kind == "a" else (0, 4)
            cr.arc(a[0], a[1], a[2], begin * math.pi / 2, end * math.pi / 2)
            cr.stroke()
    cr.restore()


def rounded(cr, x, y, w, h, r):
    """A rounded box as the current path."""
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class Mark(LineIcon):
    """What happened to a row: check (done), ring (working on it), dash
    (skipped), cross (failed), warn, or none. Always beside words."""

    KINDS = {"check": ("check", "t2"), "ring": ("ring", "acc"), "dash": ("dash", "t2"),
             "cross": ("cross", "redtx"), "warn": ("warn", "warn"), "none": ("", "t2")}

    def __init__(self, kind: str = "check", size: int = 16):
        name, tone = self.KINDS[kind]
        super().__init__(name, tone, size, 2.0 if name == "ring" else 1.7)
        self.kind = kind

    def set_kind(self, kind: str):
        self.kind = kind
        self.name, self.tone = self.KINDS[kind]
        self.stroke = 2.0 if self.name == "ring" else 1.7
        self.queue_draw()


class BrandMark(Gtk.DrawingArea):
    """design/vole-mark.svg: a V whose right arm is cut, the tip pale."""

    TILE, WHITE, TIP = (0x1D, 0x4F, 0x91), (0xFF, 0xFF, 0xFF), (0x9D, 0xBD, 0xE6)
    ARMS = ((8, 10.5), (18.6, 10.5), (23.9, 24.5), (26.6, 17.5), (37.2, 17.5), (29, 39.2), (19.4, 39.2))
    CUT = ((29.2, 10.5), (40, 10.5), (38.3, 15.1), (27.4, 15.1))

    def __init__(self, size: int = 22):
        super().__init__(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self.set_content_width(size)
        self.set_content_height(size)
        self.set_draw_func(lambda area, *a: area._draw(area, *a))
        theme.watch(self)

    def _draw(self, _area, cr, w, h):
        k = min(w, h) / 48.0
        cr.translate((w - 48 * k) / 2, (h - 48 * k) / 2)
        cr.scale(k, k)
        rounded(cr, 0, 0, 48, 48, 10)
        cr.set_source_rgb(*(c / 255 for c in self.TILE))
        cr.fill()
        if theme.is_dark():  # the tile needs an edge on a dark sidebar
            inset = 0.5 / k
            rounded(cr, inset, inset, 48 - 2 * inset, 48 - 2 * inset, 10 - inset)
            cr.set_source_rgba(1, 1, 1, 0.16)
            cr.set_line_width(1 / k)
            cr.stroke()
        for shape, color in ((self.ARMS, self.WHITE), (self.CUT, self.TIP)):
            for i, point in enumerate(shape):
                (cr.line_to if i else cr.move_to)(*point)
            cr.close_path()
            cr.set_source_rgb(*(c / 255 for c in color))
            cr.fill()


# ---- layout helpers ------------------------------------------------------------
class Sensor(Gtk.DrawingArea):
    """Tells its size. GTK 4.6 has no breakpoints; this draws nothing and
    calls fn(width, height) after the layout pass in which its size changed."""

    def __init__(self, fn):
        super().__init__(can_target=False)
        self.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self._fn, self._queued, self.size = fn, False, (0, 0)
        self.connect("resize", self._resized)

    def _resized(self, _area, w, h):
        self.size = (w, h)
        if not self._queued:
            self._queued = True
            GLib.idle_add(self._tell, priority=GLib.PRIORITY_HIGH_IDLE)

    def _tell(self):
        self._queued = False
        self._fn(*self.size)
        return False


class _CapLayout(Gtk.LayoutManager):
    """One child, at most theme.WIDTH wide, at the left. The child's smallest
    width is not passed on: a page being narrowed must be able to get narrow
    before its table has switched to the narrow layout."""

    def do_get_request_mode(self, _widget):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    @staticmethod
    def _width(child, width):
        limit = theme.WIDTH + 2 * theme.MARGIN
        return max(min(width, limit), child.measure(H, -1)[0])

    def do_measure(self, widget, orientation, for_size):
        child = widget.get_first_child()
        if child is None:
            return 0, 0, -1, -1
        if orientation == H:
            low, natural = child.measure(H, -1)[:2]
            return min(low, 1), natural, -1, -1
        # Asked for no width in particular, answer for the widest: GTK expects
        # that no width needs less height than this.
        low, natural = child.measure(V, self._width(child, for_size if for_size >= 0 else 1 << 20))[:2]
        return low, natural, -1, -1

    def do_allocate(self, widget, width, height, _baseline):
        child = widget.get_first_child()
        if child is not None:
            child.allocate(self._width(child, width), height, -1, None)


def capped(child: Gtk.Widget) -> Gtk.Widget:
    """Hold a page part to the width band and table share, with its margins."""
    child.set_margin_start(theme.MARGIN)
    child.set_margin_end(theme.MARGIN)
    box = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
    box.set_layout_manager(_CapLayout())
    box.append(child)
    return box


# ---- table ---------------------------------------------------------------------
class Column:
    """One column of a Table.

    width      in pixels at normal text size; 0 takes what is left (one column)
    align      "start" or "end" (numbers)
    under      in the narrow layout the text moves beneath the first column
    optional   in the narrow layout the column is hidden
    sortable   the header is a button
    tight      the width in the narrow layout, when that is another one
    """

    def __init__(self, key: str, title: str = "", width: int = 0, align: str = "start", under: bool = False,
                 optional: bool = False, sortable: bool = False, tone: str = "", tight: int = 0):
        self.key, self.title, self.width, self.align = key, title, width, align
        self.under, self.optional, self.sortable = under, optional, sortable
        self.tone, self.tight = tone, tight or width

    def room(self, compact: bool) -> int:
        """Its width in pixels in this layout."""
        return theme.px(self.tight if compact else self.width)


CHEVRON, CHECK, GAP, INDENT = 20, 18, 12, 28  # at normal text size


class ItemRow(Gtk.ListBoxRow):
    """One line of a Table. Made by Table.add() or GroupRow.add(), never
    directly. Attributes a page may use: data (whatever it passed), group,
    checked, is_open, said (words only a screen reader needs, for a state that
    a widget in a cell shows)."""

    said = ""

    def __init__(self, table: "Table", values: dict, *, check: bool | None = None, lead: Gtk.Widget | None = None,
                 mark: str | None = None, tail: Gtk.Widget | None = None, tag: Gtk.Widget | None = None,
                 detail=None, menu=None, on_activate=None, sort: dict | None = None,
                 data=None, group: "GroupRow | None" = None, strong: bool = False, tooltip: str = "",
                 enabled: bool = True):
        super().__init__(selectable=False)
        self._table = weakref.ref(table)  # see loosely()
        self.group, self.data = group, data
        self.sort_values, self.on_activate, self.menu, self.detail = sort or {}, on_activate, menu, detail
        self.is_open, self.position = False, 0
        self.ruled = isinstance(self, GroupRow)  # a hairline above it, as groups and totals have
        self.values: dict = {}
        self.cells: dict[str, Gtk.Box] = {}
        self.labels: dict[str, Gtk.Label] = {}
        self.indent = theme.px(INDENT) if group is not None else 0
        set_class(self, "strong", strong)

        self.outer = Gtk.Box(orientation=V)
        self.line = Gtk.Box()
        self.line.add_css_class("vole-line")
        self.outer.append(self.line)
        self.set_child(self.outer)

        if table.expand:
            slot = Gtk.Box(margin_start=self.indent)
            self.chevron = Gtk.Button(valign=Gtk.Align.CENTER, focusable=False)
            self.chevron.add_css_class("vole-chevron")
            self.chevron_icon = LineIcon("chevron-right", size=12, stroke=1.7)
            self.chevron.set_child(self.chevron_icon)
            # Handlers that hold the row would keep it for good after it was
            # removed: Python's collector does not see a cycle through GTK.
            self.chevron.connect("clicked", lambda b: b.get_ancestor(ItemRow).toggle())
            slot.append(self.chevron)
            slot.set_size_request(table.at_chevron, -1)
            self.line.append(slot)
        else:
            self.chevron = None
        self.check: Gtk.CheckButton | None = None
        if table.checks:
            slot = Gtk.Box(margin_end=GAP)
            slot.set_size_request(table.at_check, -1)
            if check is not None:
                self.check = Gtk.CheckButton(valign=Gtk.Align.CENTER, focusable=False, active=bool(check),
                                             sensitive=enabled)
                self.check.connect("toggled", lambda b: b.get_ancestor(ItemRow)._toggled(b))
                slot.append(self.check)
            self.line.append(slot)
        self.mark: Mark | None = None
        if table.lead:
            slot = Gtk.Box(margin_end=GAP)
            slot.set_size_request(table.lead, -1)
            if mark is not None:
                lead = self.mark = Mark(mark)
            if lead is not None:
                lead.set_hexpand(True)
                lead.set_halign(Gtk.Align.CENTER)
                lead.set_valign(Gtk.Align.CENTER)
                slot.append(lead)
                slot.set_hexpand(False)  # the child's wish to fill must not reach the row
            self.line.append(slot)

        first = table.columns[0]
        # Not cut off: in the narrow layout it is the only place for these words.
        self.sub = text("", "vole-cap", "vole-t2", "vole-num", wrap=True)
        self.sub.set_width_chars(1)
        self.sub.set_max_width_chars(1)
        self.sub.set_visible(False)
        for col in table.columns:
            cell = Gtk.Box(valign=Gtk.Align.CENTER)
            if col is first:
                words = Gtk.Box(orientation=V, spacing=1, hexpand=True, valign=Gtk.Align.CENTER)
                words.append(cell)
                words.append(self.sub)
                self.first = words
                self.line.append(words)
            else:
                cell.set_margin_start(16)
                self.line.append(cell)
            if col.align == "end":
                cell.add_css_class("vole-cell-end")
            self.cells[col.key] = cell
        self.tag = tag
        if tag is not None:
            tag.set_margin_start(16)
            tag.set_valign(Gtk.Align.CENTER)
            tag.set_hexpand(False)
            self.line.append(tag)  # fit() puts it in its place
        if table.tail:
            slot = Gtk.Box(halign=Gtk.Align.END)
            slot.set_size_request(table.tail, -1)
            if tail is not None:
                if on_activate is not None and check is not None and isinstance(tail, LineIcon):
                    # A click on the row ticks it, so the chevron must open it.
                    arrow = Gtk.Button(focusable=False, child=tail)
                    arrow.add_css_class("vole-chevron")
                    arrow.add_css_class("vole-tail")
                    arrow.connect("clicked", lambda b: b.get_ancestor(ItemRow).on_activate())
                    name = next((v for v in values.values() if isinstance(v, str)), "")
                    describe(arrow, f"Open {name}".strip())
                    tail = arrow
                tail.set_hexpand(True)
                tail.set_halign(Gtk.Align.END)
                tail.set_valign(Gtk.Align.CENTER)
                slot.append(tail)
                slot.set_hexpand(False)
            self.line.append(slot)
        for key, value in values.items():
            self._put(key, value)
        if tooltip:
            self.set_tooltip_text(printable(tooltip))
        self.revealer: Gtk.Revealer | None = None
        self.refresh()
        self.fit(table.compact)

    @property
    def table(self) -> "Table":
        return self._table()

    # ---- content -----------------------------------------------------------
    def set(self, **values):
        """Change cells by column key. A string, or any widget."""
        for key, value in values.items():
            self._put(key, value)
        self.fit(self.table.compact)
        self._name()

    def _put(self, key: str, value):
        cell, col = self.cells[key], self.table.column(key)
        self.values[key] = value
        if isinstance(value, Gtk.Widget):
            clear(cell)
            self.labels.pop(key, None)
            value.set_valign(Gtk.Align.CENTER)
            if col.align == "end":
                value.set_halign(Gtk.Align.END)
                value.set_hexpand(True)
            cell.append(value)
            return
        lb = self.labels.get(key)
        if lb is None:
            clear(cell)
            first = col is self.table.columns[0]
            tone = col.tone or ("vole-t1" if first or col.align == "end" else "vole-t2")
            # A natural width of one character: the cell, not the text, decides
            # how wide the column is, so columns line up between rows.
            lb = text("", tone, "vole-num", xalign=1.0 if col.align == "end" else 0.0, ellipsize="end", width_chars=1)
            lb.set_hexpand(True)
            if first:
                lb.add_css_class("vole-name")
            cell.append(lb)
            self.labels[key] = lb
        lb.set_text(printable(value))

    def set_tone(self, key: str, tone: str):
        """Give one cell another text tone (t1, t2, t3, warn, redtx)."""
        lb = self.labels.get(key)
        if lb is not None:
            for t in ("t1", "t2", "t3", "warn", "redtx"):
                set_class(lb, f"vole-{t}", t == tone)

    def set_detail(self, detail):
        """What opens beneath the row: widgets, or a function returning them
        that runs when the row is first opened. None: no chevron."""
        self.detail = detail
        if self.revealer is not None:
            self.outer.remove(self.revealer)
            self.revealer = None
        self.refresh()

    # ---- layout ------------------------------------------------------------
    def fit(self, compact: bool):
        cols = self.table.columns
        shown = [c for c in cols if not (compact and (c.under or c.optional))]
        rest = any(c.width == 0 for c in shown[1:])
        for col in cols:
            cell = self.first if col is cols[0] else self.cells[col.key]
            cell.set_visible(col in shown)
            grow = col.width == 0 or (col is cols[0] and not rest)
            cell.set_hexpand(grow)
            if grow and self.tag is not None:
                # Beside the column that gives way, so the others stay aligned.
                self.line.reorder_child_after(self.tag, cell)
            # A name keeps enough room to be told apart; the tag shortens first.
            least = theme.px(90) if self.tag is not None and col is cols[0] else 40
            width = least if grow else col.room(compact) - (self.indent if col is cols[0] else 0)
            cell.set_size_request(width, -1)
        under = next((self.values.get(c.key) for c in cols if c.under), "") if compact else ""
        under = under if isinstance(under, str) else ""
        self.sub.set_text(printable(under))
        self.sub.set_visible(bool(under))
        set_class(self.line, "two", bool(under))

    # ---- ticking -------------------------------------------------------------
    @property
    def checked(self) -> bool:
        return self.check is not None and self.check.get_active() and not self.check.get_inconsistent()

    def set_checked(self, on: bool):
        """Tick or untick from code; on_change is not called."""
        self.table._tick(self, on)

    def can_tick(self) -> bool:
        """Whether the user can change the tick."""
        return self.check is not None and self.check.get_sensitive()

    def _toggled(self, btn):
        if not self.table._syncing:
            self.table._tick(self, self._next_tick(btn))
            self.table._changed()

    def _next_tick(self, btn) -> bool:
        return btn.get_active()

    def _show(self, on: bool, mixed: bool = False):
        if self.check is None:
            return
        self.table._syncing = True
        self.check.set_inconsistent(mixed)
        self.check.set_active(on)  # partly ticked counts as off: the next click ticks all
        self.table._syncing = False
        set_class(self, "picked", self.table.tint and on)
        self._name()

    # ---- opening -------------------------------------------------------------
    def can_open(self) -> bool:
        return bool(self.detail)

    def toggle(self):
        self.set_open(not self.is_open)

    def set_open(self, on: bool):
        if on and not self.can_open():
            return
        if on and self.revealer is None:
            parts = self.detail() if callable(self.detail) else self.detail
            box = Gtk.Box(orientation=V, margin_bottom=10,
                          margin_start=self.table.name_offset + self.indent, margin_end=self.table.tail)
            for part in parts or []:
                box.append(part)
            self.revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
                                         transition_duration=150)
            self.revealer.set_child(box)
            self.outer.append(self.revealer)
        self.is_open = on
        if self.revealer is not None:
            self.revealer.set_reveal_child(on)
        set_class(self, "open", on)
        self.refresh()

    def refresh(self):
        """Chevron, clickability and the spoken name follow the state."""
        can = self.can_open()
        if self.chevron is not None:
            self.chevron.set_visible(can)
            self.chevron_icon.set_icon("chevron-down" if self.is_open else "chevron-right")
        self.set_activatable(bool(can or self.on_activate or self.can_tick()))
        self._name()

    def _name(self):
        said = [v for v in (*self.values.values(), self.said) if isinstance(v, str) and v]
        if self.check is not None:
            said.append("partly ticked" if self.check.get_inconsistent() else
                        "ticked" if self.checked else "not ticked")
        if self.can_open():
            said.append("open" if self.is_open else "closed")
        describe(self, ", ".join(said))
        if self.check is not None:
            describe(self.check, str(said[0] if said else ""))
        if self.chevron is not None:
            describe(self.chevron, ("Close " if self.is_open else "Open ") + (said[0] if said else ""))

    def activated(self):
        """A click on the row, or Space: tick it if it has a box. Else do what
        it is for, or open it."""
        if self.can_tick():
            self.check.set_active(not self.check.get_active())
        elif self.on_activate is not None:
            self.on_activate()
        elif self.can_open():
            self.toggle()

    def entered(self):
        """Enter: what the row is for comes before its tick."""
        if self.on_activate is not None:
            self.on_activate()
        else:
            self.activated()

    def show_menu(self, x: float = -1, y: float = -1):
        """The row's context menu: menu is [(label, function)], or a function
        that returns such a list."""
        entries = self.menu() if callable(self.menu) else self.menu
        if not entries:
            return
        model, actions = Gio.Menu(), Gio.SimpleActionGroup()
        for i, (label, fn) in enumerate(entries):
            model.append(label, f"row.a{i}")
            action = Gio.SimpleAction.new(f"a{i}", None)
            action.connect("activate", lambda _a, _p, fn=fn: fn())
            actions.add_action(action)
        self.insert_action_group("row", actions)
        pop = Gtk.PopoverMenu.new_from_model(model)
        pop.set_parent(self)
        pop.set_has_arrow(False)
        pop.set_halign(Gtk.Align.START)
        spot = Gdk.Rectangle()
        spot.x, spot.y, spot.width, spot.height = (int(x), int(y), 1, 1) if x >= 0 else (
            self.table.name_offset, self.line.get_height(), 1, 1)
        pop.set_pointing_to(spot)
        # The chosen action runs after the menu has closed.
        pop.connect("closed", lambda p: GLib.timeout_add(200, lambda: (p.unparent(), False)[1]))
        pop.popup()


class GroupRow(ItemRow):
    """A row that holds others. Its tick has three states and follows theirs;
    ticking it ticks every one of them that can be ticked, or clears them if
    they all were. A group that never had items behaves like an item; one whose
    items are all gone stands for nothing and cannot be ticked."""

    def __init__(self, table: "Table", values: dict, **kw):
        self.items: list[ItemRow] = []
        self.held, self._last = False, 0  # had items once; place given to the last one
        super().__init__(table, values, strong=kw.pop("strong", True), **kw)

    def add(self, values: dict | None = None, *, check: bool | None = None, **kw) -> ItemRow:
        """An item of this group: the same arguments as Table.add()."""
        row = ItemRow(self.table, {**(values or {}), **kw.pop("cells", {})}, check=check, group=self, **kw)
        self.items.append(row)
        self.table._insert(row)
        if len(self.items) == 1:
            self.held = True
            if self.check is not None:
                self.check.set_visible(True)
            self.refresh()
        return row

    def _emptied(self):
        """The last item was removed: the tick was theirs."""
        self.is_open = False
        self._show(False)
        if self.check is not None:
            self.check.set_visible(False)
        self.refresh()

    @property
    def checked(self) -> bool:
        self.table._sync()
        return super().checked

    def can_tick(self) -> bool:
        return super().can_tick() and bool(self.items or not self.held)

    def _next_tick(self, btn) -> bool:
        if not self.items:
            return btn.get_active()
        return self.table._wanted(self.items)

    def can_open(self) -> bool:
        return bool(self.items) or bool(self.detail)

    def set_open(self, on: bool):
        if self.items:
            self.is_open = on
            self.table._restore()
            self.refresh()
        else:
            super().set_open(on)


class Table(Gtk.Box):
    """A quiet, aligned table: a header, then rows 40 high.

    checks      rows have a tick box (those added with check=True/False)
    expand      rows can open (a chevron at the left)
    lead        width of a column for a mark (16) or an app icon (24)
    tail        width of a column at the right, for a chevron that says "opens"
    master      a tick box in the header for all rows
    tint        ticked rows are tinted (Apps, Analyze)
    narrow      the width below which the narrow layout is used
    on_change   called with no arguments after the user ticks something
    on_sort     called with (key, descending) instead of sorting the rows here
    """

    def __init__(self, columns: list[Column], *, checks: bool = False, expand: bool = False, lead: int = 0,
                 tail: int = 0, master: bool = False, tint: bool = False, narrow: int = 740,
                 on_change=None, on_sort=None, name: str = ""):
        super().__init__(orientation=V)
        self.columns, self.checks, self.expand = columns, checks, expand
        self.lead, self.tail, self.tint, self.narrow = theme.px(lead), theme.px(tail), tint, narrow
        self.at_chevron, self.at_check = theme.px(CHEVRON) if expand else 0, theme.px(CHECK) if checks else 0
        self.on_change, self.on_sort = on_change, on_sort
        self.name_offset = self.at_chevron + (self.at_check + GAP if checks else 0) + (self.lead + GAP if lead else 0)
        self.compact = False
        self.sorted: tuple[str, bool] | None = None
        self.rows: list[ItemRow] = []     # top level, in the order shown
        self._filter, self._syncing, self._scale = None, False, theme.scale()
        self._last, self._stale = 0, False
        self.header = self._header(master)
        self.append(self.header)
        self.sensor = Sensor(loosely(self._sized))
        self.append(self.sensor)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("vole-table")
        if name:
            describe(self.list, name)
        self.list.set_sort_func(lambda a, b: (a.position > b.position) - (a.position < b.position))
        self.list.set_filter_func(loosely(self._visible))
        self.list.set_header_func(self._separate)
        self.list.connect("row-activated", lambda _l, row: row.activated())
        self.append(self.list)
        # Before the list box, which has a meaning of its own for Space.
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", loosely(self._key))
        self.list.add_controller(keys)
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", loosely(self._context))
        self.list.add_controller(click)
        theme.watch_scale(self)

    # ---- header --------------------------------------------------------------
    def _header(self, master: bool) -> Gtk.Box:
        head = Gtk.Box()
        head.add_css_class("vole-table-head")
        if self.expand:
            head.append(Gtk.Box(width_request=self.at_chevron))
        self.master: Gtk.CheckButton | None = None
        if self.checks:
            slot = Gtk.Box(margin_end=GAP, width_request=self.at_check)
            if master:
                self.master = Gtk.CheckButton(valign=Gtk.Align.CENTER, tooltip_text="Select all or none")
                describe(self.master, "Select all")
                self.master.connect("toggled", loosely(self._master_toggled))
                slot.append(self.master)
            head.append(slot)
        if self.lead:
            head.append(Gtk.Box(margin_end=GAP, width_request=self.lead))
        self._heads: dict[str, Gtk.Box] = {}
        for i, col in enumerate(self.columns):
            cell = Gtk.Box(margin_start=16 if i else 0, valign=Gtk.Align.CENTER)
            words = Gtk.Box(spacing=3, height_request=22)
            lb = text(col.title, ellipsize="end" if not col.sortable else "")
            words.append(lb)
            if col.sortable:
                words.arrow = LineIcon("sort-down", size=14, stroke=1.6, tone="t1")
                words.arrow.set_visible(False)
                (words.prepend if col.align == "end" else words.append)(words.arrow)
                btn = Gtk.Button(tooltip_text=f"Sort by {col.title.lower()}")
                btn.set_child(words)
                btn.add_css_class("vole-head")
                describe(btn, f"Sort by {col.title}")
                clicked = loosely(self._sort_clicked)
                btn.connect("clicked", lambda _b, k=col.key, clicked=clicked: clicked(k))
                btn.words, shown = words, btn
            else:
                shown = words
                if col.width:
                    lb.set_max_width_chars(1)
                    lb.set_hexpand(True)
                    lb.set_xalign(1.0 if col.align == "end" else 0.0)
            if col.align == "end":
                shown.set_halign(Gtk.Align.END if col.sortable else Gtk.Align.FILL)
            shown.set_hexpand(True)
            if col.sortable and col.align != "end":
                shown.set_halign(Gtk.Align.START)
            cell.append(shown)
            cell.shown = shown
            self._heads[col.key] = cell
            head.append(cell)
        if self.tail:
            head.append(Gtk.Box(width_request=self.tail))
        return head

    def take_head(self) -> Gtk.Widget:
        """Detach the header, so that a page can keep it above the scrolling
        rows. Page.set_body(..., pin=table) does this."""
        if self.header.get_parent() is self:
            self.remove(self.header)
        return self.header

    def column(self, key: str) -> Column:
        return next(c for c in self.columns if c.key == key)

    # ---- rows ------------------------------------------------------------------
    def add(self, values: dict | None = None, *, check: bool | None = None, **kw) -> ItemRow:
        """A row. values: {column key: string or widget}. Options: check
        (True, False, or None for no box), lead (widget) or mark (Mark kind),
        tag (a Lock or other widget before the last column), tail, detail
        (what opens beneath), menu, on_activate (Enter, a click on a tail
        icon, and on a row without a box a click anywhere), sort ({column
        key: value} for sorting), data, tooltip, enabled."""
        row = ItemRow(self, values or {}, check=check, **kw)
        self.rows.append(row)
        self._insert(row)
        return row

    def add_group(self, values: dict | None = None, *, check: bool | None = None, open: bool = False,
                  **kw) -> GroupRow:
        """A group; add its rows with group.add(). Same options as add()."""
        row = GroupRow(self, values or {}, check=check, **kw)
        row.is_open = open
        self.rows.append(row)
        self._insert(row)
        return row

    def _insert(self, row: ItemRow):
        # Order is a pair of numbers per row; the list box sorts by it. They
        # only grow: after a removal the count would give a place twice.
        if row.group is None:
            self._last += 1
            row.position = (self._last, 0)
        else:
            row.group._last += 1
            row.position = (row.group.position[0], row.group._last)
        self.list.append(row)
        self._unsettle()

    def clear(self):
        for row in self.all_rows():
            self.list.remove(row)
        self.rows, self._last = [], 0
        self._unsettle()

    def remove_row(self, row: ItemRow):
        if row.group is not None:
            row.group.items.remove(row)
            if not row.group.items:
                row.group._emptied()
        else:
            for item in getattr(row, "items", []):
                self.list.remove(item)
            self.rows.remove(row)
        self.list.remove(row)
        self._unsettle()

    def all_rows(self) -> list[ItemRow]:
        out: list[ItemRow] = []
        for row in self.rows:
            out.append(row)
            out += getattr(row, "items", [])
        return out

    def choices(self) -> list[ItemRow]:
        """Every row that stands for something and has a tick box: items, and
        groups that never had items."""
        return [r for r in self.all_rows() if r.check is not None and not getattr(r, "held", False)]

    def picked(self) -> list[ItemRow]:
        """Of choices(), the ticked ones."""
        return [r for r in self.choices() if r.checked]

    def set_placeholder(self, s: str):
        lb = text(s, "vole-t2", wrap=True)
        lb.set_margin_start(8)
        lb.set_margin_top(12)
        self.list.set_placeholder(lb)

    # ---- ticks -------------------------------------------------------------------
    def _unsettle(self):
        """Rows came or went: the ticks of groups and header are worked out
        once, before the next frame, not after every row of a long list."""
        if self.checks and not self._stale:
            self._stale = True
            GLib.idle_add(self._sync, priority=GLib.PRIORITY_HIGH_IDLE)

    def _sync(self):
        if self._stale:
            self._stale = False
            for row in self.rows:
                if getattr(row, "items", None):
                    self._sync_group(row)
            self._sync_master()
        return False

    def _wanted(self, rows: list[ItemRow]) -> bool:
        """What a click on a tick that stands for rows does: tick them, or
        clear them when all it can change are ticked already."""
        return not all(r.checked for r in rows if self._can_change(r))

    def _can_change(self, row: ItemRow) -> bool:
        # While a filter hides rows, only the ones on screen are ticked:
        # nobody should agree to what they cannot see.
        return row.can_tick() and self._matches(row)

    def _tick(self, row: ItemRow, on: bool):
        self._sync()
        items = getattr(row, "items", None)
        if items:
            for item in items:
                if self._can_change(item):
                    item._show(on)
            self._sync_group(row)
        else:
            row._show(on)
            if row.group is not None:
                self._sync_group(row.group)
        self._sync_master()

    @staticmethod
    def _sync_group(group: GroupRow):
        states = [i.checked for i in group.items if i.check is not None]
        if group.check is not None and states:
            group._show(all(states), any(states) and not all(states))

    def _sync_master(self):
        if self.master is None:
            return
        states = [r.checked for r in self.choices()]
        self._syncing = True
        self.master.set_sensitive(bool(states))
        self.master.set_inconsistent(any(states) and not all(states))
        self.master.set_active(bool(states) and all(states))
        self._syncing = False

    def _master_toggled(self, btn):
        if self._syncing:
            return
        rows = [r for r in self.choices() if self._can_change(r)]
        on = self._wanted(rows)
        for row in rows:
            row._show(on)
        for row in self.rows:
            if getattr(row, "items", None):
                self._sync_group(row)
        self._sync_master()
        self._changed()

    def _changed(self):
        if self.on_change is not None:
            self.on_change()

    # ---- filtering, sorting --------------------------------------------------------
    def set_filter(self, match):
        """Show only rows for which match(row) is true; None shows all. Groups
        with a match are shown, opened for as long as the filter is on."""
        self._filter = match
        self._restore()

    def _matches(self, row: ItemRow) -> bool:
        return self._filter is None or bool(self._filter(row)) or (
            row.group is not None and bool(self._filter(row.group)))

    def _visible(self, row) -> bool:
        if row.group is not None:
            return self._matches(row) if self._filter is not None else row.group.is_open
        return self._matches(row) or any(self._matches(i) for i in getattr(row, "items", []))

    def shown(self) -> int:
        """How many choices or plain rows the filter lets through."""
        return sum(1 for r in self.all_rows() if not getattr(r, "items", None) and self._matches(r))

    def _restore(self):
        self.list.invalidate_filter()
        self.list.invalidate_headers()

    def _sort_clicked(self, key: str):
        numeric = self.column(key).align == "end"
        descending = not self.sorted[1] if self.sorted and self.sorted[0] == key else numeric
        self.sort_by(key, descending)
        if self.on_sort is not None:
            self.on_sort(key, descending)

    def sort_by(self, key: str, descending: bool = False):
        """Sort by the rows' sort[key] (by the cells' text if no row has one),
        groups and the items inside them, and show the arrow. Rows without
        that value go last ("Left alone")."""
        self.sorted = (key, descending)
        for k, cell in self._heads.items():
            words = getattr(cell.shown, "words", None)
            if words is not None:
                words.arrow.set_visible(k == key)
                words.arrow.set_icon("sort-down" if descending else "sort-up")
                set_class(cell, "sorted", k == key)

        def order(rows):
            # Numbers when the rows have them, their words otherwise.
            given = any(key in r.sort_values for r in rows)

            def value(r):
                v = r.sort_values.get(key) if given else r.values.get(key)
                return v.casefold() if isinstance(v, str) else v

            known = [r for r in rows if value(r) is not None and (given or isinstance(value(r), str))]
            rest = [r for r in rows if not any(r is k for k in known)]
            return sorted(known, key=value, reverse=descending) + rest

        self.rows = order(self.rows)
        self._last = len(self.rows)
        for i, row in enumerate(self.rows, start=1):
            row.position = (i, 0)
            if getattr(row, "items", None):
                row.items = order(row.items)
                row._last = len(row.items)
                for j, item in enumerate(row.items, start=1):
                    item.position = (i, j)
        self.list.invalidate_sort()
        self.list.invalidate_headers()

    # ---- layout --------------------------------------------------------------------
    def _sized(self, *_):
        self.fit()

    @staticmethod
    def _separate(row, before):
        """A line above each group, none between plain rows."""
        want = before is not None and row.ruled
        if want and row.get_header() is None:
            row.set_header(Gtk.Separator())
        elif not want and row.get_header() is not None:
            row.set_header(None)

    def fit(self):
        """Choose the wide or the narrow layout for the width there is."""
        width = self.sensor.size[0]
        compact = 0 < width < theme.px(self.narrow)
        if compact == self.compact and self._scale == theme.scale() and hasattr(self, "_fitted"):
            return
        self._fitted, self.compact, self._scale = True, compact, theme.scale()
        shown = [c for c in self.columns if not (compact and (c.under or c.optional))]
        rest = any(c.width == 0 for c in shown[1:])
        for col in self.columns:
            cell = self._heads[col.key]
            cell.set_visible(col in shown)
            grow = col.width == 0 or (col is self.columns[0] and not rest)
            cell.set_hexpand(grow)
            cell.set_size_request(40 if grow else col.room(compact), -1)
        for row in self.all_rows():
            row.fit(compact)

    # ---- keyboard and mouse ----------------------------------------------------------
    def _focused(self) -> ItemRow | None:
        w = self.list.get_focus_child()
        return w if isinstance(w, ItemRow) else None

    def _key(self, _c, keyval, _code, state):
        row = self._focused()
        if row is None or not row.is_focus():
            return False
        if keyval == Gdk.KEY_space:
            row.activated()
        elif keyval in ENTER and not state & Gdk.ModifierType.CONTROL_MASK:
            row.entered()
        elif keyval == Gdk.KEY_Right and row.can_open() and not row.is_open:
            row.set_open(True)
        elif keyval == Gdk.KEY_Left and row.is_open:
            row.set_open(False)
        elif keyval == Gdk.KEY_Left and row.group is not None:
            row.group.grab_focus()
        elif keyval == Gdk.KEY_Menu or (keyval == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK):
            row.show_menu()
        else:
            return False
        return True

    def _context(self, _g, _n, x, y):
        row = self.list.get_row_at_y(int(y))
        if row is not None and row.menu:
            rx, ry = self.list.translate_coordinates(row, x, y)
            row.show_menu(rx, ry)


def detail(what: str = "", effect: str = "", paths: list[tuple[str, str]] | None = None, more: int = 0,
           actions: tuple = ()) -> list[Gtk.Widget]:
    """What an open item shows: what it is, what happens if it is removed, its
    real paths [(path, size)] in monospace, how many more there are, buttons."""
    out: list[Gtk.Widget] = []
    for words in (what, effect):
        if words:
            lb = text(words, "vole-t2", wrap=True)
            lb.set_max_width_chars(80)
            lb.set_margin_bottom(6)
            out.append(lb)
    for path, size in paths or []:
        line = Gtk.Box(spacing=16)
        line.add_css_class("vole-pathrow")
        lb = text(path, "vole-mono", "vole-t2", ellipsize="middle", width_chars=1)
        lb.set_hexpand(True)
        lb.set_tooltip_text(printable(path))
        line.append(lb)
        line.append(text(size, "vole-cap", "vole-t2", "vole-num", xalign=1.0))
        out.append(line)
    if more:
        line = Gtk.Box()
        line.add_css_class("vole-pathrow")
        line.append(text(f"and {more:,} more", "vole-cap", "vole-t2"))
        out.append(line)
    if actions:
        row = Gtk.Box(spacing=12, margin_top=6)
        for b in actions:
            row.append(b)
        out.append(row)
    return out


# ---- small parts ---------------------------------------------------------------
class Lock(Gtk.Box):
    """Why something cannot be chosen, or what it will ask for: a lock and
    words ("Needs your password", "Your apps need this")."""

    def __init__(self, words: str):
        super().__init__(spacing=5, tooltip_text=words)
        self.add_css_class("vole-t2")
        self.append(LineIcon("lock", size=14))
        self.append(text(words, "vole-cap", ellipsize="end"))


class Tag(Gtk.Box):
    """A short state beside a name, always an icon and a word: Tag("Low")."""

    def __init__(self, words: str, icon: str = "warn", tone: str = "warn"):
        super().__init__(spacing=5)
        self.add_css_class(f"vole-{tone}")
        self.append(LineIcon(icon, size=14, stroke=1.6))
        self.append(text(words, "vole-b"))


class Notice(Gtk.Box):
    """One bold clause, one sentence, at most one button. Amber by default;
    kind="plain" for something that only needs saying."""

    def __init__(self, bold: str, sentence: str = "", action: Gtk.Button | None = None, kind: str = "warn"):
        super().__init__(spacing=12)
        self.add_css_class("vole-notice")
        set_class(self, "warn", kind == "warn")
        self.append(Mark("warn" if kind == "warn" else "dash"))
        lb = Gtk.Label(xalign=0, wrap=True, hexpand=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        lb.add_css_class("vole-num")
        lb.set_markup(f'<span weight="600">{GLib.markup_escape_text(printable(bold))}</span> '
                      f"{GLib.markup_escape_text(printable(sentence))}".strip())
        self.label = lb
        self.append(lb)
        # The box is 48 high with and without a button.
        self.append(action if action is not None else Gtk.Box(height_request=28))
        if action is not None:
            action.add_css_class("vole-small-btn")
            action.set_valign(Gtk.Align.CENTER)


class Segmented(Gtk.Box):
    """Two or three words that switch a view: Segmented([("list", "List"),
    ("map", "Map")], on_change). on_change(name) after the user chose."""

    def __init__(self, choices: list[tuple[str, str]], on_change=None, current: str = ""):
        super().__init__(valign=Gtk.Align.CENTER)
        self.add_css_class("vole-segs")
        self.on_change = on_change
        self.buttons: dict[str, Gtk.Button] = {}
        for name, label in choices:
            b = Gtk.Button(label=label)
            b.add_css_class("vole-seg")
            b.connect("clicked", lambda _b, n=name: self._clicked(n))
            self.buttons[name] = b
            self.append(b)
        self.current = ""
        self.select(current or choices[0][0])

    def select(self, name: str):
        self.current = name
        for n, b in self.buttons.items():
            set_class(b, "current", n == name)
            describe(b, b.get_label() + (", selected" if n == name else ""))

    def _clicked(self, name: str):
        if name != self.current:
            self.select(name)
            if self.on_change is not None:
                self.on_change(name)


class SearchField(Gtk.SearchEntry):
    """A search field; on_change(text) shortly after the last key. Ctrl+F
    focuses it when the page has it as `search`. width is what it takes when
    there is room, at normal text size; it gives way down to half of that."""

    def __init__(self, placeholder: str, on_change=None, width: int = 232):
        super().__init__(placeholder_text=placeholder, valign=Gtk.Align.CENTER)
        # In characters, not pixels: a size request would be a smallest width.
        self.set_width_chars(1)
        self.set_max_width_chars(max(1, round((width - 64) / 8)))
        self.set_size_request(theme.px(width // 2), -1)
        describe(self, placeholder)
        if on_change is not None:
            self.connect("search-changed", lambda e: on_change(e.get_text().strip()))


class Meter(Gtk.DrawingArea):
    """A flat bar, 6 high. fraction 0..1; warn fills it amber; mark (0..1)
    draws the 2px line where Vole starts to warn. Always beside a number."""

    def __init__(self, fraction: float = 0.0, warn: bool = False, mark: float | None = None, width: int = 0):
        super().__init__(valign=Gtk.Align.CENTER, hexpand=not width)
        self.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self.set_content_height(10 if mark is not None else 6)
        if width:
            self.set_content_width(theme.px(width))
        self.fraction, self.warn, self.mark = fraction, warn, mark
        self.set_draw_func(lambda area, *a: area._draw(area, *a))
        theme.watch(self)

    def set(self, fraction: float, warn: bool = False):
        self.fraction, self.warn = max(0.0, min(1.0, fraction or 0.0)), warn
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        top = (h - 6) / 2
        cr.save()
        rounded(cr, 0, top, w, 6, 2)
        cr.clip()
        cr.set_source_rgba(*theme.rgba("track"))
        cr.paint()
        if self.fraction > 0:  # what exists is never drawn as nothing
            cr.set_source_rgba(*theme.rgba("warnfill" if self.warn else "bar"))
            cr.rectangle(0, top, max(2.0, w * min(1.0, self.fraction)), 6)
            cr.fill()
        cr.restore()
        if self.mark is not None:
            cr.set_source_rgba(*theme.rgba("t1"))
            cr.rectangle(round(w * self.mark) - 1, 0, 2, h)
            cr.fill()


class Sparkline(Gtk.DrawingArea):
    """The last readings as a grey line on a hairline, the newest a dot.
    set(values, top): top is the value at full height; None fits the data."""

    def __init__(self, width: int = 0, height: int = 28):
        super().__init__(valign=Gtk.Align.CENTER, hexpand=not width)
        self.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self.set_content_height(height)
        self.set_content_width(theme.px(width) if width else 60)
        self.values: list[float] = []
        self.top: float | None = None
        self.slots = 60  # readings that fill the width
        self.set_draw_func(lambda area, *a: area._draw(area, *a))
        theme.watch(self)

    def set(self, values, top: float | None = None):
        self.values, self.top = [max(0.0, float(v or 0)) for v in values][-self.slots:], top
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        cr.set_source_rgba(*theme.rgba("line"))
        cr.rectangle(0, h - 1, w, 1)
        cr.fill()
        if not self.values:
            return
        top = self.top or max(self.values) or 1.0
        step = (w - 8) / (self.slots - 1)
        begin = w - 4 - step * (len(self.values) - 1)
        points = [(begin + i * step, h - 3 - min(1.0, v / top) * (h - 7)) for i, v in enumerate(self.values)]
        cr.set_source_rgba(*theme.rgba("bar"))
        cr.set_line_width(1.5)
        cr.set_line_join(1)
        for i, p in enumerate(points):
            (cr.line_to if i else cr.move_to)(*p)
        cr.stroke()
        cr.set_source_rgba(*theme.rgba("t1"))
        cr.arc(points[-1][0], points[-1][1], 2.5, 0, 2 * math.pi)
        cr.fill()


# ---- page ------------------------------------------------------------------------
class Page(Gtk.Box):
    """One destination, always the same skeleton:

        band         headline, one line, buttons (the filled one last)
        tools        optional: breadcrumb, switch, search field
        notice       optional
        pinned       optional: the table's header, a progress bar
        body         scrolls
        status line  small text only

    A page may define refresh() (F5), search (a SearchField, Ctrl+F),
    preview() (--scan), on_shown(), on_hidden(), on_close(), and
    danger() -> str: what is being removed right now, or "".
    """

    def __init__(self, title: str, line: str = ""):
        super().__init__(orientation=V)
        self.title = title
        self.on_nav = None           # set by the window
        self.nav = ("", False)
        self.working = ""
        self._stamp: tuple | None = None
        self._stamp_timer = 0
        self._loose = False

        overlay = Gtk.Overlay(vexpand=True)
        self.sensor = Sensor(lambda *_: self.fit())
        overlay.set_child(self.sensor)
        frame = Gtk.Box(orientation=V)
        overlay.add_overlay(frame)
        overlay.set_measure_overlay(frame, True)
        self.append(overlay)

        # ---- band
        self.band = Gtk.Box(spacing=24, margin_top=8, margin_bottom=20)
        words = Gtk.Box(orientation=V, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
        self.headline = text(title, "vole-figure", wrap=True, lines=2)
        self.headline.set_accessible_role(Gtk.AccessibleRole.HEADING)
        self.headline.set_width_chars(1)
        words.append(self.headline)
        self.line = text(line, "vole-t2", "vole-num", wrap=True, lines=3)
        self.line.set_width_chars(1)
        self.line.set_visible(bool(line))
        words.append(self.line)
        self.band.append(words)
        self.buttons = Gtk.Box(spacing=24, valign=Gtk.Align.CENTER, visible=False)
        self.band.append(self.buttons)

        self.top = Gtk.Box(orientation=V)
        self.top.append(self.band)
        self.tools = Gtk.Box(spacing=12, margin_bottom=12, visible=False)
        self.top.append(self.tools)
        self.notice_box = Gtk.Box(orientation=V, margin_bottom=12, visible=False)
        self.top.append(self.notice_box)
        self.pinned = Gtk.Box(orientation=V)
        self.top.append(self.pinned)
        self.top_holder = Gtk.Box(orientation=V)
        self.top_holder.append(self.top)
        self.top_cap = capped(self.top_holder)
        frame.append(self.top_cap)

        # ---- body
        self.scroller = Gtk.ScrolledWindow(vexpand=True)
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.content = Gtk.Box(orientation=V)
        self.body = Gtk.Box(orientation=V, spacing=20, margin_bottom=24, vexpand=True)
        self.content.append(self.body)
        self.scroller.set_child(capped(self.content))
        self.middle = Gtk.Box(orientation=V)
        self.middle.append(self.scroller)
        frame.append(self.middle)

        # ---- status line
        self.foot = Gtk.Box(orientation=V, visible=False, vexpand=False)
        self.foot.add_css_class("vole-statusline")
        self.status_box = Gtk.Box(spacing=24, height_request=31)
        # Never more than a few lines: GTK also asks how high it is when it is
        # one letter wide, and makes the window that high.
        self.status_left = text("", "vole-cap", "vole-t2", "vole-num", wrap=True, lines=3)
        self.status_left.set_width_chars(1)
        self.status_left.set_hexpand(True)
        self.status_right = text("", "vole-cap", "vole-t2", "vole-num", wrap=True, lines=2, xalign=1.0)
        self.status_right.set_width_chars(1)
        self.status_box.append(self.status_left)
        self.status_box.append(self.status_right)
        self.foot.append(capped(self.status_box))
        frame.append(self.foot)
        self.connect("map", lambda *_: self._tick_stamp())
        theme.watch_scale(self)

    # ---- band ----------------------------------------------------------------
    def set_headline(self, headline: str, line: str | None = None):
        """The answer in one sentence or figure, and the line under it."""
        self.headline.set_text(printable(headline))
        if line is not None:
            self.set_line(line)
        self.fit()

    def set_line(self, line: str):
        self.line.set_text(printable(line))
        self.line.set_visible(bool(line))

    def set_buttons(self, *buttons: Gtk.Widget | None):
        """The band's buttons, left to right; the filled one goes last."""
        focus = self.get_root().get_focus() if self.get_root() is not None else None
        had = focus is not None and focus.is_ancestor(self.buttons)
        clear(self.buttons)
        kept = [b for b in buttons if b is not None]
        for b in kept:
            self.buttons.append(b)
        self.buttons.set_visible(bool(kept))
        # Stop takes the place of Scan: the keyboard stays where the button was.
        if had and kept and kept[-1].get_sensitive():
            kept[-1].grab_focus()
        self.fit()

    def set_tools(self, left: Gtk.Widget | None = None, right: Gtk.Widget | None = None):
        """The row under the band. Both may be None: no row."""
        clear(self.tools)
        for w in (left, right):
            if w is not None:
                self.tools.append(w)
        if left is not None and right is not None:
            left.set_hexpand(True)
            if not isinstance(left, Gtk.Label):
                left.set_halign(Gtk.Align.START)
        self.tools.set_visible(left is not None or right is not None)
        self.fit()

    def set_notice(self, notice: Notice | None):
        clear(self.notice_box)
        if notice is not None:
            self.notice_box.append(notice)
        self.notice_box.set_visible(notice is not None)

    # ---- body ----------------------------------------------------------------
    def set_body(self, *widgets: Gtk.Widget, pin=None):
        """What fills the page. pin: a Table or Ledger among the widgets whose
        head (column titles, progress bar) stays in place while rows scroll,
        or another widget to keep fixed above the body. May be a list."""
        clear(self.pinned)
        clear(self.body)
        for w in (pin if isinstance(pin, (list, tuple)) else [pin] if pin is not None else []):
            self.pinned.append(w.take_head() if hasattr(w, "take_head") else w)
        for w in widgets:
            self.body.append(w)
        self.scroller.get_vadjustment().set_value(0)

    # ---- status line -----------------------------------------------------------
    def set_status(self, left: str = "", right: str = ""):
        self._stamp = None
        self.status_left.set_text(printable(left))
        self.status_right.set_text(printable(right))
        self.status_right.set_visible(bool(right))
        self.foot.set_visible(bool(left or right))
        self.fit()

    def set_stamp(self, verb: str, when: float | None = None):
        """At the right of the status line, how long ago: "Scanned 1 minute
        ago". Keeps itself up to date while the page is on screen."""
        self._stamp = (verb, when if when is not None else time.time())
        self.foot.set_visible(True)
        self._tick_stamp()

    def _tick_stamp(self):
        if self._stamp is None:
            return False
        from .util import since

        self.status_right.set_text(f"{self._stamp[0]} {since(self._stamp[1])}")
        self.status_right.set_visible(True)
        self.fit()
        if not self._stamp_timer and self.get_mapped():
            self._stamp_timer = GLib.timeout_add_seconds(20, self._restamp)
        return False

    def _restamp(self):
        self._stamp_timer = 0
        if self.get_mapped():
            self._tick_stamp()
        return False

    # ---- sidebar -----------------------------------------------------------------
    def set_nav(self, note: str = "", warn: bool = False):
        """A known figure at the right of the page's sidebar row ("3.21 GB"),
        or a warning icon."""
        self.nav = (note, warn)
        if self.on_nav is not None:
            self.on_nav()

    def set_working(self, note: str = ""):
        """Work under way ("5 of 11"): shown instead of the figure while the
        user looks at another page. Empty when it has ended."""
        self.working = note
        if self.on_nav is not None:
            self.on_nav()

    # ---- layout --------------------------------------------------------------------
    def fit(self):
        width, height = self.sensor.size
        if width <= 0:
            return
        # Buttons go beneath the words when the headline does not fit beside them.
        room = min(width, theme.WIDTH + 2 * theme.MARGIN) - 2 * theme.MARGIN
        wanted = max(theme.px(240), min(room, self.headline.measure(H, -1)[1]))
        beside = not self.buttons.get_visible() or room - 24 - self.buttons.measure(H, -1)[1] >= wanted
        self.band.set_orientation(H if beside else V)
        self.band.set_spacing(24 if beside else 12)
        self.buttons.set_halign(Gtk.Align.END if beside else Gtk.Align.START)
        # The tool row takes two lines when its parts do not fit side by side.
        left, right = self.tools.get_first_child(), self.tools.get_last_child()
        if left is not None and left is not right:
            beside = left.measure(H, -1)[1] + 12 + right.measure(H, -1)[1] <= room
            self.tools.set_orientation(H if beside else V)
            right.set_halign(Gtk.Align.FILL if beside else Gtk.Align.START)
        # So does the status line, instead of cutting its words off.
        left, right = self.status_left, self.status_right
        beside = not right.get_visible() or left.measure(H, -1)[1] + 24 + right.measure(H, -1)[1] <= room
        self.status_box.set_orientation(H if beside else V)
        self.status_box.set_spacing(24 if beside else 0)
        right.set_halign(Gtk.Align.FILL if beside else Gtk.Align.START)
        # With little height (large text in a small window) everything scrolls.
        loose = height < theme.px(400) and self.scroller.get_parent() is self.middle
        if loose != self._loose:
            self._loose = loose
            self.top.unparent()
            if loose:
                self.content.prepend(self.top)
            else:
                self.top_holder.append(self.top)
            self.top_cap.set_visible(not loose)


# ---- small windows -----------------------------------------------------------------
def _sheet_closed(sheet):
    GLib.idle_add(_sheet_drop, sheet)
    return False


def _sheet_drop(sheet):
    """Handlers that hold the window would keep it, and a log's whole text,
    for as long as the app runs."""
    GObject.signal_handlers_destroy(sheet.keys)
    child = sheet.buttons.get_first_child()
    while child is not None:
        GObject.signal_handlers_destroy(child)
        child = child.get_next_sibling()
    return False


class Sheet(Adw.Window):
    """A small window: a title, one sentence, a body and buttons. Escape
    closes it."""

    def __init__(self, parent: Gtk.Window | None, title: str, sentence: str = "", width: int = 440,
                 height: int = -1, resizable: bool = False, modal: bool = True):
        super().__init__(transient_for=parent, modal=modal, title=title, resizable=resizable)
        self.add_css_class("vole-dialog")
        self.set_default_size(theme.px(width) if width <= 480 else width, height)
        root = Gtk.Box(orientation=V)
        root.add_css_class("vole-sheet")
        head = Gtk.Box(orientation=V, spacing=6, margin_top=23, margin_start=23, margin_end=23)
        self.heading = text(title, "vole-dialog-title", wrap=True)
        head.append(self.heading)
        self.sentence = text(sentence, "vole-t2", "vole-num", wrap=True)
        self.sentence.set_max_width_chars(48)
        self.sentence.set_visible(bool(sentence))
        head.append(self.sentence)
        handle = Gtk.WindowHandle()
        handle.set_child(head)
        root.append(handle)
        self.body = Gtk.Box(orientation=V, margin_start=23, margin_end=23, margin_top=14)
        root.append(self.body)
        self.buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self.note = text("", "vole-cap", "vole-t2", wrap=True)
        self.note.set_hexpand(True)
        foot = Gtk.Box(spacing=16, margin_top=20, margin_bottom=23, margin_start=23, margin_end=23)
        foot.append(self.note)
        foot.append(self.buttons)
        root.append(foot)
        self.set_content(root)
        self.keys = Gtk.EventControllerKey()
        self.keys.connect("key-pressed", self._key)
        self.add_controller(self.keys)
        self.connect("close-request", _sheet_closed)

    def _key(self, _c, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def add_button(self, label: str, kind: str = "secondary", on_click=None, default: bool = False) -> Gtk.Button:
        b = button(label, kind, on_click)
        self.buttons.append(b)
        if default:
            self.set_default_widget(b)
            self.set_focus(b)
        return b


def _not_enter(_c, keyval, _code, _state):
    return keyval in ENTER


class ConfirmDialog(Sheet):
    """The last question before something is changed for good.

        ConfirmDialog(window, "Permanently remove 7.56 GB?",
                      "Apps build these files again when they need them.",
                      "Remove 7.56 GB", on_yes,
                      items=[("npm cache", "1.64 GB"), ...], rest=("11 more items", "3.83 GB"),
                      trash="Files in the Trash cannot be restored.", password=True).present()

    Cancel has the focus. Enter never presses the red button, even when it has
    the focus (Space does); Escape and closing mean no. destructive=False
    gives a blue button that Enter does press, for what can be undone.
    """

    def __init__(self, parent: Gtk.Window | None, title: str, consequence: str, action: str, on_yes,
                 items: list[tuple[str, str]] | None = None, rest: tuple[str, str] | None = None,
                 trash: str = "", password: bool = False, destructive: bool = True, cancel: str = "Cancel"):
        super().__init__(parent, title, consequence)
        if trash:
            lb = text(trash, "vole-b", wrap=True)
            lb.set_margin_bottom(14)
            self.body.append(lb)
        if items:
            self.body.append(Gtk.Separator())
            rows = Gtk.Box(orientation=V, margin_top=6, margin_bottom=6)
            for i, (name, size) in enumerate([*items, *([rest] if rest else [])]):
                tone = "vole-t2" if rest and i == len(items) else "vole-t1"
                line = Gtk.Box(spacing=16, height_request=28)
                label = text(name, tone, "vole-num", ellipsize="end")
                label.set_hexpand(True)
                line.append(label)
                line.append(text(size, tone, "vole-num", xalign=1.0))
                rows.append(line)
            self.body.append(rows)
            self.body.append(Gtk.Separator())
        if password:
            line = Gtk.Box(spacing=6, margin_top=14 if items else 0)
            line.add_css_class("vole-t2")
            line.append(LineIcon("lock", size=14))
            line.append(text("You will be asked for your password once.", "vole-cap"))
            self.body.append(line)
        self.body.set_visible(bool(trash or items or password))
        self.buttons.set_spacing(24)

        def yes():
            self.close()
            on_yes()

        self.cancel_button = self.add_button(cancel, "secondary", self.close)
        self.action_button = self.add_button(action, "destructive" if destructive else "primary", yes)
        if destructive:
            stop = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            stop.connect("key-pressed", _not_enter)
            self.action_button.add_controller(stop)
            self.set_default_widget(self.cancel_button)
            self.set_focus(self.cancel_button)
        else:
            self.set_default_widget(self.action_button)
            self.set_focus(self.action_button)
        self.set_focus_visible(True)
