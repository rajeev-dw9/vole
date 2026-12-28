# Vole GUI - the charts that belong to one page: Analyze's treemap.
#
# A handler that holds its widget (`self._draw`) would keep it for good, since
# Python's collector does not see a cycle through GTK. Hence the lambdas.

from __future__ import annotations

from typing import Any, NamedTuple

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, Pango, PangoCairo  # noqa: E402

from . import theme  # noqa: E402
from .widgets import describe, draw_icon, printable, rounded  # noqa: E402

GAP = 2.0  # between tiles


def _show_text(cr, widget, s, x, y, size_px, weight=Pango.Weight.NORMAL, color=None, max_width=0):
    """Draw text with the widget's own font (the system UI font), tabular
    figures; (x, y) is the top left."""
    layout = widget.create_pango_layout(s)
    desc = widget.get_pango_context().get_font_description().copy()
    desc.set_absolute_size(size_px * Pango.SCALE)
    desc.set_weight(weight)
    layout.set_font_description(desc)
    attrs = Pango.AttrList()
    attrs.insert(Pango.attr_font_features_new("tnum"))
    layout.set_attributes(attrs)
    if max_width > 0:
        layout.set_width(int(max_width * Pango.SCALE))
        layout.set_ellipsize(Pango.EllipsizeMode.END)
    if color is not None:
        cr.set_source_rgba(*color)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)


def squarify(sizes: list[float], x: float, y: float, w: float, h: float) -> list[tuple]:
    """Squarified treemap layout (Bruls, Huizing, van Wijk). Sizes must be
    sorted largest first; returns one (x, y, w, h) per size."""
    total = sum(sizes)
    if total <= 0 or w <= 0 or h <= 0:
        return [(x, y, 0, 0) for _ in sizes]
    scale = (w * h) / total
    areas = [s * scale for s in sizes]
    rects: list[tuple] = []

    def worst(row, side):
        s = sum(row)
        if s <= 0 or side <= 0:
            return float("inf")
        return max((side * side * max(row)) / (s * s), (s * s) / (side * side * max(1e-12, min(row))))

    i = 0
    while i < len(areas):
        side = min(w, h)
        row = [areas[i]]
        i += 1
        while i < len(areas) and worst(row + [areas[i]], side) <= worst(row, side):
            row.append(areas[i])
            i += 1
        s = sum(row)
        if w >= h:  # lay the row out as a column on the left
            rw = s / h if h else 0
            cy = y
            for a in row:
                rh = a / rw if rw else 0
                rects.append((x, cy, rw, rh))
                cy += rh
            x, w = x + rw, w - rw
        else:  # as a row on top
            rh = s / w if w else 0
            cx = x
            for a in row:
                rw = a / rh if rh else 0
                rects.append((cx, y, rw, rh))
                cx += rw
            y, h = y + rh, h - rh
    return rects


class Tile(NamedTuple):
    name: str
    size: int
    shown: str             # the size in words
    icon: str = "file"     # folder, file, or "" for the remainder
    data: Any = None       # None: nothing to open or to tick
    ticks: bool = False


