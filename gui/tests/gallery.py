#!/usr/bin/python3
"""Every shared widget in use, with made-up data, as pictures.

    gui/tests/run-gallery.sh <shots-dir> [name...]     VOLE_GUI_COLOR_SCHEME=dark, SIZE=700x500, FONT="Ubuntu 22"

The numbers are the mockups' (design/mockups-2.0). Nothing here starts the
engine or touches a file; it is also the worked example for gui/README.md.
"""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from volegui import theme, widgets as w  # noqa: E402
from volegui.app import VoleApp  # noqa: E402
from volegui.engine import DeadJob  # noqa: E402
from volegui.ledger import Ledger, Receipt  # noqa: E402
from volegui.status import StatusPage  # noqa: E402
from volegui.util import human_bytes  # noqa: E402
import gallery_records  # noqa: E402

MB = 1_000_000
AREAS = [("Browsers", "Copies of web pages and images. Sign-ins and history stay."),
         ("User caches", "Thumbnails and web view files"),
         ("Apps", "Temporary files kept by chat, mail and editing apps"),
         ("Package builds", "Leftovers from building packages"),
         ("Games", "Installer downloads kept by Lutris and Wine"),
         ("Developer tools", "Downloads and results that build tools can recreate"),
         ("Flatpak apps", "Caches of apps installed from Flathub"),
         ("Snap apps", "Caches of apps installed from the Snap store"),
         ("Trash", "Files you deleted. Never selected for you."),
         ("System", "Package downloads and old logs"),
         ("Unrecognized folders", "Large cache folders Vole does not know. Listed, never removed.")]
FOUND = [("Developer tools", True, "Downloads again when a project needs it", [
            ("npm cache", "Packages download again when a project needs them", 1640, True),
            ("Go build cache", "The next build takes longer", 1280, True),
            ("pip cache", "Python packages download again when needed", 720, True),
            ("Electron downloads", "Downloaded again by the tools that use them", 412, True),
            ("ESLint cache", "The next check takes longer", 18, True)]),
         ("Browsers", False, "Pages load slower the first time", [
            ("Firefox cache", "Pages load slower the first time", 812, True),
            ("Chromium cache", "Pages load slower the first time", 356, False)]),
         ("Trash", False, "Your deleted files, 42 items. They cannot be restored after this.", 1100),
         ("System", False, "Downloaded again if you reinstall a package", [
            ("Downloaded package files", "Downloaded again if you reinstall a package", 738, True),
            ("Old system logs", "Entries older than two weeks", 264, True)]),
         ("Apps", False, "Rebuilt the next time you open the app", [
            ("Cursor cache", "Rebuilt the next time you open it", 545, True),
            ("Discord cache", "Images and videos load again", 265, True)])]


def nothing(*_):
    pass


def clean_start():
    page = w.Page("Clean")
    page.set_headline("21.8 GB free of 502 GB", "A scan finds files that are safe to remove. It changes nothing.")
    page.set_buttons(w.button("Scan", "primary", nothing))
    table = w.Table([w.Column("name", "What Vole checks", 184), w.Column("text", "What it holds", under=True),
                     w.Column("last", "Last time", 100, "end")])
    for i, (name, what) in enumerate(AREAS):
        row = table.add({"name": name, "text": what, "last": human_bytes((i + 1) * 88 * MB) if i % 4 else "Nothing"},
                        tag=w.Lock("Needs your password") if name == "System" else None)
        if not i % 4:
            row.set_tone("last", "t3")
    trust = w.text("Documents, photos and passwords are never part of a scan.", "vole-cap", "vole-t2", wrap=True)
    page.set_body(table, trust, pin=table)
    page.set_status("Last cleaned 16 December, 2.91 GB removed")
    return page


