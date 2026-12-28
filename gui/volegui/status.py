# Vole GUI - Status: how the computer is doing, fed by `status --watch`.
#
# The headline names what needs attention, with its fix beside it, or says
# that nothing does. Below it one table: a row per resource with its figure
# now, what that figure means and its use over the last two minutes; the rest
# of what the engine reports opens under the row. Then the busiest apps.
#
# Everything on screen is made once and then only updated: a refresh every two
# seconds must not move the keyboard, swallow a click or close an open row.

from __future__ import annotations

import os
import re
import signal
from typing import NamedTuple

from gi.repository import Gtk

from . import theme
from .util import confirm, human_bytes, human_mem, human_rate, plural, printable, toast
from .widgets import (V, Column, Meter, Notice, Page, Sparkline, Table, Tag, button, clear, describe, rounded,
                      text)

INTERVAL = 2       # seconds between two readings
KEPT = 60          # readings a line shows: two minutes
APP_ROWS = 8

# Where Vole starts to warn. The first four are the engine's own limits
# (cmd/status/metrics_health.go); its report says only which were passed.
DISK_PERCENT, DISK_FREE = 90.0, 30_000_000_000
MEMORY_PERCENT = 85.0
CPU_PERCENT = 85.0
HOT = 85.0         # degrees Celsius
BATTERY_PERCENT = 15.0
# How many readings in a row, because a moment of work is not a problem.
BUSY_FOR, WAITING_FOR, HOT_FOR = 15, 3, 5

NBSP = "\u00a0"


# ---- reading a snapshot --------------------------------------------------------
class Problem(NamedTuple):
    """Something that needs attention: the headline, one sentence about it,
    and at most one fix (button label, page)."""

    headline: str
    line: str
    fix: tuple[str, str] | None = None
    lasting: bool = False  # still true a while after the page was left


def free_bytes(disk: dict) -> float:
    """What the user can still write. Not total - used: that counts the blocks
    kept for root. An engine without the field still gives a percentage, which
    is used / (used + available)."""
    if disk.get("available") is not None:
        return float(disk["available"])
    used, percent = float(disk.get("used") or 0), float(disk.get("used_percent") or 0)
    return used * (100 / percent - 1) if percent > 0 else float(disk.get("total") or 0) - used


def warn_at(disk: dict) -> float | None:
    """The share of the disk (0..1) from which it counts as low: 90% used and
    under 30 GB free, so later on a large disk. None: Vole does not judge
    drives that are plugged in."""
    if disk.get("external"):
        return None
    room = float(disk.get("used") or 0) + free_bytes(disk)
    return max(DISK_PERCENT / 100, 1 - DISK_FREE / room) if room > 0 else None


def is_full(disk: dict) -> bool:
    return float(disk.get("used_percent") or 0) >= DISK_PERCENT and free_bytes(disk) < DISK_FREE


def is_low(disk: dict) -> bool:
    return not disk.get("external") and is_full(disk)


def home_mount(disks: list[dict], home: str) -> str:
    """The mount the home folder is on: the longest one that leads to it."""
    leads = [m for m in (d.get("mount") or "" for d in disks) if m and (home + "/").startswith(m.rstrip("/") + "/")]
    return max(leads, key=len, default="")


def disk_name(mount: str, home: str) -> str:
    if mount == home:
        return "Home disk"
    return "System disk" if mount == "/" else os.path.basename(mount.rstrip("/")) or mount


def network_now(s: dict) -> tuple[float, float]:
    """Download and upload in MB/s. The engine's own totals, because a VPN
    tunnel and the card below it carry the same bytes: a sum counts them twice."""
    nets, past = s.get("network") or [], s.get("network_history") or {}

    def one(series, field):
        return float(series[-1] or 0) if series else sum(float(n.get(field) or 0) for n in nets)

    return one(past.get("rx_history"), "rx_rate_mbs"), one(past.get("tx_history"), "tx_rate_mbs")


def app_key(app: dict):
    """What makes a line of the app list the same one in the next reading."""
    return app.get("pid") or app.get("id") or app.get("name") or ""


def app_pids(app: dict) -> list[int]:
    """The processes behind a line: the engine gives a desktop app `pids`, even
    for one, and a process that belongs to no app `pid`."""
    return app.get("pids") or ([app["pid"]] if app.get("pid") else [])


def device_low(device: dict) -> bool:
    """A mouse or a headset that wants charging. A percentage of -1: it tells
    only a word."""
    left = float(device.get("percent", -1))
    return left < BATTERY_PERCENT if left >= 0 else (device.get("level") or "").lower() in ("low", "critical")


GONE = object()


