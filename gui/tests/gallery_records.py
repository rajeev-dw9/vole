"""History and Preferences for gallery.py and test_records.py: every state of
the two pages, with made-up runs. HOME must be a throwaway folder: Preferences
reads the real files, so this writes them there."""

import os
import time
from pathlib import Path

from volegui.history import HistoryPage
from volegui.prefs import PrefsPage, purge_paths_path, whitelist_path


class Told:
    """Stands in for the app and its engine: answers at once, from here."""

    def __init__(self, history=None, rules="Thumbnails\nTrash\npip cache\nnpm cache\nPackage cache\n"):
        self.engine, self.said, self.rules, self.shown = self, history, rules, ""

    def lookup_action(self, _name):
        return None

    def show_page(self, name):
        self.shown = name

    def history(self, _limit):
        if isinstance(self.said, Exception):
            raise self.said
        return self.said

    def run_text(self, _args, timeout=0):
        return (0, self.rules) if self.rules else (1, "Unknown option")

    def call_async(self, fn, done):
        try:
            result, error = fn(), None
        except Exception as e:  # noqa: BLE001 - as the engine hands it on
            result, error = None, e
        done(result, error)

    def version(self):
        return "2.0.0"

    def codename(self):
        return "Birch"


def told_history(*runs):
    """What `vole history --json` prints. A run: (seconds ago, command,
    (action, path, detail)...), newest first."""
    now, home = time.time(), str(Path.home())
    sessions, changes = [], []
    for seconds, command, *files in runs:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - seconds))
        n = dict.fromkeys(("removed", "trashed", "skipped", "failed", "other"), 0)
        run_id = str(len(sessions))
        for action, path, words in files:
            n["failed" if action == "task_failed" else action if action in n else "other"] += 1
            changes.append({"timestamp": stamp, "command": command, "run_id": run_id, "action": action,
                            "path": path.replace("~", home, 1), "detail": words})
        sessions.append({"command": command, "run_id": run_id, "started_at": stamp, "operation_count": len(files),
                         "actions": n})
    return {"logs": {"operations": home + "/.local/state/vole/operations.log"}, "sessions": sessions,
            "operations": changes}


DAY = 86400
RUNS = told_history(
    (0, "clean", ("failed", "~/.cache/mozilla/firefox/k2.default/cache2", "interrupted"),
     ("skipped", "~/.cache/torch", "refused"),
     ("removed", "~/.local/share/Trash/files/Lecture recordings", "Trash"),
     ("removed", "~/.cache/pip/http-v2", "pip cache"),
     ("removed", "~/.npm/_cacache/index-v5", "npm cache"), ("removed", "~/.npm/_cacache/content-v2", "npm cache"),
     ("removed", "~/.cache/thumbnails/large", "Thumbnails"), ("removed", "~/.cache/thumbnails/normal", "Thumbnails")),
    (600, "purge", ("failed", "~/work/blog/node_modules", "partly removed")),
    (900, "purge", ("removed", "~/work/shop/node_modules", "412MB"), ("removed", "~/work/api/target", "1.84GB")),
    (DAY + 40, "analyze", ("trashed", "~/Downloads/ubuntu-24.04.1-desktop-amd64.iso", "6.20GB")),
    (DAY + 3000, "uninstall", ("trashed", "~/.cache/obs-studio", ""), ("trashed", "~/.config/obs-studio", ""),
     ("removed", "apt:obs-studio", "")),
    (5 * DAY, "optimize", ("rebuilt", "~/.cache/fontconfig", "fc-cache")),
    (5 * DAY + 60, "uninstall", ("trashed", "~/Applications/Android Studio.AppImage", "")),
    (400 * DAY, "clean", ("removed", "~/.cache/pip/http", "pip cache")))


def history():
    page = HistoryPage(Told(RUNS))
    page.load()
    return page


def history_search():
    page = history()
    page.search.set_text("obs")
    page._search("obs")
    return page


def history_empty():
    page = HistoryPage(Told(told_history()))
    page.load()
    return page


def history_failed():
    page = HistoryPage(Told(OSError("Cannot read ~/.local/state/vole/operations.log.")))
    page.load()
    return page


def _with_files(keep, projects):
    folder = Path(whitelist_path()).parent
    assert os.path.realpath(Path.home()) != os.path.realpath(os.path.expanduser(f"~{os.environ.get('USER', '')}")) \
        or os.environ.get("VOLE_SANDBOX"), "HOME must be a throwaway folder"
    for name in (folder, Path.home() / "work", Path.home() / ".cache/huggingface"):
        os.makedirs(name, exist_ok=True)
    for path, words in ((whitelist_path(), keep), (purge_paths_path(), projects)):
        Path(path).write_text(words)
    page = PrefsPage(Told())
    page.on_shown()
    page.on_shown = page.refresh = lambda: None  # the next state writes other files
    return page


def prefs():
    return _with_files("Thumbnails\nTrash\n~/.cache/huggingface\n~/.config/*/Cache\norg.gimp.GIMP cache\nmy photos\n",
                       "~/work\n/mnt/projects\n/usr/local\n")


def prefs_empty():
    page = _with_files("", "")
    page.keep.entry.set_text("my photos")
    page.keep.add("my photos")  # refused, with the reason under the field
    return page


def prefs_blocked():
    return _with_files("T\0r\0a\0s\0h\0\n", "~/work\n")


STATES = {"history": history, "history-search": history_search, "history-empty": history_empty,
          "history-failed": history_failed, "prefs": prefs, "prefs-empty": prefs_empty,
          "prefs-blocked": prefs_blocked}
