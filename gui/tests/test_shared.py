#!/usr/bin/python3
"""Checks of the shared layer: theme, widgets, ledger, numbers, engine bridge,
askpass, window. Run: RUN=test_shared.py gui/tests/run-gallery.sh <any-dir>

Only stand-in engines are started; HOME is a throwaway folder.
"""

import gc
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
import weakref
from pathlib import Path

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("refusing to run: HOME is not run-gallery.sh's throwaway folder")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango  # noqa: E402

GUI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GUI))
from volegui import askpass, theme, util, widgets as w  # noqa: E402
from volegui.app import VoleApp  # noqa: E402
from volegui.engine import DeadJob, Engine  # noqa: E402
from volegui.ledger import Ledger, Receipt, SegmentBar  # noqa: E402

Adw.init()
theme.install()


def until(done, seconds=10.0):
    """Run the main loop until done() is true; False when it never was."""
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


def named(widget) -> bool:
    return Gtk.test_accessible_has_property(widget, Gtk.AccessibleProperty.LABEL)


class Theme(unittest.TestCase):
    @staticmethod
    def light(color):
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    def ratio(self, a, b, mode):
        x, y = sorted((self.light(theme.TOKENS[t][mode] if t in theme.TOKENS else t) for t in (a, b)))
        return (y + 0.05) / (x + 0.05)

    def test_contrast(self):
        text = [("t1", g) for g in ("side", "bg", "hover", "sel", "rowsel", "btn", "warnbg")]
        text += [("t2", g) for g in ("side", "bg", "hover", "sel", "rowsel", "btn")]
        text += [("t3", "side"), ("t3", "bg"), ("acc", "bg"), ("onacc", "acc"), ("warn", "bg"), ("warn", "warnbg"),
                 ("warn", "side"), ("redtx", "bg"), ("#FFFFFF", "red")]
        shapes = [("ctl", "bg"), ("ctl", "btn"), ("acc", "bg"), ("acc", "side"), ("bar", "track"), ("warnfill", "track")]
        for mode in (0, 1):
            for pairs, least in ((text, 4.5), (shapes, 3.0)):
                for a, b in pairs:
                    self.assertGreaterEqual(self.ratio(a, b, mode), least, f"{a} on {b}, mode {mode}")


class Numbers(unittest.TestCase):
    def test_sizes(self):
        for n, shown in ((0, "0 B"), (999, "999 B"), (1000, "1 KB"), (999_499, "999 KB"), (999_500, "1 MB"),
                         (105_700_000, "106 MB"), (999_600_000, "1.00 GB"), (1_163_000_000, "1.16 GB"),
                         (9_996_000_000, "10.0 GB"), (26_400_000_000, "26.4 GB"), (99_960_000_000, "100 GB"),
                         (457_000_000_000, "457 GB"), (1_340_000_000_000, "1.34 TB"), (None, "0 B")):
            self.assertEqual(util.human_bytes(n), shown.replace(" ", w.NBSP), n)
        self.assertEqual(util.human_kb(4888), "5\u00a0MB")
        self.assertEqual(util.human_mem(16 * 1024 ** 3), "16.0\u00a0GB")
        self.assertEqual(util.human_rate(0.04), "42\u00a0KB/s")

    def test_same_unit_as_the_engine(self):
        base = GUI.parent / "lib/core/base.sh"
        for n in (999, 1000, 512_000, 5_005_312, 999_400_000, 1_000_000_000, 7_560_000_000):
            out = subprocess.run(["bash", "-c", 'source "$1"; bytes_to_human "$2"', "_", base, str(n)],
                                 capture_output=True, text=True).stdout.strip()
            self.assertEqual(out.lstrip("0123456789."), util.human_bytes(n).split(w.NBSP)[1], f"{n}: {out}")

    def test_dates(self):
        now = time.time()
        self.assertEqual([util.ago(now), util.ago(now - 86400), util.ago(now - 3 * 86400), util.ago(0)],
                         ["Today", "Yesterday", "3 days ago", "Not known"])
        self.assertEqual([util.since(now), util.since(now - 65), util.since(now - 7300)],
                         ["just now", "1 minute ago", "2 hours ago"])

    def test_names_that_are_not_utf8(self):
        raw = os.fsdecode(b"/x/caf\xe9\ta\nb")
        self.assertEqual(util.display_path(raw), "/x/caf\ufffd\ufffda\ufffdb")
        self.assertEqual(w.text(raw).get_text(), "/x/caf\ufffd\ufffda\nb")


