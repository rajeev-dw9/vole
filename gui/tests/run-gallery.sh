#!/bin/bash
# Pictures of every shared widget on a private X display (gallery.py).
# Usage: gui/tests/run-gallery.sh <shots-dir> [name...]
# Environment: VOLE_GUI_COLOR_SCHEME=light|dark, SIZE=700x500, FONT="Ubuntu 11".
# Without arguments after the directory: all of them. With RUN=<file.py> it runs
# that test instead, on the same kind of display.
set -euo pipefail
here="$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
shots="${1:?where to put the pictures}"
shift
mkdir -p "$shots"
home="$(mktemp -d "${TMPDIR:-/tmp}/vole-gallery.XXXXXX")"
# What a program puts in /tmp is looked for afterwards: no other run may add to it.
tmp="$(mktemp -d "${TMPDIR:-/tmp}/vole-gallery-tmp.XXXXXX")"
# Xvfb picks a free display itself, so that several runs can go on at once.
exec 3< <(exec Xvfb -displayfd 1 -screen 0 "${SIZE:-1100x760}x24" -nolisten tcp 2> /dev/null)
xpid=$!
trap 'kill "$xpid" 2> /dev/null || true; rm -rf -- "$home" "$tmp"' EXIT
read -r number <&3
# GTK's own test backend, so that a test can ask what a screen reader is told.
a11y=none
[[ -z "${RUN:-}" ]] || a11y="test"
py=/usr/bin/python3
[[ -x "$py" ]] || py="$(command -v python3)"
# The engine leaves a cache alone while its program runs, and as long as it
# cannot tell. So a test sees only its own processes, where the system allows
# that: not an editor on this desktop, nor another part's. The bash in front
# takes in the processes nobody waits for.
alone=(unshare --user --map-current-user --pid --fork --kill-child --mount-proc bash -c '"$@"; exit "$?"' _)
[[ -n "${RUN:-}" ]] && "${alone[@]}" true 2> /dev/null || alone=()
"${alone[@]}" env -u XDG_CACHE_HOME -u XDG_CONFIG_HOME -u XDG_DATA_HOME -u XDG_STATE_HOME \
    HOME="$home" TMPDIR="$tmp" DISPLAY=":$number" GDK_BACKEND=x11 WAYLAND_DISPLAY= GSK_RENDERER=cairo \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent/vole-test-bus GTK_A11Y="$a11y" NO_AT_BRIDGE=1 \
    GTK_USE_PORTAL=0 GIO_USE_VFS=local GSETTINGS_BACKEND=memory VOLE_GUI_NON_UNIQUE=1 \
    PYTHONDONTWRITEBYTECODE=1 timeout -k 5 "${LIMIT:-120}" "$py" "$here/${RUN:-gallery.py}" "$shots" "$@"
