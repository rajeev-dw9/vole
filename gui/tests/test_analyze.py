#!/usr/bin/python3
"""The Analyze page against the real analyzer, in a throwaway home folder.
Run: RUN=test_analyze.py gui/tests/run-gallery.sh <any-dir>   (after `make build`)
"""

import gc
import json
import os
import shutil
import sys
import time
import types
import unittest
import unittest.mock
import weakref
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("refusing to run: HOME is not a throwaway folder (use run-gallery.sh)")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from volegui import places, theme, widgets as w  # noqa: E402
from volegui.analyze import AnalyzePage, day, listed, share_text, short  # noqa: E402
from volegui.charts import Tile, Treemap, squarify  # noqa: E402
from volegui.engine import Engine, EngineError  # noqa: E402

Adw.init()
theme.install()
MB = 1_000_000


def until(done, seconds=20.0):
    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while not done():
        if time.monotonic() > end:
            return False
        if not context.iteration(False):
            time.sleep(0.005)
    return True


def settle(seconds=0.1):
    end = time.monotonic() + seconds
    until(lambda: time.monotonic() > end, seconds + 1)


def blob(path, size, days=0):
    path = HOME / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if days:
        then = time.time() - days * 86400
        os.utime(path, (then, then))
    return path


class Pages(unittest.TestCase):
    def setUp(self):
        self.engine = Engine()
        self.assertTrue(self.engine.built(), "run `make build` first")
        trash = HOME / ".local/share/Trash"
        for folder in (trash, trash / "files", trash / "info"):
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.page = AnalyzePage(types.SimpleNamespace(engine=self.engine))
        self.window = Gtk.Window(child=self.page, default_width=892, default_height=700)
        self.window.present()

    def tearDown(self):
        self.page.on_close()
        self.window.destroy()
        settle(0.05)

    def open(self, path, older=0):
        self.page.navigate(None if path is None else str(HOME / path), older)
        self.ready()

    def ready(self):
        self.assertTrue(until(lambda: not self.page.loading and not self.page.moving), "still busy")
        settle(0.15)

    def row(self, name, kind="folder"):
        return next(r for r in self.page.tables[kind].rows if r.data and r.data.name == name)

    def tag(self, row):
        words, child = [], row.tag.get_first_child() if row.tag else None
        if isinstance(row.tag, Gtk.Label):
            return row.tag.get_text()
        while child is not None:
            words += [child.get_text()] if isinstance(child, Gtk.Label) else []
            child = child.get_next_sibling()
        return " ".join(words)

    # ---- what the rows say
    def test_unreadable_folder_and_link_say_what_they_are(self):
        blob("said/plain.bin", 2 * MB)
        shut = blob("said/shut/a", 10).parent
        shut.chmod(0)
        (HOME / "Documents").mkdir(exist_ok=True)
        (HOME / "said/papers").symlink_to(HOME / "Documents")
        try:
            self.open("said")
            row = self.row("shut")
            self.assertEqual((row.values["size"], self.tag(row)), ("Not known", places.NO_ACCESS))
            self.assertIsNotNone(row.on_activate, "it opens, which says why it cannot be read")
            self.assertEqual(self.tag(self.row("papers")), places.PROTECTED_LINK)
            self.assertIsNone(self.row("papers").check)
            self.assertIn("at least 2\u00a0MB", self.page.headline.get_text())
            self.open("said/shut")
            self.assertEqual(self.page.headline.get_text(), "shut could not be opened")
        finally:
            shut.chmod(0o700)

    def test_mounted_folder(self):
        entry = {"name": "usb", "path": str(HOME / "usb"), "size": 0, "measured": False, "mounted": True,
                 "is_dir": True, "scan_status": "complete"}
        item = places.read({"entries": [entry]}, str(HOME)).items[0]
        self.assertEqual((item.size, item.state, item.lock, item.opens), (None, "drive", places.DRIVE, False))

    def test_locks(self):
        guard = places.Guard()
        for path, words in ((HOME / ".ssh/id", places.SECRETS), (HOME / ".config", places.APPS_NEED),
                            (HOME / ".cache", places.USE_CLEAN), (HOME / "Downloads", places.APPS_EXPECT),
                            (HOME / ".local/share/Trash/files/x", places.USE_CLEAN), ("/usr/lib/x", places.SYSTEM_NEEDS),
                            (HOME.parent, places.HOLDS_HOME if str(HOME.parent) != "/tmp" else places.SYSTEM_NEEDS),
                            (HOME / ".config/app", ""), (HOME / "Downloads/x.iso", "")):
            self.assertEqual(guard.why(str(path)), words, path)

    # ---- measuring
    def test_measure_again_ignores_old_sizes(self):
        for i in range(120):  # enough for the engine to keep the result
            blob(f"again/a/b/f{i}", 4096)
        big = blob("again/a/b/x.iso", 6 * MB)
        self.open("again")
        before = self.page.model.total
        big.unlink()
        self.page.refresh()
        self.assertFalse(self.page.model.fresh, "the rows from before stay until the answer is there")
        self.ready()
        self.assertLess(self.page.model.total, before - 5 * MB)
        self.assertEqual([f.name for f in self.page.model.files if f.name == "x.iso"], [])
        self.assertEqual(self.page.status_right.get_text(), "Measured just now")

    def test_a_tick_while_measuring_again_leaves_the_stop_button(self):
        blob("tick/a.bin", MB)
        self.open("tick")
        self.stall()
        self.page.refresh()
        stop = self.page.stop_btn
        self.assertTrue(until(lambda: stop.get_parent() is self.page.buttons))
        self.row("a.bin").check.set_active(True)
        self.assertIs(stop.get_parent(), self.page.buttons)
        self.assertIsNone(self.page.trash_btn.get_parent())
        self.assertNotIn("Move to Trash…", [words for words, _ in self.page._menu(self.row("a.bin").data, True)])
        self.page.stop()
        self.assertEqual(self.page.trash_btn.get_label(), "Move 1 item to Trash…")
        self.assertIs(self.page.trash_btn.get_parent(), self.page.buttons)

    def test_the_old_list_can_be_used_while_going_elsewhere(self):
        for i in range(130):
            blob(f"leaving/f{i:03}", 4096)
        self.open("leaving")
        self.stall()
        self.page.navigate(None)
        table = self.page.tables["folder"]
        table._sort_clicked("name")
        self.page._search("f00")
        table.rows[-1].activated()
        self.page._show_as("list")
        self.assertEqual((self.page.sort, self.page.query, self.page.limit), (("size", True), "", 100))
        self.assertEqual(self.page._kind(), "folder")

    def stall(self):
        """Measurements that never end, as on a slow disk."""
        jobs = []

        def fetch(args, on_done, timeout=900):
            job = Engine.stream(self.engine, args, on_done=lambda _rc: on_done(None, EngineError("Stopped.")),
                                porcelain=False)
            jobs.append(job)
            return job

        self.engine.fetch = fetch
        self.engine.script = str(HOME / "slow")
        blob("slow", 1).write_text("#!/bin/bash\nsleep 30\n")
        (HOME / "slow").chmod(0o755)
        return jobs

    def test_going_on_stops_the_measurement_before(self):
        jobs = self.stall()
        for name in ("one", "two", "three"):
            blob(f"{name}/f", 10)
            self.page.navigate(str(HOME / name))
        self.assertTrue(until(lambda: [j.running() for j in jobs] == [False, False, True]))
        self.assertTrue(until(lambda: self.page.buttons.get_first_child() is self.page.stop_btn))
        self.assertTrue(until(lambda: self.page.model is not None))
        row = self.row("f")  # the names are there before the sizes
        self.assertEqual(row.values["size"], "Measuring…")
        self.assertEqual(self.page.working, "Measuring")
        self.page.stop()
        self.assertTrue(until(lambda: not jobs[2].running()))
        self.assertEqual((self.page.headline.get_text(), self.page.working), ("Measuring was stopped", ""))

    def test_a_slow_home_is_measured_after_the_rest(self):
        asked = []
        rows = [{"name": "System (/usr)", "path": "/usr", "size": 9 * MB, "is_dir": True, "scan_status": "partial"},
                {"name": "Home", "path": str(HOME), "size": 0, "measured": False, "is_dir": True,
                 "scan_status": "unavailable"}]
        self.engine.fetch = lambda args, on_done, timeout=900: asked.append((args, on_done))
        self.page.load()
        asked[0][1]({"overview": True, "total_size": 9 * MB, "entries": rows}, None)
        self.assertTrue(until(lambda: len(asked) == 2))
        self.assertIn("--wait", asked[1][0])
        self.assertNotIn("--wait", asked[0][0])
        home = self.row("Home", "places")
        self.assertEqual(home.values["size"], "Measuring…")
        self.assertIsNotNone(home.on_activate)
        self.assertEqual(self.page.headline.get_text(), "At least 9\u00a0MB measured on this computer")
        asked[1][1]({"overview": True, "total_size": 9 * MB, "entries": rows}, None)
        self.assertTrue(until(lambda: self.row("Home", "places").values["size"] == "Not known"))
        self.assertEqual(len(asked), 2, "asked once more only")

    # ---- overview
    def test_overview_adds_up(self):
        blob(".cache/pip/wheel", 3 * MB)
        blob("Downloads/old.iso", 2 * MB, days=200)
        blob("Downloads/new.iso", 1 * MB)
        data = json.loads(self.engine.run_text(self.engine.analyze_args(None))[1])
        model = places.read(data, None)
        self.assertEqual(sum(i.size or 0 for i in model.items if not i.covered), model.total)
        self.assertIn("App caches", [i.name for i in model.items])
        old = next(i for i in model.often if i.name == "Old downloads")
        self.assertNotIn("Old downloads", [i.name for i in model.items])
        self.open("Downloads", old.older)
        self.assertEqual([i.name for i in self.page.model.items], ["old.iso"])
        self.assertEqual(self.page.model.total, old.size)

    def test_old_downloads_looks_inside_folders(self):
        """A folder's own date says nothing about the files further down."""
        for name in ("thesis/draft/ch1.txt", "photos/2020/a.jpg"):
            blob(f"Downloads/{name}", 2 * MB, days=200)
        shut = blob("Downloads/shut/in/a", 10, days=200).parent
        blob("Downloads/brand-new.iso", MB)
        blob("Downloads/.hidden", MB, days=200)
        (HOME / "Downloads/thesis/draft/ch1.txt").touch()
        then = time.time() - 200 * 86400
        for folder in ("thesis/draft", "thesis", "photos/2020", "photos", "shut/in", "shut"):
            os.utime(HOME / "Downloads" / folder, (then, then))
        shut.chmod(0)
        path = str(HOME / "Downloads")
        old = {"photos"}
        try:
            self.assertEqual({i.name for i in places.names(path, 90).items} - {"old.iso"}, old)
            self.open("Downloads", 90)
            self.assertEqual({i.name for i in self.page.model.items} - {"old.iso"}, old)
            self.assertFalse(self.page.model.partial, "what is listed was measured, whatever else is there")
            self.assertNotIn("at least", self.page.headline.get_text())
            data = json.loads(self.engine.run_text(self.engine.analyze_args(None))[1])
            row = next(i for i in places.read(data, None).often if i.older)
            self.assertEqual(row.size, self.page.model.total, "the overview says the same")
            with unittest.mock.patch.object(places, "OLD_ENTRIES", 1):
                self.assertNotIn("photos", [i.name for i in places.names(path, 90).items], "too much to look at")
        finally:
            shut.chmod(0o700)
            shutil.rmtree(path)

    # ---- moving to the Trash
    def test_the_question_tells_files_of_one_name_apart(self):
        for folder in ("a", "b"):
            blob(f"same/{folder}/index.db", 3 * MB)
        blob("same/top.bin", MB)
        self.open("same")
        with unittest.mock.patch("volegui.analyze.confirm") as asked:
            self.page.ask_trash(self.page.model.files + [self.row("top.bin").data])
            self.assertEqual(sorted(name for name, _ in asked.call_args.kwargs["items"]),
                             ["a/index.db", "b/index.db", "top.bin"])
            self.page.ask_trash(self.page.model.files[:1])
            self.assertIn("/index.db", asked.call_args.kwargs["items"][0][0])
            self.page.ask_trash([self.row("top.bin").data])
            self.assertEqual(asked.call_args.kwargs["items"][0][0], "Size")

    def test_the_trash_of_another_drive(self):
        drive = HOME / "usb"
        blob("usb/dir/f", 10)
        trash = drive / f".Trash-{os.getuid()}"
        moved = {str(drive / "dir/gone")}
        with unittest.mock.patch.object(places, "_mounts", lambda: [str(drive)]):
            self.assertFalse(places.holds_trash(str(drive), moved), "no Trash there")
            trash.mkdir()
            self.assertTrue(places.holds_trash(str(drive), moved))
            self.assertFalse(places.holds_trash(str(drive / "dir"), moved), "it left this folder")
            self.assertFalse(places.holds_trash(str(drive), {str(HOME / "elsewhere/x")}))

    def test_move_several_and_keep_the_place(self):
        for i in range(4):
            blob(f"many/f{i}.bin", (i + 1) * MB)
        blob("many/deep/in/big.bin", 6 * MB)
        self.open("many")
        total, asked = self.page.model.total, []
        for name in ("f0.bin", "f3.bin"):
            self.row(name).check.set_active(True)
        self.row("big.bin", "files").check.set_active(True)
        self.assertEqual(self.page.trash_btn.get_label(), "Move 3 items to Trash…")
        self.assertIs(self.page.buttons.get_last_child(), self.page.trash_btn)
        self.page.load = lambda *a, **k: asked.append(a)
        self.page.trash(self.page.chosen())
        self.assertEqual(self.page.danger(), "moving files to the Trash")
        self.ready()
        self.assertEqual(asked, [], "nothing is measured again")
        self.assertFalse((HOME / "many/f0.bin").exists())
        self.assertTrue((HOME / ".local/share/Trash/files/big.bin").exists())
        self.assertEqual(sorted(i.name for i in self.page.model.items), ["deep", "f1.bin", "f2.bin"])
        self.assertLess(self.row("deep").data.size, MB)
        self.assertAlmostEqual(self.page.model.total, total - 11 * MB, delta=20000)
        self.assertEqual((self.page.picks, self.page.model.files), ({}, []))
        self.assertIs(self.page.buttons.get_last_child(), self.page.again_btn)

    def test_moving_out_of_a_folder_that_holds_the_trash(self):
        gone = blob(".local/share/app/data.bin", 5 * MB)
        self.open(".local/share")
        before = self.page.model.total
        self.page.trash([i for i in self.page.model.items if i.name == "app"])
        self.assertTrue(until(lambda: not self.page.moving))
        self.ready()
        self.assertFalse(gone.exists())
        self.assertAlmostEqual(self.page.model.total, before, delta=20000)  # still there, in the Trash
        self.assertNotIn("app", [i.name for i in self.page.model.items])

    def test_partial_failure_is_said(self):
        blob("part/ok.bin", MB)
        stays = blob("part/stays.bin", MB)
        self.open("part")
        self.engine.trash = lambda paths, on_done: on_done(os.unlink(HOME / "part/ok.bin") or ["x"],
                                                           ["failed to move: permission denied"])
        self.page.trash(list(self.page.model.items))
        self.ready()
        said = self.page.notice_box.get_first_child().label.get_text()
        self.assertEqual(said, "“stays.bin” was not moved. Only an administrator can do this.")
        self.assertEqual([i.name for i in self.page.model.items], ["stays.bin"])
        self.assertTrue(stays.exists())

    def test_a_name_that_is_not_utf8(self):
        raw = os.fsencode(HOME) + b"/bytes/caf\xe9.txt"
        blob("bytes/other", 10)
        with open(raw, "wb") as f:
            f.write(b"x" * MB)
        self.open("bytes")
        self.row("caf\udce9.txt").check.set_active(True)
        self.page.trash(self.page.chosen())
        self.ready()
        self.assertFalse(os.path.lexists(raw))

    def test_a_file_in_a_ticked_folder_counts_once(self):
        a = places.Item("a", "/x/a", 5, True)
        b = places.Item("b", "/x/a/b", 3)
        self.assertEqual(places.alone([a, b]), [a])
        self.assertEqual(places.alone([b]), [b])

    # ---- list and map
    def test_search_and_sort_keep_the_ticks(self):
        blob("find/alpha.bin", 3 * MB, days=400)
        blob("find/beta.bin", MB)
        self.open("find")
        self.row("alpha.bin").check.set_active(True)
        self.page._search("beta")
        self.assertEqual([r.data.name for r in self.page.tables["folder"].rows], ["beta.bin"])
        self.assertIn("1 hidden by the search", self.page.status_left.get_text())
        self.page._search("")
        self.assertTrue(self.row("alpha.bin").checked)
        self.page.tables["folder"]._sort_clicked("size")
        self.assertEqual([r.data.name for r in self.page.tables["folder"].rows], ["beta.bin", "alpha.bin"])
        self.assertTrue(self.row("alpha.bin").checked)
        self.page.tables["folder"]._sort_clicked("date")
        self.assertEqual(self.page.tables["folder"].rows[0].data.name, "alpha.bin")

    def test_long_folders_show_the_largest_first(self):
        for i in range(130):
            blob(f"long/f{i:03}", 4096 * (i % 7 + 1))
        self.open("long")
        rows = self.page.tables["folder"].rows
        self.assertEqual(len(rows), 101)
        self.assertEqual(rows[-1].values["name"], "Show 30 smaller items")
        rows[-1].activated()
        self.assertLess(len(self.page.tables["folder"].rows), 130, "the window is not held up by the rest")
        self.assertTrue(until(lambda: len(self.page.tables["folder"].rows) == 130))
        names = [r.values["name"] for r in self.page.tables["folder"].rows]
        self.assertEqual(names, [i.name for i in sorted(self.page.model.items, key=lambda i: -i.size)])

    def test_what_other_pages_removed_is_not_still_here(self):
        for i in range(120):  # enough for the engine to keep the result
            blob(f"other/a/b/f{i}", 4096)
        gone = blob("other/a/b/x.iso", 6 * MB)
        self.open("other")
        before = self.page.model.total
        gone.unlink()
        self.page.on_shown()
        self.assertFalse(self.page.loading, "nothing was removed through Vole")
        self.engine.removed_at = time.time()  # as after a run of Clean or Build output
        self.page.on_shown()
        self.assertTrue(self.page.loading)
        self.ready()
        self.assertLess(self.page.model.total, before - 5 * MB)
        self.page.on_shown()
        self.assertFalse(self.page.loading, "once is enough")

    def test_map(self):
        blob("map/dir/f", 4 * MB)
        blob("map/file.bin", 2 * MB)
        self.open("map")
        self.page.switch._clicked("map")
        settle(0.3)
        tiles = self.page.treemap.tiles
        self.assertEqual([(t.name, t.icon) for t in tiles], [("dir", "folder"), ("file.bin", "file")])
        self.page.treemap._key(Gdk.KEY_space)
        self.page.treemap._key(Gdk.KEY_Right)
        self.page.treemap._key(Gdk.KEY_Return)
        self.assertEqual(sorted(i.name for i in self.page.chosen()), ["dir", "file.bin"])
        self.page.treemap._key(Gdk.KEY_Left)
        self.page.treemap._key(Gdk.KEY_Return)
        self.ready()
        self.assertEqual(self.page.place[0], str(HOME / "map/dir"))
        self.page.switch._clicked("list")
        self.page.go_back()
        self.ready()
        self.assertEqual(self.page.place[0], str(HOME / "map"))
        self.assertTrue(self.row("dir").is_focus(), "the folder one came from")

    def test_way_back(self):
        deep = blob("way/a/b/c/d/f", 10).parent
        self.page.navigate(str(deep))
        self.ready()
        words, child = [], self.page.crumbs.get_first_child()
        while child is not None:
            words += [child.get_label()] if isinstance(child, Gtk.Button) else []
            child = child.get_next_sibling()
        self.assertEqual(words, ["This computer", "…", "c", "d"])
        self.page.go_up()
        self.ready()
        self.assertEqual(self.page.place[0], str(deep.parent))

    def test_nothing_stays_behind(self):
        """Rows and what is drawn in them go when the folder does."""
        blob("leak/f", MB)
        blob("other/f", MB)
        self.open("leak")
        gone = [weakref.ref(self.row("f"))]
        for make in (lambda: w.Meter(0.5), lambda: w.LineIcon("file"), lambda: Treemap()):
            gone.append(weakref.ref(make()))
        self.open("other")
        settle(0.3)
        gc.collect()
        self.assertEqual([r() for r in gone], [None] * len(gone))

    def test_everything_fits(self):
        """At 200% text in the smallest window nothing is cut off."""
        blob("a folder with quite a long name/with another long one inside it/" + "n" * 90, MB)
        settings = Gtk.Settings.get_default()
        font = settings.get_property("gtk-font-name")
        page = None
        try:
            settings.set_property("gtk-font-name", "Ubuntu 22")
            page = AnalyzePage(types.SimpleNamespace(engine=self.engine))
            window = Gtk.Window(child=page, default_width=700 - 48, default_height=500)
            window.present()
            for path in (HOME / "a folder with quite a long name", HOME, Path("/var")):
                page.navigate(str(path))
                self.assertTrue(until(lambda: not page.loading, 60))
                for view in ("map", "list"):
                    page.switch._clicked(view)
                    settle(0.2)
                    for part in (page.top_holder, page.content):
                        self.assertLessEqual(part.measure(w.H, -1)[0], page.sensor.size[0], f"{path} {view}")
            window.destroy()
        finally:
            settings.set_property("gtk-font-name", font)


