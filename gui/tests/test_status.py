#!/usr/bin/python3
"""Checks of the Status page with made-up readings.
Run: RUN=test_status.py gui/tests/run-gallery.sh <any-dir>

The processes that are ended are `sleep`s started here.
"""

import copy
import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("refusing to run: HOME is not run-gallery.sh's throwaway folder")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from volegui import status as st, theme  # noqa: E402
from volegui.engine import DeadJob  # noqa: E402

Adw.init()
theme.install()
GB = 1_000_000_000
NBSP = "\u00a0"
FINE = {
    "cpu": {"usage": 10, "logical_cpu": 4, "core_count": 2, "per_core": [1, 2, 3, 4]},
    "memory": {"used": 4 * 2**30, "total": 16 * 2**30, "available": 12 * 2**30, "used_percent": 25},
    "disks": [{"mount": "/", "device": "/dev/a", "fstype": "ext4", "used": 100 * GB, "total": 500 * GB,
               "available": 375 * GB, "used_percent": 21}],
}


def reading(**changes):
    return {**copy.deepcopy(FINE), **changes}


def disk(used, available, total=500, mount="/", **more):
    return {"mount": mount, "used": used * GB, "total": total * GB, "available": available * GB,
            "used_percent": 100 * used / (used + available), **more}


def app(name, cpu, pid, **more):
    """A process that belongs to no desktop app, as the engine reports it."""
    return {"name": name, "kind": "process", "cpu": cpu, "pid": pid, "processes": 1, "memory_bytes": 2**20, **more}


def desktop(name, cpu, *pids, **more):
    """A desktop app: pids and an id, never a pid (cmd/status/metrics_apps.go)."""
    return {"name": name, "kind": "app", "id": f"org.test.{name}", "cpu": cpu, "pids": list(pids),
            "processes": len(pids), "memory_bytes": 2**20, **more}


def ended(pid, seconds=5):
    for _ in range(int(seconds * 20)):
        if st.process_stat(pid) is None:
            return True
        settle(0.05)
    return False


class Feed:
    """Stands in for the engine and the application."""

    def __init__(self):
        self.started, self.cancelled, self.pages, self.engine = 0, 0, [], self
        self.show_page = self.pages.append

    def watch_status(self, on_snapshot, interval=2, on_done=None):
        self.started += 1
        self.done = on_done
        job = DeadJob()
        job.running = lambda: not job.cancelled

        def cancel():
            job.cancelled = True
            self.cancelled += 1
        job.cancel = cancel
        return job


def settle(seconds=0.1):
    done = []
    GLib.timeout_add(int(seconds * 1000), lambda: (done.append(1), False)[1])
    while not done:
        GLib.MainContext.default().iteration(True)


