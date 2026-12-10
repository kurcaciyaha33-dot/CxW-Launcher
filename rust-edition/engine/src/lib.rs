#![forbid(unsafe_code)]

//! The first clean-room engine milestone for CxW's Rust rewrite of
//! Minecraft: Java Edition — a native build that runs without a JVM.
//!
//! This crate provides a deterministic voxel world core. Its terrain algorithm
//! is an original prototype and does not claim compatibility with Minecraft
//! Java Edition 26.3.

use std::collections::HashMap;
use std::error::Error;
use std::fmt;

mod inventory;
mod physics;
mod save;

pub use inventory::{HOTBAR_SLOTS, INVENTORY_SLOTS, Inventory, ItemId, ItemStack, MAX_STACK};
pub use physics::{Player, PlayerInput, Vec3};
pub use save::{
    GameSave, create_new_world_save_path, default_save_directory, default_save_path,
    list_saved_worlds,
};

pub const CHUNK_WIDTH: i32 = 16;
pub const WORLD_MIN_Y: i32 = -64;
pub const WORLD_MAX_Y_EXCLUSIVE: i32 = 320;
pub const CHUNK_HEIGHT: usize = (WORLD_MAX_Y_EXCLUSIVE - WORLD_MIN_Y) as usize;
const CHUNK_VOLUME: usize = (CHUNK_WIDTH as usize) * CHUNK_HEIGHT * (CHUNK_WIDTH as usize);

#[repr(u8)]
#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub enum BlockId {
    Air = 0,
    Bedrock = 1,
    Stone = 2,
    Dirt = 3,
    Grass = 4,
    OakLog = 5,
    Leaves = 6,
    OakPlanks = 7,
}

impl BlockId {
    pub fn is_solid(self) -> bool {
        !matches!(self, Self::Air)
    }

    pub fn item(self) -> Option<ItemId> {
        ItemId::from_block(self)
    }

    pub(crate) fn save_code(self) -> u8 {
        self as u8
    }

    pub(crate) fn from_save_code(code: u8) -> Option<Self> {
        Some(match code {
            0 => Self::Air,
            1 => Self::Bedrock,
            2 => Self::Stone,
            3 => Self::Dirt,
            4 => Self::Grass,
            5 => Self::OakLog,
            6 => Self::Leaves,
            7 => Self::OakPlanks,
            _ => return None,
        })
    }
}

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub struct BlockPos {
    pub x: i32,
    pub y: i32,
    pub z: i32,
}

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub struct ChunkPos {
    pub x: i32,
    pub z: i32,
}

impl ChunkPos {
    pub fn from_block(x: i32, z: i32) -> (Self, u8, u8) {
        let local_x = x.rem_euclid(CHUNK_WIDTH) as u8;
        let local_z = z.rem_euclid(CHUNK_WIDTH) as u8;
        (
            Self {
                x: x.div_euclid(CHUNK_WIDTH),
                z: z.div_euclid(CHUNK_WIDTH),
            },
            local_x,
            local_z,
        )
    }
}

#[derive(Clone, Debug)]
pub struct Chunk {
    position: ChunkPos,
    blocks: Vec<BlockId>,
}

impl Chunk {
    pub fn generate(seed: u64, position: ChunkPos) -> Self {
        let mut chunk = Self {
            position,
            blocks: vec![BlockId::Air; CHUNK_VOLUME],
        };

        let origin_x = position.x * CHUNK_WIDTH;
        let origin_z = position.z * CHUNK_WIDTH;
        for local_z in 0..CHUNK_WIDTH {
            for local_x in 0..CHUNK_WIDTH {
                let world_x = origin_x + local_x;
                let world_z = origin_z + local_z;
                let surface = terrain_height(seed, world_x, world_z);

                for y in WORLD_MIN_Y..=surface {
                    let block = if y == WORLD_MIN_Y {
                        BlockId::Bedrock
                    } else if y == surface {
                        BlockId::Grass
                    } else if y >= surface - 3 {
                        BlockId::Dirt
                    } else {
                        BlockId::Stone
                    };
                    let _ = chunk.set_local(local_x as u8, y, local_z as u8, block);
                }
            }
        }

        let mut trees = Vec::new();
        for tree_z in origin_z - 2..origin_z + CHUNK_WIDTH + 2 {
            for tree_x in origin_x - 2..origin_x + CHUNK_WIDTH + 2 {
                if tree_position(seed, tree_x, tree_z) {
                    trees.push((tree_x, tree_z, terrain_height(seed, tree_x, tree_z)));
                }
            }
        }

        for &(tree_x, tree_z, base_y) in &trees {
            for canopy_y in base_y + 3..=base_y + 5 {
                let radius = if canopy_y == base_y + 5 { 1 } else { 2 };
                for dz in -radius..=radius {
                    for dx in -radius..=radius {
                        if dx * dx + dz * dz > radius * radius + 1 {
                            continue;
                        }
                        let x = tree_x + dx;
                        let z = tree_z + dz;
                        if canopy_y <= terrain_height(seed, x, z) {
                            continue;
                        }
                        let (owner, local_x, local_z) = ChunkPos::from_block(x, z);
                        if owner == position {
                            let _ = chunk.set_local(local_x, canopy_y, local_z, BlockId::Leaves);
                        }
                    }
                }
            }
        }

        for &(tree_x, tree_z, base_y) in &trees {
            let (owner, local_x, local_z) = ChunkPos::from_block(tree_x, tree_z);
            if owner == position {
                for y in base_y + 1..=base_y + 4 {
                    let _ = chunk.set_local(local_x, y, local_z, BlockId::OakLog);
                }
            }
        }

        chunk
    }

