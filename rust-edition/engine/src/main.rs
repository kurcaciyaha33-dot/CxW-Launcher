//! Native window/render/input front-end for the Rust rewrite of
//! Minecraft: Java Edition.
//!
//! Rendering uses wgpu (Direct3D 12 on Windows) rather than
//! macroquad/miniquad's OpenGL/WGL path: miniquad panics when the display
//! driver does not expose WGL_ARB_pixel_format (Hyper-V / Remote Display
//! adapters), which prevented the window from opening at all on such
//! machines. D3D12 works there, including on the software WARP adapter.
//! All gameplay/world/save logic lives in the library crate; this file is
//! only windowing, input, and drawing.

use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use bytemuck::{Pod, Zeroable};
use cxw_rust_edition_engine::{
    BlockId, BlockPos, GameSave, HOTBAR_SLOTS, INVENTORY_SLOTS, Inventory, ItemId, Player,
    PlayerInput, Vec3 as EngineVec3, WORLD_MAX_Y_EXCLUSIVE, WORLD_MIN_Y, World,
    create_new_world_save_path, list_saved_worlds, terrain_height,
};
use glam::{Mat4, Vec3};
use wgpu::util::DeviceExt;
use winit::application::ApplicationHandler;
use winit::dpi::{PhysicalPosition, PhysicalSize};
use winit::event::{
    ElementState, KeyEvent, MouseButton as WinitMouseButton, MouseScrollDelta, WindowEvent,
};
use winit::event_loop::{ActiveEventLoop, EventLoop};
use winit::keyboard::{KeyCode, PhysicalKey};
use winit::window::{CursorGrabMode, Window, WindowAttributes, WindowId};

const VIEW_RADIUS: i32 = 18;
const REACH: f32 = 5.0;
const RAY_STEP: f32 = 0.05;
const MOUSE_SENSITIVITY: f32 = 0.0045;
const FONT_PX: f32 = 64.0;
const ATLAS_SIZE: u32 = 1024;
const FONT_BYTES: &[u8] = include_bytes!("../../../assets/fonts/minecraft_ten.ttf");

type SurfaceMap = HashMap<(i32, i32), (i32, BlockId)>;
type Color = [f32; 4];

fn rgba(r: u8, g: u8, b: u8, a: u8) -> Color {
    [
        r as f32 / 255.0,
        g as f32 / 255.0,
        b as f32 / 255.0,
        a as f32 / 255.0,
    ]
}

fn shade(color: Color, factor: f32) -> Color {
    [color[0] * factor, color[1] * factor, color[2] * factor, color[3]]
}

// ---------------------------------------------------------------------------
// Vertex data + 2D canvas
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, Pod, Zeroable)]
#[repr(C)]
struct Vert3 {
    pos: [f32; 3],
    color: Color,
}

#[derive(Clone, Copy, Pod, Zeroable)]
#[repr(C)]
struct RectVert {
    pos: [f32; 2],
    color: Color,
}

#[derive(Clone, Copy, Pod, Zeroable)]
#[repr(C)]
struct TextVert {
    pos: [f32; 2],
    uv: [f32; 2],
    color: Color,
}

#[derive(Default)]
struct Canvas {
    rects: Vec<RectVert>,
    texts: Vec<TextVert>,
}

impl Canvas {
    fn rect(&mut self, x: f32, y: f32, w: f32, h: f32, color: Color) {
        let v = [
            RectVert { pos: [x, y], color },
            RectVert { pos: [x + w, y], color },
            RectVert { pos: [x, y + h], color },
            RectVert { pos: [x + w, y + h], color },
        ];
        self.rects.extend([v[0], v[1], v[2], v[1], v[3], v[2]]);
    }

    fn text_quad(&mut self, x: f32, y: f32, w: f32, h: f32, uv: [f32; 4], color: Color) {
        let quad = [
            TextVert { pos: [x, y], uv: [uv[0], uv[1]], color },
            TextVert { pos: [x + w, y], uv: [uv[2], uv[1]], color },
            TextVert { pos: [x, y + h], uv: [uv[0], uv[3]], color },
            TextVert { pos: [x + w, y + h], uv: [uv[2], uv[3]], color },
        ];
        self.texts.extend([quad[0], quad[1], quad[2], quad[1], quad[3], quad[2]]);
    }
}

// ---------------------------------------------------------------------------
// Font atlas (fontdue rasterization into one RGBA texture)
// ---------------------------------------------------------------------------

#[derive(Clone, Copy)]
struct GlyphInfo {
    uv: [f32; 4],
    w: f32,
    h: f32,
    xmin: f32,
    ymin: f32,
    advance: f32,
}

struct FontAtlas {
    font: fontdue::Font,
    cache: HashMap<char, GlyphInfo>,
    data: Vec<u8>,
    cursor_x: u32,
    cursor_y: u32,
    row_height: u32,
    dirty: bool,
}

impl FontAtlas {
    fn new() -> Self {
        Self {
            font: fontdue::Font::from_bytes(FONT_BYTES, fontdue::FontSettings::default())
                .expect("bundled Minecraft Ten font must parse"),
            cache: HashMap::new(),
            data: vec![0; (ATLAS_SIZE * ATLAS_SIZE * 4) as usize],
            cursor_x: 1,
            cursor_y: 1,
            row_height: 0,
            dirty: true,
        }
    }

    fn glyph(&mut self, ch: char) -> Option<GlyphInfo> {
        if let Some(glyph) = self.cache.get(&ch) {
            return Some(*glyph);
        }
        let (metrics, bitmap) = self.font.rasterize(ch, FONT_PX);
        let w = metrics.width as u32;
        let h = metrics.height as u32;
        let mut info = GlyphInfo {
            uv: [0.0; 4],
            w: metrics.width as f32,
            h: metrics.height as f32,
            xmin: metrics.xmin as f32,
            ymin: metrics.ymin as f32,
            advance: metrics.advance_width,
        };
        if w == 0 || h == 0 {
            self.cache.insert(ch, info);
            return Some(info);
        }
        if self.cursor_x + w > ATLAS_SIZE {
            self.cursor_x = 1;
            self.cursor_y += self.row_height + 1;
            self.row_height = 0;
        }
        if self.cursor_y + h > ATLAS_SIZE {
            return None;
        }
        let origin_x = self.cursor_x;
        let origin_y = self.cursor_y;
        for row in 0..h {
            for col in 0..w {
                let coverage = bitmap[(row * w + col) as usize];
                let idx = (((origin_y + row) * ATLAS_SIZE + origin_x + col) * 4) as usize;
                self.data[idx] = 255;
                self.data[idx + 1] = 255;
                self.data[idx + 2] = 255;
                self.data[idx + 3] = coverage;
            }
        }
        info.uv = [
            origin_x as f32 / ATLAS_SIZE as f32,
            origin_y as f32 / ATLAS_SIZE as f32,
            (origin_x + w) as f32 / ATLAS_SIZE as f32,
            (origin_y + h) as f32 / ATLAS_SIZE as f32,
        ];
        self.cursor_x += w + 1;
        self.row_height = self.row_height.max(h);
        self.dirty = true;
        self.cache.insert(ch, info);
        Some(info)
    }

    fn measure(&mut self, text: &str, size: f32) -> f32 {
        let scale = size / FONT_PX;
        text.chars()
            .map(|ch| self.glyph(ch).map(|g| g.advance).unwrap_or(FONT_PX * 0.5) * scale)
            .sum()
    }

