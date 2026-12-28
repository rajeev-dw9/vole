#!/bin/bash
# Everything that tests the desktop app, side by side: the parts of e2e.py (the
# whole app with the real engine) and the test_*.py files. Each has a display
# and a throwaway HOME of its own (run-gallery.sh). Needs Xvfb, xwd and built
# Go tools (make build).
#
# Usage: gui/tests/run-e2e.sh [shots-dir] [part...]
#   part   clean, purge, look:dark, test_clean ... (default: all of them)
#   JOBS   how many run at once (default: 8, or the number of processors)
set -euo pipefail
here="$(cd "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
for tool in status-go analyze-go trash-go; do
    [[ -x "$here/../../bin/$tool" ]] || {
        echo "bin/$tool is missing: run make build first" >&2
        exit 2
    }
    # Old tools fail in ways that look like faults of the app.
    [[ -z "$(find "$here/../../cmd" "$here/../../internal" -name '*.go' ! -name '*_test.go' \
        -newer "$here/../../bin/$tool" -print -quit)" ]] || {
        echo "bin/$tool is older than its source: run make build first" >&2
        exit 2
    }
done
work="$(mktemp -d "${TMPDIR:-/tmp}/vole-e2e.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT
shots="${1:-$work/shots}"
[[ $# -eq 0 ]] || shift
mkdir -p "$shots"
shots="$(cd "$shots" && pwd)"
# The slow ones first, so that none of them is left over at the end.
parts=("$@")
[[ $# -gt 0 ]] || parts=(look:light look:dark test_shared stop clean settings optimize analyze purge apps partial
    status test_apps test_analyze test_clean test_optpurge test_status test_records)
cpus="$(nproc)"
jobs="${JOBS:-$((cpus < 8 ? cpus : 8))}"

one() {
    local part="$1" log="$3/${1/:/-}.log" from="$SECONDS" count rc=0
    local -x LIMIT="${LIMIT:-240}"
    if [[ "$part" == test_* ]]; then
        RUN="$part.py" "$4/run-gallery.sh" "$2" > "$log" 2>&1 || rc=$?
    else
        [[ "$part" != *:* ]] || local -x VOLE_GUI_COLOR_SCHEME="${part#*:}"
        RUN=e2e.py "$4/run-gallery.sh" "$2" "${part%:*}" > "$log" 2>&1 || rc=$?
    fi
    # What GTK calls critical, and an error in a callback, end no program.
    [[ "$part" == test_* ]] || ! grep -qE 'CRITICAL|Traceback' "$log" || rc="${rc/#0/errors in the log}"
    count="$(sed -n 's/^Ran \([0-9]*\) .*/\1/p' "$log" | tail -n 1)"
    if [[ "$rc" == 0 && -n "$count" ]]; then
        printf 'ok    %-14s %4s checks  %3s s\n' "$part" "$count" "$((SECONDS - from))"
        echo "$count" >> "$3/passed"
    else
        printf 'FAIL  %-14s status %s, %s s\n' "$part" "$rc" "$((SECONDS - from))"
        grep -vE '^PASS |Gtk-WARNING|^$' "$log" | tail -n 60 | sed 's/^/      /'
        echo "$part" >> "$3/failed"
    fi
}
export -f one
SECONDS=0
printf '%s\0' "${parts[@]}" | xargs -0 -P "$jobs" -I '{}' bash -c 'one "$@"' _ '{}' "$shots" "$work" "$here"
passed="$(awk '{ n += $1 } END { print n + 0 }' "$work/passed" 2> /dev/null || echo 0)"
failed=0
[[ ! -f "$work/failed" ]] || failed="$(wc -l < "$work/failed")"
echo "---"
echo "$((${#parts[@]} - failed)) of ${#parts[@]} parts passed, $passed checks, $SECONDS s"
[[ "${shots}" == "$work/"* ]] || echo "pictures (.xwd): $shots"
[[ "$failed" -eq 0 ]] || {
    echo "failed: $(paste -sd' ' "$work/failed")"
    exit 1
}
