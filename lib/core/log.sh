#!/bin/bash
# Mole CLI (Linux) - output helpers and the operations log.

set -euo pipefail

if [[ -n "${MOLE_LOG_LOADED:-}" ]]; then
    return 0
fi
readonly MOLE_LOG_LOADED=1

readonly OPERATIONS_LOG_FILE="$MOLE_STATE_DIR/operations.log"
readonly OPLOG_MAX_SIZE=5242880

# One id per command run, shared by every row it writes, so mo history can
# group rows into sessions. Exported so helpers the command starts reuse it.
if [[ -z "${_MOLE_OPLOG_RUN_ID:-}" ]]; then
    _MOLE_OPLOG_RUN_ID="$(date '+%Y%m%d%H%M%S')-$$-$RANDOM"
    export _MOLE_OPLOG_RUN_ID
fi

mole_timestamp_into() {
    local __mole_out="$1"
    if ((BASH_VERSINFO[0] > 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] >= 2))); then
        printf -v "$__mole_out" '%(%Y-%m-%d %H:%M:%S)T' -1
    else
        printf -v "$__mole_out" '%s' "$(date '+%Y-%m-%d %H:%M:%S')"
    fi
}

mole_timestamp() {
    local __mole_ts=""
    mole_timestamp_into __mole_ts
    printf '%s' "$__mole_ts"
}

# Control bytes as \n, \r, \t or \xHH, as the Go side writes them, so a file
# name can neither forge a row nor split mo history's fields. Backslashes stay
# literal so the name reads as it is on disk.
mole_escape_log_value_into() {
    local __mole_out="$1"
    local __mole_val="$2"
    if [[ "$__mole_val" != *[[:cntrl:]]* ]]; then
        printf -v "$__mole_out" '%s' "$__mole_val"
        # A bare return in a signal handler gives back the interrupted
        # command's status, and set -e then ends the handler before the row
        # it was about to log is written.
        return 0
    fi
    local __mole_acc="" __mole_c __mole_hex __mole_i LC_ALL=C
    for ((__mole_i = 0; __mole_i < ${#__mole_val}; __mole_i++)); do
        __mole_c="${__mole_val:__mole_i:1}"
        case "$__mole_c" in
            $'\n') __mole_acc+='\n' ;;
            $'\r') __mole_acc+='\r' ;;
            $'\t') __mole_acc+='\t' ;;
            [[:cntrl:]])
                printf -v __mole_hex '\\x%02x' "'$__mole_c"
                __mole_acc+="$__mole_hex"
                ;;
            *) __mole_acc+="$__mole_c" ;;
        esac
    done
    printf -v "$__mole_out" '%s' "$__mole_acc"
}

mole_escape_log_value() {
    local __mole_escaped=""
    mole_escape_log_value_into __mole_escaped "$1"
    printf '%s' "$__mole_escaped"
}

# One line per change, the shape Mole CLI (macOS) and (Windows) write:
# [2026-11-01 19:30:00] [clean run=<id>] REMOVED /path (1.2MB)
# Every row ends in one parenthesis-free "(detail)", "-" when there is none,
# so a reader can split it from a path that holds parentheses.
log_operation() { log_operations "$1" "$2" "${4:-}" "$3"; }

# The same for several paths with one action and detail, in one append:
# log_operations <command> <action> <detail> <path>...
log_operations() {
    [[ "${MO_NO_OPLOG:-}" == "1" || "${DRY_RUN:-false}" == "true" ]] && return 0
    local command="$1" action="$2" detail="$3" path ts="" line=""
    shift 3
    mole_escape_log_value_into detail "$detail"
    detail="${detail//\(/[}"
    detail="${detail//\)/]}"
    mole_timestamp_into ts
    for path in "$@"; do
        [[ -n "$path" ]] || continue
        mole_escape_log_value_into path "$path"
        line+="${line:+$'\n'}[$ts] [$command run=$_MOLE_OPLOG_RUN_ID] $action $path (${detail:--})"
    done
    [[ -n "$line" ]] || return 0

    local log="$OPERATIONS_LOG_FILE" size mode links
    [[ ! -L "$log" && ! -L "$log.1" ]] || return 0
    if [[ -e "$log" ]]; then
        [[ -f "$log" && -w "$log" ]] || return 0
        # Reuse the rotation check. Never change permissions on a shared inode
        # or give the owner permissions the file did not already have.
        IFS=' ' read -r size mode links < <(stat -c '%s %a %h' -- "$log" 2> /dev/null) || return 0
        [[ "$size" =~ ^[0-9]+$ && "$links" == 1 ]] || return 0
        if [[ "$mode" != *00 ]]; then
            chmod go-rwx -- "$log" 2> /dev/null || return 0
        fi
        if ((size > OPLOG_MAX_SIZE)); then
            [[ ! -e "$log.1" || ( -f "$log.1" && -w "$log.1" ) ]] || return 0
            mv -fT -- "$log" "$log.1" 2> /dev/null || return 0
        fi
    fi
    [[ ! -L "$log" ]] || return 0
    if [[ -f "$log" ]]; then
        printf '%s\n' "$line" 2> /dev/null >> "$log" || true
    elif [[ ! -e "$log" ]]; then
        # Scope the private umask to creation without forking on each append.
        (
            umask 077
            mkdir -p -- "$MOLE_STATE_DIR" && printf '%s\n' "$line" >> "$log"
        ) 2> /dev/null || true
    fi
}

