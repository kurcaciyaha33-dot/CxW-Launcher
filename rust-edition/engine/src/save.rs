use std::fs::{self, File};
use std::io::{self, BufReader, BufWriter, Read, Write};
use std::path::{Path, PathBuf};

use crate::{
    BlockId, BlockPos, HOTBAR_SLOTS, INVENTORY_SLOTS, Inventory, ItemId, ItemStack, MAX_STACK,
    Player, Vec3, WORLD_MAX_Y_EXCLUSIVE, WORLD_MIN_Y, World,
};

const MAGIC: &[u8; 8] = b"CXWRSAVE";
const SAVE_VERSION: u32 = 1;
const MAX_SAVED_BLOCK_EDITS: u32 = 2_000_000;

/// A versioned, native save for the clean-room Rust-rewrite world.
#[derive(Debug)]
pub struct GameSave {
    seed: u64,
    player: Player,
    yaw: f32,
    pitch: f32,
    inventory: Inventory,
    edits: Vec<(BlockPos, BlockId)>,
}

impl GameSave {
    pub fn capture(
        world: &World,
        player: &Player,
        inventory: &Inventory,
        yaw: f32,
        pitch: f32,
    ) -> Self {
        let mut edits: Vec<_> = world.modified_blocks().collect();
        edits.sort_unstable_by_key(|(position, _)| (position.x, position.y, position.z));
        Self {
            seed: world.seed(),
            player: *player,
            yaw,
            pitch,
            inventory: inventory.clone(),
            edits,
        }
    }

    pub fn restore(self) -> (World, Player, Inventory, f32, f32) {
        let mut world = World::new(self.seed);
        for (position, block) in self.edits {
            let _ = world.set_block(position, block);
        }
        (world, self.player, self.inventory, self.yaw, self.pitch)
    }

    pub fn load(path: impl AsRef<Path>) -> io::Result<Self> {
        let file = File::open(path)?;
        let mut input = BufReader::new(file);
        let mut magic = [0_u8; 8];
        input.read_exact(&mut magic)?;
        if &magic != MAGIC {
            return Err(invalid_data(
                "file is not a CxW Java Edition (Rust Rewrite) save",
            ));
        }
        if read_u32(&mut input)? != SAVE_VERSION {
            return Err(invalid_data("unsupported save version"));
        }

        let seed = read_u64(&mut input)?;
        let position = read_vec3(&mut input)?;
        let velocity = read_vec3(&mut input)?;
        let on_ground = match read_u8(&mut input)? {
            0 => false,
            1 => true,
            _ => return Err(invalid_data("invalid player ground state")),
        };
        let yaw = read_f32(&mut input)?;
        let pitch = read_f32(&mut input)?;
        if !yaw.is_finite() || !pitch.is_finite() {
            return Err(invalid_data("invalid player view state"));
        }

        let selected_hotbar = read_u8(&mut input)? as usize;
        if selected_hotbar >= HOTBAR_SLOTS {
            return Err(invalid_data("invalid selected hotbar slot"));
        }
        let mut slots = [None; INVENTORY_SLOTS];
        for slot in &mut slots {
            let code = read_u8(&mut input)?;
            let count = read_u8(&mut input)?;
            if code == u8::MAX {
                if count != 0 {
                    return Err(invalid_data("empty inventory slot has a nonzero count"));
                }
                continue;
            }
            let item = ItemId::from_save_code(code)
                .ok_or_else(|| invalid_data("unknown item in inventory"))?;
            if count == 0 || count > MAX_STACK {
                return Err(invalid_data("invalid inventory stack size"));
            }
            *slot = Some(ItemStack { item, count });
        }
        let inventory = Inventory::from_saved_slots(selected_hotbar, slots)
            .ok_or_else(|| invalid_data("invalid inventory data"))?;

        let edit_count = read_u32(&mut input)?;
        if edit_count > MAX_SAVED_BLOCK_EDITS {
            return Err(invalid_data("save contains too many edited blocks"));
        }
        let mut edits = Vec::with_capacity(edit_count as usize);
        for _ in 0..edit_count {
            let position = BlockPos {
                x: read_i32(&mut input)?,
                y: read_i32(&mut input)?,
                z: read_i32(&mut input)?,
            };
            if !(WORLD_MIN_Y..WORLD_MAX_Y_EXCLUSIVE).contains(&position.y) {
                return Err(invalid_data("edited block is outside the world height"));
            }
            let block = BlockId::from_save_code(read_u8(&mut input)?)
                .ok_or_else(|| invalid_data("unknown block in world edit"))?;
            edits.push((position, block));
        }

        let mut trailing = [0_u8; 1];
        if input.read(&mut trailing)? != 0 {
            return Err(invalid_data("unexpected trailing data in save"));
        }

        Ok(Self {
            seed,
            player: Player {
                position,
                velocity,
                on_ground,
            },
            yaw,
            pitch,
            inventory,
            edits,
        })
    }

