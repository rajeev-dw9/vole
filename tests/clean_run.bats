#!/usr/bin/env bats

# A whole `vole clean` run: which rows its options and the keep list let it
# touch, what it says when something could not be removed, and the records a
# front end follows it by.

load helpers

make_cache() {
    mkdir -p "$1/entry"
    head -c 65536 /dev/zero > "$1/entry/blob"
}

# trash_item <name>: a trashed folder with its restore record.
trash_item() {
    make_cache "$HOME/.local/share/Trash/files/$1"
    mkdir -p "$HOME/.local/share/Trash/info"
    printf '[Trash Info]\nPath=/x/%s\n' "$1" > "$HOME/.local/share/Trash/info/$1.trashinfo"
}

in_trash() { [ -f "$HOME/.local/share/Trash/files/$1/entry/blob" ] && [ -f "$HOME/.local/share/Trash/info/$1.trashinfo" ]; }

# No tool of this computer, and no password, is part of these runs. pgrep
# answers "not running" unless a test says otherwise.
clean_setup() {
    export REC="$TEST_ROOT/records"
    : > "$REC"
    fake_command sudo 'echo "$*" >> "'"$TEST_ROOT"'/sudo.log"; exit 1'
    fake_command pgrep 'exit 1'
    for tool in uv go apt-get journalctl flatpak snap docker podman coredumpctl paccache; do
        fake_command "$tool" 'exit 1'
    done
}

clean_cmd() {
    run bash -c 'SCRIPT_DIR="$MOLE_TEST_REPO" bash "$MOLE_TEST_REPO/bin/clean.sh" "$@" 3> "$REC" < /dev/null' _ "$@"
}

keep_list() {
    mkdir -p "$HOME/.config/vole"
    printf '%s\n' "$@" > "$HOME/.config/vole/whitelist"
}

# --- options ---------------------------------------------------------------

@test "clean --skip or --only never swallows the next option: nothing runs" {
    clean_setup
    make_cache "$HOME/.cache/thumbnails"
    trash_item photo
    for option in --skip --only; do
        clean_cmd "$option" --dry-run
        [ "$status" -eq 1 ]
        [[ "$output" == *"$option needs a rule name"* ]] || { echo "$output"; return 1; }
    done
    for bad in "" abc -5 1.5; do
        clean_cmd --trash-before "$bad"
        [ "$status" -eq 1 ]
    done
    [ -f "$HOME/.cache/thumbnails/entry/blob" ]
    in_trash photo
}

@test "clean refuses a --skip or --only name it does not know before anything is removed" {
    clean_setup
    make_cache "$HOME/.cache/pip"
    trash_item photo
    clean_cmd --skip "Trahs"
    [ "$status" -eq 1 ]
    [[ "$output" == *"Unknown rule: Trahs"* ]]
    clean_cmd --skip "pip"
    [ "$status" -eq 1 ]
    [[ "$output" == *'Unknown rule: pip (did you mean "pip cache"?)'* ]] || { echo "$output"; return 1; }
    clean_cmd --only "pip"
    [ "$status" -eq 1 ]
    [ -f "$HOME/.cache/pip/entry/blob" ]
    in_trash photo
    # The app passes names of an earlier preview; a rule gone since then is
    # told, and the run goes on with the names that exist.
    clean_cmd --porcelain 3 --only "Gone App cache" --only "pip cache"
    [ "$status" -eq 0 ]
    [[ "$output" == *"Unknown rule: Gone App cache"* ]]
    [ ! -e "$HOME/.cache/pip/entry" ]
    in_trash photo
    # Only unknown names: nothing at all.
    make_cache "$HOME/.cache/pip"
    clean_cmd --porcelain 3 --only "Gone App cache"
    [ -f "$HOME/.cache/pip/entry/blob" ]
    in_trash photo
}

@test "clean --skip takes the name of an app that is not installed (any more)" {
    clean_setup
    for name in "Slack cache" "Chromium profile caches" "org.example.App cache" "firefox snap cache"; do
        make_cache "$HOME/.cache/pip"
        clean_cmd --skip "$name"
        [ "$status" -eq 0 ] || { echo "$name: $output"; return 1; }
        [[ "$output" != *"Unknown rule"* ]]
        [ ! -e "$HOME/.cache/pip/entry" ]
    done
    for name in "Slak cache" "example cache" "snap cache"; do
        clean_cmd --skip "$name"
        [ "$status" -eq 1 ] || { echo "$name: $output"; return 1; }
    done
}

@test "a rule name counts in any case, for --skip and in the keep list" {
    clean_setup
    make_cache "$HOME/.cache/thumbnails"
    trash_item photo
    clean_cmd --skip trash --skip THUMBNAILS
    [ "$status" -eq 0 ]
    [[ "$output" == *"Trash · skipped (not selected)"* && "$output" == *"Thumbnails · skipped (not selected)"* ]]
    keep_list trash '"thumbnails"'
    clean_cmd
    [ "$status" -eq 0 ]
    [[ "$output" == *"Trash · skipped (whitelist)"* && "$output" == *"Thumbnails · skipped (whitelist)"* ]]
    [ -f "$HOME/.cache/thumbnails/entry/blob" ]
    in_trash photo
}

# A machine with every sudo row, where sudo works.
sudo_rows_setup() {
    mkdir -p "$TEST_ROOT/archives" "$TEST_ROOT/pkg"
    fake_command sudo '[[ "$1" == -* ]] && exit 0; echo "$*" >> "'"$TEST_ROOT"'/sudo.log"'
    fake_command journalctl 'echo "Archived and active journals take up 2.0G in the file system."'
    fake_command apt-get '[[ "$1" == -s ]] && echo "Del old 1 [300 kB]"; exit 0'
    fake_command dpkg 'exit 0'
    MACHINE='APT_ARCHIVES_DIR="'"$TEST_ROOT"'/archives"; PACMAN_CACHE_DIR="'"$TEST_ROOT"'/nopacman"; mole_apt_busy() { return 1; }; '
}

