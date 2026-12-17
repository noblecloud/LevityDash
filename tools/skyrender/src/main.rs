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

#[path = "sky.rs"] mod sky;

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

/// One frame through the multi-pass engine (`sky.rs`: noise tile, light bake, frame). The ring carries the frame's data only, so the
/// bake is redone when the app writes a new parameter block (and `--rebake` seconds after the last one); the host will own that
/// policy (`skydraw.rebakeDue`) once it sends jobs.
fn render_into(eng: &mut sky::Engine, w: u32, h: u32, data: &[f32; 16], rebake: bool, since: f32, dst: &mut [u8]) {
    let job = sky::Job { name: String::new(), pixels: [w, h], data: data.to_vec(), light: sky::light_request(data), flip: false, contrails: Vec::new(), reference: None };
    let (px, _t) = eng.render(&job, rebake, since).expect("render");
    dst.copy_from_slice(&px);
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
    let mut eng = sky::Engine::new()?;
    eprintln!("adapter: {}", eng.adapter);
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
            render_into(&mut eng, a.width, a.height, &params, i == 0, i as f32 * a.step, &mut buf);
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
    let mut rebake = true; // the first frame, a new parameter block, or a minute without one
    let mut bake_t = 0f32;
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
            if rd64(&mm, 24) == s1 { params = p; time0 = t0; base = Instant::now(); seen_params = s1; rebake = true; }
        }
        let rate = rd32(&mm, 100);
        let fps = rd32(&mm, 104).max(0.01);
        let sky_t = time0 + base.elapsed().as_secs_f32() * rate;
        params[15] = sky_t;
        if sky_t - bake_t > 60.0 { rebake = true; }
        if rebake { bake_t = sky_t; }
        let t = Instant::now();
        render_into(&mut eng, a.width, a.height, &params, rebake, sky_t - bake_t, &mut scratch);
        rebake = false;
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
