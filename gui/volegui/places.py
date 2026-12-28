# Vole GUI - what the Analyze page knows about files and folders, without any
# widget: the analyzer's JSON as Items, plus what only this side can tell
# (dates, links, which items the engine will not move to the Trash and why).
#
# read() and names() look at the disk, so they run in a worker thread: a
# network share that does not answer must not freeze the window.

from __future__ import annotations

import base64
import os
import stat
import time
from dataclasses import dataclass, field

from gi.repository import GLib

APPS_NEED = "Your apps need this"
APPS_EXPECT = "Apps expect this folder"
USE_CLEAN = "Use Clean for these"
SYSTEM_NEEDS = "Your system needs this"
SECRETS = "Holds your keys or passwords"
HOLDS_HOME = "Holds your home folder"
PROTECTED_LINK = "A link to a protected folder"
DRIVE = "Another drive, not measured"
NO_ACCESS = "No permission to look inside"
FAILED = "Could not be measured"
PARTLY = "Partly measured"

# What the engine refuses to move (cmd/analyze/delete.go). A lock here only
# says so beforehand; the engine checks again whatever this page sends.
SYSTEM_TREES = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/root", "/run", "/sbin", "/sys",
                "/usr", "/nix/store", "/snap", "/var/lib", "/var/log")
SYSTEM_FOLDERS = ("/", "/tmp", "/var")
APP_FOLDERS = (".config", ".local", ".local/bin", ".local/share", ".local/state", ".var", ".var/app")
SECRET_TREES = (".ssh", ".gnupg", ".local/share/keyrings", ".cache/doc")
OLD_ENTRIES = 100_000  # looked at inside one folder to call it old, as in cmd/analyze/insights.go
USER_FOLDERS = ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Public", "Templates", "Videos")

# The overview's rows: the engine's name -> (name, what it holds).
PLACES = {
    "Home": ("Home", "Your files and what your apps keep"),
    "User Cache": ("App caches", "Files your apps make again when needed"),
    "System (/usr)": ("System", "Installed programs, in /usr"),
    "Variable Data (/var)": ("System data", "Packages, databases and logs, in /var"),
    "Optional (/opt)": ("Other programs", "Programs with a folder of their own, in /opt"),
}
CLEANED = USE_CLEAN
AGAIN = "Downloaded again when needed"
OFTEN = {
    "Old Downloads (90d+)": ("Old downloads", "Not changed for 90 days"),
    "Trash": ("Trash", "Files you deleted. Clean can empty it."),
    "Pacman Package Cache": ("Pacman packages", CLEANED),
    "yay Cache": ("yay cache", CLEANED),
    "paru Cache": ("paru cache", CLEANED),
    "npm Cache": ("npm cache", CLEANED),
    "pip Cache": ("pip cache", CLEANED),
    "uv Cache": ("uv cache", AGAIN),
    "Go Build Cache": ("Go build cache", CLEANED),
    "Go Modules": ("Go modules", AGAIN),
    "Cargo Registry": ("Cargo packages", AGAIN),
    "Rust Toolchains": ("Rust toolchains", "Remove unused ones with rustup"),
    "mise Installs": ("mise tools", "Remove unused ones with mise"),
    "mise Cache": ("mise cache", AGAIN),
    "Gradle Cache": ("Gradle cache", AGAIN),
    "JetBrains Cache": ("JetBrains cache", "Made again by the editors"),
    "Docker Data (rootless)": ("Docker data", "Docker manages this"),
    "Docker Data": ("Docker data", "Docker manages this"),
    "Ollama Models": ("Ollama models", "Remove unused ones with Ollama"),
    "Hugging Face Cache": ("Hugging Face models", AGAIN),
    "Flatpak (user)": ("Flatpak apps", "Remove unused ones in Apps"),
    "Flatpak (system)": ("Flatpak apps", "For all accounts. Remove them in Apps."),
    "Steam": ("Steam", "Games. Remove them in Steam."),
    "Podman Storage": ("Podman data", "Podman manages this"),
    "systemd Journal": ("System logs", "Clean can shorten these"),
    "Core Dumps": ("Crash records", "What crashed programs left behind"),
}


