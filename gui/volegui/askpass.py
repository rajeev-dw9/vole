#!/usr/bin/python3
# Vole GUI - askpass helper.
#
# sudo runs this program (SUDO_ASKPASS) when it needs a password and there is
# no terminal. It shows one dialog and prints what was typed to stdout, which
# only sudo reads; the Vole window and the engine never see it. Exit status 1
# means no password was given, which sudo treats as a failed authentication:
# the engine then leaves the system's files alone and carries on with the rest.
# That is what "Skip these" does. "Stop" ends the whole run instead, before
# anything has been removed.
#
# The dialog wears the app's design (the same stylesheet, light or dark with
# the system). If the stylesheet cannot be loaded the dialog still works.

import os
import signal
import sys

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

TITLE = "Enter your password"
WHY = ("Some of what you ticked belongs to the system, so only an administrator can remove it. "
       "Vole passes your password to sudo and does not keep it.")
SKIP = "If you skip these, Vole removes the rest of what you ticked."
WRONG = "That password was not accepted. Try again."


def _load_theme() -> bool:
    """The app's stylesheet. This file is run by its path, not as part of
    the package, so the package's folder is added to the search path."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from volegui import theme

        theme.install()
        return True
    except Exception:  # noqa: BLE001 - a plain dialog is better than none
        return False


def _asked_before() -> bool:
    """Whether this sudo has already asked: it runs this program again after a
    wrong password without saying so. A marker in the session's private folder,
    named after the sudo process, remembers that; it holds nothing."""
    folder = os.environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isdir(folder):
        return False
    prefix = "vole-asked-"
    try:
        for name in os.listdir(folder):  # those of sudo processes long gone
            if name.startswith(prefix) and not os.path.exists("/proc/" + name[len(prefix):].partition("-")[0]):
                os.unlink(os.path.join(folder, name))
        parent = os.getppid()
        with open(f"/proc/{parent}/stat", encoding="utf-8", errors="replace") as f:
            started = f.read().rpartition(")")[2].split()[19]  # tells a reused process number apart
        os.close(os.open(os.path.join(folder, f"{prefix}{parent}-{started}"),
                         os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return True
    except (OSError, IndexError):
        pass
    return False


def _stop_run():
    """End the run that asked. The engine leads this session and traps the
    signal; it acts on it as soon as sudo has returned."""
    try:
        leader = os.getsid(0)
        if leader != os.getpid():
            os.kill(leader, signal.SIGINT)
    except OSError:
        pass


def _label(words: str, *css: str) -> Gtk.Label:
    lb = Gtk.Label(xalign=0, wrap=True, max_width_chars=48)
    lb.set_text(words)
    for c in ("vole-wrap", *css):
        lb.add_css_class(c)
    return lb


def main() -> int:
    # The app stops a run by signalling every process of it, this one too.
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    again = _asked_before()
    # sudo's own words when they say something ("Verification code:"), not the
    # prompt the engine passes along.
    prompt = (sys.argv[1] if len(sys.argv) > 1 else "").strip().rstrip(":")
    if not prompt or prompt.startswith("Vole"):
        prompt = "Password"
    result = {"text": None}
    loop = GLib.MainLoop()
    Gtk.init()
    themed = _load_theme()

    if themed:
        # A window without a title bar, like the app's own dialogs: the
        # sentence in it is its title.
        from gi.repository import Adw

        win = Adw.Window(title=TITLE, resizable=False, modal=True)
        win.add_css_class("vole-dialog")
    else:
        win = Gtk.Window(title=TITLE, resizable=False, modal=True)
    win.set_default_size(440, -1)
    frame = Gtk.Box()
    frame.add_css_class("vole-sheet")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True,
                  margin_top=23, margin_bottom=23, margin_start=23, margin_end=23)
    frame.append(box)
    handle = Gtk.WindowHandle()
    handle.set_child(_label(TITLE, "vole-dialog-title"))
    box.append(handle)
    box.append(_label(WHY, "vole-t2"))
    caption = _label(prompt, "vole-cap", "vole-b")
    caption.set_margin_top(12)
    box.append(caption)
    entry = Gtk.PasswordEntry(show_peek_icon=True, activates_default=True)
    entry.update_property([Gtk.AccessibleProperty.LABEL], [prompt])
    box.append(entry)
    if again:
        wrong = _label(WRONG, "vole-redtx")
        wrong.set_accessible_role(Gtk.AccessibleRole.ALERT)
        box.append(wrong)
    skip_note = _label(SKIP, "vole-cap", "vole-t2")
    skip_note.set_margin_top(6)
    box.append(skip_note)
    buttons = Gtk.Box(spacing=8, margin_top=14)
    stop = Gtk.Button(label="Stop")
    stop.set_tooltip_text("End the run. Nothing has been removed yet.")
    skip = Gtk.Button(label="Skip these")
    ok = Gtk.Button(label="Continue")
    for b, kind in ((stop, "vole-secondary"), (skip, "vole-secondary"), (ok, "vole-primary")):
        b.add_css_class("vole-btn")
        b.add_css_class(kind)
        buttons.append(b)
    skip.set_hexpand(True)
    skip.set_halign(Gtk.Align.END)
    box.append(buttons)
    if themed:
        win.set_content(frame)
    else:
        win.set_child(frame)
    win.set_default_widget(ok)

    def accept(*_):
        if entry.get_text():
            result["text"] = entry.get_text()
            loop.quit()

    def close(*_):
        loop.quit()
        return False

    def halt(*_):
        _stop_run()
        loop.quit()

    def key(_c, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            loop.quit()
            return True
        return False

    keys = Gtk.EventControllerKey()
    keys.connect("key-pressed", key)
    win.add_controller(keys)
    ok.connect("clicked", accept)
    skip.connect("clicked", close)
    stop.connect("clicked", halt)
    win.connect("close-request", close)
    win.present()
    entry.grab_focus()
    loop.run()
    win.destroy()
    if result["text"] is None:
        return 1
    sys.stdout.write(result["text"] + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
