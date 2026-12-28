# Vole GUI - Clean: scan, review, confirm, remove, receipt.
#
# The scan is the engine's own dry run. A real run is told exactly what was
# ticked: `clean --only <key>` for every ticked row, `--trash-before` the moment
# the scan began, and `--only-listed` the file in which the scan wrote down every
# path it offered (`--save-list`). So what appeared in a folder since then stays.
# Rows a tool cleans itself (uv, Go, the System area) have no such list. The
# engine still decides everything again right before it removes anything.
#
# Both runs are shown as a ledger: the engine announces the areas it will
# visit (`plan`) and says when it is done with each. The numbers are its own.

from __future__ import annotations

import errno
import os
import re
import shutil
import signal
import time

from gi.repository import Gdk, Gio, Gtk

from . import consequences as say
from .engine import private_file
from .ledger import Ledger, Receipt
from .util import confirm, human_bytes, human_kb, open_path, plural, text_window, toast
from .widgets import H, Column, ItemRow, Lock, Notice, Page, Table, button, describe, detail, printable, text

SCAN_LINE = "A scan finds files that are safe to remove. It changes nothing."
TRUST = "Documents, photos and passwords are never part of a scan."
LEFT_ALONE = "Left alone"
STOPPED = (130, -signal.SIGINT, -signal.SIGTERM)  # ended by a signal, "Stop" in the password dialog included

PARTLY = ("failed", "stopped")  # results that may have removed a part of a row
# A row with something removed and one of these is not removed completely.
UNFINISHED = (*PARTLY, "busy", "missed")
# A size as the engine prints it: 130.0MB.
SIZE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?([KMGT]?)B\b")

# The programs behind the engine's process names, where the name is not enough.
OWNERS = {"electron": "An Electron app", "node": "Node.js", "java": "Java", "cmd": "A program",
          "WebKitNetworkProcess": "An app with web content", "WebKitWebProcess": "An app with web content",
          "org.gradle.launcher.daemon": "Gradle", "GradleDaemon": "Gradle", "studio": "Android Studio",
          "com.intellij.idea.Main": "A JetBrains editor", "gcloud.py": "gcloud", "beam.smp": "Erlang",
          "tsserver": "TypeScript", "wineserver": "Wine", "gnome-software": "GNOME Software",
          "apt or dpkg": "Another package installation", "pacman": "Another package installation"}


class Run:
    """What the engine reported in one run, by section."""

    def __init__(self):
        self.began = int(time.time())  # until the engine says when it started
        self.sections: dict[str, list[dict]] = {}
        self.current = ""
        self.summary: dict | None = None
        self.log: list[str] = []

    def rows(self) -> list[dict]:
        return [row for rows in self.sections.values() for row in rows]

    def feed(self, rec: list[str]) -> dict | None:
        """Take one record in; the row it made, if it made one."""
        kind, a = rec[0], rec[1:] + [""] * 6
        if kind == "scan-started":
            # Never later than the start seen here: what was trashed since stays.
            self.began = min(self.began, _int(a[0]) or self.began)
        elif kind == "section":
            self.current = a[0]
            self.sections.setdefault(a[0], [])
        elif kind == "summary":
            self.summary = {"kb": _int(a[1]), "items": _int(a[2]), "free_kb": _int(a[3])}
        elif kind in ("path", "more"):
            for row in self.sections.get(self.current, []):
                if row["kind"] == "item" and row["key"] == a[0]:
                    if kind == "path":
                        row["paths"].append((a[1], _int(a[2])))
                    else:
                        row["more"] = _int(a[1])
        elif kind in ("item", "note", "review"):
            row = {"kind": kind, "section": self.current, "key": "", "label": "", "kb": 0, "needs": ""}
            if kind == "item":
                row.update(key=a[0], label=a[1], kb=_int(a[2]), count=_int(a[3]), note=a[4], needs=a[5],
                           paths=[], more=0)
            elif kind == "note":
                row.update(state=a[0], key=a[1], label=a[2], text=a[3], needs=a[4])
            else:
                row.update(text=a[0])
            self.sections.setdefault(self.current, []).append(row)
            return row
        return None