class Tables(unittest.TestCase):
    def setUp(self):
        self.calls = 0

        def changed():
            self.calls += 1

        self.table = w.Table([w.Column("name", "Name", 236, sortable=True), w.Column("text", "What", under=True),
                              w.Column("size", "Size", 92, "end", sortable=True)],
                             checks=True, expand=True, master=True, on_change=changed)
        self.group = self.table.add_group({"name": "Tools"}, check=True, sort={"size": 3})
        self.a = self.group.add({"name": "pip", "text": "Again", "size": "1 MB"}, check=True, sort={"size": 1})
        self.b = self.group.add({"name": "npm"}, check=False, sort={"size": 2})
        self.trash = self.table.add_group({"name": "Trash"}, check=False, sort={"size": 9})
        self.left = self.table.add_group({"name": "Left alone"})
        settle()  # group and header ticks follow once the rows are in

    def test_a_name_keeps_room_beside_a_tag(self):
        table = w.Table([w.Column("name", "Name"), w.Column("size", "Size", 92, "end")])
        row = table.add({"name": ".cache", "size": "1 MB"}, tag=w.Lock("Needed by the system"))
        self.assertGreaterEqual(row.first.get_size_request()[0], theme.px(90))

    def test_three_states(self):
        self.assertTrue(self.group.check.get_inconsistent())
        self.assertTrue(self.table.master.get_inconsistent())
        self.assertEqual(self.table.picked(), [self.a])
        self.group.activated()
        self.assertEqual(self.table.picked(), [self.a, self.b])
        self.assertTrue(self.group.checked)
        self.group.activated()
        self.assertEqual((self.table.picked(), self.calls), ([], 2))
        self.trash.activated()
        self.assertEqual(self.table.picked(), [self.trash])
        self.trash.set_checked(False)
        self.assertEqual(self.calls, 3)  # code does not call on_change
        self.table.master.set_active(True)
        self.assertEqual(len(self.table.picked()), 3)
        self.assertIsNone(self.left.check)

    def test_filter_ticks_only_what_is_shown(self):
        self.a.set_checked(False)
        self.table.set_filter(lambda row: "npm" in str(row.values["name"]))
        self.group.activated()
        self.assertEqual((self.table.picked(), self.table.shown()), ([self.b], 1))
        self.b.set_checked(False)
        self.table.master.set_active(True)
        self.assertEqual(self.table.picked(), [self.b])

    def test_a_locked_row_does_not_block_the_group(self):
        locked = self.group.add({"name": "locked"}, check=False, enabled=False)
        self.b.set_checked(True)
        self.trash.set_checked(True)
        self.assertTrue(self.group.check.get_inconsistent() and self.table.master.get_inconsistent())
        for part in (self.group.activated, lambda: self.group.check.set_active(True),
                     lambda: self.table.master.set_active(True)):
            for want in (False, True):  # everything a click can change is ticked: the first one clears
                part()
                self.assertEqual((self.a.checked, self.b.checked, locked.checked), (want, want, False))

    def test_a_hidden_row_does_not_block_the_group(self):
        self.b.set_checked(True)
        self.a.set_checked(False)
        self.table.set_filter(lambda row: "npm" in str(row.values["name"]))
        self.group.activated()
        self.assertEqual(self.table.picked(), [])
        self.a.set_checked(True)
        self.table.master.set_active(True)
        self.assertEqual(self.table.picked(), [self.a, self.b])
        self.group.activated()
        self.assertEqual(self.table.picked(), [self.a])  # what is not on screen stays as it was

    def test_a_group_whose_rows_are_gone_is_no_choice(self):
        self.table.remove_row(self.b)
        self.assertTrue(self.group.checked)
        self.table.remove_row(self.a)
        self.assertEqual((self.table.picked(), self.group.checked), ([], False))
        self.assertNotIn(self.group, self.table.choices())
        self.group.activated()
        self.table.master.set_active(True)
        self.assertEqual(self.table.picked(), [self.trash])
        again = self.group.add({"name": "again"}, check=False)
        self.group.activated()
        self.assertIn(again, self.table.picked())

    def test_order_after_a_row_was_removed(self):
        def shown():
            out = []
            while (row := self.table.list.get_row_at_index(len(out))) is not None:
                out.append(row.values["name"])
            return out

        self.trash.add({"name": "old"})
        self.left.add({"name": "kept"})
        self.table.remove_row(self.group)
        new = self.table.add_group({"name": "New"})
        for name in ("n1", "n2", "n3"):
            new.add({"name": name})
        self.table.remove_row(new.items[0])
        new.add({"name": "n4"})
        self.assertEqual(shown(), ["Trash", "old", "Left alone", "kept", "New", "n2", "n3", "n4"])
        self.table.sort_by("name")
        self.table.add({"name": "Last"})
        self.assertEqual(shown(), ["Left alone", "kept", "New", "n2", "n3", "n4", "Trash", "old", "Last"])

    def test_space_ticks_and_enter_opens(self):
        opened = []
        table = w.Table([w.Column("name", "Name")], checks=True, tail=24)
        arrow = w.LineIcon("chevron-right")
        row = table.add({"name": "Folder"}, check=False, on_activate=lambda: opened.append(1), tail=arrow)
        plain = table.add({"name": "Locked"}, on_activate=lambda: opened.append(2))
        window = Gtk.Window(child=table)
        window.present()
        settle(0.2)
        row.grab_focus()
        table._key(None, Gdk.KEY_space, 0, 0)
        self.assertEqual((row.checked, opened), (True, []))
        table.list.emit("row-activated", row)  # a click
        self.assertEqual((row.checked, opened), (False, []))
        table._key(None, Gdk.KEY_Return, 0, 0)
        self.assertEqual((row.checked, opened), (False, [1]))
        button = arrow.get_ancestor(Gtk.Button)
        self.assertTrue(named(button))
        button.emit("clicked")
        table.list.emit("row-activated", plain)
        self.assertEqual(opened, [1, 1, 2])
        window.destroy()

    def test_large_table(self):
        def fill(count):
            table = w.Table([w.Column("name", "Name")], checks=True, master=True)
            group = table.add_group({"name": "All"}, check=True)
            begun = time.monotonic()
            for i in range(count):
                group.add({"name": str(i)}, check=True)
            self.assertEqual(len(table.picked()), count)
            return time.monotonic() - begun

        fill(50)
        few, many = fill(250), fill(2000)
        self.assertLess(many, 25 * few)  # 8 times the rows; it was over 60 times the time

    def test_sorting(self):
        self.table.sort_by("size", True)
        self.assertEqual(self.table.rows, [self.trash, self.group, self.left])
        self.assertEqual(self.group.items, [self.b, self.a])
        self.table._sort_clicked("name")
        self.assertEqual([r.values["name"] for r in self.table.rows], ["Left alone", "Tools", "Trash"])

    def test_narrow_layout(self):
        self.a.fit(True)
        self.assertEqual((self.a.sub.get_text(), self.a.cells["text"].get_visible()), ("Again", False))
        self.a.fit(False)
        self.assertEqual((self.a.sub.get_visible(), self.a.cells["text"].get_visible()), (False, True))

    def test_detail_is_made_when_opened(self):
        made = []
        self.a.set_detail(lambda: made.append(1) or w.detail("What", paths=[("~/x", "1 MB")], more=3))
        self.assertTrue(self.a.can_open() and not made)
        for _ in range(3):
            self.a.toggle()
        self.assertEqual((made, self.a.is_open), ([1], True))

    def test_everything_has_a_spoken_name(self):
        for row in self.table.all_rows():
            self.assertTrue(named(row))
            self.assertTrue(row.check is None or named(row.check))
            self.assertTrue(named(row.chevron))
        for widget in (w.SearchField("Search"), w.button("Keep", name="Keep pip"),
                       *w.Segmented([("a", "A"), ("b", "B")]).buttons.values()):
            self.assertTrue(named(widget))

    def test_clear(self):
        self.table.clear()
        self.assertEqual((self.table.all_rows(), self.table.list.get_row_at_index(0)), ([], None))


    def test_the_second_line_wraps(self):
        """It is where the narrow layout keeps the words of a whole column."""
        self.assertTrue(self.a.sub.get_wrap())
        self.assertEqual(self.a.sub.get_ellipsize(), Pango.EllipsizeMode.NONE)

    def test_a_table_that_was_replaced_is_freed(self):
        page = w.Page("Clean")
        window = Gtk.Window(child=page, default_width=900, default_height=600)
        window.present()
        alive = []
        for _ in range(3):
            table = w.Table([w.Column("name", "Name", 200, sortable=True), w.Column("size", "Size", 80, "end", sortable=True)],
                            checks=True, expand=True, master=True, on_change=lambda: None)
            for name in "ab":
                table.add_group({"name": name}, check=True).add({"name": "x"}, check=True)
            ledger = Ledger(("Area", "Found", ""), noun="area")
            for body in (table, ledger):
                page.set_body(body, pin=body)
                settle(0.05)
                alive.append(weakref.ref(body))
            ledger.begin(["One"])
        page.set_body(w.text("other"))
        del table, ledger, body
        settle(0.3)
        gc.collect()
        window.destroy()
        self.assertEqual([r for r in alive if r() is not None], [])


