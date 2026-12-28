#!/usr/bin/python3
"""Checks of the Apps page: the list, the removal plan, and what starts at
login. Run: RUN=test_apps.py gui/tests/run-gallery.sh <any-dir>

The engine is a stand-in and HOME a throwaway folder; the autostart folders
of the system are temporary ones too.
"""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("refusing to run: HOME is not run-gallery.sh's throwaway folder")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

GUI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GUI))
from volegui import apps as ui, startup, theme, widgets as w  # noqa: E402
from volegui.engine import Engine  # noqa: E402

Adw.init()
theme.install()
APPS = [{"name": "Blender", "uninstall_name": "snap:blender", "kind": "snap", "source": "Snap", "size_kb": 900000,
         "last_used_epoch": 0},
        {"name": "Files", "uninstall_name": "files", "kind": "apt", "source": "apt", "size_kb": 1000,
         "last_used_epoch": 1700000000},
        {"name": "org.gone.App", "uninstall_name": "org.gone.App", "kind": "orphan", "source": "Leftover",
         "size_kb": 5000, "last_used_epoch": 0}]


def until(done, seconds=10.0):
    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while not done():
        if time.monotonic() > end:
            return False
        if not context.iteration(False):
            time.sleep(0.005)
    return True


def settle(seconds=0.15):
    end = time.monotonic() + seconds
    until(lambda: time.monotonic() > end, seconds + 1)


class FakeEngine:
    """Answers at once where the real one takes seconds."""

    def __init__(self):
        self.apps, self.fail, self.plan, self.status = list(APPS), "", [], 0
        self.terminal, self.ran, self.on_done, self.cancelled = True, [], None, 0
        self.reads, self.go_on = 0, threading.Event()
        self.go_on.set()

    def list_apps(self):
        self.reads += 1
        if self.fail:
            raise OSError(self.fail)
        apps = [dict(a) for a in self.apps]  # as they were when the reading began
        self.go_on.wait(5)
        return apps

    call_async = Engine.call_async

    def stream(self, args, on_text=None, on_done=None, porcelain=True):
        self.asked = args
        state = SimpleNamespace(over=False)

        def work():
            state.over = True
            for line in self.plan:
                on_text(line)
            on_done(self.status)
            return False

        GLib.idle_add(work)
        return SimpleNamespace(running=lambda: not state.over,
                               cancel=lambda: setattr(self, "cancelled", self.cancelled + 1))

    def run_in_terminal(self, args, title, on_done):
        self.ran.append(args)
        self.on_done = on_done
        return self.terminal


class PageCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.system, self.mine = self.dir / "xdg/autostart", self.dir / "config/autostart"
        self.system.mkdir(parents=True)
        self.mine.mkdir(parents=True)
        self.before = dict(os.environ)
        os.environ.update(XDG_CONFIG_DIRS=str(self.dir / "xdg"), XDG_CONFIG_HOME=str(self.dir / "config"),
                          XDG_CURRENT_DESKTOP="ubuntu:GNOME")
        self.services = startup.list_user_services
        startup.list_user_services = lambda: []
        self.engine = FakeEngine()
        self.window = None

    def tearDown(self):
        settle(0.05)
        for top in Gtk.Window.list_toplevels():
            top.destroy()
        startup.list_user_services = self.services
        os.environ.clear()
        os.environ.update(self.before)
        shutil.rmtree(self.dir)

    def page(self):
        page = ui.AppsPage(SimpleNamespace(engine=self.engine))
        self.window = Gtk.Window(default_width=1000, default_height=500)
        self.window.toasts = Adw.ToastOverlay(child=page)
        self.window.set_child(self.window.toasts)
        self.window.present()
        settle()
        return page

    def entry(self, folder, name, **keys):
        lines = {"Type": "Application", "Name": name, "Exec": "/bin/true", **{k.replace("_", "-"): v for k, v in keys.items()}}
        path = folder / f"{name.lower()}.desktop"
        path.write_text("[Desktop Entry]\n" + "".join(f"{k}={v}\n" for k, v in lines.items()))
        return path

    @staticmethod
    def listed():
        return {e["file"].removesuffix(".desktop"): e for e in startup.list_entries()}


