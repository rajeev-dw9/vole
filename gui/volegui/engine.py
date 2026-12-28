# Vole GUI - bridge to the Vole engine (the bash/Go command line tool).
#
# The GUI never deletes anything itself: every scan and every change goes
# through the engine so its safety checks (allowlisted caches, running-owner
# probes, Trash moves, mount checks, operations log) stay in force.
#
# Structured output comes from three places:
#   - JSON commands:   status --json/--watch, analyze --json, uninstall --list,
#                      history --json
#   - porcelain:       clean/optimize/purge --porcelain <fd>, tab separated
#                      records on a pipe we hand to the child
#   - plain text:      everything else, shown to the user verbatim

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import weakref
from pathlib import Path
from typing import Callable, Iterable, Optional

from gi.repository import GLib

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r", "\n")


def find_engine_root() -> Path:
    """The folder that holds the `vole` script, lib/ and bin/."""
    here = Path(__file__).resolve()
    candidates = []
    env = os.environ.get("VOLE_ENGINE_DIR")
    if env:
        candidates.append(Path(env))
    candidates.append(here.parents[2])  # <root>/gui/volegui/engine.py
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    candidates.append(Path(data_home) / "vole")
    for c in candidates:
        if (c / "vole").is_file() and (c / "lib" / "core" / "common.sh").is_file():
            return c
    raise FileNotFoundError(
        "Vole engine not found. Set VOLE_ENGINE_DIR to the folder that holds the `vole` script."
    )


NO_REASON = "It stopped unexpectedly."  # a command that failed without a word


class EngineError(Exception):
    pass


class Job:
    """One running engine command. Callbacks arrive on the GTK main loop."""

    GRACE = 3.0  # seconds from asking a run to stop to telling it

    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self.cancelled = False

    def cancel(self):
        """Ask the run to stop. It still reports what it did and then calls
        on_done; until then the page should say "Stopping…"."""
        if self.cancelled:
            return
        self.cancelled = True
        if self.running():
            # The engine traps INT, writes its summary and cleans up.
            self._signal(signal.SIGINT)
            GLib.timeout_add(int(self.GRACE * 1000), self._insist)

    def _insist(self):
        if self.running():
            self._signal(signal.SIGTERM)
        return False

    def _signal(self, sig: int):
        """Signal every process of the run. Not killpg: `timeout` puts itself
        and its child in a group of their own, and the engine's trap runs only
        once that child is gone. All of them are in the session we started."""
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                if os.getsid(int(name)) == self.proc.pid:
                    os.kill(int(name), sig)
            except OSError:  # gone, or root's: sudo passes the signal on itself
                continue

    def running(self) -> bool:
        return self.proc.poll() is None


class DeadJob(Job):
    """Stands in for a command that could not be started."""

    def __init__(self):  # noqa: D107 - there is no process
        self.cancelled = False

    def cancel(self):
        pass

    def running(self) -> bool:
        return False


def _post(fn: Callable, *a):
    """Run fn(*a) once on the main loop."""
    GLib.idle_add(lambda: (fn(*a), False)[1])


