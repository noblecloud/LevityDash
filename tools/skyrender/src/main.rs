//! skyrender: draws LevityDash's sky (clouds.frag, the same shader the Qt layer uses) in its own process
//! with wgpu and publishes finished frames through a memory-mapped ring file.
//!
//! wgpu picks Metal on macOS (Intel included), Direct3D 12 on Windows and Vulkan on Linux, so one binary
//! source covers every platform the app runs on. The GUI process never touches the GPU for the sky: it
//! writes a small parameter block into the file and reads the newest finished frame back out of it.
//!
//! File layout (little endian, see shm.py on the Python side):
//!   0   u32 magic 'SKY1'   4 u32 width   8 u32 height   12 u32 slots   16 u32 frame bytes   20 u32 reserved
//!   24  u64 params_seq (written by the app, odd while writing)   32 f32[16] data1..data4   96 f32 time0
//!   100 f32 rate   104 f32 fps   108 u32 quit   112 u64 frames_written   120 f64 last_render_ms
//!   128.. slots: each is { u64 seq (odd while writing), f64 sky_time, f64 wall_unix, pad to 32 } + RGBA8 pixels
use anyhow::{Context, Result};
use clap::Parser;
use memmap2::MmapMut;
use std::{fs::OpenOptions, path::PathBuf, time::{Duration, Instant, SystemTime, UNIX_EPOCH}};
use std::sync::atomic::{fence, Ordering};

const HEADER: usize = 128;
const SLOT_HEAD: usize = 32;

const SHIM: &str = r#"#version 440
#define TAU 6.28318530718
#define SQRT2 1.41421356237
layout(location = 0) out vec4 fragColor;
layout(std140, set = 0, binding = 0) uniform Params { vec4 data1; vec4 data2; vec4 data3; vec4 data4; };
#define fragCoord vec2(gl_FragCoord.x, data1.y - gl_FragCoord.y)
const float globalAlpha = 1.0;
"#;

const VERT: &str = r#"
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4<f32> {
    let p = vec2<f32>(f32((i << 1u) & 2u), f32(i & 2u));
    return vec4<f32>(p * 2.0 - 1.0, 0.0, 1.0);
}"#;

#[derive(Parser)]
struct Args {
    /// Ring file shared with the app (created if missing).
    #[arg(long)]
    shm: Option<PathBuf>,
    #[arg(long, default_value_t = 960)]
    width: u32,
    #[arg(long, default_value_t = 540)]
    height: u32,
    #[arg(long, default_value_t = 3)]
    slots: u32,
    /// Render N frames to PNGs in --out (one per --step seconds of sky time) and exit.
    #[arg(long)]
    frames: Option<u32>,
    #[arg(long, default_value = "out")]
    out: PathBuf,
    #[arg(long, default_value_t = 1.0)]
    step: f32,
    /// data1..data4 as 16 comma separated floats (frames mode); default is a mid-day cumulus sky.
    #[arg(long)]
    params: Option<String>,
    /// Frames per second to publish in ring mode (overridden by the app's fps field).
    #[arg(long, default_value_t = 1.0)]
    fps: f32,
    /// Print timing per frame.
    #[arg(long)]
    verbose: bool,
}

fn shader_source() -> String {
    let src = include_str!("../../../src/LevityDash/lib/ui/frontends/PySide/canvas/shaders/clouds.frag");
    let mut out = String::new();
    for line in src.lines() {
        if line.starts_with("#version") { continue; }
        if line.trim_start().starts_with("QC_INCLUDE") { out.push_str(SHIM); out.push('\n'); continue; }
        out.push_str(line); out.push('\n');
    }
    out
}

struct Gpu {
    device: wgpu::Device,
    queue: wgpu::Queue,
    pipeline: wgpu::RenderPipeline,
    bind: wgpu::BindGroup,
    ubuf: wgpu::Buffer,
    tex: wgpu::Texture,
    view: wgpu::TextureView,
    readback: wgpu::Buffer,
    padded: u32,
    w: u32,
    h: u32,
}

