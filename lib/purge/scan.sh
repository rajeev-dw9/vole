#!/bin/bash
# Mole CLI (Linux) - purge: project build output that its tool rebuilds.
#
# A folder is a candidate only when its name is a known build output AND the
# folder beside it proves which tool made it (node_modules next to
# package.json, target next to Cargo.toml or pom.xml). Names alone prove
# nothing: a hand-written build/ or vendor/ looks the same. Every candidate is
# then probed for authored content (a .git inside, Anchor keypairs, Terraform
# state, files git tracks or reports as new), for a process working in its
# project, and for activity in the folder or its project in the last seven
# days. A probe that cannot finish never counts as "safe".
#
# Rules follow Mole CLI (macOS) lib/clean/purge_shared.sh and project.sh, and
# kondo's and npkill's target lists (docs/oss-research.md), re-implemented for
# GNU find and /proc.

set -euo pipefail

if [[ -n "${MOLE_PURGE_LOADED:-}" ]]; then
    return 0
fi
readonly MOLE_PURGE_LOADED=1

MOLE_PURGE_CONFIG_FILE="$MOLE_CONFIG_HOME/vole/purge_paths"
readonly MOLE_PURGE_MIN_AGE_DAYS=7
readonly MOLE_PURGE_MAX_DEPTH=6
# Seconds: one root's walk, one candidate's content probe, one size. Plain
# globals, not read from the environment: a tuning variable is a setting.
MOLE_PURGE_WALK_TIMEOUT=120
MOLE_PURGE_PROBE_TIMEOUT=20

# mole_purge_timed <seconds> <command...>: one bounded helper that starts no
# children of its own. --foreground keeps it in this process group, so Ctrl-C
# and the app's Cancel end it at once instead of waiting for the limit.
mole_purge_timed() { LC_ALL=C LANG=C timeout --foreground "$@"; }

# name|evidence beside it (any one; *.ext is a glob in the project folder;
# "tag" means the folder carries its own CACHEDIR.TAG instead).
mole_purge_target_table() {
    cat << 'TABLE'
node_modules|package.json
target|Cargo.toml pom.xml
build|build.gradle build.gradle.kts settings.gradle settings.gradle.kts package.json pubspec.yaml CMakeLists.txt pyproject.toml setup.py
dist|package.json pyproject.toml setup.py
.venv|pyproject.toml requirements.txt setup.py Pipfile
venv|pyproject.toml requirements.txt setup.py Pipfile
.tox|tox.ini pyproject.toml setup.cfg
.nox|noxfile.py
.pytest_cache|tag
.mypy_cache|tag
.ruff_cache|tag
.gradle|build.gradle build.gradle.kts settings.gradle settings.gradle.kts
.cxx|build.gradle build.gradle.kts
.next|package.json
.nuxt|package.json
.output|package.json
.turbo|package.json
.parcel-cache|package.json
.angular|package.json
.svelte-kit|package.json
.astro|package.json
.expo|package.json
coverage|package.json pyproject.toml
vendor|composer.json
bin|*.csproj *.fsproj *.vbproj
obj|*.csproj *.fsproj *.vbproj
.dart_tool|pubspec.yaml
.zig-cache|build.zig
zig-out|build.zig
.build|Package.swift
.terragrunt-cache|terragrunt.hcl
_build|mix.exs dune-project rebar.config
.stack-work|stack.yaml
cmake-build-*|CMakeLists.txt
TABLE
}

# Folders discovery never treats as a project container: media folders, and
# homes of tools whose caches hold whole projects (GOPATH's module cache has a
# go.mod in every module and read-only files).
readonly MOLE_PURGE_NOT_CONTAINERS=" Desktop Documents Downloads Music Pictures Videos Public Templates go snap "

# Home-root cloud sync folders never enter auto-discovery: deleting artifacts
# inside them propagates deletions across synced devices and probing can pull
# online-only files (Mole Mac d34e86182, I-376).
mole_purge_is_home_sync_folder() {
    case "$1" in
        Dropbox | "Dropbox ("*")" | OneDrive | OneDrive* | \
            "Google Drive" | "Google Drive"* | "My Drive" | \
            Box | "Box Sync" | MEGA | MEGAsync | Nextcloud | \
            Nutstore | "Nutstore Files" | "坚果云" | "我的坚果云" | pCloudDrive)
            return 0
            ;;
    esac
    return 1
}

# Where the home's sync folders that are links (~/Dropbox on a bigger disk)
# really are: the resolved path need not hold the service's name. Filled for
# automatic roots only.
MOLE_PURGE_SYNC_TARGETS=()
mole_purge_load_sync_targets() {
    local entry real
    MOLE_PURGE_SYNC_TARGETS=()
    for entry in "$HOME"/*; do
        [[ -L "$entry" ]] || continue
        mole_purge_is_home_sync_folder "${entry##*/}" || continue
        IFS= read -r -d '' real < <(readlink -ez -- "$entry" 2> /dev/null) || continue
        [[ -d "$real" ]] && MOLE_PURGE_SYNC_TARGETS+=("$real")
    done
    return 0
}

