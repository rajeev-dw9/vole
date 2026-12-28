#!/bin/bash
# Write the README.txt that sits above both editions' installers and says which
# file is which.
#
#   scripts/dist-readme.sh [FILE]      (default: ../dist/README.txt)
#
# The names come from the versions the two editions carry, so run it after a
# version change, together with the packaging scripts.

set -euo pipefail

ROOT="$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)"
OUT="${1:-$ROOT/../dist/README.txt}"
MAC="$ROOT/../vole-mac/vole"
# shellcheck source=scripts/stage.sh
source "$ROOT/scripts/stage.sh"
vole_release "$ROOT" || exit 1
linux="$VOLE_RELEASE_VERSION"
[[ -f "$MAC" ]] || {
    echo "dist-readme.sh: the macOS edition is not at $MAC." >&2
    exit 1
}
mac="$(sed -n 's/^VERSION="\([0-9.]*\)"$/\1/p' "$MAC" | head -n 1)"
[[ "$mac" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
    echo "dist-readme.sh: could not read VERSION from $MAC." >&2
    exit 1
}
title="VOLE $linux ($VOLE_RELEASE_NAME) - FILES TO SHARE"

cat > "$OUT" << TEXT
$title
${title//?/=}

Linux (tested on Ubuntu 22.04)
  linux/vole_${linux}_amd64.deb                 Ubuntu, Debian, Mint, Pop!_OS (Intel/AMD)
  linux/vole_${linux}_arm64.deb                 the same, ARM machines
  linux/vole-$linux-linux-x86_64.run          any other distribution (Intel/AMD)
  linux/vole-$linux-linux-aarch64.run         any other distribution (ARM)
  linux/INSTALL.txt                          send this along: how to install and remove
  linux/vole-$linux-linux-source.tar.gz       the source (GPL-3.0: send it with the installers)
  linux/SHA256SUMS

Mac (macOS 13 or newer, Apple silicon and Intel) - EARLY BUILD, NOT YET TRIED ON A MAC
  macos/Vole-$mac-macos.zip                Vole.app and "READ ME FIRST.txt"
  macos/Vole-$mac-macos-source.tar.gz      the source
  macos/SHA256SUMS

Before you send the Mac file to anyone, try it on one Mac yourself (use Scan
and the previews first; they change nothing), or push the vole-mac folder to
a GitHub repository and let its workflows test it on GitHub's Macs.

Vole is an unofficial fork of Mole CLI by tw93 and contributors, under
GPL-3.0, and is not affiliated with the Mole project.
TEXT
echo "Wrote $OUT"
