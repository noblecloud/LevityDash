//! The sky engine: runs the Qt host's multi-pass protocol for `clouds.frag` (noise tile, light bake into a
//! 1152 x 2304 atlas, the frame reading the atlas as `tex`, contrail strokes) on wgpu. Shared by `skyjob` and,
//! later, the ring process. Python keeps every decision (what to bake, when, which segments); this only draws.
#![allow(dead_code)]
use anyhow::{Context, Result};
use serde::Deserialize;
use std::{cell::{Cell, RefCell}, collections::HashMap, sync::{Arc, Mutex, OnceLock}, time::Instant};

pub const SHADER: &str = include_str!("../../../src/LevityDash/lib/ui/frontends/PySide/canvas/shaders/clouds.frag");
pub const ATLAS: (u32, u32) = (1152, 2304);
pub const NOISE: (u32, u32) = (1152, 768);
pub const LIGHT_H: u32 = 768;
pub const PAGE2_ROW: u32 = 1536;
/// The fluid tile (`devtools/sky_clouds/make_fluid_tile.py`): 512 x 512 RGBA8, a periodic 3D field of 64 slices in 8 x 8 cells. Embedded like the shader.
const FLUID_PNG: &[u8] = include_bytes!("../../../src/LevityDash/lib/ui/frontends/PySide/canvas/shaders/fluid_tile.png");
pub const FLUID_SIZE: u32 = 512;
fn fluid_pixels() -> &'static Vec<u8> {
    static PX: OnceLock<Vec<u8>> = OnceLock::new();
    PX.get_or_init(|| {
        let img = image::load_from_memory_with_format(FLUID_PNG, image::ImageFormat::Png).expect("fluid_tile.png").to_rgba8();
        assert_eq!((img.width(), img.height()), (FLUID_SIZE, FLUID_SIZE));
        img.into_raw()
    })
}
/// `[Sky] cloud-fluid` in the job's data: data2.w = wind speed (0..3) + 4 * round(strength * 10), side view only (see clouds.frag). 0 = off.
pub fn fluid_level(d: &[f32]) -> i32 { if side_view() && d.len() > 7 && mode_of(d) != 1 { (d[7] / 4.0).floor() as i32 } else { 0 } }
const TILE: u32 = 32;  // the march's pieces are made of tiles this many pixels a side
fn gcd(a: u32, b: u32) -> u32 { if b == 0 { a } else { gcd(b, a % b) } }
const SLOT: u64 = 512;  // data1..4 at 0, the pass block at 256 (uniform offsets align to 256)

/// Replaces `QC_INCLUDE "customfrag.glsl"` (Qt's header: `tex` at binding 2 as a sampler2D, fragCoord, fragColor, data1..4).
/// naga wants a separate texture and sampler, so `tex` is a macro that builds the combined sampler where it is used.
/// fragCoord is the picture pixel the fragment belongs to, worked out from gl_FragCoord per pass (`map`: x origin,
/// y sign, y offset), so a sub-rectangle of the atlas sees the same coordinates Qt's canvas does.
/// `pph` (sx, sy, ox, oy) is the reprojection phase: a target pixel (i, j) stands for the picture pixel (sx*i + ox, sy*j + oy); (1,1,0,0) is the identity
/// (gl_FragCoord comes back bit for bit, so output without `--reproject` is unchanged) and the shader's data1.xy stays the full resolution.
const SHIM: &str = r#"#version 450
#define TAU 6.28318530718
#define SQRT2 1.41421356237
layout(location = 0) out vec4 fragColor;
layout(std140, set = 0, binding = 0) uniform Params { vec4 data1; vec4 data2; vec4 data3; vec4 data4; };
layout(std140, set = 0, binding = 1) uniform Pass { vec4 pc0; vec4 pc1; vec4 ptgt; vec4 pmap; vec4 pph; vec4 psky; };
layout(set = 0, binding = 2) uniform texture2D tex_t;
layout(set = 0, binding = 3) uniform sampler tex_s;
#define tex sampler2D(tex_t, tex_s)
#define fragCoord vec2(pph.x * (gl_FragCoord.x - 0.5) + 0.5 + pph.z - pmap.x, pmap.y * (pph.y * (gl_FragCoord.y - 0.5) + 0.5 + pph.w) + pmap.z)
const float globalAlpha = 1.0;
"#;

const VS: &str = r#"
struct P { c0: vec4<f32>, c1: vec4<f32>, tgt: vec4<f32>, map: vec4<f32> };
@group(0) @binding(1) var<uniform> pp: P;
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4<f32> {
    var c = array<vec2<f32>, 4>(pp.c0.xy, pp.c0.zw, pp.c1.xy, pp.c1.zw);
    let p = c[i];
    return vec4<f32>(p.x / pp.tgt.x * 2.0 - 1.0, 1.0 - p.y / pp.tgt.y * 2.0, 0.0, 1.0);
}
"#;

#[derive(Deserialize, Clone, Debug)]
pub struct Contrail { pub data: Vec<f32>, pub width: f32, pub a: [f32; 2], pub b: [f32; 2] }

#[derive(Deserialize, Clone, Debug)]
pub struct Job {
    #[serde(default)] pub name: String,
    pub pixels: [u32; 2],
    pub data: Vec<f32>,
    #[serde(default)] pub light: bool,
    #[serde(default)] pub flip: bool,
    #[serde(default)] pub contrails: Vec<Contrail>,
    #[serde(default)] pub reference: Option<String>,
}

/// Pass kinds, for the timings: noise tile, light page 1, light page 2, frame, contrail strokes.
pub const STAGES: [&str; 5] = ["noise", "light", "page2", "frame", "contrails"];

/// Per-stage times of one `render`: wall clock (submit + wait) in ms, and, when the adapter has timestamp queries, GPU ms summed over
/// the stage's render passes (`gpu_ok`; otherwise `gpu` stays 0 and the wall clock is all there is).
#[derive(Default, Clone, Debug)]
pub struct Timings { pub noise: f64, pub light: f64, pub page2: f64, pub frame: f64, pub contrails: f64, pub readback: f64, pub compile: f64, pub composite: f64,
                     pub gpu: [f64; 5], pub gpu_ok: bool, pub slices: u32,
                     /// The longest single submit + wait (wall ms) of this render, and the number of submits: the longest piece of GPU work the display had to wait behind.
                     pub max_chunk: f64, pub submits: u32,
                     /// The longest piece of the cloud march alone, and its number of pieces (0 with `piece_ms` off).
                     pub max_march: f64, pub marches: u32,
                     /// `""` without reprojection, `"reset"` for a full frame into the history, `"phase n/m"` for a reprojected frame.
                     pub repro: String }
impl Timings {
    pub fn wall(&self) -> [f64; 5] { [self.noise, self.light, self.page2, self.frame, self.contrails] }
    /// The largest single stage this frame (wall), what one frame's pass costs the UI thread at worst.
    pub fn worst_stage(&self) -> f64 { self.wall().iter().cloned().fold(0.0, f64::max) }
    pub fn line(&self) -> String {
        let w = self.wall(); let mut s = String::new();
        for i in 0..5 {
            if w[i] == 0.0 && self.gpu[i] == 0.0 { continue; }
            if self.gpu_ok { s += &format!("{} {:.0} (gpu {:.1}) ", STAGES[i], w[i], self.gpu[i]); } else { s += &format!("{} {:.0} ", STAGES[i], w[i]); }
        }
        let rp = if self.repro.is_empty() { String::new() } else { format!("[reproject {}] ", self.repro) };
        let march = if self.marches > 0 { format!(" (the march {:.0} ms of {})", self.max_march, self.marches) } else { String::new() };
        let mc = format!("longest piece {:.0} ms of {} submits{march}, ", self.max_chunk, self.submits);
        format!("{}{}{}readback {:.0} ms [{}] (pipelines {:.0} ms)", rp, s, mc, self.readback, if self.gpu_ok { "wall=submit+wait, gpu=timestamp queries" } else { "wall=submit+wait only, no timestamp queries" }, self.compile)
    }
}

/// How the frame's fragCoord y relates to the image rows: `false` (the default, what Qt's canvas gives and what the Qt references
/// match to 0.001/255) = rows from the top; `true` = y up (the old shim's `data1.y - gl_FragCoord.y`, which draws the sky upside down).
/// `uber`: one pipeline with the runtime mode switch (the old behaviour) instead of one per mode. `bake_slices`: voxel slices baked per
/// frame and page (0: the whole bake in one frame). `gpu_timing`: use timestamp queries when the device has them.
///
/// `reproject`: temporal reprojection of the frame pass (see `Reproject`); `None` = a full frame march every call, as before.
#[derive(Clone)]
pub struct Options { pub frame_y_up: bool, pub uber: bool, pub bake_slices: u32, pub gpu_timing: bool, pub reproject: Option<Reproject>,
                   /// GPU yielding: the long passes (the frame march, the light bake) are cut into `chunks` pieces, each its own submit + wait (1: one piece, as before;
                   /// the result is byte for byte the same), and the engine sleeps between pieces `max(yield_ms, yield_ratio * the piece's wall ms)`, so a display
                   /// sharing the GPU gets its own work in. 0 / 0 = back to back.
                   pub chunks: u32, pub yield_ratio: f32, pub yield_ms: f32,
                  /// Aim every piece of the march at this many ms instead of a fixed count (`march_pieces`; 0 off).
                  pub piece_ms: f32 }
impl Default for Options { fn default() -> Self { Self { frame_y_up: false, uber: false, bake_slices: 0, gpu_timing: true, reproject: None, chunks: 1, yield_ratio: 0.0, yield_ms: 0.0, piece_ms: 0.0 } } }

/// Temporal reprojection of the frame pass: each call marches only one of `phases` (4: the 2x2 checkerboard, a w/2 x h/2 target whose pixel
/// (i,j) is picture pixel (2i+ox, 2j+oy); 2: w/2 x h, columns) sub-pixel phases; the resolve pass writes those samples in place and takes the
/// other pixels from the history (zero motion compensation), clamped to the min/max of the surrounding new samples +- `eps` (0..1 units) and mixed
/// `blend` (0..1) of the way towards the interpolated new samples. The first frame, a size/phase change, a changed bake (atlas generation),
/// a changed sky parameter other than the clock, or `Engine::reproject_reset` marches one full frame into the history instead.
#[derive(Clone, Copy, Debug)]
pub struct Reproject { pub phases: u32, pub blend: f32, pub eps: f32 }
impl Default for Reproject { fn default() -> Self { Self { phases: 4, blend: 0.25, eps: 2.0 / 255.0 } } }
impl Reproject {
    /// (sx, sy) subsampling and the phase offsets in the order they are visited (the last two of 4 are the off-diagonal ones, so the
    /// frames in between never repeat a row or column).
    pub fn lattice(&self) -> ((u32, u32), &'static [(u32, u32)]) {
        if self.phases == 2 { ((2, 1), &[(0, 0), (1, 0)]) } else { ((2, 2), &[(0, 0), (1, 1), (1, 0), (0, 1)]) }
    }
}

