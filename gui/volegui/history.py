# Vole GUI - History: what Vole removed, moved to the Trash or left alone, read
# back from the engine's operations log. Runs by day; an open run lists its
# files. Everything is named by what the log says happened, never by what was
# attempted.

from __future__ import annotations

import re
import time

from gi.repository import Gio, GLib

from .engine import NO_REASON
from .util import display_path, plural, toast
from .widgets import NBSP, Column, Page, SearchField, Table, Tag, button, detail, text

LIMIT = 200      # the most the engine gives: runs, and changes over all runs
IN_A_RUN = 60    # files an open run lists; the log has the rest
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
# The engine's commands under the names of the pages
COMMANDS = {"clean": "Clean", "purge": "Build output", "uninstall": "Uninstall", "optimize": "Optimize",
            "analyze": "Analyze", "remove": "Remove Vole"}
# action: (in a sentence, heading of the list, what became of one file)
ACTIONS = {
    "failed": ("failed", "Failed", "could not be removed"),
    "task_failed": ("failed", "Failed", "did not finish"),
    "removed": ("removed", "Removed", "removed"),
    "trashed": ("moved to Trash", "Moved to Trash", "moved to Trash"),
    "rebuilt": ("rebuilt", "Rebuilt", "rebuilt"),
    "disabled": ("switched off", "Switched off", "switched off"),
    "enabled": ("switched on again", "Switched on again", "switched on again"),
    "other": ("changed", "Changed", "changed"),
    "skipped": ("left alone", "Left alone", "left alone"),
}
# The log's short reasons, as a sentence would say them
REASONS = {"refused": "Vole's safety rules refused it", "interrupted": "Stopped halfway",
           "partly removed": "Partly removed", "trash-failed": "Could not be moved to the Trash",
           "protected": "Protected", "task outcome": ""}
PACKAGES = {"apt": "Debian package", "pacman": "Pacman package", "snap": "Snap", "flatpak": "Flatpak"}
# Rows of Clean that another tool does: the log has its command, not the row's name
TOOLS = (("apt-get autoclean", "Package cache"), ("paccache", "Package cache"), ("journalctl", "Journal logs"),
         ("uv cache prune", "uv cache"), ("go clean -modcache", "Go module cache"),
         ("flatpak uninstall", "Unused Flatpak runtimes"))
SIZE = re.compile(r"(\d+(?:\.\d+)?)([KMGT]?B)")


# ---- the log in words ----------------------------------------------------------
def when(stamp: str) -> time.struct_time | None:
    try:
        return time.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def day_of(stamp: str) -> str:
    """Today, Yesterday, Monday 21 December, 3 March 2025. In English like the
    rest of the app, so not strftime, which follows the system's language."""
    t, now = when(stamp), time.localtime()
    if t is None:
        return "Date not known"
    noon = [int(time.mktime((d.tm_year, d.tm_mon, d.tm_mday, 12, 0, 0, 0, 0, -1))) for d in (t, now)]
    days = round((noon[1] - noon[0]) / 86400)
    if days in (0, 1):
        return ("Today", "Yesterday")[days]
    date = f"{t.tm_mday} {MONTHS[t.tm_mon - 1]}"
    return f"{WEEKDAYS[t.tm_wday]} {date}" if t.tm_year == now.tm_year else f"{date} {t.tm_year}"


def _key(entry: dict) -> tuple:
    """Which run a run or a change belongs to."""
    return entry.get("command"), entry.get("run_id")


def _action(op: dict) -> str:
    action = (op.get("action") or "").lower()
    return action if action in ACTIONS else "other"


def subject(op: dict) -> str:
    """What a change was about: a path, a package, a task."""
    path = op.get("path") or ""
    kind, _, name = path.partition(":")
    if name and op.get("command") == "uninstall" and kind in (*PACKAGES, "systemd --user"):
        return name.strip()
    return display_path(path)


