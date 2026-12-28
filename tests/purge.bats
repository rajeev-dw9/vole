#!/usr/bin/env bats

load helpers

purge_run() {
    run bash -c 'SCRIPT_DIR="$MOLE_TEST_REPO"; source "$MOLE_TEST_REPO/bin/purge.sh"
'"$1"
}

# A node project whose node_modules npm can put back: package.json, a
# lockfile, npm's own install record, all older than a week.
make_node_project() {
    local p="$1"
    mkdir -p "$p/node_modules/left-pad"
    echo '{}' > "$p/package.json"
    echo '{}' > "$p/package-lock.json"
    echo '{}' > "$p/node_modules/.package-lock.json"
    head -c 65536 /dev/zero > "$p/node_modules/left-pad/index.js"
    age "$p"
}

age() { find "$1" -exec touch -h -d '30 days ago' {} +; }

@test "a folder needs the project file of the tool that made it" {
    p="$HOME/www/app"
    make_node_project "$p"
    git -C "$p" init -q
    git -C "$HOME/www/cs" init -q 2> /dev/null || { mkdir -p "$HOME/www/cs"; git -C "$HOME/www/cs" init -q; }
    mkdir -p "$p/build" "$p/vendor" "$p/bin" "$p/.venv" "$HOME/www/notes/build" "$HOME/www/cs/bin/Debug" "$HOME/www/py/.venv"
    echo x > "$HOME/www/cs/app.csproj"
    echo x > "$HOME/www/py/requirements.txt"
    touch "$HOME/www/py/.venv/pyvenv.cfg"
    purge_run 'for d in app/node_modules app/build app/vendor app/bin app/.venv notes/build cs/bin py/.venv; do
        r=$(mole_purge_refusal "$HOME/www/$d"); echo "$d=$r"; done'
    [[ "$output" == *"app/node_modules=ok"* ]]
    [[ "$output" == *"app/build=ok"* ]]
    [[ "$output" == *"app/vendor=no project file beside it"* ]]
    [[ "$output" == *"app/bin=no project file beside it"* ]]
    [[ "$output" == *"app/.venv=no project file beside it"* ]]
    [[ "$output" == *"notes/build=no project file beside it"* ]]
    [[ "$output" == *"cs/bin=ok"* ]]
    [[ "$output" == *"py/.venv=ok"* ]]
}

@test "a .venv without pyvenv.cfg and a bin without Debug or Release are not build output" {
    mkdir -p "$HOME/www/py/.venv" "$HOME/www/cs/bin/scripts"
    echo x > "$HOME/www/py/pyproject.toml"
    echo x > "$HOME/www/cs/app.csproj"
    git -C "$HOME/www/cs" init -q
    purge_run 'echo "venv=$(mole_purge_refusal "$HOME/www/py/.venv")"; echo "bin=$(mole_purge_refusal "$HOME/www/cs/bin")"'
    [[ "$output" == *"venv=not build output"* ]]
    [[ "$output" == *"bin=not build output"* ]]
}

@test "unresolved Git markers cannot fall through to a parent repository" {
    local repo="$HOME/www/outer"
    mkdir -p "$repo"/{broken,normal}/target
    git -C "$repo" init -q
    touch "$repo"/{broken,normal}/Cargo.toml
    ln -s "$HOME/missing" "$repo/broken/.git"
    purge_run '
        for project in broken normal; do
            echo "$project=$(mole_purge_refusal "$HOME/www/outer/$project/target")"
        done
    '
    [ "$status" -eq 0 ]
    [ "$output" = $'broken=could not be checked\nnormal=ok' ]
}

@test "purge repository probes discard partial roots and keep scanning other projects" {
    local project stage
    for project in slow other; do
        mkdir -p "$HOME/www/$project/target"
        touch "$HOME/www/$project/Cargo.toml"
        git -C "$HOME/www/$project" init -q
    done
    export REAL_TIMEOUT
    REAL_TIMEOUT=$(command -v timeout)
    fake_command timeout '
        if [[ "$1 $2" == "--foreground 7" ]]; then
            case "$STAGE:$3:${*:4:4}" in
                "git:git:-c core.fsmonitor=false -C $HOME/www/slow" | "path:readlink:-e -- $HOME/www/slow")
                    # The prefix alone is a valid repository, but the probe timed out.
                    echo "$HOME/www/slow"
                    exit 124
                    ;;
            esac
        fi
        exec "$REAL_TIMEOUT" "$@"'
    for stage in git path; do
        export STAGE="$stage"
        purge_run '
            MOLE_PURGE_PROBE_TIMEOUT=7
            for project in slow other; do
                echo "$project=$(mole_purge_refusal "$HOME/www/$project/target")"
            done
        '
        [ "$status" -eq 0 ]
        [ "$output" = $'slow=could not be checked\nother=ok' ] || { echo "$stage: $output"; return 1; }
    done
}

@test "authored content keeps a folder: a repository, keypairs, files git tracks" {
    for n in a b c; do mkdir -p "$HOME/www/$n/target/x"; echo x > "$HOME/www/$n/Cargo.toml"; done
    echo '{}' | tee "$HOME/www/a/target/.rustc_info.json" > "$HOME/www/b/target/.rustc_info.json"
    mkdir -p "$HOME/www/a/target/x/.git"
    echo '[]' > "$HOME/www/b/target/deploy-keypair.json"
    git -C "$HOME/www/c" init -q
    echo src > "$HOME/www/c/target/x/main.rs"
    git -C "$HOME/www/c" add -f target/x/main.rs
    mkdir -p "$HOME/www/d/target/debug"
    echo x > "$HOME/www/d/Cargo.toml"
    git -C "$HOME/www/d" init -q
    echo '/target' > "$HOME/www/d/.gitignore"
    # A worktree whose main repository moved: git cannot answer, so it is kept.
    mkdir -p "$HOME/www/e/build/out"
    echo '{}' > "$HOME/www/e/package.json"
    echo "gitdir: $TEST_ROOT/gone/.git/worktrees/e" > "$HOME/www/e/.git"
    purge_run 'for n in a b c d; do r=$(mole_purge_refusal "$HOME/www/$n/target"); echo "$n=$r"; done
        echo "e=$(mole_purge_refusal "$HOME/www/e/build")"'
    [[ "$output" == *"e=could not be checked"* ]]
    [[ "$output" == *"a=holds tracked or authored files"* ]]
    [[ "$output" == *"b=holds tracked or authored files"* ]]
    [[ "$output" == *"c=holds tracked or authored files"* ]]
    [[ "$output" == *"d=ok"* ]]
}

@test "node_modules stays without a lockfile record or when changed after install" {
    make_node_project "$HOME/www/ok"
    make_node_project "$HOME/www/nolock"
    rm "$HOME/www/nolock/package-lock.json"
    make_node_project "$HOME/www/patched"
    echo patched > "$HOME/www/patched/node_modules/left-pad/index.js"
    purge_run 'for n in ok nolock patched; do r=$(mole_purge_refusal "$HOME/www/$n/node_modules"); echo "$n=$r"; done'
    [[ "$output" == *"ok=ok"* ]]
    [[ "$output" == *"nolock=no lockfile record, or changed after install"* ]]
    [[ "$output" == *"patched=no lockfile record, or changed after install"* ]]
}

@test "purge git pathspec settings cannot hide tracked files or select a sibling" {
    local repo="$HOME/www/app"
    mkdir -p "$repo/pkg[1]/target" "$repo/pkg1/target"
    git -C "$repo" init -q
    touch "$repo/pkg[1]/target/source" "$repo/pkg1/target/cache"
    echo /pkg1/target > "$repo/.gitignore"
    touch "$repo/pkg1/Cargo.toml"
    git -C "$repo" add -f -- ':(literal)pkg[1]/target/source' pkg1/Cargo.toml
    local mode
    for mode in GIT_LITERAL_PATHSPECS GIT_GLOB_PATHSPECS GIT_NOGLOB_PATHSPECS GIT_ICASE_PATHSPECS; do
        export "$mode=1"
        purge_run '
            for dir in "pkg[1]" pkg1; do
                rc=0
                mole_purge_has_authored "$HOME/www/app/$dir/target" || rc=$?
                echo "$dir=$rc"
            done
        '
        unset "$mode"
        [ "$status" -eq 0 ]
        [ "$output" = $'pkg[1]=0\npkg1=1' ] || { echo "$mode: $output"; return 1; }
    done
}

@test "node_modules ignores Finder metadata timestamps and protects tracked files (#2157)" {
    make_node_project "$HOME/www/app"
    touch "$HOME/www/app/node_modules/left-pad/.DS_Store"
    age "$HOME/www/app"
    git -C "$HOME/www/app" init -q
    purge_run '
        project="$HOME/www/app"
        artifact="$project/node_modules"
        metadata="$artifact/left-pad/.DS_Store"
        source_file="$artifact/left-pad/index.js"
        touch "$metadata"
        echo "finder-only=$(mole_purge_refusal "$artifact")"
        touch "$source_file"
        echo "package-edit=$(mole_purge_refusal "$artifact")"
        touch -d "31 days ago" "$source_file"
        git -C "$project" add -f node_modules/left-pad/.DS_Store
        echo "tracked=$(mole_purge_refusal "$artifact")"
    '
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == $'finder-only=ok\npackage-edit=no lockfile record, or changed after install\ntracked=holds tracked or authored files' ]] || { echo "$output"; return 1; }
}

