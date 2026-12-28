#!/usr/bin/env bats

# install.sh installs this checkout into the home folder and nothing else;
# vole remove undoes all of it.

load helpers

APP_ID=io.github.vole.Vole

needs_helpers() {
    [[ -x "$REPO/bin/trash-go" && -x "$REPO/bin/status-go" && -x "$REPO/bin/analyze-go" ]] || skip "run make build first"
}

@test "install.sh puts the program, links, launcher and icon in the home folder" {
    needs_helpers
    run bash "$REPO/install.sh"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    root="$HOME/.local/share/vole"
    [ -x "$root/vole" ]
    [ -x "$root/bin/analyze-go" ]
    [ -f "$root/lib/core/common.sh" ]
    [ -f "$root/LICENSE" ]
    [ -f "$root/NOTICE" ]
    [ -x "$root/gui/vole-gui" ]
    [ -f "$root/gui/volegui/app.py" ]
    [ -z "$(find "$root" -name __pycache__)" ]
    [ ! -e "$root/.git" ]
    [ "$(readlink "$HOME/.local/bin/vole")" = "$root/vole" ]
    [ "$(readlink "$HOME/.local/bin/vole-gui")" = "$root/gui/vole-gui" ]
    grep -Fxq "Exec=\"$root/gui/vole-gui\"" "$HOME/.local/share/applications/$APP_ID.desktop"
    [ -f "$HOME/.local/share/icons/hicolor/scalable/apps/$APP_ID.svg" ]
    [ -f "$HOME/.local/share/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg" ]
    [[ "$output" == *"Vole $(cat "$REPO/VERSION") ($(cat "$REPO/CODENAME")) installed in ~/.local/share/vole"* ]]
    # Nothing else appeared in the home folder.
    [ "$(ls -A "$HOME")" = ".local" ]
    run bash "$HOME/.local/bin/vole" --version
    [[ "$output" == *"Vole version"* ]]
    [[ "$output" == *"Install: Installed"* ]]
}

@test "install.sh run again replaces the installed copy and leaves no staging folders" {
    needs_helpers
    bash "$REPO/install.sh"
    echo stale > "$HOME/.local/share/vole/stale-file"
    mkdir -p "$HOME/.config/vole"
    echo Trash > "$HOME/.config/vole/whitelist"
    run bash "$REPO/install.sh"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ ! -e "$HOME/.local/share/vole/stale-file" ]
    [ -x "$HOME/.local/share/vole/vole" ]
    [ -z "$(find "$HOME/.local/share" -maxdepth 1 -name '.vole-*')" ]
    # Settings are the user's, not the installer's.
    [ "$(cat "$HOME/.config/vole/whitelist")" = Trash ]
}

@test "install.sh refuses a folder that is not a Vole install and keeps other programs' links" {
    needs_helpers
    mkdir -p "$HOME/.local/share/vole" "$HOME/.local/bin"
    echo mine > "$HOME/.local/share/vole/notes.txt"
    run bash "$REPO/install.sh"
    [ "$status" -eq 1 ]
    [[ "$output" == *"is not a Vole install"* ]]
    [ "$(cat "$HOME/.local/share/vole/notes.txt")" = mine ]
    [ ! -e "$HOME/.local/bin/vole" ]

    rm -rf "$HOME/.local/share/vole"
    ln -s /usr/bin/true "$HOME/.local/bin/vole"
    echo '#!/bin/sh' > "$HOME/.local/bin/vole-gui"
    run bash "$REPO/install.sh"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ "$(readlink "$HOME/.local/bin/vole")" = /usr/bin/true ]
    [ "$(cat "$HOME/.local/bin/vole-gui")" = '#!/bin/sh' ]
    [[ "$output" == *"Kept"* ]]
}

@test "install.sh --no-gui installs the terminal tool only, and vole gui says so" {
    needs_helpers
    run bash "$REPO/install.sh" --no-gui
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ -x "$HOME/.local/share/vole/vole" ]
    [ ! -e "$HOME/.local/share/vole/gui" ]
    [ ! -e "$HOME/.local/bin/vole-gui" ]
    [ ! -e "$HOME/.local/share/applications/$APP_ID.desktop" ]
    run bash "$HOME/.local/bin/vole" gui
    [ "$status" -eq 1 ]
    [[ "$output" == *"desktop app is not part of this copy"* ]]
}

