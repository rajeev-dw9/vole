# Vole desktop app

A GTK 4 / libadwaita front end for the Vole engine (the `vole` command in the folder above). It gives the engine's seven commands a window: review lists with checkboxes instead of terminal menus, a disk map, a live status dashboard.

```bash
../install.sh        # installs engine + app into ~/.local/share/vole, adds a launcher
vole-gui             # or: vole gui, or "Vole" in the app menu

./vole-gui           # run from the checkout without installing (after `make build`)
./vole-gui --page status          # clean, apps, optimize, analyze, status, purge, history or prefs
./vole-gui --page clean --scan    # open on a page and start its preview scan
```

Needs Python 3.10+, PyGObject, GTK 4.6+ and libadwaita 1.1+ (Ubuntu 22.04 or newer: `python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1`; Arch: `python-gobject python-cairo gtk4 libadwaita`). No pip packages, no bundled fonts.

## What is in the window

A sidebar on the left and one page on the right. The sidebar has three groups: Free up space (Clean, Apps, Build output), Inspect (Status, Analyze, Optimize) and Records (History). Preferences, Keyboard shortcuts and About Vole are in the menu button. Under 760 pixels the sidebar is a rail of icons. Every page has the same skeleton: a band with the answer in one sentence and the buttons, then a table, then a status line.

| Page | What it does | Engine command behind it |
| --- | --- | --- |
| **Clean** | Scan, review by area with the consequence of each row, remove, receipt. Only what is made again by itself starts ticked; the Trash, logs and old versions do not. "Always keep" adds a rule to the keep list. What is in use, kept, unknown or only reported is listed under "Left alone". | `clean --dry-run`, then `clean --only <rule>... --trash-before <start of the scan>` |
| **Apps › Installed** | Apps from apt, pacman/AUR, Snap, Flatpak and AppImage with size and last use; search and sort. Tick one or more; "Uninstall 2 apps…" shows the engine's plan, then runs the removal in a terminal. | `uninstall --list`, `uninstall --dry-run`, `uninstall` |
| **Apps › Startup** | Login apps (XDG autostart) with an on/off switch; parts of the desktop in a group of their own, asked about before one is switched off; entries for other desktops left out; enabled systemd user services, read only. | none (edits `~/.config/autostart` only) |
| **Optimize** | Check or run the maintenance tasks; findings that need a person are listed first with the command to run. | `optimize [--dry-run]` |
| **Analyze** | Overview of the computer, then any folder as a list or a map, with its largest files; tick items and move them to the Trash together. Folders the engine would refuse to move have a lock. "Measure again" ignores earlier results. | `analyze --json [--fresh] [--wait]`, `analyze --trash` |
| **Status** | The headline names what needs attention, with its fix beside it. Processor, memory, each disk, network, graphics, battery and temperature: the figure now and its use over two minutes; a row opens to the rest (cores, swap, interfaces, sensors). Busiest apps; end an app or a process of your own; pause. | `status --watch` |
| **Build output** | `node_modules`, `target`, `.venv` and the like, by project; old ones start ticked, recent ones do not, those in use cannot be ticked. The receipt answers for every folder that was ticked. | `purge --dry-run`, `purge --yes --only-file` |
| **History** | The latest 200 runs by day, from the operations log: what was removed, moved to the Trash, left alone or failed. A run opens to its files; search them with Ctrl+F. | `history --json` |
| **Preferences** | The keep list, the project folders Build output scans, and "Keep the screen on". Entries the engine would ignore are refused with the reason, or marked if the file has them already. | `clean --list-rules`; edits single lines of `~/.config/vole/whitelist` and `purge_paths`, comments and all else stay as they are |
| Menu button | Preferences, Keyboard shortcuts, About Vole. | none |

Scans and removals show their progress as a list completing itself, and the same list is the receipt afterwards. Everything that removes for good asks first, in a small dialog whose confirming button is the only red button in the app. Closing the window or Ctrl+Q while something is being removed asks too, then stops the engine and waits for it to finish its log.

## Design

`design/DESIGN.md` (version 2.0, "Ledger") is the record and `volegui/theme.py` implements it. Light and dark follow the system; `VOLE_GUI_COLOR_SCHEME=light|dark` forces one of them. Text sizes are in em and column widths follow the system's text size, so 200% text gets the narrow layout instead of clipped columns.

### Building a page

A page is a `widgets.Page`; it says what it knows and the page does the layout. `tests/gallery.py` builds every state of every page with made-up data and is the worked example.