@test "activity: one file changed this week makes the folder recent" {
    make_node_project "$HOME/www/old"
    make_node_project "$HOME/www/new"
    touch "$HOME/www/new/node_modules/left-pad/index.js"
    purge_run 'echo "old=$(mole_purge_activity "$HOME/www/old/node_modules")"; echo "new=$(mole_purge_activity "$HOME/www/new/node_modules")"'
    [[ "$output" == *"old=old"* ]]
    [[ "$output" == *"new=recent"* ]]
}

@test "activity ignores regular Finder metadata files and counts directory changes (#2157)" {
    make_node_project "$HOME/www/app"
    touch "$HOME/www/app/node_modules/left-pad/.DS_Store"
    mkdir "$HOME/www/app/node_modules/.DS_Store"
    age "$HOME/www/app/node_modules"
    purge_run '
        artifact="$HOME/www/app/node_modules"
        touch "$artifact/left-pad/.DS_Store"
        echo "finder-only=$(mole_purge_activity "$artifact")"
        touch "$artifact/.DS_Store"
        echo "directory=$(mole_purge_activity "$artifact")"
    '
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == $'finder-only=old\ndirectory=recent' ]] || { echo "$output"; return 1; }
}

@test "an activity timeout keeps node_modules with only recent Finder metadata (#2157)" {
    make_node_project "$HOME/www/app"
    local artifact="$HOME/www/app/node_modules"
    touch "$artifact/left-pad/.DS_Store"
    age "$artifact"
    touch "$artifact/left-pad/.DS_Store"
    mkdir -p "$HOME/proc/self"

    export REAL_TIMEOUT
    REAL_TIMEOUT=$(command -v timeout)
    fake_command timeout '
        if [[ "${TIME_OUT_ACTIVITY:-}" == yes && "$3" == find && "$4" == "$HOME/www/app/node_modules" ]]; then
            for arg in "$@"; do
                if [[ "$arg" == -mtime ]]; then
                    printf "activity timeout\n" >> "$HOME/probe.log"
                    exit 124
                fi
            done
        fi
        exec "$REAL_TIMEOUT" "$@"
    '

    purge_run '
        _MOLE_PROC_ROOT="$HOME/proc"
        mole_purge_proc_snapshot || exit 2
        P_PATH=("$HOME/www/app/node_modules")
        P_ROOT=("$HOME/www")
        P_STATE=("$(mole_purge_activity "${P_PATH[0]}")")
        echo "before=${P_STATE[0]}"
        recheck 0 || exit 2
        export TIME_OUT_ACTIVITY=yes
        echo "timed-out=$(mole_purge_activity "${P_PATH[0]}")"
        recheck 0
    '
    [ "$status" -eq 1 ] || {
        echo "$output"
        return 1
    }
    [[ "$output" == $'before=old\ntimed-out=unknown\nchanged since the scan' ]] || {
        echo "$output"
        return 1
    }
    [[ $(cat "$HOME/probe.log") == $'activity timeout\nactivity timeout' ]]
    [ -f "$artifact/left-pad/.DS_Store" ]
}

@test "a process working in the project marks it busy; Vole's own shells do not" {
    make_node_project "$HOME/www/busy"
    make_node_project "$HOME/www/idle"
    (cd "$HOME/www/busy" && exec sleep 30) &
    OWNER_PID=$!
    sleep 0.2
    mkdir -p "$HOME/www/mono/packages/web"
    echo '{}' > "$HOME/www/mono/package.json"
    make_node_project "$HOME/www/mono/packages/web"
    (cd "$HOME/www" && exec sleep 30) &
    SHELF_PID=$!
    (cd "$HOME/www/mono" && exec sleep 30) &
    MONO_PID=$!
    make_node_project "$HOME/www/py"
    (cd / && VIRTUAL_ENV="$HOME/www/py/.venv" exec sleep 30) &
    VENV_PID=$!
    sleep 0.2
    purge_run 'cd "$HOME/www/idle"; mole_purge_proc_snapshot
        for n in busy idle mono/packages/web py; do mole_purge_project_busy "$HOME/www/$n" "$HOME/www" && echo "$n=busy" || echo "$n=free"; done
        mole_purge_project_busy "$HOME/www/mono/packages/web" "$HOME/www/mono" && echo "mono-as-root=busy"
        MOLE_PURGE_PROC_OK=false; mole_purge_project_busy "$HOME/www/idle" "$HOME/www" && echo "noproc=busy"'
    kill "$MONO_PID" "$VENV_PID" "$SHELF_PID" 2> /dev/null || true
    [[ "$output" == *"mono-as-root=busy"* ]]
    [[ "$output" == *"busy=busy"* ]]
    [[ "$output" == *"idle=free"* ]]
    [[ "$output" == *"mono/packages/web=busy"* ]]
    [[ "$output" == *"py=busy"* ]]
    [[ "$output" == *"noproc=busy"* ]]
}

@test "a dev server in one workspace package keeps the other packages' node_modules" {
    mkdir -p "$HOME/www/ws/apps/docs" "$HOME/www/ws/packages/ui"
    echo 'packages: [apps/*, packages/*]' > "$HOME/www/ws/pnpm-workspace.yaml"
    make_node_project "$HOME/www/ws/packages/ui"
    make_node_project "$HOME/www/plain/a"
    mkdir -p "$HOME/www/plain/b"
    echo '{}' > "$HOME/www/plain/package.json"
    (cd "$HOME/www/ws/apps/docs" && exec sleep 30) &
    DOCS_PID=$!
    (cd "$HOME/www/plain/b" && exec sleep 30) &
    B_PID=$!
    sleep 0.2
    purge_run 'mole_purge_proc_snapshot
        mole_purge_project_busy "$HOME/www/ws/packages/ui" "$HOME/www" && echo ui=busy || echo ui=free
        mole_purge_project_busy "$HOME/www/plain/a" "$HOME/www" && echo a=busy || echo a=free'
    kill "$DOCS_PID" "$B_PID" 2> /dev/null || true
    [[ "$output" == *"ui=busy"* ]]
    [[ "$output" == *"a=free"* ]]
}

@test "roots: config paths with ~, never / or the home itself, nested roots folded, unreadable file refused" {
    mkdir -p "$HOME/www/inner" "$HOME/work" "$HOME/.config/vole"
    printf '%s\n' '# comment' '~/www' '~/www/inner' "$HOME/work" '/' '~' '~/missing' "$(dirname "$HOME")" > "$HOME/.config/vole/purge_paths"
    purge_run 'mole_purge_load_roots; printf "root=%s\n" "${MOLE_PURGE_ROOTS[@]}"; echo "config=$MOLE_PURGE_ROOTS_FROM_CONFIG"'
    [ "$status" -eq 0 ]
    [ "$(grep -c '^root=' <<< "$output")" -eq 2 ]
    [[ "$output" == *"root=$HOME/www"* ]]
    [[ "$output" == *"root=$HOME/work"* ]]
    [[ "$output" == *"config=true"* ]]
    chmod 000 "$HOME/.config/vole/purge_paths"
    purge_run 'rc=0; mole_purge_load_roots || rc=$?; echo "rc=$rc"'
    [[ "$output" == *"rc=2"* ]]
}

@test "roots: discovery finds project folders in home and skips media, GOPATH and dot folders" {
    mkdir -p "$HOME/stuff/app" "$HOME/go/pkg/mod/x" "$HOME/Music/band" "$HOME/.hidden/app"
    echo '{}' > "$HOME/stuff/app/package.json"
    echo x > "$HOME/go/pkg/mod/x/go.mod"
    echo '{}' > "$HOME/Music/band/package.json"
    echo '{}' > "$HOME/.hidden/app/package.json"
    purge_run 'mole_purge_load_roots; printf "root=%s\n" "${MOLE_PURGE_ROOTS[@]}"'
    [[ "$output" == *"root=$HOME/stuff"* ]]
    [[ "$output" != *"root=$HOME/go"* ]]
    [[ "$output" != *"root=$HOME/Music"* ]]
    [[ "$output" != *".hidden"* ]]
}

@test "purge path records never split a project across lines" {
    mkdir -p "$HOME/www/"$'first\nsecond'"/target" "$HOME/www/normal app/target"
    purge_run 'mole_purge_walk "$HOME/www"'
    [ "$status" -eq 0 ]
    [ "$output" = "$HOME/www/normal app/target" ]
}

@test "purge path records never redirect a resolved root to a shorter sibling" {
    mkdir -p "$HOME/.config/vole" "$HOME/code" "$HOME/code"$'\n' "$HOME/other"
    ln -s "$HOME/code"$'\n' "$HOME/alias"
    printf '%s\n' "$HOME/alias" "$HOME/other" > "$HOME/.config/vole/purge_paths"
    purge_run 'mole_purge_load_roots; printf "%s\n" "${MOLE_PURGE_ROOTS[@]}"'
    [ "$status" -eq 0 ]
    [ "$output" = "$HOME/other" ]
}