class Rules(unittest.TestCase):
    def test_free_space_is_what_the_user_can_write(self):
        self.assertEqual(st.free_bytes(disk(431, 0)), 0)
        old = {"used": 90 * GB, "total": 110 * GB, "used_percent": 90}
        self.assertAlmostEqual(st.free_bytes(old) / GB, 10)

    def test_when_a_disk_is_low(self):
        self.assertTrue(st.is_low(disk(431, 26)))
        self.assertFalse(st.is_low(disk(1800, 200, 2000)), "90% used, but much is free")
        self.assertFalse(st.is_low(disk(20, 5)), "little is free, but it is a small disk")
        self.assertFalse(st.is_low(disk(60, 1, external=True)))
        # The line on the bar is where that begins.
        for size in (100, 300, 457, 4000):
            at = st.warn_at(disk(size, 0))
            self.assertTrue(st.is_low(disk(size * at + 0.01, size * (1 - at) - 0.01)), size)
            self.assertFalse(st.is_low(disk(size * at - 0.01, size * (1 - at) + 0.01)), size)
        self.assertIsNone(st.warn_at(disk(1, 1, external=True)))

    def test_names_of_disks(self):
        mounts = [{"mount": "/"}, {"mount": "/home"}, {"mount": "/mnt/data"}]
        self.assertEqual(st.home_mount(mounts, "/home/me"), "/home")
        self.assertEqual(st.home_mount(mounts[:1], "/home/me"), "/")
        self.assertEqual(st.home_mount([{"mount": "/ho"}], "/home/me"), "")
        self.assertEqual([st.disk_name(m, "/home") for m in ("/", "/home", "/mnt/data")],
                         ["System disk", "Home disk", "data"])
        self.assertEqual(st.disk_name("/", "/"), "Home disk")

    def test_a_tunnel_is_not_counted_twice(self):
        nets = [{"rx_rate_mbs": 10, "tx_rate_mbs": 1}, {"rx_rate_mbs": 10.4, "tx_rate_mbs": 1.1}]
        self.assertEqual(st.network_now({"network": nets, "network_history": {"rx_history": [3, 10], "tx_history": [1]}}),
                         (10, 1))
        self.assertAlmostEqual(st.network_now({"network": nets})[0], 20.4)

    def test_lines_the_user_is_at_keep_their_app(self):
        a, b, c = app("a", 1, 11), app("b", 9, 12), app("c", 5, 13)
        order = [b, c, a]
        self.assertEqual(st.arrange([11, 12, None], order, set()), [b, c, a])
        self.assertEqual(st.arrange([11, 12, None], order, {0}), [a, b, c])
        self.assertEqual(st.arrange([99, 12, None], order, {0}), [st.GONE, b, c])
        self.assertEqual(st.arrange([None, None], [a], {0}), [a, None])

    def test_figures_out_of_range_are_not_called_normal(self):
        def said(**changes):
            return st.StatusPage._in_range(reading(**changes))

        self.assertEqual(said(cpu={"usage": 100}), "Storage and memory are in the normal range.")
        self.assertEqual(said(memory={"pressure": "warn"}), "Storage and the processor are in the normal range.")
        stick = disk(500, 0, mount="/media/me/Stick", external=True)
        self.assertEqual(said(disks=[*FINE["disks"], stick]), "Memory and the processor are in the normal range.")
        self.assertEqual(said(cpu={"usage": 100}, disks=[stick]), "Memory is in the normal range.")
        self.assertEqual(said(cpu={"usage": 100}, disks=[], memory={}), "")

    def test_what_belongs_to_vole(self):
        child = subprocess.Popen(["sh", "-c", "sleep 30 & echo $!; wait"], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (child.kill(), child.stdout.close(), child.wait()))
        grandchild = int(child.stdout.readline())
        self.addCleanup(os.kill, grandchild, signal.SIGKILL)
        self.assertEqual([st.is_ours(p) for p in (os.getpid(), child.pid, grandchild, os.getppid(), 1)],
                         [True, True, True, False, False])

    def test_words(self):
        self.assertEqual([st.hours(t) for t in ("1:20", "3:00", "0:25", "")],
                         [f"1{NBSP}h 20{NBSP}min", f"3{NBSP}h", f"25{NBSP}min", ""])
        self.assertEqual((st.span("5m0s"), st.span("1h0m0s"), st.span("30s")), ("5 minutes", "60 minutes", "30 seconds"))
        self.assertEqual([st.percent(v) for v in (0, 0.4, 15.4)], ["0%", "<1%", "15%"])
        self.assertEqual(st.machine({"hardware": {"os_version": "Arch Linux, kernel 6.12", "cpu_model":
                                                  "Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz"}, "uptime_seconds": 90000}),
                         "Arch Linux, Intel Core i5-8250U, on for 1 day")