class Engine:
    def __init__(self, root: Optional[Path] = None):
        self.root = root or find_engine_root()
        self.script = str(self.root / "vole")
        self.askpass = str(Path(__file__).resolve().parent / "askpass.py")
        self.jobs: "weakref.WeakSet[Job]" = weakref.WeakSet()
        # When a run last ended that may have removed something: sizes that
        # Analyze measured before are out of date (the engine keeps them for days).
        self.removed_at = 0.0
        # Read once: after an update in place the running app is still the old one.
        self._version = self.installed_version()

    # ---- helpers ---------------------------------------------------------
    def helper(self, name: str) -> str:
        return str(self.root / "bin" / name)

    def built(self) -> bool:
        return all(os.access(self.helper(n), os.X_OK) for n in ("status-go", "analyze-go", "trash-go"))

    def _word(self, name: str) -> str:
        try:
            return (self.root / name).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return ""

    def version(self) -> str:
        """The version this app was started from."""
        return self._version

    def installed_version(self) -> str:
        """The version on disk now."""
        return self._word("VERSION") or "unknown"

    def codename(self) -> str:
        return self._word("CODENAME")

    def based_on(self) -> str:
        """The engine's own words: "Mole CLI 0.10.0 for Linux", or ""."""
        try:
            _rc, out = self.run_text(["--version"], timeout=10)
        except OSError:
            return ""
        found = re.search(r"based on (.+)", out)
        return found.group(1).strip() if found else ""

    def cancel_all(self) -> bool:
        """Stop whatever still runs; true if something did."""
        busy = [j for j in list(self.jobs) if j.running()]
        for job in busy:
            job.cancel()
        return bool(busy)

    def env(self, askpass: bool = False) -> dict:
        env = dict(os.environ)
        env["NO_COLOR"] = "1"
        env["TERM"] = "dumb"
        env.pop("MOLE_TEST_MODE", None)
        # On a full disk the engine cannot write the notes it makes for itself,
        # and then takes every build folder for one in use.
        if (folder := session_folder()) and not _has_room(env.get("TMPDIR") or "/tmp"):
            env["TMPDIR"] = folder
        if askpass:
            # sudo runs this helper for the password when there is no terminal.
            # An askpass the user already configured is kept.
            current = env.get("SUDO_ASKPASS", "")
            if not (current and os.access(current, os.X_OK)):
                env["SUDO_ASKPASS"] = self.askpass
        else:
            env.pop("SUDO_ASKPASS", None)
        return env

    # ---- one-shot commands ----------------------------------------------
    def run_text(self, args: Iterable[str], timeout: int = 300) -> tuple[int, str]:
        """Run to completion (call from a worker thread). Returns (rc, output)."""
        try:
            p = subprocess.run(
                [self.script, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self.env(),
                timeout=timeout,
                cwd="/",
            )
        except subprocess.TimeoutExpired as e:
            return 124, strip_ansi((e.stdout or b"").decode("utf-8", "replace")) + "\nTimed out."
        return p.returncode, strip_ansi(p.stdout.decode("utf-8", "replace"))

    def run_json(self, args: Iterable[str], timeout: int = 300):
        p = subprocess.run(
            [self.script, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.env(),
            timeout=timeout,
            cwd="/",
        )
        out = p.stdout.decode("utf-8", "replace")
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            err = strip_ansi(p.stderr.decode("utf-8", "replace")).strip()
            raise EngineError(err or strip_ansi(out).strip() or NO_REASON)

    def call_async(self, fn: Callable, done: Callable, *args):
        """Run fn(*args) in a worker thread; done(result, error) on the main loop."""

        def work():
            try:
                result, error = fn(*args), None
            except Exception as e:  # noqa: BLE001 - reported to the user
                result, error = None, e
            GLib.idle_add(lambda: (done(result, error), False)[1])

        threading.Thread(target=work, daemon=True).start()

    # ---- streaming commands ---------------------------------------------
    def stream(
        self,
        args: list[str],
        on_record: Optional[Callable[[list[str]], None]] = None,
        on_text: Optional[Callable[[str], None]] = None,
        on_done: Optional[Callable[[int], None]] = None,
        porcelain: bool = True,
        askpass: bool = False,
    ) -> Job:
        """Start an engine command. Porcelain records and text lines are
        delivered in order on the main loop, then on_done(exit status). A
        command that cannot be started ends with status 127 and says why.

        Bytes in a record that are not UTF-8 arrive as surrogates, so a path
        can be handed back to the engine unchanged (os.fsencode); show paths
        through util.display_path."""
        pass_fds: tuple = ()
        rfd = wfd = -1
        cmd = [self.script, *args]
        if porcelain:
            rfd, wfd = os.pipe()
            os.set_inheritable(wfd, True)
            cmd += ["--porcelain", str(wfd)]
            pass_fds = (wfd,)
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self.env(askpass=askpass),
                pass_fds=pass_fds,
                start_new_session=True,
                cwd="/",
            )
        except OSError as e:
            if porcelain:
                os.close(rfd)
                os.close(wfd)
            if on_text:
                _post(on_text, f"Could not start the Vole engine: {e.strerror or e}")
            if on_done:
                _post(on_done, 127)
            return DeadJob()
        if porcelain:
            os.close(wfd)
        job = Job(proc)
        self.jobs.add(job)
        removes = args[0] in ("clean", "purge") and "--dry-run" not in args
        pending = {"n": 2 if porcelain else 1}
        lock = threading.Lock()

        def finish_one():
            with lock:
                pending["n"] -= 1
                last = pending["n"] == 0
            if last:
                rc = proc.wait()
                if removes:
                    self.removed_at = time.time()
                if on_done:
                    _post(on_done, rc)

        def read_records():
            with os.fdopen(rfd, "r", encoding="utf-8", errors="surrogateescape", newline="\n") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if line and on_record:
                        _post(on_record, line.split("\t"))
            finish_one()

        def read_text():
            assert proc.stdout is not None
            for raw in proc.stdout:
                text = strip_ansi(raw.decode("utf-8", "replace")).rstrip("\n")
                if on_text:
                    for part in text.split("\n"):
                        _post(on_text, part)
            proc.stdout.close()
            finish_one()

        if porcelain:
            threading.Thread(target=read_records, daemon=True).start()
        threading.Thread(target=read_text, daemon=True).start()
        return job

    def fetch(self, args: Iterable[str], on_done: Callable, timeout: int = 900) -> Job:
        """Run a command that prints JSON, with a Job to stop it. Then, on the
        main loop, on_done(result, error): error is an EngineError with the
        engine's own words, and also set when the job was cancelled."""
        try:
            proc = subprocess.Popen(
                [self.script, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.env(),
                start_new_session=True,
                cwd="/",
            )
        except OSError as e:
            _post(on_done, None, EngineError(f"Could not start the Vole engine: {e.strerror or e}"))
            return DeadJob()
        job = Job(proc)
        self.jobs.add(job)

        def work():
            late = False
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                late = True
                job._signal(signal.SIGKILL)
                out, err = proc.communicate()
            result, error = None, None
            if late:
                error = EngineError("It took too long and was stopped.")
            elif job.cancelled:
                error = EngineError("Stopped.")
            else:
                shown = out.decode("utf-8", "replace")
                try:
                    result = json.loads(shown)
                except json.JSONDecodeError:
                    why = strip_ansi(err.decode("utf-8", "replace")).strip() or strip_ansi(shown).strip()
                    error = EngineError(why or NO_REASON)
            _post(on_done, result, error)

        threading.Thread(target=work, daemon=True).start()
        return job

    def watch_status(self, on_snapshot: Callable[[dict], None], interval: int = 2,
                     on_done: Optional[Callable[[int], None]] = None) -> Job:
        """Stream `status --watch` snapshots (newline-delimited JSON).
        on_done(exit status) if it ends without having been cancelled: the
        numbers on screen are old from then on."""
        try:
            proc = subprocess.Popen(
                [self.helper("status-go"), "--watch", "--interval", f"{interval}s"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=self.env(),
                start_new_session=True,
                cwd="/",
            )
        except OSError:
            if on_done:
                _post(on_done, 127)
            return DeadJob()
        job = Job(proc)
        self.jobs.add(job)

        def read():
            assert proc.stdout is not None
            for raw in proc.stdout:
                try:
                    snap = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not job.cancelled:
                    _post(on_snapshot, snap)
            proc.stdout.close()
            rc = proc.wait()
            if on_done and not job.cancelled:
                _post(on_done, rc)

        threading.Thread(target=read, daemon=True).start()
        return job

    # ---- specific commands ----------------------------------------------
    def list_apps(self) -> list[dict]:
        return self.run_json(["uninstall", "--list"], timeout=180)

    def history(self, limit: int = 100) -> dict:
        return self.run_json(["history", "--json", "--limit", str(limit)], timeout=60)

    @staticmethod
    def analyze_args(path: Optional[str], fresh: bool = False) -> list[str]:
        """For fetch(): the analyzer on one folder, or the overview for None.
        fresh ignores what was measured before."""
        return ["analyze", "--json", *(["--fresh"] if fresh else []), *(["--", path] if path else [])]

    def analyze(self, path: Optional[str], fresh: bool = False) -> dict:
        return self.run_json(self.analyze_args(path, fresh), timeout=900)

    def trash(self, paths: list[str], on_done: Callable[[list[str], list[str]], None]) -> Job:
        """Move paths to the freedesktop Trash through the analyzer's guarded
        sink (protected system and key folders are refused, every move is
        written to the operations log). Then, on the main loop, on_done(moved
        paths, error lines). Stopping the job leaves the rest where it is."""
        try:
            proc = subprocess.Popen(
                [self.helper("analyze-go"), "--trash", "--", *paths],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.env(),
                start_new_session=True,
                cwd="/",
            )
        except OSError as e:  # also more names than one command can take
            _post(on_done, [], [f"Could not start the Vole engine: {e.strerror or e}"])
            return DeadJob()
        job = Job(proc)
        self.jobs.add(job)

        def work():
            out, err = job.proc.communicate()  # and jobs has it for as long as it runs
            moved, errors = [], []
            for line in out.decode("utf-8", "replace").splitlines():
                parts = line.split("\t")
                if len(parts) >= 2 and parts[0] == "ok":
                    moved.append(parts[1])
            for line in err.decode("utf-8", "replace").splitlines():
                parts = line.split("\t")
                if len(parts) >= 3 and parts[0] == "error":
                    errors.append(parts[2])
                elif line.strip() and parts[0] != "warning":
                    errors.append(line.strip())
            _post(on_done, moved, errors)

        threading.Thread(target=work, daemon=True).start()
        return job

    # ---- terminal hand-off ----------------------------------------------
    # What each terminal needs before the command to run, and how it is told
    # to stay in the foreground until the command ends.
    TERMINALS = {
        "gnome-terminal": ["--wait", "--title={title}", "--"],
        "kgx": ["--wait", "-e"],
        "ptyxis": ["--standalone", "--"],
        "konsole": ["--hide-menubar", "-e"],
        "xfce4-terminal": ["--disable-server", "--title={title}", "-x"],
        "kitty": ["--title", "{title}"],
        "alacritty": ["--title", "{title}", "-e"],
        "foot": ["--title={title}"],
        "wezterm": ["start", "--"],
        "tilix": ["-e"],
        "x-terminal-emulator": ["-e"],
        "xterm": ["-T", "{title}", "-e"],
    }
    HANDED_OVER = 5.0  # seconds for a window another process opens to appear

    def terminal_commands(self, args: list[str], title: str, token: str = "") -> list[list[str]]:
        """Command lines that run the engine in a terminal and wait for it, the
        user's own choice ($TERMINAL) first. Steps that need the package
        manager's own confirmation or a password typed at sudo's prompt run
        there. With a token (a file) the command runs only if it can remove
        that file first."""
        quoted = " ".join(_shquote(a) for a in [self.script, *args])
        claim = f"rm -- {_shquote(token)} 2> /dev/null || exit 1; " if token else ""
        inner = (
            f"{claim}{quoted}; rc=$?; echo; "
            'read -n1 -rsp "Press any key to close this window." _; exit $rc'
        )
        out, seen = [], set()
        for term in [os.environ.get("TERMINAL", ""), *self.TERMINALS]:
            path = shutil.which(term) if term else None
            name = os.path.basename(term)
            if path is None or name in seen:
                continue
            seen.add(name)
            before = [a.replace("{title}", title) for a in self.TERMINALS.get(name, ["-e"])]
            out.append([path, *before, "bash", "-c", inner])
        return out

    def run_in_terminal(self, args: list[str], title: str, on_done: Callable[[bool], None]) -> bool:
        """False when there is no terminal at all. Otherwise on_done(opened)
        after the window has closed; opened is False when every terminal
        refused to start, and then nothing has run.

        A terminal's exit status does not say whether it opened: it may be the
        command's own. So the command takes a token away before it does
        anything. While the token is there nothing has run, and once it is
        removed here nothing can, however late that terminal is; only then is
        the next one tried."""
        if not self.terminal_commands(args, title):
            return False

        def attempt(nth: int) -> Optional[bool]:
            """Whether the command ran; None when there is no such terminal."""
            token = private_file("vole-terminal-")
            try:
                cmds = self.terminal_commands(args, title, token)
                if nth >= len(cmds):
                    return None
                try:
                    rc = subprocess.run(cmds[nth], stdin=subprocess.DEVNULL, cwd=os.path.expanduser("~")).returncode
                except OSError:
                    return False
                end = time.monotonic() + (self.HANDED_OVER if rc == 0 else 0)
                while os.path.exists(token) and time.monotonic() < end:
                    time.sleep(0.05)
            finally:
                try:
                    os.unlink(token)
                    taken = False
                except FileNotFoundError:
                    taken = True
            return taken

        def work():
            nth, ran = 0, False
            try:
                while ran is False:
                    ran = attempt(nth)
                    nth += 1
            except OSError:  # no room for a token: better not at all than twice
                ran = False
            if ran and args[0] == "uninstall":
                self.removed_at = time.time()
            _post(on_done, bool(ran))

        threading.Thread(target=work, daemon=True).start()
        return True


def session_folder() -> str:
    """The folder in memory this login has for itself, or ""."""
    folder = os.environ.get("XDG_RUNTIME_DIR", "")
    return folder if os.path.isdir(folder) and os.access(folder, os.W_OK) else ""


def _has_room(folder: str) -> bool:
    try:
        fs = os.statvfs(folder)
    except OSError:
        return False
    return fs.f_bavail * fs.f_frsize >= 1_000_000


def private_file(prefix: str, content: bytes = b"") -> str:
    """A new file only this user can reach, for the engine to read. The
    session's own folder is in memory, so it works on a full disk. OSError
    when there is no room anywhere."""
    fd, path = tempfile.mkstemp(prefix=prefix, dir=session_folder() or None)
    try:
        with open(fd, "wb") as f:
            f.write(content)
    except OSError:
        os.unlink(path)
        raise
    return path


def _shquote(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"
