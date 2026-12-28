# Vole GUI - Build output: remove node_modules, target, .venv and the like
# from projects.
#
# The scan is the engine's dry run. Folders that changed in the last 7 days,
# or whose project did, start unticked; those in use have no box at all. A
# removal names exactly the ticked folders, and the engine checks every one of
# them again right before it goes. The receipt answers for every folder that
# was ticked, also for those the engine never came to.

from __future__ import annotations

import errno
import os
import shutil
import time
from collections import Counter

from gi.repository import GLib

from .engine import private_file
from .ledger import Ledger, Receipt
from .prefs import purge_paths_path, read_entries
from .util import ago, confirm, display_path, human_kb, open_path, plural, text_window, why_ended
from .widgets import Column, Lock, Notice, Page, Table, button, detail, text

FIRST_ROWS, BATCH = 100, 50  # rows built at once; a long list comes in parts
LISTED = 200                 # projects shown waiting; above that they appear one by one
LOW_DISK = 0.9               # used share from which the home disk counts as low

LOOKS_FOR = (
    ("JavaScript", "node_modules, .next, .nuxt, .turbo, dist, coverage", "The next install or build"),
    ("Python", ".venv, .tox, .nox, .mypy_cache, .ruff_cache, .pytest_cache", "A new environment or run"),
    ("Rust", "target", "The next build"),
    ("Java, Kotlin, Android", "target, build, .gradle, .cxx", "The next build"),
    ("C and C++", "build, cmake-build-debug", "The next build"),
    (".NET", "bin, obj", "The next build"),
    ("PHP", "vendor", "The next composer install"),
    ("Flutter and Dart", "build, .dart_tool", "The next build"),
    ("Others", "Build folders of Zig, Swift, Elixir, Haskell and Terragrunt", "The next build"),
)

# What a folder holds, and what it costs to remove it.
NODE = ("What the package manager installed for this project.", "Packages download again with the next install")
VENV = ("A Python environment with its packages.", "You create it and install its packages again")
TESTS = ("Results a tool kept from its last run.", "The next run starts from the beginning")
BUILD = ("Files made by the last build.", "The next build takes longer")
KINDS = {
    "node_modules": NODE, ".venv": VENV, "venv": VENV,
    ".tox": ("Test environments with their packages.", "The next test run installs them again"),
    ".nox": ("Test environments with their packages.", "The next test run installs them again"),
    ".pytest_cache": TESTS, ".mypy_cache": TESTS, ".ruff_cache": TESTS,
    "coverage": ("The report of the last test run.", "The next test run writes it again"),
    "vendor": ("What Composer installed for this project.", "Packages download again with composer install"),
    ".terragrunt-cache": ("Modules Terragrunt has downloaded.", "They download again when needed"),
}

# States the engine shows but would not remove: the lock's words, and why.
BLOCKED = {
    "busy": ("In use", "A program is working in this project. Close it, then scan again."),
    "unknown": ("Age not known", "Vole could not check when this folder last changed, so it stays."),
    "unlistable": ("Unusual name", "Its name holds characters Vole cannot pass on. Remove it in a terminal."),
}
# The same beside the lock, where there is little room.
BLOCKED_ROW = {"busy": "A program is working here", "unknown": "It stays, to be safe",
               "unlistable": "Remove it in a terminal"}
REASONS = {
    "in use": "in use",
    "changed since the scan": "changed since the scan",
    "changed before removal": "changed since the scan",
    "not found by this scan": "no longer found by the scan",
    "no lockfile record, or changed after install": "cannot be installed again as it is",
}
UNTOUCHED = "stopped before removal"  # what the engine says of a folder Stop saved at the last moment


