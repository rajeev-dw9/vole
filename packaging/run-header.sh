#!/bin/bash
# Vole @VERSION@ (@CODENAME@) - installer for Linux (@ARCH@).
#
# This file is a short script followed by a compressed copy of Vole. Run it as
# yourself, without sudo:
#
#     bash @FILE@
#
# It checks that the copy inside is intact, unpacks it to a temporary folder
# and runs Vole's own install.sh from there. That puts Vole in
# ~/.local/share/vole, links `vole` and `vole-gui` in ~/.local/bin and adds a
# launcher to the app menu. Nothing is downloaded, nothing is built and nothing
# outside your home folder is touched. `vole remove` undoes it.
#
#     bash @FILE@ --no-gui        terminal tool only
#     bash @FILE@ --downgrade     replace a newer installed Vole
#     bash @FILE@ --extract DIR   unpack into DIR and stop
#     bash @FILE@ --help
#
# Vole is an unofficial fork of Mole CLI (Linux), licensed GPL-3.0. It is not
# affiliated with or endorsed by the Mole project. LICENSE and NOTICE are in
# the copy inside (--extract shows them).
#
# Everything after the next four lines sits in one { ... } group that ends on
# the last line before the packed copy. bash reads a group to its end before
# it runs any of it, so a file cut short inside the script is a syntax error
# and runs nothing.

if [ -z "${BASH_VERSION:-}" ]; then
    echo "Vole installer: this needs bash. Run it as: bash @FILE@" >&2
    exit 1
fi

