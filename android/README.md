# CxW Launcher Android

The Android app is based on the `android/amethyst` source submodule. Its landscape launcher UI mirrors the desktop layout: the account spinner sits at the top of the 250 dp sidebar, followed by the desktop-order entries Home, Minecraft: Java Edition, Java Edition (Rust Rewrite) (disabled, desktop-only), Minecraft for Windows, Minecraft Dungeons II / Dungeons / Legends (disabled), What's New, Settings, and the version label. The Java page carries the desktop edition tabs (Play · Installations · Realms · Skins · Patch Notes · Mods) under its hero banner, whose "Your next world awaits" promo card hides automatically once a profile exists. Realms, Patch Notes, and What's New open the official Minecraft pages; Skins opens account selection. In-app news/patch-note article rendering and skin preview remain web/account screens rather than the desktop views.

Build all release APK splits from `android/amethyst`:

```powershell
.\gradlew.bat :app_pojavlauncher:packageCxwApks
```

The Gradle task collects these files in `android/dist-apks/`:

- `CxWLauncher-arm64-v8a.apk`
- `CxWLauncher-armeabi-v7a.apk`
- `CxWLauncher-x86_64.apk`
- `CxWLauncher-x86.apk`
- `CxWLauncher-Universal.apk`

Release builds read `RELEASE_VERSION` from the root CxW version and derive Android's increasing `versionCode` from it. Release signing uses the `CXW_KEYSTORE_*` / `CXW_KEY_*` GitHub secrets (see `.github/workflows/build.yml`); without them the build falls back to debug signing with a warning. The application ID is `com.cocoxwho.cxwlauncher` (same as the desktop `DATA_DIRECTORY_NAME`): upgrading from pre-2.23.10.1 builds (old application ID) needs a one-time reinstall because both the application ID and the signing key changed — export a Sync package from the old installation first; 2.23.10.1 and later update in place. Branding is CxW Launcher throughout; the upstream PojavLauncher/Amethyst copyright headers and LGPL-3.0 license files are preserved.

Android Bedrock opens the installed game when available. Long-press its sidebar entry to open Google Play. The Play Store controls updates and does not guarantee a downgrade path.

Initialize the submodule before editing or building Android: `git submodule update --init --recursive`. The GitHub release workflow builds the five APK targets from this submodule and attaches them to the release.

The Android main navigation and Mods page mirror the desktop layout. Mods, Modpacks, Resource Packs, Data Packs, and Shaders are searched through Modrinth; project files are downloaded into the selected installation's matching content folder. Settings > Update in App checks the highest newer GitHub release tagged for Android or the device ABI, downloads the matching APK, and opens Android's package installer.

Android still cannot run the native Rust rewrite engine (Minecraft: Java Edition rewritten in Rust, no JVM) until a target engine build exists, and Play Store downgrade availability is controlled by Google Play.
