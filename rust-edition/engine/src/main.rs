use std::collections::HashMap;
use std::path::Path;

use cxw_rust_edition_engine::{
    BlockId, BlockPos, GameSave, HOTBAR_SLOTS, INVENTORY_SLOTS, Inventory, ItemId, Player,
    PlayerInput, Vec3 as EngineVec3, WORLD_MAX_Y_EXCLUSIVE, WORLD_MIN_Y, World,
    create_new_world_save_path, list_saved_worlds, terrain_height,
};
use macroquad::prelude::*;

const VIEW_RADIUS: i32 = 18;
const REACH: f32 = 5.0;
const RAY_STEP: f32 = 0.05;

type SurfaceMap = HashMap<(i32, i32), (i32, BlockId)>;

fn window_conf() -> Conf {
    Conf {
        window_title: "Minecraft: Rust Edition — CoCo X Who?".to_owned(),
        window_width: 1280,
        window_height: 720,
        high_dpi: true,
        window_resizable: true,
        ..Default::default()
    }
}

#[macroquad::main(window_conf)]
async fn main() {
    let initial_seed = 0x4358_5752_5553_5401;
    let (mut saved_worlds, mut menu_message) = match list_saved_worlds() {
        Ok(worlds) => (worlds, None),
        Err(error) => (
            Vec::new(),
            Some(format!("Could not read saved worlds: {error}")),
        ),
    };
    let mut world_scroll = 0_usize;
    let mut selected_path = None;
    let mut selected_save = None;

    loop {
        let center_x = screen_width() * 0.5;
        clear_background(Color::from_rgba(18, 18, 18, 255));
        draw_rectangle(
            0.0,
            0.0,
            screen_width(),
            screen_height() * 0.56,
            Color::from_rgba(35, 35, 35, 255),
        );
        draw_text(
            "MINECRAFT",
            center_x - 170.0,
            145.0,
            58.0,
            Color::from_rgba(255, 255, 255, 255),
        );
        draw_text(
            "RUST EDITION",
            center_x - 102.0,
            183.0,
            25.0,
            Color::from_rgba(176, 222, 153, 255),
        );
        draw_text(
            "Singleplayer · CoCo X Who?",
            center_x - 178.0,
            218.0,
            17.0,
            Color::from_rgba(190, 190, 190, 255),
        );
        draw_text(
            &format!("SAVED WORLDS · {}", saved_worlds.len()),
            center_x - 250.0,
            254.0,
            15.0,
            Color::from_rgba(190, 190, 190, 255),
        );

        let list_top = 270.0;
        let create_y = screen_height() - 112.0;
        let row_step = 58.0;
        let visible_count = ((create_y - list_top - 12.0) / row_step).floor().max(1.0) as usize;
        let max_scroll = saved_worlds.len().saturating_sub(visible_count);
        let (_, wheel_y) = mouse_wheel();
        if wheel_y < 0.0 || is_key_pressed(KeyCode::Down) {
            world_scroll = world_scroll.saturating_add(1).min(max_scroll);
        } else if wheel_y > 0.0 || is_key_pressed(KeyCode::Up) {
            world_scroll = world_scroll.saturating_sub(1);
        }

        let button_width = (screen_width() - 64.0).min(520.0).max(280.0);
        let mut load_requested = false;
        let mut invalid_world = None;
        for (index, path) in saved_worlds
            .iter()
            .enumerate()
            .skip(world_scroll)
            .take(visible_count)
        {
            let y = list_top + (index - world_scroll) as f32 * row_step;
            let label = save_display_name(path);
            if draw_menu_button(&label, center_x, y, button_width, 48.0) {
                match GameSave::load(path) {
                    Ok(save) => {
                        selected_path = Some(path.clone());
                        selected_save = Some(save);
                        load_requested = true;
                    }
                    Err(error) => {
                        menu_message = Some(format!("Could not load {label}: {error}"));
                        invalid_world = Some(path.clone());
                    }
                }
                break;
            }
        }
        if let Some(invalid_world) = invalid_world {
            saved_worlds.retain(|world| world != &invalid_world);
        }
        if load_requested {
            break;
        }

        if saved_worlds.is_empty() {
            draw_text(
                "No saved worlds yet. Create one to begin.",
                center_x - 190.0,
                list_top + 30.0,
                16.0,
                Color::from_rgba(160, 160, 160, 255),
            );
        } else if saved_worlds.len() > visible_count {
            draw_text(
                "Scroll or use Up / Down to browse saved worlds",
                center_x - 190.0,
                create_y - 18.0,
                13.0,
                Color::from_rgba(160, 160, 160, 255),
            );
        }

        if draw_menu_button("CREATE NEW WORLD", center_x, create_y, button_width, 52.0)
            || is_key_pressed(KeyCode::N)
        {
            match create_new_world_save_path() {
                Ok(path) => {
                    selected_path = Some(path);
                    break;
                }
                Err(error) => menu_message = Some(format!("Could not create a world: {error}")),
            }
        }
        if let Some(message) = menu_message.as_deref() {
            draw_text(
                message,
                24.0,
                screen_height() - 62.0,
                14.0,
                Color::from_rgba(230, 150, 120, 255),
            );
        }
        draw_text(
            "Click a world to load · N creates a new world",
            center_x - 190.0,
            screen_height() - 36.0,
            14.0,
            Color::from_rgba(160, 160, 160, 255),
        );
        next_frame().await;
    }

    let save_path = selected_path.expect("the world menu exits only after a selection");
    let (mut world, mut player, mut inventory, mut yaw, mut pitch, mut status_message) =
        if let Some(save) = selected_save {
            let (world, player, inventory, yaw, pitch) = save.restore();
            (
                world,
                player,
                inventory,
                yaw,
                pitch,
                format!("World loaded · {}", save_display_name(&save_path)),
            )
        } else {
            let time_seed = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos() as u64)
                .unwrap_or(0);
            let seed = initial_seed ^ time_seed;
            let spawn_y = terrain_height(seed, 0, 0) as f32 + 1.05;
            let status = format!(
                "New world · {} · press F5 or Ctrl+S to save",
                save_display_name(&save_path)
            );
            (
                World::new(seed),
                Player::new(EngineVec3::new(0.5, spawn_y, 0.5)),
                Inventory::new(),
                0.0_f32,
                -0.12_f32,
                status,
            )
        };
    let seed = world.seed();
    let mut surfaces = SurfaceMap::new();
    let mut cursor_locked = true;
    let mut inventory_open = false;
    let mut autosave_elapsed = 0.0_f32;

    set_cursor_grab(cursor_locked);
    show_mouse(!cursor_locked);

    loop {
        let dt = get_frame_time();
        autosave_elapsed += dt;
        let save_requested = is_key_pressed(KeyCode::F5)
            || ((is_key_down(KeyCode::LeftControl) || is_key_down(KeyCode::RightControl))
                && is_key_pressed(KeyCode::S));
        if is_key_pressed(KeyCode::E) {
            inventory_open = !inventory_open;
            cursor_locked = !inventory_open;
            set_cursor_grab(cursor_locked);
            show_mouse(!cursor_locked);
        }
        if !inventory_open && is_key_pressed(KeyCode::Tab) {
            cursor_locked = !cursor_locked;
            set_cursor_grab(cursor_locked);
            show_mouse(!cursor_locked);
        }

        if !inventory_open {
            for (index, key) in [
                KeyCode::Key1,
                KeyCode::Key2,
                KeyCode::Key3,
                KeyCode::Key4,
                KeyCode::Key5,
                KeyCode::Key6,
                KeyCode::Key7,
                KeyCode::Key8,
                KeyCode::Key9,
            ]
            .into_iter()
            .enumerate()
            {
                if is_key_pressed(key) {
                    inventory.select_hotbar(index);
                }
            }
        } else if is_key_pressed(KeyCode::C) {
            status_message = match inventory.craft_once() {
                Some(stack) => format!("Crafted {} {}", stack.count, stack.item.display_name()),
                None => "Need an Oak Log or two Oak Planks to craft".to_owned(),
            };
        }

        if cursor_locked && !inventory_open {
            let mouse_delta = mouse_delta_position();
            yaw -= mouse_delta.x * 5.0;
            pitch = (pitch + mouse_delta.y * 4.0).clamp(-1.45, 1.45);
        }

        let mut forward_input = 0.0;
        let mut strafe_input = 0.0;
        if !inventory_open && is_key_down(KeyCode::W) {
            forward_input += 1.0;
        }
        if !inventory_open && is_key_down(KeyCode::S) {
            forward_input -= 1.0;
        }
        if !inventory_open && is_key_down(KeyCode::D) {
            strafe_input += 1.0;
        }
        if !inventory_open && is_key_down(KeyCode::A) {
            strafe_input -= 1.0;
        }

        let forward_x = yaw.sin();
        let forward_z = -yaw.cos();
        let right_x = yaw.cos();
        let right_z = yaw.sin();
        let move_x = forward_x * forward_input + right_x * strafe_input;
        let move_z = forward_z * forward_input + right_z * strafe_input;
        player.tick(
            &mut world,
            PlayerInput {
                move_x,
                move_z,
                jump: !inventory_open && is_key_down(KeyCode::Space),
            },
            dt,
        );

        let eye = Vec3::new(
            player.position.x,
            player.position.y + 1.62,
            player.position.z,
        );
        let view_direction = Vec3::new(
            pitch.cos() * yaw.sin(),
            pitch.sin(),
            -pitch.cos() * yaw.cos(),
        );

        let hit = raycast(&mut world, eye, view_direction);
        if cursor_locked && !inventory_open && is_mouse_button_pressed(MouseButton::Left) {
            if let Some((block, _)) = hit {
                if let Some(existing) = world.get_block(block) {
                    if let Some(item) = ItemId::from_block(existing) {
                        let below_surface = block.y <= terrain_height(seed, block.x, block.z);
                        if inventory.can_add(item, 1)
                            && world.set_block(block, BlockId::Air).is_ok()
                        {
                            inventory.add(item, 1);
                            if below_surface {
                                refresh_surface(&mut world, &mut surfaces, seed, block.x, block.z);
                            }
                        } else if !inventory.can_add(item, 1) {
                            status_message = "Inventory is full".to_owned();
                        }
                    }
                }
            }
        }
        if cursor_locked && !inventory_open && is_mouse_button_pressed(MouseButton::Right) {
            if let Some((_, Some(place_at))) = hit {
                if let Some(block) = inventory.selected_block() {
                    if !block_overlaps_player(place_at, player.position) {
                        let below_surface =
                            place_at.y <= terrain_height(seed, place_at.x, place_at.z);
                        if world.set_block(place_at, block) == Ok(BlockId::Air) {
                            inventory.consume_selected_block();
                            if below_surface {
                                refresh_surface(
                                    &mut world,
                                    &mut surfaces,
                                    seed,
                                    place_at.x,
                                    place_at.z,
                                );
                            }
                        }
                    }
                }
            }
        }

        if save_requested || autosave_elapsed >= 60.0 {
            let save = GameSave::capture(&world, &player, &inventory, yaw, pitch);
            status_message = match save.write(&save_path) {
                Ok(()) => format!("World saved · {}", save_path.display()),
                Err(error) => format!("World save failed: {error}"),
            };
            autosave_elapsed = 0.0;
        }

        clear_background(Color::from_rgba(122, 174, 220, 255));
        let camera = Camera3D {
            position: eye,
            target: eye + view_direction,
            up: Vec3::new(0.0, 1.0, 0.0),
            fovy: 70.0_f32.to_radians(),
            projection: Projection::Perspective,
            z_near: 0.05,
            z_far: 180.0,
            ..Default::default()
        };
        set_camera(&camera);
        draw_terrain(
            &mut world,
            &mut surfaces,
            seed,
            player.position.x,
            player.position.z,
        );
        if let Some((block, _)) = hit {
            draw_cube_wires(
                Vec3::new(
                    block.x as f32 + 0.5,
                    block.y as f32 + 0.5,
                    block.z as f32 + 0.5,
                ),
                Vec3::splat(1.005),
                Color::from_rgba(255, 255, 255, 220),
            );
        }
        set_default_camera();
        draw_hud(
            player.position,
            &inventory,
            cursor_locked,
            inventory_open,
            &status_message,
        );
        next_frame().await;
    }
}