{
set -euo pipefail

VOLE_VERSION='@VERSION@'
VOLE_CODENAME='@CODENAME@'
VOLE_ARCH='@ARCH@'
VOLE_FILE='@FILE@'
PAYLOAD_FOLDER='@FOLDER@'
PAYLOAD_BYTES='@BYTES@'
PAYLOAD_SHA256='@SHA256@'
# The packed copy starts on the line after the one that holds only this word.
PAYLOAD_MARKER='__VOLE_PACKED_COPY_FOLLOWS__'

WORK=""

die() {
    printf 'Vole installer: %s\n' "$1" >&2
    exit "${2:-1}"
}

cleanup() {
    if [[ -n "$WORK" && -d "$WORK" ]]; then
        rm -rf -- "$WORK"
    fi
    return 0
}

usage() {
    cat << USAGE
Vole $VOLE_VERSION ($VOLE_CODENAME) installer for Linux ($VOLE_ARCH)

  bash $VOLE_FILE                 install Vole into your home folder
  bash $VOLE_FILE --no-gui        install the terminal tool only
  bash $VOLE_FILE --downgrade     replace an installed Vole that is newer
  bash $VOLE_FILE --extract DIR   unpack into DIR (new or empty) and stop
  bash $VOLE_FILE --help          show this text

Installs into ~/.local/share/vole with links in ~/.local/bin and a launcher in
the app menu. No sudo, nothing downloaded, nothing outside your home folder.
Running it again updates the installed copy; 'vole remove' removes it.

Vole is an unofficial fork of Mole CLI (Linux), GPL-3.0, not affiliated with
the Mole project.
USAGE
}

main() {
    local extract=false extract_dir=""
    local -a args=()
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --no-gui | --downgrade) args+=("$1") ;;
            --extract)
                [[ $# -ge 2 && -n "$2" ]] || die "--extract needs a folder, for example: --extract ./vole-files" 2
                extract=true
                extract_dir="$2"
                shift
                ;;
            --extract=*)
                extract=true
                extract_dir="${1#--extract=}"
                [[ -n "$extract_dir" ]] || die "--extract needs a folder, for example: --extract ./vole-files" 2
                ;;
            -h | --help)
                usage
                return 0
                ;;
            *) die "unknown option: $1 (see --help)" 2 ;;
        esac
        shift
    done

    if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
        die "run this as yourself, without sudo. Vole installs into your own home folder and refuses root."
    fi
    [[ "$(uname -s)" == Linux ]] || die "Vole is for Linux."

    local tool
    for tool in tar gzip sha256sum tail grep cut wc mktemp; do
        command -v "$tool" > /dev/null 2>&1 || die "the '$tool' command is needed and is not installed."
    done

    readlink -e -- / / > /dev/null 2>&1 || die "Vole needs GNU coreutils and findutils (Alpine: apk add coreutils findutils procps)."

    # Started as "bash <file>" (or ./<file>), the script's name is that file.
    # Piped into bash or sourced, there is no file to read the copy from.
    local self="${BASH_SOURCE[0]:-}"
    if [[ -z "$self" || "$self" != "$0" || ! -f "$self" || ! -r "$self" ]]; then
        die "save this installer as a file, then run: bash $VOLE_FILE"
    fi

    if [[ "$extract" != true ]]; then
        local machine
        machine="$(uname -m)"
        case "$machine" in
            x86_64 | amd64) machine=x86_64 ;;
            aarch64 | arm64) machine=aarch64 ;;
            *) die "there is no Vole build for this computer's processor ($machine)." ;;
        esac
        if [[ "$machine" != "$VOLE_ARCH" ]]; then
            die "this file is for $VOLE_ARCH computers and this one is $machine. Use vole-$VOLE_VERSION-linux-$machine.run instead. Nothing was installed."
        fi
    fi

    # Find the packed copy, take it out into a private folder, and check it
    # against the size and SHA-256 recorded above before anything is unpacked.
    local line=""
    line="$(LC_ALL=C grep -a -n -m 1 -x -e "$PAYLOAD_MARKER" -- "$self" | cut -d: -f1)" || true
    [[ "$line" =~ ^[0-9]+$ ]] || die "this file is incomplete: the packed copy of Vole is missing. The download or transfer was cut short; get the file again. Nothing was installed."

    WORK="$(mktemp -d "${TMPDIR:-/tmp}/vole-installer.XXXXXX")" || die "cannot create a temporary folder in ${TMPDIR:-/tmp}."
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    local payload="$WORK/payload.tar.gz" bytes sum
    tail -n "+$((line + 1))" -- "$self" > "$payload" || die "cannot copy the packed files into ${TMPDIR:-/tmp}; is it full? Nothing was installed."
    bytes="$(wc -c < "$payload")"
    bytes="${bytes//[!0-9]/}"
    if [[ -z "$bytes" || "$bytes" -lt "$PAYLOAD_BYTES" ]]; then
        die "this file is incomplete: it holds ${bytes:-0} of the $PAYLOAD_BYTES bytes of Vole. The download or transfer was cut short; get the file again. Nothing was installed."
    fi
    sum="$(sha256sum < "$payload")"
    sum="${sum%% *}"
    if [[ "$bytes" != "$PAYLOAD_BYTES" || "$sum" != "$PAYLOAD_SHA256" ]]; then
        die "this file was changed or damaged after it was made: its checksum does not match. Get a fresh copy from where you got it. Nothing was installed."
    fi

    if [[ "$extract" == true ]]; then
        if [[ -e "$extract_dir" || -L "$extract_dir" ]]; then
            [[ -d "$extract_dir" && ! -L "$extract_dir" ]] || die "$extract_dir exists and is not a folder. Nothing was unpacked."
            [[ -z "$(ls -A -- "$extract_dir")" ]] || die "$extract_dir is not empty; name a new or empty folder. Nothing was unpacked."
        else
            mkdir -p -- "$extract_dir" || die "cannot create $extract_dir."
        fi
        tar -xzf "$payload" --no-same-owner --strip-components=1 -C "$extract_dir" || die "could not unpack into $extract_dir."
        printf 'Vole %s (%s) unpacked into %s\n' "$VOLE_VERSION" "$VOLE_CODENAME" "$extract_dir"
        printf 'Nothing was installed. To install from there, run its install.sh.\n'
        return 0
    fi

    mkdir -- "$WORK/files"
    tar -xzf "$payload" --no-same-owner -C "$WORK/files" || die "could not unpack into ${TMPDIR:-/tmp}; is it full? Nothing was installed."
    local installer="$WORK/files/$PAYLOAD_FOLDER/install.sh"
    [[ -f "$installer" ]] || die "the packed copy has no install.sh. Nothing was installed."

    bash "$installer" ${args[@]+"${args[@]}"}
}

main "$@"
exit $?
}
__VOLE_PACKED_COPY_FOLLOWS__
