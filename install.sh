#!/bin/bash
# Vole - installer. Installs this checkout into your home folder:
#
#   ~/.local/share/vole                 the program (engine and desktop app)
#   ~/.local/bin/vole, vole-gui         links to it
#   ~/.local/share/applications/io.github.vole.Vole.desktop
#   ~/.local/share/icons/hicolor/scalable/apps/io.github.vole.Vole.svg
#   ~/.local/share/icons/hicolor/symbolic/apps/io.github.vole.Vole-symbolic.svg
#
# No sudo, nothing outside the home, nothing downloaded. Run it again to
# update an installed copy from a newer checkout; `vole remove` undoes it.
#
#   ./install.sh            build the helpers when needed (Go), then install
#   ./install.sh --no-gui   install the terminal tool only
#   ./install.sh --downgrade
#                           replace an installed copy that is newer than this one
#
# The same script installs an unpacked release archive, and the .run installer
# runs it from its payload: there the helpers are already built, so Go is not
# needed. What gets copied is listed in scripts/stage.sh.

set -euo pipefail

if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    printf '%s\n' 'Run the installer without sudo; Vole installs into your home folder.' >&2
    exit 1
fi
if [[ "$(uname -s)" != Linux ]]; then
    printf '%s\n' 'Vole is for Linux.' >&2
    exit 1
fi
if ! readlink -e -- / / > /dev/null 2>&1; then
    printf '%s\n' 'Vole needs GNU coreutils and findutils (Alpine: apk add coreutils findutils procps).' >&2
    exit 1
fi

if [[ -n "${NO_COLOR:-}" || ! -t 1 ]]; then
    GREEN='' RED='' GRAY='' NC=''
else
    GREEN=$'\033[0;32m' RED=$'\033[0;31m' GRAY=$'\033[38;5;244m' NC=$'\033[0m'
fi
ok() { printf '%s✓%s %s\n' "$GREEN" "$NC" "$1"; }
note() { printf '%s%s%s\n' "$GRAY" "$1" "$NC"; }
fail() {
    printf '%s☻%s %s\n' "$RED" "$NC" "$1" >&2
    exit 1
}

# The same cleanup as lib/core/base.sh: the links and the launcher written here
# are compared with paths that vole builds from the cleaned HOME.
while [[ "$HOME" == *//* ]]; do HOME="${HOME//\/\///}"; done
[[ "$HOME" == / ]] || HOME="${HOME%/}"

tilde() { printf '%s' "${1/#"$HOME"/\~}"; }

WITH_GUI=true
DOWNGRADE=false
for arg in "$@"; do
    case "$arg" in
        --no-gui) WITH_GUI=false ;;
        --downgrade) DOWNGRADE=true ;;
        -h | --help)
            sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *) fail "Unknown option: $arg" ;;
    esac
done

SRC="$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
[[ -f "$SRC/vole" && -f "$SRC/VERSION" && -f "$SRC/lib/core/common.sh" && -f "$SRC/scripts/stage.sh" ]] || fail "Run install.sh from a Vole checkout."
# shellcheck source=scripts/stage.sh
source "$SRC/scripts/stage.sh"
# shellcheck source=lib/core/launcher.sh
source "$SRC/lib/core/launcher.sh"
vole_release "$SRC" || fail "This copy of Vole is incomplete. Nothing was installed."
VERSION="$VOLE_RELEASE_VERSION"
RELEASE="$VERSION ($VOLE_RELEASE_NAME)"

# As mole_xdg_dir in lib/core/base.sh, so that vole finds what is put here.
DATA_HOME="${XDG_DATA_HOME:-}"
[[ "$DATA_HOME" == /* && "$DATA_HOME" != *"|"* && ! "$DATA_HOME" =~ [[:cntrl:]] ]] || DATA_HOME="$HOME/.local/share"
while [[ "$DATA_HOME" == */ && "$DATA_HOME" != / ]]; do DATA_HOME="${DATA_HOME%/}"; done
INSTALL_ROOT="$DATA_HOME/vole"
BIN_DIR="$HOME/.local/bin"
desktop="$DATA_HOME/applications/$VOLE_APP_ID.desktop"
icon_theme="$DATA_HOME/icons/hicolor"
gui_link="$BIN_DIR/vole-gui"
gui_program="$INSTALL_ROOT/gui/vole-gui"