fn draw_menu_button(label: &str, center_x: f32, y: f32, width: f32, height: f32) -> bool {
    let rect = Rect::new(center_x - width * 0.5, y, width, height);
    let (mouse_x, mouse_y) = mouse_position();
    let hovered = rect.contains(vec2(mouse_x, mouse_y));
    let fill = if hovered {
        Color::from_rgba(74, 155, 49, 255)
    } else {
        Color::from_rgba(60, 133, 39, 255)
    };
    draw_rectangle(rect.x, rect.y, rect.w, rect.h, fill);
    draw_rectangle_lines(
        rect.x,
        rect.y,
        rect.w,
        rect.h,
        1.0,
        Color::from_rgba(137, 190, 115, 255),
    );
    let size = 20.0;
    let text = measure_text(label, None, size as u16, 1.0);
    draw_text(
        label,
        center_x - text.width * 0.5,
        rect.y + (rect.h + text.height) * 0.5 - text.offset_y,
        size,
        WHITE,
    );
    hovered && is_mouse_button_pressed(MouseButton::Left)
}

fn save_display_name(path: &Path) -> String {
    path.file_stem()
        .and_then(|name| name.to_str())
        .unwrap_or("World")
        .replace('-', " ")
}

fn draw_terrain(
    world: &mut World,
    surfaces: &mut SurfaceMap,
    seed: u64,
    player_x: f32,
    player_z: f32,
) {
    let center_x = player_x.floor() as i32;
    let center_z = player_z.floor() as i32;
    let min_x = center_x - VIEW_RADIUS;
    let max_x = center_x + VIEW_RADIUS;
    let min_z = center_z - VIEW_RADIUS;
    let max_z = center_z + VIEW_RADIUS;

    for z in min_z..=max_z {
        for x in min_x..=max_x {
            let (top_y, top_block) = *surfaces
                .entry((x, z))
                .or_insert_with(|| (terrain_height(seed, x, z), BlockId::Grass));
            if top_y < WORLD_MIN_Y || top_y >= WORLD_MAX_Y_EXCLUSIVE {
                continue;
            }

            draw_cube(
                Vec3::new(x as f32 + 0.5, top_y as f32 + 0.5, z as f32 + 0.5),
                Vec3::splat(1.0),
                None,
                block_color(top_block),
            );

            for y in top_y + 1..=top_y + 24 {
                if let Some(block) = world.get_block(BlockPos { x, y, z }) {
                    if block != BlockId::Air {
                        draw_cube(
                            Vec3::new(x as f32 + 0.5, y as f32 + 0.5, z as f32 + 0.5),
                            Vec3::splat(1.0),
                            None,
                            block_color(block),
                        );
                    }
                }
            }

            let neighbors = [(x - 1, z), (x + 1, z), (x, z - 1), (x, z + 1)];
            for (neighbor_x, neighbor_z) in neighbors {
                let (neighbor_y, _) =
                    *surfaces.entry((neighbor_x, neighbor_z)).or_insert_with(|| {
                        (terrain_height(seed, neighbor_x, neighbor_z), BlockId::Grass)
                    });
                let lower = neighbor_y.max(WORLD_MIN_Y - 1);
                for y in lower + 1..top_y {
                    if let Some(block) = world.get_block(BlockPos { x, y, z }) {
                        if block != BlockId::Air {
                            draw_cube(
                                Vec3::new(x as f32 + 0.5, y as f32 + 0.5, z as f32 + 0.5),
                                Vec3::splat(1.0),
                                None,
                                block_color(block),
                            );
                        }
                    }
                }
            }
        }
    }
}