@test "every row name clean prints works as --skip, the sudo rows included" {
    clean_setup
    sudo_rows_setup
    make_cache "$HOME/.cache/thumbnails"
    make_cache "$HOME/.cache/pip"
    trash_item photo
    mole_run clean "$MACHINE DRY_RUN=true; main < /dev/null"
    [ "$status" -eq 0 ]
    mapfile -t names < <(grep '^  ○ ' <<< "$output" | sed -E 's/^  ○ (.*)/\1/; s/ · .*//' | sort -u)
    [ "${#names[@]}" -eq 5 ] || { printf '[%s]\n' "${names[@]}"; echo "$output"; return 1; }
    [[ " ${names[*]} " == *" Journal logs older than 2 weeks "* && " ${names[*]} " == *" Package cache, old package files "* ]]
    export NAMES
    NAMES=$(printf '%s\n' "${names[@]}")
    mole_run clean "$MACHINE"' mapfile -t SKIP_KEYS <<< "$NAMES"; main < /dev/null; echo "items=$TOTAL_ITEMS"'
    [ "$status" -eq 0 ]
    [[ "$output" == *"items=0"* ]] || { echo "$output"; return 1; }
    [[ "$output" == *"Journal logs · skipped (not selected)"* && "$output" == *"Package cache · skipped (not selected)"* ]]
    [ ! -e "$TEST_ROOT/sudo.log" ]
    [ -f "$HOME/.cache/pip/entry/blob" ]
    in_trash photo
    # The same names in the keep list.
    keep_list "${names[@]}"
    mole_run clean "$MACHINE"' main < /dev/null; echo "items=$TOTAL_ITEMS"'
    [[ "$output" == *"items=0"* ]]
    [[ "$output" != *"matches no rule"* ]]
    [ ! -e "$TEST_ROOT/sudo.log" ]
}

@test "clean --only touches the named rows: not a Trash filled later, not a cache whose app has closed since" {
    clean_setup
    make_cache "$HOME/.cache/thumbnails"
    make_cache "$HOME/.cache/chromium"
    fake_command pgrep '[[ "${!#}" == chromium ]]'
    clean_cmd --dry-run --porcelain 3
    [ "$(grep -c '^item' "$REC")" -eq 1 ]
    grep -q $'^note\trunning\tChromium cache\t' "$REC"
    # After the preview: the browser is closed, a document goes to the Trash.
    fake_command pgrep 'exit 1'
    trash_item thesis
    clean_cmd --only Thumbnails --porcelain 3
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/.cache/thumbnails/entry" ]
    [ -f "$HOME/.cache/chromium/entry/blob" ]
    in_trash thesis
    # Rows that were not named get no line and no record, and no password is asked.
    [ "$(cut -f1 "$REC" | sort -u | paste -sd,)" = "check,item,plan,section,section-end,summary" ]
    [ "$(sed -n 1p "$REC")" = $'plan\tUser caches' ]
    [ ! -e "$TEST_ROOT/sudo.log" ]
}

@test "clean --only: the keep list and --skip still hold" {
    clean_setup
    make_cache "$HOME/.cache/thumbnails"
    make_cache "$HOME/.cache/pip"
    keep_list Thumbnails
    clean_cmd --only Thumbnails --only "pip cache" --skip "pip cache" --porcelain 3
    [ "$status" -eq 0 ]
    [ -f "$HOME/.cache/thumbnails/entry/blob" ]
    [ -f "$HOME/.cache/pip/entry/blob" ]
    [ "$(grep -c $'^note\twhitelist\t' "$REC")" -eq 2 ]
}

@test "clean --only runs just the sudo row it names" {
    clean_setup
    sudo_rows_setup
    mole_run clean "$MACHINE"' ONLY_KEYS=("Journal logs"); main < /dev/null'
    [ "$status" -eq 0 ]
    [ "$(cat "$TEST_ROOT/sudo.log")" = "journalctl --vacuum-time=2weeks" ]
    [[ "$output" != *"Package cache"* && "$output" != *"➤ Trash"* ]] || { echo "$output"; return 1; }
}

@test "clean --trash-before keeps what was trashed at or after that time, payload and record" {
    clean_setup
    trash_item before
    sleep 1.1
    cutoff=$(date +%s)
    trash_item after
    # An old file moved in later: only the change time tells.
    make_cache "$HOME/old"
    touch -d '2 years ago' "$HOME/old"
    mv "$HOME/old" "$HOME/.local/share/Trash/files/moved"
    clean_cmd --dry-run --porcelain 3 --trash-before "$cutoff"
    grep -Eq $'^item\tTrash\tTrash\t[0-9]+\t1\t' "$REC"
    clean_cmd --only Trash --trash-before "$cutoff" --porcelain 3
    [ "$status" -eq 0 ]
    [[ "$output" == *"(2 newer items kept)"* ]] || { echo "$output"; return 1; }
    [ ! -e "$HOME/.local/share/Trash/files/before" ]
    [ ! -e "$HOME/.local/share/Trash/info/before.trashinfo" ]
    in_trash after
    [ -f "$HOME/.local/share/Trash/files/moved/entry/blob" ]
    clean_cmd --only Trash --trash-before "$cutoff" --porcelain 3
    [[ "$output" == *"Trash · left alone, 2 items were trashed later"* ]]
    in_trash after
}

@test "clean --trash-before removes nothing when the times cannot be read" {
    clean_setup
    trash_item one
    fake_command find '[[ "$*" == *"%C@"* ]] && exit 1; exec /usr/bin/find "$@"'
    clean_cmd --only Trash --trash-before 9999999999
    [ "$status" -eq 0 ]
    in_trash one
}

@test "clean --only means the exact row when two differ in case alone" {
    clean_setup
    fake_command flatpak 'exit 0'
    make_cache "$HOME/.var/app/org.gnome.gitg/cache/a"
    make_cache "$HOME/.var/app/org.gnome.Gitg/cache/a"
    for how in "" "--porcelain 3"; do
        clean_cmd --only "org.gnome.gitg cache" $how
        [ "$status" -eq 0 ]
        [ ! -e "$HOME/.var/app/org.gnome.gitg/cache/a" ] || { echo "$output"; return 1; }
        [ -f "$HOME/.var/app/org.gnome.Gitg/cache/a/entry/blob" ]
        # The row the front end named is gone by now: still not the other one.
        make_cache "$HOME/.var/app/org.gnome.gitg/cache/a"
    done
    rm -r "$HOME/.var/app/org.gnome.gitg"
    clean_cmd --only "org.gnome.gitg cache" --porcelain 3
    [ -f "$HOME/.var/app/org.gnome.Gitg/cache/a/entry/blob" ]
    # A person may type it in any case, and --skip stays wide.
    clean_cmd --skip "org.gnome.gitg cache"
    [ -f "$HOME/.var/app/org.gnome.Gitg/cache/a/entry/blob" ]
    clean_cmd --only "ORG.gnome.gitg cache"
    [ ! -e "$HOME/.var/app/org.gnome.Gitg/cache/a" ]
}