def remark(op: dict) -> str:
    """What the log says besides: a rule, a size, a reason."""
    words = op.get("detail") or ""
    kind = (op.get("path") or "").partition(":")[0]
    if op.get("command") == "uninstall" and kind in PACKAGES:
        return PACKAGES[kind]
    if words == "interrupted" and _action(op) != "failed":
        return ""  # the run was stopped, but this one had gone completely
    if size := SIZE.fullmatch(words):
        return NBSP.join(size.groups())
    if words not in REASONS and _action(op) not in ("skipped", "failed"):
        return words  # the name of a rule or a program, as it writes itself
    words = REASONS.get(words, words)
    return words[:1].upper() + words[1:]


def short_name(op: dict) -> str:
    """The same in a few words, for the row of a run."""
    name = subject(op)
    if "/" not in name:
        return name
    folder, _, base = name.rstrip("/").rpartition("/")
    if op.get("command") == "purge" and folder.strip("~/"):  # every project has a node_modules
        return f"{base} in {folder.rpartition('/')[2]}"
    return base


def rule_name(op: dict) -> str:
    """The row of Clean a change belongs to, or "" when the log gives a reason
    in its place."""
    words = op.get("detail") or ""
    if words in REASONS:
        return ""
    return next((name for command, name in TOOLS if words.startswith(command)), words)


def partly(op: dict) -> bool:
    """Whether a removal failed after it had deleted something."""
    return _action(op) == "failed" and op.get("detail") in ("partly removed", "interrupted")


def summary(run: dict, ops: list[dict]) -> tuple[str, int]:
    """What a run did, in one line, and how much of it failed."""
    if len(ops) >= int(run.get("operation_count") or 0) and ops:
        counts: dict[str, int] = {}
        for op in ops:
            counts[_action(op)] = counts.get(_action(op), 0) + 1
    else:  # its files are too far back: the totals are still exact
        counts = {k: int(v or 0) for k, v in (run.get("actions") or {}).items() if k in ACTIONS}
        ops = []
    failed = counts.pop("failed", 0) + counts.pop("task_failed", 0)
    if len(ops) == 1 and run.get("command") != "clean":
        became = "partly removed" if partly(ops[0]) else ACTIONS[_action(ops[0])][2]
        return f"{short_name(ops[0])} {became}", failed
    parts = [(a, n) for a in ACTIONS if (n := counts.get(a, 0))]
    if not parts:
        # rm may have deleted files before it failed, and the log does not
        # always say so: never claim that nothing was removed.
        if failed and run.get("command") == "optimize":
            return f"{plural(failed, 'task')} did not finish", failed
        words = "Partly removed" if any(map(partly, ops)) else "Nothing was removed completely"
        return (words if failed else "No changes"), failed
    # Clean's log names the rule of each file, which says more than the file.
    removed = [o for o in ops if _action(o) in ("removed", "trashed")]
    names = list(dict.fromkeys((rule_name(o) if o.get("command") == "clean" else "") or short_name(o)
                               for o in removed))
    if len(names) > 4:
        names[3:] = [f"{len(names) - 3} more"]
    if len(names) > 1:
        names = [", ".join(names[:-1]) + " and " + names[-1]]
    # Clean's receipt counts its rows as items; the log has what was in them.
    # What another tool did has one line in it, whatever the number of files.
    files = run.get("command") == "clean"
    tools = sum(1 for o in ops if _action(o) == parts[0][0]
                and any((o.get("detail") or "").startswith(command) for command, _name in TOOLS))
    words = []
    for i, (action, n) in enumerate(parts):
        many = f"{n:,}" if i else plural(n, "item")
        if files and not i and n > tools:
            many = plural(n - tools, "file or folder", "files and folders")
            many += f" and {plural(tools, 'other item')}" if tools else ""
        words.append(f"{many} {ACTIONS[action][0]}")
    # The names last: they are what a narrow column may cut off.
    said = ", ".join(words)
    if names:
        others = [a for a, _n in parts if a not in ("removed", "trashed")]
        said += f": {names[0]}" if not others else (
            f". {'Moved or removed' if counts.get('trashed') else 'Removed'}: {names[0]}")
    return said, failed


# ---- the page -----------------------------------------------------------------------
# What will be here, for a computer where nothing is yet
RECORDED = (("Clean", "Every file and folder it removes, and the items of the Trash it empties"),
            ("Apps", "Apps that were uninstalled and the leftovers that went with them"),
            ("Build output", "Folders it removes from your projects"),
            ("Analyze", "What you move to the Trash"),
            ("Optimize", "What it rebuilds, and tasks that failed"))