class Treemap(Gtk.DrawingArea):
    """One folder as rectangles, area by size: folders a darker grey than
    files, ticked ones in the selection's blue with a tick. A click calls
    on_open(data) for a folder and on_tick(data) for a file; with Ctrl, or the
    space bar, it is on_tick for both. Arrows move between tiles."""

    def __init__(self, on_open=None, on_tick=None):
        super().__init__(focusable=True, hexpand=True, vexpand=True, has_tooltip=True)
        self.tiles: list[Tile] = []
        self.rects: list[tuple] = []
        self.picked: list[Any] = []
        self.hover, self.at = -1, 0
        self.on_open, self.on_tick, self.label = on_open, on_tick, ""
        self.set_accessible_role(Gtk.AccessibleRole.IMG)
        self.set_content_height(180)  # with its note it fits the smallest window
        self.set_draw_func(lambda area, *a: area._draw(area, *a))
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda c, x, y: c.get_widget()._point(c.get_widget().tile_at(x, y)))
        motion.connect("leave", lambda c: c.get_widget()._point(-1))
        self.add_controller(motion)
        click = Gtk.GestureClick()
        click.connect("released", lambda c, _n, x, y: c.get_widget()._click(
            x, y, bool(c.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK)))
        self.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda c, key, _code, _state: c.get_widget()._key(key))
        self.add_controller(keys)
        self.connect("query-tooltip", lambda w, x, y, _k, tip: w._tip(x, y, tip))
        self.connect("notify::has-focus", lambda w, _p: w.queue_draw())
        theme.watch(self)

    def set_tiles(self, tiles: list[Tile], picked=(), label: str = ""):
        """Largest first, the remainder last. label is what is on the map."""
        self.tiles, self.hover, self.label = [t for t in tiles if t.size > 0], -1, label or self.label
        self.at = min(self.at, max(0, len(self.tiles) - 1))
        self.set_picked(picked)

    def set_picked(self, picked):
        self.picked = list(picked)
        self._say()
        self.queue_draw()

    # ---- pointing, clicking, keys ------------------------------------------------
    def tile_at(self, x: float, y: float) -> int:
        return next((i for i, (rx, ry, rw, rh) in enumerate(self.rects) if rx <= x < rx + rw and ry <= y < ry + rh), -1)

    def _point(self, i: int):
        if i != self.hover:
            self.hover = i
            self.set_cursor_from_name("pointer" if 0 <= i < len(self.tiles) and self.tiles[i].data else None)
            self.queue_draw()

    def _tip(self, x, y, tip) -> bool:
        i = self.tile_at(x, y)
        if not 0 <= i < len(self.tiles):
            return False
        tip.set_text(f"{printable(self.tiles[i].name)}\n{self.tiles[i].shown}")
        tip.set_tip_area(self._area(i))
        return True

    def _area(self, i: int) -> Gdk.Rectangle:
        area = Gdk.Rectangle()
        area.x, area.y, area.width, area.height = (int(n) for n in self.rects[i])
        return area

    def _click(self, x, y, ctrl: bool):
        i = self.tile_at(x, y)
        if 0 <= i < len(self.tiles):
            self.at = i
            self.grab_focus()
            self.use(self.tiles[i], tick=ctrl or self.tiles[i].icon != "folder")

    def use(self, tile: Tile, tick: bool):
        if tile.data is None:
            return
        if not tick and self.on_open is not None:
            self.on_open(tile.data)
        elif tick and tile.ticks and self.on_tick is not None:
            self.on_tick(tile.data)

    def _key(self, key) -> bool:
        if not self.tiles:
            return False
        step = {Gdk.KEY_Right: 1, Gdk.KEY_Down: 1, Gdk.KEY_Left: -1, Gdk.KEY_Up: -1}.get(key)
        if step:
            self.at = max(0, min(len(self.tiles) - 1, self.at + step))
            self._say()
            self.queue_draw()
        elif key in (Gdk.KEY_space, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            tile = self.tiles[self.at]
            self.use(tile, tick=key == Gdk.KEY_space or tile.icon != "folder")
        else:
            return False
        return True

    def _say(self):
        here = f". {self.tiles[self.at].name}, {self.tiles[self.at].shown}" if self.tiles else ""
        if here and self.tiles[self.at].data in self.picked:
            here += ", ticked"
        describe(self, self.label + here)

    # ---- drawing -----------------------------------------------------------------
    def _draw(self, _area, cr, w, h):
        half, bg, bar = GAP / 2, theme.rgba("bg"), theme.rgba("bar")
        self.rects = squarify([t.size for t in self.tiles], -half, -half, w + GAP, h + GAP)
        px = self.get_pango_context().get_font_description().get_size() / Pango.SCALE * 0.92  # of the page's text
        for i, (tile, (x, y, rw, rh)) in enumerate(zip(self.tiles, self.rects)):
            x, y, rw, rh = x + half, y + half, rw - GAP, rh - GAP
            if rw < 1 or rh < 1:
                continue
            picked = tile.data is not None and tile.data in self.picked
            strength = {"folder": 0.30, "file": 0.15}.get(tile.icon, 0.07)
            if i == self.hover and tile.data is not None:
                strength += 0.10
            rounded(cr, x, y, rw, rh, 4)
            cr.set_source_rgba(*(theme.rgba("rowsel") if picked else theme.mix(bg, bar, strength)))
            cr.fill()
            focused = i == self.at and self.has_focus() and self.get_root().get_focus_visible()
            if picked or focused:
                rounded(cr, x + 1, y + 1, rw - 2, rh - 2, 3)
                cr.set_source_rgba(*theme.rgba("acc"))
                cr.set_line_width(2 if focused or not picked else 1.5)
                cr.stroke()
            self._words(cr, tile, x, y, rw, rh, px, picked)

    def _words(self, cr, tile, x, y, w, h, px, picked):
        """Name and size, only as far as they fit: the tooltip and the list
        have all of it."""
        pad, line = 9, px * 1.38
        if w < 3.6 * px + 2 * pad or h < line + 10:
            return
        cr.save()
        cr.rectangle(x, y, w, h)
        cr.clip()
        left, top = x + pad, y + min(8, (h - line) / 2)
        right = x + w - pad
        tone = theme.rgba("t1" if tile.icon else "t2")
        if picked and w > 7 * px:
            self._tick_box(cr, right - px, top + (line - px) / 2, px)
            right -= px + 6
        if tile.icon and right - left > 6 * px:
            cr.save()
            cr.translate(left, top + (line - px) / 2)
            cr.set_source_rgba(*theme.rgba("t2"))
            draw_icon(cr, tile.icon, px, px, 1.5)
            cr.restore()
            left += px + 6
        _show_text(cr, self, printable(tile.name), left, top, px, Pango.Weight.SEMIBOLD, tone, max_width=right - left)
        if h >= 2 * line + 14:
            _show_text(cr, self, tile.shown, x + pad, top + line + 1, px, color=theme.rgba("t1" if tile.icon else "t2"),
                       max_width=w - 2 * pad)
        cr.restore()

    @staticmethod
    def _tick_box(cr, x, y, size):
        rounded(cr, x, y, size, size, 3)
        cr.set_source_rgba(*theme.rgba("acc"))
        cr.fill()
        cr.save()
        cr.translate(x, y)
        cr.set_source_rgba(*theme.rgba("onacc"))
        draw_icon(cr, "check", size, size, 2.2)
        cr.restore()