@dataclass
class Item:
    """One file or folder. size is None while, or when, nobody knows it."""
    name: str
    path: str                      # raw: hand it back to the engine as it is
    size: int | None = None
    is_dir: bool = False
    link: bool = False
    state: str = ""                # "", partial, drive, denied, failed, waiting
    modified: float | None = None
    lock: str = ""                 # why it cannot be moved to the Trash
    note: str = ""                 # the overview's second column
    again: bool = False            # build tools make it again
    older: int = 0                 # only what was not changed for so many days
    covered: bool = False          # overview: part of another row

    @property
    def opens(self) -> bool:
        return self.is_dir and self.state != "drive"


@dataclass
class Folder:
    """What one measurement found. path None is the overview of the computer."""
    path: str | None
    older: int = 0
    items: list[Item] = field(default_factory=list)
    often: list[Item] = field(default_factory=list)   # overview: worth a look, inside the places
    files: list[Item] = field(default_factory=list)   # the largest files further down
    total: int = 0
    count: int = 0                 # files in it, 0 when not known
    partial: bool = False
    movable: bool = False          # the user may take things out of this folder
    fresh: bool = False            # nothing in it came from an earlier visit
    waiting: bool = False          # only names so far


# ---- what stays where it is ----------------------------------------------------
def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


class Guard:
    """Tells which items the engine will not move, in words for a lock."""

    def __init__(self):
        home = os.path.expanduser("~").rstrip("/") or "/"
        homes = {home, os.path.realpath(home)}
        data = os.environ.get("XDG_DATA_HOME", "")
        data = data if os.path.isabs(data) else home + "/.local/share"
        self.trash = data.rstrip("/") + "/Trash"
        self.trees = {t: SYSTEM_NEEDS for t in SYSTEM_TREES}
        self.trees |= {os.path.realpath(t): SYSTEM_NEEDS for t in SYSTEM_TREES}
        self.trees |= {t: USE_CLEAN for t in (self.trash, os.path.realpath(self.trash))}
        self.exact = {f: SYSTEM_NEEDS for f in SYSTEM_FOLDERS}
        self.holds = homes | {self.trash, os.path.realpath(self.trash)}
        for h in homes:
            self.trees |= {f"{h}/{t}": SECRETS for t in SECRET_TREES}
            self.exact |= {f"{h}/{f}": APPS_NEED for f in APP_FOLDERS}
            self.exact |= {f"{h}/{f}": APPS_EXPECT for f in USER_FOLDERS}
            self.exact[f"{h}/.cache"] = USE_CLEAN
        for name in ("CONFIG", "DATA", "STATE", "CACHE"):
            folder = os.environ.get(f"XDG_{name}_HOME", "")
            if os.path.isabs(folder):
                self.exact[os.path.normpath(folder)] = USE_CLEAN if name == "CACHE" else APPS_NEED
        for which in range(GLib.UserDirectory.N_DIRECTORIES):  # their names in the user's language
            folder = GLib.get_user_special_dir(GLib.UserDirectory(which))
            if folder and folder.rstrip("/") not in homes:
                self.exact.setdefault(folder.rstrip("/"), APPS_EXPECT)
        self.mounts = _mounts()

    def why(self, path: str, link: bool = False) -> str:
        parent = os.path.realpath(os.path.dirname(path))
        real = os.path.join(parent, os.path.basename(path))
        # The engine looks through a link, though it would move only the link.
        if link and self.why(os.path.realpath(path)):
            return PROTECTED_LINK
        for p in dict.fromkeys((path, real)):
            if p in self.exact:
                return self.exact[p]
            for tree, words in self.trees.items():
                if _inside(p, tree):
                    return words
            if os.path.basename(p) == f".Trash-{os.getuid()}":
                return USE_CLEAN
            if os.path.dirname(p) == "/home":
                return "Someone's home folder"
        if any(_inside(h, real) for h in self.holds):
            return HOLDS_HOME
        if any(_inside(m, real) for m in self.mounts):
            return "Has another drive inside"
        return ""


def _mounts() -> list[str]:
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
            points = [line.split(" ")[4] for line in f if line.count(" ") > 4]
    except OSError:
        return []
    for code, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
        points = [p.replace(code, char) for p in points]
    return [p for p in points if p != "/"]


