#!/usr/bin/python3
"""Pictures of every page and state of the app, with made-up numbers.

    RUN=pictures.py VOLE_GUI_COLOR_SCHEME=dark LIMIT=300 gui/tests/run-gallery.sh <dir> [page...]

The real app runs on a stand-in engine folder, whose `vole` plays the records
of a computer that does not exist: nothing of the one it runs on is in the
pictures (.xwd). gallery.py is about single widgets instead.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("run this through gui/tests/run-gallery.sh, which gives it a throwaway HOME")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk  # noqa: E402

GUI = Path(__file__).resolve().parent.parent
ENGINE, SCENE, ETC = HOME / "engine", HOME / "engine/scene", HOME / "etc"
os.environ["VOLE_ENGINE_DIR"] = str(ENGINE)
os.environ["XDG_CONFIG_DIRS"] = str(ETC)
os.environ["PATH"] = f"{ENGINE}/tools:{os.environ['PATH']}"
sys.path.insert(0, str(GUI))
from volegui import clean  # noqa: E402
from volegui.app import NAMES, VoleApp  # noqa: E402
from volegui.engine import EngineError  # noqa: E402
from gallery import snapshot  # noqa: E402
from gallery_records import RUNS, told_history  # noqa: E402
from hands import Easel, Hands, desktop_like, dialog, settle, until  # noqa: E402
from test_optpurge import FOLDERS, WWW, optimize_records, scan_records  # noqa: E402

OUT, WANTED = Path(sys.argv[1]), sys.argv[2:]
GB, DAY = 1_000_000_000, 86400

# ---- the stand-in engine --------------------------------------------------------------------
# Plays scene/<command>[-dry]: a line "@text" goes to standard output, "@wait"
# waits to be stopped, "@exit N" ends; every other line is a record.
PLAYER = """#!/usr/bin/python3
import os, signal, sys, time
args, here = sys.argv[1:], os.path.dirname(os.path.realpath(__file__))
signal.signal(signal.SIGINT, lambda *_: sys.exit(130))
fd = int(args[args.index("--porcelain") + 1]) if "--porcelain" in args else 1
name = args[0].lstrip("-") + ("-dry" if "--dry-run" in args else "-rules" if "--list-rules" in args else "")
if "--" in args:
    path = os.path.join(here, "scene", name + "-" + os.path.basename(args[-1]))
    name = os.path.basename(path) if os.path.exists(path) else name
for line in open(os.path.join(here, "scene", name), encoding="utf-8"):
    if line.startswith("@wait"):
        time.sleep(60)
    elif line.startswith("@exit"):
        sys.exit(int(line[5:]))
    elif line.startswith("@"):
        print(line[1:], end="", flush=True)
    else:
        os.write(fd, line.encode())
