#!/usr/bin/python3
"""History and Preferences: what they say, and what they write into the
engine's two list files. Run: RUN=test_records.py gui/tests/run-gallery.sh <any-dir>

HOME is a throwaway folder; the real engine is only asked for its rule names
and its history, never to clean.
"""

import os
import re
import signal
import subprocess
import sys
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

HOME = Path(os.environ["HOME"])
if not HOME.name.startswith("vole-gallery."):
    sys.exit("refusing to run: HOME is not run-gallery.sh's throwaway folder")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

GUI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GUI))
from volegui import history, prefs, theme, widgets as w  # noqa: E402
from gallery_records import RUNS, STATES, Told, told_history  # noqa: E402

Adw.init()
theme.install()
time_localtime = time.localtime
KEEP, PROJECTS = Path(prefs.whitelist_path()), Path(prefs.purge_paths_path())


def children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from children(child)
        child = child.get_next_sibling()


def words(widget) -> str:
    return "\n".join(c.get_text() for c in children(widget) if isinstance(c, Gtk.Label) and c.get_visible())


def leftovers() -> list[str]:
    return [p.name for p in KEEP.parent.glob(".vole-*")]


class Files(unittest.TestCase):
    """The user's own lines stay byte for byte as they are."""

    def setUp(self):
        KEEP.parent.mkdir(parents=True, exist_ok=True)
        KEEP.parent.chmod(0o755)
        for path in (KEEP, PROJECTS):
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            path.unlink(missing_ok=True)

    tearDown = setUp

    def test_a_new_list_explains_itself(self):
        prefs.whitelist_add("Thumbnails")
        self.assertEqual(KEEP.read_text().splitlines(), [*prefs.WHITELIST_HEADER, "Thumbnails"])

    def test_comments_and_odd_bytes_survive(self):
        before = ("# mine\n\n  Trash  \r\n~/x/caf\u00e9 \n".encode() + b"~/x/caf\xe9/thumbnails\n"
                  + "/data/a\u2028b/x\n# last".encode())
        KEEP.write_bytes(before)
        KEEP.chmod(0o644)
        prefs.whitelist_add("pip cache")
        self.assertEqual(KEEP.read_bytes(), before + b"\npip cache\n")
        self.assertEqual(KEEP.stat().st_mode & 0o777, 0o644)
        raw = os.fsdecode(b"~/x/caf\xe9/thumbnails")
        self.assertEqual(prefs.read_entries(str(KEEP)),
                         ["Trash", "~/x/caf\u00e9", raw, "/data/a\u2028b/x", "pip cache"])
        self.assertTrue(prefs.whitelist_remove("Trash"))
        self.assertTrue(prefs.whitelist_remove("pip cache"))
        self.assertTrue(prefs.whitelist_remove(raw))
        self.assertEqual(KEEP.read_bytes(), "# mine\n\n~/x/caf\u00e9 \n/data/a\u2028b/x\n# last\n".encode())
        self.assertFalse(prefs.whitelist_remove("Trash"))

    def test_a_rule_is_known_by_any_spelling(self):
        KEEP.write_text("TRASH\n\"Package cache\"\n/trash\n")
        prefs.whitelist_add("Trash")
        self.assertEqual(KEEP.read_text(), "TRASH\n\"Package cache\"\n/trash\n")
        self.assertTrue(prefs.whitelist_remove("Trash"))
        self.assertTrue(prefs.whitelist_remove("Package cache"))
        self.assertEqual(KEEP.read_text(), "/trash\n")

    def test_what_cannot_be_read_is_not_written_over(self):
        def folder():
            KEEP.mkdir()

        def utf16():
            KEEP.write_bytes("Trash\n".encode("utf-16"))

        def dangling():
            KEEP.symlink_to(HOME / "gone")

        def hidden():
            KEEP.write_text("Trash\n")
            KEEP.chmod(0)

        for make in (folder, utf16, dangling, hidden):
            self.setUp()
            make()
            with self.assertRaises(OSError, msg=make.__name__):
                prefs.whitelist_add("Thumbnails")
            page = prefs.PrefsPage(Told())
            page.on_shown()
            self.assertFalse(page.keep.controls.get_visible(), make.__name__)
            self.assertIn("~/.config/vole/whitelist cannot be read:", words(page.keep.trouble))
            self.assertNotIn(".vole-", words(page.keep.trouble))
            self.assertTrue(page.projects.controls.get_visible())
        self.setUp()
        page.refresh()  # solved in the meantime
        self.assertTrue(page.keep.controls.get_visible())
        self.assertFalse(page.keep.trouble.get_visible())

    def test_a_linked_list_is_not_replaced(self):
        target = HOME / "dotfiles-whitelist"
        target.write_text("Trash\n")
        KEEP.symlink_to(target)
        page = prefs.PrefsPage(Told())
        page.on_shown()
        page.keep.entry.set_text("Thumbnails")
        page.keep.add("Thumbnails")
        self.assertIn("it is a link", page.keep.hint.get_text())
        self.assertEqual(target.read_text(), "Trash\n")


