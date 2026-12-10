//! levityengine (spike): a whole frame of the dashboard in one wgpu process.
//!
//! Python (or the headless Qt layout service from feat/levity-web) owns data, units and layout and hands over a
//! scene: card rectangles plus the already-formatted display strings. This process owns every pixel:
//! sky (clouds.frag) -> blurred sky -> glass cards (refraction, sun-lit rim, sun-driven shadow) -> text with
//! sun-driven shadows. Offscreen here (PNG out, --bench for timing); the same passes can target a window or the shared ring.
use anyhow::{Context, Result};
use clap::Parser;
use glyphon::{Attrs, Buffer, Cache, Color, Family, FontSystem, Metrics, Resolution, Shaping, SwashCache, TextArea, TextAtlas, TextBounds, TextRenderer, Viewport, Weight};
use serde::Deserialize;
use std::{path::PathBuf, time::Instant};
use wgpu::util::DeviceExt;

const SHIM: &str = r#"#version 440
#define TAU 6.28318530718
#define SQRT2 1.41421356237
layout(location = 0) out vec4 fragColor;
layout(std140, set = 0, binding = 0) uniform Params { vec4 data1; vec4 data2; vec4 data3; vec4 data4; };
#define fragCoord vec2(gl_FragCoord.x, data1.y - gl_FragCoord.y)
const float globalAlpha = 1.0;
"#;

const FULLSCREEN: &str = r#"
struct VOut { @builtin(position) pos: vec4<f32>, @location(0) uv: vec2<f32> };
@vertex fn vs(@builtin(vertex_index) i: u32) -> VOut {
    let p = vec2<f32>(f32((i << 1u) & 2u), f32(i & 2u));
    var o: VOut; o.pos = vec4<f32>(p * 2.0 - 1.0, 0.0, 1.0); o.uv = vec2<f32>(p.x, 1.0 - p.y); return o;
}
@group(0) @binding(0) var src: texture_2d<f32>;
@group(0) @binding(1) var samp: sampler;
@group(0) @binding(2) var<uniform> dir: vec4<f32>; // xy = one texel step of the blur, zw unused
@fragment fn blit(v: VOut) -> @location(0) vec4<f32> { return textureSample(src, samp, v.uv); }
@fragment fn blur(v: VOut) -> @location(0) vec4<f32> {
    // 9-tap gaussian (sigma ~ 2.2 texels) as 5 bilinear taps
    let o1 = 1.3846153846; let o2 = 3.2307692308;
    var c = textureSample(src, samp, v.uv) * 0.2270270270;
    c += textureSample(src, samp, v.uv + dir.xy * o1) * 0.3162162162;
    c += textureSample(src, samp, v.uv - dir.xy * o1) * 0.3162162162;
    c += textureSample(src, samp, v.uv + dir.xy * o2) * 0.0702702703;
    c += textureSample(src, samp, v.uv - dir.xy * o2) * 0.0702702703;
    return c;
}
"#;

const CARD: &str = r#"
struct Frame { vp: vec4<f32>,   // w, h, light.x, light.y (screen space, towards the sun)
               sun: vec4<f32> }; // elevation rad, shadow length px, shadow blur px, light strength
@group(0) @binding(0) var<uniform> fr: Frame;
@group(0) @binding(1) var blurred: texture_2d<f32>;
@group(0) @binding(2) var samp: sampler;
struct Inst { @location(0) rect: vec4<f32>, @location(1) style: vec4<f32>, @location(2) tint: vec4<f32> }; // style: radius, bevel, refraction px, depth(0..1)
struct VOut { @builtin(position) pos: vec4<f32>, @location(0) p: vec2<f32>, @location(1) half: vec2<f32>,
              @location(2) style: vec4<f32>, @location(3) tint: vec4<f32>, @location(4) centre: vec2<f32> };
