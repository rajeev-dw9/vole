#!/bin/bash
# Mole CLI (Linux) - load the core libraries.

set -euo pipefail

# Vole counts on GNU coreutils and findutils. BusyBox tools answer the same
# questions with an error, which every check here reads as "leave it alone",
# so clean would call a full disk clean.
if ! readlink -e -- / / > /dev/null 2>&1; then
    printf '%s\n' 'Vole needs GNU coreutils and findutils (on Alpine: apk add coreutils findutils procps).' >&2
    exit 1
fi

_MOLE_COMMON_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$_MOLE_COMMON_DIR/base.sh"
source "$_MOLE_COMMON_DIR/ui.sh"
source "$_MOLE_COMMON_DIR/log.sh"
source "$_MOLE_COMMON_DIR/delete.sh"
source "$_MOLE_COMMON_DIR/snapshots.sh"

# Refuse root: user state must never be touched with inherited privileges.
mole_refuse_root() {
    if [[ "$EUID" -eq 0 ]]; then
        printf '%s\n' 'Run Vole without sudo; it asks for sudo itself when a step needs it.' >&2
        exit 1
    fi
}

# Ask for sudo with Mole's own prompt line. sudo still reads the password (and
# any PAM method such as a fingerprint); Mole never holds it. Returns 0 when
# sudo is usable, and keeps the timestamp fresh until mole_sudo_end.
# A prompt that failed or was cancelled (or could not be shown) is not asked
# again in the same run: MOLE_SUDO_FAILED makes every later call return 1.
MOLE_SUDO_KEEPALIVE_PID=""
MOLE_SUDO_OWNED=false
MOLE_SUDO_FAILED=false
# Set by a command, never read from the environment: sudo may ask through
# SUDO_ASKPASS when there is no terminal.
MOLE_SUDO_ASKPASS_OK=false
mole_sudo_ready() {
    [[ "$MOLE_SUDO_FAILED" == true ]] && return 1
    if ! sudo -n true 2> /dev/null; then
        if [[ ! -t 0 || ! -r /dev/tty || ! -w /dev/tty ]]; then
            # No terminal to ask on. When the calling command allowed it (a
            # front end drives it) and sudo's own askpass program is set, sudo
            # runs that program and reads the password from it: Vole still
            # never holds it. Otherwise nothing is asked.
            if [[ "$MOLE_SUDO_ASKPASS_OK" == true && -n "${SUDO_ASKPASS:-}" && -x "${SUDO_ASKPASS:-}" ]] \
                && sudo -A -v -p "Vole: administrator password" 2> /dev/null; then
                MOLE_SUDO_OWNED=true
                return 0
            fi
            MOLE_SUDO_FAILED=true
            return 1
        fi
        local prompt
        prompt=$(printf '%b' "${PURPLE}${ICON_ARROW}${NC} Password: ")
        if ! sudo -v -p "$prompt"; then
            echo -e "${YELLOW}${ICON_WARNING}${NC} Authentication failed"
            MOLE_SUDO_FAILED=true
            return 1
        fi
        # Replace the password line with the result.
        printf '\033[1A\r\033[K'
        echo -e "${GREEN}${ICON_SUCCESS}${NC} Admin access granted"
        MOLE_SUDO_OWNED=true
    fi
    if [[ -z "$MOLE_SUDO_KEEPALIVE_PID" ]]; then
        (
            nap=""
            trap '[[ -n "$nap" ]] && kill "$nap" 2> /dev/null; exit 0' TERM
            while kill -0 "$$" 2> /dev/null; do
                sleep 50 &
                nap=$!
                wait "$nap"
                sudo -n -v 2> /dev/null || exit 0
            done
        ) &
        MOLE_SUDO_KEEPALIVE_PID=$!
        disown "$MOLE_SUDO_KEEPALIVE_PID" 2> /dev/null || true
    fi
    return 0
}

# Stop the keepalive; drop the timestamp only when Mole asked for it, so a
# sudo session the user already had stays.
mole_sudo_end() {
    if [[ -n "$MOLE_SUDO_KEEPALIVE_PID" ]]; then
        kill "$MOLE_SUDO_KEEPALIVE_PID" 2> /dev/null || true
        MOLE_SUDO_KEEPALIVE_PID=""
    fi
    if [[ "$MOLE_SUDO_OWNED" == true ]]; then
        sudo -k 2> /dev/null || true
        MOLE_SUDO_OWNED=false
    fi
}

# One real run of a command at a time: two would each claim the same freed space
# and log every removal twice. The lock is held on descriptor 198 until the
# shell ends, and closed for the tools that may leave a process behind. A lock
# that cannot be made (a full disk, no flock) never stops a run.
mole_run_lock() {
    local file="$MOLE_STATE_DIR/$1.lock" rc=0 held=75
    [[ "$MOLE_PORCELAIN_FD" != 198 ]] && command -v flock > /dev/null 2>&1 || return 0
    (umask 077 && mkdir -p -- "$MOLE_STATE_DIR" && [[ ! -L "$file" ]] && : >> "$file") 2> /dev/null || return 0
    { exec 198>> "$file"; } 2> /dev/null || return 0
    flock -n -E "$held" 198 2> /dev/null || rc=$?
    [[ $rc -ne $held ]] && return 0
    echo "Another vole $1 is running. Wait for it to finish, then run this again." >&2
    return 1
}

# Something was removed, so the sizes analyze recorded are wrong. It would show
# them for days: a folder deep down leaves no trace on the ones above it.
mole_forget_analyzer_sizes() {
    find "$MOLE_CACHE_HOME/vole/analyzer" -maxdepth 1 -type f \( -name '*.cache' -o -name overview_sizes.json \) \
        -delete 2> /dev/null || true
}

# Y/Enter confirms, anything else cancels.
mole_confirm() {
    local prompt="$1" key
    echo -ne "${PURPLE}${ICON_ARROW}${NC} ${prompt}  ${GREEN}Enter${NC} confirm, ${GRAY}ESC${NC} cancel: "
    key=$(read_key) || key="QUIT"
    echo ""
    [[ "$key" == "ENTER" || "$key" == "CHAR:y" || "$key" == "CHAR:Y" ]]
}