class Installed(PageCase):
    def ready(self):
        page = self.page()
        page.on_shown()
        self.assertTrue(until(lambda: page.installed.read_at))
        return page

    def test_list(self):
        page = self.ready()
        rows = page.installed.table.rows
        self.assertEqual([r.values["name"] for r in rows], ["Blender", "org.gone.App", "Files"])
        self.assertEqual(rows[0].values["source"], "Snap")
        self.assertEqual(rows[0].values["used"], "Not known")
        # What a removed app left is not an installed app.
        self.assertEqual(page.headline.get_text(), "2 apps installed")
        self.assertIsNone(page.installed.remove.get_parent())

    def test_ticking_brings_the_button(self):
        page = self.ready()
        rows = page.installed.table.rows
        rows[0].activated()
        self.assertEqual(page.installed.remove.get_label(), "Uninstall 1 app…")
        self.assertIs(page.installed.remove.get_parent(), page.buttons)
        rows[1].activated()
        self.assertEqual(page.installed.remove.get_label(), "Remove 2 items…")
        rows[0].activated()
        rows[1].activated()
        self.assertIsNone(page.installed.remove.get_parent())

    def test_a_size_not_known_is_said(self):
        self.engine.apps[1] = {**APPS[1], "size_kb": 0}
        page = self.ready()
        self.assertTrue(page.line.get_text().startswith("At least"), page.line.get_text())
        files = next(r for r in page.installed.table.rows if r.values["name"] == "Files")
        self.assertEqual(files.values["size"], "Not known")
        files.activated()
        self.assertEqual(page.status_left.get_text(), "1 app selected")

    def test_search(self):
        page = self.ready()
        page.search.set_text("blen")
        self.assertTrue(until(lambda: page.installed.table.shown() == 1))
        page.show_tab("startup")
        settle(0.4)
        self.assertEqual(page.search.get_text(), "")
        page.show_tab("installed")
        self.assertEqual(page.search.get_text(), "blen")

    def test_failure(self):
        self.engine.fail = "disk on fire"
        page = self.page()
        page.on_shown()
        self.assertTrue(until(lambda: page.installed.error))
        self.assertIn("could not be read", page.headline.get_text())
        self.assertIn("disk on fire", page.line.get_text())
        self.engine.fail = ""
        page.buttons.get_first_child().emit("clicked")
        self.assertTrue(until(lambda: page.headline.get_text() == "2 apps installed"))

    def test_removal_says_what_is_really_gone(self):
        page = self.ready()
        page.installed._hand_over(APPS[:2])
        self.assertEqual(self.engine.ran, [["uninstall", "--", "snap:blender", "files"]])
        self.assertIn("terminal", page.line.get_text())
        self.engine.apps = APPS[1:]
        self.engine.on_done(True)
        self.assertTrue(until(lambda: page.installed.outcome))
        self.assertEqual(page.status_left.get_text(), "Blender was removed. Files is still installed.")
        self.assertEqual(page.status_right.get_text(), "")  # it would cut the sentence off at 700 pixels

    def test_reading_the_list_meanwhile_does_not_end_the_removal(self):
        page = self.ready()
        view = page.installed
        view._hand_over(APPS[:1])
        self.engine.apps = [{**APPS[0], "size_kb": 1}, *APPS[1:]]
        page.refresh()
        self.assertTrue(until(lambda: self.engine.reads == 2 and not view.loading))
        self.assertEqual((view.outcome, view.handed), ("", APPS[:1]))
        self.assertIn("terminal", page.line.get_text())
        view.table.rows[0].activated()
        self.assertFalse(view.remove.get_sensitive())
        self.assertEqual(view.table.rows[0].menu(), [])
        self.engine.apps = APPS[1:]
        self.engine.on_done(True)
        self.assertTrue(until(lambda: view.outcome))
        self.assertEqual(view.outcome, "Blender was removed.")
        self.assertEqual(view.handed, [])

    def test_a_list_begun_before_the_terminal_closed_is_not_the_answer(self):
        page = self.ready()
        view = page.installed
        view._hand_over(APPS[:1])
        self.engine.go_on.clear()
        page.refresh()
        self.assertTrue(until(lambda: self.engine.reads == 2))
        self.engine.apps = APPS[1:]
        self.engine.on_done(True)
        self.engine.go_on.set()
        self.assertTrue(until(lambda: view.outcome))
        self.assertEqual(view.outcome, "Blender was removed.")
        self.assertEqual(self.engine.reads, 3)

    def test_what_stayed_is_said_with_its_tick_still_on(self):
        page = self.ready()
        rows = page.installed.table.rows
        rows[0].activated()
        page.installed._hand_over(APPS[:1])
        self.engine.on_done(True)
        self.assertTrue(until(lambda: page.installed.outcome))
        self.assertEqual(page.status_left.get_text(), "Blender is still installed.")
        rows[2].activated()
        self.assertTrue(page.status_left.get_text().startswith("2 apps selected"), page.status_left.get_text())

    def test_the_data_a_flatpak_left_is_not_the_app(self):
        was = {"name": "Podcasts", "uninstall_name": "org.gnome.Podcasts", "kind": "flatpak", "size_kb": 9}
        left = {**was, "name": "org.gnome.Podcasts", "kind": "orphan"}
        self.engine.apps = [was, *APPS]
        page = self.ready()
        next(r for r in page.installed.table.rows if r.data["app"] == was).activated()
        page.installed._hand_over([was])
        self.engine.apps = [left, *APPS]
        self.engine.on_done(True)
        self.assertTrue(until(lambda: page.installed.outcome))
        self.assertEqual(page.installed.outcome, "Podcasts was removed. Its settings and data were kept.")
        # The tick was for the app, not for what it left.
        self.assertEqual(page.installed.table.picked(), [])

    def test_two_installs_with_one_id(self):
        def app(kind, key, name="VLC"):
            return {"name": name, "uninstall_name": key, "kind": kind}

        apt, snap, bare = app("apt", "apt:vlc"), app("snap", "snap:vlc"), app("apt", "vlc")
        mine, all_ = app("flatpak", "flatpak:user:org.a.App", "A"), app("flatpak", "flatpak:system:org.a.App", "A")
        one = app("flatpak", "org.a.App", "A")
        stable, beta = (app("flatpak", f"flatpak:user:org.a.App//{b}", f"A ({b})") for b in ("stable", "beta"))
        rest = app("flatpak", "flatpak:user:org.a.App", "A")
        for handed, before, now, said in (
                ([apt, snap], [apt, snap], [bare],
                 "VLC (Snap) was removed. VLC (Debian package) is still installed."),
                ([snap], [apt, snap], [bare], "VLC (Snap) was removed."),
                ([apt], [apt, snap], [app("snap", "vlc")], "VLC (Debian package) was removed."),
                ([snap], [apt, snap], [apt, snap], "VLC (Snap) is still installed."),
                ([bare], [bare], [apt, snap], "VLC is still installed."),
                # With one Flatpak left the engine no longer says whose it is.
                ([mine], [mine, all_], [one], "A (Flatpak, user) was removed."),
                ([mine, all_], [mine, all_], [one], "1 of the 2 installs of A was removed."),
                ([mine, all_], [mine, all_], [], "A (Flatpak, user) and A (Flatpak, system) were removed."),
                ([mine], [mine, all_], [mine, all_], "A (Flatpak, user) is still installed."),
                # With one branch left it no longer says which.
                ([stable, beta], [stable, beta], [one], "1 of the 2 installs of A was removed."),
                ([stable, beta], [stable, beta, all_], [rest, all_], "1 of the 2 installs of A was removed."),
                ([beta], [stable, beta], [one], "A (beta) was removed."),
                ([beta], [stable, beta], [stable, beta], "A (beta) is still installed."),
                ([stable, beta], [stable, beta], [], "A (stable) and A (beta) were removed."),
                ([APPS[2]], APPS, APPS, "org.gone.App is still there.")):
            with self.subTest(said):
                self.assertEqual(ui.outcome(handed, before, now), said)

    def test_the_keyboard_stays_on_its_app(self):
        self.engine.apps = [{"name": f"App {n:02}", "uninstall_name": f"app{n}", "kind": "apt", "size_kb": 900 - n}
                            for n in range(30)]
        page = self.ready()
        rows = page.installed.table.rows
        rows[15].grab_focus()
        settle()
        self.engine.apps[3]["size_kb"] = 5
        page.refresh()
        self.assertTrue(until(lambda: self.engine.reads == 2 and not page.installed.loading))
        settle()
        self.assertEqual(self.window.get_focus().values["name"], "App 15")
        del self.engine.apps[15]
        page.refresh()
        self.assertTrue(until(lambda: self.engine.reads == 3 and not page.installed.loading))
        settle()
        # Its place in the list, which begins with App 00, 01, 02, 04.
        self.assertEqual(self.window.get_focus().values["name"], "App 16")
        page.search.grab_focus()
        self.engine.apps[3]["size_kb"] = 7
        page.refresh()
        self.assertTrue(until(lambda: self.engine.reads == 4 and not page.installed.loading))
        settle()
        self.assertTrue(self.window.get_focus().is_ancestor(page.search))

    def test_no_terminal_means_nothing_ran(self):
        page = self.ready()
        self.engine.terminal = False
        page.installed._hand_over(APPS[:1])
        self.assertEqual(page.installed.handed, [])
        self.assertNotIn("terminal window", page.line.get_text())


    def test_missing_rpm_packages_are_said_beside_a_list(self):
        which = shutil.which
        self.addCleanup(setattr, shutil, "which", which)
        shutil.which = lambda name, **kw: {"rpm": "/usr/bin/rpm", "dpkg-query": None, "pacman": None}.get(
            name, which(name, **kw) if name not in ("rpm", "dpkg-query", "pacman") else None)
        page = self.ready()
        self.assertEqual(page.headline.get_text(), "2 apps installed")
        self.assertIn("RPM packages are not listed yet", page.line.get_text())
        shutil.which = lambda name, **kw: f"/usr/bin/{name}"  # rpm beside dpkg: nothing is missing
        page.refresh()
        self.assertTrue(until(lambda: self.engine.reads == 2 and not page.installed.loading))
        self.assertNotIn("RPM", page.line.get_text())


