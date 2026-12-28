# Vole

Version 2.0.0, "Birch". The number is kept in [`VERSION`](VERSION) and the name in [`CODENAME`](CODENAME); `vole --version` prints both.

Vole is a cleaner for Linux desktops, run from the terminal with the `vole` command. It removes caches, uninstalls apps with their leftovers, checks the system, maps disk usage, shows live system status, and keeps a log of everything it changed.

Vole is a fork of [Mole CLI (Linux)](https://github.com/tw93/Mole/tree/linux) by tw93 and contributors, licensed under [GPL-3.0](LICENSE). It is an independent project: it is not affiliated with or endorsed by the Mole project. What the fork changed is listed in [NOTICE](NOTICE).

It works best on Arch-based systems (pacman, AUR) and on Debian and Ubuntu (apt, Snap), with Flatpak and AppImage apps covered on both. On other distributions the user-level parts work and the package-manager items do not appear.

## Features

- **Clean**: Removes caches apps rebuild by themselves, empties the Trash, and trims old packages and journal logs through pacman's, apt's and systemd's own tools
- **Uninstall**: Removes pacman, AUR, apt, Snap, Flatpak and AppImage apps with their leftovers, matched by the app's exact ID
- **Optimize**: Refreshes font, icon and launcher caches, compacts closed browser databases, and reports problems with the command to fix them
- **Analyze**: Explores disk usage in an interactive map that stays on local disks and follows btrfs subvolumes
- **Status**: Shows live CPU, memory, disks, network, temperatures, GPU and battery with a health score
- **Purge**: Removes build output such as `node_modules` and `target` from projects untouched for a week
- **History**: Lists what Vole removed, moved to the Trash or skipped, by run

## Desktop app

`gui/` holds a GTK 4 / libadwaita app with the same features in a window: Clean with a review list, Apps (installed apps and what starts at login), Optimize, Analyze with a disk map, a live Status dashboard, plus project build output, history and preferences. It drives the `vole` engine for every scan and every change, so the safety rules below apply to it unchanged. See [`gui/README.md`](gui/README.md).

## Install

```bash
make build      # builds the three Go helpers; needs Go 1.26 or newer
./install.sh    # copies Vole into ~/.local/share/vole, links vole and vole-gui, adds a launcher
```

Nothing is installed outside your home folder, nothing is downloaded and no sudo is used. `./install.sh --no-gui` installs the terminal tool only. Run `install.sh` again from a newer checkout to update; a copy that is newer than the checkout is kept unless you add `--downgrade`. `vole remove` undoes all of it. You can also run `./vole` and `gui/vole-gui` straight from the checkout.

### Files to hand to someone else

```bash
scripts/package-linux.sh    # needs Go and dpkg-deb; writes ../dist/linux (or the folder you name)
scripts/source-archive.sh   # the source that GPL-3.0 asks you to pass on, into the same folder
scripts/dist-readme.sh      # ../dist/README.txt: which file is for whom, both editions
```

| File | For | Install | Remove |
| --- | --- | --- | --- |
| `vole_<version>_amd64.deb`, `vole_<version>_arm64.deb` | Debian, Ubuntu, Mint, Pop!_OS | `sudo apt install ./vole_<version>_amd64.deb` | `sudo apt remove vole` |
| `vole-<version>-linux-x86_64.run`, `vole-<version>-linux-aarch64.run` | Any distribution | `bash vole-<version>-linux-x86_64.run` | `vole remove` |
| `vole-<version>-linux-source.tar.gz` | Whoever you give the files above | | |

The package puts the program in `/opt/vole` with `vole` and `vole-gui` in `/usr/bin`, a launcher and an icon; apt brings in what the desktop app needs (`python3-gi`, `python3-gi-cairo`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `librsvg2-common`). The `.run` file is a script followed by the release archive: it refuses root, checks the archive against the SHA-256 in its own header, unpacks it to a temporary folder and runs the same `install.sh`, with the helpers already built, so it needs neither Go nor a download (`--no-gui`, `--downgrade`, `--extract DIR`, `--help`). `SHA256SUMS` and an `INSTALL.txt` for the people you send them to are written beside them. All three ways of installing copy the one file list in `scripts/stage.sh`, and the packages add the licenses of the Go code in the helpers to `THIRD-PARTY-NOTICES.md`.

With both on one machine, the copy in your home folder is the one that starts, from the terminal and from the app menu. Run `vole remove` before you change from a `.run` file to the `.deb`.

A copy installed by a package carries `/opt/vole/INSTALLER`; there `vole --version` reports `Install: Package (deb)` and `vole remove` removes nothing and names the package manager's command instead.

## Usage

```bash
vole                         # main menu
vole clean                   # clean caches and the Trash
vole clean --dry-run         # preview, nothing removed
vole clean --whitelist       # choose what clean keeps
vole uninstall               # pick apps to remove
vole uninstall --list        # apps and the names vole uninstall accepts
vole uninstall --dry-run zoom
vole optimize                # refresh caches and check the system
vole optimize --dry-run      # preview
vole analyze                 # disk map
vole analyze /mnt/data
vole analyze --json /mnt/data  # one machine-readable disk report
vole status                  # live system status
vole status --json           # one machine-readable snapshot
vole purge                   # pick project build output to remove
vole purge --dry-run         # preview
vole purge --paths           # folders purge scans
vole history                 # what Vole changed, by run
vole history --json
vole gui                     # open the desktop app
vole remove                  # remove an installed Vole and its own files (a .deb install: sudo apt remove vole)
```

In the menus: arrow keys or `j`/`k` to move, `Space` to select, `Enter` to confirm, `/` to filter, `q` to quit. Add `--debug` to any command for a detailed log.

Vole runs as your own user and refuses root. Only `paccache`, `apt-get autoclean` and `journalctl` in `vole clean` and the package removal in `vole uninstall` ask for sudo, and pacman and apt keep their own confirmation.

## Safety

- Files you could want back go to the freedesktop Trash, with a `.trashinfo` so your file manager can restore them. Only caches from a fixed list are removed directly, since moving a cache to the Trash frees nothing.
- A cache is skipped while the app that owns it is running, and when Vole cannot tell whether it runs.
- Uninstall leftovers are matched by the app's exact ID, never by part of a name. Caches are selected by default; settings and data are not, and browser profiles are never preselected.
- Vole refuses to run as root, never removes system folders, mount points or other users' files, and never runs `pacman -Scc`, `apt-get clean`, `--noconfirm`, `-y` or `autoremove`.
- Purge removes build output directly, and offers `build`, `dist`, `vendor` and similar names only in a git repository that ignores them. It checks each folder again right before it goes: still the same folder, below the project folder through real folders only, yours, and with nothing mounted at it or inside it.
- Every change is written to `~/.local/state/vole/operations.log`, and `vole history` reads it back.

Vole never updates itself, and its own code makes no network requests.

## Files

Vole keeps its own files apart from a Mole install on the same machine:

| Path | Holds |
| --- | --- |
| `~/.config/vole` | Clean whitelist, purge folders, status preferences |
| `~/.cache/vole` | Analyze cache |
| `~/.local/state/vole` | `operations.log` and the `--debug` session log |
| `~/.local/share/vole`, `~/.local/bin/vole` | An installed copy and its link (what `vole remove` deletes) |
| `/opt/vole`, `/usr/bin/vole`, `/usr/bin/vole-gui` | A copy installed from the `.deb` (what `sudo apt remove vole` deletes) |

## Build

Building the three Go helpers (`bin/trash-go`, `bin/status-go`, `bin/analyze-go`) needs Go 1.26 or newer; the rest is bash.

```bash
make build
./vole --version
./vole clean --dry-run
```

Tests, run as a normal user:

```bash
go test ./cmd/... ./internal/...
bats tests/
```

## License and credits

GPL-3.0, see [LICENSE](LICENSE). Vole is derived from Mole CLI (Linux), copyright tw93 and the Mole contributors; see [NOTICE](NOTICE) and [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). "Mole" is the name of the upstream project and is used here only to credit it.
