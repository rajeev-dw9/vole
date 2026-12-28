#!/bin/bash
# Vole - write the source archive that goes out with the installers.
#
#   scripts/source-archive.sh [OUTPUT_DIR]      (default: ../dist/linux)
#
# GPL-3.0 asks whoever passes on the programs to pass on, or offer, their
# source. This puts the checkout's source (tracked files and new files that
# are not ignored; no build output) into
# vole-<version>-linux-source.tar.gz and adds it to SHA256SUMS there.

set -euo pipefail

ROOT="$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)"
OUT="${1:-$ROOT/../dist/linux}"
# shellcheck source=scripts/stage.sh
source "$ROOT/scripts/stage.sh"
vole_release "$ROOT" || exit 1
VERSION="$VOLE_RELEASE_VERSION"
if ! command -v git > /dev/null 2>&1 || ! git -C "$ROOT" rev-parse --git-dir > /dev/null 2>&1; then
    echo "source-archive.sh needs the git checkout to know which files are source." >&2
    exit 1
fi

mkdir -p "$OUT"
name="vole-$VERSION-linux-source"
archive="$OUT/$name.tar.gz"
# Deleted-but-still-indexed files are left out; names are NUL separated.
(cd "$ROOT" && git ls-files -z --cached --others --exclude-standard) \
    | (cd "$ROOT" && while IFS= read -r -d '' f; do [[ -e "$f" || -L "$f" ]] && printf '%s\0' "$f"; done) \
    | tar -C "$ROOT" --no-recursion --owner=0 --group=0 --numeric-owner \
        --transform "s|^|$name/|" -czf "$archive" --null --files-from=-
chmod 644 -- "$archive"
vole_write_sums "$OUT" "$VERSION"
ls -l -- "$archive"
