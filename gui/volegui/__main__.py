# Vole GUI - entry point (python3 -m volegui, started by gui/vole-gui).

import shutil
import subprocess
import sys

MISSING = """Vole's window needs GTK 4, libadwaita and their Python bindings.
Debian, Ubuntu:  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1
Fedora:          sudo dnf install python3-gobject gtk4 libadwaita
Arch:            sudo pacman -S python-gobject python-cairo gtk4 libadwaita
openSUSE:        sudo zypper install python3-gobject python3-gobject-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1"""


def say_missing(error: Exception):
    """In the terminal, and on screen: from the app menu there is no terminal."""
    print(f"{MISSING}\n({error})", file=sys.stderr)
    for tool in (["notify-send", "Vole cannot start"], ["zenity", "--error", "--no-markup", "--text"],
                 ["kdialog", "--error"], ["xmessage"]):
        if shutil.which(tool[0]):
            try:
                if subprocess.run([*tool, MISSING], stderr=subprocess.DEVNULL, timeout=120).returncode == 0:
                    return
            except (OSError, subprocess.TimeoutExpired):
                return


try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_foreign("cairo")
    from gi.repository import Adw, Gtk  # noqa: F401
except (ImportError, ValueError) as e:
    say_missing(e)
    sys.exit(1)

from .app import main  # noqa: E402

sys.exit(main())
