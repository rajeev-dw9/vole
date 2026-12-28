#!/usr/bin/env bats

# scripts/package-linux.sh: the .deb packages and the .run installers people
# are handed. Built once for this file into bats' own temp folder; nothing is
# installed on the machine (a .deb is only unpacked with dpkg-deb -x) and every
# installer run happens in the test's throwaway HOME.

load helpers

APP_ID=io.github.vole.Vole
MARKER=__VOLE_PACKED_COPY_FOLLOWS__

setup_file() {
    export PKG_DIST="$BATS_FILE_TMPDIR/dist"
    export PKG_SKIP=""
    local tool
    for tool in go dpkg-deb sha256sum; do
        if ! command -v "$tool" > /dev/null 2>&1; then
            PKG_SKIP="$tool is not on PATH, so the packages cannot be built"
            # A skip counts as a pass; where the packages must be tested, say so.
            if [[ "${VOLE_REQUIRE_PACKAGE_TESTS:-}" == 1 ]]; then
                echo "$PKG_SKIP" >&2
                return 1
            fi
            return 0
        fi
    done
    export PKG_VERSION PKG_CODENAME PKG_REAL_HOME="$HOME"
    PKG_VERSION="$(tr -d '[:space:]' < "$REPO/VERSION")"
    PKG_CODENAME="$(tr -d '[:space:]' < "$REPO/CODENAME")"
    # A test's own HOME hides the modules the build used.
    PKG_GOMODCACHE="$(go env GOMODCACHE)"
    export PKG_GOMODCACHE
    (cd "$REPO" && sha256sum go.mod go.sum && { sha256sum bin/*-go 2> /dev/null || true; }) > "$BATS_FILE_TMPDIR/before.sums"
    if ! bash "$REPO/scripts/package-linux.sh" "$PKG_DIST" > "$BATS_FILE_TMPDIR/build.log" 2>&1; then
        cat "$BATS_FILE_TMPDIR/build.log" >&2
        return 1
    fi
    export PKG_ROOT_AMD64="$BATS_FILE_TMPDIR/root-amd64" PKG_ROOT_ARM64="$BATS_FILE_TMPDIR/root-arm64"
    dpkg-deb -x "$PKG_DIST/vole_${PKG_VERSION}_amd64.deb" "$PKG_ROOT_AMD64"
    dpkg-deb -x "$PKG_DIST/vole_${PKG_VERSION}_arm64.deb" "$PKG_ROOT_ARM64"
    # What this machine can run, and the other one.
    export PKG_HOST_ARCH="" PKG_HOST_ROOT="" PKG_OTHER_ARCH=""
    case "$(uname -m)" in
        x86_64 | amd64) PKG_HOST_ARCH=x86_64 PKG_HOST_ROOT="$PKG_ROOT_AMD64" PKG_OTHER_ARCH=aarch64 ;;
        aarch64 | arm64) PKG_HOST_ARCH=aarch64 PKG_HOST_ROOT="$PKG_ROOT_ARM64" PKG_OTHER_ARCH=x86_64 ;;
    esac
}

needs_packages() {
    [[ -z "$PKG_SKIP" ]] || skip "$PKG_SKIP"
    RUN_FILE="$PKG_DIST/vole-$PKG_VERSION-linux-$PKG_HOST_ARCH.run"
    DEB_AMD64="$PKG_DIST/vole_${PKG_VERSION}_amd64.deb"
    DEB_ARM64="$PKG_DIST/vole_${PKG_VERSION}_arm64.deb"
    # The installer's temp folder, so a test can see it was cleaned up.
    export TMPDIR="$TEST_ROOT/tmp"
    mkdir -p "$TMPDIR"
}

needs_host_build() {
    needs_packages
    [[ -n "$PKG_HOST_ARCH" ]] || skip "no Vole build for $(uname -m)"
}

# Bytes before the packed copy: everything up to and including the marker line.
header_bytes() {
    local at
    at="$(LC_ALL=C grep -a -b -m 1 -x -e "$MARKER" -- "$1" | cut -d: -f1)"
    echo $((at + ${#MARKER} + 1))
}

nothing_installed() {
    [ ! -e "$HOME/.local" ]
    [ -z "$(ls -A "$HOME")" ]
    [ -z "$(ls -A "$TMPDIR")" ]
}

# ---- the build ---------------------------------------------------------------

@test "package-linux.sh writes both packages, both installers, SHA256SUMS and INSTALL.txt, and leaves the checkout alone" {
    needs_packages
    [ "$(ls "$PKG_DIST" | LC_ALL=C sort | tr '\n' ' ')" = "INSTALL.txt SHA256SUMS vole-$PKG_VERSION-linux-aarch64.run vole-$PKG_VERSION-linux-x86_64.run vole_${PKG_VERSION}_amd64.deb vole_${PKG_VERSION}_arm64.deb " ]
    (cd "$PKG_DIST" && sha256sum -c --strict SHA256SUMS)
    [ "$(wc -l < "$PKG_DIST/SHA256SUMS")" -eq 4 ]
    # The developer's own helpers, go.mod and go.sum are what they were.
    (cd "$REPO" && sha256sum -c --quiet "$BATS_FILE_TMPDIR/before.sums")
    # The help text says which file is for whom and how to start, remove and check it.
    local text
    text="$(cat "$PKG_DIST/INSTALL.txt")"
    [[ "$text" == *"sudo apt install ./vole_${PKG_VERSION}_amd64.deb"* ]]
    [[ "$text" == *"bash vole-$PKG_VERSION-linux-x86_64.run"* ]]
    [[ "$text" == *"vole_${PKG_VERSION}_arm64.deb"* && "$text" == *"vole-$PKG_VERSION-linux-aarch64.run"* ]]
    [[ "$text" == *"python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1"* ]]
    [[ "$text" == *"python3-gobject gtk4 libadwaita"* && "$text" == *"python-gobject python-cairo gtk4 libadwaita"* ]]
    [[ "$text" == *"sudo apt remove vole"* && "$text" == *"vole remove"* ]]
    [[ "$text" == *"UNOFFICIAL fork"* && "$text" == *"NOT affiliated"* && "$text" == *"GPL-3.0"* ]]
    [[ "$text" == *"Scan"* && "$text" == *"removes nothing"* ]]
    [[ "$text" == *"What Clean and Build output remove is deleted for good"* && "$text" != *"not straight to deletion"* ]]
    [[ "$text" == "VOLE $PKG_VERSION ($PKG_CODENAME) FOR LINUX"* ]]
    [[ "$text" == *"vole-$PKG_VERSION-linux-source.tar.gz"* ]]
    [[ "$text" != *"@VERSION@"* && "$text" != *"@CODENAME@"* ]]
}

@test "package-linux.sh says what is missing when go is not on PATH, and writes nothing" {
    needs_packages
    hide_host_command go
    run bash "$REPO/scripts/package-linux.sh" "$TEST_ROOT/out"
    [ "$status" -eq 1 ]
    [[ "$output" == *"go is not on PATH"* ]]
    [ ! -e "$TEST_ROOT/out" ]
}

# ---- the .deb ----------------------------------------------------------------

@test "the Go license goes out when the distribution keeps it outside GOROOT" {
    needs_packages
    # Arch and Debian: LICENSE is not in the folder go names.
    mkdir "$TEST_ROOT/goroot"
    fake_command go '[[ "$*" == "env GOROOT" ]] && { echo "'"$TEST_ROOT"'/goroot"; exit; }
exec "'"$(command -v go)"'" "$@"'
    source "$REPO/scripts/stage.sh"
    GOMODCACHE="$PKG_GOMODCACHE" vole_add_go_notices "$REPO" "$TEST_ROOT/notices" amd64
    [ "$(grep -A 3 '^### The Go standard library and runtime go' "$TEST_ROOT/notices" | tail -n 1)" = "Copyright 2009 The Go Authors." ]
    grep -q '^### charm.land/bubbletea/v2 v' "$TEST_ROOT/notices"
}

@test "deb control: name, version, architecture, a maintainer that is nobody, and the dependency list" {
    needs_packages
    [ "$(dpkg-deb -f "$DEB_AMD64" Package)" = vole ]
    [ "$(dpkg-deb -f "$DEB_AMD64" Version)" = "$PKG_VERSION" ]
    [ "$(dpkg-deb -f "$DEB_AMD64" Architecture)" = amd64 ]
    [ "$(dpkg-deb -f "$DEB_ARM64" Architecture)" = arm64 ]
    local deb
    for deb in "$DEB_AMD64" "$DEB_ARM64"; do
        [ "$(dpkg-deb -f "$deb" Maintainer)" = "Vole project <noreply@invalid>" ]
        [ "$(dpkg-deb -f "$deb" Depends)" = "bash, coreutils, findutils, procps, python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-4.0, gir1.2-adw-1, librsvg2-common" ]
        [ "$(dpkg-deb -f "$deb" Recommends)" = "sqlite3, sudo" ]
        [[ "$(dpkg-deb -f "$deb" Description)" == *"version $PKG_VERSION, \"$PKG_CODENAME\""* ]]
        [ "$(dpkg-deb -f "$deb" Section)" = utils ]
        [ "$(dpkg-deb -f "$deb" Priority)" = optional ]
        [[ "$(dpkg-deb -f "$deb" Installed-Size)" =~ ^[1-9][0-9]*$ ]]
        [[ "$(dpkg-deb -f "$deb" Description)" == *"unofficial fork of Mole CLI"* ]]
        [[ "$(dpkg-deb -f "$deb" Description)" == *"not affiliated with or endorsed by the Mole project"* ]]
        # Clean and purge delete for good: no promise that they use the Trash.
        [[ "$(dpkg-deb -f "$deb" Description)" == *"deleted for good"* ]]
        [ -z "$(dpkg-deb -f "$deb" Homepage)" ]
        # xz members: dpkg older than 1.21.18 cannot read the zstd Ubuntu defaults to.
        [ "$(ar t "$deb" | tr '\n' ' ')" = "debian-binary control.tar.xz data.tar.xz " ]
    done
}

@test "deb contents: owned by root, nothing world-writable, no bytecode, no .git, no gui/tests, only the expected places" {
    needs_packages
    local deb listing
    for deb in "$DEB_AMD64" "$DEB_ARM64"; do
        listing="$(dpkg-deb -c "$deb")"
        # Every entry is root/root.
        [ -z "$(awk '$2 != "root/root"' <<< "$listing")" ] || { awk '$2 != "root/root"' <<< "$listing"; return 1; }
        # No file or folder that others can write (links always read lrwxrwxrwx).
        [ -z "$(awk '$1 !~ /^l/ && substr($1, 9, 1) == "w"' <<< "$listing")" ]
        [ -z "$(awk '$1 !~ /^l/ && substr($1, 6, 1) == "w"' <<< "$listing")" ]
        # No setuid, setgid or sticky bits.
        [ -z "$(awk '$1 ~ /[sStT]/' <<< "$listing")" ]
        [[ "$listing" != *"__pycache__"* && "$listing" != *".pyc"* ]]
        [[ "$listing" != *"/.git"* ]]
        [[ "$listing" != *"gui/tests"* ]]
        # The installer's own files are for the .run, not for a package.
        [[ "$listing" != *"/opt/vole/install.sh"* && "$listing" != *"/opt/vole/scripts"* ]]
        # Only /opt/vole, the two commands, the launcher, the icon and the doc folder.
        [ -z "$(awk '{print $6}' <<< "$listing" | grep -Ev '^\./(opt/(vole/.*)?|usr/(bin/(vole|vole-gui)?|share/(applications/('"$APP_ID"'\.desktop)?|icons/.*|doc/(vole/(copyright)?)?)?)?)?$')" ]
        [ -z "$(awk '{print $6}' <<< "$listing" | grep '^\./usr/share/icons/' | grep -v '/$' | grep -v "/$APP_ID")" ]
    done
    # The program tree: what install.sh stages, with the helpers.
    local f
    for f in vole VERSION CODENAME LICENSE NOTICE README.md THIRD-PARTY-NOTICES.md appfiles.json INSTALLER \
        bin/clean.sh bin/remove.sh lib/core/common.sh gui/vole-gui gui/volegui/__main__.py "gui/data/$APP_ID.desktop"; do
        [ -f "$PKG_ROOT_AMD64/opt/vole/$f" ] || { echo "missing $f"; return 1; }
    done
    for f in vole bin/trash-go bin/status-go bin/analyze-go bin/clean.sh gui/vole-gui; do
        [ -x "$PKG_ROOT_AMD64/opt/vole/$f" ]
        [ -x "$PKG_ROOT_ARM64/opt/vole/$f" ]
    done
    [ "$(cat "$PKG_ROOT_AMD64/opt/vole/INSTALLER")" = deb ]
    diff "$REPO/LICENSE" "$PKG_ROOT_AMD64/opt/vole/LICENSE"
    diff "$REPO/NOTICE" "$PKG_ROOT_AMD64/opt/vole/NOTICE"
    # The licenses of the Go code inside the helpers go out with them.
    local notices="$PKG_ROOT_AMD64/opt/vole/THIRD-PARTY-NOTICES.md"
    grep -q 'The Go Authors' "$notices"
    grep -q '^### charm.land/bubbletea/v2 v' "$notices"
    grep -q '^### github.com/shirou/gopsutil/v4 v' "$notices"
    grep -q 'b3nj5m1n' "$notices"
    # md5sums covers every regular file.
    dpkg-deb -e "$DEB_AMD64" "$TEST_ROOT/control"
    (cd "$PKG_ROOT_AMD64" && md5sum -c --quiet "$TEST_ROOT/control/md5sums")
    [ "$(wc -l < "$TEST_ROOT/control/md5sums")" -eq "$(cd "$PKG_ROOT_AMD64" && find . -type f | wc -l)" ]
}

@test "deb links, launcher, icon and copyright resolve inside the package" {
    needs_packages
    local root
    for root in "$PKG_ROOT_AMD64" "$PKG_ROOT_ARM64"; do
        [ "$(readlink "$root/usr/bin/vole")" = /opt/vole/vole ]
        [ "$(readlink "$root/usr/bin/vole-gui")" = /opt/vole/gui/vole-gui ]
        [ -f "$root/opt/vole/vole" ]
        [ -x "$root/opt/vole/vole" ]
        [ -f "$root/opt/vole/gui/vole-gui" ]
        [ -x "$root/opt/vole/gui/vole-gui" ]
        # No other link in the package, so none can point outside it.
        [ "$(find "$root" -type l | wc -l)" -eq 2 ]

        local desktop="$root/usr/share/applications/$APP_ID.desktop" line target
        [ -f "$desktop" ]
        # Every Exec starts /usr/bin/vole-gui by its full path, which is the link above.
        [ "$(grep -c '^Exec=' "$desktop")" -ge 1 ]
        while IFS= read -r line; do
            target="${line#Exec=}"
            target="${target%% *}"
            [ "$target" = /usr/bin/vole-gui ] || { echo "$line"; return 1; }
        done < <(grep '^Exec=' "$desktop")
        grep -qx "Icon=$APP_ID" "$desktop"
        grep -qx 'Terminal=false' "$desktop"
        [ -f "$root/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg" ]
        [ -f "$root/usr/share/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg" ]
        [ ! -e "$root/usr/share/icons/hicolor/index.theme" ]

        local copyright="$root/usr/share/doc/vole/copyright"
        grep -qx 'Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/' "$copyright"
        grep -q '^License: GPL-3$' "$copyright"
        grep -q 'Mole CLI (Linux)' "$copyright"
        grep -q 'tw93 and the Mole contributors' "$copyright"
        grep -q '/opt/vole/NOTICE' "$copyright"
        grep -q 'Vole is an independent project' "$copyright"
        grep -q 'THIRD-PARTY-NOTICES.md' "$copyright"
    done
    if command -v desktop-file-validate > /dev/null 2>&1; then
        run desktop-file-validate "$PKG_ROOT_AMD64/usr/share/applications/$APP_ID.desktop"
        [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    fi
}

@test "deb desktop app: the launcher finds its package through the /usr/bin link and every Python file parses" {
    needs_packages
    [[ -x /usr/bin/python3 ]] || skip "python3 not available"
    local gui="$PKG_ROOT_AMD64/opt/vole/gui"
    # The launcher resolves its own folder through links, as /usr/bin/vole-gui needs.
    grep -q 'readlink -f' "$gui/vole-gui"
    bash -n "$gui/vole-gui"
    [ -f "$gui/volegui/__init__.py" ]
    [ -f "$gui/volegui/__main__.py" ]
    # Parsed only: nothing is imported, started or written.
    run /usr/bin/python3 -B -c '
import ast, pathlib, sys
bad = 0
for path in sorted(pathlib.Path(sys.argv[1]).rglob("*.py")):
    try:
        ast.parse(path.read_text(encoding="utf-8"), str(path))
    except SyntaxError as err:
        bad += 1
        print(f"{path}: {err}")
sys.exit(1 if bad else 0)
' "$gui"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ -z "$(find "$PKG_ROOT_AMD64" -name __pycache__)" ]
}

@test "deb maintainer scripts only refresh the desktop database and the icon cache, and only when the tools exist" {
    needs_packages
    dpkg-deb -e "$DEB_AMD64" "$TEST_ROOT/control"
    [ "$(ls "$TEST_ROOT/control" | LC_ALL=C sort | tr '\n' ' ')" = "control md5sums postinst postrm prerm " ]
    local script rest
    for script in postinst postrm; do
        [ -x "$TEST_ROOT/control/$script" ]
        [ "$(head -n 1 "$TEST_ROOT/control/$script")" = '#!/bin/sh' ]
        /bin/sh -n "$TEST_ROOT/control/$script"
        # Nothing but the guards and the two refresh commands.
        rest="$(grep -Ev '^[[:space:]]*(#.*)?$' "$TEST_ROOT/control/$script" \
            | grep -Ev '^[[:space:]]*(set -e|fi|exit 0)$' \
            | grep -Ev '^if \[ "\$1" = (configure|remove) \]( \|\| \[ "\$1" = purge \])?; then$' \
            | grep -Ev '^[[:space:]]*if command -v (update-desktop-database|gtk-update-icon-cache) > /dev/null 2>&1; then$' \
            | grep -Fvx '        update-desktop-database -q /usr/share/applications || true' \
            | grep -Fvx '        gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true' || true)"
        [ -z "$rest" ] || { echo "$script: $rest"; return 1; }
    done

    # Bytecode a root-run Vole left would keep dpkg from removing /opt/vole. Run
    # against the test's own folder, never the machine's /opt.
    local prerm="$TEST_ROOT/control/prerm" program="$TEST_ROOT/opt/vole/gui/volegui"
    [ -x "$prerm" ]
    [ "$(grep -c '/opt/vole/gui/volegui/__pycache__' "$prerm")" -eq 1 ]
    [ "$(grep -Ev '^[[:space:]]*(#.*)?$|^(set -e|fi|exit 0)$' "$prerm")" = 'if [ "$1" = remove ]; then
    rm -rf /opt/vole/gui/volegui/__pycache__' ]
    sed "s|/opt/vole|$TEST_ROOT/opt/vole|" "$prerm" > "$TEST_ROOT/prerm"
    mkdir -p "$program/__pycache__"
    touch "$program/__pycache__/app.pyc" "$program/app.py"
    /bin/sh "$TEST_ROOT/prerm" upgrade 99.0.0
    [ -d "$program/__pycache__" ]
    /bin/sh "$TEST_ROOT/prerm" remove
    [ "$(ls "$program")" = app.py ]

    # With stand-ins for the two tools: called on configure and on remove, not on upgrade.
    fake_command update-desktop-database 'echo "update-desktop-database $*" >> "'"$TEST_ROOT"'/calls"'
    fake_command gtk-update-icon-cache 'echo "gtk-update-icon-cache $*" >> "'"$TEST_ROOT"'/calls"'
    run /bin/sh "$TEST_ROOT/control/postinst" configure
    [ "$status" -eq 0 ]
    [ "$(cat "$TEST_ROOT/calls")" = "update-desktop-database -q /usr/share/applications
gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor" ]
    rm "$TEST_ROOT/calls"
    run /bin/sh "$TEST_ROOT/control/postrm" upgrade
    [ "$status" -eq 0 ]
    [ ! -e "$TEST_ROOT/calls" ]
    run /bin/sh "$TEST_ROOT/control/postrm" remove
    [ "$status" -eq 0 ]
    [ "$(wc -l < "$TEST_ROOT/calls")" -eq 2 ]
    rm "$TEST_ROOT/calls"
    # Without the tools: quiet success.
    mkdir "$TEST_ROOT/empty"
    PATH="$TEST_ROOT/empty" run /bin/sh "$TEST_ROOT/control/postinst" configure
    [ "$status" -eq 0 ]
    [ -z "$output" ]
    PATH="$TEST_ROOT/empty" run /bin/sh "$TEST_ROOT/control/postrm" purge
    [ "$status" -eq 0 ]
    [ ! -e "$TEST_ROOT/calls" ]
}

@test "helpers are built for each architecture: x86-64 in the amd64 files, aarch64 in the arm64 files" {
    needs_packages
    command -v file > /dev/null 2>&1 || skip "file not available"
    local tool out
    bash "$PKG_DIST/vole-$PKG_VERSION-linux-aarch64.run" --extract "$TEST_ROOT/arm" > /dev/null
    bash "$PKG_DIST/vole-$PKG_VERSION-linux-x86_64.run" --extract "$TEST_ROOT/x86" > /dev/null
    for tool in trash status analyze; do
        for out in "$PKG_ROOT_ARM64/opt/vole/bin/$tool-go" "$TEST_ROOT/arm/bin/$tool-go"; do
            out="$(file -b "$out")"
            [[ "$out" == *"ELF 64-bit LSB executable"* && "$out" == *"ARM aarch64"* && "$out" == *"statically linked"* ]] || { echo "$tool: $out"; return 1; }
        done
        for out in "$PKG_ROOT_AMD64/opt/vole/bin/$tool-go" "$TEST_ROOT/x86/bin/$tool-go"; do
            out="$(file -b "$out")"
            [[ "$out" == *"ELF 64-bit LSB executable"* && "$out" == *"x86-64"* && "$out" == *"statically linked"* ]] || { echo "$tool: $out"; return 1; }
        done
        # The package and the installer carry the same build.
        cmp "$PKG_ROOT_ARM64/opt/vole/bin/$tool-go" "$TEST_ROOT/arm/bin/$tool-go"
        cmp "$PKG_ROOT_AMD64/opt/vole/bin/$tool-go" "$TEST_ROOT/x86/bin/$tool-go"
    done
}

@test "nothing in the packages names the build machine: no checkout path, no home folder, no temp folder" {
    needs_packages
    bash "$PKG_DIST/vole-$PKG_VERSION-linux-aarch64.run" --extract "$TEST_ROOT/arm" > /dev/null
    bash "$PKG_DIST/vole-$PKG_VERSION-linux-x86_64.run" --extract "$TEST_ROOT/x86" > /dev/null
    dpkg-deb -e "$DEB_AMD64" "$TEST_ROOT/control-amd64"
    dpkg-deb -e "$DEB_ARM64" "$TEST_ROOT/control-arm64"
    local -a where=("$PKG_ROOT_AMD64" "$PKG_ROOT_ARM64" "$TEST_ROOT/arm" "$TEST_ROOT/x86" "$TEST_ROOT/control-amd64" "$TEST_ROOT/control-arm64")
    run grep -rlaF -e "$REPO" -e "vole-package." "${where[@]}"
    [ "$status" -eq 1 ] || { echo "$output"; return 1; }
    if [[ "$PKG_REAL_HOME" == /*/* ]]; then
        run grep -rlaF -e "$PKG_REAL_HOME/" "${where[@]}"
        [ "$status" -eq 1 ] || { echo "$output"; return 1; }
    fi
    # The script part of each installer too (the rest is the compressed copy above).
    local f
    for f in "$PKG_DIST"/*.run; do
        run grep -aF -e "$REPO" -e "$PKG_REAL_HOME/" <(head -c "$(header_bytes "$f")" "$f")
        [ "$status" -eq 1 ] || { echo "$output"; return 1; }
    done
    # Members are root:root in the installer's archive as well.
    tail -c "+$(($(header_bytes "$PKG_DIST/vole-$PKG_VERSION-linux-x86_64.run") + 1))" "$PKG_DIST/vole-$PKG_VERSION-linux-x86_64.run" > "$TEST_ROOT/payload.tar.gz"
    [ -z "$(tar -tvzf "$TEST_ROOT/payload.tar.gz" --numeric-owner | awk '$2 != "0/0"')" ]
    # And nothing in it is writable by group or others, or a link.
    [ -z "$(tar -tvzf "$TEST_ROOT/payload.tar.gz" | awk 'substr($1, 6, 1) == "w" || substr($1, 9, 1) == "w" || $1 ~ /^[lh]/')" ]
    [ "$(tar -tzf "$TEST_ROOT/payload.tar.gz" | cut -d/ -f1 | sort -u)" = "vole-$PKG_VERSION-linux-x86_64" ]
}

@test "unpacked deb runs from its own folder: vole --version says Package, status --json answers" {
    needs_host_build
    local vole="$PKG_HOST_ROOT/opt/vole/vole"
    run bash "$vole" --version
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Vole version $PKG_VERSION"* ]]
    [[ "$output" == *"Install: Package (deb)"* ]]
    # Through a link, as /usr/bin/vole is one.
    ln -s "$vole" "$TEST_ROOT/bin/vole"
    run vole --version
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Install: Package (deb)"* ]]

    run bash -c '"$1" status --json 2> /dev/null' _ "$vole"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == "{"* ]]
    if [[ -x /usr/bin/python3 ]]; then
        /usr/bin/python3 -B -c 'import json, sys; json.loads(sys.argv[1])' "$output"
    fi
    run bash "$vole" --help
    [ "$status" -eq 0 ]
    [[ "$output" == *"vole clean"* ]]
}

@test "vole remove from the unpacked deb names apt, removes nothing and fails" {
    needs_host_build
    local vole="$PKG_HOST_ROOT/opt/vole/vole" before
    before="$(cd "$PKG_HOST_ROOT" && find . | LC_ALL=C sort | md5sum)"
    mkdir -p "$HOME/.config/vole" "$HOME/.cache/vole" "$HOME/.local/state/vole"
    echo Trash > "$HOME/.config/vole/whitelist"
    local flag
    for flag in --yes --dry-run ""; do
        # shellcheck disable=SC2086
        run bash "$vole" remove $flag < /dev/null
        [ "$status" -eq 1 ] || { echo "$flag: $output"; return 1; }
        [[ "$output" == *"installed as a system package"* ]]
        [[ "$output" == *"sudo apt remove vole"* ]]
        [[ "$output" == *"Nothing was removed"* ]]
        [[ "$output" != *"delete that folder yourself"* ]]
        [[ "$output" != *"Vole removed"* ]]
    done
    [ "$(cd "$PKG_HOST_ROOT" && find . | LC_ALL=C sort | md5sum)" = "$before" ]
    [ "$(cat "$HOME/.config/vole/whitelist")" = Trash ]
    [ -d "$HOME/.cache/vole" ]
    [ -d "$HOME/.local/state/vole" ]
}

# ---- the .run installer ------------------------------------------------------

@test "run installer: installs into the home folder only, vole runs from it, vole remove --yes undoes it" {
    needs_host_build
    run bash "$RUN_FILE"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Vole $PKG_VERSION ($PKG_CODENAME) installed in ~/.local/share/vole"* ]]
    local root="$HOME/.local/share/vole"
    [ -x "$root/vole" ]
    [ -x "$root/bin/trash-go" ]
    [ -x "$root/bin/status-go" ]
    [ -x "$root/bin/analyze-go" ]
    [ -f "$root/LICENSE" ]
    [ -f "$root/NOTICE" ]
    [ -x "$root/gui/vole-gui" ]
    [ "$(readlink "$HOME/.local/bin/vole")" = "$root/vole" ]
    [ "$(readlink "$HOME/.local/bin/vole-gui")" = "$root/gui/vole-gui" ]
    grep -Fxq "Exec=\"$root/gui/vole-gui\"" "$HOME/.local/share/applications/$APP_ID.desktop"
    [ -f "$HOME/.local/share/icons/hicolor/scalable/apps/$APP_ID.svg" ]
    # Nothing else in the home folder, and the temp folder is empty again.
    [ "$(ls -A "$HOME")" = ".local" ]
    [ -z "$(ls -A "$TMPDIR")" ]
    # A home install is not a package, and carries no installer files.
    [ ! -e "$root/INSTALLER" ]
    [ ! -e "$root/install.sh" ]
    [ ! -e "$root/scripts" ]
    # The same files as the package's /opt/vole, apart from that marker.
    diff <(cd "$root" && find . | LC_ALL=C sort) <(cd "$PKG_HOST_ROOT/opt/vole" && find . ! -path ./INSTALLER | LC_ALL=C sort)
    [ -z "$(find "$root" ! -type l -perm /022)" ]
    [ -z "$(find "$root" -type l)" ]

    run bash "$HOME/.local/bin/vole" --version
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Vole version $PKG_VERSION"* ]]
    [[ "$output" == *"Install: Installed"* ]]
    run bash -c '"$HOME/.local/bin/vole" status --json 2> /dev/null'
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == "{"* ]]

    run bash "$HOME/.local/bin/vole" remove --yes
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Vole removed"* ]]
    [ ! -e "$root" ]
    [ ! -e "$HOME/.local/bin/vole" ]
    [ ! -e "$HOME/.local/bin/vole-gui" ]
    [ ! -e "$HOME/.local/share/applications/$APP_ID.desktop" ]
    [ ! -e "$HOME/.local/share/icons/hicolor/scalable/apps/$APP_ID.svg" ]
    [ ! -e "$HOME/.local/share/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg" ]
    # Only empty folders are left.
    [ -z "$(find "$HOME" ! -type d ! -name 'icon-theme.cache' ! -name 'mimeinfo.cache')" ]
}

@test "run installer: running it again updates in place and keeps the user's settings" {
    needs_host_build
    bash "$RUN_FILE" > /dev/null
    echo stale > "$HOME/.local/share/vole/stale-file"
    echo 0.0.1 > "$HOME/.local/share/vole/VERSION"
    mkdir -p "$HOME/.config/vole"
    echo Trash > "$HOME/.config/vole/whitelist"
    run bash "$RUN_FILE"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ ! -e "$HOME/.local/share/vole/stale-file" ]
    [ "$(tr -d '[:space:]' < "$HOME/.local/share/vole/VERSION")" = "$PKG_VERSION" ]
    [ -x "$HOME/.local/share/vole/vole" ]
    [ -z "$(find "$HOME/.local/share" -maxdepth 1 -name '.vole-*')" ]
    [ "$(cat "$HOME/.config/vole/whitelist")" = Trash ]
    [ "$(readlink "$HOME/.local/bin/vole")" = "$HOME/.local/share/vole/vole" ]
    [ -z "$(ls -A "$TMPDIR")" ]
    run bash "$HOME/.local/bin/vole" --version
    [[ "$output" == *"Vole version $PKG_VERSION"* ]]
}

@test "run installer: a newer installed Vole is kept unless --downgrade is given" {
    needs_host_build
    bash "$RUN_FILE" --no-gui > /dev/null
    echo 99.0.0 > "$HOME/.local/share/vole/VERSION"
    run bash "$RUN_FILE" --no-gui
    [ "$status" -eq 1 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Vole 99.0.0 is installed and is newer"* && "$output" == *"--downgrade"* ]]
    [ "$(cat "$HOME/.local/share/vole/VERSION")" = 99.0.0 ]
    run bash "$RUN_FILE" --no-gui --downgrade
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"99.0.0 replaced by the older $PKG_VERSION"* ]]
    [ "$(tr -d '[:space:]' < "$HOME/.local/share/vole/VERSION")" = "$PKG_VERSION" ]
}

@test "source-archive.sh names the edition and joins SHA256SUMS in either order" {
    needs_packages
    git -C "$REPO" rev-parse --git-dir > /dev/null 2>&1 || skip "no git checkout"
    local out="$TEST_ROOT/out" name="vole-$PKG_VERSION-linux-source"
    mkdir "$out"
    cp "$PKG_DIST"/* "$out/"
    run bash "$REPO/scripts/source-archive.sh" "$out"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ "$(tar -tzf "$out/$name.tar.gz" | cut -d/ -f1 | sort -u)" = "$name" ]
    tar -tzf "$out/$name.tar.gz" | grep -qx "$name/install.sh"
    (cd "$out" && sha256sum -c --strict SHA256SUMS)
    [ "$(wc -l < "$out/SHA256SUMS")" -eq 5 ]
    [ "$(stat -c %a "$out/SHA256SUMS")" = 644 ]
}

@test "dist-readme.sh names both editions' files by the versions they carry" {
    needs_packages
    mkdir -p "$TEST_ROOT/both/vole" "$TEST_ROOT/both/vole-mac"
    cp -R "$REPO/scripts" "$REPO/VERSION" "$REPO/CODENAME" "$TEST_ROOT/both/vole/"
    printf '#!/bin/bash\nVERSION="3.4.5"\n' > "$TEST_ROOT/both/vole-mac/vole"
    run bash "$TEST_ROOT/both/vole/scripts/dist-readme.sh" "$TEST_ROOT/README.txt"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    grep -q "^VOLE $PKG_VERSION ($PKG_CODENAME)" "$TEST_ROOT/README.txt"
    local f
    for f in "$PKG_DIST"/*.deb "$PKG_DIST"/*.run "vole-$PKG_VERSION-linux-source.tar.gz" Vole-3.4.5-macos.zip Vole-3.4.5-macos-source.tar.gz; do
        grep -qF "/${f##*/} " "$TEST_ROOT/README.txt" || { echo "missing ${f##*/}"; return 1; }
    done
}

