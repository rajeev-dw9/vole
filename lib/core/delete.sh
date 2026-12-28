#!/bin/bash
# Mole CLI (Linux) - the two ways a path leaves:
#   mole_trash         user files, uninstall leftovers: freedesktop Trash via
#                      bin/trash-go (internal/xdgtrash), restorable.
#   mole_remove_cache  regenerable caches from Clean's allowlist: removed
#                      directly, since moving a cache to Trash frees nothing.
#   mole_remove_artifact  project build output purge picked: removed
#                      directly after its identity and scan root are checked
#                      again, since build output in the Trash frees nothing.
# All refuse protected locations, and none ever runs as root.

set -euo pipefail

if [[ -n "${MOLE_DELETE_LOADED:-}" ]]; then
    return 0
fi
readonly MOLE_DELETE_LOADED=1

# Paths that must never be removed or trashed, whatever a rule says.
mole_is_protected_path() {
    local path="$1"
    # Fail closed on empty, relative, redundant slashes, or "." / ".."
    # traversal components. Literal newlines in a child's filename stay
    # supported on Linux (tests/clean.bats exercises one under a cache root).
    [[ -n "$path" && "$path" == /* ]] || return 0
    case "$path" in
        *//* | */. | */./* | */.. | */../*) return 0 ;;
    esac
    # Strip trailing slashes before exact-root checks so "$HOME/.local/" or
    # "$MOLE_CONFIG_HOME/" can never slip past the rule for "$HOME/.local".
    while [[ "$path" == */ && "$path" != / ]]; do path="${path%/}"; done
    local home="${HOME%/}"
    case "$path" in
        "" | / | "$home") return 0 ;;
    esac
    # Fedora Atomic keeps homes in /var/home, inside a tree that is otherwise
    # the system's. Only paths below such a home pass this list; the home
    # itself, other homes and any other /var stay protected, and so does a
    # service account's home such as /var/lib/postgresql.
    [[ "$home" == /var/home/?* && "$path" == "$home/"* ]] || case "$path" in
        /bin | /bin/* | /boot | /boot/* | /dev | /dev/* | /etc | /etc/* | /lib | /lib/* | /lib64 | /lib64/* | \
            /proc | /proc/* | /root | /root/* | /run | /run/* | /sbin | /sbin/* | /sys | /sys/* | /usr | /usr/* | \
            /var | /var/* | /nix/store | /nix/store/* | /snap | /snap/*) return 0 ;;
    esac
    case "$path" in
        "$MOLE_TRASH_DIR" | "$MOLE_DATA_HOME" | "$MOLE_CONFIG_HOME" | "$MOLE_CACHE_HOME" | "$MOLE_STATE_HOME" | \
            "$home/.local" | "$home/.ssh" | "$home/.ssh/"* | "$home/.gnupg" | "$home/.gnupg/"* | \
            "$home/.aws" | "$home/.aws/"* | "$home/.kube" | "$home/.kube/config" | \
            "$home/.claude" | "$home/.claude/projects" | "$home/.claude/projects/"* | \
            "$home/.claude/file-history" | "$home/.claude/file-history/"* | "$home/.claude/history.jsonl" | \
            "$home/.claude/plans" | "$home/.claude/plans/"* | "$home/.claude/tasks" | "$home/.claude/tasks/"* | \
            "$home/.claude/plugins" | "$home/.claude/plugins/"* | "$home/.claude/skills" | "$home/.claude/skills/"* | \
            "$home/.codex" | "$home/.codex/sessions" | "$home/.codex/sessions/"* | \
            "$home/.codex/archived_sessions" | "$home/.codex/archived_sessions/"* | \
            "$home/.codex/auth.json" | "$home/.codex/history.jsonl" | \
            "$MOLE_DATA_HOME/keyrings" | "$MOLE_DATA_HOME/keyrings/"* | \
            "$MOLE_CACHE_HOME/doc" | "$MOLE_CACHE_HOME/doc/"* | \
            "$MOLE_DATA_HOME/applications" | "$MOLE_CONFIG_HOME/systemd" | "$MOLE_CONFIG_HOME/systemd/user" | \
            "$MOLE_CONFIG_HOME/autostart" | "$home/.var" | "$home/.var/app") return 0 ;;
    esac
    # Defense-in-depth: never delete Chromium extension stores or Service Worker
    # script/database stores (Mole for Windows a4f494af, Mole Mac PathGuard).
    case "$path" in
        *"/Service Worker/ScriptCache" | *"/Service Worker/ScriptCache/"* | \
            *"/Service Worker/Database" | *"/Service Worker/Database/"* | \
            *"/Local Extension Settings" | *"/Local Extension Settings/"* | \
            *"/Sync Extension Settings" | *"/Sync Extension Settings/"* | \
            *"/Managed Extension Settings" | *"/Managed Extension Settings/"* | \
            *"/Extension State" | *"/Extension State/"* | \
            *"/Extension Rules" | *"/Extension Rules/"* | \
            *"/Extension Scripts" | *"/Extension Scripts/"*) return 0 ;;
    esac
    return 1
}

# The path, its parents and the home must be plain: no symlinked component, so
# the rule's path is the path that gets removed. Must also be inside $HOME and
# owned by the user.
_MOLE_ITEM_PARENT=""
mole_path_is_plain_home_item() {
    local path="$1" resolved
    [[ "$path" == /* && "$path" != *"/../"* && "$path" != *"/./"* && "$path" != */.. && "$path" != */. ]] || return 1
    [[ "$path" == "$HOME/"* ]] || return 1
    [[ -e "$path" || -L "$path" ]] || return 1
    # $HOME itself may be a link (/home -> /var/home); below it nothing may be.
    # The parent is cut off without a fork where that equals dirname (no
    # trailing or doubled slash), and one readlink resolves both folders
    # unless a newline in either would split its output wrongly.
    local dir home_real both
    if [[ "$path" == */ || "$path" == *//* ]]; then
        dir=$(dirname -- "$path")
    else
        dir="${path%/*}"
        [[ -n "$dir" ]] || dir=/
    fi
    if [[ "$dir$HOME" == *$'\n'* ]]; then
        resolved=$(readlink -f -- "$dir" 2> /dev/null) || return 1
        home_real=$(readlink -f -- "$HOME" 2> /dev/null) || return 1
    else
        both=$(readlink -f -- "$dir" "$HOME" 2> /dev/null) || return 1
        [[ "$both" == *$'\n'* ]] || return 1
        resolved="${both%%$'\n'*}"
        home_real="${both#*$'\n'}"
    fi
    [[ "$resolved" == "$home_real${dir#"$HOME"}" ]] || return 1
    # The folder that was checked, by its physical name, for the sinks below.
    _MOLE_ITEM_PARENT="$resolved"
    if [[ -L "$path" ]]; then
        local owner_uid
        owner_uid=$(mole_c stat -c %u -- "$path" 2> /dev/null) || return 1
        [[ "$owner_uid" == "${_MOLE_UID:-$(id -u)}" ]] || return 1
    else
        [[ -O "$path" ]] || return 1
    fi
    mole_is_protected_path "$path" && return 1
    return 0
}

# Sets the variable named $1 to field $2 of trash-go's output with its escapes
# undone: \\, \n, \t and \r, left to right. Not printf %b, which would also
# expand the \x2d a systemd unit really has in its name.
_mole_trash_field() {
    local _s="$2" _acc=""
    while [[ "$_s" == *\\* ]]; do
        _acc+="${_s%%\\*}"
        _s="${_s#*\\}"
        case "$_s" in
            \\*) _acc+=\\ ;;
            n*) _acc+=$'\n' ;;
            t*) _acc+=$'\t' ;;
            r*) _acc+=$'\r' ;;
            *)
                _acc+=\\
                continue
                ;;
        esac
        _s="${_s:1}"
    done
    printf -v "$1" '%s' "$_acc$_s"
}

