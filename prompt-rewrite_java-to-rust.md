# Build Minecraft: Rust Edition — Complete Java-to-Rust Reimplementation

> Naming correction (added in CxW Launcher 2.23.9.3): the product is
> **Minecraft: Java Edition rewritten in Rust** — the Java Edition game
> rebuilt in the Rust language and run natively without a JVM. "Rust
> Edition" below is the original working title; read it as
> "Minecraft: Java Edition (Rust Rewrite)".

Create a complete native Windows application called **Minecraft: Rust Edition**, developed by **CoCo X Who?**

The goal is to reverse-engineer and independently rebuild Minecraft Java Edition 26.3 using Rust.

This is not a Minecraft launcher skin, mod, wrapper, compatibility layer, or Java-to-native launcher.

The actual game engine must be rewritten and implemented in Rust.

## 1. Project Identity

- Product Name: Minecraft: Rust Edition
- Developer: CoCo X Who?
- Original Reference: Minecraft: Java Edition
- Target Version: 26.3 ONLY
- Primary Language: Rust
- Platform: Windows 10 / Windows 11 x64
- Application Type: Native Windows Desktop Application
- Game Engine: Custom Rust Engine
- Launcher: Custom Native Rust Launcher
- JVM: NOT REQUIRED
- Java Runtime: NOT REQUIRED
- Java Installation: NOT REQUIRED

The application must run without installing Java, OpenJDK, a JVM, or any Java runtime.

## 2. Required Replica Skills

Use these Replica Skills in the following order:

1. `/replica-recon`
2. `/replica-architect`
3. `/replica-design`
4. `/replica-build`
5. `/replica-backend`
6. `/replica-test`
7. `/replica-diff`
8. `/replica-launch`
9. `/replica-deploy`

Use the skills to perform actual work, not merely generate a plan.

## 3. Reverse Engineering and Research

Use REA with the available reverse-engineering tools.

Analyze Minecraft Java Edition 26.3 as the behavioral and technical reference.

Important: Minecraft Java Edition is distributed as Java bytecode in JAR files. Select appropriate tools for Java bytecode analysis rather than treating the JAR as an ordinary native executable.

Use Ghidra for appropriate native components and libraries, and suitable Java bytecode inspection and decompilation tools for the JAR.

Study and document:

- Game architecture
- Main game loop
- World and chunk management
- Block system
- Entity system
- Player movement
- Physics and collision
- Inventory and item system
- Crafting
- Redstone
- Biomes
- Terrain generation
- Lighting
- Rendering pipeline
- Shaders
- Audio
- Particles
- GUIs
- Commands
- Networking
- Multiplayer protocol
- Save and world formats
- Resource packs
- Data packs
- Configuration
- Authentication integration

Use the original game as a behavioral reference.

Do not invent implementation details. Support findings with actual analysis evidence, references, test results, or documented observations.

Only analyze and use files the user is legally authorized to access. Do not bypass account authentication, DRM, licensing, or access controls.

## 4. Complete Rust Reimplementation

Rebuild the game engine in Rust.

Do not simply translate a few Java classes and claim the game is complete.

The actual gameplay and runtime must be implemented in Rust.

Required architecture:

- Rust game engine
- Rust game loop
- Rust world manager
- Rust chunk manager
- Rust block registry
- Rust entity manager
- Rust player controller
- Rust physics and collision
- Rust inventory
- Rust crafting
- Rust terrain generation
- Rust lighting
- Rust rendering
- Rust shader management
- Rust audio system
- Rust networking
- Rust save system
- Rust resource loader
- Rust UI system

Use suitable native Rust libraries for graphics, audio, input, networking, and window management.

The game must not depend on a hidden Java process, JVM, Java launcher, or Java compatibility wrapper.

## 5. Minecraft Feature Compatibility

The target is Minecraft Java Edition 26.3 ONLY.

Reimplement the actual gameplay systems and features, including:

- Main menu
- Singleplayer
- Multiplayer
- World creation
- World loading
- Survival mode
- Creative mode
- Hardcore mode
- Blocks
- Items
- Tools
- Weapons
- Armor
- Mobs
- Animals
- Villagers
- Bosses
- Dimensions
- Nether
- End
- Biomes
- Structures
- Terrain generation
- Mining
- Building
- Crafting
- Smelting
- Enchanting
- Brewing
- Redstone
- Commands
- Chat
- Inventory
- Chests
- World saving
- World loading
- Resource packs
- Data packs
- Sound effects
- Music
- Particles
- Weather
- Day and night
- Multiplayer networking

Implement all features that belong to the selected 26.3 target.

Do not silently replace difficult features with placeholders.

## 6. Native Rendering

Build a genuine 3D voxel game renderer in Rust.

Requirements:

- Hardware-accelerated rendering
- Chunk mesh generation
- Frustum culling
- Occlusion optimization where appropriate
- Texture atlas support
- Block models
- Entity models
- Animated textures
- Lighting
- Shadows where supported
- Transparency
- Water rendering
- Particles
- Sky rendering
- Clouds
- Fog
- Shader support
- Configurable render distance
- Configurable graphics settings
- VSync
- Fullscreen
- Windowed mode

