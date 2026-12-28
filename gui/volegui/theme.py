# Vole GUI - the design tokens and the application stylesheet.
#
# design/DESIGN.md is the record; one place here holds every color it lists.
# The stylesheet redefines libadwaita's named colors from the tokens and adds
# Vole's own classes; cairo widgets ask rgba() for the same tokens, so a color
# always means the same thing. The sheet follows the system's light/dark and
# high contrast settings through Adw.StyleManager.
#
# This module imports nothing from the rest of the package, so the askpass
# helper (a separate small program) can load it too.

from __future__ import annotations

import os
import weakref

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk, Pango  # noqa: E402

TOKENS = {
    #            light      dark
    "side":     ("#F3F4F6", "#1A1C1F"),  # sidebar
    "bg":       ("#FFFFFF", "#212428"),  # content, dialogs
    "hover":    ("#F1F3F5", "#2A2E33"),  # row hover, segmented track
    "sel":      ("#E4E7EB", "#31363C"),  # current sidebar item
    "rowsel":   ("#EDF2F9", "#283344"),  # ticked row, area being worked on
    "line":     ("#E5E8EB", "#33383E"),  # hairlines
    "ctl":      ("#7E858E", "#7A828C"),  # borders of checkboxes, inputs, switches
    "btn":      ("#FFFFFF", "#2C3136"),  # secondary button
    "btnline":  ("#C9CED4", "#474D55"),  # its border
    "t1":       ("#1B1F24", "#E8EAED"),  # text
    "t2":       ("#4C535B", "#B4BAC2"),  # descriptions, column headers
    "t3":       ("#636A73", "#979EA8"),  # waiting, hints, sidebar headings; never on sel
    "acc":      ("#1D4F91", "#8DB4E8"),  # filled button, ticks, focus, links, progress
    "onacc":    ("#FFFFFF", "#14181D"),
    "track":    ("#E3E6EA", "#363C43"),  # meters, sparklines
    "bar":      ("#6F7A87", "#838C97"),
    "warn":     ("#8A5100", "#E6B062"),  # warning text and icon
    "warnfill": ("#AB6E12", "#E6B062"),  # a full meter
    "warnbg":   ("#FBF5EA", "#2D2A23"),  # notice box
    "warnline": ("#EAD9B8", "#514631"),
    "red":      ("#B3261E", "#C93F35"),  # the final removal button (white text)
    "redtx":    ("#B3261E", "#F08A80"),  # failure text
    "disabled": ("#A2A8B0", "#626972"),  # unusable controls only, never information
}

MARGIN = 24          # content margin, left and right
WIDTH = 1120         # widest the band and the table get, together
BASE_FONT = 14.667   # pixels of an 11 point font at 96 dpi: scale() is 1 there

_provider: Gtk.CssProvider | None = None
_painted: "weakref.WeakSet[Gtk.Widget]" = weakref.WeakSet()
_fitted: "weakref.WeakSet[Gtk.Widget]" = weakref.WeakSet()
_listening = False


def is_dark() -> bool:
    return Adw.StyleManager.get_default().get_dark()


def hex_of(token: str) -> str:
    if token == "btnline" and Adw.StyleManager.get_default().get_high_contrast():
        token = "ctl"
    return TOKENS[token][1 if is_dark() else 0]