def arrange(slots: list, apps: list[dict], held: set[int]) -> list:
    """Which app each line shows. slots: the keys shown now; held: the lines
    the user is pointing at or has the focus in. Those keep their app, or
    become GONE when it is not among apps; the others follow the order of
    apps."""
    known = {app_key(a): a for a in apps}
    out: list = [None] * len(slots)
    kept = set()
    for i in held:
        if slots[i] is not None:
            out[i] = known.get(slots[i], GONE)
            kept.add(slots[i])
    rest = iter([a for a in apps if app_key(a) not in kept])
    return [next(rest, None) if o is None else o for o in out]


def process_stat(pid: int) -> tuple[int, int] | None:
    """The parent of a process and when it started, in clock ticks since boot;
    None if it has ended. With the start the pid names one process: a pid alone
    may be used again."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            fields = f.read().rpartition(")")[2].split()
        return None if fields[0] in "ZX" else (int(fields[1]), int(fields[19]))
    except (OSError, ValueError, IndexError):
        return None


def process_start(pid: int) -> int | None:
    """When a process of this user started; None if it has ended or is somebody
    else's."""
    try:
        if os.stat(f"/proc/{pid}").st_uid != os.getuid():
            return None
    except OSError:
        return None
    stat = process_stat(pid)
    return stat[1] if stat else None


def is_ours(pid: int) -> bool:
    """Whether a process is Vole or was started by it, at any depth."""
    while pid > 1:
        if pid == os.getpid():
            return True
        pid = (process_stat(pid) or (0, 0))[0]
    return False


# ---- words -----------------------------------------------------------------------
def percent(value: float) -> str:
    return "<1%" if 0 < value < 1 else f"{value:.0f}%"


def degrees(value: float) -> str:
    return f"{value:.0f}{NBSP}°C"