# 0 when any folder on the resolved path $1 is a cloud sync folder. Below the
# home only the part under it counts: a user may well be called Box.
mole_purge_in_sync_folder() {
    local rest="$1" home_real="$2" part
    for part in "${MOLE_PURGE_SYNC_TARGETS[@]+"${MOLE_PURGE_SYNC_TARGETS[@]}"}"; do
        [[ "$rest" == "$part" || "$rest" == "$part/"* ]] && return 0
    done
    rest="${rest#"$home_real"/}"
    while [[ -n "$rest" ]]; do
        part="${rest%%/*}"
        if [[ "$rest" == */* ]]; then rest="${rest#*/}"; else rest=""; fi
        mole_purge_is_home_sync_folder "$part" && return 0
    done
    return 1
}

mole_purge_default_roots() {
    local d
    for d in www dev Dev Projects projects GitHub github Code code Workspace workspace Repos repos src Development; do
        printf '%s\n' "$HOME/$d"
    done
    # Agent worktree containers sit under dot folders, which the walk prunes;
    # naming them keeps the checkouts inside in scope. The worktrees
    # themselves are never removed, only build output inside them.
    printf '%s\n' "$HOME/.codex/worktrees" "$HOME/.claude/worktrees"
}

# 0 when $1's name is a purge target; MOLE_PURGE_EVIDENCE gets its evidence.
# Kept in sync with mole_purge_target_table() without spawning a subshell + cat.
MOLE_PURGE_EVIDENCE=""
mole_purge_target_of() {
    local base="${1##*/}"
    case "$base" in
        node_modules | .next | .nuxt | .output | .turbo | .parcel-cache | .angular | .svelte-kit | .astro | .expo)
            MOLE_PURGE_EVIDENCE="package.json" ;;
        target) MOLE_PURGE_EVIDENCE="Cargo.toml pom.xml" ;;
        build) MOLE_PURGE_EVIDENCE="build.gradle build.gradle.kts settings.gradle settings.gradle.kts package.json pubspec.yaml CMakeLists.txt pyproject.toml setup.py" ;;
        dist) MOLE_PURGE_EVIDENCE="package.json pyproject.toml setup.py" ;;
        .venv | venv) MOLE_PURGE_EVIDENCE="pyproject.toml requirements.txt setup.py Pipfile" ;;
        .tox) MOLE_PURGE_EVIDENCE="tox.ini pyproject.toml setup.cfg" ;;
        .nox) MOLE_PURGE_EVIDENCE="noxfile.py" ;;
        .pytest_cache | .mypy_cache | .ruff_cache) MOLE_PURGE_EVIDENCE="tag" ;;
        .gradle) MOLE_PURGE_EVIDENCE="build.gradle build.gradle.kts settings.gradle settings.gradle.kts" ;;
        .cxx) MOLE_PURGE_EVIDENCE="build.gradle build.gradle.kts" ;;
        coverage) MOLE_PURGE_EVIDENCE="package.json pyproject.toml" ;;
        vendor) MOLE_PURGE_EVIDENCE="composer.json" ;;
        bin | obj) MOLE_PURGE_EVIDENCE="*.csproj *.fsproj *.vbproj" ;;
        .dart_tool) MOLE_PURGE_EVIDENCE="pubspec.yaml" ;;
        .zig-cache | zig-out) MOLE_PURGE_EVIDENCE="build.zig" ;;
        .build) MOLE_PURGE_EVIDENCE="Package.swift" ;;
        .terragrunt-cache) MOLE_PURGE_EVIDENCE="terragrunt.hcl" ;;
        _build) MOLE_PURGE_EVIDENCE="mix.exs dune-project rebar.config" ;;
        .stack-work) MOLE_PURGE_EVIDENCE="stack.yaml" ;;
        cmake-build-*) MOLE_PURGE_EVIDENCE="CMakeLists.txt" ;;
        *) return 1 ;;
    esac
    return 0
}

mole_dir_has_cachedir_tag() {
    local tag="$1/CACHEDIR.TAG" head=""
    [[ -f "$tag" && ! -L "$tag" ]] || return 1
    IFS= read -r -n 43 head < "$tag" 2> /dev/null || true
    [[ "$head" == "Signature: 8a477f597d28d172789f06886806bc55" ]]
}

# 0 when the folder beside $1 proves which tool made $1.
mole_purge_has_evidence() {
    local path="$1" project="${1%/*}" item
    mole_purge_target_of "$path" || return 1
    local -a evidence=()
    read -ra evidence <<< "$MOLE_PURGE_EVIDENCE"
    for item in "${evidence[@]}"; do
        if [[ "$item" == tag ]]; then
            mole_dir_has_cachedir_tag "$path" && return 0
        elif [[ "$item" == *'*'* ]]; then
            # The project part stays literal; only the evidence is a glob.
            local -a hits=()
            # shellcheck disable=SC2206  # $item is the table's own glob.
            hits=("$project"/$item)
            [[ -e "${hits[0]}" ]] && return 0
        elif [[ -f "$project/$item" && ! -L "$project/$item" ]]; then
            return 0
        fi
    done
    return 1
}

# The folder holding the nearest .git (a folder, or a worktree's file) at or
# above $1 and below the home; 1 when there is none. A repository at the home
# itself (dotfiles kept as ~/.git with everything ignored) says nothing about
# the folders in it.
mole_purge_git_top() {
    local d="$1" home_real
    home_real=$(readlink -e -- "$HOME" 2> /dev/null) || home_real="$HOME"
    while [[ -n "$d" && "$d" != / && "$d" != "$home_real" && "$d" != "$HOME" ]]; do
        if [[ -e "$d/.git" || -L "$d/.git" ]]; then
            printf '%s' "$d"
            return 0
        fi
        d="${d%/*}"
    done
    return 1
}

# Names a person also gives to folders they write by hand (an unpacked
# release ships its program in dist/, a project keeps scripts in bin/). These
# are offered only inside a git repository, where the tracked-files probe can
# tell build output from source.
mole_purge_weak_name() {
    case "${1##*/}" in
        build | dist | coverage | vendor | bin | obj | _build) return 0 ;;
    esac
    return 1
}