@test "clean --only with a GPU shader row cleans it, and only it" {
    clean_setup
    make_cache "$HOME/.cache/mesa_shader_cache"
    make_cache "$HOME/.cache/nvidia"
    clean_cmd
    [ -f "$HOME/.cache/mesa_shader_cache/entry/blob" ]
    clean_cmd --dry-run --only "Mesa shader cache"
    [[ "$output" == *"Mesa shader cache · "*"dry"* ]] || { echo "$output"; return 1; }
    clean_cmd --only "Mesa shader cache"
    [ ! -e "$HOME/.cache/mesa_shader_cache/entry" ]
    [ -f "$HOME/.cache/nvidia/entry/blob" ]
}

@test "clean --trash-before: an entry a first try removed in part is not taken for a later one" {
    clean_setup
    make_cache "$HOME/.local/share/Trash/files/proj"
    echo x > "$HOME/.local/share/Trash/files/proj/extra"
    mkdir -p "$HOME/.local/share/Trash/info"
    printf '[Trash Info]\nPath=/x/proj\n' > "$HOME/.local/share/Trash/info/proj.trashinfo"
    sleep 1.1
    cutoff=$(date +%s)
    chmod 500 "$HOME/.local/share/Trash/files"
    clean_cmd --trash-before "$cutoff" --only Trash
    [[ "$output" == *"could not be removed"* ]] || { echo "$output"; return 1; }
    [ ! -e "$HOME/.local/share/Trash/files/proj/extra" ]
    chmod 700 "$HOME/.local/share/Trash/files"
    # Trashed after the cutoff under a name used before: its record is new.
    trash_item later
    clean_cmd --trash-before "$cutoff" --only Trash
    [[ "$output" != *"left alone"* ]] || { echo "$output"; return 1; }
    [ ! -e "$HOME/.local/share/Trash/files/proj" ]
    [ ! -e "$HOME/.local/share/Trash/info/proj.trashinfo" ]
    in_trash later
}

@test "clean --only-listed removes nothing the preview did not offer" {
    clean_setup
    list="$TEST_ROOT/list"
    : > "$list"
    make_cache "$HOME/.cache/pip/"$'http\nv2'
    make_cache "$HOME/.config/discord/Code Cache/js"
    mkdir -p "$HOME/.config/discord/Cache"
    echo x > "$HOME/.config/discord/Cache/tiny"
    v="$HOME/.local/share/claude/versions"
    mkdir -p "$v" "$HOME/.local/bin"
    for n in 1 2 3 4; do
        head -c 65536 /dev/zero > "$v/1.0.$n"
        touch -d "$((9 - n)) days ago" "$v/1.0.$n"
    done
    ln -s "$v/1.0.4" "$HOME/.local/bin/claude"
    trash_item seen
    clean_cmd --dry-run --save-list "$list" --porcelain 3
    [ "$status" -eq 0 ]
    [ "$(tr -cd '\0' < "$list" | wc -c)" -eq 5 ] || { tr '\0' '|' < "$list"; return 1; }
    # Afterwards pip and Discord fill more folders, an update makes one more
    # version old, and a file with an old date goes to the Trash.
    make_cache "$HOME/.cache/pip/new"
    make_cache "$HOME/.config/discord/Cache/big"
    head -c 65536 /dev/zero > "$v/1.0.5"
    ln -sfn "$v/1.0.5" "$HOME/.local/bin/claude"
    trash_item unseen
    clean_cmd --only-listed "$list" --only "pip cache" --only "Discord cache" --only "Claude Code old versions" --only Trash --porcelain 3
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/.cache/pip/"$'http\nv2' ]
    [ -f "$HOME/.cache/pip/new/entry/blob" ]
    [ ! -e "$HOME/.config/discord/Code Cache/js" ]
    [ -f "$HOME/.config/discord/Cache/big/entry/blob" ]
    [ -f "$HOME/.config/discord/Cache/tiny" ]
    [ "$(ls "$v" | paste -sd' ')" = "1.0.3 1.0.4 1.0.5" ]
    [ ! -e "$HOME/.local/share/Trash/files/seen" ]
    in_trash unseen
    [[ "$output" == *"pip cache"*"(1 item kept, not in the scan)"* ]] || { echo "$output"; return 1; }
    clean_cmd --only-listed "$list" --only "pip cache" --porcelain 3
    grep -q $'^note\tinfo\tpip cache\tpip cache\tpip cache · left alone, 1 item was not in the scan' "$REC" || { cat "$REC"; return 1; }
    # An empty list allows nothing.
    : > "$list"
    clean_cmd --only-listed "$list"
    [ -f "$HOME/.cache/pip/new/entry/blob" ]
    in_trash unseen
}

@test "clean --save-list and --only-listed refuse a file that cannot be the list" {
    clean_setup
    make_cache "$HOME/.cache/pip"
    echo mine > "$TEST_ROOT/file"
    ln -s "$TEST_ROOT/file" "$TEST_ROOT/link"
    for bad in "" "$TEST_ROOT/none" "$TEST_ROOT/link" --dry-run; do
        for option in --save-list --only-listed; do
            clean_cmd "$option" "$bad"
            [ "$status" -eq 1 ]
            [[ "$output" == *"$option needs a file"* ]] || { echo "$output"; return 1; }
        done
    done
    clean_cmd --save-list "$TEST_ROOT/file"
    [ "$status" -eq 1 ]
    [ "$(cat "$TEST_ROOT/file")" = mine ]
    [ -f "$HOME/.cache/pip/entry/blob" ]
}

@test "analyze measures again after a clean that removed something" {
    clean_setup
    make_cache "$HOME/.cache/pip"
    cache="$HOME/.cache/vole/analyzer"
    mkdir -p "$cache"
    touch "$cache"/{ab12.cache,overview_sizes.json,keep.me}
    clean_cmd --dry-run
    [ -e "$cache/ab12.cache" ]
    clean_cmd --only "pip cache"
    [ "$(ls "$cache")" = keep.me ]
    # With nothing removed the sizes are still right.
    touch "$cache/ab12.cache"
    clean_cmd --only "pip cache"
    [ -e "$cache/ab12.cache" ]
}

@test "a second clean at the same time is refused, a dry run is not" {
    clean_setup
    make_cache "$HOME/.cache/thumbnails"
    mkdir -p "$HOME/.local/state/vole"
    exec 8>> "$HOME/.local/state/vole/clean.lock"
    flock -n 8
    clean_cmd
    [ "$status" -eq 1 ]
    [[ "$output" == *"Another vole clean is running"* ]]
    [ -f "$HOME/.cache/thumbnails/entry/blob" ]
    clean_cmd --dry-run
    [ "$status" -eq 0 ]
    exec 8>&-
    clean_cmd
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/.cache/thumbnails/entry" ]
}

