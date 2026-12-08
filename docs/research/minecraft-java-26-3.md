# Minecraft Java Edition 26.3 reference investigation

## Scope

Read-only static inspection of the local 26.3 client JAR and one official LWJGL
Windows OpenGL native library. The JAR was fetched from the URL in the local
version metadata and its SHA-1 matched that metadata before inspection. The
native library was also checked against its metadata SHA-1. This investigation
does not execute the game, bypass authentication, or recover Mojang source code.

## Artifact identity

- Client: `versions/26.3/26.3.jar`, 41,483,720 bytes,
  SHA-1 `e877b6a07acd633fb3bb475002175cec036e7b87`.
- Version metadata declares Java runtime major version 25. `javap` reports
  class-file major 69 for `net.minecraft.client.main.Main`.
- REA inventory reports 101,863 examined records, complete ZIP entry coverage,
  34,228 occurrences, and no integrity contradictions. Evidence:
  `ev_70d0d347eb6a943a7aa06a24d024e06b03d36036777d27af20c8a3dc53f96b5e`.
- Native library: `lwjgl-opengl-3.4.3-natives-windows.jar`, SHA-1
  `8f46f873190aa1d89f0f59818afcf125bd88adde`. Its x86_64 PE member
  `lwjgl_opengl.dll` has SHA-256
  `834013019ef4fc203243a7c1d4e0b8c2c49d134ce156780a6d2af424da49d2f1`.

## Observations

- Java bytecode inspection finds `Main.main`, `Minecraft.run`, and
  `Minecraft.tick`. The `tick` bytecode calls the tick-rate manager and game
  mode, performs picking, and updates the tutorial. These are disassembly
  observations, not recovered original source.
- The JAR contains distinct client, level, chunk, block, item, player, biome,
  and terrain-generation types, including `ClientLevel`, `ChunkAccess`,
  `LevelChunk`, `ChunkGenerator`, `NoiseBasedChunkGenerator`, `RandomState`,
  `BiomeSource`, `Block`, `ItemStack`, and `Player`.
- REA selected Ghidra 12.2 for the x86_64 PE DLL. Its inventory summary reports
  2,729 procedure rows and 2,550 defined string rows. Evidence:
  `ev_38ac38193010cf45e045fba591f4908d5ef2b40b3408b04a54e58aa358f1bd7c`.
- Ghidra finds JNI-named exports such as
  `Java_org_lwjgl_opengl_AMDDebugOutput_nglDebugMessageEnableAMD__IIIJZ`.
  Evidence: `ev_52c05fc261504bd62bb55e2547c5c8928e3ee81d16ee1d6cd8d8a10a42de9731`.
  One analyzed function at `0x180001000` has available pseudocode and value
  flow, one basic block, and no unresolved calls in the returned dossier.
  Evidence: `ev_79cba3b7a94c6aa262f39750e02c13d82bb8f22caddb59d044225853009851a3`.

## Limits and implementation impact

Static class and function inventories do not prove runtime behavior, complete
source coverage, or compatibility. Ghidra analyzed the LWJGL bridge DLL, not the
Java game engine. The exact `JNI_OnLoad` symbol search returned no rows in the
provider inventory; this bounded result does not prove the library has no load
initialization behavior.

The Rust workspace now has an independently authored world/chunk core, player
movement/collision simulation, a native 3D prototype with mining and block
placement, and a versioned save/load format for the seed, edited blocks, player
state, and inventory. Its heightmap, controller, renderer, inventory, crafting,
and save format are prototypes, not ports of 26.3 algorithms. Assets, networking,
audio, authentication, and compatibility remain unimplemented and unverified.
CxW can launch the prototype executable on Windows x64; it must not be described
as a complete rewrite or compatible replacement.

The requirement-by-requirement prototype gap report is in
[`minecraft-rust-rewrite-status.md`](minecraft-rust-rewrite-status.md).

The native application uses Macroquad 0.4.16. A Windows x64 release build
completed successfully with `cargo build --release --locked --package
cxw-rust-edition-engine --bin cxw-minecraft-rust-edition`; the resulting
`cxw-minecraft-rust-edition.exe` is 923,648 bytes with SHA-256
`1b6bfba7c674dc33152e87ef76058a9a93ce44c8fe859ea840dd2f6c733c7341`. The save
round-trip test passed with `cargo test --locked --package
cxw-rust-edition-engine`. No runtime GUI session was run.
