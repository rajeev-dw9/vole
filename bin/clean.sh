#!/bin/bash
# Mole CLI (Linux) - clean: remove regenerable caches from an allowlist, empty
# the Trash, and trim the package cache and journal through their own tools.

set -euo pipefail

SCRIPT_DIR="${SCRIPT_DIR:-$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)}"
source "$SCRIPT_DIR/lib/core/common.sh"
source "$SCRIPT_DIR/lib/clean/rules.sh"
source "$SCRIPT_DIR/lib/clean/whitelist.sh"
mole_refuse_root

DRY_RUN=false
WHITELIST_MODE=false
# --list-rules, for the desktop app's keep-list editor: the names a keep list
# can hold, one per line, and nothing else. Not in --help.
LIST_RULES=false
GPU_SHADERS=false
# --skip fills SKIP_KEYS and --only fills ONLY_KEYS (lib/clean/whitelist.sh),
# for this run only. Both can only narrow what clean does. The desktop app
# passes the rows the user ticked as --only, so a row its review never showed
# is never cleaned.
# Trash entries trashed at or after this time (seconds since 1970) stay.
TRASH_BEFORE=""
# --save-list and --only-listed tie a real run to a preview: the dry run writes
# every path it offers to a file, and the real run leaves alone what is not in
# that file, such as a folder an app made in between. Rows a tool cleans itself
# (uv, go, flatpak, the System section) have no list: the tool decides.
SAVE_LIST=""
LISTED_FILE=""
declare -A LISTED=()