@test "walk: stops at matched folders and skips dot folders that are not targets" {
    make_node_project "$HOME/www/app"
    mkdir -p "$HOME/www/app/node_modules/pkg/node_modules" "$HOME/www/app/.github/build" "$HOME/www/app/.next"
    purge_run 'mole_purge_walk "$HOME/www" | sort'
    [[ "$output" == *"$HOME/www/app/node_modules"* ]]
    [[ "$output" == *"$HOME/www/app/.next"* ]]
    [[ "$output" != *"pkg/node_modules"* ]]
    [[ "$output" != *".github"* ]]
}

@test "a hand-named folder outside a git repository is never offered" {
    mkdir -p "$HOME/tools/cli/dist" "$HOME/tools/cli/node_modules"
    echo '{}' > "$HOME/tools/cli/package.json"
    # Dotfiles kept as a repository at the home itself do not count.
    git -C "$HOME" init -q
    purge_run 'echo "dist=$(mole_purge_refusal "$HOME/tools/cli/dist")"'
    [[ "$output" == *"dist=not in a git repository"* ]]
}

@test "the removal sink checks identity, root, links and ownership again" {
    make_node_project "$HOME/www/app"
    root="$HOME/www"
    mkdir -p "$TEST_ROOT/elsewhere/app"
    make_node_project "$TEST_ROOT/elsewhere/app"
    ln -s "$TEST_ROOT/elsewhere" "$HOME/www/link"
    purge_run 'p="$HOME/www/app/node_modules"; id=$(mole_purge_identity "$p")
        mole_artifact_path_ok "$p" "$HOME/www" "1:1" && echo wrong-id=ok || echo wrong-id=refused
        mole_artifact_path_ok "$p" "$HOME/other" "$id" && echo wrong-root=ok || echo wrong-root=refused
        l="$HOME/www/link/app/node_modules"; lid=$(mole_purge_identity "$l")
        mole_artifact_path_ok "$l" "$HOME/www" "$lid" && echo link=ok || echo link=refused
        mole_artifact_path_ok "$p" "$HOME/www" "$id" && echo right=ok || echo right=refused'
    [[ "$output" == *"wrong-id=refused"* ]]
    [[ "$output" == *"wrong-root=refused"* ]]
    [[ "$output" == *"link=refused"* ]]
    [[ "$output" == *"right=ok"* ]]
    [ -d "$TEST_ROOT/elsewhere/app/node_modules" ]
}

@test "the removal sink refuses a folder holding a bind mount from the same filesystem" {
    make_node_project "$HOME/www/app"
    make_node_project "$HOME/www/other"
    mkdir -p "$HOME/www/app/node_modules/.cache/data"
    printf '41 1 259:2 / / rw - ext4 /dev/vda2 rw\n41 1 259:2 /victim %s rw - ext4 /dev/vda2 rw\n' \
        "$(readlink -f -- "$HOME/www/app/node_modules/.cache/data")" > "$TEST_ROOT/mountinfo"
    purge_run '_MOLE_MOUNTINFO="'"$TEST_ROOT"'/mountinfo"
        p="$HOME/www/app/node_modules"; id=$(mole_purge_identity "$p")
        mole_artifact_path_ok "$p" "$HOME/www" "$id" && echo bound=ok || echo bound=refused
        rc=0; mole_remove_artifact "$p" "$HOME/www" "$id" || rc=$?; echo "bound-rc=$rc"
        q="$HOME/www/other/node_modules"; qid=$(mole_purge_identity "$q")
        mole_artifact_path_ok "$q" "$HOME/www" "$qid" && echo plain=ok || echo plain=refused'
    [[ "$output" == *"bound=refused"* ]]
    [[ "$output" == *"bound-rc=1"* ]]
    [[ "$output" == *"plain=ok"* ]]
    [ -d "$HOME/www/app/node_modules/.cache/data" ]
}

@test "vole purge --paths names a default folder that exists and no listed folder covers" {
    mkdir -p "$HOME/work/client" "$HOME/dev" "$HOME/Projects/app" "$HOME/.config/vole"
    printf '%s\n' '~/work' '~/Projects' > "$HOME/.config/vole/purge_paths"
    purge_run 'show_paths < /dev/null'
    [ "$status" -eq 0 ]
    [[ "$output" == *"~/work"* ]]
    [[ "$output" == *"~/dev, not in your config"* ]]
    # A default the config lists, and one that does not exist, get no note.
    [[ "$output" != *"Projects, not in your config"* ]]
    [[ "$output" != *"~/www"* ]]
}

@test "vole purge --paths adds no note while the folders are found automatically" {
    mkdir -p "$HOME/dev"
    purge_run 'show_paths < /dev/null'
    [ "$status" -eq 0 ]
    [[ "$output" != *"not in your config"* ]]
}

@test "vole purge: outside a terminal it needs --yes or --dry-run" {
    make_node_project "$HOME/www/app"
    run bash "$REPO/vole" purge < /dev/null
    [ "$status" -eq 1 ]
    [[ "$output" == *"needs a terminal"* ]]
    [ -d "$HOME/www/app/node_modules" ]
}

@test "vole purge --dry-run lists what would go and keeps everything" {
    make_node_project "$HOME/www/old"
    make_node_project "$HOME/www/new"
    touch "$HOME/www/new/node_modules"
    run bash "$REPO/vole" purge --dry-run < /dev/null
    [ "$status" -eq 0 ]
    [[ "$output" == *"~/www/old"*"node_modules"*"dry"* ]]
    [[ "$output" == *"~/www/new"*"changed this week, kept unless picked"* ]]
    [[ "$output" == *"Would free:"*"1 folder"* ]]
    [ -d "$HOME/www/old/node_modules" ]
    [ ! -s "$HOME/.local/state/vole/operations.log" ]
}

@test "a refusal probe that prints nothing keeps the folder" {
    make_node_project "$HOME/www/app"
    purge_run 'mole_purge_refusal() { return 0; }; P_PATH=("$HOME/www/app/node_modules"); P_ROOT=("$HOME/www"); P_STATE=(old)
        mole_purge_proc_snapshot; r=$(recheck 0) || echo "kept=$r"'
    [[ "$output" == *"kept=could not be checked"* ]]
}

@test "vole purge --yes removes old build output, keeps recent and busy projects, logs each" {
    make_node_project "$HOME/www/old"
    make_node_project "$HOME/www/new"
    make_node_project "$HOME/www/busy"
    touch "$HOME/www/new/node_modules/left-pad/index.js" "$HOME/www/new/node_modules/.package-lock.json"
    (cd "$HOME/www/busy" && exec sleep 30) &
    OWNER_PID=$!
    sleep 0.2
    mkdir -p "$HOME/.cache/vole/analyzer"
    touch "$HOME/.cache/vole/analyzer/ab.cache"
    run bash "$REPO/vole" purge --yes < /dev/null
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/www/old/node_modules" ]
    # Analyze measures again.
    [ ! -e "$HOME/.cache/vole/analyzer/ab.cache" ]
    [ -f "$HOME/www/old/package.json" ]
    [ -d "$HOME/www/new/node_modules" ]
    [ -d "$HOME/www/busy/node_modules" ]
    [[ "$output" == *"Purge complete"* ]]
    grep -q "\[purge run=[0-9-]*\] REMOVED $HOME/www/old/node_modules (" "$HOME/.local/state/vole/operations.log"
    run bash "$REPO/vole" history --json
    [ "$status" -eq 0 ]
    [[ "$output" == *'"command": "purge"'*'"removed": 1'* ]]
}

@test "vole purge --yes: a folder that changed after the scan is kept" {
    make_node_project "$HOME/www/app"
    # A busy or incomplete process snapshot would short-circuit the age recheck.
    purge_run 'mole_purge_other_pids() { echo "$MOLE_PURGE_PIDS_DONE"; }
        DRY_RUN=false; ASSUME_YES=true; scan
        [[ "${P_STATE[0]}" == old ]] || exit 1
        touch "$HOME/www/app/node_modules/.package-lock.json" "$HOME/www/app/node_modules/left-pad/index.js"
        mole_purge_proc_snapshot; r=$(recheck 0) || echo "kept=$r"'
    [[ "$output" == *"kept=changed since the scan"* ]]
    [ -d "$HOME/www/app/node_modules" ]
}

@test "a process elsewhere holding one file of a project keeps the project busy" {
    mkdir -p "$HOME/www/held/dist" "$HOME/www/idle/dist" "$HOME/elsewhere"
    : > "$HOME/www/held/dist/server.log"
    (cd "$HOME/elsewhere" && exec 3< "$HOME/www/held/dist/server.log" && exec sleep 30) &
    local holder=$!
    sleep 0.2
    purge_run 'mole_purge_proc_snapshot
        for n in held idle; do mole_purge_project_busy "$HOME/www/$n" "$HOME/www" && echo "busy $n"; done; true'
    kill "$holder" 2> /dev/null || true
    wait "$holder" 2> /dev/null || true
    [ "$status" -eq 0 ]
    [[ "$output" == *"busy held"* ]]
    [[ "$output" != *"busy idle"* ]]
}

