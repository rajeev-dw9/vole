# Vole GUI - Optimize: refresh caches and report what needs attention.
#
# The engine's optimize needs no administrator access. What would need it is
# reported with the command to run, never run for the user. The engine
# announces its tasks, so the list on screen is complete from the start; a run
# that was stopped or broke off shows what it had done until then.

from __future__ import annotations

import re
import shutil
import time

from gi.repository import Gtk

from .ledger import Ledger
from .util import confirm, plural, text_window, why_ended
from .widgets import NBSP, Column, Page, Table, button, text

# The engine's name of a task: its name here, what it does and why, and
# whether it changes anything.
TASKS = {
    "Font Cache Refresh": ("Font cache", "Lists your fonts again, so that new ones show up in apps", True),
    "App Launchers": ("App launchers", "Updates the launcher index and finds launchers whose app is gone", True),
    "Icon Cache Refresh": ("Icon cache", "Lists your own icon themes again, so that changed icons show up", True),
    "Browser Databases": ("Browser databases", "Compacts databases of closed browsers. Nothing in them is lost", True),
    "Autostart Entries": ("Autostart entries", "Finds login programs that are no longer there", False),
    "Failed Services": ("Failed services", "Finds background services that stopped with an error", False),
    "Orphan Packages": ("Orphan packages", "Finds packages that nothing needs any more", False),
    "Package Database Lock": ("Package lock", "Finds a lock left behind by an interrupted update", False),
    "Pending Config Merges": ("Pending settings", "Finds new system settings files that wait for your decision", False),
    "Pending Debian Config Merges": ("Pending apt settings", "Finds new Debian settings files that wait for your "
                                     "decision", False),
    "Packages To Rebuild": ("Packages to rebuild", "Finds AUR packages built for a library that has changed", False),
    "Unowned Files": ("Unowned files", "Finds system files that belong to no package", False),
    "Unneeded Packages": ("Unneeded packages", "Finds packages that nothing needs any more", False),
    "Leftover Package Configs": ("Leftover settings", "Finds settings of packages you have removed", False),
    "Disk TRIM": ("SSD trim", "Checks that the SSD learns about freed space, which keeps it fast", False),
    "Power Management": ("Power management", "Finds power managers that override each other", False),
    "Home Folder Ownership": ("Home folder", "Finds files of yours that belong to the administrator", False),
    "Broken Links": ("Broken links", "Finds links in your home folder that lead nowhere", False),
}
PACMAN = ("Orphan Packages", "Package Database Lock", "Packages To Rebuild", "Unowned Files")
APT = ("Unneeded Packages", "Leftover Package Configs")

# outcome -> (order on the page, mark, state in words)
STATES = {
    "failed": (0, "cross", "Failed"),
    "attention": (1, "warn", "Needs attention"),
    "ready": (2, "none", "Ready to run"),
    "applied": (2, "check", "Done"),
    "stopped": (2, "dash", "Stopped"),
    "unchanged": (3, "check", "Nothing to do"),
    "skipped": (4, "dash", "Skipped"),
    "unavailable": (4, "dash", "Not checked"),
    "": (5, "none", "Not reached"),
}
WARNING = "◎"  # how the engine marks a finding in its own report


