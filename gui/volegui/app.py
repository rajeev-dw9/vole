# Vole GUI - application and main window.
#
# The window is a sidebar and one page. The sidebar holds seven destinations
# in three groups, each with a known figure beside it; under 760 px it becomes
# a rail of icons. Preferences, Keyboard shortcuts and About are in the menu.

from __future__ import annotations

import os
import signal
import sys
import traceback
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import theme  # noqa: E402
from .engine import Engine  # noqa: E402
from .util import APP_ID, toast  # noqa: E402
from .widgets import (BrandMark, ConfirmDialog, LineIcon, Page, Sensor, Sheet, V, describe,  # noqa: E402
                      set_class, text)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# (heading, [(name, title)]); a page's icon has its name
GROUPS = [
    ("Free up space", [("clean", "Clean"), ("apps", "Apps"), ("purge", "Build output")]),
    ("Inspect", [("status", "Status"), ("analyze", "Analyze"), ("optimize", "Optimize")]),
    ("Records", [("history", "History")]),
]
PAGES = [entry for _heading, entries in GROUPS for entry in entries]
NAMES = [name for name, _title in PAGES] + ["prefs"]
ALIASES = {"preferences": "prefs", "build": "purge", "build-output": "purge"}
SIDEBAR_WIDTH = 208
RAIL_WIDTH = 48
RAIL_BELOW = 760

SHORTCUTS = [
    ("Go to a page, in the order of the sidebar", "Alt+1 to Alt+7"),
    ("Scan or load again", "F5"),
    ("Search", "Ctrl+F"),
    ("Tick or untick the row", "Space"),
    ("Open the folder in the row", "Enter"),
    ("Open or close a row", "Right, Left"),
    ("Back, and one folder up, in Analyze", "Alt+Left, Alt+Up"),
    ("Menu of the row", "Shift+F10"),
    ("Preferences", "Ctrl+,"),
    ("Keyboard shortcuts", "Ctrl+?"),
    ("Quit", "Ctrl+Q"),
]


class NavRow(Gtk.Button):
    """One destination: icon, name, and at the right a figure or a warning."""

    def __init__(self, title: str, icon: str):
        super().__init__()
        self.add_css_class("vole-nav")
        self.title, self.current, self.rail = title, False, False
        self.box = Gtk.Box(spacing=10, margin_start=8, margin_end=8)
        self.icon = LineIcon(icon)
        self.box.append(self.icon)
        self.label = text(title, ellipsize="end")
        self.label.set_hexpand(True)
        self.box.append(self.label)
        self.note = text("", "vole-cap", "vole-t2", "vole-num", "vole-nav-note", xalign=1.0)
        self.box.append(self.note)
        self.warn = LineIcon("warn", tone="warn")
        self.box.append(self.warn)
        self.set_child(self.box)
        self.set_note("", False)

    def set_current(self, current: bool):
        self.current = current
        set_class(self, "current", current)
        self.set_note(self.note.get_text(), self.warned)

    def set_note(self, note: str, warn: bool):
        self.warned = warn
        self.note.set_text(note)
        self.note.set_visible(bool(note) and not self.rail)
        self.warn.set_visible(warn and not self.rail)
        describe(self, ", ".join(s for s in (self.title, note, "needs attention" if warn else "",
                                             "current page" if self.current else "") if s))
        self.set_tooltip_text(f"{self.title}, {note}" if note and self.rail else self.title if self.rail else None)

    def set_rail(self, rail: bool):
        self.rail = rail
        self.label.set_visible(not rail)
        self.icon.set_hexpand(rail)
        self.set_note(self.note.get_text(), self.warned)