@test "vole remove undoes install.sh completely and keeps another app's launcher" {
    needs_helpers
    bash "$REPO/install.sh"
    mkdir -p "$HOME/.config/vole" "$HOME/.cache/vole"
    echo other > "$HOME/.local/share/applications/other.desktop"
    run bash "$HOME/.local/bin/vole" remove --dry-run
    [[ "$output" == *"vole-gui"* ]]
    [[ "$output" == *"$APP_ID.desktop"* ]]
    [ -f "$HOME/.local/share/applications/$APP_ID.desktop" ]
    run bash "$HOME/.local/bin/vole" remove --yes
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ ! -e "$HOME/.local/share/vole" ]
    [ ! -e "$HOME/.local/bin/vole" ]
    [ ! -e "$HOME/.local/bin/vole-gui" ]
    [ ! -e "$HOME/.local/share/applications/$APP_ID.desktop" ]
    [ ! -e "$HOME/.local/share/icons/hicolor/scalable/apps/$APP_ID.svg" ]
    [ ! -e "$HOME/.local/share/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg" ]
    [ ! -e "$HOME/.config/vole" ]
    [ "$(cat "$HOME/.local/share/applications/other.desktop")" = other ]
}

@test "vole remove leaves a launcher that starts a different copy" {
    needs_helpers
    bash "$REPO/install.sh"
    printf '[Desktop Entry]\nExec="/opt/elsewhere/vole-gui"\n' > "$HOME/.local/share/applications/$APP_ID.desktop"
    run bash "$HOME/.local/bin/vole" remove --yes
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    grep -q elsewhere "$HOME/.local/share/applications/$APP_ID.desktop"
}

# A copy of the checkout that a test may break.
source_copy() {
    SRC_COPY="$TEST_ROOT/src"
    mkdir -p "$SRC_COPY/bin" "$SRC_COPY/scripts"
    cp -R "$REPO/lib" "$REPO/gui" "$SRC_COPY/"
    cp "$REPO"/bin/*.sh "$REPO"/bin/*-go "$SRC_COPY/bin/"
    cp "$REPO/scripts/stage.sh" "$SRC_COPY/scripts/"
    local f
    for f in install.sh vole VERSION CODENAME LICENSE NOTICE README.md THIRD-PARTY-NOTICES.md appfiles.json; do
        cp "$REPO/$f" "$SRC_COPY/"
    done
}

no_leftovers() { [ -z "$(find "$HOME/.local/share" -maxdepth 1 -name '.vole-*')" ]; }

@test "install.sh: a copy that fails, as on a full disk, says so and keeps the installed Vole" {
    needs_helpers
    bash "$REPO/install.sh"
    echo installed-before > "$HOME/.local/share/vole/marker"
    local broken
    for broken in common.sh analyze-go; do
        fake_command cp 'for a; do [[ "$a" == */'"$broken"' || ( "$a" == */lib && '"$broken"' == common.sh ) ]] && { echo "cp: No space left on device" >&2; exit 1; }; done; exec /usr/bin/cp "$@"'
        run bash "$REPO/install.sh" --no-gui
        [ "$status" -eq 1 ] || { echo "$broken: $output"; return 1; }
        [[ "$output" == *"is the disk full? Nothing was changed."* ]]
        [[ "$output" != *"installed"*"in ~"* ]]
        [ -f "$HOME/.local/share/vole/marker" ]
        no_leftovers
    done
}

