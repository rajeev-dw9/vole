#!/bin/bash
# Build the Vole release archives into release/:
#   vole-<version>-linux-x86_64.tar.gz, vole-<version>-linux-aarch64.tar.gz,
#   SHA256SUMS.txt
# Each archive holds one top folder with the scripts, lib/, the desktop app and
# the three Go helpers built for that architecture, plus install.sh: unpack it
# and run ./install.sh (nothing is built or downloaded then).
# Usage: scripts/build-release.sh [version]
#
# The file list is scripts/stage.sh, shared with install.sh and with
# scripts/package-linux.sh, which wraps the same tree as .deb and .run files.

set -euo pipefail

cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.."
# shellcheck source=scripts/stage.sh
source scripts/stage.sh

vole_release "$PWD" || exit 1
version="${1:-$VOLE_RELEASE_VERSION}"
[[ "$VOLE_RELEASE_VERSION" == "$version" ]] || {
    echo "VERSION says $VOLE_RELEASE_VERSION, asked for $version" >&2
    exit 1
}

out="release"
rm -rf -- "$out"
mkdir -p "$out"
src="$PWD"

for pair in x86_64:amd64 aarch64:arm64; do
    arch="${pair%%:*}"
    goarch="${pair#*:}"
    name="vole-$version-linux-$arch"
    stage="$src/$out/stage/$name"
    vole_stage_tree "$src" "$stage" gui
    vole_build_helpers "$src" "$stage" "$goarch"
    vole_add_go_notices "$src" "$stage/THIRD-PARTY-NOTICES.md" "$goarch"
    vole_stage_installer "$src" "$stage"
    vole_pack_archive "$src/$out/stage" "$name" "$src/$out/$name.tar.gz"
done
rm -rf -- "$out/stage"

(cd "$out" && sha256sum -- *.tar.gz > SHA256SUMS.txt)
ls -l "$out"
cat "$out/SHA256SUMS.txt"
