# CxW Launcher 2.23.11.9

[![Latest release](https://img.shields.io/github/v/release/cocoxwho-thedev/CxW-Launcher?label=latest%20release)](https://github.com/cocoxwho-thedev/CxW-Launcher/releases/latest)
[![License: LGPL-3.0](https://img.shields.io/badge/license-LGPL-green)](LICENSE)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL-green)](LICENSE)
[![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20Linux%20%7C%20macOS%20%7C%20Android-blue)](#downloads-and-updates)
[![Downloads](https://img.shields.io/github/downloads/cocoxwho-thedev/CxW-Launcher/total)](https://github.com/cocoxwho-thedev/CxW-Launcher/releases)

CxW Launcher is a desktop Minecraft launcher built with PyQt6 and `minecraft-launcher-lib`. Java Edition installs and starts the selected real Minecraft client with its version-specific libraries and Java runtime. The desktop app uses local game banners, a 250 px expanded sidebar, account profiles, patch notes, and a Modrinth library for mods, modpacks, resource packs, data packs, and shaders.

The desktop window uses an integrated CxW title bar across Windows, Linux, and macOS, with the launcher icon and name on the left and window controls on the right. Download and install progress appears in the compact launcher status bar. Minecraft Ten is used on the startup loading screen; the rest of the launcher keeps its regular UI font.

## Installing the Linux .deb

Install with `apt`, **not** plain `dpkg -i`: dpkg does not resolve dependencies, so a package installed that way stays unconfigured when system libraries such as `libegl1` or the `libxcb-*`/`libxkbcommon` packages are missing.

```sh
sudo apt update
sudo apt install ./CxWLaunchersetup-amd64-2.23.11.9.deb   # apt installs the Depends list automatically
```

If a previous `sudo dpkg -i cxw.deb` already left the package unconfigured ("dependency problems prevent configuration of cxw-launcher"), repair it with `sudo apt -f install`. The portable ZIP's `install_linux.sh` checks for the same runtime libraries and offers to install them with apt, and the `cxwlauncher` command prints the exact apt command when those libraries are missing instead of failing silently.

## Run from source

```sh
python -m pip install -r requirements.txt
python main.py
```

Launcher data is stored per user at `%APPDATA%/com.cocoxwho.cxwlauncher/` on Windows, `/home/<user>/com.cocoxwho.cxwlauncher/` on Linux, and `~/Library/Application Support/com.cocoxwho.cxwlauncher/` on macOS. On first launch, existing `~/.mc_py_launcher/` data is moved into the new location when possible; otherwise only missing files are copied and the old folder is retained. Android's Minecraft data root is `/storage/emulated/0/Android/data/com.cocoxwho.cxwlauncher/`.

## Downloads and updates

The Settings page checks every GitHub Releases page and selects the highest newer version tagged for the current platform. Release notes can include `#vw-update(windows)`, `#vl-update(linux)`, `#vm-update(macos)`, or `#va-update(android, dibaca ABI nya)`; Android then downloads the APK matching the device ABI, falling back to Universal. Releases without a matching package do not trigger an update.

Published package names:

- Windows: `CxWLaunchersetup-(x64|arm64)-(version).exe` and `CxWLauncherPortable-windows-(x64|arm64)-(version).zip`.
- Linux/Ubuntu: `CxWLaunchersetup-(amd64|arm64)-(version).deb` and `CxWLauncherPortable-linux-(amd64|arm64)-(version).zip`. The ZIP includes `install_linux.sh`.
- macOS: `CxWLaunchersetup-(x86_64|arm64)-(version).pkg` and `CxWLauncherPortable-macos-(x86_64|arm64)-(version).zip` containing the `.app` bundle.
- Android: `CxWLauncher-(arm64-v8a|armeabi-v7a|x86_64|x86).apk` and `CxWLauncher-Universal.apk`. The Android package ID is `com.cocoxwho.cxwlauncher`.

The public download page is [CxW Launcher downloads](https://cocoxwho-thedev.github.io/CxW-Launcher/).

## Accounts and Minecraft for Windows

- Microsoft sign-in uses a public Azure client ID embedded at build time through `CXW_AZURE_CLIENT_ID`.
- Ely.by and offline profiles are also supported.
- On Windows, Minecraft for Windows checks the installed Microsoft Store package and launches it only when installed. The Store manages Bedrock installation and version changes. Official Bedrock for PC is Windows-only; Android uses its native installed app, while macOS and Linux builds do not claim a native Bedrock client.
- Android exposes Bedrock through the Play Store package: it launches the installed game or opens its store page. Play Store controls updates and does not guarantee a downgrade path.

## Mods and content

The Java Edition Mods page searches Modrinth by Minecraft version and offers Mods, Modpacks, Resource Packs, Data Packs, and Shaders. The Mods category filter includes Adventure, Cursed, Decoration, Economy, Equipment, Food, Game Mechanics, Library, Magic, Management, Minigame, Mobs, Optimization, Social, Storage, Technology, Transportation, Utility, and Worldgen. Downloads go to the selected installation's standard content folder; required mod dependencies are included for mods. Android has the same five content types and writes files to the active CxW Launcher installation.

OptiFine opens its graphical installer through `javaw.exe` on Windows, without a Python terminal window.

## CxW Rust System

The page labelled **CxW Rust System** is CoCo X Who?'s own native Rust voxel game system — one native program with no JVM and no Java runtime, **embedded directly in CxW Launcher**: every desktop package (Windows x64/ARM64, Linux amd64/ARM64, macOS Intel/Apple Silicon) bundles the `CxW-Rust-System` binary beside the launcher executable, and pressing Play launches it in place. There is no external game download and no separate launcher process to install. When the game runs, the OS shows it as **CxW Rust System** with the CxW icon on the launcher background color (Windows taskbar grouping/AUMID, Linux `.desktop` entry, macOS `CxW Rust System.app`).

The same engine also lives in its own repository — [cocoxwho-thedev/CxW-Rust-System](https://github.com/cocoxwho-thedev/CxW-Rust-System) — with standalone release builds for Windows, Linux, and macOS. In this repository that repository is referenced as the `rust-edition/` submodule, so the embedded system and the standalone system are one codebase. Worlds saved by either form share the same saves folder (`.cxw-rust-system/saves`; saves from before the rename in `.minecraft-rust-edition/saves` are still read, and the legacy `rust_edition_executable` setting still works as an override alias for manually choosing a binary).

CxW Rust System is an original clean-room voxel game: deterministic terrain, player movement/collision, mining and block placement, stackable inventory, simple crafting, a native start menu with saved worlds, and versioned local saves rendered with wgpu (Direct3D 12 on Windows, Metal on macOS, Vulkan/OpenGL on Linux). It is not Minecraft: Java Edition, is not compatible with Minecraft worlds/assets/multiplayer, and contains no Mojang code or assets. Historical research notes remain under [`docs/research/`](docs/research/); no Mojang game code or assets were copied into the Rust workspace.

### Launcher preview

Edition pages inside CxW Launcher (full-size files in [`prev/`](prev/)):

| 1 · Java Edition | 2 · Minecraft for Windows | 3 · CxW Rust System |
| --- | --- | --- |
| ![Java Edition preview](prev/1.jpg) | ![Minecraft for Windows preview](prev/2.jpg) | ![CxW Rust System preview](prev/3.jpg) |

| 4 · Dungeons II | 5 · Dungeons | 6 · Legends |
| --- | --- | --- |
| ![Dungeons II preview](prev/4.jpg) | ![Dungeons preview](prev/5.jpg) | ![Legends preview](prev/6.jpg) |

## Build packages

| Platform | Command | Output |
| --- | --- | --- |
| Windows x64/ARM64 | `build_windows_installer.bat` | Setup `.exe` and ZIP; CxW Rust System bundled natively beside the launcher |
| macOS Intel/Apple Silicon | `bash build_macos.sh` | Setup `.pkg` and ZIP with `.app` |
| Linux amd64/ARM64 | `bash build_linux.sh` | `.deb`, ZIP, legacy `.tar.gz` |
| Android | `android/amethyst/gradlew :app_pojavlauncher:packageCxwApks` | Four ABI APKs and one universal APK; the task collects them in `android/dist-apks/` |

GitHub Actions builds Windows x64/ARM64, macOS x86_64/arm64, Linux amd64/arm64, and Android ABI packages. Android release APK signing uses the `CXW_KEYSTORE_*` / `CXW_KEY_*` Actions secrets (debug-signed fallback with a warning when unset). For a local installable debug APK using the production package ID, run `android/amethyst/gradlew :app_pojavlauncher:assembleDebug -PcxwExactDebugPackage` from `android/amethyst`. Initialize both submodules (`rust-edition/` = CxW-Rust-System, `android/amethyst/` = the Android app) with `git submodule update --init --recursive` before building locally. The Android app keeps its PojavLauncher-based game system (LGPL-3.0) under a fully CxW Launcher landscape UI that mirrors the desktop sidebar and top bar. Android Settings includes an updater for ABI-tagged GitHub releases. Release notes are stored under `.github/release-notes/`; release builds attach a `SHA256SUMS.txt` file. Add the public Azure Application ID as the Actions secret `CXW_AZURE_CLIENT_ID` to enable Microsoft sign-in in desktop release builds.

## License

CxW Launcher is licensed under the **GNU General Public License v3.0**
(GPL-3.0-only). See [`LICENSE`](LICENSE).

The Android app (`android/amethyst`) is based on Amethyst-Android /
PojavLauncher and stays under the **LGPL-3.0**, see
[`COPYING.LESSER`](COPYING.LESSER).

Third-party components: [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).

CxW Launcher is not an official Minecraft product and is not associated
with Mojang Studios or Microsoft.