fn block_color(block: BlockId) -> Color {
    match block {
        BlockId::Grass => Color::from_rgba(104, 166, 68, 255),
        BlockId::Dirt => Color::from_rgba(133, 92, 55, 255),
        BlockId::Stone => Color::from_rgba(119, 121, 124, 255),
        BlockId::Bedrock => Color::from_rgba(48, 48, 48, 255),
        BlockId::OakLog => Color::from_rgba(112, 79, 44, 255),
        BlockId::Leaves => Color::from_rgba(68, 126, 48, 255),
        BlockId::OakPlanks => Color::from_rgba(174, 136, 83, 255),
        BlockId::Air => Color::from_rgba(0, 0, 0, 0),
    }
}

fn raycast(
    world: &mut World,
    origin: Vec3,
    direction: Vec3,
) -> Option<(BlockPos, Option<BlockPos>)> {
    let mut previous = None;
    let mut distance = 0.0;
    while distance <= REACH {
        let point = origin + direction * distance;
        let position = BlockPos {
            x: point.x.floor() as i32,
            y: point.y.floor() as i32,
            z: point.z.floor() as i32,
        };
        if world.get_block(position).is_some_and(BlockId::is_solid) {
            return Some((position, previous));
        }
        previous = Some(position);
        distance += RAY_STEP;
    }
    None
}

