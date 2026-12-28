#!/usr/bin/python3
"""Checks of the Clean page. Run: RUN=test_clean.py gui/tests/run-gallery.sh <any-dir>

Stand-in engines play the records of runs that are hard to bring about (a
crash halfway, a refused password); the rest runs the real engine on the
throwaway HOME that run-gallery.sh makes.
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import warnings
from pathlib import Path

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("refusing to run: HOME is not run-gallery.sh's throwaway folder")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

GUI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GUI))
from volegui import clean, consequences, prefs, theme  # noqa: E402
from volegui.engine import Engine  # noqa: E402

Adw.init()
theme.install()

DRY = """
plan|Browsers|User caches|Developer tools|Trash|Not cleaned|System
scan-started|1700000000
section|Browsers
check|Firefox cache
note|running|Brave cache|Brave cache|Brave cache · skipped while brave is running|
section-end|Browsers
section|User caches
item|Thumbnails|Thumbnails|88|3||
section-end|User caches
section|Developer tools
item|npm cache|npm cache|2000|2| (shared with projects, frees less)|
path|npm cache|~/.npm/_cacache/content-v2|1900
more|npm cache|7
note|action|uv cache|uv cache|uv cache · would run uv cache prune in ~/.cache/uv|
section-end|Developer tools
section|Trash
item|Trash|Trash|1000|42||
section-end|Trash
section|Not cleaned
review|~/.cache/some-app · 130.0MB
section-end|Not cleaned
section|System
item|Package cache|Package cache, old package files|700|31| (no longer downloadable)|sudo
review|Snap previous revisions · 1.90GB, 9 apps keep one · sudo snap remove firefox --revision=1
section-end|System
summary|dry|3788|78|25781250|0|0
"""


class StandIn(Engine):
    """An engine that writes `records` and exits with `status`, or waits to be
    stopped. The arguments of each run are kept in `runs`."""

    def __init__(self):
        super().__init__(GUI.parent)
        self.folder = tempfile.mkdtemp(dir=HOME)
        self.script = os.path.join(self.folder, "vole")
        self.play("")

    def play(self, records: str, status: int = 0, wait: bool = False, says: str = ""):
        Path(self.folder, "records").write_text(records.strip().replace("|", "\t") + "\n" if records else "")
        Path(self.folder, "says").write_text(says)
        script = Path(self.script)
        script.write_text(f"""#!/bin/bash