def machine(s: dict) -> str:
    hw = s.get("hardware") or {}
    cpu = re.sub(r"\((?:R|TM|r|tm)\)|\bCPU\b|@.*$", " ", hw.get("cpu_model") or "")
    up = int(s.get("uptime_seconds") or 0)
    on = next((plural(up // size, word) for size, word in ((86400, "day"), (3600, "hour"), (60, "minute"))
               if up >= size), "")
    words = ", ".join(x for x in ((hw.get("os_version") or "").partition(", kernel")[0], " ".join(cpu.split()),
                                  f"on for {on}" if on else "") if x)
    return words[:1].upper() + words[1:]


def hours(clock: str) -> str:
    """The engine's 1:20 as 1 h 20 min."""
    h, _, m = (clock or "").partition(":")
    if not (h.isdigit() and m.isdigit()):
        return clock or ""
    return " ".join(f"{int(n)}{NBSP}{unit}" for n, unit in ((h, "h"), (m, "min")) if int(n))


def span(window: str) -> str:
    """Go's 5m0s as 5 minutes."""
    parts = dict((unit, int(n)) for n, unit in re.findall(r"(\d+)([hms])", window or ""))
    minutes = parts.get("h", 0) * 60 + parts.get("m", 0)
    return plural(minutes, "minute") if minutes else plural(parts.get("s", 0), "second")


def restart_words(reason: str) -> str:
    if "kernel" in reason:
        return "An update replaced the running kernel. Until then, newly connected devices may not work."
    if "update" in reason:
        return "Installed updates take effect after it."
    return reason[:1].upper() + reason[1:] + "."


# ---- parts -------------------------------------------------------------------------
class Cores(Gtk.DrawingArea):
    """One upright bar per processor thread, grey on its track."""

    def __init__(self):
        super().__init__(hexpand=True, valign=Gtk.Align.CENTER)
        self.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self.set_content_height(24)
        self.values: list[float] = []
        self.set_draw_func(self._draw)
        theme.watch(self)

    def set(self, values):
        self.values = [max(0.0, min(1.0, float(v or 0) / 100)) for v in values or []]
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        if not self.values:
            return
        step = min(12.0, w / len(self.values))
        wide = max(1.0, step - 4)
        for i, v in enumerate(self.values):
            cr.save()
            rounded(cr, i * step, 0, wide, h, 2)
            cr.clip()
            cr.set_source_rgba(*theme.rgba("track"))
            cr.paint()
            cr.set_source_rgba(*theme.rgba("bar"))
            cr.rectangle(i * step, h - max(2.0, h * v), wide, h)
            cr.fill()
            cr.restore()


class Facts(Gtk.Box):
    """What a row opens to: a name and a value per line. A value may be a
    widget; it is then kept as it is."""

    def __init__(self):
        super().__init__(orientation=V)
        self.lines: list[tuple[str, Gtk.Widget]] = []

    def set(self, facts: list[tuple]):
        facts = [(k, v) for k, v in facts if v]
        if [k for k, _ in facts] != [k for k, _ in self.lines]:
            clear(self)
            self.lines = []
            for key, value in facts:
                line = Gtk.Box(spacing=16)
                line.add_css_class("vole-pathrow")
                name = text(key, "vole-t2", ellipsize="end", width_chars=1)
                name.set_size_request(theme.px(150), -1)
                line.append(name)
                shown = value if isinstance(value, Gtk.Widget) else text("", "vole-num", wrap=True)
                if isinstance(shown, Gtk.Label):
                    for label in (name, shown):  # on the first line of a long value
                        label.set_valign(Gtk.Align.BASELINE)
                shown.set_hexpand(True)
                if shown.get_parent() is not None:  # the rows were made anew
                    shown.get_parent().remove(shown)
                line.append(shown)
                self.append(line)
                self.lines.append((key, shown))
        for (_, shown), (_, value) in zip(self.lines, facts):
            if not isinstance(value, Gtk.Widget):
                shown.set_text(printable(value))


class Reading(NamedTuple):
    """One line of the table for one snapshot. use: a number (a line over the
    last two minutes, top being the full height), a (fraction, warn, mark) for
    a bar, or None. state: what is wrong with it, in a word beside the name."""

    key: str
    name: str
    now: str
    what: str
    use: object = None
    top: float = 0.0
    facts: tuple = ()
    state: str = ""


class StatusPage(Page):
    def __init__(self, app):
        super().__init__("Status")
        self.app = app
        self.engine = app.engine
        self.job = None
        self.have_data = False
        self.paused = False
        self.problems: list[Problem] = []
        self.history: dict[str, list[float]] = {}
        self._lasted: dict[str, int] = {}
        self._said = None
        self._home = os.path.realpath(os.path.expanduser("~"))

        self.pause_btn = button("Pause", "secondary", self._toggle_pause)
        self.fix_btn = button("Open Clean", "primary", self._fix)
        self.fix_btn.set_visible(False)
        # Both stay in the band, so the focus is never moved by a reading.
        self.set_buttons(self.pause_btn, self.fix_btn)

        self.table = Table([Column("name", "Resource", 200, tight=150), Column("now", "Now", 84, "end"),
                            Column("what", "", 204, under=True), Column("use", "Use")], expand=True,
                           name="Resources")
        self.rows: dict[str, object] = {}
        self.facts: dict[str, Facts] = {}
        self.graphs: dict[str, Gtk.Widget] = {}
        self.states: dict[str, tuple[str, Tag | None]] = {}
        self.cores = Cores()

        self.apps: list[dict] = []
        self.apps_table = Table([Column("name", "Busiest apps"),
                                 Column("cpu", "Processor", 88, "end", sortable=True),
                                 Column("memory", "Memory", 88, "end", optional=True, sortable=True),
                                 Column("end", "", 48, "end")], expand=True, narrow=480,
                                on_sort=self._sorted, name="Busiest apps")
        for _ in range(APP_ROWS):
            end = button("End…", "quiet")
            row = self.apps_table.add({"name": "", "cpu": "", "memory": "", "end": end}, menu=self._no_menu)
            # pid: start of every process behind the line, and of those End ends.
            row.end, row.key, row.app, row.seen, row.ends = end, None, None, {}, {}
            row.menu = lambda r=row: [("End…", lambda: self._ask_end(r))] if r.end.get_visible() else []
            end.connect("clicked", lambda _b, r=row: self._ask_end(r))
        self.apps_table.sort_by("cpu", True)
        self.set_headline("Reading…")

    @staticmethod
    def _no_menu():
        return []

    # ---- lifecycle ---------------------------------------------------------------
    def on_shown(self):
        if not self.paused and (self.job is None or not self.job.running()):
            self._start()

    def on_hidden(self):
        self.stop()
        # A busy processor is old news in a minute; a full disk is not.
        self.set_nav("", any(p.lasting for p in self.problems))

    def refresh(self):
        """F5: carry on if it was paused or has stopped."""
        if self.paused:
            self._toggle_pause()
        else:
            self.on_shown()

    def _start(self):
        # The lines have no gaps, so they begin again after a pause.
        self.history.clear()
        self._lasted.pop("cpu", None)
        if self.have_data:
            self.set_status(self.status_left.get_text(), "Reading…")
        else:
            self.set_headline("Reading…", "")
        self.pause_btn.set_label("Pause")
        self.job = self.engine.watch_status(self.update, interval=INTERVAL, on_done=self._ended)

    def stop(self):
        if self.job is not None:
            self.job.cancel()
            self.job = None

    def _toggle_pause(self):
        if self.job is None and not self.paused:  # "Try again"
            self._start()
            return
        self.paused = not self.paused
        if self.paused:
            self.stop()
            self.pause_btn.set_label("Resume")
            if self.have_data:
                self.set_stamp("Paused. Read")
            else:
                self.set_headline("Paused", "Nothing has been read yet.")
        else:
            self._start()

    def _ended(self, _status: int):
        """The engine's feed ended by itself: what is on screen gets old."""
        self.job = None
        self.pause_btn.set_label("Try again")
        self._said = None
        self.fix_btn.set_visible(False)
        self.set_notice(None)
        if self.have_data:
            self.set_headline("Status stopped updating", "The figures below are the last ones Vole could read.")
            self.set_stamp("Read")
        else:
            self.set_headline("Status could not be read", "The part of Vole that reads it ended without an answer.")

    # ---- a new snapshot ------------------------------------------------------------
    def update(self, s: dict):
        self.apps = s.get("top_apps") or []
        self._threads = max(1, int((s.get("cpu") or {}).get("logical_cpu") or 1))
        self._show_apps()  # first: what is said about a busy process depends on its line
        self.problems = self._problems(s)
        self._show(self._readings(s))
        self._say(s)
        self.set_status(machine(s), f"Updates every {INTERVAL} seconds")
        if not self.have_data:
            self.have_data = True
            self.set_body(self.table, self.apps_table)

    def _lasts(self, key: str, now: bool, readings: int) -> bool:
        """Whether this has been so for that many readings in a row."""
        self._lasted[key] = self._lasted.get(key, 0) + 1 if now else 0
        return self._lasted[key] >= readings

    def _problems(self, s: dict) -> list[Problem]:
        """What needs attention, the worst first."""
        out, others = [], []
        disks = s.get("disks") or []
        home = home_mount(disks, self._home)
        for d in disks:
            name = disk_name(d.get("mount") or "", home)
            own = name in ("Home disk", "System disk")
            which = f"the {name.lower()}" if own else f"the disk “{name}”"
            if d.get("smart_status") == "failing":
                out.insert(0, Problem("A disk is failing", f"{which[0].upper() + which[1:]} reports that it may stop "
                                      "working. Back up your files now.", None, True))
            if is_low(d) and own:
                out.append(Problem("Storage is low" if name == "Home disk" else "The system disk is low",
                                   f"{human_bytes(free_bytes(d))} is free on {which}. Cleaning may free some space.",
                                   ("Open Clean", "clean"), True))
            elif is_low(d):
                others.append(Problem(f"The disk “{name}” is nearly full",
                                      f"{human_bytes(free_bytes(d))} is free. Analyze shows what fills it.",
                                      ("Open Analyze", "analyze"), True))

        mem = s.get("memory") or {}
        eater = max(self.apps, key=lambda a: a.get("memory_bytes") or 0, default={})
        most = (f" {self._app_name(eater)} uses the most, {human_mem(eater['memory_bytes'])}."
                if eater.get("memory_bytes") else "")
        full = float(mem.get("used_percent") or 0) > MEMORY_PERCENT
        if full:
            out.append(Problem("Memory is nearly full", f"{human_mem(mem.get('available', 0))} of "
                               f"{human_mem(mem.get('total', 0))} is available.{most}"))
        if self._lasts("waiting", mem.get("pressure") == "critical", WAITING_FOR) and not full:
            out.append(Problem("Programs are waiting for memory", f"Everything is slower until some is free.{most}"))

        heat = float((s.get("thermal") or {}).get("cpu_temp") or 0)
        if self._lasts("heat", heat > HOT, HOT_FOR):
            out.append(Problem("The processor is hot",
                               f"It is at {degrees(heat)}. Check that nothing blocks the fans or the air vents."))
        busy = self._lasts("cpu", float((s.get("cpu") or {}).get("usage") or 0) > CPU_PERCENT, BUSY_FOR)
        if busy:
            top = max(self.apps, key=lambda a: a.get("cpu") or 0, default={})
            who = f" {self._app_name(top)} uses the most, {self._share(top)}." if top.get("cpu") else ""
            out.append(Problem("The processor is busy",
                               f"It has been above {CPU_PERCENT:.0f}% for {BUSY_FOR * INTERVAL} seconds.{who}"))
        for b in (s.get("batteries") or [])[:1]:
            left = float(b.get("percent") or 0)
            if left < BATTERY_PERCENT and b.get("status") == "discharging":
                time_left = hours(b.get("time_left") or "")
                out.append(Problem("The battery is low", f"{percent(left)} is left"
                                   + (f", enough for {time_left}." if time_left else ".")))
        out += others
        for p in (s.get("peripherals") or [])[:4]:
            if device_low(p):
                out.append(Problem(f"{p.get('name') or 'A device'} has a low battery",
                                   "Charge it, or change its battery."))
        if not busy:
            for a in (s.get("process_alerts") or [])[:1]:
                out.append(Problem(f"{a.get('name') or 'A process'} has been busy for {span(a.get('window') or '')}",
                                   "It uses more than a whole processor core." + self._end_words(a)))
        if s.get("restart_reason"):
            out.append(Problem("A restart is recommended", restart_words(s["restart_reason"]), None, True))
        return out

    def _end_words(self, alert: dict) -> str:
        """That a busy process can be ended, if a line below offers it."""
        row = next((r for r in self.apps_table.rows if alert.get("pid") in r.ends), None)
        if row is None:
            return ""
        name = self._app_name(row.app)
        if row.app.get("pids") and name.casefold() != (alert.get("name") or "").casefold():
            return f" It belongs to {name}, which you can end below."
        return " If you did not expect that, you can end it below."

    @staticmethod
    def _in_range(s: dict) -> str:
        """What the all-clear may name: a figure can be out of range without
        being a problem, because it is so only for a moment or Vole does not
        judge it."""
        cpu, mem, disks = s.get("cpu") or {}, s.get("memory") or {}, s.get("disks") or []
        fine = [name for name, so in (
            ("storage", disks and not any(is_full(d) for d in disks)),
            ("memory", mem and (mem.get("pressure") or "normal") == "normal"),
            ("the processor", cpu and float(cpu.get("usage") or 0) <= CPU_PERCENT)) if so]
        if not fine:
            return ""
        words = " and ".join(x for x in (", ".join(fine[:-1]), fine[-1]) if x)
        return f"{words[0].upper() + words[1:]} {'are' if len(fine) > 1 else 'is'} in the normal range."

    def _say(self, s: dict):
        """The band and the notice. Touched only when the words change."""
        if self.nav != ("", bool(self.problems)):
            self.set_nav("", bool(self.problems))
        fine = "" if self.problems else self._in_range(s)
        if (self.problems, fine) == self._said:
            return
        self._said = (self.problems, fine)
        first, others = (self.problems or [None])[0], self.problems[1:]
        fix = first.fix if first else None
        if fix:
            self.fix_btn.set_label(fix[0])
        elif self.fix_btn.has_focus():
            self.pause_btn.grab_focus()
        self.fix_btn.set_visible(bool(fix))
        if first is None:
            self.set_headline("No problems found", fine)
        else:
            self.set_headline(first.headline, first.line)
        if not others:
            self.set_notice(None)
        elif len(others) == 1:
            self.set_notice(Notice(others[0].headline + ".", others[0].line))
        else:
            self.set_notice(Notice(f"{len(others)} more things need attention.",
                                   " ".join(p.headline + "." for p in others)))

    def _fix(self):
        if self.problems and self.problems[0].fix:
            self.app.show_page(self.problems[0].fix[1])

    # ---- resources -----------------------------------------------------------------
    def _peak(self, key: str, value: float) -> float:
        """Remember a reading; the highest of the last two minutes."""
        past = self.history.setdefault(key, [])
        past.append(value)
        del past[:-KEPT]
        return max(past)

    def _readings(self, s: dict) -> list[Reading]:
        cpu, mem, heat = s.get("cpu") or {}, s.get("memory") or {}, s.get("thermal") or {}
        out = []
        usage = float(cpu.get("usage") or 0)
        self.cores.set(cpu.get("per_core"))
        cores = ", ".join(x for x in (plural(cpu["core_count"], "core") if cpu.get("core_count") else "",
                                      plural(cpu["logical_cpu"], "thread") if cpu.get("logical_cpu") else "") if x)
        if cpu.get("p_core_count") and cpu.get("e_core_count"):
            cores += f" ({cpu['p_core_count']} performance, {cpu['e_core_count']} efficiency)"
        speed = ""
        if cpu.get("freq_avg_mhz"):
            speed = (f"{cpu['freq_avg_mhz'] / 1000:.2f}{NBSP}GHz on average, "
                     f"{(cpu.get('freq_max_mhz') or 0) / 1000:.2f}{NBSP}GHz at most")
        zombies = s.get("zombie_count") or 0
        peak = percent(self._peak("cpu", usage))
        out.append(Reading("cpu", "Processor", percent(usage), f"Peak {peak}", usage, 100, (
            ("Cores", cores), ("Each thread", self.cores if cpu.get("per_core") else ""), ("Speed", speed),
            ("Load average", f"{cpu.get('load1') or 0:.2f}, {cpu.get('load5') or 0:.2f} and "
             f"{cpu.get('load15') or 0:.2f} over 1, 5 and 15 minutes"),
            ("Processes", (f"{s['procs']:,}" if s.get("procs") else "")
             + (f", {plural(zombies, 'zombie process', 'zombie processes')}" if zombies else ""))),
            "Busy" if self._lasted.get("cpu", 0) >= BUSY_FOR else ""))

        if mem.get("total"):
            swap = (f"{human_mem(mem.get('swap_used') or 0)} of {human_mem(mem['swap_total'])} used"
                    if mem.get("swap_total") else "None")
            used = float(mem.get("used_percent") or 0)
            self._peak("memory", used)
            out.append(Reading("memory", "Memory", human_mem(mem.get("available") or 0),
                               f"available of {human_mem(mem['total'])}", used, 100, (
                ("Used", human_mem(mem.get("used") or 0)),
                ("File cache", f"{human_mem(mem['cached'])}, given back when apps need it"
                 if mem.get("cached") else ""),
                ("Swap", swap),
                ("Pressure", {"normal": "Normal", "warn": "Raised: programs sometimes wait for memory",
                              "critical": "High: programs often wait for memory"}.get(mem.get("pressure") or "", ""))),
                "Low" if used > MEMORY_PERCENT else ""))
        out += self._disk_readings(s)
        out += self._network_readings(s)
        for i, g in enumerate(s.get("gpu") or []):
            out.append(self._gpu_reading(i, g, heat if i == 0 else {}))
        out += self._power_readings(s, heat)
        return out

    def _disk_readings(self, s: dict) -> list[Reading]:
        out = []
        disks = s.get("disks") or []
        home = home_mount(disks, self._home)
        disks = sorted(disks, key=lambda d: (d.get("mount") != home, d.get("mount") != "/"))
        for i, d in enumerate(disks):
            used, total = float(d.get("used") or 0), float(d.get("total") or 0)
            facts = [("Used", f"{human_bytes(used)} of {human_bytes(total)}")]
            kept = total - used - free_bytes(d)
            if kept > total / 100 and str(d.get("fstype") or "").startswith("ext"):
                facts.append(("Kept for the system", f"{human_bytes(kept)}, only the system can use it"))
            facts += [("Mounted at", d.get("mount") or ""),
                      ("Device", ", ".join(x for x in (d.get("device"), d.get("fstype")) if x)),
                      ("Condition", "Failing. Back up your files now." if d.get("smart_status") == "failing" else "")]
            if i == 0:  # these two are for the whole computer
                io = s.get("disk_io") or {}
                about = s.get("trash_approx")  # not all of it could be read in time, or none
                facts += [("Trash", ("About " if about else "") + human_bytes(s["trash_size"])
                           if s.get("trash_size") else "Not measured" if about else "Empty"),
                          ("All disks now", f"{human_rate(io.get('read_rate') or 0)} read, "
                           f"{human_rate(io.get('write_rate') or 0)} written")]
            low = is_low(d)
            out.append(Reading(f"disk {d.get('mount')}", disk_name(d.get("mount") or "", home),
                               human_bytes(free_bytes(d)), f"free of {human_bytes(total)}",
                               (float(d.get("used_percent") or 0) / 100, low, warn_at(d)), 0, tuple(facts),
                               "Failing" if d.get("smart_status") == "failing" else "Low" if low else ""))
        return out

    def _network_readings(self, s: dict) -> list[Reading]:
        nets = s.get("network") or []
        if not nets:
            return []
        proxy = s.get("proxy") or {}
        shown = ([n for n in nets if n.get("ip")] or nets)[:4]
        out = []
        for key, name, rate, field in zip(("down", "up"), ("Download", "Upload"), network_now(s),
                                          ("rx_rate_mbs", "tx_rate_mbs")):
            top = self._peak(key, rate)
            facts = [(n.get("name") or "", ", ".join((human_rate(n.get(field) or 0), n.get("ip") or "not connected")))
                     for n in shown]
            facts.append(("Proxy", f"{proxy.get('type') or ''} {proxy.get('host') or ''}".strip()
                          if proxy.get("enabled") else ""))
            # A floor, so that a few bytes do not look like a storm.
            out.append(Reading(key, name, human_rate(rate), f"Peak {human_rate(top)}", rate, max(top, 0.1),
                               tuple(facts)))
        return out

    def _gpu_reading(self, i: int, g: dict, heat: dict) -> Reading:
        # The engine's -1: the card reports no usage.
        usage, total = float(g.get("usage", -1)), float(g.get("memory_total") or 0)
        name = g.get("name") or ""
        facts = (("Card", name),
                 ("Memory", f"{human_mem(float(g.get('memory_used') or 0) * 2**20)} of {human_mem(total * 2**20)} used"
                  if total > 0 else ""),
                 ("Temperature", degrees(heat["gpu_temp"]) if heat.get("gpu_temp") else ""),
                 ("Note", g.get("note") or ""))
        if usage < 0:
            return Reading(f"gpu {i}", "Graphics", "", "Use not reported", None, 0, facts)
        self._peak(f"gpu {i}", usage)
        return Reading(f"gpu {i}", "Graphics", percent(usage), name, usage, 100, facts)

    def _power_readings(self, s: dict, heat: dict) -> list[Reading]:
        out = []
        batteries = s.get("batteries") or []
        for i, b in enumerate(batteries):
            left, state = float(b.get("percent") or 0), b.get("status") or ""
            low = left < BATTERY_PERCENT and state == "discharging"
            time_left = hours(b.get("time_left") or "")
            what = state[:1].upper() + state[1:]
            out.append(Reading(f"battery {i}", f"Battery {i + 1}" if len(batteries) > 1 else "Battery", percent(left),
                               ", ".join(x for x in (what, f"{time_left} left" if time_left else "") if x),
                               (left / 100, low, None), 0, (
                ("Condition", b.get("health") or ""),
                ("Holds", f"{b['capacity']}% of what it held when new" if b.get("capacity") else ""),
                ("Charged", plural(b["cycle_count"], "time") if b.get("cycle_count") else "")), "Low" if low else ""))
        for i, p in enumerate((s.get("peripherals") or [])[:4]):
            left, level = float(p.get("percent", -1)), (p.get("level") or "").capitalize()
            low = device_low(p)
            state = (p.get("status") or "").capitalize()
            # -1: this device tells only a word, or nothing at all.
            what = "Battery" if left >= 0 else f"Battery {level.lower()}" if level else "Battery not reported"
            out.append(Reading(f"device {i}", p.get("name") or "Device", percent(left) if left >= 0 else "",
                               what + (f", {state.lower()}" if state and state != "Unknown" else ""),
                               (left / 100, low, None) if left >= 0 else None, 0, (), "Low" if low else ""))
        sensors = s.get("sensors") or []
        warm = float(heat.get("cpu_temp") or 0)
        facts = [("Fans", f"{heat.get('fan_speed') or 0:,} RPM, {plural(heat['fan_count'], 'fan')}"
                  if heat.get("fan_count") else ""),
                 ("Power use", f"{heat['system_power']:.1f}{NBSP}W" if heat.get("system_power") else ""),
                 ("Battery", degrees(heat["battery_temp"]) if heat.get("battery_temp") else "")]
        facts += [(f"{x.get('label') or 'Sensor'} ({x['note']})" if x.get("note") else x.get("label") or "Sensor",
                   f"{float(x.get('value') or 0):.1f}{NBSP}{x.get('unit') or ''}") for x in sensors[:12]]
        if len(sensors) > 12:
            facts.append(("And", f"{len(sensors) - 12} more sensors"))
        if warm:
            out.append(Reading("heat", "Temperature", degrees(warm), f"Peak {degrees(self._peak('heat', warm))}",
                               warm, 100, tuple(facts), "Hot" if self._lasted.get("heat", 0) >= HOT_FOR else ""))
        elif any(v for _, v in facts):
            out.append(Reading("heat", "Sensors", "", plural(sum(1 for _, v in facts if v), "reading"), None, 0,
                               tuple(facts)))
        return out

    def _show(self, readings: list[Reading]):
        if [r.key for r in readings] != list(self.rows):  # a disk or a device came or went
            self._rearrange(readings)
        for r in readings:
            row = self.rows[r.key]
            row.set(name=r.name, now=r.now, what=r.what)
            self.facts[r.key].set(r.facts)
            self._draw_use(row, r)
            self._mark(row, r)

    def _rearrange(self, readings: list[Reading]):
        """Add and remove rows. The others stay, with the focus and what is open."""
        keys = [r.key for r in readings]
        left = None  # the place the focus had, if its row goes
        for i, key in enumerate(list(self.rows)):
            if key not in keys:
                row = self.rows.pop(key)
                if row.get_state_flags() & Gtk.StateFlags.FOCUS_WITHIN:
                    left = i
                self.table.remove_row(row)
                for kept in (self.facts, self.graphs, self.states):
                    kept.pop(key, None)
        for r in readings:
            if r.key not in self.rows:
                facts = self.facts[r.key] = Facts()
                facts.set(r.facts)
                self.rows[r.key] = row = self.table.add({"name": r.name, "now": r.now, "what": r.what},
                                                        detail=[facts] if facts.lines else None)
                row.labels["now"].add_css_class("vole-b")
        self.rows = {key: self.rows[key] for key in keys}
        for i, row in enumerate(self.rows.values()):
            row.sort_values = {"place": i}
        self.table.sort_by("place")
        if left is not None and keys:
            self.rows[keys[min(left, len(keys) - 1)]].grab_focus()

    def _draw_use(self, row, r: Reading):
        graph = self.graphs.get(r.key)
        if r.use is None:
            if graph is not None:
                del self.graphs[r.key]
                row.set(use="")
            return
        kind = Meter if isinstance(r.use, tuple) else Sparkline
        if not isinstance(graph, kind):
            graph = self.graphs[r.key] = Meter(mark=r.use[2]) if kind is Meter else Sparkline()
            row.set(use=graph)
        if kind is Meter:
            graph.mark = r.use[2]
            graph.set(r.use[0], r.use[1])
        else:
            graph.set(self.history[r.key], r.top)

    def _mark(self, row, r: Reading):
        """The state beside the name. The name then takes only its own width,
        and shortens before the column grows."""
        word, tag = self.states.get(r.key, ("", None))
        if word == r.state:
            return
        if tag is not None:
            row.cells["name"].remove(tag)
        name, tag = row.labels["name"], None
        name.set_hexpand(not r.state)
        name.set_max_width_chars(17 if r.state else 1)
        if r.state:
            tag = Tag(r.state)
            tag.set_margin_start(8)
            row.cells["name"].append(tag)
        self.states[r.key] = (r.state, tag)

    # ---- busiest apps ----------------------------------------------------------------
    def _app_name(self, app: dict) -> str:
        pids = app_pids(app)
        if pids == [os.getpid()]:
            return "Vole"
        if self.job is not None and pids == [getattr(getattr(self.job, "proc", None), "pid", -1)]:
            return "Vole’s status reader"
        return app.get("name") or "Unnamed"

    def _share(self, app: dict) -> str:
        """Of the whole processor, like the Processor row. The engine counts in
        percent of one thread."""
        return percent(float(app.get("cpu") or 0) / self._threads)

    def _sorted(self, key: str, descending: bool):
        if not descending:  # the least busy apps are of no use to anybody
            self.apps_table.sort_by(key, True)
        self._show_apps()

    def _show_apps(self):
        self.apps_table.set_visible(bool(self.apps))  # the first reading may have none
        field = "memory_bytes" if self.apps_table.sorted[0] == "memory" else "cpu"
        apps = sorted(self.apps, key=lambda a: -(a.get(field) or 0))
        rows = self.apps_table.rows
        busy = Gtk.StateFlags.PRELIGHT | Gtk.StateFlags.ACTIVE | Gtk.StateFlags.FOCUS_WITHIN
        held = {i for i, r in enumerate(rows) if r.get_state_flags() & busy}
        for row, app in zip(rows, arrange([r.key for r in rows], apps, held)):
            if app is GONE and (not row.seen or any((process_stat(pid) or (0, 0))[1] == start
                                                    for pid, start in row.seen.items())):
                # Too small now for the engine's list, or that cannot be told.
                row.set(cpu="", memory="")
                continue
            if app is GONE:
                # Not another app under the same button at once: the click may
                # be on its way. The focus stays in the row.
                if row.end.has_focus():
                    row.grab_focus()
                row.end.set_sensitive(False)
                row.set(cpu="Ended", memory="")
                row.key, row.app, row.seen, row.ends = None, None, {}, {}
                continue
            row.set_visible(app is not None)
            row.key, row.app, row.seen, row.ends = app_key(app) if app else None, app, {}, {}
            if app is None:
                continue
            count, name = int(app.get("processes") or 1), self._app_name(app)
            row.set(name=f"{name} ({count}{NBSP}processes)" if count > 1 else name, cpu=self._share(app),
                    memory=human_mem(app.get("memory_bytes") or 0))
            row.seen = {pid: stat[1] for pid in app_pids(app) if (stat := process_stat(pid))}
            # Only what can be ended gets the button: processes of this user,
            # and nothing that Vole is a part of or has started.
            if not any(is_ours(pid) for pid in row.seen):
                row.ends = {pid: start for pid, start in row.seen.items() if pid > 1 and process_start(pid) == start}
            row.end.set_sensitive(True)
            row.end.set_visible(bool(row.ends))
            if row.ends:
                describe(row.end, f"End {name}")
                which = f"process {next(iter(row.ends))}" if len(row.ends) == 1 else f"{len(row.ends)} processes"
                tip = printable(f"Ask {name} ({which}) to quit")
                if row.end.get_tooltip_text() != tip:
                    row.end.set_tooltip_text(tip)

    def _ask_end(self, row):
        if not row.ends:
            return
        ends, name = row.ends, self._app_name(row.app)
        if len(ends) == 1:
            words = f"{name} (process {next(iter(ends))}) will be asked to quit. Unsaved work in it may be lost."
        else:
            words = (f"{name} and everything it runs, {len(ends)} processes, will be asked to quit. "
                     "Unsaved work in them may be lost.")
        confirm(self.get_root(), f"End {name}?", words, f"End {name}" if len(name) <= 20 else "End it",
                lambda: self._end(ends, name))

    def _end(self, ends: dict[int, int], name: str):
        asked, why = False, ""
        for pid, start in ends.items():
            # While the question was open the process may have ended and its
            # number may have gone to another one.
            if process_start(pid) != start:
                continue
            try:
                os.kill(pid, signal.SIGTERM)
                asked = True
            except ProcessLookupError:  # its parent took it along
                continue
            except OSError as e:
                why = e.strerror
        if asked:
            toast(self, f"{name} was asked to quit")
        else:
            toast(self, f"{name} could not be ended: {why}" if why else f"{name} has already ended")