# --- keep list ---------------------------------------------------------------

@test "keep-list paths protect in every usual spelling" {
    clean_setup
    make_cache "$HOME/.cache/ruff"
    mkdir -p "$HOME/.cache/x"
    ln -s .cache "$HOME/.c"
    for entry in '~/.cache/ruff' '~/.cache//ruff' '~/.cache/./ruff/' '$HOME/.cache/ruff' '${HOME}/.cache/ruff//' \
        '"~/.cache/ruff"' "'$HOME/.cache/ruff'" '~/.cache/ruff/ # keep' "$HOME/.cache/x/../ruff" \
        $'~/.cache/ruff\t#keep' '~/.cache/gone/../ruff' '~/.c/ruff/*' '~/.c/r*f' '~/.c/../.cache/gone/../ruff/*'; do
        keep_list "$entry"
        clean_cmd --only "Ruff cache"
        [[ "$output" == *"Ruff cache · skipped (whitelist)"* ]] || { echo "[$entry]"; echo "$output"; return 1; }
        [ -f "$HOME/.cache/ruff/entry/blob" ]
    done
    # A link that leads there.
    ln -s "$HOME/.cache/ruff" "$HOME/mycache"
    keep_list '~/mycache'
    clean_cmd --only "Ruff cache"
    [ -f "$HOME/.cache/ruff/entry/blob" ]
}

@test "keep-list paths protect when the home is a link and the entry names its real place" {
    clean_setup
    mv "$HOME" "$TEST_ROOT/real-home"
    ln -s "$TEST_ROOT/real-home" "$HOME"
    make_cache "$HOME/.cache/ruff"
    make_cache "$HOME/.cache/mypy/a"
    keep_list "$TEST_ROOT/real-home/.cache/ruff" "$TEST_ROOT/real-home/.cache/m*y"
    clean_cmd
    [ "$status" -eq 0 ]
    [ -f "$HOME/.cache/ruff/entry/blob" ]
    [ -f "$HOME/.cache/mypy/a/entry/blob" ]
}

@test "clean names keep-list entries that protect nothing" {
    clean_setup
    keep_list '/' '~other/.cache' 'relative/path' 'No Such Rule' 'Thumbnails' '~/.cache/ruff'
    clean_cmd --dry-run --porcelain 3
    [ "$status" -eq 0 ]
    for entry in / '~other/.cache' relative/path; do
        [[ "$output" == *"Keep list entry $entry · not understood"* ]] || { echo "$entry: $output"; return 1; }
    done
    [[ "$output" == *"Keep list entry No Such Rule · matches no rule on this computer"* ]]
    [[ "$output" != *"entry Thumbnails"* && "$output" != *"entry ~/.cache/ruff"* ]]
    [ "$(grep -c $'^note\tinfo\tKeep list entry' "$REC")" -eq 4 ]
}

@test "the keep list is never read through a temporary file, which a full disk would lose" {
    mole_run clean 'declare -f mole_whitelist_load _mole_whitelist_add_path pip_python_running clean_node_executable mole_versions_probe mole_select_old_versions'
    [ "$status" -eq 0 ]
    [ -z "$(grep '<<<' <<< "$output")" ]
    # A list longer than a pipe holds.
    mkdir -p "$HOME/.config/vole"
    { for ((i = 0; i < 3000; i++)); do echo "~/some/long/folder/name/number/$i"; done; echo Trash; } > "$HOME/.config/vole/whitelist"
    mole_run clean 'mole_whitelist_load; mole_whitelisted Trash && echo kept; mole_whitelisted Other "$HOME/some/long/folder/name/number/2999" && echo kept too'
    [ "$output" = "kept"$'\n'"kept too" ]
}

@test "a keep list in UTF-16 stops clean, a byte order mark loses no entry" {
    clean_setup
    make_cache "$HOME/.cache/thumbnails"
    mkdir -p "$HOME/.config/vole"
    printf '\xef\xbb\xbfThumbnails\n' > "$HOME/.config/vole/whitelist"
    clean_cmd
    [[ "$output" == *"Thumbnails · skipped (whitelist)"* ]]
    printf 'Thumbnails\n' | iconv -t UTF-16 > "$HOME/.config/vole/whitelist"
    clean_cmd
    [ "$status" -eq 1 ]
    [[ "$output" == *"Cannot read ~/.config/vole/whitelist"* ]]
    [ -f "$HOME/.cache/thumbnails/entry/blob" ]
}

@test "a keep list saved with the old name Lutris cache still keeps the shaders; --skip separates the two" {
    keep_list "Lutris cache"
    mole_run clean 'mole_whitelist_load; for l in "Lutris cache" "Lutris shader cache"; do mole_whitelisted "$l" && echo "$l"; done
        MOLE_WHITELIST=(); SKIP_KEYS=("Lutris shader cache"); mole_whitelisted "Lutris cache" || echo free
        SKIP_KEYS=("Lutris cache"); mole_whitelisted "Lutris shader cache" || echo free'
    [ "$output" = "Lutris cache"$'\n'"Lutris shader cache"$'\n'"free"$'\n'"free" ]
}

@test "no label is used in two sections, so a key means one row" {
    mkdir -p "$HOME/.cache/thunderbird/p/cache2" "$HOME/.var/app/org.test.App/cache" "$HOME/.var/app/pip/cache" "$HOME/snap/firefox/common/.cache"
    mole_run clean 'GPU_SHADERS=true; mole_clean_rules | cut -d"|" -f1,2 | sort -u | cut -d"|" -f2 | sort | uniq -d'
    [ "$status" -eq 0 ]
    [ -z "$output" ] || { echo "$output"; return 1; }
    # And the rules of one label follow each other: they are one row.
    mole_run clean 'GPU_SHADERS=true; mole_clean_rules | cut -d"|" -f2 | uniq | sort | uniq -d'
    [ -z "$output" ] || { echo "$output"; return 1; }
    mole_run clean 'have_paccache() { return 0; }; echo "$(apt_cache_label)"; have_paccache() { return 1; }; echo "$(apt_cache_label)"'
    [ "$output" = "Package cache (apt)"$'\n'"Package cache" ]
}

# --- running owners ------------------------------------------------------------