# ---- reading -------------------------------------------------------------------
def _raw(e: dict) -> str:
    """The path as the disk has it: JSON cannot carry a name that is not UTF-8."""
    if e.get("path_b64"):
        return os.fsdecode(base64.b64decode(e["path_b64"]))
    return e.get("path") or ""


def _look(item: Item):
    """What the disk itself says: when it was changed, whether it is a link."""
    try:
        st = os.lstat(item.path)
    except OSError:
        return
    item.modified = st.st_mtime
    item.link = stat.S_ISLNK(st.st_mode)


def _item(e: dict) -> Item:
    path = _raw(e)
    item = Item(os.path.basename(path.rstrip("/")) or path, path, int(e.get("size") or 0), bool(e.get("is_dir")))
    item.again = bool(e.get("cleanable"))
    if e.get("mounted"):
        item.size, item.state = None, "drive"
    elif e.get("scan_status") == "unavailable" or e.get("measured") is False:
        item.size, item.state = None, "failed"
        if not os.access(path, os.R_OK | os.X_OK):
            item.state = "denied"
    elif e.get("scan_status") == "partial":
        item.state = "partial"
    return item


def _largest_first(items: list[Item]) -> list[Item]:
    return sorted(items, key=lambda i: (i.size is None, -(i.size or 0), i.name.casefold()))


def _old(items: list[Item], path: str, before: float) -> list[Item]:
    """The items of path that are not hidden and were not changed since before,
    which for a folder includes everything in it. The engine's row "Old
    Downloads" follows the same rule (measureOldDownloads)."""
    try:
        device = os.stat(path).st_dev
    except OSError:
        return []
    return [i for i in items if not i.name.startswith(".") and i.modified is not None and i.modified < before
            and (not i.is_dir or i.link or _untouched(i.path, before, device))]


def _untouched(folder: str, before: float, device: int) -> bool:
    """A folder's own date only says when something directly in it came or went,
    so this looks at what is inside. What cannot be seen, is on another drive
    or is too much to look at does not count as old."""
    seen, todo = 0, [folder]
    try:
        if os.lstat(folder).st_dev != device:
            return False
        while todo:
            with os.scandir(todo.pop()) as entries:
                for e in entries:
                    seen, st = seen + 1, e.stat(follow_symlinks=False)
                    if seen > OLD_ENTRIES or st.st_mtime >= before or st.st_dev != device:
                        return False
                    if stat.S_ISDIR(st.st_mode):
                        todo.append(e.path)
    except OSError:
        return False
    return True


def read(data: dict, path: str | None, older: int = 0, fresh: bool = False) -> Folder:
    """The analyzer's JSON for path as a Folder. older keeps only what lies
    directly in it, is not hidden and was not changed for so many days."""
    folder = Folder(path, older, total=int(data.get("total_size") or 0), count=int(data.get("total_files") or 0),
                    partial=(data.get("scan_status") or "complete") != "complete", fresh=fresh)
    for e in data.get("entries") or []:
        item = _item(e)
        if path is None:
            _describe(item, e)
        # What is part of another row has a list of its own: the first adds up.
        (folder.often if path is None and e.get("insight") and item.covered else folder.items).append(item)
    if path is None:
        folder.often, folder.items = _largest_first(folder.often), _largest_first(folder.items)
        return folder

    guard = Guard()
    folder.movable = os.access(path, os.W_OK | os.X_OK)
    for item in folder.items:
        _look(item)
        item.lock = DRIVE if item.state == "drive" else guard.why(item.path, item.link)
    if older:
        folder.items = _old(folder.items, path, time.time() - older * 86400)
        folder.total, folder.count = sum(i.size or 0 for i in folder.items), 0
        folder.partial = any(i.state for i in folder.items)  # not what the rest of the folder holds
    else:
        # Files directly in the folder are in the list above already.
        for e in data.get("large_files") or []:
            item = _item(e)
            if os.path.dirname(item.path) != path.rstrip("/"):
                item.lock = guard.why(item.path)
                folder.files.append(item)
        folder.files = _largest_first(folder.files)
    folder.items = _largest_first(folder.items)
    return folder