# Extra checks a few names need beyond the evidence beside them.
mole_purge_shape_ok() {
    local path="$1"
    case "${path##*/}" in
        .venv | venv) [[ -f "$path/pyvenv.cfg" && ! -L "$path/pyvenv.cfg" ]] ;;
        # .NET writes bin/Debug or bin/Release; any other bin/ is a project's
        # scripts.
        bin) [[ -d "$path/Debug" || -d "$path/Release" ]] ;;
        # Cargo and Maven never write a project file or src/ at the top of
        # their output; a workspace member somebody named "target" has both.
        # Outside a repository nothing else can tell, so there the tool's own
        # marks must be in it.
        target)
            [[ ! -e "$path/Cargo.toml" && ! -e "$path/pom.xml" && ! -d "$path/src" ]] || return 1
            mole_purge_git_top "${path%/*}" > /dev/null || mole_purge_target_made_by_tool "$path"
            ;;
        # Any text can follow cmake-build-; only a build tree has CMake's cache.
        cmake-build-*) [[ -f "$path/CMakeCache.txt" && ! -L "$path/CMakeCache.txt" ]] ;;
        *) return 0 ;;
    esac
}

# 0 when target/ holds what the tool beside it writes there on every build.
mole_purge_target_made_by_tool() {
    local path="$1" project="${1%/*}"
    if [[ -f "$project/Cargo.toml" ]]; then
        mole_dir_has_cachedir_tag "$path" && return 0
        [[ -f "$path/.rustc_info.json" && ! -L "$path/.rustc_info.json" ]] && return 0
    fi
    [[ -f "$project/pom.xml" ]] || return 1
    [[ -d "$path/classes" || -d "$path/maven-status" || -d "$path/maven-archiver" ]]
}