    pub fn write(&self, path: impl AsRef<Path>) -> io::Result<()> {
        let path = path.as_ref();
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let temporary = path.with_extension("cxw.tmp");
        {
            let file = File::create(&temporary)?;
            let mut output = BufWriter::new(file);
            output.write_all(MAGIC)?;
            write_u32(&mut output, SAVE_VERSION)?;
            write_u64(&mut output, self.seed)?;
            write_vec3(&mut output, self.player.position)?;
            write_vec3(&mut output, self.player.velocity)?;
            write_u8(&mut output, u8::from(self.player.on_ground))?;
            write_f32(&mut output, self.yaw)?;
            write_f32(&mut output, self.pitch)?;
            write_u8(&mut output, self.inventory.selected_hotbar() as u8)?;
            for slot in self.inventory.saved_slots() {
                if let Some(stack) = slot {
                    write_u8(&mut output, stack.item.save_code())?;
                    write_u8(&mut output, stack.count)?;
                } else {
                    write_u8(&mut output, u8::MAX)?;
                    write_u8(&mut output, 0)?;
                }
            }
            write_u32(&mut output, self.edits.len() as u32)?;
            for (position, block) in &self.edits {
                write_i32(&mut output, position.x)?;
                write_i32(&mut output, position.y)?;
                write_i32(&mut output, position.z)?;
                write_u8(&mut output, block.save_code())?;
            }
            output.flush()?;
            output.get_ref().sync_all()?;
        }
        match fs::rename(&temporary, path) {
            Ok(()) => Ok(()),
            Err(first_error) if path.exists() => {
                fs::remove_file(path)?;
                fs::rename(&temporary, path).map_err(|_| first_error)
            }
            Err(error) => Err(error),
        }
    }
}

pub fn default_save_directory() -> PathBuf {
    let data_root = if let Some(appdata) = std::env::var_os("APPDATA") {
        PathBuf::from(appdata)
    } else if let Some(xdg_data_home) = std::env::var_os("XDG_DATA_HOME") {
        PathBuf::from(xdg_data_home)
    } else if let Some(home) = std::env::var_os("HOME") {
        PathBuf::from(home).join(".local").join("share")
    } else {
        PathBuf::from(".")
    };
    data_root.join(".minecraft-rust-edition").join("saves")
}

pub fn default_save_path() -> PathBuf {
    default_save_directory().join("world.cxw")
}

pub fn list_saved_worlds() -> io::Result<Vec<PathBuf>> {
    list_saved_worlds_in(&default_save_directory())
}

pub fn create_new_world_save_path() -> io::Result<PathBuf> {
    create_new_world_save_path_in(&default_save_directory())
}

fn list_saved_worlds_in(directory: &Path) -> io::Result<Vec<PathBuf>> {
    let entries = match fs::read_dir(directory) {
        Ok(entries) => entries,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => return Err(error),
    };

    let mut worlds = Vec::new();
    for entry in entries {
        let path = entry?.path();
        if path.is_file()
            && path
                .extension()
                .and_then(|extension| extension.to_str())
                .map(|extension| extension.eq_ignore_ascii_case("cxw"))
                .unwrap_or(false)
        {
            worlds.push(path);
        }
    }
    worlds.sort_by(|left, right| {
        let left_modified = fs::metadata(left)
            .and_then(|metadata| metadata.modified())
            .ok();
        let right_modified = fs::metadata(right)
            .and_then(|metadata| metadata.modified())
            .ok();
        right_modified.cmp(&left_modified)
    });
    Ok(worlds)
}

fn create_new_world_save_path_in(directory: &Path) -> io::Result<PathBuf> {
    fs::create_dir_all(directory)?;
    for index in 1_u64.. {
        let path = directory.join(format!("World {index}.cxw"));
        if !path.exists() {
            return Ok(path);
        }
    }
    Err(io::Error::new(
        io::ErrorKind::AlreadyExists,
        "no world save names are available",
    ))
}

