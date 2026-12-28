#!/bin/bash
# Build the files to hand to other people:
#
#   vole_<version>_amd64.deb, vole_<version>_arm64.deb
#       Debian packages (Debian, Ubuntu, Mint, Pop!_OS): the program in
#       /opt/vole, commands in /usr/bin, launcher and icon in /usr/share.
#   vole-<version>-linux-x86_64.run, vole-<version>-linux-aarch64.run
#       Self-extracting installers for any distribution: a script
#       (packaging/run-header.sh) followed by the release archive, which runs
#       the bundled install.sh into the user's home folder.
#   SHA256SUMS, INSTALL.txt
#
# Usage: scripts/package-linux.sh [output-folder]      default: ../dist/linux
#
# Needs go, dpkg-deb, tar, gzip and sha256sum. Everything is built in a
# temporary folder: the checkout's own bin/*-go are not replaced, nothing is
# downloaded and nothing is installed. Files of the same name in the output
# folder are replaced; nothing else there is touched. Set SOURCE_DATE_EPOCH for
# fixed file times.
#
# The file list is scripts/stage.sh, shared with install.sh and
# scripts/build-release.sh; the .deb adds only /opt/vole/INSTALLER, which is
# how `vole remove` and `vole --version` know a package owns that copy.

set -euo pipefail
umask 022

ROOT="$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)"
# shellcheck source=scripts/stage.sh
source "$ROOT/scripts/stage.sh"

die() {
    printf 'package-linux: %s\n' "$1" >&2
    exit 1
}

case "${1:-}" in
    -h | --help)
        sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        exit 0
        ;;
    -*) die "unknown option: $1" ;;