# Project roots to scan, physical, into MOLE_PURGE_ROOTS: the config file
# when it lists any path, else the defaults that exist plus home folders that
# hold a project within two levels. A root inside another root is dropped (the
# outer walk covers it). Returns 2 when the config file cannot be read, and 3
# when it lists something but no line is a usable folder path: the user meant
# to narrow the scan, so falling back to automatic folders would remove from
# places they left out. Lines that were skipped are in MOLE_PURGE_BAD_LINES.
MOLE_PURGE_ROOTS=()
MOLE_PURGE_ROOTS_FROM_CONFIG=false
MOLE_PURGE_BAD_LINES=()
mole_purge_load_roots() {
    local line path real home_real
    local -a roots=() kept=()
    MOLE_PURGE_ROOTS=()
    MOLE_PURGE_ROOTS_FROM_CONFIG=false
    MOLE_PURGE_BAD_LINES=()
    MOLE_PURGE_SYNC_TARGETS=()
    local contents
    contents=$(mole_read_optional_config "$MOLE_PURGE_CONFIG_FILE") || return 2
    # Some editors start a UTF-8 file with a byte order mark.
    contents="${contents#$'\xef\xbb\xbf'}"
    if [[ -n "$contents" ]]; then
        while IFS= read -r line || [[ -n "$line" ]]; do
            line="${line#"${line%%[![:space:]]*}"}"
            line="${line%"${line##*[![:space:]]}"}"
            [[ -z "$line" || "$line" == \#* ]] && continue
            [[ "$line" == "~" ]] && line="$HOME"
            # shellcheck disable=SC2088  # A literal ~/ from the file, expanded here.
            [[ "$line" == "~/"* ]] && line="$HOME/${line#"~/"}"
            # shellcheck disable=SC2016  # The literal text $HOME, expanded here.
            case "$line" in
                '$HOME' | '$HOME/'*) line="$HOME${line#'$HOME'}" ;;
                '${HOME}' | '${HOME}/'*) line="$HOME${line#'${HOME}'}" ;;
            esac
            if [[ "$line" != /* ]]; then
                MOLE_PURGE_BAD_LINES+=("$line")
                continue
            fi
            roots+=("$line")
        done <<< "$contents"
        [[ ${#roots[@]} -gt 0 || ${#MOLE_PURGE_BAD_LINES[@]} -gt 0 ]] && MOLE_PURGE_ROOTS_FROM_CONFIG=true
        [[ ${#roots[@]} -eq 0 && ${#MOLE_PURGE_BAD_LINES[@]} -gt 0 ]] && return 3
    fi
    if [[ "$MOLE_PURGE_ROOTS_FROM_CONFIG" == false ]]; then
        mole_purge_load_sync_targets
        while IFS= read -r path; do roots+=("$path"); done < <(mole_purge_default_roots)
        local dir name hit
        for dir in "$HOME"/*/; do
            dir="${dir%/}"
            [[ -d "$dir" && ! -L "$dir" ]] || continue
            name="${dir##*/}"
            [[ "$MOLE_PURGE_NOT_CONTAINERS" == *" $name "* ]] && continue
            mole_purge_is_home_sync_folder "$name" && continue
            mole_purge_target_of "$dir" && continue
            # Judged by what find printed: one unreadable folder beside the
            # projects (a container's data) makes it exit 1 after a match.
            hit=$(mole_purge_timed 10 find "$dir" -mindepth 1 -maxdepth 2 -name '.*' -prune -o -type f \
                \( -name package.json -o -name Cargo.toml -o -name go.mod -o -name pyproject.toml \
                -o -name pom.xml -o -name build.gradle -o -name build.gradle.kts -o -name composer.json \
                -o -name pubspec.yaml -o -name CMakeLists.txt -o -name build.zig -o -name mix.exs \) \
                -print -quit 2> /dev/null) || true
            [[ -n "$hit" ]] && roots+=("$dir")
        done
    fi
    home_real=$(readlink -e -- "$HOME" 2> /dev/null) || home_real="$HOME"
    local -A seen=()
    for path in "${roots[@]+"${roots[@]}"}"; do
        # A command substitution strips trailing newlines and can turn a
        # symlink target into a different existing directory. Keep the exact
        # name until we know it fits the walk's line-oriented records.
        IFS= read -r -d '' real < <(readlink -ez -- "$path" 2> /dev/null) || continue
        [[ "$real" != *$'\n'* ]] || continue
        [[ -d "$real" ]] || continue
        # The whole filesystem or the whole home is not a project folder: the
        # walk would reach editor extensions and tool caches that ship
        # package.json beside node_modules.
        [[ "$real" == / || "$real" == "$home_real" || "$home_real" == "$real/"* ]] && continue
        mole_purge_protected "$real" && continue
        # ~/dev may be a link into Dropbox; only a folder the user listed is
        # scanned there.
        [[ "$MOLE_PURGE_ROOTS_FROM_CONFIG" == false ]] &&
            mole_purge_in_sync_folder "$real" "$home_real" && continue
        [[ -n "${seen[$real]:-}" ]] && continue
        seen[$real]=1
        kept+=("$real")
    done
    local r o inner
    for r in "${kept[@]+"${kept[@]}"}"; do
        inner=false
        for o in "${kept[@]}"; do
            [[ "$r" != "$o" && "$r" == "$o/"* ]] && inner=true && break
        done
        [[ "$inner" == false ]] && MOLE_PURGE_ROOTS+=("$r")
    done
    return 0
}

# Candidate folders under one physical root, one per line. Matched names are
# not descended into, dot folders that are not targets are pruned (editor and
# tool homes), so is a sync folder's real place below an automatic root, and
# the walk stays on the root's filesystem. Returns 124 when
# the walk ran out of time (what it found so far is still printed), and
# preserves signal exits (>=128) or tool failures (125-127).
mole_purge_walk() {
    local root="$1" name
    local -a names=() synced=()
    for name in "${MOLE_PURGE_SYNC_TARGETS[@]+"${MOLE_PURGE_SYNC_TARGETS[@]}"}"; do
        # By identity: -path would read the name as a pattern.
        [[ "$name" == "$root/"* ]] && synced+=(-type d -samefile "$name" -prune -o)
    done
    while IFS='|' read -r name _; do
        [[ ${#names[@]} -gt 0 ]] && names+=(-o)
        names+=(-name "$name")
    done < <(mole_purge_target_table)
    local rc=0
    mole_purge_timed "$MOLE_PURGE_WALK_TIMEOUT" find "$root" -xdev -mindepth 1 -maxdepth "$MOLE_PURGE_MAX_DEPTH" \
        "${synced[@]+"${synced[@]}"}" \( -name $'*\n*' -prune \) -o \
        \( -type d \( "${names[@]}" \) -print -prune \) -o \
        \( -name '.*' -prune \) 2> /dev/null || rc=$?
    if [[ $rc -eq 0 || $rc -eq 1 ]]; then
        return 0
    fi
    return "$rc"
}

# git for one question about a project that may come from anywhere: its own
# .git/config must not get to run a program (core.fsmonitor, a promisor
# remote's uploadpack through a lazy fetch), and the index stays untouched. The
# user's GIT_DIR or GIT_WORK_TREE (a dotfiles repo) must not answer for the
# project's repository, and in literal mode git reads a :(literal) prefix as
# filename text, silently matching nothing even for tracked build output.
mole_purge_git() {
    env -u GIT_LITERAL_PATHSPECS -u GIT_GLOB_PATHSPECS -u GIT_NOGLOB_PATHSPECS -u GIT_ICASE_PATHSPECS \
        -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE -u GIT_COMMON_DIR LC_ALL=C LANG=C \
        GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=none GIT_OPTIONAL_LOCKS=0 \
        timeout --foreground "$MOLE_PURGE_PROBE_TIMEOUT" git -c core.fsmonitor=false "$@"
}

# mole_purge_git_lists <repo> <ls-files argument...>: 0 when git names at least
# one file, 1 when it names none, 2 when it failed. Git exits 0 with part of the
# list when a folder's record is missing, so any complaint counts as a failure.
mole_purge_git_lists() {
    local repo="$1" out
    shift
    out=$(mole_purge_git -C "$repo" ls-files "$@" 2>&1) || return 2
    case "$out" in
        "") return 1 ;;
        "error: "* | "fatal: "* | "warning: "*) return 2 ;;
    esac
    return 0
}

# 0 when a .gitignore rule names the folder $2 of repository $1 (build/, dist,
# [Bb]in/, build/*), 1 when none does, 2 when git failed. A rule that ignores
# everything there (*, plugins/, plugins/*/*) says nothing about this folder:
# hand-written files fall under it too. The .gitignore a tool puts into its own
# output (dist/.gitignore holding *) counts. --no-index, since one file added
# by force makes git call an ignored folder not ignored.
mole_purge_ignored_by_name() {
    local repo="$1" rel="$2" rule name="${2##*/}"
    local -a out=()
    # Asked about a file in it, so that build/* answers like build/. git exits
    # 1 when no rule matches. Four fields: file, line, rule, path.
    mapfile -d '' -t out < <(printf '%s\0' "$rel/x" |
        {
            rc=0
            mole_purge_git -C "$repo" check-ignore --no-index -v -z --stdin 2> /dev/null || rc=$?
            printf '%s\0' "$rc"
        })
    case "${out[-1]:-2}" in
        0) [[ ${#out[@]} -eq 5 ]] || return 2 ;;
        1) return 1 ;;
        *) return 2 ;;
    esac
    rule="${out[2]}"
    [[ "$rule" != '!'* ]] || return 1
    [[ "${out[0]}" == "$rel/.gitignore" ]] && return 0
    while [[ "$rule" == */ || "$rule" == *'/*' || "$rule" == *'/**' ]]; do rule="${rule%/*}"; done
    rule="${rule##*/}"
    # shellcheck disable=SC2053  # The rule is a glob on purpose.
    [[ "$rule" == *[[:alnum:]]* && "$name" == $rule ]]
}

# 0 when files inside $1 hold authored work: a git repository, Solana/Anchor
# keypairs, Terraform state, any file git tracks, or, for the names people also
# write by hand, any file git reports as new or ignores for another reason than
# the folder's name. 1 when the probes finished and found none; 2 when one
# could not finish (callers treat 2 as "keep"). A .git above the folder that
# git cannot read (a moved main repository behind a worktree, a damaged one, no
# git installed, "dubious ownership") is 2, never "nothing tracked".
mole_purge_has_authored() {
    local path="$1" out rc=0 repo rel project="${1%/*}"
    # State of a local Terraform backend exists nowhere else. The file of that
    # name in .terraform/ only names the backend; init writes it again.
    out=$(mole_purge_timed "$MOLE_PURGE_PROBE_TIMEOUT" find "$path" \( -name .git -o -name '*-keypair.json' \
        -o \( \( -name '*.tfstate' -o -name '*.tfstate.*' \) ! -path '*/.terraform/terraform.tfstate' \) \) \
        -print -quit 2> /dev/null) || rc=$?
    [[ $rc -eq 0 ]] || return 2
    [[ -z "$out" ]] || return 0
    local nearest
    nearest=$(mole_purge_git_top "$project") || return 1
    command -v git > /dev/null 2>&1 || return 2
    repo=$(mole_purge_git -C "$project" rev-parse --show-toplevel 2> /dev/null) || return 2
    repo=$(mole_purge_timed "$MOLE_PURGE_PROBE_TIMEOUT" readlink -e -- "$repo" 2> /dev/null) || return 2
    # Git passes over a .git it cannot use (a dangling link, an empty HEAD after
    # a power loss) and answers for the repository around it, whose index knows
    # nothing about this project.
    nearest=$(mole_purge_timed "$MOLE_PURGE_PROBE_TIMEOUT" readlink -e -- "$nearest" 2> /dev/null) || return 2
    [[ "$repo" == "$nearest" ]] || return 2
    rel="${path#"$repo"/}"
    [[ "$rel" != "$path" && -n "$rel" ]] || return 2
    rc=0
    mole_purge_git_lists "$repo" -- ":(literal)$rel" || rc=$?
    ((rc == 1)) || return "$rc"
    case "${path##*/}" in
        target | cmake-build-*) ;;
        *) mole_purge_weak_name "$path" || return 1 ;;
    esac
    # No tracked file proves nothing yet: source nobody added is new to git
    # and exists nowhere else, while build output is in .gitignore.
    rc=0
    mole_purge_git_lists "$repo" --others --exclude-standard -- ":(literal)$rel" || rc=$?
    ((rc == 1)) || return "$rc"
    # Every file in it is ignored. That marks build output only when the rule
    # is about this folder.
    rc=0
    mole_purge_ignored_by_name "$repo" "$rel" || rc=$?
    if ((rc == 1)); then
        out=$(mole_purge_timed "$MOLE_PURGE_PROBE_TIMEOUT" find "$path" ! -type d -print -quit 2> /dev/null) || return 2
        [[ -n "$out" ]] && return 0
        return 1
    fi
    ((rc == 0)) || return 2
    # A project nobody added, in a repository that has files (a release
    # unpacked beside one's own code): the rule was not written for it.
    [[ "$project" != "$repo" ]] || return 1
    rc=0
    mole_purge_git_lists "$repo" -- ":(literal)${project#"$repo"/}" || rc=$?
    ((rc == 1)) || return "$((rc == 0 ? 1 : 2))"
    rc=0
    mole_purge_git_lists "$repo" || rc=$?
    return "$rc"
}

# node_modules a package manager can put back: a lockfile beside it and the
# manager's own install record inside, with no package edits after that record.
# Ignore Finder view metadata when checking those edits. 0 = keep, 1 = it can
# be put back, 2 = the check did not finish.
mole_purge_node_modules_kept() {
    local path="$1" project="${1%/*}" pair lock record marker="" out rc=0
    for pair in package-lock.json:.package-lock.json npm-shrinkwrap.json:.package-lock.json \
        pnpm-lock.yaml:.modules.yaml yarn.lock:.yarn-integrity yarn.lock:.yarn-state.yml \
        bun.lock:.bun-tag bun.lockb:.bun-tag; do
        lock="${pair%%:*}"
        record="${pair#*:}"
        if [[ -f "$project/$lock" && ! -L "$project/$lock" && -f "$path/$record" && ! -L "$path/$record" ]]; then
            marker="$path/$record"
            break
        fi
    done
    [[ -n "$marker" ]] || return 0
    local cache_pat vite_pat vite_temp_pat vitest_pat
    cache_pat=$(printf '%s' "$path/.cache" | sed 's/[][*?\\]/\\&/g')
    vite_pat=$(printf '%s' "$path/.vite" | sed 's/[][*?\\]/\\&/g')
    vite_temp_pat=$(printf '%s' "$path/.vite-temp" | sed 's/[][*?\\]/\\&/g')
    vitest_pat=$(printf '%s' "$path/.vitest-cache" | sed 's/[][*?\\]/\\&/g')
    out=$(mole_purge_timed "$MOLE_PURGE_PROBE_TIMEOUT" find "$path" \
        \( -path "$cache_pat" -o -path "$vite_pat" -o -path "$vite_temp_pat" -o -path "$vitest_pat" \) -prune -o \
        -type f ! -name '.DS_Store' -newer "$marker" -print -quit 2> /dev/null) || rc=$?
    [[ $rc -eq 0 ]] || return 2
    [[ -n "$out" ]]
}

# Why $1 is never offered, one short reason, or "ok" when it may be. A caller
# that gets anything but "ok" (no output at all included) keeps the folder.
mole_purge_refusal() {
    local path="$1" rc=0
    [[ -d "$path" && ! -L "$path" ]] || { echo "not a folder"; return; }
    [[ -O "$path" ]] || { echo "not yours"; return; }
    mole_purge_has_evidence "$path" || { echo "no project file beside it"; return; }
    mole_purge_shape_ok "$path" || { echo "not build output"; return; }
    if mole_purge_weak_name "$path" && ! mole_purge_git_top "${path%/*}" > /dev/null; then
        echo "not in a git repository"
        return
    fi
    mole_purge_has_authored "$path" || rc=$?
    case $rc in
        0) echo "holds tracked or authored files"; return ;;
        1) ;;
        *) echo "could not be checked"; return ;;
    esac
    [[ "${path##*/}" == node_modules ]] || { echo ok; return; }
    rc=0
    mole_purge_node_modules_kept "$path" || rc=$?
    case $rc in
        0) echo "no lockfile record, or changed after install" ;;
        1) echo ok ;;
        *) echo "could not be checked" ;;
    esac
}