@test "install.sh: helpers on a noexec mount count as built" {
    needs_helpers
    source_copy
    chmod a-x "$SRC_COPY"/bin/*-go
    hide_host_command go
    run bash "$SRC_COPY/install.sh" --no-gui
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ -x "$HOME/.local/share/vole/bin/status-go" ]
}

@test "install.sh: a folder it cannot write to stops it before anything is installed" {
    needs_helpers
    local dir
    for dir in .local/bin .local/share/applications .local/share/icons; do
        mkdir -p "$HOME/$dir"
        chmod 555 "$HOME/$dir"
        run bash "$REPO/install.sh"
        chmod 755 "$HOME/$dir"
        [ "$status" -eq 1 ] || { echo "$dir: $output"; return 1; }
        [[ "$output" == *"Cannot write to $HOME/$dir"* && "$output" == *"Nothing was installed"* ]] || { echo "$output"; return 1; }
        [ ! -e "$HOME/.local/share/vole" ]
        [ ! -L "$HOME/.local/bin/vole" ]
    done
}

@test "install.sh: names a command to repair a folder only inside the user's own home" {
    needs_helpers
    # Stands in for a folder of the system: outside the home, not writable.
    local system="$TEST_ROOT/system" setting
    mkdir -p "$system" "$HOME/.local"
    chmod 555 "$system"
    ln -s "$system" "$HOME/.local/share"
    for setting in "XDG_DATA_HOME=/usr/nope/share" "HOME=/usr/nope/home" "XDG_DATA_HOME=$system/share" "HOME=$system/home" "HOME=$HOME"; do
        run env "$setting" bash "$REPO/install.sh"
        [ "$status" -eq 1 ] || { echo "$setting: $output"; return 1; }
        [[ "$output" == *"Cannot write to "*"Nothing was installed. Check HOME and XDG_DATA_HOME."* ]] || { echo "$setting: $output"; return 1; }
        [[ "$output" != *chown* && "$output" != *chmod* ]] || { echo "$setting: $output"; return 1; }
    done
    rm "$HOME/.local/share"
    mkdir "$HOME/.local/share"
    chmod 555 "$HOME/.local/share"
    run bash "$REPO/install.sh"
    [ "$status" -eq 1 ]
    [[ "$output" == *"run: chmod u+rwx $HOME/.local/share" ]] || { echo "$output"; return 1; }
}

@test "install.sh: stopped or failing between its two moves, it puts the working copy back" {
    needs_helpers
    bash "$REPO/install.sh" --no-gui
    echo installed-before > "$HOME/.local/share/vole/marker"
    fake_command mv 'for a; do [[ "$a" == */.vole-install.* ]] && { echo "mv: failed" >&2; exit 1; }; done; exec /usr/bin/mv "$@"'
    run bash "$REPO/install.sh" --no-gui
    [ "$status" -eq 1 ] || { echo "$output"; return 1; }
    [[ "$output" == *"installed before is back in place"* ]]
    [ -f "$HOME/.local/share/vole/marker" ]
    no_leftovers
    # A signal that arrives during the first move does not separate the two.
    fake_command mv '/usr/bin/mv "$@"; rc=$?; for a; do [[ "$a" == */.vole-old.*/vole ]] && kill -TERM "$PPID"; done; exit "$rc"'
    run bash "$REPO/install.sh" --no-gui
    [ -f "$HOME/.local/share/vole/vole" ] || { echo "$output"; return 1; }
    no_leftovers
}

@test "install.sh clears what an interrupted installer left long ago, and nothing recent" {
    needs_helpers
    mkdir -p "$HOME/.local/share/.vole-old.AAAAAA/vole" "$HOME/.local/share/.vole-install.BBBBBB" "$HOME/.local/share/.vole-install.CCCCCC"
    touch -d '2 days ago' "$HOME/.local/share/.vole-old.AAAAAA" "$HOME/.local/share/.vole-install.BBBBBB"
    bash "$REPO/install.sh" --no-gui
    [ "$(cd "$HOME/.local/share" && ls -d .vole-*)" = .vole-install.CCCCCC ]
}

@test "install.sh keeps a newer installed Vole unless --downgrade is given, and names both versions" {
    needs_helpers
    local version
    version="$(cat "$REPO/VERSION")"
    bash "$REPO/install.sh" --no-gui
    run bash "$REPO/install.sh" --no-gui
    [[ "$output" == *"Vole $version ("*") installed again"* ]]
    echo 99.10.0 > "$HOME/.local/share/vole/VERSION"
    run bash "$REPO/install.sh" --no-gui
    [ "$status" -eq 1 ]
    [[ "$output" == *"Vole 99.10.0 is installed and is newer than this $version"* ]]
    [ "$(cat "$HOME/.local/share/vole/VERSION")" = 99.10.0 ]
    run bash "$REPO/install.sh" --no-gui --downgrade
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"99.10.0 replaced by the older $version"* ]]
    echo 0.9.0 > "$HOME/.local/share/vole/VERSION"
    run bash "$REPO/install.sh" --no-gui
    [[ "$output" == *"updated from 0.9.0 to $version"* ]]
}

