"""Hands and eyes for the tests that use the whole app: real key presses and
clicks through the X server's test extension, and pictures of the screen.

Nothing here is a test. The display is the private one of run-gallery.sh; it
has no window manager, so this also gives windows their place and the focus.
"""

import ctypes
import os
import struct
import subprocess
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkX11", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GdkX11, GLib, Graphene, Gsk, Gtk  # noqa: E402,F401 - GdkX11 gives surfaces get_xid()


def until(done, seconds=30.0) -> bool:
    """Run the main loop until done() is true, or give up."""
    end, context = time.monotonic() + seconds, GLib.MainContext.default()
    while not done():
        if time.monotonic() > end:
            return False
        if not context.iteration(False):
            time.sleep(0.004)
    return True


def settle(seconds=0.15):
    end = time.monotonic() + seconds
    until(lambda: time.monotonic() > end, seconds + 1)


def desktop_like():
    """What a real desktop sets; a bare X server gives DejaVu without hinting."""
    s = Gtk.Settings.get_default()
    s.set_property("gtk-font-name", os.environ.get("FONT", "Ubuntu 11"))
    s.set_property("gtk-xft-antialias", 1)
    s.set_property("gtk-xft-hinting", 1)
    s.set_property("gtk-xft-hintstyle", "hintslight")


# ---- widgets -------------------------------------------------------------------
def inside(widget) -> list:
    """A widget and everything in it, in order."""
    out, child = [widget], widget.get_first_child()
    while child is not None:
        out += inside(child)
        child = child.get_next_sibling()
    return out


def words(widget) -> list[str]:
    """Every text on screen in it."""
    return [w.get_text() for w in inside(widget) if isinstance(w, Gtk.Label) and w.get_mapped() and w.get_text()]


def buttons(widget) -> dict:
    """Its buttons on screen, by their words."""
    return {" ".join(words(b)): b for b in inside(widget) if isinstance(b, Gtk.Button) and b.get_mapped()}


def dialog(title: str = ""):
    """The open small window whose title begins with these words."""
    return next((t for t in Gtk.Window.list_toplevels() if t.get_mapped() and t.get_transient_for() is not None
                 and (t.get_title() or "").startswith(title)), None)


