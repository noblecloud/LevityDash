//! The sky engine: runs the Qt host's multi-pass protocol for `clouds.frag` (noise tile, light bake into a
//! 1152 x 2304 atlas, the frame reading the atlas as `tex`, contrail strokes) on wgpu. Shared by `skyjob` and,
//! later, the ring process. Python keeps every decision (what to bake, when, which segments); this only draws.
#![allow(dead_code)]
use anyhow::{Context, Result};
use serde::Deserialize;
use std::{collections::HashMap, time::Instant};

pub const SHADER: &str = include_str!("../../../src/LevityDash/lib/ui/frontends/PySide/canvas/shaders/clouds.frag");
pub const ATLAS: (u32, u32) = (1152, 2304);
pub const NOISE: (u32, u32) = (1152, 768);
pub const LIGHT_H: u32 = 768;
pub const PAGE2_ROW: u32 = 1536;
const SLOT: u64 = 512;  // data1..4 at 0, the pass block at 256 (uniform offsets align to 256)

/// Replaces `QC_INCLUDE "customfrag.glsl"` (Qt's header: `tex` at binding 2 as a sampler2D, fragCoord, fragColor, data1..4).
/// naga wants a separate texture and sampler, so `tex` is a macro that builds the combined sampler where it is used.
/// fragCoord is the picture pixel the fragment belongs to, worked out from gl_FragCoord per pass (`map`: x origin,
/// y sign, y offset), so a sub-rectangle of the atlas sees the same coordinates Qt's canvas does.
const SHIM: &str = r#"#version 450
#define TAU 6.28318530718
#define SQRT2 1.41421356237
layout(location = 0) out vec4 fragColor;
layout(std140, set = 0, binding = 0) uniform Params { vec4 data1; vec4 data2; vec4 data3; vec4 data4; };
layout(std140, set = 0, binding = 1) uniform Pass { vec4 pc0; vec4 pc1; vec4 ptgt; vec4 pmap; };
layout(set = 0, binding = 2) uniform texture2D tex_t;
layout(set = 0, binding = 3) uniform sampler tex_s;
#define tex sampler2D(tex_t, tex_s)
#define fragCoord vec2(gl_FragCoord.x - pmap.x, pmap.y * gl_FragCoord.y + pmap.z)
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

#[derive(Default, Clone, Debug)]
pub struct Timings { pub noise: f64, pub light: f64, pub frame: f64, pub contrails: f64, pub readback: f64, pub compile: f64 }

/// How the frame's fragCoord y relates to the image rows: `false` (the default, what Qt's canvas gives and what the Qt references
/// match to 0.001/255) = rows from the top; `true` = y up (the old shim's `data1.y - gl_FragCoord.y`, which draws the sky upside down).
pub struct Options { pub frame_y_up: bool }
impl Default for Options { fn default() -> Self { Self { frame_y_up: false } } }

pub struct Engine {
    pub dev: wgpu::Device, pub queue: wgpu::Queue, pub adapter: String,
    pub opts: Options,
    vs: wgpu::ShaderModule, bgl: wgpu::BindGroupLayout, layout: wgpu::PipelineLayout, samp: wgpu::Sampler,
    pipes: HashMap<bool, wgpu::RenderPipeline>,
    ubuf: wgpu::Buffer, slots: u64,
    atlas: wgpu::Texture, atlas_v: wgpu::TextureView,
    noise: wgpu::Texture, noise_v: wgpu::TextureView,
    dummy_v: wgpu::TextureView,
    noise_key: Option<(bool, bool)>,
    frame: Option<(u32, u32, wgpu::Texture, wgpu::TextureView)>,
    readback: Option<(u64, wgpu::Buffer)>,
    pub baked_flip: Option<bool>,
}

fn mk_tex(dev: &wgpu::Device, w: u32, h: u32, usage: wgpu::TextureUsages) -> (wgpu::Texture, wgpu::TextureView) {
    let t = dev.create_texture(&wgpu::TextureDescriptor { label: None, size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 }, mip_level_count: 1, sample_count: 1,
        dimension: wgpu::TextureDimension::D2, format: wgpu::TextureFormat::Rgba8Unorm, usage, view_formats: &[] });
    let v = t.create_view(&Default::default());
    (t, v)
}