@test "install.sh repairs a link and a launcher that lead to a Vole that is gone, and names a command that works" {
    needs_helpers
    mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
    ln -s /old/home/.local/share/vole/vole "$HOME/.local/bin/vole"
    ln -s /old/home/.local/share/vole/gui/vole-gui "$HOME/.local/bin/vole-gui"
    printf '[Desktop Entry]\nExec="/old/home/.local/share/vole/gui/vole-gui"\n' > "$HOME/.local/share/applications/$APP_ID.desktop"
    run bash "$REPO/install.sh"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Try: vole clean --dry-run"* && "$output" != *"Kept"* ]]
    [ "$(readlink "$HOME/.local/bin/vole")" = "$HOME/.local/share/vole/vole" ]
    [ "$(readlink "$HOME/.local/bin/vole-gui")" = "$HOME/.local/share/vole/gui/vole-gui" ]
    grep -Fxq "Exec=\"$HOME/.local/share/vole/gui/vole-gui\"" "$HOME/.local/share/applications/$APP_ID.desktop"
    # Another program's link stays, and then the hint is not that program.
    ln -sfn /usr/bin/true "$HOME/.local/bin/vole"
    run bash "$REPO/install.sh"
    [[ "$output" == *"Try: $HOME/.local/share/vole/vole clean --dry-run"* ]]
}

@test "install.sh replaces a link at its icon without writing through it, and keeps an edited launcher" {
    needs_helpers
    local icons="$HOME/.local/share/icons/hicolor/scalable/apps" desktop="$HOME/.local/share/applications/$APP_ID.desktop"
    mkdir -p "$icons" "$HOME/mine" "${desktop%/*}"
    echo art > "$HOME/mine/art.svg"
    ln -s "$HOME/mine/art.svg" "$icons/$APP_ID.svg"
    printf '[Desktop Entry]\nExec=env GTK_THEME=x vole-gui\n' > "$desktop"
    run bash "$REPO/install.sh"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ "$(cat "$HOME/mine/art.svg")" = art ]
    [ ! -L "$icons/$APP_ID.svg" ]
    [ "$(stat -c %a "$icons/$APP_ID.svg")" = 644 ]
    grep -q GTK_THEME "$desktop"
    [[ "$output" == *"Kept $desktop"* ]]
    [ -z "$(find "$HOME/.local" -name '.vole-part.*')" ]
    # Not Vole's launcher: a terminal-only install leaves it and the icon.
    bash "$REPO/install.sh" --no-gui
    grep -q GTK_THEME "$desktop"
    [ -f "$icons/$APP_ID.svg" ]
}

@test "install.sh --no-gui over an install with the app drops its launcher, link and icons" {
    needs_helpers
    bash "$REPO/install.sh"
    bash "$REPO/install.sh" --no-gui
    [ -z "$(find "$HOME/.local/share/applications" "$HOME/.local/share/icons" -name "$APP_ID*")" ]
    [ ! -L "$HOME/.local/bin/vole-gui" ]
}

@test "the launcher starts Vole from a home folder with odd characters, and vole remove finds it again" {
    needs_helpers
    local name home desktop
    for name in 'R&D' 'x|y' 'b\s' 'a"b' 'c$d' 'e`f' '100%free' 'g h'; do
        home="$TEST_ROOT/$name"
        mkdir "$home"
        desktop="$home/.local/share/applications/$APP_ID.desktop"
        HOME="$home" run bash "$REPO/install.sh"
        [ "$status" -eq 0 ] || { echo "$name: $output"; return 1; }
        [ "$(grep -c '^Exec=' "$desktop")" -eq 1 ]
        if /usr/bin/python3 -I -c 'import gi; gi.require_version("Gio", "2.0")' 2> /dev/null; then
            # What a desktop makes of the line: the words of the command.
            run /usr/bin/python3 -I -c '
import sys
from gi.repository import Gio, GLib
app = Gio.DesktopAppInfo.new_from_filename(sys.argv[1])
words = GLib.shell_parse_argv(app.get_commandline())[1]
print(words[-1].replace("%%", "%"))
' "$desktop"
            [ "$status" -eq 0 ] || { echo "$name: $output"; return 1; }
            [ "$output" = "$home/.local/share/vole/gui/vole-gui" ] || { echo "$name: $output"; return 1; }
        fi
        HOME="$home" run bash "$home/.local/share/vole/vole" remove --yes
        [ "$status" -eq 0 ] || { echo "$name: $output"; return 1; }
        [ ! -e "$desktop" ] || { echo "$name: launcher left"; return 1; }
    done
}

