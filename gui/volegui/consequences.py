# Vole GUI - what the engine's cleaning rules hold, in plain words.
#
#   AREAS     the sections of `vole clean`: a name, what one holds, and what
#             removing it means for the user
#   RULES     one entry per rule label of lib/clean/rules.sh and per row of the
#             System section, by the label the engine reports
#   REPORTED  what the engine only lists
#
# `what` says what the files are; `effect` answers "If you remove it". `again`
# is False when nothing makes the files again by itself: such a row starts
# unticked. Only what the rule really selects may be promised here; the
# comments in rules.sh say what that is. A rule without an entry gets neutral
# words. tests/test_clean.py checks that every rule has its own.

from __future__ import annotations

from typing import NamedTuple


class Area(NamedTuple):
    name: str    # the engine's section, as people read it
    holds: str   # before a scan
    effect: str  # beside the group in the review


class Rule(NamedTuple):
    what: str
    effect: str
    again: bool = True


# In the order the engine visits them.
AREAS = {
    "Browsers": Area("Browsers", "Copies of web pages and images. Sign-ins and history stay.",
                     "Pages load slower the first time"),
    "User caches": Area("User caches", "Thumbnails and web view files", "Made again when they are needed"),
    "Apps": Area("Apps", "Temporary files kept by chat, mail and editing apps", "Apps start slower the first time"),
    "Developer tools": Area("Developer tools", "Downloads and results that build tools can recreate",
                            "Downloaded or built again when a project needs it"),
    "Games": Area("Games", "Installer downloads kept by Lutris and Wine", "Downloaded again when they are needed"),
    "Package builds": Area("Package builds", "Leftovers from building packages",
                           "Packages are built from the start next time"),
    "GPU shaders": Area("Graphics shaders", "Games build these again, so their first start is slower",
                        "Games start slower the first time"),
    "Flatpak apps": Area("Flatpak apps", "Caches of apps installed from Flathub", "Apps start slower the first time"),
    "Snap apps": Area("Snap apps", "Caches of apps installed from the Snap store", "Apps start slower the first time"),
    "Trash": Area("Trash", "Files you deleted. Never selected for you.", "These files cannot be restored after this"),
    "Not cleaned": Area("Unrecognized folders", "Large cache folders Vole does not know. Listed, never removed.", ""),
    "System": Area("System", "Old package files and old logs", "Gone for good"),
}

BROWSER = Rule("Copies of web pages, images and videos you have looked at.",
               "Pages load slower the first time")
BROWSER_PROFILE = Rule("Prepared scripts and graphics, on-device models the browser downloads by itself, and crash "
                       "reports already sent. Sign-ins, history, bookmarks and tabs are not part of it.",
                       "The browser starts slower the first time")
EDITOR = Rule("Prepared scripts and graphics, downloaded extension packages and logs. Settings, extensions and "
              "unsaved work are not part of it.", "The editor starts slower the first time")
DESKTOP_APP = Rule("Temporary files the app keeps to start faster. Your settings, accounts and data are not part of "
                   "it.", "The app starts slower the first time")
CHAT = Rule("Copies of images and other files the app has shown. Messages and your account are not part of it.",
            "Images and videos load again")
OBSOLETE = Rule("Older versions of extensions, which the editor itself has marked as no longer used.",
                "Nothing changes. The newer versions stay.")
FLATPAK = Rule("Temporary files the app keeps in its own cache folder. Its settings and data are not part of it.",
               "The app starts slower the first time")
SNAP = FLATPAK
OLD_VERSIONS = "Older versions left behind by updates. The one in use and the newest other one stay."
NOT_BACK = "Gone for good"

