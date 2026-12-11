# CxW Launcher 2.23.9.4

[![Latest release](https://img.shields.io/github/v/release/kurcaciyaha33-dot/CxW-Launcher?label=latest%20release)](https://github.com/kurcaciyaha33-dot/CxW-Launcher/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![License: LGPL-3.0](https://img.shields.io/badge/license-LGPL-3.0-green)](LICENSE)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL-3.0-green)](LICENSE)
[![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20Linux%20%7C%20macOS%20%7C%20Android-blue)](#downloads-and-updates)
[![Downloads](https://img.shields.io/github/downloads/kurcaciyaha33-dot/CxW-Launcher/total)](https://github.com/kurcaciyaha33-dot/CxW-Launcher/releases)

CxW Launcher is a desktop Minecraft launcher built with PyQt6 and `minecraft-launcher-lib`. Java Edition installs and starts the selected real Minecraft client with its version-specific libraries and Java runtime. The desktop app uses local game banners, a 250 px expanded sidebar, account profiles, patch notes, and a Modrinth library for mods, modpacks, resource packs, data packs, and shaders.

The desktop window uses an integrated CxW title bar across Windows, Linux, and macOS, with the launcher icon and name on the left and window controls on the right. Download and install progress appears in the compact launcher status bar. Minecraft Ten is used on the startup loading screen; the rest of the launcher keeps its regular UI font.

## Installing the Linux .deb

Install with `apt`, **not** plain `dpkg -i`: dpkg does not resolve dependencies, so a package installed that way stays unconfigured when system libraries such as `libegl1` or the `libxcb-*`/`libxkbcommon` packages are missing.

```sh
sudo apt update
sudo apt install ./CxWLaunchersetup-amd64-2.23.9.4.deb   # apt installs the Depends list automatically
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

The public download page is [CxW Launcher downloads](https://kurcaciyaha33-dot.github.io/CxW-Launcher/).

## Accounts and Minecraft for Windows

- Microsoft sign-in uses a public Azure client ID embedded at build time through `CXW_AZURE_CLIENT_ID`.
- Ely.by and offline profiles are also supported.
- On Windows, Minecraft for Windows checks the installed Microsoft Store package and launches it only when installed. The Store manages Bedrock installation and version changes. Official Bedrock for PC is Windows-only; Android uses its native installed app, while macOS and Linux builds do not claim a native Bedrock client.
- Android exposes Bedrock through the Play Store package: it launches the installed game or opens its store page. Play Store controls updates and does not guarantee a downgrade path.

## Mods and content

The Java Edition Mods page searches Modrinth by Minecraft version and offers Mods, Modpacks, Resource Packs, Data Packs, and Shaders. The Mods category filter includes Adventure, Cursed, Decoration, Economy, Equipment, Food, Game Mechanics, Library, Magic, Management, Minigame, Mobs, Optimization, Social, Storage, Technology, Transportation, Utility, and Worldgen. Downloads go to the selected installation's standard content folder; required mod dependencies are included for mods. Android has the same five content types and writes files to the active Amethyst installation.

OptiFine opens its graphical installer through `javaw.exe` on Windows, without a Python terminal window.

## Minecraft: Java Edition (Rust Rewrite)

The page labelled **Java Edition (Rust Rewrite)** is Minecraft: Java Edition rewritten in Rust: one native executable that runs **without a JVM, without a Java runtime, and without launching the original Java game** — the same goal as projects such as Horizon and Sunrise, which describe themselves as "Minecraft: Java Edition 26.3, rewritten in Rust". (The former working title "Minecraft: Rust Edition" survives only in historical release notes and in internal identifiers — the `rust-edition/` folder, the `cxw-minecraft-rust-edition` binary, and the `rust_edition_executable` setting — so existing saves and settings keep working.)

CxW no longer starts Horizon or launches a Java game from that page. The `rust-edition/` workspace has a windowed native 3D prototype with a saved-world menu, separate numbered world saves, generated voxel terrain, movement, mining, stackable inventory, simple crafting, block placement, and a versioned local save. The launcher can start a native binary without a JVM on Windows, Linux, and macOS. Release builds bundle it for Windows x64, Linux amd64/ARM64, and macOS Intel/Apple Silicon; Windows ARM64 does not include the Rust binary. This remains a clean-room prototype in progress toward Java Edition 26.3 — not yet a compatible replacement for it, and it does not load Mojang's Java client, worlds, or assets.

The verified 26.3 client JAR and a Windows LWJGL OpenGL native library were inspected as behavioral and native-boundary references. Evidence IDs, hashes, observations, and limitations are recorded in [`docs/research/minecraft-java-26-3.md`](docs/research/minecraft-java-26-3.md). No Mojang game code or assets were copied into the Rust workspace.

The feature-by-feature implementation and verification status against [`prompt-rewrite_java-to-rust.md`](prompt-rewrite_java-to-rust.md) is tracked in [`docs/research/minecraft-rust-rewrite-status.md`](docs/research/minecraft-rust-rewrite-status.md).

## Build packages

| Platform | Command | Output |
| --- | --- | --- |
| Windows x64/ARM64 | `build_windows_installer.bat` | Setup `.exe` and ZIP; Rust rewrite prototype is bundled on x64 only |
| macOS Intel/Apple Silicon | `bash build_macos.sh` | Setup `.pkg` and ZIP with `.app`; Cargo builds the native Rust rewrite prototype |
| Linux amd64/ARM64 | `bash build_linux.sh` | `.deb`, ZIP, legacy `.tar.gz`; Cargo builds the native Rust rewrite prototype |
| Android | `android/amethyst/gradlew :app_pojavlauncher:packageCxwApks` | Four ABI APKs and one universal APK; the task collects them in `android/dist-apks/` |

GitHub Actions builds Windows x64/ARM64, macOS x86_64/arm64, Linux amd64/arm64, and Android ABI packages. Android release APK signing requires the Actions secret `GPLAY_KEYSTORE_PASSWORD`. For a local installable debug APK using the production package ID, run `android/amethyst/gradlew :app_pojavlauncher:assembleDebug -PcxwExactDebugPackage` from `android/amethyst`. Initialize the submodule with `git submodule update --init --recursive` before building Android locally. Android Settings includes an updater for ABI-tagged GitHub releases. Release notes are stored under `.github/release-notes/`; release builds attach a `SHA256SUMS.txt` file. Add the public Azure Application ID as the Actions secret `CXW_AZURE_CLIENT_ID` to enable Microsoft sign-in in desktop release builds.

## License

MIT — see [LICENSE](LICENSE). The Android app under `android/amethyst` is a git submodule of [CxW-Amethyst-Android](https://github.com/kurcaciyaha33-dot/CxW-Amethyst-Android) (based on PojavLauncher) and keeps that repository's own license.

CxW Launcher is an independent community project and is not an official Minecraft product. Minecraft is a trademark of Mojang Synergies AB.

## License

CxW Launcher is licensed under the **GNU General Public License v3.0**
(GPL-3.0-only). See [`LICENSE`](LICENSE).

The Android app (`android/amethyst`) is based on Amethyst-Android /
PojavLauncher and stays under the **LGPL-3.0**, see
[`COPYING.LESSER`](COPYING.LESSER).

Third-party components: [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).

CxW Launcher is not an official Minecraft product and is not associated
with Mojang Studios or Microsoft.
