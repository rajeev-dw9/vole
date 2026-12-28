#!/usr/bin/env bats

# What a front end (the Vole desktop app) relies on: --porcelain records,
# clean --skip, the askpass path for clean's sudo rows, purge --only-file.
# None of it may widen what a command removes.

load helpers

# bash's errexit ignores a line that starts with "!", so "! grep" checks
# nothing unless it is the last line of a test: "|| false" makes it count.

make_cache() {
    mkdir -p "$1/entry"
    head -c 65536 /dev/zero > "$1/entry/blob"
}

clean_cmd() {
    run bash -c 'SCRIPT_DIR="$MOLE_TEST_REPO" bash "$MOLE_TEST_REPO/bin/clean.sh" "$@" 3> "$REC" < /dev/null' _ "$@"
}

# sudo that only records how it was called: -n fails (no cached credential),
# everything else "works" without running anything.
quiet_sudo() {
    fake_command sudo 'echo "$*" >> "'"$TEST_ROOT"'/sudo.log"; [[ "$1" == -n ]] && exit 1; exit 0'
    fake_command journalctl 'echo "Archived and active journals take up 2.0G in the file system."'
    fake_command apt-get 'exit 0'
}

make_node_project() {
    local p="$1"
    mkdir -p "$p/node_modules/left-pad"
    echo '{}' > "$p/package.json"
    echo '{}' > "$p/package-lock.json"
    echo '{}' > "$p/node_modules/.package-lock.json"
    head -c 65536 /dev/zero > "$p/node_modules/left-pad/index.js"
    find "$p" -exec touch -h -d '30 days ago' {} +
}

setup_rec() {
    export REC="$TEST_ROOT/records"
    : > "$REC"
}

@test "porcelain: one record is one line, whatever the fields hold" {
    setup_rec
    mole_run core 'mole_porcelain_open 3 || exit 9
        mole_porcelain item "a	b" "line
break" "$(printf "\033[0;32mgreen\033[0m")" "" last' 3> "$REC"
    [ "$status" -eq 0 ]
    [ "$(wc -l < "$REC")" -eq 1 ]
    [ "$(cat "$REC")" = "item"$'\t'"a b"$'\t'"line break"$'\t'"green"$'\t'$'\t'"last" ]
}

@test "porcelain: the descriptor comes from the flag only, never from the environment" {
    setup_rec
    run bash -c 'export MOLE_PORCELAIN_FD=3; SCRIPT_DIR="$MOLE_TEST_REPO"; source "$MOLE_TEST_REPO/lib/core/common.sh"
        mole_porcelain item leaked' 3> "$REC"
    [ "$status" -eq 0 ]
    [ ! -s "$REC" ]
}

@test "porcelain: a descriptor that is not open, not a number or a standard stream is a usage error" {
    setup_rec
    for bad in 9 abc 1 2 -3 ""; do
        run bash -c 'SCRIPT_DIR="$MOLE_TEST_REPO" bash "$MOLE_TEST_REPO/bin/clean.sh" --dry-run --porcelain "$1" < /dev/null' _ "$bad"
        [ "$status" -eq 1 ]
        [[ "$output" == *"--porcelain needs an open file descriptor number"* ]]
    done
}

@test "clean --porcelain --dry-run: sections, sized items and a summary, nothing removed" {
    setup_rec
    make_cache "$HOME/.cache/thumbnails"
    clean_cmd --dry-run --porcelain 3
    [ "$status" -eq 0 ]
    grep -q $'^section\tUser caches$' "$REC"
    grep -Eq $'^item\tThumbnails\tThumbnails\t[0-9]+\t1\t\t$' "$REC"
    grep -Eq $'^summary\tdry\t[0-9]+\t[0-9]+\t[0-9]+\t0\t0$' "$REC"
    [ -f "$HOME/.cache/thumbnails/entry/blob" ]
    # The text a person reads is unchanged by the records.
    [[ "$output" == *"Thumbnails"*"dry"* ]]
}

