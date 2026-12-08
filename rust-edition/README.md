# Minecraft: Rust Edition engine workspace

This workspace begins the clean-room native Rust rewrite requested for CxW
Launcher. Its current functional core includes deterministic voxel chunks,
block lookup and edits, negative-coordinate mapping, an original heightmap
generator, player movement/collision, and a native 3D window with mining and
block placement. A small native start screen offers Continue and Start
Singleplayer. `..\\build_rust_edition.bat` builds the Windows executable.

It is a small playable prototype, not a complete Minecraft clone, and does not
claim Java Edition 26.3 compatibility. It has stackable inventory slots,
mining drops, placement consumption, simple log/plank crafting, and a native
versioned save that stores the seed, edited blocks, player state, and inventory.
Its native start menu lists local world saves, loads a selected world, and
creates a new numbered world file without replacing existing saves.
Resource loading, networking, audio, authentication, and most original gameplay
remain unimplemented. Do not represent the prototype as a complete rewrite.

The reference investigation and its evidence identifiers are in
[`../docs/research/minecraft-java-26-3.md`](../docs/research/minecraft-java-26-3.md).
No proprietary Java classes or game assets are copied into this workspace.

## Build and controls

Build with `cargo build --locked --release --package cxw-rust-edition-engine
--bin cxw-minecraft-rust-edition`, or run `..\\build_rust_edition.bat` on
Windows. The executable is written to `target/release/` and CxW Launcher checks
that location in a source checkout; Windows x64 packaging places it beside the
launcher executable.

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

The windowed 3D renderer uses Macroquad 0.4.16. Its native cube drawing and
`Camera3D` interfaces are documented in the [Macroquad API](https://docs.rs/macroquad/0.4.16/macroquad/).