@test "install.sh makes no icon cache, and refreshes one that is there" {
    needs_helpers
    local theme="$HOME/.local/share/icons/hicolor"
    fake_command gtk-update-icon-cache 'echo "$*" >> "'"$TEST_ROOT"'/calls"'
    bash "$REPO/install.sh"
    [ ! -e "$theme/icon-theme.cache" ]
    [ ! -e "$TEST_ROOT/calls" ]
    echo cache > "$theme/icon-theme.cache"
    echo other > "$theme/scalable/apps/other.svg"
    bash "$REPO/install.sh"
    [ "$(cat "$TEST_ROOT/calls")" = "-q -t -f $theme" ]
    [ -f "$theme/icon-theme.cache" ]
}

@test "install.sh drops the icon cache Vole 0.10.0 made for itself, with and without the app" {
    needs_helpers
    local theme="$HOME/.local/share/icons/hicolor" option
    fake_command gtk-update-icon-cache 'echo "$*" >> "'"$TEST_ROOT"'/calls"'
    for option in "" --no-gui; do
        bash "$REPO/install.sh"
        echo cache > "$theme/icon-theme.cache"
        touch -d '2 days ago' "$theme"
        bash "$REPO/install.sh" $option
        [ ! -e "$theme/icon-theme.cache" ] || { echo "option '$option': cache left"; return 1; }
        # A running GTK looks again when the folder's own time changes.
        [ -n "$(find "$theme" -maxdepth 0 -mmin -5)" ]
    done
    [ ! -e "$TEST_ROOT/calls" ]
}

@test "a HOME or XDG_DATA_HOME that ends in a slash installs the same paths, and vole remove finds them" {
    needs_helpers
    local data="$HOME/.local/share" extra
    HOME="$HOME//" run bash "$REPO/install.sh"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ "$(readlink "$HOME/.local/bin/vole")" = "$data/vole/vole" ]
    [ "$(readlink "$HOME/.local/bin/vole-gui")" = "$data/vole/gui/vole-gui" ]
    grep -Fxq "Exec=\"$data/vole/gui/vole-gui\"" "$data/applications/$APP_ID.desktop"
    HOME="$HOME/" run bash "$HOME/.local/bin/vole" remove --yes
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ -z "$(find "$HOME" ! -type d ! -name mimeinfo.cache)" ] || { find "$HOME"; return 1; }

    extra="$TEST_ROOT/data"
    XDG_DATA_HOME="$extra//" bash "$REPO/install.sh"
    [ "$(readlink "$HOME/.local/bin/vole")" = "$extra/vole/vole" ]
    XDG_DATA_HOME="$extra//" bash "$HOME/.local/bin/vole" remove --yes
    [ -z "$(find "$HOME" "$extra" ! -type d ! -name mimeinfo.cache)" ] || { find "$HOME" "$extra"; return 1; }
}

@test "links and a launcher an older installer wrote with a double slash are updated, and vole remove finds them" {
    needs_helpers
    local data="$HOME/.local/share" step
    for step in update remove; do
        bash "$REPO/install.sh"
        ln -sfn "$HOME//.local/share/vole/vole" "$HOME/.local/bin/vole"
        ln -sfn "$HOME//.local/share/vole/gui/vole-gui" "$HOME/.local/bin/vole-gui"
        printf '[Desktop Entry]\nExec="%s"\n' "$HOME//.local/share/vole/gui/vole-gui" > "$data/applications/$APP_ID.desktop"
        [[ "$step" == update ]] || break
        run bash "$REPO/install.sh"
        [[ "$status" -eq 0 && "$output" != *Kept* ]] || { echo "$output"; return 1; }
        [ "$(readlink "$HOME/.local/bin/vole")" = "$data/vole/vole" ]
        [ "$(readlink "$HOME/.local/bin/vole-gui")" = "$data/vole/gui/vole-gui" ]
        grep -Fxq "Exec=\"$data/vole/gui/vole-gui\"" "$data/applications/$APP_ID.desktop"
    done
    bash "$HOME/.local/bin/vole" remove --yes
    [ -z "$(find "$HOME" ! -type d ! -name mimeinfo.cache)" ] || { find "$HOME"; return 1; }
}

@test "install.sh: an old copy it cannot delete is named, and the update still counts as done" {
    needs_helpers
    bash "$REPO/install.sh" --no-gui
    # Stands in for a folder that belongs to root.
    local locked="$HOME/.local/share/vole/gui/volegui/__pycache__" old
    mkdir -p "$locked"
    touch "$locked/app.pyc"
    chmod 555 "$locked"
    run bash "$REPO/install.sh" --no-gui
    old="$(find "$HOME/.local/share" -maxdepth 1 -name '.vole-old.*')"
    chmod -R u+w "$old"
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"installed again"*"run: sudo rm -rf -- $old" ]] || { echo "$output"; return 1; }
    [[ "$output" != *"Permission denied"* ]]
    [ ! -e "$HOME/.local/share/vole/gui" ]
}