# The user's process ids, minus Mole itself, the shells that started it and
# Mole's own helpers: a shell sitting in a project folder is not working in
# it. The walk up stops at the first process that is not a shell, so an editor
# whose terminal started Mole still counts.
# vole is the router itself, named by its script for comm.
readonly MOLE_PURGE_SHELLS=" bash zsh fish sh dash ksh mksh nu xonsh tcsh csh elvish vole "
mole_purge_ppid() {
    local value=""
    mole_proc_status_field "$1" PPid value && printf '%s' "$value"
    return 0
}
# 0 when process folder $1 is the user's, 1 when it is someone else's or the
# process has exited, 2 when its status cannot be read although it still runs.
# mole_pid_mine answers 1 for both of the last two, which suits its callers;
# purge needs to know it missed a process.
mole_purge_pid_mine() {
    local found=""
    [[ -n "$_MOLE_UID" ]] || _MOLE_UID=$(id -u)
    # A while-read loop here once missed the Uid: line of a running process
    # (mole_proc_status_field), so the whole snapshot failed and every project
    # read busy for that run.
    mole_proc_status_field "$1" Uid found || found=""
    if [[ -n "$found" ]]; then
        [[ "$found" == "$_MOLE_UID" ]]
        return
    fi
    [[ -e "$1" ]] && return 2
    return 1
}

