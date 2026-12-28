#!/usr/bin/python3
"""The whole app with the real engine, used the way a person uses it: real key
presses and clicks, and afterwards a look at what is on disk.

    gui/tests/run-e2e.sh [shots-dir] [part...]

Each part below is a program run of its own, with its own display and its own
throwaway HOME (run-gallery.sh makes both), so the parts run side by side. A
part refuses to start in any other HOME. What the pages say in states that are
hard to bring about is in the test_*.py files; the promises checked here are
the ones that need the whole app: what is removed is what was shown, and
nothing else is.
"""

import faulthandler
import os
import re
import signal
import stat
import sys
import tempfile
import time
import traceback
from pathlib import Path

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("refusing to run: HOME is not run-gallery.sh's throwaway folder")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

GUI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GUI))
from volegui import clean as clean_page, theme, widgets as w  # noqa: E402
from volegui.app import NAMES, VoleApp  # noqa: E402
from hands import (Hands, buttons, desktop_like, dialog, inside, pixel, screen, settle, shoot, until,  # noqa: E402
                   words)

SHOTS, PART = Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else ""
TRASH = HOME / ".local/share/Trash"
# What the engine and the app write about themselves, and what the programs
# they ask (go, flatpak, GTK) make on their first start.
OWN = (".config/vole", ".cache/vole", ".local/state", ".config/dconf", ".cache/fontconfig", ".cache/gstreamer-1.0", ".config/go", ".cache/flatpak")
checks: list[tuple[str, bool]] = []


def check(name: str, ok, detail=""):
    checks.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"\n     {detail}" if not ok and detail != "" else ""), flush=True)


# ---- files -------------------------------------------------------------------------
def put(path: str, size: int = 65536, days: float = 0) -> Path:
    p = HOME / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * size)
    if days:
        os.utime(p, (time.time() - days * 86400,) * 2)
    return p


def trashed(name: str, size: int = 20000) -> Path:
    """A file in the Trash, as a file manager puts it there."""
    for part in ("files", "info"):
        (TRASH / part).mkdir(parents=True, exist_ok=True)
        (TRASH / part).chmod(0o700)
    TRASH.chmod(0o700)
    document = put(f"Documents/{name}", size)
    (TRASH / f"info/{name}.trashinfo").write_text(
        f"[Trash Info]\nPath={document}\nDeletionDate=2020-01-01T00:00:00\n")
    return document.rename(TRASH / "files" / name)


def project(name: str, days: float = 30) -> Path:
    """A Node.js project whose node_modules can be installed again."""
    root = HOME / "www" / name
    put(f"www/{name}/node_modules/left-pad/index.js")
    for path in ("package.json", "package-lock.json", "node_modules/.package-lock.json"):
        (root / path).write_text("{}")
    for path in (*sorted(root.rglob("*"), reverse=True), root):
        os.utime(path, (time.time() - days * 86400,) * 2)
    return root


def disk() -> dict[str, tuple]:
    """Everything in the home folder that is not Vole's own record."""
    out = {}
    for folder, dirs, files in os.walk(HOME):
        for name in dirs + files:
            path = os.path.join(folder, name)
            short = os.path.relpath(path, HOME)
            if not any(short == o or short.startswith(o + "/") for o in OWN):
                st = os.lstat(path)
                out[short] = (st.st_mode, st.st_size if name in files else 0)
    return out


def slow_or_stuck(rules: str):
    """Put an rm in front of the engine's that behaves badly where told:
    `rules` are the branches of a shell `case` on the folder and arguments."""
    shim = HOME / "bin/rm"
    shim.parent.mkdir()
    shim.write_text(f'#!/bin/bash\ncase "$PWD $*" in\n{rules}\nesac\nexec /usr/bin/rm "$@"\n')
    shim.chmod(stat.S_IRWXU)
    os.environ["PATH"] = f"{shim.parent}:{os.environ['PATH']}"


def belongs(path: str, shown: list[str]) -> bool:
    """Whether a path lies in one of the paths a review showed, or is a
    folder that held nothing else."""
    return any(path == s or path.startswith(s + "/") for s in shown)


def children() -> list[str]:
    """The programs this app has started and that still run."""
    out = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            state, parent = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[:2]
            if int(parent) == os.getpid() and state != "Z":
                out.append(Path(f"/proc/{pid}/cmdline").read_text().replace("\0", " "))
        except OSError:
            continue
    return out