const RESOLVE: &str = r#"
struct R { a: vec4<f32>, b: vec4<f32> };
@group(0) @binding(0) var<uniform> r: R;
@group(0) @binding(1) var newt: texture_2d<f32>;
@group(0) @binding(2) var hist: texture_2d<f32>;
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4<f32> {
    let p = vec2<f32>(f32((i << 1u) & 2u), f32(i & 2u));
    return vec4<f32>(p * 2.0 - 1.0, 0.0, 1.0);
}
struct O { @location(0) h: vec4<f32>, @location(1) f: vec4<f32> };
fn pm(a: i32, s: i32) -> i32 { return ((a % s) + s) % s; }
@fragment fn fs(@builtin(position) pos: vec4<f32>) -> O {
    let X = vec2<i32>(pos.xy);
    let s = vec2<i32>(r.a.xy);
    let o = vec2<i32>(r.a.zw);
    let d = X - o;
    let m = vec2<i32>(pm(d.x, s.x), pm(d.y, s.y));
    let l0 = (d - m) / s;
    let q = vec2<i32>(r.b.zw) - vec2<i32>(1);
    let c0 = clamp(l0, vec2<i32>(0), q);
    let c1 = clamp(l0 + vec2<i32>(select(0, 1, m.x > 0), select(0, 1, m.y > 0)), vec2<i32>(0), q);
    let n00 = textureLoad(newt, c0, 0);
    var out = n00;
    if (m.x != 0 || m.y != 0) {
        let n10 = textureLoad(newt, vec2<i32>(c1.x, c0.y), 0);
        let n01 = textureLoad(newt, vec2<i32>(c0.x, c1.y), 0);
        let n11 = textureLoad(newt, c1, 0);
        let mn = min(min(n00, n10), min(n01, n11)) - vec4<f32>(r.b.y);
        let mx = max(max(n00, n10), max(n01, n11)) + vec4<f32>(r.b.y);
        let hc = clamp(textureLoad(hist, X, 0), mn, mx);
        let w = vec2<f32>(m) / vec2<f32>(s);
        let nb = mix(mix(n00, n10, w.x), mix(n01, n11, w.x), w.y);
        out = mix(hc, nb, r.b.x);
    }
    return O(out, out);
}
"#;

/// History of the reprojected frame: two full-resolution textures (read one, write the other, swap) and the quarter-resolution march target.
struct Hist { w: u32, h: u32, cur: wgpu::Texture, cur_v: wgpu::TextureView, nxt: wgpu::Texture, nxt_v: wgpu::TextureView, q: (u32, u32), q_v: wgpu::TextureView,
              key: Vec<f32>, gen: u64, phases: u32, idx: usize }
/// What invalidates the reprojection history: the structure exactly (size, flags, view, cloud types, the clear window), the weather coarsely, the way the host's
/// own light-cache key does (sun to 2 degrees, wind angle to 0.5 rad, wind speed ignored, covers and storm to 0.1). The live host sends fresh data every
/// frame (the sun creeps, the wind jitters), and a key that compared them exactly reset the history every frame, which is a full march each time (lev 12-17: 650 ms
/// frames instead of 90). A small change is no problem for the history: it is clamped to the new samples and the three old phases are replaced within a cycle.
pub fn repro_key(d: &[f32]) -> Vec<f32> {
    let q = |x: f32, step: f32| (x / step).round();
    // sun to 2 degrees (it creeps 0.25 degrees a minute; the history lags by at most a phase cycle meanwhile), wind angle to 0.5 rad, wind speed not at all
    vec![d[0], d[1], d[2] % 4.0, d[3], d[12], d[13], d[14],
         q(d[4].to_degrees(), 2.0), q(d[5].to_degrees(), 2.0), q(d[6], 0.5), 0.0,
         q(d[8], 0.1), q(d[9], 0.1), q(d[10], 0.1), q(d[11] % 2.0, 0.1), (d[11] / 2.0).floor()]  // storm, then the parts switched off (data3.w = storm + 2 F)
}
struct ResolvePipe { pipe: wgpu::RenderPipeline, bgl: wgpu::BindGroupLayout, ubuf: wgpu::Buffer }

/// Compiles and caches one pipeline per (mode, NOISE_TILE). Cheap to clone (all handles), so a background thread can fill the same cache
/// the engine reads: `get` of a key someone else is compiling waits for that one instead of compiling twice.
#[derive(Clone)]
pub struct Compiler {
    dev: wgpu::Device, vs: wgpu::ShaderModule, layout: wgpu::PipelineLayout,
    pipes: Arc<Mutex<HashMap<(i32, bool), Arc<OnceLock<Arc<wgpu::RenderPipeline>>>>>>,
}
impl Compiler {
    /// `mode` -1 builds the uber shader (the mode read from data4 at run time).
    pub fn get(&self, mode: i32, tile: bool) -> (Arc<wgpu::RenderPipeline>, f64) {
        let cell = self.pipes.lock().unwrap().entry((mode, tile)).or_default().clone();
        let t = Instant::now();
        let p = cell.get_or_init(|| Arc::new(self.build(mode, tile))).clone();
        (p, t.elapsed().as_secs_f64() * 1000.0)
    }
    fn build(&self, mode: i32, tile: bool) -> wgpu::RenderPipeline {
        let fs = self.dev.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("clouds"),
            source: wgpu::ShaderSource::Glsl { shader: shader_source(tile, if mode >= 0 { Some(mode) } else { None }).into(), stage: wgpu::naga::ShaderStage::Fragment, defines: Default::default() } });
        let premul = wgpu::BlendState { color: wgpu::BlendComponent { src_factor: wgpu::BlendFactor::One, dst_factor: wgpu::BlendFactor::OneMinusSrcAlpha, operation: wgpu::BlendOperation::Add },
                                        alpha: wgpu::BlendComponent { src_factor: wgpu::BlendFactor::One, dst_factor: wgpu::BlendFactor::OneMinusSrcAlpha, operation: wgpu::BlendOperation::Add } };
        self.dev.create_render_pipeline(&wgpu::RenderPipelineDescriptor { label: None, layout: Some(&self.layout),
            vertex: wgpu::VertexState { module: &self.vs, entry_point: Some("vs"), compilation_options: Default::default(), buffers: &[] },
            fragment: Some(wgpu::FragmentState { module: &fs, entry_point: Some("main"), compilation_options: Default::default(),
                // Every pass draws over a cleared (transparent) target, where premultiplied blending leaves the shader's output exactly
                // as it is (bake passes store data in alpha, so the blend must be a no-op there): one pipeline per mode serves its passes and the strokes.
                targets: &[Some(wgpu::ColorTargetState { format: wgpu::TextureFormat::Rgba8Unorm, blend: Some(premul), write_mask: wgpu::ColorWrites::ALL })] }),
            primitive: wgpu::PrimitiveState { topology: wgpu::PrimitiveTopology::TriangleStrip, ..Default::default() }, depth_stencil: None, multisample: Default::default(), multiview: None, cache: None })
    }
    fn key(&self, data: &[f32], uber: bool) -> i32 { if uber { -1 } else { mode_of(data) } }
}

/// The (mode, tile) pipelines a job needs, as (label, mode).
pub fn modes_needed(job: &Job) -> Vec<i32> {
    let mut m = vec![mode_of(&job.data)];
    if job.light && light_request(&job.data) { m.push(5); m.push(mode_of(&bake_data(&job.data, false))); m.push(mode_of(&bake_data2(&job.data, false))); }
    for c in &job.contrails { m.push(mode_of(&c.data)); }
    m.sort(); m.dedup(); m
}

/// Timestamp queries for the passes of one encoder (2 per render pass), resolved at submit.
struct Ts { qs: wgpu::QuerySet, resolve: wgpu::Buffer, read: wgpu::Buffer, period: f32, cap: u32 }

/// A light bake spread over frames: back atlas filled `bake_slices` slices a frame (both pages), swapped in when all 96 are done.
struct Bake { next: u32, data: Vec<f32>, flip: bool, tile: bool }

pub struct Engine {
    pub dev: wgpu::Device, pub queue: wgpu::Queue, pub adapter: String,
    pub opts: Options,
    comp: Compiler, bgl: wgpu::BindGroupLayout, samp: wgpu::Sampler,
    ubuf: wgpu::Buffer, slots: u64,
    atlas: wgpu::Texture, atlas_v: wgpu::TextureView,
    back: wgpu::Texture, back_v: wgpu::TextureView,
    noise: wgpu::Texture, noise_v: wgpu::TextureView,
    dummy_v: wgpu::TextureView,
    /// the fluid tile as a texture of its own (a frame without the light picture), made when first asked for; `atlas_fluid`: the tile is in the front atlas' top rows
    fluid: Option<(wgpu::Texture, wgpu::TextureView)>, atlas_fluid: bool,
    tile_ms: Cell<f64>,  // what a march tile took lately (march_pieces)
    noise_key: Option<(bool, bool)>,
    frame: Option<(u32, u32, wgpu::Texture, wgpu::TextureView)>,
    readback: Option<(u64, wgpu::Buffer)>,
    pub baked_flip: Option<bool>,
    ts: Option<Ts>, ts_next: Cell<u32>, ts_used: RefCell<Vec<(usize, u32)>>,
    bake: Option<Bake>,
    hist: Option<Hist>, resolve: Option<ResolvePipe>, hist_reset: bool, sky_air: [f32; 4], atlas_gen: u64, atlas_swaps: u64,
    // the service's picture path (see `composite`, `render_trails`): the ground, the accumulated sky and its scratch, the trails box
    ground: Option<Tex>, accum: Option<Tex>, scratch: Option<Tex>, trail: Option<Tex>, blit: Option<Arc<Blit>>,
}

struct Tex { w: u32, h: u32, t: wgpu::Texture, v: wgpu::TextureView }
/// Fullscreen textured draws: `replace` (a copy, scaling with the sampler), `over` (premultiplied source-over) and `lerp` (src * c + dst * (1 - c), c the blend constant).
struct Blit { bgl: wgpu::BindGroupLayout, replace: wgpu::RenderPipeline, over: wgpu::RenderPipeline, holes: wgpu::RenderPipeline, lerp: wgpu::RenderPipeline }
const BLIT: &str = r#"
@group(0) @binding(0) var src: texture_2d<f32>;
@group(0) @binding(1) var smp: sampler;
struct V { @builtin(position) p: vec4<f32>, @location(0) uv: vec2<f32> };
@vertex fn vs(@builtin(vertex_index) i: u32) -> V {
    let p = vec2<f32>(f32((i << 1u) & 2u), f32(i & 2u)) * 2.0 - 1.0;
    return V(vec4<f32>(p, 0.0, 1.0), vec2<f32>(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5));
}
@fragment fn fs(v: V) -> @location(0) vec4<f32> { return textureSampleLevel(src, smp, v.uv, 0.0); }
"#;

/// The size of a trail canvas for a picture that needs `need` pixels, given the one already `have` (`skydraw.canvasExtent`: rounded up to STEP, kept while
/// big enough, grown only in the side that needs it, replaced by a snug one past SLACK times the area needed).
fn canvas_extent(need: (u32, u32), have: Option<(u32, u32)>) -> (u32, u32) {
    const STEP: u32 = 256; const SLACK: u64 = 4;
    let (w, h) = (need.0.max(1), need.1.max(1));
    let snug = ((w + STEP - 1) / STEP * STEP, (h + STEP - 1) / STEP * STEP);
    match have {
        None => snug,
        Some(hv) => {
            let grown = (snug.0.max(hv.0), snug.1.max(hv.1));
            if grown.0 as u64 * grown.1 as u64 > SLACK * snug.0 as u64 * snug.1 as u64 { snug } else { grown }
        }
    }
}

fn mk_tex(dev: &wgpu::Device, w: u32, h: u32, usage: wgpu::TextureUsages) -> (wgpu::Texture, wgpu::TextureView) {
    let t = dev.create_texture(&wgpu::TextureDescriptor { label: None, size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 }, mip_level_count: 1, sample_count: 1,
        dimension: wgpu::TextureDimension::D2, format: wgpu::TextureFormat::Rgba8Unorm, usage, view_formats: &[] });
    let v = t.create_view(&Default::default());
    (t, v)
}

