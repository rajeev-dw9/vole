#!/usr/bin/python3
"""Build output and Optimize: what the pages say about runs that went well,
were stopped, failed or broke off. Stand-in engines write the records; two
tests run the real engine on projects made in the throwaway HOME.

    RUN=test_optpurge.py gui/tests/run-gallery.sh <any-dir> [test name...]
"""

import errno
import os
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("run this through gui/tests/run-gallery.sh, which gives it a throwaway HOME")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from volegui import engine as engine_mod, theme, util, widgets as w  # noqa: E402
from volegui.engine import Engine  # noqa: E402
from volegui.optimize import OptimizePage  # noqa: E402
from volegui.purge import PurgePage, _labels  # noqa: E402

Adw.init()
theme.install()
DAY = 86400
NOW = int(time.time())
WWW = HOME / "www"


def until(done, seconds=20.0):
    end, context = time.monotonic() + seconds, GLib.MainContext.default()
    while not done():
        if time.monotonic() > end:
            return False
        if not context.iteration(False):
            time.sleep(0.005)
    return True


def settle(seconds=0.1):
    end = time.monotonic() + seconds
    until(lambda: time.monotonic() > end, seconds + 1)


class FakeEngine(Engine):
    """An engine folder whose `vole` writes the given records: `dry` for a
    --dry-run, `real` otherwise. A record that is a string is shell code."""

    def __init__(self, dry=(), real=()):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        (root / "bin").mkdir()
        (root / "VERSION").write_text("2.0.0\n")
        script = ("#!/bin/bash\nargs=\"$*\"\nwhile [[ $# -gt 1 ]]; do [[ \"$1\" == --only-file ]] && only=\"$2\"\n"
                  "[[ \"$1\" == --porcelain ]] && fd=\"$2\"; shift; done\ntrap 'exit 130' INT TERM\n"
                  "[[ -n \"${only:-}\" ]] && cp \"$only\" \"$0.only\"\n"
                  "if [[ \"$args\" == *--dry-run* ]]; then\n" + self._body(dry) + "else\n" + self._body(real) + "fi\n")
        (root / "vole").write_bytes(os.fsencode(script))
        (root / "vole").chmod(0o755)
        super().__init__(root)

    @staticmethod
    def _body(records):
        out = ":\n"
        for r in records:
            if isinstance(r, str):
                out += r + "\n"
            else:
                words = " ".join("'" + str(f).replace("'", "'\\''") + "'" for f in r)
                out += f"(IFS=$'\\t'; set -- {words}; printf '%s\\n' \"$*\" >&\"$fd\")\n"
        return out

    def only(self) -> list[str]:
        return Path(self.script + ".only").read_text(errors="surrogateescape").splitlines()


def scan_records(folders, warn=()):
    """folders: [(path below ~/www, kb or "", state, days)]"""
    paths = [str(WWW / f[0]) for f in folders]
    out = [("plan", *paths)] if paths else []
    for i, (path, f) in enumerate(zip(paths, folders), start=1):
        out += [("progress", i, len(paths), path), ("measured", path, f[1])]
    out += [("warn", s) for s in warn]
    out += [("artifact", p, f[1], f[2], NOW - f[3] * DAY) for p, f in zip(paths, folders)]
    n = sum(1 for f in folders if f[2] == "old")
    return out + [("summary", "dry", n, sum(f[1] or 0 for f in folders if f[2] == "old"), 0, 31_200_000)]


FOLDERS = [("web-shop/node_modules", 812_000, "old", 40), ("web-shop/dist", 41_000, "old", 40),
           ("raytracer/target", 1_930_000, "old", 96), ("notes-app/node_modules", 466_000, "recent", 2),
           ("notes-app/.next", 118_000, "recent", 0), ("thesis-plots/.venv", 388_000, "old", 170),
           ("api-server/node_modules", 291_000, "busy", 0), ("old-site/vendor", 57_000, "old", 400),
           ("archive/build", "", "old", 700)]