# Move paths to Trash. Prints nothing; returns 1 when any path failed and
# leaves the failure reasons in MOLE_TRASH_ERRORS.
MOLE_TRASH_ERRORS=()
MOLE_TRASH_MOVED=0
# What the helper was asked to move and is not in the log yet, in its order,
# and for which command: for an interrupt handler (mole_log_trash_interrupted).
_MOLE_TRASH_PENDING=()
_MOLE_TRASH_COMMAND=""
mole_log_trash_interrupted() {
    local path
    for path in ${_MOLE_TRASH_PENDING[@]+"${_MOLE_TRASH_PENDING[@]}"}; do
        [[ -e "$path" || -L "$path" ]] || log_operation "$_MOLE_TRASH_COMMAND" TRASHED "$path" "interrupted" || true
    done
    _MOLE_TRASH_PENDING=()
    return 0
}
mole_trash() {
    local command="$1"
    shift
    MOLE_TRASH_ERRORS=()
    MOLE_TRASH_MOVED=0
    local -a ok=()
    local path
    for path in "$@"; do
        if ! mole_path_is_plain_home_item "$path"; then
            MOLE_TRASH_ERRORS+=("$path: refused")
            log_operation "$command" SKIPPED "$path" "refused"
            continue
        fi
        ok+=("$path")
    done
    [[ ${#ok[@]} -gt 0 ]] || { [[ ${#MOLE_TRASH_ERRORS[@]} -eq 0 ]]; return; }
    if [[ "${DRY_RUN:-false}" == "true" ]]; then
        return 0
    fi
    local helper="$SCRIPT_DIR/bin/trash-go" status src rest
    if [[ ! -x "$helper" ]]; then
        MOLE_TRASH_ERRORS+=("Trash helper missing: $helper")
        return 1
    fi
    # Only an explicit "ok" line per path counts. A helper that cannot run
    # (wrong architecture, missing loader) prints something else or nothing,
    # and that must read as failure, never as a completed move.
    local output helper_rc=0 moved=0
    _MOLE_TRASH_COMMAND="$command"
    _MOLE_TRASH_PENDING=("${ok[@]}")
    output=$("$helper" -- "${ok[@]}" 2>&1) || helper_rc=$?
    while IFS=$'\t' read -r status src rest; do
        _mole_trash_field src "$src"
        case "$status" in
            ok)
                moved=$((moved + 1))
                log_operation "$command" TRASHED "$src"
                ;;
            error)
                MOLE_TRASH_ERRORS+=("$src: $rest")
                log_operation "$command" FAILED "$src" "$rest"
                ;;
            *) continue ;;
        esac
        _MOLE_TRASH_PENDING=("${_MOLE_TRASH_PENDING[@]:1}")
    done <<< "$output"
    _MOLE_TRASH_PENDING=()
    if ((moved + ${#MOLE_TRASH_ERRORS[@]} < ${#ok[@]})) || { ((helper_rc != 0)) && ((${#MOLE_TRASH_ERRORS[@]} == 0)); }; then
        MOLE_TRASH_ERRORS+=("Trash helper failed (exit $helper_rc): ${output%%$'\n'*}")
    fi
    MOLE_TRASH_MOVED=$moved
    [[ ${#MOLE_TRASH_ERRORS[@]} -eq 0 ]]
}

# 0 when root is a Flatpak or Snap app's whole cache folder, the app's own
# XDG cache home, which is one rule root.
mole_app_cache_root() {
    case "$1" in
        "$HOME/.var/app/"*/cache | "$HOME/snap/"*/.cache) return 0 ;;
    esac
    return 1
}

# How a name directly inside an app's cache folder is treated, the same way
# the native rules in lib/clean/rules.sh treat that name in ~/.cache:
#   keep    never a rule natively: Spotify's offline music, the model stores,
#           the browsers Playwright, Cypress and Puppeteer install, uv (only
#           uv cache prune may touch it), Wine (only its .msi downloads go)
#           and, without --gpu-shaders, the Mesa and NVIDIA shader caches
#   narrow  natively only some folders inside it are rule roots; the same
#           leaves (mole_app_cache_leaves) are the only ones that go
#   whole   reviewed: the native rule root is nested only because the tool
#           keeps its cache there (mozilla/firefox)
# Prints nothing and fails for a name no native rule narrows: the whole child
# goes. tests/clean.bats fails when a narrowed native rule has no entry here.
mole_app_cache_name_kind() {
    case "$1" in
        spotify | huggingface | lm-studio | ms-playwright | Cypress | puppeteer | uv | wine | coursier | pdm) echo keep ;;
        # Rejected as native rules: downloads no longer online, the search
        # index database, the learned input dictionary.
        winetricks | tracker3 | ibus) echo keep ;;
        # GPU shader caches go only with mo clean --gpu-shaders, as in ~/.cache.
        mesa_shader_cache | mesa_shader_cache_db | nvidia)
            [[ "${GPU_SHADERS:-false}" == true ]] && return 1
            echo keep
            ;;
        JetBrains | Google | lutris | deno | bazel | webkitgtk | thunderbird | pypoetry | node | go-build) echo narrow ;;
        mozilla) echo whole ;;
        *) return 1 ;;
    esac
}