# The user's other processes, one pid a line, then MOLE_PURGE_PIDS_DONE. A
# process it could not place prints MOLE_PURGE_PIDS_UNKNOWN instead of a pid.
readonly MOLE_PURGE_PIDS_DONE="done"
readonly MOLE_PURGE_PIDS_UNKNOWN="unknown"
mole_purge_other_pids() {
    local -A skip=()
    local pid="$$" comm dir ppid rc
    skip[$$]=1
    pid=$(mole_purge_ppid "$_MOLE_PROC_ROOT/$$")
    while [[ "$pid" =~ ^[0-9]+$ && "$pid" -gt 1 ]]; do
        comm=$(cat "$_MOLE_PROC_ROOT/$pid/comm" 2> /dev/null) || break
        [[ "$MOLE_PURGE_SHELLS" == *" $comm "* ]] || break
        skip[$pid]=1
        pid=$(mole_purge_ppid "$_MOLE_PROC_ROOT/$pid")
    done
    [[ -n "${BASHPID:-}" ]] && skip[$BASHPID]=1
    for dir in "$_MOLE_PROC_ROOT"/[0-9]*; do
        pid="${dir##*/}"
        [[ -n "${skip[$pid]:-}" ]] && continue
        rc=0
        mole_purge_pid_mine "$dir" || rc=$?
        if ((rc == 2)); then
            printf '%s\n' "$MOLE_PURGE_PIDS_UNKNOWN"
            continue
        fi
        ((rc == 0)) || continue
        # Mole's own helpers (its spinner) start in Mole's folder too.
        [[ "$(mole_purge_ppid "$dir")" == "$$" ]] && continue
        printf '%s\n' "$pid"
    done
    printf '%s\n' "$MOLE_PURGE_PIDS_DONE"
    return 0
}

# 0 when listing status $1 finished. xargs reports 123 for any child that failed,
# so it counts only when error file $2 shows nothing but processes that exited or
# that the kernel will not let this user read (ssh-agent), which hold nothing
# this can learn. A find that could not start or ran out of descriptors is also
# 123, and a timeout (a stuck process can block reading its maps) is 124.
mole_purge_listing_finished() {
    [[ "$1" -eq 0 ]] && return 0
    [[ "$1" -eq 123 && -s "$2" ]] || return 1
    local line
    while IFS= read -r line; do
        case "$line" in
            *": Permission denied" | *": Operation not permitted" | *": No such file or directory" | *": No such process") ;;
            *) return 1 ;;
        esac
    done < "$2"
    return 0
}

# 0 when the open and mapped files of the process folders in $2... were all
# printed, NUL separated, with their errors collected in $1.
mole_purge_proc_listings() {
    local errors="$1"
    shift
    local -a statuses
    printf '%s/fd\0' "$@" |
        timeout "$MOLE_PURGE_PROBE_TIMEOUT" xargs -0 sh -c 'exec find "$@" -mindepth 1 -maxdepth 1 -type l -printf "%l\\0"' sh 2>> "$errors"
    statuses=("${PIPESTATUS[@]}")
    mole_purge_listing_finished "${statuses[1]}" "$errors" || return 1
    # Each listing answers for itself: an error above must not excuse a silent one here.
    : > "$errors"
    printf '%s/maps\0' "$@" |
        timeout "$MOLE_PURGE_PROBE_TIMEOUT" xargs -0 cat 2>> "$errors" |
        sed -n 's|^[^/]*\(/.*\)$|\1|p' | sort -u | tr '\n' '\0'
    statuses=("${PIPESTATUS[@]}")
    mole_purge_listing_finished "${statuses[1]}" "$errors" || return 1
    [[ "${statuses[2]}" -eq 0 && "${statuses[3]}" -eq 0 && "${statuses[4]}" -eq 0 ]]
}