@test "run installer: --no-gui reaches install.sh and leaves the desktop app out" {
    needs_host_build
    run bash "$RUN_FILE" --no-gui
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ -x "$HOME/.local/share/vole/vole" ]
    [ ! -e "$HOME/.local/share/vole/gui" ]
    [ ! -e "$HOME/.local/bin/vole-gui" ]
    [ ! -e "$HOME/.local/share/applications/$APP_ID.desktop" ]
    run bash "$HOME/.local/bin/vole" --version
    [[ "$output" == *"Install: Installed"* ]]
}

@test "run installer: one changed byte in the packed copy is refused before anything is unpacked" {
    needs_host_build
    local bad="$TEST_ROOT/bad.run" at byte
    cp "$RUN_FILE" "$bad"
    at=$(($(header_bytes "$bad") + 4096))
    byte="$(od -An -tu1 -j "$at" -N 1 "$bad" | tr -d ' ')"
    printf "\\$(printf '%03o' $(((byte + 1) % 256)))" | dd of="$bad" bs=1 seek="$at" conv=notrunc 2> /dev/null
    [ "$(wc -c < "$bad")" -eq "$(wc -c < "$RUN_FILE")" ]
    if cmp -s "$bad" "$RUN_FILE"; then return 1; fi
    run bash "$bad"
    [ "$status" -eq 1 ] || { echo "$output"; return 1; }
    [[ "$output" == *"changed or damaged"* ]]
    [[ "$output" == *"Nothing was installed"* ]]
    nothing_installed
    # Unpacking alone is refused the same way.
    run bash "$bad" --extract "$TEST_ROOT/unpacked"
    [ "$status" -eq 1 ]
    [[ "$output" == *"changed or damaged"* ]]
    [ ! -e "$TEST_ROOT/unpacked" ]
    # So are extra bytes after the end.
    cp "$RUN_FILE" "$bad"
    printf 'x' >> "$bad"
    run bash "$bad"
    [ "$status" -eq 1 ]
    [[ "$output" == *"changed or damaged"* ]]
    nothing_installed
}