class Shown(unittest.TestCase):
    def setUp(self):
        self.feed = Feed()
        self.page = st.StatusPage(self.feed)
        self.page._home = "/home/me"
        self.window = Gtk.Window(child=self.page, default_width=900, default_height=900)
        self.window.present()
        self.page.on_shown()
        self.addCleanup(self.window.destroy)

    def cells(self, key):
        row = self.page.rows[key]
        return row.values["now"], row.values["what"], row.values.get("use") or None

    def facts(self, key):
        return {k: v.get_text() for k, v in self.page.facts[key].lines if isinstance(v, Gtk.Label)}

    def apps(self):
        return [r.values["name"] for r in self.page.apps_table.rows if r.get_visible()]

    def sleeper(self) -> int:
        """A process that is not a child of this one: Vole leaves its own alone."""
        pid = int(subprocess.run(["sh", "-c", "sleep 30 > /dev/null & echo $!"], stdout=subprocess.PIPE,
                                 text=True, check=True).stdout)

        def end():
            if st.process_start(pid) is not None:
                os.kill(pid, signal.SIGKILL)
        self.addCleanup(end)
        return pid

    def ask(self, row):
        before = set(Gtk.Window.list_toplevels())
        row.end.emit("clicked")
        dialog, = [t for t in Gtk.Window.list_toplevels() if t not in before]
        return dialog

    def test_nothing_wrong(self):
        self.assertEqual(self.page.headline.get_text(), "Reading…")
        self.page.update(reading())
        self.assertEqual(self.page.headline.get_text(), "No problems found")
        self.assertEqual(self.page.line.get_text(), "Storage, memory and the processor are in the normal range.")
        self.assertFalse(self.page.fix_btn.get_visible() or self.page.notice_box.get_visible() or self.page.nav[1])
        self.assertEqual(self.cells("disk /")[:2], (f"375{NBSP}GB", f"free of 500{NBSP}GB"))
        self.assertEqual(self.cells("memory")[:2], (f"12.0{NBSP}GB", f"available of 16.0{NBSP}GB"))
        self.assertNotIn("down", self.page.rows, "no network was reported")

    def test_problem_and_its_fix(self):
        self.page.update(reading(disks=[disk(431, 26.4, 480)]))
        self.assertEqual((self.page.headline.get_text(), self.page.line.get_text()), (
            "Storage is low", f"26.4{NBSP}GB is free on the home disk. Cleaning may free some space."))
        self.assertFalse(self.page.notice_box.get_visible())
        self.assertEqual(self.page.nav, ("", True))
        self.page.fix_btn.emit("clicked")
        self.assertEqual(self.feed.pages, ["clean"])
        # A second one gets the notice; a third makes it count them.
        full = {**FINE["memory"], "available": 2**30, "used_percent": 94}
        self.page.update(reading(disks=[disk(431, 26.4, 480)], memory=full))
        self.assertIn("Memory is nearly full.", self.page.notice_box.get_first_child().label.get_text())
        self.page.update(reading(disks=[disk(431, 26.4, 480)], memory=full, restart_reason="reboot required by updates"))
        self.assertIn("2 more things need attention.", self.page.notice_box.get_first_child().label.get_text())
        # Only what is still true later stays marked in the sidebar.
        self.page.update(reading(memory=full))
        self.page.on_hidden()
        self.assertEqual((self.page.nav[1], self.feed.cancelled), (False, 1))

    def test_a_moment_of_work_is_no_problem(self):
        busy = reading(cpu={**FINE["cpu"], "usage": 99}, top_apps=[app("cc", 200, 0)])
        for _ in range(st.BUSY_FOR - 1):
            self.page.update(busy)
        self.assertEqual(self.page.headline.get_text(), "No problems found")
        self.page.update(busy)
        self.assertEqual(self.page.headline.get_text(), "The processor is busy")
        self.assertIn("cc uses the most, 50%", self.page.line.get_text())  # 200% of one thread, of four

    def test_unknown_is_not_minus_one(self):
        self.page.update(reading(gpu=[{"name": "Card", "usage": -1}, {"name": "Other", "usage": 7}], peripherals=[
            {"name": "Mouse", "percent": -1, "level": "low"}, {"name": "Pen", "percent": -1}]))
        self.assertEqual(self.cells("gpu 0"), ("", "Use not reported", None))
        self.assertEqual(self.facts("gpu 0")["Card"], "Card")
        self.assertEqual(self.cells("gpu 1")[0], "7%")
        self.assertEqual((self.cells("device 0")[0], self.page.states["device 0"][0]), ("", "Low"))
        self.assertEqual(self.cells("device 1")[1], "Battery not reported")
        self.assertEqual(self.page.headline.get_text(), "Mouse has a low battery")
        self.page.update(reading(gpu=[{"name": "Card", "usage": 3}, {"name": "Other", "usage": -1}]))
        self.assertIsInstance(self.cells("gpu 0")[2], st.Sparkline)
        self.assertEqual(self.cells("gpu 1")[1:], ("Use not reported", None))

    def test_one_of_something(self):
        self.page.update(reading(procs=9, zombie_count=1, thermal={"cpu_temp": 50, "fan_speed": 900, "fan_count": 1}))
        self.assertEqual(self.facts("cpu")["Processes"], "9, 1 zombie process")
        self.assertEqual(self.facts("heat")["Fans"], "900 RPM, 1 fan")
        self.page.update(reading(procs=9, zombie_count=2))
        self.assertEqual(self.facts("cpu")["Processes"], "9, 2 zombie processes")

    def test_a_trash_that_was_not_measured_is_not_empty(self):
        for size, approx, words in ((0, False, "Empty"), (0, True, "Not measured"), (GB, True, f"About 1.00{NBSP}GB")):
            self.page.update(reading(trash_size=size, trash_approx=approx))
            self.assertEqual(self.facts("disk /")["Trash"], words)

    def test_a_name_stands_on_the_line_of_its_value(self):
        self.page.update(reading(disks=[disk(100, 375, device="/dev/" + "long name " * 30)]))
        self.page.rows["disk /"].set_open(True)
        settle(0.4)
        for name, value in self.page.facts["disk /"].lines:
            box = value.get_parent()
            tops = [label.translate_coordinates(box, *label.get_layout_offsets())[1] + label.get_layout().get_baseline()
                    / 1024 for label in (box.get_first_child(), value)]
            self.assertAlmostEqual(*tops, delta=0.51, msg=name)
        self.assertGreater(value.get_parent().get_parent().get_height(), 26 * len(self.page.facts["disk /"].lines))

    def test_a_device_has_its_whole_name(self):
        self.page.update(reading(peripherals=[{"name": "MX Master 3", "percent": -1, "level": "low"}]))
        settle(0.3)
        label = next(r for r in self.page.rows.values() if "MX Master" in str(r.values["name"])).labels["name"]
        self.assertFalse(label.get_layout().is_ellipsized())

    def test_open_rows_stay_open(self):
        self.page.update(reading(trash_size=GB))
        self.page.rows["disk /"].set_open(True)
        self.page.update(reading(trash_size=2 * GB))
        self.assertEqual(self.facts("disk /")["Trash"], f"2.00{NBSP}GB")
        row = self.page.rows["disk /"]
        # A drive is plugged in: a row is added, and the others stay as they are.
        net = {"network": [{"name": "eth0", "ip": "10.0.0.2"}]}
        plugged = reading(disks=[*FINE["disks"], disk(1, 1, mount="/media/me/Stick", external=True)], **net)
        self.page.update(reading(**net))
        self.assertTrue(self.page.rows["up"].grab_focus())
        self.page.update(plugged)
        self.assertIs(self.page.rows["disk /"], row)
        self.assertTrue(row.is_open)
        self.assertTrue(self.page.rows["up"].is_focus())
        order = ["cpu", "memory", "disk /", "disk /media/me/Stick", "down", "up"]
        self.assertEqual(list(self.page.rows), order)
        self.assertEqual([self.page.table.list.get_row_at_index(i) for i in range(6)],
                         [self.page.rows[key] for key in order])
        # Its own row goes with it; the focus then goes to the one in its place.
        self.page.rows["disk /media/me/Stick"].grab_focus()
        self.page.update(reading(**net))
        self.assertTrue(self.page.rows["down"].is_focus())
        self.page.update(plugged)
        self.assertEqual(self.cells("disk /media/me/Stick")[0], f"1.00{NBSP}GB")

    def test_focus_and_buttons_survive_a_reading(self):
        a, b, c = (self.sleeper() for _ in range(3))
        self.page.update(reading(top_apps=[app("aa", 9, a), app("bb", 5, b), app("cc", 1, c)]))
        settle()
        row = self.page.apps_table.rows[1]
        self.assertTrue(row.end.get_visible() and row.end.grab_focus())
        self.page.update(reading(top_apps=[app("cc", 30, c), app("bb", 5, b), app("aa", 1, a)]))
        self.page.update(reading(top_apps=[app("bb", 50, b), app("aa", 9, a), app("cc", 1, c)]))
        self.assertEqual(self.apps(), ["aa", "bb", "cc"])
        self.assertTrue(row.end.has_focus() and row.app["pid"] == b)
        # It leaves the engine's list, but it still runs.
        self.page.update(reading(top_apps=[app("aa", 9, a), app("cc", 1, c)]))
        self.assertEqual((self.apps(), row.values["cpu"], row.values["memory"]), (["aa", "bb", "cc"], "", ""))
        self.assertTrue(row.end.has_focus() and row.end.get_sensitive() and row.app["pid"] == b)
        # It ends: the button is dead for one reading, not somebody else's.
        os.kill(b, signal.SIGKILL)
        self.assertTrue(ended(b))
        self.page.update(reading(top_apps=[app("aa", 9, a), app("cc", 1, c)]))
        self.assertEqual(row.values["cpu"], "Ended")
        self.assertEqual((row.values["name"], row.end.get_sensitive(), row.app), ("bb", False, None))
        self.assertTrue(row.get_state_flags() & Gtk.StateFlags.FOCUS_WITHIN)
        self.page.update(reading(top_apps=[app("aa", 9, a), app("cc", 1, c)]))
        self.assertEqual((self.apps(), row.end.get_sensitive()), (["aa", "cc"], True))

    def test_sorting_by_memory_shows_the_largest(self):
        many = [app(f"p{i}", 50 - i, 0, memory_bytes=(i + 1) * 2**20) for i in range(20)]
        self.page.update(reading(top_apps=many))
        self.assertEqual(self.apps(), [f"p{i}" for i in range(8)])
        self.page.apps_table._sort_clicked("memory")
        self.assertEqual(self.apps(), [f"p{i}" for i in range(19, 11, -1)])
        self.page.apps_table._sort_clicked("memory")  # never the least busy ones
        self.assertEqual((self.apps()[0], self.page.apps_table.sorted), ("p19", ("memory", True)))

    def test_ending_a_process(self):
        pid = self.sleeper()
        child = subprocess.Popen(["sleep", "30"])
        self.addCleanup(lambda: (child.kill(), child.wait()))
        # Not another user's (or no) process, and not what Vole started.
        self.page.update(reading(top_apps=[app("Sleeper", 9, pid), app("root's", 5, 1), app("bash", 1, child.pid)]))
        rows = self.page.apps_table.rows
        self.assertEqual([r.end.get_visible() for r in rows[:3]], [True, False, False])
        dialog = self.ask(rows[0])
        self.assertEqual(dialog.get_title(), "End Sleeper?")
        self.page._end({pid: rows[0].ends[pid] - 1}, "Sleeper")  # the pid was used again
        settle(0.2)
        self.assertIsNotNone(st.process_stat(pid))
        dialog.action_button.emit("clicked")
        self.assertTrue(ended(pid))

    def test_ending_a_desktop_app(self):
        one, a, b, late = (self.sleeper() for _ in range(4))
        self.page.update(reading(top_apps=[desktop("Files", 9, one), desktop("Browser", 5, a, b),
                                           desktop("Terminal", 4, late, os.getpid())]))
        rows = self.page.apps_table.rows
        self.assertEqual([r.end.get_visible() for r in rows[:3]], [True, True, False],
                         "never what Vole itself runs in")
        self.assertEqual(rows[1].end.get_tooltip_text(), "Ask Browser (2 processes) to quit")
        asked = []
        real = st.confirm
        st.confirm = lambda _w, title, body, action, yes: asked.append((title, body, action, yes))
        self.addCleanup(setattr, st, "confirm", real)
        rows[1].end.emit("clicked")
        title, body, action, yes = asked[0]
        self.assertEqual((title, action), ("End Browser?", "End Browser"))
        self.assertIn("2 processes, will be asked to quit", body)
        # What it starts while the question is open was not part of it.
        self.page.update(reading(top_apps=[desktop("Browser", 5, a, b, late)]))
        yes()
        self.assertTrue(ended(a) and ended(b))
        self.assertIsNotNone(st.process_stat(late))
        self.assertIsNotNone(st.process_stat(one))

    def test_a_busy_process_can_be_ended_only_where_a_line_offers_it(self):
        pid, helper = self.sleeper(), self.sleeper()

        def said(alert, name, *apps):
            self.page.update(reading(process_alerts=[{"pid": alert, "name": name, "window": "5m0s"}],
                                     top_apps=list(apps)))
            self.assertEqual(self.page.headline.get_text(), f"{name} has been busy for 5 minutes")
            return self.page.line.get_text().removeprefix("It uses more than a whole processor core.")

        can = " If you did not expect that, you can end it below."
        self.assertEqual(said(1, "kswapd0", app("kswapd0", 100, 1)), "")
        self.assertEqual(said(pid, "sleep", app("sleep", 100, pid)), can)
        self.assertEqual(said(pid, "files", desktop("Files", 100, pid)), can)
        self.assertEqual(said(helper, "Web Content", desktop("Browser", 100, pid, helper)),
                         " It belongs to Browser, which you can end below.")
        others = [app(f"p{i}", 900, 0) for i in range(st.APP_ROWS)]
        self.assertEqual(said(pid, "sleep", *others, app("sleep", 100, pid)), "", "it is not among the lines shown")

    def test_pause_and_failure(self):
        page, feed = self.page, self.feed
        page.update(reading())
        page.pause_btn.emit("clicked")
        self.assertEqual((page.pause_btn.get_label(), feed.cancelled), ("Resume", 1))
        self.assertEqual(page.status_right.get_text(), "Paused. Read just now")
        page.on_hidden()
        page.on_shown()
        self.assertEqual(feed.started, 1, "it stays paused")
        page.refresh()
        self.assertEqual((page.pause_btn.get_label(), feed.started), ("Pause", 2))
        feed.done(1)
        self.assertEqual((page.headline.get_text(), page.pause_btn.get_label()), ("Status stopped updating", "Try again"))
        page.pause_btn.emit("clicked")
        page.update(reading())
        self.assertEqual((feed.started, page.headline.get_text(), page.pause_btn.get_label()),
                         (3, "No problems found", "Pause"))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], *sys.argv[2:]])