    /// Draws text with its baseline at `baseline` (screen coords, y down),
    /// matching macroquad's draw_text positioning.
    fn draw_text(&mut self, canvas: &mut Canvas, text: &str, x: f32, baseline: f32, size: f32, color: Color) {
        let scale = size / FONT_PX;
        let mut cursor = x;
        for ch in text.chars() {
            let Some(glyph) = self.glyph(ch) else {
                cursor += FONT_PX * 0.5 * scale;
                continue;
            };
            if glyph.w > 0.0 && glyph.h > 0.0 {
                let left = cursor + glyph.xmin * scale;
                let top = baseline - (glyph.ymin + glyph.h) * scale;
                canvas.text_quad(left, top, glyph.w * scale, glyph.h * scale, glyph.uv, color);
            }
            cursor += glyph.advance * scale;
        }
    }
}

// ---------------------------------------------------------------------------
// wgpu renderer
// ---------------------------------------------------------------------------

fn depth_view(device: &wgpu::Device, width: u32, height: u32) -> wgpu::TextureView {
    device
        .create_texture(&wgpu::TextureDescriptor {
            label: Some("depth"),
            size: wgpu::Extent3d { width, height, depth_or_array_layers: 1 },
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: wgpu::TextureFormat::Depth24Plus,
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT,
            view_formats: &[],
        })
        .create_view(&wgpu::TextureViewDescriptor::default())
}

struct Renderer {
    surface: wgpu::Surface<'static>,
    device: wgpu::Device,
    queue: wgpu::Queue,
    config: wgpu::SurfaceConfiguration,
    depth: wgpu::TextureView,
    pipe3d: wgpu::RenderPipeline,
    pipe3d_lines: wgpu::RenderPipeline,
    pipe_rect: wgpu::RenderPipeline,
    pipe_text: wgpu::RenderPipeline,
    uniform3d: wgpu::Buffer,
    bind3d: wgpu::BindGroup,
    uniform2d: wgpu::Buffer,
    bind_rect: wgpu::BindGroup,
    bind_text: wgpu::BindGroup,
    atlas_texture: wgpu::Texture,
}

const SHADER_3D: &str = r#"
struct Uniforms { view_proj: mat4x4<f32> };
@group(0) @binding(0) var<uniform> u: Uniforms;
struct VSIn { @location(0) pos: vec3<f32>, @location(1) color: vec4<f32> };
struct VSOut { @builtin(position) pos: vec4<f32>, @location(0) color: vec4<f32> };
@vertex fn vs(v: VSIn) -> VSOut {
    var o: VSOut;
    o.pos = u.view_proj * vec4<f32>(v.pos, 1.0);
    o.color = v.color;
    return o;
}
@fragment fn fs(v: VSOut) -> @location(0) vec4<f32> { return v.color; }
"#;

const SHADER_2D_RECT: &str = r#"
struct Uniforms { screen: vec2<f32> };
@group(0) @binding(0) var<uniform> u: Uniforms;
struct VSIn { @location(0) pos: vec2<f32>, @location(1) color: vec4<f32> };
struct VSOut { @builtin(position) pos: vec4<f32>, @location(0) color: vec4<f32> };
@vertex fn vs(v: VSIn) -> VSOut {
    var o: VSOut;
    o.pos = vec4<f32>(v.pos.x / u.screen.x * 2.0 - 1.0, 1.0 - v.pos.y / u.screen.y * 2.0, 0.0, 1.0);
    o.color = v.color;
    return o;
}
@fragment fn fs(v: VSOut) -> @location(0) vec4<f32> { return v.color; }
"#;

const SHADER_2D_TEXT: &str = r#"
struct Uniforms { screen: vec2<f32> };
@group(0) @binding(0) var<uniform> u: Uniforms;
@group(0) @binding(1) var atlas: texture_2d<f32>;
@group(0) @binding(2) var samp: sampler;
struct VSIn { @location(0) pos: vec2<f32>, @location(1) uv: vec2<f32>, @location(2) color: vec4<f32> };
struct VSOut { @builtin(position) pos: vec4<f32>, @location(0) uv: vec2<f32>, @location(1) color: vec4<f32> };
@vertex fn vs(v: VSIn) -> VSOut {
    var o: VSOut;
    o.pos = vec4<f32>(v.pos.x / u.screen.x * 2.0 - 1.0, 1.0 - v.pos.y / u.screen.y * 2.0, 0.0, 1.0);
    o.uv = v.uv;
    o.color = v.color;
    return o;
}
@fragment fn fs(v: VSOut) -> @location(0) vec4<f32> {
    let tex = textureSample(atlas, samp, v.uv);
    return vec4<f32>(v.color.rgb, v.color.a * tex.a);
}
"#;

fn make_uniform(device: &wgpu::Device, size: u64, label: &str) -> wgpu::Buffer {
    device.create_buffer(&wgpu::BufferDescriptor {
        label: Some(label),
        size,
        usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST,
        mapped_at_creation: false,
    })
}