@test "Firefox ESR, firefox-bin and chromium-browser count as their browser" {
    make_cache "$HOME/.cache/mozilla/firefox"
    make_cache "$HOME/.cache/chromium"
    mkdir -p "$HOME/.config/chromium/Default"
    touch "$HOME/.config/chromium/Default/Preferences"
    make_cache "$HOME/.config/chromium/Default/GPUCache"
    for name in firefox-esr firefox-bin chromium-browser; do
        copy_sleep "$TEST_ROOT/$name"
        "$TEST_ROOT/$name" 30 &
        OWNER_PID=$!
        sleep 0.1
        mole_run clean 'ONLY_KEYS=("Firefox cache" "Chromium cache" "Chromium profile caches"); DRY_RUN=true; clean_user_rules'
        if [[ "$name" == firefox* ]]; then
            [[ "$output" == *"Firefox cache · skipped while $name is running"* ]] || { echo "$output"; return 1; }
        else
            [[ "$output" == *"Chromium cache · skipped while $name is running"* ]] || { echo "$output"; return 1; }
            [[ "$output" == *"Chromium profile caches · skipped while $name is running"* ]]
        fi
        kill "$OWNER_PID"
        wait "$OWNER_PID" 2> /dev/null || true
        OWNER_PID=""
    done
    # Optimize asks for the same names before it compacts their databases.
    mole_run optimize 'opt_browser_specs | cut -d"|" -f2'
    [[ "$output" == *"chromium,chromium-browser"* && "$output" == *"firefox,firefox-esr,firefox-bin"* ]]
}

@test "a versioned Node binary guards Node's caches" {
    for name in node-22 node22 nodejs nodejs20 node; do
        fake_proc "$TEST_ROOT/proc-$name" 100 "$(id -u)" "npm install" "/usr/bin/$name"
        mole_run clean '_MOLE_PROC_ROOT="'"$TEST_ROOT/proc-$name"'"; clean_node_executable && echo running'
        [ "$output" = running ]
    done
    fake_proc "$TEST_ROOT/proc-other" 100 "$(id -u)" x /usr/bin/node-exporter
    mole_run clean '_MOLE_PROC_ROOT="'"$TEST_ROOT/proc-other"'"; clean_node_executable || echo idle'
    [ "$output" = idle ]
}

@test "the Go build cache goes, the fuzzing corpus beside it stays" {
    clean_setup
    make_cache "$HOME/.cache/go-build/aa"
    make_cache "$HOME/.cache/go-build/fuzz/example.com"
    make_cache "$HOME/.var/app/com.jetbrains.GoLand/cache/go-build/ab"
    make_cache "$HOME/.var/app/com.jetbrains.GoLand/cache/go-build/fuzz/example.com"
    fake_command flatpak '[[ "$1" == ps ]]'
    clean_cmd --only "Go build cache" --only "com.jetbrains.GoLand cache"
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/.cache/go-build/aa" ]
    [ -f "$HOME/.cache/go-build/fuzz/example.com/entry/blob" ]
    [ ! -e "$HOME/.var/app/com.jetbrains.GoLand/cache/go-build/ab/entry" ]
    [ -f "$HOME/.var/app/com.jetbrains.GoLand/cache/go-build/fuzz/example.com/entry/blob" ]
}

# --- what could not be removed ---------------------------------------------------

@test "read-only folders in a cache and in the Trash are removed" {
    clean_setup
    make_cache "$HOME/.cache/pre-commit/repo"
    chmod 555 "$HOME/.cache/pre-commit/repo/entry"
    trash_item module
    chmod 555 "$HOME/.local/share/Trash/files/module/entry" "$HOME/.local/share/Trash/files/module"
    clean_cmd --porcelain 3
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/.cache/pre-commit/repo" ]
    [ ! -e "$HOME/.local/share/Trash/files/module" ]
    grep -Eq $'^summary\treal\t[0-9]+\t2\t[0-9]+\t0\t0$' "$REC"
}

@test "a cache that cannot be emptied is said, counted and never called clean" {
    clean_setup
    make_cache "$HOME/.cache/pip/http"
    chmod 555 "$HOME/.cache/pip"
    clean_cmd --porcelain 3
    chmod 755 "$HOME/.cache/pip"
    [ "$status" -eq 0 ]
    [[ "$output" == *"pip cache · 1 item could not be removed"* ]] || { echo "$output"; return 1; }
    [[ "$output" == *"not everything could be removed"* && "$output" == *"1 item could not be removed"* ]]
    [[ "$output" != *"already clean"* ]]
    grep -Eq $'^note\tfailed\tpip cache\tpip cache\tpip cache · 1 item could not be removed' "$REC"
    grep -Eq $'^summary\treal\t[0-9]+\t0\t[0-9]+\t1\t[0-9]+$' "$REC"
}

@test "a Trash entry that stays is not counted as freed, and its restore record stays" {
    clean_setup
    trash_item good
    trash_item stuck
    head -c 3000000 /dev/zero > "$HOME/.local/share/Trash/files/stuck/big"
    # rm refuses one entry, however often it is asked, and removes the others.
    fake_command rm 'args=(); rc=0
        for a in "$@"; do if [[ "$a" == */stuck ]]; then rc=1; else args+=("$a"); fi; done
        /usr/bin/rm "${args[@]}" || rc=1; exit "$rc"'
    clean_cmd --only Trash --porcelain 3
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/.local/share/Trash/files/good" ]
    [ ! -e "$HOME/.local/share/Trash/info/good.trashinfo" ]
    in_trash stuck
    kb=$(awk -F'\t' '$1 == "item" && $2 == "Trash" { print $4, $5 }' "$REC")
    [ "${kb#* }" -eq 1 ]
    [ "${kb% *}" -lt 200 ]
    left=$(awk -F'\t' '$1 == "summary" { print $6, $7 }' "$REC")
    [ "${left% *}" -eq 1 ]
    [ "${left#* }" -gt 2900 ]
    grep -q $'^note\tfailed\tTrash\t' "$REC"
}

@test "a row says how many entries beside it were left alone" {
    clean_setup
    make_cache "$HOME/.cache/pip/http"
    make_cache "$HOME/.cache/pip/disk"
    trash_item mine
    trash_item disk
    # Both "disk" folders are mount points.
    table="$TEST_ROOT/mounts"
    printf '%s\n' "1 0 8:1 / / rw - ext4 x rw" "2 1 8:2 / $HOME/.cache/pip/disk rw - ext4 x rw" \
        "3 1 8:2 / $HOME/.local/share/Trash/files/disk rw - ext4 x rw" > "$table"
    export table
    for mode in true false; do
        mode="$mode" mole_run clean '_MOLE_MOUNTINFO="$table"; DRY_RUN=$mode; main < /dev/null'
        [ "$status" -eq 0 ] || { echo "$output"; return 1; }
        [ "$(grep -Ec '^  . (pip cache|Trash) · .*\(1 item left alone, mounted or not yours\)' <<< "$output")" -eq 2 ] || { echo "$mode: $output"; return 1; }
    done
    [ ! -e "$HOME/.cache/pip/http" ] && [ -f "$HOME/.cache/pip/disk/entry/blob" ]
    in_trash disk
}