class Words(unittest.TestCase):
    def test_words(self):
        now = time.localtime()
        self.assertEqual((day(time.time()), day(time.time() - 86400), day(None)), ("Today", "Yesterday", ""))
        self.assertEqual(day(time.mktime((now.tm_year - 1, 1, 3, 12, 0, 0, 0, 0, -1))), f"3 January {now.tm_year - 1}")
        self.assertEqual((share_text(0.004), share_text(0.354)), ("<1%", "35%"))
        self.assertLessEqual(len(short("x" * 200)), 40)
        self.assertEqual([listed(n) for n in (["A"], ["A", "B"], ["A", "B", "C"])], ["A", "A and B", "A, B and C"])

    def test_reasons_fit_one_item_and_many(self):
        for _, words in places.REASONS:
            self.assertNotRegex(words.lower(), r"\b(it|its|them)\b")

    def test_squares_fill_the_map(self):
        rects = squarify([6, 3, 1], 0, 0, 100, 50)
        self.assertAlmostEqual(sum(r[2] * r[3] for r in rects), 5000)

    def test_the_remainder_cannot_be_used(self):
        used = []
        chart = Treemap(used.append, used.append)
        chart.set_tiles([Tile("a", 5, "5 B", "folder", "/a", False), Tile("3 smaller items", 2, "2 B", "")])
        for tile in chart.tiles:
            chart.use(tile, tick=True)  # a protected folder is not ticked either
        self.assertEqual(used, [])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], *sys.argv[2:]], warnings="ignore")
