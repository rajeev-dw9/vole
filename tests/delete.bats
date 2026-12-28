#!/usr/bin/env bats

load helpers

@test "a Trash move counts only when the helper says ok" {
    mkdir -p "$TEST_ROOT/fake/bin"
    printf '#!/bin/bash\necho garbage\n' > "$TEST_ROOT/fake/bin/trash-go"
    chmod +x "$TEST_ROOT/fake/bin/trash-go"
    echo x > "$HOME/file"
    mole_run core 'SCRIPT_DIR="'"$TEST_ROOT"'/fake"; rc=0; mole_trash test "$HOME/file" || rc=$?; echo "rc=$rc moved=$MOLE_TRASH_MOVED"'
    [[ "$output" == *"rc=1 moved=0"* ]]
}

@test "a helper that cannot run is a failure, not a move" {
    mkdir -p "$TEST_ROOT/fake/bin"
    printf 'not an executable format' > "$TEST_ROOT/fake/bin/trash-go"
    chmod +x "$TEST_ROOT/fake/bin/trash-go"
    echo x > "$HOME/file"
    mole_run core 'SCRIPT_DIR="'"$TEST_ROOT"'/fake"; rc=0; mole_trash test "$HOME/file" || rc=$?; echo "rc=$rc moved=$MOLE_TRASH_MOVED"'
    [[ "$output" == *"rc=1 moved=0"* ]]
    [ -f "$HOME/file" ]
}

@test "the real helper moves to the XDG Trash with a trashinfo" {
    [ -x "$REPO/bin/trash-go" ] || skip "bin/trash-go not built"
    echo x > "$HOME/file one"
    mole_run core 'mole_trash test "$HOME/file one"; echo "moved=$MOLE_TRASH_MOVED"'
    [ "$status" -eq 0 ]
    [[ "$output" == *"moved=1"* ]]
    [ ! -e "$HOME/file one" ]
    [ -f "$HOME/.local/share/Trash/files/file one" ]
    grep -q '^Path=.*/file%20one$' "$HOME/.local/share/Trash/info/file one.trashinfo"
}

@test "a path below a symlinked folder is refused" {
    mkdir -p "$TEST_ROOT/elsewhere"
    echo x > "$TEST_ROOT/elsewhere/file"
    ln -s "$TEST_ROOT/elsewhere" "$HOME/link"
    mole_run core 'rc=0; mole_trash test "$HOME/link/file" || rc=$?; echo "rc=$rc"'
    [[ "$output" == *"rc=1"* ]]
    [ -f "$TEST_ROOT/elsewhere/file" ]
}

@test "protected homes and XDG roots are refused" {
    mkdir -p "$HOME/.ssh" "$HOME/.config" "$HOME/.var/app"
    mole_run core '
        for p in "$HOME" "$HOME/.ssh" "$HOME/.config" "$HOME/.var/app" "$HOME/.local/share/Trash"; do
            mole_is_protected_path "$p" || { echo "not protected: $p"; exit 1; }
        done; echo ok'
    [ "$output" = "ok" ]
}

@test "a cache child on another device (a mount point) is never removed" {
    mkdir -p "$HOME/.cache/tool/mnt/inside" "$HOME/.cache/tool/plain"
    real_stat="$(command -v stat)"
    fake_command stat 'if [[ "${!#}" == */mnt ]]; then echo 99; else exec '"$real_stat"' "$@"; fi'
    mole_run core '
        rc=0; mole_remove_cache "$HOME/.cache/tool/mnt" "$HOME/.cache/tool" || rc=$?; echo "mnt=$rc"
        rc=0; mole_remove_cache "$HOME/.cache/tool/plain" "$HOME/.cache/tool" || rc=$?; echo "plain=$rc"'
    [[ "$output" == *"mnt=1"* ]]
    [[ "$output" == *"plain=0"* ]]
    [ -d "$HOME/.cache/tool/mnt/inside" ]
    [ ! -e "$HOME/.cache/tool/plain" ]
}