class Plan(PageCase):
    LINES = ["", "➤ Blender Snap · 921.6MB", "  ● ~/.cache/a  b (kept)  905KB", "  ○ ~/.config/blender  94KB (kept)",
             "  ○ ~/.config/profile  2.5MB (kept, browser profile)",
             "  User services stopped and disabled first: x.service",
             "  ◎ apt also removes the packages that depend on these: one two", "  Something new", "",
             "=" * 70, "Dry run complete - no changes made", "Would remove: 1 app",
             "Package files are freed as snapshots rotate", "=" * 70]

    def test_every_line_is_kept(self):
        plan = ui.read_plan(self.LINES, APPS[:1])
        nb = w.NBSP
        self.assertEqual(plan["rows"], [("app", "Blender", f"922{nb}MB", "Removed by snap"),
                                        ("goes", "~/.cache/a  b (kept)", f"905{nb}KB", ""),
                                        ("stays", "~/.config/blender", f"94{nb}KB", ""),
                                        ("stays", "~/.config/profile", f"2{nb}MB", "browser profile")])
        self.assertEqual(len(plan["warnings"]), 1)
        self.assertEqual(plan["notes"], ["User services stopped and disabled first: x.service.", "Something new.",
                                         "Package files are freed as snapshots rotate."])

    def test_sheet(self):
        self.engine.plan = self.LINES
        yes = []
        sheet = ui.PlanSheet(None, self.engine, APPS[:1], lambda: yes.append(1))
        sheet.present()
        self.assertFalse(sheet.go.get_sensitive())
        self.assertTrue(until(lambda: sheet.ended == 0))
        self.assertEqual(self.engine.asked, ["uninstall", "--dry-run", "--", "snap:blender"])
        sheet.go.emit("clicked")
        self.assertEqual(yes, [1])

    def test_the_plan_says_what_happens_to_the_app_itself(self):
        def plan(lines, *apps):
            self.engine.plan = lines
            sheet = ui.PlanSheet(None, self.engine, list(apps), self.fail)
            sheet.present()
            self.assertTrue(until(lambda: sheet.ended == 0))
            parts = list(sheet.content)
            rows = next(p for p in parts if isinstance(p, w.Table)).rows
            return [r.values["act"] for r in rows], " ".join(p.get_text() for p in parts if isinstance(p, Gtk.Label))

        acts, notes = plan(["➤ Files apt · 1MB"], APPS[1])
        self.assertEqual(acts, ["Removed by apt"])
        self.assertIn("No leftover files were found.", notes)
        acts, notes = plan(["➤ Files apt · 1MB", "  ● ~/.cache/files  1MB"], APPS[1])
        self.assertEqual(acts, ["Removed by apt", "Moves to the Trash"])
        self.assertNotIn("No leftover", notes)
        # What snap takes along is a leftover too, and said above the table.
        _acts, notes = plan(["➤ Blender Snap · 1MB", "  ◎ snap deletes ~/snap/blender with blender (1MB)"], APPS[0])
        self.assertNotIn("No leftover", notes)
        # A folder held back stays until it is chosen in the terminal.
        acts, _notes = plan(["➤ org.gone.App Leftover · 5MB", "  ○ ~/.var/app/org.gone.App  5MB (kept, browser profile)"],
                            APPS[2])
        self.assertEqual(acts, ["Stays", "Stays: browser profile"])
        acts, _notes = plan(["➤ org.gone.App Leftover · 5MB", "  ● ~/.var/app/org.gone.App  5MB"], APPS[2])
        self.assertEqual(acts, ["Moves to the Trash", "Moves to the Trash"])

    def test_a_failed_plan_cannot_be_carried_out(self):
        self.engine.plan, self.engine.status = ["☻ No installed app named \"x\"."], 1
        sheet = ui.PlanSheet(None, self.engine, APPS[:1], self.fail)
        sheet.present()
        self.assertTrue(until(lambda: sheet.ended == 1))
        self.assertFalse(sheet.go.get_sensitive())
        self.assertEqual(sheet.content.get_first_child().get_text(), 'No installed app named "x".')
        self.assertEqual((sheet.heading.get_text(), sheet.go.get_visible(), sheet.again.get_visible()),
                         ("Blender cannot be uninstalled now", False, True))
        self.engine.plan, self.engine.status = self.LINES, 0
        sheet.again.emit("clicked")
        self.assertTrue(until(lambda: sheet.ended == 0))
        self.assertEqual((sheet.heading.get_text(), sheet.go.get_sensitive(), sheet.go.get_visible(),
                          sheet.again.get_visible()), ("Uninstall Blender?", True, True, False))

    def test_a_long_path_is_shown_whole(self):
        long = "~/.config/" + "a-very-long-folder-name/" * 6
        self.engine.plan = ["➤ Files apt · 1MB", f"  ● {long}one  1MB", f"  ● {long}two  1MB"]
        sheet = ui.PlanSheet(None, self.engine, APPS[1:2], self.fail)
        sheet.present()
        self.assertTrue(until(lambda: sheet.ended == 0))
        settle()
        table = next(p for p in sheet.content if isinstance(p, w.Table))
        for row, end in zip(table.rows[1:], ("one", "two"), strict=True):
            path = row.values["name"]
            self.assertEqual((path.get_text(), path.get_layout().is_ellipsized()), (long + end, False))
            self.assertGreater(path.get_layout().get_line_count(), 1)

    def test_closing_stops_the_dry_run(self):
        sheet = ui.PlanSheet(None, self.engine, APPS[:1], self.fail)
        sheet.present()
        sheet.close()
        self.assertEqual(self.engine.cancelled, 1)