def clean_working():
    page = w.Page("Clean")
    page.set_headline("5.02 GB found so far", "Checking Developer tools. Nothing is being removed.")
    page.set_buttons(w.button("Stop", "secondary", nothing))
    ledger = Ledger(on_progress=lambda done, total: page.set_working(f"{done} of {total}"))
    page.set_body(ledger, pin=ledger)
    ledger.begin([name for name, _ in AREAS])
    for name, words, size in (("Browsers", "Firefox, Chromium", "1.17 GB"),
                              ("User caches", "Thumbnails, web view files", "123 MB"),
                              ("Apps", "Cursor, Discord", "810 MB"), ("Package builds", "", ""), ("Games", "", "")):
        ledger.start(name)
        ledger.finish(name, words, size)
    ledger.start("Developer tools")
    ledger.say("Checking pip cache")
    ledger.found("2.92 GB")
    page.set_status("Started at 14:32")
    return page


def clean_failed():
    page = clean_working()
    page.set_headline("The scan did not finish", "The engine stopped while checking Developer tools. Nothing was removed.")
    page.set_buttons(w.button("Show log", "secondary", nothing), w.button("Scan again", "primary", nothing))
    child = page.body.get_first_child()
    child.fail("Permission denied")
    return page


def clean_review():
    page = w.Page("Clean")
    table = w.Table([w.Column("name", "Name", 236, sortable=True), w.Column("text", "If you remove it", under=True),
                     w.Column("size", "Size", 100, "end", sortable=True)], checks=True, expand=True, master=True)

    def show():
        size = sum(r.data for r in table.picked())
        page.set_headline(f"{human_bytes(size)} selected" if size else "Nothing selected",
                          f"{len(table.picked())} of {len(table.choices())} items. Nothing has been removed yet.")
        remove.set_label(f"Remove {human_bytes(size)}…" if size else "Remove…")
        remove.set_sensitive(size > 0)

    table.on_change = show
    remove = w.button("Remove…", "primary", nothing)
    page.set_buttons(w.button("Scan again", "secondary", nothing), remove)
    for name, is_open, effect, items in FOUND:
        if isinstance(items, int):
            table.add_group({"name": name, "text": effect, "size": human_bytes(items * MB)}, check=False,
                            data=items * MB, sort={"size": items})
            continue
        total = sum(i[2] for i in items)
        group = table.add_group({"name": name, "text": effect, "size": human_bytes(total * MB)}, check=True,
                                open=is_open, sort={"size": total},
                                tag=w.Lock("Needs your password") if name == "System" else None)
        for label, what, size, on in items:
            keep = w.button("Always keep", "link", nothing, name=f"Always keep {label}")
            group.add({"name": label, "text": what, "size": human_bytes(size * MB)}, check=on, data=size * MB,
                      sort={"size": size}, menu=[("Always keep", nothing)],
                      detail=lambda keep=keep: w.detail(
                          "What npm has downloaded for your projects.",
                          paths=[("~/.npm/_cacache/content-v2", "1.58 GB"), ("~/.npm/_cacache/index-v5", "60 MB")],
                          more=12, actions=(keep,)))
    left = table.add_group({"name": "Left alone", "text": "2 items. Brave is open, 1 is on your keep list.",
                            "size": ""})
    left.add({"name": "Brave cache", "text": "Brave is open", "size": "340 MB"})
    left.add({"name": "Thumbnails", "text": "On your keep list", "size": ""})
    table.rows[0].items[0].set_open(True)
    table.sort_by("size", True)
    page.set_body(table, pin=table)
    page.set_status("Free now 21.8 GB", "")
    page.set_stamp("Scanned")
    show()
    return page