@test "clean --skip keeps that rule in this run only and says so; the others still go" {
    setup_rec
    make_cache "$HOME/.cache/thumbnails"
    make_cache "$HOME/.cache/mesa_shader_cache"
    clean_cmd --gpu-shaders --skip Thumbnails --porcelain 3
    [ "$status" -eq 0 ]
    [ -f "$HOME/.cache/thumbnails/entry/blob" ]
    [ ! -e "$HOME/.cache/mesa_shader_cache/entry" ]
    grep -q $'^note\twhitelist\tThumbnails\tThumbnails\tThumbnails · skipped (not selected)\t$' "$REC"
    grep -Eq $'^item\tMesa shader cache\tMesa shader cache\t[0-9]+\t1\t\t$' "$REC"
    grep -Eq $'^summary\treal\t' "$REC"
    # Nothing was saved: the next plain run cleans it.
    [ ! -e "$HOME/.config/vole/whitelist" ]
    clean_cmd
    [ ! -e "$HOME/.cache/thumbnails/entry" ]
}

@test "clean --skip takes a rule name only: a path, a comment or nothing is refused before anything runs" {
    setup_rec
    make_cache "$HOME/.cache/thumbnails"
    for bad in /etc "~/.cache" "#x" ""; do
        clean_cmd --skip "$bad"
        [ "$status" -eq 1 ]
        [[ "$output" == *"--skip needs a rule name"* ]]
    done
    clean_cmd --skip
    [ "$status" -eq 1 ]
    [ -f "$HOME/.cache/thumbnails/entry/blob" ]
}

@test "note records name their state: running, whitelist, action, failed" {
    setup_rec
    mole_run clean 'mole_porcelain_open 3
        porcelain_note "VS Code cache · skipped while code is running"
        porcelain_note "Thumbnails · would skip (whitelist)"
        porcelain_note "uv cache · would run uv cache prune"
        porcelain_note "Journal logs older than 2 weeks · journal uses 2.0GB now"
        porcelain_note "pip cache · skipped (process state unknown)"
        porcelain_note "Package cache and journal · skipped without sudo"
        porcelain_note "Cache folder ~/.cache is redirected elsewhere · left alone"
        porcelain_note "npm cache · 2 items could not be removed, 3.0MB left"
        porcelain_note "Package cache, old package files · apt-get autoclean failed"' 3> "$REC"
    [ "$status" -eq 0 ]
    [ "$(cut -f2,3 "$REC" | paste -sd, -)" = "$(printf 'running\tVS Code cache,whitelist\tThumbnails,action\tuv cache,action\tJournal logs,unknown\tpip cache,sudo\tPackage cache,info\tCache folder ~/.cache is redirected elsewhere,failed\tnpm cache,failed\tPackage cache')" ]
}

@test "sudo rows are marked as needing sudo, user rows are not" {
    setup_rec
    quiet_sudo
    mole_run clean 'mole_porcelain_open 3; DRY_RUN=true
        clean_system_sudo_items false true false
        report_line "Thumbnails" 64 1' 3> "$REC"
    [ "$status" -eq 0 ]
    grep -q $'^note\taction\tJournal logs\tJournal logs older than 2 weeks\t.*\tsudo$' "$REC"
    grep -q $'^item\tThumbnails\tThumbnails\t64\t1\t\t$' "$REC"
}

@test "askpass: without --porcelain a run outside a terminal never asks, even with SUDO_ASKPASS set" {
    setup_rec
    quiet_sudo
    fake_command askpass 'echo secret'
    SUDO_ASKPASS="$TEST_ROOT/bin/askpass" run bash -c 'SCRIPT_DIR="$MOLE_TEST_REPO" bash "$MOLE_TEST_REPO/bin/clean.sh" < /dev/null'
    [ "$status" -eq 0 ]
    [[ "$output" == *"skipped without sudo"* ]]
    ! grep -q -- '-A' "$TEST_ROOT/sudo.log" || false
    ! grep -q 'journalctl --vacuum' "$TEST_ROOT/sudo.log" || false
}