class Ledgers(unittest.TestCase):
    def test_a_run(self):
        seen = []
        ledger = Ledger(on_progress=lambda done, total: seen.append((done, total)))
        ledger.begin(["A", "B", "C"])
        self.assertEqual([r.values["size"] for r in ledger.rows.values()], ["Waiting"] * 3)
        ledger.start("A")
        ledger.say("Checking pip")
        ledger.found("1 MB")
        ledger.start("B")  # A is finished by this
        self.assertEqual((ledger.state["A"], ledger.rows["A"].values["size"]), ("done", "1 MB"))
        ledger.finish("B")
        self.assertEqual(ledger.rows["B"].values["text"], "Nothing found")
        self.assertEqual(ledger.caption.get_text(), "2 of 3 areas checked")
        ledger.start("C")
        ledger.fail("Permission denied")
        self.assertEqual(ledger.caption.get_text(), "2 of 3 areas checked")
        self.assertEqual((ledger.rows["C"].mark.kind, ledger.rows["C"].values["text"]), ("cross", "Permission denied"))
        self.assertEqual(seen[-1], (2, 3))

    def test_stopped_and_unplanned(self):
        ledger = Ledger()
        ledger.begin(["A", "B"])
        ledger.start("A")
        ledger.start("Extra")
        self.assertEqual((ledger.total, ledger.done), (3, 1))
        ledger.stop()
        self.assertEqual(ledger.rows["B"].values["size"], "Not checked")
        self.assertEqual(ledger.rows["Extra"].mark.kind, "dash")

    def test_unknown_number_has_no_bar(self):
        ledger = Ledger()
        ledger.begin(None)
        ledger.start("A")
        ledger.start("Developer tools")
        self.assertFalse(ledger.bar.get_visible())
        self.assertEqual(ledger.caption.get_text(), "Checking Developer tools, 1 area done")

    def test_bar_never_goes_back(self):
        bar = SegmentBar()
        bar.reset(4)
        bar.set(2.5)
        bar.set(1)
        self.assertEqual(bar.value, 2.5)
        bar.set(99)
        self.assertEqual(bar.value, 4)

    def test_receipt(self):
        again = []
        receipt = Receipt()
        receipt.add("A", "5 items removed", "4 GB")
        row = receipt.add("B", "Firefox is open", state="skipped", retry=lambda: again.append(1))
        row.tag.emit("clicked")
        self.assertEqual((row.mark.kind, again), ("dash", [1]))
        self.assertTrue(receipt.total("5 items removed", "4 GB").ruled)