# One mountinfo row with $1 as its mount point, escaped as the kernel writes it.
mount_row() {
    local mp="$1"
    mp=${mp//\\/\\134}
    mp=${mp// /\\040}
    printf '41 1 259:2 /victim %s rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw\n' "$mp"
}

@test "a cache child holding a bind mount from the same filesystem is never removed or counted" {
    local tool="$HOME/.cache/tool" phys
    mkdir -p "$tool/deep/a/sub" "$tool/at" "$tool/sub" "$tool/deep2" "$tool/my cache/x" "$tool/plain"
    phys="$(readlink -f -- "$tool")"
    {
        mount_row /
        mount_row "$phys/deep/a/sub"
        mount_row "$phys/at"
        mount_row "$phys/my cache/x"
        mount_row "/elsewhere/sub"
    } > "$TEST_ROOT/mountinfo"
    mole_run core '_MOLE_MOUNTINFO="'"$TEST_ROOT"'/mountinfo"
        for c in deep at sub deep2 "my cache" plain; do
            mole_cache_child_ok "'"$tool"'/$c" "'"$tool"'" && ok=yes || ok=no
            rc=0; mole_remove_cache "'"$tool"'/$c" "'"$tool"'" || rc=$?
            echo "$c ok=$ok rc=$rc"
        done'
    [ "$status" -eq 0 ]
    # A mount deep inside, at the child itself, or in a name with a space.
    [[ "$output" == *"deep ok=no rc=1"* ]]
    [[ "$output" == *"at ok=no rc=1"* ]]
    [[ "$output" == *"my cache ok=no rc=1"* ]]
    [ -d "$tool/deep/a/sub" ] && [ -d "$tool/at" ] && [ -d "$tool/my cache/x" ]
    # Same last name as a mount elsewhere, or a name that only starts the same.
    [[ "$output" == *"sub ok=yes rc=0"* ]]
    [[ "$output" == *"deep2 ok=yes rc=0"* ]]
    [[ "$output" == *"plain ok=yes rc=0"* ]]
    [ ! -e "$tool/sub" ] && [ ! -e "$tool/deep2" ] && [ ! -e "$tool/plain" ]
}

@test "an unreadable mount table refuses every cache child" {
    mkdir -p "$HOME/.cache/tool/plain"
    mole_run core '_MOLE_MOUNTINFO="'"$TEST_ROOT"'/no-such-mountinfo"
        rc=0; mole_remove_cache "$HOME/.cache/tool/plain" "$HOME/.cache/tool" || rc=$?; echo "rc=$rc"'
    [ "$output" = "rc=1" ]
    [ -d "$HOME/.cache/tool/plain" ]
}

@test "mount paths escape a backslash byte by byte, even in a multibyte locale" {
    # In GBK, 0x5C can be the second byte of a character; the kernel still
    # writes it as \134, so a locale-aware replace would miss the mount.
    mkdir -p "$TEST_ROOT/loc"
    localedef -i zh_CN -f GBK "$TEST_ROOT/loc/zh_CN.GBK" > /dev/null 2>&1 || skip "cannot build a GBK locale here"
    export LOCPATH="$TEST_ROOT/loc"
    mole_run core 'LC_ALL=zh_CN.GBK; s=$'"'"'\xb5\x5c'"'"'; echo "chars=${#s}"
        v=""; _mole_escape_mount v $'"'"'/x/\xb5\x5cy'"'"'; printf "%s\n" "$v"'
    [ "$status" -eq 0 ]
    [ "${lines[0]}" = "chars=1" ] || skip "GBK locale did not load"
    [ "${lines[1]}" = $'/x/\xb5\\134y' ]
}

@test "removal reads the mount table again, whatever snapshot the sizing pass held" {
    local tool="$HOME/.cache/tool" phys
    mkdir -p "$tool/bound/sub" "$tool/plain"
    phys="$(readlink -f -- "$tool")"
    { mount_row /; mount_row "$phys/bound/sub"; } > "$TEST_ROOT/mountinfo"
    mount_row / > "$TEST_ROOT/stale"
    mole_run core '_MOLE_MOUNTINFO="'"$TEST_ROOT"'/stale"
        mole_mount_snapshot "'"$tool"'" || echo snapshot-failed
        _MOLE_MOUNTINFO="'"$TEST_ROOT"'/mountinfo"
        mole_cache_child_ok "'"$tool"'/bound" "'"$tool"'" && echo sized=yes || echo sized=no
        rc=0; mole_remove_cache "'"$tool"'/bound" "'"$tool"'" || rc=$?; echo "removed-rc=$rc"'
    [[ "$output" == *"sized=yes"* ]]
    [[ "$output" == *"removed-rc=1"* ]]
    [ -d "$tool/bound/sub" ]
}

@test "a clean rule's dry run leaves a child holding a bind mount out of its count" {
    local tool="$HOME/.cache/tool" phys
    mkdir -p "$tool/bound/sub" "$tool/plain"
    head -c 65536 /dev/zero > "$tool/bound/sub/blob"
    head -c 65536 /dev/zero > "$tool/plain/blob"
    phys="$(readlink -f -- "$tool")"
    { mount_row /; mount_row "$phys/bound/sub"; } > "$TEST_ROOT/mountinfo"
    mole_run clean '_MOLE_MOUNTINFO="'"$TEST_ROOT"'/mountinfo"; DRY_RUN=true
        group_begin Tool; clean_rule_collect "Tool cache" "'"$tool"'" ""; echo "count=$G_COUNT"'
    [ "$status" -eq 0 ]
    [[ "$output" == *"count=1"* ]]
}

@test "a real same-filesystem bind mount inside a cache child keeps the bound folder's files" {
    command -v unshare > /dev/null 2>&1 || skip "unshare not installed"
    unshare -rm true 2> /dev/null || skip "unprivileged user and mount namespaces are not available"
    mkdir -p "$HOME/victim" "$HOME/.cache/tool/child/sub" "$TEST_ROOT/state"
    echo keep > "$HOME/victim/precious"
    echo junk > "$HOME/.cache/tool/child/junk"
    cat > "$TEST_ROOT/inside.sh" << 'EOF'
SCRIPT_DIR="$MOLE_TEST_REPO"
source "$MOLE_TEST_REPO/lib/core/common.sh"
rc=0; mole_remove_cache "$HOME/.cache/tool/child" "$HOME/.cache/tool" || rc=$?; echo "rc=$rc"
EOF
    # Mounting needs the namespace's root; Mole refuses root, so the removal
    # runs in a nested namespace mapped back to the test user's own uid.
    run env XDG_STATE_HOME="$TEST_ROOT/state" unshare -rm bash -c '
        mount --bind "$HOME/victim" "$HOME/.cache/tool/child/sub" || exit 90
        exec unshare -U --map-user='"$(id -u)"' --map-group='"$(id -g)"' bash "'"$TEST_ROOT"'/inside.sh"'
    [ "$status" -ne 90 ] || skip "bind mount not permitted here"
    [ "$status" -eq 0 ]
    [ "$output" = "rc=1" ]
    [ -f "$HOME/victim/precious" ]
    [ -f "$HOME/.cache/tool/child/junk" ]
}

@test "mole_ascii_lowercase lowers ASCII only, under any locale, and runs no program" {
    mole_run core 'PATH=/nonexistent; LC_ALL=C.UTF-8; v=""; mole_ascii_lowercase v "ÄbC Org.Gnome-X"; printf "[%s]\n" "$v"
        mole_ascii_lowercase v "$(printf "ABC\n\n")"; printf "[%s]\n" "$v"
        mole_ascii_lowercase v ""; printf "[%s]\n" "$v"
        s="Ä"; echo "chars=${#s}"'
    [ "$status" -eq 0 ]
    # The caller's locale is back once the function returns.
    [ "${lines[3]}" = "chars=1" ]
    [ "${lines[0]}" = "[Äbc org.gnome-x]" ]
    [ "${lines[1]}" = "[abc]" ]
    [ "${lines[2]}" = "[]" ]
}

@test "mole_display_path abbreviates HOME only at a path boundary and ignores empty HOME" {
    mole_run core '
        HOME=/home/test
        printf "%s|" "$(mole_display_path /home/test)" "$(mole_display_path /home/test/a)" \
            "$(mole_display_path /home/tester/a)" "$(mole_display_path /opt/home/test)"
        HOME=/home/test/
        printf "%s|" "$(mole_display_path /home/test)" "$(mole_display_path /home/test/a)"
        HOME=""
        printf "%s|" "$(mole_display_path /etc/hosts)" "$(mole_display_path "")"
        HOME=/
        printf "%s|" "$(mole_display_path /etc/hosts)"
    '
    [ "$status" -eq 0 ]
    [ "$output" = '~|~/a|/home/tester/a|/opt/home/test|~|~/a|/etc/hosts||/etc/hosts|' ]
}

@test "bytes_to_human steps up a unit when rounding reaches 1000 of the smaller one" {
    mole_run core '
        for b in 999499 999500 999999 999949999 999950000 999999999 1000000000; do
            printf "%s|" "$(bytes_to_human "$b")"
        done
    '
    [ "$status" -eq 0 ]
    [ "$output" = '999KB|1.0MB|1.0MB|999.9MB|1.00GB|1.00GB|1.00GB|' ]
}

@test "mole_app_cache_path_ok keeps Coursier and PDM caches out of app cache sweeps" {
    mole_run core '
        for rel in coursier coursier/v1 pdm pdm/packages pdm/plugins; do
            mole_app_cache_path_ok "$rel" && { echo "accepted:$rel"; exit 1; }
        done
        echo ok
    '
    [ "$status" -eq 0 ]
    [ "$output" = "ok" ]
}

@test "mole_is_protected_path blocks Chromium extension stores and Service Worker script/database dirs" {
    mole_run core '
        for p in \
            "$HOME/.config/google-chrome/Default/Service Worker/ScriptCache" \
            "$HOME/.config/google-chrome/Default/Service Worker/Database/000003.log" \
            "$HOME/.config/google-chrome/Default/Local Extension Settings/ext1" \
            "$HOME/.config/google-chrome/Default/Sync Extension Settings" \
            "$HOME/.config/google-chrome/Default/Managed Extension Settings" \
            "$HOME/.config/google-chrome/Default/Extension State/x" \
            "$HOME/.config/google-chrome/Default/Extension Rules" \
            "$HOME/.config/google-chrome/Default/Extension Scripts"; do
            mole_is_protected_path "$p" || { echo "unprotected:$p"; exit 1; }
        done
        echo ok
    '
    [ "$status" -eq 0 ]
    [ "$output" = "ok" ]
}

@test "mole_is_protected_path property matrix blocks trailing slashes, traversal, and AI/cloud stores" {
    mole_run core '
        for p in \
            "" \
            "relative/path" \
            "/" \
            "//etc/passwd" \
            "/etc/." \
            "/etc/../etc/shadow" \
            "$HOME/" \
            "$HOME/.local/" \
            "$HOME/.var/" \
            "$HOME/.var/app/" \
            "$MOLE_CONFIG_HOME/" \
            "$MOLE_DATA_HOME/" \
            "$MOLE_CACHE_HOME/" \
            "$MOLE_STATE_HOME/" \
            "$MOLE_TRASH_DIR/" \
            "$HOME/.aws" \
            "$HOME/.aws/credentials" \
            "$HOME/.kube" \
            "$HOME/.kube/config" \
            "$HOME/.claude" \
            "$HOME/.claude/skills/my-skill" \
            "$HOME/.claude/plans/p.md" \
            "$HOME/.claude/projects/proj" \
            "$HOME/.codex" \
            "$HOME/.codex/sessions/s1" \
            "$HOME/.codex/auth.json"; do
            mole_is_protected_path "$p" || { echo "unprotected:$p"; exit 1; }
        done
        # Cleanable paths that stay outside protected stores.
        for okp in \
            "$HOME/.kube/cache/discovery" \
            "$HOME/.kube/cache/http" \
            "$HOME/.claude/worktrees/wt1" \
            "$HOME/.codex/worktrees/wt1" \
            "$HOME/.cache/chromium/Cache"; do
            mole_is_protected_path "$okp" && { echo "overprotected:$okp"; exit 1; }
        done
        echo ok
    '
    [ "$status" -eq 0 ]
    [ "$output" = "ok" ]
}

@test "protected folders never reach the Trash, and a cache sink refuses protected names too" {
    [ -x "$REPO/bin/trash-go" ] || skip "bin/trash-go not built"
    local store="$HOME/.config/google-chrome/Default/Service Worker"
    mkdir -p "$HOME/.ssh" "$HOME/.gnupg" "$store/Database" "$store/CacheStorage"
    echo k > "$HOME/.ssh/id"; echo k > "$HOME/.gnupg/key"; echo d > "$store/Database/log"
    mole_run core '
        for p in "$HOME/.ssh" "$HOME/.gnupg" "$HOME/.ssh/id"; do
            rc=0; mole_trash uninstall "$p" || rc=$?; echo "rc=$rc moved=$MOLE_TRASH_MOVED"
        done
        root="$HOME/.config/google-chrome/Default/Service Worker"
        rc=0; mole_remove_cache "$root/Database" "$root" || rc=$?; echo "db=$rc"
        rc=0; mole_remove_cache_batch "$root" clean "" "$root/Database" "$root/CacheStorage" || rc=$?
        echo "batch=$rc ${MOLE_BATCH_RESULT[*]}"'
    [ "$(grep -c '^rc=1 moved=0$' <<< "$output")" -eq 3 ]
    [[ "$output" == *"db=1"* ]]
    [[ "$output" == *"batch=1 refused removed"* ]]
    [ -f "$HOME/.ssh/id" ] && [ -f "$HOME/.gnupg/key" ] && [ -f "$store/Database/log" ]
    [ ! -e "$store/CacheStorage" ]
}

@test "a home in /var/home is a home; the rest of /var stays protected" {
    mole_run core '
        HOME=/var/home/u
        for p in /var/home/u /var/home/u/.ssh /var/home/u/.ssh/k /var/home/u/.local /var/home /var/home/other/x /var/home/uu/x /var/lib/x /usr/x; do
            mole_is_protected_path "$p" || echo "unprotected:$p"
        done
        for p in /var/home/u/.cache/pip /var/home/u/www/app/node_modules /var/home/u/.config/app; do
            mole_is_protected_path "$p" && echo "overprotected:$p"
        done
        for HOME in /var/lib/postgresql /var/home /; do
            mole_is_protected_path /var/lib/postgresql/.cache/x || echo "unprotected under HOME=$HOME"
        done
        echo done'
    [ "$output" = "done" ]
}

@test "clean, a Trash move and purge work in a home under /var/home" {
    [ -x "$REPO/bin/trash-go" ] || skip "bin/trash-go not built"
    command -v unshare > /dev/null 2>&1 || skip "unshare not installed"
    unshare -rm true 2> /dev/null || skip "unprivileged user and mount namespaces are not available"
    cat > "$TEST_ROOT/inside.sh" << 'EOF'
set -e
export HOME=/var/home/u
mkdir -p "$HOME/.cache/thumbnails/a" "$HOME/.config/app" "$HOME/www/app/node_modules/x"
head -c 65536 /dev/zero > "$HOME/.cache/thumbnails/a/blob"
bash "$MOLE_TEST_REPO/vole" clean --dry-run < /dev/null | grep Thumbnails
SCRIPT_DIR="$MOLE_TEST_REPO"; source "$MOLE_TEST_REPO/lib/core/common.sh"
mole_trash uninstall "$HOME/.config/app"; echo "trashed=$MOLE_TRASH_MOVED"
mole_remove_cache "$HOME/.cache/thumbnails/a" "$HOME/.cache/thumbnails"; echo "cache=$?"
p="$HOME/www/app/node_modules"
mole_remove_artifact "$p" "$HOME/www" "$(stat -c %d:%i "$p")"; echo "purge=$?"
EOF
    run unshare -rm bash -c '
        mkdir -p "'"$TEST_ROOT"'/var/home/u" && mount --bind "'"$TEST_ROOT"'/var" /var || exit 90
        exec unshare -U --map-user='"$(id -u)"' --map-group='"$(id -g)"' bash "'"$TEST_ROOT"'/inside.sh"'
    [ "$status" -ne 90 ] || skip "bind mount not permitted here"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Thumbnails"* && "$output" == *"trashed=1"* && "$output" == *"cache=0"* && "$output" == *"purge=0"* ]]
}

# A tree as Go's module cache or an unpacked archive leaves it: folders the
# owner cannot write to, one not even listable.
read_only_tree() {
    mkdir -p "$1/ro/deep" "$1/none"
    echo x > "$1/file"; echo x > "$1/ro/deep/file"; echo x > "$1/none/file"
    chmod 555 "$1/ro/deep" "$1/ro"; chmod 000 "$1/none"
}

@test "read-only folders of the user's own are removed, alone, in a batch and by purge" {
    [ "$(id -u)" -ne 0 ] || skip "root ignores modes"
    read_only_tree "$HOME/.cache/tool/one"
    read_only_tree "$HOME/.cache/tool/two"
    read_only_tree "$HOME/www/app/node_modules"
    mkdir -p "$HOME/.cache/tool/three"
    # Hard-linked outside the cache: its mode must not change.
    echo keep > "$HOME/linked"; chmod 444 "$HOME/linked"
    chmod 755 "$HOME/.cache/tool/one/ro"; ln "$HOME/linked" "$HOME/.cache/tool/one/ro/linked"; chmod 555 "$HOME/.cache/tool/one/ro"
    mole_run core 'root="$HOME/.cache/tool"
        rc=0; mole_remove_cache "$root/one" "$root" || rc=$?; echo "one=$rc"
        rc=0; mole_remove_cache_batch "$root" clean Tool "$root/two" "$root/three" || rc=$?; echo "batch=$rc ${MOLE_BATCH_RESULT[*]}"
        p="$HOME/www/app/node_modules"
        rc=0; mole_remove_artifact "$p" "$HOME/www" "$(stat -c %d:%i "$p")" || rc=$?; echo "purge=$rc"'
    [[ "$output" == *"one=0"* && "$output" == *"batch=0 removed removed"* && "$output" == *"purge=0"* ]]
    [ -z "$(ls -A "$HOME/.cache/tool")" ]
    [ ! -e "$HOME/www/app/node_modules" ]
    [ "$(stat -c %a "$HOME/linked")" = 444 ]
}

@test "what cannot be removed is failed with 2, a refusal is 1, and both leave a log row" {
    [ "$(id -u)" -ne 0 ] || skip "root ignores modes"
    mkdir -p "$HOME/.cache/tool/stuck" "$HOME/.cache/tool/other"
    chmod 555 "$HOME/.cache/tool"
    mole_run core 'root="$HOME/.cache/tool"
        rc=0; mole_remove_cache "$root/stuck" "$root" || rc=$?; echo "one=$rc"
        rc=0; mole_remove_cache_batch "$root" clean Tool "$root/stuck" "$root/other" "$root/missing" || rc=$?; echo "batch=$rc ${MOLE_BATCH_RESULT[*]}"
        echo "left=$MOLE_REMOVING${MOLE_REMOVING_BATCH[*]}"'
    chmod 755 "$HOME/.cache/tool"
    [[ "$output" == *"one=2"* && "$output" == *"batch=1 failed failed refused"* && "$output" == *"left="* ]]
    [ "$(grep -c "FAILED $HOME/.cache/tool/stuck" "$HOME/.local/state/vole/operations.log")" -eq 2 ]
}

@test "a batch keeps every check of a single removal, and starts far fewer programs" {
    local tool="$HOME/.cache/tool" phys i
    mkdir -p "$tool/bound/sub" "$tool/sub" "$HOME/elsewhere"
    for i in {1..40}; do mkdir "$tool/n $i"; done
    ln -s "$HOME/elsewhere" "$tool/link"
    phys="$(readlink -f -- "$tool")"
    { mount_row /; mount_row "$phys/bound/sub"; } > "$TEST_ROOT/mountinfo"
    local real
    for i in stat readlink rm awk; do
        real="$(command -v "$i")"
        fake_command "$i" 'echo x >> "'"$TEST_ROOT"'/forks"; exec '"$real"' "$@"'
    done
    mole_run core '_MOLE_MOUNTINFO="'"$TEST_ROOT"'/mountinfo"; root="$HOME/.cache/tool"
        : > "'"$TEST_ROOT"'/forks"
        rc=0; mole_remove_cache_batch "$root" clean Tool "$root"/n* "$root/bound" "$root/link" "$root/../other" "$HOME/elsewhere" || rc=$?
        echo "mixed=$rc ${MOLE_BATCH_RESULT[*]: -4}"'
    # Not all in one folder: each takes the single path, none slips through.
    [[ "$output" == *"mixed=1 refused removed refused refused"* ]]
    [ -d "$tool/bound/sub" ] && [ -d "$HOME/elsewhere" ] && [ ! -L "$tool/link" ]
    for i in {1..40}; do mkdir "$tool/n $i"; done
    mole_run core '_MOLE_MOUNTINFO="'"$TEST_ROOT"'/mountinfo"; root="$HOME/.cache/tool"
        : > "'"$TEST_ROOT"'/forks"
        rc=0; mole_remove_cache_batch "$root" clean Tool "$root"/* || rc=$?
        echo "batch=$rc ${MOLE_BATCH_RESULT[*]:0:2}"'
    [[ "$output" == *"batch=1 refused removed"* ]]
    [ "$(ls "$tool")" = bound ]
    [ "$(wc -l < "$TEST_ROOT/forks")" -lt 15 ]
    [ "$(grep -c 'REMOVED .*/tool/n ' "$HOME/.local/state/vole/operations.log")" -eq 80 ]
}

@test "a cache folder swapped for a link after the check is not emptied through" {
    local real
    real="$(command -v rm)"
    mkdir -p "$HOME/.cache/thumbnails/v2" "$HOME/Documents/v2"
    # The swap happens after every check and before rm: stat is the last probe.
    mole_run core '
        mole_mount_within() { mv "$HOME/.cache/thumbnails" "$HOME/.cache/away"; ln -s "$HOME/Documents" "$HOME/.cache/thumbnails"; return 1; }
        root="$HOME/.cache/thumbnails"
        rc=0; mole_remove_cache "$root/v2" "$root" || rc=$?; echo "rc=$rc"'
    [ "$output" = "rc=1" ]
    [ -d "$HOME/Documents/v2" ]
}

@test "a cache folder that is itself a mount, or sits below one, is left alone; ~/.cache may be one" {
    local tool="$HOME/.cache/tool" phys
    mkdir -p "$tool/deep/root/a" "$tool/b" "$HOME/.cache/free/c"
    phys="$(readlink -f -- "$HOME/.cache")"
    { mount_row /; mount_row "$phys"; mount_row "$phys/tool"; } > "$TEST_ROOT/mountinfo"
    mole_run core '_MOLE_MOUNTINFO="'"$TEST_ROOT"'/mountinfo"; c="$HOME/.cache"
        for root in "$c/tool" "$c/tool/deep/root" "$c/free"; do
            rc=0; mole_cache_root_mounted "$root" || rc=$?
            child=("$root"/*)
            ok=no; mole_cache_child_ok "${child[0]}" "$root" && ok=yes
            snap=no; _MOLE_MOUNT_SNAP_ROOT=""; mole_mount_snapshot "$root"; mole_cache_child_ok "${child[0]}" "$root" && snap=yes
            _MOLE_MOUNT_SNAP_ROOT=""
            echo "${root#"$c/"} mounted=$rc ok=$ok snap=$snap"
        done'
    [ "$status" -eq 0 ]
    [ "$output" = "tool mounted=0 ok=no snap=no"$'\n'"tool/deep/root mounted=0 ok=no snap=no"$'\n'"free mounted=1 ok=yes snap=yes" ]
}

@test "an interrupted removal is in the log: what went, and what is half gone" {
    local tool="$HOME/.cache/tool"
    mkdir -p "$tool/a" "$tool/b" "$tool/c"
    # rm takes the first item and then hangs in the second.
    real="$(command -v rm)"
    fake_command rm 'last="${!#}"; '"$real"' -rf ./a; touch "'"$TEST_ROOT"'/started"; [[ "$last" == ./a ]] && exit 0; exec sleep 20'
    # Only for the run: teardown needs the real rm.
    mkdir "$TEST_ROOT/fake" && mv "$TEST_ROOT/bin/rm" "$TEST_ROOT/fake/"
    cat > "$TEST_ROOT/run.sh" << 'EOF'
SCRIPT_DIR="$MOLE_TEST_REPO"
source "$MOLE_TEST_REPO/lib/core/common.sh"
trap 'mole_log_interrupted clean; echo "left=$MOLE_INTERRUPTED_PATH"; exit 130' INT TERM
root="$HOME/.cache/tool"
if [[ "$1" == batch ]]; then mole_remove_cache_batch "$root" clean Tool "$root/a" "$root/b" "$root/c"
else mole_remove_cache "$root/b" "$root" clean Tool; fi
EOF
    cat > "$TEST_ROOT/cancel.py" << 'EOF'
import os, signal, subprocess, sys, time
root, how = sys.argv[1:]
env = dict(os.environ, PATH=root + "/fake:" + os.environ["PATH"])
p = subprocess.Popen(["bash", root + "/run.sh", how], env=env, start_new_session=True, stdout=subprocess.PIPE, text=True)
for _ in range(100):
    if os.path.exists(root + "/started"):
        break
    time.sleep(0.1)
time.sleep(0.5)
os.killpg(p.pid, signal.SIGINT)
out, _ = p.communicate(timeout=15)
assert p.returncode == 130, p.returncode
sys.stdout.write(out)
EOF
    local log="$HOME/.local/state/vole/operations.log"
    run python3 "$TEST_ROOT/cancel.py" "$TEST_ROOT" one
    [ "$status" -eq 0 ]
    [ "$output" = "left=$tool/b" ]
    [ "$(sed 's/^.*\] //' "$log")" = "FAILED $tool/b (interrupted)" ]
    "$real" -f "$log" "$TEST_ROOT/started"
    mkdir -p "$tool/a"
    run python3 "$TEST_ROOT/cancel.py" "$TEST_ROOT" batch
    [ "$status" -eq 0 ]
    [ "$output" = "left=$tool/b" ]
    # c was never reached, so nothing is said about it.
    [ "$(sed 's/^.*\] //' "$log")" = "REMOVED $tool/a (interrupted)"$'\n'"FAILED $tool/b (interrupted)" ]
    # rm goes on past an item it cannot remove in full, so an item left behind
    # says nothing about the ones after it.
    "$real" -rf "$log" "$TEST_ROOT/started" "$tool"
    mkdir -p "$tool/a/locked/x" "$tool/b" "$tool/c"
    chmod 555 "$tool/a/locked"
    printf '#!/bin/bash\n%s "$@"\ntouch %s\nexec sleep 20\n' "$real" "$TEST_ROOT/started" > "$TEST_ROOT/fake/rm"
    run python3 "$TEST_ROOT/cancel.py" "$TEST_ROOT" batch
    [ "$status" -eq 0 ]
    [ "$output" = "left=$tool/a" ]
    [ -d "$tool/a/locked/x" ] && [ ! -e "$tool/b" ] && [ ! -e "$tool/c" ]
    [ "$(sed 's/^.*\] //' "$log")" = "REMOVED $tool/b (interrupted)"$'\n'"REMOVED $tool/c (interrupted)"$'\n'"FAILED $tool/a (interrupted)" ] || { cat "$log"; return 1; }
}

@test "a trashed name with a backslash is logged as it is on disk" {
    [ -x "$REPO/bin/trash-go" ] || skip "bin/trash-go not built"
    mkdir -p "$HOME/.config"
    echo x > "$HOME/.config/app\\x2dfoo.service"
    mole_run core 'mole_trash uninstall "$HOME/.config/app\\x2dfoo.service"
        for f in "a\\\\nb" "a\\nb" "a\\tb\\r" "a\\x2d" "end\\"; do _mole_trash_field v "$f"; printf "%q\n" "$v"; done'
    [ "$status" -eq 0 ]
    grep -qF 'TRASHED '"$HOME"'/.config/app\x2dfoo.service (-)' "$HOME/.local/state/vole/operations.log"
    [ "$output" = 'a\\nb'$'\n'"\$'a\\nb'"$'\n'"\$'a\\tb\\r'"$'\n''a\\x2d'$'\n''end\\' ]
}

@test "one find reads every process's executable, with the answers readlink gave" {
    local proc="$TEST_ROOT/proc" me
    me="$(id -u)"
    fake_proc "$proc" 100 "$me" firefox /snap/firefox/1/usr/lib/firefox/firefox
    fake_proc "$proc" 101 "$me" hidden-app -
    fake_proc "$proc" 102 "$me" tool "/opt/tool/tool (deleted)"
    : > "$proc/100/cgroup"; echo 0::/user.slice > "$proc/101/cgroup"; echo 0::/user.slice > "$proc/102/cgroup"
    real="$(command -v readlink)"
    fake_command readlink 'echo "$*" >> "'"$TEST_ROOT"'/links"; exec '"$real"' "$@"'
    mole_run core '_MOLE_PROC_ROOT="'"$proc"'"; : > "'"$TEST_ROOT"'/links"
        ask() { local rc=0; "$@" || rc=$?; echo "$2=$rc"; }
        ask mole_snap_running firefox; ask mole_snap_running spotify
        ask mole_exe_running /opt/tool/tool; ask mole_exe_running /opt/hidden-app; ask mole_exe_running /opt/none
        ask mole_files_running /opt/tool/tool'
    [ "$output" = "firefox=0"$'\n'"spotify=2"$'\n'"/opt/tool/tool=0"$'\n'"/opt/hidden-app=2"$'\n'"/opt/none=1"$'\n'"/opt/tool/tool=0" ]
    # Only the process whose link find could not read is asked again.
    [ -z "$(grep -v '/101/exe$' "$TEST_ROOT/links")" ]
}