@test "askpass: a front end run with SUDO_ASKPASS lets sudo ask once, then runs the bounded commands" {
    setup_rec
    quiet_sudo
    fake_command askpass 'echo secret'
    SUDO_ASKPASS="$TEST_ROOT/bin/askpass" clean_cmd --porcelain 3
    [ "$status" -eq 0 ]
    [ "$(grep -c -- '^-A -v' "$TEST_ROOT/sudo.log")" -eq 1 ]
    grep -q '^journalctl --vacuum-time=2weeks$' "$TEST_ROOT/sudo.log"
    # Never the unbounded forms, and the credential is dropped afterwards.
    ! grep -Eq 'apt-get clean|vacuum-size|rm ' "$TEST_ROOT/sudo.log" || false
    grep -q '^-k$' "$TEST_ROOT/sudo.log"
}

@test "askpass: no askpass program, or every sudo row skipped, means sudo is never asked" {
    setup_rec
    quiet_sudo
    clean_cmd --porcelain 3
    [ "$status" -eq 0 ]
    ! grep -q -- '-A' "$TEST_ROOT/sudo.log" || false
    grep -q $'^note\tsudo\t' "$REC"

    : > "$TEST_ROOT/sudo.log"
    fake_command askpass 'echo secret'
    SUDO_ASKPASS="$TEST_ROOT/bin/askpass" clean_cmd --porcelain 3 --skip "Package cache" --skip "Journal logs"
    [ "$status" -eq 0 ]
    ! grep -q -- '-A' "$TEST_ROOT/sudo.log" || false
    ! grep -q 'journalctl --vacuum' "$TEST_ROOT/sudo.log" || false
}

@test "askpass: a cancelled or wrong password skips the sudo rows and nothing runs as root" {
    setup_rec
    fake_command sudo 'echo "$*" >> "'"$TEST_ROOT"'/sudo.log"; [[ "$1" == -n || "$1" == -A ]] && exit 1; exit 0'
    fake_command journalctl 'echo "Archived and active journals take up 2.0G in the file system."'
    fake_command apt-get 'exit 0'
    fake_command askpass 'exit 1'
    SUDO_ASKPASS="$TEST_ROOT/bin/askpass" clean_cmd --porcelain 3
    [ "$status" -eq 0 ]
    [[ "$output" == *"skipped without sudo"* ]]
    ! grep -q 'journalctl --vacuum' "$TEST_ROOT/sudo.log" || false
}

@test "optimize --porcelain: task, lines and exactly one outcome per task" {
    setup_rec
    mole_run optimize 'mole_porcelain_open 3
        _OPT_CURRENT="Demo Task"
        opt_line "Cache refreshed"; opt_warn "2 things are broken"; opt_sub "~/one"; opt_hint "Fix with rm"; opt_gray "left alone"
        opt_outcome attention' 3> "$REC"
    [ "$status" -eq 0 ]
    [ "$(cut -f1,2 "$REC" | paste -sd, -)" = "$(printf 'line\tdone,line\twarn,line\tsub,line\thint,line\tnote,outcome\tDemo Task')" ]
    grep -q $'^outcome\tDemo Task\tattention$' "$REC"
}