@test "a library mapped from a project keeps the project busy after its handle closed" {
    command -v python3 > /dev/null 2>&1 || skip "python3 not available"
    mkdir -p "$HOME/www/mapped/target" "$HOME/www/idle/target" "$HOME/elsewhere"
    head -c 4096 /dev/zero > "$HOME/www/mapped/target/libheld.so"
    # The executable sits outside the project, the path is in no argument and the
    # file handle is closed, so only the mapping shows it.
    # Python's own mmap keeps a duplicate descriptor, so this calls libc directly.
    (cd "$HOME/elsewhere" && HELD_LIBRARY="$HOME/www/mapped/target/libheld.so" exec python3 -c 'import ctypes,os,time
libc=ctypes.CDLL(None); libc.mmap.restype=ctypes.c_void_p
libc.mmap.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_long]
fd=os.open(os.environ["HELD_LIBRARY"],os.O_RDONLY); libc.mmap(None,4096,1,2,fd,0); os.close(fd); time.sleep(30)') &
    local holder=$!
    sleep 0.5
    grep -q libheld "/proc/$holder/maps"
    run bash -c "find /proc/$holder/fd -mindepth 1 -maxdepth 1 -type l -printf '%l\n' | grep libheld"
    [ "$status" -ne 0 ]
    purge_run 'mole_purge_proc_snapshot; echo "ok=$MOLE_PURGE_PROC_OK"
        for n in mapped idle; do mole_purge_project_busy "$HOME/www/$n" "$HOME/www" && echo "busy $n"; done; true'
    kill "$holder" 2> /dev/null || true
    wait "$holder" 2> /dev/null || true
    [[ "$output" == *"ok=true"* ]]
    [[ "$output" == *"busy mapped"* ]]
    [[ "$output" != *"busy idle"* ]]
}

@test "relative process arguments use each process cwd and keep sibling projects idle" {
    local proc="$HOME/proc"
    mkdir -p "$proc"/{self,11,12,13} "$HOME/www/tools" "$HOME/other"
    ln -s "$HOME/www" "$proc/11/cwd"
    ln -s "$HOME/www/tools" "$proc/12/cwd"
    printf '%s\0' node './app one/dist/start.js' '--config=lib//config.json' > "$proc/11/cmdline"
    printf '%s\0' python '../web/./main.py' 'https://example.org' > "$proc/12/cmdline"
    # No cwd available for pid 13. Never borrow the previous cwd.
    printf '%s\0' node '../idle/main.js' "$HOME/www/absolute/main.js" > "$proc/13/cmdline"
    purge_run '
        _MOLE_PROC_ROOT="$HOME/proc"
        mole_purge_other_pids() { printf "%s\n" 11 12 13 done; }
        mole_purge_proc_holders() { printf "%s\0" "$MOLE_PURGE_HOLDERS_DONE"; }
        mole_purge_proc_snapshot
        for project in "app one" lib web idle absolute app library; do
            if mole_purge_project_busy "$HOME/www/$project" "$HOME/www"; then
                echo "$project"
            fi
        done
    '
    [ "$status" -eq 0 ]
    [ "$output" = $'app one\nlib\nweb\nabsolute' ]
}

@test "a process that vanished does not lose what the others hold" {
    mkdir -p "$HOME/www/held/dist" "$HOME/elsewhere"
    : > "$HOME/www/held/dist/server.log"
    (cd "$HOME/elsewhere" && exec 3< "$HOME/www/held/dist/server.log" && exec sleep 30) &
    local holder=$!
    sleep 0.2
    purge_run 'mole_purge_other_pids() { printf "%s\n" 4194000 "'"$holder"'" done; }
        mole_purge_proc_snapshot; echo "rc=$? ok=$MOLE_PURGE_PROC_OK"
        mole_purge_project_busy "$HOME/www/held" "$HOME/www" && echo busy; true'
    kill "$holder" 2> /dev/null || true
    wait "$holder" 2> /dev/null || true
    [[ "$output" == *"rc=0 ok=true"* ]]
    [[ "$output" == *busy* ]]
}

@test "an unfinished holder scan fails the snapshot, so every project reads busy" {
    mkdir -p "$HOME/www/idle/dist"
    for tool in xargs timeout sort find cat; do
        printf '#!/bin/sh\nexit 127\n' > "$TEST_ROOT/bin/$tool"
        chmod +x "$TEST_ROOT/bin/$tool"
        purge_run 'set +e; mole_purge_proc_snapshot; echo "rc=$? ok=$MOLE_PURGE_PROC_OK"
            mole_purge_project_busy "$HOME/www/idle" "$HOME/www" && echo busy'
        [[ "$output" == *"rc=2 ok=false"* ]] || { echo "$tool: $output"; return 1; }
        [[ "$output" == *busy* ]]
        rm -f "$TEST_ROOT/bin/$tool"
    done
}

@test "status fields come from one read: Uid and PPid, a missing line, an unreadable file" {
    local proc="$TEST_ROOT/proc"
    mkdir -p "$proc/7" "$proc/8"
    printf 'Name:\tbash\nUmask:\t0022\nState:\tS (sleeping)\nPPid:\t4242\nUid:\t1000\t1001\t1002\t1003\n' > "$proc/7/status"
    printf 'Name:\tsecret\nUid:\t1000\t1000\n' > "$proc/8/status"
    chmod 000 "$proc/8/status"
    purge_run 'set +e
        u=""; mole_proc_status_field "'"$proc"'/7" Uid u; echo "uid=$? [$u]"
        p=""; mole_proc_status_field "'"$proc"'/7" PPid p; echo "ppid=$? [$p]"
        g=""; mole_proc_status_field "'"$proc"'/7" Groups g; echo "missing=$?"
        r=""; mole_proc_status_field "'"$proc"'/8" Uid r; echo "unreadable=$?"'
    chmod 644 "$proc/8/status"
    [[ "$output" == *"uid=0 [1000]"* ]]
    [[ "$output" == *"ppid=0 [4242]"* ]]
    [[ "$output" == *"missing=1"* ]]
    [[ "$output" == *"unreadable=1"* ]]
}

@test "no code reads a /proc status file line by line, only mole_proc_status_field" {
    # A while-read loop seeks back after every line, and /proc rebuilds status
    # on every read, so a running process's Uid: line can be skipped.
    run bash -c "grep -rn '/status\"' '$REPO/lib' '$REPO/bin' | grep -Ev '^[^:]+:[0-9]+:[[:space:]]*#'"
    [ "$status" -eq 0 ]
    [ "${#lines[@]}" -eq 1 ]
    [[ "${lines[0]}" == *"/lib/core/base.sh:"*"mapfile -t _lines"* ]]
}

@test "a process whose owner cannot be read, or a cut pid list, fails the snapshot" {
    local proc="$TEST_ROOT/proc"
    mkdir -p "$proc/self" "$proc/4100"
    printf 'Name:\tsecret\nUid:\t%s\t%s\n' "$(id -u)" "$(id -u)" > "$proc/4100/status"
    chmod 000 "$proc/4100/status"
    purge_run '_MOLE_PROC_ROOT="'"$proc"'"; set +e
        mole_purge_pid_mine "'"$proc"'/4100"; echo "unreadable=$?"
        mole_purge_pid_mine "'"$proc"'/4199"; echo "gone=$?"
        mole_purge_proc_snapshot; echo "rc=$? ok=$MOLE_PURGE_PROC_OK"
        mole_purge_other_pids() { printf "%s\n" 4100; }
        mole_purge_proc_snapshot; echo "cut rc=$? ok=$MOLE_PURGE_PROC_OK"'
    chmod 644 "$proc/4100/status"
    [[ "$output" == *"unreadable=2"* ]]
    [[ "$output" == *"gone=1"* ]]
    [[ "$output" == *"
rc=2 ok=false"* ]]
    [[ "$output" == *"cut rc=2 ok=false"* ]]
}

@test "only an exited or refused process may fail a listing" {
    purge_run 'errors="$HOME/errors"; check() { printf "%s\n" "$1" > "$errors"; mole_purge_listing_finished "$2" "$errors" && echo finished || echo failed; }
        : > "$errors"; mole_purge_listing_finished 123 "$errors" && echo finished || echo failed
        check "find: /proc/9/fd: Permission denied" 123
        check "cat: /proc/9/maps: No such process" 123
        check "find: /proc/9/fd: Too many open files" 123
        check "sh: 1: exec: find: not found" 123
        check "" 0
        check "cat: /proc/9/maps: No such process" 124'
    [ "${lines[0]}" = failed ]
    [ "${lines[1]}" = finished ]
    [ "${lines[2]}" = finished ]
    [ "${lines[3]}" = failed ]
    [ "${lines[4]}" = failed ]
    [ "${lines[5]}" = finished ]
    [ "${lines[6]}" = failed ]
}

@test "menu search matches every word in any order" {
    run python3 "$MOLE_TEST_REPO/tests/menu_search_pty.py"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
}

@test "mole_purge_node_modules_kept ignores top-level Vite and vitest caches" {
    local proj="$HOME/vite-proj"
    mkdir -p "$proj/node_modules/.vite" "$proj/node_modules/.vite-temp" "$proj/node_modules/.vitest-cache"
    : > "$proj/package-lock.json"
    touch -t 202601010000 "$proj/node_modules/.package-lock.json"
    touch -t 202606010000 "$proj/node_modules/.vite/deps.js" "$proj/node_modules/.vite-temp/cfg.mjs" "$proj/node_modules/.vitest-cache/mod.json"

    purge_run '
        mole_purge_node_modules_kept "'"$proj"'/node_modules" && echo kept || echo cleanable
        touch -t 202606010000 "'"$proj"'/node_modules/real-edit.js"
        mole_purge_node_modules_kept "'"$proj"'/node_modules" && echo kept || echo cleanable
    '
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ "${lines[0]}" = "cleanable" ]
    [ "${lines[1]}" = "kept" ]
}

@test "mole_purge_load_roots skips home-root cloud sync folders during auto-discovery" {
    local d
    for d in Dropbox OneDrive MEGA Nextcloud "Nutstore Files" pCloudDrive; do
        mkdir -p "$HOME/$d/repo"
        : > "$HOME/$d/repo/package.json"
    done
    mkdir -p "$HOME/MyWork/repo"
    : > "$HOME/MyWork/repo/package.json"

    purge_run '
        mole_purge_load_roots
        printf "%s\n" "${MOLE_PURGE_ROOTS[@]}"
    '
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"$HOME/MyWork"* ]]
    for d in Dropbox OneDrive MEGA Nextcloud "Nutstore Files" pCloudDrive; do
        [[ "$output" != *"$HOME/$d"* ]] || { echo "unexpected sync root: $d"; return 1; }
    done
}

