#!/bin/bash
# Vole - the one list of the files a Vole tree is made of. Sourced, never run:
#
#   install.sh                  a checkout or an unpacked archive, into the home folder
#   scripts/build-release.sh    the release archives
#   scripts/package-linux.sh    the .deb packages and the .run installers
#
# A new runtime file is added here and nowhere else. The functions only read
# <src> and only write below <dest>. Every step says `|| return 1`: callers use
# `vole_stage_tree ... || fail`, and bash ignores `set -e` in a function called
# that way, so a full disk would otherwise pass for success.

# The three Go helpers the bash commands run, as bin/<name>-go.
VOLE_HELPERS=(trash status analyze)

# Files copied from the top of the tree.
VOLE_TOP_FILES=(vole VERSION CODENAME LICENSE NOTICE README.md THIRD-PARTY-NOTICES.md appfiles.json)

# vole_release <src>: sets VOLE_RELEASE_VERSION (2.0.0) and VOLE_RELEASE_NAME
# (Birch) from VERSION and CODENAME, the only places they are written down.
vole_release() {
    local src="$1"
    VOLE_RELEASE_VERSION="$(tr -d '[:space:]' < "$src/VERSION")" || return 1
    VOLE_RELEASE_NAME="$(tr -d '[:space:]' < "$src/CODENAME")" || return 1
    [[ "$VOLE_RELEASE_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
        echo "VERSION does not hold a release version: $VOLE_RELEASE_VERSION" >&2
        return 1
    }
    [[ "$VOLE_RELEASE_NAME" =~ ^[A-Za-z]+$ ]] || {
        echo "CODENAME does not hold one word: $VOLE_RELEASE_NAME" >&2
        return 1
    }
}

# vole_stage_tree <src> <dest> [gui|no-gui]
# Copies everything but the helpers: the entry script and notices, bin/*.sh,
# lib/ and, unless no-gui, the desktop app (gui/ without its tests, Python
# bytecode and editor leftovers). Ends with modes nobody else can write to.
vole_stage_tree() {
    local src="$1" dest="$2" gui="${3:-gui}" name entry
    mkdir -p -- "$dest/bin" || return 1
    for name in "${VOLE_TOP_FILES[@]}"; do
        cp -- "$src/$name" "$dest/$name" || return 1
    done
    cp -- "$src"/bin/*.sh "$dest/bin/" || return 1
    cp -R -- "$src/lib" "$dest/lib" || return 1
    if [[ "$gui" == gui ]]; then
        [[ -f "$src/gui/vole-gui" && -d "$src/gui/volegui" && -d "$src/gui/data" ]] || {
            echo "The desktop app is missing from $src/gui." >&2
            return 1
        }
        mkdir -p -- "$dest/gui" || return 1
        for entry in "$src"/gui/*; do
            case "${entry##*/}" in
                tests | __pycache__) continue ;;
            esac
            cp -R -- "$entry" "$dest/gui/" || return 1
        done
    fi
    find "$dest" -type d \( -name '__pycache__' -o -name '.pytest_cache' -o -name '.mypy_cache' \) -prune -exec rm -rf -- {} + || return 1
    find "$dest" -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '*~' -o -name '*.swp' -o -name '*.orig' -o -name '*.rej' \) -exec rm -f -- {} + || return 1
    chmod -R u+rwX,go+rX,go-w -- "$dest" || return 1
}

# vole_helpers_built <src>: 0 when the three helpers are there. Not -x: that is
# false for every file on a noexec mount, a common setting for the /tmp the .run
# installer unpacks into, and the installed copies get their mode below.
vole_helpers_built() {
    local src="$1" tool
    for tool in "${VOLE_HELPERS[@]}"; do
        [[ -f "$src/bin/$tool-go" && -s "$src/bin/$tool-go" ]] || return 1
    done
}

# vole_stage_helpers <src> <dest>: copy the helpers already built in <src>.
vole_stage_helpers() {
    local src="$1" dest="$2" tool
    mkdir -p -- "$dest/bin" || return 1
    for tool in "${VOLE_HELPERS[@]}"; do
        cp -- "$src/bin/$tool-go" "$dest/bin/$tool-go" || return 1
        chmod 755 -- "$dest/bin/$tool-go" || return 1
    done
}