cd '{self.folder}'
fd=""; for a in "$@"; do [[ "$last" == --porcelain ]] && fd="$a"; last="$a"; done
[[ -n "$fd" ]] || {{ echo '{{"sessions": []}}'; exit; }}
printf '%s\\n' "$@" "" >> runs
trap 'kill $!; exit 130' INT
cat says; cat records >&"$fd"
{'sleep 30 & wait' if wait else ''}
exit {status}
""")
        script.chmod(0o755)

    def runs(self) -> list[list[str]]:
        path = Path(self.folder, "runs")
        blocks = path.read_text().split("\n\n") if path.exists() else []
        return [b.strip().split("\n")[:-2] for b in blocks if b.strip()]  # without --porcelain N


class App:
    def __init__(self, engine):
        self.engine, self.went = engine, []

    def show_page(self, name):
        self.went.append(name)


def until(done, seconds=30.0):
    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while not done():
        if time.monotonic() > end:
            return False
        if not context.iteration(False):
            time.sleep(0.005)
    return True


class Case(unittest.TestCase):
    ROOMY = (400_000_000_000, 900_000_000_000)

    def setUp(self):
        self.disk, clean.home_disk = clean.home_disk, lambda: self.ROOMY
        shutil.rmtree(HOME / ".config/vole", ignore_errors=True)
        self.engine = self.make_engine()
        self.app = App(self.engine)
        self.page = clean.CleanPage(self.app)
        self.window = Gtk.Window(child=self.page, default_width=1000, default_height=700)
        self.window.present()

    def make_engine(self):
        return StandIn()

    def tearDown(self):
        clean.home_disk = self.disk
        for window in Gtk.Window.list_toplevels():
            window.destroy()

    def settled(self):
        self.assertTrue(until(lambda: not self.page.busy() and self.page.state not in ("scanning", "removing")))

    def scan(self, records=DRY, **kw):
        self.engine.play(records, **kw)
        self.page.scan()
        self.settled()

    def said(self) -> str:
        return self.page.headline.get_text() + " / " + self.page.line.get_text()

    def buttons(self) -> dict:
        out, b = {}, self.page.buttons.get_first_child()
        while b is not None:
            out[b.get_label()] = b
            b = b.get_next_sibling()
        return out

    def rows(self) -> dict:
        return {str(r.values["name"]): r for r in self.page.table.all_rows()}

    def body(self) -> list[tuple]:
        """The table on the page as (mark, name, words, size)."""
        shown = self.page.body.get_first_child()
        return [(r.mark.kind if r.mark else "", r.values["name"], r.values["text"], r.values["size"])
                for r in shown.table.rows]

    def picked(self) -> list[str]:
        return [r["key"] for r in self.page._selection()]

    def tick(self, name: str, on: bool):
        self.rows()[name].set_checked(on)
        self.page._chosen()

    def remove(self, records, **kw):
        self.engine.play(records, **kw)
        self.page._remove(self.page._selection())
        self.settled()


class Review(Case):
    def test_only_what_is_made_again_starts_ticked(self):
        self.scan()
        self.assertEqual(self.picked(), ["npm cache", "uv cache", "Thumbnails"])
        self.assertEqual(self.said(), "2\u00a0MB selected / "
                         "3 of 5 items, 1 of unknown size. Nothing has been removed yet.")
        self.assertEqual([r.values["name"] for r in self.page.table.rows],
                         ["Developer tools", "Trash", "System", "User caches", "Left alone"])
        self.assertTrue(self.rows()["Developer tools"].is_open)
        self.assertFalse(self.rows()["User caches"].is_open)
        self.assertEqual(self.rows()["uv cache"].values["size"], "Not known")
        self.assertIn("cannot be restored", self.rows()["Trash"].values["text"])

    def test_paths_and_reasons(self):
        self.scan()
        npm = self.rows()["npm cache"].data
        self.assertEqual((npm["paths"], npm["more"]), ([("~/.npm/_cacache/content-v2", 1900)], 7))
        self.assertIn("share some of these files", clean.remarks(npm)[0])
        self.assertEqual(self.rows()["Brave cache"].values["text"], "Brave is open")
        self.assertEqual(self.rows()["Earlier versions of Snap apps"].values["size"], "1.90\u00a0GB")
        self.assertEqual(self.rows()["~/.cache/some-app"].values["size"], "130\u00a0MB")
        self.assertEqual(self.rows()["Left alone"].values["text"], "3 items. Brave is open, 2 are only listed.")
        for row in self.page.table.all_rows():  # every detail can be made
            row.set_open(True)

    def test_one_thing_left_alone_is_told_by_name(self):
        lines = [line for line in DRY.splitlines() if not line.startswith("review")]
        self.scan("\n".join(lines))
        self.assertEqual(self.rows()["Left alone"].values["text"], "Brave cache: Brave is open.")
        lines = [line for line in DRY.splitlines() if not line.startswith(("note|running", "review|~"))]
        self.scan("\n".join(lines))
        self.assertEqual(self.rows()["Left alone"].values["text"],
                         "Earlier versions of Snap apps: kept so that an update can be undone.")

    def test_what_frees_nothing_is_not_of_unknown_size(self):
        self.scan(DRY.replace("item|npm cache|npm cache|2000|2|", "item|npm cache|npm cache|0|2|"))
        npm = self.rows()["npm cache"]
        self.assertEqual((npm.values["size"], npm.checked), ("Frees nothing", False))
        self.assertIn("removing it frees nothing", clean.remarks(npm.data)[0])
        for name in ("Thumbnails", "uv cache"):
            self.tick(name, False)
        self.tick("npm cache", True)
        self.assertEqual(self.said(), "1 item selected / 1 of 5 items, frees nothing. Nothing has been removed yet.")
        self.page._always_keep(self.rows()["Thumbnails"].data)
        self.assertEqual(self.picked(), ["npm cache"], "the user's own tick stays")

    def test_the_keep_list_leaves_the_place_and_the_order(self):
        names = [f"Tool {i:02} cache" for i in range(40)]
        many = "".join(f"item|{name}|{name}|{(i * 7 % 40 + 1) * 1000}|1||\n" for i, name in enumerate(names))
        self.scan(DRY.replace("section-end|Developer tools", many + "section-end|Developer tools"))

        def wait(seconds=0.4):
            end = time.monotonic() + seconds
            until(lambda: time.monotonic() > end)

        slide = self.page.scroller.get_vadjustment()
        wait()
        for key, descending in (("name", False), ("size", True), ("size", False)):
            with self.subTest(key=key, descending=descending):
                self.page.table.sort_by(key, descending)
                wait()
                before = [r.values["name"] for r in self.page.table.all_rows() if r.group is None or r.data["key"] in names]
                at = before.index(names[20])
                slide.set_value(300)
                wait()
                self.page._always_keep(self.rows()[names[20]].data)
                wait()
                self.assertEqual(slide.get_value(), 300)
                self.assertEqual(self.page.table.sorted, (key, descending))
                after = [r.values["name"] for r in self.page.table.all_rows() if r.group is None or r.data["key"] in names]
                self.assertEqual([n for n in after if n != names[20]], [n for n in before if n != names[20]])
                self.assertEqual(self.page.table._focused().values["name"], before[at + 1])
                self.page._stop_keeping(self.rows()[names[20]].data)
                wait()
                self.assertEqual(slide.get_value(), 300)

    def test_choices_survive_the_keep_list(self):
        self.scan()
        self.tick("Thumbnails", False)
        self.tick("Trash", True)
        self.page._always_keep(self.rows()["npm cache"].data)
        self.assertEqual(self.picked(), ["Trash", "uv cache"])
        self.assertEqual(prefs.read_entries(prefs.whitelist_path()), ["npm cache"])
        self.assertEqual(self.rows()["npm cache"].values["text"], "On your keep list")
        self.assertEqual(len(self.engine.runs()), 1, "no new scan was needed")
        self.page._stop_keeping(self.rows()["npm cache"].data)
        self.assertEqual(sorted(self.picked()), ["Trash", "npm cache", "uv cache"])
        self.assertEqual(prefs.read_entries(prefs.whitelist_path()), [])

    def test_stop_keeping_scans_again_with_the_same_choices(self):
        prefs.whitelist_add("Brave cache")
        self.scan(DRY.replace("note|running", "note|whitelist").replace("skipped while brave is running",
                                                                        "would skip (whitelist)"))
        self.tick("Thumbnails", False)
        self.tick("Trash", True)
        self.engine.play(DRY)
        self.page._stop_keeping(self.rows()["Brave cache"].data)
        self.settled()
        self.assertEqual(self.picked(), ["npm cache", "uv cache", "Trash"])
        self.page.scan()  # asked for by the user: the Trash has to be chosen again
        self.settled()
        self.assertEqual(self.picked(), ["npm cache", "uv cache"])

    def test_nothing_found(self):
        empty = "\n".join(line for line in DRY.splitlines() if not re.match("item|note|review|path|more", line))
        self.scan(empty)
        self.assertEqual(self.page.headline.get_text(), "Nothing to remove")
        self.assertNotIn("0\u00a0", self.said())
        self.assertEqual(list(self.buttons()), ["Scan again"])
        clean.home_disk = lambda: (5_000_000_000, 900_000_000_000)
        self.scan(empty)
        self.buttons()["Open Analyze"].emit("clicked")
        self.assertEqual(self.app.went, ["analyze"])


class BrokenScan(Case):
    def test_half_a_scan_is_never_a_review(self):
        half = DRY[:DRY.index("section|Trash")]
        for status in (1, 0, 137):
            with self.subTest(status=status):
                self.scan(half, status=status)
                self.assertEqual(self.page.state, "failed")
                self.assertEqual(self.page.headline.get_text(), "The scan did not finish")
                self.assertEqual(list(self.buttons()), ["Show log", "Scan again"])
                self.assertEqual(self.picked(), [])
                self.assertIn("The system ended it." if status == 137 else "It stopped unexpectedly.", self.said())

    def test_the_engine_says_why_it_refused(self):
        self.scan("", status=1, says="Clean Your Linux\n\nCannot read ~/.config/vole/whitelist as text; fix it.\n")
        self.assertIn("Cannot read ~/.config/vole/whitelist as text; fix it. Nothing was removed.", self.said())

    def test_a_refused_run_tells_the_reason_not_the_advice(self):
        self.scan()
        for why, more in (("Permission denied", " If this shell runs in a sandbox, run vole clean in your own terminal."),
                          ("Read-only file system", "")):
            with self.subTest(why=why):
                self.remove("", status=1, says="Clean Your Linux\n\nvole clean cannot remove files from this shell: "
                                               f"writing to ~/.cache was refused ({why}).\nNothing was removed.{more}\n")
                self.assertTrue(self.page.line.get_text().startswith(
                    f"Writing to ~/.cache was refused ({why}). Nothing was removed. "), self.said())
                self.assertNotIn("shell", self.said())
                self.assertEqual(self.said().count("Nothing was removed"), 1)
                self.scan()

    def test_the_engine_is_gone(self):
        self.engine.script = str(HOME / "gone")
        self.page.scan()
        self.settled()
        self.assertEqual(self.page.state, "failed")
        self.assertIn("Could not start the Vole engine", self.said())

    def test_stop(self):
        self.engine.play(DRY[:DRY.index("section|Trash")], wait=True)
        self.page.scan()
        self.assertTrue(until(lambda: self.page.ledger.done == 3))
        self.assertEqual(self.page.working, "3 of 6")
        self.assertEqual(self.page.danger(), "")
        self.page.refresh()  # F5 does not start a second run beside this one
        self.page.stop()
        self.assertEqual(self.page.line.get_text(), "Stopping…")
        self.page.refresh()
        self.settled()
        self.assertEqual((self.page.state, self.page.headline.get_text()), ("stopped", "Scan stopped"))
        self.assertEqual(len(self.engine.runs()), 1)
        self.assertEqual(self.page.working, "")

    def test_a_stop_within_an_area_takes_the_count_away(self):
        self.engine.play(DRY[:DRY.index("section-end|Developer tools")], wait=True)
        self.page.scan()
        self.assertTrue(until(lambda: self.page.ledger.current == "Developer tools" and self.page.working))
        self.page.stop()
        self.settled()
        self.assertEqual((self.page.state, self.page.working), ("stopped", ""))


class Removing(Case):
    def test_the_engine_is_told_what_was_ticked(self):
        self.scan()
        listed = self.page.listed
        self.assertEqual(self.engine.runs()[-1], ["clean", "--dry-run", "--save-list", listed])
        self.assertTrue(os.path.isfile(listed))
        self.page.gpu = True
        self.remove("summary|real|0|0|0|0|0")
        self.assertEqual(self.engine.runs()[-1], ["clean", "--gpu-shaders", "--trash-before", "1700000000",
                                                  "--only-listed", listed, "--only", "npm cache", "--only", "uv cache",
                                                  "--only", "Thumbnails"])
        self.scan()
        self.assertFalse(os.path.exists(listed), "a new scan writes a new list")
        self.page.on_close()
        self.assertIsNone(self.page.listed)

    def test_a_scan_that_cannot_write_its_list_does_not_begin(self):
        before = len(self.engine.runs())
        with unittest.mock.patch.object(clean, "private_file", side_effect=OSError(28, "No space left on device")):
            self.page.scan()
        self.assertEqual((self.page.state, len(self.engine.runs())), ("failed", before))
        self.assertIn("The disk is full", self.said())
        self.scan()
        self.assertEqual(self.page.state, "review")

    def test_nothing_ticked_starts_nothing(self):
        self.scan()
        for row in self.page.table.choices():
            row.set_checked(False)
        self.page._chosen()
        self.assertFalse(self.page.remove_btn.get_sensitive())
        self.page.ask_remove()
        self.page._remove([])
        self.page._start_removing([])
        self.assertEqual(len(self.engine.runs()), 1)

    def test_the_question(self):
        self.scan()
        asked = []
        ask, clean.confirm = clean.confirm, lambda *a, **kw: asked.append((a, kw))
        try:
            self.page.ask_remove()
            self.tick("Trash", True)
            self.tick("System", True)
            self.page.ask_remove()
            for name in ("npm cache", "uv cache", "Thumbnails", "System"):
                self.tick(name, False)
            self.page.ask_remove()
        finally:
            clean.confirm = ask
        (plain, first), (mixed, second), (alone, third) = asked
        # What has no known size is part of the question, and always named.
        self.assertEqual(plain[1], "Permanently remove 2\u00a0MB and 1 item of unknown size?")
        self.assertEqual(plain[3], "Remove 3 items")
        self.assertIn(("uv cache", "Not known"), first["items"])
        self.assertEqual(plain[2], "These 3 items are deleted, not moved to the Trash. "
                                   "Apps make the files again when they need them.")
        self.assertEqual((first["trash"], first["password"], first["rest"]), ("", False, None))
        self.assertTrue(mixed[2].endswith(", except for the Trash and old package files."), mixed[2])
        self.assertEqual(second["trash"], "Files in the Trash cannot be restored. This removes 42 items from it.")
        self.assertTrue(second["password"])
        self.assertEqual([name for name, _size in second["items"]], ["npm cache", "Trash", "uv cache"])
        self.assertEqual(second["rest"], ("2 more items", "807\u00a0KB"))
        self.assertEqual((alone[1], alone[3]), ("Permanently remove 1\u00a0MB?", "Remove 1\u00a0MB"))
        self.assertEqual(alone[2], "")  # nothing may say that the user's own files are made again
        self.assertIn("cannot be restored", third["trash"])

    def test_receipt(self):
        self.scan()
        self.tick("System", True)
        self.remove("""plan|User caches|Developer tools|System
