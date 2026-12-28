#!/bin/bash
# Mole CLI (Linux) - clean's whitelist: rules the user keeps.
#
# $XDG_CONFIG_HOME/vole/whitelist, one entry per line, # for comments:
#   a rule's label as clean prints it ("Chromium profile caches", "Trash"),
#   in any case, which is what `vole clean --whitelist` writes, or
#   a path or glob starting with / or ~ that keeps every rule whose folder is
#   that path, sits below it, or matches the glob, and inside a rule every
#   child that does or that holds such a path (Mole CLI (macOS)'s file takes
#   paths the same way, ~/.npm/_cacache/* included).
# Whitelisted rules are skipped and shown as such, in dry runs too.

MOLE_WHITELIST_FILE="$MOLE_CONFIG_HOME/vole/whitelist"
MOLE_WHITELIST=()
# Path entries with ~ expanded and the trailing / dropped, worked out once in
# mole_whitelist_load so the per-child checks run no subshell.
MOLE_WHITELIST_PATTERNS=()
# Entries that are no usable path; clean names them instead of letting the
# user believe they protect something.
MOLE_WHITELIST_UNCLEAR=()

# Load the file. Returns 1 when it exists but cannot be read, so a caller never
# cleans (or saves over) a whitelist it could not see. MOLE_WHITELIST keeps
# every line as the user wrote it; only the patterns are normalised.
mole_whitelist_load() {
    MOLE_WHITELIST=()
    MOLE_WHITELIST_PATTERNS=()
    MOLE_WHITELIST_UNCLEAR=()
    local line contents home_real
    local -a lines=()
    contents=$(mole_read_optional_config "$MOLE_WHITELIST_FILE") || return 1
    # Through a pipe, not a here-string: bash before 5.1 (and later versions
    # for a long text) writes a here-string to a temporary file, and on a full
    # disk the loop would see an empty list and clean what the user keeps.
    mapfile -t lines < <(printf '%s\n' "$contents") || return 1
    wait "$!" || return 1
    home_real=$(readlink -e -- "$HOME" 2> /dev/null) || home_real="$HOME"
    for line in ${lines[@]+"${lines[@]}"}; do
        line="${line%$'\r'}"
        line="${line#"${line%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        [[ -z "$line" || "$line" == \#* ]] && continue
        MOLE_WHITELIST+=("$line")
        _mole_whitelist_add_path "$line" "$home_real"
    done
    return 0
}

# Adds the patterns of one path entry; an entry that is a rule name adds none.
# Other spellings of the same folder must protect it too: "//", "/./", quotes,
# $HOME, a link, or the home's resolved path, which is what a file manager
# copies when the home is reached through a link.
_mole_whitelist_add_path() {
    local entry="$1" home_real="$2" path real plain tail
    path="$entry"
    if [[ ${#path} -gt 2 && ( "$path" == \"*\" || "$path" == \'*\' ) ]]; then
        path="${path:1:${#path}-2}"
    fi
    # shellcheck disable=SC2016  # The variable's name as the user typed it.
    case "$path" in
        \~ | \~/*) path="$HOME${path#\~}" ;;
        '$HOME' | '$HOME/'*) path="$HOME${path#\$HOME}" ;;
        '${HOME}' | '${HOME}/'*) path="$HOME${path#\$\{HOME\}}" ;;
        /*) ;;
        # ~user, another variable, a relative path: nothing here can match it.
        \~* | \$* | */*)
            MOLE_WHITELIST_UNCLEAR+=("$entry")
            return 0
            ;;
        *) return 0 ;;
    esac
    while [[ "$path" == *//* ]]; do path="${path//\/\//\/}"; done
    while [[ "$path" == */./* ]]; do path="${path//\/.\//\/}"; done
    path="${path%/.}"
    path="${path%/}"
    if [[ -z "$path" ]]; then
        MOLE_WHITELIST_UNCLEAR+=("$entry")
        return 0
    fi
    MOLE_WHITELIST_PATTERNS+=("$path")
    if [[ "$path" == "$home_real" || "$path" == "$home_real/"* ]]; then
        real="$HOME${path#"$home_real"}"
        [[ "$real" == "$path" ]] || MOLE_WHITELIST_PATTERNS+=("$real")
    fi
    # Links and ".." are followed, in a glob up to its first wildcard, whether
    # or not the folders exist (-m).
    tail=""
    if [[ "$path" == *[\*\?\[]* ]]; then
        plain="${path%%[\*\?\[]*}"
        plain="${plain%/*}"
        tail="${path#"$plain"}"
    else
        plain="$path"
    fi
    if [[ -n "$plain" ]]; then
        real=$(readlink -m -- "$plain" 2> /dev/null) || real="$plain"
        [[ "$real" == "$home_real" || "$real" == "$home_real/"* ]] && real="$HOME${real#"$home_real"}"
        [[ "$real" == "$plain" || -z "$real" || "$real" == / ]] || MOLE_WHITELIST_PATTERNS+=("$real$tail")
    fi
    if [[ -z "$tail" ]]; then
        # "~/.cache/ruff # keep": the file has no comments after an entry, but
        # a name may hold " #". Both readings are kept, and clean says so.
        if [[ "$path" == *[[:space:]]"#"* && ! -e "$path" && ! -L "$path" ]]; then
            plain="${path%%[[:space:]]"#"*}"
            plain="${plain%"${plain##*[![:space:]]}"}"
            plain="${plain%/}"
            [[ -z "$plain" ]] || MOLE_WHITELIST_PATTERNS+=("$plain")
            MOLE_WHITELIST_UNCLEAR+=("$entry")
        fi
    elif [[ "$tail" == */../* || "$tail" == */.. ]]; then
        MOLE_WHITELIST_UNCLEAR+=("$entry")
    fi
    return 0
}

# A glob that matches a directory protects its descendants just like a
# literal path. Require a slash before the suffix so data never covers
# database. Keep literal comparisons for names containing glob characters.
mole_whitelist_matches_path() {
    local path="$1" pattern="$2"
    # shellcheck disable=SC2053  # Both unquoted expansions are intentional globs.
    [[ "$path" == "$pattern" || "$path" == "$pattern/"* || "$path" == $pattern || "$path" == $pattern/* ]]
}

# Sets the variable named $1 to the name the whitelist, --skip, --only and a
# front end know a row by: the label, except that the sudo rows are printed
# with what they remove ("Journal logs older than 2 weeks").
mole_rule_key_into() {
    case "${2,,}" in
        "package cache (apt)"*) printf -v "$1" '%s' "Package cache (apt)" ;;
        "package cache"*) printf -v "$1" '%s' "Package cache" ;;
        "journal logs"*) printf -v "$1" '%s' "Journal logs" ;;
        *) printf -v "$1" '%s' "$2" ;;
    esac
}

# 0 when two names mean the same row. Upper and lower case are the same: a
# kept "trash" must never empty the Trash.
mole_same_rule() {
    local _key_a="" _key_b=""
    mole_rule_key_into _key_a "$1"
    mole_rule_key_into _key_b "$2"
    [[ "${_key_a,,}" == "${_key_b,,}" ]]
}

# Rows named on the command line, for one run (bin/clean.sh): --skip leaves a
# row alone; with any --only, every row it does not name is left alone.
SKIP_KEYS=()
ONLY_KEYS=()
# Names of ONLY_KEYS, as "x<name>", that mean only the row spelled exactly so
# (bin/clean.sh check_named_rules). Two Flatpak apps can differ in case alone.
declare -A ONLY_EXACT=()

mole_rule_skipped() {
    local name
    for name in ${SKIP_KEYS[@]+"${SKIP_KEYS[@]}"}; do
        mole_same_rule "$name" "$1" && return 0
    done
    return 1
}

mole_rule_not_chosen() {
    [[ ${#ONLY_KEYS[@]} -gt 0 ]] || return 1
    local name key="" want=""
    mole_rule_key_into key "$1"
    for name in "${ONLY_KEYS[@]}"; do
        if [[ -z "${ONLY_EXACT["x$name"]:-}" ]]; then
            mole_same_rule "$name" "$1" && return 1
        else
            mole_rule_key_into want "$name"
            [[ "$key" == "$want" ]] && return 1
        fi
    done
    return 0
}

# 0 when the rule (label, folder) stays in this run: not named by --only,
# named by --skip, or whitelisted. Every step that removes something asks this.
mole_whitelisted() {
    mole_rule_not_chosen "$1" && return 0
    mole_rule_kept "$@"
}

# The same without --only.
mole_rule_kept() {
    local label="$1" root="${2:-}" entry pattern
    mole_rule_skipped "$label" && return 0
    [[ ${#MOLE_WHITELIST[@]} -gt 0 ]] || return 1
    for entry in "${MOLE_WHITELIST[@]}"; do
        case "$entry" in
            \~ | \~/* | /*) ;;
            *)
                [[ "$entry" == \"?*\" || "$entry" == \'?*\' ]] && entry="${entry:1:${#entry}-2}"
                mole_same_rule "$entry" "$label" && return 0
                # The shaders were called "Lutris cache" too; a list saved
                # then still keeps them.
                [[ "$label" == "Lutris shader cache" && "${entry,,}" == "lutris cache" ]] && return 0
                ;;
        esac
    done
    [[ -n "$root" ]] || return 1
    for pattern in ${MOLE_WHITELIST_PATTERNS[@]+"${MOLE_WHITELIST_PATTERNS[@]}"}; do
        mole_whitelist_matches_path "$root" "$pattern" && return 0
    done
    return 1
}

# Sets MOLE_WHITELIST_NEAR to the patterns that can match something in the
# folder $1: the text before a pattern's first wildcard leads to the folder or
# into it. For a caller that asks mole_whitelist_keeps_child about each file.
MOLE_WHITELIST_NEAR=()
mole_whitelist_near() {
    local dir="$1/" pattern text
    MOLE_WHITELIST_NEAR=()
    for pattern in ${MOLE_WHITELIST_PATTERNS[@]+"${MOLE_WHITELIST_PATTERNS[@]}"}; do
        text="${pattern%%[\*\?\[\\]*}"
        # @(a|b), +(a) and !(a) are wildcards in [[ ]] too.
        text="${text%%[@+!]\(*}"
        [[ "$dir" == "$text"* || "$text" == "$dir"* ]] && MOLE_WHITELIST_NEAR+=("$pattern")
    done
    return 0
}

# 0 when one child a rule would remove must stay: it is whitelisted itself
# (path, below a path, or a glob such as Mole CLI (macOS)'s ~/.npm/_cacache/*),
# or a whitelisted path lies inside it, which keeps the whole child. "Inside"
# compares the child with the entry's leading segments, as many as the child
# has, as a glob: ~/.cache/*/keep keeps ~/.cache/foo whole.
mole_whitelist_keeps_child() {
    local child="$1" pattern prefix slashes cn pn
    [[ ${#MOLE_WHITELIST_PATTERNS[@]} -gt 0 ]] || return 1
    slashes="${child//[!\/]/}"
    cn=${#slashes}
    for pattern in "${MOLE_WHITELIST_PATTERNS[@]}"; do
        mole_whitelist_matches_path "$child" "$pattern" && return 0
        [[ "$pattern" == "$child/"* ]] && return 0
        slashes="${pattern//[!\/]/}"
        pn=${#slashes}
        ((pn > cn)) || continue
        prefix="$pattern"
        while ((pn > cn)); do
            prefix="${prefix%/*}"
            pn=$((pn - 1))
        done
        # shellcheck disable=SC2053  # The leading segments are a glob on purpose.
        [[ "$child" == $prefix ]] && return 0
    done
    return 1
}

# Labels the menu offers: every rule on this machine, once, then Trash and the
# rows of the System section (the have_* checks are bin/clean.sh's).
mole_whitelist_labels() {
    local section label root owners selector seen=$'\n'
    while IFS='|' read -r section label root owners selector; do
        [[ -n "$label" ]] || continue
        [[ "$seen" == *$'\n'"$label"$'\n'* ]] && continue
        seen+="$label"$'\n'
        printf '%s\n' "$label"
    done < <(mole_clean_rules)
    printf '%s\n' "Trash"
    # The rows outside the rule table, where this machine has them.
    have_user_flatpak && printf '%s\n' "Unused Flatpak runtimes"
    if have_paccache || have_apt_cache; then printf '%s\n' "Package cache"; fi
    have_journal && printf '%s\n' "Journal logs"
    return 0
}

# Labels lib/clean/rules.sh gives only while the app's folder exists.
# tests/clean.bats fails when one is missing here.
MOLE_RULES_WITH_FOLDER=(
    "Chromium profile caches" "Google Chrome profile caches" "Google Chrome Beta profile caches"
    "Google Chrome Dev profile caches" "Brave profile caches" "Brave Beta profile caches"
    "Brave Nightly profile caches" "Microsoft Edge profile caches" "Microsoft Edge Beta profile caches"
    "Microsoft Edge Dev profile caches" "Vivaldi profile caches"
    "VS Code cache" "Code - OSS cache" "VS Code Insiders cache" "VSCodium cache" "Cursor cache"
    "Obsidian cache" "Discord cache" "Slack cache" "Signal cache" "Typora cache" "Heroic cache"
    "Obsolete VS Code extensions" "Obsolete VS Code Insiders extensions" "Obsolete VSCodium extensions"
    "Obsolete Cursor extensions" "Thunderbird cache" "Telegram cache" "Steam shader cache"
    "Bazel repository cache" "RubyGems package cache" "JetBrains IDE logs"
)

# 0 when some row can have this name: a rule of this machine, a row outside
# the rule table, or the rule of an app this machine does not have (now), so a
# scheduled --skip outlives the app it names. $2 is the list of labels to look
# in, one per line.
mole_rule_known() {
    local name="$1" label labels
    # A Flatpak app's id always has a dot (mole_flatpak_cache_rules).
    [[ "${name,,}" =~ ^[a-z0-9][a-z0-9_-]*[.][a-z0-9._-]*\ cache$ || "${name,,}" =~ ^[a-z0-9][a-z0-9-]*\ snap\ cache$ ]] && return 0
    for label in "Trash" "Package cache" "Package cache (apt)" "Journal logs" "Unused Flatpak runtimes" \
        "Unused Flatpak runtimes (system)" "Snap previous revisions"; do
        mole_same_rule "$name" "$label" && return 0
    done
    # One comparison against the whole list, in one case.
    mole_rule_key_into name "$name"
    printf -v labels '%s\n' "" "$2" "${MOLE_RULES_WITH_FOLDER[@]}"
    [[ "${labels,,}" == *$'\n'"${name,,}"$'\n'* ]]
}

mole_whitelist_save() {
    local dir tmp
    dir=$(dirname -- "$MOLE_WHITELIST_FILE")
    mkdir -p -- "$dir" || return 1
    tmp=$(mktemp "$dir/.whitelist.XXXXXX") || return 1
    printf '%s\n' \
        "# Vole whitelist: rules listed here are never cleaned." \
        "# One rule label per line, or a path or glob starting with / or ~." \
        "$@" > "$tmp" || {
        rm -f -- "$tmp"
        return 1
    }
    mv -fT -- "$tmp" "$MOLE_WHITELIST_FILE" || {
        rm -f -- "$tmp"
        return 1
    }
}

manage_whitelist() {
    local display
    display=$(mole_display_path "$MOLE_WHITELIST_FILE")
    if ! mole_whitelist_load; then
        echo "Cannot read $display; fix or remove it first." >&2
        return 1
    fi
    if [[ ! -t 0 || ! -t 1 ]]; then
        echo "vole clean --whitelist needs a terminal. Edit $display instead." >&2
        return 1
    fi

    local -a labels=() custom=() selected_first=() rest=()
    local label entry known
    while IFS= read -r label; do labels+=("$label"); done < <(mole_whitelist_labels)
    # Entries that are not a label offered here (paths, rules for apps not
    # installed now) stay in the file as they are.
    for entry in "${MOLE_WHITELIST[@]}"; do
        known=false
        for label in "${labels[@]}"; do
            mole_same_rule "$entry" "$label" && known=true && break
        done
        [[ "$known" == false ]] && custom+=("$entry")
    done
    for label in "${labels[@]}"; do
        if mole_whitelisted "$label"; then
            selected_first+=("$label")
        else
            rest+=("$label")
        fi
    done
    local -a items=()
    [[ ${#selected_first[@]} -gt 0 ]] && items+=("${selected_first[@]}")
    [[ ${#rest[@]} -gt 0 ]] && items+=("${rest[@]}")
    if [[ ${#selected_first[@]} -gt 0 ]]; then
        local -a pre=()
        local i
        for ((i = 0; i < ${#selected_first[@]}; i++)); do pre+=("$i"); done
        local IFS=','
        export MOLE_PRESELECTED_INDICES="${pre[*]}"
        unset IFS
    else
        unset MOLE_PRESELECTED_INDICES
    fi

    MOLE_SELECTION_RESULT=""
    local rc=0
    _MOLE_MENU_KEEP_EMPTY=true paginated_multi_select "Whitelist, select what clean keeps
${GRAY}Edit: ${display}, a path added there is kept too${NC}" "${items[@]}" || rc=$?
    unset MOLE_PRESELECTED_INDICES
    if [[ $rc -ne 0 ]]; then
        echo -e "${GRAY}Cancelled, no changes saved${NC}"
        return 0
    fi

    local -a chosen=() indices=()
    local idx
    if [[ -n "$MOLE_SELECTION_RESULT" ]]; then
        IFS=',' read -ra indices <<< "$MOLE_SELECTION_RESULT"
        for idx in "${indices[@]}"; do
            [[ "$idx" =~ ^[0-9]+$ && $idx -lt ${#items[@]} ]] && chosen+=("${items[idx]}")
        done
    fi
    local -a all=()
    [[ ${#chosen[@]} -gt 0 ]] && all+=("${chosen[@]}")
    [[ ${#custom[@]} -gt 0 ]] && all+=("${custom[@]}")
    if ! mole_whitelist_save ${all[@]+"${all[@]}"}; then
        echo "Could not write $display" >&2
        return 1
    fi
    local summary="Keeping $(mole_count_label "${#chosen[@]}" rule)"
    [[ ${#custom[@]} -gt 0 ]] && summary+=" + $(mole_count_label "${#custom[@]}" "custom entry" "custom entries")"
    print_summary_block "Whitelist updated" "$summary" "Config: ${GRAY}${display}${NC}"
}