@vertex fn vs(@builtin(vertex_index) i: u32, inst: Inst) -> VOut {
    let c = vec2<f32>(f32(i & 1u), f32((i >> 1u) & 1u));
    let margin = fr.sun.y + fr.sun.z * 2.0 + 8.0;
    let half = inst.rect.zw * 0.5;
    let centre = inst.rect.xy + half;
    let px = centre + (c * 2.0 - 1.0) * (half + vec2<f32>(margin));
    var o: VOut;
    o.pos = vec4<f32>(px.x / fr.vp.x * 2.0 - 1.0, 1.0 - px.y / fr.vp.y * 2.0, 0.0, 1.0);
    o.p = px - centre; o.half = half; o.style = inst.style; o.tint = inst.tint; o.centre = centre;
    return o;
}
fn sdBox(p: vec2<f32>, b: vec2<f32>, r: f32) -> f32 { let q = abs(p) - b + vec2<f32>(r); return length(max(q, vec2<f32>(0.0))) + min(max(q.x, q.y), 0.0) - r; }
@fragment fn fs(v: VOut) -> @location(0) vec4<f32> {
    let r = v.style.x; let bevel = v.style.y; let refr = v.style.z; let depth = v.style.w;
    let d = sdBox(v.p, v.half, r);
    let light = vec2<f32>(fr.vp.z, fr.vp.w);
    if (d > 0.0) {
        // Shadow: offset away from the sun, longer and softer the lower the sun (lengths come from the host).
        let ds = sdBox(v.p - (-light) * fr.sun.y, v.half, r);
        let a = (1.0 - smoothstep(-fr.sun.z * 0.3, fr.sun.z, ds)) * 0.30 * depth;
        return vec4<f32>(0.0, 0.0, 0.0, a);
    }
    let e = 1.0;
    let g = normalize(vec2<f32>(sdBox(v.p + vec2<f32>(e, 0.0), v.half, r) - sdBox(v.p - vec2<f32>(e, 0.0), v.half, r),
                                sdBox(v.p + vec2<f32>(0.0, e), v.half, r) - sdBox(v.p - vec2<f32>(0.0, e), v.half, r)) + vec2<f32>(1e-5));
    let inside = clamp(-d / bevel, 0.0, 1.0);
    let lens = pow(1.0 - inside, 2.5);                   // 1 at the rim, 0 deep inside
    let frag = v.centre + v.p;
    let uv = (frag + g * lens * refr) / fr.vp.xy;        // sample further in near the rim: the rim bends the sky
    var col = textureSample(blurred, samp, uv).rgb;
    let luma = dot(col, vec3<f32>(0.299, 0.587, 0.114));
    col = mix(vec3<f32>(luma), col, 1.25);               // frost saturation
    col = mix(col, v.tint.rgb, v.tint.a);
    let facing = max(dot(g, light), 0.0);
    let rimLit = lens * (0.18 + 0.9 * facing) * fr.sun.w;
    let rimShade = lens * max(dot(g, -light), 0.0) * 0.12;
    col = col + vec3<f32>(1.0, 0.96, 0.9) * rimLit - vec3<f32>(rimShade);
    col = col + vec3<f32>(0.05) * smoothstep(0.0, 1.0, 1.0 - (v.p.y + v.half.y) / (2.0 * v.half.y)) ; // top sheen
    let a = 1.0 - smoothstep(-1.0, 0.5, d);
    return vec4<f32>(col * a, a);
}
"#;