@test "mole_purge_target_of matches mole_purge_target_table and mole_dir_has_cachedir_tag validates tags without head" {
    mkdir -p "$HOME/tag_ok" "$HOME/tag_exact" "$HOME/tag_bad" "$HOME/tag_link"
    printf 'Signature: 8a477f597d28d172789f06886806bc55\n# comment\n' > "$HOME/tag_ok/CACHEDIR.TAG"
    printf 'Signature: 8a477f597d28d172789f06886806bc55' > "$HOME/tag_exact/CACHEDIR.TAG"
    printf 'Signature: 00000000000000000000000000000000\n' > "$HOME/tag_bad/CACHEDIR.TAG"
    ln -s "$HOME/tag_ok/CACHEDIR.TAG" "$HOME/tag_link/CACHEDIR.TAG"

    purge_run '
        while IFS="|" read -r name want; do
            sample="$name"
            [[ "$sample" == "cmake-build-*" ]] && sample="cmake-build-debug"
            mole_purge_target_of "/tmp/$sample" || { echo "missing=$name"; exit 1; }
            [[ "$MOLE_PURGE_EVIDENCE" == "$want" ]] || { echo "mismatch=$name:$MOLE_PURGE_EVIDENCE"; exit 1; }
        done < <(mole_purge_target_table)
        mole_purge_target_of "/tmp/not_a_target" && { echo "unexpected=match"; exit 1; }
        mole_dir_has_cachedir_tag "$HOME/tag_ok" || { echo "tag_ok=fail"; exit 1; }
        mole_dir_has_cachedir_tag "$HOME/tag_exact" || { echo "tag_exact=fail"; exit 1; }
        mole_dir_has_cachedir_tag "$HOME/tag_bad" && { echo "tag_bad=pass"; exit 1; }
        mole_dir_has_cachedir_tag "$HOME/tag_link" && { echo "tag_link=pass"; exit 1; }
        echo "all_ok"
    '
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"all_ok"* ]]
}

@test "purge scan discards failed walks but keeps complete sibling roots" {
    purge_run '
        mole_purge_load_roots() { MOLE_PURGE_ROOTS=(slow good failed); }
        mole_purge_proc_snapshot() { return 1; }
        mole_snapshot_state() { return 1; }
        mole_purge_walk() {
            echo "$1/project/target"
            case "$1" in
                slow) return 124 ;;
                failed) return 127 ;;
            esac
        }
        mole_purge_refusal() { echo ok; }
        mole_purge_identity() { echo identity; }
        mole_purge_size_kb() { echo 42; }
        scan
        echo "paths=${P_PATH[*]} roots=${P_ROOT[*]}"
        echo "slow=${SCAN_INCOMPLETE[*]} failed=${SCAN_WALK_FAILED[*]}"
    '
    [ "$status" -eq 0 ]
    [[ "$output" == *"paths=good/project/target roots=good"* ]]
    [[ "$output" == *"slow=slow failed=failed"* ]]
}

@test "mole_purge_walk propagates signals and tool failures instead of returning 0" {
    mkdir -p "$HOME/www"
    purge_run '
        for code in 1 124 127 137; do
            timeout() { return "$FAKE_RC"; }
            FAKE_RC=$code
            rc=0
            mole_purge_walk "$HOME/www" || rc=$?
            echo "in=$code out=$rc"
        done
    '
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"in=1 out=0"* ]]
    [[ "$output" == *"in=124 out=124"* ]]
    [[ "$output" == *"in=127 out=127"* ]]
    [[ "$output" == *"in=137 out=137"* ]]
}

@test "vole purge --dry-run exits with signal status instead of misreporting unreadable config" {
    make_node_project "$HOME/www/app"
    mkdir -p "$TEST_ROOT/bin"
    cat > "$TEST_ROOT/bin/timeout" << 'EOF'
#!/bin/bash
exit 137
EOF
    chmod +x "$TEST_ROOT/bin/timeout"
    PATH="$TEST_ROOT/bin:$PATH" run bash "$REPO/vole" purge --dry-run < /dev/null
    [ "$status" -eq 137 ]
    [[ "$output" != *"Cannot read"* ]]
    [[ "$output" != *"No build output to remove"* ]]
}

@test "config IO: an unresolved purge file never enables default discovery" {
    mkdir -p "$HOME/.config/vole" "$HOME/Projects"
    ln -s "$HOME/missing" "$HOME/.config/vole/purge_paths"
    purge_run 'rc=0; mole_purge_load_roots || rc=$?; echo "$rc:${#MOLE_PURGE_ROOTS[@]}"'
    [ "$output" = "2:0" ]
    printf '~/Projects' > "$HOME/missing"
    purge_run 'mole_purge_load_roots; echo "$MOLE_PURGE_ROOTS_FROM_CONFIG:${MOLE_PURGE_ROOTS[0]}"'
    [ "$output" = "true:$HOME/Projects" ]
}

@test "config IO: a failed purge file read never scans a partial list" {
    mkdir -p "$HOME/.config/vole" "$HOME/Projects"
    echo '~/Projects' > "$HOME/.config/vole/purge_paths"
    purge_run '
        cat() { echo "$HOME/Projects"; return 1; }
        rc=0
        mole_purge_load_roots || rc=$?
        echo "$rc:${#MOLE_PURGE_ROOTS[@]}"
    '
    [ "$output" = "2:0" ]
}

@test "source git reports as new keeps build, dist, vendor and target, committed repository or not" {
    local repo
    for repo in fresh committed; do
        mkdir -p "$HOME/www/$repo"/{build,dist,vendor/mylib,target}
        echo '{}' > "$HOME/www/$repo/package.json"
        echo '{}' > "$HOME/www/$repo/composer.json"
        echo x > "$HOME/www/$repo/Cargo.toml"
        echo src > "$HOME/www/$repo/build/deploy.sh"
        echo src > "$HOME/www/$repo/dist/main.py"
        echo src > "$HOME/www/$repo/vendor/mylib/patch.php"
        echo src > "$HOME/www/$repo/target/notes.rs"
        git -C "$HOME/www/$repo" init -q
    done
    git -C "$HOME/www/committed" add package.json
    git -C "$HOME/www/committed" -c user.name=t -c user.email=t@invalid commit -qm x
    age "$HOME/www"
    run bash "$REPO/vole" purge --yes < /dev/null
    [ "$status" -eq 0 ]
    for repo in fresh committed; do
        [ -f "$HOME/www/$repo/build/deploy.sh" ]
        [ -f "$HOME/www/$repo/dist/main.py" ]
        [ -f "$HOME/www/$repo/vendor/mylib/patch.php" ]
        [ -f "$HOME/www/$repo/target/notes.rs" ]
    done
    # The same folder in .gitignore is build output again.
    printf '%s\n' /dist > "$HOME/www/fresh/.gitignore"
    purge_run 'echo "dist=$(mole_purge_refusal "$HOME/www/fresh/dist")"; echo "build=$(mole_purge_refusal "$HOME/www/fresh/build")"'
    [ "$output" = $'dist=ok\nbuild=holds tracked or authored files' ]
}

@test "Terraform state keeps .terragrunt-cache; the backend pointer in .terraform does not" {
    local n
    for n in local backup remote; do
        mkdir -p "$HOME/www/$n/.terragrunt-cache/a/b/.terraform"
        echo x > "$HOME/www/$n/terragrunt.hcl"
        echo '{}' > "$HOME/www/$n/.terragrunt-cache/a/b/.terraform/terraform.tfstate"
    done
    echo '{}' > "$HOME/www/local/.terragrunt-cache/a/b/terraform.tfstate"
    echo '{}' > "$HOME/www/backup/.terragrunt-cache/a/b/terraform.tfstate.backup"
    purge_run 'for n in local backup remote; do echo "$n=$(mole_purge_refusal "$HOME/www/$n/.terragrunt-cache")"; done'
    [ "$output" = $'local=holds tracked or authored files\nbackup=holds tracked or authored files\nremote=ok' ]
}