/// Compile-time quality (`clouds.frag` `Q_*` names): the preset's defines, then any `LEVITY_SKYRENDER_DEFINES="Q_A=1,Q_B=2.5"` (a dev aid) on top. Qt never
/// defines them, so its shader is the default one. Set once before the first pipeline is built (`set_quality`); every pipeline of the process shares them.
static DEFINES: std::sync::OnceLock<Vec<(String, String)>> = std::sync::OnceLock::new();
fn defines() -> &'static [(String, String)] { DEFINES.get().map(|v| v.as_slice()).unwrap_or(&[]) }

/// The side view (`Q_HEAP`). Its pictures are opaque like the others, but their alpha channel says how much of the open sky is left at each pixel (255: no cloud), so
/// the host can put its stars behind the clouds; the client takes it off again (`skyclient.py`, `openSky` in the timings).
pub fn side_view() -> bool { defines().iter().any(|(k, v)| k == "Q_HEAP" && v == "1") }

/// What a quality preset defines (`high` is the shader's own values: nothing). The numbers are the measured cost/detail trade of `tools/skyrender/README.md`.
pub fn preset(name: &str) -> Option<Vec<(&'static str, &'static str)>> {
    Some(match name.trim().to_lowercase().as_str() {
        "" | "high" => vec![],
        "low" => PRESET_LOW.to_vec(),
        "medium" => PRESET_MEDIUM.to_vec(),
        "ultra" => PRESET_ULTRA.to_vec(),
        _ => return None,
    })
}
const PRESET_LOW: &[(&str, &str)] = &[("Q_STEPS_MID", "32"), ("Q_STEPS_LOW", "44"), ("Q_STEPS_LOW_FLAT", "28"), ("Q_DT_MAX", "0.2"), ("Q_SHADOW_STEPS", "3"),
    ("Q_CHEAP_FAR", "0.5"), ("Q_CU_FINE", "0"), ("Q_CU_OCT", "2"), ("Q_TEX_OCT", "2"), ("Q_FBM_MAX", "4"), ("Q_BILLOW_MAX", "4"), ("Q_CT_VIS", "5"), ("Q_CT_SUN", "2")];
const PRESET_MEDIUM: &[(&str, &str)] = &[("Q_STEPS_MID", "40"), ("Q_STEPS_LOW", "54"), ("Q_STEPS_LOW_FLAT", "34"), ("Q_SHADOW_STEPS", "4"), ("Q_CHEAP_FAR", "0.7"),
    ("Q_CU_OCT", "2"), ("Q_TEX_OCT", "2"), ("Q_CT_VIS", "6")];
const PRESET_ULTRA: &[(&str, &str)] = &[("Q_MARCH_MAX", "480"), ("Q_STEPS_MID", "72"), ("Q_STEPS_LOW", "96"), ("Q_STEPS_LOW_FLAT", "60"), ("Q_DT_MIN", "0.025"),
    ("Q_DT_MAX", "0.12"), ("Q_SHADOW_STEPS", "6"), ("Q_CHEAP_FAR", "0.95"), ("Q_CT_VIS", "10"), ("Q_CT_SUN", "4")];