@test "purge --porcelain --dry-run lists every candidate with its state and removes nothing" {
    setup_rec
    make_node_project "$HOME/www/old"
    make_node_project "$HOME/www/new"
    touch "$HOME/www/new/node_modules"
    run bash -c 'bash "$MOLE_TEST_REPO/vole" purge --dry-run --porcelain 3 3> "$REC" < /dev/null'
    [ "$status" -eq 0 ]
    grep -Eq "^artifact	$HOME/www/old/node_modules	[0-9]+	old	[0-9]+$" "$REC"
    grep -Eq "^artifact	$HOME/www/new/node_modules	[0-9]+	recent	[0-9]+$" "$REC"
    grep -Eq $'^summary\tdry\t1\t' "$REC"
    # The plan first, a size as soon as it is known, all before the first artifact.
    grep -Eq "^plan(	$HOME/www/(old|new)/node_modules){2}$" "$REC"
    grep -Eq "^measured	$HOME/www/old/node_modules	[0-9]+$" "$REC"
    [ "$(cut -f1 "$REC" | uniq | paste -sd, -)" = plan,progress,measured,progress,measured,artifact,summary ]
    [ "$(grep -c '^progress' "$REC")" -eq 2 ]
    grep -Eq "^progress	2	2	$HOME/www/(old|new)/node_modules$" "$REC"
    [ -d "$HOME/www/old/node_modules" ]
}

@test "purge --porcelain: a name a record cannot carry is unlistable, an empty scan still ends in a summary" {
    setup_rec
    make_node_project "$HOME/www/"$'tab\there'
    run bash -c 'bash "$MOLE_TEST_REPO/vole" purge --dry-run --porcelain 3 3> "$REC" < /dev/null'
    [ "$status" -eq 0 ]
    grep -Eq "^artifact	$HOME/www/tab here/node_modules	[0-9]+	unlistable	[0-9]+$" "$REC"
    rm -r "$HOME/www/"$'tab\there'
    run bash -c 'bash "$MOLE_TEST_REPO/vole" purge --dry-run --porcelain 3 3> "$REC" < /dev/null'
    [ "$status" -eq 0 ]
    grep -Eq $'^summary\tdry\t0\t0\t0\t[0-9]+$' "$REC"
}

@test "purge --only-file: a folder reviewed as old and rebuilt since is kept, a plain path counts as old" {
    setup_rec
    local n
    for n in stated plain; do
        make_node_project "$HOME/www/$n"
        touch "$HOME/www/$n/node_modules"
    done
    printf 'old\t%s\n%s\n' "$HOME/www/stated/node_modules" "$HOME/www/plain/node_modules" > "$TEST_ROOT/only"
    run bash -c 'bash "$MOLE_TEST_REPO/vole" purge --yes --only-file "$1" --porcelain 3 3> "$REC" < /dev/null' _ "$TEST_ROOT/only"
    [ "$status" -eq 0 ]
    for n in stated plain; do
        [ -d "$HOME/www/$n/node_modules" ]
        grep -q "^kept	$HOME/www/$n/node_modules	changed since the scan$" "$REC"
    done
}

@test "purge --only-file removes exactly the listed folders the scan found, a picked recent one included" {
    setup_rec
    make_node_project "$HOME/www/old"
    make_node_project "$HOME/www/other"
    make_node_project "$HOME/www/new"
    touch "$HOME/www/new/node_modules"
    printf '%s\t%s\n' old "$HOME/www/old/node_modules" recent "$HOME/www/new/node_modules" > "$TEST_ROOT/only"
    run bash -c 'bash "$MOLE_TEST_REPO/vole" purge --yes --only-file "$1" --porcelain 3 3> "$REC" < /dev/null' _ "$TEST_ROOT/only"
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/www/old/node_modules" ]
    [ ! -e "$HOME/www/new/node_modules" ]
    # Old, but not on the list: it stays (plain --yes would have taken it).
    [ -d "$HOME/www/other/node_modules" ]
    grep -Eq "^removed	$HOME/www/old/node_modules	[0-9]+	$" "$REC"
    # Each removal is announced before it starts, and only a removal is.
    grep -A1 "^removing	$HOME/www/old/node_modules$" "$REC" | grep -q "^removed	$HOME/www/old/node_modules	"
    [ "$(grep -c '^removing' "$REC")" -eq 2 ]
    grep -Eq $'^summary\treal\t2\t' "$REC"
    grep -q "REMOVED $HOME/www/old/node_modules (" "$HOME/.local/state/vole/operations.log"
}