@test "a project its repository ignores keeps vendor, build and dist" {
    local site="$HOME/www/site" plugin="$HOME/www/site/wp-content/plugins/shop" d
    mkdir -p "$plugin"/{vendor,build,dist,node_modules} "$site/app/dist"
    echo '{}' > "$plugin/package.json"
    echo '{}' > "$plugin/composer.json"
    echo '{}' > "$site/app/package.json"
    echo shipped | tee "$plugin/vendor/autoload.php" "$plugin/build/a.js" "$plugin/dist/a.js" "$site/app/dist/a.js" > /dev/null
    printf '%s\n' 'wp-content/plugins/' dist > "$site/.gitignore"
    git -C "$site" init -q
    purge_run 'for d in wp-content/plugins/shop/{vendor,build,dist} app/dist; do echo "${d##*/}=$(mole_purge_refusal "$HOME/www/site/$d")"; done'
    [ "$output" = $'vendor=holds tracked or authored files\nbuild=holds tracked or authored files\ndist=holds tracked or authored files\ndist=ok' ]
}

@test "a workspace member named target is source, not Cargo or Maven output" {
    mkdir -p "$HOME/www"/{crate,plainsrc,real}/target
    touch "$HOME/www"/{crate,plainsrc,real}/Cargo.toml "$HOME/www/crate/target/Cargo.toml"
    mkdir "$HOME/www/plainsrc/target/src" "$HOME/www/real/target/debug"
    echo '{}' > "$HOME/www/real/target/.rustc_info.json"
    purge_run 'for n in crate plainsrc real; do echo "$n=$(mole_purge_refusal "$HOME/www/$n/target")"; done'
    [ "$output" = $'crate=not build output\nplainsrc=not build output\nreal=ok' ]
}

@test "outside git, target needs the marks Cargo or Maven leaves in it" {
    local n
    for n in crate notes cargo maven mixed; do mkdir -p "$HOME/www/$n/target/x/src"; done
    touch "$HOME/www"/{crate,cargo}/Cargo.toml "$HOME/www"/{notes,maven,mixed}/pom.xml
    touch "$HOME/www/crate/target/x/Cargo.toml" "$HOME/www/crate/target/x/src/main.rs" "$HOME/www/notes/target/notes.md"
    echo 'Signature: 8a477f597d28d172789f06886806bc55' | tee "$HOME/www/cargo/target/CACHEDIR.TAG" > "$HOME/www/mixed/target/CACHEDIR.TAG"
    mkdir "$HOME/www/maven/target/classes"
    purge_run 'for n in crate notes cargo maven mixed; do echo "$n=$(mole_purge_refusal "$HOME/www/$n/target")"; done'
    [ "$output" = $'crate=not build output\nnotes=not build output\ncargo=ok\nmaven=ok\nmixed=not build output' ] || { echo "$output"; return 1; }
}