@test "run installer: a file cut short is refused, wherever the cut falls" {
    needs_host_build
    local cut="$TEST_ROOT/cut.run" size head
    size="$(wc -c < "$RUN_FILE")"
    head="$(header_bytes "$RUN_FILE")"
    # Most of the packed copy missing, and only its last byte missing.
    local keep
    for keep in $((head + (size - head) / 2)) $((size - 1)); do
        head -c "$keep" "$RUN_FILE" > "$cut"
        run bash "$cut"
        [ "$status" -eq 1 ] || { echo "$keep: $output"; return 1; }
        [[ "$output" == *"this file is incomplete"* ]]
        [[ "$output" == *"of the $((size - head)) bytes"* ]]
        [[ "$output" == *"Nothing was installed"* ]]
        nothing_installed
    done
    # Cut right after the script: no packed copy at all.
    head -c "$head" "$RUN_FILE" > "$cut"
    run bash "$cut"
    [ "$status" -eq 1 ]
    [[ "$output" == *"this file is incomplete"* ]]
    nothing_installed
    # Cut before the marker line: still refused.
    head -c $((head - 30)) "$RUN_FILE" > "$cut"
    run bash "$cut"
    [ "$status" -eq 1 ]
    [[ "$output" == *"this file is incomplete"* ]]
    nothing_installed
    # Cut inside the script, early or late: bash cannot parse it, so no line of it runs.
    for keep in $((head / 3)) $((head / 2)) $((head - 200)) $((head - 40)); do
        head -c "$keep" "$RUN_FILE" > "$cut"
        run bash "$cut"
        [ "$status" -ne 0 ] || { echo "$keep: $output"; return 1; }
        # Newer versions of bash name an open quote without "syntax error".
        [[ "$output" == *"syntax error"* || "$output" == *"unexpected EOF"* ]] || { echo "$keep: $output"; return 1; }
        [[ "$output" != *"installed in"* ]]
        nothing_installed
    done
}