impl Gpu {
    fn new(w: u32, h: u32) -> Result<Self> {
        let instance = wgpu::Instance::new(&wgpu::InstanceDescriptor::default());
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::HighPerformance,
            ..Default::default()
        })).context("no GPU adapter")?;
        let info = adapter.get_info();
        eprintln!("adapter: {} ({:?}, {:?})", info.name, info.backend, info.device_type);
        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor::default()))?;
        let vs = device.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("vs"), source: wgpu::ShaderSource::Wgsl(VERT.into()) });
        let fs = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("clouds"),
            source: wgpu::ShaderSource::Glsl { shader: shader_source().into(), stage: wgpu::naga::ShaderStage::Fragment, defines: Default::default() },
        });
        let bgl = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: None,
            entries: &[wgpu::BindGroupLayoutEntry {
                binding: 0, visibility: wgpu::ShaderStages::FRAGMENT,
                ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None },
                count: None,
            }],
        });
        let layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: None, bind_group_layouts: &[&bgl], push_constant_ranges: &[] });
        let fmt = wgpu::TextureFormat::Rgba8Unorm;
        let pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: None, layout: Some(&layout),
            vertex: wgpu::VertexState { module: &vs, entry_point: Some("vs"), compilation_options: Default::default(), buffers: &[] },
            fragment: Some(wgpu::FragmentState { module: &fs, entry_point: Some("main"), compilation_options: Default::default(),
                targets: &[Some(fmt.into())] }),
            primitive: Default::default(), depth_stencil: None, multisample: Default::default(), multiview: None, cache: None,
        });
        let ubuf = device.create_buffer(&wgpu::BufferDescriptor { label: None, size: 64, usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        let bind = device.create_bind_group(&wgpu::BindGroupDescriptor { label: None, layout: &bgl, entries: &[wgpu::BindGroupEntry { binding: 0, resource: ubuf.as_entire_binding() }] });
        let tex = device.create_texture(&wgpu::TextureDescriptor {
            label: None, size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 }, mip_level_count: 1, sample_count: 1,
            dimension: wgpu::TextureDimension::D2, format: fmt,
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::COPY_SRC, view_formats: &[],
        });
        let view = tex.create_view(&Default::default());
        let padded = (w * 4 + 255) / 256 * 256;
        let readback = device.create_buffer(&wgpu::BufferDescriptor { label: None, size: (padded * h) as u64, usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        Ok(Self { device, queue, pipeline, bind, ubuf, tex, view, readback, padded, w, h })
    }

}

fn render_into(g: &Gpu, data: &[f32; 16], dst: &mut [u8]) {
    g.queue.write_buffer(&g.ubuf, 0, bytemuck::cast_slice(data));
    let mut enc = g.device.create_command_encoder(&Default::default());
    {
        let mut pass = enc.begin_render_pass(&wgpu::RenderPassDescriptor {
            label: None,
            color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: &g.view, resolve_target: None, ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store } })],
            depth_stencil_attachment: None, timestamp_writes: None, occlusion_query_set: None,
        });
        pass.set_pipeline(&g.pipeline);
        pass.set_bind_group(0, &g.bind, &[]);
        pass.draw(0..3, 0..1);
    }
    enc.copy_texture_to_buffer(
        wgpu::TexelCopyTextureInfo { texture: &g.tex, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
        wgpu::TexelCopyBufferInfo { buffer: &g.readback, layout: wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(g.padded), rows_per_image: Some(g.h) } },
        wgpu::Extent3d { width: g.w, height: g.h, depth_or_array_layers: 1 },
    );
    g.queue.submit([enc.finish()]);
    let slice = g.readback.slice(..);
    slice.map_async(wgpu::MapMode::Read, |r| r.expect("map"));
    g.device.poll(wgpu::PollType::Wait).expect("poll");
    {
        let mapped = slice.get_mapped_range();
        let row = (g.w * 4) as usize;
        for y in 0..g.h as usize {
            dst[y * row..(y + 1) * row].copy_from_slice(&mapped[y * g.padded as usize..y * g.padded as usize + row]);
        }
    }
    g.readback.unmap();
}

fn default_params(w: u32, h: u32) -> [f32; 16] {
    // data1 = w, h, wisp, view code (span 4 km * 10 * 1000 + tilt 0 + 100); data2 = sun az, el, wind dir, speed
    [w as f32, h as f32, 1.0, 40000.0 + 100.0,
     -0.4, 0.55, 0.3, 0.6,
     0.55, 0.25, 0.2, 0.0,
     0.0, 0.0, 0.0, 0.0]
}