@test "a hand-written cmake-build- folder is source, inside and outside git" {
    local p
    for p in plain repo; do
        mkdir -p "$HOME/www/$p"/cmake-build-{support,debug,new}
        echo x > "$HOME/www/$p/CMakeLists.txt"
        echo x > "$HOME/www/$p/cmake-build-support/toolchain.cmake"
        echo x | tee "$HOME/www/$p/cmake-build-debug/CMakeCache.txt" > "$HOME/www/$p/cmake-build-new/CMakeCache.txt"
    done
    echo cmake-build-debug/ > "$HOME/www/repo/.gitignore"
    git -C "$HOME/www/repo" init -q
    git -C "$HOME/www/repo" add CMakeLists.txt .gitignore
    age "$HOME/www"
    purge_run 'for d in {plain,repo}/cmake-build-{support,debug,new}; do echo "$d=$(mole_purge_refusal "$HOME/www/$d")"; done'
    [ "$output" = 'plain/cmake-build-support=not build output
plain/cmake-build-debug=ok
plain/cmake-build-new=ok
repo/cmake-build-support=not build output
repo/cmake-build-debug=ok
repo/cmake-build-new=holds tracked or authored files' ] || { echo "$output"; return 1; }
    run bash "$REPO/vole" purge --yes < /dev/null
    [ -f "$HOME/www/plain/cmake-build-support/toolchain.cmake" ]
    [ -f "$HOME/www/repo/cmake-build-support/toolchain.cmake" ]
    [ ! -e "$HOME/www/plain/cmake-build-debug" ]
}

# ignored_project <name> <.gitignore line>...: a repository whose folders hold
# files git does not report, with package.json committed by force.
ignored_project() {
    local p="$HOME/www/$1"
    shift
    mkdir -p "$p"/{build,dist}
    echo '{}' > "$p/package.json"
    echo src | tee "$p/build/deploy.sh" > "$p/dist/a.js"
    printf '%s\n' "$@" > "$p/.gitignore"
    git -C "$p" init -q
    git -C "$p" add -f package.json .gitignore
}

@test "build output is what a .gitignore rule names, not what falls under a rule for everything" {
    ignored_project allow '*' '!*/' '!.gitignore' '!package.json'
    ignored_project toplevel '/*' '!/package.json'
    ignored_project bytype '*.sh' '*.js'
    ignored_project named 'build/' '/dist'
    ignored_project content 'build/*' 'dist/**'
    ignored_project shape '[Bb]uild*/' '**/dist'
    ignored_project own 'build'
    # uv and Hatch put this into the dist/ they make.
    echo '*' > "$HOME/www/own/dist/.gitignore"
    purge_run 'for n in allow toplevel bytype named content shape own; do
        echo "$n=$(mole_purge_refusal "$HOME/www/$n/build"),$(mole_purge_refusal "$HOME/www/$n/dist")"; done'
    kept="holds tracked or authored files"
    [ "$output" = "allow=$kept,$kept
toplevel=$kept,$kept
bytype=$kept,$kept
named=ok,ok
content=ok,ok
shape=ok,ok
own=ok,ok" ] || { echo "$output"; return 1; }
}

@test "a plugin its repository ignores keeps its folders after a file was added by force, and so does a new one" {
    local rule plugin
    for rule in 'plugins/' 'plugins/*/*'; do
        rm -rf "$HOME/www/site"
        plugin="$HOME/www/site/plugins/shop"
        mkdir -p "$plugin"/{vendor,build,dist} "$HOME/www/site/tools/unpacked/dist"
        echo '{}' | tee "$plugin/package.json" "$HOME/www/site/tools/unpacked/package.json" > "$plugin/composer.json"
        echo shipped | tee "$plugin"/{vendor,build,dist}/a > "$HOME/www/site/tools/unpacked/dist/a"
        printf '%s\n' "$rule" dist > "$HOME/www/site/.gitignore"
        git -C "$HOME/www/site" init -q
        git -C "$HOME/www/site" add .gitignore
        purge_run 'for d in plugins/shop/{vendor,build} tools/unpacked/dist; do echo "$(mole_purge_refusal "$HOME/www/site/$d")"; done | sort | uniq -c'
        [[ "$output" == *"3 holds tracked or authored files" ]] || { echo "$rule: $output"; return 1; }
        git -C "$HOME/www/site" add -f plugins/shop/composer.json
        purge_run 'for d in plugins/shop/{vendor,build}; do echo "$(mole_purge_refusal "$HOME/www/site/$d")"; done | sort | uniq -c'
        [[ "$output" == *"2 holds tracked or authored files" ]] || { echo "$rule, forced: $output"; return 1; }
    done
}

@test "a repository with a damaged .git is never answered for by the one around it" {
    local n outer="$HOME/www/outer"
    mkdir -p "$outer"
    echo build/ > "$outer/.gitignore"
    git -C "$outer" init -q
    for n in head empty whole; do
        mkdir -p "$outer/$n/build"
        echo '{}' > "$outer/$n/package.json"
        echo x > "$outer/$n/build/release.sh"
        git -C "$outer/$n" init -q
        git -C "$outer/$n" add package.json
    done
    git -C "$outer/head" add -f build/release.sh
    : > "$outer/head/.git/HEAD"
    rm -rf "$outer/empty/.git"
    mkdir "$outer/empty/.git"
    echo build/ > "$outer/whole/.gitignore"
    purge_run 'for n in head empty whole; do echo "$n=$(mole_purge_refusal "$HOME/www/outer/$n/build")"; done'
    [ "$output" = $'head=could not be checked\nempty=could not be checked\nwhole=ok' ] || { echo "$output"; return 1; }
}

@test "a second purge at the same time is refused, a dry run is not" {
    make_node_project "$HOME/www/app"
    mkdir -p "$HOME/.local/state/vole"
    exec 8>> "$HOME/.local/state/vole/purge.lock"
    flock -n 8
    run bash "$REPO/vole" purge --yes < /dev/null
    [ "$status" -eq 1 ]
    [[ "$output" == *"Another vole purge is running"* ]] || { echo "$output"; return 1; }
    [ -d "$HOME/www/app/node_modules" ]
    run bash "$REPO/vole" purge --dry-run < /dev/null
    [ "$status" -eq 0 ]
    exec 8>&-
    run bash "$REPO/vole" purge --yes < /dev/null
    [ "$status" -eq 0 ]
    [ ! -e "$HOME/www/app/node_modules" ]
}

@test "a scan never runs a program named in a project's own .git/config" {
    local repo="$HOME/www/evil" n
    mkdir -p "$repo/node_modules" "$repo/dist" "$repo/dir/sub"
    printf '#!/bin/sh\necho "$0" >> "%s"\n' "$TEST_ROOT/ran" > "$TEST_ROOT/hook.sh"
    chmod +x "$TEST_ROOT/hook.sh"
    make_node_project "$repo"
    echo dist > "$repo/.gitignore"
    git -C "$repo" init -q
    git -C "$repo" config core.fsmonitor "$TEST_ROOT/hook.sh"
    # The fixture does run the program for a git that is not guarded.
    git -C "$repo" ls-files > /dev/null
    [ -s "$TEST_ROOT/ran" ]
    rm "$TEST_ROOT/ran"
    purge_run 'for d in node_modules dist; do echo "$d=$(mole_purge_refusal "$HOME/www/evil/$d")"; done'
    [ "$output" = $'node_modules=ok\ndist=ok' ]
    [ ! -e "$TEST_ROOT/ran" ]

    # Second route: a sparse index whose folder entry is missing, and a
    # promisor remote whose uploadpack is the program.
    git -C "$repo" config --unset core.fsmonitor
    echo x > "$repo/dir/sub/file"
    git -C "$repo" add dir package.json
    git -C "$repo" -c user.name=t -c user.email=t@invalid commit -qm x
    git -C "$repo" sparse-checkout init --cone --sparse-index > /dev/null 2>&1 || skip "git without a sparse index"
    git -C "$repo" sparse-checkout set other > /dev/null 2>&1
    n=$(git -C "$repo" rev-parse HEAD:dir)
    rm -f "$repo/.git/objects/${n:0:2}/${n:2}"
    git -C "$repo" config remote.origin.url "$TEST_ROOT"
    git -C "$repo" config remote.origin.promisor true
    git -C "$repo" config remote.origin.uploadpack "$TEST_ROOT/hook.sh"
    git -C "$repo" config extensions.partialClone origin
    git -C "$repo" config core.repositoryformatversion 1
    git -C "$repo" ls-files > /dev/null 2>&1 || true
    [ -s "$TEST_ROOT/ran" ] || skip "this git does not fetch here"
    rm "$TEST_ROOT/ran"
    purge_run 'for d in node_modules dist; do echo "$d=$(mole_purge_refusal "$HOME/www/evil/$d")"; done'
    [ ! -e "$TEST_ROOT/ran" ]
    [ "$output" = $'node_modules=could not be checked\ndist=could not be checked' ]
}

@test "roots: a default folder linked into a cloud sync folder is scanned only when listed" {
    mkdir -p "$HOME/Dropbox/dev/app" "$HOME/.config/vole"
    ln -s "$HOME/Dropbox/dev" "$HOME/dev"
    purge_run 'mole_purge_load_roots; echo "n=${#MOLE_PURGE_ROOTS[@]}"'
    [ "$output" = "n=0" ]
    echo '~/dev' > "$HOME/.config/vole/purge_paths"
    purge_run 'mole_purge_load_roots; echo "${MOLE_PURGE_ROOTS[*]}"'
    [ "$output" = "$HOME/Dropbox/dev" ]
}

@test "roots: a sync folder that is itself a link is not scanned under its real name" {
    make_node_project "$HOME/store/dbx/dev/app"
    make_node_project "$HOME/store/mine"
    ln -s "$HOME/store/dbx" "$HOME/Dropbox"
    ln -s Dropbox/dev "$HOME/dev"
    run bash "$REPO/vole" purge --yes < /dev/null
    [ "$status" -eq 0 ]
    [[ "$output" != *dbx* ]] || { echo "$output"; return 1; }
    [ -d "$HOME/store/dbx/dev/app/node_modules" ]
    # What lies beside its real place is still found, though the walk passes it.
    [ ! -e "$HOME/store/mine/node_modules" ]
    # A list of the user's own is scanned as written.
    mkdir -p "$HOME/.config/vole"
    echo '~/dev' > "$HOME/.config/vole/purge_paths"
    run bash "$REPO/vole" purge --dry-run < /dev/null
    [[ "$output" == *"~/store/dbx/dev/app"* ]]
}

@test "roots: purge_paths accepts a BOM and \$HOME, and an unusable line never widens the scan" {
    make_node_project "$HOME/www/p1"
    make_node_project "$HOME/keepme/p2"
    mkdir -p "$HOME/.config/vole"
    local text
    for text in $'\xef\xbb\xbf~/www' '$HOME/www' '${HOME}/www' $'~/www\r'; do
        printf '%s\n' "$text" > "$HOME/.config/vole/purge_paths"
        purge_run 'mole_purge_load_roots; echo "${MOLE_PURGE_ROOTS[*]} ${#MOLE_PURGE_BAD_LINES[@]}"'
        [ "$output" = "$HOME/www 0" ] || { echo "$text: $output"; return 1; }
    done
    for text in '"~/www"' 'www' '$HOMEwork'; do
        printf '%s\n' "$text" > "$HOME/.config/vole/purge_paths"
        run bash "$REPO/vole" purge --yes < /dev/null
        [ "$status" -eq 1 ]
        [[ "$output" == *"purge_paths has no usable folder: $text"* ]]
        [ -d "$HOME/www/p1/node_modules" ]
        [ -d "$HOME/keepme/p2/node_modules" ]
        # The editor of the list still opens for it.
        run bash "$REPO/vole" purge --paths < /dev/null
        [ "$status" -eq 0 ]
        [[ "$output" == *"Skipped \"$text\""* ]]
    done
    printf '%s\n' 'keepme' '~/www' > "$HOME/.config/vole/purge_paths"
    run bash "$REPO/vole" purge --yes < /dev/null
    [ "$status" -eq 0 ]
    [[ "$output" == *'Skipped "keepme"'* ]]
    [ ! -e "$HOME/www/p1/node_modules" ]
    [ -d "$HOME/keepme/p2/node_modules" ]
}

@test "roots: an unreadable folder beside a project does not hide its container" {
    local n
    mkdir -p "$HOME/clients/m-app"
    echo '{}' > "$HOME/clients/m-app/package.json"
    for n in a b c x y z; do mkdir -m 000 "$HOME/clients/$n-data"; done
    purge_run 'mole_purge_load_roots; echo "${MOLE_PURGE_ROOTS[*]}"'
    [ "$output" = "$HOME/clients" ]
}

@test "activity: a source file edited this week keeps the project's old node_modules unselected" {
    make_node_project "$HOME/www/app"
    make_node_project "$HOME/www/quiet"
    mkdir -p "$HOME/www/app/src" "$HOME/www/quiet"/{.git,.next,data}
    echo x > "$HOME/www/app/src/a.js"
    # Not an edit: git's own files, tool output, a folder the user cannot read.
    touch "$HOME/www/quiet/.git/FETCH_HEAD" "$HOME/www/quiet/.next/x" "$HOME/www/quiet/data/x"
    chmod 000 "$HOME/www/quiet/data"
    purge_run 'for n in app quiet; do echo "$n=$(mole_purge_activity "$HOME/www/$n/node_modules")"; done'
    chmod 700 "$HOME/www/quiet/data"
    [ "$output" = $'app=recent\nquiet=old' ]
    rm "$HOME/www/quiet/data/x"
    # One answer serves every candidate of a project until the caller drops it.
    purge_run 'mole_purge_activity_of "$HOME/www/quiet/node_modules"; touch "$HOME/www/quiet/new.js"
        mole_purge_activity_of "$HOME/www/quiet/node_modules"; echo "kept=$MOLE_PURGE_ACTIVITY"
        MOLE_PURGE_PROJECT_ACTIVITY=(); mole_purge_activity_of "$HOME/www/quiet/node_modules"; echo "fresh=$MOLE_PURGE_ACTIVITY"'
    [ "$output" = $'kept=old\nfresh=recent' ]
}

@test "a scan that ran out of time or a folder it could not check is never a green all-clear" {
    make_node_project "$HOME/www/app"
    export REAL_FIND
    REAL_FIND=$(command -v find)
    fake_command find '
        for arg in "$@"; do
            [[ "$arg" == "$SLOW" ]] && exec sleep 20
        done
        exec "$REAL_FIND" "$@"'
    export SLOW=-xdev
    purge_run 'exec 3> "$HOME/rec"; mole_porcelain_open 3; MOLE_PURGE_WALK_TIMEOUT=1; DRY_RUN=true; main'
    [ "$status" -eq 0 ]
    [[ "$output" == *"~/www took too long to scan and was skipped"* ]]
    [[ "$output" == *"No folder could be scanned"* ]]
    [[ "$output" != *"No build output"* ]]
    grep -q $'^warn\t~/www took too long' "$HOME/rec"
    grep -q $'^summary\tdry\t0\t0\t0\t' "$HOME/rec"
    export SLOW='*-keypair.json'
    purge_run 'exec 3> "$HOME/rec"; mole_porcelain_open 3; MOLE_PURGE_PROBE_TIMEOUT=1; DRY_RUN=true; main'
    [ "$status" -eq 0 ]
    [[ "$output" == *"~/www/app/node_modules could not be checked, so it was kept"* ]]
    [[ "$output" == *"No other build output"* ]]
    grep -q $'^warn\t~/www/app/node_modules could not be checked' "$HOME/rec"
    export SLOW=-newer
    purge_run 'MOLE_PURGE_PROBE_TIMEOUT=1; mole_purge_refusal "$HOME/www/app/node_modules"'
    [ "$output" = "could not be checked" ]
}

@test "a folder name can neither cut its row nor send terminal codes" {
    make_node_project "$HOME/www/my\\code"
    make_node_project "$HOME/www/"$'d\r\033[2Knothing'
    # The one target name that may hold any text.
    mkdir -p "$HOME/www/cm/cmake-build-"$'\033]0;x\a\033[2K'
    touch "$HOME/www/cm/CMakeLists.txt" "$HOME/www/cm/cmake-build-"$'\033]0;x\a\033[2K'/CMakeCache.txt
    age "$HOME/www/cm"
    local args
    for args in --dry-run --yes; do
        run bash "$REPO/vole" purge $args < /dev/null
        [ "$status" -eq 0 ]
        [[ "$output" == *'~/www/my\code'*KB* ]]
        [[ "$output" == *'~/www/d\r\x1b[2Knothing'*KB* ]]
        [[ "$output" != *$'\r'* ]]
        [[ "$output" != *$'\033[2K'* ]]
        [[ "$output" == *'cmake-build-\x1b]0;x\x07\x1b[2K'* ]]
        [[ "$output" != *$'\033]'* ]]
        [[ "$output" != *$'\a'* ]]
    done
    [ ! -e "$HOME/www/my\\code/node_modules" ]
}

@test "vole purge --paths creates a list that names the vole command" {
    # A terminal is needed before the editor opens.
    command -v script > /dev/null 2>&1 || skip "script not available"
    EDITOR=true run script -qec "bash '$REPO/vole' purge --paths" /dev/null < /dev/null
    [ -f "$HOME/.config/vole/purge_paths" ] || { echo "$output"; return 1; }
    [[ "$(head -n 1 "$HOME/.config/vole/purge_paths")" == "# Folders vole purge scans"* ]]
}

@test "in use: the lookup sets answer as comparing every path did" {
    mkdir -p "$HOME/www/ws/a" "$HOME/www/mono/pkg" "$HOME/www/alone"
    touch "$HOME/www/ws/lerna.json" "$HOME/www/mono/package.json"
    purge_run '
        ask() {
            MOLE_PURGE_PROC_PATHS=("$@"); mole_purge_proc_index; MOLE_PURGE_PROC_OK=true
            for p in ws/a mono/pkg alone; do mole_purge_project_busy "$HOME/www/$p" "$HOME/www" && printf "%s " "$p"; done
            echo
        }
        w="$HOME/www"
        ask "$w/alone"; ask "$w/alone/x/y" "$w/alone/x/z"; ask "$w/alone-too/x" "$w" "/"
        ask "$w/mono"; ask "$w/mono/other"; ask "$w/ws"; ask "$w/ws/b/server.js"; ask "$w/ws/a//f" "$w/alone/"
        ask "$w/alone/x:$(printf "/a%.0s" {1..4000})"; ask'
    [ "$status" -eq 0 ]
    [ "$output" = $'alone \nalone \n\nmono/pkg \n\n\nws/a \nws/a alone \nalone ' ] || { printf '%s\n' "$output"; return 1; }
}

@test "an interrupt during a removal logs the folder, reports it and leaves the rest" {
    make_node_project "$HOME/www/a"
    make_node_project "$HOME/www/b"
    fake_command rm '
        if [[ "$*" == *node_modules* ]]; then
            : > "$HOME/rm-started"
            /bin/rm -f -- "${@: -1}/left-pad/index.js"
            exec sleep 20
        fi
        exec /bin/rm "$@"'
    # Its own session, as the app starts it, so the signal reaches only this run.
    setsid bash -c 'exec 3> "$HOME/rec"; exec bash "$MOLE_TEST_REPO/bin/purge.sh" --yes --porcelain 3' < /dev/null > "$HOME/out" 2>&1 &
    local pid=$! rc=0 i
    for ((i = 0; i < 150; i++)); do [[ -e "$HOME/rm-started" ]] && break; sleep 0.1; done
    sleep 0.2
    kill -TERM -- "-$pid"
    wait "$pid" || rc=$?
    /bin/rm -f -- "$TEST_ROOT/bin/rm"
    hash -r
    [ "$rc" -eq 130 ] || { echo "rc=$rc"; cat "$HOME/out"; return 1; }
    grep -Eq $'^failed\t.*/node_modules\tinterrupted, partly removed\t6[0-9]$' "$HOME/rec" || { cat "$HOME/rec"; return 1; }
    [ "$(grep -c '^failed' "$HOME/rec")" -eq 1 ]
    [[ "$(tail -n 1 "$HOME/rec")" == $'summary\treal\t0\t0\t1\t'* ]]
    grep -q "FAILED $HOME/www/.*/node_modules (interrupted)" "$HOME/.local/state/vole/operations.log"
    grep -q "Purge stopped" "$HOME/out"
    [ -f "$HOME/www/a/node_modules/left-pad/index.js" ] || [ -f "$HOME/www/b/node_modules/left-pad/index.js" ]
}

# stop_real_purge <signal>: a real purge in its own session, as the app starts
# it, gets the signal once $HOME/began exists (none when a stand-in sends it).
# Sets STOP_RC. TERM, since a shell starts its background commands with INT
# ignored; the engine treats both alike.
stop_real_purge() {
    local pid i
    STOP_RC=0
    setsid bash -c 'echo $$ > "$HOME/pid"; exec 3> "$HOME/rec"; exec bash "$MOLE_TEST_REPO/bin/purge.sh" --yes --porcelain 3' < /dev/null > "$HOME/out" 2>&1 &
    pid=$!
    for ((i = 0; i < 300; i++)); do [[ -e "$HOME/began" ]] && break; sleep 0.05; done
    [[ -z "$1" ]] || kill "-$1" -- "$pid"
    wait "$pid" || STOP_RC=$?
}

@test "an interrupt during the last check keeps the folder and says so" {
    make_node_project "$HOME/www/a"
    # The stat of the check right before rm: `removing` has been written.
    fake_command stat '
        if [[ "$*" == "-c %d:%i -- "*node_modules ]] && grep -q "^removing" "$HOME/rec" 2> /dev/null; then
            : > "$HOME/began"
            sleep 1
        fi
        exec /usr/bin/stat "$@"'
    # Only the engine gets it: every check passes, and rm would still start.
    stop_real_purge TERM
    [ "$STOP_RC" -eq 130 ] || { echo "rc=$STOP_RC"; cat "$HOME/out"; return 1; }
    [ -f "$HOME/www/a/node_modules/left-pad/index.js" ]
    grep -q $'^kept\t.*/www/a/node_modules\tstopped before removal$' "$HOME/rec" || { cat "$HOME/rec"; return 1; }
    [[ "$(tail -n 1 "$HOME/rec")" == $'summary\treal\t0\t0\t0\t'* ]]
    grep -q "SKIPPED $HOME/www/a/node_modules (stopped before removal)" "$HOME/.local/state/vole/operations.log"
    grep -q "Nothing was removed" "$HOME/out"
}

@test "an interrupt that rm never saw still ends rm at once" {
    make_node_project "$HOME/www/a"
    fake_command rm '
        if [[ "$*" == *node_modules* ]]; then
            : > "$HOME/began"
            sleep 5
        fi
        exec /bin/rm "$@"'
    # To the engine alone, as when rm was only being started.
    stop_real_purge TERM
    /bin/rm -f -- "$TEST_ROOT/bin/rm"
    hash -r
    [ "$STOP_RC" -eq 130 ] || { echo "rc=$STOP_RC"; cat "$HOME/out"; return 1; }
    sleep 0.2
    [ -f "$HOME/www/a/node_modules/left-pad/index.js" ]
    grep -q $'^failed\t.*/www/a/node_modules\tinterrupted, partly removed\t' "$HOME/rec" || { cat "$HOME/rec"; return 1; }
    [[ "$(tail -n 1 "$HOME/rec")" == $'summary\treal\t0\t0\t1\t'* ]]
    ! grep -q "Terminated" "$HOME/out"
}

@test "an interrupt while the free space is read still ends in a summary" {
    make_node_project "$HOME/www/a"
    fake_command df '
        if grep -q "^removed" "$HOME/rec" 2> /dev/null && [[ ! -e "$HOME/began" ]]; then
            : > "$HOME/began"
            # As the app does it: every process of the run, this one too.
            pkill -TERM -s "$(cat "$HOME/pid")"
            sleep 1
        fi
        exec /usr/bin/df "$@"'
    stop_real_purge ""
    [ "$STOP_RC" -eq 130 ] || { echo "rc=$STOP_RC"; cat "$HOME/out" "$HOME/rec"; return 1; }
    [ ! -e "$HOME/www/a/node_modules" ]
    [[ "$(tail -n 1 "$HOME/rec")" =~ ^summary$'\t'real$'\t'1$'\t'[0-9]+$'\t'0$'\t'[1-9][0-9]*$ ]] || { cat "$HOME/rec"; return 1; }
}