impl Renderer {
    fn new(window: Arc<Window>) -> Option<Self> {
        let instance = wgpu::Instance::new(wgpu::InstanceDescriptor {
            backends: wgpu::Backends::PRIMARY,
            flags: wgpu::InstanceFlags::default(),
            dx12_shader_compiler: Default::default(),
            gles_minor_version: Default::default(),
        });
        let surface = instance.create_surface(window.clone()).ok()?;
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::HighPerformance,
            compatible_surface: Some(&surface),
            force_fallback_adapter: false,
        }))?;
        let (device, queue) = pollster::block_on(adapter.request_device(
            &wgpu::DeviceDescriptor {
                label: Some("cxw-rust-rewrite"),
                required_features: wgpu::Features::empty(),
                required_limits: wgpu::Limits::default(),
                memory_hints: Default::default(),
            },
            None,
        ))
        .ok()?;

        let caps = surface.get_capabilities(&adapter);
        let format = caps
            .formats
            .iter()
            .copied()
            .find(|f| f.is_srgb())
            .unwrap_or(caps.formats[0]);
        let size = window.inner_size();
        let config = wgpu::SurfaceConfiguration {
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT,
            format,
            width: size.width.max(1),
            height: size.height.max(1),
            present_mode: wgpu::PresentMode::Fifo,
            alpha_mode: caps.alpha_modes[0],
            view_formats: vec![],
            desired_maximum_frame_latency: 2,
        };
        surface.configure(&device, &config);
        let depth = depth_view(&device, config.width, config.height);

        // Font atlas texture (RGBA; alpha carries glyph coverage).
        let atlas_texture = device.create_texture(&wgpu::TextureDescriptor {
            label: Some("font-atlas"),
            size: wgpu::Extent3d { width: ATLAS_SIZE, height: ATLAS_SIZE, depth_or_array_layers: 1 },
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: wgpu::TextureFormat::Rgba8Unorm,
            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,
            view_formats: &[],
        });
        let atlas_view = atlas_texture.create_view(&wgpu::TextureViewDescriptor::default());
        let sampler = device.create_sampler(&wgpu::SamplerDescriptor::default());

        let uniform3d = make_uniform(&device, 64, "view-proj");
        let uniform2d = make_uniform(&device, 16, "screen-size");

        let layout3d = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("layout-3d"),
            entries: &[wgpu::BindGroupLayoutEntry {
                binding: 0,
                visibility: wgpu::ShaderStages::VERTEX,
                ty: wgpu::BindingType::Buffer {
                    ty: wgpu::BufferBindingType::Uniform,
                    has_dynamic_offset: false,
                    min_binding_size: None,
                },
                count: None,
            }],
        });
        let bind3d = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("bind-3d"),
            layout: &layout3d,
            entries: &[wgpu::BindGroupEntry { binding: 0, resource: uniform3d.as_entire_binding() }],
        });

        let layout2d = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("layout-2d"),
            entries: &[wgpu::BindGroupLayoutEntry {
                binding: 0,
                visibility: wgpu::ShaderStages::VERTEX,
                ty: wgpu::BindingType::Buffer {
                    ty: wgpu::BufferBindingType::Uniform,
                    has_dynamic_offset: false,
                    min_binding_size: None,
                },
                count: None,
            }],
        });
        let bind_rect = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("bind-rect"),
            layout: &layout2d,
            entries: &[wgpu::BindGroupEntry { binding: 0, resource: uniform2d.as_entire_binding() }],
        });

        let layout_text = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("layout-text"),
            entries: &[
                wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::VERTEX,
                    ty: wgpu::BindingType::Buffer {
                        ty: wgpu::BufferBindingType::Uniform,
                        has_dynamic_offset: false,
                        min_binding_size: None,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 1,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Texture {
                        sample_type: wgpu::TextureSampleType::Float { filterable: true },
                        view_dimension: wgpu::TextureViewDimension::D2,
                        multisampled: false,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 2,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering),
                    count: None,
                },
            ],
        });
        let bind_text = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("bind-text"),
            layout: &layout_text,
            entries: &[
                wgpu::BindGroupEntry { binding: 0, resource: uniform2d.as_entire_binding() },
                wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::TextureView(&atlas_view) },
                wgpu::BindGroupEntry { binding: 2, resource: wgpu::BindingResource::Sampler(&sampler) },
            ],
        });

        let alpha_blend = Some(wgpu::BlendState::ALPHA_BLENDING);
        let depth_state = |write: bool| {
            Some(wgpu::DepthStencilState {
                format: wgpu::TextureFormat::Depth24Plus,
                depth_write_enabled: write,
                depth_compare: wgpu::CompareFunction::Less,
                stencil: wgpu::StencilState::default(),
                bias: wgpu::DepthBiasState::default(),
            })
        };
        let no_depth_write = || Some(wgpu::DepthStencilState {
            format: wgpu::TextureFormat::Depth24Plus,
            depth_write_enabled: false,
            depth_compare: wgpu::CompareFunction::Always,
            stencil: wgpu::StencilState::default(),
            bias: wgpu::DepthBiasState::default(),
        });

        let module3d = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("shader-3d"),
            source: wgpu::ShaderSource::Wgsl(SHADER_3D.into()),
        });
        let mk_pipe3d = |topology: wgpu::PrimitiveTopology, depth_write: bool| {
            device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
                label: Some("pipe-3d"),
                layout: Some(&device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
                    label: Some("pipe-layout-3d"),
                    bind_group_layouts: &[&layout3d],
                    push_constant_ranges: &[],
                })),
                vertex: wgpu::VertexState {
                    module: &module3d,
                    entry_point: "vs",
                    compilation_options: Default::default(),
                    buffers: &[wgpu::VertexBufferLayout {
                        array_stride: std::mem::size_of::<Vert3>() as u64,
                        step_mode: wgpu::VertexStepMode::Vertex,
                        attributes: &[
                            wgpu::VertexAttribute { offset: 0, shader_location: 0, format: wgpu::VertexFormat::Float32x3 },
                            wgpu::VertexAttribute { offset: 12, shader_location: 1, format: wgpu::VertexFormat::Float32x4 },
                        ],
                    }],
                },
                fragment: Some(wgpu::FragmentState {
                    module: &module3d,
                    entry_point: "fs",
                    compilation_options: Default::default(),
                    targets: &[Some(wgpu::ColorTargetState { format, blend: None, write_mask: wgpu::ColorWrites::ALL })],
                }),
                primitive: wgpu::PrimitiveState { topology, cull_mode: None, ..Default::default() },
                depth_stencil: depth_state(depth_write),
                multisample: wgpu::MultisampleState::default(),
                multiview: None,
                cache: None,
            })
        };
        let pipe3d = mk_pipe3d(wgpu::PrimitiveTopology::TriangleList, true);
        let pipe3d_lines = mk_pipe3d(wgpu::PrimitiveTopology::LineList, false);

        let module_rect = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("shader-2d-rect"),
            source: wgpu::ShaderSource::Wgsl(SHADER_2D_RECT.into()),
        });
        let pipe_rect = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("pipe-rect"),
            layout: Some(&device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
                label: Some("pipe-layout-2d"),
                bind_group_layouts: &[&layout2d],
                push_constant_ranges: &[],
            })),
            vertex: wgpu::VertexState {
                module: &module_rect,
                entry_point: "vs",
                compilation_options: Default::default(),
                buffers: &[wgpu::VertexBufferLayout {
                    array_stride: std::mem::size_of::<RectVert>() as u64,
                    step_mode: wgpu::VertexStepMode::Vertex,
                    attributes: &[
                        wgpu::VertexAttribute { offset: 0, shader_location: 0, format: wgpu::VertexFormat::Float32x2 },
                        wgpu::VertexAttribute { offset: 8, shader_location: 1, format: wgpu::VertexFormat::Float32x4 },
                    ],
                }],
            },
            fragment: Some(wgpu::FragmentState {
                module: &module_rect,
                entry_point: "fs",
                compilation_options: Default::default(),
                targets: &[Some(wgpu::ColorTargetState { format, blend: alpha_blend, write_mask: wgpu::ColorWrites::ALL })],
            }),
            primitive: wgpu::PrimitiveState { topology: wgpu::PrimitiveTopology::TriangleList, cull_mode: None, ..Default::default() },
            depth_stencil: no_depth_write(),
            multisample: wgpu::MultisampleState::default(),
            multiview: None,
            cache: None,
        });

        let module_text = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("shader-2d-text"),
            source: wgpu::ShaderSource::Wgsl(SHADER_2D_TEXT.into()),
        });
        let pipe_text = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("pipe-text"),
            layout: Some(&device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
                label: Some("pipe-layout-text"),
                bind_group_layouts: &[&layout_text],
                push_constant_ranges: &[],
            })),
            vertex: wgpu::VertexState {
                module: &module_text,
                entry_point: "vs",
                compilation_options: Default::default(),
                buffers: &[wgpu::VertexBufferLayout {
                    array_stride: std::mem::size_of::<TextVert>() as u64,
                    step_mode: wgpu::VertexStepMode::Vertex,
                    attributes: &[
                        wgpu::VertexAttribute { offset: 0, shader_location: 0, format: wgpu::VertexFormat::Float32x2 },
                        wgpu::VertexAttribute { offset: 8, shader_location: 1, format: wgpu::VertexFormat::Float32x2 },
                        wgpu::VertexAttribute { offset: 16, shader_location: 2, format: wgpu::VertexFormat::Float32x4 },
                    ],
                }],
            },
            fragment: Some(wgpu::FragmentState {
                module: &module_text,
                entry_point: "fs",
                compilation_options: Default::default(),
                targets: &[Some(wgpu::ColorTargetState { format, blend: alpha_blend, write_mask: wgpu::ColorWrites::ALL })],
            }),
            primitive: wgpu::PrimitiveState { topology: wgpu::PrimitiveTopology::TriangleList, cull_mode: None, ..Default::default() },
            depth_stencil: no_depth_write(),
            multisample: wgpu::MultisampleState::default(),
            multiview: None,
            cache: None,
        });

        Some(Self {
            surface,
            device,
            queue,
            config,
            depth,
            pipe3d,
            pipe3d_lines,
            pipe_rect,
            pipe_text,
            uniform3d,
            bind3d,
            uniform2d,
            bind_rect,
            bind_text,
            atlas_texture,
        })
    }

    fn resize(&mut self, size: PhysicalSize<u32>) {
        if size.width == 0 || size.height == 0 {
            return;
        }
        self.config.width = size.width;
        self.config.height = size.height;
        self.surface.configure(&self.device, &self.config);
        self.depth = depth_view(&self.device, size.width, size.height);
    }

    fn render(
        &mut self,
        atlas: &mut FontAtlas,
        scene: &[Vert3],
        lines: &[Vert3],
        canvas: &Canvas,
        clear: Color,
        view_proj: Mat4,
    ) {
        if atlas.dirty {
            self.queue.write_texture(
                wgpu::ImageCopyTexture {
                    texture: &self.atlas_texture,
                    mip_level: 0,
                    origin: wgpu::Origin3d::ZERO,
                    aspect: wgpu::TextureAspect::All,
                },
                &atlas.data,
                wgpu::ImageDataLayout {
                    offset: 0,
                    bytes_per_row: Some(ATLAS_SIZE * 4),
                    rows_per_image: Some(ATLAS_SIZE),
                },
                wgpu::Extent3d {
                    width: ATLAS_SIZE,
                    height: ATLAS_SIZE,
                    depth_or_array_layers: 1,
                },
            );
            atlas.dirty = false;
        }
        self.queue.write_buffer(&self.uniform3d, 0, bytemuck::bytes_of(&view_proj.to_cols_array()));
        let screen = [self.config.width as f32, self.config.height as f32, 0.0, 0.0];
        self.queue.write_buffer(&self.uniform2d, 0, bytemuck::bytes_of(&screen));

        let frame = match self.surface.get_current_texture() {
            Ok(frame) => frame,
            Err(wgpu::SurfaceError::Lost | wgpu::SurfaceError::Outdated) => {
                let (w, h) = (self.config.width, self.config.height);
                self.config.width = w;
                self.config.height = h;
                self.surface.configure(&self.device, &self.config);
                return;
            }
            Err(_) => return,
        };
        let view = frame.texture.create_view(&wgpu::TextureViewDescriptor::default());
        let mut encoder = self.device.create_command_encoder(&wgpu::CommandEncoderDescriptor {
            label: Some("frame"),
        });
        {
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("main"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: &view,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Clear(wgpu::Color {
                            r: clear[0] as f64,
                            g: clear[1] as f64,
                            b: clear[2] as f64,
                            a: clear[3] as f64,
                        }),
                        store: wgpu::StoreOp::Store,
                    },
                })],
                depth_stencil_attachment: Some(wgpu::RenderPassDepthStencilAttachment {
                    view: &self.depth,
                    depth_ops: Some(wgpu::Operations {
                        load: wgpu::LoadOp::Clear(1.0),
                        store: wgpu::StoreOp::Store,
                    }),
                    stencil_ops: None,
                }),
                timestamp_writes: None,
                occlusion_query_set: None,
            });

            if !scene.is_empty() {
                let buffer = self.device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                    label: Some("scene"),
                    contents: bytemuck::cast_slice(scene),
                    usage: wgpu::BufferUsages::VERTEX,
                });
                pass.set_pipeline(&self.pipe3d);
                pass.set_bind_group(0, &self.bind3d, &[]);
                pass.set_vertex_buffer(0, buffer.slice(..));
                pass.draw(0..scene.len() as u32, 0..1);
            }
            if !lines.is_empty() {
                let buffer = self.device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                    label: Some("lines"),
                    contents: bytemuck::cast_slice(lines),
                    usage: wgpu::BufferUsages::VERTEX,
                });
                pass.set_pipeline(&self.pipe3d_lines);
                pass.set_bind_group(0, &self.bind3d, &[]);
                pass.set_vertex_buffer(0, buffer.slice(..));
                pass.draw(0..lines.len() as u32, 0..1);
            }
            if !canvas.rects.is_empty() {
                let buffer = self.device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                    label: Some("rects"),
                    contents: bytemuck::cast_slice(&canvas.rects),
                    usage: wgpu::BufferUsages::VERTEX,
                });
                pass.set_pipeline(&self.pipe_rect);
                pass.set_bind_group(0, &self.bind_rect, &[]);
                pass.set_vertex_buffer(0, buffer.slice(..));
                pass.draw(0..canvas.rects.len() as u32, 0..1);
            }
            if !canvas.texts.is_empty() {
                let buffer = self.device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                    label: Some("texts"),
                    contents: bytemuck::cast_slice(&canvas.texts),
                    usage: wgpu::BufferUsages::VERTEX,
                });
                pass.set_pipeline(&self.pipe_text);
                pass.set_bind_group(0, &self.bind_text, &[]);
                pass.set_vertex_buffer(0, buffer.slice(..));
                pass.draw(0..canvas.texts.len() as u32, 0..1);
            }
        }
        self.queue.submit(Some(encoder.finish()));
        frame.present();
    }
}