# 0 when a --skip or --only value can be a rule name. An option in its place
# ("--skip --dry-run") must not be swallowed: that run would clean for real.
rule_name_arg_ok() {
    [[ $# -gt 0 && -n "$1" && "$1" != /* && "$1" != "~"* && "$1" != \#* && "$1" != -* && "$1" != *$'\n'* ]]
}

while [[ $# -gt 0 ]]; do
    arg="$1"
    shift
    case "$arg" in
        --dry-run | -n) DRY_RUN=true ;;
        --whitelist) WHITELIST_MODE=true ;;
        --list-rules) LIST_RULES=true ;;
        --gpu-shaders) GPU_SHADERS=true ;;
        --debug) export MO_DEBUG=1 ;;
        --skip)
            if ! rule_name_arg_ok "$@"; then
                echo "--skip needs a rule name as clean prints it, such as \"Thumbnails\"." >&2
                exit 1
            fi
            SKIP_KEYS+=("$1")
            shift
            ;;
        --only)
            if ! rule_name_arg_ok "$@"; then
                echo "--only needs a rule name as clean prints it, such as \"Thumbnails\"." >&2
                exit 1
            fi
            ONLY_KEYS+=("$1")
            shift
            ;;
        --trash-before)
            if [[ $# -eq 0 || ! "$1" =~ ^[0-9]{1,15}$ ]]; then
                echo "--trash-before needs a time in seconds since 1970." >&2
                exit 1
            fi
            TRASH_BEFORE=$((10#$1))
            shift
            ;;
        --save-list | --only-listed)
            if [[ $# -eq 0 || ! -f "$1" || -L "$1" || ! -O "$1" || ! -r "$1" || ! -w "$1" ]]; then
                echo "$arg needs a file of your own that exists." >&2
                exit 1
            fi
            if [[ "$arg" == --save-list ]]; then SAVE_LIST="$1"; else LISTED_FILE="$1"; fi
            shift
            ;;
        --porcelain)
            if [[ $# -eq 0 ]] || ! mole_porcelain_open "$1"; then
                echo "--porcelain needs an open file descriptor number." >&2
                exit 1
            fi
            shift
            ;;
        -h | --help)
            echo "Usage: vole clean [OPTIONS]"
            echo ""
            echo "Remove caches that apps rebuild by themselves, empty the Trash, and trim"
            echo "old package files and journal logs through pacman's, apt's and systemd's own tools."
            echo ""
            echo "Options:"
            echo "  --dry-run, -n     Preview cleanup without making changes"
            echo "  --whitelist       Choose what clean keeps"
            echo "  --gpu-shaders     Also clean GPU shader caches (games compile them again on next launch)"
            echo "                    Naming one of them with --only does the same for that one"
            echo "  --skip NAME       Leave one rule alone in this run (repeatable)"
            echo "  --only NAME       Clean this rule and nothing else (repeatable)"
            echo "  --trash-before T  Keep what was trashed at or after T (seconds since 1970)"
            echo "  --save-list FILE  With --dry-run: write the paths the preview offers to this file"
            echo "  --only-listed FILE  Remove only paths that are in such a file"
            echo "  --porcelain FD    Also write machine-readable records to this open descriptor"
            echo "  --debug           Show detailed operation logs"
            echo "  -h, --help        Show this help message"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            echo "Use 'vole clean --help' for supported options." >&2
            exit 1
            ;;
    esac
done
export DRY_RUN
if [[ -n "$SAVE_LIST" ]]; then
    if [[ "$DRY_RUN" != true ]]; then
        echo "--save-list goes with --dry-run." >&2
        exit 1
    fi
    : > "$SAVE_LIST"
fi
if [[ -n "$LISTED_FILE" ]]; then
    while IFS= read -r -d '' arg; do LISTED["x$arg"]=1; done < "$LISTED_FILE"
fi

# Adds paths a dry run offers to the list. One that could not be written is
# missing there, so the real run keeps it.
save_list() {
    [[ -n "$SAVE_LIST" && $# -gt 0 ]] || return 0
    printf '%s\0' "$@" 2> /dev/null >> "$SAVE_LIST" || true
}

# Leaves in ELIGIBLE only what the preview listed, and counts the others in
# UNLISTED.
UNLISTED=0
keep_listed() {
    local path
    local -a listed=()
    UNLISTED=0
    [[ -n "$LISTED_FILE" ]] || return 0
    for path in ${ELIGIBLE[@]+"${ELIGIBLE[@]}"}; do
        if [[ -n "${LISTED["x$path"]:-}" ]]; then listed+=("$path"); else UNLISTED=$((UNLISTED + 1)); fi
    done
    ELIGIBLE=(${listed[@]+"${listed[@]}"})
}
unlisted_note() { printf '%s · left alone, %s not in the scan' "$1" "$(mole_count_label "$UNLISTED" "item was" "items were")"; }

TOTAL_KB=0
TOTAL_ITEMS=0
FAILED_ITEMS=0
FAILED_KB=0
SYSTEM_READY=false

# The row whose files are being removed, from the first removal until its
# result is counted: its label, the paths the run set out to remove, their
# sizes ("<kb><TAB><path>") and how much of those is shared with files outside.
CLEANING_LABEL=""
CLEANING_PATHS=()
CLEANING_ROWS=()
CLEANING_SHARED_KB=0
# The row a tool is cleaning by itself, while its command runs: label, folder,
# command, how to measure what it frees, and that size before ("" when it is
# not known or not counted).
CLEANING_TOOL=()
# True once a real run has reached the rows. DRY_RUN cannot tell: sizing sets
# it for a moment in a real run too (find_eligible).
CLEANING_STARTED=false

# tool_kb free|size|journal <folder>
tool_kb() {
    case "$1" in
        free) get_free_space_kb "$2" ;;
        size) mole_path_kb "$2" ;;
        journal) journal_usage_kb ;;
    esac
}

# The run was stopped while a tool ran: nobody knows how far it got, but what
# it freed can be measured. The counterpart of the log row and the counts that
# follow a tool's normal end.
tool_interrupted() {
    local label="${CLEANING_TOOL[0]}" dir="${CLEANING_TOOL[1]}" how="${CLEANING_TOOL[3]}" before="${CLEANING_TOOL[4]}" after
    log_operation clean FAILED "$dir" "${CLEANING_TOOL[2]}, interrupted"
    [[ -n "$G_LABEL" ]] || group_begin "$label"
    after=$(tool_kb "$how" "$dir") || after=""
    [[ "$before" =~ ^[0-9]+$ && "$after" =~ ^[0-9]+$ ]] || return 0
    [[ "$how" == free ]] && after=$((2 * before - after))
    ((before > after)) || return 0
    G_KB=$((G_KB + before - after))
    G_COUNT=$((G_COUNT + 1))
}

# The run is being stopped: what a removal had begun is logged, so vole
# history shows it, and the row in progress is reported with what has gone.
# A real run that had begun to remove something ends in a summary here too.
clean_interrupted() {
    trap '' INT TERM HUP PIPE
    # The terminal may be gone (HUP): a line that cannot be written must not
    # stop the rest.
    set +e
    stop_inline_spinner
    show_cursor
    mole_log_interrupted clean
    echo "" 2> /dev/null
    [[ "$CLEANING_STARTED" != true ]] || report_interrupted 2> /dev/null
    mole_sudo_end
    exit 130
}
trap clean_interrupted INT TERM HUP

report_interrupted() {
    local DRY_RUN=false label path row note="" what="" kb=0 left=0
    local -a infos=()
    # G_* hold what earlier folders of the same row gave, and are empty for
    # the Trash, which is no group.
    if [[ -z "$G_LABEL" ]]; then group_begin ""; fi
    [[ ${#CLEANING_TOOL[@]} -eq 0 ]] || tool_interrupted
    label="${CLEANING_LABEL:-$G_LABEL}"
    if [[ -n "$CLEANING_LABEL" ]]; then
        for path in "${CLEANING_PATHS[@]}"; do
            if [[ -e "$path" || -L "$path" ]]; then
                left=$((left + 1))
                continue
            fi
            G_COUNT=$((G_COUNT + 1))
            [[ -n "$REMOVE_INFO" ]] || continue
            path="$REMOVE_INFO/${path##*/}.trashinfo"
            [[ ! -f "$path" ]] || infos+=("$path")
        done
        for row in ${CLEANING_ROWS[@]+"${CLEANING_ROWS[@]}"}; do
            path="${row#*$'\t'}"
            [[ -e "$path" || -L "$path" ]] || kb=$((kb + ${row%%$'\t'*}))
        done
        # Which of the removed files were shared cannot be told any more, so
        # all that was is taken off: never more than was really freed.
        G_KB=$((G_KB + (kb > CLEANING_SHARED_KB ? kb - CLEANING_SHARED_KB : 0)))
        ((CLEANING_SHARED_KB == 0)) || G_SHARED=true
        # Entries that are gone can never be restored: no later run would
        # look at the records they leave behind.
        [[ ${#infos[@]} -eq 0 ]] || clean_batch "$REMOVE_INFO" "Trash info" "${infos[@]}"
    fi
    if [[ -n "$label" ]] && [[ -n "$CLEANING_LABEL" || ${#CLEANING_TOOL[@]} -gt 0 || $G_COUNT -gt 0 || $G_KB -gt 0 || $G_FAILED -gt 0 ]]; then
        if ((G_COUNT > 0 || G_KB > 0)); then
            [[ "$G_SHARED" != true ]] || note="$SHARED_NOTE"
            add_total "$G_KB" "$G_COUNT"
            report_line "$label" "$G_KB" "$G_COUNT" "$note"
        fi
        ((G_FAILED == 0)) || fail_items "$label" "$G_FAILED" "$G_LEFT_KB"
        # Nothing went wrong, so this adds no failed item to the summary.
        if ((left > 0)) || [[ -n "$G_LABEL" ]]; then
            fail_line "$label · stopped before it was finished" 0 0
        fi
    elif ((TOTAL_KB == 0 && TOTAL_ITEMS == 0 && FAILED_ITEMS == 0)); then
        return 0
    fi
    ((TOTAL_ITEMS == 0)) || what=" · $(mole_count_label "$TOTAL_ITEMS" item)"
    ((TOTAL_ITEMS == 0)) || mole_forget_analyzer_sizes
    mole_porcelain summary real "$TOTAL_KB" "$TOTAL_ITEMS" "$(get_free_space_kb "$HOME")" "$FAILED_ITEMS" "$FAILED_KB"
    print_summary_block "Cleanup stopped" "Removed so far: $(colorize_human_size "$(bytes_to_human_kb "$TOTAL_KB")")$what"
}

# The name the whitelist, --skip and --only know a reported row by: the rule
# label, except for the sudo rows, which are reported with what they remove.
# apt's row sets PORCELAIN_KEY, since a machine with paccache as well has two.
PORCELAIN_KEY=""
porcelain_key() {
    local key="$PORCELAIN_KEY"
    [[ -n "$key" ]] || mole_rule_key_into key "$1"
    printf '%s' "$key"
}

# "sudo" while the rows of the sudo step are reported, so a front end knows
# which rows need the password; empty otherwise.
PORCELAIN_NEEDS=""

# A skip line as a record: note <state> <key> <label> <text> <needs>. The state
# is read off the wording in this one place, which tests/clean.bats pins:
#   action     the run would do something that has no size (a tool's own prune)
#   running    the owner runs      unknown   a probe could not tell
#   whitelist  kept by the whitelist or --skip    sudo  left for lack of sudo
#   failed     something was not removed, a tool's own command failed, or the
#              run was stopped in the middle of the row
#   info       anything else
# A failed note can follow an item of the same key: the row was cleaned in part.
porcelain_note() {
    [[ -n "$MOLE_PORCELAIN_FD" ]] || return 0
    local text="$1" label state=info
    label="${text%% · *}"
    [[ "$label" != "$text" ]] || label=""
    case "$text" in
        *" · "*"could not be removed"* | *" · "*" failed" | *" · stopped before it was finished") state=failed ;;
        *" · would run "* | *" · journal uses "*) state=action ;;
        *" · would skip (whitelist)" | *" · skipped (whitelist)") state=whitelist ;;
        *" · would skip (not selected)" | *" · skipped (not selected)") state=whitelist ;;
        *" · skipped while "*) state=running ;;
        *" · skipped (process state unknown)") state=unknown ;;
        *" · skipped without sudo") state=sudo ;;
    esac
    mole_porcelain note "$state" "$(porcelain_key "$label")" "$label" "$text" "$PORCELAIN_NEEDS"
}

# Lines are printed with printf, never echo -e: they can hold folder names,
# and a backslash sequence in one must not reach the terminal as a command.
report_line() {
    local label="$1" kb="$2" count="$3" note="${4:-}"
    local size count_note=""
    stop_section_spinner
    mole_porcelain item "$(porcelain_key "$label")" "$label" "$kb" "$count" "$note" "$PORCELAIN_NEEDS"
    size=$(bytes_to_human_kb "$kb")
    [[ "$count" -gt 1 ]] && count_note="$(mole_count_label "$count" item), "
    if [[ "$DRY_RUN" == "true" ]]; then
        printf '  %s%s%s %s · %s%s%s %sdry%s\n' "$YELLOW" "$ICON_DRY_RUN" "$NC" "$label" "$count_note" \
            "$(colorize_human_size "$size")" "$note" "$YELLOW" "$NC"
    else
        printf '  %s%s%s %s · %s%s%s\n' "$GREEN" "$ICON_SUCCESS" "$NC" "$label" "$count_note" \
            "$(colorize_human_size "$size")" "$note"
    fi
    note_activity
}

skip_line() {
    stop_section_spinner
    porcelain_note "$1"
    printf '  %s%s %s%s\n' "$GRAY" "$ICON_EMPTY" "$1" "$NC"
    note_activity
}

# Something that should have gone and did not: fail_line <text> <items> <kb>.
fail_line() {
    stop_section_spinner
    porcelain_note "$1"
    printf '  %s%s%s %s\n' "$YELLOW" "$ICON_ERROR" "$NC" "$1"
    FAILED_ITEMS=$((FAILED_ITEMS + ${2:-1}))
    FAILED_KB=$((FAILED_KB + ${3:-0}))
    note_activity
}

# fail_line for files of a rule: "npm cache · 2 items could not be removed, 3.0MB left".
fail_items() {
    local label="$1" count="$2" kb="$3" left=""
    ((kb == 0)) || left=", $(bytes_to_human_kb "$kb") left"
    fail_line "$label · $(mole_count_label "$count" item) could not be removed$left" "$count" "$kb"
}

# Something Mole leaves for the user, with the command that would act on it.
review_line() {
    stop_section_spinner
    mole_porcelain review "$1"
    printf '  %s%s%s %s\n' "$YELLOW" "$ICON_REVIEW" "$NC" "$1"
    note_activity
}

# Work on one row starts, for "Checking pip cache" in a front end.
CHECKED_LABEL=""
check_begins() {
    [[ "$1" != "$CHECKED_LABEL" ]] || return 0
    CHECKED_LABEL="$1"
    mole_porcelain check "$1"
}

# Paths of the row being previewed, "<kb><TAB><path>" each, for the front end's
# list of what a row would remove. Collected in a dry run with --porcelain only.
G_PATHS=()
listing_paths() { [[ "$DRY_RUN" == "true" && -n "$MOLE_PORCELAIN_FD" ]]; }
# Writes them after the row's item, the largest 50 first, and how many more
# there are.
flush_paths() {
    local key row path shown=0 total=${#G_PATHS[@]}
    ((total > 0)) || return 0
    local -a rows=("${G_PATHS[@]}")
    G_PATHS=()
    listing_paths || return 0
    key=$(porcelain_key "$1")
    ((total == 1)) || mapfile -d '' -t rows < <(printf '%s\0' "${rows[@]}" | LC_ALL=C sort -z -t $'\t' -k1,1 -rn)
    for row in ${rows[@]+"${rows[@]}"}; do
        ((shown < 50)) || break
        mole_escape_log_value_into path "$(mole_display_path "${row#*$'\t'}")"
        mole_porcelain path "$key" "$path" "${row%%$'\t'*}"
        shown=$((shown + 1))
    done
    ((total <= shown)) || mole_porcelain more "$key" "$((total - shown))"
}

add_total() {
    TOTAL_KB=$((TOTAL_KB + $1))
    TOTAL_ITEMS=$((TOTAL_ITEMS + $2))
}

# Python services need not hold the pip cache. Check interpreter arguments
# as separate tokens, including virtualenv launchers and python -m pip.
pip_python_running() {
    local pids pid arg stat tries rc=1
    local -a args=()
    pids=$(pgrep -x -u "$(id -u)" -- 'python([0-9]+([.][0-9]+)?)?|pip[0-9]+[.][0-9]+' 2> /dev/null) || {
        [[ $? -eq 1 ]] && return 1
        return 2
    }
    # Words, not a here-string: see mole_versions_probe.
    for pid in $pids; do
        [[ "$pid" =~ ^[0-9]+$ ]] || return 2
        args=()
        for tries in 1 2 3 4; do
            mapfile -d '' -t args 2> /dev/null < "$_MOLE_PROC_ROOT/$pid/cmdline" || args=()
            ((${#args[@]} == 0)) || break
            # Ended since the listing, or ended and not yet collected by its
            # parent (a zombie, common on a desktop): neither uses the cache.
            # One that is just ending has no arguments any more but is not
            # marked as ended yet, so it is asked again.
            [[ -d "$_MOLE_PROC_ROOT/$pid" ]] || continue 2
            stat=""
            read -r stat 2> /dev/null < "$_MOLE_PROC_ROOT/$pid/stat" || true
            [[ "${stat##*) }" != [ZX]" "* ]] || continue 2
            ((tries == 4)) || sleep 0.05
        done
        if ((${#args[@]} == 0)); then
            rc=2
            continue
        fi
        for arg in "${args[@]}"; do
            [[ "${arg##*/}" =~ ^pip([0-9]+([.][0-9]+)?)?$ || "$arg" == -mpip ]] && return 0
            [[ "$arg" == -c ]] && rc=2
        done
    done
    return "$rc"
}

whitelist_note() {
    local why=whitelist
    if mole_rule_skipped "$1" || mole_rule_not_chosen "$1"; then why="not selected"; fi
    if [[ "$DRY_RUN" == "true" ]]; then
        printf '%s · would skip (%s)' "$1" "$why"
    else
        printf '%s · skipped (%s)' "$1" "$why"
    fi
}

# Node can rewrite both comm and argv[0] (for example, PM2 does).
# Reuse a preview snapshot only. A real cleanup needs a fresh check.
CLEAN_NODE_STATE=""
clean_node_executable() {
    local line rc=1
    local -a exes=()
    mapfile -t exes < <(mole_running_exes) || return 2
    wait "$!" || return 2
    for line in ${exes[@]+"${exes[@]}"}; do
        case "$line" in
            comm:*) rc=2 ;;
            # Distributions that ship several versions name them node-22
            # (Fedora), node22 (openSUSE) or nodejs.
            */node | */node[0-9]* | */node-[0-9]* | */nodejs | */nodejs[0-9]*) return 0 ;;
        esac
    done
    return "$rc"
}

# 0 when any owner runs, 1 when none does, 2 when a probe cannot tell.
CLEAN_FLATPAK_PS_STATE=""
CLEAN_FLATPAK_PS=""
rule_owner_state() {
    local owners="$1" token probe rc=1
    MOLE_MATCHED_PROCESS=""
    [[ -n "$owners" ]] || return 1
    if [[ "$owners" == flatpak:* ]]; then
        # A dry run removes nothing, so one flatpak ps answers for all its
        # Flatpak rules; a real run asks again right before each rule.
        if [[ "$DRY_RUN" == "true" ]]; then
            if [[ -z "$CLEAN_FLATPAK_PS_STATE" ]]; then
                CLEAN_FLATPAK_PS_STATE=ok
                CLEAN_FLATPAK_PS=$(mole_flatpak_ps) || CLEAN_FLATPAK_PS_STATE=unknown
            fi
            [[ "$CLEAN_FLATPAK_PS_STATE" == ok ]] || return 2
            mole_flatpak_listed "${owners#flatpak:}" "$CLEAN_FLATPAK_PS" && return 0
            return 1
        fi
        mole_flatpak_running "${owners#flatpak:}"
        return
    fi
    if [[ "$owners" == snap:* ]]; then
        mole_snap_running "${owners#snap:}"
        return
    fi
    local -a tokens=() names=()
    IFS=',' read -ra tokens <<< "$owners"
    for token in "${tokens[@]}"; do
        [[ -n "$token" ]] || continue
        if [[ "$token" == pip-python ]]; then
            probe=0
            pip_python_running || probe=$?
            [[ $probe -eq 0 ]] && return 0
            [[ $probe -eq 1 ]] || rc=2
        elif [[ "$token" == cmd:* ]]; then
            command -v pgrep > /dev/null 2>&1 || return 2
            probe=0
            pgrep -f -u "$(id -u)" -- "${token#cmd:}" > /dev/null 2>&1 || probe=$?
            [[ $probe -eq 0 ]] && return 0
            [[ $probe -eq 1 ]] || rc=2
        else
            names+=("$token")
        fi
    done
    if [[ ${#names[@]} -gt 0 ]]; then
        probe=0
        mole_process_running "${names[@]}" || probe=$?
        [[ $probe -eq 0 ]] && return 0
        [[ $probe -eq 1 ]] || rc=2
    fi
    if [[ ",$owners," == *,node,* ]]; then
        if [[ "$DRY_RUN" == true && -n "$CLEAN_NODE_STATE" ]]; then
            probe=$CLEAN_NODE_STATE
        else
            probe=0
            clean_node_executable || probe=$?
            if [[ "$DRY_RUN" == true ]]; then CLEAN_NODE_STATE=$probe; fi
        fi
        [[ $probe -eq 0 ]] && return 0
        [[ $probe -eq 1 ]] || rc=2
    fi
    return "$rc"
}

# Selectors without an exact process match keep their usual label.
rule_owner_name() {
    local first="${MOLE_MATCHED_PROCESS:-${1%%,*}}"
    [[ "$first" == "$MOLE_SYSTEM_ELECTRON" ]] && first=electron
    first="${first//\[.\]/.}"
    first="${first#flatpak:}"
    first="${first#snap:}"
    printf '%s' "${first#cmd:}"
}

# 0 when the cache folder is not a plain folder of the user's inside $HOME
# (a symlink to another disk, an XDG_CACHE_HOME elsewhere). Every cache rule
# would refuse it anyway; clean says so once instead of reporting nothing.
cache_home_redirected() {
    local c="$MOLE_CACHE_HOME" real home_real
    [[ -e "$c" || -L "$c" ]] || return 1
    [[ "$c" == "$HOME/"* ]] || return 0
    # XDG_CACHE_HOME pointed at the config, data or state home (or a folder in
    # one) would turn "Chromium cache" into the browser profile.
    local base
    for base in "$MOLE_CONFIG_HOME" "$MOLE_DATA_HOME" "$MOLE_STATE_HOME"; do
        [[ "$c" == "$base" || "$c" == "$base/"* || "$base" == "$c/"* ]] && return 0
    done
    real=$(readlink -f -- "$c" 2> /dev/null) || return 0
    home_real=$(readlink -f -- "$HOME" 2> /dev/null) || return 0
    [[ "$real" == "$home_real${c#"$HOME"}" ]] || return 0
    [[ -d "$c" && -O "$c" ]] || return 0
    return 1
}

# A group is one or more consecutive rules sharing a label, reported as one line.
G_LABEL=""
G_KB=0
G_COUNT=0
G_NOTE=""
G_SHARED=false
G_FAILED=0
G_LEFT_KB=0
G_FAIL_TEXT=""
G_REFUSED=0
G_UNLISTED=0
group_begin() {
    G_LABEL="$1"
    G_KB=0
    G_COUNT=0
    G_NOTE=""
    G_SHARED=false
    G_FAILED=0
    G_LEFT_KB=0
    G_FAIL_TEXT=""
    G_REFUSED=0
    G_UNLISTED=0
    G_PATHS=()
}
group_note() { [[ -n "$G_NOTE" ]] || G_NOTE="$1"; }
SHARED_NOTE=" ${GRAY}(shared with projects, frees less)${NC}"
# What a reported row says about the entries beside it that Vole may not touch.
left_alone_note() {
    (($1 == 0)) || printf '%s' " ${GRAY}($(mole_count_label "$1" item) left alone, mounted or not yours)${NC}"
    ((${2:-0} == 0)) || printf '%s' " ${GRAY}($(mole_count_label "$2" item) kept, not in the scan)${NC}"
}
group_flush() {
    [[ -n "$G_LABEL" ]] || return 0
    # From here on the row is this function's: an interrupt finds it either
    # open or counted, never both.
    local label="$G_LABEL"
    G_LABEL=""
    # A row is reported even when all it freed came out of items that are
    # still there in part.
    if ((G_KB > 0)) || { ((G_COUNT > 0)) && [[ "$G_SHARED" == true ]]; }; then
        local note=""
        add_total "$G_KB" "$G_COUNT"
        [[ "$G_SHARED" == true ]] && note="$SHARED_NOTE"
        note+=$(left_alone_note "$G_REFUSED" "$G_UNLISTED")
        report_line "$label" "$G_KB" "$G_COUNT" "$note"
        flush_paths "$label"
    elif [[ -n "$G_NOTE" ]] && ((G_FAILED == 0)) && [[ -z "$G_FAIL_TEXT" ]]; then
        skip_line "$G_NOTE"
    fi
    ((G_FAILED == 0)) || fail_items "$label" "$G_FAILED" "$G_LEFT_KB"
    [[ -z "$G_FAIL_TEXT" ]] || fail_line "$G_FAIL_TEXT"
    G_PATHS=()
    return 0
}

# KB of several paths in one du walk: no process per child (a Bun cache holds
# thousands of package folders, #2120), and a hardlink shared by two children
# counts once, as removing both frees it once. A child gone mid-walk only makes
# du exit nonzero; its total line still holds the others, so the total row
# decides, not the exit status. Fails when du prints no total (an
# implementation without -c or --files0-from), so the caller can fall back.
# Sets MEASURED_DU, and MEASURED_ROWS to "<kb><TAB><path>" per path.
MEASURED_DU=0
MEASURED_ROWS=()
measure_batch() {
    local last kb
    MEASURED_DU=0
    # mole_c fixes the locale, so the marker of -c's final row is "total".
    mapfile -d '' -t MEASURED_ROWS < <(printf '%s\0' "$@" | mole_c du -skxc0 --files0-from=- 2> /dev/null || true)
    ((${#MEASURED_ROWS[@]} > 0)) || return 1
    last="${MEASURED_ROWS[-1]%$'\n'}"
    unset 'MEASURED_ROWS[-1]'
    [[ "$last" == *$'\t'total ]] || return 1
    kb="${last%$'\t'total}"
    [[ "$kb" =~ ^[0-9]+$ ]] || return 1
    MEASURED_DU="$kb"
}
mole_paths_kb() {
    measure_batch "$@" || return 1
    printf '%s\n' "$MEASURED_DU"
}

# KB inside these paths that removing them does not free, because the same file
# has another name outside them: Bun links its cached packages into
# node_modules, and a trashed project can hold such links too. xargs may split
# the list; the sums are made over all of it.
shared_outside_kb() {
    local kb
    # shellcheck disable=SC2016  # The inner shell expands "$@".
    kb=$(printf '%s\0' "$@" |
        xargs -0 sh -c 'exec find "$@" -xdev -type f -links +1 -printf "%D:%i %n %b\n"' _ 2> /dev/null |
        LC_ALL=C awk '{ seen[$1]++; links[$1] = $2; blocks[$1] = $3 }
            END { for (i in seen) if (seen[i] < links[i]) kb += blocks[i] / 2; printf "%d\n", kb }') || true
    [[ "$kb" =~ ^[0-9]+$ ]] || kb=0
    printf '%s\n' "$kb"
}

# Measures paths: MEASURED_DU is what they take, MEASURED_KB what removing
# them frees, MEASURED_ROWS their sizes one by one.
MEASURED_KB=0
measure_paths() {
    local child kb shared
    if ! measure_batch "$@"; then
        # Separate du runs can count one shared hardlink twice.
        debug_log "Batch size measurement failed; falling back to per-path measurement"
        MEASURED_DU=0
        MEASURED_ROWS=()
        for child in "$@"; do
            kb=$(mole_path_kb "$child")
            MEASURED_DU=$((MEASURED_DU + kb))
            MEASURED_ROWS+=("$kb"$'\t'"$child")
        done
    fi
    shared=$(shared_outside_kb "$@")
    MEASURED_KB=$((MEASURED_DU > shared ? MEASURED_DU - shared : 0))
}
mole_rule_paths_kb() {
    measure_paths "$@"
    printf '%s\n' "$MEASURED_KB"
}

# mole_remove_cache_batch over any number of paths, 200 of one folder at a
# time: clean_batch <root> <detail> <path>... Sets BATCH_DONE to the paths that
# went (in a dry run: that would go) and BATCH_LEFT to those still there; one
# that disappeared by itself is in neither.
CLEAN_BATCH_SIZE=200
BATCH_DONE=()
BATCH_LEFT=()
clean_batch() {
    local root="$1" detail="$2" dir i=0 j
    shift 2
    local -a paths=("$@") chunk=()
    BATCH_DONE=()
    BATCH_LEFT=()
    while ((i < ${#paths[@]})); do
        dir="${paths[i]%/*}"
        chunk=()
        while ((i < ${#paths[@]} && ${#chunk[@]} < CLEAN_BATCH_SIZE)) && [[ "${paths[i]%/*}" == "$dir" ]]; do
            chunk+=("${paths[i]}")
            i=$((i + 1))
        done
        mole_remove_cache_batch "$root" clean "$detail" "${chunk[@]}" || true
        for j in "${!chunk[@]}"; do
            if [[ "${MOLE_BATCH_RESULT[j]:-refused}" == removed ]]; then
                BATCH_DONE+=("${chunk[j]}")
            elif [[ -e "${chunk[j]}" || -L "${chunk[j]}" ]]; then
                BATCH_LEFT+=("${chunk[j]}")
            fi
        done
    done
}

# How far a long removal is, for the spinner and the front end:
# progress <key> <done> <total>.
removal_progress() {
    local label="$1" done="$2" total="$3"
    ((total > CLEAN_BATCH_SIZE)) || return 0
    mole_porcelain progress "$(porcelain_key "$label")" "$done" "$total"
    start_section_spinner "Cleaning $label, $done of $total..."
}

# Sizes only the children the removal would accept, in a dry run as in a real
# one: ELIGIBLE holds them, REFUSED counts the others.
ELIGIBLE=()
REFUSED=0
find_eligible() {
    local root="$1" DRY_RUN=true
    shift
    clean_batch "$root" "" "$@"
    ELIGIBLE=(${BATCH_DONE[@]+"${BATCH_DONE[@]}"})
    REFUSED=${#BATCH_LEFT[@]}
}

# Why nothing of a rule is offered although its folder holds something.
refused_note() {
    local label="$1" root="$2"
    if mole_cache_root_mounted "$root"; then
        printf '%s · mounted from elsewhere, left alone' "$label"
    else
        printf '%s · left alone, %s mounted or not yours' "$label" "$(mole_count_label "$REFUSED" "item is" "items are")"
    fi
}

# Clean one rule into the current group.
clean_rule_collect() {
    local label="$1" root="$2" owners="$3" selector="${4:-}"
    mole_rule_not_chosen "$label" && return 0
    if [[ "$selector" == tool:uv ]]; then
        clean_uv_cache "$label" "$root" "$owners"
        return 0
    fi
    if [[ "$selector" == tool:go ]]; then
        clean_go_modcache "$label" "$root" "$owners"
        return 0
    fi
    [[ -n "$root" && -d "$root" && ! -L "$root" ]] || return 0
    check_begins "$label"
    local -a children=() candidates=()
    local child
    # Old agent versions whose running one cannot be told: said once, kept.
    if [[ "$selector" == versions:* ]] && ! mole_versions_probe "${selector#versions:}"; then
        local n=0
        for child in "$root"/[0-9]*; do [[ -e "$child" ]] && n=$((n + 1)); done
        ((n > 2)) && group_note "$label · skipped (process state unknown)"
        return 0
    fi
    # Reading to EOF does not mean the producer completed successfully.
    mapfile -d '' -t children < <(mole_rule_children "$root" "$selector") || return 0
    wait "$!" || return 0
    [[ ${#children[@]} -gt 0 ]] || return 0

    if mole_whitelisted "$label" "$root"; then
        group_note "$(whitelist_note "$label")"
        return 0
    fi

    # Only the keep-list entries that can match in this folder: a long list is
    # not compared with every file.
    mole_whitelist_near "$root"
    local -a MOLE_WHITELIST_PATTERNS=(${MOLE_WHITELIST_NEAR[@]+"${MOLE_WHITELIST_NEAR[@]}"})
    for child in "${children[@]}"; do
        mole_whitelist_keeps_child "$child" || candidates+=("$child")
    done
    if [[ ${#candidates[@]} -eq 0 ]]; then
        group_note "$(whitelist_note "$label")"
        return 0
    fi
    find_eligible "$root" "${candidates[@]}"
    G_REFUSED=$((G_REFUSED + REFUSED))
    keep_listed
    G_UNLISTED=$((G_UNLISTED + UNLISTED))
    if [[ ${#ELIGIBLE[@]} -eq 0 ]]; then
        if ((UNLISTED > 0)); then
            group_note "$(unlisted_note "$label")"
        elif ((${#candidates[@]} < ${#children[@]})); then
            group_note "$(whitelist_note "$label")"
        elif ((REFUSED > 0)); then
            group_note "$(refused_note "$label" "$root")"
        fi
        return 0
    fi
    local -a eligible=("${ELIGIBLE[@]}")
    measure_paths "${eligible[@]}"
    # What the row takes decides whether it is offered, not what it frees.
    ((MEASURED_DU >= 8)) || return 0
    local kb=$MEASURED_KB
    local shared=false
    ((MEASURED_KB == MEASURED_DU)) || shared=true
    local -a rows=(${MEASURED_ROWS[@]+"${MEASURED_ROWS[@]}"})

    # An owner that runs, or a probe that cannot tell, skips the rule.
    local rc=0
    rule_owner_state "$owners" || rc=$?
    if [[ $rc -eq 0 ]]; then
        group_note "$label · skipped while $(rule_owner_name "$owners") is running"
        return 0
    elif [[ $rc -ne 1 ]]; then
        group_note "$label · skipped (process state unknown)"
        return 0
    fi

    [[ "$shared" == true ]] && G_SHARED=true
    if [[ "$DRY_RUN" == "true" ]]; then
        G_KB=$((G_KB + kb))
        G_COUNT=$((G_COUNT + ${#eligible[@]}))
        save_list "${eligible[@]}"
        listing_paths && G_PATHS+=(${rows[@]+"${rows[@]}"})
        return 0
    fi
    remove_paths "$label" "$root" "${eligible[@]}"
    local left=0
    if ((${#REMOVE_LEFT[@]} > 0)); then
        measure_paths "${REMOVE_LEFT[@]}"
        left=$MEASURED_KB
        G_FAILED=$((G_FAILED + ${#REMOVE_LEFT[@]}))
        G_LEFT_KB=$((G_LEFT_KB + left))
    fi
    # One command, so an interrupt never counts the removed files twice.
    G_KB=$((G_KB + (kb > left ? kb - left : 0))) G_COUNT=$((G_COUNT + REMOVE_COUNT)) CLEANING_LABEL=""
    return 0
}

# Removes the paths of one row in chunks: remove_paths <label> <root> <path>...
# Sets REMOVE_COUNT and REMOVE_LEFT. With REMOVE_INFO set to the Trash's info
# folder, the restore record of an entry goes right after the chunk that
# removed the entry, never before it. Runs right after measure_paths of the
# same paths; the caller empties CLEANING_LABEL when it has counted the result.
REMOVE_COUNT=0
REMOVE_LEFT=()
REMOVE_INFO=""
remove_paths() {
    local label="$1" root="$2" i path
    shift 2
    local -a paths=("$@") infos=()
    REMOVE_COUNT=0
    REMOVE_LEFT=()
    CLEANING_PATHS=("${paths[@]}")
    CLEANING_ROWS=(${MEASURED_ROWS[@]+"${MEASURED_ROWS[@]}"})
    CLEANING_SHARED_KB=$((MEASURED_DU - MEASURED_KB))
    CLEANING_LABEL="$label"
    for ((i = 0; i < ${#paths[@]}; i += CLEAN_BATCH_SIZE)); do
        clean_batch "$root" "$label" "${paths[@]:i:CLEAN_BATCH_SIZE}"
        REMOVE_COUNT=$((REMOVE_COUNT + ${#BATCH_DONE[@]}))
        REMOVE_LEFT+=(${BATCH_LEFT[@]+"${BATCH_LEFT[@]}"})
        if [[ -n "$REMOVE_INFO" ]]; then
            infos=()
            for path in ${BATCH_DONE[@]+"${BATCH_DONE[@]}"}; do
                path="$REMOVE_INFO/${path##*/}.trashinfo"
                [[ ! -f "$path" ]] || infos+=("$path")
            done
            clean_batch "$REMOVE_INFO" "Trash info" ${infos[@]+"${infos[@]}"}
        fi
        removal_progress "$label" "$((i + CLEAN_BATCH_SIZE < ${#paths[@]} ? i + CLEAN_BATCH_SIZE : ${#paths[@]}))" "${#paths[@]}"
    done
}

# One rule on its own line (the tests' entry point).
clean_rule() {
    group_begin "$1"
    clean_rule_collect "$@"
    group_flush
}

# 0 when the folder uv names is a uv cache of the user's: a plain folder of its
# own inside the home, holding the tag uv writes into every cache it creates.
# `uv cache prune` empties whatever folder it is pointed at.
uv_cache_dir_ok() {
    local dir="$1" head=""
    mole_rule_root_ok "$dir" && mole_path_is_plain_home_item "$dir" || return 1
    [[ -d "$dir" && ! -L "$dir" && -f "$dir/CACHEDIR.TAG" && ! -L "$dir/CACHEDIR.TAG" ]] || return 1
    IFS= read -r -n 43 head < "$dir/CACHEDIR.TAG" 2> /dev/null || true
    [[ "$head" == "Signature: 8a477f597d28d172789f06886806bc55" ]]
}

# uv hardlinks (or symlinks) its cache into every virtualenv, so deleting the
# folder frees little and can break environments. Only uv's own prune runs,
# and only when uv is installed (Mac: lib/clean/dev.sh clean_uv_cache).
# Both uv calls run in /: uv reads cache-dir from a uv.toml or pyproject.toml
# in the current folder or above it, so a downloaded project could otherwise
# point the prune at the user's documents. The folder that was checked is then
# named to the prune, so nothing else can redirect it either.
clean_uv_cache() {
    local label="$1" root="$2" owners="$3" dir
    command -v uv > /dev/null 2>&1 || return 0
    check_begins "$label"
    dir=$(cd / && mole_c timeout 10 uv cache dir 2> /dev/null) || return 0
    [[ "$dir" == /* && "$dir" != *$'\n'* && -d "$dir" ]] || return 0
    # uv prunes the entire cache and cannot exclude individual entries.
    if mole_whitelisted "$label" "$dir" || mole_whitelisted "$label" "$root" || mole_whitelist_keeps_child "$dir"; then
        group_note "$(whitelist_note "$label")"
        return 0
    fi
    if ! uv_cache_dir_ok "$dir"; then
        group_note "$label · left alone, $(mole_display_path "$dir") is not a uv cache inside your home"
        return 0
    fi
    local rc=0
    rule_owner_state "$owners" || rc=$?
    if [[ $rc -eq 0 ]]; then
        group_note "$label · skipped while uv is running"
        return 0
    elif [[ $rc -ne 1 ]]; then
        group_note "$label · skipped (process state unknown)"
        return 0
    fi
    if [[ "$DRY_RUN" == "true" ]]; then
        group_note "$label · would run uv cache prune in $(mole_display_path "$dir")"
        return 0
    fi
    # Free space, not du: hardlinked files cost nothing to keep.
    local before after
    before=$(get_free_space_kb "$dir")
    # --foreground, here and below: without it timeout moves the tool out of
    # the reach of Ctrl+C, and the tool would run to its end first.
    CLEANING_TOOL=("$label" "$dir" "uv cache prune" free "$before")
    if (cd / && UV_CACHE_DIR="$dir" UV_LOCK_TIMEOUT=10 mole_c timeout --foreground 300 uv cache prune > /dev/null 2>&1 198>&-); then
        after=$(get_free_space_kb "$dir")
        log_operation clean REMOVED "$dir" "uv cache prune"
        if ((after > before)); then
            G_KB=$((G_KB + after - before))
            G_COUNT=$((G_COUNT + 1))
        else
            group_note "$label · pruned, no space freed"
        fi
    else
        log_operation clean FAILED "$dir" "uv cache prune"
        G_FAIL_TEXT="$label · uv cache prune failed"
    fi
    CLEANING_TOOL=()
    return 0
}

# Go leaves its module files read-only, so only `go clean -modcache` can empty
# the cache, and it removes the root itself. It runs only when GOMODCACHE is
# Go's own <first GOPATH entry>/pkg/mod inside the home, owned by this user,
# reached through no link below the home and with nothing mounted in it, and
# when no whitelist entry sits inside it, since the command takes the whole
# tree (Mac: lib/clean/dev.sh clean_go_cache_root). GOTOOLCHAIN=local keeps
# `go env` from downloading a toolchain a go.mod in the folder asks for, and
# GOFLAGS is pinned to the harmless -modcacherw because `go clean` honors it:
# a `-fuzzcache` or `-cache` exported or saved with `go env -w` would empty a
# cache this rule never checked or listed, and an empty value does not
# override the saved one.
clean_go_modcache() {
    local label="$1" root="$2" owners="$3" out dir gopath
    command -v go > /dev/null 2>&1 || return 0
    check_begins "$label"
    out=$(cd / && mole_c env GOTOOLCHAIN=local GOFLAGS=-modcacherw timeout 10 go env GOMODCACHE GOPATH 2> /dev/null) || return 0
    [[ "$out" == *$'\n'* ]] || return 0
    dir="${out%%$'\n'*}"
    gopath="${out#*$'\n'}"
    [[ "$gopath" != *$'\n'* && -n "$gopath" ]] || return 0
    gopath="${gopath%%:*}"
    gopath="${gopath%/}"
    [[ "$dir" == "$gopath/pkg/mod" && "$gopath" == "$HOME/"* ]] || return 0
    [[ -d "$dir" && ! -L "$dir" && -O "$dir" ]] || return 0
    mole_rule_root_ok "$dir" || return 0
    mole_path_is_plain_home_item "$dir" || return 0
    if mole_whitelisted "$label" "$dir" || mole_whitelisted "$label" "$root" || mole_whitelist_keeps_child "$dir"; then
        group_note "$(whitelist_note "$label")"
        return 0
    fi
    local kb
    kb=$(mole_path_kb "$dir")
    ((kb >= 8)) || return 0
    local rc=0
    rule_owner_state "$owners" || rc=$?
    if [[ $rc -eq 0 ]]; then
        group_note "$label · skipped while $(rule_owner_name "$owners") is running"
        return 0
    elif [[ $rc -ne 1 ]]; then
        group_note "$label · skipped (process state unknown)"
        return 0
    fi
    if [[ "$DRY_RUN" == "true" ]]; then
        G_KB=$((G_KB + kb))
        G_COUNT=$((G_COUNT + 1))
        listing_paths && G_PATHS+=("$kb"$'\t'"$dir")
        return 0
    fi
    # Right before the command: still a plain folder, and no mount inside that
    # Go's own removal would walk into.
    mole_path_is_plain_home_item "$dir" && [[ -d "$dir" && ! -L "$dir" ]] || return 0
    rc=0
    mole_mount_within "$dir" || rc=$?
    if [[ $rc -ne 1 ]]; then
        group_note "$label · mounted from elsewhere, left alone"
        return 0
    fi
    local ok=true
    CLEANING_TOOL=("$label" "$dir" "go clean -modcache" size "$kb")
    (cd / && mole_c env GOTOOLCHAIN=local GOFLAGS=-modcacherw GOMODCACHE="$dir" timeout --foreground 300 go clean -modcache > /dev/null 2>&1 198>&-) || ok=false
    local left=0
    [[ -d "$dir" ]] && left=$(mole_path_kb "$dir")
    if ((kb > left)); then
        if [[ "$ok" == true ]]; then
            log_operation clean REMOVED "$dir" "go clean -modcache"
        else
            log_operation clean REMOVED "$dir" "go clean -modcache, partial"
        fi
        CLEANING_TOOL=()
        G_KB=$((G_KB + kb - left))
        G_COUNT=$((G_COUNT + 1))
    fi
    if [[ "$ok" != true ]]; then
        ((kb > left)) || log_operation clean FAILED "$dir" "go clean -modcache"
        G_FAIL_TEXT="$label · go clean -modcache failed"
    fi
    CLEANING_TOOL=()
    return 0
}

# The rule table, worked out once per run by main; the tests call the steps
# without main and get it fresh.
CLEAN_RULES=""
clean_rules() {
    if [[ -n "$CLEAN_RULES" ]]; then printf '%s\n' "$CLEAN_RULES"; else mole_clean_rules; fi
}

# 0 when this run visits a rule: GPU shader rules are opt-in, by --gpu-shaders
# or by their name in --only, and --only leaves the rows it does not name out
# without a word.
rule_in_run() {
    local section="$1" label="$2"
    [[ -n "$section" ]] || return 1
    [[ "$section" == "GPU shaders" && "$GPU_SHADERS" != true && ${#ONLY_KEYS[@]} -eq 0 ]] && return 1
    ! mole_rule_not_chosen "$label"
}

clean_user_rules() {
    local current="" section label root owners selector redirected=false told=false
    cache_home_redirected && redirected=true
    while IFS='|' read -r section label root owners selector; do
        rule_in_run "$section" "$label" || continue
        if [[ "$section" != "$current" ]]; then
            group_flush
            if [[ -n "$current" ]]; then
                stop_section_spinner
                end_section
            fi
            current="$section"
            start_section "$section"
        fi
        if [[ "$redirected" == true && "$root" == "$MOLE_CACHE_HOME/"* ]]; then
            if [[ "$told" == false ]]; then
                group_flush
                skip_line "Cache folder $(mole_display_path "$MOLE_CACHE_HOME") is redirected elsewhere · left alone"
                told=true
            fi
            continue
        fi
        [[ "$label" == "$G_LABEL" ]] || {
            group_flush
            group_begin "$label"
        }
        start_section_spinner "Scanning $label..."
        clean_rule_collect "$label" "$root" "$owners" "$selector"
    done < <(clean_rules)
    group_flush
    stop_section_spinner
    [[ -n "$current" ]] && end_section
    return 0
}

# Names of the Trash entries that --trash-before keeps, as keys "x<name>" of
# TRASH_NEWER. An entry's .trashinfo is written when it is trashed and never
# after, so its change time (ctime) decides. The entry's own one, which moving
# it sets as well, counts only without a record: it also changes when a run
# could remove just a part of the entry. Fails when the times cannot be read;
# then nothing may go.
declare -A TRASH_NEWER=()
find_newer_trash() {
    local files="$1" info="$2" dir row name
    local -a rows=()
    local -A recorded=()
    TRASH_NEWER=()
    for dir in "$info" "$files"; do
        [[ -d "$dir" ]] || continue
        mapfile -d '' -t rows < <(find "$dir" -mindepth 1 -maxdepth 1 -printf '%C@ %f\0' 2> /dev/null) || return 1
        wait "$!" || return 1
        for row in ${rows[@]+"${rows[@]}"}; do
            [[ "${row%%.*}" =~ ^[0-9]+$ ]] || return 1
            name="${row#* }"
            if [[ "$dir" == "$info" ]]; then
                [[ "$name" == *.trashinfo ]] || continue
                name="${name%.trashinfo}"
                recorded["x$name"]=1
            elif [[ -n "${recorded["x$name"]:-}" ]]; then
                continue
            fi
            ((${row%%.*} >= TRASH_BEFORE)) || continue
            TRASH_NEWER["x$name"]=1
        done
    done
    return 0
}

clean_trash() {
    mole_rule_not_chosen "Trash" && return 0
    start_section "Trash"
    check_begins "Trash"
    clean_trash_entries
    stop_section_spinner
    end_section
}

clean_trash_entries() {
    local files="$MOLE_TRASH_DIR/files" info="$MOLE_TRASH_DIR/info"
    [[ -d "$files" && ! -L "$files" ]] || return 0
    local -a entries=() candidates=()
    local e newer=0
    mapfile -d '' -t entries < <(find "$files" -mindepth 1 -maxdepth 1 -print0 2> /dev/null) || return 0
    wait "$!" || return 0
    [[ ${#entries[@]} -gt 0 ]] || return 0
    if mole_whitelisted "Trash" "$MOLE_TRASH_DIR"; then
        skip_line "$(whitelist_note Trash)"
        return 0
    fi
    TRASH_NEWER=()
    if [[ -n "$TRASH_BEFORE" ]] && ! find_newer_trash "$files" "$info"; then
        skip_line "Trash · left alone, could not tell when its items were trashed"
        return 0
    fi
    start_section_spinner "Scanning Trash..."
    mole_whitelist_near "$MOLE_TRASH_DIR"
    local -a MOLE_WHITELIST_PATTERNS=(${MOLE_WHITELIST_NEAR[@]+"${MOLE_WHITELIST_NEAR[@]}"})
    for e in "${entries[@]}"; do
        if [[ -n "${TRASH_NEWER["x${e##*/}"]:-}" ]]; then
            newer=$((newer + 1))
            continue
        fi
        # Keep the payload and its restore record together.
        mole_whitelist_keeps_child "$e" && continue
        mole_whitelist_keeps_child "$info/${e##*/}.trashinfo" && continue
        candidates+=("$e")
    done
    ELIGIBLE=()
    REFUSED=0
    [[ ${#candidates[@]} -eq 0 ]] || find_eligible "$files" "${candidates[@]}"
    keep_listed
    if [[ ${#ELIGIBLE[@]} -eq 0 ]]; then
        if ((newer > 0)); then
            skip_line "Trash · left alone, $(mole_count_label "$newer" "item was" "items were") trashed later"
        elif ((UNLISTED > 0)); then
            skip_line "$(unlisted_note Trash)"
        elif ((REFUSED > 0)); then
            skip_line "$(refused_note Trash "$files")"
        fi
        return 0
    fi
    local -a eligible=("${ELIGIBLE[@]}")
    measure_paths "${eligible[@]}"
    local kb=$MEASURED_KB left=0 note=""
    ((MEASURED_KB == MEASURED_DU)) || note="$SHARED_NOTE"
    ((newer == 0)) || note+=" ${GRAY}($(mole_count_label "$newer" "newer item") kept)${NC}"
    note+=$(left_alone_note "$REFUSED" "$UNLISTED")
    if [[ "$DRY_RUN" == "true" ]]; then
        save_list "${eligible[@]}"
        report_line "Trash" "$kb" "${#eligible[@]}" "$note"
        if listing_paths; then
            G_PATHS=(${MEASURED_ROWS[@]+"${MEASURED_ROWS[@]}"})
            flush_paths "Trash"
        fi
        add_total "$kb" "${#eligible[@]}"
        return 0
    fi
    REMOVE_INFO="$info"
    remove_paths "Trash" "$files" "${eligible[@]}"
    if ((${#REMOVE_LEFT[@]} > 0)); then
        measure_paths "${REMOVE_LEFT[@]}"
        left=$MEASURED_KB
    fi
    kb=$((kb > left ? kb - left : 0))
    CLEANING_LABEL=""
    REMOVE_INFO=""
    if ((REMOVE_COUNT > 0 || kb > 0)); then
        add_total "$kb" "$REMOVE_COUNT"
        report_line "Trash" "$kb" "$REMOVE_COUNT" "$note"
    fi
    ((${#REMOVE_LEFT[@]} == 0)) || fail_items "Trash" "${#REMOVE_LEFT[@]}" "$left"
}

# start_section without its record, which was already written.
start_section_text() {
    local MOLE_PORCELAIN_FD=""
    start_section "$1"
}

# The largest ~/.cache folders no rule knows: listed with their size, never
# selected. Folders that hold a rule's root (JetBrains, mozilla) are left out.
unknown_caches_wanted() {
    local c="$MOLE_CACHE_HOME"
    [[ ${#ONLY_KEYS[@]} -eq 0 && -d "$c" && ! -L "$c" ]] || return 1
    ! cache_home_redirected
}
report_unknown_caches() {
    local c="$MOLE_CACHE_HOME"
    unknown_caches_wanted || return 0
    # The heading a person sees appears only when there is something to list;
    # a front end is told the section was visited either way.
    mole_porcelain section "Not cleaned"
    mole_porcelain check "Other cache folders"
    start_section_spinner "Measuring other cache folders..."
    local -a roots=()
    local section label root rest
    while IFS='|' read -r section label root rest; do
        [[ -n "$root" ]] && roots+=("$root")
    done < <(clean_rules)
    local found="" kb path known r shown
    while IFS=$'\t' read -r -d '' kb path; do
        [[ "$path" == "$c/"* && "${path#"$c/"}" != */* ]] || continue
        [[ "$kb" =~ ^[0-9]+$ ]] || continue
        ((kb >= 102400)) || continue
        known=false
        for r in "${roots[@]}"; do
            [[ "$r" == "$path" || "$r" == "$path/"* ]] && known=true && break
        done
        [[ "$known" == false && "$path" != "$c/vole" ]] || continue
        # One line per folder, whatever its name holds.
        mole_escape_log_value_into shown "$(mole_display_path "$path")"
        found+="$kb"$'\t'"$shown"$'\n'
    done < <(mole_c du -xk -d 1 -0 -- "$c" 2> /dev/null)
    stop_section_spinner
    if [[ -z "$found" ]]; then
        mole_porcelain section-end "Not cleaned"
        return 0
    fi
    start_section_text "Not cleaned"
    while IFS=$'\t' read -r kb shown; do
        [[ -n "$shown" ]] || continue
        review_line "$shown · $(colorize_human_size "$(bytes_to_human_kb "$kb")")"
    done < <(printf '%s' "$found" | sort -t $'\t' -k1,1 -rn | head -5)
    end_section
}

# "421.20 MiB" / "225.0M" -> KB
human_to_kb() {
    awk -v v="$1" 'BEGIN {
        n = v + 0; u = v; sub(/^[0-9.]+ */, "", u); u = toupper(substr(u, 1, 1))
        m = 1 / 1024
        if (u == "K") m = 1; else if (u == "M") m = 1024; else if (u == "G") m = 1048576; else if (u == "T") m = 1073741824
        printf "%d", n * m
    }'
}

journal_usage_kb() {
    local usage
    usage=$(mole_c journalctl --disk-usage 2> /dev/null | grep -oE 'take up [0-9.]+[KMGT]?' | awk '{print $3}') || usage=""
    [[ -n "$usage" ]] || return 1
    human_to_kb "$usage"
}

PACMAN_CACHE_DIR=/var/cache/pacman/pkg
have_paccache() { command -v paccache > /dev/null 2>&1 && [[ -d "$PACMAN_CACHE_DIR" ]]; }
have_journal() { command -v journalctl > /dev/null 2>&1; }
# System locations are set here, never from the environment: they decide what
# runs under sudo. Tests that source this file reassign them.
APT_ARCHIVES_DIR=/var/cache/apt/archives
have_apt_cache() { command -v apt-get > /dev/null 2>&1 && command -v dpkg > /dev/null 2>&1 && [[ -d "$APT_ARCHIVES_DIR" ]]; }
SNAPD_SNAPS_DIR=/var/lib/snapd/snaps
have_flatpak() { command -v flatpak > /dev/null 2>&1; }
have_user_flatpak() { have_flatpak && [[ -d "$MOLE_DATA_HOME/flatpak/repo" ]]; }
SYSTEM_FLATPAK_DIR=/var/lib/flatpak
have_system_flatpak() { have_flatpak && [[ -d "$SYSTEM_FLATPAK_DIR/repo" ]]; }

# The name of apt's row. A machine that also has paccache (pacman beside apt)
# has two package caches, and two rows never share a name.
apt_cache_label() {
    if have_paccache; then printf '%s' "Package cache (apt)"; else printf '%s' "Package cache"; fi
}
# "Package cache" in the whitelist or --skip keeps both.
apt_cache_kept() {
    mole_whitelisted "$(apt_cache_label)" "$APT_ARCHIVES_DIR" || mole_rule_kept "Package cache" "$APT_ARCHIVES_DIR"
}

# 0 when the row is on this machine and neither --only, --skip nor the
# whitelist leaves it out.
paccache_wanted() { have_paccache && ! mole_whitelisted "Package cache" "$PACMAN_CACHE_DIR"; }
apt_cache_wanted() { have_apt_cache && ! apt_cache_kept; }
journal_wanted() { have_journal && ! mole_whitelisted "Journal logs" /var/log/journal; }
sudo_items_wanted() { paccache_wanted || apt_cache_wanted || journal_wanted; }

# What the sudo step will do in this run, for the prompt.
sudo_items_label() {
    local -a items=()
    if paccache_wanted || apt_cache_wanted; then items+=("Package cache"); fi
    journal_wanted && items+=("journal")
    local IFS=','
    local joined="${items[*]}"
    joined="${joined//,/, }"
    # Capitalize the first item only.
    printf '%s' "${joined^}" | sed -E 's/, ([^,]+)$/ and \1/'
}

# The label with its verb: "Journal needs sudo", "Package cache and journal need sudo".
sudo_items_phrase() {
    local what
    what=$(sudo_items_label)
    if [[ "$what" == *" and "* ]]; then echo "$what need sudo"; else echo "$what needs sudo"; fi
}

# Ask for sudo once, before anything is cleaned, like Mole CLI (macOS): Enter
# or any other key asks for the password, Space skips the sudo items, ESC or q
# cancels.
prompt_for_system_clean() {
    [[ "$DRY_RUN" != "true" ]] || return 0
    sudo_items_wanted || return 0
    if sudo -n true 2> /dev/null; then
        mole_sudo_ready && SYSTEM_READY=true
        [[ -t 1 ]] && echo -e "${GREEN}${ICON_SUCCESS}${NC} Admin access already available"
        return 0
    fi
    if [[ ! -t 0 ]]; then
        # No terminal to ask on. A front end that reads --porcelain may have
        # set sudo's askpass program for it.
        if [[ -n "$MOLE_PORCELAIN_FD" ]]; then
            MOLE_SUDO_ASKPASS_OK=true
            mole_sudo_ready && SYSTEM_READY=true
        fi
        return 0
    fi
    local key what
    what=$(sudo_items_phrase)
    while true; do
        echo -ne "${PURPLE}${ICON_ARROW}${NC} $what. ${GREEN}Enter${NC} continue, ${GRAY}Space${NC} skip: "
        key=$(read_key) || key="QUIT"
        case "$key" in
            ENTER)
                printf '\r\033[K'
                mole_sudo_ready && SYSTEM_READY=true
                break
                ;;
            SPACE)
                # Whatever followed the key (a password that starts with a
                # space or q) is dropped too, so it never reaches the shell.
                drain_pending_input
                echo -e "${GRAY}Skipped${NC}"
                break
                ;;
            QUIT)
                drain_pending_input
                echo -e "${GRAY}Cancelled${NC}"
                exit 0
                ;;
            *)
                # Someone typing the password straight away: never a skip
                # (Mole CLI (macOS)'s rule). The keys already typed are dropped
                # so none reach the shell, and sudo's own prompt asks.
                drain_pending_input
                printf '\r\033[K'
                mole_sudo_ready && SYSTEM_READY=true
                break
                ;;
        esac
    done
}

# Unused Flatpak runtimes of the user installation, through flatpak itself
# (pinned runtimes and those an app uses stay); no sudo.
clean_flatpak_unused() {
    local dir="$MOLE_DATA_HOME/flatpak" label="Unused Flatpak runtimes"
    mole_rule_not_chosen "$label" && return 0
    check_begins "$label"
    if mole_whitelisted "$label" "$dir"; then
        skip_line "$(whitelist_note "$label")"
        return 0
    fi
    if [[ "$DRY_RUN" == "true" ]]; then
        skip_line "$label · would run flatpak uninstall --user --unused"
        return 0
    fi
    local before after
    before=$(mole_path_kb "$dir")
    CLEANING_TOOL=("$label" "$dir" "flatpak uninstall --user --unused" size "$before")
    # LC_ALL and not mole_c, here and for the sudo commands below: bash runs the
    # interrupt handler inside a function that was called with its output
    # redirected, so what the handler prints would be lost.
    if LC_ALL=C LANG=C timeout --foreground 900 flatpak uninstall --user --unused --noninteractive > /dev/null 2>&1 198>&-; then
        after=$(mole_path_kb "$dir")
        log_operation clean REMOVED "$dir" "flatpak uninstall --user --unused, $(bytes_to_human_kb "$before") before, $(bytes_to_human_kb "$after") after"
        CLEANING_TOOL=()
        if ((before > after)); then
            report_line "$label" "$((before - after))" 1
            add_total "$((before - after))" 1
        else
            skip_line "$label · done, no space freed"
        fi
    else
        log_operation clean FAILED "$dir" "flatpak uninstall --user --unused"
        CLEANING_TOOL=()
        fail_line "$label · flatpak uninstall --user --unused failed"
    fi
}

# Report-only: the system installation's unused runtimes. Under sudo, flatpak
# may not see the desktop user's per-user apps and could remove a system
# runtime they still use, so Mole runs nothing there. No read-only flatpak
# query says which runtimes are unused, so the line names the command only.
report_system_flatpak_unused() {
    local label="Unused Flatpak runtimes (system)"
    mole_whitelisted "$label" "$SYSTEM_FLATPAK_DIR" && return 0
    # Quiet when the system installation holds no runtime at all.
    [[ -n "$(mole_c timeout 20 flatpak list --system --runtime --columns=ref 2> /dev/null)" ]] || return 0
    review_line "$label · ${GRAY}sudo flatpak uninstall --system --unused${NC}"
}

# Report-only: core dumps systemd-coredump kept. Never removed by Mole.
report_coredumps() {
    command -v coredumpctl > /dev/null 2>&1 || return 0
    local count kb
    count=$(mole_c timeout 10 coredumpctl list --no-pager --no-legend 2> /dev/null | grep -c . || true)
    [[ "$count" =~ ^[0-9]+$ ]] || return 0
    ((count > 0)) || return 0
    kb=$(mole_path_kb /var/lib/systemd/coredump)
    ((kb >= 1024)) || return 0
    review_line "Core dumps · $(mole_count_label "$count" dump), $(colorize_human_size "$(bytes_to_human_kb "$kb")"), ${GRAY}sudo rm /var/lib/systemd/coredump/core.*${NC}"
}

# The system sockets, set here and never from the environment; tests that
# source this file reassign it (CI containers have the host's
# /var/run/docker.sock mounted).
MOLE_DOCKER_SYSTEM_SOCKETS="/var/run/docker.sock /run/docker.sock"

# 0 when a Docker daemon socket exists to ask: DOCKER_HOST's unix path, else
# the system, Docker Desktop (~/.docker/desktop) and rootless sockets. A tcp
# DOCKER_HOST is the user's own choice.
docker_daemon_present() {
    local host="${DOCKER_HOST:-}"
    if [[ -n "$host" ]]; then
        [[ "$host" == unix://* ]] || return 0
        [[ -S "${host#unix://}" ]]
        return
    fi
    local sys
    # shellcheck disable=SC2086  # A space-separated list on purpose.
    for sys in $MOLE_DOCKER_SYSTEM_SOCKETS; do
        [[ -S "$sys" ]] && return 0
    done
    [[ -S "$HOME/.docker/desktop/docker.sock" ]] && return 0
    [[ -n "${XDG_RUNTIME_DIR:-}" && -S "$XDG_RUNTIME_DIR/docker.sock" ]]
}

# Docker system df reports decimal sizes. Keep the existing KiB threshold
# and the binary conversions used by journalctl and Podman.
docker_size_kb() {
    LC_ALL=C awk -v size="$1" 'BEGIN {
        if (size !~ /^[0-9]+([.][0-9]+)?([kKMGTPE]?B)$/) exit
        unit = size
        sub(/^[0-9.]+/, "", unit)
        power = index("KMGTPE", toupper(substr(unit, 1, 1)))
        printf "%.0f", int((size + 0) * (1000 ^ power) / 1024)
    }'
}

# Report-only: what Docker or Podman says it could reclaim, when it answers
# without sudo. Mole never prunes containers, images or volumes. Podman is
# asked only when its storage exists (podman system df would create it), and
# Docker only when a daemon socket is there.
report_container_storage() {
    local tool out type reclaim total kb
    for tool in docker podman; do
        command -v "$tool" > /dev/null 2>&1 || continue
        if [[ "$tool" == podman ]]; then
            [[ -d "$MOLE_DATA_HOME/containers" ]] || continue
        else
            docker_daemon_present || continue
        fi
        out=$(mole_c timeout 10 "$tool" system df --format '{{.Type}}\t{{.Reclaimable}}' 2> /dev/null) || continue
        total=0
        while IFS=$'\t' read -r type reclaim; do
            [[ -n "$type" ]] || continue
            if [[ "$tool" == docker ]]; then
                kb=$(docker_size_kb "${reclaim%% *}")
            else
                kb=$(human_to_kb "${reclaim%% *}")
            fi
            [[ "$kb" =~ ^[0-9]+$ ]] && total=$((total + kb))
        done <<< "$out"
        ((total >= 102400)) || continue
        review_line "${tool^} reclaimable · $(colorize_human_size "$(bytes_to_human_kb "$total")"), ${GRAY}$tool system prune${NC}"
    done
}

# 0 when the System section has a row in this run.
system_wanted() {
    [[ ${#ONLY_KEYS[@]} -eq 0 ]] && return 0
    local label
    for label in "Unused Flatpak runtimes" "Package cache" "$(apt_cache_label)" "Journal logs"; do
        mole_rule_not_chosen "$label" || return 0
    done
    return 1
}

clean_system() {
    system_wanted || return 0
    local have_paccache=false have_apt=false have_journal=false user_flatpak=false system_flatpak=false
    have_paccache && have_paccache=true
    have_apt_cache && have_apt=true
    have_journal && have_journal=true
    have_user_flatpak && user_flatpak=true
    have_system_flatpak && system_flatpak=true

    start_section "System"
    [[ "$user_flatpak" == "true" ]] && clean_flatpak_unused

    if [[ "$DRY_RUN" != "true" && "$SYSTEM_READY" != "true" ]]; then
        report_without_sudo
    else
        clean_system_sudo_items "$have_paccache" "$have_journal" "$have_apt"
    fi
    # What Vole only reports is no part of a run that names its rows.
    if [[ ${#ONLY_KEYS[@]} -eq 0 ]]; then
        [[ "$system_flatpak" == "true" ]] && report_system_flatpak_unused
        report_snap_revisions
        report_coredumps
        report_container_storage
    fi
    end_section
}

# Each sudo row on its own line when there is no sudo, so a row the user left
# out reads as left out and not as one that lacked a password.
report_without_sudo() {
    local PORCELAIN_NEEDS=sudo label
    if have_paccache && ! mole_rule_not_chosen "Package cache"; then
        if paccache_wanted; then
            skip_line "Package cache · skipped without sudo"
        else
            skip_line "$(whitelist_note "Package cache")"
        fi
    fi
    label=$(apt_cache_label)
    if have_apt_cache && ! mole_rule_not_chosen "$label"; then
        if apt_cache_wanted; then
            skip_line "$label · skipped without sudo"
        else
            skip_line "$(whitelist_note "$label")"
        fi
    fi
    if have_journal && ! mole_rule_not_chosen "Journal logs"; then
        if journal_wanted; then
            skip_line "Journal logs · skipped without sudo"
        else
            skip_line "$(whitelist_note "Journal logs")"
        fi
    fi
}

# tool_begins <label> <folder> <command> <KB its end would count>: one of the
# package cache commands is about to run. Always 0.
tool_begins() {
    local before=""
    (($4 == 0)) || before=$(mole_path_kb "$2")
    CLEANING_TOOL=("$1" "$2" "$3" size "$before")
}

clean_system_sudo_items() {
    local have_paccache="$1" have_journal="$2" have_apt="${3:-false}"
    local PORCELAIN_NEEDS=sudo
    if [[ "$have_paccache" == "true" ]] && ! mole_rule_not_chosen "Package cache"; then
        check_begins "Package cache"
        if mole_whitelisted "Package cache" "$PACMAN_CACHE_DIR"; then
            skip_line "$(whitelist_note "Package cache")"
        elif [[ -e /var/lib/pacman/db.lck ]]; then
            skip_line "Package cache · skipped while pacman is running"
        else
            local out kb=0 count=0
            out=$(mole_c paccache -dk2 2> /dev/null | tail -1) || out=""
            if [[ "$out" =~ ([0-9]+)\ candidate.*saved:\ ([0-9.]+\ [KMGT]i?B) ]]; then
                count="${BASH_REMATCH[1]}"
                kb=$(human_to_kb "${BASH_REMATCH[2]}")
            fi
            if ((count > 0)); then
                # On a subvolume snapper snapshots (Omarchy snapshots / before
                # each update), the old packages stay in those snapshots: the
                # space comes back only as they rotate, so it is not counted as
                # freed. A probe that cannot tell keeps the plain row.
                local note=" ${GRAY}(keeps 2)${NC}" freed_kb="$kb" state=0
                mole_snapshot_state "$PACMAN_CACHE_DIR" || state=$?
                if ((state == 0)); then
                    note=" ${GRAY}(keeps 2, freed as snapshots rotate)${NC}"
                    freed_kb=0
                fi
                if [[ "$DRY_RUN" == "true" ]]; then
                    report_line "Package cache, older versions" "$kb" "$count" "$note"
                    G_PATHS=("$kb"$'\t'"$PACMAN_CACHE_DIR")
                    flush_paths "Package cache"
                    add_total "$freed_kb" "$count"
                elif tool_begins "Package cache, older versions" "$PACMAN_CACHE_DIR" "paccache -rk2" "$freed_kb" &&
                    LC_ALL=C LANG=C sudo paccache -rk2 > /dev/null 2>&1 198>&-; then
                    CLEANING_TOOL=()
                    report_line "Package cache, older versions" "$kb" "$count" "$note"
                    log_operation clean REMOVED "$PACMAN_CACHE_DIR" "paccache -rk2, $count files"
                    add_total "$freed_kb" "$count"
                else
                    CLEANING_TOOL=()
                    log_operation clean FAILED "$PACMAN_CACHE_DIR" "paccache -rk2"
                    fail_line "Package cache, older versions · paccache -rk2 failed" "$count" "$kb"
                fi
            fi
        fi
    fi

    [[ "$have_apt" == "true" ]] && clean_apt_cache

    if [[ "$have_journal" == "true" ]] && ! mole_rule_not_chosen "Journal logs"; then
        local before after
        check_begins "Journal logs"
        if mole_whitelisted "Journal logs" /var/log/journal; then
            skip_line "$(whitelist_note "Journal logs")"
        else
            before=$(journal_usage_kb) || before=""
            if [[ "$DRY_RUN" == "true" ]]; then
                ((before > 0)) && skip_line "Journal logs older than 2 weeks · journal uses $(bytes_to_human_kb "$before") now"
            elif CLEANING_TOOL=("Journal logs older than 2 weeks" /var/log/journal "journalctl --vacuum-time=2weeks" journal "$before") &&
                LC_ALL=C LANG=C sudo journalctl --vacuum-time=2weeks > /dev/null 2>&1 198>&-; then
                after=$(journal_usage_kb) || after=""
                CLEANING_TOOL=()
                # The vacuum ran as root: it is logged and answered even when
                # the size could not be read before and after.
                if [[ -z "$before" || -z "$after" ]]; then
                    log_operation clean REMOVED /var/log/journal "journalctl --vacuum-time=2weeks"
                    skip_line "Journal logs older than 2 weeks · trimmed, size not known"
                    return 0
                fi
                log_operation clean REMOVED /var/log/journal "journalctl --vacuum-time=2weeks, $(bytes_to_human_kb "$before") before, $(bytes_to_human_kb "$after") after"
                if ((before > after)); then
                    report_line "Journal logs older than 2 weeks" "$((before - after))" 1
                    add_total "$((before - after))" 1
                else
                    skip_line "Journal logs older than 2 weeks · trimmed, no space freed"
                fi
            else
                CLEANING_TOOL=()
                log_operation clean FAILED /var/log/journal "journalctl --vacuum-time=2weeks"
                fail_line "Journal logs older than 2 weeks · journalctl --vacuum-time=2weeks failed"
            fi
        fi
    fi

    return 0
}

# apt's own answer to what autoclean would delete: "Del <pkg> <ver> [<size>]"
# per package file that can no longer be downloaded. Prints "<count> <kb>".
apt_autoclean_preview() {
    # apt prints sizes in powers of 1000 (300 kB is 300000 bytes).
    mole_c apt-get -s autoclean 2> /dev/null | LC_ALL=C awk '
        /^Del [^ ]+ [^ ]+ \[[0-9.,]+ ?[kKMGT]?B\]$/ {
            s = $NF; sub(/\]$/, "", s); v = $(NF - 1); sub(/^\[/, "", v); gsub(/,/, "", v)
            if (v ~ /B\]?$/) { s = v; v = v + 0; sub(/^[0-9.]+/, "", s) }
            u = toupper(substr(s, 1, 1)); m = 1
            if (u == "K") m = 1e3; else if (u == "M") m = 1e6; else if (u == "G") m = 1e9; else if (u == "T") m = 1e12
            n++; bytes += v * m
        }
        END { printf "%d %d\n", n, bytes / 1024 }'
}

# Debian and Ubuntu: apt-get autoclean deletes only the package files apt can
# no longer download, the counterpart of paccache -rk2; apt-get clean, which
# empties the cache, is never run. Skipped while apt or dpkg runs.
clean_apt_cache() {
    local label PORCELAIN_KEY
    label=$(apt_cache_label)
    mole_rule_not_chosen "$label" && return 0
    PORCELAIN_KEY="$label"
    check_begins "$label"
    if apt_cache_kept; then
        skip_line "$(whitelist_note "$label")"
        return 0
    fi
    local busy=0
    mole_apt_busy || busy=$?
    if [[ $busy -ne 1 ]]; then
        skip_line "$label · skipped while apt or dpkg is running"
        return 0
    fi
    # awk can emit a subtotal even if apt-get exits with an error.
    local count kb preview
    preview=$(apt_autoclean_preview) || return 0
    read -r count kb <<< "$preview" || return 0
    ((count > 0)) || return 0
    local note=" ${GRAY}(no longer downloadable)${NC}" freed_kb="$kb" state=0
    mole_snapshot_state "$APT_ARCHIVES_DIR" || state=$?
    if ((state == 0)); then
        note=" ${GRAY}(no longer downloadable, freed as snapshots rotate)${NC}"
        freed_kb=0
    fi
    if [[ "$DRY_RUN" == "true" ]]; then
        report_line "Package cache, old package files" "$kb" "$count" "$note"
        G_PATHS=("$kb"$'\t'"$APT_ARCHIVES_DIR")
        flush_paths "$label"
        add_total "$freed_kb" "$count"
    elif tool_begins "Package cache, old package files" "$APT_ARCHIVES_DIR" "apt-get autoclean" "$freed_kb" &&
        LC_ALL=C LANG=C sudo apt-get autoclean > /dev/null 2>&1 198>&-; then
        CLEANING_TOOL=()
        report_line "Package cache, old package files" "$kb" "$count" "$note"
        log_operation clean REMOVED "$APT_ARCHIVES_DIR" "apt-get autoclean, $count files"
        add_total "$freed_kb" "$count"
    else
        CLEANING_TOOL=()
        log_operation clean FAILED "$APT_ARCHIVES_DIR" "apt-get autoclean"
        fail_line "Package cache, old package files · apt-get autoclean failed" "$count" "$kb"
    fi
}

# Snap keeps the previous revision of each snap (refresh.retain, at least 2)
# so snap revert can roll back; Mole never removes them, it only says how much
# they take and the command, the same choice as keeping two versions in
# paccache. Sizes are the .snap files, which every user can stat.
report_snap_revisions() {
    mole_snapd_present || return 0
    local label="Snap previous revisions"
    mole_whitelisted "$label" "$SNAPD_SNAPS_DIR" && return 0
    check_begins "$label"
    local out line name rev notes bytes total=0 apps=0 first=""
    out=$(mole_c timeout 20 snap list --all 2> /dev/null) || return 0
    declare -A seen=()
    while IFS= read -r line; do
        read -r name _ rev _ _ notes <<< "$line"
        [[ "$name" == Name || -z "$rev" ]] && continue
        [[ ",$notes," == *",disabled,"* ]] || continue
        [[ "$name" =~ ^[a-z0-9][a-z0-9-]*$ && "$rev" =~ ^x?[0-9]+$ ]] || continue
        bytes=$(stat -c %s -- "$SNAPD_SNAPS_DIR/${name}_${rev}.snap" 2> /dev/null) || continue
        total=$((total + bytes))
        [[ -n "${seen[$name]:-}" ]] || apps=$((apps + 1))
        seen[$name]=1
        [[ -n "$first" ]] || first="$name --revision=$rev"
    done <<< "$out"
    ((total >= 1048576)) || return 0
    review_line "$label · $(colorize_human_size "$(bytes_to_human_kb "$((total / 1024))")"), $(mole_count_label "$apps" app) keep one for snap revert · ${GRAY}sudo snap remove $first${NC}"
}

# Prints the refusal behind an error line, or fails when the line is anything
# else. Only the text after the last ": " counts, since mktemp quotes the path.
_clean_write_refusal() {
    local message="${1##*: }" reason
    # uutils mktemp (Ubuntu 25.10 and later) words it "Permission denied (os
    # error 13) at path ...", while GNU ends the line with the reason itself.
    for reason in "Operation not permitted" "Permission denied" "Read-only file system"; do
        if [[ "$message" == "$reason" || "$1" == *": $reason (os error "* ]]; then
            printf '%s' "$reason"
            return 0
        fi
    done
    return 1
}

# Creates and removes one empty folder in $1. Prints the reason and succeeds only
# when the system refused the write.
_clean_write_check() {
    local output="" path=""
    if ! output=$(LC_ALL=C mktemp -d "$1/.vole-write-check.XXXXXX" 2>&1); then
        _clean_write_refusal "${output##*$'\n'}"
        return
    fi
    path="${output##*$'\n'}"
    if output=$(LC_ALL=C rmdir -- "$path" 2>&1); then
        return 1
    fi
    _clean_write_refusal "${output##*$'\n'}"
}

# A shell that may not write here, such as an agent's sandbox, has every delete
# denied, and a denied delete reads as nothing to clean: the run would end on
# "Cleanup complete" and exit 0 with nothing removed. Only an explicit refusal
# stops the run, and only when every checked folder refuses. Any other failure
# carries on, above all a full disk, which is what people run this for.
refuse_cleanup_without_write_access() {
    [[ "$DRY_RUN" == "true" ]] && return 0
    local target="" reason="" refused_target="" refused_reason=""
    for target in "$HOME/.cache" "$HOME/.local/share"; do
        [[ -d "$target" ]] || continue
        reason=$(_clean_write_check "$target") || return 0
        if [[ -z "$refused_target" ]]; then
            refused_target="$target"
            refused_reason="$reason"
        fi
    done
    [[ -n "$refused_target" ]] || return 0

    printf 'vole clean cannot remove files from this shell: writing to %s was refused (%s).\n' "$(mole_display_path "$refused_target")" "$refused_reason" >&2
    printf 'Nothing was removed.' >&2
    [[ "$refused_reason" == "Read-only file system" ]] || printf ' If this shell runs in a sandbox, run vole clean in your own terminal.' >&2
    printf '\n' >&2
    return 1
}

# The sections this run visits, in order, for a front end's progress. Told
# before anything else, so it never has to guess how much is left.
write_plan() {
    [[ -n "$MOLE_PORCELAIN_FD" ]] || return 0
    local section label rest last=""
    local -a plan=()
    while IFS='|' read -r section label rest; do
        rule_in_run "$section" "$label" || continue
        [[ "$section" == "$last" ]] || plan+=("$section")
        last="$section"
    done < <(clean_rules)
    mole_rule_not_chosen "Trash" || plan+=("Trash")
    unknown_caches_wanted && plan+=("Not cleaned")
    system_wanted && plan+=("System")
    mole_porcelain plan ${plan[@]+"${plan[@]}"}
}

# Stops the run when --skip or --only names no row: with a misspelled --skip,
# what the user wanted to keep would go. The desktop app passes the names of an
# earlier preview, and a rule may be gone since then, so it is only told.
check_named_rules() {
    local name label labels near bad=false
    ((${#SKIP_KEYS[@]} + ${#ONLY_KEYS[@]} > 0)) || return 0
    labels=$(clean_rules | cut -d '|' -f 2)
    for name in ${ONLY_KEYS[@]+"${ONLY_KEYS[@]}"}; do
        # A front end passes the names it was given, so it always means that one.
        [[ -n "$MOLE_PORCELAIN_FD" || $'\n'"$labels"$'\n' == *$'\n'"$name"$'\n'* ]] && ONLY_EXACT["x$name"]=1
    done
    for name in ${SKIP_KEYS[@]+"${SKIP_KEYS[@]}"} ${ONLY_KEYS[@]+"${ONLY_KEYS[@]}"}; do
        mole_rule_known "$name" "$labels" && continue
        near=""
        while IFS= read -r label; do
            [[ "${label,,}" == *"${name,,}"* || "${name,,}" == *"${label,,}"* ]] && near="$label" && break
        done < <(printf '%s\n' "$labels")
        printf 'Unknown rule: %s%s\n' "$name" "${near:+ (did you mean \"$near\"?)}" >&2
        bad=true
    done
    [[ "$bad" == false || -n "$MOLE_PORCELAIN_FD" ]] && return 0
    echo "Nothing was removed. vole clean --dry-run prints the names." >&2
    return 1
}

# Names the keep-list entries that keep nothing, so nobody relies on them.
report_unclear_whitelist() {
    local entry labels
    ((${#MOLE_WHITELIST[@]} > 0 && ${#ONLY_KEYS[@]} == 0)) || return 0
    for entry in ${MOLE_WHITELIST_UNCLEAR[@]+"${MOLE_WHITELIST_UNCLEAR[@]}"}; do
        skip_line "Keep list entry $entry · not understood, please check it"
    done
    labels=$(clean_rules | cut -d '|' -f 2)
    for entry in "${MOLE_WHITELIST[@]}"; do
        [[ "$entry" == */* || "$entry" == \~* || "$entry" == \$* ]] && continue
        [[ "$entry" == \"?*\" || "$entry" == \'?*\' ]] && entry="${entry:1:${#entry}-2}"
        mole_rule_known "$entry" "$labels" || skip_line "Keep list entry $entry · matches no rule on this computer"
    done
    return 0
}

main() {
    local initial_free started
    started=$(date +%s)
    initial_free=$(get_free_space_kb "$HOME")

    echo -e "${PURPLE_BOLD}Clean Your Linux${NC}"
    echo ""
    if [[ "$DRY_RUN" == "true" ]]; then
        echo -e "${YELLOW}Dry Run Mode${NC}, Preview only, no deletions"
    elif [[ -t 0 ]]; then
        echo -e "${GRAY}${ICON_WARNING} Use --dry-run to preview${NC}"
    fi
    if ! mole_whitelist_load; then
        echo "Cannot read $(mole_display_path "$MOLE_WHITELIST_FILE") as text; fix or remove it, then run vole clean again." >&2
        exit 1
    fi
    CLEAN_RULES=$(mole_clean_rules)
    check_named_rules || exit 1
    refuse_cleanup_without_write_access || exit 1
    if [[ "$DRY_RUN" != "true" ]]; then
        mole_run_lock clean || exit 1
        # Not across the password prompt: the process that keeps sudo fresh
        # would inherit the lock and hold it after this run.
        exec 198>&-
    fi
    write_plan
    [[ "$DRY_RUN" == "true" ]] && mole_porcelain scan-started "$started"
    report_unclear_whitelist
    prompt_for_system_clean
    [[ "$DRY_RUN" == "true" ]] || mole_run_lock clean || exit 1
    [[ "$DRY_RUN" == "true" ]] || CLEANING_STARTED=true

    clean_user_rules
    clean_trash
    report_unknown_caches
    clean_system

    local heading size what="" mode=real
    local -a details=()
    size=$(bytes_to_human_kb "$TOTAL_KB")
    ((TOTAL_ITEMS == 0)) || what=" · $(mole_count_label "$TOTAL_ITEMS" item)"
    if [[ "$DRY_RUN" == "true" ]]; then
        mode=dry
        heading="Dry run complete - no changes made"
        if ((TOTAL_KB > 0 || TOTAL_ITEMS > 0)); then
            details+=("Potential space: $(colorize_human_size "$size")$what")
        else
            details+=("No significant reclaimable space detected, system already clean.")
        fi
    else
        heading="Cleanup complete"
        if ((TOTAL_KB > 0 || TOTAL_ITEMS > 0)); then
            mole_forget_analyzer_sizes
            details+=("Removed: $(colorize_human_size "$size")$what")
        elif ((FAILED_ITEMS == 0)); then
            details+=("System was already clean; no additional space freed.")
        fi
        if ((FAILED_ITEMS > 0)); then
            heading="Cleanup finished, not everything could be removed"
            what=""
            ((FAILED_KB == 0)) || what=", $(bytes_to_human_kb "$FAILED_KB") left"
            details+=("${YELLOW}$(mole_count_label "$FAILED_ITEMS" item) could not be removed${NC}$what")
        fi
        local final_free note=""
        final_free=$(get_free_space_kb "$HOME")
        if ((final_free > initial_free)); then
            note=" (+$(bytes_to_human_kb $((final_free - initial_free))))"
        fi
        details+=("Free space: $(bytes_to_human_kb "$final_free")$note")
    fi
    mole_porcelain summary "$mode" "$TOTAL_KB" "$TOTAL_ITEMS" "$(get_free_space_kb "$HOME")" "$FAILED_ITEMS" "$FAILED_KB"
    print_summary_block "$heading" "${details[@]}"
    mole_sudo_end
}

# --list-rules. Also the rows that are not here now or are only reported: a
# name the keep list honours must not look like one nothing has. apt has a name
# of its own only beside paccache (apt_cache_label).
list_rules() {
    {
        mole_whitelist_labels
        if have_paccache && have_apt_cache; then printf '%s\n' "$(apt_cache_label)"; fi
        printf '%s\n' "Unused Flatpak runtimes" "Unused Flatpak runtimes (system)" "Snap previous revisions" \
            "${MOLE_RULES_WITH_FOLDER[@]}"
    } | awk '!seen[$0]++'
}

# Sourced by the bats tests for its functions; run directly otherwise.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    if [[ "$LIST_RULES" == "true" ]]; then
        list_rules
        exit 0
    fi
    if [[ "$WHITELIST_MODE" == "true" ]]; then
        source "$SCRIPT_DIR/lib/ui/menu_paginated.sh"
        manage_whitelist
        exit $?
    fi
    main
fi