RULES = {
    # Browsers: the labels "<browser> cache" and "<browser> profile caches"
    **{f"{name} cache": BROWSER for name in (
        "Chromium", "Google Chrome", "Brave", "Microsoft Edge", "Vivaldi", "Firefox", "Zen")},
    **{f"{name} profile caches": BROWSER_PROFILE for name in (
        "Chromium", "Google Chrome", "Google Chrome Beta", "Google Chrome Dev", "Brave", "Brave Beta", "Brave Nightly",
        "Microsoft Edge", "Microsoft Edge Beta", "Microsoft Edge Dev", "Vivaldi")},

    # User caches
    "Thumbnails": Rule("Small previews of your pictures, videos and documents.",
                       "Folders with many pictures open slower the first time"),
    "WebKitGTK cache": Rule("Copies of web content shown inside apps such as mail readers and help windows.",
                            "Web content in apps loads slower the first time"),

    # Apps
    **{f"{name} cache": EDITOR for name in ("VS Code", "Code - OSS", "VS Code Insiders", "VSCodium", "Cursor")},
    **{f"Obsolete {name} extensions": OBSOLETE for name in ("VS Code", "VS Code Insiders", "VSCodium", "Cursor")},
    "Discord cache": CHAT,
    "Slack cache": CHAT,
    "Signal cache": DESKTOP_APP,
    "Obsidian cache": DESKTOP_APP,
    "Typora cache": DESKTOP_APP,
    "Heroic cache": DESKTOP_APP,
    "Thunderbird cache": Rule("Copies of pictures and pages shown in messages. Your mail is not part of it.",
                              "Pictures in messages load again"),
    "Telegram cache": Rule("Copies of photos, videos and stickers you have seen. Messages are not part of it.",
                           "Photos and videos load again"),
    "GNOME Software cache": Rule("Icons, screenshots and ratings from the software catalogue.",
                                 "The software catalogue loads slower the first time"),

    # Developer tools: JavaScript
    "npm cache": Rule("Packages npm has downloaded for your projects.",
                      "Packages download again when a project needs them"),
    "Yarn cache": Rule("Packages Yarn has downloaded for your projects.",
                       "Packages download again when a project needs them"),
    "pnpm metadata cache": Rule("What pnpm has looked up about packages. The packages themselves stay.",
                                "The next install takes longer"),
    "Corepack cache": Rule("Versions of Yarn and pnpm that Corepack has downloaded.",
                           "Downloaded again when a project asks for them"),
    "Bun install cache": Rule("Packages Bun has downloaded for your projects.",
                              "Packages download again when a project needs them"),
    "Deno cache": Rule("Modules Deno has downloaded and compiled. Stored site data is not part of it.",
                       "Modules download again when a project needs them"),
    "node-gyp headers": Rule("Node.js source headers used to build native packages.",
                             "Downloaded again by the next native build"),
    "node-gyp build cache": Rule("Node.js source headers used to build native packages.",
                                 "Downloaded again by the next native build"),
    "Electron downloads": Rule("Copies of Electron that projects have downloaded to run or package an app.",
                               "Downloaded again when a project needs them"),
    "ESLint cache": Rule("Results of earlier code checks.", "The next check takes longer"),
    "Prettier cache": Rule("Results of earlier formatting runs.", "The next formatting run takes longer"),
    "Vite cache": Rule("Prepared packages for the development server.", "The next start takes longer"),
    "Expo cache": Rule("Copies of Expo Go, project templates and version lists. Your sign-in is not part of it.",
                       "Downloaded again when a project needs them"),
    "webpack cache": Rule("Results of earlier builds.", "The next build takes longer"),
    "Turbo cache": Rule("Results of earlier builds and tasks.", "The next build takes longer"),
    "Parcel cache": Rule("Results of earlier builds.", "The next build takes longer"),
    "TypeScript cache": Rule("Type definitions your editor has downloaded.",
                             "Downloaded again when you open a project"),
    "Prisma engines cache": Rule("Database programs Prisma has downloaded.",
                                 "Downloaded again when a project needs them"),
    # Compiled languages
    "sccache": Rule("Compiled pieces of earlier Rust and C builds.", "The next build takes longer"),
    "Go build cache": Rule("Compiled pieces of earlier Go builds and tests. Fuzzing results are not part of it.",
                           "The next build takes longer"),
    "Go module cache": Rule("Modules Go has downloaded for your projects.",
                            "Modules download again when a project needs them"),
    "Cargo download cache": Rule("Rust packages in the form they were downloaded.",
                                 "Packages download again when a project needs them"),
    "rustup downloads": Rule("Downloads left over from installing Rust. The installed versions stay.",
                             "Downloaded again if an installation needs them"),
    "Zig cache": Rule("Results of earlier Zig builds.", "The next build takes longer"),
    "Bazel repository cache": Rule("Archives Bazel has downloaded for your projects.",
                                   "Downloaded again when a project needs them"),
    "Gradle notifications": Rule("Notes of which messages Gradle has already shown.",
                                 "Gradle shows its welcome message again"),
    "Android build cache": Rule("Results of earlier Android builds.", "The next build takes longer"),
    "Android cache": Rule("Downloaded lists of Android components.", "Downloaded again when the tools need them"),
    # Python, Ruby, PHP and others
    "pip cache": Rule("Python packages pip has downloaded or built.",
                      "Packages download again when a project needs them"),
    "uv cache": Rule("Python packages uv has downloaded. uv removes only those it no longer needs.",
                     "Packages download again when a project needs them"),
    "Poetry cache": Rule("What Poetry has looked up and downloaded about Python packages.",
                         "Packages download again when a project needs them"),
    "Poetry artifacts": Rule("Python packages Poetry has downloaded.",
                             "Packages download again when a project needs them"),
    "pyenv cache": Rule("Downloads of Python versions. The installed versions stay.",
                        "Downloaded again if you reinstall a version"),
    "pre-commit cache": Rule("The checking tools pre-commit has installed for your projects.",
                             "Installed again by the next commit, which takes longer"),
    "Ruff cache": Rule("Results of earlier code checks.", "The next check takes longer"),
    "mypy cache": Rule("Results of earlier type checks.", "The next check takes longer"),
    "rbenv download cache": Rule("Downloads of Ruby versions. The installed versions stay.",
                                 "Downloaded again if you reinstall a version"),
    "Bundler cache": Rule("Ruby packages and lists Bundler has downloaded.",
                          "Downloaded again when a project needs them"),
    "RubyGems spec cache": Rule("Lists of the Ruby packages that exist.", "Downloaded again by the next install"),
    "RubyGems package cache": Rule("Ruby packages in the form they were downloaded. The installed ones stay.",
                                   "Downloaded again if you reinstall a package"),
    "Composer cache": Rule("PHP packages Composer has downloaded.",
                           "Packages download again when a project needs them"),
    "CPAN build files": Rule("Folders in which Perl modules were built. The installed modules stay.",
                             "Built again if you reinstall a module"),
    "Hex cache": Rule("Elixir and Erlang packages Hex has downloaded.",
                      "Packages download again when a project needs them"),
    "opam download cache": Rule("OCaml packages opam has downloaded. The installed ones stay.",
                                "Downloaded again if you reinstall a package"),
    "mise download cache": Rule("What mise has downloaded and looked up. The installed tools stay.",
                                "Downloaded again when mise needs it"),
    # Services and command line tools
    "Terraform plugin cache": Rule("Provider plugins Terraform has downloaded. State files are not part of it.",
                                   "Plugins download again when a project needs them"),
    "kubectl cache": Rule("Answers from your clusters about what they offer. Settings and sign-ins stay.",
                          "The next command takes a moment longer"),
    "Docker Buildx cache": Rule("What Docker Buildx has stored about earlier builds. Images and containers stay.",
                                "The next build takes longer"),
    "GitLab Runner cache": Rule("Files kept between jobs run on this computer.", "The next job takes longer"),
    "GitHub Actions cache": Rule("Files kept between workflow runs on this computer.", "The next run takes longer"),
    "CircleCI cache": Rule("Files kept between jobs run on this computer.", "The next job takes longer"),
    "SonarQube cache": Rule("Analysis plugins the scanner has downloaded.", "Downloaded again by the next scan"),
    "OpenCode cache": Rule("Packages and lists OpenCode has downloaded. Conversations are not part of it.",
                           "Downloaded again at the next start"),
    "Oh My Zsh cache": Rule("Files its plugins keep to start faster. Your settings and history stay.",
                            "The next terminal opens a moment later"),
    "Google Cloud logs": Rule("Records of commands you ran with gcloud.", NOT_BACK, again=False),
    "Azure CLI logs": Rule("Records of commands you ran with az.", NOT_BACK, again=False),
    "JetBrains IDE logs": Rule("Records the editors keep for finding faults. Local history and settings stay.",
                               NOT_BACK, again=False),
    "Claude Code old versions": Rule(OLD_VERSIONS, "Gone for good. The one in use stays.", again=False),
    "Cursor Agent old versions": Rule(OLD_VERSIONS, "Gone for good. The one in use stays.", again=False),

    # Games, package builds, graphics shaders
    "Lutris cache": Rule("Game installers Lutris has downloaded. Installed games and saves stay.",
                         "Downloaded again if you reinstall a game"),
    "Wine downloads": Rule("Installers for Wine's own parts. Your Windows apps stay.",
                           "Downloaded again when Wine sets up a new prefix"),
    "yay build cache": Rule("Sources and packages yay has downloaded and built. The installed ones stay.",
                            "The next update builds from the start"),
    "paru build cache": Rule("Sources and packages paru has downloaded and built. The installed ones stay.",
                             "The next update builds from the start"),
    **{name: Rule("Graphics programs prepared for your graphics card.", "Games start slower the first time")
       for name in ("Mesa shader cache", "Mesa shader cache (DB)", "NVIDIA shader cache", "Steam shader cache",
                    "Lutris shader cache")},

    # Trash and System
    "Trash": Rule("Files and folders you moved to the Trash.", "These files cannot be restored after this",
                  again=False),
    "Unused Flatpak runtimes": Rule("Shared parts that no installed Flatpak app uses any more.",
                                    "Downloaded again if an app needs them"),
    "Package cache, older versions": Rule("Downloaded packages of earlier versions. The two newest of each stay.",
                                          "You cannot go back to older versions", again=False),
    "Package cache, old package files": Rule("Downloaded packages of versions your software source no longer offers. "
                                             "What is installed stays.",
                                             "You cannot go back to older versions", again=False),
    "Package cache": Rule("Downloaded packages of earlier versions. What is installed stays.",
                          "You cannot go back to older versions", again=False),
    "Journal logs": Rule("What the system and its services have recorded. The last two weeks stay.",
                         "Entries older than two weeks are gone for good", again=False),
}