| Page | |
| --- | --- |
| `Page(title, line="")` | `title` is shown in the title bar |
| `set_headline(headline, line=None)`, `set_line(line)` | the answer, and one line under it |
| `set_buttons(*buttons)` | in the band, the filled one last |
| `set_tools(left, right)` | a row under the band: breadcrumb, `Segmented`, `SearchField`; no arguments removes it. It takes two lines when the two do not fit side by side |
| `set_notice(Notice \| None)` | only for two or more problems |
| `set_body(*widgets, pin=None)` | replaces the scrolling part; `pin=table`, `pin=ledger` or `pin=receipt` keeps its head in place |
| `set_status(left, right="")`, `set_stamp("Scanned", when=None)` | the status line, on two or more lines when it does not fit; the stamp counts on by itself ("Scanned 1 minute ago") |
| `set_nav("3.21 GB", warn=False)`, `set_working("5 of 11")` | the figure in the sidebar; what is shown there while the user looks at another page (`""` ends it) |
| a page may define | `on_shown()`, `on_hidden()`, `on_close()`, `preview()` (`--scan`), `refresh()` (F5), `search` (Ctrl+F), `danger()` ("removing files" while something is changed for good, else `""`) |

| Table | |
| --- | --- |
| `Column(key, title, width=0, align="start", under=False, optional=False, sortable=False, tone="", tight=0)` | `width=0` takes what is left (one column). Below 740 pixels `under` moves beneath the first column and `optional` is hidden; `tight` is the width there, when it is to be another |
| `Table(columns, checks, expand, lead, tail, master, tint, narrow=740, on_change, on_sort, name)` | ticks; rows that open; width for a mark (16) or icon (24); width at the right for a chevron (24); a tick in the header; tinted ticked rows |
| `table.add(values, check=None, ...)` | a row. `values` is `{column key: text or widget}`; `check` is True, False or None (no box). Options: `lead` (widget) or `mark` (kind), `tag` (a `Lock`), `tail`, `detail`, `menu` (`[(label, function)]`), `on_activate`, `sort` (`{key: value}`), `data`, `strong`, `tooltip`, `enabled` |
| `table.add_group(values, check=None, open=False, ...)` | a group; `group.add(...)` adds its rows. Its tick has three states. Without rows it is an item itself (Trash) |
| `table.picked()`, `choices()`, `all_rows()`, `shown()` | rows ticked, tickable, all, and how many the filter shows. A group that ever had rows is never among the first two, also after its last row was removed |
| `table.sort_by(key, descending)`, `set_filter(match)`, `set_placeholder(text)`, `clear()`, `remove_row(row)` | with a filter on, ticking a group or the header changes only what is shown. A click on either ticks all it can change, or clears them if they all were ticked |
| click, Space, Enter | a click on the row, or Space, ticks it if it has a box; without one it runs `on_activate`, else opens `detail`. Enter runs `on_activate` first. A row with both a box and `on_activate` (a folder in Analyze) needs `tail=LineIcon("chevron-right", size=12)`: that becomes the button that opens it by mouse |
| `row.set(key=value)`, `set_tone(key, "t3")`, `set_detail()`, `set_checked()`, `set_open()`, `row.checked`, `row.data`, `row.said`, `row.mark.set_kind()` | changing a row; ticks set from code do not call `on_change`. `said` is for a screen reader: what a widget in a cell shows ("starts at login: on") |
| `detail(what, effect, paths=[(path, size)], more=0, actions=(button,))` | the usual content of an open row; give `detail=lambda: detail(...)` so that it is made when opened |

| Progress (`ledger.py`) | |
| --- | --- |
| `Ledger(columns=("Area", "Found", "Size"), noun="area", done="checked", work="Checking", nothing="Nothing found", on_progress=None)` | the bar, "5 of 11 areas checked" and a row per area |
| `begin(names or None)`, `start(name)`, `say("Checking pip cache")`, `found("1.2 GB")`, `part(0.4)`, `finish(name, words, size, state="done")` | `None` when the number of areas is not known: no bar then. `state`: done, skipped, failed. `part` only when the caller really knows |
| `pause()` | the current area waits again; the rest of it comes later |
| `end()`, `stop()`, `fail(reason)` | areas not reached say "Not checked" and are not counted |
| `Receipt(columns=("Area", "Result", "Removed"))`, `add(name, words, size, state="done", retry=None)`, `total(words, size)` | what happened, with "Try again" |