class VoleWindow(Adw.ApplicationWindow):
    def __init__(self, app: "VoleApp"):
        super().__init__(application=app, title="Vole")
        self.set_default_size(1100, 760)
        self.set_size_request(700, 500)
        self.set_icon_name(APP_ID)
        self.app = app
        self.pages: dict[str, Gtk.Widget] = {}
        self.nav: dict[str, NavRow] = {}
        self.current: str | None = None
        self.rail = False
        self._leaving = False
        self._questions: dict[str, Sheet] = {}

        self.toasts = Adw.ToastOverlay()
        frame = Gtk.Overlay()
        self.sensor = Sensor(lambda *_: self.fit())
        frame.set_child(self.sensor)
        root = Gtk.Box()
        frame.add_overlay(root)
        frame.set_measure_overlay(root, True)
        self.toasts.set_child(frame)
        self.set_content(self.toasts)

        ready = app.engine is not None and app.engine.built()
        root.append(self._sidebar(ready))
        right = Gtk.Box(orientation=V, hexpand=True)
        right.append(self._titlebar())
        # Not homogeneous: only the page on screen decides the smallest size.
        self.stack = Gtk.Stack(vexpand=True, hexpand=True, hhomogeneous=False, vhomogeneous=False)
        right.append(self.stack)
        root.append(right)
        theme.watch_scale(self)
        self.connect("close-request", self._closing)

        if not ready:
            page = self._missing_engine()
            self.title_label.set_text(page.title)
            self.stack.add_named(page, "missing")
            return
        for name in NAMES:
            self._add_page(name)
        self.show_page("clean")

    # ---- frame -----------------------------------------------------------
    def _titlebar(self) -> Gtk.Widget:
        bar = Gtk.Box(spacing=12, height_request=48, margin_start=theme.MARGIN, margin_end=12)
        self.left_controls = Gtk.WindowControls(side=Gtk.PackType.START, valign=Gtk.Align.CENTER, visible=False)
        bar.append(self.left_controls)
        self.title_label = text("", "vole-b", ellipsize="end")
        self.title_label.set_hexpand(True)
        bar.append(self.title_label)
        bar.append(Gtk.WindowControls(side=Gtk.PackType.END, valign=Gtk.Align.CENTER))
        handle = Gtk.WindowHandle()
        handle.set_child(bar)
        return handle

    def _sidebar(self, ready: bool) -> Gtk.Widget:
        self.side = Gtk.Box(orientation=V)
        self.side.add_css_class("vole-sidebar")
        self.brand = Gtk.Box(spacing=9, height_request=48)
        self.side_controls = Gtk.WindowControls(side=Gtk.PackType.START, valign=Gtk.Align.CENTER)
        self.brand.append(self.side_controls)
        self.brand.append(BrandMark(22))
        self.brand_name = text("Vole", "vole-b")
        self.brand_name.set_hexpand(True)
        self.brand.append(self.brand_name)
        self.menu_button = self._menu_button()
        self.brand.append(self.menu_button)
        handle = Gtk.WindowHandle()
        handle.set_child(self.brand)
        self.side.append(handle)

        rows = Gtk.Box(orientation=V, margin_start=8, margin_end=7)
        self.headings = []
        for heading, entries in GROUPS:
            lb = text(heading, "vole-nav-heading")
            lb.set_margin_start(8)
            lb.set_margin_top(8 if not self.headings else 18)
            lb.set_margin_bottom(5)
            rows.append(lb)
            gap = Gtk.Separator(margin_top=8, margin_bottom=8, margin_start=6, margin_end=6)
            rows.append(gap)
            self.headings.append((lb, gap))
            for name, title in entries:
                row = NavRow(title, name)
                row.set_sensitive(ready)
                row.connect("clicked", lambda _b, n=name: self.show_page(n))
                self.nav[name] = row
                rows.append(row)
        grip = Gtk.WindowHandle(vexpand=True)
        grip.set_child(rows)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(grip)
        self.side.append(scroller)
        self.side_foot = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=8, margin_bottom=8, visible=False)
        self.side.append(self.side_foot)
        self._place(False)
        return self.side

    def _menu_button(self) -> Gtk.MenuButton:
        menu = Gio.Menu()
        menu.append("Preferences", "app.preferences")
        menu.append("Keyboard shortcuts", "app.shortcuts")
        menu.append("About Vole", "app.about")
        btn = Gtk.MenuButton(menu_model=menu, tooltip_text="Menu", valign=Gtk.Align.CENTER, primary=True)
        btn.add_css_class("vole-icon")
        btn.set_child(LineIcon("menu"))
        describe(btn, "Menu")
        pop = btn.get_popover()
        if pop is not None:
            pop.set_has_arrow(False)
            pop.set_halign(Gtk.Align.START)
        return btn

    def fit(self):
        rail = 0 < self.sensor.size[0] < theme.px(RAIL_BELOW)
        if rail != self.rail:
            self._place(rail)
        elif not rail:
            self.side.set_size_request(theme.px(SIDEBAR_WIDTH), -1)

    def _place(self, rail: bool):
        """The sidebar in full, or as a rail of icons."""
        self.rail = rail
        self.side.set_size_request(RAIL_WIDTH if rail else theme.px(SIDEBAR_WIDTH), -1)
        self.brand.set_margin_start(12 if rail else 16)
        self.brand.set_margin_end(12 if rail else 11)
        self.brand_name.set_visible(not rail)
        # Window buttons on the left have no room in a rail.
        self.side_controls.set_visible(not rail and not self.side_controls.get_empty())
        if hasattr(self, "left_controls"):
            self.left_controls.set_visible(rail and not self.left_controls.get_empty())
        self.menu_button.unparent()
        (self.side_foot if rail else self.brand).append(self.menu_button)
        self.side_foot.set_visible(rail)
        for i, (heading, gap) in enumerate(self.headings):
            heading.set_visible(not rail)
            gap.set_visible(rail and i > 0)
        for row in self.nav.values():
            row.set_rail(rail)

    # ---- pages -----------------------------------------------------------
    def _add_page(self, name: str):
        try:
            page = self._make_page(name)
        except Exception as e:  # noqa: BLE001 - one broken page must not cost the whole window
            traceback.print_exc()
            title = dict(PAGES).get(name, "Preferences")
            page = Page(title)
            page.set_headline(f"{title} could not be opened", f"{e}")
        self.pages[name] = page
        self.stack.add_named(page, name)
        page.on_nav = lambda n=name: self._refresh_nav(n)
        self._refresh_nav(name)

    def _make_page(self, name: str) -> Gtk.Widget:
        from importlib import import_module

        kinds = {"clean": "CleanPage", "apps": "AppsPage", "purge": "PurgePage", "status": "StatusPage",
                 "analyze": "AnalyzePage", "optimize": "OptimizePage", "history": "HistoryPage",
                 "prefs": "PrefsPage"}
        return getattr(import_module(f".{name}", __package__), kinds[name])(self.app)

    def _missing_engine(self) -> Page:
        if self.app.engine is None:
            why = self.app.engine_error or "The Vole engine was not found."
        else:
            why = (f"The helper programs in {self.app.engine.root}/bin are not built yet. "
                   "Run `make build` in that folder (needs Go), then start Vole again.")
        page = Page("Vole")
        page.set_headline("Vole is not installed completely", why)
        return page

    def show_page(self, name: str):
        name = ALIASES.get(name, name)
        if name not in self.pages or name == self.current:
            return
        previous, self.current = self.current, name
        page = self.pages[name]
        self.stack.set_visible_child_name(name)
        self.title_label.set_text(getattr(page, "title", ""))
        for n, row in self.nav.items():
            row.set_current(n == name)
        for n, hook in ((previous, "on_hidden"), (name, "on_shown")):
            fn = getattr(self.pages.get(n), hook, None)
            if fn:
                fn()
        for n in (previous, name):
            self._refresh_nav(n)

    def page(self):
        """The page on screen."""
        return self.pages.get(self.current or "")

    def _refresh_nav(self, name: str | None):
        """A figure beside a page's name. Work under way is shown there only
        while the user looks at another page."""
        row, page = self.nav.get(name or ""), self.pages.get(name or "")
        if row is None or not isinstance(page, Page):
            return
        note, warn = page.nav
        if page.working and name != self.current:
            note, warn = page.working, False
        row.set_note(note, warn)

    # ---- leaving ---------------------------------------------------------
    def danger(self) -> str:
        """What is being changed for good right now, in the words of the page
        that does it ("removing files"), or nothing."""
        for page in self.pages.values():
            fn = getattr(page, "danger", None)
            if fn is not None and fn():
                return fn()
        return ""

    def ask(self, name: str, make):
        """Show the question make() returns, or the same one again while it is
        still open: asking twice must not stack two windows."""
        if name not in self._questions:
            self._questions[name] = make()
            self._questions[name].connect("close-request", self._answered, name)
        self._questions[name].present()

    def _answered(self, _dlg, name: str):
        self._questions.pop(name, None)
        return False

    def leave(self):
        """Close without asking: the session ends, or the user has agreed."""
        self._leaving = True
        self.close()

    def _closing(self, *_):
        doing = "" if self._leaving else self.danger()
        if doing:
            self.ask("quit", lambda: ConfirmDialog(
                self, "Stop and quit?",
                f"Vole is still {doing}. What is already done stays done; the rest is left alone.",
                "Stop and quit", self.leave, destructive=False, cancel="Keep going"))
            return True
        self._leaving = True
        for page in self.pages.values():
            for hook in ("on_hidden", "on_close") if page is self.page() else ("on_close",):
                fn = getattr(page, hook, None)
                if fn:
                    try:
                        fn()
                    except Exception:  # noqa: BLE001 - closing must always work
                        traceback.print_exc()
        self.app.finish_jobs()
        # The app may stay a few seconds for a stopped run. Started again in
        # that time it needs a new window: this one is gone.
        if self.app.window is self:
            self.app.window = None
        return False