class PageTest(unittest.TestCase):
    kind = PurgePage

    def page(self, dry=(), real=(), engine=None):
        self.engine = engine or FakeEngine(dry, real)
        self.went = []
        page = self.kind(SimpleNamespace(engine=self.engine, show_page=self.went.append))
        window = Gtk.Window(child=page, default_width=900, default_height=700)
        window.present()
        self.addCleanup(window.destroy)
        return page

    @staticmethod
    def rows(page):
        """Name, words and size of every row of the table on screen."""
        table = page.body.get_first_child()
        table = getattr(table, "table", table)
        return [tuple(r.values.get(c.key, "") for c in table.columns) for r in table.all_rows()]

    @staticmethod
    def labels(page):
        out, b = [], page.buttons.get_first_child()
        while b is not None:
            out.append(b.get_label())
            b = b.get_next_sibling()
        return out


class BuildOutput(PageTest):
    def scanned(self, folders=FOLDERS, real=(), warn=()):
        page = self.page(scan_records(folders, warn), real)
        page.scan()
        self.assertTrue(until(lambda: page.stage == "review" and not getattr(page, "building", False)), page.stage)
        return page

    def removed(self, real, folders=None, stop=False):
        page = self.scanned(folders or [(f"p{i}/node_modules", 1000 * i, "old", 30) for i in (1, 2, 3)], real)
        page._remove([r.data for r in page.table.picked()])
        if stop:
            self.assertTrue(until(lambda: "waiting" in page.log))
            self.assertEqual(page.danger(), "removing files")
            page.stop()
        self.assertTrue(until(lambda: page.stage == "result"))
        self.assertEqual((page.danger(), page.only_file), ("", None))
        return page

    def test_review(self):
        page = self.scanned()
        ticked = {r.data["path"].replace(f"{WWW}/", "") for r in page.table.picked()}
        self.assertEqual(ticked, {f[0] for f in FOLDERS if f[2] == "old"})
        rows = {r.data["path"].replace(f"{WWW}/", ""): r for r in page.table.all_rows() if r.data}
        self.assertIsNone(rows["api-server/node_modules"].check)
        self.assertEqual(rows["archive/build"].values["size"], "Not known")
        self.assertEqual(rows["notes-app/node_modules"].values["last"], "2 days ago")
        # One size is not known, so the total is not claimed.
        self.assertEqual(page.headline.get_text(), f"{util.human_kb(3_228_000)} selected")
        self.assertIn("6 of 8 folders in 6 projects, 1 of unknown size", page.line.get_text())
        self.assertEqual(page.remove_btn.get_label(), "Remove 6 folders…")
        rows["archive/build"].set_checked(False)
        page._update()
        self.assertEqual(page.remove_btn.get_label(), f"Remove {util.human_kb(3_228_000)}…")
        self.assertIn("5 of 8 folders in 6 projects", page.line.get_text())

    def test_what_was_unticked_stays_so_after_a_new_scan(self):
        page = self.scanned()
        row = lambda name: next(r for r in page.table.all_rows() if r.data and r.data["path"] == str(WWW / name))  # noqa: E731
        row("raytracer/target").activated()
        row("notes-app/.next").activated()
        self.assertEqual((row("raytracer/target").checked, row("notes-app/.next").checked), (False, True))
        page.scan()
        self.assertTrue(until(lambda: page.stage == "review" and not page.building))
        self.assertEqual({r.data["path"].replace(f"{WWW}/", "") for r in page.table.picked()},
                         {f[0] for f in FOLDERS if f[2] == "old"} - {"raytracer/target"})
        row("raytracer/target").activated()
        page.scan()
        self.assertTrue(until(lambda: page.stage == "review" and not page.building))
        self.assertTrue(row("raytracer/target").checked)

    def test_a_full_disk_is_said(self):
        page = self.scanned()
        from volegui import purge

        def full(*_):
            raise OSError(errno.ENOSPC, "No space left on device")

        self.addCleanup(setattr, purge, "private_file", purge.private_file)
        purge.private_file = full
        page._remove([r.data for r in page.table.picked()])
        self.assertEqual((page.stage, page.headline.get_text()), ("review", "Nothing was removed"))
        self.assertIn("The disk is full", page.line.get_text())

    def test_the_list_for_the_engine_is_kept_in_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            os.environ["XDG_RUNTIME_DIR"] = folder
            self.addCleanup(os.environ.pop, "XDG_RUNTIME_DIR", None)
            path = Path(engine_mod.private_file("vole-purge-", b"old\tx\n"))
            self.assertEqual((path.parent, path.read_bytes(), path.stat().st_mode & 0o777), (Path(folder), b"old\tx\n", 0o600))

    def test_on_a_full_disk_the_engine_writes_its_notes_in_memory(self):
        full = {"room": False}
        self.addCleanup(setattr, engine_mod, "_has_room", engine_mod._has_room)
        engine_mod._has_room = lambda _folder: full["room"]
        with tempfile.TemporaryDirectory() as folder:
            os.environ["XDG_RUNTIME_DIR"] = folder
            self.addCleanup(os.environ.pop, "XDG_RUNTIME_DIR", None)
            self.assertEqual(Engine().env()["TMPDIR"], folder)
            full["room"] = True
            self.assertEqual(Engine().env().get("TMPDIR"), os.environ.get("TMPDIR"))

    def test_the_narrow_layout_keeps_what_removing_means(self):
        page = self.scanned()
        row = next(r for r in page.table.all_rows() if r.data and r.values["name"] == "target")
        busy = next(r for r in page.table.all_rows() if r.data and r.data["state"] == "busy")
        self.assertEqual(busy.values["text"], "A program is working here")
        for r in (row, busy):
            r.fit(True)
            self.assertEqual((r.sub.get_text(), r.sub.get_visible(), r.cells["last"].get_visible()),
                             (r.values["text"], True, False))

    def test_states_say_only_what_is_known(self):
        page = self.scanned([("live/target", 5, "recent", 200), ("odd/target", "", "unknown", 200),
                             ("t w/node_modules", 9, "unlistable", 200)])
        rows = {r.values["name"] + str(i): r for i, r in enumerate(r for r in page.table.all_rows() if r.data)}
        got = {r.data["state"]: (r.values["last"], r.values["size"], r.check is None) for r in rows.values()}
        self.assertEqual(got["recent"], ("This week", util.human_kb(5), False))
        self.assertEqual(got["unknown"], ("", "Not known", True))
        self.assertTrue(got["unlistable"][2])
        self.assertEqual((page.headline.get_text(), page.remove_btn.get_sensitive()), ("Nothing selected", False))

    def test_nothing_found_and_warnings(self):
        page = self.scanned([], warn=("~/www could not be scanned and was skipped",))
        self.assertEqual(page.headline.get_text(), "No build output found")
        self.assertIn("~/www could not be scanned and was skipped.", page.line.get_text())
        self.assertEqual(self.labels(page), ["Choose folders", "Scan again"])
        page = self.scanned(FOLDERS[:1], warn=("one", "two"))
        self.assertTrue(page.notice_box.get_visible())

    def test_a_scan_that_breaks_off_is_no_review(self):
        page = self.page([*scan_records(FOLDERS)[:5], "echo 'find: it broke' ; exit 1"])
        page.scan()
        self.assertTrue(until(lambda: page.stage == "failed"))
        self.assertEqual((page.headline.get_text(), page.line.get_text()),
                         ("The scan did not finish", "find: it broke."))

    def test_stopping_a_scan_goes_back(self):
        page = self.page([*scan_records(FOLDERS)[:3], "echo waiting; sleep 20"])
        page.scan()
        self.assertTrue(until(lambda: "waiting" in page.log))
        self.assertEqual(page.danger(), "")
        page.stop()
        self.assertTrue(until(lambda: page.stage == "start"))
        self.assertEqual(page.working, "")

    def test_projects_the_engine_comes_back_to(self):
        """Folders of one project need not follow each other."""
        folders = [("a/dist", 10, "old", 30), ("a/packages/x/dist", 20, "old", 30), ("a/target", 30, "old", 30)]
        page = self.page([*scan_records(folders)[:5], "echo waiting; sleep 20"])
        page.scan()
        self.assertTrue(until(lambda: "waiting" in page.log))
        self.assertEqual((page.ledger.state["a"], page.ledger.state["x"], page.ledger.done), ("waiting", "working", 0))
        page.stop()
        until(lambda: page.stage == "start")
        page = self.scanned(folders)
        self.assertEqual((page.ledger.done, page.ledger.rows["a"].values["text"]), (2, "dist, target"))

    def test_removed(self):
        p = [str(WWW / f"p{i}/node_modules") for i in (1, 2, 3)]
        page = self.removed([*(r for i in (3, 2, 1) for r in (("removing", p[i - 1]),
                                                              ("removed", p[i - 1], 1000 * i, ""))),
                             ("summary", "real", 3, 6000, 0, 32_000_000)])
        self.assertEqual(page.headline.get_text(), f"{util.human_kb(6000)} removed")
        self.assertEqual(self.engine.only(), [f"old\t{p[i]}" for i in (2, 1, 0)])
        self.assertEqual(self.rows(page)[-1], ("Total", "3 folders removed", util.human_kb(6000)))

    def test_stopped_during_a_folder(self):
        p = [str(WWW / f"p{i}/node_modules") for i in (1, 2, 3)]
        os.makedirs(p[0], exist_ok=True)
        self.addCleanup(subprocess.run, ["rm", "-rf", str(WWW / "p1")])
        page = self.removed(["trap 'printf \"failed\\t" + p[1] + "\\tinterrupted, partly removed\\t700\\nsummary\\treal"
                             "\\t1\\t3000\\t1\\t9\\n\" >&$fd; kill $!; exit 130' INT", ("removing", p[2]),
                             ("removed", p[2], 3000, ""), ("removing", p[1]), "echo waiting; sleep 20 & wait"], stop=True)
        self.assertEqual(page.headline.get_text(), "Stopped after 1 of 3 folders")
        self.assertIn("1 folder was not touched", page.line.get_text())
        self.assertEqual(self.rows(page), [
            ("p3", "node_modules removed", util.human_kb(3000)),
            ("p2", "node_modules partly removed, then stopped", util.human_kb(700)),
            ("p1", "node_modules not reached, still there", ""),
            ("Total", "1 folder removed", util.human_kb(3700))])
        self.assertNotIn("Done", self.labels(page))

    def stopped_after(self, *records):
        """Stop, when the engine still answers with these records."""
        said = "".join("\\t".join(str(f) for f in r) + "\\n" for r in records)
        return self.removed([f"trap 'printf \"{said}\" >&$fd; kill $!; exit 130' INT", ("removing", str(WWW / "p1/node_modules")),
                             "echo waiting; sleep 20 & wait"], [("p1/node_modules", 2000, "old", 30)], stop=True)

    def test_stopped_before_a_folder_was_touched(self):
        page = self.stopped_after(("kept", WWW / "p1/node_modules", "stopped before removal"),
                                  ("summary", "real", 0, 0, 0, 9))
        self.assertEqual((page.headline.get_text(), page.line.get_text()),
                         ("Stopped before anything was removed", "1 folder was not touched."))
        self.assertEqual(self.rows(page)[0], ("p1", "node_modules not reached", ""))

    def test_stopped_when_nothing_was_measured_as_gone(self):
        page = self.stopped_after(("failed", WWW / "p1/node_modules", "interrupted, partly removed", 0),
                                  ("summary", "real", 0, 0, 1, 9))
        self.assertEqual(page.headline.get_text(), "Stopped during the removal")
        self.assertEqual(self.rows(page)[0], ("p1", "node_modules interrupted, may be partly removed", ""))

    def test_stopped_when_all_was_gone(self):
        """No summary, but every folder has its answer."""
        page = self.stopped_after(("removed", WWW / "p1/node_modules", 2000, ""))
        self.assertEqual(page.headline.get_text(), f"{util.human_kb(2000)} removed")
        self.assertNotIn("does not come back", page.line.get_text())
        self.assertIn("Done", self.labels(page))

    def test_why_the_engine_ended(self):
        log = ["Purge Project Build Output", "", "  ✓ ~/www/a/node_modules · 70KB", "➤ Font Cache Refresh", "====="]
        self.assertEqual(util.why_ended(log, -9), "The system ended it.")
        self.assertEqual(util.why_ended(log, 137), "The system ended it.")
        self.assertEqual(util.why_ended(log, 1), "It stopped unexpectedly.")
        self.assertEqual(util.why_ended(["Cannot read ~/x", *log], 1), "Cannot read ~/x.")

    def test_killed_during_a_folder(self):
        p = [str(WWW / f"p{i}/node_modules") for i in (1, 2, 3)]
        page = self.removed([("removing", p[2]), "kill -KILL $$"])
        self.assertEqual(page.headline.get_text(), "The removal did not finish")
        self.assertEqual(page.line.get_text(), "The system ended it. 2 folders were not touched.")
        self.assertIn(("p3", "node_modules interrupted, may be partly removed", ""), self.rows(page))

    def test_partly_removed(self):
        p = str(WWW / "p1/node_modules")
        page = self.removed([("removing", p), ("failed", p, "could not be removed completely", 1900),
                             ("summary", "real", 0, 0, 1, 9), "exit 1"], [("p1/node_modules", 2000, "old", 30)])
        self.assertEqual(page.headline.get_text(), "1 folder was not removed completely")
        self.assertIn(f"{util.human_kb(1900)} was removed in all", page.line.get_text())
        self.assertEqual(self.labels(page), ["Show log", "Scan again"])

    def test_every_folder_gets_an_answer(self):
        latin = os.fsdecode(b"caf\xe9/node_modules")
        p = str(WWW / "p1/node_modules")
        page = self.removed([("removing", p), ("removed", p, 1000, ""), ("kept", str(WWW / latin), "in use"),
                             ("summary", "real", 1, 1000, 0, 9)],
                            [("p1/node_modules", 1000, "old", 30), (latin, 900, "old", 30), ("p2/target", 5, "old", 9)])
        self.assertIn(os.fsencode(f"old\t{WWW}/") + b"caf\xe9/node_modules", [os.fsencode(s) for s in self.engine.only()])
        self.assertEqual([r[1] for r in self.rows(page)], ["node_modules removed", "node_modules kept: in use",
                                                           "target kept: no longer found by the scan", "1 folder removed"])
        self.assertIn("2 folders were kept", page.line.get_text())

    def test_snapshots_hold_the_space(self):
        p = str(WWW / "p1/node_modules")
        page = self.removed([("removing", p), ("removed", p, 2800, "freed as snapshots rotate"),
                             ("summary", "real", 1, 0, 0, 9)], [("p1/node_modules", 2800, "old", 30)])
        self.assertEqual(page.headline.get_text(), "1 folder removed")
        self.assertIn("returns as snapshots rotate", page.line.get_text())
        self.assertEqual(self.rows(page)[-1], ("Total", "1 folder removed", ""))

    def test_a_long_list_comes_in_parts(self):
        folders = [(f"p{i:04}/node_modules", i + 1, "old", 30) for i in range(500)]
        page = self.page(scan_records(folders))
        page.scan()
        self.assertTrue(until(lambda: page.stage == "review"))
        self.assertLess(len(page.table.choices()), 500)
        self.assertFalse(page.remove_btn.get_sensitive())
        self.assertTrue(until(lambda: not page.building))
        self.assertEqual(len(page.table.picked()), 500)
        self.assertTrue(page.remove_btn.get_sensitive())

    def fits(self, page):
        """At 200% text in the smallest window nothing is cut off."""
        settings = Gtk.Settings.get_default()
        font = settings.get_property("gtk-font-name")
        self.addCleanup(settings.set_property, "gtk-font-name", font)
        settings.set_property("gtk-font-name", "Ubuntu 22")
        page.sensor.size = (700 - 48, 480)
        for table in (page.body.get_first_child(),):
            table = getattr(table, "table", table)
            table.sensor.size = (700 - 48 - 2 * theme.MARGIN, 400)
            table.fit()
        page.fit()
        for part in (page.top_holder, page.content):
            self.assertLessEqual(part.measure(w.H, -1)[0], 700 - 48)

    def test_review_fits(self):
        self.fits(self.scanned())

    def test_receipt_fits(self):
        self.fits(self.removed([("summary", "real", 0, 0, 0, 9)]))

    def test_names_tell_projects_apart(self):
        got = _labels(["/x/a/web", "/x/b/web", "/x/api"])
        self.assertEqual(list(got.values()), ["a/web", "b/web", "api"])

    def test_the_question(self):
        page = self.scanned()
        asked = []
        real = util.confirm
        from volegui import purge
        purge.confirm = lambda *a, **kw: asked.append((a, kw))
        self.addCleanup(setattr, purge, "confirm", real)
        for row in page.table.choices():
            row.set_checked(row.data["state"] != "old")
        page._update()
        page.ask_remove()
        (args, kw), = asked
        size = util.human_kb(584_000)
        self.assertEqual((args[1], args[3]), (f"Permanently remove {size}?", f"Remove {size}"))
        self.assertIn("2 folders belong to a project that changed", kw["trash"])
        self.assertEqual([i[0] for i in kw["items"]], ["notes-app/node_modules", "notes-app/.next"])

    def test_with_the_real_engine(self):
        for name in ("old", "new", os.fsdecode(b"caf\xe9")):
            d = WWW / name / "node_modules" / "left-pad"
            d.mkdir(parents=True)
            for f in ("package.json", "package-lock.json", "node_modules/.package-lock.json"):
                (WWW / name / f).write_text("{}")
            (d / "index.js").write_bytes(b"\0" * 65536)
            subprocess.run(["find", str(WWW / name), "-exec", "touch", "-h", "-d", "30 days ago", "{}", "+"], check=True)
        os.utime(WWW / "new/node_modules")
        self.addCleanup(subprocess.run, ["rm", "-rf", str(WWW)])
        page = self.page(engine=Engine())
        page.scan()
        self.assertTrue(until(lambda: page.stage == "review" and not page.building, 60), page.log)
        self.assertEqual(len(page.table.choices()), 3)
        self.assertEqual(len(page.table.picked()), 2)
        page._remove([r.data for r in page.table.picked()])
        self.assertTrue(until(lambda: page.stage == "result", 60), page.log)
        self.assertEqual(sorted(p.name for p in WWW.glob("*/node_modules/..")) and
                         [(WWW / n / "node_modules").exists() for n in ("old", "new", os.fsdecode(b"caf\xe9"))],
                         [False, True, False])
        self.assertTrue((WWW / "old/package.json").is_file())
        self.assertEqual([r[1] for r in self.rows(page)], ["node_modules removed"] * 2 + ["2 folders removed"])