class Windows(unittest.TestCase):
    def test_enter_never_removes(self):
        said = []
        dlg = w.ConfirmDialog(None, "Permanently remove 1 GB?", "Gone for good.", "Remove 1 GB",
                              lambda: said.append(1), items=[("x", "1 GB")], password=True)
        self.assertIs(dlg.get_default_widget(), dlg.cancel_button)
        self.assertIs(dlg.get_focus(), dlg.cancel_button)
        self.assertTrue(w._not_enter(None, Gdk.KEY_Return, 0, 0) and not w._not_enter(None, Gdk.KEY_space, 0, 0))
        self.assertTrue(dlg.action_button.has_css_class("vole-destructive"))
        dlg.cancel_button.emit("clicked")
        self.assertEqual(said, [])
        dlg = util.confirm(None, "Move to Trash?", "It can be restored.", "Move to Trash", lambda: said.append(2),
                           destructive=False)
        dlg.action_button.emit("clicked")
        settle()
        self.assertEqual(said, [2])

    def test_closed_windows_are_freed(self):
        alive = []

        def one():
            holder = {}
            holder["dlg"] = util.confirm(None, "Q?", "Text", "Do", lambda: holder.get("dlg"))
            log = util.text_window(None, "Log", "line\n" * 50)
            log.present()
            alive.extend(weakref.ref(x) for x in (holder["dlg"], log))
            settle(0.05)
            holder.pop("dlg").close()
            log.close()

        for _ in range(3):
            one()
        settle(0.5)
        gc.collect()
        settle(0.1)
        gc.collect()
        self.assertEqual([r for r in alive if r() is not None], [])

    def test_page(self):
        page = w.Page("Clean")
        a, b = w.button("Scan"), w.button("Go", "primary")
        page.set_buttons(a, None, b)
        self.assertIs(page.buttons.get_last_child(), b)
        page.set_buttons()
        self.assertFalse(page.buttons.get_visible())
        table = w.Table([w.Column("name", "Name")])
        page.set_body(table, pin=table)
        self.assertTrue(table.header.is_ancestor(page.pinned))
        page.set_body(w.text("other"))
        self.assertIsNone(table.get_parent())
        page.set_status("Free now 1 GB")
        page.set_stamp("Scanned", time.time() - 61)
        self.assertEqual(page.status_right.get_text(), "Scanned 1 minute ago")


