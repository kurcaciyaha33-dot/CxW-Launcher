# Minecraft: Java Edition (Rust Rewrite) status

> Naming (2.23.9.3): the target is Minecraft: Java Edition rewritten in
> Rust and run natively without a JVM. "Rust Edition" in older entries
> below was the working title for the same rewrite; internal identifiers
> (`rust-edition/`, `cxw-minecraft-rust-edition`) are unchanged.

This status maps the implementation to the acceptance criteria in
[`../../prompt-rewrite_java-to-rust.md`](../../prompt-rewrite_java-to-rust.md).
It records the current code and executed commands; it does not claim a complete
Minecraft rewrite or compatibility with Java Edition 26.3.

## Implemented and verified

| Area | Current evidence |
| --- | --- |
| Native game executable | Windows x64 Macroquad executable built with `cargo build --release --locked --package cxw-rust-edition-engine --bin cxw-minecraft-rust-edition`. |
| Launcher UI smoke check | Opened the packaged Windows x64 launcher and visually checked the Java and Java Edition (Rust Rewrite) pages; the sidebar wraps edition labels and both pages place Play below their edition banner. |
| Launcher naming/UI (2.23.9.3) | Sidebar entry is now "Java Edition (Rust Rewrite)", the page header/hero/title say Minecraft: Java Edition (Rust Rewrite), and the page copy describes Java Edition rewritten in Rust with no JVM. Internal identifiers and the `.cxw` save magic are unchanged. Offscreen 1440×900 screenshots of the renamed page (full-width hero, promo overlay card, Play bar) were compared with the previous layout. |
| Renderer — wgpu instead of macroquad (2.23.9.3) | The macroquad/miniquad build exited 101 with `WGL_ARB_pixel_format is required` on Hyper-V/Remote-Display hosts (see the native launch check above). `engine/src/main.rs` was rewritten on wgpu + winit (D3D12 on Windows), keeping the library-crate game logic and save format unchanged. `cargo test --locked`: 2 passed; release build succeeds; the new binary opens its window and stays in the render loop on the same host where the old build panicked. Swapchain screenshots could not be captured from the test session, so in-game frame appearance still needs a normal desktop run to confirm. |
| Native game launch check | Failed on this Windows host before the game window appeared: `WGL_ARB_pixel_format is required` from miniquad. The host exposes Microsoft Hyper-V Video and Microsoft Remote Display adapters; its OpenGL path does not expose the WGL pixel-format extension required by miniquad. The launcher now captures the native process output to `rust-edition.log` and reports nonzero exits. |
| REA/Ghidra startup analysis | Ghidra 12.2 analyzed the Windows x64 prototype (SHA-256 `c532c3018c767971a851ee7f06ff1c6b7b7c7b5b05a1b1acd076a5d964eff1e6`). The WGL initializer enumerates extensions and calls the panic path when `WGL_ARB_pixel_format` is missing. Evidence: `ev_632693de0aa209ef0221f6f528f321c902224012e3135bbe7956387cdee97aa8` (string inventory), `ev_168b9c860de53ba1989259b9722d6f6d7ea14f720d3186066b859c14903d0c4a` (xref), and `ev_bf5582e758765cb9f42a570e7c85559413dd005b425903f2af275d2ef5d5755b` (function decompilation). |
| Native start menu | Lists local `.cxw` saves, loads a selected world, and creates a new numbered save path; `N` creates a world. |
| World core | Deterministic 16×16 chunk storage, signed block coordinates, heightmap terrain, bedrock/stone/dirt/grass, and small generated oak trees. |
| Player | First-person mouse look, WASD movement, jumping, gravity, and axis-stepped voxel collision. |
| Block interaction | Ray-targeted mining and placement, with mined items added to inventory and selected blocks consumed on placement. |
| Inventory | 36 slots, 9-slot hotbar, stack limits, oak-log-to-planks and planks-to-sticks recipes. |
| Local persistence | Versioned `.cxw` save/load for seed, block edits, player state, and inventory; manual F5/Ctrl+S save and 60-second autosave. |
| Save round-trip and world list | `cargo test --locked --package cxw-rust-edition-engine`: both tests passed, covering edited-world round-trip and saved-world listing/name allocation. |
| Reference analysis | Verified client JAR and LWJGL native bridge analysis are documented in [`minecraft-java-26-3.md`](minecraft-java-26-3.md), including hashes and REA evidence IDs. |

## Partial prototype

- Rendering draws colored cubes for a small nearby region; it does not have chunk
  mesh generation, textures, a texture atlas, frustum culling, lighting, water,
  or the Minecraft 26.3 rendering pipeline.
- Terrain uses an original hash heightmap and sparse oak trees. It is not the
  Minecraft biome/noise/structure generator and has no cave or dimension system.
- Crafting is two fixed recipes invoked with a key. There is no crafting-table
  interface, broad recipe registry, smelting, enchanting, or brewing.
- Save files cover multiple local prototype worlds, not Minecraft's level
  format, resource/data packs, or interoperable worlds.
- The world menu uses automatic numbered names. It has no rename/delete flow,
  game-mode selector, multiplayer, settings, or quit action.
- The CxW launcher can bundle and launch the Windows x64 game executable. The
  launcher remains the existing Python application; the game itself is native
  Rust and does not launch a JVM or Minecraft Java process.

## Not implemented

- World rename/delete, survival/creative/hardcore modes, mobs, animals,
  entities, tools, armor, chests, or the full block/item catalogue.
- Biomes, structures, Nether/End, redstone, weather, day/night, particles,
  audio/music, commands, chat, or a Java Edition multiplayer protocol.
- Authentication, multiplayer servers, resource packs, data packs, shader
  packs, graphics settings, fullscreen controls, or a repair/download installer
  for independently distributed Rust game builds.
- Android, Linux, or macOS game builds. Current Rust game packaging targets
  Windows x64 only; the Android launcher UI does not contain a Rust engine build.
- Full behavioral validation against Minecraft Java Edition 26.3. The reference
  work is static inspection, not an end-to-end compatibility test.

The current executable is a playable engine milestone, not the final acceptance
state in the rewrite prompt. Each later milestone should update this matrix only
after the corresponding implementation and verification exist.