pub fn shader_source(noise_tile: bool) -> String {
    let mut out = String::new();
    for l in SHADER.lines() {
        if l.starts_with("#version") { continue; }
        if l.trim_start().starts_with("QC_INCLUDE") { out.push_str(SHIM); if noise_tile { out.push_str("#define NOISE_TILE\n"); } continue; }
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

impl Engine {
    pub fn new() -> Result<Self> {
        let instance = wgpu::Instance::new(&wgpu::InstanceDescriptor::default());
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions { power_preference: wgpu::PowerPreference::HighPerformance, ..Default::default() })).context("no GPU adapter")?;
        let info = adapter.get_info();
        let name = format!("{} ({:?}, {:?})", info.name, info.backend, info.device_type);
        let (dev, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor::default()))?;
        Self::with_device(dev, queue, name)
    }

    /// An engine on a device the caller already has (the whole-frame `engine` binary draws the sky on its own device).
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
        let slots = 4096; // passes per frame: a few bakes plus one stroke per contrail segment
        let ubuf = dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: slots * SLOT, usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        use wgpu::TextureUsages as U;
        let (atlas, atlas_v) = mk_tex(&dev, ATLAS.0, ATLAS.1, U::RENDER_ATTACHMENT | U::TEXTURE_BINDING | U::COPY_DST);
        let (noise, noise_v) = mk_tex(&dev, NOISE.0, NOISE.1, U::RENDER_ATTACHMENT | U::TEXTURE_BINDING | U::COPY_SRC);
        let (_d, dummy_v) = mk_tex(&dev, 1, 1, U::TEXTURE_BINDING);
        Ok(Self { dev, queue, adapter: name, opts: Options::default(), vs, bgl, layout, samp, pipes: HashMap::new(), ubuf, slots, atlas, atlas_v, noise, noise_v, dummy_v,
                  noise_key: None, frame: None, readback: None, baked_flip: None })
    }

    /// The pipeline for the plain or the NOISE_TILE build of the shader (compiled on first use; llvmpipe takes seconds).
    fn pipeline(&mut self, tile: bool) -> f64 {
        if self.pipes.contains_key(&tile) { return 0.0; }
        let t = Instant::now();
        let fs = self.dev.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("clouds"),
            source: wgpu::ShaderSource::Glsl { shader: shader_source(tile).into(), stage: wgpu::naga::ShaderStage::Fragment, defines: Default::default() } });
        let premul = wgpu::BlendState { color: wgpu::BlendComponent { src_factor: wgpu::BlendFactor::One, dst_factor: wgpu::BlendFactor::OneMinusSrcAlpha, operation: wgpu::BlendOperation::Add },
                                        alpha: wgpu::BlendComponent { src_factor: wgpu::BlendFactor::One, dst_factor: wgpu::BlendFactor::OneMinusSrcAlpha, operation: wgpu::BlendOperation::Add } };
        let p = self.dev.create_render_pipeline(&wgpu::RenderPipelineDescriptor { label: None, layout: Some(&self.layout),
            vertex: wgpu::VertexState { module: &self.vs, entry_point: Some("vs"), compilation_options: Default::default(), buffers: &[] },
            fragment: Some(wgpu::FragmentState { module: &fs, entry_point: Some("main"), compilation_options: Default::default(),
                // Every pass draws over a cleared (transparent) target, where premultiplied blending leaves the shader's output exactly
                // as it is (bake passes store data in alpha, so the blend must be a no-op there): one pipeline serves all passes and the strokes.
                targets: &[Some(wgpu::ColorTargetState { format: wgpu::TextureFormat::Rgba8Unorm, blend: Some(premul), write_mask: wgpu::ColorWrites::ALL })] }),
            primitive: wgpu::PrimitiveState { topology: wgpu::PrimitiveTopology::TriangleStrip, ..Default::default() }, depth_stencil: None, multisample: Default::default(), multiview: None, cache: None });
        self.pipes.insert(tile, p);
        t.elapsed().as_secs_f64() * 1000.0
    }

    fn write_slot(&self, slot: u64, data: &[f32], corners: [f32; 8], tgt: (u32, u32), map: [f32; 3]) {
        let mut v = [0f32; 80];
        v[..16].copy_from_slice(&data[..16]);
        v[64..72].copy_from_slice(&corners);
        v[72] = tgt.0 as f32; v[73] = tgt.1 as f32;
        v[76] = map[0]; v[77] = map[1]; v[78] = map[2];
        self.queue.write_buffer(&self.ubuf, slot * SLOT, bytemuck::cast_slice(&v));
    }

    fn bind(&self, tex: &wgpu::TextureView, slot: u64) -> wgpu::BindGroup {
        let _ = slot;
        self.dev.create_bind_group(&wgpu::BindGroupDescriptor { label: None, layout: &self.bgl, entries: &[
            wgpu::BindGroupEntry { binding: 0, resource: wgpu::BindingResource::Buffer(wgpu::BufferBinding { buffer: &self.ubuf, offset: 0, size: wgpu::BufferSize::new(64) }) },
            wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::Buffer(wgpu::BufferBinding { buffer: &self.ubuf, offset: 256, size: wgpu::BufferSize::new(64) }) },
            wgpu::BindGroupEntry { binding: 2, resource: wgpu::BindingResource::TextureView(tex) },
            wgpu::BindGroupEntry { binding: 3, resource: wgpu::BindingResource::Sampler(&self.samp) } ] })
    }

    fn submit_wait(&self, enc: wgpu::CommandEncoder) { self.queue.submit([enc.finish()]); self.dev.poll(wgpu::PollType::Wait).ok(); }

    /// One draw of the shader into `rect` (x0,y0,x1,y1 in memory pixels of the target) with the given fragCoord map.
    fn draw(&self, enc: &mut wgpu::CommandEncoder, pipe: &wgpu::RenderPipeline, target: &wgpu::TextureView, tsize: (u32, u32), clear: bool, tex: &wgpu::TextureView,
            slot: u64, data: &[f32], corners: [f32; 8], map: [f32; 3]) {
        self.write_slot(slot, data, corners, tsize, map);
        let bind = self.bind(tex, slot);
        let mut p = enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None,
            color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: target, resolve_target: None,
                ops: wgpu::Operations { load: if clear { wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT) } else { wgpu::LoadOp::Load }, store: wgpu::StoreOp::Store } })],
            depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None });
        p.set_pipeline(pipe);
        p.set_bind_group(0, &bind, &[(slot * SLOT) as u32, (slot * SLOT) as u32]);
        let (x0, y0, x1, y1) = (corners[0].min(corners[2]).min(corners[4]).min(corners[6]).floor().max(0.0), corners[1].min(corners[3]).min(corners[5]).min(corners[7]).floor().max(0.0),
                                corners[0].max(corners[2]).max(corners[4]).max(corners[6]).ceil().min(tsize.0 as f32), corners[1].max(corners[3]).max(corners[5]).max(corners[7]).ceil().min(tsize.1 as f32));
        if x1 > x0 && y1 > y0 { p.set_scissor_rect(x0 as u32, y0 as u32, (x1 - x0) as u32, (y1 - y0) as u32); p.draw(0..4, 0..1); }
    }

    fn rect(x0: f32, y0: f32, x1: f32, y1: f32) -> [f32; 8] { [x0, y0, x1, y0, x0, y1, x1, y1] }

    /// Memory rows of the atlas for the canvas rows `y0..y0+LIGHT_H`, and the fragCoord map of the atlas.
    fn atlas_region(flip: bool, y0: u32) -> ([f32; 8], [f32; 3]) {
        if flip { let m = ATLAS.1 - y0 - LIGHT_H; (Self::rect(0.0, m as f32, ATLAS.0 as f32, (m + LIGHT_H) as f32), [0.0, -1.0, ATLAS.1 as f32]) }
        else { (Self::rect(0.0, y0 as f32, ATLAS.0 as f32, (y0 + LIGHT_H) as f32), [0.0, 1.0, 0.0]) }
    }

    /// Render one frame of the protocol. `rebake`: bake the light grid (and its second page) into the atlas first (the first frame always does
    /// when `job.light`); `t_extra`: seconds since the bake, in sky time. Returns RGBA8 pixels, rows from the top.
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
        let (w, h) = (job.pixels[0], job.pixels[1]);
        let tile = wants_tile(&job.data);
        tm.compile = self.pipeline(tile);
        let pipe = self.pipes.remove(&tile).unwrap();
        let r = self.render_inner(job, rebake, t_extra, &pipe, w, h, &mut tm, read);
        self.pipes.insert(tile, pipe);
        r.map(|p| (p, tm))
    }

    fn render_inner(&mut self, job: &Job, rebake: bool, t_extra: f32, pipe: &wgpu::RenderPipeline, w: u32, h: u32, tm: &mut Timings, read: bool) -> Result<Vec<u8>> {
        let flip = job.flip;
        let wants_light = job.light && light_request(&job.data);
        let slot = std::cell::Cell::new(0u64);
        let next = || { let s = slot.get(); slot.set(s + 1); s };
        let dummy = self.dummy_v.clone();
        let noise_v = self.noise_v.clone();
        let atlas_v = self.atlas_v.clone();
        if wants_light {
            // noise tile alone, once (kept per flip and per build)
            let t = Instant::now();
            let nk = Some((flip, wants_tile(&job.data)));
            if self.noise_key != nk {
                let mut enc = self.dev.create_command_encoder(&Default::default());
                let map = if flip { [0.0, -1.0, NOISE.1 as f32] } else { [0.0, 1.0, 0.0] };
                self.draw(&mut enc, pipe, &noise_v, NOISE, true, &dummy, next(), &noise_data(&bake_data(&job.data, flip)), Self::rect(0.0, 0.0, NOISE.0 as f32, NOISE.1 as f32), map);
                self.submit_wait(enc);
                self.noise_key = nk;
                self.baked_flip = None;
            }
            tm.noise = t.elapsed().as_secs_f64() * 1000.0;
            if rebake || self.baked_flip != Some(flip) {
                let t = Instant::now();
                let mut enc = self.dev.create_command_encoder(&Default::default());
                // clear the whole atlas, then the light page, the noise copy and the second page go in over the clear
                drop(enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None, color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: &atlas_v, resolve_target: None,
                    ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store } })], depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None }));
                let (c, m) = Self::atlas_region(flip, 0);
                self.draw(&mut enc, pipe, &atlas_v, ATLAS, false, &noise_v, next(), &bake_data(&job.data, flip), c, m);
                self.submit_wait(enc);
                let mut enc = self.dev.create_command_encoder(&Default::default());
                let m_noise = if flip { ATLAS.1 - 768 - LIGHT_H } else { 768 };
                enc.copy_texture_to_texture(
                    wgpu::TexelCopyTextureInfo { texture: &self.noise, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
                    wgpu::TexelCopyTextureInfo { texture: &self.atlas, mip_level: 0, origin: wgpu::Origin3d { x: 0, y: m_noise, z: 0 }, aspect: wgpu::TextureAspect::All },
                    wgpu::Extent3d { width: NOISE.0, height: NOISE.1, depth_or_array_layers: 1 });
                {
                    let (c, m) = Self::atlas_region(flip, PAGE2_ROW);
                    self.draw(&mut enc, pipe, &atlas_v, ATLAS, false, &noise_v, next(), &bake_data2(&job.data, flip), c, m);
                }
                self.submit_wait(enc);
                self.baked_flip = Some(flip);
                tm.light = t.elapsed().as_secs_f64() * 1000.0;
            }
        }
        // the frame
        let need = match &self.frame { Some((fw, fh, _, _)) => (*fw, *fh) != (w, h), None => true };
        if need {
            use wgpu::TextureUsages as U;
            let (t, v) = mk_tex(&self.dev, w, h, U::RENDER_ATTACHMENT | U::COPY_SRC);
            self.frame = Some((w, h, t, v));
        }
        let frame_v = self.frame.as_ref().unwrap().3.clone();
        let fmap = if self.opts.frame_y_up { [0.0, -1.0, h as f32] } else { [0.0, 1.0, 0.0] };
        let t = Instant::now();
        let fdata = if wants_light { frame_data(&job.data, flip, t_extra) } else { job.data.clone() };
        {
            let mut enc = self.dev.create_command_encoder(&Default::default());
            let tex = if wants_light { &atlas_v } else { &dummy };
            self.draw(&mut enc, pipe, &frame_v, (w, h), true, tex, next(), &fdata, Self::rect(0.0, 0.0, w as f32, h as f32), fmap);
            self.submit_wait(enc);
        }
        tm.frame = t.elapsed().as_secs_f64() * 1000.0;
        // contrails: each segment's stroke rectangle, butt caps, in order, premultiplied over the frame
        let t = Instant::now();
        if !job.contrails.is_empty() {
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
                self.draw(&mut enc, pipe, &frame_v, (w, h), false, tex, s, &c.data, corners, fmap);
            }
            self.submit_wait(enc);
        }
        tm.contrails = t.elapsed().as_secs_f64() * 1000.0;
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
