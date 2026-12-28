#!/bin/bash
# Vole - the desktop pieces install.sh places and `vole remove` takes away: the
# launcher's Exec line and the icon theme's cache. Sourced by both, so what one
# writes the other recognises. Needs nothing from common.sh.

VOLE_APP_ID="io.github.vole.Vole"
# Below <data home>/icons/hicolor.
VOLE_ICONS=("scalable/apps/$VOLE_APP_ID.svg" "symbolic/apps/$VOLE_APP_ID-symbolic.svg")

# vole_exec_line <program>: the launcher line that starts <program>, whatever
# is in its path. The Desktop Entry spec escapes twice: first \ " ` and $ inside
# the quoted argument, then every backslash as in any string value. % starts a
# field code; GLib does not look up a program whose own name holds %%, so
# such a path goes through env.
vole_exec_line() {
    local path="$1" env=""
    path="${path//\\/\\\\}"
    path="${path//\"/\\\"}"
    path="${path//\`/\\\`}"
    path="${path//\$/\\\$}"
    path="${path//\\/\\\\}"
    [[ "$path" == *%* ]] && env="/usr/bin/env "
    path="${path//%/%%}"
    printf 'Exec=%s"%s"\n' "$env" "$path"
}

# Installers before 2.0.0 kept the double slash that a HOME ending in one gives,
# so both tests below read "//" as "/".

# vole_link_is <link> <target>: 0 when <link> is a link to exactly <target>.
vole_link_is() {
    [[ -L "$1" && "$(readlink -- "$1" | tr -s /)" == "$(printf '%s\n' "$2" | tr -s /)" ]]
}

# vole_launcher_starts <desktop file> <program>: 0 when the launcher is the one
# install.sh writes for <program>. 0.10.0 wrote the path without escaping it.
vole_launcher_starts() {
    [[ -f "$1" && -r "$1" ]] || return 1
    grep -Fxq -e "$(vole_exec_line "$2" | tr -s /)" -e "$(printf 'Exec="%s"\n' "$2" | tr -s /)" < <(tr -s / < "$1")
}

# vole_refresh_launchers <applications folder>
vole_refresh_launchers() {
    if command -v update-desktop-database > /dev/null 2>&1; then
        update-desktop-database -q "$1" 2> /dev/null || true
    fi
}

# vole_icon_cache_is_ours <hicolor folder>: 0 when the folder has an icon cache
# and nothing else but Vole's icons. The installer of 0.10.0 made such a cache;
# it serves nobody else, and it hides the next icon an app adds. Searched from
# inside the folder: find reads -path as a pattern, and the home's own name may
# hold a [ or *.
vole_icon_cache_is_ours() {
    local theme="$1" name others
    local -a ours=(-path ./icon-theme.cache)
    [[ -f "$theme/icon-theme.cache" && ! -L "$theme/icon-theme.cache" ]] || return 1
    for name in "${VOLE_ICONS[@]}"; do ours+=(-o -path "./$name"); done
    others="$(cd -- "$theme" && find . ! -type d ! \( -type f \( "${ours[@]}" \) \) -print -quit 2> /dev/null)" || return 1
    [[ -z "$others" ]]
}

# vole_refresh_icon_theme <hicolor folder>: let the desktop see an icon that came
# or went. A cache is only ever refreshed, never created: GTK trusts one until
# the folder's own time changes, so a new cache would hide the icons other
# apps put here later. Without one GTK reads the folder itself.
vole_refresh_icon_theme() {
    local theme="$1"
    [[ -d "$theme" ]] || return 0
    if [[ -f "$theme/icon-theme.cache" ]] && command -v gtk-update-icon-cache > /dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f "$theme" > /dev/null 2>&1 && return 0
    fi
    # Newer than the cache, if there is one: GTK then ignores it.
    touch -- "$theme" 2> /dev/null || true
}