# vole_build_helpers <src> <dest> <goarch>: build the helpers for Linux on
# <goarch> straight into <dest>/bin (an absolute path), so the checkout's own
# bin/*-go are never replaced by another architecture's.
vole_build_helpers() {
    local src="$1" dest="$2" goarch="$3" tool
    [[ "$dest" == /* ]] || {
        echo "vole_build_helpers needs an absolute destination, got $dest" >&2
        return 1
    }
    command -v go > /dev/null 2>&1 || {
        echo "Go is not on PATH; the helper programs need Go 1.26 or newer to build." >&2
        return 1
    }
    mkdir -p -- "$dest/bin" || return 1
    for tool in "${VOLE_HELPERS[@]}"; do
        (cd "$src" && GOOS=linux GOARCH="$goarch" CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" \
            -o "$dest/bin/$tool-go" "./cmd/$tool") || return 1
        chmod 755 -- "$dest/bin/$tool-go" || return 1
    done
}

# vole_add_go_notices <src> <notices file> <goarch>: append the license texts of
# everything linked into the helpers, the Go runtime included. Their licenses
# ask for the text to go out with the programs, not only with the source.
vole_add_go_notices() {
    local src="$1" notices="$2" goarch="$3" modules path version dir file found
    local runtime="The Go standard library and runtime"
    local -a files
    modules="$(cd "$src" && GOOS=linux GOARCH="$goarch" CGO_ENABLED=0 go list -deps \
        -f '{{with .Module}}{{if not .Main}}{{.Path}}|{{.Version}}|{{.Dir}}{{end}}{{end}}' \
        "${VOLE_HELPERS[@]/#/./cmd/}")" || return 1
    modules="$(printf '%s\n%s\n' "$runtime|$(cd "$src" && go env GOVERSION)|$(cd "$src" && go env GOROOT)" \
        "$(LC_ALL=C sort -u <<< "$modules")")" || return 1
    printf '\n## Go code in the helper programs\n\nbin/trash-go, bin/status-go and bin/analyze-go contain the code below.\n' >> "$notices" || return 1
    while IFS='|' read -r path version dir; do
        [[ -n "$path" ]] || continue
        printf '\n### %s %s\n' "$path" "$version" >> "$notices" || return 1
        found=false
        files=("$dir"/LICENSE* "$dir"/LICENCE* "$dir"/COPYING* "$dir"/NOTICE*)
        # Arch, Debian and others keep Go's license outside GOROOT, each in a
        # place of its own; packaging/go-LICENSE is the same text.
        [[ "$path" == "$runtime" && ! -f "$dir/LICENSE" ]] && files=("$src/packaging/go-LICENSE")
        for file in "${files[@]}"; do
            [[ -f "$file" ]] || continue
            [[ "${file##*/}" == NOTICE* ]] || found=true
            { printf '\n```\n' && cat -- "$file" && printf '\n```\n'; } >> "$notices" || return 1
        done
        [[ "$found" == true ]] || {
            echo "$path $version has no license file to pass on." >&2
            return 1
        }
    done <<< "$modules"
}

# vole_write_sums <folder> <version>: SHA256SUMS over that version's packages,
# installers and source archive, whichever are there, so the order in which
# package-linux.sh and source-archive.sh run does not matter.
vole_write_sums() {
    (
        cd "$1" || exit 1
        files=()
        for file in "vole_$2"_*.deb "vole-$2-linux"-*.run "vole-$2-linux-source.tar.gz"; do
            [[ -f "$file" ]] && files+=("$file")
        done
        [[ ${#files[@]} -gt 0 ]] || exit 1
        sha256sum -- "${files[@]}" > SHA256SUMS && chmod 644 -- SHA256SUMS
    )
}

# vole_stage_installer <src> <dest>: what an archive needs to install itself,
# beside the tree: install.sh and this file, which install.sh reads.
vole_stage_installer() {
    local src="$1" dest="$2"
    mkdir -p -- "$dest/scripts" || return 1
    cp -- "$src/install.sh" "$dest/install.sh" || return 1
    cp -- "$src/scripts/stage.sh" "$dest/scripts/stage.sh" || return 1
    chmod 755 -- "$dest/install.sh" "$dest/scripts" || return 1
    chmod 644 -- "$dest/scripts/stage.sh" || return 1
}

# vole_pack_archive <parent> <folder> <archive.tar.gz>
# One top folder, files owned by root:root in the archive (unpack with
# --no-same-owner, so they end up owned by whoever unpacks). With GNU tar the
# order is sorted and, when SOURCE_DATE_EPOCH is set, the times are fixed.
vole_pack_archive() {
    local parent="$1" folder="$2" archive="$3"
    local -a opts
    if grep -q 'GNU tar' < <(tar --version 2> /dev/null); then
        opts=(--sort=name --owner=0 --group=0 --numeric-owner)
        [[ "${SOURCE_DATE_EPOCH:-}" =~ ^[0-9]+$ ]] && opts+=("--mtime=@$SOURCE_DATE_EPOCH")
        tar "${opts[@]}" -C "$parent" -cf - "$folder" | gzip -n -9 > "$archive"
    else
        COPYFILE_DISABLE=1 tar --no-xattrs --uid 0 --gid 0 -C "$parent" -czf "$archive" "$folder"
    fi
}