"""


def make_engine():
    for folder in ("bin", "scene", "lib/core", "tools"):
        (ENGINE / folder).mkdir(parents=True)
    for name in ("VERSION", "CODENAME"):
        (ENGINE / name).write_text((GUI.parent / name).read_text())
    (ENGINE / "lib/core/common.sh").touch()
    refuse = 'for p in "$@"; do [[ "$p" == */* ]] && [[ "$p" != *ova* ]] && printf "error\\t%s\\tpermission denied\\n" "$p" >&2\n' \
             '[[ "$p" == *ova* ]] && rm -- "$p" && printf "ok\\t%s\\n" "$p"; done\n'
    for name, script in (("vole", PLAYER), ("bin/analyze-go", "#!/bin/bash\n" + refuse), ("bin/trash-go", "#!/bin/bash\n"),
                         ("bin/status-go", f"#!/bin/bash\ncat '{SCENE}/status'\n[[ -e '{SCENE}/status-ends' ]] || sleep 600\n"),
                         ("tools/systemctl", "#!/bin/bash\necho 'syncthing.service enabled enabled'\n"
                          "echo 'podman-auto-update.service enabled disabled'\n")):
        (ENGINE / name).write_text(script)
        (ENGINE / name).chmod(0o755)


def scene(name: str, *records):
    """What the engine says from now on when asked for this."""
    lines = [r if isinstance(r, str) else "\t".join(map(str, r)) for r in records]
    (SCENE / name).write_text("\n".join(lines) + "\n")


def table(words: str) -> list[tuple]:
    """Records written with | between the fields and sizes in MB, as ~N."""
    out = []
    for line in words.strip().splitlines():
        out.append(tuple(kb(float(f[1:])) if f[:1] == "~" and f[1:2].isdigit() else f for f in line.strip().split("|")))
    return out


def kb(mb: float) -> int:
    return round(mb * 1_000_000 / 1024)


# ---- the computer that does not exist ----------------------------------------------------------
CLEAN = table("""
plan|Browsers|User caches|Apps|Developer tools|Games|Package builds|Flatpak apps|Snap apps|Trash|Not cleaned|System
scan-started|1700000000
section|Browsers
check|Firefox cache
item|Firefox cache|Firefox cache|~812|2||
path|Firefox cache|~/.cache/mozilla/firefox/k2f81.default/cache2|~812
item|Chromium cache|Chromium cache|~356|4||
note|running|Brave cache|Brave cache|Brave cache · skipped while brave is running|
section-end|Browsers
section|User caches
item|Thumbnails|Thumbnails|~123|3||
section-end|User caches
section|Apps
item|Cursor cache|Cursor cache|~545|5||
item|Discord cache|Discord cache|~265|3||
section-end|Apps
section|Developer tools
check|npm cache
item|npm cache|npm cache|~1640|2||
path|npm cache|~/.npm/_cacache/content-v2|~1580
path|npm cache|~/.npm/_cacache/index-v5|~60
item|Go build cache|Go build cache|~1280|256||
note|whitelist|Gradle notifications|Gradle notifications|Gradle notifications · would skip (whitelist)|
check|pip cache
item|pip cache|pip cache|~720|2||
item|Electron downloads|Electron downloads|~412|3||
item|ESLint cache|ESLint cache|~18|1||
section-end|Developer tools
section|Games
section-end|Games
section|Package builds
section-end|Package builds
section|Flatpak apps
section-end|Flatpak apps
section|Snap apps
item|firefox snap cache|firefox snap cache|~88|1||
section-end|Snap apps
section|Trash
item|Trash|Trash|~1100|42||
section-end|Trash
section|Not cleaned
review|~/.cache/torch · 2.3GB
section-end|Not cleaned
section|System
item|Package cache|Package cache, old package files|~738|31| (no longer downloadable)|sudo
review|Snap previous revisions · 1.90GB, 9 apps keep one · sudo snap remove firefox --revision=1
section-end|System
""")
FREE = kb(21_800)
CLEAN_END = ("summary", "dry", 0, 0, FREE, 0, 0)

APPS = [("Android Studio", "appimage", 3240, 150), ("LibreOffice", "apt", 1180, 1), ("Blender", "snap", 912, 7),
        ("Discord", "apt", 486, 0), ("Visual Studio Code", "apt", 428, 0), ("OBS Studio", "flatpak", 344, 23),
        ("Firefox", "snap", 283, 0), ("GIMP", "apt", 214, 70), ("Inkscape", "apt", 176, 200), ("VLC", "apt", 96, 260),
        ("Transmission", "apt", 5, 40), ("Remmina", "apt", 4, 0)]
DOWNLOADS = [("Camera backup 2024", True, 14600, 300), ("Windows 11 evaluation.ova", False, 8900, 210),
             ("ubuntu-24.04.1-desktop-amd64.iso", False, 6200, 120), ("Lecture recordings", True, 4300, 80),
             ("dataset-archive.tar.gz", False, 2800, 64), ("web-shop", True, 1900, 40), ("Holiday video.mp4", False, 1200, 33),
             ("Fonts", True, 640, 400), ("Scans", True, 320, 12), ("report-final.pdf", False, 24, 3)]


def make_home():
    for name, is_dir, _size, days in DOWNLOADS:
        path = HOME / "Downloads" / name
        path.parent.mkdir(exist_ok=True)
        path.mkdir() if is_dir else path.touch()
        os.utime(path, (time.time() - days * DAY,) * 2)
    for folder, name, words, more in (
            (HOME / ".config", "discord", "Discord", "Comment=Voice and text chat\nExec=/bin/true"),
            (HOME / ".config", "nextcloud", "Nextcloud", "Comment=Keeps your files in step\nExec=/bin/true"),
            (HOME / ".config", "steam", "Steam", "Comment=Games\nExec=/bin/true\nHidden=true"),
            (HOME / ".config", "old", "Old Dock", "Exec=/opt/old-dock/dock"),
            (ETC, "print", "Print Queue Applet", "Comment=System tray icon for managing print jobs\nExec=/bin/true"),
            (ETC, "gnome-keyring", "Password Storage", "Comment=GNOME Keyring\nExec=/bin/true\nOnlyShowIn=GNOME;\n"
             "X-GNOME-Autostart-Phase=Initialization"),
            (ETC, "sound", "Sound Service", "Exec=/bin/true\nNoDisplay=true")):
        (folder / "autostart").mkdir(parents=True, exist_ok=True)
        (folder / "autostart" / f"{name}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName={words}\nIcon={name}\n{more}\n")


def measured(path, entries, **more):
    return "@" + json.dumps({"scan_status": "complete", "path": str(path), "entries": [
        {"scan_status": state, "name": name, "path": str(p), "size": round(mb * 1e6), "is_dir": is_dir, **extra}
        for name, p, mb, is_dir, state, extra in entries],
        "total_size": round(sum(e[2] for e in entries if not e[5].get("covered")) * 1e6), **more})


def scenes():
    scene("version", "@Vole version 2.0.0 (Birch)", "@Engine: based on Mole CLI 0.10.0 for Linux")
    scene("history", "@" + json.dumps(told_history((11 * DAY, "clean", ("removed", "~/.cache/pip/http", "pip cache")))))
    scene("clean-rules", *(f"@{r}" for r in ("Thumbnails", "Trash", "pip cache", "npm cache", "Package cache")))
    scene("clean-dry", *CLEAN, CLEAN_END)
    scene("uninstall", "@" + json.dumps([
        {"name": n, "uninstall_name": n.lower(), "source": k, "kind": k, "size_kb": kb(mb),
         "last_used_epoch": time.time() - days * DAY} for n, k, mb, days in APPS]))
    scene("uninstall-dry", "@➤ Android Studio AppImage · 3.24GB",
          "@  ● ~/.cache/Google/AndroidStudio2024.2  1.12GB", "@  ● ~/.local/share/applications/android-studio.desktop  4KB",
          "@  ○ ~/.config/Google/AndroidStudio2024.2  86.4MB (kept)", "@  ○ ~/Android  9.70GB (kept)",
          "@" + "=" * 70, "@Dry run complete - no changes made", "@Would remove: 1 app")
    home = ("complete", {})
    part = {"insight": True, "covered": True}
    scene("analyze", measured("/", [
        ("Home", HOME, 241_000, True, *home), ("System (/usr)", "/usr", 31_400, True, *home),
        ("User Cache", HOME / ".cache", 11_900, True, "complete", {"covered": True}),
        ("Variable Data (/var)", "/var", 24_800, True, "partial", {}),
        ("Optional (/opt)", "/opt", 6_100, True, *home),
        ("Old Downloads (90d+)", HOME / "Downloads", 29_700, True, "complete", {**part, "older_than_days": 90}),
        ("Steam", HOME / ".local/share/Steam", 64_200, True, "complete", part),
        ("Trash", HOME / ".local/share/Trash", 1_100, True, "complete", part),
        ("npm Cache", HOME / ".npm", 1_640, True, "complete", part)], overview=True))
    folder = HOME / "Downloads"
    scene("analyze-Downloads", measured(folder, [
        (n, folder / n, mb, d, "complete", {}) for n, d, mb, _days in DOWNLOADS], total_files=2184, large_files=[
            {"name": n, "path": str(folder / p / n), "size": round(mb * 1e6)} for n, p, mb in (
                ("week-07.mkv", "Lecture recordings", 1400), ("VID_2041.mp4", "Camera backup 2024", 910),
                ("VID_1987.mp4", "Camera backup 2024", 780))]))
    scene("status", *("@" + json.dumps(snapshot(i)) for i in range(60)))
    (SCENE / "status").write_text((SCENE / "status").read_text().replace("@{", "{"))
    scene("purge-dry", *scan_records(FOLDERS))
    scene("optimize-dry", *optimize_records())


# ---- the camera ------------------------------------------------------------------------------------
class Camera:
    def __init__(self, app):
        self.app, self.win = app, app.window
        hands = Hands()
        hands.take(self.win)
        self.easel = Easel(hands)
        self.group = ""

    def wanted(self, group: str) -> bool:
        self.group = group
        return not WANTED or group in WANTED

    def take(self, name: str, top=None, wait=0.35):
        """The window, and a dialog or menu over it, as a desktop shows them."""
        settle(wait)
        self.easel.draw(OUT / f"{self.group}-{name}.xwd", self.win, top)
        print(f"{self.group}-{name}", flush=True)

    def ask(self, name: str, title: str):
        """The dialog that is open now, then closed."""
        until(lambda: dialog(title) is not None, 5)
        dlg = dialog(title)
        self.take(name, dlg, 0.5)
        dlg.close()
        settle()


def ran(page) -> bool:
    return until(lambda: page.job is None or not page.job.running(), 10) and settle(0.3) is None


# ---- the pages -------------------------------------------------------------------------------------------
def clean_page(app, c):
    page = app.window.pages["clean"]
    app.show_page("clean")
    until(lambda: page.last_clean, 5)
    c.take("start")
    here = next(i for i, r in enumerate(CLEAN) if r[:2] == ("check", "pip cache"))
    scene("clean-dry", *CLEAN[:here + 1], "@wait")
    page.scan()
    until(lambda: "pip" in " ".join(str(r.values) for r in page.ledger.rows.values()), 5)
    c.take("scanning")
    page.stop()
    ran(page)
    c.take("stopped")
    scene("clean-dry", *CLEAN[:here + 1], "@exit 1")
    page.scan()
    ran(page)
    c.take("failed")
    scene("clean-dry", *CLEAN, CLEAN_END)
    page.scan()
    ran(page)
    c.take("review")
    page.table.rows[0].items[0].set_open(True)
    c.take("review-item")
    page.table.rows[0].set_open(False)
    page.table.rows[-1].set_open(True)
    c.take("review-left-alone")
    for row in page.table.choices():
        row.set_checked(True)
    page._chosen()
    page.ask_remove()
    c.ask("question", "Permanently remove")
    picked = page._selection()
    size = {r["key"]: r["kb"] for r in picked}
    done = [r for r in CLEAN if r[0] in ("section", "section-end", "check") or r[0] == "item"]
    plan = ("plan", *dict.fromkeys(r["section"] for r in picked))
    stop = next(i for i, r in enumerate(done) if r[:2] == ("check", "pip cache"))
    scene("clean", plan, *done[:stop + 1], "@wait")
    page._remove(picked)
    settle(0.4)
    c.take("removing")
    page.stop()
    ran(page)
    c.take("removal-stopped")
    total = sum(size.values())
    scene("clean", plan, *done, ("summary", "real", total, 99, FREE + total, 0, 0))
    page.free_before, page.results = 21_800_000_000, {}
    page._start_removing(picked)
    ran(page)
    page._show_receipt(0, True, False)
    c.take("receipt")
    bad = [("note", "running", *r[1:3], f"{r[1]} · skipped while firefox is running", "") if r[1] == "Firefox cache" else
           ("note", "failed", *r[1:3], "3 items could not be removed, 130.0MB left", "") if r[1] == "Cursor cache" and r[0] == "item"
           else r for r in done]
    scene("clean", plan, *bad, ("summary", "real", total, 99, FREE + total - kb(1357), 3, kb(130)))
    page.results = {}
    page._start_removing(picked)
    ran(page)
    c.take("receipt-problems")
    scene("clean-dry", *[r for r in CLEAN if r[0] in ("plan", "section", "section-end")], CLEAN_END)
    page._show_start()
    page.scan()
    ran(page)
    c.take("nothing")


def apps_page(app, c):
    page = app.window.pages["apps"]
    told, page.engine = app.engine.list_apps, app.engine

    def slowly():
        time.sleep(1.5)
        return told()

    app.engine.list_apps = slowly
    page.refresh()
    app.show_page("apps")
    c.take("reading", wait=0.5)
    app.engine.list_apps = told
    until(lambda: page.installed.read_at, 10)
    c.take("list")
    page.installed.table.rows[0].set_checked(True)
    page.installed._changed()
    c.take("selected")
    plan = page.installed.ask([page.installed.apps[0]])
    until(lambda: plan.ended is not None, 5)
    c.ask("plan", "")
    scene("uninstall-dry", "@☻ apt is busy with another installation. Try again when it has finished.", "@exit 1")
    page.installed.table.rows[0].set_checked(False)
    page.installed.table.rows[1].set_checked(True)
    page.installed._changed()
    plan = page.installed.ask([page.installed.apps[1]])
    until(lambda: plan.ended is not None, 5)
    c.ask("plan-failed", "")
    page.installed.table.rows[1].set_checked(False)
    page.installed._changed()
    page.search.set_text("zzz")
    settle(0.4)
    c.take("no-match")
    page.search.set_text("")
    settle(0.4)
    page.show_tab("startup")
    settle(0.3)
    c.take("startup")
    page.show_tab("installed")

    def broken():
        raise EngineError("The package database is locked by another program.")

    app.engine.list_apps = broken
    page.refresh()
    settle(0.3)
    c.take("failed")
    app.engine.list_apps = told
    page.refresh()
    settle(0.3)


def build_page(app, c):
    page = app.window.pages["purge"]
    app.show_page("purge")
    c.take("start")
    scan = scan_records(FOLDERS)
    reviewed = lambda: until(lambda: page.stage != "scan" and not getattr(page, "building", 0), 8)  # noqa: E731
    scene("purge-dry", *scan[:12], "@wait")
    page.scan()
    c.take("scanning", wait=0.6)
    page.stop()
    ran(page)
    scene("purge-dry", *scan)
    page.scan()
    reviewed()
    c.take("review")
    page.table.rows[1].items[0].set_open(True)
    c.take("review-item")
    page.ask_remove()
    c.ask("question", "Permanently remove")
    p = {f[0]: str(WWW / f[0]) for f in FOLDERS}
    size = {f[0]: f[1] or 0 for f in FOLDERS}
    order = [os.path.relpath(r.data["path"], WWW) for r in page.table.picked()]
    gone = [r for n in order for r in (("removing", p[n]), ("removed", p[n], size[n], ""))]
    picked = [r.data for r in page.table.picked()]
    scene("purge", *gone[:5], "@wait")
    page._remove(picked)
    c.take("removing", wait=0.6)
    page.stop()
    ran(page)
    c.take("stopped")
    page.free_before = FREE
    scene("purge", *gone, ("summary", "real", len(order), sum(size.values()), 0, FREE + sum(size[n] for n in order)))
    page._remove(picked)
    ran(page)
    c.take("receipt")
    scene("purge", ("kept", p[order[0]], "changed since the scan"), *gone[2:-2],
          ("removing", p[order[-1]]), ("failed", p[order[-1]], "could not be removed completely", 31_000),
          ("summary", "real", len(order) - 2, 1, 1, FREE), "@exit 1")
    page._remove(picked)
    ran(page)
    c.take("receipt-problems")
    scene("purge-dry", *scan_records([]))
    page._show_start()
    page.scan()
    reviewed()
    c.take("nothing")
    scene("purge-dry", *scan[:6], "@Cannot read ~/.config/vole/purge_paths; fix or remove it", "@exit 1")
    page.scan()
    reviewed()
    c.take("failed")
    scene("purge-dry", *scan)
    page.scan()
    reviewed()


def status_page(app, c):
    page = app.window.pages["status"]

    def show(name, **changes):
        page.stop()
        page.have_data, page._said = False, None
        page._lasted.clear()
        (SCENE / "status").write_text("".join(json.dumps(snapshot(i, **changes)) + "\n" for i in range(60)))
        page.on_shown()
        until(lambda: len(page.history.get("cpu", ())) >= 59, 10)
        if name:
            c.take(name)

    app.show_page("status")
    show("storage-low")
    page.rows["cpu"].set_open(True)
    page.rows["disk /"].set_open(True)
    c.take("details")
    page.rows["cpu"].set_open(False)
    page.rows["disk /"].set_open(False)
    disks = snapshot()["disks"]
    fine = [{**disks[0], "used": 281 * GB, "available": 195 * GB, "used_percent": 59}, *disks[1:]]
    show("no-problems", disks=fine)
    show("problems", memory={"used": 14.2 * 2**30, "total": 15.5 * 2**30, "available": 1.3 * 2**30, "used_percent": 91.6},
         batteries=[{"percent": 11, "status": "discharging", "time_left": "0:25", "capacity": 71, "cycle_count": 512}],
         peripherals=[{"name": "MX Master 3", "percent": -1, "level": "low"}, {"name": "Keyboard", "percent": 64}])
    show("", disks=fine)
    page._toggle_pause()
    c.take("paused")
    (SCENE / "status-ends").touch()
    page._toggle_pause()
    until(lambda: "stopped" in page.headline.get_text(), 5)
    c.take("ended")
    (SCENE / "status-ends").unlink()
    show("")


def analyze_page(app, c):
    page = app.window.pages["analyze"]
    ready = lambda: until(lambda: not page.loading and page.model is not None, 10) and settle(0.2)  # noqa: E731
    app.show_page("analyze")
    ready()
    c.take("overview")
    told = (SCENE / "analyze-Downloads").read_text()
    scene("analyze-Downloads", "@wait")
    page.navigate(str(HOME / "Downloads"))
    c.take("measuring", wait=1.2)
    page.stop()
    settle()
    (SCENE / "analyze-Downloads").write_text(told)
    page.navigate(str(HOME / "Downloads"))
    ready()
    c.take("folder")
    rows = page.tables["folder"].rows
    for i in (1, 2):
        rows[i].set_checked(True)
    page._ticked("folder")
    c.take("selected")
    page.switch._clicked("map")
    c.take("map")
    page.switch._clicked("list")
    page.ask_trash()
    c.ask("question", "Move 2 items")
    page.trash(page.chosen())
    until(lambda: not page.moving, 5)
    c.take("partly-moved", wait=0.6)
    settle(4.5)  # until the remark at the bottom has gone
    scene("analyze", "@exit 1")
    page.navigate("/srv/nowhere")
    until(lambda: not page.loading, 5)
    c.take("failed")
    (HOME / "Downloads/Windows 11 evaluation.ova").touch()
    page.navigate(str(HOME / "Downloads"))
    ready()


def optimize_page(app, c):
    page = app.window.pages["optimize"]
    app.show_page("optimize")
    c.take("start")
    records = optimize_records()
    scene("optimize-dry", *records[:16], "@wait")
    page.preview()
    c.take("checking", wait=0.6)
    page.stop()
    ran(page)
    scene("optimize-dry", *records)
    page.preview()
    ran(page)
    c.take("result")
    page.ask_run()
    c.ask("question", "Optimize now?")
    scene("optimize", *optimize_records(False))
    page.run(dry=False)
    ran(page)
    c.take("done")
    scene("optimize-dry", *records[:9], "@exit 1")
    page.preview()
    ran(page)
    c.take("failed")
    scene("optimize-dry", *records)
    page.preview()
    ran(page)


def history_page(app, c):
    page = app.window.pages["history"]

    def show(name, told):
        app.engine.history = told
        page.load()
        until(lambda: not page.loading, 5)
        c.take(name)

    def broken(_limit):
        raise EngineError("Cannot read ~/.local/state/vole/operations.log.")

    app.show_page("history")
    until(lambda: not page.loading, 5)
    show("empty", lambda _n: told_history())
    show("failed", broken)
    show("list", lambda _n: RUNS)
    page.search.set_text("obs")
    c.take("search", wait=0.6)
    page.search.set_text("")
    settle(0.4)


def prefs_page(app, c):
    from volegui.prefs import purge_paths_path, whitelist_path

    page = app.window.pages["prefs"]
    Path(whitelist_path()).parent.mkdir(parents=True, exist_ok=True)
    app.show_page("prefs")
    c.take("empty")
    for path in ("work", ".cache/huggingface"):
        (HOME / path).mkdir(parents=True, exist_ok=True)
    Path(whitelist_path()).write_text("Thumbnails\n~/.cache/huggingface\nmy photos\n")
    Path(purge_paths_path()).write_text("~/work\n/mnt/projects\n")
    until(lambda: page.rules is not None, 5)
    page.refresh()
    page.keep.entry.set_text("holiday")
    page.keep.add("holiday")
    c.take("lists")
    page.keep.entry.set_text("")
    page.scroller.get_vadjustment().set_value(9999)
    Path(whitelist_path()).unlink()
    Path(whitelist_path()).mkdir()
    page.refresh()
    page.scroller.get_vadjustment().set_value(0)
    c.take("blocked")
    Path(whitelist_path()).rmdir()
    Path(whitelist_path()).write_text("Thumbnails\n~/.cache/huggingface\n")
    page.refresh()


def window(app, c):
    """The small windows that belong to no page, and every page when narrow."""
    app.show_page("clean")
    page = app.window.pages["clean"]
    page._show_start()
    scene("clean-dry", *CLEAN, CLEAN_END)
    page.scan()
    ran(page)
    app.window.menu_button.popup()
    c.take("menu", app.window.menu_button.get_popover(), 0.6)
    app.window.menu_button.popdown()
    settle(0.4)
    app.activate_action("shortcuts", None)
    c.ask("shortcuts", "Keyboard shortcuts")
    app.activate_action("about", None)
    c.ask("about", "About Vole")
    danger, page.danger = page.danger, lambda: "removing files"
    app.activate_action("quit", None)
    c.ask("quit", "Stop and quit?")
    page.danger = danger
    npm = next(r.data for r in page.table.choices() if r.data["key"] == "npm cache")
    page._always_keep(npm)
    c.take("toast", wait=0.7)
    page._stop_keeping(npm)
    settle(4)
    page.scan()  # the narrow pictures begin at the top of the list
    ran(page)


def narrow(app, c):
    app.window.set_default_size(700, 500)
    settle(0.3)
    for size in ("11", "22"):
        Gtk.Settings.get_default().set_property("gtk-font-name", f"Ubuntu {size}")
        settle(0.2)
        for name in NAMES:
            app.show_page(name)
            page = app.window.pages[name]
            until(lambda: not getattr(page, "loading", False), 5)
            c.take(name + ("" if size == "11" else "-large-text"), wait=0.6)
    Gtk.Settings.get_default().set_property("gtk-font-name", "Ubuntu 11")
    app.window.set_default_size(1100, 760)
    settle(0.3)


def password(app, c):
    """The one window of another program: askpass.py as sudo runs it."""
    code = ("import sys\n"
            "from hands import Easel, Hands, desktop_like\n"
            "from gi.repository import GLib, Gtk\n"
            "import volegui.askpass as askpass\n"
            "def shot():\n"
            "    window = Gtk.Window.list_toplevels()[0]\n"
            "    hands = Hands(); hands.take(window)\n"
            "    window.remove_css_class('solid-csd')\n"
            "    Easel(hands).draw(picture, window)\n"
            "    window.close()\n"
            "picture = sys.argv.pop()\n"
            "Gtk.init(); desktop_like(); GLib.timeout_add(900, shot); askpass.main()\n")
    env = {**os.environ, "PYTHONPATH": f"{GUI}:{GUI}/tests"}
    subprocess.run([sys.executable, "-c", code, str(OUT / "password.xwd")], env=env, timeout=20, check=False)
    print("password", flush=True)


def main() -> int:
    make_engine()
    make_home()
    scenes()
    clean.home_disk = lambda: (21_800_000_000, 502_000_000_000)
    desktop_like()
    app = VoleApp()
    app.register(None)
    app.activate()
    for name in ("solid-csd", "csd"):  # a desktop that can draw transparent corners
        app.window.remove_css_class(name)
    c = Camera(app)
    for group, draw in (("clean", clean_page), ("apps", apps_page), ("build", build_page), ("status", status_page),
                        ("analyze", analyze_page), ("optimize", optimize_page), ("history", history_page),
                        ("prefs", prefs_page), ("window", window), ("narrow", narrow), ("password", password)):
        if c.wanted(group):
            draw(app, c)
    app.window.leave()
    settle(0.3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