class PurgePage(Page):
    def __init__(self, app):
        super().__init__("Build output")
        self.app = app
        self.engine = app.engine
        self.job = None
        self.stage = ""               # start, scan, review, remove, result or failed
        self.removing = False
        self.log: list[str] = []
        self.artifacts: list[dict] = []
        self.warnings: list[str] = []
        self.summary = None
        self.unticked: set[str] = set()        # old folders the user does not want removed
        self.picked: list[dict] = []           # what the user agreed to remove
        self.answers: dict[str, tuple] = {}    # path -> (removed, kept or failed, words, kb)
        self.under_way = ""                    # the folder being removed right now
        self.free_before = 0
        self.only_file = None
        self.table: Table | None = None
        self.ledger: Ledger | None = None
        self._batch = 0

        self.scan_btn = button("Scan", "primary", self.scan)
        self.stop_btn = button("Stop", "secondary", self.stop)
        self.rescan_btn = button("Scan again", "secondary", self.scan)
        self.again_btn = button("Scan again", "primary", self.scan)
        self.remove_btn = button("Remove…", "primary", self.ask_remove)
        self.folders_btn = button("Choose folders", "secondary", lambda: app.show_page("prefs"),
                                  tooltip="Choose the project folders Vole looks through")
        self.log_btn = button("Show log", "secondary", lambda: text_window(
            self.get_root(), "Build output log", "\n".join(self.log)).present())
        self.history_btn = button("Show in History", "secondary", lambda: app.show_page("history"))
        self.analyze_btn = button("Open Analyze", "secondary", lambda: app.show_page("analyze"))
        self.done_btn = button("Done", "primary", self._show_start)
        self._show_start()

    # ---- hooks -----------------------------------------------------------
    def preview(self):
        self.scan()

    def refresh(self):
        self.scan()

    def on_shown(self):
        if self.stage == "start":
            self._say_where()  # the folders may have been changed in Preferences

    def on_close(self):
        self._batch += 1
        if self.job and self.job.running():
            self.job.cancel()
        self._drop_only_file()

    def danger(self) -> str:
        return "removing files" if self.removing and self.job and self.job.running() else ""

    # ---- before a scan ---------------------------------------------------
    def _show_start(self):
        self.stage = "start"
        self._batch += 1
        self.set_headline("Find old build folders",
                          "Build tools create these folders again. A scan changes nothing.")
        self.set_buttons(self.folders_btn, self.scan_btn)
        self.set_notice(None)
        self._show_kinds()
        self._say_where()

    def _show_kinds(self):
        table = Table([Column("name", "Kind of project", 184), Column("text", "Folders Vole looks for", under=True),
                       Column("back", "Comes back with", 200, optional=True)], name="What Vole looks for")
        for kind, folders, back in LOOKS_FOR:
            table.add({"name": kind, "text": folders, "back": back})
        trust = text("A folder counts only when its project file, such as package.json, is beside it. "
                     "Folders that hold files tracked by git are left alone.", "vole-cap", "vole-t2", wrap=True)
        self.set_body(table, trust, pin=table)

    def _say_where(self):
        try:
            chosen = len(read_entries(purge_paths_path()))
        except OSError:
            chosen = 0
        self.set_status(f"Scans the {plural(chosen, 'project folder')} listed in Preferences" if chosen
                        else "Scans the usual project folders in your home folder")

    # ---- a run of the engine ---------------------------------------------
    def stop(self):
        if self.job:
            self.job.cancel()
        self.stop_btn.set_sensitive(False)
        self.set_line("Stopping. What is already removed does not come back." if self.removing else "Stopping.")

    def _begin(self, args: list[str], on_done):
        self._batch += 1
        self.log, self.warnings, self.summary = [], [], None
        self.projects: dict[str, str] = {}   # project folder -> its name on this page
        self.left: Counter = Counter()       # project folder -> folders still to come
        self.names: dict[str, list] = {}     # project folder -> what was found or removed in it
        self.sizes: Counter = Counter()      # project folder -> KB
        self.last = ""                       # the folder being looked at
        self.stop_btn.set_sensitive(True)
        self.set_buttons(self.stop_btn)
        self.set_notice(None)
        self.set_status(time.strftime("Started at %H:%M"))
        self.set_nav("")
        self.set_working("Removing" if self.removing else "Scanning")
        self.job = self.engine.stream(args, self._on_record, self.log.append, on_done)

    def scan(self):
        if self.job and self.job.running():
            return
        self.stage, self.removing = "scan", False
        self.artifacts = []
        self.ledger = None
        self.set_headline("Looking through your projects", "Nothing is removed while scanning.")
        self.set_body()
        self._begin(["purge", "--dry-run"], self._scan_done)

    def _on_record(self, rec: list[str]):
        kind, a, b, c = (rec + ["", "", ""])[:4]
        if kind == "warn":
            self.warnings.append(a)
        elif kind == "summary" and len(rec) >= 6:
            self.summary = {"mode": a, "folders": _int(b), "kb": _int(c), "free": _int(rec[5])}
        elif self.removing and kind == "progress":
            self.set_line(f"Checking folder {_int(a):,} of {_int(b):,}. Nothing is removed until this is done.")
        elif self.removing:
            self._on_removal(kind, a, b, c)
        elif kind == "plan":
            self._plan(rec[1:])
        elif kind == "progress":
            self._checked()
            self._look_at(c, _int(a), _int(b))
        elif kind == "measured":
            self._measured(a, _int(b))
        elif kind == "artifact" and len(rec) >= 5:
            self._checked()
            # An empty size was not measured; that is not an empty folder.
            self.artifacts.append({"path": a, "kb": _int(b) if b else None, "state": c, "mtime": _int(rec[4])})

    # ---- the scan's list -------------------------------------------------
    def _plan(self, paths: list[str]):
        self.left = Counter(os.path.dirname(p) for p in paths)
        self.projects = _labels(list(self.left))
        self._show_ledger(Ledger(("Project", "Found", "Size"), noun="project", nothing="Nothing to remove",
                                 on_progress=self._count))

    def _show_ledger(self, ledger: Ledger):
        self.ledger = ledger
        self.set_body(ledger, pin=ledger)
        ledger.begin(list(self.projects.values()) if len(self.projects) <= LISTED else None)

    def _count(self, done: int, total: int):
        if self.job is not None and self.stage in ("scan", "remove"):
            self.set_working(f"{done} of {total}" if total else "Removing" if self.removing else "Scanning")

    def _turn_to(self, project: str):
        """The ledger works on this project now. The engine may come back to
        the one before it, so that one counts only when nothing is left."""
        name = self.projects.get(project)
        if self.ledger is None or name is None or self.ledger.current == name:
            return
        self.ledger.pause()
        self.ledger.start(name)
        if self.sizes[project]:
            self.ledger.found(human_kb(self.sizes[project]))

    def _look_at(self, path: str, number: int, total: int):
        project = os.path.dirname(path)
        self.last = path
        self._turn_to(project)
        if self.ledger is not None:
            self.ledger.say(f"Checking {display_path(os.path.basename(path))}")
        self.set_line(f"Checking folder {number:,} of {total:,}. Nothing is being removed.")

    def _measured(self, path: str, kb: int):
        project = os.path.dirname(path)
        self.names.setdefault(project, []).append(os.path.basename(path))
        self.sizes[project] += kb
        found = sum(self.sizes.values())
        if found:
            self.set_headline(f"{human_kb(found)} found so far")
        if self.ledger is not None and self.sizes[project]:
            self.ledger.found(human_kb(self.sizes[project]))

    def _checked(self):
        """The folder looked at last is finished: the engine went on."""
        if not self.last:
            return
        project, self.last = os.path.dirname(self.last), ""
        self.left[project] -= 1
        if self.left[project] <= 0 and self.ledger is not None and project in self.projects:
            self.ledger.finish(self.projects[project], _list(self.names.get(project, [])),
                               human_kb(self.sizes[project]) if self.sizes[project] else "")

    def _scan_done(self, rc: int):
        self.set_working("")
        if self.summary is not None:
            self.free_before = self.summary["free"]
            self._show_review()
        elif self.job and self.job.cancelled:
            self._show_start()
        else:
            self._failed("The scan did not finish", rc)

    def _failed(self, headline: str, rc: int):
        self.stage = "failed"
        self.set_headline(headline, why_ended(self.log, rc))
        self.set_buttons(self.log_btn, self.again_btn)
        if self.ledger is not None:
            self.ledger.fail("Stopped here")
        self.set_status("Nothing was removed")

    # ---- review ----------------------------------------------------------
    def _show_review(self):
        self.stage = "review"
        self._batch += 1
        self._show_warnings()
        self.table = None
        if not self.artifacts:
            self._show_nothing()
            return
        by_project: dict[str, list[dict]] = {}
        for a in sorted(self.artifacts, key=lambda a: -(a["kb"] or 0)):
            by_project.setdefault(os.path.dirname(a["path"]), []).append(a)
        self.projects = _labels(list(by_project))
        self.table = table = Table(
            [Column("name", "Name", 200, sortable=True), Column("text", "If you remove it", under=True),
             Column("last", "Last changed", 124, optional=True, sortable=True),
             Column("size", "Size", 88, "end", sortable=True)],
            checks=True, expand=True, narrow=780, on_change=self._ticked, name="Build output")
        table.sort_by("size", True)
        self.set_body(table, pin=table)
        found, unmeasured = _sizes(self.artifacts)
        self.set_nav(human_kb(found) if found else "")
        if any(a["state"] == "recent" for a in self.artifacts):
            self.set_status("Projects changed in the last 7 days start unticked")
        else:
            self.set_status(f"{human_kb(self.free_before)} free on the home disk" if self.free_before else "")
        self.set_stamp("Scanned")
        self.building = True
        self._update()
        rows = self._rows(sorted(by_project.items(), key=lambda p: -_sizes(p[1])[0]))
        run = self._batch
        if self._add_rows(rows, FIRST_ROWS):
            GLib.idle_add(lambda: run == self._batch and self._add_rows(rows, BATCH))

    def _rows(self, by_project):
        """Adds one row at a time, so that a long list need not hold up the
        window. A project comes with its folders open: what goes is the
        folder, never the project, and nobody should have to look for that."""
        for project, arts in by_project:
            kb, unmeasured = _sizes(arts)
            group = self.table.add_group(
                {"name": self.projects[project], "text": display_path(project), "last": "",
                 "size": human_kb(kb) if unmeasured < len(arts) else "Not known"},
                check=None if all(a["state"] in BLOCKED for a in arts) else False, open=True,
                sort={"size": kb, "last": max(a["mtime"] for a in arts)}, tooltip=display_path(project),
                menu=[("Open project folder", lambda p=project: open_path(p))])
            for a in arts:
                blocked = BLOCKED.get(a["state"])
                name = os.path.basename(a["path"])
                # What cannot be chosen says why, not what removing it would mean.
                group.add(
                    {"name": name, "text": BLOCKED_ROW[a["state"]] if blocked else _kind(name)[1], "last": _changed(a), "size": _size(a)},
                    check=None if blocked else a["state"] == "old" and a["path"] not in self.unticked, data=a,
                    tag=Lock(blocked[0]) if blocked else None,
                    sort={"size": a["kb"] or 0, "last": a["mtime"]},
                    menu=[("Open project folder", lambda p=project: open_path(p))],
                    detail=lambda a=a: self._detail(a))
                yield

    def _add_rows(self, rows, many: int) -> bool:
        """True while there are more."""
        for _ in range(many):
            if next(rows, rows) is rows:
                self.building = False
                if self.table.sorted != ("size", True):  # sorted by the user meanwhile
                    self.table.sort_by(*self.table.sorted)
                self._update()
                return False
        return True

    def _detail(self, a: dict) -> list:
        what, effect = _kind(os.path.basename(a["path"]))
        project = os.path.dirname(a["path"])
        why = BLOCKED[a["state"]][1] if a["state"] in BLOCKED else f"{effect}."
        if a["state"] == "recent":
            why += " It starts unticked because the project changed in the last 7 days."
        return detail(f"{what} {why}", paths=[(display_path(a["path"]), _size(a))],
                      actions=(button("Open project folder", "link", lambda: open_path(project),
                                      name=f"Open the folder of {self.projects.get(project, project)}"),))

    def _show_warnings(self):
        """One is part of the line under the headline; more are a notice."""
        if len(self.warnings) < 2:
            self.set_notice(None)
            return
        show = button("Show them", "secondary", lambda: text_window(
            self.get_root(), "Not checked", "\n".join(self.warnings)).present())
        self.set_notice(Notice(f"{len(self.warnings)} places could not be checked.",
                               "Vole left everything in them alone.", show))

    def _one_warning(self) -> str:
        return f" {_sentence(self.warnings[0])}" if len(self.warnings) == 1 else ""

    def _show_nothing(self):
        self.set_headline("No build output found",
                          "If your projects are somewhere else, choose the folders to look through."
                          + self._one_warning())
        self.set_buttons(self.folders_btn, self.again_btn)
        self._show_kinds()
        self.set_nav("")
        self._say_where()
        self.set_stamp("Scanned")

    def _ticked(self):
        """The user ticked something. What they untick stays unticked in the
        next scan; a tick on a recent folder does not stay."""
        for row in self.table.choices():
            if row.data["state"] == "old":
                (self.unticked.discard if row.checked else self.unticked.add)(row.data["path"])
        self._update()

    def _update(self):
        """The figures follow the ticks."""
        rows = self.table.choices()
        picked = [r.data for r in self.table.picked()]
        amount = _amount(picked)
        kb, unmeasured = _sizes(picked)
        self.set_headline(f"{human_kb(kb) if kb else amount} selected" if picked else "Nothing selected")
        projects = len({os.path.dirname(r.data["path"]) for r in rows})
        if self.building:
            self.set_line("Listing what was found.")
        elif not rows:
            self.set_line("Every folder found is in use or could not be checked." + self._one_warning())
        else:
            self.set_line(f"{len(picked):,} of {plural(len(rows), 'folder')} in {plural(projects, 'project')}"
                          + (f", {unmeasured:,} of unknown size" if unmeasured else "")
                          + ". Nothing has been removed yet." + self._one_warning())
        self.remove_btn.set_label(f"Remove {amount}…" if picked else "Remove…")
        self.remove_btn.set_sensitive(bool(picked) and not self.building)
        if self.remove_btn.get_parent() is None:
            self.set_buttons(self.rescan_btn, self.remove_btn)
        self.fit()

    # ---- removal ---------------------------------------------------------
    def ask_remove(self):
        picked = sorted((r.data for r in self.table.picked()), key=lambda a: -(a["kb"] or 0))
        if not picked:
            return
        amount = _amount(picked)
        recent = sum(1 for a in picked if a["state"] == "recent")
        effects = {_kind(os.path.basename(a["path"]))[1] for a in picked}
        body = f"{next(iter(effects))}." if len(effects) == 1 else "Your tools make these folders again when you need them."
        if VENV[1] in effects and len(effects) > 1:
            body += " Python environments you create again yourself."
        body += " Your own files in the projects stay."

        def named(a):
            return f"{self.projects[os.path.dirname(a['path'])]}/{os.path.basename(a['path'])}", _size(a)

        # A remainder of one takes the room of its own name.
        few = picked if len(picked) <= 4 else picked[:3]
        others = picked[len(few):]
        rest = None
        if others:
            kb, unmeasured = _sizes(others)
            rest = (f"{len(others):,} more folders", human_kb(kb) if not unmeasured else "")
        confirm(self.get_root(), f"Permanently remove {amount}?", body, f"Remove {amount}",
                lambda: self._remove(picked), items=[named(a) for a in few], rest=rest,
                trash=f"{plural(recent, 'folder')} belong{'s' if recent == 1 else ''} to a project that changed "
                      "in the last 7 days." if recent else "")

    def _remove(self, picked: list[dict]):
        if self.job and self.job.running():
            return
        self._drop_only_file()
        # An unlistable row's path is not the folder's own, and may be the
        # name of another one.
        self.picked = [a for a in picked if a["state"] not in BLOCKED and "\n" not in a["path"]]
        # With the state this list showed: the engine keeps a folder reviewed
        # as old that was rebuilt since.
        chosen = b"".join(os.fsencode(f"{a['state']}\t{a['path']}\n") for a in self.picked)
        try:
            self.only_file = private_file("vole-purge-", chosen)
        except OSError as e:
            full = e.errno in (None, errno.ENOENT, errno.ENOSPC, errno.EDQUOT)  # ENOENT: Python tried every folder
            self.set_headline("Nothing was removed", "The disk is full, and Vole needs a little room to begin. "
                              "Use Clean first." if full else
                              f"Vole could not write down what to remove: {e.strerror}.")
            return
        self.stage, self.removing = "remove", True
        self.answers, self.under_way = {}, ""
        self.set_headline("Checking your projects again",
                          "Vole looks at every folder once more before it removes anything.")
        self._begin(["purge", "--yes", "--only-file", self.only_file], self._remove_done)
        self.left = Counter(os.path.dirname(a["path"]) for a in self.picked)
        self.projects = _labels(list(self.left))
        self._show_ledger(Ledger(("Project", "Result", "Removed"), noun="project", done="finished",
                                 work="Removing from", on_progress=self._count))

    def _on_removal(self, kind: str, path: str, b: str, c: str):
        project = os.path.dirname(path)
        if kind == "removing":
            self.under_way = path
            if not self.answers:
                self.set_headline("Removing build output")
            self.set_line("Stop leaves the rest alone. What is already removed does not come back.")
            self._turn_to(project)
            self.ledger.say(f"Removing {display_path(os.path.basename(path))}")
        elif kind in ("removed", "kept", "failed"):
            self.under_way = ""
            words, kb = (c, _int(b)) if kind == "removed" else (b, _int(c))
            self.answers[path] = (kind, words, kb)
            if words and kind == "removed":
                kb = 0  # not free yet: snapshots still hold it
            if project not in self.left:
                return
            self._turn_to(project)
            self.names.setdefault(project, []).append(kind)
            self.sizes[project] += kb
            self.left[project] -= 1
            gone = sum(self.sizes.values())
            if gone:
                self.set_headline(f"{human_kb(gone)} removed so far")
                self.ledger.found(human_kb(self.sizes[project]) if self.sizes[project] else "")
            if self.left[project] <= 0:
                self._project_done(project)
            else:
                have = len(self.names[project])
                self.ledger.part(have / (have + self.left[project]))

    def _project_done(self, project: str):
        kinds = Counter(self.names[project])
        words = [f"{plural(kinds['removed'], 'folder')} removed"] if kinds["removed"] else []
        words += [f"{kinds['failed']} not removed completely"] if kinds["failed"] else []
        words += [f"{kinds['kept']} kept"] if kinds["kept"] else []
        self.ledger.finish(self.projects[project], ", ".join(words),
                           human_kb(self.sizes[project]) if self.sizes[project] else "",
                           "failed" if kinds["failed"] else "done" if kinds["removed"] else "skipped")

    def _remove_done(self, rc: int):
        self._drop_only_file()
        self.set_working("")
        self.removing = False
        self._show_result(rc)

    def _show_result(self, rc: int):
        """The receipt: every folder the user agreed to has a line."""
        self.stage = "result"
        self._batch += 1
        # Without a summary the answers may still be complete.
        ended = self.summary is not None or all(a["path"] in self.answers for a in self.picked)
        stopped = bool(self.job and self.job.cancelled)
        lines: dict[tuple, dict] = {}
        total, counts = 0, Counter()
        for a in self.picked:
            state, words, kb = self._outcome(a["path"], ended)
            counts[state] += 1
            total += kb
            mark = {"removed": "done", "rotates": "done", "failed": "failed"}.get(state, "skipped")
            project = os.path.dirname(a["path"])
            line = lines.setdefault((project, mark, words), {"names": [], "kb": 0, "unknown": False})
            line["names"].append(os.path.basename(a["path"]))
            line["kb"] += kb
            line["unknown"] |= state == "removed" and a["kb"] is None
        receipt = Receipt(("Project", "Result", "Removed"))
        for (project, mark, words), line in lines.items():
            receipt.add(self.projects[project], f"{_list(line['names'])} {words}",
                        human_kb(line["kb"]) if line["kb"] else "Not known" if line["unknown"] else "",
                        state=mark, tooltip=display_path(project))
        gone = counts["removed"] + counts["rotates"]
        receipt.total(f"{plural(gone, 'folder')} removed" if gone else "No folder removed",
                      human_kb(total) if total else "")
        self.set_body(receipt, pin=receipt)
        self._say_result(rc, counts, total, stopped and counts["unreached"] + counts["failed"] > 0, ended)

    def _outcome(self, path: str, ended: bool) -> tuple[str, str, int]:
        """(state, words after the folder's name, KB) for a folder that was
        ticked, whether or not the engine said what became of it."""
        kind, words, kb = self.answers.get(path, ("", "", 0))
        if kind == "removed":
            # Snapshots still hold it, so the space is not counted as free.
            return ("rotates", f"removed, {human_kb(kb)} returns as snapshots rotate", 0) if words else (
                "removed", "removed", kb)
        if kind == "failed":
            if "interrupted" in words:
                return "failed", "partly removed, then stopped" if kb else "interrupted, may be partly removed", kb
            return "failed", "not removed completely", kb
        if kind == "kept" and words != UNTOUCHED:
            return "kept", f"kept: {REASONS.get(words, words)}", 0
        if path == self.under_way:
            return "failed", "interrupted, may be partly removed", 0
        if ended and not kind and not (self.job and self.job.cancelled):
            return "kept", "kept: no longer found by the scan", 0
        return "unreached", "not reached, still there" if os.path.lexists(path) else "not reached", 0

    def _say_result(self, rc: int, counts: Counter, total: int, stopped: bool, ended: bool):
        gone, failed = counts["removed"] + counts["rotates"], counts["failed"]
        amount = human_kb(total) if total else ""
        left = counts["kept"] + counts["unreached"]
        words = []
        if stopped or not ended:
            headline = (f"Stopped after {gone} of {plural(len(self.picked), 'folder')}" if gone else
                        "Stopped before anything was removed" if not failed else
                        "Stopped, partly removed" if amount else "Stopped during the removal")
            if not stopped:
                headline = "The removal did not finish"
                words.append(why_ended(self.log, rc))
            if amount:
                words.append(f"{amount} was removed and does not come back.")
            if counts["unreached"]:
                words.append(f"{plural(counts['unreached'], 'folder')} {_was(counts['unreached'])} not touched.")
        elif failed:
            headline = f"{plural(failed, 'folder')} {_was(failed)} not removed completely"
            words.append("Files that stay are often read-only or belong to another user.")
            if amount:
                words.append(f"{amount} was removed in all.")
        elif not gone:
            headline = "Nothing was removed"
            words.append(f"{plural(left, 'folder')} {_was(left)} kept. The reason is in each row.")
        else:
            headline = f"{amount} removed" if amount else f"{plural(gone, 'folder')} removed"
            if counts["rotates"]:
                words.append("The space returns as snapshots rotate." if not counts["removed"] else
                             f"{plural(counts['rotates'], 'folder')} {'returns its' if counts['rotates'] == 1 else 'return their'} "
                             "space as snapshots rotate.")
            if left:
                words.append(f"{plural(left, 'folder')} {_was(left)} kept.")
        now = self.summary["free"] if self.summary else 0
        if now and gone and not stopped and not failed:
            words.append(f"{human_kb(now)} is free on the home disk now."
                         + (f" It was {human_kb(self.free_before)}."
                            if 0 < self.free_before and human_kb(self.free_before) != human_kb(now)
                            and self.free_before < now else ""))
        low = ended and not stopped and not failed and _disk_low()
        if low:
            words.append("That is still low.")
        self.set_headline(headline, " ".join(words))
        if failed or stopped or not ended:
            self.set_buttons(self.log_btn, self.again_btn)
        else:
            self.set_buttons(self.analyze_btn if low else self.history_btn, self.done_btn)
        self.set_status(time.strftime("Stopped at %H:%M" if stopped or not ended else "Finished at %H:%M"))

    def _drop_only_file(self):
        if self.only_file:
            try:
                os.unlink(self.only_file)
            except OSError:
                pass
            self.only_file = None