class HistoryPage(Page):
    def __init__(self, app):
        super().__init__("History")
        self.app = app
        self.engine = app.engine
        self.loading = self.loaded = False
        self.data: dict | None = None
        self.day = ()  # the date the list was made on: "Today" is another day tomorrow
        self.log = ""
        self.files: dict[tuple, list[dict]] = {}  # (command, run id): its changes, oldest first
        self.table = Table([Column("name", "Run", 196), Column("text", "What happened", under=True),
                            Column("time", "Time", 64, "end", tone="vole-t2")], expand=True, name="Runs")
        self.more = text("", "vole-cap", "vole-t2", wrap=True)
        self.search = SearchField("Search files and folders", self._search)
        self.log_button = button("Open log", "secondary", self.open_log)
        self.query = ""
        self._opened: set[tuple] = set()  # what the user had open before searching
        self.set_headline("Reading…", "")

    # ---- hooks -----------------------------------------------------------
    def on_shown(self):
        # Every other page adds to it.
        self.load()

    def refresh(self):
        self.load()

    # ---- reading ---------------------------------------------------------
    def load(self):
        if self.loading:
            return
        self.loading = True
        if not self.loaded:
            self.set_headline("Reading…", "")
            self.set_buttons()
        self.engine.call_async(lambda: self.engine.history(LIMIT), self._loaded)

    def _loaded(self, data, error):
        self.loading = False
        if error is not None:
            self._failed(str(error))
            return
        # The same again: leave open rows and the place in the list alone.
        today = time.localtime()[:3]
        if self.loaded and data == self.data and today == self.day:
            return
        self.loaded, self.data, self.day = True, data, today
        self.log = (data.get("logs") or {}).get("operations") or ""
        self.files = {}
        for op in reversed(data.get("operations") or []):
            self.files.setdefault(_key(op), []).append(op)
        self._show(data.get("sessions") or [])

    def _failed(self, why: str):
        self.loaded, self.data = False, None
        self.set_headline("History could not be read", why.strip() or NO_REASON)
        self.set_buttons(button("Try again", "primary", self.load))
        self.set_tools()
        self.set_body()
        self.set_status()

    # ---- showing -----------------------------------------------------------
    def _show(self, runs: list[dict]):
        self.set_status(f"Log: {display_path(self.log)}" if self.log else "")
        if not runs:
            self.set_headline("Nothing recorded yet", "What Vole removes, moves to the Trash or refuses to touch will be "
                              "listed here.")
            self.set_buttons(button("Open Clean", "primary", lambda: self.app.show_page("clean")))
            self.set_tools()
            table = Table([Column("name", "Page", 172), Column("text", "What it writes down", under=True)])
            for name, what in RECORDED:
                table.add({"name": name, "text": what})
            self.set_body(table, text("The list is kept in a log on this computer and is sent nowhere.",
                                      "vole-cap", "vole-t2", wrap=True), pin=table)
            return
        if not self.table.rows:
            self._opened = {_key(runs[0])}  # the latest run is what people come for
        elif not self.query:
            self._opened = {r.data for r in self._runs() if r.is_open}
        # A run that was only refused things changed nothing. One that failed
        # did when the log says so, and otherwise may have.
        changed = next((r for r in runs if any((r.get("actions") or {}).get(a) for a in
                                               ("removed", "trashed", "other"))
                        or any(map(partly, self.files.get(_key(r), [])))), None)
        failed = any((r.get("actions") or {}).get("failed") for r in runs if r.get("command") in ("clean", "purge"))
        headline = "Nothing removed completely so far" if failed else "Nothing removed so far"
        if changed is not None and (t := when(changed.get("started_at", ""))):
            day = day_of(changed["started_at"])
            # Without its weekday, which the list has: at large text a headline has little room.
            if day in ("Today", "Yesterday"):
                day = day.lower()
            else:
                day = "on " + (day.partition(" ")[2] if day[0].isalpha() else day)
            headline = f"Last change {day} at {t.tm_hour:02}:{t.tm_min:02}"
        self.set_headline(headline,
                          "What Vole removed, moved to the Trash or left alone. Open a run to see its files.")
        self.set_buttons(self.log_button)
        self.set_tools(self.search)
        self.table.clear()
        group, last = None, ""
        for run in runs:
            day = day_of(run.get("started_at", ""))
            if group is None or day != last:
                group, last = self.table.add_group({"name": day}, open=True), day
            self._add(group, run)
        left_out = len(runs) >= LIMIT
        self.more.set_text(f"These are the latest {LIMIT} runs. The log goes back further.")
        self.set_body(self.table, *([self.more] if left_out else []), pin=self.table)
        self._search(self.query, again=True)

    def _add(self, group, run: dict):
        words, failed = summary(run, self.files.get(_key(run), []))
        t = when(run.get("started_at", ""))
        name = run.get("command") or ""
        group.add({"name": COMMANDS.get(name, name.capitalize()), "text": words,
                   "time": f"{t.tm_hour:02}:{t.tm_min:02}" if t else ""},
                  tag=Tag(f"{failed:,} failed", "cross", "redtx") if failed else None,
                  detail=lambda: self._files(run), data=_key(run))

    def _runs(self) -> list:
        return [r for r in self.table.all_rows() if r.group is not None]

    def _matching(self, ops: list[dict]) -> list[dict]:
        query = self.query.casefold()
        return [o for o in ops if query in f"{subject(o)}\n{remark(o)}".casefold()] if query else ops

    def _files(self, run: dict) -> list:
        """What an open run shows: its files by what became of them."""
        ops = self.files.get(_key(run), [])
        shown = self._matching(ops) or ops
        out, room = [], IN_A_RUN
        for action, (_, heading, _) in ACTIONS.items():
            some = [o for o in shown if _action(o) == action]
            if not some or room <= 0:
                continue
            lb = text(heading, "vole-cap", "vole-b", "vole-t2")
            lb.set_margin_top(10 if out else 2)
            lb.set_margin_bottom(2)
            out.append(lb)
            out += detail(paths=[(subject(o), remark(o)) for o in some[:room]])
            room -= len(some)
        buttons = []
        if any(_action(o) == "trashed" for o in shown):
            buttons.append(button("Open the Trash", "link", self.open_trash))
        # Not listed: more than fit, or older than what the engine gives.
        missing = max(0, len(shown) - IN_A_RUN) + max(0, int(run.get("operation_count") or 0) - len(ops))
        if missing and shown is not ops:
            missing = 0
        if missing:
            lb = text(f"{missing:,} more" if out else
                      f"Only the latest {LIMIT} changes are listed here, and newer runs made those. The log has the rest.",
                      "vole-cap", "vole-t2", wrap=True)
            lb.set_margin_top(6)
            out.append(lb)
            buttons.append(button("Open log", "link", self.open_log, name="Open the log for the rest"))
        return out + detail(actions=tuple(buttons))

    # ---- searching ---------------------------------------------------------
    def _search(self, query: str, again: bool = False):
        """Show the runs with a matching file, opened, with just those files;
        without a search, what was open before."""
        if query == self.query and not again:
            return
        rows = self._runs()
        if not self.query and not again:
            self._opened = {r.data for r in rows if r.is_open}
        self.query = query
        hits = {r.data for r in rows if self._matching(self.files.get(r.data, []))} if query else self._opened
        for row in rows:
            files = row.detail
            row.set_open(False)
            row.set_detail(files)  # made again for this search when it opens
            row.set_open(row.data in hits)
        for day in self.table.rows:
            n, all_of_it = sum(r.data in hits for r in day.items), plural(len(day.items), "run")
            day.set(text=f"{n} of {all_of_it}" if query and n < len(day.items) else all_of_it)
        self.table.set_placeholder(f"No match in the latest {LIMIT} changes. The log may go back further.")
        self.table.set_filter((lambda r: r.group is not None and r.data in hits) if query else None)

    # ---- opening -------------------------------------------------------------
    def open_log(self):
        self._launch(Gio.File.new_for_path(self.log).get_uri(), f"No app opened the log. It is {display_path(self.log)}")

    def open_trash(self):
        self._launch("trash:///", "No app here can show the Trash")

    def _launch(self, uri: str, problem: str):
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error:
            toast(self, problem)