/// Select the quality (`low|medium|high|ultra`, or empty) and the extra defines. Returns the defines applied, for the log; an unknown name is an error.
pub fn set_quality(name: &str, extra: &str) -> Result<Vec<(String, String)>> {
    let mut v: Vec<(String, String)> = preset(name).ok_or_else(|| anyhow::anyhow!("unknown quality {name:?} (low, medium, high or ultra)"))?.into_iter().map(|(k, x)| (k.to_string(), x.to_string())).collect();
    for item in extra.split(|c: char| c == ',' || c.is_whitespace()).filter(|t| !t.is_empty()) {
        let (k, x) = item.split_once('=').ok_or_else(|| anyhow::anyhow!("define {item:?} is not NAME=value"))?;
        anyhow::ensure!(k.starts_with("Q_") && k.chars().all(|c| c.is_ascii_alphanumeric() || c == '_'), "define {k:?}: only Q_ names of clouds.frag");
        anyhow::ensure!(x.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-'), "define {k}={x:?}: a number only");
        v.retain(|(n, _)| n != k);
        v.push((k.to_string(), x.to_string()));
    }
    let _ = DEFINES.set(v.clone());
    Ok(v)
}

/// The shader with the Qt header replaced by the shim. `mode` Some(n) defines `FORCE_MODE n` (clouds.frag then reads MODE as a constant
/// and the other passes' code is dead); None keeps the runtime switch on data4.x.
pub fn shader_source(noise_tile: bool, mode: Option<i32>) -> String {
    let mut out = String::new();
    for l in SHADER.lines() {
        if l.starts_with("#version") { continue; }
        if l.trim_start().starts_with("QC_INCLUDE") {
            out.push_str(SHIM);
            if noise_tile { out.push_str("#define NOISE_TILE\n"); }
            for (k, v) in defines() { out.push_str(&format!("#define {k} {v}\n")); }
            if let Some(m) = mode { out.push_str(&format!("#define FORCE_MODE {m}\n")); }
            continue;
        }
        out.push_str(l); out.push('\n');
    }
    out
}

fn mode_of(d: &[f32]) -> i32 { (d[12] as i32 / 100) % 10 }
fn flags_of(d: &[f32]) -> i32 { (d[3] / 100000.0).floor() as i32 }
fn set_flip(d1w: f32, flip: bool) -> f32 { let f = (d1w / 100000.0).floor() as i64; let low = d1w - (f as f32) * 100000.0; (((f & !2) | if flip { 2 } else { 0 }) as f32) * 100000.0 + low }

/// `skydraw.bakeData`: the bake mode (3, or 4 where the frame is mode 0) and the picture storage flag.
pub fn bake_data(d: &[f32], flip: bool) -> Vec<f32> {
    let mut o = d.to_vec(); let m = mode_of(d);
    o[3] = set_flip(d[3], flip); o[2] = d[2] % 4.0;
    o[12] = d[12] + 100.0 * ((if m == 2 { 3 } else { 4 }) - m) as f32; o
}
/// `skydraw.bakeData2`: mode 6 (7 where the frame is mode 0).
pub fn bake_data2(d: &[f32], flip: bool) -> Vec<f32> {
    let mut o = bake_data(d, flip); let m = mode_of(&o);
    o[12] += 100.0 * (6 + (m == 4) as i32 - m) as f32; o
}
/// `skydraw.noiseData`: mode 5.
pub fn noise_data(d: &[f32]) -> Vec<f32> { let mut o = d.to_vec(); o[12] += 100.0 * (5 - mode_of(d)) as f32; o }
/// `skydraw.frameData`, with the age added on to whatever the job already carries (`extra_age` seconds of T).
pub fn frame_data(d: &[f32], flip: bool, extra_age: f32) -> Vec<f32> {
    let mut o = d.to_vec();
    let wisp = d[2] % 4.0; let age = (d[2] / 4.0).floor() + (extra_age * 1000.0).round().max(0.0);
    o[2] = wisp + 4.0 * age; o[3] = set_flip(d[3], flip); o
}
/// `skydraw.lightRequest`: the frame asks for the cache (bit 0 of the flags, modes 0 and 2).
pub fn light_request(d: &[f32]) -> bool { flags_of(d) & 1 == 1 && matches!(mode_of(d), 0 | 2) }
pub fn wants_tile(d: &[f32]) -> bool { (flags_of(d) >> 6) & 1 == 1 }

/// Voxel slices per page: 12 columns x 8 rows of 96 x 48 cells, for each of the 2 layers (rows 0..383 and 384..767 of the page).
pub const SLICES: u32 = 96;
const CCOLS: u32 = 12; const CNX: u32 = 96; const CNY: u32 = 48; const LAYER_ROWS: u32 = 384;

impl Engine {
    pub fn new() -> Result<Self> {
        let instance = wgpu::Instance::new(&wgpu::InstanceDescriptor::default());
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions { power_preference: wgpu::PowerPreference::HighPerformance, ..Default::default() })).context("no GPU adapter")?;
        let info = adapter.get_info();
        let name = format!("{} ({:?}, {:?})", info.name, info.backend, info.device_type);
        // Timestamp queries only where the adapter has them; never required otherwise.
        let features = adapter.features() & wgpu::Features::TIMESTAMP_QUERY;
        let (dev, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor { required_features: features, ..Default::default() }))?;
        Self::with_device(dev, queue, name)
    }

    /// An engine on a device the caller already has (the whole-frame `engine` binary draws the sky on its own device).
    /// GPU timing is on when that device was created with `TIMESTAMP_QUERY`.
    pub fn with_device(dev: wgpu::Device, queue: wgpu::Queue, name: String) -> Result<Self> {
        let vs = dev.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("vs"), source: wgpu::ShaderSource::Wgsl(VS.into()) });
        let ent = |b: u32, ty: wgpu::BindingType| wgpu::BindGroupLayoutEntry { binding: b, visibility: wgpu::ShaderStages::VERTEX_FRAGMENT, ty, count: None };
        let ub = || wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: true, min_binding_size: None };
        let bgl = dev.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor { label: None, entries: &[
            ent(0, ub()), ent(1, ub()),
            ent(2, wgpu::BindingType::Texture { sample_type: wgpu::TextureSampleType::Float { filterable: true }, view_dimension: wgpu::TextureViewDimension::D2, multisampled: false }),
            ent(3, wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering)) ] });
        let layout = dev.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: None, bind_group_layouts: &[&bgl], push_constant_ranges: &[] });
        let samp = dev.create_sampler(&wgpu::SamplerDescriptor { mag_filter: wgpu::FilterMode::Linear, min_filter: wgpu::FilterMode::Linear, address_mode_u: wgpu::AddressMode::ClampToEdge, address_mode_v: wgpu::AddressMode::ClampToEdge, ..Default::default() });
        let comp = Compiler { dev: dev.clone(), vs, layout, pipes: Default::default() };
        Ok(Self::assemble(dev, queue, name, comp, bgl, samp))
    }

    /// Another engine (its own atlas, noise tile, frame, history and ground) on the same device with the same pipeline cache: a service session.
    /// Pipelines one session compiled are there for the others.
    pub fn sibling(&self) -> Self {
        let mut e = Self::assemble(self.dev.clone(), self.queue.clone(), self.adapter.clone(), self.comp.clone(), self.bgl.clone(), self.samp.clone());
        e.opts = self.opts.clone();
        e
    }

    fn assemble(dev: wgpu::Device, queue: wgpu::Queue, name: String, comp: Compiler, bgl: wgpu::BindGroupLayout, samp: wgpu::Sampler) -> Self {
        let slots = 4096; // passes per frame: a few bakes plus one stroke per contrail segment
        let ubuf = dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: slots * SLOT, usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        use wgpu::TextureUsages as U;
        let (atlas, atlas_v) = mk_tex(&dev, ATLAS.0, ATLAS.1, U::RENDER_ATTACHMENT | U::TEXTURE_BINDING | U::COPY_DST | U::COPY_SRC);
        let (back, back_v) = mk_tex(&dev, ATLAS.0, ATLAS.1, U::RENDER_ATTACHMENT | U::TEXTURE_BINDING | U::COPY_DST | U::COPY_SRC);
        let (noise, noise_v) = mk_tex(&dev, NOISE.0, NOISE.1, U::RENDER_ATTACHMENT | U::TEXTURE_BINDING | U::COPY_SRC);
        let (_d, dummy_v) = mk_tex(&dev, 1, 1, U::TEXTURE_BINDING);
        let ts = if dev.features().contains(wgpu::Features::TIMESTAMP_QUERY) {
            let cap = 4096u32;
            Some(Ts { qs: dev.create_query_set(&wgpu::QuerySetDescriptor { label: None, ty: wgpu::QueryType::Timestamp, count: cap }),
                      resolve: dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: cap as u64 * 8, usage: wgpu::BufferUsages::QUERY_RESOLVE | wgpu::BufferUsages::COPY_SRC, mapped_at_creation: false }),
                      read: dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: cap as u64 * 8, usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false }),
                      period: queue.get_timestamp_period(), cap })
        } else { None };
        Self { dev, queue, adapter: name, opts: Options::default(), comp, bgl, samp, ubuf, slots, atlas, atlas_v, back, back_v, noise, noise_v, dummy_v, fluid: None, atlas_fluid: false,
                  noise_key: None, tile_ms: Cell::new(0.0), frame: None, readback: None, baked_flip: None, ts, ts_next: Cell::new(0), ts_used: RefCell::new(Vec::new()), bake: None,
                  hist: None, resolve: None, hist_reset: false, sky_air: [0.0; 4], atlas_gen: 0, atlas_swaps: 0,
                  ground: None, accum: None, scratch: None, trail: None, blit: None }
    }

    /// Whether GPU timestamps will be taken (device has the feature and `opts.gpu_timing`).
    pub fn gpu_timing(&self) -> bool { self.ts.is_some() && self.opts.gpu_timing }

    /// A spread light bake is in progress (its slices land in the back atlas; the front one keeps being drawn from).
    pub fn baking(&self) -> bool { self.bake.is_some() }

    /// Compile every pipeline the job needs now, in parallel (one thread each), and say how long each took. A host calls this before the
    /// first frame (or `warm_async` to do it off-thread) so no frame pays for a compile.
    pub fn warm(&self, job: &Job) -> Vec<(String, f64)> {
        let tile = wants_tile(&job.data);
        let keys: Vec<i32> = if self.opts.uber { vec![-1] } else { modes_needed(job) };
        std::thread::scope(|s| {
            let hs: Vec<_> = keys.iter().map(|&m| { let c = &self.comp; s.spawn(move || (if m < 0 { "uber".to_string() } else { format!("mode {m}") }, c.get(m, tile).1)) }).collect();
            hs.into_iter().map(|h| h.join().unwrap()).collect()
        })
    }

    /// `warm` on a background thread; frames that run before it finishes wait only for the pipelines they themselves need.
    pub fn warm_async(&self, job: &Job) -> std::thread::JoinHandle<Vec<(String, f64)>> {
        let comp = self.comp.clone(); let tile = wants_tile(&job.data);
        let keys: Vec<i32> = if self.opts.uber { vec![-1] } else { modes_needed(job) };
        std::thread::spawn(move || keys.iter().map(|&m| (if m < 0 { "uber".to_string() } else { format!("mode {m}") }, comp.get(m, tile).1)).collect())
    }

    fn pipe(&self, data: &[f32], tile: bool, compile: &mut f64) -> Arc<wgpu::RenderPipeline> {
        let (p, ms) = self.comp.get(self.comp.key(data, self.opts.uber), tile);
        *compile += ms; p
    }

    fn write_slot(&self, slot: u64, data: &[f32], corners: [f32; 8], tgt: (u32, u32), map: [f32; 3], ph: [f32; 4]) {
        let mut v = [0f32; 88];
        v[..16].copy_from_slice(&data[..16]);
        v[64..72].copy_from_slice(&corners);
        v[72] = tgt.0 as f32; v[73] = tgt.1 as f32;
        v[76] = map[0]; v[77] = map[1]; v[78] = map[2];
        v[80..84].copy_from_slice(&ph);
        v[84..88].copy_from_slice(&self.sky_air);  // only the side view's contrail strokes read it (`psky`)
        self.queue.write_buffer(&self.ubuf, slot * SLOT, bytemuck::cast_slice(&v));
    }

    fn bind(&self, tex: &wgpu::TextureView) -> wgpu::BindGroup {
        self.dev.create_bind_group(&wgpu::BindGroupDescriptor { label: None, layout: &self.bgl, entries: &[
            wgpu::BindGroupEntry { binding: 0, resource: wgpu::BindingResource::Buffer(wgpu::BufferBinding { buffer: &self.ubuf, offset: 0, size: wgpu::BufferSize::new(64) }) },
            wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::Buffer(wgpu::BufferBinding { buffer: &self.ubuf, offset: 256, size: wgpu::BufferSize::new(96) }) },
            wgpu::BindGroupEntry { binding: 2, resource: wgpu::BindingResource::TextureView(tex) },
            wgpu::BindGroupEntry { binding: 3, resource: wgpu::BindingResource::Sampler(&self.samp) } ] })
    }

    /// Submit and wait; resolves and reads back the timestamps of the passes drawn into `enc`, adding them to `tm.gpu`.
    fn submit_wait(&self, mut enc: wgpu::CommandEncoder, tm: &mut Timings) -> f64 {
        let t_sub = Instant::now();
        let used = std::mem::take(&mut *self.ts_used.borrow_mut());
        let n = self.ts_next.replace(0);
        let ts = if n > 0 { self.ts.as_ref() } else { None };
        if let Some(ts) = ts {
            enc.resolve_query_set(&ts.qs, 0..n, &ts.resolve, 0);
            enc.copy_buffer_to_buffer(&ts.resolve, 0, &ts.read, 0, n as u64 * 8);
        }
        self.queue.submit([enc.finish()]);
        if let Some(ts) = ts {
            let sl = ts.read.slice(..n as u64 * 8);
            sl.map_async(wgpu::MapMode::Read, |r| r.expect("map ts"));
            self.dev.poll(wgpu::PollType::Wait).ok();
            {
                let m = sl.get_mapped_range();
                let q: &[u64] = bytemuck::cast_slice(&m);
                for (stage, i) in used { let (a, b) = (q[i as usize], q[i as usize + 1]); tm.gpu[stage] += b.saturating_sub(a) as f64 * ts.period as f64 * 1e-6; }
            }
            ts.read.unmap();
            tm.gpu_ok = true;
        } else { self.dev.poll(wgpu::PollType::Wait).ok(); }
        let ms = t_sub.elapsed().as_secs_f64() * 1000.0;
        tm.max_chunk = tm.max_chunk.max(ms); tm.submits += 1;
        ms
    }

    /// Sleep between two pieces of GPU work: `max(yield_ms, yield_ratio * chunk_ms)` (nothing with the defaults).
    fn yield_gpu(&self, chunk_ms: f64) {
        let ms = (self.opts.yield_ms as f64).max(self.opts.yield_ratio as f64 * chunk_ms);
        if ms > 0.0 && ms.is_finite() { std::thread::sleep(std::time::Duration::from_secs_f64(ms.min(2000.0) / 1000.0)); }
    }

    /// `n` (`opts.chunks`, at most the row count) bands of the rows `y0..y1`, as even as possible.
    fn bands(&self, y0: u32, y1: u32) -> Vec<(u32, u32)> {
        let rows = y1.saturating_sub(y0); let n = self.opts.chunks.max(1).min(rows.max(1));
        (0..n).map(|i| (y0 + rows * i / n, y0 + rows * (i + 1) / n)).filter(|(a, b)| b > a).collect()
    }
    /// One draw of the shader into `rect` (x0,y0,x1,y1 in memory pixels of the target) with the given fragCoord map. `stage` indexes `STAGES`.
    fn draw(&self, enc: &mut wgpu::CommandEncoder, pipe: &wgpu::RenderPipeline, target: &wgpu::TextureView, tsize: (u32, u32), clear: bool, tex: &wgpu::TextureView,
            slot: u64, data: &[f32], corners: [f32; 8], map: [f32; 3], stage: usize) {
        self.draw_ph(enc, pipe, target, tsize, clear, tex, slot, data, corners, map, [1.0, 1.0, 0.0, 0.0], stage)
    }

    fn ts_writes(&self, stage: usize) -> Option<wgpu::RenderPassTimestampWrites<'_>> {
        match &self.ts {
            Some(ts) if self.opts.gpu_timing && self.ts_next.get() + 2 <= ts.cap => {
                let i = self.ts_next.get(); self.ts_next.set(i + 2); self.ts_used.borrow_mut().push((stage, i));
                Some(wgpu::RenderPassTimestampWrites { query_set: &ts.qs, beginning_of_pass_write_index: Some(i), end_of_pass_write_index: Some(i + 1) })
            }
            _ => None }
    }

    /// `draw` with a reprojection phase `ph` (sx, sy, ox, oy): target pixel (i,j) is picture pixel (sx*i+ox, sy*j+oy).
    fn draw_ph(&self, enc: &mut wgpu::CommandEncoder, pipe: &wgpu::RenderPipeline, target: &wgpu::TextureView, tsize: (u32, u32), clear: bool, tex: &wgpu::TextureView,
            slot: u64, data: &[f32], corners: [f32; 8], map: [f32; 3], ph: [f32; 4], stage: usize) {
        self.write_slot(slot, data, corners, tsize, map, ph);
        let bind = self.bind(tex);
        let tsw = self.ts_writes(stage);
        let mut p = enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None,
            color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: target, resolve_target: None,
                ops: wgpu::Operations { load: if clear { wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT) } else { wgpu::LoadOp::Load }, store: wgpu::StoreOp::Store } })],
            depth_stencil_attachment: None, timestamp_writes: tsw, occlusion_query_set: None });
        p.set_pipeline(pipe);
        p.set_bind_group(0, &bind, &[(slot * SLOT) as u32, (slot * SLOT) as u32]);
        let (x0, y0, x1, y1) = (corners[0].min(corners[2]).min(corners[4]).min(corners[6]).floor().max(0.0), corners[1].min(corners[3]).min(corners[5]).min(corners[7]).floor().max(0.0),
                                corners[0].max(corners[2]).max(corners[4]).max(corners[6]).ceil().min(tsize.0 as f32), corners[1].max(corners[3]).max(corners[5]).max(corners[7]).ceil().min(tsize.1 as f32));
        if x1 > x0 && y1 > y0 { p.set_scissor_rect(x0 as u32, y0 as u32, (x1 - x0) as u32, (y1 - y0) as u32); p.draw(0..4, 0..1); }
    }

    /// Chunk `k` of `n` of a full-target draw: the target cut into TILE x TILE tiles, tile (tx, ty) belongs to chunk (tx + 5 ty) % n, so every chunk
    /// draws tiles from all over the picture and the pieces cost about the same (contiguous bands do not: the cost is in the cloud, and a band
    /// with the cumulus in it takes most of the frame, which is why a piece on lev stayed at 150 ms with 8 bands). The first chunk (`clear`)
    /// clears the whole target; the others load it. Same uniforms and the same fragCoord map as `draw_ph` over the whole rect, so the picture is identical.
    fn draw_chunk(&self, enc: &mut wgpu::CommandEncoder, pipe: &wgpu::RenderPipeline, target: &wgpu::TextureView, tsize: (u32, u32), clear: bool, tex: &wgpu::TextureView,
            slot: u64, data: &[f32], map: [f32; 3], ph: [f32; 4], stage: usize, k: u32, n: u32) {
        self.write_slot(slot, data, Self::rect(0.0, 0.0, tsize.0 as f32, tsize.1 as f32), tsize, map, ph);
        let bind = self.bind(tex);
        let tsw = self.ts_writes(stage);
        let mut p = enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None,
            color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: target, resolve_target: None,
                ops: wgpu::Operations { load: if clear { wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT) } else { wgpu::LoadOp::Load }, store: wgpu::StoreOp::Store } })],
            depth_stencil_attachment: None, timestamp_writes: tsw, occlusion_query_set: None });
        p.set_pipeline(pipe);
        p.set_bind_group(0, &bind, &[(slot * SLOT) as u32, (slot * SLOT) as u32]);
        let (nx, ny) = ((tsize.0 + TILE - 1) / TILE, (tsize.1 + TILE - 1) / TILE);
        for ty in 0..ny { for tx in 0..nx {
            if n > 1 && (tx + 5 * ty) % n != k { continue; }
            let (x, y) = (tx * TILE, ty * TILE);
            p.set_scissor_rect(x, y, TILE.min(tsize.0 - x), TILE.min(tsize.1 - y));
            p.draw(0..4, 0..1);
        } }
    }

    /// The whole march in pieces of about `opts.piece_ms` each, all submitted, a pause after every one. A fixed number of pieces makes them as long as the
    /// frame is heavy: a storm's are three times a fair day's, and a frame without history (four times the pixels) four times a reprojected one's.
    /// Here a tile is the unit: how long one takes is measured on every piece and kept between frames, and the next piece gets as many as fit.
    /// The tiles are small and taken in golden-ratio strides over the picture, so neighbours in a cloud do not end up in one piece, and a piece is never
    /// less than `LEAST` of them: a GPU (and llvmpipe more so) runs a lone tile so badly that the next piece would be sized smaller still. Same pixels as `draw_chunk`.
    fn march_pieces(&self, pipe: &wgpu::RenderPipeline, target: &wgpu::TextureView, tsize: (u32, u32), tex: &wgpu::TextureView, slot: u64, data: &[f32],
                    map: [f32; 3], ph: [f32; 4], tm: &mut Timings) {
        self.write_slot(slot, data, Self::rect(0.0, 0.0, tsize.0 as f32, tsize.1 as f32), tsize, map, ph);
        let bind = self.bind(tex);
        const TILE: u32 = 16;
        const LEAST: u32 = 16;
        let (nx, ny) = ((tsize.0 + TILE - 1) / TILE, (tsize.1 + TILE - 1) / TILE);
        let total = nx * ny;
        let mut stride = ((total as f64 * 0.618) as u32).max(1);
        while gcd(stride, total) != 1 { stride += 1; }
        let (goal, mut done, mut last) = (self.opts.piece_ms as f64, 0u32, 0u32);
        while done < total {
            let est = self.tile_ms.get();
            // nothing measured yet: a small piece first; and never more than twice the last one, a clear corner says little about the cloud
            let mut m = if est > 0.0 { (goal / est) as u32 } else { total / 64 };
            if last > 0 { m = m.min(last * 2); }
            let m = m.max(LEAST).min(total - done);
            let mut enc = self.dev.create_command_encoder(&Default::default());
            {
                let mut p = enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None,
                    color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: target, resolve_target: None,
                        ops: wgpu::Operations { load: if done == 0 { wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT) } else { wgpu::LoadOp::Load }, store: wgpu::StoreOp::Store } })],
                    depth_stencil_attachment: None, timestamp_writes: self.ts_writes(3), occlusion_query_set: None });
                p.set_pipeline(pipe);
                p.set_bind_group(0, &bind, &[(slot * SLOT) as u32, (slot * SLOT) as u32]);
                for i in done..done + m {
                    let t = (i as u64 * stride as u64 % total as u64) as u32;
                    let (x, y) = (t % nx * TILE, t / nx * TILE);
                    p.set_scissor_rect(x, y, TILE.min(tsize.0 - x), TILE.min(tsize.1 - y));
                    p.draw(0..4, 0..1);
                }
            }
            let ms = self.submit_wait(enc, tm);
            tm.max_march = tm.max_march.max(ms); tm.marches += 1;
            // up faster than down: too short a piece costs a little time, too long a one holds the display up (a last scrap of a piece says nothing)
            let one = ms / m as f64;
            if est <= 0.0 { self.tile_ms.set(one) } else if m >= LEAST { self.tile_ms.set(est + (one - est) * if one > est { 0.6 } else { 0.25 }) }
            done += m; last = m;
            self.yield_gpu(ms);
        }
    }

    /// The number of chunks for a pass of `rows` rows (`opts.chunks`, at least 1).
    fn n_chunks(&self) -> u32 { self.opts.chunks.max(1) }

    fn rect(x0: f32, y0: f32, x1: f32, y1: f32) -> [f32; 8] { [x0, y0, x1, y0, x0, y1, x1, y1] }

    /// Memory rows of the atlas for the canvas rows `y0..y0+LIGHT_H`, and the fragCoord map of the atlas.
    fn atlas_region(flip: bool, y0: u32) -> ([f32; 8], [f32; 3]) {
        if flip { let m = ATLAS.1 - y0 - LIGHT_H; (Self::rect(0.0, m as f32, ATLAS.0 as f32, (m + LIGHT_H) as f32), [0.0, -1.0, ATLAS.1 as f32]) }
        else { (Self::rect(0.0, y0 as f32, ATLAS.0 as f32, (y0 + LIGHT_H) as f32), [0.0, 1.0, 0.0]) }
    }

    /// The atlas cells of slices `c0..c1` (columns, one slice row `row`) of `layer` on the page at canvas row `y0`: the memory rect and the same
    /// fragCoord map `atlas_region` gives, so those pixels get exactly the coordinates (and so the values) the whole-page draw gives them.
    fn slice_region(flip: bool, y0: u32, layer: u32, row: u32, c0: u32, c1: u32) -> ([f32; 8], [f32; 3]) {
        let y = y0 + layer * LAYER_ROWS + row * CNY;
        let m = if flip { ATLAS.1 - y - CNY } else { y };
        (Self::rect((c0 * CNX) as f32, m as f32, (c1 * CNX) as f32, (m + CNY) as f32), if flip { [0.0, -1.0, ATLAS.1 as f32] } else { [0.0, 1.0, 0.0] })
    }

    /// Render one frame of the protocol. `rebake`: bake the light grid (and its second page) into the atlas first (the first frame always does
    /// when `job.light`); `t_extra`: seconds since the bake, in sky time. Returns RGBA8 pixels, rows from the top.
    ///
    /// With `opts.bake_slices` N > 0 a rebake after the first one is spread: this call starts it (snapshot of `job.data`) and does N slices of
    /// each page; every later call does the next N, and the one that finishes swaps the back atlas in. The frame keeps drawing from the old
    /// atlas until then. `t_extra` should count from the call that asked for the rebake (the snapshot's time), as for an all-at-once bake.
    pub fn render(&mut self, job: &Job, rebake: bool, t_extra: f32) -> Result<(Vec<u8>, Timings)> {
        self.render_opt(job, rebake, t_extra, true)
    }

    /// Like `render` but leaves the frame on the GPU (see `frame_texture`, COPY_SRC) and returns no pixels.
    pub fn render_gpu(&mut self, job: &Job, rebake: bool, t_extra: f32) -> Result<Timings> {
        self.render_opt(job, rebake, t_extra, false).map(|r| r.1)
    }

    pub fn frame_texture(&self) -> Option<&wgpu::Texture> { self.frame.as_ref().map(|f| &f.2) }

    fn render_opt(&mut self, job: &Job, rebake: bool, t_extra: f32, read: bool) -> Result<(Vec<u8>, Timings)> {
        let mut tm = Timings::default();
        anyhow::ensure!(job.data.len() == 16, "data needs 16 floats");
        let r = self.render_inner(job, rebake, t_extra, &mut tm, read);
        r.map(|p| (p, tm))
    }

    /// The fluid tile as a texture of its own (for a frame that reads no light picture).
    fn fluid_view(&mut self) -> wgpu::TextureView {
        if self.fluid.is_none() {
            use wgpu::TextureUsages as U;
            let (t, v) = mk_tex(&self.dev, FLUID_SIZE, FLUID_SIZE, U::TEXTURE_BINDING | U::COPY_DST);
            self.queue.write_texture(wgpu::TexelCopyTextureInfo { texture: &t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All }, fluid_pixels(),
                wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(FLUID_SIZE * 4), rows_per_image: Some(FLUID_SIZE) }, wgpu::Extent3d { width: FLUID_SIZE, height: FLUID_SIZE, depth_or_array_layers: 1 });
            self.fluid = Some((t, v));
        }
        self.fluid.as_ref().unwrap().1.clone()
    }

    /// The fluid tile into the top 512 rows of the front atlas (canvas rows 0..511; a picture stored bottom up gets the rows mirrored at the bottom, as the shader reads them).
    fn atlas_put_fluid(&mut self, flip: bool) {
        let px = fluid_pixels();
        let (data, y0): (Vec<u8>, u32) = if flip {
            let row = (FLUID_SIZE * 4) as usize;
            (px.chunks(row).rev().flatten().cloned().collect(), ATLAS.1 - FLUID_SIZE)
        } else { (px.clone(), 0) };
        self.queue.write_texture(wgpu::TexelCopyTextureInfo { texture: &self.atlas, mip_level: 0, origin: wgpu::Origin3d { x: 0, y: y0, z: 0 }, aspect: wgpu::TextureAspect::All }, &data,
            wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(FLUID_SIZE * 4), rows_per_image: Some(FLUID_SIZE) }, wgpu::Extent3d { width: FLUID_SIZE, height: FLUID_SIZE, depth_or_array_layers: 1 });
        self.atlas_fluid = true;
    }

    /// Whole bake into the front atlas in one go (the first bake, a flip change, or `bake_slices` 0).
    fn bake_all(&mut self, job: &Job, tile: bool, tm: &mut Timings, next: &dyn Fn() -> u64) {
        let flip = job.flip;
        if side_view() {
            // The side view's clouds light themselves; all they read from the atlas is the noise tile, which never changes.
            let t = Instant::now();
            let mut enc = self.dev.create_command_encoder(&Default::default());
            drop(enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None, color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: &self.atlas_v, resolve_target: None,
                ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store } })], depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None }));
            self.copy_noise(&mut enc, flip, false);
            self.submit_wait(enc, tm);
            self.atlas_fluid = false;
            tm.light += t.elapsed().as_secs_f64() * 1000.0;
            self.baked_flip = Some(flip); self.atlas_gen += 1;
            return;
        }
        let (d1, d2) = (bake_data(&job.data, flip), bake_data2(&job.data, flip));
        let (p1, p2) = (self.pipe(&d1, tile, &mut tm.compile), self.pipe(&d2, tile, &mut tm.compile));
        let (atlas_v, noise_v) = (self.atlas_v.clone(), self.noise_v.clone());
        // each page in `chunks` bands of rows (one submit each, a pause between); the bands are sub-rectangles of the page's rectangle with its fragCoord map
        for (page, (y0, d, p, stage)) in [(0u32, &d1, &p1, 1usize), (PAGE2_ROW, &d2, &p2, 2usize)].into_iter().enumerate() {
            let t = Instant::now();
            let (c, m) = Self::atlas_region(flip, y0);
            let bands = self.bands(c[1] as u32, c[5] as u32);
            for (i, (a, b)) in bands.iter().enumerate() {
                let mut enc = self.dev.create_command_encoder(&Default::default());
                if i == 0 {
                    if page == 0 {
                        // clear the whole atlas, then the light page, the noise copy and the second page go in over the clear
                        drop(enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None, color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: &atlas_v, resolve_target: None,
                            ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store } })], depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None }));
                    } else { self.copy_noise(&mut enc, flip, false); }
                }
                self.draw(&mut enc, p, &atlas_v, ATLAS, false, &noise_v, next(), d, Self::rect(0.0, *a as f32, ATLAS.0 as f32, *b as f32), m, stage);
                let ms = self.submit_wait(enc, tm);
                if i + 1 < bands.len() || page == 0 { self.yield_gpu(ms); }
            }
            let ms = t.elapsed().as_secs_f64() * 1000.0;
            if page == 0 { tm.light += ms } else { tm.page2 += ms }
        }
        self.baked_flip = Some(flip); self.atlas_gen += 1;
    }

    /// The noise tile into the middle page of the front (or back) atlas.
    fn copy_noise(&self, enc: &mut wgpu::CommandEncoder, flip: bool, back: bool) {
        let m_noise = if flip { ATLAS.1 - 768 - LIGHT_H } else { 768 };
        enc.copy_texture_to_texture(
            wgpu::TexelCopyTextureInfo { texture: &self.noise, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
            wgpu::TexelCopyTextureInfo { texture: if back { &self.back } else { &self.atlas }, mip_level: 0, origin: wgpu::Origin3d { x: 0, y: m_noise, z: 0 }, aspect: wgpu::TextureAspect::All },
            wgpu::Extent3d { width: NOISE.0, height: NOISE.1, depth_or_array_layers: 1 });
    }

    /// Start a spread bake: clear the back atlas and put the noise tile in it.
    fn bake_start(&mut self, job: &Job, tile: bool, tm: &mut Timings) {
        let t = Instant::now();
        let mut enc = self.dev.create_command_encoder(&Default::default());
        drop(enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None, color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: &self.back_v, resolve_target: None,
            ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store } })], depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None }));
        self.copy_noise(&mut enc, job.flip, true);
        self.submit_wait(enc, tm);
        tm.light += t.elapsed().as_secs_f64() * 1000.0;
        self.bake = Some(Bake { next: 0, data: job.data.clone(), flip: job.flip, tile });
    }

    /// The next `bake_slices` slices of both pages into the back atlas; the last ones swap it in.
    fn bake_advance(&mut self, tm: &mut Timings, next: &dyn Fn() -> u64) {
        let (k0, data, flip, tile) = { let b = self.bake.as_ref().unwrap(); (b.next, b.data.clone(), b.flip, b.tile) };
        let k1 = (k0 + self.opts.bake_slices.max(1)).min(SLICES);
        let (d1, d2) = (bake_data(&data, flip), bake_data2(&data, flip));
        let (p1, p2) = (self.pipe(&d1, tile, &mut tm.compile), self.pipe(&d2, tile, &mut tm.compile));
        let noise_v = self.noise_v.clone(); let back_v = self.back_v.clone();
        for (page, (y0, d, p, stage)) in [(0u32, &d1, &p1, 1usize), (PAGE2_ROW, &d2, &p2, 2usize)].into_iter().enumerate().map(|(i, x)| (i, x)) {
            let _ = page;
            let t = Instant::now();
            // the slices k0..k1 in `chunks` groups, one submit each
            for (g0, g1) in self.bands(k0, k1) {
                let mut enc = self.dev.create_command_encoder(&Default::default());
                let mut k = g0;
                while k < g1 {                                  // runs of slices within one slice row are one rectangle
                    let row = k / CCOLS; let c0 = k % CCOLS;
                    let c1 = (g1 - row * CCOLS).min(CCOLS);
                    for layer in 0..2 {
                        let (c, m) = Self::slice_region(flip, y0, layer, row, c0, c1);
                        self.draw(&mut enc, p, &back_v, ATLAS, false, &noise_v, next(), d, c, m, stage);
                    }
                    k = row * CCOLS + c1;
                }
                let ms = self.submit_wait(enc, tm);
                self.yield_gpu(ms);
            }
            let ms = t.elapsed().as_secs_f64() * 1000.0;
            if stage == 1 { tm.light += ms } else { tm.page2 += ms }
        }
        tm.slices = k1 - k0;
        if k1 >= SLICES {
            std::mem::swap(&mut self.atlas, &mut self.back); std::mem::swap(&mut self.atlas_v, &mut self.back_v);
            self.baked_flip = Some(flip); self.bake = None; self.atlas_swaps += 1; // a spread rebake swaps in under the history: it refreshes within a phase cycle, no reset
        } else { self.bake.as_mut().unwrap().next = k1; }
    }

    /// The end of a full frame march into the history: copy the picture into the history and submit the last band's encoder.
    fn reset_tail(&mut self, mut enc: wgpu::CommandEncoder, w: u32, h: u32, key: Vec<f32>, phases: usize, reason: String, tm: &mut Timings) {
        let hs = self.hist.as_mut().unwrap();
        enc.copy_texture_to_texture(
            wgpu::TexelCopyTextureInfo { texture: &self.frame.as_ref().unwrap().2, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
            wgpu::TexelCopyTextureInfo { texture: &hs.cur, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 });
        hs.key = key; hs.gen = self.atlas_gen; hs.idx = 1 % phases;
        self.hist_reset = false;
        tm.repro = format!("reset:{reason}");
        self.submit_wait(enc, tm);
    }

    /// Forget the reprojection history: the next frame marches in full (as after a bake change).
    pub fn reproject_reset(&mut self) { self.hist_reset = true; }

    /// Create the reprojection resolve pipeline now (a host calls this next to `warm`, so the first reprojected frame does not compile it:
    /// on Metal that was a 650 ms frame on lev).
    pub fn warm_resolve(&mut self) { self.resolve_pipe(); }

    fn resolve_pipe(&mut self) -> &ResolvePipe {
        if self.resolve.is_none() {
            let sm = self.dev.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("resolve"), source: wgpu::ShaderSource::Wgsl(RESOLVE.into()) });
            let tx = |b: u32| wgpu::BindGroupLayoutEntry { binding: b, visibility: wgpu::ShaderStages::FRAGMENT, count: None,
                ty: wgpu::BindingType::Texture { sample_type: wgpu::TextureSampleType::Float { filterable: false }, view_dimension: wgpu::TextureViewDimension::D2, multisampled: false } };
            let bgl = self.dev.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor { label: None, entries: &[
                wgpu::BindGroupLayoutEntry { binding: 0, visibility: wgpu::ShaderStages::FRAGMENT, count: None,
                    ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None } }, tx(1), tx(2)] });
            let layout = self.dev.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: None, bind_group_layouts: &[&bgl], push_constant_ranges: &[] });
            let tgt = || Some(wgpu::ColorTargetState { format: wgpu::TextureFormat::Rgba8Unorm, blend: None, write_mask: wgpu::ColorWrites::ALL });
            let pipe = self.dev.create_render_pipeline(&wgpu::RenderPipelineDescriptor { label: None, layout: Some(&layout),
                vertex: wgpu::VertexState { module: &sm, entry_point: Some("vs"), compilation_options: Default::default(), buffers: &[] },
                fragment: Some(wgpu::FragmentState { module: &sm, entry_point: Some("fs"), compilation_options: Default::default(), targets: &[tgt(), tgt()] }),
                primitive: Default::default(), depth_stencil: None, multisample: Default::default(), multiview: None, cache: None });
            let ubuf = self.dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: 32, usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
            self.resolve = Some(ResolvePipe { pipe, bgl, ubuf });
        }
        self.resolve.as_ref().unwrap()
    }

    /// The frame pass with temporal reprojection (see `Reproject`): a full march into the history on a reset, otherwise one phase marched at
    /// 1/phases of the pixels and resolved against the history. Leaves the picture (without contrails) in `self.frame`.
    fn frame_reprojected(&mut self, rp: Reproject, pf: &wgpu::RenderPipeline, jdata: &[f32], fdata: &[f32], tex: &wgpu::TextureView, w: u32, h: u32, wants_light: bool,
                         tm: &mut Timings, next: &dyn Fn() -> u64) {
        use wgpu::TextureUsages as U;
        let ((sx, sy), seq) = rp.lattice();
        // what invalidates the history: anything in the job's sky parameters but the clock (data4.w) and the age part of data1.z (the f32 of wisp + 4*age is too coarse to compare); the atlas contents
        let key = repro_key(jdata);
        let frame_v = self.frame.as_ref().unwrap().3.clone();
        const KEY_NAMES: [&str; 15] = ["width", "height", "wisp", "view-flags", "types", "clear-a", "clear-b", "sun-az", "sun-el", "wind-dir", "wind-speed", "cover-low", "cover-mid", "cover-high", "storm"];
        let reason = match &self.hist {
            None => "first".to_string(),
            Some(hs) if hs.w != w || hs.h != h => "size".to_string(),
            Some(hs) if hs.phases != rp.phases => "phases".to_string(),
            Some(hs) if hs.key != key => format!("{}", hs.key.iter().zip(&key).position(|(a, b)| a != b).map(|i| KEY_NAMES[i]).unwrap_or("key")),
            Some(hs) if hs.gen != self.atlas_gen => "atlas".to_string(),
            _ if self.hist_reset => "forced".to_string(),
            _ => String::new(),
        };
        let fresh = match &self.hist { Some(hs) => hs.w != w || hs.h != h || hs.key != key || hs.gen != self.atlas_gen || hs.phases != rp.phases, None => true } || self.hist_reset;
        if self.hist.as_ref().map(|hs| (hs.w, hs.h, hs.phases)) != Some((w, h, rp.phases)) {
            let us = U::RENDER_ATTACHMENT | U::TEXTURE_BINDING | U::COPY_SRC | U::COPY_DST;
            let (cur, cur_v) = mk_tex(&self.dev, w, h, us); let (nxt, nxt_v) = mk_tex(&self.dev, w, h, us);
            let q = ((w + sx - 1) / sx, (h + sy - 1) / sy);
            let (_qt, q_v) = mk_tex(&self.dev, q.0, q.1, U::RENDER_ATTACHMENT | U::TEXTURE_BINDING);
            self.hist = Some(Hist { w, h, cur, cur_v, nxt, nxt_v, q, q_v, key: key.clone(), gen: self.atlas_gen, phases: rp.phases, idx: 0 });
        }
        let _ = wants_light;
        let pieces = self.opts.piece_ms > 0.0;
        if fresh && pieces {
            self.march_pieces(pf, &frame_v, (w, h), tex, next(), fdata, [0.0, 1.0, 0.0], [1.0, 1.0, 0.0, 0.0], tm);
            let enc = self.dev.create_command_encoder(&Default::default());
            self.reset_tail(enc, w, h, key, seq.len(), reason, tm);
            return;
        }
        if fresh {
            let n = self.n_chunks();
            for k in 0..n {
                let mut enc = self.dev.create_command_encoder(&Default::default());
                self.draw_chunk(&mut enc, pf, &frame_v, (w, h), k == 0, tex, next(), fdata, [0.0, 1.0, 0.0], [1.0, 1.0, 0.0, 0.0], 3, k, n);
                if k + 1 < n { let ms = self.submit_wait(enc, tm); self.yield_gpu(ms); continue; }
                self.reset_tail(enc, w, h, key.clone(), seq.len(), reason.clone(), tm);
            }
            return;
        }
        let (idx, q, q_v, cur_v, nxt_v) = { let hs = self.hist.as_ref().unwrap(); (hs.idx, hs.q, hs.q_v.clone(), hs.cur_v.clone(), hs.nxt_v.clone()) };
        let (ox, oy) = seq[idx];
        if pieces { self.march_pieces(pf, &q_v, q, tex, next(), fdata, [0.0, 1.0, 0.0], [sx as f32, sy as f32, ox as f32, oy as f32], tm); }
        let n = if pieces { 0 } else { self.n_chunks() };
        for k in 0..n {
            let mut enc = self.dev.create_command_encoder(&Default::default());
            self.draw_chunk(&mut enc, pf, &q_v, q, k == 0, tex, next(), fdata, [0.0, 1.0, 0.0], [sx as f32, sy as f32, ox as f32, oy as f32], 3, k, n);
            let ms = self.submit_wait(enc, tm); self.yield_gpu(ms);
        }
        let mut enc = self.dev.create_command_encoder(&Default::default());
        // resolve: new samples in place, the rest from the history, into the next history and the frame
        let (blend, eps) = (rp.blend, rp.eps);
        self.resolve_pipe();
        let rs = self.resolve.as_ref().unwrap();
        self.queue.write_buffer(&rs.ubuf, 0, bytemuck::cast_slice(&[sx as f32, sy as f32, ox as f32, oy as f32, blend, eps, q.0 as f32, q.1 as f32]));
        let bind = self.dev.create_bind_group(&wgpu::BindGroupDescriptor { label: None, layout: &rs.bgl, entries: &[
            wgpu::BindGroupEntry { binding: 0, resource: rs.ubuf.as_entire_binding() },
            wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::TextureView(&q_v) },
            wgpu::BindGroupEntry { binding: 2, resource: wgpu::BindingResource::TextureView(&cur_v) }] });
        {
            let ops = wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store };
            let mut p = enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None, color_attachments: &[
                Some(wgpu::RenderPassColorAttachment { view: &nxt_v, resolve_target: None, ops }), Some(wgpu::RenderPassColorAttachment { view: &frame_v, resolve_target: None, ops })],
                depth_stencil_attachment: None, timestamp_writes: self.ts_writes(3), occlusion_query_set: None });
            p.set_pipeline(&rs.pipe); p.set_bind_group(0, &bind, &[]); p.draw(0..3, 0..1);
        }
        self.submit_wait(enc, tm);
        let hs = self.hist.as_mut().unwrap();
        std::mem::swap(&mut hs.cur, &mut hs.nxt); std::mem::swap(&mut hs.cur_v, &mut hs.nxt_v);
        hs.idx = (hs.idx + 1) % seq.len();
        tm.repro = format!("phase {}/{}", idx, seq.len());
    }

    /// Whether the next `render(job, rebake, _)` ends with a new atlas in front (a first or all-at-once bake, or the last slices of a spread
    /// one): the frame of that call draws from the new bake, so its age counts from the bake's request; otherwise from the one in front.
    pub fn bake_swaps(&self, job: &Job, rebake: bool) -> bool {
        if !(job.light && light_request(&job.data)) { return false; }
        let n = self.opts.bake_slices;
        if self.baked_flip != Some(job.flip) || self.noise_key != Some((job.flip, wants_tile(&job.data))) { return true; }
        match (&self.bake, rebake) { (_, true) => n == 0 || n >= SLICES, (Some(b), false) => b.next + n >= SLICES, (None, false) => false }
    }

    // -- the service's picture: ground, accumulated sky, trails --------------------------------------------------------

    /// Keep `rgba` (premultiplied RGBA8, w x h) as the ground the frames are composited over (scaled to the frame with the sampler if it differs).
    pub fn set_ground(&mut self, w: u32, h: u32, rgba: &[u8]) {
        use wgpu::TextureUsages as U;
        // The ground changes whenever the backdrop does (new stars, a sky gradient moving with the sun): same size means the same texture, written again,
        // not a new one made and the old freed each time.
        if self.ground.as_ref().map(|g| (g.w, g.h)) != Some((w, h)) {
            let (t, v) = mk_tex(&self.dev, w, h, U::TEXTURE_BINDING | U::COPY_DST);
            self.ground = Some(Tex { w, h, t, v });
        }
        let t = self.ground.as_ref().unwrap().t.clone();
        self.queue.write_texture(wgpu::TexelCopyTextureInfo { texture: &t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All }, rgba,
            wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(w * 4), rows_per_image: Some(h) }, wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 });
    }

    fn blit_pipes(&mut self) -> Arc<Blit> {
        if self.blit.is_none() {
            let sm = self.dev.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("blit"), source: wgpu::ShaderSource::Wgsl(BLIT.into()) });
            let bgl = self.dev.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor { label: None, entries: &[
                wgpu::BindGroupLayoutEntry { binding: 0, visibility: wgpu::ShaderStages::FRAGMENT, count: None,
                    ty: wgpu::BindingType::Texture { sample_type: wgpu::TextureSampleType::Float { filterable: true }, view_dimension: wgpu::TextureViewDimension::D2, multisampled: false } },
                wgpu::BindGroupLayoutEntry { binding: 1, visibility: wgpu::ShaderStages::FRAGMENT, count: None, ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering) }] });
            let layout = self.dev.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: None, bind_group_layouts: &[&bgl], push_constant_ranges: &[] });
            let mk = |blend: Option<wgpu::BlendState>| self.dev.create_render_pipeline(&wgpu::RenderPipelineDescriptor { label: None, layout: Some(&layout),
                vertex: wgpu::VertexState { module: &sm, entry_point: Some("vs"), compilation_options: Default::default(), buffers: &[] },
                fragment: Some(wgpu::FragmentState { module: &sm, entry_point: Some("fs"), compilation_options: Default::default(),
                    targets: &[Some(wgpu::ColorTargetState { format: wgpu::TextureFormat::Rgba8Unorm, blend, write_mask: wgpu::ColorWrites::ALL })] }),
                primitive: Default::default(), depth_stencil: None, multisample: Default::default(), multiview: None, cache: None });
            let comp = |s, d| wgpu::BlendComponent { src_factor: s, dst_factor: d, operation: wgpu::BlendOperation::Add };
            use wgpu::BlendFactor as F;
            let over = wgpu::BlendState { color: comp(F::One, F::OneMinusSrcAlpha), alpha: comp(F::One, F::OneMinusSrcAlpha) };
            let holes = wgpu::BlendState { color: comp(F::One, F::OneMinusSrcAlpha), alpha: comp(F::Zero, F::OneMinusSrcAlpha) };
            let lerp = wgpu::BlendState { color: comp(F::Constant, F::OneMinusConstant), alpha: comp(F::Constant, F::OneMinusConstant) };
            self.blit = Some(Arc::new(Blit { replace: mk(None), over: mk(Some(over)), holes: mk(Some(holes)), lerp: mk(Some(lerp)), bgl }));
        }
        self.blit.clone().unwrap()
    }

    fn blit_draw(&self, enc: &mut wgpu::CommandEncoder, b: &Blit, pipe: &wgpu::RenderPipeline, src: &wgpu::TextureView, dst: &wgpu::TextureView, clear: bool, constant: f64) {
        let bind = self.dev.create_bind_group(&wgpu::BindGroupDescriptor { label: None, layout: &b.bgl, entries: &[
            wgpu::BindGroupEntry { binding: 0, resource: wgpu::BindingResource::TextureView(src) }, wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::Sampler(&self.samp) }] });
        let mut p = enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None, color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: dst, resolve_target: None,
            ops: wgpu::Operations { load: if clear { wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT) } else { wgpu::LoadOp::Load }, store: wgpu::StoreOp::Store } })],
            depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None });
        p.set_pipeline(pipe); p.set_bind_group(0, &bind, &[]); p.set_blend_constant(wgpu::Color { r: constant, g: constant, b: constant, a: constant }); p.draw(0..3, 0..1);
    }

    /// The Qt service's picture after `render_gpu`: the ground, then the frame over it (premultiplied source-over), then (`alpha` < 1) the lerp into the
    /// accumulated sky of this engine (`clouds-accumulate`); with `alpha` >= 0.999, or on the first frame or a new size, the picture replaces it.
    /// Returns the accumulated sky, RGBA8 premultiplied, rows from the top. Needs a frame (`render_gpu` of the same size) and times itself into `tm.composite`.
    pub fn composite(&mut self, alpha: f32, tm: &mut Timings) -> Result<Vec<u8>> {
        use wgpu::TextureUsages as U;
        let (w, h, frame_v) = match &self.frame { Some((w, h, _, v)) => (*w, *h, v.clone()), None => anyhow::bail!("composite before a frame") };
        let mut alpha = alpha;
        if self.accum.as_ref().map(|a| (a.w, a.h)) != Some((w, h)) {
            let us = U::RENDER_ATTACHMENT | U::TEXTURE_BINDING | U::COPY_SRC;
            let (t, v) = mk_tex(&self.dev, w, h, us); self.accum = Some(Tex { w, h, t, v });
            let (t, v) = mk_tex(&self.dev, w, h, us); self.scratch = Some(Tex { w, h, t, v });
            alpha = 1.0;
        }
        let b = self.blit_pipes();
        let t0 = Instant::now();
        let (accum_v, scratch_v) = (self.accum.as_ref().unwrap().v.clone(), self.scratch.as_ref().unwrap().v.clone());
        let direct = alpha >= 0.999;
        let tgt = if direct { &accum_v } else { &scratch_v };
        let mut enc = self.dev.create_command_encoder(&Default::default());
        match &self.ground {
            Some(g) => self.blit_draw(&mut enc, &b, &b.replace, &g.v, tgt, false, 1.0),
            None => drop(enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None, color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: tgt, resolve_target: None,
                ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store } })], depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None })),
        }
        self.blit_draw(&mut enc, &b, if side_view() { &b.holes } else { &b.over }, &frame_v, tgt, false, 1.0);
        if !direct { self.blit_draw(&mut enc, &b, &b.lerp, &scratch_v, &accum_v, false, alpha as f64); }
        self.submit_wait(enc, tm);
        tm.composite = t0.elapsed().as_secs_f64() * 1000.0;
        let t = self.accum.as_ref().unwrap().t.clone();
        let t1 = Instant::now();
        let px = self.read_tex(&t, w, h);
        tm.readback = t1.elapsed().as_secs_f64() * 1000.0;
        Ok(px)
    }

    fn read_tex(&mut self, tex: &wgpu::Texture, w: u32, h: u32) -> Vec<u8> {
        let padded = ((w * 4 + 255) / 256 * 256) as u64;
        // A buffer that is big enough is kept (a trail box changes size at every request; one buffer per exact size was made and freed hundreds of times
        // an hour), grown in whole MiB, and replaced by a snug one only when it holds more than 4x what is needed.
        let need = padded * h as u64;
        if self.readback.as_ref().map(|r| r.0 < need || r.0 > 4 * need.max(1 << 20)) != Some(false) {
            let cap = (need + (1 << 20) - 1) / (1 << 20) * (1 << 20);
            self.readback = Some((cap, self.dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: cap, usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false })));
        }
        let rb = &self.readback.as_ref().unwrap().1;
        let mut enc = self.dev.create_command_encoder(&Default::default());
        enc.copy_texture_to_buffer(wgpu::TexelCopyTextureInfo { texture: tex, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
            wgpu::TexelCopyBufferInfo { buffer: rb, layout: wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(padded as u32), rows_per_image: Some(h) } },
            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 });
        self.queue.submit([enc.finish()]);
        let sl = rb.slice(..); sl.map_async(wgpu::MapMode::Read, |r| r.expect("map")); self.dev.poll(wgpu::PollType::Wait).ok();
        let m = sl.get_mapped_range();
        let mut px = vec![0u8; (w * h * 4) as usize];
        for y in 0..h as usize { px[y * w as usize * 4..(y + 1) * w as usize * 4].copy_from_slice(&m[y * padded as usize..y * padded as usize + w as usize * 4]); }
        drop(m); rb.unmap();
        px
    }

    /// A contrail picture: the segments (`data` and the ends already in the pixels of the window at its scale, as `RhiWorker._scaled` makes them),
    /// stroked in order over a transparent target of `size` that starts at `origin` of the window; no sky. Premultiplied RGBA8, rows from the top.
    /// Tell the trail strokes which clouds are up: the wind, the clock and the span of the last sky frame. A stroke's own clock runs in real seconds and its wind is the
    /// trail's (its span too, which sizes it), so the clouds it worked out for itself (to hide behind) were not the ones on screen.
    pub fn set_sky_air(&mut self, data: &[f32]) {
        let wind = 0.3 + data[7];
        // data2.z carries `[Sky] cloud-atmosphere` as whole turns of 8 pi on top of the wind's angle (`lib/atmosphere.py` `packWind`)
        let period = 8.0 * std::f32::consts::PI;
        let angle = data[6] - period * ((data[6] + 0.5 * period) / period).floor();
        self.sky_air = [angle.cos() * wind, angle.sin() * wind, data[15], ((data[3] % 100000.0) / 1000.0).floor() / 10.0];
    }

    pub fn render_trails(&mut self, segs: &[Contrail], origin: (u32, u32), size: (u32, u32), tm: &mut Timings) -> Result<Vec<u8>> {
        use wgpu::TextureUsages as U;
        let (w, h) = size;
        // The target is a canvas of rounded-up size that is kept while it is big enough (`skydraw.canvasExtent`, the same rule as the Qt path): a box of a
        // new exact size every request made and freed a texture hundreds of times an hour, and Metal keeps such a churn resident. The picture is the
        // (w, h) corner of it; drawing and clearing cover the whole canvas, so what is read back is what an exact-size target would give.
        let (tw, th) = canvas_extent((w, h), self.trail.as_ref().map(|t| (t.w, t.h)));
        if self.trail.as_ref().map(|t| (t.w, t.h)) != Some((tw, th)) {
            let (t, v) = mk_tex(&self.dev, tw, th, U::RENDER_ATTACHMENT | U::COPY_SRC); self.trail = Some(Tex { w: tw, h: th, t, v });
        }
        let tv = self.trail.as_ref().unwrap().v.clone();
        // With the noise tile bound, the clouds a stroke hides behind are exactly the drawn ones; without it (nothing baked yet) it falls back to its own.
        if self.baked_flip != Some(false) { self.sky_air = [0.0; 4]; }
        let dummy = if self.sky_air[2] > 0.0 { self.atlas_v.clone() } else { self.dummy_v.clone() };
        let (ox, oy) = (origin.0 as f32, origin.1 as f32);
        let t = Instant::now();
        let mut enc = self.dev.create_command_encoder(&Default::default());
        drop(enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None, color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: &tv, resolve_target: None,
            ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store } })], depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None }));
        let mut slot = 0u64;
        for c in segs {
            anyhow::ensure!(c.data.len() == 16, "contrail data needs 16 floats");
            if slot >= self.slots { break; }
            let pc = self.pipe(&c.data, wants_tile(&c.data), &mut tm.compile);
            let (ax, ay, bx, by) = (c.a[0] - ox, c.a[1] - oy, c.b[0] - ox, c.b[1] - oy);
            let (dx, dy) = (bx - ax, by - ay); let len = (dx * dx + dy * dy).sqrt().max(1e-6);
            let (nx, ny) = (-dy / len * c.width * 0.5, dx / len * c.width * 0.5);
            let corners = [ax + nx, ay + ny, ax - nx, ay - ny, bx + nx, by + ny, bx - nx, by - ny];
            self.draw(&mut enc, &pc, &tv, (tw, th), false, &dummy, slot, &c.data, corners, [-ox, 1.0, oy], 4);
            slot += 1;
        }
        self.submit_wait(enc, tm);
        tm.contrails = t.elapsed().as_secs_f64() * 1000.0;
        let tex = self.trail.as_ref().unwrap().t.clone();
        let t1 = Instant::now();
        let px = self.read_tex(&tex, w, h);
        tm.readback = t1.elapsed().as_secs_f64() * 1000.0;
        Ok(px)
    }

    /// The front atlas as RGBA8 (1152 x 2304), for checks.
    pub fn read_atlas(&self) -> Vec<u8> {
        let (w, h) = ATLAS; let padded = (w * 4 + 255) / 256 * 256;
        let rb = self.dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: (padded * h) as u64, usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        let mut enc = self.dev.create_command_encoder(&Default::default());
        enc.copy_texture_to_buffer(wgpu::TexelCopyTextureInfo { texture: &self.atlas, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
            wgpu::TexelCopyBufferInfo { buffer: &rb, layout: wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(padded), rows_per_image: Some(h) } },
            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 });
        self.queue.submit([enc.finish()]);
        let sl = rb.slice(..); sl.map_async(wgpu::MapMode::Read, |r| r.expect("map")); self.dev.poll(wgpu::PollType::Wait).ok();
        let m = sl.get_mapped_range();
        let mut px = vec![0u8; (w * h * 4) as usize];
        for y in 0..h as usize { px[y * w as usize * 4..(y + 1) * w as usize * 4].copy_from_slice(&m[y * padded as usize..y * padded as usize + w as usize * 4]); }
        px
    }

    fn render_inner(&mut self, job: &Job, rebake: bool, t_extra: f32, tm: &mut Timings, read: bool) -> Result<Vec<u8>> {
        let (w, h) = (job.pixels[0], job.pixels[1]);
        let flip = job.flip;
        let tile = wants_tile(&job.data);
        let wants_light = job.light && light_request(&job.data);
        let slot = Cell::new(0u64);
        let next = || { let s = slot.get(); slot.set(s + 1); s };
        let dummy = self.dummy_v.clone();
        let noise_v = self.noise_v.clone();
        if wants_light {
            // noise tile alone, once (kept per flip and per build)
            let nk = Some((flip, tile));
            if self.noise_key != nk {
                let nd = noise_data(&bake_data(&job.data, flip));
                let pn = self.pipe(&nd, tile, &mut tm.compile);
                let t = Instant::now();
                let mut enc = self.dev.create_command_encoder(&Default::default());
                let map = if flip { [0.0, -1.0, NOISE.1 as f32] } else { [0.0, 1.0, 0.0] };
                self.draw(&mut enc, &pn, &noise_v, NOISE, true, &dummy, next(), &nd, Self::rect(0.0, 0.0, NOISE.0 as f32, NOISE.1 as f32), map, 0);
                self.submit_wait(enc, tm);
                self.noise_key = nk;
                self.baked_flip = None; self.bake = None;
                tm.noise = t.elapsed().as_secs_f64() * 1000.0;
            }
            if self.baked_flip != Some(flip) {
                self.bake_all(job, tile, tm, &next);          // nothing valid to draw from yet
            } else if rebake && !side_view() {
                if self.opts.bake_slices == 0 { self.bake = None; self.bake_all(job, tile, tm, &next); }
                else { self.bake_start(job, tile, tm); }
            }
            if self.bake.is_some() { self.bake_advance(tm, &next); }
        }
        let fluid_on = fluid_level(&job.data) > 0;
        if fluid_on && wants_light && !self.atlas_fluid { self.atlas_put_fluid(flip); }
        let fluid_v = if fluid_on && !wants_light { Some(self.fluid_view()) } else { None };
        // the frame
        let need = match &self.frame { Some((fw, fh, _, _)) => (*fw, *fh) != (w, h), None => true };
        if need {
            use wgpu::TextureUsages as U;
            let (t, v) = mk_tex(&self.dev, w, h, U::RENDER_ATTACHMENT | U::COPY_SRC | U::COPY_DST | U::TEXTURE_BINDING);
            self.frame = Some((w, h, t, v));
        }
        let frame_v = self.frame.as_ref().unwrap().3.clone();
        let atlas_v = self.atlas_v.clone();                    // after a possible swap
        let fmap = if self.opts.frame_y_up { [0.0, -1.0, h as f32] } else { [0.0, 1.0, 0.0] };
        let fdata = if wants_light { frame_data(&job.data, flip, t_extra) } else { job.data.clone() };
        let pf = self.pipe(&fdata, tile, &mut tm.compile);
        let tex = if wants_light { &atlas_v } else if let Some(f) = &fluid_v { f } else { &dummy };
        let rp = if self.opts.frame_y_up { None } else { self.opts.reproject };
        let t = Instant::now();
        match rp {
            None if self.opts.piece_ms > 0.0 => self.march_pieces(&pf, &frame_v, (w, h), tex, next(), &fdata, fmap, [1.0, 1.0, 0.0, 0.0], tm),
            None => {
                let n = self.n_chunks();
                for k in 0..n {
                    let mut enc = self.dev.create_command_encoder(&Default::default());
                    self.draw_chunk(&mut enc, &pf, &frame_v, (w, h), k == 0, tex, next(), &fdata, fmap, [1.0, 1.0, 0.0, 0.0], 3, k, n);
                    let ms = self.submit_wait(enc, tm);
                    if k + 1 < n { self.yield_gpu(ms); }
                }
            }
            Some(rp) => self.frame_reprojected(rp, &pf, &job.data, &fdata, tex, w, h, wants_light, tm, &next),
        }
        tm.frame = t.elapsed().as_secs_f64() * 1000.0;
        // contrails: each segment's stroke rectangle, butt caps, in order, premultiplied over the frame
        if !job.contrails.is_empty() {
            let pc = self.pipe(&job.contrails[0].data, tile, &mut tm.compile);
            let t = Instant::now();
            let mut enc = self.dev.create_command_encoder(&Default::default());
            let ymem = |y: f32| if self.opts.frame_y_up { h as f32 - y } else { y };
            for c in &job.contrails {
                anyhow::ensure!(c.data.len() == 16, "contrail data needs 16 floats");
                if slot.get() >= self.slots { break; }
                let (ax, ay, bx, by) = (c.a[0], c.a[1], c.b[0], c.b[1]);
                let (dx, dy) = (bx - ax, by - ay); let len = (dx * dx + dy * dy).sqrt().max(1e-6);
                let (nx, ny) = (-dy / len * c.width * 0.5, dx / len * c.width * 0.5);
                let corners = [ax + nx, ymem(ay + ny), ax - nx, ymem(ay - ny), bx + nx, ymem(by + ny), bx - nx, ymem(by - ny)];
                let s = next();
                let tex = if wants_light { &atlas_v } else { &dummy };
                // frame texture is the target and never bound for reading, so no conflict
                self.draw(&mut enc, &pc, &frame_v, (w, h), false, tex, s, &c.data, corners, fmap, 4);
            }
            self.submit_wait(enc, tm);
            tm.contrails = t.elapsed().as_secs_f64() * 1000.0;
        }
        if !read { return Ok(Vec::new()); }
        // readback
        let t = Instant::now();
        let padded = ((w * 4 + 255) / 256 * 256) as u64;
        if self.readback.as_ref().map(|r| r.0) != Some(padded * h as u64) {
            self.readback = Some((padded * h as u64, self.dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: padded * h as u64, usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false })));
        }
        let rb = &self.readback.as_ref().unwrap().1;
        let mut enc = self.dev.create_command_encoder(&Default::default());
        enc.copy_texture_to_buffer(wgpu::TexelCopyTextureInfo { texture: &self.frame.as_ref().unwrap().2, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
            wgpu::TexelCopyBufferInfo { buffer: rb, layout: wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(padded as u32), rows_per_image: Some(h) } },
            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 });
        self.queue.submit([enc.finish()]);
        let sl = rb.slice(..); sl.map_async(wgpu::MapMode::Read, |r| r.expect("map")); self.dev.poll(wgpu::PollType::Wait).ok();
        let m = sl.get_mapped_range();
        let mut px = vec![0u8; (w * h * 4) as usize];
        for y in 0..h as usize { px[y * w as usize * 4..(y + 1) * w as usize * 4].copy_from_slice(&m[y * padded as usize..y * padded as usize + w as usize * 4]); }
        drop(m); rb.unmap();
        tm.readback = t.elapsed().as_secs_f64() * 1000.0;
        Ok(px)
    }
}