class OptimizePage(Page):
    def __init__(self, app):
        super().__init__("Optimize")
        self.app = app
        self.engine = app.engine
        self.job = None
        self.stage = ""               # start, busy, result or failed
        self.dry = True
        self.log: list[str] = []
        self.tasks: list[dict] = []  # {name, lines: [(kind, text)], outcome}
        self.current: dict = {"name": "", "lines": [], "outcome": ""}
        self.info: list[str] = []
        self.summary = None
        self.table: Table | None = None
        self.ledger: Ledger | None = None

        self.check_btn = button("Check", "primary", self.preview)
        self.now_btn = button("Optimize now…", "secondary", self.ask_run)
        self.stop_btn = button("Stop", "secondary", self.stop)
        self.again_btn = button("Check again", "secondary", self.preview)
        self.again_primary = button("Check again", "primary", self.preview)
        self.apply_btn = button("Optimize…", "primary", self.ask_run)
        self.done_btn = button("Done", "primary", self._show_start)
        self.log_btn = button("Show log", "secondary", lambda: text_window(
            self.get_root(), "Optimize log", "\n".join(self.log)).present())
        self._show_start()

    # ---- hooks -----------------------------------------------------------
    def preview(self):
        self.run(dry=True)

    def refresh(self):
        self.run(dry=True)

    def on_close(self):
        if self.job and self.job.running():
            self.job.cancel()

    def danger(self) -> str:
        return "optimizing" if not self.dry and self.job and self.job.running() else ""

    # ---- before a check --------------------------------------------------
    def _show_start(self):
        self.stage = "start"
        self.set_headline("Refresh caches and find small problems",
                          "A check changes nothing. Vole never asks for your password here.")
        self.set_buttons(self.now_btn, self.check_btn)
        table = Table([Column("name", "Task", 184), Column("text", "What it does", under=True),
                       Column("state", "Effect", 124)], name="Tasks")
        pacman = shutil.which("pacman") is not None
        apt = shutil.which("apt-get") is not None and shutil.which("dpkg-query") is not None
        for name, (label, what, changes) in TASKS.items():
            if (name in PACMAN and not pacman) or (name in APT and not apt) or (
                    name == "Pending Config Merges" and not (pacman or apt)) or (
                    name == "Pending Debian Config Merges" and not (pacman and apt)):
                continue
            table.add({"name": label, "text": what, "state": "Makes changes" if changes else "Only looks"})
        self.set_body(table, pin=table)
        self.set_status("Vole only reports the problems it finds. It does not change them.")

    # ---- a run of the engine ---------------------------------------------
    def ask_run(self):
        confirm(self.get_root(), "Optimize now?",
                "Vole refreshes the font, launcher and icon caches and compacts the databases of browsers "
                "that are closed. Everything else is only reported.", "Optimize",
                lambda: self.run(dry=False), destructive=False)

    def stop(self):
        if self.job:
            self.job.cancel()
        self.stop_btn.set_sensitive(False)
        self.set_line("Stopping." if self.dry else "Stopping. What is already done stays done.")

    def run(self, dry: bool):
        if self.job and self.job.running():
            return
        self.dry, self.stage = dry, "busy"
        self.tasks, self.info, self.log, self.summary = [], [], [], None
        self.current = {"name": "", "lines": [], "outcome": ""}
        if dry:
            self.set_headline("Checking this computer", "Nothing is being changed.")
        else:
            self.set_headline("Optimizing", "Browsers that are open are left alone.")
        self.stop_btn.set_sensitive(True)
        self.set_buttons(self.stop_btn)
        self.set_status(time.strftime("Started at %H:%M"))
        self.set_working("Checking" if dry else "Working")
        self.ledger = Ledger(("Task", "Result", ""), noun="task", done="checked" if dry else "finished",
                             work="Checking" if dry else "Working on", on_progress=self._count)
        self.set_body()  # the list comes with the engine's plan, right away
        self.job = self.engine.stream(["optimize"] + (["--dry-run"] if dry else []),
                                      self._on_record, self.log.append, self._done)

    def _count(self, done: int, total: int):
        if self.job is not None and self.stage == "busy":
            self.set_working(f"{done} of {total}" if total else "Checking" if self.dry else "Working")

    def _on_record(self, rec: list[str]):
        kind = rec[0]
        if kind == "plan" and len(rec) >= 2:
            self.tasks = [{"name": name, "lines": [], "outcome": ""} for name in rec[1:]]
            self.ledger.begin([_label(name) for name in rec[1:]])
            self.set_body(self.ledger, pin=self.ledger)
        elif kind == "task" and len(rec) >= 2:
            if self._task(rec[1]) is None:
                self.tasks.append({"name": rec[1], "lines": [], "outcome": ""})
            self.current = self._task(rec[1])
            self.ledger.start(_label(rec[1]))
        elif kind == "line" and len(rec) >= 3 and self.ledger.current:
            self.current["lines"].append((rec[1], _units(rec[2])))
        elif kind == "outcome" and len(rec) >= 3:
            task = self._task(rec[1])
            if task is not None:
                task["outcome"] = "ready" if self.dry and rec[2] == "applied" else rec[2]
                self._finished(task)
        elif kind == "info" and len(rec) >= 2:
            self.info.append(rec[1])
        elif kind == "summary" and len(rec) >= 8:
            self.summary = rec[1:]

    def _task(self, name: str) -> dict | None:
        return next((t for t in self.tasks if t["name"] == name), None)

    def _finished(self, task: dict):
        _order, mark, state = _state(task)
        label = _label(task["name"])
        self.ledger.finish(label, _result(task) or state, state={"cross": "failed", "dash": "skipped"}.get(mark, "done"))
        # Here the mark says that the check is over, also when there is something to run.
        self.ledger.rows[label].mark.set_kind("check" if mark == "none" else mark)

    def _done(self, rc: int):
        self.set_working("")
        started = bool(self.current["name"])
        if self.job and self.job.cancelled and (self.dry or not started):
            self._show_start()  # nothing had been changed
        elif self.summary is None and (self.dry or not started):
            self.stage = "failed"
            self.set_headline("The check did not finish" if self.dry else "Optimize did not start",
                              why_ended(self.log, rc))
            self.set_buttons(self.log_btn, self.again_primary)
            self.ledger.fail("Stopped here")
            self.set_status("Nothing was changed")
        else:
            if started and not self.current["outcome"]:
                self.current["outcome"] = "stopped"
            self._show_result(rc)

    # ---- result ----------------------------------------------------------
    def _show_result(self, rc: int = 0):
        self.stage = "result"
        count = {k: sum(1 for t in self.tasks if t["outcome"] == k) for k in STATES}
        pressure = [_plain(line) for line in self.info if line.strip().startswith(WARNING)]
        ready = applied = sum(map(_changed, self.tasks))  # in a check: would change
        # The rows say "Needs attention" for some of those: these are named.
        plain = count["ready"] + count["applied"]
        also = [_label(t["name"]) for t in self.tasks if t["outcome"] == "attention" and _changed(t)]
        done = " and ".join([plural(plain, "task")] * bool(plain) + also) if len(also) < 2 else plural(applied, "task")
        failed = count["failed"]
        needs = count["attention"] + len(pressure)
        need = f"{plural(needs, 'thing')} need{'s' if needs == 1 else ''} your attention"
        # Without a summary the answers may still be complete.
        stopped = self.summary is None and count[""] + count["stopped"] > 0
        if stopped:
            finished = len(self.tasks) - count[""] - count["stopped"]
            headline = (f"Stopped after {finished} of {plural(len(self.tasks), 'task')}" if finished else
                        f"Stopped during {_label(self.current['name'])}")
            words = [] if self.job and self.job.cancelled else [why_ended(self.log, rc)]
            if applied:
                words.append(f"{plural(applied, 'task')} made changes, and those stay.")
            partly = [_label(t["name"]) for t in self.tasks if t["outcome"] in ("stopped", "failed") and _changes(t)]
            if partly:
                words.append(f"{' and '.join(partly)} may be partly done.")
            if not words or not (applied or partly):
                words.append("Nothing had been changed.")
            elif count[""]:
                words.append("The rest was not reached.")
            line = " ".join(words)
        elif self.dry:
            headline = f"{plural(failed, 'task')} failed" if failed else need if needs else (
                f"{done} ready to run" if ready else "Everything is in order")
            line = "Nothing has been changed yet." if ready else "There is nothing to refresh."
            if ready and (failed or needs):
                line = f"{done} {'is' if ready == 1 and done[-1] != 's' else 'are'} ready to run. {line}"
        else:
            headline = f"{plural(failed, 'task')} failed" if failed else (
                f"{done} done" if applied else "Nothing had to be done")
            line = f"{need}. Vole only reports {'it' if needs == 1 else 'them'}." if needs else (
                "Nothing needs your attention.")
            if failed and applied:
                line = f"{done} done. {line}"
        self.set_headline(headline, line)

        self.table = table = Table([Column("name", "Task", 176), Column("text", "Result", under=True),
                                    Column("state", "State", 124)], expand=True, lead=16, name="Result")
        rows = [(1, "warn", "Needs attention", "Performance", line, None) for line in pressure]
        for t in self.tasks:
            order, mark, state = _state(t)
            rows.append((order, mark, state, _label(t["name"]), _result(t), t))
        rows.sort(key=lambda r: r[0])
        before, first = None, True
        for order, mark, state, label, result, task in rows:
            row = table.add({"name": label, "text": result, "state": state}, mark=mark,
                            detail=(lambda t=task: self._detail(t)) if task else self._pressure_detail)
            row.set_tone("state", {"cross": "redtx", "warn": "warn"}.get(mark, "t2"))
            # A line where the state changes, so that each kind reads as one block.
            row.ruled = before is not None and order != before
            if order <= 1 and first:
                row.set_open(True)  # the first finding shows where the command is
                first = False
            before = order
        table.list.invalidate_headers()
        self.set_body(table, pin=table)
        self.set_status("")
        if stopped or failed:
            self.set_buttons(self.log_btn, self.again_primary)
        elif self.dry:
            self.set_buttons(*((self.again_btn, self.apply_btn) if ready else (self.again_primary,)))
        else:
            self.set_buttons(self.again_btn, self.done_btn)
        if self.dry:
            self.set_stamp("Checked")
        else:
            self.set_status(time.strftime("Stopped at %H:%M" if stopped else "Finished at %H:%M"))

    def _detail(self, task: dict) -> list:
        """What the task is for, then the rest of what the engine said: the
        things it found, and the command that deals with them."""
        out = []
        what = TASKS.get(task["name"], ("", "", False))[1]
        if what:
            out.append(text(f"{what}.", "vole-t2", wrap=True))
        # The row itself says the main line; what belongs to it follows it.
        lines, shown = task["lines"], _result(task)
        at = next((i for i, (_kind, line) in enumerate(lines) if line == shown), -1)
        if len(shown) > 50:  # may be cut short in the row
            out.append(text(f"{shown}.", "vole-t1", wrap=True, selectable=True))
        for kind, line in lines[at + 1:] + lines[:max(at, 0)]:
            lb = text(line, *(("vole-mono", "vole-t2") if kind == "sub" else ("vole-t1",) if kind == "hint" else
                              ("vole-t2",)), wrap=True, selectable=True)
            out.append(lb)
        for lb in out:
            lb.set_max_width_chars(84)
            lb.set_margin_bottom(6)
        return out

    def _pressure_detail(self) -> list:
        lb = text("How busy this computer was in the last minute. Status shows what is running now.", "vole-t2",
                  wrap=True)
        lb.set_margin_bottom(6)
        row = button("Open Status", "link", lambda: self.app.show_page("status"))
        row.set_halign(Gtk.Align.START)
        return [lb, row]