#[derive(Deserialize)] struct Scene { viewport: Vp, sky: Sky, #[serde(default)] items: Vec<Item> }
#[derive(Deserialize)] struct Vp { w: u32, h: u32 }
#[derive(Deserialize)] struct Sky {
    #[serde(default = "d06")] low: f32, #[serde(default)] mid: f32, #[serde(default = "d02")] high: f32, #[serde(default)] storm: f32,
    #[serde(default = "dm25")] sun_az: f32, #[serde(default = "d32")] sun_el: f32, #[serde(default = "d70")] wind: f32, #[serde(default = "d1")] wind_speed: f32,
    #[serde(default = "d13")] wisp: f32, #[serde(default = "d5")] span: f32, #[serde(default = "d30")] tilt: f32, #[serde(default)] time: f32,
}
fn d06() -> f32 { 0.6 } fn d02() -> f32 { 0.2 } fn dm25() -> f32 { -25.0 } fn d32() -> f32 { 32.0 } fn d70() -> f32 { 70.0 } fn d1() -> f32 { 1.0 } fn d13() -> f32 { 1.3 } fn d5() -> f32 { 5.0 } fn d30() -> f32 { 30.0 }
#[derive(Deserialize)] struct Item { name: String, rect: [f32; 4], #[serde(default)] card: Option<CardStyle>, #[serde(default)] texts: Vec<Text> }
#[derive(Deserialize)] struct CardStyle { #[serde(default = "d28")] radius: f32, #[serde(default = "d18")] bevel: f32, #[serde(default = "d16")] refraction: f32, #[serde(default = "d1")] depth: f32, #[serde(default = "tint0")] tint: [f32; 4] }
fn d28() -> f32 { 28.0 } fn d18() -> f32 { 18.0 } fn d16() -> f32 { 16.0 } fn tint0() -> [f32; 4] { [0.9, 0.95, 1.0, 0.10] }
#[derive(Deserialize)] struct Text { rect: [f32; 4], text: String, size: f32, #[serde(default = "d400")] weight: u16, #[serde(default = "white")] color: [f32; 4], #[serde(default)] align: String, #[serde(default = "dfont")] font: String, #[serde(default = "dtrue")] shadow: bool }
fn d400() -> u16 { 400 } fn white() -> [f32; 4] { [1.0; 4] } fn dfont() -> String { "Inter Display".into() } fn dtrue() -> bool { true }

#[derive(clap::Parser)]
struct Args {
    scene: PathBuf,
    #[arg(long, default_value = "engine.png")] out: PathBuf,
    /// Render this many frames and print timings (sky time advances 1 s per frame).
    #[arg(long, default_value_t = 1)] frames: u32,
    /// Extra font file to load (e.g. a variable font).
    #[arg(long)] font: Vec<PathBuf>,
    #[arg(long, default_value_t = 2)] sky_div: u32,
}

#[repr(C)] #[derive(Clone, Copy, bytemuck::Pod, bytemuck::Zeroable)]
struct Inst { rect: [f32; 4], style: [f32; 4], tint: [f32; 4] }

fn fullscreen_pass(dev: &wgpu::Device, fs_entry: &str, module: &wgpu::ShaderModule, bgl: &wgpu::BindGroupLayout, fmt: wgpu::TextureFormat) -> wgpu::RenderPipeline {
    let layout = dev.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: None, bind_group_layouts: &[bgl], push_constant_ranges: &[] });
    dev.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
        label: Some(fs_entry), layout: Some(&layout),
        vertex: wgpu::VertexState { module, entry_point: Some("vs"), compilation_options: Default::default(), buffers: &[] },
        fragment: Some(wgpu::FragmentState { module, entry_point: Some(fs_entry), compilation_options: Default::default(), targets: &[Some(fmt.into())] }),
        primitive: Default::default(), depth_stencil: None, multisample: Default::default(), multiview: None, cache: None,
    })
}

fn pass<'a>(enc: &'a mut wgpu::CommandEncoder, view: &'a wgpu::TextureView, load: wgpu::LoadOp<wgpu::Color>) -> wgpu::RenderPass<'a> {
    enc.begin_render_pass(&wgpu::RenderPassDescriptor { label: None,
        color_attachments: &[Some(wgpu::RenderPassColorAttachment { view, resolve_target: None, ops: wgpu::Operations { load, store: wgpu::StoreOp::Store } })],
        depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None })
}

fn tex(dev: &wgpu::Device, w: u32, h: u32, usage: wgpu::TextureUsages) -> (wgpu::Texture, wgpu::TextureView) {
    let t = dev.create_texture(&wgpu::TextureDescriptor { label: None, size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 }, mip_level_count: 1, sample_count: 1,
        dimension: wgpu::TextureDimension::D2, format: wgpu::TextureFormat::Rgba8Unorm, usage: usage | wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::TEXTURE_BINDING, view_formats: &[] });
    let v = t.create_view(&Default::default());
    (t, v)
}