@test "run installer: --extract only unpacks, into a new or empty folder" {
    needs_packages
    local f="$PKG_DIST/vole-$PKG_VERSION-linux-x86_64.run"
    run bash "$f" --extract "$TEST_ROOT/unpacked"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"unpacked into"* && "$output" == *"Nothing was installed"* ]]
    [ -x "$TEST_ROOT/unpacked/vole" ]
    [ -x "$TEST_ROOT/unpacked/install.sh" ]
    [ -f "$TEST_ROOT/unpacked/scripts/stage.sh" ]
    [ -f "$TEST_ROOT/unpacked/LICENSE" ]
    [ -f "$TEST_ROOT/unpacked/NOTICE" ]
    [ -x "$TEST_ROOT/unpacked/bin/analyze-go" ]
    [ -z "$(find "$TEST_ROOT/unpacked" -name __pycache__ -o -name .git -o -path '*/gui/tests')" ]
    nothing_installed
    # --extract=DIR too, and an empty folder is fine.
    mkdir "$TEST_ROOT/empty"
    run bash "$f" "--extract=$TEST_ROOT/empty"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ -x "$TEST_ROOT/empty/install.sh" ]
    # A folder with something in it is left alone, as is a file.
    mkdir "$TEST_ROOT/full"
    echo mine > "$TEST_ROOT/full/notes.txt"
    run bash "$f" --extract "$TEST_ROOT/full"
    [ "$status" -eq 1 ]
    [[ "$output" == *"is not empty"* ]]
    [ "$(ls -A "$TEST_ROOT/full")" = notes.txt ]
    run bash "$f" --extract "$TEST_ROOT/full/notes.txt"
    [ "$status" -eq 1 ]
    [ "$(cat "$TEST_ROOT/full/notes.txt")" = mine ]
    run bash "$f" --extract
    [ "$status" -eq 2 ]
    [[ "$output" == *"--extract needs a folder"* ]]
    nothing_installed
}