[[ "$SRC" != "$INSTALL_ROOT" ]] || fail "This is the installed copy; run install.sh from the checkout."

# An existing folder is replaced only when it is a Vole install.
installed_version=""
if [[ -e "$INSTALL_ROOT" || -L "$INSTALL_ROOT" ]]; then
    if [[ -L "$INSTALL_ROOT" || ! -d "$INSTALL_ROOT" || ! -f "$INSTALL_ROOT/vole" || ! -f "$INSTALL_ROOT/VERSION" \
        || ! -f "$INSTALL_ROOT/lib/core/common.sh" || -e "$INSTALL_ROOT/.git" ]]; then
        fail "$INSTALL_ROOT exists and is not a Vole install; move it away first."
    fi
    installed_version="$(tr -d '[:space:]' < "$INSTALL_ROOT/VERSION")"
    # Printed below, so only when it reads like a version.
    [[ "$installed_version" =~ ^[0-9]+(\.[0-9]+)*$ ]] || installed_version="unknown"
fi
is_downgrade=false
if [[ -n "$installed_version" && "$installed_version" != unknown && "$installed_version" != "$VERSION" \
    && "$(printf '%s\n' "$installed_version" "$VERSION" | LC_ALL=C sort -V | tail -n 1)" == "$installed_version" ]]; then
    [[ "$DOWNGRADE" == true ]] || fail "Vole $installed_version is installed and is newer than this $RELEASE. Nothing was changed. To replace it anyway, add --downgrade."
    is_downgrade=true
fi
if [[ -e /opt/vole/INSTALLER ]]; then
    note "Vole is also installed as a system package (/opt/vole). The copy in your home folder is the one that will start."
fi

# ---- helpers (Go) -----------------------------------------------------------
if ! vole_helpers_built "$SRC"; then
    command -v go > /dev/null 2>&1 || fail "The helper programs are not built and Go is not installed. Install Go 1.26 or newer, or run 'make build' where Go is available."
    note "Building the helper programs..."
    case "$(uname -m)" in
        x86_64 | amd64) goarch=amd64 ;;
        aarch64 | arm64) goarch=arm64 ;;
        *) fail "No Vole build for $(uname -m) yet." ;;
    esac
    (cd "$SRC" && make build GOARCH="$goarch" > /dev/null) || fail "make build failed."
    vole_helpers_built "$SRC" || fail "make build did not produce the helper programs."
fi