# Prints the listings, then MOLE_PURGE_HOLDERS_DONE once all of it was read; any
# other ending leaves the mark out. One process each would cost seconds on a desktop.
readonly MOLE_PURGE_HOLDERS_DONE="vole-purge-holders-done"
mole_purge_proc_holders() {
    set +e
    export LC_ALL=C
    (($# > 0)) || {
        printf '%s\0' "$MOLE_PURGE_HOLDERS_DONE"
        return 0
    }
    local errors finished=0
    errors=$(mktemp) || return 0
    mole_purge_proc_listings "$errors" "$@" || finished=1
    rm -f "$errors" # SAFE: this function's own mktemp file.
    ((finished == 0)) && printf '%s\0' "$MOLE_PURGE_HOLDERS_DONE"
    return 0
}

# Every folder the user's other processes work in: working folders, programs,
# path arguments, an activated VIRTUAL_ENV, open files and mapped libraries,
# into MOLE_PURGE_PROC_PATHS. A process elsewhere holding one file of a build
# folder shows only in the last two.
# MOLE_PURGE_PROC_OK is false when /proc cannot be read, a process could not be
# placed, or the open and mapped files could not all be listed, and then every project counts as busy.
MOLE_PURGE_PROC_PATHS=()
MOLE_PURGE_PROC_OK=false
# The same paths as lookup sets, so a project is not compared with every open
# file of every process: each path itself, and every folder above one.
declare -gA MOLE_PURGE_PROC_AT=() MOLE_PURGE_PROC_BELOW=()
mole_purge_proc_index() {
    local path dir
    MOLE_PURGE_PROC_AT=()
    MOLE_PURGE_PROC_BELOW=()
    for path in "${MOLE_PURGE_PROC_PATHS[@]+"${MOLE_PURGE_PROC_PATHS[@]}"}"; do
        # An argument longer than any path can be (a class path) still names the
        # folders it starts with.
        if ((${#path} > 4096)); then
            path="${path:0:4096}"
        else
            MOLE_PURGE_PROC_AT[$path]=1
        fi
        dir="${path%/*}"
        while [[ -n "$dir" && -z "${MOLE_PURGE_PROC_BELOW[$dir]:-}" ]]; do
            MOLE_PURGE_PROC_BELOW[$dir]=1
            dir="${dir%/*}"
        done
    done
}
# Resolve path-like arguments against the owning process without probing
# the filesystem or starting a helper per argument. Keep absolute arguments
# on the existing fast path. A missing cwd cannot anchor a relative name.
mole_purge_relative_arg() {
    local base="$1" rest="$2" part
    [[ "$base" == /* && "$rest" == */* && "$rest" != -* && "$rest" != *://* ]] || return 1
    while [[ -n "$rest" ]]; do
        part="${rest%%/*}"
        if [[ "$rest" == */* ]]; then rest="${rest#*/}"; else rest=""; fi
        case "$part" in
            "" | .) ;;
            ..) base="${base%/*}" ;;
            *) base="${base%/}/$part" ;;
        esac
    done
    printf -v "$3" '%s' "${base:-/}"
}

mole_purge_proc_snapshot() {
    local pid dir path arg cwd
    local -a pid_dirs=()
    local -A seen=()
    MOLE_PURGE_PROC_PATHS=()
    MOLE_PURGE_PROC_OK=false
    [[ -d "$_MOLE_PROC_ROOT/self" ]] || return 2
    local pids_done=false pids_missed=false
    while IFS= read -r pid; do
        case "$pid" in
            "$MOLE_PURGE_PIDS_DONE")
                pids_done=true
                continue
                ;;
            "$MOLE_PURGE_PIDS_UNKNOWN")
                pids_missed=true
                continue
                ;;
        esac
        dir="$_MOLE_PROC_ROOT/$pid"
        pid_dirs+=("$dir")
        cwd=$(readlink -- "$dir/cwd" 2> /dev/null) || cwd=""
        for path in "$cwd" "$(readlink -- "$dir/exe" 2> /dev/null)"; do
            [[ "$path" == /* && -z "${seen[$path]:-}" ]] || continue
            seen[$path]=1
            MOLE_PURGE_PROC_PATHS+=("$path")
        done
        { while IFS= read -r -d '' arg; do
            arg="${arg#--*=}"
            if [[ "$arg" != /* ]]; then
                mole_purge_relative_arg "$cwd" "$arg" arg || continue
            fi
            [[ "$arg" == /* && -z "${seen[$arg]:-}" ]] || continue
            seen[$arg]=1
            MOLE_PURGE_PROC_PATHS+=("$arg")
        done < "$dir/cmdline"; } 2> /dev/null || true
        { while IFS= read -r -d '' arg; do
            [[ "$arg" == VIRTUAL_ENV=/* ]] || continue
            arg="${arg#VIRTUAL_ENV=}"
            [[ -z "${seen[$arg]:-}" ]] || continue
            seen[$arg]=1
            MOLE_PURGE_PROC_PATHS+=("$arg")
        done < "$dir/environ"; } 2> /dev/null || true
    done < <(mole_purge_other_pids)
    # A process it could not place, or a list cut short, could be the holder.
    [[ "$pids_done" == true && "$pids_missed" == false ]] || return 2
    local finished=false
    while IFS= read -r -d '' path; do
        case "$path" in
            "$MOLE_PURGE_HOLDERS_DONE") finished=true ;;
            # A shared library or device is in every process and in no project.
            /usr/lib/* | /usr/share/* | /lib/* | /lib64/* | /dev/* | /proc/* | /sys/*) ;;
            /*)
                if [[ -z "${seen[$path]:-}" ]]; then
                    seen[$path]=1
                    MOLE_PURGE_PROC_PATHS+=("$path")
                fi
                ;;
        esac
    done < <(mole_purge_proc_holders "${pid_dirs[@]+"${pid_dirs[@]}"}")
    # An unfinished answer could hide a holder, and that is a failed snapshot.
    [[ "$finished" == true ]] || return 2
    mole_purge_proc_index
    MOLE_PURGE_PROC_OK=true
    return 0
}

# 0 when folder $1 is a project of its own (a repository or a project file),
# as opposed to a folder that only holds projects.
mole_purge_is_project_dir() {
    local d="$1" f
    for f in .git package.json pnpm-workspace.yaml Cargo.toml go.mod pyproject.toml pom.xml \
        build.gradle build.gradle.kts settings.gradle settings.gradle.kts composer.json pubspec.yaml \
        CMakeLists.txt build.zig mix.exs; do
        [[ -e "$d/$f" ]] && return 0
    done
    return 1
}

# 0 when a process from the last snapshot works inside project folder $1, or
# sits in a folder above it, up to the scan root $2, that is a project itself
# (a dev server started at a monorepo's top), or when the snapshot could not
# be taken. A folder that only holds projects (~/www) never makes them busy.
mole_purge_project_busy() {
    local project="$1" root="$2" d
    [[ "$MOLE_PURGE_PROC_OK" == true ]] || return 0
    [[ -n "${MOLE_PURGE_PROC_AT[$project]:-}${MOLE_PURGE_PROC_BELOW[$project]:-}" ]] && return 0
    d="${project%/*}"
    while [[ "$d" == "$root" || "$d" == "$root/"* ]]; do
        [[ -n "${MOLE_PURGE_PROC_AT[$d]:-}" ]] && mole_purge_is_project_dir "$d" && return 0
        # A JS workspace links its packages into each other's node_modules,
        # so a process anywhere in it may use any package's dependencies.
        if [[ -n "${MOLE_PURGE_PROC_BELOW[$d]:-}" ]] &&
            { [[ -f "$d/pnpm-workspace.yaml" || -f "$d/lerna.json" || -f "$d/nx.json" || -f "$d/turbo.json" ]] ||
                { [[ -f "$d/package.json" ]] && grep -q '"workspaces"' "$d/package.json" 2> /dev/null; }; }; then
            return 0
        fi
        [[ "$d" == "$root" ]] && break
        d="${d%/*}"
    done
    return 1
}

# Whether files of project folder $1 itself changed in the last seven days,
# into MOLE_PURGE_PROJECT_ACTIVITY[$1]: recent, old or unknown. Installing
# leaves node_modules' times alone while its project is edited every day. Git's
# own files (an editor fetches in the background) and the folders only a tool
# writes are skipped; a folder this user cannot open holds none of their edits.
# The answer is kept until a caller empties the array, since one project often
# has several candidates.
declare -gA MOLE_PURGE_PROJECT_ACTIVITY=()
mole_purge_project_activity() {
    local project="$1" name out rc=0 state=old
    [[ -z "${MOLE_PURGE_PROJECT_ACTIVITY[$project]:-}" ]] || return 0
    local -a pruned=(-name .git)
    while IFS='|' read -r name _; do
        mole_purge_weak_name "$name" || pruned+=(-o -name "$name")
    done < <(mole_purge_target_table)
    out=$(mole_purge_timed "$MOLE_PURGE_PROBE_TIMEOUT" find "$project" -xdev -mindepth 1 \
        \( -type d \( "${pruned[@]}" -o ! -readable -o ! -executable \) -prune \) -o \
        \( -type f ! -name '.DS_Store' -mtime "-$MOLE_PURGE_MIN_AGE_DAYS" -print -quit \) 2> /dev/null) || rc=$?
    if [[ -n "$out" ]]; then
        state=recent
    elif [[ $rc -ne 0 ]]; then
        state=unknown
    fi
    MOLE_PURGE_PROJECT_ACTIVITY[$project]="$state"
}

# Activity of candidate $1 into MOLE_PURGE_ACTIVITY: recent, old or unknown.
# Changes in the last seven days to the folder and its contents count, Finder
# metadata files excluded, and then those to the project around it.
MOLE_PURGE_ACTIVITY=""
mole_purge_activity_of() {
    local path="$1" mtime now out rc=0
    MOLE_PURGE_ACTIVITY=unknown
    mtime=$(stat -c %Y -- "$path" 2> /dev/null) || return 0
    now=$(date +%s)
    if (((now - mtime) < MOLE_PURGE_MIN_AGE_DAYS * 86400)); then
        MOLE_PURGE_ACTIVITY=recent
        return 0
    fi
    out=$(mole_purge_timed "$MOLE_PURGE_PROBE_TIMEOUT" find "$path" \
        ! \( -type f -name '.DS_Store' \) -mtime "-$MOLE_PURGE_MIN_AGE_DAYS" -print -quit 2> /dev/null) || rc=$?
    [[ $rc -eq 0 ]] || return 0
    if [[ -n "$out" ]]; then
        MOLE_PURGE_ACTIVITY=recent
        return 0
    fi
    mole_purge_project_activity "${path%/*}"
    MOLE_PURGE_ACTIVITY="${MOLE_PURGE_PROJECT_ACTIVITY[${path%/*}]}"
}

mole_purge_activity() {
    mole_purge_activity_of "$1"
    echo "$MOLE_PURGE_ACTIVITY"
}

# Size in KB, or empty when du could not finish.
mole_purge_size_kb() {
    local kb
    kb=$(mole_purge_timed "$MOLE_PURGE_PROBE_TIMEOUT" du -skx -- "$1" 2> /dev/null | awk 'NR==1 {print $1}') || kb=""
    [[ "$kb" =~ ^[0-9]+$ ]] && printf '%s' "$kb"
    return 0
}

# Device and inode, the identity a removal checks against what was reviewed.
mole_purge_identity() { stat -c '%d:%i' -- "$1" 2> /dev/null; }

# 0 when $1 is a protected location. Below the home it is judged on the
# home's logical spelling, so a home under /var (Fedora Atomic's /var/home)
# keeps its own protected folders without protecting every project in it.
mole_purge_protected() {
    local path="$1" home_real
    home_real=$(readlink -e -- "$HOME" 2> /dev/null) || home_real="$HOME"
    if [[ "$path" == "$home_real/"* ]]; then
        mole_is_protected_path "$HOME/${path#"$home_real"/}"
    else
        mole_is_protected_path "$path"
    fi
}