esac
[[ $# -le 1 ]] || die "usage: scripts/package-linux.sh [output-folder]"
OUT="${1:-$ROOT/../dist/linux}"

command -v go > /dev/null 2>&1 || die "go is not on PATH. The helper programs need Go 1.26 or newer; add its bin folder to PATH and run this again."
for tool in dpkg-deb tar gzip sha256sum sed find du od; do
    command -v "$tool" > /dev/null 2>&1 || die "the '$tool' command is needed and was not found."
done

vole_release "$ROOT" || die "VERSION and CODENAME name the release; fix them first."
VERSION="$VOLE_RELEASE_VERSION"
CODENAME="$VOLE_RELEASE_NAME"

APP_ID="io.github.vole.Vole"
PKG="$ROOT/packaging"
for file in deb/control.in deb/copyright deb/postinst deb/prerm deb/postrm run-header.sh INSTALL.txt.in go-LICENSE; do
    [[ -f "$PKG/$file" ]] || die "packaging/$file is missing."
done
[[ -f "$ROOT/gui/data/$APP_ID.desktop" ]] || die "gui/data/$APP_ID.desktop is missing."
for file in "scalable/apps/$APP_ID.svg" "symbolic/apps/$APP_ID-symbolic.svg"; do
    [[ -f "$ROOT/gui/data/icons/hicolor/$file" ]] || die "gui/data/icons/hicolor/$file is missing."
done

# Go may not fetch another toolchain behind our back, and a go.work above the
# checkout does not apply.
export GOTOOLCHAIN="${GOTOOLCHAIN:-local}" GOWORK=off

WORK="$(mktemp -d "${TMPDIR:-/tmp}/vole-package.XXXXXX")"
cleanup() {
    [[ -n "$WORK" && -d "$WORK" ]] && rm -rf -- "$WORK"
    return 0
}
trap cleanup EXIT
mkdir -p "$WORK/out"

# 3e 00 is x86-64 and b7 00 is AArch64 in an ELF header's machine field.
elf_machine() { od -An -tx1 -j18 -N2 -- "$1" | tr -d ' \n'; }

build_deb() {
    local tree="$1" deb_arch="$2" root="$WORK/deb-$2" file target rel
    mkdir -p "$root/opt" "$root/usr/bin" "$root/usr/share/applications" "$root/usr/share/doc/vole" "$root/DEBIAN"
    cp -R -- "$tree" "$root/opt/vole"
    printf 'deb\n' > "$root/opt/vole/INSTALLER"

    ln -s /opt/vole/vole "$root/usr/bin/vole"
    ln -s /opt/vole/gui/vole-gui "$root/usr/bin/vole-gui"

    # The launcher starts the command by its full path, whatever else named
    # vole-gui is on the user's PATH. Arguments after the command are kept.
    sed 's|^Exec=vole-gui|Exec=/usr/bin/vole-gui|' "$tree/gui/data/$APP_ID.desktop" > "$root/usr/share/applications/$APP_ID.desktop"
    grep -q '^Exec=/usr/bin/vole-gui\( \|$\)' "$root/usr/share/applications/$APP_ID.desktop" \
        || die "gui/data/$APP_ID.desktop has no 'Exec=vole-gui' line to point at /usr/bin/vole-gui."
    if awk '/^Exec=/ && !/^Exec=\/usr\/bin\/vole-gui( |$)/ { other = 1 } END { exit !other }' "$root/usr/share/applications/$APP_ID.desktop"; then
        die "gui/data/$APP_ID.desktop has an Exec line that does not start vole-gui."
    fi

    # Only Vole's own icons: never an index.theme or a cache of the theme.
    while IFS= read -r -d '' file; do
        rel="${file#"$tree/gui/data/icons/"}"
        target="$root/usr/share/icons/$rel"
        mkdir -p -- "${target%/*}"
        cp -- "$file" "$target"
    done < <(find "$tree/gui/data/icons/hicolor" -type f -name "$APP_ID*" -print0)

    cp -- "$PKG/deb/copyright" "$root/usr/share/doc/vole/copyright"

    cp -- "$PKG/deb/postinst" "$PKG/deb/prerm" "$PKG/deb/postrm" "$root/DEBIAN/"
    find "$root" -type d -exec chmod 755 -- {} +
    find "$root" -type f -exec chmod u+rw,go+r,go-w -- {} +
    chmod 644 -- "$root/usr/share/doc/vole/copyright" "$root/usr/share/applications/$APP_ID.desktop" "$root/opt/vole/INSTALLER"
    find "$root/usr/share/icons" -type f -exec chmod 644 -- {} +
    chmod 755 -- "$root/DEBIAN/postinst" "$root/DEBIAN/prerm" "$root/DEBIAN/postrm"

    local size
    size="$(du -sk --exclude=DEBIAN -- "$root" | cut -f1)"
    sed -e "s|@VERSION@|$VERSION|" -e "s|@CODENAME@|$CODENAME|" -e "s|@DEB_ARCH@|$deb_arch|" -e "s|@INSTALLED_SIZE@|$size|" \
        "$PKG/deb/control.in" > "$root/DEBIAN/control"
    (cd "$root" && find opt usr -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum) > "$root/DEBIAN/md5sums"
    chmod 644 -- "$root/DEBIAN/control" "$root/DEBIAN/md5sums"

    # xz, not the build machine's default: Ubuntu's dpkg-deb writes zstd, which
    # dpkg on Debian 11 and older cannot read.
    dpkg-deb --root-owner-group -Zxz --build "$root" "$WORK/out/vole_${VERSION}_${deb_arch}.deb" > /dev/null
}

build_run() {
    local parent="$1" folder="$2" arch="$3"
    local file="vole-$VERSION-linux-$arch.run" payload="$WORK/$folder.tar.gz" sum bytes
    vole_stage_installer "$ROOT" "$parent/$folder"
    vole_pack_archive "$parent" "$folder" "$payload"
    sum="$(sha256sum < "$payload")"
    sum="${sum%% *}"
    bytes="$(wc -c < "$payload")"
    bytes="${bytes//[!0-9]/}"
    sed -e "s|@VERSION@|$VERSION|g" -e "s|@CODENAME@|$CODENAME|g" -e "s|@ARCH@|$arch|g" -e "s|@FILE@|$file|g" -e "s|@FOLDER@|$folder|g" \
        -e "s|@BYTES@|$bytes|g" -e "s|@SHA256@|$sum|g" "$PKG/run-header.sh" > "$WORK/header-$arch"
    if grep -q '@[A-Z0-9_]*@' "$WORK/header-$arch"; then
        die "packaging/run-header.sh has a placeholder this script does not fill."
    fi
    [[ "$(tail -n 1 "$WORK/header-$arch")" == "__VOLE_PACKED_COPY_FOLLOWS__" ]] \
        || die "packaging/run-header.sh must end with its payload marker line."
    bash -n "$WORK/header-$arch" || die "packaging/run-header.sh does not parse."
    cat "$WORK/header-$arch" "$payload" > "$WORK/out/$file"
    chmod 755 -- "$WORK/out/$file"
}

for triple in x86_64:amd64:3e00 aarch64:arm64:b700; do
    IFS=: read -r arch goarch machine <<< "$triple"
    folder="vole-$VERSION-linux-$arch"
    parent="$WORK/tree-$arch"
    tree="$parent/$folder"
    printf 'Building for %s...\n' "$arch"
    vole_stage_tree "$ROOT" "$tree" gui
    vole_build_helpers "$ROOT" "$tree" "$goarch" || die "building the helper programs for $goarch failed."
    vole_add_go_notices "$ROOT" "$tree/THIRD-PARTY-NOTICES.md" "$goarch" || die "collecting the licenses of the Go code failed."
    for tool in "${VOLE_HELPERS[@]}"; do
        [[ "$(elf_machine "$tree/bin/$tool-go")" == "$machine" ]] || die "bin/$tool-go was not built for $arch."
    done
    [[ ! -e "$tree/.git" && -z "$(find "$tree" -name '__pycache__' -o -name '.git' | head -n 1)" ]] \
        || die "the staged tree holds a .git or __pycache__ folder."
    # The package first: the installer adds install.sh to the same tree after.
    build_deb "$tree" "$goarch"
    build_run "$parent" "$folder" "$arch"
done

sed -e "s|@VERSION@|$VERSION|g" -e "s|@CODENAME@|$CODENAME|g" "$PKG/INSTALL.txt.in" > "$WORK/out/INSTALL.txt"
chmod 644 -- "$WORK/out/INSTALL.txt" "$WORK/out"/*.deb

mkdir -p -- "$OUT"
OUT="$(cd "$OUT" && pwd)"
for file in "$WORK/out"/*; do
    mv -f -- "$file" "$OUT/${file##*/}"
done
vole_write_sums "$OUT" "$VERSION" || die "could not write $OUT/SHA256SUMS."

printf '\nVole %s (%s) packages in %s\n' "$VERSION" "$CODENAME" "$OUT"
(cd "$OUT" && ls -l -- "vole_${VERSION}_amd64.deb" "vole_${VERSION}_arm64.deb" \
    "vole-$VERSION-linux-x86_64.run" "vole-$VERSION-linux-aarch64.run" SHA256SUMS INSTALL.txt)
printf '\n'
cat "$OUT/SHA256SUMS"
other="$(cd "$OUT" && find . -maxdepth 1 -type f \( -name 'vole_*.deb' -o -name 'vole-*.run' -o -name 'vole-*-source.tar.gz' \) \
    ! -name "vole_${VERSION}_*" ! -name "vole-$VERSION-*" | LC_ALL=C sort)"
if [[ -n "$other" ]]; then
    printf '\nFrom another version and not in SHA256SUMS; move them away before you share the folder:\n%s\n' "$other"
fi
