# Minecraft: Java Edition (Rust Rewrite) — engine workspace

This workspace begins the clean-room rewrite of Minecraft: Java Edition in
Rust requested for CxW Launcher: Java Edition as one native program, with
no JVM and no Java runtime at run time. Its current functional core includes deterministic voxel chunks,
block lookup and edits, negative-coordinate mapping, an original heightmap
generator, player movement/collision, and a native 3D window with mining and
block placement. A small native start screen offers Continue and Start
Singleplayer. `..\\build_rust_edition.bat` builds the Windows executable;
Cargo builds the native executable on Windows, Linux, and macOS.

It is a small playable prototype, not a complete Minecraft clone, and does not
claim Java Edition 26.3 compatibility. It has stackable inventory slots,
mining drops, placement consumption, simple log/plank crafting, and a native
versioned save that stores the seed, edited blocks, player state, and inventory.
Its native start menu lists local world saves, loads a selected world, and
creates a new numbered world file without replacing existing saves. It is a
small original voxel game and is not compatible with Minecraft Java Edition
26.3, Minecraft worlds, or Java multiplayer.
Resource loading, networking, audio, authentication, and most original gameplay
remain unimplemented. Do not represent the prototype as a complete rewrite.

The reference investigation and its evidence identifiers are in
[`../docs/research/minecraft-java-26-3.md`](../docs/research/minecraft-java-26-3.md).
No proprietary Java classes or game assets are copied into this workspace.

## Build and controls

Build with `cargo build --locked --release --package cxw-rust-edition-engine
--bin cxw-minecraft-rust-edition`, or run `..\\build_rust_edition.bat` on
Windows. The executable is written to `target/release/` and CxW Launcher checks
that location in a source checkout. Desktop packages place the corresponding
native binary beside the launcher on Windows x64, Linux amd64/ARM64, and macOS
Intel/Apple Silicon. Windows ARM64 and Android do not bundle this game.

- `W`, `A`, `S`, `D`: move
- Mouse: look around
- `Space`: jump
- Left mouse button: mine the targeted block
- Right mouse button: place the selected block
- `1`–`9`: select a hotbar slot
- `E`: open or close inventory
- `C` while inventory is open: craft one recipe
- `F5` or `Ctrl+S`: save the world
- Autosave: every 60 seconds to `%APPDATA%\\.minecraft-rust-edition\\saves\\world.cxw` on Windows
- `Tab`: release or capture the mouse cursor
- Main menu: click a saved world to load it; `N` creates a new numbered world.

The windowed renderer uses [wgpu](https://wgpu.rs/) (Direct3D 12 on
Windows, Metal on macOS, Vulkan/OpenGL on Linux) with `winit` for the
window/input and `fontdue` text. It replaced Macroquad/miniquad in
2.23.9.3: miniquad's OpenGL/WGL path panicked with
`WGL_ARB_pixel_format is required` on machines whose display adapter
does not expose that extension (for example Microsoft Hyper-V Video /
Remote Display Adapter), so the game exited with code 101 before a
window ever appeared. The same world/player/inventory/save logic in
the library crate is unchanged.
