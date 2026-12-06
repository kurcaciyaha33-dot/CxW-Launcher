# CxW Launcher Android

This Android build follows the same CxW game library, edition colors, play flow, and Minecraft.net-inspired visual system as the Windows launcher. Kotlin adapts the UI and Android-specific storage, authentication, installation, and touch behavior; the Java Edition JVM/native runtime is adapted from [Angel Aura Amethyst](https://github.com/AngelAuraMC/Amethyst-Android), based on PojavLauncher. Its upstream license and notices remain in `amethyst/LICENSE` and `amethyst/app_pojavlauncher/src/main/assets/about_en.txt`.

## Build (2.22.1.0)

From `android/amethyst`, run:

```powershell
.\gradlew.bat :app_pojavlauncher:packageCxwApks
```

The task builds five debug-signed APKs in `android/dist-apks/`: ARM64, ARM32, x86, x86_64, and Universal. The launcher UI follows the device orientation and preserves the current page when it rotates; Java gameplay uses Android's sensor-landscape mode. Debug signing is for sideloading and development; publishable APKs need a CxW release signing key.

To embed your own public Azure Application (client) ID for Microsoft login, set `CXW_AZURE_CLIENT_ID` before the build. When it is unset, the launcher uses its built-in public client ID. There is no client-ID field in Settings.

## What is included

- Android min SDK 27 (Android 8.1), target SDK 34.
- ABI splits for ARM64, ARM32, x86, x86_64, plus one universal APK. The build packaging task excludes old `armeabi`, MIPS, and MIPS64 libraries.
- A CxW-owned Home, game library, Java Edition tabs, Installations, Mods, Resource Packs, Settings, About, and Game Log UI. Installation icons come from the block sprite library; custom icons are stored as 32×32 images.
- Java version selection and download, Java runtime download, libraries/assets, Microsoft, Ely.by with authlib-injector, and offline accounts.
- Vanilla, Fabric, and Forge install flows, local mod JAR import, modpack import, resource-pack import, and the existing touch-control editor, keyboard, mouse, and gamepad support.
- CxW app branding, Creeper app icon, grass/dirt artwork, Minecraft Wiki link, and developer contact details.
- Bedrock status checks the official `com.mojang.minecraftpe` package, version, and Android installer package. It only offers direct launch when Android reports Google Play as the installer; otherwise it opens the Play Store listing.

## Platform limits

- Microsoft client ID can be replaced in a developer build with `CXW_AZURE_CLIENT_ID`; there is no client-ID setting in the UI.
- Bedrock version replacement or downgrade is not exposed: Android package signatures and Play Store delivery govern Bedrock updates. The hub reports installed version/source and routes installation to Google Play.
- Dungeons II, Dungeons, and Legends appear in the edition hub, but their Windows editions cannot run as Android games.
- The desktop Python/Qt core cannot run inside this Android app; Android uses the native Java launcher engine and Kotlin edition UI. The desktop launcher remains available in the repository root.
- The APKs compile for all requested ABIs, but world launch and crash-free play still need device validation on real Android hardware. A successful APK build alone cannot guarantee a particular phone/GPU/driver combination.