# ---- can everything be written? ---------------------------------------------
# Asked before the first change, so that a folder an earlier sudo command left
# to root does not stop the install half way.
need_folder() {
    local wanted="$1" dir="$1" home real
    mkdir -p -- "$dir" 2> /dev/null || true
    [[ -d "$dir" && -w "$dir" && -x "$dir" ]] && return 0
    # mkdir fails because of the nearest folder above that does exist.
    while [[ ! -e "$dir" && "$dir" == */* ]]; do dir="${dir%/*}"; done
    dir="${dir:-/}"
    [[ -d "$dir" ]] || fail "$dir is in the way: a folder is needed there. Nothing was installed."
    # A command is only named for a folder inside the user's own home. With an
    # odd HOME or XDG_DATA_HOME the nearest folder can be /usr, /home or /, and
    # taking that over breaks the system. Links are resolved first: one in the
    # home may lead out of it.
    home="$(readlink -e -- "$HOME")" || home=""
    real="$(readlink -e -- "$dir")" || real=""
    if [[ -z "$real" || -z "$home" || "$home" == / || ! -O "$home" || "$real" != "$home"/* ]]; then
        fail "Cannot write to $dir, which is needed for $wanted. Nothing was installed. Check HOME and XDG_DATA_HOME."
    elif [[ ! -O "$real" ]]; then
        fail "Cannot write to $dir: it belongs to another user. Nothing was installed. To take it back, run: sudo chown -R \"\$USER\" $(printf '%q' "$real")"
    fi
    fail "Cannot write to $dir. Nothing was installed. To allow it, run: chmod u+rwx $(printf '%q' "$real")"
}
need_folder "$DATA_HOME"
need_folder "$BIN_DIR"
if [[ "$WITH_GUI" == true ]]; then
    need_folder "${desktop%/*}"
    for name in "${VOLE_ICONS[@]}"; do
        need_folder "$icon_theme/$(dirname -- "$name")"
    done
fi

# ---- stage, then swap -------------------------------------------------------
STAGE=""
OLD=""
PART=""
cleanup() {
    # Stopped between the two moves below: the working copy goes back first,
    # and stays where it is when that fails.
    if [[ -n "$OLD" && -f "$OLD/vole/vole" && ! -e "$INSTALL_ROOT" ]]; then
        mv -T -- "$OLD/vole" "$INSTALL_ROOT" || OLD=""
    fi
    [[ -n "$STAGE" && -d "$STAGE" ]] && rm -rf -- "$STAGE"
    # The new copy is in place by now, so what is left of the old one is no
    # failure: files that a "sudo vole-gui" of 0.10.0 left to root.
    if [[ -n "$OLD" && -d "$OLD" ]] && ! rm -rf -- "$OLD" 2> /dev/null; then
        note "Could not delete all of the copy that was replaced. To delete the rest, run: sudo rm -rf -- $(printf '%q' "$OLD")"
    fi
    [[ -n "$PART" && -f "$PART" ]] && rm -f -- "$PART"
    return 0
}
trap cleanup EXIT
catch_signals() {
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
}
catch_signals
no_room="Could not copy Vole's files; is the disk full? Nothing was changed."
STAGE="$(mktemp -d "$DATA_HOME/.vole-install.XXXXXX")" || fail "$no_room"

# The file list lives in scripts/stage.sh, shared with the release archives
# and the packages.
if [[ "$WITH_GUI" == true ]]; then
    vole_stage_tree "$SRC" "$STAGE" gui || fail "$no_room"
else
    vole_stage_tree "$SRC" "$STAGE" no-gui || fail "$no_room"
fi
vole_stage_helpers "$SRC" "$STAGE" || fail "$no_room"

if [[ -d "$INSTALL_ROOT" ]]; then
    OLD="$(mktemp -d "$DATA_HOME/.vole-old.XXXXXX")" || fail "$no_room"
fi
# The two moves are not cut apart by a signal.
trap '' HUP INT TERM
if [[ -n "$OLD" ]]; then
    mv -T -- "$INSTALL_ROOT" "$OLD/vole" || fail "Could not replace the installed copy; it is unchanged."
fi
mv -T -- "$STAGE" "$INSTALL_ROOT" || fail "Could not put Vole in $INSTALL_ROOT. A copy that was installed before is back in place."
STAGE=""
catch_signals
# What an interrupted installer left behind. Not a recent one: that may still
# be running in another terminal.
find "$DATA_HOME" -maxdepth 1 -type d -user "$(id -u)" -mmin +60 \
    \( -name '.vole-old.??????' -o -name '.vole-install.??????' \) -exec rm -rf --one-file-system -- {} + 2> /dev/null || true

# ---- links, launcher, icon --------------------------------------------------
# A link of ours is refreshed, and so is one that leads nowhere to a Vole of
# before (a renamed or restored home). A file or a link to something else is left.
link() {
    local target="$1" path="$2" now
    if [[ -L "$path" ]]; then
        now="$(readlink -- "$path")"
        [[ "$now" == "$target" ]] && return 0
        if vole_link_is "$path" "$target" || [[ "$now" == "$INSTALL_ROOT"/* ]] || { [[ ! -e "$path" ]] && [[ "$now" == */vole/vole || "$now" == */vole/gui/vole-gui ]]; }; then
            rm -f -- "$path"
        else
            note "Kept $path: it points somewhere else."
            return 0
        fi
    elif [[ -e "$path" ]]; then
        note "Kept $path: it is not a link of Vole's."
        return 0
    fi
    ln -s -- "$target" "$path"
}
link "$INSTALL_ROOT/vole" "$BIN_DIR/vole"

# Whether the launcher may be replaced: there is none, it starts this install,
# or it starts a Vole that is gone.
launcher_is_vole() {
    [[ -e "$desktop" || -L "$desktop" ]] || return 0
    [[ -e "$desktop" ]] || return 1
    vole_launcher_starts "$desktop" "$gui_program" && return 0
    local line
    line="$(grep -m 1 '^Exec=' -- "$desktop" 2> /dev/null)" || return 1
    [[ "$line" == 'Exec="'*'/vole/gui/vole-gui"' ]] || return 1
    line="${line#Exec=\"}"
    [[ ! -e "${line%\"}" ]]
}