@test "run installer: the unpacked copy installs with its own install.sh" {
    needs_host_build
    bash "$RUN_FILE" --extract "$TEST_ROOT/unpacked" > /dev/null
    run bash "$TEST_ROOT/unpacked/install.sh"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ -x "$HOME/.local/share/vole/vole" ]
    [ ! -e "$HOME/.local/share/vole/install.sh" ]
    run bash "$HOME/.local/bin/vole" --version
    [[ "$output" == *"Install: Installed"* ]]
}

@test "run installer: --help, an unknown option and the other architecture's file install nothing" {
    needs_host_build
    run bash "$RUN_FILE" --help
    [ "$status" -eq 0 ]
    [[ "$output" == *"Vole $PKG_VERSION ($PKG_CODENAME) installer for Linux ($PKG_HOST_ARCH)"* ]]
    [[ "$output" == *"--no-gui"* && "$output" == *"--extract DIR"* ]]
    [[ "$output" == *"unofficial fork"* ]]
    nothing_installed
    run bash "$RUN_FILE" --force
    [ "$status" -eq 2 ]
    [[ "$output" == *"unknown option: --force"* ]]
    nothing_installed
    run bash "$PKG_DIST/vole-$PKG_VERSION-linux-$PKG_OTHER_ARCH.run"
    [ "$status" -eq 1 ]
    [[ "$output" == *"this file is for $PKG_OTHER_ARCH computers"* ]]
    [[ "$output" == *"vole-$PKG_VERSION-linux-$PKG_HOST_ARCH.run"* ]]
    nothing_installed
    # Started with a shell that is not bash, it says how to start it instead.
    if [[ -z "$(sh -c 'echo "${BASH_VERSION:-}"')" ]]; then
        run sh "$RUN_FILE"
        [ "$status" -eq 1 ] || { echo "$output"; return 1; }
        [[ "$output" == *"this needs bash. Run it as: bash vole-$PKG_VERSION-linux-$PKG_HOST_ARCH.run"* ]]
        nothing_installed
    fi
    # Fed to bash on standard input there is no file to read the copy from.
    run bash -c 'cd "$1" && bash < "$2"' _ "$TEST_ROOT" "$RUN_FILE"
    [ "$status" -eq 1 ]
    [[ "$output" == *"save this installer as a file"* ]]
    nothing_installed
}

@test "run installer: refuses root before it reads or writes anything" {
    needs_host_build
    unshare -r true 2> /dev/null || skip "no unprivileged user namespace to play root in"
    run unshare -r bash "$RUN_FILE"
    [ "$status" -eq 1 ] || { echo "$output"; return 1; }
    [[ "$output" == *"without sudo"* ]]
    nothing_installed
    run unshare -r bash "$RUN_FILE" --extract "$TEST_ROOT/unpacked"
    [ "$status" -eq 1 ]
    [ ! -e "$TEST_ROOT/unpacked" ]
}

@test "run installer: leaves a folder that is not a Vole install alone" {
    needs_host_build
    mkdir -p "$HOME/.local/share/vole"
    echo mine > "$HOME/.local/share/vole/notes.txt"
    run bash "$RUN_FILE"
    [ "$status" -eq 1 ]
    [[ "$output" == *"is not a Vole install"* ]]
    [ "$(cat "$HOME/.local/share/vole/notes.txt")" = mine ]
    [ ! -e "$HOME/.local/bin/vole" ]
    [ -z "$(ls -A "$TMPDIR")" ]
}