Use the original 26.3 rendering behavior as a reference, including relevant rendering changes introduced in that version.

## 7. Minecraft: Rust Edition Launcher

Create a dedicated native Windows launcher.

The launcher must be visually inspired by the official Minecraft Launcher desktop application.

Target a very high visual similarity in:

- Overall layout
- Navigation
- Sidebar
- Main content
- Typography
- Colors
- Buttons
- Cards
- Spacing
- Borders
- Icons
- Backgrounds
- Settings screens
- Loading screens
- Hover effects
- Animations

The launcher must feel like a real Minecraft Launcher, not a generic game launcher.

However, the only available game must be:

**Minecraft: Rust Edition**

Do not include other Minecraft versions or other games.

### Launcher UI

Include:

- Home
- Minecraft: Rust Edition
- Play
- Installation
- Settings
- News section
- Download progress
- Game status
- Game directory
- RAM configuration
- Resolution configuration
- Graphics configuration
- Logs
- About

Use the product identity:

Minecraft: Rust Edition

Developed by CoCo X Who?

Do not use misleading official Mojang or Microsoft branding. Use assets only when legally authorized; otherwise create original branding that follows the visual direction of the reference launcher.

## 8. Download and Installation

Create a functional installation system.

Requirements:

- Download the Rust Edition game build.
- Display genuine download progress.
- Verify downloaded files.
- Extract required archives.
- Create the required directories.
- Validate installed files.
- Detect incomplete installations.
- Repair missing or corrupted files.
- Launch the actual Rust executable.

Suggested installation directory:

`%APPDATA%\.minecraft-rust-edition`

The launcher must never launch the original Java Edition executable as its game engine.

## 9. Authentication and Multiplayer

Design authentication and multiplayer as independent Rust systems.

Where account authentication is required, use supported official authentication mechanisms and do not bypass access controls.

Implement the Java Edition multiplayer protocol where technically and legally appropriate.

Test compatibility against authorized Minecraft Java Edition 26.3 servers.

Clearly document any compatibility limitations.

## 10. Project Structure

Use a clean Rust workspace.

Suggested structure:

- `launcher/`
- `engine/`
- `renderer/`
- `world/`
- `blocks/`
- `entities/`
- `physics/`
- `network/`
- `audio/`
- `assets/`
- `storage/`
- `authentication/`
- `shared/`
- `tests/`
- `docs/`
- `build.bat`

Keep the launcher and game engine separated.

## 11. Build System

Provide a Windows build script:

`build.bat`

The script must:

1. Check Rust installation.
2. Check required build dependencies.
3. Restore or download dependencies.
4. Build the launcher.
5. Build the game engine.
6. Run required validation.
7. Generate the final Windows executables.
8. Place output in a `dist/` directory.

The build must use Cargo.

Do not use Python, Electron, Java, Gradle, or a WebView as the primary application runtime.

## 12. Testing and Verification

Test the actual application.

Verify:

- Launcher starts successfully.
- Launcher UI renders correctly.
- Download works.
- Installation works.
- File verification works.
- Game executable starts.
- Main menu works.
- World creation works.
- World loading works.
- Player movement works.
- Blocks can be broken.
- Blocks can be placed.
- Inventory works.
- Crafting works.
- Saving works.
- Loading saved worlds works.
- Audio works.
- Rendering works.
- No JVM is launched.
- No Java runtime is required.
- No original Java game process is launched.

Compare the Rust implementation against the 26.3 reference.

Maintain a feature compatibility checklist with these statuses:

- Implemented
- Partially Implemented
- Not Implemented
- Tested
- Failed

Never mark a feature as implemented or tested without evidence.

## 13. Development Rules

- Actually inspect the available files and tools.
- Perform reverse engineering before implementation.
- Build working functionality, not mockups.
- Do not create fake progress indicators.
- Do not create nonfunctional buttons.
- Do not leave critical systems as TODOs.
- Do not claim successful builds without executing them.
- Do not claim compatibility without testing it.
- Do not silently substitute Java execution for Rust execution.
- Do not stop after producing architecture documents.
- Continue through implementation, compilation, and testing.
- Fix errors encountered during development.

If a feature is too large to implement immediately, divide it into functional milestones and continue implementation without falsely claiming completion.

## 14. Final Acceptance Criteria

The final product must be:

**Minecraft: Rust Edition**

Developed by:

**CoCo X Who?**

A native Windows game with:

- A dedicated Minecraft-style launcher.
- A genuine Rust game engine.
- Minecraft Java Edition 26.3 as the behavioral reference.
- No JVM.
- No Java runtime dependency.
- No Java game process.
- A working Windows build script.
- A verifiable feature compatibility report.

The goal is a complete, independently implemented Rust game, not a launcher that merely starts Minecraft Java Edition.

Begin by inspecting the available REA tools and the legally accessible Minecraft 26.3 reference files. Then perform the research, architecture, implementation, and testing stages in sequence.

Do not stop at planning. Begin the actual project.

note: It's really just Minecraft Java Edition version 26.3 vanilla rewritten in the Rust programming language, shipped as CxW Rust System.
Rewriting Minecraft Java in Rust, I hope this works, and implementing it natively into my launcher (CxW Launcher), in this project.