# The rule roots inside a narrowed name, as globs relative to the app's cache
# folder, matching the native rules: JetBrains and Android Studio IDE logs only
# (LocalHistory lives beside them and is not recoverable), Lutris's installer
# downloads only (its shaders are opt-in GPU caches, its other folders hold
# sign-in tokens), Deno's import caches, Bazel's repository cache, WebKitGTK's
# HTTP and media caches, Thunderbird's cache2, Poetry's cache and artifacts
# (virtualenvs stay), Corepack. One glob per line.
mole_app_cache_leaves() {
    case "$1" in
        JetBrains) echo 'JetBrains/*/log' ;;
        Google) echo 'Google/AndroidStudio*/log' ;;
        lutris) echo 'lutris/installer' ;;
        deno) printf '%s\n' deno/deps deno/remote deno/gen deno/npm deno/registries ;;
        bazel) echo 'bazel/_bazel_*/cache/repos' ;;
        webkitgtk) printf '%s\n' webkitgtk/WebKitCache webkitgtk/MediaCache ;;
        thunderbird) echo 'thunderbird/*/cache2' ;;
        pypoetry) printf '%s\n' pypoetry/cache pypoetry/artifacts ;;
        node) echo 'node/corepack' ;;
        # Go's compiled objects, never the fuzz/ corpus beside them.
        go-build) echo 'go-build/[0-9a-f][0-9a-f]' ;;
    esac
}