class VoleApp(Adw.Application):
    def __init__(self):
        # One window per session normally: a second launch hands its options to
        # the running one. The test harness runs without a session bus and
        # asks for a stand-alone instance.
        flags = Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        if os.environ.get("VOLE_GUI_NON_UNIQUE"):
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self.engine: Engine | None = None
        self.engine_error = ""
        self.window: VoleWindow | None = None
        self.awake_cookie = 0
        self.restart = False
        self.add_main_option("page", ord("p"), GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             "Open on this page: clean, apps, purge, status, analyze, optimize, history or prefs",
                             "PAGE")
        self.add_main_option("scan", ord("s"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Start the page's scan right away (nothing is changed)", None)
        self.connect("handle-local-options", self._options)

    @staticmethod
    def _options(_app, options):
        page = options.lookup_value("page", GLib.VariantType.new("s"))
        if page is not None and ALIASES.get(page.get_string(), page.get_string()) not in NAMES:
            print(f"vole gui: there is no page called {page.get_string()}. Pages: {', '.join(NAMES)}.",
                  file=sys.stderr)
            return 2
        return -1

    def do_startup(self):
        Adw.Application.do_startup(self)
        try:
            self.engine = Engine()
        except FileNotFoundError as e:
            self.engine_error = str(e)

        display = Gdk.Display.get_default()
        if display is not None:
            theme.install()
            icons = DATA_DIR / "icons"
            if icons.is_dir():
                Gtk.IconTheme.get_for_display(display).add_search_path(str(icons))

        for name, handler in (("preferences", lambda *_: self.show_page("prefs")),
                              ("shortcuts", lambda *_: self._sheet(shortcuts_sheet)),
                              ("about", lambda *_: self._sheet(about_sheet)),
                              ("refresh", self._refresh), ("find", self._find),
                              ("quit", self._quit)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
        awake = Gio.SimpleAction.new_stateful("keep-awake", None, GLib.Variant.new_boolean(False))
        awake.connect("change-state", self._keep_awake)
        self.add_action(awake)
        for i, name in enumerate(NAMES, start=1):
            action = Gio.SimpleAction.new(f"page-{name}", None)
            action.connect("activate", lambda _a, _p, n=name: self.show_page(n))
            self.add_action(action)
            if name != "prefs":
                self.set_accels_for_action(f"app.page-{name}", [f"<Alt>{i}"])
        for name, keys in (("quit", ["<Control>q"]), ("preferences", ["<Control>comma"]),
                           ("shortcuts", ["<Control>question", "<Control><Shift>slash"]),
                           ("refresh", ["F5", "<Control>r"]), ("find", ["<Control>f"])):
            self.set_accels_for_action(f"app.{name}", keys)
        # Ending the session or `kill` must stop a removal like closing does.
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if sig == signal.SIGHUP and signal.getsignal(sig) == signal.SIG_IGN:
                continue  # started with nohup: it is to outlive its terminal
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._told_to_stop)

    def do_command_line(self, line):
        options = line.get_options_dict()
        page = options.lookup_value("page", GLib.VariantType.new("s"))
        self.activate()
        if page is not None:
            self.show_page(page.get_string())
        if options.contains("scan") and self.window is not None:
            shown = self.window.page()
            if hasattr(shown, "preview"):
                shown.preview()
        return 0

    def do_activate(self):
        if self.window is None:
            self.restart = False
            self.window = VoleWindow(self)
        self.window.present()
        # Launched again while open: after an update that would only raise the
        # old version. The status feed always runs; a scan or a removal is
        # not interrupted.
        now = self.engine.installed_version() if self.engine is not None else "unknown"
        if now == "unknown" or now == self.engine.version() or self.window.danger():
            return
        if not any(getattr(p, "working", "") for p in self.window.pages.values()):
            self._offer_restart(now)

    def do_shutdown(self):
        if self.engine is not None:
            self.engine.cancel_all()
        Adw.Application.do_shutdown(self)

    def show_page(self, name: str):
        if self.window is not None:
            self.window.show_page(name)

    # ---- leaving ---------------------------------------------------------
    # Without a window but with a run that is still stopping, the app is on its
    # way out already (finish_jobs); quit() would not wait for the run.
    def _quit(self, *_):
        if self.window is not None:
            self.window.close()
        elif not self._busy():
            self.quit()

    def _told_to_stop(self):
        if self.window is not None:
            self.window.leave()
        elif not self._busy():
            self.quit()
        return True

    def _busy(self) -> bool:
        return self.engine is not None and any(j.running() for j in list(self.engine.jobs))

    def finish_jobs(self):
        """Stop what still runs and stay, without a window, until it has: the
        engine then writes its log and removes its temporary files."""
        if self.engine is None or not self.engine.cancel_all():
            return
        self.hold()
        left = [60]

        def look():
            left[0] -= 1
            if self._busy() and left[0] > 0:
                return True
            self.release()
            return False

        GLib.timeout_add(100, look)

    def _offer_restart(self, version: str):
        window = self.window

        def go():
            self.restart = True
            window.leave()

        window.ask("restart", lambda: ConfirmDialog(
            window, f"Vole was updated to {version}",
            f"This window still runs {self.engine.version()}. Restart it to use the new version.",
            "Restart", go, destructive=False, cancel="Later"))

    # ---- actions ---------------------------------------------------------
    def _refresh(self, *_):
        fn = getattr(self.window.page() if self.window else None, "refresh", None)
        if fn:
            fn()

    def _find(self, *_):
        field = getattr(self.window.page() if self.window else None, "search", None)
        if isinstance(field, Gtk.Widget) and field.get_mapped():
            field.grab_focus()

    def _sheet(self, make):
        if self.window is not None:
            make(self).present()

    def _keep_awake(self, action, value):
        on = value.get_boolean()
        if on and not self.awake_cookie:
            self.awake_cookie = self.inhibit(
                self.window, Gtk.ApplicationInhibitFlags.IDLE | Gtk.ApplicationInhibitFlags.SUSPEND,
                "Keep screen on is switched on in Vole")
            if not self.awake_cookie:
                if self.window is not None:
                    toast(self.window.stack, "This desktop does not let apps keep the screen on")
                return
        elif not on and self.awake_cookie:
            self.uninhibit(self.awake_cookie)
            self.awake_cookie = 0
        action.set_state(value)
        if self.window is not None:
            toast(self.window.stack, "The screen stays on while Vole is open" if on
                  else "The screen may sleep again")


def shortcuts_sheet(app: VoleApp) -> Sheet:
    sheet = Sheet(app.window, "Keyboard shortcuts")
    for what, keys in SHORTCUTS:
        line = Gtk.Box(spacing=16, height_request=30)
        lb = text(what, ellipsize="end")
        lb.set_hexpand(True)
        line.append(lb)
        line.append(text(keys, "vole-t2", xalign=1.0))
        sheet.body.append(line)
    sheet.add_button("Close", "primary", sheet.close, default=True)
    return sheet


def about_sheet(app: VoleApp) -> Sheet:
    sheet = Sheet(app.window, "About Vole")
    head = Gtk.Box(spacing=16, margin_bottom=16)
    head.append(BrandMark(48))
    words = Gtk.Box(orientation=V, spacing=2, valign=Gtk.Align.CENTER)
    words.append(text("Vole", "vole-dialog-title"))
    version, codename = (app.engine.version(), app.engine.codename()) if app.engine else ("", "")
    if version:
        words.append(text(f"Version {version}" + (f" ({codename})" if codename else ""), "vole-t2", "vole-num",
                          selectable=True))
    head.append(words)
    sheet.body.append(head)
    engine = text("Based on Mole CLI by tw93 and contributors.", "vole-t2", wrap=True)

    def paragraph(lb):
        lb.set_max_width_chars(48)
        lb.set_margin_bottom(10)
        sheet.body.append(lb)

    paragraph(text("Frees disk space, removes apps and shows what your computer is doing.", wrap=True))
    paragraph(engine)
    paragraph(text("Vole is an independent, unofficial fork. It is not affiliated with or endorsed by the "
                   "Mole project.", "vole-t2", wrap=True))
    paragraph(text("Free software under the GNU General Public License, version 3. It comes without any "
                   "warranty.", "vole-t2", wrap=True))
    if app.engine is not None:
        def told(result, _error):
            if result:
                engine.set_text(f"Based on {result} by tw93 and contributors.")

        app.engine.call_async(app.engine.based_on, told)
    link = Gtk.LinkButton(uri="https://github.com/tw93/mole/tree/linux", label="Source code of Mole CLI",
                          halign=Gtk.Align.START)
    link.add_css_class("vole-link")
    sheet.body.append(link)
    sheet.add_button("Close", "primary", sheet.close, default=True)
    return sheet


def main(argv=None) -> int:
    if os.geteuid() == 0:
        print("Run Vole as your own user, not as root.", file=sys.stderr)
        return 1
    args = list(argv if argv is not None else sys.argv)
    # The name in --help is the command; everywhere else it is the application
    # id, which X11 desktops match with StartupWMClass in the launcher.
    helping = any(a in ("-h", "--help") or a.startswith("--help-") for a in args[1:])
    args[:1] = ["vole gui"]
    GLib.set_prgname("vole gui" if helping else APP_ID)
    GLib.set_application_name("Vole")
    Gtk.init_check()  # true from the second call on, so ask for the display
    if not helping and Gdk.Display.get_default() is None:
        print("Vole's window needs a graphical desktop. In a terminal, use the vole command.", file=sys.stderr)
        return 1
    # Started with SIGINT ignored (from a script, with &), the engine would
    # inherit that and could not be stopped.
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = VoleApp()
    rc = app.run(args)
    launcher = Path(__file__).resolve().parent.parent / "vole-gui"
    if app.restart and os.access(launcher, os.X_OK):
        os.execv(launcher, [str(launcher)])
    return rc