def rgba(token: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    """A token as cairo source components, for the current light/dark setting."""
    h = hex_of(token)
    return (int(h[1:3], 16) / 255.0, int(h[3:5], 16) / 255.0, int(h[5:7], 16) / 255.0, alpha)


def mix(a: tuple, b: tuple, t: float) -> tuple[float, float, float, float]:
    """Blend two rgba tuples; t=0 gives a, t=1 gives b."""
    t = max(0.0, min(1.0, t))
    return tuple(x + (y - x) * t for x, y in zip(a, b))  # type: ignore[return-value]


def watch(widget: Gtk.Widget):
    """Redraw this cairo widget when the light/dark setting changes."""
    _painted.add(widget)


def watch_scale(widget):
    """Call widget.fit() when the system's text size changes."""
    global _listening
    _fitted.add(widget)
    settings = Gtk.Settings.get_default()
    if settings is not None and not _listening:
        _listening = True
        for name in ("gtk-font-name", "gtk-xft-dpi"):
            settings.connect(f"notify::{name}", lambda *_: [w.fit() for w in list(_fitted)])


def reduced_motion() -> bool:
    settings = Gtk.Settings.get_default()
    return settings is not None and not settings.get_property("gtk-enable-animations")


def scale() -> float:
    """How much larger the system's text is than the usual 11 points. Column
    widths and breakpoints are multiplied by it, so 200% text gets the layout
    of a window half as wide instead of clipped columns."""
    settings = Gtk.Settings.get_default()
    if settings is None:
        return 1.0
    font = Pango.FontDescription.from_string(settings.get_property("gtk-font-name") or "Sans 11")
    size = font.get_size() / Pango.SCALE or 11.0
    if not font.get_size_is_absolute():
        dpi = settings.get_property("gtk-xft-dpi")
        size *= (dpi / 1024.0 if dpi > 0 else 96.0) / 72.0
    return max(0.8, size / BASE_FONT)


def px(n: float) -> int:
    """A width given for normal text, at the current text size."""
    return round(n * scale())


def stylesheet() -> str:
    defs = "\n".join(f"@define-color vole_{name} {hex_of(name)};" for name in TOKENS)
    # The chosen half of a segmented switch must stand out from its track; on
    # dark, btn and hover are too close for that.
    defs += "\n@define-color vole_segon %s;" % ("#3A4047" if is_dark() else hex_of("btn"))
    return defs + CSS


def install():
    """Load the stylesheet for the default display and keep it in step with
    the system's settings. Safe to call more than once."""
    global _provider
    display = Gdk.Display.get_default()
    if display is None or _provider is not None:
        return
    Adw.init()
    manager = Adw.StyleManager.get_default()
    # VOLE_GUI_COLOR_SCHEME=light|dark overrides the system setting (used for
    # screenshots; libadwaita 1.1 has no switch of its own for this).
    forced = os.environ.get("VOLE_GUI_COLOR_SCHEME", "")
    if forced in ("light", "dark"):
        manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK if forced == "dark" else Adw.ColorScheme.FORCE_LIGHT)
    _provider = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(display, _provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _reload()
    manager.connect("notify::dark", _reload)
    manager.connect("notify::high-contrast", _reload)


def _reload(*_):
    if _provider is None:
        return
    _provider.load_from_data(stylesheet().encode())
    for w in list(_painted):
        w.queue_draw()


# Flat: only dialogs and popovers have a shadow, nothing has a gradient.
# Sizes of type are in em (1 body, 0.86 caption, 1.14 dialog title, 1.86
# headline) so the system's text scaling reaches all of it.
CSS = """
/* ---- libadwaita's named colors, from the tokens ------------------------ */
@define-color window_bg_color @vole_bg;
@define-color window_fg_color @vole_t1;
@define-color view_bg_color @vole_bg;
@define-color view_fg_color @vole_t1;
@define-color headerbar_bg_color @vole_bg;
@define-color headerbar_fg_color @vole_t1;
@define-color headerbar_border_color @vole_line;
@define-color headerbar_backdrop_color @vole_bg;
@define-color headerbar_shade_color @vole_line;
@define-color card_bg_color @vole_bg;
@define-color card_fg_color @vole_t1;
@define-color card_shade_color @vole_line;
@define-color dialog_bg_color @vole_bg;
@define-color dialog_fg_color @vole_t1;
@define-color popover_bg_color @vole_bg;
@define-color popover_fg_color @vole_t1;
@define-color shade_color alpha(@vole_t1, 0);
@define-color scrollbar_outline_color alpha(@vole_t1, 0);
@define-color accent_color @vole_acc;
@define-color accent_bg_color @vole_acc;
@define-color accent_fg_color @vole_onacc;
@define-color destructive_color @vole_redtx;
@define-color destructive_bg_color @vole_red;
@define-color destructive_fg_color #FFFFFF;
@define-color success_color @vole_t1;
@define-color success_bg_color @vole_t1;
@define-color success_fg_color @vole_bg;
@define-color warning_color @vole_warn;
@define-color warning_bg_color @vole_warnfill;
@define-color warning_fg_color @vole_bg;
@define-color error_color @vole_redtx;
@define-color error_bg_color @vole_red;
@define-color error_fg_color #FFFFFF;

window, window.background { background-color: @vole_bg; color: @vole_t1; }
window.vole-dialog { background-color: @vole_bg; border-radius: 8px; }
/* The hairline is drawn inside the window, so a dialog has an edge with and
   without a compositor. */
.vole-sheet { border: 1px solid @vole_line; border-radius: 8px; }
window.solid-csd .vole-sheet, window.maximized .vole-sheet { border-radius: 0; }
selection { background-color: alpha(@vole_acc, 0.28); color: @vole_t1; }
separator { background-color: @vole_line; min-height: 1px; min-width: 1px; }

/* ---- type -------------------------------------------------------------- */
.vole-figure { font-size: 1.86em; font-weight: 600; letter-spacing: -0.012em; font-feature-settings: "tnum"; }
.vole-dialog-title { font-size: 1.14em; font-weight: 600; font-feature-settings: "tnum"; }
.vole-wrap { line-height: 1.35; }
.vole-figure.vole-wrap { line-height: 1.22; }
.vole-cap { font-size: 0.86em; }
.vole-b { font-weight: 600; }
.vole-t1 { color: @vole_t1; }
.vole-t2 { color: @vole_t2; }
.vole-t3 { color: @vole_t3; }
.vole-warn { color: @vole_warn; }
.vole-redtx { color: @vole_redtx; }
.vole-num { font-feature-settings: "tnum"; }
.vole-mono { font-family: monospace; font-size: 0.92em; }

/* ---- buttons ----------------------------------------------------------- */
button.vole-btn {
  min-height: 26px; min-width: 58px; padding: 2px 14px; border-radius: 6px; font-weight: 400;
  border: 1px solid @vole_btnline; background-image: none; box-shadow: none;
  background-color: @vole_btn; color: @vole_t1; font-feature-settings: "tnum";
}
button.vole-btn:hover { background-color: mix(@vole_btn, @vole_t1, 0.05); }
button.vole-btn:active { background-color: mix(@vole_btn, @vole_t1, 0.11); }
button.vole-btn:disabled { color: @vole_disabled; border-color: @vole_line; }
/* libadwaita fades what is disabled; the tokens already say how it looks. */
button:disabled, checkbutton:disabled, entry:disabled { opacity: 1; filter: none; }
button.vole-btn.vole-primary { background-color: @vole_acc; border-color: @vole_acc; color: @vole_onacc; font-weight: 600; }
button.vole-btn.vole-primary:hover { background-color: mix(@vole_acc, @vole_onacc, 0.12); border-color: mix(@vole_acc, @vole_onacc, 0.12); }
button.vole-btn.vole-primary:active { background-color: mix(@vole_acc, @vole_onacc, 0.22); border-color: mix(@vole_acc, @vole_onacc, 0.22); }
button.vole-btn.vole-primary:disabled { background-color: @vole_track; border-color: @vole_track; color: @vole_disabled; }
button.vole-btn.vole-destructive { background-color: @vole_red; border-color: @vole_red; color: #FFFFFF; font-weight: 600; }
button.vole-btn.vole-destructive:hover { background-color: mix(@vole_red, #000000, 0.12); border-color: mix(@vole_red, #000000, 0.12); }
button.vole-btn.vole-destructive:active { background-color: mix(@vole_red, #000000, 0.24); border-color: mix(@vole_red, #000000, 0.24); }
button.vole-btn.vole-destructive:disabled { background-color: @vole_track; border-color: @vole_track; color: @vole_disabled; }
button.vole-btn.vole-small-btn { min-height: 22px; min-width: 0; padding: 2px 12px; }

/* Text you can press: a link inside a row, a step in a breadcrumb. */
button.vole-link, button.vole-quiet {
  min-height: 24px; min-width: 0; padding: 0; margin: 0; border: none; border-radius: 4px;
  box-shadow: none; background: none; color: @vole_acc; font-weight: 400;
}
button.vole-quiet { color: @vole_t2; padding: 0 4px; }
button.vole-outset { margin-left: -8px; }  /* a lone icon at the margin, as far out as a row's hover */
button.vole-link:hover { text-decoration: underline; }
button.vole-quiet:hover { color: @vole_t1; background-color: @vole_hover; }
button.vole-link:disabled, button.vole-quiet:disabled { color: @vole_disabled; }
button.vole-here, button.vole-here:hover { color: @vole_t1; font-weight: 600; text-decoration: none; }

button.vole-icon, menubutton.vole-icon > button {
  min-height: 28px; min-width: 28px; padding: 0; border-radius: 6px; border: none;
  box-shadow: none; background: none; color: @vole_t2;
}
button.vole-icon:hover, menubutton.vole-icon > button:hover, menubutton.vole-icon > button:checked {
  background-color: @vole_sel; color: @vole_t1;
}
button.vole-chevron {
  min-height: 24px; min-width: 20px; padding: 0; margin: 0 0 0 -4px; border-radius: 4px; border: none;
  box-shadow: none; background: none; color: @vole_t2;
}
button.vole-chevron.vole-tail { margin: 0 -4px 0 0; }  /* at the right end of a row */
button.vole-chevron:hover { background-color: @vole_sel; color: @vole_t1; }

/* One focus ring for everything the keyboard can reach. */
button.vole-btn:focus:focus-visible, button.vole-link:focus:focus-visible, button.vole-quiet:focus:focus-visible,
button.vole-icon:focus:focus-visible, button.vole-seg:focus:focus-visible, button.vole-head:focus:focus-visible,
menubutton.vole-icon > button:focus:focus-visible, dropdown > button:focus:focus-visible {
  outline: 2px solid @vole_acc; outline-offset: 2px;
}

/* ---- segmented switch -------------------------------------------------- */
.vole-segs { background-color: @vole_hover; border-radius: 6px; padding: 2px; }
button.vole-seg {
  min-height: 22px; min-width: 0; padding: 2px 12px; border-radius: 4px; border: 1px solid transparent;
  box-shadow: none; background: none; color: @vole_t2; font-weight: 400;
}
button.vole-seg:hover { color: @vole_t1; }
button.vole-seg.current { background-color: @vole_segon; border-color: @vole_btnline; color: @vole_t1; font-weight: 600; }

windowcontrols { border-spacing: 8px; }
windowcontrols > button { min-height: 24px; min-width: 24px; padding: 0; margin: 0; background: none; box-shadow: none; border: none; }
windowcontrols > button > image {
  background-color: @vole_hover; color: @vole_t2; border-radius: 99px; padding: 4px; margin: 0; -gtk-icon-size: 16px;
}
windowcontrols > button:hover > image { background-color: @vole_sel; color: @vole_t1; }

/* ---- inputs ------------------------------------------------------------ */
entry, entry.search, entry.password {
  min-height: 30px; border-radius: 6px; background-color: @vole_btn; color: @vole_t1;
  border: 1px solid @vole_ctl; box-shadow: none; outline: 0 solid transparent; padding: 0 9px;
}
entry:focus-within { border-color: @vole_acc; outline: 1px solid @vole_acc; outline-offset: 0; }
entry > text > placeholder, entry.search > text > placeholder { color: @vole_t3; opacity: 1; }
entry image, entry.search > image { color: @vole_t3; opacity: 1; }

checkbutton { padding: 0; }
checkbutton:focus:focus-visible { outline: 2px solid @vole_acc; outline-offset: 2px; border-radius: 4px; }
checkbutton > label { margin-left: 8px; }
check {
  min-width: 14px; min-height: 14px; padding: 1px; margin: 0; border-radius: 4px;
  background-color: @vole_btn; background-image: none; border: 1px solid @vole_ctl; box-shadow: none;
  color: transparent; -gtk-icon-size: 14px;
}
check:hover { border-color: @vole_t2; background-color: @vole_btn; }
check:checked, check:checked:hover, check:indeterminate, check:indeterminate:hover {
  background-color: @vole_acc; border-color: @vole_acc; color: @vole_onacc; box-shadow: none; background-image: none;
}
check:disabled { background-color: transparent; border-color: @vole_disabled; }
check:checked:disabled { background-color: @vole_disabled; border-color: @vole_disabled; }

switch {
  border-radius: 99px; background-color: @vole_btn; border: 1px solid @vole_ctl; box-shadow: none;
  min-width: 32px; min-height: 18px; padding: 0;
}
switch:focus:focus-visible { outline: 2px solid @vole_acc; outline-offset: 2px; }
switch > slider {
  min-width: 12px; min-height: 12px; border-radius: 99px; background-color: @vole_ctl;
  border: none; box-shadow: none; margin: 3px;
}
switch:checked, switch:checked:hover { background-color: @vole_acc; border-color: @vole_acc; }
switch:checked > slider { background-color: @vole_onacc; }
switch:disabled { opacity: 0.5; filter: none; }

dropdown > button {
  min-height: 30px; padding: 0 10px; border-radius: 6px; background: @vole_btn; box-shadow: none;
  border: 1px solid @vole_btnline; color: @vole_t1; font-weight: 400;
}
dropdown > button:hover { background-color: mix(@vole_btn, @vole_t1, 0.05); }

popover > contents {
  background-color: @vole_bg; color: @vole_t1; border: 1px solid @vole_line;
  border-radius: 8px; padding: 6px; box-shadow: 0 4px 16px alpha(#12161B, 0.18);
}
popover > arrow { background-color: @vole_bg; border: 1px solid @vole_line; }
popover modelbutton { border-radius: 6px; min-height: 28px; padding: 0 10px; }
popover modelbutton check { margin-right: 8px; }
popover modelbutton accelerator { color: @vole_t3; margin-left: 24px; }
popover modelbutton:hover, popover modelbutton:selected, popover listview > row:hover { background-color: @vole_hover; }
popover listview > row { border-radius: 6px; }
popover listview > row:selected { background-color: @vole_rowsel; color: @vole_t1; }

tooltip, tooltip.background { background-color: @vole_t1; color: @vole_bg; border-radius: 6px; box-shadow: none; border: none; }
tooltip label { color: @vole_bg; }

toast {
  background-color: @vole_t1; color: @vole_bg; border: none; border-radius: 6px; box-shadow: none;
  margin-bottom: 40px; padding: 2px 6px;
}
toast label { font-weight: 400; color: @vole_bg; }
toast button { color: @vole_bg; box-shadow: none; background: none; }

scrolledwindow > undershoot, scrolledwindow > overshoot { background: none; box-shadow: none; }
scrollbar { background: none; border: none; }
scrollbar > range > trough > slider { background-color: @vole_ctl; min-width: 5px; min-height: 5px; border-radius: 99px; }
textview, textview > text { background-color: transparent; color: @vole_t1; }
.vole-plan { background-color: @vole_bg; border: 1px solid @vole_line; border-radius: 6px; }

/* ---- window ------------------------------------------------------------ */
.vole-sidebar { background-color: @vole_side; border-right: 1px solid @vole_line; }
.vole-nav-heading { font-size: 0.86em; font-weight: 600; color: @vole_t3; }
button.vole-nav {
  min-height: 28px; padding: 2px 0; border-radius: 6px; border: none;
  box-shadow: none; background: none; color: @vole_t2; font-weight: 400;
}
button.vole-nav:hover { color: @vole_t1; background-color: alpha(@vole_sel, 0.55); }
button.vole-nav.current, button.vole-nav.current:hover { background-color: @vole_sel; color: @vole_t1; font-weight: 600; }
button.vole-nav.current .vole-nav-note { font-weight: 400; }
button.vole-nav:focus:focus-visible { outline: 2px solid @vole_acc; outline-offset: -2px; }
button.vole-nav:disabled { color: @vole_disabled; }
.vole-statusline { min-height: 31px; border-top: 1px solid @vole_line; }

/* ---- table ------------------------------------------------------------- */
.vole-table-head { min-height: 29px; border-bottom: 1px solid @vole_line; margin-bottom: 4px; }
.vole-table-head label { font-size: 0.86em; font-weight: 600; color: @vole_t2; }
button.vole-head { min-height: 22px; min-width: 0; padding: 0; margin: 0; border: none; border-radius: 4px; box-shadow: none; background: none; }
button.vole-head:hover label, .vole-table-head .sorted label { color: @vole_t1; }
list.vole-table { background: none; margin: 0 -8px; min-width: 16px; }
list.vole-table > row {
  padding: 0 8px; margin: 0; border-radius: 6px; background: none; color: @vole_t1; min-height: 0;
  outline-offset: -2px; transition: none;
}
list.vole-table > row:focus:focus-visible { outline: 2px solid @vole_acc; outline-offset: -2px; }
.vole-line { min-height: 36px; padding: 2px 0; }
.vole-line.two { min-height: 44px; }
list.vole-table > row.activatable:hover, list.vole-table > row.open { background-color: @vole_hover; }
list.vole-table > row.activatable:active { background-color: @vole_sel; }
list.vole-table > row.picked, list.vole-table > row.picked:hover, list.vole-table > row.working { background-color: @vole_rowsel; }
list.vole-table > separator { margin: 4px 8px; }
row.strong .vole-name, row.working .vole-name, row.strong .vole-cell-end label, row.working .vole-cell-end label { font-weight: 600; }
row.waiting label { color: @vole_t3; }
.vole-pathrow { min-height: 26px; }
.vole-letter { background-color: @vole_track; color: @vole_t2; border-radius: 6px; font-size: 0.86em; font-weight: 600; }

/* ---- notice ------------------------------------------------------------ */
.vole-notice { border: 1px solid @vole_line; border-radius: 8px; padding: 9px 9px 9px 13px; }
.vole-notice.warn { background-color: @vole_warnbg; border-color: @vole_warnline; }
"""