TASKS = ("Font Cache Refresh", "App Launchers", "Autostart Entries", "Failed Services", "Unneeded Packages",
         "Browser Databases", "Disk TRIM", "Broken Links")


def optimize_records(dry=True, until_task=len(TASKS), summary=True, attention=True):
    lines = {
        "Font Cache Refresh": ("applied", [("done", "Font cache would be refreshed" if dry else "Font cache refreshed")]),
        "App Launchers": ("attention", [("done", f"App launcher index {'would be ' if dry else ''}refreshed"),
                                        ("warn", "1 launcher points at a program that is gone"),
                                        ("sub", "~/.local/share/applications/old-game.desktop")]),
        "Autostart Entries": ("unchanged", [("done", "Autostart entries all healthy (6 checked)")]),
        "Failed Services": ("unavailable", [("note", "Service check skipped, systemd is not reachable")]),
        "Unneeded Packages": ("attention", [
            ("warn", "9 packages were installed as dependencies that nothing needs any more"),
            ("sub", "libfoo2 libbar-dev linux-headers-6.8.0-40 linux-image-6.8.0-40 python3-old and 4 more"),
            ("hint", "Review with apt-get -s autoremove, remove with sudo apt autoremove")]),
        "Browser Databases": ("applied", [("note", "Firefox is open, its databases are left alone"), (
            "done", "Would compact 2 databases, 20.5MB to reclaim" if dry else "Compacted 2 databases, 20.5MB reclaimed")]),
        "Disk TRIM": ("unchanged", [("done", "Weekly TRIM is on")]),
        "Broken Links": ("unchanged", [("done", "No broken links in your home folder")]),
    }
    if not attention:
        lines["App Launchers"] = lines["Unneeded Packages"] = ("unchanged", [("done", "Nothing found")])
    out = [("plan", *TASKS), ("info", "⚙ System  6/16 GB RAM"), ("info", "  ✓ No sustained CPU, memory or disk pressure")]
    for name in TASKS[:until_task]:
        outcome, said = lines[name]
        out += [("task", name), *(("line", *s) for s in said), ("outcome", name, outcome)]
    n = 2 if attention else 0
    return out + ([("summary", "dry" if dry else "real", 2, 5 - n, 0, 1, n, 0, 20_500_000)] if summary else [])