class Fitting(unittest.TestCase):
    """At 200% text in the smallest window nothing is cut off at the right."""

    def test_pages_fit(self):
        import gallery

        settings = Gtk.Settings.get_default()
        font = settings.get_property("gtk-font-name")
        crumbs = Gtk.Box()
        for name in ["Home disk", *["A folder with a long name"] * 7]:
            crumbs.append(w.button(name, "quiet"))
        deep = w.Page("Analyze")
        deep.set_tools(crumbs, w.Segmented([("list", "List"), ("map", "Map")]))
        try:
            settings.set_property("gtk-font-name", "Ubuntu 22")
            for name, make in [*gallery.SHOTS.items(), ("deep", lambda: deep)]:
                window = Gtk.Window(child=make(), default_width=700 - 48, default_height=500)
                window.present()
                settle(0.3)
                page = window.get_child()
                self.assertGreater(page.sensor.size[0], 0)
                for part in (page.top_holder, page.content):
                    self.assertLessEqual(part.measure(w.H, -1)[0], page.sensor.size[0], f"{name}: {part}")
                window.destroy()
        finally:
            settings.set_property("gtk-font-name", font)

    def test_status_line_uses_two_lines_only_when_needed(self):
        page = w.Page("Clean")
        page.set_status("Projects changed in the last 7 days start unticked", "Scanned 12 minutes ago")
        for width, along in ((900, w.H), (300, w.V), (900, w.H)):
            page.sensor.size = (width, 700)
            page.fit()
            self.assertEqual(page.status_box.get_orientation(), along)
        self.assertTrue(page.status_left.get_wrap())
        # Its words must not make the window higher than the user has it.
        page.set_status("Projects changed in the last 7 days start unticked. " * 5, "Scanned 12 minutes ago")
        page.set_body(*(w.text("row") for _ in range(60)))
        window = Gtk.Window(child=page, default_width=700 - 48, default_height=500)
        window.present()
        settle(0.3)
        y = page.foot.translate_coordinates(window, 0, 0)[1]
        self.assertEqual((window.get_height(), y + page.foot.get_height()), (500, 500))
        window.destroy()

    def test_tool_row_uses_two_lines_only_when_needed(self):
        page = w.Page("Apps")
        search = w.SearchField("Search 84 apps")
        page.set_tools(w.Segmented([("a", "Installed"), ("b", "Startup")]), search)
        self.assertAlmostEqual(search.measure(w.H, -1)[1], theme.px(232), delta=30)
        for width, along in ((800, w.H), (300, w.V), (800, w.H)):
            page.sensor.size = (width, 700)
            page.fit()
            self.assertEqual(page.tools.get_orientation(), along)


class FakeEngine(Engine):
    """An engine folder whose `vole` is a script of ours."""

    def __init__(self, body: str):
        self.folder = tempfile.TemporaryDirectory()  # goes when the engine goes
        root = Path(self.folder.name)
        (root / "bin").mkdir()
        (root / "VERSION").write_text("2.0.0\n")
        (root / "CODENAME").write_text("Birch\n")
        for name in ("vole", "bin/status-go", "bin/analyze-go"):
            (root / name).write_text("#!/bin/bash\n" + body)
            (root / name).chmod(0o755)
        super().__init__(root)


