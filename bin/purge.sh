#!/bin/bash
# Mole CLI (Linux) - purge: remove build output of projects you have not
# touched for a week (node_modules, target, build, .venv and the like). Each
# folder is rebuilt by its own tool; nothing goes to the Trash, since build
# output in the Trash frees nothing.

set -euo pipefail

SCRIPT_DIR="${SCRIPT_DIR:-$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)}"
source "$SCRIPT_DIR/lib/core/common.sh"
source "$SCRIPT_DIR/lib/ui/menu_paginated.sh"
source "$SCRIPT_DIR/lib/purge/scan.sh"

DRY_RUN=false
PATHS_MODE=false
ASSUME_YES=false
# --only-file: the folders a front end's review list had checked, one per line
# as <state><tab><path>, the state being what the list showed. It replaces the
# picker, not the scan: a listed path goes only when this run's own scan finds
# it and every check passes again, its age included unless the user picked it
# knowing it was recent. A bare path counts as reviewed "old".
ONLY_FILE=""
while [[ $# -gt 0 ]]; do
    arg="$1"
    shift
    case "$arg" in
        --dry-run | -n) DRY_RUN=true ;;
        --paths) PATHS_MODE=true ;;
        --yes | -y) ASSUME_YES=true ;;
        --debug) export MO_DEBUG=1 ;;
        --only-file)
            if [[ $# -eq 0 || -z "$1" ]]; then
                echo "--only-file needs a file that lists the folders to remove." >&2
                exit 1
            fi
            ONLY_FILE="$1"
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
            echo "Usage: vole purge [OPTIONS]"
            echo ""
            echo "Remove build output of your projects (node_modules, target, build, .venv"
            echo "and others). Folders changed in the last 7 days start unselected."
            echo ""
            echo "Options:"
            echo "  --dry-run, -n     Preview without making changes"
            echo "  --paths           Show and edit the folders purge scans"
            echo "  --yes, -y         Remove what is older than 7 days without asking (needed outside a terminal)"
            echo "  --only-file FILE  With --yes: remove only the scanned folders listed in FILE,"
            echo "                    one <state><tab><path> or plain path per line; a folder not"
            echo "                    listed as recent stays when it changed in the last 7 days"
            echo "  --porcelain FD    Also write machine-readable records to this open descriptor"
            echo "  --debug           Show detailed operation logs"
            echo "  -h, --help        Show this help message"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            echo "Use 'vole purge --help' for supported options." >&2
            exit 1
            ;;
    esac
done
export DRY_RUN

declare -A ONLY_PATHS=()
if [[ -n "$ONLY_FILE" ]]; then
    if [[ "$ASSUME_YES" != true || "$DRY_RUN" == true || "$PATHS_MODE" == true ]]; then
        echo "--only-file goes with --yes and nothing else: the list is the confirmation." >&2
        exit 1
    fi
    if [[ ! -f "$ONLY_FILE" || -L "$ONLY_FILE" || ! -O "$ONLY_FILE" || ! -r "$ONLY_FILE" ]]; then
        echo "Cannot use $ONLY_FILE: it must be a readable file of your own." >&2
        exit 1
    fi
    while IFS= read -r only_line || [[ -n "$only_line" ]]; do
        only_state=old
        if [[ "$only_line" != /* ]]; then
            only_state="${only_line%%$'\t'*}"
            only_line="${only_line#*$'\t'}"
        fi
        [[ "$only_line" == /* ]] && ONLY_PATHS["$only_line"]="$only_state"
    done < "$ONLY_FILE"
    unset only_line only_state
fi

# While folders are being removed an interrupt only asks the loop to stop:
# mole_remove_artifact ends its rm, and the loop then reports what became of
# the folder, writes the summary and leaves. Before that nothing has changed,
# so a real run says so and ends here.
PURGE_REMOVING=false
MOLE_INTERRUPTED=false
purge_interrupted() {
    MOLE_INTERRUPTED=true
    [[ "$PURGE_REMOVING" == true ]] && return 0
    stop_inline_spinner
    show_cursor
    [[ "$DRY_RUN" == true ]] || mole_porcelain summary real 0 0 0 "$(get_free_space_kb "$HOME")"
    echo ""
    exit 130
}
trap purge_interrupted INT TERM HUP

# One row per candidate.
declare -a P_PATH=() P_ROOT=() P_ID=() P_KB=() P_STATE=() P_MTIME=()
declare -A ROOT_SNAPSHOT=()
# Why this scan refused a folder it found, kept for the --only-file answers.
declare -A SCAN_REFUSED=()

age_label() {
    local mtime="${1:-0}" now days
    [[ "$mtime" =~ ^[0-9]+$ && "$mtime" -gt 0 ]] || {
        echo "unknown age"
        return
    }
    now=$(date +%s)
    days=$(((now - mtime) / 86400))
    ((days < 0)) && days=0
    if ((days < 7)); then
        echo "${days}d ago"
    elif ((days < 30)); then
        echo "$((days / 7))w ago"
    elif ((days < 365)); then
        echo "$((days / 30))mo ago"
    else
        echo "$((days / 365))y ago"
    fi
}

state_label() {
    case "$1" in
        old) age_label "$2" ;;
        recent) echo "changed this week" ;;
        busy) echo "in use" ;;
        *) echo "unknown age" ;;
    esac
}

# A path as text for a person: ~ for the home, control bytes spelled out, so a
# folder's name can neither move the cursor nor end the line. Print it with %s,
# never through echo -e, which would read the backslashes in it.
shown_path() { mole_escape_log_value "$(mole_display_path "$1")"; }

# One result row: color, icon, path, the rest of the line.
path_row() { printf '  %s%s%s %s%s\n' "$1" "$2" "$NC" "$(shown_path "$3")" "$4"; }

# A warning on the terminal and to the front end. $1 is already printable.
warn_row() {
    mole_porcelain warn "$1"
    printf '  %s%s%s %s\n' "$YELLOW" "$ICON_WARNING" "$NC" "$1"
}

warn_bad_lines() {
    local line
    for line in "${MOLE_PURGE_BAD_LINES[@]+"${MOLE_PURGE_BAD_LINES[@]}"}"; do
        warn_row "Skipped \"$(mole_escape_log_value "$line")\" in $(shown_path "$MOLE_PURGE_CONFIG_FILE"): not a folder path starting with / or ~/"
    done
}

show_paths() {
    local root roots_rc=0
    echo -e "${PURPLE_BOLD}Purge Paths${NC}"
    echo ""
    mole_purge_load_roots || roots_rc=$?
    # 3: only unusable lines. They are named below, and the editor still opens.
    if ((roots_rc != 0 && roots_rc != 3)); then
        echo "Cannot read $(mole_display_path "$MOLE_PURGE_CONFIG_FILE"); fix or remove it." >&2
        return 1
    fi
    local -a roots=("${MOLE_PURGE_ROOTS[@]+"${MOLE_PURGE_ROOTS[@]}"}")
    if [[ "$MOLE_PURGE_ROOTS_FROM_CONFIG" == true ]]; then
        echo -e "${GRAY}From $(mole_display_path "$MOLE_PURGE_CONFIG_FILE"):${NC}"
    else
        echo -e "${GRAY}Found automatically (add your own to $(mole_display_path "$MOLE_PURGE_CONFIG_FILE")):${NC}"
    fi
    if [[ ${#roots[@]} -eq 0 ]]; then
        echo -e "  ${GRAY}${ICON_EMPTY} No project folders found${NC}"
    fi
    for root in "${roots[@]}"; do
        path_row "$GREEN" "$ICON_SUCCESS" "$root" ""
    done
    warn_bad_lines
    # With a config the defaults are not scanned, so a default folder that
    # exists (an agent's worktrees folder a later version added) stays unknown
    # to the user: each one no listed folder equals or contains gets one quiet
    # line, as purge --paths does on macOS (tw93/Mole#2135).
    if [[ "$MOLE_PURGE_ROOTS_FROM_CONFIG" == true ]]; then
        local default_root default_real covered
        while IFS= read -r default_root; do
            default_real=$(readlink -e -- "$default_root" 2> /dev/null) || continue
            [[ -d "$default_real" ]] || continue
            covered=false
            for root in "${roots[@]+"${roots[@]}"}"; do
                if [[ "$default_real" == "$root" || "$default_real" == "${root%/}/"* ]]; then
                    covered=true
                    break
                fi
            done
            [[ "$covered" == true ]] || printf '  %s- %s, not in your config%s\n' "$GRAY" "$(shown_path "$default_real")" "$NC"
        done < <(mole_purge_default_roots)
    fi
    echo ""
    local editor="${VISUAL:-${EDITOR:-}}"
    if [[ ! -t 0 || ! -t 1 || -z "$editor" ]]; then
        echo "Edit $(mole_display_path "$MOLE_PURGE_CONFIG_FILE"): one folder per line, ~ allowed; an empty file uses the folders above."
        return 0
    fi
    if [[ ! -e "$MOLE_PURGE_CONFIG_FILE" ]]; then
        mkdir -p "${MOLE_PURGE_CONFIG_FILE%/*}"
        cat > "$MOLE_PURGE_CONFIG_FILE" << 'TEMPLATE'
# Folders vole purge scans for project build output, one per line (~ allowed).
# While no folder is listed, purge uses the folders it finds itself.
#
# ~/www
# ~/work/client-a
TEMPLATE
    fi
    echo -e "Opening in ${CYAN}${editor}${NC}..."
    # VISUAL and EDITOR may carry arguments ("code --wait").
    local -a cmd=()
    read -ra cmd <<< "$editor"
    "${cmd[@]}" "$MOLE_PURGE_CONFIG_FILE"
}

# Find candidates under every root and sort them by size, largest first.
scan() {
    local root path reason state id kb shown busy_rc=0 incomplete=() walk_failed=()
    local -a roots=()
    MOLE_PURGE_PROJECT_ACTIVITY=()
    SCAN_UNCHECKED=()
    mole_purge_load_roots || return $?
    roots=("${MOLE_PURGE_ROOTS[@]+"${MOLE_PURGE_ROOTS[@]}"}")
    SCAN_ROOTS=("${roots[@]+"${roots[@]}"}")
    [[ ${#roots[@]} -gt 0 ]] || return 0
    mole_purge_proc_snapshot || busy_rc=$?
    local -a found=() found_root=()
    for root in "${roots[@]}"; do
        start_inline_spinner "Scanning $(shown_path "$root")..."
        local rc=0 list
        list=$(mole_purge_walk "$root") || rc=$?
        if ((rc >= 128)); then
            stop_inline_spinner
            return "$rc"
        elif [[ $rc -eq 124 ]]; then
            incomplete+=("$root")
        elif [[ $rc -ne 0 ]]; then
            walk_failed+=("$root")
        fi
        # Never turn a partial walk into removal candidates. Other roots
        # still get their own independent walk.
        if [[ $rc -ne 0 ]]; then
            stop_inline_spinner
            continue
        fi
        while IFS= read -r path; do
            [[ -n "$path" ]] || continue
            found+=("$path")
            found_root+=("$root")
        done <<< "$list"
        stop_inline_spinner
    done
    SCAN_INCOMPLETE=("${incomplete[@]+"${incomplete[@]}"}")
    SCAN_WALK_FAILED=("${walk_failed[@]+"${walk_failed[@]}"}")
    local i n=${#found[@]}
    # Everything that will be looked at, so a front end can list it at once.
    ((n > 0)) && mole_porcelain plan "${found[@]}"
    for ((i = 0; i < n; i++)); do
        path="${found[i]}"
        mole_porcelain progress "$((i + 1))" "$n" "$path"
        # One spinner for the whole loop: stopping it waits for its redraw.
        if [[ -t 2 ]]; then
            shown="Checking $((i + 1))/$n $(shown_path "$path")..."
            update_inline_spinner_message "$shown" 2> /dev/null || start_inline_spinner "$shown"
        fi
        reason=$(mole_purge_refusal "$path") || reason=""
        if [[ "$reason" != ok ]]; then
            debug_log "purge keeps $path: $reason"
            [[ -n "$ONLY_FILE" ]] && SCAN_REFUSED["$path"]="${reason:-could not be checked}"
            [[ -z "$reason" || "$reason" == "could not be checked" ]] && SCAN_UNCHECKED+=("$path")
            continue
        fi
        id=$(mole_purge_identity "$path") || {
            SCAN_UNCHECKED+=("$path")
            continue
        }
        if [[ $busy_rc -ne 0 ]] || mole_purge_project_busy "${path%/*}" "${found_root[i]}"; then
            state=busy
        else
            mole_purge_activity_of "$path"
            state="$MOLE_PURGE_ACTIVITY"
        fi
        kb=$(mole_purge_size_kb "$path")
        mole_porcelain measured "$path" "$kb"
        P_PATH+=("$path")
        P_ROOT+=("${found_root[i]}")
        P_ID+=("$id")
        P_KB+=("$kb")
        P_STATE+=("$state")
        P_MTIME+=("$(stat -c %Y -- "$path" 2> /dev/null || echo 0)")
    done
    stop_inline_spinner
    for root in "${roots[@]}"; do
        local snap=0
        mole_snapshot_state "$root" || snap=$?
        [[ $snap -eq 0 ]] && ROOT_SNAPSHOT[$root]=1
    done
    return 0
}

row_text() {
    local i="$1" width=44 shown pad size name
    shown=$(shown_path "${P_PATH[i]%/*}")
    shown=$(truncate_by_display_width "$shown" "$width")
    pad=$((width - $(get_display_width "$shown")))
    ((pad < 0)) && pad=0
    size=$(bytes_to_human_kb "${P_KB[i]:-0}")
    [[ -n "${P_KB[i]}" ]] || size="?"
    # The table's cmake-build-* lets any text into the name.
    name=$(mole_escape_log_value "${P_PATH[i]##*/}")
    printf '%s%*s %9s | %-14s %s' "$shown" "$pad" "" "$size" "$name" "$(state_label "${P_STATE[i]}" "${P_MTIME[i]}")"
}

# Rows selected unless the user picks otherwise: old, measured or not.
default_on() { [[ "${P_STATE[$1]}" == old ]]; }

declare -a PICKED=()
choose() {
    local -a rows=() pre=() sizes=() names=()
    local i
    for i in "${!P_PATH[@]}"; do
        rows+=("$(row_text "$i")")
        default_on "$i" && pre+=("$i")
        sizes+=("${P_KB[i]:-0}")
        names+=("${P_PATH[i]}")
    done
    local MOLE_PRESELECTED_INDICES="" MOLE_MENU_META_SIZEKB MOLE_MENU_META_EPOCHS="" MOLE_MENU_FILTER_NAMES
    # No select-all key: a recent or busy row goes only when picked on its own.
    local MOLE_MENU_SORT_MODE=size MOLE_MENU_SORT_REVERSE=false _MOLE_MENU_SELECT_ALL=false
    [[ ${#pre[@]} -gt 0 ]] && MOLE_PRESELECTED_INDICES=$(IFS=,; printf '%s' "${pre[*]}")
    MOLE_MENU_META_SIZEKB=$(IFS=,; printf '%s' "${sizes[*]}")
    MOLE_MENU_FILTER_NAMES=$(printf '%s\n' "${names[@]}")
    drain_pending_input
    local rc=0
    paginated_multi_select "Select build output to remove" "${rows[@]}" || rc=$?
    [[ $rc -eq 0 ]] || return 1
    local -a picked=()
    IFS=',' read -ra picked <<< "${MOLE_SELECTION_RESULT:-}"
    for i in "${picked[@]}"; do
        [[ "$i" =~ ^[0-9]+$ && $i -lt ${#P_PATH[@]} ]] && PICKED+=("$i")
    done
    [[ ${#PICKED[@]} -gt 0 ]]
}

# Everything checked again right before the folder goes: what it is, who
# works in it, and (unless the user picked a recent row on purpose) its age.
# With --only-file the review was an earlier run's, so its state decides.
recheck() {
    local i="$1" reason state reviewed
    reviewed="${P_STATE[i]}"
    [[ -n "$ONLY_FILE" ]] && reviewed="${ONLY_PATHS["${P_PATH[i]}"]:-old}"
    reason=$(mole_purge_refusal "${P_PATH[i]}") || reason=""
    [[ "$reason" == ok ]] || {
        echo "${reason:-could not be checked}"
        return 1
    }
    if mole_purge_project_busy "${P_PATH[i]%/*}" "${P_ROOT[i]}"; then
        echo "in use"
        return 1
    fi
    if [[ "$reviewed" != recent ]]; then
        state=$(mole_purge_activity "${P_PATH[i]}")
        if [[ "$state" != old ]]; then
            echo "changed since the scan"
            return 1
        fi
    fi
    return 0
}

# Every path the front end listed gets an answer, also when this scan did not
# offer it: the reason it was refused for, or that the scan never came past it.
report_unmatched() {
    local path i reason
    local -A known=()
    for i in "${!P_PATH[@]}"; do known["${P_PATH[i]}"]="offered"; done
    for path in "${SCAN_UNCHECKED[@]+"${SCAN_UNCHECKED[@]}"}"; do known["$path"]="could not be checked"; done
    for path in "${!SCAN_REFUSED[@]}"; do known["$path"]="${SCAN_REFUSED["$path"]}"; done
    for path in "${!ONLY_PATHS[@]}"; do
        reason="${known["$path"]:-not found by this scan}"
        [[ "$reason" == offered ]] && continue
        path_row "$GRAY" "$ICON_EMPTY" "$path" " · kept, $reason"
        mole_porcelain kept "$path" "$reason"
        log_operation purge SKIPPED "$path" "$reason"
    done
}

main() {
    mole_refuse_root
    if [[ "$PATHS_MODE" == true ]]; then
        show_paths
        exit $?
    fi
    if [[ "$DRY_RUN" != true && "$ASSUME_YES" != true && ! (-t 0 && -t 1) ]]; then
        echo "vole purge asks which folders go, so it needs a terminal. Preview with --dry-run, or pass --yes to remove what is older than 7 days." >&2
        exit 1
    fi
    local initial_free mode=real
    [[ "$DRY_RUN" == true ]] && mode=dry
    # A person who picks in a list takes the lock when they have chosen.
    [[ "$DRY_RUN" == true || "$ASSUME_YES" != true ]] || mole_run_lock purge || exit 1
    initial_free=$(get_free_space_kb "$HOME")
    echo -e "${PURPLE_BOLD}Purge Project Build Output${NC}"
    echo ""
    [[ "$DRY_RUN" == true ]] && echo -e "${YELLOW}Dry Run Mode${NC}, Preview only, no deletions" && echo ""

    SCAN_ROOTS=()
    SCAN_INCOMPLETE=()
    SCAN_WALK_FAILED=()
    SCAN_UNCHECKED=()
    local scan_rc=0
    scan || scan_rc=$?
    if ((scan_rc >= 128)); then
        exit "$scan_rc"
    elif ((scan_rc == 3)); then
        warn_bad_lines
        echo "purge_paths has no usable folder: $(mole_escape_log_value "${MOLE_PURGE_BAD_LINES[0]}"). List folders as ~/name or /path, or remove $(shown_path "$MOLE_PURGE_CONFIG_FILE") to scan the folders purge finds itself." >&2
        exit 1
    elif ((scan_rc != 0)); then
        echo "Cannot read $(mole_display_path "$MOLE_PURGE_CONFIG_FILE"); fix or remove it, then run vole purge again." >&2
        exit 1
    fi
    warn_bad_lines
    if [[ ${#SCAN_ROOTS[@]} -eq 0 ]]; then
        echo -e "  ${GRAY}${ICON_EMPTY} No project folders found. Add yours with vole purge --paths${NC}"
        [[ -n "$ONLY_FILE" ]] && report_unmatched
        mole_porcelain summary "$mode" 0 0 0 "$(get_free_space_kb "$HOME")"
        exit 0
    fi
    local root
    for root in "${SCAN_INCOMPLETE[@]+"${SCAN_INCOMPLETE[@]}"}"; do
        warn_row "$(shown_path "$root") took too long to scan and was skipped"
    done
    for root in "${SCAN_WALK_FAILED[@]+"${SCAN_WALK_FAILED[@]}"}"; do
        warn_row "$(shown_path "$root") could not be scanned and was skipped"
    done
    local path unchecked=${#SCAN_UNCHECKED[@]}
    for path in "${SCAN_UNCHECKED[@]:0:5}"; do
        warn_row "$(shown_path "$path") could not be checked, so it was kept"
    done
    ((unchecked > 5)) && warn_row "$(mole_count_label "$((unchecked - 5))" "more folder") could not be checked, kept"
    if [[ ${#P_PATH[@]} -eq 0 ]]; then
        local scanned=$((${#SCAN_ROOTS[@]} - ${#SCAN_INCOMPLETE[@]} - ${#SCAN_WALK_FAILED[@]}))
        # The green tick is a clean answer: every folder read, nothing in doubt.
        if ((scanned == 0)); then
            echo -e "  ${GRAY}${ICON_EMPTY} No folder could be scanned${NC}"
        elif ((scanned < ${#SCAN_ROOTS[@]} || unchecked > 0)); then
            echo -e "  ${GRAY}${ICON_EMPTY} No other build output to remove in $(mole_count_label "$scanned" folder)${NC}"
        else
            echo -e "  ${GREEN}${ICON_SUCCESS}${NC} No build output to remove in $(mole_count_label "$scanned" folder)"
        fi
        [[ -n "$ONLY_FILE" ]] && report_unmatched
        mole_porcelain summary "$mode" 0 0 0 "$(get_free_space_kb "$HOME")"
        exit 0
    fi

    # Largest first, for the preview and for --yes.
    local -a order=()
    mapfile -t order < <(for i in "${!P_PATH[@]}"; do printf '%s\t%s\n' "${P_KB[i]:-0}" "$i"; done | sort -t$'\t' -k1,1nr | cut -f2)

    local i state
    for i in "${order[@]}"; do
        # A record flattens control characters, so a front end could never name
        # such a folder back: it is shown, not offered. An empty size means du
        # did not finish.
        state="${P_STATE[i]}"
        [[ "${P_PATH[i]}" == *[[:cntrl:]]* ]] && state=unlistable
        mole_porcelain artifact "${P_PATH[i]}" "${P_KB[i]}" "$state" "${P_MTIME[i]}"
    done
    if [[ -n "$ONLY_FILE" ]]; then
        report_unmatched
        for i in "${order[@]}"; do
            [[ -n "${ONLY_PATHS["${P_PATH[i]}"]:-}" ]] && PICKED+=("$i")
        done
    elif [[ "$DRY_RUN" == true || "$ASSUME_YES" == true ]]; then
        for i in "${order[@]}"; do
            default_on "$i" && PICKED+=("$i")
        done
    elif ! choose; then
        echo ""
        echo -e "  ${GRAY}${ICON_EMPTY} Nothing removed${NC}"
        exit 0
    fi

    if [[ "$DRY_RUN" == true ]]; then
        local kb=0 n=0 unknown=0
        for i in "${order[@]}"; do
            if default_on "$i"; then
                printf '  %s%s%s %s %s\n' "$YELLOW" "$ICON_DRY_RUN" "$NC" "$(row_text "$i")" "${YELLOW}dry${NC}"
                [[ -n "${P_KB[i]}" ]] && kb=$((kb + P_KB[i])) || unknown=$((unknown + 1))
                n=$((n + 1))
            else
                printf '  %s%s %s, kept unless picked%s\n' "$GRAY" "$ICON_EMPTY" "$(row_text "$i")" "$NC"
            fi
        done
        local line="Would free: $(colorize_human_size "$(bytes_to_human_kb "$kb")") · $(mole_count_label "$n" folder)"
        ((unknown > 0)) && line+=", $unknown not measured"
        mole_porcelain summary dry "$n" "$kb" 0 "$(get_free_space_kb "$HOME")"
        print_summary_block "Dry run complete - no changes made" "$line"
        exit 0
    fi

    if [[ "$ASSUME_YES" != true ]]; then
        local sel_kb=0
        for i in "${PICKED[@]}"; do sel_kb=$((sel_kb + ${P_KB[i]:-0})); done
        echo ""
        drain_pending_input
        if ! mole_confirm "Remove $(mole_count_label "${#PICKED[@]}" folder), $(bytes_to_human_kb "$sel_kb")"; then
            echo -e "  ${GRAY}${ICON_EMPTY} Nothing removed${NC}"
            exit 0
        fi
    fi
    if [[ ${#PICKED[@]} -eq 0 ]]; then
        if [[ -n "$ONLY_FILE" ]]; then
            echo -e "  ${GREEN}${ICON_SUCCESS}${NC} None of the listed folders is build output this scan found"
        else
            echo -e "  ${GREEN}${ICON_SUCCESS}${NC} Nothing older than 7 days to remove"
        fi
        mole_porcelain summary real 0 0 0 "$(get_free_space_kb "$HOME")"
        exit 0
    fi

    [[ "$ASSUME_YES" == true ]] || mole_run_lock purge || exit 1
    PURGE_REMOVING=true
    # An interrupt also ends whatever helper runs at that moment (a size, the
    # free space). That must not end this run before it has said what it did.
    set +e
    # A snapshot that fails leaves MOLE_PURGE_PROC_OK false: every project then
    # counts as in use and nothing goes.
    mole_purge_proc_snapshot || true
    # What the scan learned about each project may be stale by now.
    MOLE_PURGE_PROJECT_ACTIVITY=()
    local removed_kb=0 removed=0 rotate_kb=0 failed=0 reason size left freed
    for i in "${PICKED[@]}"; do
        [[ "$MOLE_INTERRUPTED" == true ]] && break
        size=$(bytes_to_human_kb "${P_KB[i]:-0}")
        if ! reason=$(recheck "$i"); then
            # A check the interrupt cut short is no verdict on the folder.
            [[ "$MOLE_INTERRUPTED" == true ]] && break
            mole_porcelain kept "${P_PATH[i]}" "$reason"
            log_operation purge SKIPPED "${P_PATH[i]}" "$reason"
            printf '  %s%s %s · kept, %s%s\n' "$GRAY" "$ICON_EMPTY" "$(shown_path "${P_PATH[i]}")" "$reason" "$NC"
            continue
        fi
        [[ "$MOLE_INTERRUPTED" == true ]] && break
        local rm_rc=0
        # Before it starts: after a crash this is the folder that may be half gone.
        mole_porcelain removing "${P_PATH[i]}"
        mole_remove_artifact "${P_PATH[i]}" "${P_ROOT[i]}" "${P_ID[i]}" "$size" || rm_rc=$?
        if ((rm_rc == 1)); then
            if [[ "$MOLE_INTERRUPTED" == true ]]; then
                mole_porcelain kept "${P_PATH[i]}" "stopped before removal"
                break
            fi
            mole_porcelain kept "${P_PATH[i]}" "changed before removal"
            printf '  %s%s %s · kept, changed before removal%s\n' "$GRAY" "$ICON_EMPTY" "$(shown_path "${P_PATH[i]}")" "$NC"
            continue
        fi
        if ((rm_rc == 0)); then
            removed=$((removed + 1))
            if [[ -n "${ROOT_SNAPSHOT[${P_ROOT[i]}]:-}" ]]; then
                rotate_kb=$((rotate_kb + ${P_KB[i]:-0}))
                mole_porcelain removed "${P_PATH[i]}" "${P_KB[i]:-0}" "freed as snapshots rotate"
                path_row "$GREEN" "$ICON_SUCCESS" "${P_PATH[i]}" " · $(colorize_human_size "$size") ${GRAY}(freed as snapshots rotate)${NC}"
            else
                removed_kb=$((removed_kb + ${P_KB[i]:-0}))
                mole_porcelain removed "${P_PATH[i]}" "${P_KB[i]:-0}" ""
                path_row "$GREEN" "$ICON_SUCCESS" "${P_PATH[i]}" " · $(colorize_human_size "$size")"
            fi
        else
            failed=$((failed + 1))
            left=$(mole_purge_size_kb "${P_PATH[i]}")
            freed=$((${P_KB[i]:-0} - ${left:-${P_KB[i]:-0}}))
            ((freed < 0)) && freed=0
            reason="could not be removed completely"
            [[ "$MOLE_INTERRUPTED" == true ]] && reason="interrupted, partly removed"
            mole_porcelain failed "${P_PATH[i]}" "$reason" "$freed"
            path_row "$YELLOW" "$ICON_ERROR" "${P_PATH[i]}" " · $reason"
        fi
    done

    local -a details=()
    ((removed + failed == 0)) || mole_forget_analyzer_sizes
    if ((removed > 0)); then
        details+=("Removed: $(colorize_human_size "$(bytes_to_human_kb "$removed_kb")") · $(mole_count_label "$removed" folder)")
    elif ((failed == 0)); then
        details+=("Nothing was removed.")
    fi
    ((rotate_kb > 0)) && details+=("$(bytes_to_human_kb "$rotate_kb") more returns as btrfs snapshots rotate")
    ((failed > 0)) && details+=("$(mole_count_label "$failed" folder) could not be removed completely; see vole history")
    local final_free note="" heading="Purge complete"
    final_free=$(get_free_space_kb "$HOME")
    # Empty or 0 when the interrupt ended the query: ask once more.
    ((${final_free:-0} > 0)) || final_free=$(get_free_space_kb "$HOME")
    final_free="${final_free:-0}"
    ((final_free > initial_free)) && note=" (+$(bytes_to_human_kb $((final_free - initial_free))))"
    details+=("Free space: $(bytes_to_human_kb "$final_free")$note")
    [[ "$MOLE_INTERRUPTED" == true ]] && heading="Purge stopped"
    mole_porcelain summary real "$removed" "$removed_kb" "$failed" "$final_free"
    print_summary_block "$heading" "${details[@]}"
    [[ "$MOLE_INTERRUPTED" == true ]] && exit 130
    ((failed == 0))
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main
fi