def clean_done():
    page = w.Page("Clean")
    page.set_headline("7.41 GB removed", "29.2 GB free now. It was 21.8 GB.")
    page.set_buttons(w.button("Show in History", "secondary", nothing), w.button("Done", "primary", nothing))
    receipt = Receipt()
    receipt.add("Developer tools", "5 items removed", "4.07 GB")
    receipt.add("System", "2 items removed", "1.00 GB")
    receipt.add("Apps", "2 items removed", "810 MB")
    receipt.add("Browsers", "Firefox is open", state="skipped", retry=nothing)
    receipt.add("Trash", "Permission denied in one folder", "1.09 GB", state="failed", retry=nothing)
    receipt.total("13 items removed", "7.41 GB")
    page.set_notice(w.Notice("Two areas were not finished.", "Close Firefox, then try again."))
    page.set_body(receipt, pin=receipt)
    page.set_status("Finished at 14:36, took 48 seconds")
    return page


def apps():
    page = w.Page("Apps")
    page.set_headline("84 apps installed", "9.61 GB in total, without your documents and settings.")
    page.set_buttons(w.button("Uninstall 1 app…", "primary", nothing))
    page.search = w.SearchField("Search 84 apps")
    page.set_tools(w.Segmented([("installed", "Installed"), ("startup", "Startup")]), page.search)
    table = w.Table([w.Column("name", "Name", sortable=True), w.Column("source", "Installed as", 150, under=True),
                     w.Column("used", "Last opened", 130, optional=True, sortable=True),
                     w.Column("size", "Size", 92, "end", sortable=True)], checks=True, lead=24, tint=True)
    for i, (name, source, used, size) in enumerate((
            ("Android Studio", "AppImage", "5 months ago", 3240), ("LibreOffice", "Debian package", "Yesterday", 1180),
            ("Blender", "Snap", "20 December", 912), ("Discord", "Debian package", "Today", 486),
            ("Visual Studio Code", "Debian package", "Today", 428), ("OBS Studio", "Flatpak", "3 weeks ago", 344),
            ("Firefox", "Snap", "Today", 283), ("VLC", "Debian package", "8 months ago", 96))):
        icon = Gtk.Image(icon_name="application-x-executable", pixel_size=24)
        row = table.add({"name": name, "source": source, "used": used, "size": human_bytes(size * MB)}, check=False,
                        lead=icon, sort={"size": size})
        row.set_checked(i == 0)
    table.sort_by("size", True)
    page.set_body(table, pin=table)
    page.set_status("1 app selected, 3.24 GB", "Vole shows what will be removed before anything happens")
    return page


def analyze():
    page = w.Page("Analyze")
    page.set_headline("Downloads holds 41.2 GB", "97 items, largest first. Vole does not know if you still need them.")
    page.set_buttons(w.button("Open folder", "secondary", nothing), w.button("Move 1 item to Trash…", "primary", nothing))
    crumbs = Gtk.Box(spacing=4)
    for i, name in enumerate(("Home disk", "Home", "Downloads")):
        if i:
            crumbs.append(w.text("/", "vole-t3"))
        b = w.button(name, "quiet", nothing)
        w.set_class(b, "vole-here", i == 2)
        crumbs.append(b)
    page.set_tools(crumbs, w.Segmented([("list", "List"), ("map", "Map")]))
    table = w.Table([w.Column("name", "Name"), w.Column("share", "Share of folder", 180, optional=True),
                     w.Column("size", "Size", 92, "end")], checks=True, lead=16, tail=24, tint=True)
    for name, kind, size in (("Camera backup 2024", "folder", 14600), ("Windows 11 evaluation.ova", "file", 8900),
                             ("ubuntu-24.04.1-desktop-amd64.iso", "file", 6200), ("Lecture recordings", "folder", 4300),
                             ("dataset-archive.tar.gz", "file", 2800), (".config", "folder", 360)):
        share = Gtk.Box(spacing=12)
        share.append(w.Meter(size / 41200, width=120))
        share.append(w.text(f"{size / 412:.0f}%", "vole-t2", "vole-num"))
        locked = name == ".config"
        row = table.add({"name": name, "share": share, "size": human_bytes(size * MB)}, check=None if locked else False,
                        lead=w.LineIcon(kind, tone="t3"), tail=w.LineIcon("chevron-right", size=12)
                        if kind == "folder" else None, on_activate=nothing if kind == "folder" else None,
                        tag=w.Lock("Your apps need this") if locked else None)
        row.set_checked(kind == "file" and size == 6200)
    page.set_body(table, pin=table)
    page.set_status("1 item selected, 6.20 GB. You can restore it from the Trash.", "Measured 2 minutes ago")
    return page