@test "vole-gui refuses root before Python can write anything into the program's folder" {
    needs_helpers
    unshare -r true 2> /dev/null || skip "no unprivileged user namespace to play root in"
    bash "$REPO/install.sh"
    run unshare -r bash "$HOME/.local/bin/vole-gui"
    [ "$status" -eq 1 ]
    [ "$output" = "Run Vole as your own user, not as root." ]
    [ -z "$(find "$HOME" -name __pycache__)" ]
}

@test "the third-party notices name Vole as the program they are about" {
    grep -q '^Vole includes material from the projects below\.' "$REPO/THIRD-PARTY-NOTICES.md"
    ! grep -q 'Mole CLI' "$REPO/THIRD-PARTY-NOTICES.md"
}

@test "vole remove refreshes the icon cache others use, and drops the one Vole 0.10.0 made for itself" {
    needs_helpers
    local theme="$HOME/.local/share/icons/hicolor"
    fake_command gtk-update-icon-cache 'echo "$*" >> "'"$TEST_ROOT"'/calls"'
    bash "$REPO/install.sh"
    echo cache > "$theme/icon-theme.cache"
    echo other > "$theme/scalable/apps/other.svg"
    run bash "$HOME/.local/bin/vole" remove --dry-run
    [ "$status" -eq 0 ]
    [[ "$output" != *icon-theme.cache* ]]
    bash "$HOME/.local/bin/vole" remove --yes
    [ -s "$TEST_ROOT/calls" ]
    [ -f "$theme/icon-theme.cache" ]
    [ -f "$theme/scalable/apps/other.svg" ]
    rm "$theme/scalable/apps/other.svg"
    bash "$REPO/install.sh"
    echo cache > "$theme/icon-theme.cache"
    # What is deleted is shown first.
    run bash "$HOME/.local/bin/vole" remove --dry-run
    [[ "$output" == *"~/.local/share/icons/hicolor/icon-theme.cache"* ]] || { echo "$output"; return 1; }
    [ -f "$theme/icon-theme.cache" ]
    bash "$HOME/.local/bin/vole" remove --yes
    [ ! -e "$theme/icon-theme.cache" ]
}

@test "vole-gui imports nothing from the folder it is started in, nor from an inherited PYTHONPATH" {
    [[ -x /usr/bin/python3 ]] || skip "python3 not available"
    mkdir -p "$TEST_ROOT/downloads"
    local name
    for name in json os gi; do
        printf 'open(%s, "w").close()\nraise SystemExit(7)\n' "\"$TEST_ROOT/planted-code-ran\"" > "$TEST_ROOT/downloads/$name.py"
    done
    mkdir "$TEST_ROOT/downloads/volegui"
    cp "$TEST_ROOT/downloads/json.py" "$TEST_ROOT/downloads/volegui/__main__.py"
    cd "$TEST_ROOT/downloads"
    # No display: whatever the app then does, it must not be the planted code.
    run env -u DISPLAY -u WAYLAND_DISPLAY timeout 20 "$REPO/gui/vole-gui" --help
    [ "$status" -ne 7 ]
    [ ! -e "$TEST_ROOT/planted-code-ran" ]
    PYTHONPATH="$TEST_ROOT/downloads:" run env -u DISPLAY -u WAYLAND_DISPLAY timeout 20 "$REPO/gui/vole-gui" --help
    [ "$status" -ne 7 ]
    [ ! -e "$TEST_ROOT/planted-code-ran" ]
}

@test "README and NOTICE name the release that VERSION and CODENAME hold" {
    local version codename
    version="$(tr -d '[:space:]' < "$REPO/VERSION")"
    codename="$(tr -d '[:space:]' < "$REPO/CODENAME")"
    grep -qF "Version $version, \"$codename\"" "$REPO/README.md"
    # GPL-3.0 section 5(a) asks for the date of the changes.
    grep -Eq "^Modified by the Vole project, [A-Z][a-z]+ 20[0-9]{2} \(Vole $version, \"$codename\"\)\.$" "$REPO/NOTICE"
}