class Preferences(unittest.TestCase):
    def setUp(self):
        KEEP.parent.mkdir(parents=True, exist_ok=True)
        for path in (KEEP, PROJECTS):
            path.unlink(missing_ok=True)
        (HOME / "work").mkdir(exist_ok=True)
        self.page = prefs.PrefsPage(Told())
        self.page.on_shown()
        self.keep, self.projects = self.page.keep, self.page.projects

    def tearDown(self):
        KEEP.parent.chmod(0o755)

    def test_the_list_is_what_an_entry_is_taken_off(self):
        """"Remove" beside a folder would read as removing the folder."""
        KEEP.write_text("Trash\n")
        self.page.refresh()
        self.assertEqual(self.keep.table.rows[0].button.get_label(), "Take off the list")

    def test_the_switch_has_its_word(self):
        self.assertEqual(self.page.awake_word.get_text(), "Off")
        self.page.awake.set_active(True)
        self.assertEqual(self.page.awake_word.get_text(), "On")

    @staticmethod
    def type_in(editor, value):
        editor.entry.set_text(value)
        editor.add_button.emit("clicked")
        return editor.entry.get_text(), editor.hint.get_text()

    def test_names_are_the_engines(self):
        self.assertEqual(self.type_in(self.keep, "thumbnails")[0], "")
        self.assertEqual(self.keep.entries(), ["Thumbnails"])
        for wrong in ("Downloads", "Pip caches", "work/x", "~bob/x", "$XDG_CACHE_HOME/x", "/", "THUMBNAILS"):
            left, why = self.type_in(self.keep, wrong)
            self.assertEqual(left, wrong)
            self.assertNotEqual(why, self.keep.hint_text, wrong)
            self.assertTrue(self.keep.hint.has_css_class("vole-redtx"))
        self.keep.entry.set_text("work")
        self.assertEqual(self.keep.hint.get_text(), self.keep.hint_text)  # typing takes the reason away
        for right in ("~/.cache/pip", "/data/*/keep", "$HOME/x"):
            self.assertEqual(self.type_in(self.keep, right)[0], "", right)
        self.assertEqual(self.keep.entries(), ["Thumbnails", "~/.cache/pip", "/data/*/keep", "$HOME/x"])

    def test_without_the_names_nothing_is_called_unknown(self):
        page = prefs.PrefsPage(Told(rules=""))
        page.on_shown()
        page.keep.add("Some cache")
        self.assertEqual([r.values["state"] for r in page.keep.table.rows], ["This item in Clean"])
        page.keep.entry.set_text("#Trash")
        page.keep.add("#Trash")  # the engine would read a comment
        self.assertEqual(page.keep.entry.get_text(), "#Trash")
        self.assertIn("is a comment", page.keep.hint.get_text())
        self.assertNotIn("#Trash", KEEP.read_text())

    def test_an_app_that_is_not_here_now_is_still_kept(self):
        KEEP.write_text("org.gimp.GIMP cache\nfirefox snap cache\nfirefox cache\n")
        self.page.refresh()
        self.assertEqual([r.values["state"] for r in self.keep.table.rows],
                         ["Not on this computer now. Kept when it is."] * 2 + ["Ignored: nothing in Clean has this name"])
        self.assertEqual(self.type_in(self.keep, "org.kde.krita cache")[0], "")
        self.assertIn("org.kde.krita cache", self.keep.entries())

    def test_saved_entries_the_engine_ignores_are_marked(self):
        KEEP.write_text("trash\n\"npm cache\"\nmy photos\nwork/x\n~/work\n~/not-there\n")
        PROJECTS.write_text("work\n~\n/not-there\n~/work\n")
        self.page.refresh()
        self.assertEqual([r.values["state"].startswith("Ignored:") for r in self.keep.table.rows],
                         [False, False, True, True, False, False])
        self.assertEqual([r.values["state"].startswith("Ignored:") for r in self.projects.table.rows],
                         [True, True, True, False])

    def test_project_folders_must_be_folders(self):
        for wrong in ("work", "~", "~/", "/", str(HOME.parent), "/nonexist", "~/.config/vole/nothing"):
            left, why = self.type_in(self.projects, wrong)
            self.assertEqual(left, wrong)
            self.assertNotEqual(why, self.projects.hint_text, wrong)
        self.assertFalse(PROJECTS.exists())
        self.assertEqual(self.type_in(self.projects, "~/work/")[0], "")
        self.assertEqual(self.projects.entries(), ["~/work"])

    def test_a_chosen_folder(self):
        odd = os.fsdecode(os.fsencode(HOME) + b"/proj\xe9")
        os.makedirs(odd, exist_ok=True)
        self.projects.chosen(odd)
        self.assertEqual(self.projects.entries(), [os.fsdecode(b"~/proj\xe9")])
        self.assertEqual(self.projects.table.rows[0].labels["name"].get_text(), "~/proj\ufffd")
        self.projects.table.rows[0].button.emit("clicked")
        self.assertEqual(self.projects.entries(), [])
        for name in ("ends in space ", "two\nlines"):
            os.makedirs(HOME / name, exist_ok=True)
            self.projects.chosen(str(HOME / name))
            self.assertIn("cannot hold", self.projects.hint.get_text())
        # The engine trims an em space from a line, but not a no-break one.
        for name in ("em\u2003", "proj\u00a0"):
            os.makedirs(HOME / name, exist_ok=True)
        self.keep.chosen(str(HOME / "em\u2003"))
        self.assertIn("cannot hold", self.keep.hint.get_text())
        for editor in (self.keep, self.projects):
            editor.chosen(str(HOME / "proj\u00a0"))
            self.assertEqual(editor.entries(), ["~/proj\u00a0"])
        self.projects.remove("~/proj\u00a0")
        self.assertEqual(self.type_in(self.projects, " ~/work\n")[0], "")  # pasted from a terminal
        self.assertEqual((self.projects.entries(), leftovers()), (["~/work"], []))

    def test_folders_the_engine_never_looks_in(self):
        for name in (".ssh", ".gnupg/x", ".local/share/keyrings", ".config/systemd/user", ".local/share/app"):
            os.makedirs(HOME / name, exist_ok=True)
        for wrong in ("~/.ssh", "~/.gnupg/x", "~/.local/share/keyrings", "~/.local", "~/.config/systemd/user", "/usr",
                      "/usr/local", "/etc", "/var/log", "//usr", f"/{HOME.parent}", f"//{HOME.parent}"):
            left, why = self.type_in(self.projects, wrong)
            self.assertEqual(left, wrong)
            self.assertNotEqual(why, self.projects.hint_text, wrong)
        self.assertFalse(PROJECTS.exists())
        PROJECTS.write_text("~/.ssh\n/usr\n~/.local/share/app\n")
        self.page.refresh()
        self.assertEqual([r.values["state"] for r in self.projects.table.rows],
                         ["Ignored: a system or settings folder"] * 2 + ["Part of every scan"])

    def test_the_engine_looks_in_the_same_folders(self):
        below = [*prefs.PRIVATE, *prefs.PARENTS, ".local/share", ".config", ".cache", ".local/state",
                 ".local/share/Trash", ".local/share/applications", ".config/systemd", ".config/systemd/user",
                 ".config/autostart", ".local/share/keyrings", ".cache/doc"]
        paths = [str(HOME / name) + end for name in below for end in ("", "/inside")]
        for path in [*paths, str(HOME / "work/.ssh"), str(HOME / ".sshx"), str(HOME / ".config/x")]:
            os.makedirs(path, exist_ok=True)
        paths += [str(HOME / "work/.ssh"), str(HOME / ".sshx"), str(HOME / ".config/x"), str(HOME), str(HOME.parent), "/",
                  *(p for name in prefs.SYSTEM for p in (name, f"/{name}")), "/usr/lib", "/var/tmp", "/opt", "/home",
                  "//home", "/nonexist"]
        script = """
            source "$1/lib/core/common.sh"; source "$1/lib/purge/scan.sh"
            mkdir -p "${MOLE_PURGE_CONFIG_FILE%/*}"
            for path in "${@:2}"; do
                printf '%s\\n' "$path" > "$MOLE_PURGE_CONFIG_FILE"
                mole_purge_load_roots
                echo "${#MOLE_PURGE_ROOTS[@]}"
            done"""
        out = subprocess.run(["bash", "-c", script, "-", str(GUI.parent), *paths], capture_output=True, text=True,
                             env={**os.environ, "SCRIPT_DIR": str(GUI.parent)}, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual({p: not prefs._problem_with(p)[0] for p in paths},
                         dict(zip(paths, (n == "1" for n in out.stdout.split()), strict=True)))

    @unittest.skipIf(os.geteuid() == 0, "root may write everywhere")
    def test_a_failed_save_keeps_what_was_typed(self):
        KEEP.write_text("Trash\n")
        self.page.refresh()
        KEEP.parent.chmod(0o555)
        left, why = self.type_in(self.keep, "Thumbnails")
        self.assertEqual(left, "Thumbnails")
        self.assertEqual(why, "~/.config/vole/whitelist was not changed: Permission denied.")
        self.keep.table.rows[0].button.emit("clicked")
        self.assertEqual(self.keep.entries(), ["Trash"])

    def test_the_real_engine_reads_it_the_same(self):
        rules = subprocess.run([GUI.parent / "vole", "clean", "--list-rules"], capture_output=True, text=True,
                               stdin=subprocess.DEVNULL, timeout=30)
        self.assertEqual(rules.returncode, 0, rules.stderr)
        page = prefs.PrefsPage(Told(rules=rules.stdout))
        page.on_shown()
        page.keep.add("trash")
        page.keep.add("PIP cache")
        self.assertEqual(page.keep.entries(), ["Trash", "pip cache"])
        self.assertEqual(page.keep.model.iter_n_children(None), len(page.rules))
        for name in ("Snap previous revisions", "Unused Flatpak runtimes", "Unused Flatpak runtimes (system)",
                     "org.gimp.GIMP cache", "firefox snap cache"):
            self.assertFalse(page._keeps(name)[1], name)
            self.assertEqual(page._check_keep(name), (name, ""))
        # Every name means itself and no other, by the app's rule and the engine's.
        for name in page.rules:
            self.assertEqual([r for r in page.rules if prefs.same_rule(r, name.upper())][0], page._rule(name))


class History(unittest.TestCase):
    def page(self, *runs):
        page = history.HistoryPage(Told(told_history(*runs)))
        page.load()
        return page

    @staticmethod
    def runs(page):
        return [r for r in page.table.all_rows() if r.group is not None]

    def test_each_change_under_its_own_name(self):
        page = self.page(
            (0, "clean", ("failed", "~/a", "interrupted"), ("skipped", "~/b", "refused"), ("removed", "~/c", "pip cache")),
            (10, "purge", ("failed", "~/work/shop/node_modules", "partly removed")),
            (20, "analyze", ("trashed", "~/x.iso", "6.20GB")),
            (30, "optimize", ("rebuilt", "~/.cache/fontconfig", "fc-cache"), ("task_failed", "Font cache", "task outcome")),
            (40, "uninstall", ("removed", "snap:obs", "")),
            (50, "clean", ("skipped", "~/b", "refused")))
        self.assertEqual([(r.values["name"], r.values["text"]) for r in self.runs(page)], [
            ("Clean", "1 file or folder removed, 1 left alone. Removed: pip cache"),
            ("Build output", "node_modules in shop partly removed"),
            ("Analyze", "x.iso moved to Trash"),
            ("Optimize", "1 item rebuilt"),
            ("Uninstall", "obs removed"),
            ("Clean", "1 file or folder left alone")])
        self.assertEqual([words(r.tag) if r.tag else "" for r in self.runs(page)],
                         ["1 failed", "1 failed", "", "1 failed", "", ""])
        first = self.runs(page)[0]
        self.assertTrue(first.is_open)
        shown = words(first.revealer).splitlines()
        self.assertEqual(shown, ["Failed", "~/a", "Stopped halfway", "Removed", "~/c", "pip cache",
                                 "Left alone", "~/b", "Vole's safety rules refused it"])

    def test_headline_is_about_a_change(self):
        page = self.page((0, "clean", ("skipped", "~/b", "refused")))
        self.assertEqual(page.headline.get_text(), "Nothing removed so far")
        page = self.page((0, "clean", ("skipped", "~/b", "refused")), (400 * 86400, "clean", ("removed", "~/b", "Trash")))
        self.assertRegex(page.headline.get_text(), r"^Last change on \d+ [A-Z][a-z]+ \d{4} at \d\d:\d\d$")
        page = self.page((10 * 86400, "clean", ("removed", "~/b", "Trash")))
        self.assertRegex(page.headline.get_text(), r"^Last change on \d+ [A-Z][a-z]+( \d{4})? at \d\d:\d\d$")

    def test_a_failed_removal_is_not_called_nothing(self):
        for command, words in (("purge", "partly removed"), ("clean", "interrupted")):
            page = self.page((0, command, ("failed", "~/work/shop/node_modules", words)))
            self.assertRegex(page.headline.get_text(), "^Last change today at ")
            self.assertIn("artly removed", self.runs(page)[0].values["text"])
        # A clean that failed names its rule; rm may have deleted some of it.
        page = self.page((0, "clean", ("failed", "~/.cache/pip/http", "pip cache"), ("failed", "~/.cache/pip/x", "pip cache")))
        self.assertEqual(page.headline.get_text(), "Nothing removed completely so far")
        self.assertEqual(self.runs(page)[0].values["text"], "Nothing was removed completely")
        page = self.page((0, "optimize", ("task_failed", "Font cache", "task outcome"),
                          ("task_failed", "Icon cache", "task outcome")))
        self.assertEqual(self.runs(page)[0].values["text"], "2 tasks did not finish")

    def test_a_stopped_clean(self):
        page = self.page((0, "clean", ("failed", "~/.cache/pip/c", "interrupted"),
                          ("removed", "~/.cache/pip/a", "interrupted"), ("removed", "~/.cache/pip/b", "interrupted")))
        row = self.runs(page)[0]
        self.assertEqual(row.values["text"], "2 files and folders removed: b and a")
        self.assertEqual(list(filter(None, words(row.revealer).splitlines())),
                         ["Failed", "~/.cache/pip/c", "Stopped halfway", "Removed", "~/.cache/pip/b", "~/.cache/pip/a"])

    def test_what_other_tools_did_has_the_name_from_clean(self):
        page = self.page((0, "clean", ("removed", "~/.cache/uv", "uv cache prune"),
                          ("removed", "~/go/pkg/mod", "go clean -modcache, partial"),
                          ("removed", "/var/log/journal", "journalctl --vacuum-time=2weeks, 3.0GB before, 2.1GB after"),
                          ("removed", "/var/cache/apt/archives", "apt-get autoclean, 3 files")))
        row = self.runs(page)[0]
        self.assertEqual(row.values["text"],
                         "4 items removed: Package cache, Journal logs, Go module cache and uv cache")
        self.assertIn("apt-get autoclean, 3 files", words(row.revealer))
        # Beside files, which are not the "items" of Clean's receipt.
        page = self.page((0, "clean", ("removed", "~/.cache/uv", "uv cache prune"),
                          ("removed", "~/.cache/pip/b", "pip cache"), ("removed", "~/.cache/pip/a", "pip cache")))
        self.assertEqual(self.runs(page)[0].values["text"],
                         "2 files and folders and 1 other item removed: pip cache and uv cache")
        # Every command the engine logs has a name.
        logged = re.findall(r'log_operation clean [A-Z]+ \S+ "([^"$]+)', (GUI.parent / "bin/clean.sh").read_text())
        self.assertGreater(len(logged), 8)
        for command in logged:
            self.assertIn(history.rule_name({"detail": command}), [name for _, name in history.TOOLS], command)

    def test_today_ends_at_midnight(self):
        page = history.HistoryPage(Told(RUNS))
        page.load()
        now = time.localtime(time.time() + 86400)
        with mock.patch.object(history.time, "localtime", lambda *a: time_localtime(*a) if a else now):
            page.load()
        self.assertTrue(page.headline.get_text().startswith("Last change yesterday"))
        self.assertEqual(page.table.rows[0].values["name"], "Yesterday")

    def test_days(self):
        def stamp(days):
            t = time.localtime(time.time() - days * 86400)
            return time.strftime("%Y-%m-%d 00:00:01", t)

        self.assertEqual([history.day_of(stamp(0)), history.day_of(stamp(1)), history.day_of("nonsense")],
                         ["Today", "Yesterday", "Date not known"])
        self.assertEqual(history.day_of("2020-03-05 10:00:00"), "5 March 2020")

    def test_what_is_left_out_is_said(self):
        data = told_history((0, "clean", *[("removed", f"~/.cache/x/{i}", "pip cache") for i in range(250)]))
        data["operations"] = data["operations"][:200]
        page = history.HistoryPage(Told(data))
        page.load()
        row = self.runs(page)[0]
        self.assertEqual(row.values["text"], "250 files and folders removed")
        self.assertIn(f"{250 - history.IN_A_RUN} more", words(row.revealer))
        page = self.page(*[(i, "clean", ("removed", "~/x", "Trash")) for i in range(history.LIMIT)])
        self.assertIn("The log goes back further", words(page.body))
        page = self.page((0, "clean", ("removed", "~/x", "Trash")))
        self.assertNotIn("goes back further", words(page.body))
        # A run of today can be beyond the newest changes too: its age is not the reason.
        data = told_history((0, "clean", *[("removed", f"~/.cache/x/{i}", "pip cache") for i in range(210)]),
                            (60, "analyze", ("trashed", "~/x.iso", "6.20GB")))
        data["operations"] = data["operations"][:200]
        page = history.HistoryPage(Told(data))
        page.load()
        row = self.runs(page)[1]
        row.set_open(True)
        self.assertNotIn("ago", words(row.revealer))
        self.assertIn("newer runs made those", words(row.revealer))

    def test_search(self):
        page = history.HistoryPage(Told(RUNS))
        page.load()
        page._search("OBS")
        self.assertEqual(page.table.shown(), 1)
        row = next(r for r in self.runs(page) if r.is_open)
        self.assertNotIn("shop", words(row.revealer))
        page._search("no such file")
        self.assertEqual(page.table.shown(), 0)
        page._search("")
        self.assertEqual([r.is_open for r in self.runs(page)], [True] + [False] * (len(RUNS["sessions"]) - 1))

    def test_reading_again_keeps_what_is_open(self):
        page = history.HistoryPage(Told(RUNS))
        page.load()
        runs = self.runs(page)
        runs[0].set_open(False)
        runs[2].set_open(True)
        page.load()
        self.assertIs(self.runs(page)[2], runs[2])  # nothing new: nothing touched
        page.engine.said = told_history((0, "clean", ("removed", "~/y", "Trash")))
        page.engine.said["sessions"] = [{**page.engine.said["sessions"][0], "run_id": "new"}, *RUNS["sessions"]]
        page.engine.said["operations"] = RUNS["operations"]
        page.load()
        self.assertEqual([r.is_open for r in self.runs(page)][:4], [False, False, False, True])

    def test_failure_can_be_tried_again(self):
        page = STATES["history-failed"]()
        self.assertEqual(page.headline.get_text(), "History could not be read")
        self.assertIn("Cannot read", page.line.get_text())
        page.engine.said = RUNS
        next(b for b in children(page.buttons) if isinstance(b, Gtk.Button)).emit("clicked")
        self.assertTrue(page.headline.get_text().startswith("Last change today"))

    def test_the_real_engine(self):
        from volegui.engine import Engine

        log = HOME / ".local/state/vole/operations.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        log.write_text(f"[{stamp}] [clean run=1-2-3] REMOVED {HOME}/.local/share/Trash/files/a (Trash)\n"
                       f"[{stamp}] [clean run=1-2-3] REMOVED {HOME}/.local/share/Trash/info/a.trashinfo (Trash info)\n")
        page = history.HistoryPage(Told(Engine().history(history.LIMIT)))
        page.load()
        self.assertEqual([r.values["text"] for r in self.runs(page)], ["1 file or folder removed: Trash"])
        self.assertEqual(page.status_left.get_text(), "Log: ~/.local/state/vole/operations.log")


class Names(unittest.TestCase):
    def test_everything_has_a_spoken_name(self):
        for name, make in STATES.items():
            page = make()
            for widget in children(page):
                if isinstance(widget, (Gtk.Switch, Gtk.Entry, Gtk.SearchEntry, Gtk.CheckButton)) or (
                        isinstance(widget, w.ItemRow)):
                    self.assertTrue(Gtk.test_accessible_has_property(widget, Gtk.AccessibleProperty.LABEL),
                                    f"{name}: {type(widget).__name__}")


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    warnings.simplefilter("ignore", ResourceWarning)
    GLib.set_prgname("test_records")
    unittest.main(argv=[sys.argv[0], *sys.argv[2:]], warnings="ignore")