log_error() { echo -e "${YELLOW}${ICON_ERROR}${NC} $1" >&2; }
debug_log() {
    [[ "${MO_DEBUG:-}" == "1" ]] || return 0
    # printf, and control bytes escaped: the text names files, and a file name
    # must not be read as terminal commands or backslash escapes.
    local line=""
    mole_escape_log_value_into line "$*"
    printf '%s[DEBUG] %s%s\n' "$GRAY" "$line" "$NC" >&2
    if [[ -n "${MOLE_DEBUG_LOG:-}" ]]; then
        # Paths in the file read ~/..., so a shared log names no user.
        local home_real
        home_real=$(readlink -e -- "$HOME" 2> /dev/null) || home_real="$HOME"
        line="${line//"$home_real/"/\~/}"
        line="${line//"$HOME/"/\~/}"
        [[ "$line" == *"$home_real" ]] && line="${line%"$home_real"}~"
        [[ "$line" == *"$HOME" ]] && line="${line%"$HOME"}~"
        printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$line" >> "$MOLE_DEBUG_LOG" 2> /dev/null || true
    fi
    return 0
}

# Machine-readable records for a front end (the Vole desktop app), beside the
# text a person reads: `--porcelain <fd>` on clean, optimize and purge writes
# one tab-separated record per event to that already-open descriptor. The
# descriptor comes from the command line only, never from the environment, and
# a record never changes what a command does.
MOLE_PORCELAIN_FD=""

# mole_porcelain_open <fd>: 0 when <fd> is a small decimal that is open for
# writing; the caller reports anything else as a usage error.
mole_porcelain_open() {
    [[ "$1" =~ ^[0-9]{1,4}$ ]] || return 1
    ((10#$1 >= 3)) || return 1
    { : >&"$1"; } 2> /dev/null || return 1
    MOLE_PORCELAIN_FD="$1"
}

# mole_porcelain <type> [field...]: tabs, line breaks, other control bytes and
# color codes inside a field are flattened, so one event is always one line
# with a fixed field count.
mole_porcelain() {
    [[ -n "$MOLE_PORCELAIN_FD" ]] || return 0
    local field line="" first=true
    for field in "$@"; do
        while [[ "$field" =~ $'\033'\[[0-9\;]*[A-Za-z] ]]; do
            field="${field//"${BASH_REMATCH[0]}"/}"
        done
        field="${field//[[:cntrl:]]/ }"
        if [[ "$first" == true ]]; then
            line="$field"
            first=false
        else
            line+=$'\t'"$field"
        fi
    done
    { printf '%s\n' "$line" >&"$MOLE_PORCELAIN_FD"; } 2> /dev/null || true
}

start_section() {
    TRACK_SECTION=1
    SECTION_ACTIVITY=0
    _MOLE_SECTION="$1"
    mole_porcelain section "$1"
    echo ""
    echo -e "${PURPLE_BOLD}${ICON_ARROW} $1${NC}"
}

end_section() {
    if [[ "${TRACK_SECTION:-0}" == "1" && "${SECTION_ACTIVITY:-0}" == "0" ]]; then
        echo -e "  ${GREEN}${ICON_SUCCESS}${NC} Nothing to tidy"
    fi
    [[ "${TRACK_SECTION:-0}" == "1" ]] && mole_porcelain section-end "${_MOLE_SECTION:-}"
    TRACK_SECTION=0
}

note_activity() {
    [[ "${TRACK_SECTION:-0}" == "1" ]] && SECTION_ACTIVITY=1
    return 0
}

print_summary_block() {
    local heading="$1"
    shift
    local width divider detail
    width=$(tput cols 2> /dev/null || echo 70)
    [[ "$width" =~ ^[0-9]+$ ]] || width=70
    ((width > 70)) && width=70
    divider=$(printf '%*s' "$width" '' | tr ' ' '=')
    echo ""
    echo "$divider"
    [[ -n "$heading" ]] && echo -e "${BLUE}${heading}${NC}"
    for detail in "$@"; do
        [[ -n "$detail" ]] && echo -e "$detail"
    done
    echo "$divider"
}