class Bridge(unittest.TestCase):
    def run_stream(self, engine, **kw):
        got = {"records": [], "text": [], "rc": []}
        job = engine.stream(["clean"], got["records"].append, got["text"].append, got["rc"].append, **kw)
        return job, got

    def test_records_keep_their_bytes(self):
        engine = FakeEngine("printf 'path\\tcaf\\xe9\\n' >&\"$3\"\n")
        _job, got = self.run_stream(engine)
        self.assertTrue(until(lambda: got["rc"]))
        self.assertEqual(os.fsencode(got["records"][0][1]), b"caf\xe9")

    def stopped(self, body, seconds):
        engine = FakeEngine(body)
        job, got = self.run_stream(engine)
        self.assertTrue(until(lambda: "ready" in got["text"]))
        begun = time.monotonic()
        job.cancel()
        self.assertTrue(until(lambda: got["rc"], seconds), "still running")
        return got, time.monotonic() - begun

    def test_stop_reaches_a_child_of_timeout(self):
        got, took = self.stopped("trap 'echo bye; exit 130' INT TERM\necho ready\ntimeout 20 sleep 20\necho more\n", 5)
        self.assertEqual((got["rc"], "bye" in got["text"], "more" in got["text"]), ([130], True, False))
        self.assertLess(took, 2)

    def test_stop_insists_when_sigint_is_ignored(self):
        got, took = self.stopped("trap '' INT\ntrap 'exit 130' TERM\necho ready\nsleep 20\n", 8)
        self.assertEqual(got["rc"], [130])
        self.assertGreater(took, 2)

    def test_stop_ends_a_move_to_the_trash(self):
        engine = FakeEngine("shift 2\nfor f; do rm \"$f\"; printf 'ok\\t%s\\n' \"$f\"; sleep 0.4; done\n")
        paths = [str(engine.root / f"item{i}") for i in range(20)]
        for path in paths:
            Path(path).touch()
        told = []
        job = engine.trash(paths, lambda *answer: told.append(answer))
        self.assertTrue(until(lambda: not os.path.exists(paths[1])))
        self.assertTrue(engine.cancel_all(), "leaving the app stops it")
        self.assertTrue(until(lambda: told, 5))
        moved, _errors = told[0]
        self.assertFalse(job.running())
        self.assertEqual(moved, [p for p in paths if not os.path.exists(p)])
        settle(0.6)
        self.assertTrue(all(map(os.path.exists, paths[5:])))

    def test_engine_that_cannot_start(self):
        engine = FakeEngine("")
        os.unlink(engine.script)
        os.unlink(engine.helper("status-go"))
        before = len(os.listdir("/proc/self/fd"))
        for _ in range(3):
            job, got = self.run_stream(engine)
            self.assertIsInstance(job, DeadJob)
            self.assertTrue(until(lambda: got["rc"]))
        self.assertEqual((got["rc"], len(os.listdir("/proc/self/fd"))), ([127], before))
        self.assertIn("Could not start", got["text"][0])
        ended = []
        engine.watch_status(lambda s: None, on_done=ended.append)
        engine.fetch(["x"], lambda result, error: ended.append(str(error)))
        self.assertTrue(until(lambda: len(ended) == 2))

    def test_status_that_dies_says_so(self):
        engine = FakeEngine("echo '{\"a\": 1}'\nexit 3\n")
        seen, ended = [], []
        engine.watch_status(seen.append, on_done=ended.append)
        self.assertTrue(until(lambda: ended))
        self.assertEqual((seen, ended), ([{"a": 1}], [3]))
        engine = FakeEngine("echo '{}'\nsleep 20\n")
        job = engine.watch_status(seen.append, on_done=ended.append)
        until(lambda: len(seen) == 2)
        job.cancel()
        until(lambda: not job.running(), 5)
        settle()
        self.assertEqual(ended, [3])  # stopped on purpose: nothing to report

    def test_fetch(self):
        got = []
        engine = FakeEngine('echo "[1, 2]"')
        engine.fetch(["x"], lambda result, error: got.append((result, error)))
        self.assertTrue(until(lambda: got))
        self.assertEqual(got, [([1, 2], None)])
        engine = FakeEngine("echo 'no such folder' >&2; exit 1")
        engine.fetch(["x"], lambda r, e: got.append(str(e)))
        self.assertTrue(until(lambda: len(got) == 2))
        self.assertEqual(got[1], "no such folder")
        engine = FakeEngine("echo ready; sleep 20")
        job = engine.fetch(["x"], lambda r, e: got.append(str(e)))
        settle(0.3)
        job.cancel()
        self.assertTrue(until(lambda: len(got) == 3, 5))
        self.assertEqual((got[2], engine.cancel_all()), ("Stopped.", False))

    def test_versions(self):
        engine = FakeEngine("echo 'Vole version 2.0.0 (Birch)'; echo 'Engine: based on Mole CLI 0.10.0 for Linux'")
        (engine.root / "VERSION").write_text("2.0.1\n")
        self.assertEqual((engine.version(), engine.installed_version(), engine.codename(), engine.based_on()),
                         ("2.0.0", "2.0.1", "Birch", "Mole CLI 0.10.0 for Linux"))

    def test_terminals(self):
        folder = tempfile.TemporaryDirectory()
        path = Path(folder.name)
        (path / "gnome-terminal").write_text('#!/bin/bash\n[[ "$*" == *" -- bash -c "* ]] || exit 1\nexit 1\n')
        # Runs what follows -e and, as real ones do, passes its status on.
        (path / "xterm").write_text('#!/bin/bash\nwhile [[ "$1" != -e ]]; do shift; done\nshift\n"$@"\n')
        for name in ("gnome-terminal", "xterm"):
            (path / name).chmod(0o755)
        old = {k: os.environ.get(k) for k in ("PATH", "TERMINAL")}
        os.environ.update(PATH=f"{path}:/w/none", TERMINAL="gnome-terminal")
        try:
            engine = FakeEngine(f'echo "$*" >> {path}/ran\nexit 1\n')
            cmds = engine.terminal_commands(["uninstall", "--", "x y"], "Uninstall")
            self.assertEqual([os.path.basename(c[0]) for c in cmds], ["gnome-terminal", "xterm"])
            self.assertEqual(cmds[0][1:5], ["--wait", "--title=Uninstall", "--", "bash"])
            self.assertIn("'x y'", cmds[0][-1])
            # A third one after it: the command failed at once, but it ran, so
            # it must not run again there.
            (path / "last").write_text((path / "xterm").read_text())
            (path / "last").chmod(0o755)
            engine.TERMINALS = {**{n: engine.TERMINALS[n] for n in ("gnome-terminal", "xterm")}, "last": ["-e"]}
            os.environ["PATH"] += ":" + (old["PATH"] or "")
            opened = []
            self.assertTrue(engine.run_in_terminal(["x"], "T", opened.append))
            self.assertTrue(until(lambda: opened))
            settle(0.3)
            self.assertEqual((opened, (path / "ran").read_text()), ([True], "x\n"))
            # One that starts it late, in a process of its own, still runs it once.
            (path / "gnome-terminal").write_text('#!/bin/bash\n(sleep 0.5; "${@: -3}") &> /dev/null &\n')
            engine.run_in_terminal(["late"], "T", opened.append)
            self.assertTrue(until(lambda: len(opened) == 2))
            settle(0.8)
            self.assertEqual((opened[1], (path / "ran").read_text()), (True, "x\nlate\n"))
            # None opens: nothing has run and no token is left.
            (path / "gnome-terminal").write_text("#!/bin/bash\nexit 1\n")
            engine.TERMINALS = {"gnome-terminal": ["--"]}
            engine.run_in_terminal(["never"], "T", opened.append)
            self.assertTrue(until(lambda: len(opened) == 3))
            self.assertEqual((opened[2], (path / "ran").read_text()), (False, "x\nlate\n"))
            self.assertEqual(list(Path(tempfile.gettempdir()).glob("vole-terminal-*")), [])
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


