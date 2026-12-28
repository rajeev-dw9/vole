<p align="center">
  <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.png"><img alt="Vole for Linux. Free up space. See what goes before it goes." src="docs/images/banner-light.png"></picture>
</p>

<p align="center">
  <a href="https://github.com/rajeev-dw9/vole/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/rajeev-dw9/vole?color=1D4F91"></a>
  <a href="LICENSE"><img alt="License: GPL-3.0" src="https://img.shields.io/badge/license-GPL--3.0-1D4F91"></a>
  <img alt="Platform" src="https://img.shields.io/badge/platform-Linux-1D4F91">
  <a href="https://github.com/rajeev-dw9/vole/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/rajeev-dw9/vole?color=1D4F91"></a>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#what-it-does">What it does</a> ·
  <a href="#why-you-can-trust-it-with-your-files">Safety</a> ·
  <a href="docs/usage.md">Full guide</a> ·
  <a href="https://github.com/rajeev-dw9/vole-mac">Vole for Mac</a>
</p>

Your disk is full again, and it is mostly things nobody needs: npm and pip caches, old build folders, browser caches, an ISO you downloaded in spring.

**Vole finds them, tells you in plain words what happens if each one goes, and removes only what you ticked.** It has a native GTK desktop app and a complete terminal tool, and both follow the same safety rules.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/clean-dark.gif"><img alt="A scan, the review list, one confirmation, and the result: 6.26 GB removed" src="docs/images/clean-light.gif"></picture>

<sub>The real app, playing made-up data. Your numbers will differ.</sub>

## Why Vole

- **No mystery "junk".** Every row says what happens next: "Packages download again when a project needs them", "Pages load slower the first time".
- **You always see the list first.** A scan changes nothing. What Vole left alone is listed too, with the reason.
- **It knows what is in use.** A cache is skipped while its app is running, and also when Vole cannot tell.
- **Made for developers.** npm, pip, Go, Electron, `node_modules`, `target`, `.venv`: often the biggest win on the disk.
- **Quiet by design.** No account, no ads, no tracking. Vole's own code makes no network requests.
- **Free for good.** GPL-3.0, every line is here.

## Install

**Ubuntu, Debian, Mint, Pop!_OS** (22.04 / Debian 12 or newer)

```bash
wget https://github.com/rajeev-dw9/vole/releases/download/v2.0.0/vole_2.0.0_amd64.deb
sudo apt install ./vole_2.0.0_amd64.deb
```

**Any other distribution** (into your home folder, no sudo)

```bash
wget https://github.com/rajeev-dw9/vole/releases/download/v2.0.0/vole-2.0.0-linux-x86_64.run
bash vole-2.0.0-linux-x86_64.run
```

The desktop app needs GTK 4.6 and libadwaita 1.1; if they are missing, the installer tells you what to install. ARM files and checksums are on the [releases page](https://github.com/rajeev-dw9/vole/releases/latest). To build it yourself, see the [guide](docs/usage.md#install-from-source).

Then open **Vole** from the app menu, or look around from the terminal without changing anything:

```bash
vole clean --dry-run     # what could go, nothing removed
vole analyze             # what is filling the disk
vole status              # how the computer is doing
```

## What it does

<table>
<tr>
<td width="50%" valign="top">

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/analyze-map-dark.png"><img alt="Analyze: a map of the Downloads folder" src="docs/images/analyze-map-light.png"></picture>

**See what fills the disk.** Any folder as a list or a map. Tick what you do not need and move it to the Trash.

</td>
<td width="50%" valign="top">

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/build-review-dark.png"><img alt="Build output: node_modules, target and .venv by project" src="docs/images/build-review-light.png"></picture>

**Clear old build output.** `node_modules`, `target`, `.venv` and more, by project. Recent projects start unticked; folders in use cannot be ticked.

</td>
</tr>
<tr>
<td width="50%" valign="top">

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/apps-plan-dark.png"><img alt="Apps: the plan before uninstalling an app" src="docs/images/apps-plan-light.png"></picture>

**Uninstall apps properly.** apt, pacman/AUR, Snap, Flatpak and AppImage in one list. See which files go and which stay.

</td>
<td width="50%" valign="top">

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/status-no-problems-dark.png"><img alt="Status: processor, memory, disks and network" src="docs/images/status-no-problems-light.png"></picture>

**Know what needs attention.** Processor, memory, disks, network, battery and temperature, with the answer in the headline.

</td>
</tr>
<tr>
<td width="50%" valign="top">

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/clean-review-left-alone-dark.png"><img alt="Clean: what was left alone and why" src="docs/images/clean-review-left-alone-light.png"></picture>

**Nothing hidden.** What is in use, on your keep list or unknown to Vole is listed under "Left alone".

</td>
<td width="50%" valign="top">

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/history-list-dark.png"><img alt="History: what each run removed" src="docs/images/history-list-light.png"></picture>

**A record of everything.** Every run and the files it removed, moved to the Trash or left alone.

</td>
</tr>
</table>

There is also **Optimize**, which refreshes font, icon and launcher caches and points out problems with the command to fix them. The app follows your light or dark theme.

## Why you can trust it with your files

A cleaner deletes things, so it should have to earn that.

- **Files you could want back go to the Trash.** Only caches from a fixed list, build output you ticked and the Trash itself are removed for good, and the app asks first.
- **It never runs as root.** Only package and system log steps ask for your password.
- **Apps are matched by exact ID**, never by part of a name. Settings and documents are not selected for you.
- **System folders, mount points and other people's files are off limits.** Each build folder is checked again right before it goes.
- **It is tested hard:** 522 engine tests and 395 app checks, including runs of the whole app with real clicks and a look at the disk afterwards.

The rules in full are in the [guide](docs/usage.md#safety-rules-in-detail).

**Where it stands:** Version 2.0.0, "Birch", was tested on Ubuntu 22.04. The ARM builds and other distributions have had little or no testing, so start with a scan, and please [say how it went](https://github.com/rajeev-dw9/vole/issues).

## Help Vole grow

- **Did it free some space? [Give it a star](https://github.com/rajeev-dw9/vole).** That is how other people find it.
- **Tried it on Fedora, Arch, openSUSE or ARM?** [Open an issue](https://github.com/rajeev-dw9/vole/issues), even if everything worked.
- **Want to add something?** Start with [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits and license

Vole is an unofficial fork of [Mole CLI (Linux)](https://github.com/tw93/Mole/tree/linux) by tw93 and contributors, whose engine it builds on. The desktop app, the design and the packages are Vole's own. It is an independent project, not affiliated with or endorsed by the Mole project; [NOTICE](NOTICE) lists what changed. Please report Vole problems here, not there.

[GPL-3.0](LICENSE). Material from other projects is listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