| Parts and windows | |
| --- | --- |
| `text(s, *classes, wrap, ellipsize, selectable)`, `button(label, kind, on_click, small, name)` | classes: `vole-t1/t2/t3`, `vole-cap`, `vole-b`, `vole-num`, `vole-mono`, `vole-warn`, `vole-redtx`; kinds: primary, secondary, link, quiet, destructive (dialogs only) |
| `Notice(bold, sentence, button=None, kind="warn")`, `Lock(words)`, `Tag("Low")` | |
| `Segmented([(name, label)], on_change)`, `SearchField(placeholder, on_change)` | |
| `Meter(fraction, warn, mark, width)`, `Sparkline().set(values, top)` | `mark` is where Vole starts to warn |
| `Mark(kind)`, `LineIcon(name)`, `BrandMark(size)` | kinds: check, ring, dash, cross, warn, none; icons: `widgets.ICONS` |
| `ConfirmDialog(parent, title, consequence, action, on_yes, items, rest, trash, password, destructive=True, cancel="Cancel").present()` | Enter never presses the red button. `util.confirm(...)` is the short form |
| `Sheet(parent, title, sentence)`, `util.info_dialog`, `util.text_window`, `util.toast` | |
| `util.human_bytes`, `human_kb` (base 1000), `human_mem` (1024), `human_rate`, `plural`, `ago`, `since`, `display_path` | `display_path` is for showing only; hand the engine the path as it came |

**Nothing may be cut off at 700×500 with 200% text.** A page does not scroll sideways, and one part that cannot get narrower pushes every column out of the window. So a label in the body is `wrap=True` or `ellipsize="end"`, a row of several parts lets one of them shrink, and a breadcrumb is made of `button(name, "quiet")`, which shorten themselves; for a deep folder leave out the middle steps. `test_shared.py` measures every page of the gallery for this: add yours there.

## How it is built

```
volegui/
  app.py        application, main window, sidebar, actions
  engine.py     the only place that starts engine processes
  theme.py      the design tokens and the stylesheet (light and dark)
  widgets.py    what pages are made of: Page, Table, Notice, dialogs, icons
  ledger.py     progress as a list completing itself, and the receipt
  clean.py apps.py startup.py purge.py status.py analyze.py optimize.py history.py prefs.py   the pages
  consequences.py  what each of the engine's cleaning rules holds and what removing it means
  places.py     Analyze's data without widgets: items, locks, what a move to the Trash changes
  charts.py     Analyze's treemap
  askpass.py    the password dialog sudo runs for Clean's two system rows
  util.py       numbers, dates, paths, questions, toasts
data/           launcher and icon
tests/          tests and the widget gallery (see below)
```

**The app never deletes anything itself.** Scans are the engine's own dry runs, so the review list is exactly what a real run would touch, and every change goes back through the engine, which decides everything again right before it acts. The checks that make the engine safe (an allowlist of caches, running-app probes, Trash moves with restore records, mount checks, the operations log, refusing root) therefore apply unchanged. The two things the app writes on its own are plain-text settings: the engine's keep list and purge folders, and autostart overrides in `~/.config/autostart`.

### Talking to the engine