def _describe(item: Item, e: dict):
    """An overview row in the page's words."""
    given = e.get("name") or item.name
    item.covered, item.older = bool(e.get("covered")), int(e.get("older_than_days") or 0)
    item.name, item.note = (OFTEN if e.get("insight") else PLACES).get(given, (given, ""))
    if item.older:
        item.note = f"Not changed for {item.older} days"
    if not item.note:
        item.note = f"In {item.path}"


def names(path: str | None, older: int = 0) -> Folder:
    """What there is to measure, before anything is known about its size."""
    if path is None:
        home = os.path.expanduser("~")
        where = {"Home": home, "User Cache": home + "/.cache", "System (/usr)": "/usr",
                 "Variable Data (/var)": "/var", "Optional (/opt)": "/opt"}
        items = [Item(PLACES[k][0], p, None, True, state="waiting", note=PLACES[k][1])
                 for k, p in where.items() if os.path.isdir(p)]
        return Folder(None, items=items, waiting=True)
    items = []
    try:
        with os.scandir(path) as entries:
            for e in entries:
                item = Item(e.name, os.path.join(path, e.name), None, e.is_dir(follow_symlinks=False),
                            state="waiting")
                _look(item)
                items.append(item)
    except OSError:
        pass  # the measurement says what is wrong
    if older:
        items = _old(items, path, time.time() - older * 86400)
    items.sort(key=lambda i: (not i.is_dir, i.name.casefold()))
    return Folder(path, older, items=items, waiting=True, movable=os.access(path, os.W_OK | os.X_OK))


# ---- after a move to the Trash -------------------------------------------------
def alone(items: list[Item]) -> list[Item]:
    """Without those that lie in a folder which is in the list as well."""
    folders = [i.path for i in items if i.is_dir and not i.link]
    return [i for i in items if not any(i.path != f and _inside(i.path, f) for f in folders)]


def without(folder: Folder, gone: set[str]) -> Folder:
    """The folder after the paths in gone have left it, with nothing measured
    again: rows go, and what they were part of gets smaller."""
    for item in alone([i for i in folder.items + folder.files if i.path in gone]):
        size = item.size or 0
        folder.total = max(0, folder.total - size)
        for around in folder.items:
            if around.path != item.path and around.size and _inside(item.path, around.path):
                around.size = max(0, around.size - size)
    folder.count = 0  # how many files a folder held is not known here
    left = lambda i: not any(_inside(i.path, g) for g in gone)  # noqa: E731
    folder.items = _largest_first([i for i in folder.items if left(i)])
    folder.files = [i for i in folder.files if left(i)]
    return folder


def holds_trash(path: str | None, moved: set[str] | frozenset[str] = frozenset()) -> bool:
    """Whether the paths in moved are still inside this folder, now that they
    are in the Trash: the one at home, or that of the drive they were on."""
    if path is None:
        return False
    guard = Guard()
    trashes = [guard.trash]
    for parent in {os.path.realpath(os.path.dirname(p)) for p in moved}:
        drive = max((m for m in guard.mounts if _inside(parent, m)), key=len, default="/")
        trashes += filter(os.path.isdir, [os.path.join(drive, f".Trash-{os.getuid()}")])
    return any(_inside(os.path.realpath(t), os.path.realpath(path)) for t in trashes)


# Said once for one item or for many, so without "it".
REASONS = (("something is mounted", "Another drive is mounted inside."),
           ("temporary memory", "Temporary memory has no Trash."),
           ("no trash on", "The drive has no Trash."), ("another filesystem", "The drive has no Trash."),
           ("system disk", "The drive has no Trash."), ("protected path", "Vole does not move protected files."),
           ("permission denied", "Only an administrator can do this."),
           ("not permitted", "Only an administrator can do this."),
           ("no such file", "Not there anymore."), ("no space left", "The disk is full."))


def reason(error: str) -> str:
    """The engine's reason for not moving something, in plain words."""
    low = error.lower()
    for words, plain in REASONS:
        if words in low:
            return plain
    error = error.strip().rstrip(".")
    return error[:1].upper() + error[1:] + "." if error else "Vole could not find out why."