class Askpass(unittest.TestCase):
    def test_second_question_of_one_sudo_is_noticed(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "vole-asked-999999999-1").touch()
            os.environ["XDG_RUNTIME_DIR"] = folder
            try:
                self.assertEqual((askpass._asked_before(), askpass._asked_before()), (False, True))
            finally:
                del os.environ["XDG_RUNTIME_DIR"]
            left = list(Path(folder).iterdir())
            self.assertEqual(len(left), 1)  # the one of a sudo long gone was removed
            self.assertEqual((left[0].stat().st_mode & 0o777, left[0].stat().st_size), (0o600, 0))

    def test_stop_ends_the_run_that_asked(self):
        code = f"import sys; sys.path.insert(0, {str(GUI)!r}); from volegui import askpass; askpass._stop_run()"
        script = f"trap 'exit 130' INT\n{sys.executable} -c \"$1\" 2> /dev/null\necho carried on"
        run = subprocess.run(["bash", "-c", script, "_", code], start_new_session=True, capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout), (130, ""))


class Command(unittest.TestCase):
    def vole(self, *args, **env):
        return subprocess.run([sys.executable, "-m", "volegui", *args], cwd=GUI, capture_output=True, text=True,
                              env={**os.environ, **env}, timeout=30)

    def test_help_and_mistakes(self):
        out = self.vole("--help")
        self.assertEqual(out.returncode, 0)
        self.assertIn("vole gui [", out.stdout)
        self.assertNotIn("__main__", out.stdout)
        out = self.vole("--page", "nonsense")
        self.assertEqual(out.returncode, 2)
        self.assertIn("no page called nonsense", out.stderr)

    def test_nohup(self):
        """Started with SIGHUP ignored, it goes on when its terminal closes."""
        code = ("import os, signal, sys; from volegui.app import VoleApp; from gi.repository import GLib; app = VoleApp()\n"
                "GLib.timeout_add(800, lambda: os.kill(os.getpid(), signal.SIGHUP))\n"
                "GLib.timeout_add(2000, lambda: (print('still here', flush=True), app.window.leave())[1])\n"
                "app.run(['test'])")
        for ignored, said in ((signal.SIG_IGN, "still here\n"), (signal.SIG_DFL, "")):
            out = subprocess.run([sys.executable, "-c", code], cwd=GUI, capture_output=True, text=True, timeout=30,
                                 restore_signals=False, preexec_fn=lambda how=ignored: signal.signal(signal.SIGHUP, how))
            self.assertEqual(out.stdout, said, out.stderr)

    def test_no_display(self):
        out = self.vole(DISPLAY="", WAYLAND_DISPLAY="")
        self.assertEqual(out.returncode, 1)
        self.assertIn("needs a graphical desktop", out.stderr)
        self.assertNotIn("Traceback", out.stderr)


