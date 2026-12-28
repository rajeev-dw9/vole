#!/usr/bin/env bats

load helpers

# An installed copy in the test HOME, with Vole's own folders and, beside
# them, the folders of a Mole install that vole remove must never touch.
install_copy() {
    local root="$HOME/.local/share/vole"
    mkdir -p "$root/bin" "$HOME/.local/bin"
    cp -R "$REPO/lib" "$root/lib"
    cp "$REPO/vole" "$REPO/VERSION" "$root/"
    cp "$REPO"/bin/*.sh "$root/bin/"
    ln -s "$root/vole" "$HOME/.local/bin/vole"
    mkdir -p "$HOME/.config/vole" "$HOME/.cache/vole" "$HOME/.local/state/vole"
    echo Trash > "$HOME/.config/vole/whitelist"
    mkdir -p "$HOME/.config/mole" "$HOME/.cache/mole" "$HOME/.local/state/mole" "$HOME/.local/share/mole"
    echo Trash > "$HOME/.config/mole/whitelist"
    ln -s "$HOME/.local/share/mole/mole" "$HOME/.local/bin/mo"
    ln -s "$HOME/.local/share/mole/mole" "$HOME/.local/bin/mole"
}

@test "vole remove --dry-run lists Vole's own paths and removes nothing" {
    install_copy
    run bash "$HOME/.local/share/vole/vole" remove --dry-run
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Remove Vole"* ]]
    [[ "$output" == *"~/.local/bin/vole"* ]]
    [[ "$output" == *"~/.config/vole"* ]]
    [[ "$output" == *"~/.cache/vole"* ]]
    [[ "$output" == *"~/.local/state/vole"* ]]
    [[ "$output" == *"~/.local/share/vole"* ]]
    [[ "$output" != *"mole"* ]]
    [[ "$output" == *"nothing removed"* ]]
    [ -f "$HOME/.local/share/vole/vole" ]
    [ -L "$HOME/.local/bin/vole" ]
    [ -f "$HOME/.config/vole/whitelist" ]
}

@test "vole remove --yes removes Vole's tree, link and folders, and leaves a Mole install alone" {
    install_copy
    run bash "$HOME/.local/share/vole/vole" remove --yes
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Vole removed"* ]]
    [ ! -e "$HOME/.local/share/vole" ]
    [ ! -L "$HOME/.local/bin/vole" ]
    [ ! -e "$HOME/.config/vole" ]
    [ ! -e "$HOME/.cache/vole" ]
    [ ! -e "$HOME/.local/state/vole" ]
    [ -f "$HOME/.config/mole/whitelist" ]
    [ -d "$HOME/.cache/mole" ]
    [ -d "$HOME/.local/state/mole" ]
    [ -d "$HOME/.local/share/mole" ]
    [ -L "$HOME/.local/bin/mo" ]
    [ -L "$HOME/.local/bin/mole" ]
}

@test "vole remove keeps a vole link that points at another program, and needs --yes outside a terminal" {
    install_copy
    rm "$HOME/.local/bin/vole"
    ln -s /usr/bin/true "$HOME/.local/bin/vole"
    run bash "$HOME/.local/share/vole/vole" remove < /dev/null
    [ "$status" -eq 1 ]
    [[ "$output" == *"Run vole remove in a terminal, or pass --yes."* ]]
    [ -d "$HOME/.local/share/vole" ]
    run bash "$HOME/.local/share/vole/vole" remove --yes
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ "$(readlink "$HOME/.local/bin/vole")" = /usr/bin/true ]
    [ ! -e "$HOME/.local/share/vole" ]
}

@test "vole remove that cannot delete something keeps its own command, says what is left, and finishes later" {
    install_copy
    mkdir -p "$HOME/.cache/vole/locked"
    echo x > "$HOME/.cache/vole/locked/file"
    chmod 555 "$HOME/.cache/vole/locked"
    run bash "$HOME/.local/bin/vole" remove --yes
    [ "$status" -eq 1 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Could not remove everything"* && "$output" == *"~/.cache/vole"* ]]
    [[ "$output" == *"run vole remove again"* && "$output" != *"Vole removed"* ]]
    [ ! -e "$HOME/.config/vole" ]
    [ -L "$HOME/.local/bin/vole" ]
    [ -f "$HOME/.local/share/vole/vole" ]
    chmod 755 "$HOME/.cache/vole/locked"
    run bash "$HOME/.local/bin/vole" remove --yes
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [ ! -e "$HOME/.cache/vole" ]
    [ ! -e "$HOME/.local/share/vole" ]
    [ ! -L "$HOME/.local/bin/vole" ]
}

@test "vole remove refuses a copy that is not the installed one" {
    install_copy
    run bash "$REPO/vole" remove --yes
    [ "$status" -eq 1 ]
    [[ "$output" == *"not an installed copy"* ]]
    [ -f "$HOME/.local/share/vole/vole" ]
    [ -f "$HOME/.config/vole/whitelist" ]
}

# A copy as a system package places it: outside the home folder's install
# root, with the INSTALLER file the .deb adds (see tests/package.bats for the
# real package).
package_copy() {
    local root="$TEST_ROOT/opt/vole"
    mkdir -p "$root/bin"
    cp -R "$REPO/lib" "$root/lib"
    cp "$REPO/vole" "$REPO/VERSION" "$root/"
    cp "$REPO"/bin/*.sh "$root/bin/"
    printf '%s\n' "${1:-deb}" > "$root/INSTALLER"
    mkdir -p "$HOME/.config/vole" "$HOME/.cache/vole" "$HOME/.local/state/vole"
    echo Trash > "$HOME/.config/vole/whitelist"
}

tree_state() { (cd "$1" && find . | LC_ALL=C sort | md5sum); }

@test "vole remove in a system package's copy names the package manager's command and removes nothing" {
    package_copy deb
    local before flag
    before="$(tree_state "$TEST_ROOT/opt/vole")"
    for flag in --yes --dry-run -y; do
        run bash "$TEST_ROOT/opt/vole/vole" remove "$flag"
        [ "$status" -eq 1 ] || { echo "$flag: $output"; return 1; }
        [[ "$output" == *"installed as a system package"* ]]
        [[ "$output" == *"sudo apt remove vole"* ]]
        [[ "$output" == *"Nothing was removed"* ]]
        [[ "$output" == *"~/.config/vole"* ]]
        [[ "$output" != *"delete that folder yourself"* ]]
        [[ "$output" != *"Vole removed"* ]]
        [[ "$output" != *"Dry run"* ]]
    done
    # Without a terminal and without --yes it is the same answer, not a prompt.
    run bash "$TEST_ROOT/opt/vole/vole" remove < /dev/null
    [ "$status" -eq 1 ]
    [[ "$output" == *"sudo apt remove vole"* ]]
    [ "$(tree_state "$TEST_ROOT/opt/vole")" = "$before" ]
    [ "$(cat "$HOME/.config/vole/whitelist")" = Trash ]
    [ -d "$HOME/.cache/vole" ]
    [ -d "$HOME/.local/state/vole" ]
    # Help still works there.
    run bash "$TEST_ROOT/opt/vole/vole" remove --help
    [ "$status" -eq 0 ]
    [[ "$output" == *"Usage: vole remove"* ]]
}

@test "vole remove in a package's copy leaves a home install beside it alone, and that one still removes itself" {
    install_copy
    package_copy deb
    run bash "$TEST_ROOT/opt/vole/vole" remove --yes
    [ "$status" -eq 1 ]
    [[ "$output" == *"sudo apt remove vole"* ]]
    [ -f "$HOME/.local/share/vole/vole" ]
    [ -L "$HOME/.local/bin/vole" ]
    [ -f "$HOME/.config/vole/whitelist" ]
    run bash "$HOME/.local/share/vole/vole" remove --yes
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Vole removed"* ]]
    [ ! -e "$HOME/.local/share/vole" ]
    [ -f "$TEST_ROOT/opt/vole/vole" ]
    [ -f "$TEST_ROOT/opt/vole/INSTALLER" ]
}

@test "vole remove with an unknown or odd INSTALLER file still refuses, without inventing a command" {
    package_copy rpm
    run bash "$TEST_ROOT/opt/vole/vole" remove --yes
    [ "$status" -eq 1 ]
    [[ "$output" == *"installed as a system package"* ]]
    [[ "$output" == *"your package manager"* ]]
    [[ "$output" != *"apt"* ]]
    [ -f "$TEST_ROOT/opt/vole/vole" ]
    # Empty, a folder, or a dangling link: the copy is still not ours to delete.
    : > "$TEST_ROOT/opt/vole/INSTALLER"
    run bash "$TEST_ROOT/opt/vole/vole" remove --yes
    [ "$status" -eq 1 ]
    [[ "$output" == *"your package manager"* ]]
    rm "$TEST_ROOT/opt/vole/INSTALLER"
    mkdir "$TEST_ROOT/opt/vole/INSTALLER"
    run bash "$TEST_ROOT/opt/vole/vole" remove --yes
    [ "$status" -eq 1 ]
    [[ "$output" == *"your package manager"* ]]
    rmdir "$TEST_ROOT/opt/vole/INSTALLER"
    ln -s /nonexistent "$TEST_ROOT/opt/vole/INSTALLER"
    run bash "$TEST_ROOT/opt/vole/vole" remove --yes
    [ "$status" -eq 1 ]
    [[ "$output" == *"your package manager"* ]]
    [ -f "$TEST_ROOT/opt/vole/vole" ]
}

@test "an INSTALLER file can only make vole remove refuse: a home install that carries one is kept" {
    install_copy
    echo deb > "$HOME/.local/share/vole/INSTALLER"
    run bash "$HOME/.local/share/vole/vole" remove --yes
    [ "$status" -eq 1 ]
    [[ "$output" == *"sudo apt remove vole"* ]]
    [ -f "$HOME/.local/share/vole/vole" ]
    [ -L "$HOME/.local/bin/vole" ]
    [ -f "$HOME/.config/vole/whitelist" ]
}

@test "vole --version names the install: Package for a package's copy, Installed for the home install" {
    package_copy deb
    run bash "$TEST_ROOT/opt/vole/vole" --version
    [ "$status" -eq 0 ] || { echo "$output"; return 1; }
    [[ "$output" == *"Install: Package (deb)"* ]]
    printf 'rm -rf $(HOME)\n' > "$TEST_ROOT/opt/vole/INSTALLER"
    run bash "$TEST_ROOT/opt/vole/vole" --version
    [ "$status" -eq 0 ]
    [[ "$output" == *"Install: Package (unknown)"* ]]
    : > "$TEST_ROOT/opt/vole/INSTALLER"
    run bash "$TEST_ROOT/opt/vole/vole" --version
    [ "$status" -eq 0 ]
    [[ "$output" == *"Install: Package (unknown)"* ]]
    [[ "$output" != *"Also installed"* ]]
    install_copy
    run bash "$HOME/.local/share/vole/vole" --version
    [[ "$output" == *"Install: Installed"* && "$output" != *"Also installed"* ]]
    # The home copy hides the package, so the package's copy says so.
    echo 0.9.0 > "$HOME/.local/share/vole/VERSION"
    run bash "$TEST_ROOT/opt/vole/vole" --version
    [[ "$output" == *"Also installed: Vole 0.9.0 in ~/.local/share/vole"* ]]
    run bash "$REPO/vole" --version
    [[ "$output" == *"Install: Source"* || "$output" == *"Install: Manual"* ]]
}

@test "vole update is an unknown command: the fork never updates itself" {
    run bash "$REPO/vole" update
    [ "$status" -eq 1 ]
    [[ "$output" == *"Unknown command: update"* ]]
    run bash "$REPO/vole" --help
    [[ "$output" != *"update"* ]]
    [[ "$output" != *"mole.fit"* ]]
}