fn main() -> Result<()> {
    let a = Args::parse();
    let gpu = Gpu::new(a.width, a.height)?;
    let frame_bytes = (a.width * a.height * 4) as usize;
    let mut params = match &a.params {
        Some(s) => { let v: Vec<f32> = s.split(',').map(|x| x.trim().parse().unwrap()).collect(); let mut p = [0f32; 16]; p.copy_from_slice(&v); p }
        None => default_params(a.width, a.height),
    };

    if let Some(n) = a.frames {
        std::fs::create_dir_all(&a.out)?;
        let mut buf = vec![0u8; frame_bytes];
        for i in 0..n {
            params[15] = i as f32 * a.step;
            let t = Instant::now();
            render_into(&gpu, &params, &mut buf);
            eprintln!("frame {i}: {:.1} ms", t.elapsed().as_secs_f64() * 1000.0);
            image::save_buffer(a.out.join(format!("frame_{i:03}.png")), &buf, a.width, a.height, image::ColorType::Rgba8)?;
        }
        return Ok(());
    }

    let path = a.shm.clone().context("--shm or --frames required")?;
    let slot_size = SLOT_HEAD + frame_bytes;
    let total = HEADER + slot_size * a.slots as usize;
    let file = OpenOptions::new().read(true).write(true).create(true).truncate(true).open(&path)?;
    file.set_len(total as u64)?;
    let mut mm = unsafe { MmapMut::map_mut(&file)? };
    let put32 = |m: &mut MmapMut, o: usize, v: u32| m[o..o + 4].copy_from_slice(&v.to_le_bytes());
    put32(&mut mm, 0, 0x31594b53);
    put32(&mut mm, 4, a.width); put32(&mut mm, 8, a.height); put32(&mut mm, 12, a.slots); put32(&mut mm, 16, frame_bytes as u32);
    mm[104..108].copy_from_slice(&a.fps.to_le_bytes());
    mm[100..104].copy_from_slice(&1.0f32.to_le_bytes());
    mm[96..100].copy_from_slice(&0.0f32.to_le_bytes());
    for (i, v) in params.iter().enumerate() { mm[32 + i * 4..36 + i * 4].copy_from_slice(&v.to_le_bytes()); }
    let rd32 = |m: &MmapMut, o: usize| f32::from_le_bytes(m[o..o + 4].try_into().unwrap());
    let rd64 = |m: &MmapMut, o: usize| u64::from_le_bytes(m[o..o + 8].try_into().unwrap());

    let mut seen_params = 0u64;
    let mut base = Instant::now();
    let mut time0 = 0f32;
    let mut written = 0u64;
    let mut scratch = vec![0u8; frame_bytes];
    eprintln!("skyrender ready: {} {}x{} x{} slots", path.display(), a.width, a.height, a.slots);
    loop {
        if u32::from_le_bytes(mm[108..112].try_into().unwrap()) != 0 { break; }
        // Take the app's parameter block if it changed (seqlock: even and unchanged around the copy).
        let s1 = rd64(&mm, 24);
        if s1 % 2 == 0 && s1 != seen_params {
            fence(Ordering::Acquire);
            let mut p = [0f32; 16];
            for i in 0..16 { p[i] = rd32(&mm, 32 + i * 4); }
            let t0 = rd32(&mm, 96);
            if rd64(&mm, 24) == s1 { params = p; time0 = t0; base = Instant::now(); seen_params = s1; }
        }
        let rate = rd32(&mm, 100);
        let fps = rd32(&mm, 104).max(0.01);
        let sky_t = time0 + base.elapsed().as_secs_f32() * rate;
        params[15] = sky_t;
        let t = Instant::now();
        render_into(&gpu, &params, &mut scratch);
        let ms = t.elapsed().as_secs_f64() * 1000.0;
        let slot = (written % a.slots as u64) as usize;
        let o = HEADER + slot * slot_size;
        let seq = rd64(&mm, o);
        mm[o..o + 8].copy_from_slice(&(seq | 1).to_le_bytes()); // odd: being written
        fence(Ordering::Release);
        mm[o + 8..o + 16].copy_from_slice(&(sky_t as f64).to_le_bytes());
        let wall = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs_f64();
        mm[o + 16..o + 24].copy_from_slice(&wall.to_le_bytes());
        mm[o + SLOT_HEAD..o + SLOT_HEAD + frame_bytes].copy_from_slice(&scratch);
        fence(Ordering::Release);
        mm[o..o + 8].copy_from_slice(&((seq | 1) + 1).to_le_bytes());
        written += 1;
        mm[112..120].copy_from_slice(&written.to_le_bytes());
        mm[120..128].copy_from_slice(&ms.to_le_bytes());
        if a.verbose { eprintln!("frame {written}: gpu+readback {ms:.1} ms sky_t {sky_t:.2}"); }
        let budget = Duration::from_secs_f32(1.0 / fps);
        if let Some(rest) = budget.checked_sub(t.elapsed()) { std::thread::sleep(rest); }
    }
    Ok(())
}