class NoEngine:
    """What the Status page asks of the engine; its numbers are made up below."""

    @staticmethod
    def watch_status(*_args, **_kw):
        return DeadJob()


def snapshot(i=59, **changes):
    """One reading of `status --watch` on a made-up computer, the i-th of 60."""
    gb = 1_000_000_000
    apps_ = [("Firefox", 6, 4.2, 14), ("Visual Studio Code", 4, 3.1, 22), ("Docker", 2, 2.6, 9),
             ("Spotify", 1, 0.62, 5), ("gnome-shell", 0.8, 0.41, 1), ("Files", 0.2, 0.2, 1), ("Slack", 0.1, 0.9, 7), ("pipewire", 0.1, 0.02, 1)]
    # The engine's MiB per second.
    down, up = (((i * 37 % 11) * 3 + (440 if i in (21, 22) else 270 if i == 47 else 20)) / 1049,
                ((i * 23 % 7) * 4 + (170 if i == 30 else 18)) / 1049)
    return {
        "uptime_seconds": 6 * 86400 + 4000, "procs": 318, "zombie_count": 1,
        "hardware": {"os_version": "Debian GNU/Linux 12 (bookworm), kernel 6.1.0",
                     "cpu_model": "Intel(R) Core(TM) i5-1340P"},
        "cpu": {"usage": 12 + i * 37 % 9 + (24 if i in (14, 15) else 0),
                "per_core": [(n * 53 + i) % 40 for n in range(16)],
                "load1": 1.42, "load5": 1.8, "load15": 2.05, "core_count": 12, "logical_cpu": 16, "p_core_count": 4,
                "e_core_count": 8, "freq_avg_mhz": 2210, "freq_max_mhz": 4600},
        "memory": {"used": 16.2 * 2**30, "total": 31.2 * 2**30, "available": 15 * 2**30, "used_percent": 52,
                   "cached": 9 * 2**30, "swap_used": 2**30, "swap_total": 8 * 2**30, "pressure": "normal"},
        "disks": [{"mount": "/", "device": "/dev/nvme0n1p2", "fstype": "ext4", "used": 454 * gb, "total": 502 * gb,
                   "available": 21.8 * gb, "used_percent": 95.4},
                  {"mount": "/mnt/data", "device": "/dev/sda1", "fstype": "xfs", "used": 588 * gb, "total": 984 * gb,
                   "available": 396 * gb, "used_percent": 59.8},
                  {"mount": "/media/me/Backup", "device": "/dev/sdb1", "fstype": "ext4", "used": 1210 * gb,
                   "total": 1970 * gb, "available": 660 * gb, "used_percent": 64.7, "external": True}],
        "disk_io": {"read_rate": 0.4, "write_rate": 1.9}, "trash_size": 1.1 * gb,
        "network": [{"name": "wlp3s0", "rx_rate_mbs": down, "tx_rate_mbs": up, "ip": "192.168.1.20"}],
        "network_history": {"rx_history": [down], "tx_history": [up]},
        "gpu": [{"name": "Intel Iris Xe Graphics", "usage": -1}],
        "thermal": {"cpu_temp": 58 + i * 13 % 5, "fan_speed": 900, "fan_count": 1},
        "sensors": [{"label": "Composite", "value": 50.8, "unit": "°C", "note": "nvme"}],
        # Percent of one thread, as the engine counts. A desktop app has pids,
        # even for one process; the others have a pid. pid 1 cannot be ended.
        "top_apps": [{"name": n, "cpu": c * 16, "memory_bytes": m * 2**30, "processes": k,
                      **({"kind": "process", "pid": 1} if n in ("gnome-shell", "pipewire") else
                         {"kind": "app", "id": n.lower(), "pids": [os.getppid()]})}
                     for n, c, m, k in apps_], **changes}