# 0 when rel (a path relative to an app's cache folder) is something that
# folder's rule removes: a direct child whose name is not kept or narrowed, a
# direct child of a narrowed name's leaf, or (Google only) a folder under
# Google that is not Android Studio's.
mole_app_cache_path_ok() {
    local rel="$1" top kind leaf parent slashes want
    # "Google/" would read as a Google folder that is not Android Studio's.
    [[ -z "$rel" || "$rel" == /* || "$rel" == */ || "$rel" == *//* ]] && return 1
    top="${rel%%/*}"
    kind=$(mole_app_cache_name_kind "$top") || kind=""
    case "$kind" in
        keep) return 1 ;;
        "" | whole)
            [[ "$rel" != */* ]]
            return
            ;;
    esac
    [[ "$rel" == */* ]] || return 1
    if [[ "$top" == Google && "$rel" == Google/* && "${rel#Google/}" != */* ]]; then
        [[ "${rel#Google/}" != AndroidStudio* ]]
        return
    fi
    parent="${rel%/*}"
    slashes="${parent//[!\/]/}"
    while IFS= read -r leaf; do
        want="${leaf//[!\/]/}"
        # shellcheck disable=SC2053  # The leaf is a glob on purpose.
        [[ ${#want} -eq ${#slashes} && "$parent" == $leaf ]] && return 0
    done < <(mole_app_cache_leaves "$top")
    return 1
}

# 0 when mole_remove_cache would remove this child of an allowlisted root.
# Dry runs size exactly these, so a preview never counts what a real run
# refuses (another device, not the user's, below a symlink).
mole_cache_child_ok() {
    local path="$1" root="$2"
    [[ "$path" == "$root/"* ]] || return 1
    mole_path_is_plain_home_item "$path" || return 1
    # A Flatpak or Snap app's whole cache folder is a rule root, and inside it
    # the names native rules narrow or never clean keep that treatment.
    if mole_app_cache_root "$root"; then
        mole_app_cache_path_ok "${path#"$root/"}" || return 1
    fi
    # rm --one-file-system stays on the device of the path it is given, so a
    # child that is itself a mount point (sshfs, a bind mount) would lose its
    # contents. Only children on the cache root's own device are removed.
    local devs
    devs=$(stat -c %d -- "$root" "$path" 2> /dev/null) || return 1
    [[ "$devs" == *$'\n'* && "${devs%%$'\n'*}" == "${devs#*$'\n'}" ]] || return 1
    # A bind mount of a folder on the same filesystem keeps that device, at
    # the child or deeper, and rm would empty the bound folder: any mount
    # point at or below the child refuses it, one on the cache folder itself
    # does too (mole_mount_within), and so does a table that cannot be read.
    local mounted=0
    mole_mount_within "$path" cache || mounted=$?
    [[ $mounted -eq 1 ]]
}

# What a sink is removing right now, for a command's INT/TERM/HUP handler
# (mole_log_interrupted): one path, or the paths of one batch in the order rm
# got them.
MOLE_REMOVING=""
MOLE_REMOVING_BATCH=()

# Runs rm on names inside $1, the physical path of a folder that was just
# checked. rm works from inside that folder and only when it is still the one
# checked, so a folder swapped for a symlink after the check is refused
# instead of emptied through. 0 when all are gone, 1 when nothing was
# touched, 2 when rm left something behind.
# With retry as $2, a first failure gives the user's own folders inside the
# items the write permission rm needs (Go module trees and unpacked archives
# are read-only) and tries once more. Folders one by one, never chmod -R:
# that would also change files hard-linked outside. They are about to go.
_mole_rm_in() {
    local parent="$1" retry="$2" rc=0
    shift 2
    (
        cd -P -- "$parent" 2> /dev/null || exit 1
        [[ "$PWD" == "$parent" ]] || exit 1
        rm -rf --one-file-system -- "${@/#/./}" 2> /dev/null && exit 0
        [[ "$retry" == retry ]] || exit 2
        find -P "${@/#/./}" -xdev -type d -user "$(id -u)" ! -perm -u+rwx -exec chmod u+rwx {} \; 2> /dev/null
        rm -rf --one-file-system -- "${@/#/./}" 2> /dev/null || exit 2
    ) || rc=$?
    # A subshell a signal ended (128+n) had started rm.
    ((rc <= 1)) || rc=2
    return "$rc"
}

# For an interrupt handler: logs what the sink was removing when the signal
# came, so vole history shows it. What is gone is logged as removed, what is
# still there as failed (partly removed). The whole batch is looked at, since
# rm goes on past an item it cannot remove in full. Of those left only the
# first is named: rm did work on it, and may never have reached the others.
# MOLE_INTERRUPTED_PATH names that item, for a front end's record, and is
# empty when none was left.
MOLE_INTERRUPTED_PATH=""
mole_log_interrupted() {
    local command="$1" path
    local -a gone=()
    MOLE_INTERRUPTED_PATH=""
    for path in ${MOLE_REMOVING:+"$MOLE_REMOVING"} "${MOLE_REMOVING_BATCH[@]+"${MOLE_REMOVING_BATCH[@]}"}"; do
        if [[ ! -e "$path" && ! -L "$path" ]]; then
            gone+=("$path")
        elif [[ -z "$MOLE_INTERRUPTED_PATH" ]]; then
            MOLE_INTERRUPTED_PATH="$path"
        fi
    done
    [[ ${#gone[@]} -eq 0 ]] || log_operations "$command" REMOVED "interrupted" "${gone[@]}" || true
    [[ -z "$MOLE_INTERRUPTED_PATH" ]] || log_operation "$command" FAILED "$MOLE_INTERRUPTED_PATH" "interrupted" || true
    MOLE_REMOVING=""
    MOLE_REMOVING_BATCH=()
    return 0
}

# Remove one cache path directly. $2 is the allowlisted root it must sit under
# (the root itself is never removed). Stays on one filesystem. Returns 0 when
# removed, 1 when refused (nothing touched), 2 when something was left behind.
mole_remove_cache() {
    local path="$1" root="$2" command="${3:-clean}" detail="${4:-}" rc=0
    # The mount table is read fresh right before rm, never from a caller's
    # sizing snapshot (mole_mount_within).
    local _MOLE_MOUNT_SNAP_ROOT=""
    mole_cache_child_ok "$path" "$root" || return 1
    if [[ "${DRY_RUN:-false}" == "true" ]]; then
        return 0
    fi
    MOLE_REMOVING="$path"
    _mole_rm_in "$_MOLE_ITEM_PARENT" retry "${path##*/}" || rc=$?
    case "$rc" in
        0) log_operation "$command" REMOVED "$path" "$detail" ;;
        1) log_operation "$command" SKIPPED "$path" "refused" ;;
        # Partially removed (permission on a nested file): report what is left.
        *) log_operation "$command" FAILED "$path" "$detail" ;;
    esac
    MOLE_REMOVING=""
    return "$rc"
}

# mole_remove_cache for many items of one folder at once, with the same checks
# on each: mole_remove_cache_batch <root> <command> <detail> <path>...
# Every probe that starts a program (readlink, stat, the mount table, rm, the
# log) runs once per call instead of once per item, so callers pass chunks of
# 100 or so and the checks stay right before the rm. Fills MOLE_BATCH_RESULT
# with removed, refused or failed for each path, in order; returns 0 when all
# were removed (in a dry run: would be), 1 when not.
MOLE_BATCH_RESULT=()
mole_remove_cache_batch() {
    local root="$1" command="$2" detail="$3" path i rc=0 same=true
    shift 3
    local -a paths=("$@") names=() picked=() gone=()
    MOLE_BATCH_RESULT=()
    [[ ${#paths[@]} -gt 0 ]] || return 0
    local dir="${paths[0]%/*}"
    for path in "${paths[@]}"; do
        MOLE_BATCH_RESULT+=(refused)
        [[ "$path" == "$dir"/?* && "${path%/*}" == "$dir" ]] || same=false
    done

    # The folder and the home are resolved once for all: every item sits
    # directly in that folder.
    local _MOLE_MOUNT_SNAP_ROOT="" _MOLE_MOUNT_SNAP_PHYS="" _MOLE_MOUNT_SNAP_LIST=""
    local home_real="" app=false entry dev uid dir_dev="" me
    local -A st_dev=() st_uid=()
    if [[ "$same" == true ]]; then
        [[ "$dir" == "$root" || "$dir" == "$root/"* ]] || return 1
        [[ "$dir" == "$HOME/"* && "$dir" != *//* ]] || return 1
        home_real=$(readlink -e -- "$HOME" 2> /dev/null) || return 1
        mole_mount_snapshot "$dir" || return 1
        [[ "$_MOLE_MOUNT_SNAP_PHYS" == "$home_real${dir#"$HOME"}" ]] || return 1
        mole_app_cache_root "$root" && app=true
        me="${_MOLE_UID:-$(id -u)}"
        while IFS= read -r -d '' entry; do
            dev="${entry%%/*}"
            path="${entry#"$dev"}"
            uid="${dev#* }"
            st_dev[$path]="${dev%% *}"
            st_uid[$path]="${uid% }"
        done < <(stat --printf '%d %u %n\0' -- "$dir" "${paths[@]}" 2> /dev/null || true)
        dir_dev="${st_dev[$dir]:-}"
        [[ -n "$dir_dev" ]] || return 1
    fi
    for i in "${!paths[@]}"; do
        path="${paths[i]}"
        if [[ "$same" != true ]]; then
            mole_cache_child_ok "$path" "$root" || continue
        else
            [[ "${st_uid[$path]:-}" == "$me" && "${st_dev[$path]:-}" == "$dir_dev" ]] || continue
            mole_is_protected_path "$path" && continue
            if [[ "$app" == true ]]; then
                mole_app_cache_path_ok "${path#"$root/"}" || continue
            fi
            rc=0
            mole_mount_within "$path" || rc=$?
            [[ $rc -eq 1 ]] || continue
        fi
        picked+=("$i")
        names+=("${path##*/}")
    done
    if [[ "${DRY_RUN:-false}" == "true" ]]; then
        for i in "${picked[@]}"; do MOLE_BATCH_RESULT[i]=removed; done
        [[ ${#picked[@]} -eq ${#paths[@]} ]] || return 1
        return 0
    fi
    if [[ "$same" == true && ${#picked[@]} -gt 0 ]]; then
        MOLE_REMOVING_BATCH=()
        for i in "${picked[@]}"; do MOLE_REMOVING_BATCH+=("${paths[i]}"); done
        _mole_rm_in "$_MOLE_MOUNT_SNAP_PHYS" once "${names[@]}" || true
        for i in "${picked[@]}"; do
            path="${paths[i]}"
            [[ -e "$path" || -L "$path" ]] || gone+=("$path")
        done
        [[ ${#gone[@]} -eq 0 ]] || log_operations "$command" REMOVED "$detail" "${gone[@]}"
        MOLE_REMOVING_BATCH=()
    fi
    # What is still there takes the one-by-one path, with its own checks, its
    # retry and its own log row.
    for i in "${picked[@]}"; do
        path="${paths[i]}"
        if [[ "$same" != true || -e "$path" || -L "$path" ]]; then
            rc=0
            mole_remove_cache "$path" "$root" "$command" "$detail" || rc=$?
            case "$rc" in
                0) ;;
                1) continue ;;
                *)
                    MOLE_BATCH_RESULT[i]=failed
                    continue
                    ;;
            esac
        fi
        MOLE_BATCH_RESULT[i]=removed
    done
    for entry in "${MOLE_BATCH_RESULT[@]}"; do
        [[ "$entry" == removed ]] || return 1
    done
    return 0
}

# Remove one purge candidate. $2 is the physical scan root it was found under,
# $3 the device:inode it had when it was reviewed. The folder must still be
# that folder, below the root through real folders only, the user's, on its
# parent's filesystem (never a mount point), and not protected. The caller has
# already rechecked activity and authored content.
mole_artifact_path_ok() {
    local path="$1" root="$2" identity="$3" parent real_parent now dev parent_dev
    [[ "$path" == /* && "$root" == /* && "$root" != / ]] || return 1
    [[ "$path" != *"/../"* && "$path" != *"/./"* && "$path" != */.. && "$path" != */. ]] || return 1
    [[ "$path" == "$root/"* ]] || return 1
    [[ -d "$path" && ! -L "$path" && -O "$path" ]] || return 1
    parent="${path%/*}"
    real_parent=$(readlink -e -- "$parent" 2> /dev/null) || return 1
    [[ "$real_parent" == "$parent" ]] || return 1
    [[ "$(readlink -e -- "$root" 2> /dev/null)" == "$root" ]] || return 1
    now=$(stat -c '%d:%i' -- "$path" 2> /dev/null) || return 1
    [[ -n "$identity" && "$now" == "$identity" ]] || return 1
    dev="${now%%:*}"
    parent_dev=$(stat -c %d -- "$parent" 2> /dev/null) || return 1
    [[ "$dev" == "$parent_dev" ]] || return 1
    # Same device is not enough: a bind mount from the same filesystem, at
    # the folder or inside it, would be emptied through (mole_mount_within).
    local mounted=0
    mole_mount_within "$path" || mounted=$?
    [[ $mounted -eq 1 ]] || return 1
    # Below a home under /var (Fedora Atomic's /var/home) the protected list
    # is read on the home's logical spelling, as the scan did.
    local home_real check="$path"
    home_real=$(readlink -e -- "$HOME" 2> /dev/null) || home_real="$HOME"
    [[ "$path" == "$home_real/"* ]] && check="$HOME/${path#"$home_real"/}"
    mole_is_protected_path "$check" && return 1
    mole_is_protected_path "${check%/*}" && return 1
    return 0
}

# rm of one item of the folder $1, for a caller whose trap only sets
# MOLE_INTERRUPTED. Bash runs a trap when the command in front has ended, and a
# signal that comes while rm is being started never reaches it: the whole
# folder would still go. So rm runs behind `wait`, which a trap ends at once,
# and is told to stop until it is gone (a signal can also be lost in a shell
# that is just starting). Returns 0 when removed, 1 when rm left something, 3
# when nothing was touched.
_mole_rm_stoppable() {
    local parent="$1" name="$2" pid rc=130
    [[ "${MOLE_INTERRUPTED:-false}" == true ]] && return 3
    (
        cd -P -- "$parent" 2> /dev/null || exit 3
        [[ "$PWD" == "$parent" ]] || exit 3
        exec rm -rf --one-file-system -- "./$name" 2> /dev/null
    ) &
    pid=$!
    if [[ "${MOLE_INTERRUPTED:-false}" != true ]]; then
        rc=0
        wait "$pid" 2> /dev/null || rc=$?
    fi
    if ((rc >= 128)); then
        while kill -TERM "$pid" 2> /dev/null; do sleep 0.05; done
        # rm may have finished just before.
        rc=0
        wait "$pid" 2> /dev/null || rc=$?
    fi
    ((rc == 0 || rc == 3)) || rc=1
    return "$rc"
}

# Returns 0 when removed, 1 when refused (nothing touched), 2 when rm ran but
# left something behind. MOLE_REMOVING names the folder while rm runs, so an
# interrupt handler can log it (mole_log_interrupted). A handler that only sets
# MOLE_INTERRUPTED stops the removal: before rm that is a refusal.
mole_remove_artifact() {
    local path="$1" root="$2" identity="$3" detail="${4:-}" rc=0 left="partly removed" kept="refused"
    local parent="${path%/*}" name="${path##*/}" _MOLE_MOUNT_SNAP_ROOT=""
    if ! mole_artifact_path_ok "$path" "$root" "$identity"; then
        rc=3
    elif [[ "${DRY_RUN:-false}" == "true" ]]; then
        return 0
    else
        MOLE_REMOVING="$path"
        # mole_artifact_path_ok has just checked that the parent is physical.
        _mole_rm_stoppable "$parent" "$name" || rc=$?
        if ((rc == 1)) && [[ "${MOLE_INTERRUPTED:-false}" != true ]]; then
            # A folder without write permission keeps its content: once more.
            (
                cd -P -- "$parent" 2> /dev/null && [[ "$PWD" == "$parent" ]] || exit 0
                find -P "./$name" -xdev -type d -user "$(id -u)" ! -perm -u+rwx -exec chmod u+rwx {} \; 2> /dev/null
            ) || true
            rc=0
            _mole_rm_stoppable "$parent" "$name" || rc=1
        fi
    fi
    case "$rc" in
        0) log_operation purge REMOVED "$path" "$detail" ;;
        3)
            [[ "${MOLE_INTERRUPTED:-false}" == true ]] && kept="stopped before removal"
            log_operation purge SKIPPED "$path" "$kept"
            rc=1
            ;;
        # purge stops its loop itself, so this row also covers an interrupt.
        *)
            [[ "${MOLE_INTERRUPTED:-false}" == true ]] && left="interrupted"
            log_operation purge FAILED "$path" "$left"
            rc=2
            ;;
    esac
    MOLE_REMOVING=""
    return "$rc"
}