section|User caches
item|Thumbnails|Thumbnails|88|3||
section-end|User caches
section|Developer tools
note|running|npm cache|npm cache|npm cache · skipped while node is running|
note|info|uv cache|uv cache|uv cache · pruned, no space freed|
section-end|Developer tools
section|System
note|sudo|Package cache|Package cache|Package cache · skipped without sudo|sudo
section-end|System
summary|real|88|3|400000000|0|0""")
        self.assertEqual(self.page.headline.get_text(), "90\u00a0KB removed")
        self.assertEqual(self.body(), [
            ("check", "User caches", "1 item removed", "90\u00a0KB"),
            ("dash", "Developer tools", "npm cache: Node.js is running", ""),
            ("dash", "System", "Your password was not given", ""),
            ("", "Total", "1 item removed", "90\u00a0KB")])
        self.assertIsNotNone(self.page.notice_box.get_first_child())
        # Try again: only what is still there, and what was removed still counts.
        self.engine.play("""section|Developer tools
item|npm cache|npm cache|2000|2||
section-end|Developer tools
summary|real|2000|2|400000000|0|0""")
        self.page._start_removing([r for r in self.page.picked if r["key"] == "npm cache"])
        self.settled()
        self.assertEqual(self.engine.runs()[-1][-2:], ["--only", "npm cache"])
        self.assertEqual(self.page.headline.get_text(), "2\u00a0MB removed")
        self.assertIn("Old package files was left alone: your password was not given.", self.said())
        self.assertIsNone(self.page.notice_box.get_first_child())
        self.buttons()["Done"].emit("clicked")
        self.assertEqual(self.page.state, "start")
        self.assertEqual(self.page.status_left.get_text(), "Last cleaned today, 2\u00a0MB removed")

    def test_try_again_only_where_it_can_help(self):
        self.scan()
        self.tick("Trash", True)
        self.remove("""section|User caches