def status(**changes):
    page = StatusPage(SimpleNamespace(engine=NoEngine(), show_page=nothing))
    for i in range(60):
        page.update(snapshot(i, **changes))
    page.on_shown = nothing  # it would begin a new reading
    return page


def status_more():
    page = status(
        memory={"used": 14.2 * 2**30, "total": 15.5 * 2**30, "available": 1.3 * 2**30, "used_percent": 91.6},
        batteries=[{"percent": 11, "status": "discharging", "time_left": "0:25", "capacity": 71, "cycle_count": 512}],
        peripherals=[{"name": "MX Master 3", "percent": -1, "level": "low"}, {"name": "Keyboard", "percent": 64}])
    for key in ("cpu", "disk /"):
        page.rows[key].set_open(True)
    return page


def confirm(window):
    dlg = w.ConfirmDialog(
        window, "Permanently remove 7.56 GB?", "Apps build or download these files again when they need them.",
        "Remove 7.56 GB", nothing, items=[("npm cache", "1.64 GB"), ("Go build cache", "1.28 GB"),
                                          ("Trash", "1.10 GB")], rest=("11 more items", "3.54 GB"),
        trash="Files in the Trash cannot be restored.", password=True)
    dlg.present()
    return dlg


SHOTS = {"clean-start": clean_start, "clean-working": clean_working, "clean-failed": clean_failed,
         "clean-review": clean_review, "clean-done": clean_done, "apps": apps, "analyze": analyze, "status": status,
         "status-more": status_more}
SHOTS.update(gallery_records.STATES)
WINDOWS = {"confirm": confirm, "about": lambda win: win.app.activate_action("about", None),
           "shortcuts": lambda win: win.app.activate_action("shortcuts", None),
           "menu": lambda win: win.menu_button.popup()}


def desktop_like():
    """What a real desktop sets; a bare X server gives DejaVu without hinting."""
    s = Gtk.Settings.get_default()
    s.set_property("gtk-font-name", os.environ.get("FONT", "Ubuntu 11"))
    s.set_property("gtk-xft-antialias", 1)
    s.set_property("gtk-xft-hinting", 1)
    s.set_property("gtk-xft-hintstyle", "hintslight")


def main() -> int:
    out, wanted = Path(sys.argv[1]), sys.argv[2:]
    app = VoleApp()

    def shoot(name):
        subprocess.run(["xwd", "-root", "-silent", "-out", str(out / f"{name}.xwd")], check=False)

    def begin(*_):
        desktop_like()
        win = app.window
        width, height = (int(n) for n in os.environ.get("SIZE", "1100x760").split("x"))
        win.set_default_size(width, height)
        steps = [n for n in [*SHOTS, *WINDOWS] if not wanted or n in wanted]
        opened = []

        def step():
            if not steps:
                win.leave()
                return False
            name = steps.pop(0)
            for o in opened:
                if isinstance(o, Gtk.Window):
                    o.close()
            opened.clear()
            if name in SHOTS:
                page = SHOTS[name]()
                nav = name.split("-")[0]
                win.stack.remove(win.pages[nav])
                win.pages[nav] = page
                page.on_nav = lambda n=nav: win._refresh_nav(n)
                win.stack.add_named(page, nav)
                win.current = None
                win.show_page(nav)
            else:
                opened.append(WINDOWS[name](win))
            GLib.timeout_add(700, lambda: (shoot(name), step(), False)[2])
            return False

        GLib.timeout_add(500, step)

    app.connect_after("activate", begin)
    theme.install()
    return app.run(["gallery"])


if __name__ == "__main__":
    sys.exit(main())
