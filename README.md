# CxW Launcher 2.23.7.5

CxW Launcher is a desktop Minecraft launcher built with PyQt6 and `minecraft-launcher-lib`. It uses local game banners, a fixed Play bar, Java installations, account profiles, patch notes, and a Modrinth library for mods, modpacks, resource packs, data packs, and shaders.

## Run from source

```sh
python -m pip install -r requirements.txt
python main.py
```

Launcher data is stored under `~/.mc_py_launcher/` (settings, accounts, installations, Java runtimes, and update downloads).

## Downloads and updates

The Settings page checks every GitHub Releases page and selects the highest newer version tagged for the current platform. Release notes can include `#vw-update(windows)`, `#vl-update(linux)`, `#vm-update(macos)`, or `#va-update(android, dibaca ABI nya)`; Android then downloads the APK matching the device ABI, falling back to Universal. Releases without a matching package do not trigger an update.

Published package names:

- Windows: `CxWLaunchersetup-(x64|arm64)-(version).exe` and `CxWLauncherPortable-windows-(x64|arm64)-(version).zip`.
- Linux/Ubuntu: `CxWLaunchersetup-(amd64|arm64)-(version).deb` and `CxWLauncherPortable-linux-(amd64|arm64)-(version).zip`. The ZIP includes `install_linux.sh`.
- macOS: `CxWLaunchersetup-(x86_64|arm64)-(version).pkg` and `CxWLauncherPortable-macos-(x86_64|arm64)-(version).zip` containing the `.app` bundle.
- Android: `CxWLauncher-(arm64-v8a|armeabi-v7a|x86_64|x86).apk` and `CxWLauncher-Universal.apk`.

The public download page is [CxW Launcher downloads](https://kurcaciyaha33-dot.github.io/CxW-Launcher/).

## Accounts and Minecraft for Windows

- Microsoft sign-in uses a public Azure client ID embedded at build time through `CXW_AZURE_CLIENT_ID`.
- Ely.by and offline profiles are also supported.
- On Windows, Minecraft for Windows checks the installed Microsoft Store package and launches it only when installed. The Store manages Bedrock installation and version changes.
- Android exposes Bedrock through the Play Store package: it launches the installed game or opens its store page. Play Store controls updates and does not guarantee a downgrade path.

## Mods and content

The Java Edition Mods page searches Modrinth by Minecraft version and offers Mods, Modpacks, Resource Packs, Data Packs, and Shaders. The Mods category filter includes Adventure, Cursed, Decoration, Economy, Equipment, Food, Game Mechanics, Library, Magic, Management, Minigame, Mobs, Optimization, Social, Storage, Technology, Transportation, Utility, and Worldgen. Downloads go to the selected installation's standard content folder; required mod dependencies are included for mods. Android has the same five content types and writes files to the active Amethyst installation.

OptiFine opens its graphical installer through `javaw.exe` on Windows, without a Python terminal window.

## Minecraft: Rust Edition

CxW no longer starts Horizon or launches a Java game from the Rust Edition page. The `rust-edition/` workspace now has a windowed native 3D prototype with a saved-world menu, separate numbered world saves, generated voxel terrain, movement, mining, stackable inventory, simple crafting, block placement, and a versioned local save for edited blocks, player state, and inventory. Windows x64 packaging builds and includes that prototype; the launcher can also discover a local Cargo release binary. This is not a complete game or Minecraft 26.3-compatible engine: resource loading, multiplayer, and many other systems remain open work.

The verified 26.3 client JAR and a Windows LWJGL OpenGL native library were inspected as behavioral and native-boundary references. Evidence IDs, hashes, observations, and limitations are recorded in [`docs/research/minecraft-java-26-3.md`](docs/research/minecraft-java-26-3.md). No Mojang game code or assets were copied into the Rust workspace.

The feature-by-feature implementation and verification status against [`prompt-rewrite_java-to-rust.md`](prompt-rewrite_java-to-rust.md) is tracked in [`docs/research/minecraft-rust-rewrite-status.md`](docs/research/minecraft-rust-rewrite-status.md).

## Build packages

| Platform | Command | Output |
| --- | --- | --- |
| Windows x64/ARM64 | `build_windows_installer.bat` | Setup `.exe` and `build_exe.bat` portable payload |
| macOS Intel/Apple Silicon | `bash build_macos.sh` | Setup `.pkg` and portable `.zip` with `.app` |
| Linux amd64/ARM64 | `bash build_linux.sh` | `.deb`, `.zip`, and legacy `.tar.gz` package |
| Android | `android/amethyst/gradlew :app_pojavlauncher:packageCxwApks` | Four ABI APKs and one universal APK; the task collects them in `android/dist-apks/` |

GitHub Actions builds Windows x64/ARM64, macOS x86_64/arm64, Linux amd64/arm64, and Android ABI packages. Android release APKs require the Actions secret `GPLAY_KEYSTORE_PASSWORD`. Android Settings includes an updater for ABI-tagged GitHub releases. Release notes are stored under `.github/release-notes/`. Add the public Azure Application ID as the Actions secret `CXW_AZURE_CLIENT_ID` to enable Microsoft sign-in in desktop release builds.

CxW Launcher is an independent community project and is not an official Minecraft product.