@test "purge --only-file cannot name anything the scan did not find: sources, documents, the home" {
    setup_rec
    make_node_project "$HOME/www/app"
    mkdir -p "$HOME/Documents/thesis" "$HOME/www/app/src"
    echo keep > "$HOME/Documents/thesis/draft.txt"
    echo keep > "$HOME/www/app/src/main.js"
    printf '%s\n' "$HOME" "$HOME/Documents" "$HOME/Documents/thesis" "$HOME/www/app" "$HOME/www/app/src" \
        "$HOME/www/app/node_modules/../src" "relative/node_modules" "" > "$TEST_ROOT/only"
    run bash -c 'bash "$MOLE_TEST_REPO/vole" purge --yes --only-file "$1" --porcelain 3 3> "$REC" < /dev/null' _ "$TEST_ROOT/only"
    [ "$status" -eq 0 ]
    [[ "$output" == *"None of the listed folders is build output this scan found"* ]]
    [ -f "$HOME/Documents/thesis/draft.txt" ]
    [ -f "$HOME/www/app/src/main.js" ]
    [ -d "$HOME/www/app/node_modules" ]
    # Each listed path still gets an answer.
    grep -q "^kept	$HOME/Documents/thesis	not found by this scan$" "$REC"
    ! grep -q '^removed' "$REC" || false
}

@test "purge --only-file: a listed folder the scan refused is kept with the real reason" {
    setup_rec
    make_node_project "$HOME/www/app"
    touch "$HOME/www/app/node_modules/left-pad/index.js"
    printf 'old\t%s\n' "$HOME/www/app/node_modules" "$HOME/www/gone/node_modules" > "$TEST_ROOT/only"
    run bash -c 'bash "$MOLE_TEST_REPO/vole" purge --yes --only-file "$1" --porcelain 3 3> "$REC" < /dev/null' _ "$TEST_ROOT/only"
    [ "$status" -eq 0 ]
    [ -d "$HOME/www/app/node_modules" ]
    grep -q "^kept	$HOME/www/app/node_modules	no lockfile record, or changed after install$" "$REC"
    grep -q "^kept	$HOME/www/gone/node_modules	not found by this scan$" "$REC"
    grep -q "SKIPPED $HOME/www/app/node_modules (no lockfile record" "$HOME/.local/state/vole/operations.log"
}

@test "purge --only-file: a busy project stays even when listed" {
    setup_rec
    make_node_project "$HOME/www/busy"
    (cd "$HOME/www/busy" && exec sleep 30) &
    OWNER_PID=$!
    sleep 0.2
    printf '%s\n' "$HOME/www/busy/node_modules" > "$TEST_ROOT/only"
    run bash -c 'bash "$MOLE_TEST_REPO/vole" purge --yes --only-file "$1" --porcelain 3 3> "$REC" < /dev/null' _ "$TEST_ROOT/only"
    [ -d "$HOME/www/busy/node_modules" ]
    grep -q "^kept	$HOME/www/busy/node_modules	in use$" "$REC"
}

@test "purge --only-file goes with --yes alone and needs a plain file of the user's" {
    make_node_project "$HOME/www/app"
    printf '%s\n' "$HOME/www/app/node_modules" > "$TEST_ROOT/only"
    ln -s "$TEST_ROOT/only" "$TEST_ROOT/link"
    for args in "--only-file $TEST_ROOT/only" "--dry-run --yes --only-file $TEST_ROOT/only" \
        "--yes --only-file $TEST_ROOT/missing" "--yes --only-file $TEST_ROOT/link" "--yes --only-file"; do
        # shellcheck disable=SC2086  # Word splitting builds the argument list.
        run bash "$REPO/vole" purge $args < /dev/null
        [ "$status" -eq 1 ]
    done
    [ -d "$HOME/www/app/node_modules" ]
}