fn refresh_surface(world: &mut World, surfaces: &mut SurfaceMap, seed: u64, x: i32, z: i32) {
    let natural_surface = terrain_height(seed, x, z);
    for y in (WORLD_MIN_Y..=natural_surface).rev() {
        let position = BlockPos { x, y, z };
        if let Some(block) = world.get_block(position).filter(|block| block.is_solid()) {
            surfaces.insert((x, z), (y, block));
            return;
        }
    }
    surfaces.insert((x, z), (WORLD_MIN_Y - 1, BlockId::Air));
}

fn block_overlaps_player(block: BlockPos, feet: EngineVec3) -> bool {
    let min_x = feet.x - 0.3;
    let max_x = feet.x + 0.3;
    let min_y = feet.y;
    let max_y = feet.y + 1.8;
    let min_z = feet.z - 0.3;
    let max_z = feet.z + 0.3;
    (block.x as f32) < max_x
        && (block.x + 1) as f32 > min_x
        && (block.y as f32) < max_y
        && (block.y + 1) as f32 > min_y
        && (block.z as f32) < max_z
        && (block.z + 1) as f32 > min_z
}

fn draw_hud(
    position: EngineVec3,
    inventory: &Inventory,
    cursor_locked: bool,
    inventory_open: bool,
    status_message: &str,
) {
    let center_x = screen_width() * 0.5;
    let center_y = screen_height() * 0.5;
    draw_line(
        center_x - 6.0,
        center_y,
        center_x + 6.0,
        center_y,
        1.5,
        WHITE,
    );
    draw_line(
        center_x,
        center_y - 6.0,
        center_x,
        center_y + 6.0,
        1.5,
        WHITE,
    );

    draw_text("MINECRAFT: RUST EDITION", 20.0, 32.0, 24.0, WHITE);
    draw_text(
        &format!(
            "Position: {:.1}, {:.1}, {:.1}",
            position.x, position.y, position.z
        ),
        20.0,
        54.0,
        18.0,
        WHITE,
    );
    draw_text(
        if inventory_open {
            "E close  C craft  1-9 select hotbar"
        } else {
            "WASD move  Space jump  Mouse look  LMB mine  RMB place  E inventory  Tab cursor"
        },
        20.0,
        screen_height() - 22.0,
        18.0,
        WHITE,
    );

    let slot_width = 48.0;
    let gap = 5.0;
    let total_width = slot_width * HOTBAR_SLOTS as f32 + gap * (HOTBAR_SLOTS - 1) as f32;
    let left = (screen_width() - total_width) * 0.5;
    let top = screen_height() - 86.0;
    for index in 0..HOTBAR_SLOTS {
        let x = left + index as f32 * (slot_width + gap);
        draw_rectangle(
            x,
            top,
            slot_width,
            slot_width,
            Color::from_rgba(25, 25, 25, 220),
        );
        if let Some(stack) = inventory.slot(index) {
            draw_rectangle(x + 10.0, top + 10.0, 28.0, 28.0, item_color(stack.item));
            draw_text(&stack.count.to_string(), x + 30.0, top + 45.0, 14.0, WHITE);
        }
        let outline = if index == inventory.selected_hotbar() {
            WHITE
        } else {
            GRAY
        };
        draw_rectangle_lines(x, top, slot_width, slot_width, 2.0, outline);
        draw_text(&format!("{}", index + 1), x + 3.0, top + 12.0, 14.0, WHITE);
    }
    if !cursor_locked {
        if !inventory_open {
            draw_text(
                "Click the game view to capture the mouse",
                20.0,
                82.0,
                18.0,
                YELLOW,
            );
        }
    }
    if inventory_open {
        draw_inventory(inventory, status_message);
    } else if !status_message.is_empty() {
        draw_text(status_message, 20.0, 84.0, 18.0, YELLOW);
    }
}