// ---------------------------------------------------------------------------
// 3D scene building (ported from the macroquad prototype's draw_terrain)
// ---------------------------------------------------------------------------

fn perspective(fovy: f32, aspect: f32, near: f32, far: f32) -> Mat4 {
    let f = 1.0 / (fovy * 0.5).tan();
    Mat4::from_cols_array(&[
        f / aspect, 0.0, 0.0, 0.0,
        0.0, f, 0.0, 0.0,
        0.0, 0.0, far / (near - far), -1.0,
        0.0, 0.0, near * far / (near - far), 0.0,
    ])
}

fn add_cube(verts: &mut Vec<Vert3>, x: i32, y: i32, z: i32, base: Color) {
    let (x0, y0, z0) = (x as f32, y as f32, z as f32);
    let (x1, y1, z1) = (x0 + 1.0, y0 + 1.0, z0 + 1.0);
    let faces: [([[f32; 3]; 4], f32); 6] = [
        ([[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]], 1.0),
        ([[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]], 0.55),
        ([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], 0.85),
        ([[x0, y0, z0], [x0, y1, z0], [x1, y1, z0], [x1, y0, z0]], 0.8),
        ([[x1, y0, z0], [x1, y0, z1], [x1, y1, z1], [x1, y1, z0]], 0.7),
        ([[x0, y0, z0], [x0, y1, z0], [x0, y1, z1], [x0, y0, z1]], 0.7),
    ];
    for (corners, factor) in faces {
        let color = shade(base, factor);
        for &i in &[0usize, 1, 2, 0, 2, 3] {
            verts.push(Vert3 { pos: corners[i], color });
        }
    }
}

fn add_cube_wires(lines: &mut Vec<Vert3>, x: i32, y: i32, z: i32) {
    let lo = [x as f32 - 0.003, y as f32 - 0.003, z as f32 - 0.003];
    let hi = [x as f32 + 1.003, y as f32 + 1.003, z as f32 + 1.003];
    let c: [[f32; 3]; 8] = [
        [lo[0], lo[1], lo[2]], [hi[0], lo[1], lo[2]], [hi[0], lo[1], hi[2]], [lo[0], lo[1], hi[2]],
        [lo[0], hi[1], lo[2]], [hi[0], hi[1], lo[2]], [hi[0], hi[1], hi[2]], [lo[0], hi[1], hi[2]],
    ];
    let color = rgba(255, 255, 255, 220);
    for &(a, b) in &[(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)] {
        lines.push(Vert3 { pos: c[a], color });
        lines.push(Vert3 { pos: c[b], color });
    }
}

fn block_color(block: BlockId) -> Color {
    match block {
        BlockId::Grass => rgba(104, 166, 68, 255),
        BlockId::Dirt => rgba(133, 92, 55, 255),
        BlockId::Stone => rgba(119, 121, 124, 255),
        BlockId::Bedrock => rgba(48, 48, 48, 255),
        BlockId::OakLog => rgba(112, 79, 44, 255),
        BlockId::Leaves => rgba(68, 126, 48, 255),
        BlockId::OakPlanks => rgba(174, 136, 83, 255),
        BlockId::Air => rgba(0, 0, 0, 0),
    }
}