class Window(unittest.TestCase):
    """One application, driven from the outside: started, looked at, told to
    quit while something is being removed."""

    def test_window(self):
        from volegui import history

        broken, history.HistoryPage = history.HistoryPage, None
        app = VoleApp()
        found = {}

        def look():
            win = app.window
            found["nav"] = list(win.nav)
            found["named"] = all(named(r) for r in win.nav.values()) and named(win.menu_button)
            found["broken"] = win.pages["history"].headline.get_text()
            page = win.pages["clean"]
            page.set_nav("3.21 GB")
            page.set_working("5 of 11")
            here = win.nav["clean"].note.get_text()
            win.show_page("build-output")
            found["notes"] = (here, win.nav["clean"].note.get_text())
            win.show_page("prefs")
            found["title"] = win.title_label.get_text()
            app.activate_action("shortcuts", None)
            # Something is being removed: Ctrl+Q asks first, then stops it.
            fake = FakeEngine("trap 'echo done > \"$0.stopped\"; exit 130' INT\nsleep 20\n")
            app.engine.script, found["mark"] = fake.script, Path(fake.script + ".stopped")
            job = app.engine.stream(["clean"], None, None, None)
            found["job"], found["fake"] = job, fake
            page.danger = lambda: "removing files" if job.running() else ""
            before = set(Gtk.Window.list_toplevels())
            app.activate_action("quit", None)
            app.activate_action("quit", None)  # asked again: the same question, not a second one
            asked = [t for t in Gtk.Window.list_toplevels() if t not in before]
            found["asked"] = (win.get_visible(), job.running(), [t.get_title() for t in asked])
            GLib.timeout_add(400, lambda: (asked[0].action_button.emit("clicked"), False)[1])
            return False

        app.connect_after("activate", lambda *_: GLib.timeout_add(300, look))
        limit = GLib.timeout_add_seconds(30, lambda: app.quit())
        try:
            rc = app.run(["test"])
        finally:
            history.HistoryPage = broken
        GLib.source_remove(limit)
        self.assertEqual(rc, 0)
        self.assertEqual(found["nav"], ["clean", "apps", "purge", "status", "analyze", "optimize", "history"])
        self.assertTrue(found["named"])
        self.assertEqual(found["broken"], "History could not be opened")
        self.assertEqual(found["notes"], ("3.21 GB", "5 of 11"))
        self.assertEqual(found["title"], "Preferences")
        self.assertEqual(found["asked"], (True, True, ["Stop and quit?"]))
        self.assertFalse(found["job"].running())
        self.assertTrue(found["mark"].exists(), "the run was not left the time to clean up")


class Again(unittest.TestCase):
    """Started again, as a second launch does it."""

    def drive(self, look):
        app = VoleApp()
        failed = []

        def step():
            try:
                look(app)
            except Exception as e:  # noqa: BLE001 - told below, outside the main loop
                failed.append(e)
                app.quit()
            return False

        def once(*_):
            app.disconnect(first)
            GLib.timeout_add(300, step)

        first = app.connect_after("activate", once)
        limit = GLib.timeout_add_seconds(30, lambda: app.quit())
        self.assertEqual(app.run(["test"]), 0)
        GLib.source_remove(limit)
        if failed:
            raise failed[0]

    def test_while_a_stopped_run_ends(self):
        found = {}

        def look(app):
            fake = FakeEngine("trap 'sleep 1.5; exit 130' INT\necho ready\nsleep 20\n")
            app.engine.script, found["fake"] = fake.script, fake
            old, ready = app.window, []
            job = app.engine.stream(["clean"], None, ready.append, None)

            def close():
                if "ready" not in ready:
                    return True
                old.close()
                GLib.timeout_add(500, reopen)
                return False

            def reopen():
                found["job"] = (job.running(), app.window)
                app._told_to_stop()  # already leaving: nothing more to do
                app._keep_awake(app.lookup_action("keep-awake"), GLib.Variant.new_boolean(True))
                app.activate()
                new = app.window
                found["new"] = new is not None and new is not old
                GLib.timeout_add(2000, lambda: (found.update(kept=new.get_mapped(), ended=not job.running()),
                                                new.close(), False)[2])
                return False

            GLib.timeout_add(20, close)

        self.drive(look)
        self.assertEqual(found.get("job"), (True, None))
        self.assertTrue(found["new"] and found["kept"] and found["ended"], found)

    def test_after_an_update(self):
        found = []

        def look(app):
            app.engine.installed_version = lambda: "9.9.9"
            before = set(Gtk.Window.list_toplevels())
            for page in app.window.pages.values():
                page.set_working("")
            app.activate()
            app.activate()
            asked = [t for t in Gtk.Window.list_toplevels() if t not in before]
            found.append([t.get_title() for t in asked])
            asked[0].close()
            app.activate()  # "Later" was the answer to that launch only
            found.append(len([t for t in Gtk.Window.list_toplevels() if t not in before and t.get_visible()]))
            app.window.leave()

        self.drive(look)
        self.assertEqual(found, [["Vole was updated to 9.9.9"], 1])


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    warnings.simplefilter("ignore", ResourceWarning)  # throwaway folders end with their engine
    unittest.main(argv=[sys.argv[0], *sys.argv[2:]], warnings="ignore")