fn main() -> Result<()> {
    let a = Args::parse();
    let scene: Scene = serde_json::from_str(&std::fs::read_to_string(&a.scene)?).context("scene json")?;
    let (w, h) = (scene.viewport.w, scene.viewport.h);
    let (sw, sh) = (w / a.sky_div, h / a.sky_div);
    let (qw, qh) = (w / 4, h / 4);

    let instance = wgpu::Instance::new(&wgpu::InstanceDescriptor::default());
    let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions { power_preference: wgpu::PowerPreference::HighPerformance, ..Default::default() })).context("no adapter")?;
    let info = adapter.get_info();
    eprintln!("adapter: {} ({:?}, {:?})", info.name, info.backend, info.device_type);
    let (dev, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor::default()))?;
    let fmt = wgpu::TextureFormat::Rgba8Unorm;

    // --- sky pipeline (clouds.frag through the shim) ---
    let src = include_str!("../../../../src/LevityDash/lib/ui/frontends/PySide/canvas/shaders/clouds.frag");
    let mut glsl = String::new();
    for l in src.lines() { if l.starts_with("#version") { continue; } if l.trim_start().starts_with("QC_INCLUDE") { glsl.push_str(SHIM); } else { glsl.push_str(l); } glsl.push('\n'); }
    let sky_fs = dev.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("clouds"), source: wgpu::ShaderSource::Glsl { shader: glsl.into(), stage: wgpu::naga::ShaderStage::Fragment, defines: Default::default() } });
    let vs_only = dev.create_shader_module(wgpu::ShaderModuleDescriptor { label: None, source: wgpu::ShaderSource::Wgsl(FULLSCREEN.into()) });
    let sky_bgl = dev.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor { label: None, entries: &[wgpu::BindGroupLayoutEntry { binding: 0, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None }, count: None }] });
    let sky_pl = dev.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: None, bind_group_layouts: &[&sky_bgl], push_constant_ranges: &[] });
    let sky_pipe = dev.create_render_pipeline(&wgpu::RenderPipelineDescriptor { label: None, layout: Some(&sky_pl),
        vertex: wgpu::VertexState { module: &vs_only, entry_point: Some("vs"), compilation_options: Default::default(), buffers: &[] },
        fragment: Some(wgpu::FragmentState { module: &sky_fs, entry_point: Some("main"), compilation_options: Default::default(), targets: &[Some(fmt.into())] }),
        primitive: Default::default(), depth_stencil: None, multisample: Default::default(), multiview: None, cache: None });
    let sky_ubuf = dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: 64, usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
    let sky_bind = dev.create_bind_group(&wgpu::BindGroupDescriptor { label: None, layout: &sky_bgl, entries: &[wgpu::BindGroupEntry { binding: 0, resource: sky_ubuf.as_entire_binding() }] });

    // --- blit / blur ---
    let img_bgl = dev.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor { label: None, entries: &[
        wgpu::BindGroupLayoutEntry { binding: 0, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Texture { sample_type: wgpu::TextureSampleType::Float { filterable: true }, view_dimension: wgpu::TextureViewDimension::D2, multisampled: false }, count: None },
        wgpu::BindGroupLayoutEntry { binding: 1, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering), count: None },
        wgpu::BindGroupLayoutEntry { binding: 2, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None }, count: None },
    ] });
    let blit_pipe = fullscreen_pass(&dev, "blit", &vs_only, &img_bgl, fmt);
    let blur_pipe = fullscreen_pass(&dev, "blur", &vs_only, &img_bgl, fmt);
    let samp = dev.create_sampler(&wgpu::SamplerDescriptor { mag_filter: wgpu::FilterMode::Linear, min_filter: wgpu::FilterMode::Linear, address_mode_u: wgpu::AddressMode::ClampToEdge, address_mode_v: wgpu::AddressMode::ClampToEdge, ..Default::default() });
    let ubuf_for = |v: [f32; 4]| dev.create_buffer_init(&wgpu::util::BufferInitDescriptor { label: None, contents: bytemuck::cast_slice(&v), usage: wgpu::BufferUsages::UNIFORM });
    let bind_for = |view: &wgpu::TextureView, u: &wgpu::Buffer| dev.create_bind_group(&wgpu::BindGroupDescriptor { label: None, layout: &img_bgl, entries: &[
        wgpu::BindGroupEntry { binding: 0, resource: wgpu::BindingResource::TextureView(view) },
        wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::Sampler(&samp) },
        wgpu::BindGroupEntry { binding: 2, resource: u.as_entire_binding() } ] });

    let (_sky_t, sky_v) = tex(&dev, sw, sh, wgpu::TextureUsages::empty());
    let (_q1_t, q1_v) = tex(&dev, qw, qh, wgpu::TextureUsages::empty());
    let (_q2_t, q2_v) = tex(&dev, qw, qh, wgpu::TextureUsages::empty());
    let (out_t, out_v) = tex(&dev, w, h, wgpu::TextureUsages::COPY_SRC);
    let u_none = ubuf_for([0.0; 4]);
    let u_h = ubuf_for([1.0 / qw as f32, 0.0, 0.0, 0.0]);
    let u_v = ubuf_for([0.0, 1.0 / qh as f32, 0.0, 0.0]);
    let b_blit_sky = bind_for(&sky_v, &u_none);
    let b_down_h = bind_for(&sky_v, &u_h);   // sky (half res) -> q1, horizontal
    let b_q1_v = bind_for(&q1_v, &u_v);       // q1 -> q2, vertical
    let b_q2 = bind_for(&q2_v, &u_none);

    // --- cards ---
    let sun_az = scene.sky.sun_az.to_radians(); let sun_el = scene.sky.sun_el.to_radians().max(0.05);
    let light = [sun_az.sin(), -sun_az.cos()];
    let cot = (1.0 / sun_el.tan()).min(6.0);
    let shadow_len = (10.0 * cot).clamp(4.0, 60.0);       // longer as the sun lowers
    let shadow_blur = (8.0 + 7.0 * cot).clamp(8.0, 60.0); // and softer
    let strength = sun_el.sin().clamp(0.25, 1.0);
    let frame_u = dev.create_buffer_init(&wgpu::util::BufferInitDescriptor { label: None,
        contents: bytemuck::cast_slice(&[w as f32, h as f32, light[0], light[1], sun_el, shadow_len, shadow_blur, strength]), usage: wgpu::BufferUsages::UNIFORM });
    let card_bgl = dev.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor { label: None, entries: &[
        wgpu::BindGroupLayoutEntry { binding: 0, visibility: wgpu::ShaderStages::VERTEX_FRAGMENT, ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None }, count: None },
        wgpu::BindGroupLayoutEntry { binding: 1, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Texture { sample_type: wgpu::TextureSampleType::Float { filterable: true }, view_dimension: wgpu::TextureViewDimension::D2, multisampled: false }, count: None },
        wgpu::BindGroupLayoutEntry { binding: 2, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering), count: None } ] });
    let card_bind = dev.create_bind_group(&wgpu::BindGroupDescriptor { label: None, layout: &card_bgl, entries: &[
        wgpu::BindGroupEntry { binding: 0, resource: frame_u.as_entire_binding() },
        wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::TextureView(&q2_v) },
        wgpu::BindGroupEntry { binding: 2, resource: wgpu::BindingResource::Sampler(&samp) } ] });
    let card_mod = dev.create_shader_module(wgpu::ShaderModuleDescriptor { label: None, source: wgpu::ShaderSource::Wgsl(CARD.into()) });
    let card_pl = dev.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: None, bind_group_layouts: &[&card_bgl], push_constant_ranges: &[] });
    let card_pipe = dev.create_render_pipeline(&wgpu::RenderPipelineDescriptor { label: None, layout: Some(&card_pl),
        vertex: wgpu::VertexState { module: &card_mod, entry_point: Some("vs"), compilation_options: Default::default(), buffers: &[wgpu::VertexBufferLayout {
            array_stride: 48, step_mode: wgpu::VertexStepMode::Instance, attributes: &wgpu::vertex_attr_array![0 => Float32x4, 1 => Float32x4, 2 => Float32x4] }] },
        fragment: Some(wgpu::FragmentState { module: &card_mod, entry_point: Some("fs"), compilation_options: Default::default(), targets: &[Some(wgpu::ColorTargetState { format: fmt,
            blend: Some(wgpu::BlendState { color: wgpu::BlendComponent { src_factor: wgpu::BlendFactor::One, dst_factor: wgpu::BlendFactor::OneMinusSrcAlpha, operation: wgpu::BlendOperation::Add }, alpha: wgpu::BlendComponent::OVER }),
            write_mask: wgpu::ColorWrites::ALL })] }),
        primitive: wgpu::PrimitiveState { topology: wgpu::PrimitiveTopology::TriangleStrip, ..Default::default() }, depth_stencil: None, multisample: Default::default(), multiview: None, cache: None });
    let insts: Vec<Inst> = scene.items.iter().filter_map(|i| i.card.as_ref().map(|c| Inst { rect: i.rect, style: [c.radius, c.bevel, c.refraction, c.depth], tint: c.tint })).collect();
    let inst_buf = dev.create_buffer_init(&wgpu::util::BufferInitDescriptor { label: None, contents: bytemuck::cast_slice(&insts), usage: wgpu::BufferUsages::VERTEX });

    // --- text ---
    let mut fonts = FontSystem::new();
    for f in &a.font { fonts.db_mut().load_font_file(f).context("font")?; }
    let mut swash = SwashCache::new();
    let cache = Cache::new(&dev);
    let mut viewport = Viewport::new(&dev, &cache);
    let mut atlas = TextAtlas::new(&dev, &queue, &cache, fmt);
    let mut renderer = TextRenderer::new(&mut atlas, &dev, wgpu::MultisampleState::default(), None);
    viewport.update(&queue, Resolution { width: w, height: h });
    struct Placed { buf: Buffer, x: f32, y: f32, w: f32, h: f32, color: [f32; 4], shadow: bool }
    let mut placed = Vec::new();
    for it in &scene.items { for t in &it.texts {
        let mut b = Buffer::new(&mut fonts, Metrics::new(t.size, t.size * 1.15));
        b.set_size(&mut fonts, Some(t.rect[2]), Some(t.rect[3]));
        b.set_text(&mut fonts, &t.text, &Attrs::new().family(Family::Name(&t.font)).weight(Weight(t.weight)), Shaping::Advanced);
        let al = match t.align.as_str() { "center" => Some(glyphon::cosmic_text::Align::Center), "right" => Some(glyphon::cosmic_text::Align::Right), _ => None };
        for l in b.lines.iter_mut() { l.set_align(al); }
        b.shape_until_scroll(&mut fonts, false);
        placed.push(Placed { buf: b, x: t.rect[0], y: t.rect[1], w: t.rect[2], h: t.rect[3], color: t.color, shadow: t.shadow });
        let _ = &it.name;
    } }
    let col = |c: [f32; 4], a: f32| Color::rgba((c[0] * 255.0) as u8, (c[1] * 255.0) as u8, (c[2] * 255.0) as u8, (c[3] * a * 255.0) as u8);
    let sdir = [-light[0], -light[1]]; // shadows fall away from the sun
    let t_off = (shadow_len * 0.25).clamp(1.5, 12.0);

    let padded = (w * 4 + 255) / 256 * 256;
    let readback = dev.create_buffer(&wgpu::BufferDescriptor { label: None, size: (padded * h) as u64, usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });

    let s = &scene.sky;
    let mut times = Vec::new();
    for f in 0..a.frames {
        let t0 = Instant::now();
        let data: [f32; 16] = [sw as f32, sh as f32, s.wisp, (s.span * 10.0).round() * 1000.0 + s.tilt.clamp(0.0, 80.0) + 100.0,
            s.sun_az.to_radians(), s.sun_el.to_radians(), s.wind.to_radians(), s.wind_speed,
            s.low, s.mid, s.high, s.storm, 0.0, 0.15, 0.09, s.time + f as f32];
        queue.write_buffer(&sky_ubuf, 0, bytemuck::cast_slice(&data));
        // text areas: soft shadow copies first, then the text
        let mut areas = Vec::new();
        for p in &placed {
            let bounds = TextBounds { left: 0, top: 0, right: w as i32, bottom: h as i32 };
            if p.shadow { for k in 1..=3 { let o = t_off * k as f32 / 3.0; areas.push(TextArea { buffer: &p.buf, left: p.x + sdir[0] * o, top: p.y + sdir[1] * o, scale: 1.0, bounds, default_color: col([0.0, 0.0, 0.0, 1.0], 0.16), custom_glyphs: &[] }); } }
        }
        for p in &placed { areas.push(TextArea { buffer: &p.buf, left: p.x, top: p.y, scale: 1.0, bounds: TextBounds { left: 0, top: 0, right: w as i32, bottom: h as i32 }, default_color: col(p.color, 1.0), custom_glyphs: &[] }); let _ = (p.w, p.h); }
        renderer.prepare(&dev, &queue, &mut fonts, &mut atlas, &viewport, areas, &mut swash).context("text prepare")?;

        let mut enc = dev.create_command_encoder(&Default::default());
        { let mut p = pass(&mut enc, &sky_v, wgpu::LoadOp::Clear(wgpu::Color::BLACK)); p.set_pipeline(&sky_pipe); p.set_bind_group(0, &sky_bind, &[]); p.draw(0..3, 0..1); }
        { let mut p = pass(&mut enc, &q1_v, wgpu::LoadOp::Clear(wgpu::Color::BLACK)); p.set_pipeline(&blur_pipe); p.set_bind_group(0, &b_down_h, &[]); p.draw(0..3, 0..1); }
        { let mut p = pass(&mut enc, &q2_v, wgpu::LoadOp::Clear(wgpu::Color::BLACK)); p.set_pipeline(&blur_pipe); p.set_bind_group(0, &b_q1_v, &[]); p.draw(0..3, 0..1); }
        { let mut p = pass(&mut enc, &out_v, wgpu::LoadOp::Clear(wgpu::Color::BLACK));
          p.set_pipeline(&blit_pipe); p.set_bind_group(0, &b_blit_sky, &[]); p.draw(0..3, 0..1);
          if !insts.is_empty() { p.set_pipeline(&card_pipe); p.set_bind_group(0, &card_bind, &[]); p.set_vertex_buffer(0, inst_buf.slice(..)); p.draw(0..4, 0..insts.len() as u32); }
          renderer.render(&atlas, &viewport, &mut p).context("text render")?; }
        let _ = &b_q2;
        enc.copy_texture_to_buffer(wgpu::TexelCopyTextureInfo { texture: &out_t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
            wgpu::TexelCopyBufferInfo { buffer: &readback, layout: wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(padded), rows_per_image: Some(h) } },
            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 });
        queue.submit([enc.finish()]);
        let sl = readback.slice(..); sl.map_async(wgpu::MapMode::Read, |r| r.expect("map")); dev.poll(wgpu::PollType::Wait).ok();
        if f + 1 == a.frames {
            let m = sl.get_mapped_range(); let mut px = vec![0u8; (w * h * 4) as usize];
            for y in 0..h as usize { px[y * w as usize * 4..(y + 1) * w as usize * 4].copy_from_slice(&m[y * padded as usize..y * padded as usize + w as usize * 4]); }
            drop(m);
            image::save_buffer(&a.out, &px, w, h, image::ColorType::Rgba8)?;
        }
        readback.unmap();
        atlas.trim();
        times.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    times.sort_by(|a, b| a.partial_cmp(b).unwrap());
    eprintln!("frames {}: first {:.1} ms, median {:.1} ms, min {:.1} ms (sky {}x{}, out {}x{}, incl. readback)", times.len(), times[0].max(0.0), times[times.len() / 2], times[0], sw, sh, w, h);
    Ok(())
}