# ---- words and numbers ----------------------------------------------------
def _int(s: str) -> int:
    try:
        return int(s)
    except (TypeError, ValueError):
        return 0


def _was(n: int) -> str:
    return "was" if n == 1 else "were"


def _kind(name: str) -> tuple[str, str]:
    return KINDS.get(name, BUILD)


def _list(names: list[str]) -> str:
    return ", ".join(display_path(n) for n in names)


def _sizes(artifacts: list[dict]) -> tuple[int, int]:
    """The measured KB in all, and how many folders were not measured."""
    known = [a["kb"] for a in artifacts if a["kb"] is not None]
    return sum(known), len(artifacts) - len(known)


def _size(a: dict) -> str:
    return "Not known" if a["kb"] is None else human_kb(a["kb"])


def _amount(artifacts: list[dict]) -> str:
    """The size when all of it is known, else the number of folders."""
    kb, unmeasured = _sizes(artifacts)
    return plural(len(artifacts), "folder") if unmeasured or not kb else human_kb(kb)


def _changed(a: dict) -> str:
    """The time is the folder's own. A recent one may have changed deeper
    inside, or in the project around it: then only the week is known."""
    if a["state"] == "unknown" or not a["mtime"]:
        return "This week" if a["state"] == "recent" else ""
    if a["state"] == "recent" and time.time() - a["mtime"] >= 7 * 86400:
        return "This week"
    return ago(a["mtime"])


def _labels(projects: list[str]) -> dict[str, str]:
    """A name for each project: its folder's, with as much of the path before
    it as tells it from others of that name."""
    shown = {p: display_path(p) for p in projects}
    out = {p: s.rsplit("/", 1)[-1] or s for p, s in shown.items()}
    for depth in (2, 3):
        many = Counter(out.values())
        for p, s in shown.items():
            if many[out[p]] > 1:
                out[p] = "/".join(s.split("/")[-depth:])
    many = Counter(out.values())
    for p in projects:
        if many[out[p]] > 1:
            out[p] = shown[p]
    # Bytes that cannot be shown may leave two alike; the page needs a name for each.
    seen: Counter = Counter()
    for p in projects:
        seen[out[p]] += 1
        if seen[out[p]] > 1:
            out[p] += f" ({seen[out[p]]})"
    return out


def _sentence(s: str) -> str:
    s = s.strip()
    return s if not s or s[-1] in ".!?" else s + "."


def _disk_low() -> bool:
    try:
        disk = shutil.disk_usage(os.path.expanduser("~"))
    except OSError:
        return False
    return disk.used / max(1, disk.used + disk.free) >= LOW_DISK