section-end|User caches
section|Developer tools
note|whitelist|npm cache|npm cache|npm cache · skipped (whitelist)|
item|uv cache|uv cache|500|1||
section-end|Developer tools
section|Trash
note|info|Trash|Trash|Trash · left alone, 2 items were trashed later|
section-end|Trash
summary|real|500|1|400000000|0|0""")
        self.assertEqual([r.tag for r in self.page.body.get_first_child().table.rows], [None] * 4)
        notice = self.page.notice_box.get_first_child()
        self.assertIsNotNone(notice)
        self.assertNotIsInstance(notice.get_last_child(), Gtk.Button)
        self.scan()
        self.remove("""section|Developer tools
note|whitelist|npm cache|npm cache|npm cache · skipped (whitelist)|
item|uv cache|uv cache|500|1||
section-end|Developer tools
summary|real|500|1|400000000|0|0""")
        self.assertIn("npm cache was left alone: on your keep list.", self.said())

    def test_partial_failure(self):
        self.scan()
        self.remove("""section|Developer tools
item|npm cache|npm cache|1500|1||
note|failed|npm cache|npm cache|npm cache · 1 item could not be removed, 500KB left|
note|failed|uv cache|uv cache|uv cache · uv cache prune failed|
section-end|Developer tools
section|User caches
section-end|User caches
summary|real|1500|1|400000000|2|500""")
        self.assertEqual(self.body(), [
            ("cross", "Developer tools", "npm cache: 1 file not removed. "
                                         "uv cache: uv cache prune failed", "2\u00a0MB"),
            ("check", "User caches", "Nothing was left to remove", ""),
            ("", "Total", "1 item removed in part", "2\u00a0MB")])
        self.assertIn("Show log", self.buttons())

    def test_a_second_try_that_does_not_get_there_is_no_success(self):
        for how in ("stopped", "ended by the system", "npm runs now"):
            with self.subTest(how=how):
                self.scan()
                self.remove("""section|Developer tools