def strike(job, sig: int):
    """Send a signal to every process of a run of the engine."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.getsid(int(pid)) == job.proc.pid:
                os.kill(int(pid), sig)
        except OSError:
            continue


# ---- the app ------------------------------------------------------------------------
class Vole:
    def __init__(self, size=(1100, 760)):
        desktop_like()
        clean_page.disk_low = lambda *_: False  # how full this computer is changes the buttons
        self.app, self.hands, self.said = VoleApp(), Hands(), set()
        self.app.register(None)
        self.app.activate()
        self.win = self.app.window
        self.win.set_default_size(*size)
        self.hands.take(self.win)

    def go(self, name: str):
        self.win.show_page(name)
        settle()
        return self.win.pages[name]

    def button(self, label: str, window=None):
        """The button on screen whose words begin like this."""
        return next((b for name, b in buttons(window or self.win).items() if name.startswith(label)), None)

    def press(self, label: str, window=None):
        """Click a button. Not there or not usable is an error of the test."""
        window = window or self.win
        b = self.button(label, window)
        if b is None or not b.get_sensitive():
            raise AssertionError(f"no button “{label}” to press; there are {list(buttons(window))}")
        if self.hands.window is not window:
            self.hands.take(window)
        self.hands.click(b)

    def answer(self, title: str, action: str = "") -> object:
        """Take the dialog that asks this; click its action when given."""
        until(lambda: dialog(title) is not None, 5)
        dlg = dialog(title)
        if dlg is None:
            raise AssertionError(f"no dialog “{title}”")
        self.hands.centre(dlg, self.win)
        if action:
            self.press(action, dlg)
            self.back()
        return dlg

    def back(self):
        self.hands.take(self.win)

    def row(self, page, name: str):
        return next((r for r in page.table.all_rows() if r.values.get("name") == name), None)

    def tick(self, page, name: str, on: bool):
        """With the keyboard: the focus on the row, then Space."""
        row = self.row(page, name)
        if row.group is not None:
            row.group.set_open(True)
        settle(0.2)
        row.grab_focus()
        if row.checked != on:
            self.hands.key("space")
        if row.checked != on:
            raise AssertionError(f"{name} did not change its tick")

    def shot(self, name: str):
        shoot(SHOTS / f"{name}.xwd")

    def note(self):
        """Collect every word on screen, for the check of the words."""
        for top in Gtk.Window.list_toplevels():
            self.said.update(words(top))

    def leave(self):
        self.win.leave()
        settle(0.3)


def flat(s: str) -> str:
    return s.replace("\u00a0", " ")


def head(page) -> str:
    return flat(page.headline.get_text())


# ---- Clean -----------------------------------------------------------------------------
CACHES = {"Thumbnails": ".cache/thumbnails/large/a.png", "pip cache": ".cache/pip/http/a",
          "npm cache": ".npm/_cacache/content-v2/a", "Yarn cache": ".cache/yarn/v6/a",
          "Discord cache": ".config/discord/Cache/data_0"}


def cache_home():
    for i, path in enumerate(CACHES.values()):
        put(path, 65536 * (i + 2))
    put("Documents/letter.txt", 4096)
    put(".config/discord/settings.json", 100)
    put(".cache/some-app/state", 4096)
    put(".ssh/id_test", 400)


def scanned(v: Vole, page) -> bool:
    return until(lambda: page.state not in ("scanning", "removing"), 60)


def clean():
    """Scan, choose, agree, remove, receipt: the whole way by mouse and keyboard."""
    cache_home()
    trashed("old.txt")
    time.sleep(1.1)  # the engine counts whole seconds: old.txt was there before
    v = Vole()
    page = v.go("clean")
    check("clean opens on the state of the disk", re.fullmatch(r"[\d.]+ [GT]B free of [\d.]+ [GT]B", head(page)), head(page))
    v.shot("clean-start")
    before = disk()
    v.press("Scan")
    check("every area is on screen from the first moment",
          page.state == "scanning" and page.ledger.total >= 8 and list(buttons(page))[0] == "Stop", list(buttons(page)))
    seen = []
    ledger = page.ledger
    until(lambda: seen.append(ledger.done) or page.state != "scanning", 60)
    check("the count of areas never goes down and reaches the end", seen == sorted(seen) and ledger.done == ledger.total,
          f"{ledger.done} of {ledger.total}")
    check("the scan ends in a review", page.state == "review", head(page))
    check("the scan changed nothing", disk() == before, sorted(set(disk().items()) ^ set(before.items())))
    rows = {r.data["key"]: r for r in page.table.choices()}
    check("the review lists every cache", set(CACHES) <= set(rows), sorted(rows))
    check("caches start ticked, the Trash does not",
          all(rows[n].checked for n in CACHES) and not rows["Trash"].checked)
    check("something needs a password only when its row says so",
          all("Needs your password" in words(r) or "Needs your password" in words(r.group or r)
              for r in rows.values() if r.data["needs"] == "sudo" and r.get_mapped()))
    v.shot("clean-review")

    # What is ticked now is what may go. System rows are the machine's own.
    for row in rows.values():
        if row.data["section"] == "System" and row.checked:
            v.tick(page, row.values["name"], False)
    v.tick(page, "pip cache", False)
    v.tick(page, "Trash", True)
    picked = [r.data for r in page.table.picked()]
    shown = [os.path.relpath(os.path.expanduser(p), HOME) for r in picked for p, _kb in r["paths"]]
    size = sum(r["kb"] for r in picked)
    later = trashed("thesis.odt")
    fresh = put(CACHES["Thumbnails"].replace("a.png", "b.png"))
    before = disk()

    v.press("Remove")
    dlg = v.answer("Permanently remove")
    v.shot("clean-question")
    told = " ".join(words(dlg))
    check("the question names the amount and warns about the Trash",
          flat(dlg.get_title()) == f"Permanently remove {flat(w_size(size))}?" and "cannot be restored" in told, told)
    check("Cancel has the focus", dlg.get_focus() is dlg.cancel_button)
    v.hands.key("Return")
    until(lambda: dialog() is None, 3)
    check("Enter does not remove anything", disk() == before and page.state == "review" and dialog() is None)
    v.back()
    v.press("Remove")
    dlg = v.answer("Permanently remove")
    v.hands.key("Tab")
    on_red = dlg.get_focus() is dlg.action_button
    v.hands.key("Return")
    check("Enter does not press the red button either", on_red and disk() == before and page.state == "review")
    v.hands.key("Escape")
    until(lambda: dialog() is None, 3)
    check("Escape means no", dialog() is None and disk() == before)
    v.back()
    v.press("Remove")
    v.answer("Permanently remove", "Remove")
    check("the page says it is removing", page.state in ("removing", "receipt"))
    scanned(v, page)
    after = disk()
    gone = {p for p in before if p not in after}
    check("the receipt says what was removed", page.state == "receipt" and re.fullmatch(r"\d+ [KM]B removed", head(page)), head(page))
    check("everything that went was shown before", gone and all(belongs(p, shown + [".local/share/Trash/info"]) for p in gone),
          sorted(p for p in gone if not belongs(p, shown)))
    left = [p for p in shown if (HOME / p).exists() and p != ".cache/thumbnails/large"]
    check("everything that was shown and ticked went", not left, left)
    check("nothing new appeared", set(after) <= set(before), sorted(set(after) - set(before)))
    check("what was trashed after the scan stays, with its way back",
          later.exists() and (TRASH / "info/thesis.odt.trashinfo").exists() and not (TRASH / "files/old.txt").exists())
    check("an unticked row stays", (HOME / CACHES["pip cache"]).exists())
    check("settings, documents and keys stay", all((HOME / p).exists() for p in (
        ".config/discord/settings.json", "Documents/letter.txt", ".ssh/id_test", ".cache/some-app/state")))
    check("the receipt adds up", sum(g["kb"] for g in page.results.values()) >= size - 8, f"{page.results} {size}")
    v.shot("clean-receipt")
    log = (HOME / ".local/state/vole/operations.log").read_text()
    check("the log has every removal", "thumbnails" in log and "_cacache" in log and str(fresh.parent) in log)
    v.press("Show in History")
    history = v.win.pages["history"]
    until(lambda: history.loaded and not history.loading, 20)
    check("History has the run", head(history).startswith("Last change today"), head(history))
    v.shot("history")
    page = v.go("clean")
    v.press("Done")
    check("Done goes back to the start and knows the last run", page.state == "start"
          and "Last cleaned today" in page.status_left.get_text(), page.status_left.get_text())
    v.leave()


def w_size(kb: int) -> str:
    from volegui.util import human_kb
    return human_kb(kb)


def partial():
    """A cache that can only be removed in part is a failure, by name, and can be tried again."""
    cache_home()
    stuck = put(".cache/pip/selfcheck.json", 200_000)
    slow_or_stuck("*/.cache/pip*selfcheck*) /usr/bin/rm -rf ./http; exit 1 ;;")
    v = Vole()
    page = v.go("clean")
    v.press("Scan")
    scanned(v, page)

    def remove_all():
        for row in page.table.choices():
            if row.data["section"] == "System" and row.checked:
                v.tick(page, row.values["name"], False)
        page._remove(page._selection())
        scanned(v, page)

    def marks() -> list[str]:
        return [m.kind for m in inside(page) if isinstance(m, w.Mark) and m.get_mapped()]

    remove_all()
    said = " ".join(words(page))
    check("a part that stayed is shown as failed, not as done", "cross" in marks() and "pip cache" in said, f"{marks()} {said}")
    check("the rest was removed and is counted", "removed" in head(page) and not (HOME / CACHES["npm cache"]).exists(), head(page))
    check("what stayed is still there", stuck.exists())
    check("the removal is not called a success", "not removed completely" in said, said)
    v.shot("clean-partial")
    v.press("Try again")
    strike(page.job, signal.SIGKILL)
    scanned(v, page)
    said = " ".join(words(page))
    check("a second try that was killed leaves the failure as it is", stuck.exists() and "cross" in marks()
          and "1 item removed in part" in said and head(page) == "Removing did not finish", f"{marks()} {said}")
    v.press("Scan again")
    scanned(v, page)
    (HOME / "bin/rm").unlink()
    stuck.parent.chmod(0o555)  # nothing in it can be taken out
    remove_all()
    stuck.parent.chmod(0o755)
    settle()
    v.press("Try again")
    scanned(v, page)
    check("Try again finishes it", not stuck.exists() and "not removed completely" not in " ".join(words(page)),
          f"{stuck.exists()} {words(page)}")
    v.leave()


def stop():
    """Stop, and an engine that is killed, while scanning and while removing."""
    cache_home()
    for i in range(3000):
        put(f".cache/yarn/v6/n{i}", 10)
        put(f".npm/_cacache/content-v2/n{i}", 10)
    v = Vole()
    page = v.go("clean")
    before = disk()
    v.press("Scan")
    until(lambda: page.run.rows(), 20)
    strike(page.job, signal.SIGSTOP)  # held still: on a busy computer it could be done before Stop
    v.press("Stop")
    strike(page.job, signal.SIGCONT)
    scanned(v, page)
    check("a stopped scan offers nothing to remove", page.state == "stopped" and head(page) == "Scan stopped"
          and v.button("Remove") is None, f"{page.state} {list(buttons(page))}")
    check("a stopped scan leaves no program behind", until(lambda: not children(), 5), children())
    check("a stopped scan changed nothing", disk() == before)
    v.shot("clean-stopped")

    v.press("Scan again")
    until(lambda: page.run.rows(), 20)
    strike(page.job, signal.SIGKILL)
    scanned(v, page)
    check("half a scan is never a review", page.state == "failed" and head(page) == "The scan did not finish"
          and v.button("Remove") is None, f"{page.state} {head(page)}")
    v.shot("clean-crashed")

    for name, how in (("stopped", signal.SIGSTOP), ("killed", signal.SIGKILL)):
        cache_home()
        page.scan()
        scanned(v, page)
        before = disk()
        ticked = [r for r in page._selection() if r["section"] != "System"]
        page._remove(ticked)
        check(f"{name}: removing is something to ask about before quitting", v.win.danger() == "removing files")
        until(lambda: page.run.rows() or page.state != "removing", 20)
        strike(page.job, how)
        if how == signal.SIGSTOP:  # held still, so that Stop comes in the middle
            v.press("Stop")
            strike(page.job, signal.SIGCONT)
        scanned(v, page)
        gone = set(before) - set(disk())
        shown = [os.path.relpath(os.path.expanduser(p), HOME) for r in ticked for p, _kb in r["paths"]]
        check(f"{name}: only what was agreed to is gone", gone and all(belongs(p, shown) for p in gone),
              sorted(p for p in gone if not belongs(p, shown))[:5])
        broken = "before you stopped" in head(page) if how == signal.SIGSTOP else head(page) == "Removing did not finish"
        check(f"{name}: the receipt says that it did not finish, and what had gone",
              page.state == "receipt" and broken and "removed" in " ".join(words(page)), f"{head(page)} | {words(page)}")
        still = [r["key"] for r in ticked if (HOME / CACHES.get(r["key"], ".")).is_file()]
        done = [k for k, g in page.results.items() if g["state"] == "done"]
        check(f"{name}: nothing still there is called removed", not set(still) & set(done), f"{still} {done}")
        check(f"{name}: no program is left", until(lambda: not children(), 5), children())
        v.shot(f"clean-{name}")
    page = v.go("history")
    until(lambda: page.loaded and not page.loading, 20)
    check("History shows the broken runs", sum(len(d.items) for d in page.table.rows) >= 1, head(page))
    v.leave()


# ---- Build output -----------------------------------------------------------------------------
def purge():
    old, new, rebuilt = project("old"), project("new", 0), project("rebuilt")
    project("stuck")
    slow_or_stuck("*/www/stuck*node_modules*) /usr/bin/rm -f ./node_modules/left-pad/index.js; exit 1 ;;")
    v = Vole()
    page = v.go("purge")
    check("nothing is scanned before it is asked for", page.job is None and "Find old build folders" == head(page))
    v.shot("build-start")
    before = disk()
    v.press("Scan")
    until(lambda: page.stage not in ("scan",) and not getattr(page, "building", False), 60)
    by = {os.path.basename(os.path.dirname(r.data["path"])): r for r in page.table.choices()}
    check("old folders start ticked, a recent one does not", set(by) == {"old", "new", "rebuilt", "stuck"}
          and by["old"].checked and not by["new"].checked, {k: r.checked for k, r in by.items()})
    check("the scan changed nothing", disk() == before)
    v.shot("build-review")
    now = time.time()  # installed again: nothing but its age keeps it from being removed
    for path in (rebuilt / "node_modules").rglob("*"):
        os.utime(path, (now, now))
    os.utime(rebuilt / "node_modules")
    v.press("Remove")
    dlg = v.answer("Permanently remove")
    check("the question says that the user's own files stay", "Your own files in the projects stay." in " ".join(words(dlg)))
    v.shot("build-question")
    v.press("Remove", dlg)
    v.back()
    until(lambda: page.stage == "result", 60)
    gone = {p for p in before if not (HOME / p).exists() and not os.path.lexists(HOME / p)}
    check("only ticked folders went", gone and all(belongs(p, ["www/old/node_modules", "www/stuck/node_modules"]) for p in gone),
          sorted(gone))
    check("the old folder went, its project stayed", not (old / "node_modules").exists() and (old / "package.json").exists())
    check("the unticked folder stayed", (new / "node_modules/left-pad/index.js").exists())
    check("a folder rebuilt since the scan stayed", (rebuilt / "node_modules/left-pad/index.js").exists())
    said = " ".join(words(page))
    check("the failure is the headline", head(page) == "1 folder was not removed completely", head(page))
    check("each folder has its answer", "node_modules removed" in said and "changed since the scan" in said
          and "not removed completely" in said, said)
    check("the list of folders was cleaned up", page.only_file is None and not list(Path(tempfile.gettempdir()).glob("vole-purge-*")))
    v.shot("build-partial")
    (HOME / "bin/rm").unlink()
    page.scan()
    until(lambda: page.job.running() and page.job.proc.poll() is None, 5)
    strike(page.job, signal.SIGKILL)
    until(lambda: page.stage != "scan", 20)
    check("a scan that was killed is no review", page.stage in ("failed", "review") and (
        page.stage == "review" or v.button("Remove") is None), page.stage)
    page.scan()
    until(lambda: page.stage != "scan", 60)
    until(lambda: not page.building, 10)
    page._remove([r.data for r in page.table.choices()])
    until(lambda: page.stage == "result", 60)
    check("without trouble the receipt has the amount", re.fullmatch(r"\d+ KB removed", head(page)), head(page))
    v.shot("build-receipt")
    v.leave()


# ---- Analyze ------------------------------------------------------------------------------------
def analyze():
    put("Documents/big/film.bin", 900_000)
    put("Documents/big/notes.txt", 5000)
    put("Documents/keep.txt", 4096)
    put("Documents/goes.bin", 300_000)
    put(".ssh/id_test", 400)
    v = Vole()
    page = v.go("analyze")
    ready = lambda: until(lambda: not page.loading and page.model is not None and not page.model.waiting, 90)  # noqa: E731
    ready()
    check("the overview measures the computer", "measured on this computer" in head(page), head(page))
    page.navigate(str(HOME / "Documents"))
    ready()
    names = [r.values["name"] for r in page.tables["folder"].rows]
    check("a folder lists the largest first", names[:2] == ["big", "goes.bin"] and "keep.txt" in names, names)
    check("it does not claim to know what is needed", "does not know if you still need" in page.line.get_text())
    v.back()
    page.tables["folder"].rows[0].grab_focus()
    v.hands.key("Return")
    ready()
    check("Enter opens the folder in the row", page.place[0] == str(HOME / "Documents/big"), page.place)
    v.hands.key("Alt+Up")
    ready()
    check("Alt+Up goes back up, to the same row", page.place[0] == str(HOME / "Documents")
          and v.win.get_focus() is page.tables["folder"].rows[0], page.place)
    v.press("Map")
    settle(0.3)
    check("the map has a square for each", len(page.treemap.tiles) == 3, len(page.treemap.tiles))
    v.press("List")
    settle(0.3)

    rows = {r.values["name"]: r for r in page.tables["folder"].rows}
    for name in ("goes.bin", "keep.txt"):
        rows[name].grab_focus()
        v.hands.key("space")
    (HOME / "Documents/keep.txt").unlink()  # gone behind the app's back
    v.press("Move 2 items to Trash")
    dlg = v.answer("Move 2 items to the Trash?")
    check("moving to the Trash can be undone, so its button is not red",
          not dlg.action_button.has_css_class("vole-destructive") and "restore them from the Trash" in " ".join(words(dlg)))
    v.press("Move to Trash", dlg)
    v.back()
    until(lambda: not page.moving, 30)
    settle(0.3)
    check("the file is in the Trash, with its way back", not (HOME / "Documents/goes.bin").exists()
          and (TRASH / "files/goes.bin").exists() and (TRASH / "info/goes.bin.trashinfo").exists())
    names = [r.values["name"] for r in page.tables["folder"].rows]
    check("the list follows", names == ["big"], names)

    put("Documents/a.bin", 9000)
    held = HOME / "Documents/held"
    put("Documents/held/x", 9000)
    v.hands.key("F5")
    ready()
    real = v.app.engine.trash
    v.app.engine.trash = lambda paths, on_done: real([p for p in paths if "held" not in p] + [str(HOME / ".ssh")], on_done)
    page.trash([i for i in page.model.items if i.name in ("a.bin", "held")])
    until(lambda: not page.moving, 30)
    settle(0.3)
    said = " ".join(words(page))
    check("a partial failure is a notice that names what stayed", held.exists() and not (HOME / "Documents/a.bin").exists()
          and "“held” was not moved." in said, said)
    v.shot("analyze-partial")
    v.app.engine.trash = real
    answer = []
    real([str(HOME / ".ssh/id_test"), str(HOME), "/usr/bin/env"], lambda *told: answer.extend(told))
    until(lambda: answer, 20)
    moved, errors = answer
    check("the engine refuses keys, the home folder and the system", not moved and len(errors) == 3
          and (HOME / ".ssh/id_test").exists(), f"{moved} {errors}")

    page.navigate(str(HOME / "nowhere"))
    until(lambda: not page.loading, 30)
    check("a folder that is gone is said to be gone", "is not there anymore" in head(page), head(page))
    page.navigate("/usr")
    until(lambda: page.job is not None, 5)
    settle(0.3)
    strike(page.job, signal.SIGKILL) if page.job else None
    until(lambda: not page.loading, 60)
    check("a measurement that was killed is said to have failed",
          "could not be measured" in head(page) or "holds" in head(page), head(page))
    v.shot("analyze-failed")

    many = HOME / "Documents/many"
    for i in range(1500):
        put(f"Documents/many/{i}", 10)
    page.navigate(str(many))
    until(lambda: page.place[0] == str(many) and not page.loading and page.model is not None, 60)
    page.trash(list(page.model.items))
    until(lambda: len(os.listdir(many)) < 1490, 20)
    job = next(j for j in v.app.engine.jobs if j.running())
    strike(job, signal.SIGSTOP)  # held still: it could be done before the answer
    v.hands.key("Control+q")
    dlg = v.answer("Stop and quit?")
    check("quitting asks while files move to the Trash", "moving files to the Trash" in " ".join(words(dlg)), words(dlg))
    left = len(os.listdir(many))
    v.press("Stop and quit", dlg)
    strike(job, signal.SIGCONT)
    ended = until(lambda: not job.running(), 5)
    settle(0.5)
    check("the rest is left alone, and nothing is lost", ended and left > 0 and len(os.listdir(many)) >= left - 1
          and len(os.listdir(many)) + sum((TRASH / "files" / str(i)).exists() for i in range(1500)) == 1500,
          f"{ended} {left} {len(os.listdir(many))}")


# ---- Apps ------------------------------------------------------------------------------------------
def apps():
    folder = HOME / ".config/autostart"
    folder.mkdir(parents=True)
    mine = folder / "demo.desktop"
    mine.write_text("[Desktop Entry]\n# kept comment\nType=Application\nName=Demo Agent\nExec=/bin/true --demo\n")
    (folder / "gone.desktop").write_text("[Desktop Entry]\nType=Application\nName=Gone Tool\nExec=/opt/gone/tool\n")
    (folder / "odd.desktop").write_bytes(b"\x00\xff not a desktop file\n[[[")
    v = Vole()
    page = v.go("apps")
    check("the page says that it reads the list", "Reading" in head(page), head(page))
    until(lambda: page.installed.read_at or page.installed.error, 120)
    settle(0.3)
    check("the list is there, or says that there is none",
          re.fullmatch(r"[\d,]+ apps? installed|No apps found", head(page)), head(page))
    v.shot("apps")
    plan = page.installed.ask([{"name": "No Such App", "uninstall_name": "vole-e2e-no-such-app"}])
    v.hands.centre(plan, v.win)
    until(lambda: plan.ended is not None, 60)
    check("a plan that failed cannot be carried out", not plan.go.get_sensitive(), words(plan))
    v.shot("apps-plan-failed")
    v.hands.key("Escape")
    v.back()

    v.press("Startup")
    settle(0.4)
    row = next(r for r in page.startup.table.all_rows() if r.values["name"] == "Demo Agent")
    check("a program that is gone is said to be gone", "Its program is no longer installed" in words(page), words(page))
    v.shot("startup")
    row.grab_focus()
    v.hands.key("space")
    settle(0.3)
    text = mine.read_text()
    check("switching off keeps the file and its own lines", "Hidden=true" in text and "# kept comment" in text
          and "Exec=/bin/true --demo" in text, text)
    v.hands.key("space")
    settle(0.3)
    check("switching on again restores it", "Hidden=true" not in mine.read_text(), mine.read_text())
    v.hands.key("Control+f")
    v.hands.write("gone")
    until(lambda: page.startup.table.shown() == 1, 3)
    check("Ctrl+F searches", page.startup.table.shown() == 1, page.startup.table.shown())
    v.leave()


# ---- Status --------------------------------------------------------------------------------------------
def status():
    v = Vole()
    feed = lambda: [c for c in children() if "status-go" in c]  # noqa: E731
    check("nothing is measured before the page is opened", not feed(), feed())
    page = v.go("status")
    until(lambda: page.have_data and len(page.history["cpu"]) >= 2, 30)
    check("the figures arrive", page.rows["cpu"].values["now"].endswith("%")
          and "available of " in page.rows["memory"].values["what"], page.rows["memory"].values)
    check("one feed runs", len(feed()) == 1, feed())
    v.shot("status")
    v.go("clean")
    check("on another page it stops", until(lambda: not feed(), 4), feed())
    v.go("status")
    check("and goes on when one comes back", until(lambda: len(feed()) == 1, 4), feed())
    v.press("Pause")
    check("Pause stops it", until(lambda: not feed(), 4) and v.button("Resume") is not None, feed())
    v.go("clean")
    v.go("status")
    settle(0.5)
    check("a pause lasts over a visit elsewhere", not feed() and page.paused, feed())
    v.press("Resume")
    until(lambda: feed() and page.job is not None, 4)
    strike(page.job, signal.SIGKILL)
    until(lambda: "stopped" in head(page), 5)
    check("a feed that ended is not shown as live", head(page) == "Status stopped updating"
          and v.button("Try again") is not None, head(page))
    v.shot("status-ended")
    v.press("Try again")
    check("Try again starts it", until(lambda: len(feed()) == 1, 4))
    v.leave()
    check("closing the window ends it", until(lambda: not feed(), 6), feed())


# ---- Optimize ---------------------------------------------------------------------------------------------
def optimize():
    v = Vole()
    page = v.go("optimize")
    before = disk()
    v.press("Check")
    until(lambda: page.stage != "busy", 90)
    check("a check has an outcome for every task", page.stage == "result" and len(page.tasks) >= 8
          and all(t["outcome"] for t in page.tasks) and page.ledger.done == page.ledger.total,
          f"{page.stage} {page.tasks}")
    check("a check changes nothing", disk() == before, sorted(set(disk()) ^ set(before)))
    v.shot("optimize-check")
    page.run(dry=False)
    check("a real run is something to ask about before quitting", v.win.danger() == "optimizing")
    v.hands.key("Control+q")
    dlg = v.answer("Stop and quit?")
    check("Ctrl+Q asks while something is being changed", v.win.get_visible() and "optimizing" in " ".join(words(dlg)), words(dlg))
    v.shot("quit-question")
    v.press("Keep going", dlg)
    v.back()
    until(lambda: page.stage != "busy", 90)
    check("Keep going lets it finish", page.stage == "result" and page.summary is not None and not page.dry, head(page))
    check("nothing failed", not any(t["outcome"] == "failed" for t in page.tasks), page.summary)
    v.shot("optimize-result")
    page.run(dry=True)
    until(lambda: page.current["name"], 20)
    strike(page.job, signal.SIGKILL)
    until(lambda: page.stage != "busy", 20)
    check("a check that was killed is no result", head(page) == "The check did not finish", head(page))
    v.shot("optimize-failed")
    v.leave()


# ---- settings that are broken ---------------------------------------------------------------------------------
def settings():
    """Files a person or a disk has spoiled: the app opens, says so, and removes nothing it should keep."""
    cache_home()
    config, state = HOME / ".config/vole", HOME / ".local/state/vole"
    config.mkdir(parents=True)
    state.mkdir(parents=True)
    (config / "whitelist").write_bytes(b"# mine\n\xff\xfe caf\xe9\nThumbnails\nNo Such Rule\n~/.cache/pip\n")
    (config / "purge_paths").write_bytes(b"\x00\x01\xff\n/nowhere\n~/www\n")
    (state / "operations.log").write_bytes(b"\xff\xfe\x00 rubbish\n[2026-01-01 00:00:00] [clean] REMOVED\n\n\n")
    (HOME / ".config/autostart").mkdir()
    (HOME / ".config/autostart/x.desktop").symlink_to("x.desktop")
    TRASH.mkdir(parents=True)
    TRASH.chmod(0o700)
    (TRASH / "files").write_text("a file where a folder should be")
    v = Vole()
    for name in NAMES:
        page = v.go(name)
        check(f"{name} opens with spoiled files", "could not be opened" not in head(page), head(page))
    page = v.win.pages["history"]
    until(lambda: not page.loading, 20)
    check("a spoiled log is not an empty page", head(page) not in ("", "Reading…"), head(page))
    page = v.go("prefs")
    until(lambda: page.rules is not None, 20)
    settle(0.3)
    said = " ".join(words(page))
    check("entries the engine ignores are marked", "Ignored: nothing in Clean has this name" in said, said)
    v.shot("prefs-spoiled")

    page = v.go("clean")
    page.scan()
    scanned(v, page)
    offered = [r.data["key"] for r in page.table.choices()] if page.state == "review" else []
    check("what is on a spoiled keep list is still kept", page.state == "review" and "Thumbnails" not in offered
          and "pip cache" not in offered and "npm cache" in offered, f"{head(page)} {offered}")
    page._remove([r for r in page._selection() if r["section"] != "System"])
    scanned(v, page)
    check("and stays when the rest goes", (HOME / CACHES["Thumbnails"]).exists() and (HOME / CACHES["pip cache"]).exists()
          and not (HOME / CACHES["npm cache"]).exists(), head(page))

    (config / "whitelist").unlink()
    (config / "whitelist").mkdir()
    page.scan()
    scanned(v, page)
    check("with a keep list that cannot be read nothing is offered", page.state == "failed" and v.button("Remove") is None,
          f"{page.state} {head(page)} {page.line.get_text()}")
    v.shot("clean-no-keep-list")
    page = v.go("prefs")
    check("Preferences says why", "cannot be read" in " ".join(words(page)), words(page))
    v.leave()


# ---- the window ------------------------------------------------------------------------------------------------------
def look():
    """Every page: colours, the narrow window, the keyboard, the words."""
    dark = os.environ.get("VOLE_GUI_COLOR_SCHEME") == "dark"
    cache_home()
    project("old")
    v = Vole()
    manager = Adw.StyleManager.get_default()
    check("the app follows light or dark", manager.get_dark() == dark)
    side, content = (theme.TOKENS[t][dark] for t in ("side", "bg"))
    dump = screen()
    check("sidebar and page have the design's colours", (pixel(dump, 5, 700), pixel(dump, 600, 15)) == (side, content),
          (pixel(dump, 5, 700), pixel(dump, 600, 15)))
    manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT if dark else Adw.ColorScheme.FORCE_DARK)
    dump = screen()
    check("and change at once with the system", pixel(dump, 5, 700) == theme.TOKENS["side"][not dark], pixel(dump, 5, 700))
    manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT)
    settle(0.3)

    # ---- keyboard
    for i, name in enumerate(NAMES[:-1], start=1):
        v.hands.key(f"Alt+{i}")
        if v.win.current != name:
            check(f"Alt+{i} opens {name}", False, v.win.current)
    check("Alt+1 to Alt+7 open the pages", v.win.current == "history", v.win.current)
    v.hands.key("Control+comma")
    check("Ctrl+, opens Preferences", v.win.current == "prefs", v.win.current)
    v.hands.key("Alt+1")
    v.hands.key("F5")
    page = v.win.pages["clean"]
    scanned(v, page)
    check("F5 scans", page.state == "review", page.state)
    reached = []
    v.win.nav["clean"].grab_focus()
    for _ in range(40):
        v.hands.key("Tab")
        focus = v.win.get_focus()
        if focus is None or focus in reached:
            break
        reached.append(focus)
    check("Tab reaches the buttons and the table", any(f is page.remove_btn for f in reached)
          and any(isinstance(f, w.ItemRow) for f in reached), [type(f).__name__ for f in reached])
    row = page.table.rows[0]
    row.grab_focus()
    v.hands.key("Left")
    shut = not row.is_open
    v.hands.key("Right")
    check("Left and Right close and open a group", shut and row.is_open)
    v.hands.key("Down")
    check("Down goes to the next row", v.win.get_focus() is not row and isinstance(v.win.get_focus(), w.ItemRow))
    for keys, title in (("Control+question", "Keyboard shortcuts"), (None, "About Vole")):
        if keys:
            v.hands.key("Control+Shift+slash")
        else:
            v.app.activate_action("about", None)
        dlg = v.answer(title)
        settle(0.5)
        v.note()
        v.shot(title.split()[0].lower() if keys is None else "shortcuts")
        v.hands.key("Escape")
        check(f"Escape closes {title}", until(lambda: dialog() is None, 3), dlg.get_title())
        v.back()

    # ---- every page, wide and at the smallest size
    v.go("purge").scan()
    v.go("optimize")
    until(lambda: v.win.pages["purge"].stage == "review" and not v.win.pages["purge"].building, 60)
    v.go("analyze").navigate(str(HOME))
    until(lambda: not v.win.pages["analyze"].loading, 60)
    v.go("status")
    until(lambda: v.win.pages["status"].have_data, 20)
    v.go("apps")
    until(lambda: v.win.pages["apps"].installed.read_at or v.win.pages["apps"].installed.error, 120)
    v.go("history")
    settle(0.5)
    theme_name = "dark" if dark else "light"
    for name in NAMES:
        v.go(name)
        v.note()
        v.shot(f"{theme_name}-{name}")
    v.win.set_default_size(700, 500)
    settle(0.4)
    check("at 700 x 500 the sidebar is a rail of icons with tooltips", v.win.rail and v.win.side.get_width() in (47, 48)
          and all(r.get_tooltip_text() and not r.label.get_visible() for r in v.win.nav.values()), v.win.side.get_width())
    for size in ("Ubuntu 11", "Ubuntu 22"):
        Gtk.Settings.get_default().set_property("gtk-font-name", size)
        out = {}
        for name in NAMES:
            page = v.go(name)
            settle(0.25)
            least = v.win.measure(Gtk.Orientation.HORIZONTAL, -1)[0], v.win.measure(Gtk.Orientation.VERTICAL, 700)[0]
            if least[0] > 700 or least[1] > 500:
                out[name] = least
            for part in inside(page):
                if isinstance(part, (Gtk.Button, Gtk.Label, Gtk.Switch)) and part.get_mapped() and part.get_child_visible():
                    x = part.translate_coordinates(v.win, 0, 0)[0]
                    if x < 0 or x + part.get_width() > 700:
                        out.setdefault(name, f"{type(part).__name__} {words(part)} at {x:.0f}, {part.get_width()} wide")
            v.shot(f"{theme_name}-narrow-{name}" + ("" if size.endswith("11") else "-large"))
        check(f"every page fits 700 x 500 with {size}", not out, out)
    Gtk.Settings.get_default().set_property("gtk-font-name", "Ubuntu 11")

    # ---- words
    spinners = [t for t in Gtk.Window.list_toplevels() if any(isinstance(x, Gtk.Spinner) for x in inside(t))]
    check("no spinner anywhere", not spinners)
    mole = sorted(s for s in v.said if re.search(r"\bmole\b", s, re.I) and not re.search(
        r"based on Mole CLI|affiliated with or endorsed by the Mole project|Source code of Mole CLI", s, re.I))
    check("Mole is named only as the source", not mole, mole)
    small = sorted(s for s in v.said if s == "vole" or "!" in s)
    check("the name is Vole, and nothing shouts", not small, small)
    v.leave()


PARTS = {f.__name__: f for f in (clean, partial, stop, purge, analyze, apps, status, optimize, settings, look)}


def main() -> int:
    if PART not in PARTS:
        sys.exit(f"parts: {' '.join(PARTS)}")
    try:
        PARTS[PART]()
    except Exception as e:  # noqa: BLE001 - the rest of the part cannot run
        traceback.print_exc()
        check(f"{PART} goes through to its end", False, repr(e))
    for folder, _dirs, _files in os.walk(HOME):  # run-gallery.sh has to remove it
        os.chmod(folder, 0o700)
    failed = [n for n, ok in checks if not ok]
    print(f"Ran {len(checks)} checks, {len(failed)} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    faulthandler.register(signal.SIGUSR1)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    sys.exit(main())