fn draw_inventory(inventory: &Inventory, status_message: &str) {
    let panel_width = 560.0;
    let panel_height = 360.0;
    let left = (screen_width() - panel_width) * 0.5;
    let top = (screen_height() - panel_height) * 0.5;
    draw_rectangle(
        0.0,
        0.0,
        screen_width(),
        screen_height(),
        Color::from_rgba(0, 0, 0, 150),
    );
    draw_rectangle(
        left,
        top,
        panel_width,
        panel_height,
        Color::from_rgba(36, 36, 36, 245),
    );
    draw_rectangle_lines(left, top, panel_width, panel_height, 2.0, LIGHTGRAY);
    draw_text("Inventory", left + 22.0, top + 32.0, 24.0, WHITE);

    let slot_width = 48.0;
    let gap = 6.0;
    let grid_left = left + 22.0;
    let grid_top = top + 54.0;
    for index in 0..INVENTORY_SLOTS {
        let col = index % 9;
        let row = index / 9;
        let x = grid_left + col as f32 * (slot_width + gap);
        let y = grid_top + row as f32 * (slot_width + gap);
        draw_rectangle(
            x,
            y,
            slot_width,
            slot_width,
            Color::from_rgba(21, 21, 21, 255),
        );
        let selected = index < HOTBAR_SLOTS && index == inventory.selected_hotbar();
        draw_rectangle_lines(
            x,
            y,
            slot_width,
            slot_width,
            2.0,
            if selected { WHITE } else { GRAY },
        );
        if let Some(stack) = inventory.slot(index) {
            draw_rectangle(x + 10.0, y + 9.0, 28.0, 28.0, item_color(stack.item));
            draw_text(&stack.count.to_string(), x + 29.0, y + 44.0, 13.0, WHITE);
        }
    }

    let selected_label = inventory
        .slot(inventory.selected_hotbar())
        .map(|stack| format!("Selected: {} ×{}", stack.item.display_name(), stack.count))
        .unwrap_or_else(|| "Selected: empty".to_owned());
    draw_text(
        &selected_label,
        left + 22.0,
        top + panel_height - 58.0,
        14.0,
        LIGHTGRAY,
    );
    draw_text(
        "C craft: 1 Oak Log → 4 Oak Planks  |  2 Oak Planks → 4 Sticks",
        left + 22.0,
        top + panel_height - 35.0,
        16.0,
        WHITE,
    );
    if !status_message.is_empty() {
        draw_text(
            status_message,
            left + 22.0,
            top + panel_height - 10.0,
            14.0,
            YELLOW,
        );
    }
}

fn item_color(item: ItemId) -> Color {
    match item.placeable_block() {
        Some(block) => block_color(block),
        None => Color::from_rgba(194, 166, 106, 255),
    }
}
