# Vole GUI - small shared helpers: numbers, dates, paths, questions, toasts.

from __future__ import annotations

import os
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .engine import NO_REASON  # noqa: E402
from .widgets import NBSP, ConfirmDialog, Sheet, printable  # noqa: E402

APP_ID = "io.github.vole.Vole"


# ---- numbers -----------------------------------------------------------------
def _amount(n: float, base: int, fine: str) -> str:
    """Whole units below `fine`, three significant figures from there on."""
    n = max(0.0, float(n or 0))
    units = ("B", "KB", "MB", "GB", "TB")
    at = 0
    precise = False
    while True:
        precise = units.index(fine) <= at
        digits = (2 if n < 9.995 else 1 if n < 99.95 else 0) if precise else 0
        if round(n, digits) < 1000 or at == len(units) - 1:
            break
        n, at = n / base, at + 1
    return f"{n:,.{digits}f}{NBSP}{units[at]}"


def human_bytes(n: float) -> str:
    """Storage, base 1000 like the engine and the system's own tools:
    512 KB, 106 MB, 1.16 GB, 26.4 GB, 457 GB, 1.34 TB."""
    return _amount(n, 1000, "GB")


def human_kb(kb: float) -> str:
    """The engine counts in units of 1024 bytes."""
    return human_bytes(float(kb or 0) * 1024)


def human_mem(n: float) -> str:
    """Memory, base 1024 as it is sold: 640 MB, 4.20 GB, 62.6 GB."""
    return _amount(n, 1024, "GB")


def human_rate(mb_per_s: float) -> str:
    """The engine's MiB per second as 41 KB/s, 2.41 MB/s."""
    return _amount(float(mb_per_s or 0) * 1024 * 1024, 1000, "MB") + "/s"


def plural(n: int, one: str, many: str = "") -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


# ---- the engine's words ---------------------------------------------------------
# How the engine's own report looks: headings, and rows that are indented or
# start with one of its icons. None of that says why a run broke off.
_ICONS = "➤✓○●◎⊙☻⚙•↳="
_HEADINGS = ("Purge Project Build Output", "Optimize", "Performance diagnosis", "Dry Run Mode, Preview only, no deletions")


def why_ended(log: list[str], status: int) -> str:
    """Why a run broke off, as a sentence: what the engine said last, unless
    that was only part of its report."""
    if status < 0 or status >= 128:
        return "The system ended it."
    for line in reversed(log):
        if line[:1].isspace() or line[:1] in _ICONS or line in _HEADINGS or not any(c.isalnum() for c in line):
            continue
        line = line.strip()[:240]
        return line if line[-1] in ".!?" else line + "."
    return NO_REASON


# ---- dates -------------------------------------------------------------------
def ago(epoch: float) -> str:
    """How long ago, in days: Today, Yesterday, 3 days ago, 5 months ago."""
    if not epoch:
        return "Not known"
    days = (_midnight(time.time()) - _midnight(float(epoch))) // 86400
    if days <= 0:
        return "Today"
    if days == 1:
        return "Yesterday"
    for size, one in ((365, "year"), (30, "month"), (7, "week")):
        if days >= size:
            return plural(int(days // size), one) + " ago"
    return plural(int(days), "day") + " ago"


def _midnight(epoch: float) -> int:
    """Local midnight, on a scale where every day has 86400 seconds."""
    t = time.localtime(epoch)
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 12, 0, 0, 0, 0, 0)) // 86400 * 86400)


def since(epoch: float) -> str:
    """For something that just happened: just now, 1 minute ago, 3 hours ago."""
    seconds = max(0, time.time() - float(epoch))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return plural(int(seconds // 60), "minute") + " ago"
    if seconds < 86400:
        return plural(int(seconds // 3600), "hour") + " ago"
    return ago(epoch).lower()


# ---- paths -------------------------------------------------------------------
def display_path(path: str) -> str:
    """A path as people read it, safe to show whatever bytes it holds. Never
    hand the result back to the engine."""
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home + "/"):
        path = "~" + path[len(home):]
    return printable(path.replace("\n", "\ufffd"))


def open_path(path: str):
    try:
        Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)
    except GLib.Error:
        pass


# ---- small windows -------------------------------------------------------------
def esc(s: str) -> str:
    return GLib.markup_escape_text(printable(s))


def confirm(parent: Gtk.Window, title: str, body: str, action: str, on_yes, destructive: bool = True,
            **more) -> ConfirmDialog:
    """A question; on_yes() runs only for the action button. `more` are the
    other arguments of widgets.ConfirmDialog (items, rest, trash, password)."""
    dlg = ConfirmDialog(parent, title, body, action, on_yes, destructive=destructive, **more)
    dlg.present()
    return dlg


def info_dialog(parent: Gtk.Window, title: str, body: str) -> Sheet:
    dlg = Sheet(parent, title, body)
    dlg.add_button("Close", "primary", dlg.close, default=True)
    dlg.present()
    return dlg


def text_window(parent: Gtk.Window, title: str, body: str, width: int = 760, height: int = 560) -> Sheet:
    """A plain read-only text view, for engine output shown verbatim."""
    win = Sheet(parent, title, "", width=width, height=height, resizable=True)
    view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True)
    view.add_css_class("vole-mono")
    for side in ("left", "right", "top", "bottom"):
        getattr(view, f"set_{side}_margin")(12)
    view.get_buffer().set_text(printable(body.replace("\t", "    ")))
    sw = Gtk.ScrolledWindow(vexpand=True)
    sw.add_css_class("vole-plan")
    sw.set_child(view)
    win.body.set_vexpand(True)
    win.body.append(sw)
    win.add_button("Close", "primary", win.close, default=True)
    return win


def toast(widget: Gtk.Widget, message: str):
    """A passing remark at the bottom of the window, for what needs no answer."""
    win = widget.get_root()
    overlay = getattr(win, "toasts", None)
    if overlay is not None:
        overlay.add_toast(Adw.Toast(title=esc(message), timeout=4))