item|npm cache|npm cache|1500|1||
note|failed|npm cache|npm cache|npm cache · 1 item could not be removed, 500KB left|
item|uv cache|uv cache|300|1||
section-end|Developer tools
section|User caches
section-end|User caches
summary|real|1800|2|400000000|1|500""")
                self.assertEqual(self.body()[-1][2], "1 item removed, 1 item removed in part")
                again = self.page._retriable(self.page.picked)
                self.assertEqual([r["key"] for r in again], ["npm cache"])
                start = "plan|Developer tools\nsection|Developer tools\n"
                if how == "npm runs now":
                    self.engine.play(start + "note|running|npm cache|npm cache|npm cache · skipped while npm is running|\n"
                                     "section-end|Developer tools\nsummary|real|0|0|400000000|0|0")
                else:
                    self.engine.play(start, status=137, wait=how == "stopped")
                self.page._start_removing(again)
                if how == "stopped":
                    self.assertTrue(until(lambda: self.page.ledger.current == "Developer tools"))
                    self.page.stop()
                self.settled()
                row = next(r for r in self.body() if r[1] == "Developer tools")
                self.assertEqual(row[0], "dash" if how == "npm runs now" else "cross")
                self.assertEqual(row[2], "1 item removed. npm cache: " + (
                    "npm is running" if how == "npm runs now" else "1 file not removed"))
                self.assertEqual(self.body()[-1][2], "1 item removed, 1 item removed in part")

    def test_a_second_try_finishes_the_first(self):
        self.scan()
        self.remove("""section|Developer tools