fn invalid_data(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

fn read_u8(input: &mut impl Read) -> io::Result<u8> {
    let mut bytes = [0_u8; 1];
    input.read_exact(&mut bytes)?;
    Ok(bytes[0])
}

fn read_u32(input: &mut impl Read) -> io::Result<u32> {
    let mut bytes = [0_u8; 4];
    input.read_exact(&mut bytes)?;
    Ok(u32::from_le_bytes(bytes))
}

fn read_i32(input: &mut impl Read) -> io::Result<i32> {
    let mut bytes = [0_u8; 4];
    input.read_exact(&mut bytes)?;
    Ok(i32::from_le_bytes(bytes))
}

fn read_u64(input: &mut impl Read) -> io::Result<u64> {
    let mut bytes = [0_u8; 8];
    input.read_exact(&mut bytes)?;
    Ok(u64::from_le_bytes(bytes))
}

fn read_f32(input: &mut impl Read) -> io::Result<f32> {
    let mut bytes = [0_u8; 4];
    input.read_exact(&mut bytes)?;
    let value = f32::from_le_bytes(bytes);
    if value.is_finite() {
        Ok(value)
    } else {
        Err(invalid_data("non-finite number in player state"))
    }
}

fn read_vec3(input: &mut impl Read) -> io::Result<Vec3> {
    Ok(Vec3::new(
        read_f32(input)?,
        read_f32(input)?,
        read_f32(input)?,
    ))
}

fn write_u8(output: &mut impl Write, value: u8) -> io::Result<()> {
    output.write_all(&[value])
}

fn write_u32(output: &mut impl Write, value: u32) -> io::Result<()> {
    output.write_all(&value.to_le_bytes())
}

fn write_i32(output: &mut impl Write, value: i32) -> io::Result<()> {
    output.write_all(&value.to_le_bytes())
}

fn write_u64(output: &mut impl Write, value: u64) -> io::Result<()> {
    output.write_all(&value.to_le_bytes())
}

fn write_f32(output: &mut impl Write, value: f32) -> io::Result<()> {
    if !value.is_finite() {
        return Err(invalid_data("cannot save non-finite player state"));
    }
    output.write_all(&value.to_le_bytes())
}

fn write_vec3(output: &mut impl Write, value: Vec3) -> io::Result<()> {
    write_f32(output, value.x)?;
    write_f32(output, value.y)?;
    write_f32(output, value.z)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn world_list_includes_legacy_saves_and_allocates_distinct_names() {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("system clock is after the epoch")
            .as_nanos();
        let directory =
            std::env::temp_dir().join(format!("cxw-save-list-{}-{unique}", std::process::id()));
        fs::create_dir_all(&directory).expect("temporary save folder should be created");
        fs::write(directory.join("world.cxw"), b"legacy").expect("legacy save fixture is created");
        fs::write(directory.join("World 1.cxw"), b"named").expect("named save fixture is created");
        fs::write(directory.join("notes.txt"), b"ignored").expect("non-save fixture is created");

        let worlds = list_saved_worlds_in(&directory).expect("world list should load");
        assert_eq!(worlds.len(), 2);
        assert!(worlds.iter().any(|path| path.ends_with("world.cxw")));
        assert!(worlds.iter().any(|path| path.ends_with("World 1.cxw")));
        assert_eq!(
            create_new_world_save_path_in(&directory).expect("next world path should be available"),
            directory.join("World 2.cxw")
        );

        fs::remove_dir_all(directory).expect("temporary save folder should be removed");
    }

    #[test]
    fn save_round_trip_preserves_edited_world_and_player_state() {
        let path = std::env::temp_dir().join(format!(
            "cxw-rust-save-{}-{}.cxw",
            std::process::id(),
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .expect("system clock is after the epoch")
                .as_nanos()
        ));
        let mut world = World::new(0x5eed);
        world
            .set_block(
                BlockPos {
                    x: 18,
                    y: 72,
                    z: -4,
                },
                BlockId::OakPlanks,
            )
            .expect("block is within world height");
        let mut player = Player::new(Vec3::new(18.5, 73.0, -3.5));
        player.velocity = Vec3::new(1.0, 0.5, -2.0);
        player.on_ground = true;
        let mut inventory = Inventory::new();
        inventory.add(ItemId::OakLog, 3);
        inventory.select_hotbar(0);
        let saved = GameSave::capture(&world, &player, &inventory, 1.25, -0.3);

        saved.write(&path).expect("save should be written");
        let loaded = GameSave::load(&path).expect("save should load");
        let (mut world, player, inventory, yaw, pitch) = loaded.restore();

        assert_eq!(world.seed(), 0x5eed);
        assert_eq!(
            world.get_block(BlockPos {
                x: 18,
                y: 72,
                z: -4
            }),
            Some(BlockId::OakPlanks)
        );
        assert_eq!(player.position, Vec3::new(18.5, 73.0, -3.5));
        assert_eq!(player.velocity, Vec3::new(1.0, 0.5, -2.0));
        assert!(player.on_ground);
        assert_eq!(inventory.count_item(ItemId::OakLog), 3);
        assert_eq!(inventory.selected_hotbar(), 0);
        assert_eq!(yaw, 1.25);
        assert_eq!(pitch, -0.3);

        fs::remove_file(path).expect("temporary save should be removed");
    }
}