@test "a system tool that fails is said on its row and logged" {
    clean_setup
    sudo_rows_setup
    fake_command sudo '[[ "$1" == -* ]] && exit 0; exit 100'
    mole_run clean "$MACHINE"' mole_porcelain_open 3; main < /dev/null' 3> "$REC"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"apt-get autoclean failed"* && "$output" == *"journalctl --vacuum-time=2weeks failed"* ]]
    [[ "$output" != *"already clean"* ]]
    grep -q $'^note\tfailed\tPackage cache\t.*\tsudo$' "$REC"
    grep -q $'^note\tfailed\tJournal logs\t.*\tsudo$' "$REC"
    grep -q "FAILED $TEST_ROOT/archives (apt-get autoclean)" "$HOME/.local/state/vole/operations.log"
    grep -q "FAILED /var/log/journal (journalctl --vacuum-time=2weeks)" "$HOME/.local/state/vole/operations.log"
}

@test "without sudo, a row the user left out reads as left out" {
    clean_setup
    sudo_rows_setup
    fake_command sudo 'exit 1'
    mole_run clean "$MACHINE"' SKIP_KEYS=("Package cache"); clean_system'
    [[ "$output" == *"Package cache · skipped (not selected)"* ]] || { echo "$output"; return 1; }
    [[ "$output" == *"Journal logs · skipped without sudo"* ]]
}

@test "a clean stopped in the middle logs what it had removed" {
    clean_setup
    make_cache "$HOME/.cache/pip/a"
    make_cache "$HOME/.cache/pip/b"
    # rm takes one of the two, is slow, and never reaches the other.
    fake_command rm '[[ "$*" == *./* ]] || exec /usr/bin/rm "$@"
        mv ./a "'"$TEST_ROOT"'/taken"; touch "'"$TEST_ROOT"'/began"; sleep 2; exit 1'
    # The batch in name order, so the log is the same everywhere.
    fake_command find '[[ "$1" == "$HOME/.cache/pip" && "$*" == *-print0 ]] && { printf "%s\0" "$1/a" "$1/b"; exit 0; }; exec /usr/bin/find "$@"'
    SCRIPT_DIR="$MOLE_TEST_REPO" bash "$MOLE_TEST_REPO/bin/clean.sh" --only "pip cache" --porcelain 8 8> "$REC" < /dev/null > /dev/null 2>&1 3>&- &
    pid=$!
    for ((i = 0; i < 100; i++)); do
        [[ -e "$TEST_ROOT/began" ]] && break
        sleep 0.1
    done
    kill -TERM "$pid"
    rc=0
    wait "$pid" || rc=$?
    [ "$rc" -eq 130 ]
    grep -q "REMOVED $HOME/.cache/pip/a (interrupted)" "$HOME/.local/state/vole/operations.log" || { cat "$HOME/.local/state/vole/operations.log"; return 1; }
    grep -q "FAILED $HOME/.cache/pip/b (interrupted)" "$HOME/.local/state/vole/operations.log"
    grep -q $'^note\tfailed\tpip cache\t' "$REC"
    # What went is on the row's item and in the summary, like in a finished run.
    grep -Eq $'^item\tpip cache\tpip cache\t[1-9][0-9]*\t1\t' "$REC" || { cat "$REC"; return 1; }
    grep -q $'^note\tfailed\tpip cache\tpip cache\tpip cache · stopped before it was finished' "$REC"
    grep -Eq $'^summary\treal\t[1-9][0-9]*\t1\t[0-9]+\t0\t0$' "$REC"
}

# interrupted_clean <args>...: runs clean until a stand-in made $TEST_ROOT/began,
# then signals all its processes, as a terminal and the desktop app do.
interrupted_clean() {
    python3 - "$MOLE_TEST_REPO/bin/clean.sh" "$REC" "$TEST_ROOT/began" "$@" << 'EOF' > "$TEST_ROOT/out"
import os, signal, subprocess, sys, time
script, rec, began, *args = sys.argv[1:]
# A suite run in the background ignores SIGINT; the shell under test must not.
signal.signal(signal.SIGINT, signal.SIG_DFL)
with open(rec, "w") as fd:
    p = subprocess.Popen(["bash", script, "--porcelain", str(fd.fileno()), *args], pass_fds=[fd.fileno()],
                         stdin=subprocess.DEVNULL, start_new_session=True)
for _ in range(300):
    if os.path.exists(began):
        break
    time.sleep(0.05)
os.killpg(p.pid, signal.SIGINT)
sys.exit(p.wait(timeout=20))
EOF
}

@test "a Trash clean stopped in the middle reports what is gone and leaves no restore record behind" {
    clean_setup
    for ((i = 0; i < 260; i++)); do trash_item "f$i"; done
    trash_item stuck
    # The second batch takes some of its entries and then hangs.
    fake_command rm '[[ "$*" == *./*trashinfo* || "$*" != *./* ]] && exec /usr/bin/rm "$@"
        echo x >> "'"$TEST_ROOT"'/calls"
        [[ $(wc -l < "'"$TEST_ROOT"'/calls") -eq 1 ]] && exec /usr/bin/rm "$@"
        /usr/bin/rm -rf -- "${@:4:20}"; touch "'"$TEST_ROOT"'/began"; exec sleep 20'
    rc=0
    interrupted_clean --only Trash || rc=$?
    [ "$rc" -eq 130 ]
    left=$(find "$HOME/.local/share/Trash/files" -mindepth 1 -maxdepth 1 | wc -l)
    gone=$((261 - left))
    [ "$gone" -gt 200 ] && [ "$left" -gt 0 ]
    [ "$(awk -F'\t' '$1 == "item" { print $2, $5 }' "$REC")" = "Trash $gone" ] || { cat "$REC"; return 1; }
    [ "$(awk -F'\t' '$1 == "item" { print $4 }' "$REC")" -ge $((gone * 64)) ]
    [ "$(awk -F'\t' '$1 == "summary" { print $2, $4, $6 }' "$REC")" = "real $gone 0" ]
    [ "$(tail -1 "$REC" | cut -f1)" = summary ]
    grep -q $'^note\tfailed\tTrash\tTrash\tTrash · stopped before it was finished' "$REC"
    # Every payload still there has its record, and no other record is left.
    diff <(ls "$HOME/.local/share/Trash/files") <(ls "$HOME/.local/share/Trash/info" | sed 's/\.trashinfo$//')
    grep -q "Cleanup stopped" "$TEST_ROOT/out"
}