- **JSON** for read-only data: `status --watch` (one snapshot per line), `analyze --json`, `uninstall --list`, `history --json`.
- **Porcelain records** for the commands that print a report: `clean`, `optimize` and `purge` take `--porcelain <fd>` and write one tab-separated record per event to that descriptor, beside their normal text (which the app keeps for "Show Log"). The descriptor is a pipe the app opens for the child; it cannot be set from the environment.

  | Command | Records |
  | --- | --- |
  | clean | `plan <section>...` · `scan-started <epoch>` · `section <name>` · `section-end <name>` · `check <label>` · `item <key> <label> <kb> <count> <note> <needs>` · `path <key> <path> <kb>` · `more <key> <number>` · `progress <key> <done> <total>` · `note <state> <key> <label> <text> <needs>` · `review <text>` · `summary <dry\|real> <kb> <items> <free_kb> <failed_items> <failed_kb>` |
  | optimize | `plan <task>...` · `info <text>` · `task <name>` · `line <done\|warn\|note\|sub\|hint> <text>` · `outcome <name> <outcome>` · `summary <dry\|real> <applied> <unchanged> <skipped> <unavailable> <attention> <failed> <reclaimed_bytes>` |
  | purge | `plan <path>...` · `progress <number> <total> <path>` · `measured <path> <kb>` · `artifact <path> <kb> <old\|recent\|unknown\|busy\|unlistable> <mtime>` · `warn <text>` · `removing <path>` · `removed <path> <kb> <note>` · `kept <path> <reason>` · `failed <path> <reason> <kb_removed>` · `summary <dry\|real> <folders> <kb> <failed> <free_kb>` |

  `note` states: `action` (would run a tool's own prune), `running`, `unknown`, `whitelist`, `sudo`, `failed` (not removed, or only in part: may follow an `item` of the same key), `info`. `needs` is `sudo` for the package-cache and journal rows.

  `artifact` states: `recent` (the folder or its project changed in the last 7 days, so `mtime`, the folder's own, may be older), `unknown` (its age could not be checked), `unlistable` (the name holds control characters, which a record cannot carry: show the row, never offer it or write it to the `--only-file` list). An empty `kb` means the size was not measured, not 0.
- **Selections only narrow.** `clean --only <rule>` touches the named rows and nothing else, and `--trash-before <epoch>` leaves what was trashed since; the app always passes both, so what the review did not show cannot go. A dry run without its `summary` is never shown as a review. `purge --only-file <file>` replaces the picker, not the scan: a listed path goes only if that run's own scan finds it as build output and every check passes again. Each line is `<state><tab><path>` with the state the review showed, so a folder reviewed as old and rebuilt since stays.
- **Passwords.** Clean's package-cache and journal rows run the distribution's own tools under sudo. With no terminal, the app sets sudo's `SUDO_ASKPASS` to `askpass.py`; sudo runs it and reads the password from it, so neither the window nor the engine holds it. The engine uses that path only when started with `--porcelain` and only when one of those rows is still selected.
  The dialog offers "Skip these" (the rest is still removed) and "Stop" (ends the run before anything is removed, by sending the engine SIGINT). A second question from the same sudo says that the password was not accepted.
- **Jobs.** `Engine.stream()` runs a command with records, `fetch(args, on_done)` one that prints JSON, `watch_status(..., on_done=)` the status feed, `trash(paths, on_done)` a move to the Trash. Each returns a `Job`; `cancel()` asks every process of the run to stop (SIGINT, then SIGTERM after 3 seconds), and `on_done` still comes, so a page shows "Stopping…" until then. A command that cannot be started ends with status 127. Paths in records keep bytes that are not UTF-8 as surrogates.
- **Terminal hand-off.** Uninstalling a package keeps the package manager's own confirmation and sudo's own prompt, so the app shows the plan and then opens `vole uninstall <name>` in your terminal emulator. `run_in_terminal(args, title, on_done)` tries one terminal after the other; the command takes a token file away before it runs, so it never runs twice, and `on_done(False)` means that nothing has run.

## Tests

```bash
tests/run-e2e.sh [screenshot-dir] [part...]     # everything, or only the named parts; JOBS=2 for fewer at a time
```

Runs the whole suite in parallel, in about a minute. Every part gets its own Xvfb display, no session bus and its own throwaway `HOME`, and prints one line; the last line is the total. Where the system allows it (`unshare`), a part also sees no processes but its own, so an open editor changes nothing. It needs `Xvfb` and `xwd`. The tests refuse to start unless `HOME` is such a throwaway.

- `e2e.py` drives the real app and the real engine with a real pointer and keyboard, and checks the disk afterwards. Its parts are `clean`, `partial`, `stop`, `purge`, `analyze`, `apps`, `status`, `optimize`, `settings`, `look:light` and `look:dark`. They hold the safety promises: what the preview listed is what goes, a file put in the Trash after the scan survives, so does everything unticked, the Trash starts unticked, partial work is never shown as success, stopping and a killed engine leave the rest alone, and damaged settings block a run instead of being ignored.
- `test_shared.py`, `test_clean.py`, `test_optpurge.py`, `test_analyze.py`, `test_apps.py`, `test_status.py` and `test_records.py` test one page or layer each, mostly on stand-in engines.
- `hands.py` is what they share: waiting, the pointer and the keyboard (XTEST), and photographs.

One file by itself, and pictures (`.xwd`, which ImageMagick and GIMP read):

```bash
RUN=test_clean.py tests/run-gallery.sh /tmp/shots [test...]
RUN=pictures.py LIMIT=300 tests/run-gallery.sh /tmp/shots [page...]       # every page and state, with made-up numbers
SIZE=700x500 FONT="Ubuntu 22" tests/run-gallery.sh /tmp/shots [name...]   # every widget
```

`VOLE_GUI_COLOR_SCHEME=dark` gives the dark theme.

The engine-side contract the app relies on is covered by `../tests/frontend.bats` (records, `--skip`, askpass, `--only-file`) and `../cmd/analyze/trash_cli_test.go`.

## Not done

- Removing a package from inside the window (it is handed to a terminal on purpose).
- A tray icon / panel monitor, software updates, fan and battery-charge control, notifications, translations.
- Wayland-only desktops without XWayland were not tested; the code uses nothing X11-specific.