class Optimize(PageTest):
    kind = OptimizePage

    def ran(self, dry=True, **kw):
        records = optimize_records(dry, **kw)
        page = self.page(records, records)
        page.run(dry)
        self.assertTrue(until(lambda: page.stage in ("result", "failed")))
        return page

    def test_a_check(self):
        page = self.ran()
        self.assertEqual(page.headline.get_text(), "2 things need your attention")
        self.assertEqual(page.line.get_text(), "2 tasks and App launchers are ready to run. Nothing has been changed yet.")
        rows = self.rows(page)
        self.assertEqual([r[2] for r in rows], ["Needs attention"] * 2 + ["Ready to run"] * 2 + ["Nothing to do"] * 3
                         + ["Not checked"])
        said = " ".join(r[1] for r in rows)
        self.assertNotIn("Compacted", said)
        self.assertIn(f"Would compact 2 databases, 20.5{w.NBSP}MB to reclaim", said)
        self.assertEqual(self.labels(page), ["Check again", "Optimize…"])
        # In the list of the run a check that is over has its tick, whatever it found.
        self.assertEqual([page.ledger.rows[t].mark.kind for t in ("Font cache", "Browser databases")], ["check"] * 2)

    def test_a_real_run(self):
        page = self.ran(dry=False, attention=False)
        self.assertEqual((page.headline.get_text(), page.line.get_text()),
                         ("2 tasks done", "Nothing needs your attention."))

    def test_a_killed_run_is_not_done(self):
        page = self.ran(dry=False, until_task=2, summary=False)
        self.assertEqual(page.headline.get_text(), "Stopped after 2 of 8 tasks")
        # App launchers has a finding, but refreshed its index as well.
        self.assertEqual(page.line.get_text(), "It stopped unexpectedly. 2 tasks made changes, and those stay. "
                                               "The rest was not reached.")
        self.assertEqual([r[2] for r in self.rows(page)].count("Not reached"), 6)

    def test_a_check_that_breaks_off(self):
        page = self.ran(until_task=2, summary=False)
        self.assertEqual((page.stage, page.headline.get_text()), ("failed", "The check did not finish"))

    def test_stopping(self):
        for dry, view in ((True, "start"), (False, "result")):
            records = [*optimize_records(dry, until_task=1, summary=False), "echo waiting; sleep 20"]
            page = self.page(records, records)
            page.run(dry)
            self.assertTrue(until(lambda: "waiting" in page.log))
            self.assertEqual(page.danger(), "" if dry else "optimizing")
            page.stop()
            self.assertTrue(until(lambda: page.stage == view))
        self.assertEqual(page.headline.get_text(), "Stopped after 1 of 8 tasks")

    def stopped_in(self, *records, cancel=True):
        """A real run that ends after these records and those of the plan."""
        end = "echo '➤ Some Task'; echo waiting; sleep 20" if cancel else "echo '➤ Some Task'; kill -KILL $$"
        page = self.page((), [("plan", *TASKS), *records, end])
        page.run(dry=False)
        if cancel:
            self.assertTrue(until(lambda: "waiting" in page.log))
            page.stop()
        self.assertTrue(until(lambda: page.stage in ("start", "result", "failed")))
        return page, {r[0]: r[1:] for r in self.rows(page)}

    def test_stopping_the_first_task(self):
        page, rows = self.stopped_in(("task", "Font Cache Refresh"))
        self.assertEqual((page.stage, page.headline.get_text()), ("result", "Stopped during Font cache"))
        self.assertEqual(page.line.get_text(), "Font cache may be partly done. The rest was not reached.")
        self.assertEqual(rows["Font cache"], ("May be partly done", "Stopped"))
        self.assertEqual(rows["Broken links"], ("", "Not reached"))

    def test_stopping_before_the_first_task(self):
        self.assertEqual(self.stopped_in()[0].stage, "start")

    def test_stopping_a_later_task(self):
        first = optimize_records(False, 5, False)[3:]
        page, rows = self.stopped_in(*first, ("task", "Browser Databases"))
        self.assertEqual(page.headline.get_text(), "Stopped after 5 of 8 tasks")
        self.assertEqual(page.line.get_text(), "2 tasks made changes, and those stay. Browser databases may be partly "
                                               "done. The rest was not reached.")
        self.assertEqual(rows["Browser databases"], ("May be partly done", "Stopped"))

    def test_stopping_a_task_that_only_looks(self):
        page, rows = self.stopped_in(("task", "Font Cache Refresh"), ("line", "note", "No fontconfig"),
                                     ("outcome", "Font Cache Refresh", "unavailable"), ("task", "Failed Services"))
        self.assertEqual(page.line.get_text(), "Nothing had been changed.")
        self.assertEqual(rows["Failed services"][1], "Stopped")

    def test_a_run_the_system_ended(self):
        page, _rows = self.stopped_in(("task", "Font Cache Refresh"), cancel=False)
        self.assertEqual(page.line.get_text(), "The system ended it. Font cache may be partly done. "
                                               "The rest was not reached.")

    def test_stopping_after_the_last_task(self):
        page = self.ran(dry=False, attention=False, summary=False)
        self.assertEqual(page.headline.get_text(), "2 tasks done")

    def test_a_finding_that_is_ready_to_run(self):
        records = [("plan", "App Launchers", "Disk TRIM"), ("task", "App Launchers"),
                   ("line", "done", "App launcher index would be refreshed"), ("line", "warn", "1 launcher is broken"),
                   ("outcome", "App Launchers", "attention"), ("task", "Disk TRIM"),
                   ("line", "done", "Weekly TRIM is on"), ("outcome", "Disk TRIM", "unchanged"),
                   ("summary", "dry", 0, 1, 0, 0, 1, 0, 0)]
        page = self.page(records)
        page.run(dry=True)
        self.assertTrue(until(lambda: page.stage == "result"))
        self.assertEqual(page.line.get_text(), "App launchers are ready to run. Nothing has been changed yet.")
        self.assertEqual(self.labels(page), ["Check again", "Optimize…"])

    def test_a_finding_with_nothing_to_run(self):
        records = [("plan", "Browser Databases"), ("task", "Browser Databases"),
                   ("line", "done", "Already compact for 3 databases"), ("line", "warn", "1 database looks damaged"),
                   ("outcome", "Browser Databases", "attention"), ("summary", "dry", 0, 0, 0, 0, 1, 0, 0)]
        page = self.page(records)
        page.run(dry=True)
        self.assertTrue(until(lambda: page.stage == "result"))
        self.assertEqual((page.line.get_text(), self.labels(page)), ("There is nothing to refresh.", ["Check again"]))

    def test_pressure_is_a_finding(self):
        page = self.ran(attention=False)
        page.info = ["  ◎ Memory ran short 14% of the last minute"]
        page._show_result()
        self.assertEqual(page.headline.get_text(), "1 thing needs your attention")
        self.assertEqual(self.rows(page)[0][:2], ("Performance", "Memory ran short 14% of the last minute"))

    def test_with_the_real_engine(self):
        page = self.page(engine=Engine())
        page.run(dry=True)
        self.assertTrue(until(lambda: page.stage == "result", 90), page.log)
        self.assertTrue(all(t["outcome"] for t in page.tasks))
        self.assertGreaterEqual(page.ledger.total, 10)


if __name__ == "__main__":
    warnings.simplefilter("ignore", ResourceWarning)
    unittest.main(argv=[sys.argv[0], *sys.argv[2:]], warnings="ignore")