fn item_color(item: ItemId) -> Color {
    match item.placeable_block() {
        Some(block) => block_color(block),
        None => rgba(194, 166, 106, 255),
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

fn save_display_name(path: &Path) -> String {
    path.file_stem()
        .and_then(|name| name.to_str())
        .unwrap_or("World")
        .replace('-', " ")
}

fn view_direction(yaw: f32, pitch: f32) -> Vec3 {
    Vec3::new(
        pitch.cos() * yaw.sin(),
        pitch.sin(),
        -pitch.cos() * yaw.cos(),
    )
}

// ---------------------------------------------------------------------------
// Game / menu state
// ---------------------------------------------------------------------------

struct GameState {
    world: World,
    player: Player,
    inventory: Inventory,
    yaw: f32,
    pitch: f32,
    save_path: std::path::PathBuf,
    surfaces: SurfaceMap,
    cursor_locked: bool,
    inventory_open: bool,
    autosave_elapsed: f32,
    status_message: String,
}

fn make_game(save_path: std::path::PathBuf, save: Option<GameSave>) -> GameState {
    let initial_seed = 0x4358_5752_5553_5401_u64;
    let (world, player, inventory, yaw, pitch, status_message) = match save {
        Some(save) => {
            let (world, player, inventory, yaw, pitch) = save.restore();
            let status = format!("World loaded · {}", save_display_name(&save_path));
            (world, player, inventory, yaw, pitch, status)
        }
        None => {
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
        }
    };
    GameState {
        world,
        player,
        inventory,
        yaw,
        pitch,
        save_path,
        surfaces: HashMap::new(),
        cursor_locked: true,
        inventory_open: false,
        autosave_elapsed: 0.0,
        status_message,
    }
}

struct MenuState {
    worlds: Vec<std::path::PathBuf>,
    scroll: usize,
    message: Option<String>,
}

enum Screen {
    Menu,
    Game(Box<GameState>),
}

#[derive(Default)]
struct InputState {
    keys_down: HashSet<KeyCode>,
    keys_pressed: HashSet<KeyCode>,
    mouse_pos: (f32, f32),
    mouse_delta: (f32, f32),
    left_pressed: bool,
    right_pressed: bool,
    wheel: f32,
    ctrl_down: bool,
}

struct App {
    window: Option<Arc<Window>>,
    renderer: Option<Renderer>,
    atlas: FontAtlas,
    screen: Screen,
    menu: MenuState,
    input: InputState,
    last_frame: Instant,
}

impl App {
    fn new() -> Self {
        let (worlds, message) = match list_saved_worlds() {
            Ok(worlds) => (worlds, None),
            Err(error) => (Vec::new(), Some(format!("Could not read saved worlds: {error}"))),
        };
        Self {
            window: None,
            renderer: None,
            atlas: FontAtlas::new(),
            screen: Screen::Menu,
            menu: MenuState { worlds, scroll: 0, message },
            input: InputState::default(),
            last_frame: Instant::now(),
        }
    }

    fn window_size(&self) -> (f32, f32) {
        match &self.window {
            Some(window) => {
                let size = window.inner_size();
                (size.width.max(1) as f32, size.height.max(1) as f32)
            }
            None => (1280.0, 720.0),
        }
    }

    fn game_cursor_locked(&self) -> bool {
        matches!(&self.screen, Screen::Game(game) if game.cursor_locked && !game.inventory_open)
    }

    fn apply_cursor_from_state(&self) {
        let Some(window) = &self.window else { return };
        match &self.screen {
            Screen::Game(game) => {
                let locked = game.cursor_locked && !game.inventory_open;
                if locked {
                    if window.set_cursor_grab(CursorGrabMode::Locked).is_err() {
                        let _ = window.set_cursor_grab(CursorGrabMode::Confined);
                    }
                    let size = window.inner_size();
                    let _ = window.set_cursor_position(PhysicalPosition::new(
                        (size.width / 2) as i32,
                        (size.height / 2) as i32,
                    ));
                } else {
                    let _ = window.set_cursor_grab(CursorGrabMode::None);
                }
                window.set_cursor_visible(!locked);
            }
            Screen::Menu => {
                let _ = window.set_cursor_grab(CursorGrabMode::None);
                window.set_cursor_visible(true);
            }
        }
    }

    fn menu_layout(&self, height: f32) -> (f32, f32, usize, usize) {
        // (list_top, create_y, visible_count, max_scroll)
        let list_top = 270.0_f32;
        let create_y = height - 112.0;
        let row_step = 58.0_f32;
        let visible_count = ((create_y - list_top - 12.0) / row_step).floor().max(1.0) as usize;
        let max_scroll = self.menu.worlds.len().saturating_sub(visible_count);
        (list_top, create_y, visible_count, max_scroll)
    }

    fn update(&mut self, dt: f32) {
        match &mut self.screen {
            Screen::Menu => self.update_menu(),
            Screen::Game(_) => self.update_game(dt),
        }
    }

    fn update_menu(&mut self) {
        let (width, height) = self.window_size();
        let center_x = width * 0.5;
        let (list_top, create_y, visible_count, max_scroll) = self.menu_layout(height);

        if self.input.wheel < -0.5 || self.input.keys_pressed.contains(&KeyCode::ArrowDown) {
            self.menu.scroll = self.menu.scroll.saturating_add(1).min(max_scroll);
        } else if self.input.wheel > 0.5 || self.input.keys_pressed.contains(&KeyCode::ArrowUp) {
            self.menu.scroll = self.menu.scroll.saturating_sub(1);
        }
        self.menu.scroll = self.menu.scroll.min(max_scroll);

        let button_width = (width - 64.0).min(520.0).max(280.0);
        let row_step = 58.0_f32;
        let mut transition: Option<(std::path::PathBuf, Option<GameSave>)> = None;
        let mut invalid_world: Option<std::path::PathBuf> = None;
        let worlds = self.menu.worlds.clone();
        for (index, path) in worlds.iter().enumerate().skip(self.menu.scroll).take(visible_count) {
            let y = list_top + (index - self.menu.scroll) as f32 * row_step;
            if self.input.left_pressed && menu_button_hit(&self.input.mouse_pos, center_x, y, button_width, 48.0) {
                match GameSave::load(path) {
                    Ok(save) => transition = Some((path.clone(), Some(save))),
                    Err(error) => {
                        self.menu.message = Some(format!("Could not load {}: {error}", save_display_name(path)));
                        invalid_world = Some(path.clone());
                    }
                }
                break;
            }
        }
        if let Some(invalid) = invalid_world {
            self.menu.worlds.retain(|world| world != &invalid);
        }

        let create_clicked = self.input.left_pressed
            && menu_button_hit(&self.input.mouse_pos, center_x, create_y, button_width, 52.0);
        if transition.is_none() && (create_clicked || self.input.keys_pressed.contains(&KeyCode::KeyN)) {
            match create_new_world_save_path() {
                Ok(path) => transition = Some((path, None)),
                Err(error) => self.menu.message = Some(format!("Could not create a world: {error}")),
            }
        }

        if let Some((path, save)) = transition {
            self.screen = Screen::Game(Box::new(make_game(path, save)));
            self.apply_cursor_from_state();
        }
    }

    fn update_game(&mut self, dt: f32) {
        // Snapshot the transient input so the game state can be borrowed mutably.
        let keys_pressed = self.input.keys_pressed.clone();
        let keys_down = self.input.keys_down.clone();
        let mouse_delta = self.input.mouse_delta;
        let left_pressed = self.input.left_pressed;
        let right_pressed = self.input.right_pressed;
        let ctrl_down = self.input.ctrl_down;

        let Screen::Game(game) = &mut self.screen else { return };
        let mut cursor_dirty = false;

        game.autosave_elapsed += dt;
        let save_requested = keys_pressed.contains(&KeyCode::F5)
            || (ctrl_down && keys_pressed.contains(&KeyCode::KeyS));

        if keys_pressed.contains(&KeyCode::KeyE) {
            game.inventory_open = !game.inventory_open;
            game.cursor_locked = !game.inventory_open;
            cursor_dirty = true;
        }
        if !game.inventory_open && keys_pressed.contains(&KeyCode::Tab) {
            game.cursor_locked = !game.cursor_locked;
            cursor_dirty = true;
        }

        if !game.inventory_open {
            for (index, key) in [
                KeyCode::Digit1, KeyCode::Digit2, KeyCode::Digit3, KeyCode::Digit4, KeyCode::Digit5,
                KeyCode::Digit6, KeyCode::Digit7, KeyCode::Digit8, KeyCode::Digit9,
            ]
            .into_iter()
            .enumerate()
            {
                if keys_pressed.contains(&key) {
                    game.inventory.select_hotbar(index);
                }
            }
        } else if keys_pressed.contains(&KeyCode::KeyC) {
            game.status_message = match game.inventory.craft_once() {
                Some(stack) => format!("Crafted {} {}", stack.count, stack.item.display_name()),
                None => "Need an Oak Log or two Oak Planks to craft".to_owned(),
            };
        }

        if game.cursor_locked && !game.inventory_open {
            game.yaw += mouse_delta.0 * MOUSE_SENSITIVITY;
            game.pitch = (game.pitch - mouse_delta.1 * MOUSE_SENSITIVITY).clamp(-1.45, 1.45);
        }

        let mut forward_input = 0.0;
        let mut strafe_input = 0.0;
        if !game.inventory_open && keys_down.contains(&KeyCode::KeyW) {
            forward_input += 1.0;
        }
        if !game.inventory_open && keys_down.contains(&KeyCode::KeyS) {
            forward_input -= 1.0;
        }
        if !game.inventory_open && keys_down.contains(&KeyCode::KeyA) {
            strafe_input -= 1.0;
        }
        if !game.inventory_open && keys_down.contains(&KeyCode::KeyD) {
            strafe_input += 1.0;
        }

        let forward_x = game.yaw.sin();
        let forward_z = -game.yaw.cos();
        let right_x = game.yaw.cos();
        let right_z = game.yaw.sin();
        let move_x = forward_x * forward_input + right_x * strafe_input;
        let move_z = forward_z * forward_input + right_z * strafe_input;
        game.player.tick(
            &mut game.world,
            PlayerInput {
                move_x,
                move_z,
                jump: !game.inventory_open && keys_down.contains(&KeyCode::Space),
            },
            dt,
        );

        let eye = Vec3::new(
            game.player.position.x,
            game.player.position.y + 1.62,
            game.player.position.z,
        );
        let direction = view_direction(game.yaw, game.pitch);
        let hit = raycast(&mut game.world, eye, direction);

        let was_locked = game.cursor_locked && !game.inventory_open;
        if !was_locked && !game.inventory_open && left_pressed {
            game.cursor_locked = true;
            cursor_dirty = true;
        }

        if was_locked && !game.inventory_open && left_pressed {
            if let Some((block, _)) = hit {
                if let Some(existing) = game.world.get_block(block) {
                    if let Some(item) = ItemId::from_block(existing) {
                        let seed = game.world.seed();
                        let below_surface = block.y <= terrain_height(seed, block.x, block.z);
                        if game.inventory.can_add(item, 1)
                            && game.world.set_block(block, BlockId::Air).is_ok()
                        {
                            game.inventory.add(item, 1);
                            if below_surface {
                                refresh_surface(&mut game.world, &mut game.surfaces, seed, block.x, block.z);
                            }
                        } else if !game.inventory.can_add(item, 1) {
                            game.status_message = "Inventory is full".to_owned();
                        }
                    }
                }
            }
        }
        if was_locked && !game.inventory_open && right_pressed {
            if let Some((_, Some(place_at))) = hit {
                if let Some(block) = game.inventory.selected_block() {
                    if !block_overlaps_player(place_at, game.player.position) {
                        let seed = game.world.seed();
                        let below_surface =
                            place_at.y <= terrain_height(seed, place_at.x, place_at.z);
                        if game.world.set_block(place_at, block) == Ok(BlockId::Air) {
                            game.inventory.consume_selected_block();
                            if below_surface {
                                refresh_surface(&mut game.world, &mut game.surfaces, seed, place_at.x, place_at.z);
                            }
                        }
                    }
                }
            }
        }

        if save_requested || game.autosave_elapsed >= 60.0 {
            let save = GameSave::capture(&game.world, &game.player, &game.inventory, game.yaw, game.pitch);
            game.status_message = match save.write(&game.save_path) {
                Ok(()) => format!("World saved · {}", game.save_path.display()),
                Err(error) => format!("World save failed: {error}"),
            };
            game.autosave_elapsed = 0.0;
        }

        if cursor_dirty {
            // `game` (a &mut borrow of self.screen) is no longer used past
            // this point, so the immutable borrow in apply_* is accepted.
            self.apply_cursor_from_state();
        }
    }

    fn clear_transient_input(&mut self) {
        self.input.keys_pressed.clear();
        self.input.mouse_delta = (0.0, 0.0);
        self.input.left_pressed = false;
        self.input.right_pressed = false;
        self.input.wheel = 0.0;
    }

    fn render_frame(&mut self) {
        let (width, height) = self.window_size();
        match &mut self.screen {
            Screen::Menu => {
                let mut canvas = Canvas::default();
                build_menu_canvas(&self.menu, &self.input, width, height, &mut self.atlas, &mut canvas);
                if let Some(renderer) = &mut self.renderer {
                    renderer.render(&mut self.atlas, &[], &[], &canvas, rgba(18, 18, 18, 255), Mat4::IDENTITY);
                }
            }
            Screen::Game(game) => {
                let (scene, lines, canvas, view_proj) = build_game_render(game, width, height, &mut self.atlas);
                if let Some(renderer) = &mut self.renderer {
                    renderer.render(&mut self.atlas, &scene, &lines, &canvas, rgba(122, 174, 220, 255), view_proj);
                }
            }
        }
    }
}

fn menu_button_hit(mouse: &(f32, f32), center_x: f32, y: f32, width: f32, height: f32) -> bool {
    mouse.0 >= center_x - width * 0.5
        && mouse.0 <= center_x + width * 0.5
        && mouse.1 >= y
        && mouse.1 <= y + height
}

fn draw_menu_button(
    canvas: &mut Canvas,
    atlas: &mut FontAtlas,
    label: &str,
    center_x: f32,
    y: f32,
    width: f32,
    height: f32,
    hovered: bool,
) {
    let x = center_x - width * 0.5;
    let fill = if hovered { rgba(74, 155, 49, 255) } else { rgba(60, 133, 39, 255) };
    canvas.rect(x, y, width, height, fill);
    let border = rgba(137, 190, 115, 255);
    canvas.rect(x, y, width, 1.0, border);
    canvas.rect(x, y + height - 1.0, width, 1.0, border);
    canvas.rect(x, y, 1.0, height, border);
    canvas.rect(x + width - 1.0, y, 1.0, height, border);
    let text_width = atlas.measure(label, 20.0);
    atlas.draw_text(canvas, label, center_x - text_width * 0.5, y + height * 0.5 + 7.0, 20.0, rgba(255, 255, 255, 255));
}

fn build_menu_canvas(
    menu: &MenuState,
    input: &InputState,
    width: f32,
    height: f32,
    atlas: &mut FontAtlas,
    canvas: &mut Canvas,
) {
    let center_x = width * 0.5;
    canvas.rect(0.0, 0.0, width, height * 0.56, rgba(35, 35, 35, 255));

    let title = "MINECRAFT";
    let title_w = atlas.measure(title, 58.0);
    atlas.draw_text(canvas, title, center_x - title_w * 0.5, 145.0, 58.0, rgba(255, 255, 255, 255));
    let edition_line = "JAVA EDITION — REWRITTEN IN RUST";
    let edition_w = atlas.measure(edition_line, 22.0);
    atlas.draw_text(canvas, edition_line, center_x - edition_w * 0.5, 183.0, 22.0, rgba(176, 222, 153, 255));
    let subtitle = "No JVM required · Singleplayer · CoCo X Who?";
    let subtitle_w = atlas.measure(subtitle, 17.0);
    atlas.draw_text(canvas, subtitle, center_x - subtitle_w * 0.5, 218.0, 17.0, rgba(190, 190, 190, 255));
    let saved_label = format!("SAVED WORLDS · {}", menu.worlds.len());
    atlas.draw_text(canvas, &saved_label, center_x - 250.0, 254.0, 15.0, rgba(190, 190, 190, 255));

    let list_top = 270.0_f32;
    let create_y = height - 112.0;
    let row_step = 58.0_f32;
    let visible_count = ((create_y - list_top - 12.0) / row_step).floor().max(1.0) as usize;
    let button_width = (width - 64.0).min(520.0).max(280.0);

    for (index, path) in menu.worlds.iter().enumerate().skip(menu.scroll).take(visible_count) {
        let y = list_top + (index - menu.scroll) as f32 * row_step;
        let label = save_display_name(path);
        let hovered = menu_button_hit(&input.mouse_pos, center_x, y, button_width, 48.0);
        draw_menu_button(canvas, atlas, &label, center_x, y, button_width, 48.0, hovered);
    }

    if menu.worlds.is_empty() {
        atlas.draw_text(canvas, "No saved worlds yet. Create one to begin.", center_x - 190.0, list_top + 30.0, 16.0, rgba(160, 160, 160, 255));
    } else if menu.worlds.len() > visible_count {
        atlas.draw_text(canvas, "Scroll or use Up / Down to browse saved worlds", center_x - 190.0, create_y - 18.0, 13.0, rgba(160, 160, 160, 255));
    }

    let create_hovered = menu_button_hit(&input.mouse_pos, center_x, create_y, button_width, 52.0);
    draw_menu_button(canvas, atlas, "CREATE NEW WORLD", center_x, create_y, button_width, 52.0, create_hovered);

    if let Some(message) = &menu.message {
        atlas.draw_text(canvas, message, 24.0, height - 62.0, 14.0, rgba(230, 150, 120, 255));
    }
    atlas.draw_text(canvas, "Click a world to load · N creates a new world", center_x - 190.0, height - 36.0, 14.0, rgba(160, 160, 160, 255));
}

fn build_game_render(
    game: &mut GameState,
    width: f32,
    height: f32,
    atlas: &mut FontAtlas,
) -> (Vec<Vert3>, Vec<Vert3>, Canvas, Mat4) {
    let seed = game.world.seed();
    let mut scene: Vec<Vert3> = Vec::new();
    let center_x = game.player.position.x.floor() as i32;
    let center_z = game.player.position.z.floor() as i32;
    for z in (center_z - VIEW_RADIUS)..=(center_z + VIEW_RADIUS) {
        for x in (center_x - VIEW_RADIUS)..=(center_x + VIEW_RADIUS) {
            let (top_y, top_block) = *game
                .surfaces
                .entry((x, z))
                .or_insert_with(|| (terrain_height(seed, x, z), BlockId::Grass));
            if top_y < WORLD_MIN_Y || top_y >= WORLD_MAX_Y_EXCLUSIVE {
                continue;
            }
            add_cube(&mut scene, x, top_y, z, block_color(top_block));
            for y in (top_y + 1)..=(top_y + 24) {
                if let Some(block) = game.world.get_block(BlockPos { x, y, z }) {
                    if block != BlockId::Air {
                        add_cube(&mut scene, x, y, z, block_color(block));
                    }
                }
            }
            for (neighbor_x, neighbor_z) in [(x - 1, z), (x + 1, z), (x, z - 1), (x, z + 1)] {
                let (neighbor_y, _) = *game
                    .surfaces
                    .entry((neighbor_x, neighbor_z))
                    .or_insert_with(|| (terrain_height(seed, neighbor_x, neighbor_z), BlockId::Grass));
                let lower = neighbor_y.max(WORLD_MIN_Y - 1);
                for y in (lower + 1)..top_y {
                    if let Some(block) = game.world.get_block(BlockPos { x, y, z }) {
                        if block != BlockId::Air {
                            add_cube(&mut scene, x, y, z, block_color(block));
                        }
                    }
                }
            }
        }
    }

    let eye = Vec3::new(
        game.player.position.x,
        game.player.position.y + 1.62,
        game.player.position.z,
    );
    let direction = view_direction(game.yaw, game.pitch);
    let mut lines: Vec<Vert3> = Vec::new();
    if let Some((block, _)) = raycast(&mut game.world, eye, direction) {
        add_cube_wires(&mut lines, block.x, block.y, block.z);
    }

    let aspect = if height > 0.0 { width / height } else { 16.0 / 9.0 };
    let view = Mat4::look_at_rh(eye, eye + direction, Vec3::Y);
    let proj = perspective(70.0_f32.to_radians(), aspect, 0.05, 180.0);
    let view_proj = proj * view;

    let mut canvas = Canvas::default();
    draw_hud(game, width, height, atlas, &mut canvas);
    (scene, lines, canvas, view_proj)
}

fn draw_hud(game: &GameState, width: f32, height: f32, atlas: &mut FontAtlas, canvas: &mut Canvas) {
    let center_x = width * 0.5;
    let center_y = height * 0.5;
    let white = rgba(255, 255, 255, 255);
    canvas.rect(center_x - 6.0, center_y, 12.0, 1.5, white);
    canvas.rect(center_x, center_y - 6.0, 1.5, 12.0, white);

    atlas.draw_text(canvas, "MINECRAFT: JAVA EDITION (RUST REWRITE)", 20.0, 32.0, 22.0, white);
    let position_text = format!(
        "Position: {:.1}, {:.1}, {:.1}",
        game.player.position.x, game.player.position.y, game.player.position.z
    );
    atlas.draw_text(canvas, &position_text, 20.0, 54.0, 18.0, white);
    let help = if game.inventory_open {
        "E close  C craft  1-9 select hotbar"
    } else {
        "WASD move  Space jump  Mouse look  LMB mine  RMB place  E inventory  Tab cursor"
    };
    atlas.draw_text(canvas, help, 20.0, height - 22.0, 18.0, white);

    let slot_width = 48.0;
    let gap = 5.0;
    let total_width = slot_width * HOTBAR_SLOTS as f32 + gap * (HOTBAR_SLOTS - 1) as f32;
    let left = (width - total_width) * 0.5;
    let top = height - 86.0;
    for index in 0..HOTBAR_SLOTS {
        let x = left + index as f32 * (slot_width + gap);
        canvas.rect(x, top, slot_width, slot_width, rgba(25, 25, 25, 220));
        if let Some(stack) = game.inventory.slot(index) {
            canvas.rect(x + 10.0, top + 10.0, 28.0, 28.0, item_color(stack.item));
            atlas.draw_text(canvas, &stack.count.to_string(), x + 30.0, top + 45.0, 14.0, white);
        }
        let outline = if index == game.inventory.selected_hotbar() { white } else { rgba(128, 128, 128, 255) };
        canvas.rect(x, top, slot_width, 2.0, outline);
        canvas.rect(x, top + slot_width - 2.0, slot_width, 2.0, outline);
        canvas.rect(x, top, 2.0, slot_width, outline);
        canvas.rect(x + slot_width - 2.0, top, 2.0, slot_width, outline);
        atlas.draw_text(canvas, &format!("{}", index + 1), x + 3.0, top + 12.0, 14.0, white);
    }

    if !game.inventory_open && !game.cursor_locked {
        atlas.draw_text(canvas, "Click the game view to capture the mouse", 20.0, 82.0, 18.0, rgba(255, 255, 0, 255));
    }
    if game.inventory_open {
        draw_inventory(game, width, height, atlas, canvas);
    } else if !game.status_message.is_empty() {
        atlas.draw_text(canvas, &game.status_message, 20.0, 84.0, 18.0, rgba(255, 255, 0, 255));
    }
}

fn draw_inventory(game: &GameState, width: f32, height: f32, atlas: &mut FontAtlas, canvas: &mut Canvas) {
    let panel_width = 560.0;
    let panel_height = 360.0;
    let left = (width - panel_width) * 0.5;
    let top = (height - panel_height) * 0.5;
    canvas.rect(0.0, 0.0, width, height, rgba(0, 0, 0, 150));
    canvas.rect(left, top, panel_width, panel_height, rgba(36, 36, 36, 245));
    let border = rgba(211, 211, 211, 255);
    canvas.rect(left, top, panel_width, 2.0, border);
    canvas.rect(left, top + panel_height - 2.0, panel_width, 2.0, border);
    canvas.rect(left, top, 2.0, panel_height, border);
    canvas.rect(left + panel_width - 2.0, top, 2.0, panel_height, border);
    atlas.draw_text(canvas, "Inventory", left + 22.0, top + 32.0, 24.0, rgba(255, 255, 255, 255));

    let slot_width = 48.0;
    let gap = 6.0;
    let grid_left = left + 22.0;
    let grid_top = top + 54.0;
    for index in 0..INVENTORY_SLOTS {
        let col = index % 9;
        let row = index / 9;
        let x = grid_left + col as f32 * (slot_width + gap);
        let y = grid_top + row as f32 * (slot_width + gap);
        canvas.rect(x, y, slot_width, slot_width, rgba(21, 21, 21, 255));
        let selected = index < HOTBAR_SLOTS && index == game.inventory.selected_hotbar();
        let outline = if selected { rgba(255, 255, 255, 255) } else { rgba(128, 128, 128, 255) };
        canvas.rect(x, y, slot_width, 2.0, outline);
        canvas.rect(x, y + slot_width - 2.0, slot_width, 2.0, outline);
        canvas.rect(x, y, 2.0, slot_width, outline);
        canvas.rect(x + slot_width - 2.0, y, 2.0, slot_width, outline);
        if let Some(stack) = game.inventory.slot(index) {
            canvas.rect(x + 10.0, y + 10.0, 28.0, 28.0, item_color(stack.item));
            atlas.draw_text(canvas, &stack.count.to_string(), x + 30.0, y + 45.0, 14.0, rgba(255, 255, 255, 255));
        }
    }

    let selected_label = game
        .inventory
        .selected_item()
        .map(|item| format!("Selected: {} ×{}", item.display_name(), game.inventory.selected_count()))
        .unwrap_or_else(|| "Selected: empty".to_owned());
    atlas.draw_text(canvas, &selected_label, left + 22.0, top + panel_height - 58.0, 15.0, rgba(211, 211, 211, 255));
    atlas.draw_text(
        canvas,
        "C craft: 1 Oak Log → 4 Oak Planks  |  2 Oak Planks → 4 Sticks",
        left + 22.0,
        top + panel_height - 35.0,
        15.0,
        rgba(211, 211, 211, 255),
    );
    if !game.status_message.is_empty() {
        atlas.draw_text(canvas, &game.status_message, left + 22.0, top + panel_height - 12.0, 14.0, rgba(255, 255, 0, 255));
    }
}

// ---------------------------------------------------------------------------
// winit application wiring
// ---------------------------------------------------------------------------

impl ApplicationHandler for App {
    fn resumed(&mut self, event_loop: &ActiveEventLoop) {
        if self.window.is_some() {
            return;
        }
        let attrs = WindowAttributes::default()
            .with_title("Minecraft: Java Edition (Rust Rewrite) — CoCo X Who?")
            .with_inner_size(PhysicalSize::new(1280, 720));
        let window = match event_loop.create_window(attrs) {
            Ok(window) => Arc::new(window),
            Err(error) => {
                eprintln!("Could not create the game window: {error}");
                event_loop.exit();
                return;
            }
        };
        match Renderer::new(window.clone()) {
            Some(renderer) => {
                self.renderer = Some(renderer);
                self.window = Some(window);
            }
            None => {
                eprintln!("Could not initialize a graphics device (wgpu adapter request failed).");
                event_loop.exit();
            }
        }
    }

    fn window_event(
        &mut self,
        event_loop: &ActiveEventLoop,
        _window_id: WindowId,
        event: WindowEvent,
    ) {
        match event {
            WindowEvent::CloseRequested => event_loop.exit(),
            WindowEvent::Resized(size) => {
                if let Some(renderer) = &mut self.renderer {
                    renderer.resize(size);
                }
            }
            WindowEvent::KeyboardInput {
                event: KeyEvent { physical_key, state, .. },
                ..
            } => {
                if let PhysicalKey::Code(code) = physical_key {
                    match state {
                        ElementState::Pressed => {
                            self.input.keys_down.insert(code);
                            self.input.keys_pressed.insert(code);
                        }
                        ElementState::Released => {
                            self.input.keys_down.remove(&code);
                        }
                    }
                }
            }
            WindowEvent::MouseInput { state, button, .. } => {
                if state == ElementState::Pressed {
                    match button {
                        WinitMouseButton::Left => self.input.left_pressed = true,
                        WinitMouseButton::Right => self.input.right_pressed = true,
                        _ => {}
                    }
                }
            }
            WindowEvent::CursorMoved { position, .. } => {
                let pos = (position.x as f32, position.y as f32);
                self.input.mouse_pos = pos;
                if self.game_cursor_locked() {
                    if let Some(window) = &self.window {
                        let size = window.inner_size();
                        let center = (size.width as f32 * 0.5, size.height as f32 * 0.5);
                        self.input.mouse_delta.0 += pos.0 - center.0;
                        self.input.mouse_delta.1 += pos.1 - center.1;
                        let _ = window.set_cursor_position(PhysicalPosition::new(
                            center.0 as i32,
                            center.1 as i32,
                        ));
                    }
                }
            }
            WindowEvent::MouseWheel { delta, .. } => match delta {
                MouseScrollDelta::LineDelta(_, y) => self.input.wheel += y,
                MouseScrollDelta::PixelDelta(p) => self.input.wheel += (p.y / 50.0) as f32,
            },
            WindowEvent::ModifiersChanged(modifiers) => {
                self.input.ctrl_down = modifiers.state().control_key();
            }
            WindowEvent::Focused(false) => {
                self.input.keys_down.clear();
            }
            WindowEvent::RedrawRequested => {
                let dt = self.last_frame.elapsed().as_secs_f32().min(0.1);
                self.last_frame = Instant::now();
                self.update(dt);
                self.render_frame();
                self.clear_transient_input();
            }
            _ => {}
        }
    }

    fn about_to_wait(&mut self, _event_loop: &ActiveEventLoop) {
        if let Some(window) = &self.window {
            window.request_redraw();
        }
    }
}

fn main() {
    let event_loop = EventLoop::new().expect("create event loop");
    let mut app = App::new();
    event_loop.run_app(&mut app).expect("run event loop");
}