class Entries(PageCase):
    def test_a_file_made_meanwhile_is_not_overwritten(self):
        self.entry(self.system, "Agent")
        e = self.listed()["agent"]
        mine = self.entry(self.mine, "Agent", Exec="/bin/false")
        text = mine.read_text()
        with self.assertRaises(OSError):
            startup.set_enabled(e, False)
        self.assertEqual(mine.read_text(), text)

    def test_links_are_shown_as_they_are_and_left_alone(self):
        for name in ("Masked", "Broken", "Linked"):
            self.entry(self.system, name)
        real = self.entry(self.dir, "Real")
        for name, target in (("masked", "/dev/null"), ("broken", "/nonexistent/x"), ("linked", str(real))):
            (self.mine / f"{name}.desktop").symlink_to(target)
        by = self.listed()
        self.assertEqual([by[n]["enabled"] for n in ("masked", "broken", "linked")], [False, False, True])
        self.assertEqual(by["masked"]["name"], "Masked")
        for name in ("masked", "broken", "linked"):
            self.assertTrue(by[name]["blocked"])
            with self.assertRaises(OSError):
                startup.set_enabled(by[name], not by[name]["enabled"])
            self.assertTrue((self.mine / f"{name}.desktop").is_symlink())

    def test_an_override_goes_only_if_nobody_changed_it(self):
        self.entry(self.system, "Agent")
        mine = self.mine / "agent.desktop"
        startup.set_enabled(self.listed()["agent"], False)
        self.assertTrue(self.listed()["agent"]["override"])
        startup.set_enabled(self.listed()["agent"], True)
        self.assertFalse(mine.exists())
        startup.set_enabled(self.listed()["agent"], False)
        mine.write_text(mine.read_text().replace("/bin/true", "/bin/true --mine"))
        startup.set_enabled(self.listed()["agent"], True)
        self.assertIn("/bin/true --mine", mine.read_text())
        self.assertNotIn(startup.MARK, mine.read_text())
        self.assertTrue(self.listed()["agent"]["starts"])

    def test_an_update_of_the_package_reaches_the_entry(self):
        """The command in an override Vole made is not kept when the system's file changes."""
        self.entry(self.system, "Agent", Exec="/bin/true --old")
        startup.set_enabled(self.listed()["agent"], False)
        self.entry(self.system, "Agent", Exec="/bin/true --new")
        startup.set_enabled(self.listed()["agent"], True)
        self.assertFalse((self.mine / "agent.desktop").exists())
        self.assertEqual(self.listed()["agent"]["exec"], "/bin/true --new")
        # Shipped switched off, it needs a file here: with today's command.
        self.entry(self.system, "Agent", Exec="/bin/true --old", X_GNOME_Autostart_enabled="false")
        for on in (True, False):
            startup.set_enabled(self.listed()["agent"], on)
        self.entry(self.system, "Agent", Exec="/bin/true --new", X_GNOME_Autostart_enabled="false")
        startup.set_enabled(self.listed()["agent"], True)
        self.assertEqual(self.listed()["agent"]["exec"], "/bin/true --new")
        self.assertTrue(self.listed()["agent"]["starts"])

    def test_the_program_behind_env(self):
        for line, program in (("env -u FOO sh -c x", "sh"), ("env -i A=1 --unset=B sh", "sh"), ("/usr/bin/env A=b sh", "sh"),
                              ("env -C /tmp -- sh", "sh"), ("sh -u x", "sh"), ("A=1 sh", "sh"), ("env -S 'sh x'", ""),
                              ("sh 'open", "")):
            self.assertEqual(startup._program_of(line), program, line)
        self.entry(self.mine, "Env", Exec="env -u FOO sh")
        self.entry(self.mine, "Lost", Exec="env -u FOO /nope/x")
        self.assertEqual({n: e["missing"] for n, e in self.listed().items()}, {"env": False, "lost": True})

    def test_a_file_keeps_its_permissions(self):
        mine = self.entry(self.mine, "Agent", Exec="/bin/true --token x")
        other = self.dir / "other"
        other.write_text("kept")
        (self.mine / "agent.desktop.vole-tmp").symlink_to(other)
        mine.chmod(0o600)
        self.entry(self.system, "Packaged").chmod(0o444)
        startup.set_enabled(self.listed()["agent"], False)
        startup.set_enabled(self.listed()["packaged"], False)
        self.assertEqual(mine.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.mine / "packaged.desktop").stat().st_mode & 0o777, 0o644)
        self.assertEqual(other.read_text(), "kept")
        self.assertEqual(sorted(os.listdir(self.mine)), ["agent.desktop", "agent.desktop.vole-tmp", "packaged.desktop"])

    def test_what_never_starts_here_is_not_on(self):
        self.entry(self.system, "Kde", OnlyShowIn="KDE;")
        self.entry(self.system, "Notgnome", NotShowIn="GNOME;")
        self.entry(self.system, "Absent", TryExec="/nope")
        self.entry(self.system, "Here", OnlyShowIn="GNOME;Unity;")
        self.entry(self.mine, "Mine", OnlyShowIn="KDE;")
        self.entry(self.mine, "Gone", Exec="/nope/x")
        by = self.listed()
        self.assertEqual(sorted(by), ["gone", "here", "mine"])
        self.assertEqual({n: by[n]["starts"] for n in by}, {"gone": False, "here": True, "mine": False})

    def test_an_entry_shipped_switched_off_can_be_switched_on_and_off(self):
        self.entry(self.system, "Agent", X_GNOME_Autostart_enabled="false")
        for on in (True, False, True):
            startup.set_enabled(self.listed()["agent"], on)
            self.assertIs(self.listed()["agent"]["enabled"], on)

    def test_parts_of_the_desktop(self):
        self.entry(self.system, "Keyring", NoDisplay="true")
        self.entry(self.system, "Settings", X_GNOME_Autostart_Phase="Initialization")
        self.entry(self.mine, "Mine", NoDisplay="true")
        by = self.listed()
        self.assertEqual([by[n]["component"] for n in ("keyring", "settings", "mine")], [True, True, False])