    pub fn position(&self) -> ChunkPos {
        self.position
    }

    pub fn get_local(&self, x: u8, y: i32, z: u8) -> Option<BlockId> {
        let index = block_index(x, y, z)?;
        self.blocks.get(index).copied()
    }

    pub fn set_local(&mut self, x: u8, y: i32, z: u8, block: BlockId) -> Option<BlockId> {
        let index = block_index(x, y, z)?;
        let slot = self.blocks.get_mut(index)?;
        Some(std::mem::replace(slot, block))
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct WorldBoundsError {
    pub y: i32,
}

impl fmt::Display for WorldBoundsError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            formatter,
            "block y={} is outside the prototype world range {}..{}",
            self.y, WORLD_MIN_Y, WORLD_MAX_Y_EXCLUSIVE
        )
    }
}

impl Error for WorldBoundsError {}

#[derive(Debug)]
pub struct World {
    seed: u64,
    chunks: HashMap<ChunkPos, Chunk>,
    edits: HashMap<BlockPos, BlockId>,
}

impl World {
    pub fn new(seed: u64) -> Self {
        Self {
            seed,
            chunks: HashMap::new(),
            edits: HashMap::new(),
        }
    }

    pub fn seed(&self) -> u64 {
        self.seed
    }

    pub fn loaded_chunk_count(&self) -> usize {
        self.chunks.len()
    }

    pub fn modified_blocks(&self) -> impl Iterator<Item = (BlockPos, BlockId)> + '_ {
        self.edits
            .iter()
            .map(|(position, block)| (*position, *block))
    }

    pub fn chunk(&mut self, position: ChunkPos) -> &mut Chunk {
        let seed = self.seed;
        self.chunks
            .entry(position)
            .or_insert_with(|| Chunk::generate(seed, position))
    }

    pub fn get_block(&mut self, position: BlockPos) -> Option<BlockId> {
        if !valid_y(position.y) {
            return None;
        }
        let (chunk_pos, local_x, local_z) = ChunkPos::from_block(position.x, position.z);
        self.chunk(chunk_pos)
            .get_local(local_x, position.y, local_z)
    }

    pub fn set_block(
        &mut self,
        position: BlockPos,
        block: BlockId,
    ) -> Result<BlockId, WorldBoundsError> {
        if !valid_y(position.y) {
            return Err(WorldBoundsError { y: position.y });
        }
        let (chunk_pos, local_x, local_z) = ChunkPos::from_block(position.x, position.z);
        let previous = self
            .chunk(chunk_pos)
            .set_local(local_x, position.y, local_z, block)
            .expect("validated world coordinates map to a chunk block");
        self.edits.insert(position, block);
        Ok(previous)
    }
}

pub fn terrain_height(seed: u64, x: i32, z: i32) -> i32 {
    let hash = coordinate_hash(seed, x, z);
    64 + (hash % 9) as i32 - 4
}

pub fn tree_position(seed: u64, x: i32, z: i32) -> bool {
    coordinate_hash(seed ^ 0x0A11_CE00_5EED_0001, x, z) % 97 == 0
}

fn coordinate_hash(seed: u64, x: i32, z: i32) -> u64 {
    let mut value = seed
        ^ (x as u32 as u64).wrapping_mul(0x9E37_79B1_85EB_CA87)
        ^ (z as u32 as u64).wrapping_mul(0xC2B2_AE3D_27D4_EB4F);
    value ^= value >> 30;
    value = value.wrapping_mul(0xBF58_476D_1CE4_E5B9);
    value ^= value >> 27;
    value = value.wrapping_mul(0x94D0_49BB_1331_11EB);
    value ^ (value >> 31)
}

fn valid_y(y: i32) -> bool {
    (WORLD_MIN_Y..WORLD_MAX_Y_EXCLUSIVE).contains(&y)
}

fn block_index(x: u8, y: i32, z: u8) -> Option<usize> {
    if x as i32 >= CHUNK_WIDTH || z as i32 >= CHUNK_WIDTH || !valid_y(y) {
        return None;
    }
    let local_y = (y - WORLD_MIN_Y) as usize;
    Some((local_y * CHUNK_WIDTH as usize + z as usize) * CHUNK_WIDTH as usize + x as usize)
}