item|npm cache|npm cache|1500|1||
note|failed|npm cache|npm cache|npm cache · 1 item could not be removed, 500KB left|
section-end|Developer tools
summary|real|1500|1|400000000|1|500""")
        self.engine.play("section|Developer tools\nsection-end|Developer tools\nsummary|real|0|0|400000000|0|0")
        self.page._start_removing(self.page._retriable(self.page.picked))
        self.settled()
        self.assertEqual(self.body()[0][:3], ("check", "Developer tools", "1 item removed"))

    def test_an_area_gone_through_was_reached(self):
        """A cache that vanished by itself since the scan is not mentioned."""
        self.scan()
        self.engine.play("plan|User caches|Developer tools\nsection|User caches\nsection-end|User caches\n"
                         "section|Developer tools", wait=True)
        self.page._remove(self.page._selection())
        self.assertTrue(until(lambda: self.page.ledger.done == 1))
        row = self.page.ledger.rows["User caches"]
        self.assertEqual((row.mark.kind, row.values["text"]), ("check", "Nothing was left to remove"))
        self.page.stop()
        self.settled()
        self.assertIn(("check", "User caches", "Nothing was left to remove", ""), self.body())
        self.assertIn(("dash", "Developer tools", "Not reached", ""), self.body())

    def test_nothing_removed_is_not_a_success(self):
        self.scan()
        self.remove("", status=1, says="Another vole clean is running. Wait for it to finish, then run this again.\n")
        self.assertEqual(self.page.headline.get_text(), "Removing did not finish")
        self.assertIn("Another vole clean is running.", self.said())
        self.assertIn("Nothing was removed.", self.said())
        self.assertEqual({row[0] for row in self.body()}, {"dash", ""})

    def test_stopped_while_removing(self):
        self.scan()
        self.engine.play("section|User caches\nitem|Thumbnails|Thumbnails|88|3||\nsection-end|User caches\n"
                         "section|Developer tools", wait=True)
        self.page._remove(self.page._selection())
        self.assertTrue(until(lambda: self.page.ledger.done == 1))
        self.assertEqual(self.page.danger(), "removing files")
        self.page.stop()
        self.settled()
        self.assertEqual(self.page.danger(), "")
        self.assertEqual(self.page.headline.get_text(), "90\u00a0KB removed before you stopped")
        self.assertIn(("dash", "Developer tools", "Not reached", ""), self.body())

    def test_an_area_done_in_part_has_no_tick(self):
        self.scan(DRY.replace("section-end|Developer tools", "item|pip cache|pip cache|900|1||\nsection-end|Developer tools"))
        self.remove("""section|Developer tools
item|npm cache|npm cache|1500|1||
note|running|pip cache|pip cache|pip cache \u00b7 skipped while pip is running|
section-end|Developer tools
summary|real|1500|1|400000000|0|0""")
        self.assertEqual(self.body()[0][0], "dash")
        self.assertIn("1 item removed", self.body()[0][2])

    def test_the_row_a_stop_came_in_is_not_a_failure(self):
        self.scan()
        self.remove("""section|Developer tools
item|npm cache|npm cache|1500|1||
note|failed|npm cache|npm cache|npm cache · stopped before it was finished|
summary|real|1500|1|400000000|0|0""", status=130)
        self.assertEqual(self.body()[0][:3], ("dash", "Developer tools", "npm cache: stopped before it was finished. "
                                              "1 not reached"))
        self.assertEqual(self.body()[-1][2], "1 item removed in part")
        self.assertNotIn("Show log", self.buttons())
        self.scan()  # what had failed before the stop is still a failure
        self.remove("""section|Developer tools