class Startup(PageCase):
    def ready(self):
        page = self.page()
        page.show_tab("startup")
        settle()
        return page

    def row(self, page, name):
        return next(r for g in page.startup.groups.values() for r in g.items if r.values["name"] == name)

    def test_switching_keeps_place_and_focus(self):
        for n in range(40):
            self.entry(self.mine, f"App {n:02}")
        page = self.ready()
        row = self.row(page, "App 24")
        place = page.scroller.get_vadjustment()
        row.grab_focus()
        settle()
        place.set_value(600)
        settle()
        row.activated()
        settle()
        self.assertFalse(self.listed()["app 24"]["enabled"])
        self.assertEqual(place.get_value(), 600)
        self.assertIs(self.window.get_focus(), row)
        self.assertFalse(row.switch.get_active())
        self.assertEqual(page.headline.get_text(), "39 apps start at login")
        row.activated()  # the same row again undoes it, and touches no other
        self.assertTrue(all(e["enabled"] for e in startup.list_entries()))

    def test_a_part_of_the_desktop_is_asked_about(self):
        self.entry(self.system, "Keyring", NoDisplay="true")
        page = self.ready()
        row = self.row(page, "Keyring")
        self.assertFalse(page.startup.groups["desktop"].is_open)
        self.assertEqual(page.headline.get_text(), "No apps start at login")
        row.activated()
        dlg = next(t for t in Gtk.Window.list_toplevels() if isinstance(t, w.ConfirmDialog))
        self.assertTrue(self.listed()["keyring"]["enabled"])
        dlg.action_button.emit("clicked")
        self.assertFalse(self.listed()["keyring"]["enabled"])
        row.activated()  # back on without a question
        self.assertTrue(self.listed()["keyring"]["enabled"])

    def test_a_failed_switch_shows_what_is_on_disk(self):
        self.entry(self.system, "Agent")
        page = self.ready()
        row = self.row(page, "Agent")
        (self.mine / "agent.desktop").symlink_to("/dev/null")
        row.activated()
        self.assertFalse(row.switch.get_active())
        self.assertFalse(row.switch.get_sensitive())
        self.assertTrue((self.mine / "agent.desktop").is_symlink())

    def test_a_name_that_is_not_utf8(self):
        with open(os.path.join(os.fsencode(self.mine), b"caf\xe9.desktop"), "wb") as f:
            f.write(b"[Desktop Entry]\nExec=/bin/true\n")
        page = self.ready()
        row = page.startup.groups["apps"].items[0]
        row.set_open(True)
        row.activated()
        self.assertFalse(startup.list_entries()[0]["enabled"])

    def test_slow_services_do_not_hold_up_the_page(self):
        self.entry(self.mine, "Agent")
        answers = [[("late.service", "")], [("new.service", "New one")]]
        delays = [0.6, 0.0]

        def slow():
            answer, delay = answers.pop(0), delays.pop(0)
            time.sleep(delay)
            return answer

        startup.list_user_services = slow
        page = self.page()
        began = time.monotonic()
        page.show_tab("startup")
        self.assertLess(time.monotonic() - began, 0.4)
        self.assertEqual(len(page.startup.entries), 1)
        time.sleep(0.05)
        page.refresh()
        settle(0.9)  # the first answer comes last and must not win
        self.assertEqual([r.values["name"] for r in page.startup.groups["services"].items], ["new"])

    def test_a_late_answer_of_systemd_leaves_the_rows_alone(self):
        for n in range(30):
            self.entry(self.mine, f"App {n:02}")
        self.entry(self.system, "Keyring", NoDisplay="true")
        go_on = threading.Event()
        startup.list_user_services = lambda: (go_on.wait(5), [("late.service", "")])[1]
        page = self.ready()
        row, keyring = self.row(page, "App 24"), self.row(page, "Keyring")
        row.grab_focus()
        row.set_open(True)
        keyring.activated()
        dlg = next(t for t in Gtk.Window.list_toplevels() if isinstance(t, w.ConfirmDialog))
        go_on.set()
        self.assertTrue(until(lambda: "services" in page.startup.groups))
        settle()
        self.assertIs(self.window.get_focus(), row)
        self.assertTrue(row.is_open)
        dlg.action_button.emit("clicked")
        self.assertFalse(self.listed()["keyring"]["enabled"])
        self.assertFalse(self.row(page, "Keyring").switch.get_active())
        # A new answer replaces the group in its place, and opens it if it was.
        page.startup.groups["services"].set_open(True)
        startup.list_user_services = lambda: [("new.service", "")]
        page.refresh()
        self.assertTrue(until(lambda: page.startup.services == [("new.service", "")]))
        self.assertTrue(page.startup.groups["services"].is_open)
        self.assertEqual([r.values["name"] for r in page.startup.table.rows],
                         ["Login apps", "Part of your desktop", "Background services"])
        startup.list_user_services = lambda: []
        page.refresh()
        self.assertTrue(until(lambda: "services" not in page.startup.groups))

    def test_a_question_outlives_the_list_it_came_from(self):
        self.entry(self.system, "Keyring", NoDisplay="true")
        page = self.ready()
        self.row(page, "Keyring").activated()
        dlg = next(t for t in Gtk.Window.list_toplevels() if isinstance(t, w.ConfirmDialog))
        self.entry(self.mine, "New")
        page.refresh()  # every row is made anew
        dlg.action_button.emit("clicked")
        self.assertFalse(self.listed()["keyring"]["enabled"])
        self.assertFalse(self.row(page, "Keyring").switch.get_active())
        self.assertEqual(page.startup.groups["desktop"].values["state"], "0 of 1 on")

    def test_a_new_list_keeps_the_keyboard(self):
        for n in range(30):
            self.entry(self.mine, f"App {n:02}")
        page = self.ready()
        self.row(page, "App 24").grab_focus()
        settle()
        self.entry(self.mine, "App 03b")
        page.refresh()
        settle()
        self.assertEqual(self.window.get_focus().values["name"], "App 24")

    def test_a_screen_reader_hears_the_switch(self):
        self.entry(self.mine, "Agent")
        page = self.ready()
        row, told, describe = self.row(page, "Agent"), {}, w.describe
        w.describe = lambda widget, name: (told.update({widget: name}), describe(widget, name))
        self.addCleanup(setattr, w, "describe", describe)
        row.set_open(True)
        self.assertEqual(told[row], "Agent, Runs true, starts at login: on, open")
        row.set_open(False)
        self.assertEqual(told[row], "Agent, Runs true, starts at login: on, closed")
        row.activated()
        self.assertEqual(told[row], "Agent, Runs true, starts at login: off, closed")

    def test_numbers_and_switches_agree(self):
        self.entry(self.mine, "One")
        self.entry(self.mine, "Off", Hidden="true")
        self.entry(self.mine, "Gone", Exec="/nope/x")
        page = self.ready()
        self.assertEqual(page.startup.groups["apps"].values["state"], "2 of 3 on")
        self.assertEqual(page.headline.get_text(), "1 app starts at login")
        self.assertEqual(page.line.get_text(), "Switching one off keeps the app installed. "
                         "Gone is on, but its program is gone. 1 is switched off.")
        self.entry(self.mine, "Away", Exec="/nope/y")
        page.refresh()
        settle()
        self.assertIn("2 are on but do not start here.", page.line.get_text())

    def test_a_missing_program_is_a_warning_in_both_layouts(self):
        self.entry(self.mine, "Gone", Exec="/nope/x")
        self.entry(self.mine, "Fine")
        page = self.ready()
        for name, warns in (("Gone", True), ("Fine", False)):
            row = self.row(page, name)
            for label in (row.labels["text"], row.sub):
                self.assertEqual(label.has_css_class("vole-warn"), warns)
                self.assertEqual(label.has_css_class("vole-t2"), not warns)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=1)
