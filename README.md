# CxW Launcher 2.22.1.0

Minecraft launcher built with PyQt6 and `minecraft-launcher-lib`, with an image-led, Minecraft.net-inspired game library, game-specific colors, editorial news cards, and a prominent play bar. Java Edition is installed and launched using Minecraft version metadata, assets, Java selection, and game commands; it is not a `minecraft://` placeholder. Desktop layout adapts to narrow Windows, macOS, and Linux windows; Android uses the same edition flow and rotates with the device, then opens Java gameplay in sensor landscape.

## Run from source

```sh
python -m pip install -r requirements.txt
python main.py
```

Data is stored under `~/.mc_py_launcher/` (settings, accounts, installations, Java downloads, and cache).

## Accounts

- **Microsoft**: embed the Azure Application (client) ID during the build by setting `CXW_AZURE_CLIENT_ID`; use a public client with redirect `http://localhost`. The ID is not stored in user Settings.
- **Ely.by**: username/email and password (2FA format: `password:token`).
- **Offline**: local username.

## Build packages

| Platform | Command | Output |
| --- | --- | --- |
| Windows portable | `build_exe.bat` | `dist\CxWLauncher\CxWLauncher.exe` |
| Windows custom GUI setup | `build_windows_installer.bat` | `dist\CxWLauncherSetup_<version>.exe` |
| macOS | `bash build_macos.sh` | `dist/CxWLauncher.app` |
| Linux x64 / ARM64 | `bash build_linux.sh` | Portable `.tar.gz`, `.sh` installer, and versioned `.deb` when `dpkg-deb` is installed |
| Linux x86 (i386) | `bash tools/build_linux_x86_deb.sh` | Debian i386 package, built with 32-bit Python and Qt dependencies |
| Android | `android/amethyst/gradlew.bat :app_pojavlauncher:packageCxwApks` | Four ABI-specific APKs and one universal APK in `android/dist-apks/` |

GitHub Actions builds Windows setup and portable x64/ARM64 packages, macOS Intel/Apple Silicon, Linux i386/x64/ARM64, and all Android ABI APKs. On the default branch, `APP_VERSION` automatically becomes a `v<version>` GitHub Release with curated notes and SHA-256 checksums.

Public downloads: [CxW Launcher downloads](https://kurcaciyaha33-dot.github.io/CxW-Launcher/).

For Microsoft sign-in in release builds, add the public Azure Application ID as the repository Actions secret `CXW_AZURE_CLIENT_ID`. If it is absent, Windows builds leave Microsoft sign-in disabled; Android keeps its built-in public client fallback.

Minecraft: Rust Edition is Horizon, an unofficial native rewrite of Java Edition 26.3. CxW opens the official Horizon launcher; Horizon handles its own Microsoft sign-in and its own `.hmod` mods. It requires the user's own Minecraft Java 26.3 installation.

The Linux archive includes `install_linux.sh` for per-user installation. Java downloads automatically only when a Minecraft version needs them; no separate runtime setup app is used. If no Azure ID is embedded, Microsoft sign-in is disabled while Ely.by and offline accounts remain available.

## Notes

- Microsoft, Ely.by, and offline accounts are supported.
- Modrinth installs save per-instance installed state and fetch required dependencies automatically.
- Minecraft for Windows opens its installed client through `minecraft://` on Windows.
- Dungeons and Legends pages can open their Steam editions when installed and link to their official pages.