item|npm cache|npm cache|1500|1||
note|failed|npm cache|npm cache|npm cache · 1 item could not be removed, 500KB left|
note|failed|npm cache|npm cache|npm cache · stopped before it was finished|
summary|real|1500|1|400000000|1|500""", status=130)
        self.assertEqual(self.body()[0][0], "cross")
        self.assertIn("Show log", self.buttons())

    def test_stop_in_the_password_dialog(self):
        self.scan()
        self.tick("System", True)
        self.remove("plan|User caches|System", status=130)
        self.assertEqual(self.said().split(" / ")[0], "Nothing was removed")
        self.assertIn("You stopped before anything was removed.", self.said())


class Fit(Case):
    def test_at_the_largest_text_in_the_smallest_window(self):
        settings = Gtk.Settings.get_default()
        font = settings.get_property("gtk-font-name")
        self.addCleanup(settings.set_property, "gtk-font-name", font)
        settings.set_property("gtk-font-name", "Ubuntu 22")
        clean.home_disk = lambda: (5_000_000_000, 900_000_000_000)
        self.window.destroy()

        def fits(name):
            page = self.page
            end = time.monotonic() + 0.3
            until(lambda: time.monotonic() > end)
            self.assertGreater(page.sensor.size[0], 0)
            for part in (page.top_holder, page.content):
                self.assertLessEqual(part.measure(Gtk.Orientation.HORIZONTAL, -1)[0], page.sensor.size[0], name)

        self.page = clean.CleanPage(self.app)
        Gtk.Window(child=self.page, default_width=700 - 48, default_height=500).present()
        fits("start")
        self.scan()
        for row in self.page.table.all_rows():
            row.set_open(True)
        fits("review")
        self.tick("System", True)
        self.remove("section|Developer tools\nitem|npm cache|npm cache|1500|1||\n"
                    "note|failed|npm cache|npm cache|npm cache · 1 item could not be removed, 500KB left|\n"
                    "note|running|uv cache|uv cache|uv cache · skipped while uv is running|\n"
                    "section-end|Developer tools\nsection|System\n"
                    "note|sudo|Package cache|Package cache|Package cache · skipped without sudo|sudo\n"
                    "section-end|System\nsummary|real|1500|1|4000000|1|500")
        fits("receipt")


class Words(unittest.TestCase):
    def test_every_rule_has_words_of_its_own(self):
        """Each printed rule label of a home that has every folder rules.sh
        looks for, and every label written in the file."""
        home = Path(tempfile.mkdtemp(dir=HOME))
        source = (GUI.parent / "lib/clean/rules.sh").read_text()
        config = home / ".config"
        for folder in re.findall(r'^        "([^"|$]+)\|[^"|]+\|[^"]+"', source, re.M):
            for leaf in ("ShaderCache", "Cache", "Default/GPUCache"):
                (config / folder / leaf).mkdir(parents=True, exist_ok=True)
            (config / folder / "Default/Preferences").touch()
        for folder in (".vscode", ".vscode-insiders", ".vscode-oss", ".cursor"):
            (home / folder / "extensions").mkdir(parents=True)
            (home / folder / "extensions/.obsolete").touch()
        for folder in (".cache/thunderbird/x/cache2", ".local/share/TelegramDesktop/tdata/user_data/cache",
                       ".cache/JetBrains/Idea1/log", ".gem/ruby/3.0/cache", ".local/share/Steam/steamapps/shadercache",
                       ".var/app/org.example.App/cache", "snap/firefox/common/.cache"):
            (home / folder).mkdir(parents=True)
        env = {"HOME": str(home), "PATH": os.environ["PATH"], "USER": "tester"}
        printed = subprocess.run(
            ["bash", "-c", 'SCRIPT_DIR="$1"; source "$1/lib/core/common.sh"; source "$1/lib/clean/rules.sh"; '
             "mole_clean_rules", "_", str(GUI.parent)], env=env, capture_output=True, text=True, check=True).stdout
        rules = {tuple(line.split("|")[:2]) for line in printed.splitlines()}
        for section, label in re.findall(r"^\s*(?:printf ')?([A-Z][A-Za-z ]+)\|([^|%]+)\|", source, re.M):
            if section in consequences.AREAS:
                rules.add((section, label))
        self.assertGreater(len(rules), 90)
        missing = [r for r in sorted(rules) if r[0] not in consequences.AREAS
                   or consequences.rule(*r) is consequences.FALLBACK]
        self.assertEqual(missing, [])
        unused = set(consequences.RULES) - {label for _s, label in rules} - {
            "Trash", "Unused Flatpak runtimes", "Package cache", "Package cache, older versions",
            "Package cache, old package files", "Journal logs"}
        self.assertEqual(unused, set())

    def test_an_unknown_rule_is_neutral(self):
        self.assertIs(consequences.rule("Apps", "New app cache"), consequences.FALLBACK)
        self.assertEqual(consequences.area("New section").name, "New section")

    def test_words_are_plain(self):
        for rule in consequences.RULES.values():
            self.assertNotRegex(rule.what + rule.effect, "Mole|!|\u2014")
            self.assertTrue(rule.what.endswith("."))

    def test_reasons(self):
        def why(section, state, key, text):
            return clean.reason({"kind": "note", "section": section, "state": state, "key": key, "label": key,
                                 "text": f"{key} · {text}"})

        for expected, *row in (
                ("Google Chrome is open", "Browsers", "running", "Google Chrome profile caches",
                 "skipped while chrome is running"),
                ("An Electron app is running", "Apps", "running", "VS Code cache", "skipped while electron is running"),
                ("VS Code is open", "Apps", "running", "Obsolete VS Code extensions", "skipped while code is running"),
                ("npm is running", "Developer tools", "running", "npm cache", "skipped while npm is running"),
                ("Could not tell whether it is in use", "Developer tools", "unknown", "pip cache",
                 "skipped (process state unknown)"),
                ("3 files not removed, 1.00\u00a0GB left", "Developer tools", "failed", "pip cache",
                 "3 items could not be removed, 1.00GB left"),
                ("2 items were trashed later", "Trash", "info", "Trash", "left alone, 2 items were trashed later")):
            self.assertEqual(why(*row), expected)

    def test_the_engines_sizes_follow_the_apps_rule(self):
        for given, expected in (("130.0MB", "130 MB"), ("1.90GB, 9 apps", "1.90 GB, 9 apps"), ("26.41GB", "26.4 GB"),
                                ("999.9MB", "1.00 GB"), ("12KB", "12 KB"), ("0B", "0 B"), ("release 1.2.3B", "release 1.2.3B"),
                                ("Python 3", "Python 3")):
            self.assertEqual(clean.spaced(given).replace("\u00a0", " "), expected)

    def test_a_disk_is_low_where_the_engine_says_so(self):
        gb = 1_000_000_000
        self.assertTrue(clean.disk_low(26 * gb, 457 * gb))
        self.assertFalse(clean.disk_low(150 * gb, 2000 * gb))
        self.assertFalse(clean.disk_low(20 * gb, 100 * gb))


class RealEngine(Case):
    """The whole way with the engine itself, on files made here."""

    TRASH = HOME / ".local/share/Trash"

    def make_engine(self):
        return Engine(GUI.parent)

    def put(self, path, size=65536):
        path = HOME / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\0" * size)
        return path

    def trash(self, name):
        for part in ("files", "info"):
            (self.TRASH / part).mkdir(parents=True, exist_ok=True)
            (self.TRASH / part).chmod(0o700)
        self.TRASH.chmod(0o700)
        document = self.put(f"Documents/{name}", 20000)
        (self.TRASH / f"info/{name}.trashinfo").write_text(
            f"[Trash Info]\nPath={document}\nDeletionDate=2020-01-01T00:00:00\n")
        document.rename(self.TRASH / "files" / name)
        return self.TRASH / "files" / name

    def test_only_what_the_review_showed_goes(self):
        thumbs, pip = self.put(".cache/thumbnails/large/a.png"), self.put(".cache/pip/http/a")
        deno, letter = self.put(".cache/deno/gen/a"), self.put("Documents/letter.txt")
        old = self.trash("old.txt")
        # A cache in use: shown as left alone. It is closed before removing.
        shutil.copy(shutil.which("sleep"), HOME / "deno")
        busy = subprocess.Popen([str(HOME / "deno"), "60"])
        time.sleep(1.1)  # the engine counts whole seconds: old.txt was there before
        try:
            self.page.scan()
            self.settled()
        finally:
            busy.kill()
            busy.wait()
        self.assertEqual(self.page.state, "review", self.said())
        self.assertEqual(self.rows()["Deno cache"].values["text"], "deno is running")
        self.assertTrue(thumbs.exists() and old.exists())
        self.assertEqual(sorted(r.data["key"] for r in self.page.table.choices() if r.data["needs"] != "sudo"
                                and r.data["section"] != "System"), ["Thumbnails", "Trash", "pip cache"])
        self.tick("Trash", True)
        self.tick("pip cache", False)
        time.sleep(1.1)
        thesis = self.trash("thesis.odt")
        late = self.put(".cache/thumbnails/x-large/b.png")
        self.page._remove(self.page._selection())
        self.settled()
        self.assertFalse(thumbs.exists() or old.exists())
        self.assertTrue(thesis.exists(), "trashed after the scan")
        self.assertTrue(late.exists(), "a folder of a ticked row, made after the scan")
        self.assertTrue((self.TRASH / "info/thesis.odt.trashinfo").exists())
        self.assertTrue(pip.exists(), "unticked")
        self.assertTrue(deno.exists(), "shown as left alone")
        self.assertTrue(letter.exists())
        self.assertRegex(self.page.headline.get_text(), r"^\d+\sKB removed$")
        self.assertIn("Trash", [row[1] for row in self.body()])


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    warnings.simplefilter("ignore", ResourceWarning)
    unittest.main(argv=[sys.argv[0], *sys.argv[2:]], warnings="ignore")