# ---- the X server ------------------------------------------------------------------
class Hands:
    """Presses keys and clicks as a person does, on the window it is told."""

    def __init__(self):
        self.x, self.test = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XStringToKeysym.restype = ctypes.c_ulong
        self.display = ctypes.c_void_p(self.x.XOpenDisplay(None))
        self.window = None

    def _sync(self):
        self.x.XSync(self.display, 0)
        settle(0.06)

    def take(self, window: Gtk.Window, x: int = 0, y: int = 0):
        """Bring a window to the front and give it the keyboard."""
        until(lambda: window.get_mapped() and window.get_width() > 0, 5)
        settle(0.1)
        xid = ctypes.c_ulong(window.get_surface().get_xid())
        self.x.XMoveWindow(self.display, xid, x, y)
        self.x.XRaiseWindow(self.display, xid)
        self.x.XSetInputFocus(self.display, xid, 1, ctypes.c_ulong(0))
        self.window, self.at = window, (x, y)
        self._sync()
        until(window.is_active, 2)

    def centre(self, window: Gtk.Window, over: Gtk.Window):
        """Where a window manager would put a dialog."""
        until(lambda: window.get_mapped() and window.get_width() > 0, 5)
        settle(0.1)
        self.take(window, max(0, (over.get_width() - window.get_width()) // 2),
                  max(0, (over.get_height() - window.get_height()) // 2))

    def key(self, combination: str):
        """"Return", "Alt+2", "Control+Shift+slash"."""
        codes = []
        for name in combination.split("+"):
            name = {"Alt": "Alt_L", "Control": "Control_L", "Shift": "Shift_L"}.get(name, name)
            codes.append(self.x.XKeysymToKeycode(self.display, ctypes.c_ulong(self.x.XStringToKeysym(name.encode()))))
        for code in codes:
            self.test.XTestFakeKeyEvent(self.display, code, 1, ctypes.c_ulong(0))
        for code in reversed(codes):
            self.test.XTestFakeKeyEvent(self.display, code, 0, ctypes.c_ulong(0))
        self._sync()

    def write(self, letters: str):
        for letter in letters:
            self.key({" ": "space", ".": "period", "/": "slash", "-": "minus"}.get(letter, letter))

    def click(self, widget: Gtk.Widget, button: int = 1):
        """In the middle of a widget of the window that was taken."""
        spot = widget.translate_coordinates(self.window, widget.get_width() / 2, widget.get_height() / 2)
        self.point(*spot)
        self.test.XTestFakeButtonEvent(self.display, button, 1, ctypes.c_ulong(0))
        self.test.XTestFakeButtonEvent(self.display, button, 0, ctypes.c_ulong(0))
        self._sync()

    def point(self, x: float, y: float):
        edge = self.window.get_surface_transform()
        self.test.XTestFakeMotionEvent(self.display, -1, int(self.at[0] + edge[0] + x), int(self.at[1] + edge[1] + y),
                                       ctypes.c_ulong(0))
        self._sync()


class Easel:
    """Draws windows as a desktop with a compositor shows them, a dialog with
    round corners and a shadow, which a bare X server cannot do. The drawing
    is a window of its own, which is then photographed."""

    def __init__(self, hands: Hands):
        self.hands, self.sheet = hands, Gtk.Picture(can_shrink=False)
        self.window = Gtk.Window(child=self.sheet, decorated=False)

    def draw(self, path: Path, below: Gtk.Widget, top: Gtk.Widget | None = None):
        # The pointer rests where it would colour no row. Without a compositor
        # GTK draws a frame of its own around a dialog; the shadow replaces it.
        self.hands.point(1, 1)
        if top is not None and "solid-csd" in top.get_css_classes():
            top.remove_css_class("solid-csd")
            settle(0.2)
        width, height = below.get_width(), below.get_height()
        shot = Gtk.Snapshot()
        self._paint(shot, below, 0, 0)
        if isinstance(top, Gtk.Popover):
            self._paint(shot, top, top.get_surface().get_position_x(), top.get_surface().get_position_y())
        elif top is not None:
            x, y = (width - top.get_width()) // 2, (height - top.get_height()) // 2
            edge = Gsk.RoundedRect()
            edge.init_from_rect(Graphene.Rect().init(x, y, top.get_width(), top.get_height()), 8)
            for alpha, down, blur in ((0.30, 12, 40), (0.18, 2, 6)):
                shade = Gdk.RGBA()
                shade.alpha = alpha
                shot.append_outset_shadow(edge, shade, 0, down, 0, blur)
            shot.push_rounded_clip(edge)
            self._paint(shot, top, x, y)
            shot.pop()
        self.sheet.set_paintable(shot.to_paintable(Graphene.Size().init(width, height)))
        self.window.set_default_size(width, height)
        self.window.set_visible(True)
        settle(0.1)
        xid = self.window.get_surface().get_xid()
        self.hands.x.XMoveWindow(self.hands.display, ctypes.c_ulong(xid), 0, 0)
        self.hands.x.XRaiseWindow(self.hands.display, ctypes.c_ulong(xid))
        self.hands._sync()
        settle(0.15)
        subprocess.run(["xwd", "-id", str(xid), "-silent", "-out", str(path)], check=True)
        self.window.set_visible(False)

    @staticmethod
    def _paint(shot, widget, x, y):
        shot.save()
        shot.translate(Graphene.Point().init(x, y))
        Gtk.WidgetPaintable.new(widget).snapshot(shot, widget.get_width(), widget.get_height())
        shot.restore()


# ---- the screen ------------------------------------------------------------------
def shoot(path: Path):
    """The whole screen as an .xwd file."""
    settle(0.35)
    subprocess.run(["xwd", "-root", "-silent", "-out", str(path)], check=True)


def pixel(dump: bytes, x: int, y: int) -> str:
    """One pixel of an xwd dump, as "#RRGGBB"."""
    head = struct.unpack(">25I", dump[:100])
    at = head[0] + head[19] * 12 + y * head[12] + x * (head[11] // 8)
    blue, green, red = dump[at:at + 3]
    return f"#{red:02X}{green:02X}{blue:02X}"


def screen() -> bytes:
    settle(0.35)
    return subprocess.run(["xwd", "-root", "-silent"], check=True, capture_output=True).stdout