class CleanPage(Page):
    def __init__(self, app):
        super().__init__("Clean")
        self.app = app
        self.engine = app.engine
        self.job = None
        self.state = "start"  # scanning, review, stopped, failed, removing, receipt
        self.gpu = False
        self.run = Run()
        self.found = Run()                  # the scan the review shows
        self.listed: str | None = None      # the file with every path that scan offered
        self.table: Table | None = None
        self.choice: dict[str, bool] = {}   # ticks the user changed, by key
        self.kept: set[str] = set()         # rows put on the keep list since the scan
        self.opened: set[str] = set()       # rows open in the review
        self.picked: list[dict] = []        # what a real run was asked to remove
        self.again: list[dict] = []         # of those, what this run is about (Try again: some)
        self.results: dict[str, dict] = {}  # by key
        self.last: dict[str, int] = {}      # KB removed by the last run here, by section
        self.last_clean = ""
        self.asked = False
        self.free_before = 0
        self.started = 0.0

        self.remove_btn = button("Remove…", "primary", self.ask_remove)
        self._show_start()

    # ---- before a scan -----------------------------------------------------
    def on_shown(self):
        if self.state != "start":
            return
        self._show_disk()
        if not self.asked:
            self.asked = True
            self.engine.fetch(["history", "--json", "--limit", "50"], self._history)

    def _history(self, data, _error):
        """When the last clean that removed something was. The log holds no
        sizes, so none is told."""
        for run in (data or {}).get("sessions") or []:
            if run.get("command") == "clean" and (run.get("actions") or {}).get("removed") and not self.last_clean:
                try:
                    day = time.strptime(run.get("started_at", ""), "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    return
                year = "" if day.tm_year == time.localtime().tm_year else f" {day.tm_year}"
                self.last_clean = f"Last cleaned {day.tm_mday} {time.strftime('%B', day)}{year}"
                if self.state == "start":
                    self.set_status(self.last_clean)
                return

    def _show_disk(self):
        disk = home_disk()
        if disk is None:
            self.set_headline("Find files that are safe to remove", "Scanning changes nothing.")
        else:
            self.set_headline(f"{human_bytes(disk[0])} free of {human_bytes(disk[1])}", SCAN_LINE)

    def _show_start(self):
        self.state = "start"
        self._show_disk()
        self.set_notice(None)
        self.set_buttons(button("Scan", "primary", self.scan))
        table = Table([Column("name", "What Vole checks", 184), Column("text", "What it holds", under=True),
                       Column("last", "Last time" if self.last else "", 100, "end")], name="What Vole checks")
        for section in expected_sections():
            area = say.area(section)
            row = table.add({"name": area.name, "text": area.holds, "last": self._last_time(section)},
                            tag=Lock("Needs your password") if section == "System" else None)
            row.set_tone("last", "t1" if self.last.get(section) else "t3")
        self._add_shaders(table)
        self.set_body(table, text(TRUST, "vole-cap", "vole-t2", wrap=True), pin=table)
        self.set_status(self.last_clean)

    def _last_time(self, section: str) -> str:
        """What the last run here removed; blank for areas it did not visit."""
        if section not in self.last:
            return ""
        return human_kb(self.last[section]) if self.last[section] else "Nothing"

    def _add_shaders(self, table: Table):
        """Graphics shaders are the user's choice: slow to make again."""
        area = say.area("GPU shaders")
        switch = Gtk.Switch(active=self.gpu, valign=Gtk.Align.CENTER, focusable=False)
        describe(switch, f"Include {area.name.lower()}")
        word = text("", "vole-t2")
        both = Gtk.Box(orientation=H, spacing=8)
        both.append(word)
        both.append(switch)

        def follow(*_):
            self.gpu = switch.get_active()
            word.set_text("On" if self.gpu else "Off")
            # Not by a name for the row: this would keep it, and it the switch.
            describe(switch.get_ancestor(ItemRow), f"{area.name}, {area.holds}, {word.get_text()}")

        table.add({"name": area.name, "text": area.holds, "last": both},
                  on_activate=lambda: switch.set_active(not switch.get_active()))
        switch.connect("notify::active", follow)
        follow()

    # ---- the scan ------------------------------------------------------------
    def busy(self) -> bool:
        """Until the end of a run was told, not only while its process lives: a
        second run begun in between would get the first one's result."""
        return self.state in ("scanning", "removing")

    def danger(self) -> str:
        return "removing files" if self.state == "removing" else ""

    def preview(self):
        self.scan()

    def refresh(self):
        self.scan()

    def scan(self):
        """A new look, asked for by the user. What they had unticked stays
        unticked; a tick on something that is not made again does not."""
        self.choice = {key: on for key, on in self.choice.items() if not on}
        self._scan()

    def _scan(self):
        if self.busy():
            return
        self.state, self.run, self.table = "scanning", Run(), None
        self.set_nav("")
        self.kept.clear()
        self.opened.clear()
        self._drop_list()
        try:
            self.listed = private_file("vole-clean-")
        except OSError as e:
            full = e.errno in (None, errno.ENOENT, errno.ENOSPC, errno.EDQUOT)  # ENOENT: Python tried every folder
            self.state = "failed"
            self.set_notice(None)
            self.set_headline("The scan could not begin", "The disk is full, and Vole needs a little room to begin. "
                              "Empty the Trash or delete one large file first." if full else
                              f"Vole could not write down what it finds: {e.strerror}.")
            self.set_buttons(button("Scan again", "primary", self.scan))
            self.set_body(Table([Column("name", "What Vole checks")]))
            return
        self._begin(Ledger(on_progress=self._progress), expected_sections(self.gpu))
        self.set_headline("Scanning", "Nothing is being removed.")
        self.job = self.engine.stream(["clean", "--dry-run", *self._flags(), "--save-list", self.listed],
                                      self._on_record, self.run.log.append, self._scanned)

    def _drop_list(self):
        if self.listed:
            try:
                os.unlink(self.listed)
            except OSError:
                pass
            self.listed = None

    def on_close(self):
        self._drop_list()

    def _flags(self) -> list[str]:
        return ["--gpu-shaders"] if self.gpu else []

    def _begin(self, ledger: Ledger, sections: list[str]):
        """Both runs begin alike: every area on screen, waiting. The engine's
        own plan replaces the expected one a moment later."""
        self.ledger, self.started = ledger, time.time()
        self.stop_btn = button("Stop", "secondary", self.stop)
        self.set_notice(None)
        self.set_buttons(self.stop_btn)
        self.set_body(ledger, pin=ledger)
        ledger.begin([say.area(s).name for s in sections])
        self.set_status(time.strftime("Started at %H:%M"))

    def stop(self):
        if self.busy() and not self.job.cancelled:
            self.stop_btn.set_sensitive(False)
            self.set_line("Stopping…")
            self.job.cancel()

    def _progress(self, done: int, total: int):
        if self.busy():  # the ledger counts once more when a run was stopped
            self.set_working(f"{done} of {total}" if total else "Working")

    def _on_record(self, rec: list[str]):
        kind, words = rec[0], rec[1] if len(rec) > 1 else ""
        if kind == "plan":
            self.ledger.begin([say.area(s).name for s in dict.fromkeys(rec[1:])])
            return
        before = self.run.current
        row = self.run.feed(rec)
        removing = self.state == "removing"
        if kind == "section":
            if before != words and before:
                self._finish(before)
            self.ledger.start(say.area(words).name)
            if removing and not self.job.cancelled:
                self.set_line("If you stop now, what is already removed does not come back.")
            elif not self.job.cancelled:
                self.set_line(f"Checking {say.area(words).name}. Nothing is being removed.")
        elif kind == "section-end":
            if removing and not self.job.cancelled:
                self._gone_through([r for r in self.again if r["section"] == words])
            self._finish(words)
        elif kind == "check":
            self.ledger.say(f"{'Removing' if removing else 'Checking'} {row_name({'key': words, 'section': before})}")
        elif kind == "progress" and len(rec) >= 4:
            name = row_name({"key": words, "section": before})
            self.ledger.say(f"Removing {name}, {_int(rec[2]):,} of {_int(rec[3]):,}")
        elif row is not None:
            if removing:
                self._result(row)
            size = sum(r["kb"] for r in self.run.sections[row["section"]])
            if size:
                self.ledger.found(human_kb(size))
            total = sum(r["kb"] for r in self.run.rows())
            if total:
                self.set_headline(f"{human_kb(total)} {'removed' if removing else 'found'} so far")

    def _finish(self, section: str):
        """An area is through; the engine's section-end, or the next section."""
        name = say.area(section).name
        if self.ledger.current != name:
            return
        if self.state == "removing":
            words, _kb, state, _keys = self._outcome(section, self.again)
            self.ledger.finish(name, words, state=state)
        else:
            self.ledger.finish(name, found_words(section, self.run.sections.get(section, [])))

    def _announce(self, words: str):
        """The user went to another page while this one worked."""
        self.set_working("")
        if not self.get_mapped():
            toast(self, words)

    def _scanned(self, rc: int):
        self.set_working("")
        # Without the summary the engine did not get to the end, whatever it
        # says: half a scan is never offered as a whole one.
        if rc == 0 and self.run.summary is not None:
            self.found = self.run
            self._show_review()
            self._announce("The scan is finished")
        elif self.job.cancelled or rc in STOPPED:
            self.state = "stopped"
            self.ledger.stop()
            self.set_headline("Scan stopped", "Nothing was removed. A whole scan is needed to choose what to remove.")
            self.set_buttons(button("Scan again", "primary", self.scan))
            self.set_status(time.strftime("Stopped at %H:%M"))
        else:
            self._scan_failed(rc)

    def _scan_failed(self, rc: int):
        self.state = "failed"
        area = self.ledger.current
        self.ledger.fail("Stopped here")
        self.set_headline("The scan did not finish", f"{self._why(rc, area, 'checking')} Nothing was removed.")
        self.set_buttons(self._log_button(), button("Scan again", "primary", self.scan))
        self.set_status(time.strftime("Stopped at %H:%M"))
        self._announce("The scan did not finish")

    def _why(self, rc: int, area: str, doing: str) -> str:
        """The engine's own words when it refused to begin; later on its last
        line is only the row it was at. That nothing was removed the page says
        itself, and the advice after it is for a terminal."""
        if not self.run.current:
            said = [s.strip() for s in self.run.log
                    if s.strip() and not s.startswith(("Clean Your", "Dry Run", "Nothing was removed"))]
            if said:
                why = re.sub("^vole clean cannot remove files from this shell: ", "", printable(said[-1])).rstrip(".")
                return why[:1].upper() + why[1:] + "."
        where = f" while {doing} {area}" if area else ""
        how = "The system ended it" if rc < 0 or rc >= 128 else "It stopped unexpectedly"
        return f"{how}{where}."

    def _log_button(self) -> Gtk.Button:
        return button("Show log", "secondary", lambda: text_window(
            self.get_root(), "Log of this run", "\n".join(self.run.log).strip() or "There is nothing in it.").present())

    # ---- review ----------------------------------------------------------------
    def _show_review(self, order: tuple[str, bool] = ("size", True)):
        rows = [r for r in self.found.rows() if selectable(r) and r["key"] not in self.kept]
        left = left_alone(self.found, self.kept)
        self.state = "review"
        self.set_notice(None)
        table = self.table = Table(
            [Column("name", "Name", 236, sortable=True), Column("text", "If you remove it" if rows else "Reason", under=True),
             Column("size", "Size", 100, "end", sortable=True)],
            checks=True, expand=True, master=bool(rows), on_change=self._chosen, name="What the scan found")
        for section in dict.fromkeys(r["section"] for r in rows):
            self._add_area(table, section, [r for r in rows if r["section"] == section])
        table.sort_by(*order)
        if not self.opened and table.rows and table.rows[0].can_open() and table.rows[0].data is None:
            table.rows[0].set_open(True)
        if left:
            self._add_left(table, left, alone=not rows)
            table.sort_by(*order)
        for row in table.all_rows():
            if self._mark(row) in self.opened:
                row.set_open(True)
        free = human_kb(self.found.summary["free_kb"]) if self.found.summary["free_kb"] else ""
        self.set_nav(human_kb(sum(r["kb"] for r in rows)) if any(r["kb"] for r in rows) else "")
        if rows:
            self.set_body(table, pin=table)
            self.set_buttons(button("Scan again", "secondary", self.scan), self.remove_btn)
            self._show_choice()
        else:
            self._show_empty(table if left else None, len(left))
        self.set_status(f"Free now {free}" if free else "")
        self.set_stamp("Scanned", self.started)

    def _show_empty(self, table: Table | None, left: int):
        disk = home_disk()
        low = disk is not None and disk_low(*disk)
        words = "The areas Vole checks hold nothing it can remove."
        if left:
            words = f"{plural(left, 'item was', 'items were')} left alone, for the reasons below."
        if low:
            words += " The disk is low on space, so look for large files next."
        self.set_headline("Nothing to remove", words)
        again = button("Scan again", "secondary" if low else "primary", self.scan)
        self.set_buttons(again, button("Open Analyze", "primary", lambda: self.app.show_page("analyze")) if low else None)
        # Without a list the finished ledger is the proof.
        if table is not None:
            self.set_body(table, pin=table)

    @staticmethod
    def _mark(row) -> str:
        """The name of a table row that is the same after a rebuild."""
        return (row.group.values["name"] + "/" if row.group is not None else "") + str(row.values["name"])

    def _add_area(self, table: Table, section: str, rows: list[dict]):
        area, kb = say.area(section), sum(r["kb"] for r in rows)
        system = [r["needs"] == "sudo" for r in rows]
        if section == "Trash":
            row = rows[0]
            table.add_group({"name": area.name, "size": size_words(row), "text":
                             f"{plural(row['count'], 'item')} you deleted. {'It' if row['count'] == 1 else 'They'} cannot be "
                             "restored after this."},
                            check=self._ticked(row), data=row, menu=lambda: self._menu(row),
                            detail=lambda: self._detail(row), sort={"size": kb, "name": area.name})
            return
        effect = rule_of(rows[0]).effect if len(rows) == 1 else area.effect
        group = table.add_group({"name": area.name, "text": effect, "size": human_kb(kb) if kb else ""}, check=False,
                                sort={"size": kb, "name": area.name},
                                tag=Lock("Needs your password") if all(system) else None)
        for row in rows:
            name = row_name(row)
            group.add({"name": name, "text": rule_of(row).effect, "size": size_words(row)}, check=self._ticked(row),
                      data=row, sort={"size": row["kb"], "name": name}, menu=lambda row=row: self._menu(row),
                      detail=lambda row=row: self._detail(row),
                      tag=Lock("Needs your password") if row["needs"] == "sudo" and not all(system) else None)
            if not row["kb"]:
                group.items[-1].set_tone("size", "t3")

    def _ticked(self, row: dict) -> bool:
        return self.choice.get(row["key"], ticked_first(row))

    def _detail(self, row: dict) -> list[Gtk.Widget]:
        rule, extra = rule_of(row), remarks(row)
        keep = button("Always keep", "link", lambda: self._always_keep(row), name=f"Always keep {row_name(row)}",
                      tooltip="Put this on the keep list, so that Clean never offers it")
        folder = folder_of(row)
        show = button("Open folder", "link", lambda: open_path(folder), name=f"Open the folder of {row_name(row)}")
        paths = [(path, human_kb(kb)) for path, kb in row.get("paths", [])]
        # In the narrow layout the effect under the name is cut short.
        effect = f"If you remove it: {rule.effect[:1].lower()}{rule.effect[1:]}." if self.table.compact else ""
        return detail(" ".join([rule.what, *extra]), effect.replace("..", "."), paths, row.get("more", 0),
                      actions=(keep, *([show] if folder else [])))

    def _menu(self, row: dict) -> list:
        paths, folder = [path for path, _kb in row.get("paths", [])], folder_of(row)
        out = [("Always keep", lambda: self._always_keep(row))]
        if folder:
            out.append(("Open folder", lambda: open_path(folder)))
        if paths:
            out.append(("Copy paths" if len(paths) > 1 else "Copy path", lambda: self._copy("\n".join(paths))))
        return out

    def _copy(self, words: str):
        Gdk.Display.get_default().get_clipboard().set(printable(words))
        toast(self, "Copied")

    def _add_left(self, table: Table, left: list[dict], alone: bool):
        group = table.add_group({"name": LEFT_ALONE, "text": left_words(left)}, open=alone)
        for item in left:
            words, paths, act = "", [], None
            if item["why"] == "kept" and item["row"]["key"]:
                words = "Clean does not offer what is on your keep list."
                act = ("Stop keeping", lambda row=item["row"]: self._stop_keeping(row))
            elif item["command"]:
                words, paths = "Vole never removes these. In a terminal, this command does:", [(item["command"], "")]
                act = ("Copy command", lambda command=item["command"]: self._copy(command))
            elif item["folder"]:
                words = "Vole does not know which app made this folder, so it never removes it."
                act = ("Open folder", lambda folder=item["folder"]: open_path(folder))
            added = group.add(
                {"name": item["name"], "text": item["text"], "size": item["size"]}, data=item["row"],
                sort={"name": item["name"], "size": item["bytes"] or None},
                menu=[act] if act else None,
                detail=act and (lambda words=words, paths=paths, act=act, name=item["name"]: detail(
                    words, paths=paths, actions=(button(act[0], "link", act[1], name=f"{act[0]}: {name}"),))))
            added.set_tone("size", "t2")

    def _chosen(self):
        """The user ticked something: remember what differs from the default."""
        for r in self.table.choices():
            if r.checked == ticked_first(r.data):
                self.choice.pop(r.data["key"], None)
            else:
                self.choice[r.data["key"]] = r.checked
        self._show_choice()

    def _selection(self) -> list[dict]:
        return [r.data for r in self.table.picked()] if self.table is not None else []

    def _show_choice(self):
        picked, every = self._selection(), len(self.table.choices())
        kb, unsized = sum(r["kb"] for r in picked), sum(1 for r in picked if not has_size(r))
        if kb:
            headline = f"{human_kb(kb)} selected"
        else:
            headline = f"{plural(len(picked), 'item')} selected" if picked else "Nothing selected"
        line = f"{len(picked)} of {plural(every, 'item')}"
        if unsized:
            line += f", {unsized} of unknown size" if unsized < len(picked) else ", size unknown"
        elif picked and not kb:
            line += ", frees nothing"
        self.set_headline(headline, f"{line}. Nothing has been removed yet.")
        self.remove_btn.set_label(f"Remove {short_amount(picked)}…" if picked else "Remove…")
        self.remove_btn.set_sensitive(bool(picked))
        self.fit()

    # ---- the keep list -----------------------------------------------------------
    def _rebuild(self, moved: dict):
        """Show the same scan again after a row went to or from "Left alone":
        no choice is lost, nothing jumps, and the focus is on the row that
        took its place."""
        self.opened = {self._mark(r) for r in self.table.all_rows() if r.is_open} | {""}
        seen = [r for r in self.table.all_rows() if r.get_mapped() or r.data is moved]
        at = next((i for i, r in enumerate(seen) if r.data is moved), 0)
        near = [self._mark(r) for r in [*seen[at + 1:], *reversed(seen[:at])]]
        place = self.scroller.get_vadjustment().get_value()
        self._show_review(self.table.sorted)
        there = {self._mark(r): r for r in self.table.all_rows()}
        for mark in near:
            if mark in there and there[mark].grab_focus():
                break
        # Last: the focus scrolls to its row, which has no position yet.
        self.scroller.get_vadjustment().set_value(place)

    def _always_keep(self, row: dict):
        from .prefs import whitelist_add

        try:
            whitelist_add(row["key"])
        except OSError as e:
            toast(self, f"The keep list could not be changed: {e.strerror or e}")
            return
        self.kept.add(row["key"])
        self._rebuild(row)
        toast(self, f"{row_name(row)} will always be kept")

    def _stop_keeping(self, row: dict):
        from .prefs import whitelist_remove

        try:
            removed = whitelist_remove(row["key"])
        except OSError as e:
            toast(self, f"The keep list could not be changed: {e.strerror or e}")
            return
        if not removed:
            toast(self, "It is kept by a folder on your keep list. Change that in Preferences.")
        elif row["key"] in self.kept:  # kept a moment ago: its size is known
            self.kept.discard(row["key"])
            self._rebuild(row)
        else:
            self._scan()

    # ---- removing ------------------------------------------------------------------
    def ask_remove(self):
        picked = self._selection()
        if not picked or self.busy():
            return
        trash = next((r for r in picked if r["section"] == "Trash"), None)
        order = sorted((r for r in picked if has_size(r)), key=lambda r: -r["kb"])
        # A row without a size is always named, never lost in the remainder.
        unsized = [r for r in picked if not has_size(r)]
        room = len(order) if len(picked) <= 4 else max(1, 3 - len(unsized))
        top, rest = order[:room] + unsized, order[room:]
        rest_kb = sum(r["kb"] for r in rest)
        confirm(self.get_root(), f"Permanently remove {amount(picked)}?", consequence(picked),
                f"Remove {short_amount(picked)}",
                lambda: self._remove(picked),
                items=[(row_name(r), size_words(r)) for r in top],
                rest=(plural(len(rest), "more item"), human_kb(rest_kb) if rest_kb else "Frees nothing") if rest else None,
                trash="" if trash is None else
                f"Files in the Trash cannot be restored. This removes {plural(trash['count'], 'item')} from it.",
                password=any(r["needs"] == "sudo" for r in picked))

    def _remove(self, picked: list[dict]):
        if self.busy() or not picked:
            return
        disk = home_disk()
        self.picked, self.results = picked, {}
        self.free_before = disk[0] if disk else 0
        self._start_removing(picked)

    def _args(self, rows: list[dict]) -> list[str]:
        """Exactly what was ticked, and in there only what the scan saw."""
        args = ["clean", *self._flags(), "--trash-before", str(self.found.began), "--only-listed", self.listed or ""]
        for key in dict.fromkeys(r["key"] for r in rows):
            args += ["--only", key]
        return args

    def _start_removing(self, rows: list[dict]):
        """Begin a real run on these rows; "Try again" passes some of them."""
        if self.busy() or not rows:  # no row, no --only: that run would clean everything
            return
        password = any(r["needs"] == "sudo" for r in rows)
        self.state, self.again, self.run = "removing", rows, Run()
        for row in rows:  # what a first try removed still counts, and so does what it left
            old = self.results.get(row["key"], {})
            self.results[row["key"]] = {"kb": old.get("kb", 0), "count": old.get("count", 0), "state": "missed",
                                        "why": "", "before": (old.get("state", ""), old.get("why", ""))}
        self.set_nav("")
        self._begin(Ledger(("Area", "Result", "Removed"), done="finished", work="Removing",
                           nothing="Nothing was left to remove", on_progress=self._progress),
                    list(dict.fromkeys(r["section"] for r in rows)))
        self.set_headline(f"Removing {short_amount(rows)}",
                          "Nothing has been removed yet. Your password is needed first." if password
                          else "Nothing has been removed yet.")
        self.job = self.engine.stream(self._args(rows), self._on_record, self.run.log.append, self._removed,
                                      askpass=password)

    def _result(self, row: dict):
        """The engine's answer about one of the rows it was asked to remove."""
        got = self.results.get(row["key"])
        if got is None:
            return
        if row["kind"] == "item":
            got["kb"] += row["kb"]
            got["count"] += row["count"]
            got["state"] = "done"
        elif row["kind"] == "note":
            why = reason(row)
            if row["text"].endswith(" · stopped before it was finished"):
                if got["state"] != "failed":  # the user's own Stop is no failure, what failed before it is
                    got.update(state="stopped", why=why)
            elif row["state"] == "failed":
                got.update(state="failed", why=why)
            elif re.search("no space freed|size not known", row["text"]):
                got.update(state="done", why=why)
            else:  # what may be gone at another try: a program that is open, a password not given
                got.update(state="busy" if row["state"] in ("running", "unknown", "sudo") else "skipped", why=why)
        rows = [r for r in self.again if r["section"] == row["section"]]
        ready = sum(1 for r in rows if self.results[r["key"]]["state"] != "missed")
        if rows and self.ledger.current:
            self.ledger.part(ready / len(rows))

    def _removed(self, rc: int):
        self.set_working("")
        whole = rc == 0 and self.run.summary is not None
        stopped = not whole and (self.job.cancelled or rc in STOPPED)
        if whole:
            self._gone_through(self.again)
        for row in self.again:  # not reached: what an earlier try could not remove is still there
            got = self.results[row["key"]]
            if got["state"] == "missed" and got["before"][0] in PARTLY:
                got["state"], got["why"] = got["before"]
        self._show_receipt(rc, whole, stopped)
        self._announce("Removing is finished" if whole else "Removing was stopped" if stopped
                       else "Removing did not finish")

    def _gone_through(self, rows: list[dict]):
        """The engine is done with these rows. One it did not mention was not
        there any more."""
        for row in rows:
            got = self.results[row["key"]]
            if got["state"] == "missed":
                got["state"] = "done"

    def _outcome(self, section: str, rows: list[dict]) -> tuple[str, int, str, list[dict]]:
        """One area in words, the KB removed, its state, and the rows that
        were not removed or not completely."""
        rows = [r for r in rows if r["section"] == section]
        got = [(r, self.results.get(r["key"]) or {"kb": 0, "count": 0, "state": "missed", "why": ""}) for r in rows]
        gone = [r for r, g in got if g["count"] and g["state"] not in UNFINISHED]
        bad = [(r, g) for r, g in got if g["state"] in ("failed", "stopped", "busy", "skipped")]
        missed = [r for r, g in got if g["state"] == "missed"]
        said = []
        if section == "Trash" and any(g["count"] for _r, g in got):
            said.append(plural(sum(g["count"] for _r, g in got), "file or folder", "files and folders") + " removed")
        elif gone:
            said.append(plural(len(gone), "item") + " removed")
        if len(rows) == 1 and bad:
            said.append(bad[0][1]["why"])
        else:
            # How much is left is in the log: beside others there is no room.
            said += [f"{row_name(r)}: {_lower(re.sub(', [^,]+ left$', '', g['why']))}" for r, g in bad[:2]]
            if len(bad) > 2:
                said.append(f"{len(bad) - 2} more were not removed")
        if missed:
            said.append("Not reached" if not gone and not bad else f"{len(missed)} not reached")
        if not said:
            said = list(dict.fromkeys(g["why"] for _r, g in got if g["why"])) or ["Nothing was left to remove"]
        # An area with anything left alone gets no tick, whatever else went.
        state = "failed" if any(g["state"] == "failed" for _r, g in bad) else "skipped" if bad or missed else "done"
        return ". ".join(said), sum(g["kb"] for _r, g in got), state, [r for r, _g in bad]

    def _show_receipt(self, rc: int, whole: bool, stopped: bool):
        area = self.ledger.current
        self.state = "receipt"
        receipt, problems, left = Receipt(), [], []
        total = sum(g["kb"] for g in self.results.values())
        items = sum(1 for g in self.results.values() if g["count"] and g["state"] not in UNFINISHED)
        parts = sum(1 for g in self.results.values() if g["count"] and g["state"] in UNFINISHED)
        self.last = {}
        outcomes = [(s, *self._outcome(s, self.picked)) for s in dict.fromkeys(r["section"] for r in self.picked)]
        for section, words, kb, state, rows in sorted(outcomes, key=lambda o: -o[2]):
            name = say.area(section).name
            self.last[section] = kb
            useful = self._retriable(rows)
            again = (lambda rows=useful: self._start_removing(rows)) if useful and whole else None
            receipt.add(name, words, human_kb(kb) if kb else "", state, retry=again)
            if rows:
                problems.append(name)
                left += rows
        done = [plural(items, "item") + " removed"] if items else []
        done += [plural(parts, "item") + " removed in part"] if parts else []
        receipt.total(", ".join(done) or "Nothing removed", human_kb(total) if total else "")
        self.set_notice(None)
        self.set_body(receipt, pin=receipt)

        disk = home_disk()
        free = self.run.summary["free_kb"] * 1024 if self.run.summary else disk[0] if disk else 0
        low = disk is not None and disk_low(free, disk[1])
        now, before = human_bytes(free), human_bytes(self.free_before)
        space = "" if not free else f"{now} free now." + (
            f" It was {before}." if total and free > self.free_before and now != before else "")
        removed = f"{human_kb(total)} removed" if total else ", ".join(done)
        if whole:
            headline = removed or ("Nothing was removed" if left else "Nothing was left to remove")
            first = self._problem(left) if len(problems) == 1 else ""
            if len(problems) > 1:
                retry = self._retriable(left)
                self.set_notice(Notice(f"{len(problems)} areas were not finished.", self._advice(left), button(
                    "Try again", "secondary", lambda: self._start_removing(retry), name="Try all of them again")
                    if retry else None))
        elif stopped:
            headline = f"{removed} before you stopped" if removed else "Nothing was removed"
            first = "What is already removed does not come back." if removed else "You stopped before anything was removed."
        else:
            headline = "Removing did not finish"
            first = self._why(rc, area, "removing") + (f" {removed} by then." if removed else " Nothing was removed.")
        if low and removed:
            space += " The disk is still low on space."
        self.set_headline(headline, f"{first} {space}".strip())
        broken = not whole and not stopped or any(self.results[r["key"]]["state"] == "failed" for r in left)
        if low:
            other = button("Open Analyze", "secondary", lambda: self.app.show_page("analyze"))
        elif done and not broken:
            other = button("Show in History", "secondary", lambda: self.app.show_page("history"))
        else:
            other = None
        self.set_buttons(self._log_button() if broken else None, other, button("Done", "primary", self._done) if whole else
                         button("Scan again", "primary", self.scan))
        took = max(1, round(time.time() - self.started))
        length = plural(took, "second") if took < 120 else plural(round(took / 60), "minute")
        self.set_status(time.strftime("Finished at %H:%M") + f", took {length}" if whole
                        else time.strftime("Stopped at %H:%M"))
        if removed:
            self.last_clean = f"Last cleaned today, {removed}"
            self.choice.clear()

    def _retriable(self, rows: list[dict]) -> list[dict]:
        """The rows another try may remove. One on the keep list, or a Trash
        filled after the scan, would only get the same answer."""
        return [r for r in rows if self.results[r["key"]]["state"] in ("failed", "busy")]

    def _problem(self, rows: list[dict]) -> str:
        """The one thing that went wrong, as a sentence."""
        names = " and ".join(row_name(r) for r in rows[:2]) if len(rows) <= 2 else plural(len(rows), "item")
        whys = {self.results[r["key"]]["why"] for r in rows}
        failed = any(self.results[r["key"]]["state"] == "failed" for r in rows)
        verb = "not removed completely" if failed else "left alone"
        why = f": {_lower(next(iter(whys)))}" if len(whys) == 1 else ""
        return f"{names} {'was' if len(rows) == 1 else 'were'} {verb}{why}."

    def _advice(self, rows: list[dict]) -> str:
        whys = [self.results[r["key"]]["why"] for r in rows]
        running = dict.fromkeys(m.group(1) for w in whys if (m := re.match(r"(.+) is (?:open|running)$", w)))
        if len(running) in (1, 2):
            return f"Close {_lower(' and '.join(running))}, then try again."
        if running:
            return "Close the programs named below, then try again."
        return "The reasons are in the list."

    def _done(self):
        self._show_start()


# ---- words -----------------------------------------------------------------------
def home_disk() -> tuple[int, int] | None:
    """(free, size) of the disk the home folder is on, in bytes."""
    try:
        disk = shutil.disk_usage(os.path.expanduser("~"))
    except OSError:
        return None
    return (disk.free, disk.total) if disk.total else None


def disk_low(free: int, total: int) -> bool:
    """The engine's own line for a critical disk (cmd/status/metrics_health.go)."""
    return free < 30_000_000_000 and free <= total * 0.1


def expected_sections(gpu: bool = False) -> list[str]:
    """The areas a scan will visit, before the engine has said so."""
    home, out = os.path.expanduser("~"), []
    for section in say.AREAS:
        if section == "GPU shaders" and not gpu:
            continue
        folder = {"Flatpak apps": ".var/app", "Snap apps": "snap"}.get(section)
        if folder is None or os.path.isdir(os.path.join(home, folder)):
            out.append(section)
    return out


def _int(s: str) -> int:
    try:
        return int(s)
    except (TypeError, ValueError):
        return 0


def _lower(s: str) -> str:
    """A sentence continued: only its own first word gives up the capital."""
    return s[:1].lower() + s[1:] if s.startswith(("A ", "An ", "Another ", "Your ", "Could ", "Not ", "The ", "Left ",
                                                  "Stopped ", "On ", "Kept ", "Only ", "Useful ", "Old ")) else s


def selectable(row: dict) -> bool:
    return row["kind"] == "item" or (row["kind"] == "note" and row["state"] == "action")


def rule_of(row: dict) -> say.Rule:
    return say.rule(row["section"], row["key"], row.get("label", ""))


def app_name(app_id: str) -> str:
    """The name of an installed Flatpak app; its id when it has none."""
    try:
        info = Gio.DesktopAppInfo.new(app_id + ".desktop")
    except TypeError:  # PyGObject: the constructor returned nothing
        info = None
    return (info.get_name() if info is not None else "") or app_id


def row_name(row: dict) -> str:
    key = row["key"]
    if row["section"] == "Flatpak apps" and key.endswith(" cache"):
        return app_name(key[:-6]) + " cache"
    if row["section"] == "Snap apps" and key.endswith(" snap cache"):
        return key[:-11] + " cache"
    return say.name(key)


def has_size(row: dict) -> bool:
    """An item was measured, even when that gave 0: all of its files are also
    in the user's projects. A tool's own prune has no size before it ran."""
    return row["kind"] == "item"


def ticked_first(row: dict) -> bool:
    """Whether a row starts ticked: what is made again and frees something."""
    return rule_of(row).again and not (has_size(row) and not row["kb"])


def size_words(row: dict) -> str:
    return human_kb(row["kb"]) if row["kb"] else "Frees nothing" if has_size(row) else "Not known"


def amount(rows: list[dict]) -> str:
    """What rows come to, for the question: an unknown size is told as one."""
    kb, unsized = sum(r["kb"] for r in rows), sum(1 for r in rows if not has_size(r))
    if not unsized:
        return short_amount(rows)
    unknown = plural(unsized, "item") + " of unknown size"
    known = human_kb(kb) if kb else plural(len(rows) - unsized, "item") if len(rows) > unsized else ""
    return f"{known} and {unknown}" if known else unknown


def short_amount(rows: list[dict]) -> str:
    """The same for a button: a size only when it is the size of all of them."""
    kb = sum(r["kb"] for r in rows)
    return human_kb(kb) if kb and all(map(has_size, rows)) else plural(len(rows), "item")


def in_bytes(size: re.Match) -> float:
    return float(size.group(1)) * 1000 ** " KMGT".index(size.group(2) or " ")


def spaced(words: str) -> str:
    """The engine's 130.0MB as the app writes sizes: 130 MB."""
    return SIZE.sub(lambda size: human_bytes(in_bytes(size)), words)


def found_words(section: str, rows: list[dict]) -> str:
    """What a scan says about an area it has gone through."""
    items = [r for r in rows if selectable(r)]
    if section == "Trash" and items:
        return plural(items[0]["count"], "item")
    if items:
        names = [re.sub(r" (profile )?caches?$", "", row_name(r)) for r in items]
        names = list(dict.fromkeys(names))
        return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    if len(rows) == 1 and rows[0]["kind"] == "note":
        return f"{row_name(rows[0])}: {_lower(reason(rows[0]))}" if rows[0]["key"] else reason(rows[0])
    listed = sum(1 for r in rows if r["kind"] == "review")
    if listed == len(rows):
        return f"{listed} listed, not selected" if rows else ""
    return f"{len(rows)} left alone"


def reason(row: dict) -> str:
    """Why a row was not removed, or what came of it, in plain words."""
    words, label, state = row["text"], row["label"], row["state"]
    if label and words.startswith(label):
        words = words[len(label):].lstrip(" ·")
    if state == "running":
        owner = re.sub(r"^skipped while | is running$", "", words)
        if row["section"] == "Flatpak apps":
            return f"{app_name(owner)} is open"
        if row["section"] in ("Browsers", "Apps") and owner not in OWNERS:
            return re.sub(r"^Obsolete | (profile caches|cache|extensions)$", "", row["key"]) + " is open"
        return f"{OWNERS.get(owner, owner)} is running"
    if state == "unknown":
        return "Could not tell whether it is in use"
    if state == "whitelist":
        return "On your keep list"
    if state == "sudo":
        return "Your password was not given"
    if state == "failed":
        if words.endswith(" failed"):  # a command, as it is written
            return words
        words = re.sub(r"^(\d+) items? could not be", lambda m: plural(int(m.group(1)), "file") + " not", words)
    words = spaced(re.sub(r"^left alone, ", "", words))
    return words[:1].upper() + words[1:]


def remarks(row: dict) -> list[str]:
    """What the engine adds to a row, as sentences."""
    said, note = [], row.get("note", "")
    if row["kind"] == "note":  # the tool's own prune: no size is known before
        found = re.search(r"journal uses (.+) now", row["text"])
        return [f"The logs take {spaced(found.group(1))} now."] if found else [
            "The tool decides itself what goes, so the size is not known before."]
    if "shared with projects" in note:
        said.append("Your projects share some of these files, so this is less than the folder's size." if row["kb"] else
                    "Your projects use all of these files too, so removing it frees nothing.")
    if "snapshots rotate" in note:
        said.append("The space comes back when older system snapshots expire.")
    found = re.search(r"(\d+) items? left alone, mounted or not yours", note)
    if found:
        said.append(f"{plural(int(found.group(1)), 'item is', 'items are')} not part of it: on another disk, or not yours.")
    return said


def folder_of(row: dict) -> str:
    """The folder that holds what a row removes, when it can be opened."""
    paths = row.get("paths") or []
    if not paths:
        return ""
    folder = os.path.expanduser(paths[0][0]) if row["needs"] == "sudo" else os.path.dirname(os.path.expanduser(paths[0][0]))
    return folder if os.path.isdir(folder) else ""


def left_alone(run: Run, kept: set[str]) -> list[dict]:
    """What the scan saw and does not offer, with the reasons."""
    out = []
    for row in run.rows():
        item = {"row": row, "size": "", "bytes": 0, "command": "", "folder": "", "why": "other"}
        if row["key"] and row["key"] in kept:
            item.update(name=row_name(row), text="On your keep list", why="kept", bytes=row["kb"] * 1024,
                        size=human_kb(row["kb"]) if row["kb"] else "")
        elif selectable(row):
            continue
        elif row["kind"] == "note":
            item.update(name=row_name(row) if row["key"] else row["label"] or row["text"], text=reason(row),
                        why={"whitelist": "kept", "running": "running"}.get(row["state"], "other"))
        else:
            name, _dot, rest = row["text"].partition(" · ")
            size = SIZE.search(rest)
            command = re.search(r"\b(?:sudo|docker|podman) .+$", rest)
            known = say.REPORTED.get(name)
            item.update(why="listed", size=spaced(size.group(0)) if size else "", bytes=in_bytes(size) if size else 0,
                        command=command.group(0) if command else "")
            if row["section"] == "Not cleaned":
                folder = os.path.expanduser(name)
                item.update(name=name, text="Vole does not know this folder",
                            folder=folder if os.path.isdir(folder) else "")
            else:
                item.update(name=known[0] if known else name, text=known[1] if known else "Vole only lists this")
        out.append(item)
    return out


def left_words(left: list[dict]) -> str:
    """"4 items. Brave is open, 1 is on your keep list, 2 are only listed.",
    or the one there is: "Brave cache: Brave is open." """
    if len(left) == 1:
        name, why = left[0]["name"], left[0]["text"]
        return f"{why}." if name.casefold() == why.casefold() else f"{name}: {_lower(why)}."
    by = {why: [i for i in left if i["why"] == why] for why in ("running", "kept", "listed", "other")}
    said = []
    if len(by["running"]) == 1:
        said.append(by["running"][0]["text"])
    elif by["running"]:
        said.append(f"{len(by['running'])} are in use")
    for why, words in (("kept", "on your keep list"), ("listed", "only listed"), ("other", "left for other reasons")):
        if by[why]:
            said.append(f"{len(by[why])} {'is' if len(by[why]) == 1 else 'are'} {words}")
    return f"{plural(len(left), 'item')}. {', '.join(said)}."


def consequence(picked: list[dict]) -> str:
    """The dialog's sentence, from what is really ticked. The Trash also has a
    line of its own, so alone it needs no other."""
    lost = ["the Trash" if r["section"] == "Trash" else _lower(row_name(r)) for r in picked if not rule_of(r).again]
    if all(r["section"] == "Trash" for r in picked):
        return ""
    one = len(picked) == 1
    begin = "This item is" if one else f"These {len(picked)} items are"
    if len(lost) == len(picked):
        return f"{begin} deleted for good and not made again."
    begin += " deleted, not moved to the Trash. Apps make the files again when they need them"
    if lost:
        begin += f", except for {' and '.join(lost)}" if len(lost) <= 2 else f", except for {len(lost)} of the items"
    return begin + "."
