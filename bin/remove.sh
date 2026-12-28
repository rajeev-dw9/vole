#!/bin/bash
# Vole - remove Vole itself: the installed tree, the vole link, and Vole's own
# config, cache and operations log. Forked from Mole CLI (Linux).

set -euo pipefail

SCRIPT_DIR="${SCRIPT_DIR:-$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)}"
source "$SCRIPT_DIR/lib/core/common.sh"
source "$SCRIPT_DIR/lib/core/launcher.sh"
mole_refuse_root

ASSUME_YES=false
DRY_RUN=false
for arg in "$@"; do
    case "$arg" in
        --yes | -y) ASSUME_YES=true ;;
        --dry-run | -n) DRY_RUN=true ;;
        -h | --help)
            echo "Usage: vole remove [--dry-run] [--yes]"
            echo ""
            echo "Remove Vole from this computer: the program and the desktop app, their"
            echo "links and launcher, and Vole's own settings, cache and operations log."
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 1
            ;;
    esac
done

# A copy that a system package put in place (the .deb installs /opt/vole)
# carries an INSTALLER file naming the package format. Those files belong to
# the package manager, so nothing is removed here, not even with --dry-run or
# --yes: the answer is the command that does remove it. The check only ever
# makes this command refuse; install.sh never copies that file.
if [[ -e "$SCRIPT_DIR/INSTALLER" || -L "$SCRIPT_DIR/INSTALLER" ]]; then
    package_format=""
    [[ -f "$SCRIPT_DIR/INSTALLER" ]] && { IFS= read -r package_format < "$SCRIPT_DIR/INSTALLER" || true; }
    case "$package_format" in
        deb) package_remove="sudo apt remove vole" ;;
        *) package_remove="" ;;
    esac
    if [[ -n "$package_remove" ]]; then
        log_error "This Vole was installed as a system package, so it is removed the same way: $package_remove"
    else
        log_error "This Vole was installed as a system package; remove it with your package manager."
    fi
    echo "Nothing was removed. Your own settings, cache and log are in $(mole_display_path "$MOLE_CONFIG_HOME/vole"), $(mole_display_path "$MOLE_CACHE_HOME/vole") and $(mole_display_path "$MOLE_STATE_DIR")." >&2
    exit 1
fi

install_root="$MOLE_DATA_HOME/vole"
if [[ "$(readlink -f -- "$SCRIPT_DIR")" != "$(readlink -f -- "$install_root" 2> /dev/null || echo /nonexistent)" ]]; then
    log_error "This Vole runs from $SCRIPT_DIR, not an installed copy; delete that folder yourself if you no longer need it."
    exit 1
fi
[[ -f "$install_root/vole" && -f "$install_root/VERSION" && -f "$install_root/lib/core/common.sh" && ! -e "$install_root/.git" && ! -L "$install_root" ]] || {
    log_error "$install_root does not look like a Vole install; nothing was removed."
    exit 1
}

# The program and its command go last: when something else cannot be removed,
# `vole remove` is still there to finish the job.
declare -a targets=()
for dir in "$MOLE_CONFIG_HOME/vole" "$MOLE_CACHE_HOME/vole" "$MOLE_STATE_DIR"; do
    [[ -d "$dir" && ! -L "$dir" ]] && targets+=("$dir")
done
[[ -f "$MOLE_DATA_HOME/appfiles/vole.json" && ! -L "$MOLE_DATA_HOME/appfiles/vole.json" ]] && targets+=("$MOLE_DATA_HOME/appfiles/vole.json")
# The desktop app's pieces, as install.sh placed them: its link, its launcher
# (only the one that starts this install) and its icons.
gui_link="$HOME/.local/bin/vole-gui"
vole_link_is "$gui_link" "$install_root/gui/vole-gui" && targets+=("$gui_link")
gui_desktop="$MOLE_DATA_HOME/applications/$VOLE_APP_ID.desktop"
if [[ ! -L "$gui_desktop" ]] && vole_launcher_starts "$gui_desktop" "$install_root/gui/vole-gui"; then
    targets+=("$gui_desktop")
fi
icon_theme="$MOLE_DATA_HOME/icons/hicolor"
for name in "${VOLE_ICONS[@]}"; do
    [[ -f "$icon_theme/$name" && ! -L "$icon_theme/$name" ]] && targets+=("$icon_theme/$name")
done
# A cache that others use too stays and is refreshed below.
vole_icon_cache_is_ours "$icon_theme" && targets+=("$icon_theme/icon-theme.cache")
last_from=${#targets[@]}
link="$HOME/.local/bin/vole"
vole_link_is "$link" "$install_root/vole" && targets+=("$link")
targets+=("$install_root")

echo -e "${PURPLE_BOLD}Remove Vole${NC}"
for path in "${targets[@]}"; do
    echo -e "  ${GRAY}${ICON_LIST}${NC} $(mole_display_path "$path")"
done
if [[ "$DRY_RUN" == true ]]; then
    echo -e "\n${YELLOW}Dry run${NC}, nothing removed."
    exit 0
fi
if [[ "$ASSUME_YES" != true ]]; then
    if [[ ! -t 0 ]]; then
        echo "Run vole remove in a terminal, or pass --yes." >&2
        exit 1
    fi
    mole_confirm "Remove Vole?" || {
        echo "Cancelled."
        exit 0
    }
fi

# Everything above is Vole's own: exact paths, checked to be links to this
# install or plain folders, inside the user's home.
declare -a failed=()
for path in "${targets[@]:0:last_from}"; do
    rm -rf --one-file-system -- "$path" || failed+=("$path")
done
vole_refresh_launchers "$MOLE_DATA_HOME/applications"
vole_refresh_icon_theme "$icon_theme"
if [[ ${#failed[@]} -eq 0 ]]; then
    for path in "${targets[@]:last_from}"; do
        rm -rf --one-file-system -- "$path" || failed+=("$path")
    done
fi
if [[ ${#failed[@]} -gt 0 ]]; then
    log_error "Could not remove everything. Still there:"
    for path in "${failed[@]}"; do
        echo "  $(mole_display_path "$path")" >&2
    done
    if [[ -f "$install_root/vole" && -f "$install_root/bin/remove.sh" && -d "$install_root/lib/core" ]]; then
        echo "Fix the permissions of what is listed, then run vole remove again." >&2
    else
        echo "Fix the permissions of what is listed, then delete it yourself." >&2
    fi
    exit 1
fi
echo -e "${GREEN}${ICON_SUCCESS}${NC} Vole removed. Thanks for trying it."