@test "a clean stopped between two folders of a row counts the first one" {
    clean_setup
    make_cache "$HOME/.cache/thumbnails"
    make_cache "$HOME/.cache/deno/deps"
    make_cache "$HOME/.cache/deno/gen"
    fake_command du 'last=$(cat | tee "'"$TEST_ROOT"'/list" | tr "\0" "\n")
        [[ "$last" == */deno/gen/* ]] && { touch "'"$TEST_ROOT"'/began"; exec sleep 20; }
        /usr/bin/du "$@" < "'"$TEST_ROOT"'/list"'
    rc=0
    interrupted_clean || rc=$?
    [ "$rc" -eq 130 ]
    [ "$(awk -F'\t' '$1 == "item" { print $2, $5 }' "$REC" | paste -sd,)" = "Thumbnails 1,Deno cache 1" ] || { cat "$REC"; return 1; }
    [ "$(awk -F'\t' '$1 == "summary" { print $4 }' "$REC")" -eq 2 ]
    [ -d "$HOME/.cache/deno/gen/entry" ]
}

# slow_tool <name> <folder> <answers>: a stand-in that removes the folder's
# entries one by one, a second each. <answers> is code that runs first and
# exits for the questions Vole asks the tool.
slow_tool() {
    fake_command "$1" "$3"'
        for d in "'"$2"'"/*; do rm -rf "$d"; touch "'"$TEST_ROOT"'/began"; sleep 1; done
        touch "'"$TEST_ROOT"'/finished"'
}

@test "a clean stopped while a tool of its own ran logs it, reports it and stops the tool" {
    clean_setup
    local name dir label command answers
    for name in go flatpak; do
        rm -f "$TEST_ROOT"/{began,finished} "$HOME/.local/state/vole/operations.log"
        case "$name" in
            go)
                dir="$HOME/go/pkg/mod" label="Go module cache" command="go clean -modcache"
                answers='[[ "$1" == env ]] && { printf "%s\n" "'"$dir"'" "'"$HOME/go"'"; exit 0; }'
                ;;
            flatpak)
                dir="$HOME/.local/share/flatpak" label="Unused Flatpak runtimes" command="flatpak uninstall --user --unused"
                answers='[[ "$1" == uninstall ]] || exit 1'
                mkdir -p "$dir/repo"
                ;;
        esac
        for n in 1 2 3 4 5 6; do make_cache "$dir/m$n"; done
        slow_tool "$name" "$dir" "$answers"
        rc=0
        interrupted_clean --only "$label" || rc=$?
        [ "$rc" -eq 130 ] || { echo "$name: $rc"; cat "$TEST_ROOT/out"; return 1; }
        [ ! -e "$TEST_ROOT/finished" ]
        [ -e "$dir/m6" ] || { ls "$dir"; return 1; }
        grep -qF "FAILED $dir ($command, interrupted)" "$HOME/.local/state/vole/operations.log" || { cat "$HOME/.local/state/vole/operations.log"; return 1; }
        [ "$(awk -F'\t' '$1 == "item" { print $2, ($4 >= 64) }' "$REC")" = "$label 1" ] || { cat "$REC"; return 1; }
        grep -q $'^note\tfailed\t'"$label"$'\t.* · stopped before it was finished' "$REC"
        [ "$(tail -1 "$REC" | awk -F'\t' '{ print $1, $2, ($3 >= 64), $4, $6 }')" = "summary real 1 1 0" ] || { cat "$REC"; return 1; }
        # A person at a terminal reads it too.
        grep -q "Cleanup stopped" "$TEST_ROOT/out" || { cat "$TEST_ROOT/out"; return 1; }
    done
}

@test "a clean stopped while a sudo command ran logs it and ends in a summary" {
    clean_setup
    sudo_rows_setup
    head -c 65536 /dev/zero > "$TEST_ROOT/archives/old.deb"
    # Reads as the terminal's Ctrl+C: the command is gone, the shell's trap runs.
    fake_command sudo '[[ "$1" == -* ]] && exit 0; rm -f "'"$TEST_ROOT"'/archives/old.deb"; kill -INT "$PPID"; exit 130'
    mole_run clean "trap clean_interrupted INT; MOLE_PORCELAIN_FD=3; exec 3> '$REC'; $MACHINE"' ONLY_KEYS=("Package cache"); main < /dev/null'
    [ "$status" -eq 130 ] || { echo "$status $output"; return 1; }
    [[ "$output" == *"Cleanup stopped"* ]] || { echo "$output"; return 1; }
    grep -qF "FAILED $TEST_ROOT/archives (apt-get autoclean, interrupted)" "$HOME/.local/state/vole/operations.log"
    [ "$(awk -F'\t' '$1 == "item" || $1 == "note" { print $1, $2, $3, $NF }' "$REC" | paste -sd,)" \
        = "item Package cache Package cache, old package files sudo,note failed Package cache sudo" ] || { cat "$REC"; return 1; }
    [ "$(tail -1 "$REC" | cut -f1)" = summary ]
}

@test "a clean stopped before it removed anything claims nothing" {
    clean_setup
    make_cache "$HOME/.cache/pip"
    fake_command du 'touch "'"$TEST_ROOT"'/began"; exec sleep 20'
    for mode in "" --dry-run; do
        rm -f "$TEST_ROOT/began"
        rc=0
        interrupted_clean --only "pip cache" $mode || rc=$?
        [ "$rc" -eq 130 ]
        ! grep -Eq '^(item|note|summary)' "$REC" || { cat "$REC"; return 1; }
        [ -f "$HOME/.cache/pip/entry/blob" ]
    done
}

# --- sizes -----------------------------------------------------------------------

@test "files a project still links are not counted as freed, and the row says so" {
    clean_setup
    mkdir -p "$HOME/.bun/install/cache/pkg" "$HOME/work/node_modules/pkg"
    head -c 3000000 /dev/zero > "$HOME/.bun/install/cache/pkg/big.js"
    ln "$HOME/.bun/install/cache/pkg/big.js" "$HOME/work/node_modules/pkg/big.js"
    head -c 100000 /dev/zero > "$HOME/.bun/install/cache/pkg/own.js"
    clean_cmd --dry-run --only "Bun install cache" --porcelain 3
    [[ "$output" == *"Bun install cache"*"shared with projects, frees less"* ]] || { echo "$output"; return 1; }
    kb=$(awk -F'\t' '$1 == "item" { print $4 }' "$REC")
    [ "$kb" -gt 90 ] && [ "$kb" -lt 200 ]
    # Entirely shared: still offered, with nothing to gain.
    : > "$HOME/.bun/install/cache/pkg/own.js"
    clean_cmd --only "Bun install cache" --porcelain 3
    grep -Eq $'^item\tBun install cache\tBun install cache\t[0-9]\t1\t' "$REC" || { cat "$REC"; return 1; }
    [ ! -e "$HOME/.bun/install/cache/pkg" ]
    [ -s "$HOME/work/node_modules/pkg/big.js" ]
    [[ "$output" != *"already clean"* ]]
}

@test "a long keep list is compared only with the folders it can match in" {
    clean_setup
    for ((i = 0; i < 20; i++)); do make_cache "$HOME/.cache/pip/f$i"; done
    { for ((i = 0; i < 100; i++)); do echo "$HOME/work/p$i/*"; done; echo "$HOME/.cache/pi*/f3"; echo "$HOME/.cache/pip/f4/entry"; } > "$TEST_ROOT/list"
    mapfile -t entries < "$TEST_ROOT/list"
    keep_list "${entries[@]}"
    mole_run clean 'mole_whitelist_load; mole_whitelist_near "$HOME/.cache/pip"; printf "%s\n" "${MOLE_WHITELIST_NEAR[@]}"
        mole_whitelist_near "$HOME/work/p7/sub"; printf "%s\n" "${#MOLE_WHITELIST_NEAR[@]}"'
    [ "$output" = "$HOME/.cache/pi*/f3"$'\n'"$HOME/.cache/pip/f4/entry"$'\n'1 ] || { echo "$output"; return 1; }
    clean_cmd --only "pip cache"
    [ "$(ls "$HOME/.cache/pip" | paste -sd' ')" = "f3 f4" ]
    # @(a|b) and its kin are wildcards too.
    keep_list "$HOME/.cache/@(pip|x)/f3"
    clean_cmd --only "pip cache"
    [ "$(ls "$HOME/.cache/pip")" = f3 ]
}

@test "a Trash with hundreds of entries takes a handful of programs and shows its progress" {
    clean_setup
    mkdir -p "$HOME/.local/share/Trash/files" "$HOME/.local/share/Trash/info"
    for ((i = 0; i < 450; i++)); do
        echo x > "$HOME/.local/share/Trash/files/f $i"
        echo x > "$HOME/.local/share/Trash/info/f $i.trashinfo"
    done
    for tool in rm stat readlink; do
        fake_command "$tool" 'echo x >> "'"$TEST_ROOT"'/forks"; exec /usr/bin/'"$tool"' "$@"'
    done
    clean_cmd --only Trash --porcelain 3
    [ "$status" -eq 0 ]
    [ -z "$(find "$HOME/.local/share/Trash" -name 'f *')" ]
    [ "$(wc -l < "$TEST_ROOT/forks")" -lt 100 ] || { wc -l "$TEST_ROOT/forks"; return 1; }
    [ "$(grep '^progress' "$REC" | paste -sd,)" = $'progress\tTrash\t200\t450,progress\tTrash\t400\t450,progress\tTrash\t450\t450' ]
    [ "$(grep -c "REMOVED .*(Trash)" "$HOME/.local/state/vole/operations.log")" -eq 450 ]
}

# --- records ---------------------------------------------------------------------

@test "records: the plan names the sections in order, and each one is opened and closed" {
    clean_setup
    make_cache "$HOME/.cache/thumbnails"
    make_cache "$HOME/.cache/pip"
    before=$(date +%s)
    clean_cmd --dry-run --porcelain 3
    [ "$status" -eq 0 ]
    [ "$(sed -n 1p "$REC" | cut -f1)" = plan ]
    [ "$(sed -n 2p "$REC" | cut -f1)" = scan-started ]
    started=$(sed -n 2p "$REC" | cut -f2)
    [ "$started" -ge "$before" ] && [ "$started" -le "$(date +%s)" ]
    plan=$(sed -n 1p "$REC" | cut -f2- | tr '\t' '\n')
    [ "$plan" = "$(grep -P '^section\t' "$REC" | cut -f2)" ]
    [ "$plan" = "$(grep -P '^section-end\t' "$REC" | cut -f2)" ]
    [[ "$plan" == *"Trash"*"Not cleaned"*"System"* && "$plan" != *"GPU shaders"* ]]
    # A check comes before its row.
    [ "$(grep -P '\tpip cache(\t|$)' "$REC" | cut -f1 | paste -sd,)" = "check,item,path" ]
    # No two rows share a key.
    [ -z "$(grep -P '^(item|note)\t' "$REC" | awk -F'\t' '{ print $1 == "item" ? $2 : $3 }' | sort | uniq -d)" ]
    # A real run has a plan and no scan time.
    clean_cmd --porcelain 3
    [ "$(sed -n 1p "$REC" | cut -f1)" = plan ]
    ! grep -Eq '^(scan-started|path|more)' "$REC" || false
}

@test "records: a preview lists the 50 largest paths of a row and counts the rest" {
    clean_setup
    mkdir -p "$HOME/.cache/pip"
    for ((i = 0; i < 60; i++)); do echo x > "$HOME/.cache/pip/f$i"; done
    head -c 1000000 /dev/zero > "$HOME/.cache/pip/z"$'\n'"big"
    clean_cmd --dry-run --porcelain 3
    [ "$(grep -c $'^path\tpip cache\t' "$REC")" -eq 50 ]
    grep -m1 '^path' "$REC" | grep -Pq '^path\tpip cache\t~/.cache/pip/z\\nbig\t9\d\d$' || { grep -m1 '^path' "$REC"; return 1; }
    grep -qx $'more\tpip cache\t11' "$REC"
}

@test "a folder name cannot forge a line or send the terminal a command" {
    clean_setup
    for name in $'evil\n\tDocuments' '\033[2J\c' $'osc\033]0;title\007x'; do
        mkdir -p "$HOME/.cache/$name"
        fallocate -l 110M "$HOME/.cache/$name/blob" 2> /dev/null || head -c 115343360 /dev/zero > "$HOME/.cache/$name/blob"
    done
    clean_cmd --dry-run --porcelain 3
    [ "$status" -eq 0 ]
    [ "$(grep -c '~/.cache/.* · 115' <<< "$output")" -eq 3 ] || { echo "$output" | cat -v; return 1; }
    [[ "$output" == *'~/.cache/evil\n\tDocuments · '* && "$output" == *'~/.cache/\033[2J\c · '* ]]
    [[ "$output" != *$'\033'* && "$output" != *$'\007'* ]]
    [ "$(grep -c '^review' "$REC")" -eq 3 ]
}
