use crate::{BlockId, BlockPos, World};

const PLAYER_HALF_WIDTH: f32 = 0.3;
const PLAYER_HEIGHT: f32 = 1.8;
const WALK_SPEED: f32 = 5.0;
const GROUND_ACCELERATION: f32 = 32.0;
const AIR_ACCELERATION: f32 = 10.0;
const GRAVITY: f32 = 24.0;
const JUMP_SPEED: f32 = 8.4;
const MAX_FRAME_DELTA: f32 = 0.05;
const MAX_COLLISION_STEP: f32 = 0.2;
const MAX_AXIS_DISPLACEMENT: f32 = 8.0;
const MAX_COLLISION_STEPS: f32 = 40.0;
const EDGE_EPSILON: f32 = 0.0001;

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Vec3 {
    pub x: f32,
    pub y: f32,
    pub z: f32,
}

impl Vec3 {
    pub const ZERO: Self = Self {
        x: 0.0,
        y: 0.0,
        z: 0.0,
    };

    pub const fn new(x: f32, y: f32, z: f32) -> Self {
        Self { x, y, z }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct PlayerInput {
    /// Horizontal movement in the world X direction, clamped to -1..=1.
    pub move_x: f32,
    /// Horizontal movement in the world Z direction, clamped to -1..=1.
    pub move_z: f32,
    pub jump: bool,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Player {
    /// Position is the center of the feet, in block coordinates.
    pub position: Vec3,
    pub velocity: Vec3,
    pub on_ground: bool,
}

impl Player {
    pub fn new(position: Vec3) -> Self {
        Self {
            position,
            velocity: Vec3::ZERO,
            on_ground: false,
        }
    }

    /// Advances an original prototype controller and resolves voxel collisions.
    /// The renderer may rotate `move_x` and `move_z` by the view yaw before
    /// calling this method.
    pub fn tick(&mut self, world: &mut World, input: PlayerInput, frame_delta: f32) {
        let dt = if frame_delta.is_finite() {
            frame_delta.clamp(0.0, MAX_FRAME_DELTA)
        } else {
            0.0
        };
        if dt == 0.0 {
            return;
        }

        let mut input_x = input.move_x.clamp(-1.0, 1.0);
        let mut input_z = input.move_z.clamp(-1.0, 1.0);
        let input_length = (input_x * input_x + input_z * input_z).sqrt();
        if input_length > 1.0 {
            input_x /= input_length;
            input_z /= input_length;
        }

        let acceleration = if self.on_ground {
            GROUND_ACCELERATION
        } else {
            AIR_ACCELERATION
        };
        let target_x = input_x * WALK_SPEED;
        let target_z = input_z * WALK_SPEED;
        self.velocity.x = approach(self.velocity.x, target_x, acceleration * dt);
        self.velocity.z = approach(self.velocity.z, target_z, acceleration * dt);

        if input.jump && self.on_ground {
            self.velocity.y = JUMP_SPEED;
            self.on_ground = false;
        }
        self.velocity.y -= GRAVITY * dt;

        let (moved_x, hit_x) = move_axis(world, self.position, self.velocity.x * dt, Axis::X);
        self.position.x = moved_x.x;
        if hit_x {
            self.velocity.x = 0.0;
        }

        let (y, hit_y) = move_axis(world, self.position, self.velocity.y * dt, Axis::Y);
        self.position.y = y.y;
        if hit_y {
            self.on_ground = self.velocity.y < 0.0;
            self.velocity.y = 0.0;
        } else {
            self.on_ground = false;
        }

        let (z, hit_z) = move_axis(world, self.position, self.velocity.z * dt, Axis::Z);
        self.position.z = z.z;
        if hit_z {
            self.velocity.z = 0.0;
        }
    }
}

#[derive(Clone, Copy)]
enum Axis {
    X,
    Y,
    Z,
}

fn approach(current: f32, target: f32, max_delta: f32) -> f32 {
    if current < target {
        (current + max_delta).min(target)
    } else {
        (current - max_delta).max(target)
    }
}

fn move_axis(world: &mut World, start: Vec3, delta: f32, axis: Axis) -> (Vec3, bool) {
    if delta == 0.0 || !delta.is_finite() {
        return (start, false);
    }

    let delta = delta.clamp(-MAX_AXIS_DISPLACEMENT, MAX_AXIS_DISPLACEMENT);
    let step_count = (delta.abs() / MAX_COLLISION_STEP)
        .ceil()
        .clamp(1.0, MAX_COLLISION_STEPS) as u32;
    let step = delta / step_count as f32;
    let mut position = start;

    for _ in 0..step_count {
        let mut candidate = position;
        match axis {
            Axis::X => candidate.x += step,
            Axis::Y => candidate.y += step,
            Axis::Z => candidate.z += step,
        }
        if !can_occupy(world, candidate) {
            return (position, true);
        }
        position = candidate;
    }
    (position, false)
}

fn can_occupy(world: &mut World, feet: Vec3) -> bool {
    let min_x = (feet.x - PLAYER_HALF_WIDTH).floor() as i32;
    let max_x = (feet.x + PLAYER_HALF_WIDTH - EDGE_EPSILON).floor() as i32;
    let min_y = feet.y.floor() as i32;
    let max_y = (feet.y + PLAYER_HEIGHT - EDGE_EPSILON).floor() as i32;
    let min_z = (feet.z - PLAYER_HALF_WIDTH).floor() as i32;
    let max_z = (feet.z + PLAYER_HALF_WIDTH - EDGE_EPSILON).floor() as i32;

    for y in min_y..=max_y {
        for z in min_z..=max_z {
            for x in min_x..=max_x {
                let block = world.get_block(BlockPos { x, y, z });
                if block.is_some_and(BlockId::is_solid) {
                    return false;
                }
            }
        }
    }
    true
}