# Names where the engine's label is a term for the terminal.
NAMES = {
    "WebKitGTK cache": "Web view cache",
    "sccache": "sccache results",
    "Package cache": "Old package files",
    "Package cache (apt)": "Old package files (apt)",
    "Journal logs": "Old system logs",
}

# What `vole clean` lists and never removes: name, and why it is only listed.
REPORTED = {
    "Snap previous revisions": ("Earlier versions of Snap apps", "Kept so that an update can be undone"),
    "Core dumps": ("Crash records", "Useful for finding out why a program crashed"),
    "Unused Flatpak runtimes (system)": ("Unused Flatpak parts of the system",
                                         "Flatpak removes them for all users of this computer"),
    "Docker reclaimable": ("Unused Docker data", "Only you can tell which images and volumes you still need"),
    "Podman reclaimable": ("Unused Podman data", "Only you can tell which images and volumes you still need"),
}

FALLBACK = Rule("A cache that this version of Vole has no description for.", "Its app makes the files again")


def area(section: str) -> Area:
    return AREAS.get(section) or Area(section, "", "Made again when it is needed")


def name(key: str) -> str:
    """How people read a rule: its key on the keep list, with --only and in
    the engine's records stays the engine's own label."""
    return NAMES.get(key, key)


def rule(section: str, key: str, label: str = "") -> Rule:
    """What a row holds. The label says more than the key for the package
    cache, which means different files on Arch and on Debian."""
    if section == "Flatpak apps":
        return FLATPAK
    if section == "Snap apps":
        return SNAP
    found = RULES.get(label) or RULES.get(key)
    if found is None and key.startswith("Package cache"):
        found = RULES["Package cache"]
    return found or FALLBACK