# place <file>: standard input becomes <file>. Written beside it and moved over
# it, so that a link there is replaced and never written through.
place() {
    PART="$(mktemp "${1%/*}/.vole-part.XXXXXX")" || return 1
    cat > "$PART" && chmod 644 -- "$PART" && mv -fT -- "$PART" "$1" || return 1
    PART=""
}

launcher_text() {
    local line
    while IFS= read -r line; do
        # Exec holds the full path: a launcher is not started through a login
        # shell, so ~/.local/bin may not be on its PATH.
        if [[ "$line" == Exec=* ]]; then vole_exec_line "$gui_program"; else printf '%s\n' "$line"; fi
    done < "$INSTALL_ROOT/gui/data/$VOLE_APP_ID.desktop"
}

refresh_desktop() {
    vole_refresh_launchers "${desktop%/*}"
    if vole_icon_cache_is_ours "$icon_theme"; then
        rm -f -- "$icon_theme/icon-theme.cache" || note "Could not remove $icon_theme/icon-theme.cache."
    fi
    vole_refresh_icon_theme "$icon_theme"
}

if [[ "$WITH_GUI" == true ]]; then
    half_done="Vole itself is installed, but not all of its launcher and icons; is the disk full? Run the installer again when there is room."
    link "$gui_program" "$gui_link"
    if launcher_is_vole; then
        place "$desktop" < <(launcher_text) || fail "$half_done"
    else
        note "Kept $desktop: it was changed or starts another program."
    fi
    for name in "${VOLE_ICONS[@]}"; do
        place "$icon_theme/$name" < "$INSTALL_ROOT/gui/data/icons/hicolor/$name" || fail "$half_done"
    done
    refresh_desktop
else
    # A terminal-only install over one with the app: drop the app's pieces.
    if vole_link_is "$gui_link" "$gui_program"; then
        rm -f -- "$gui_link" || note "Could not remove $gui_link."
    fi
    if [[ ! -L "$desktop" ]] && vole_launcher_starts "$desktop" "$gui_program"; then
        rm -f -- "$desktop" || note "Could not remove $desktop."
        for name in "${VOLE_ICONS[@]}"; do
            [[ -f "$icon_theme/$name" && ! -L "$icon_theme/$name" ]] || continue
            rm -f -- "${icon_theme:?}/${name:?}" || note "Could not remove $icon_theme/$name."
        done
        refresh_desktop
    fi
fi

where="$(tilde "$INSTALL_ROOT")"
if [[ -z "$installed_version" || "$installed_version" == unknown ]]; then
    ok "Vole $RELEASE installed in $where"
elif [[ "$installed_version" == "$VERSION" ]]; then
    ok "Vole $RELEASE installed again in $where"
elif [[ "$is_downgrade" == true ]]; then
    ok "Vole $installed_version replaced by the older $RELEASE in $where"
else
    ok "Vole updated from $installed_version to $RELEASE in $where"
fi
if [[ "$WITH_GUI" == true ]]; then
    # The app draws its charts with cairo, so PyGObject's cairo support counts too.
    # -I: nothing is imported from the folder the installer was started in.
    if /usr/bin/python3 -I -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_foreign("cairo")' 2> /dev/null; then
        ok "Desktop app: look for Vole in your app menu, or run vole-gui"
    else
        note "The desktop app needs GTK 4, libadwaita and PyGObject with cairo (Debian/Ubuntu: python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1; Fedora: python3-gobject gtk4 libadwaita; Arch: python-gobject python-cairo gtk4 libadwaita)."
    fi
fi
# The plain command is only named when it is there and is this copy.
command="vole"
if [[ "$(readlink -- "$BIN_DIR/vole" 2> /dev/null)" != "$INSTALL_ROOT/vole" ]]; then
    command="$(printf '%q' "$INSTALL_ROOT/vole")"
fi
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) note "Add $(tilde "$BIN_DIR") to your PATH to run vole from any terminal." ;;
esac
note "Try: $command clean --dry-run"