# ---- words ------------------------------------------------------------------
def _label(name: str) -> str:
    """The engine's names are titles; the app writes sentences."""
    return TASKS[name][0] if name in TASKS else name[:1] + name[1:].lower()


def _state(task: dict) -> tuple[int, str, str]:
    return STATES.get(task["outcome"], STATES["unchanged"])


def _changes(task: dict) -> bool:
    """Whether the task is one that changes anything. One the app does not
    know is taken for one."""
    return TASKS.get(task["name"], ("", "", True))[2]


def _changed(task: dict) -> bool:
    """Whether it did change something, or would after a check. One with a
    finding may have done so too, and then says what."""
    if task["outcome"] in ("applied", "ready"):
        return True
    return task["outcome"] == "attention" and _changes(task) and any(
        kind == "done" and not line.startswith("Already") for kind, line in task["lines"])


def _result(task: dict) -> str:
    """The line that explains the outcome."""
    if task["outcome"] == "stopped":
        return "May be partly done" if _changes(task) else "Had not finished. It changes nothing"
    order = ("warn", "done", "note") if task["outcome"] in ("attention", "failed") else ("done", "note", "warn")
    return next((line for kind in order for k, line in task["lines"] if k == kind), "")


def _units(line: str) -> str:
    """The engine writes 20.5MB, the app 20.5 MB."""
    return re.sub(r"(?<=\d)([KMGT]?B)\b", NBSP + r"\1", line)


def _plain(line: str) -> str:
    return line.strip().lstrip(WARNING + " ")
