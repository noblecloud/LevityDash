//! skyjob JOB.json [JOB2.json ...] --out out.png|DIR [--frames N] [--compare DIR]
//!
//! Renders sky jobs (the Qt host's multi-pass protocol, see `sky.rs` and README) with wgpu. With several jobs `--out` is a directory
//! (`<name>.png` each) and one engine serves them all, so shader compile and the noise tile are paid once. A job's `reference` PNG (path
//! relative to the job file) is compared: mean abs diff /255 is printed and `--compare DIR` gets `<name>-cmp.png` (ours | reference | diff x4).
#[path = "../sky.rs"] mod sky;
use anyhow::{Context, Result};
use clap::Parser;
use std::path::PathBuf;

#[derive(Parser)]
struct Args {
    jobs: Vec<PathBuf>,
    #[arg(long, default_value = "skyjob.png")] out: PathBuf,
    /// Render N frames (sky time advances `--step` s each) and keep the last; the light bakes only on the first unless --rebake-every.
    #[arg(long, default_value_t = 1)] frames: u32,
    #[arg(long, default_value_t = 1.0)] step: f32,
    /// Bake again every N frames (0: only the first).
    #[arg(long, default_value_t = 0)] rebake_every: u32,
    /// Directory for side-by-side comparison PNGs.
    #[arg(long)] compare: Option<PathBuf>,
    /// fragCoord y of the frame pass counts up from the bottom (the old shim; draws the sky upside down against Qt).
    #[arg(long)] y_up: bool,
    /// Voxel slices baked per frame and page (0 = the whole light bake in one frame). A rebake after the first is spread over ceil(96/N) frames.
    #[arg(long, default_value_t = 0)] bake_slices: u32,
    /// One uber pipeline switching on the runtime mode (the old behaviour) instead of one pipeline per pass kind.
    #[arg(long)] uber: bool,
    /// Compile every pipeline each job needs up front (in parallel) and print the per-pipeline creation ms, before the first frame.
    #[arg(long)] warm: bool,
    /// Do not use GPU timestamp queries even if the adapter has them (wall clock only).
    #[arg(long)] no_gpu_timing: bool,
    /// Check that a spread bake (--bake-slices N, default 12) gives the same atlas and frame as the all-at-once bake, byte for byte.
    #[arg(long)] verify_spread: bool,
    /// Temporal reprojection of the frame pass: march one sub-pixel phase per frame (see --phases) and rebuild the rest from the history.
    #[arg(long)] reproject: bool,
    /// Phases of --reproject: 4 (2x2 checkerboard, a quarter of the pixels per frame) or 2 (column interleave, half).
    #[arg(long, default_value_t = 4)] phases: u32,
    /// Weight (0..1) of the interpolated new samples mixed into the reprojected pixels (0: history only, clamped; 0.25 default).
    #[arg(long, default_value_t = 0.25)] reproject_blend: f32,
    /// Neighbourhood clamp tolerance in 1/255 units.
    #[arg(long, default_value_t = 2.0)] reproject_eps: f32,
    /// Drop the history before this frame number: that frame is a full march.
    #[arg(long)] reproject_reset: Option<u32>,
    /// With --reproject: after every frame render a normal full frame at the same sky time and print the mean abs diff /255 against it
    /// (the first reprojected frame shows ghosting, the last one the convergence). The full renders do not touch the history.
    #[arg(long)] reproject_diff: bool,
    /// Emulate the live host: every frame nudge the sun elevation by this many degrees and the wind speed by 0.01 (a reprojection history must survive that).
    #[arg(long, default_value_t = 0.0)] drift: f32,
    /// Quality preset: low, medium, high (default, the shader as it is) or ultra (`[Sky] cloud-quality`).
    #[arg(long, default_value = "high")] quality: String,
    /// Extra compile-time defines of clouds.frag, `Q_NAME=value` (repeatable, a profiling aid), applied after the preset.
    #[arg(long = "define")] defines: Vec<String>,
    /// Parts switched off in the frame pass: the sum of the shader's DIS_ bits (data3.w = storm + 2 F; 1 silver, 2 orders, 4 neighbour, 8 sky occlusion, 16 bounce,
    /// 32 relief, 64 self-shadow, 128 grain, 256 halo). 0 is the shader as it was.
    #[arg(long, default_value_t = 0)] disable: u32,
    /// Replace the wispiness (data1.z, `clouds-wisp`; `cloud-wisps = false` is 0) of the frame pass.
    #[arg(long)] wisp: Option<f32>,
    /// Draw no contrail strokes of the job (`contrails = false`).
    #[arg(long)] no_contrails: bool,
    /// Cut the frame march and the light bake into N pieces, each its own submit (the picture is byte for byte the same; `[Sky] engine-chunks`).
    #[arg(long, default_value_t = 1)] chunks: u32,
    /// Sleep this many times a piece's wall time after each piece (`[Sky] engine-yield-ratio`).
    #[arg(long, default_value_t = 0.0)] yield_ratio: f32,
    /// Sleep at least this many ms after each piece (`[Sky] engine-yield-ms`).
    #[arg(long, default_value_t = 0.0)] yield_ms: f32,
    /// Aim every piece of the march at this many ms instead of a fixed count (`[Sky] engine-piece-ms`).
    #[arg(long, default_value_t = 0.0)] piece_ms: f32,
}

fn main() -> Result<()> {
    let a = Args::parse();
    anyhow::ensure!(!a.jobs.is_empty(), "give at least one job.json");
    let applied = sky::set_quality(&a.quality, &a.defines.join(","))?;
    if !applied.is_empty() { eprintln!("quality {}: {}", a.quality, applied.iter().map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join(" ")); }
    let mut eng = sky::Engine::new()?;
    eng.opts.frame_y_up = a.y_up; eng.opts.uber = a.uber; eng.opts.bake_slices = a.bake_slices; eng.opts.gpu_timing = !a.no_gpu_timing;
    eng.opts.chunks = a.chunks.max(1); eng.opts.yield_ratio = a.yield_ratio.max(0.0); eng.opts.yield_ms = a.yield_ms.max(0.0); eng.opts.piece_ms = a.piece_ms.max(0.0);
    if a.reproject { anyhow::ensure!(!a.y_up, "--reproject needs the Qt orientation (no --y-up)"); anyhow::ensure!(a.phases == 2 || a.phases == 4, "--phases is 2 or 4"); eng.opts.reproject = Some(sky::Reproject { phases: a.phases, blend: a.reproject_blend, eps: a.reproject_eps / 255.0 }); }
    eprintln!("adapter: {}  timing: {}", eng.adapter, if eng.gpu_timing() { "GPU timestamp queries + wall clock" } else { "wall clock only (no TIMESTAMP_QUERY, or disabled)" });
    let multi = a.jobs.len() > 1;
    if multi { std::fs::create_dir_all(&a.out)?; }
    if let Some(c) = &a.compare { std::fs::create_dir_all(c)?; }
    for path in &a.jobs {
        let job: sky::Job = serde_json::from_str(&std::fs::read_to_string(path)?).with_context(|| format!("job json {}", path.display()))?;
        let name = if job.name.is_empty() { path.file_stem().unwrap().to_string_lossy().to_string() } else { job.name.clone() };
        if a.reproject { eng.warm_resolve(); }
        if a.warm { for (n, ms) in eng.warm(&job) { eprintln!("{name}: warm {n}: pipeline created in {ms:.0} ms"); } }
        if a.verify_spread { verify(&mut eng, &job, &name, if a.bake_slices == 0 { 12 } else { a.bake_slices })?; continue; }
        let mut last = Vec::new(); let mut fullpx: Option<Vec<u8>> = None;
        let mut tm = sky::Timings::default();
        for f in 0..a.frames {
            let mut j = job.clone();
            j.data[15] += f as f32 * a.step;
            if let Some(w) = a.wisp { j.data[2] = w + 4.0 * (j.data[2] / 4.0).floor(); }
            if a.no_contrails { j.contrails.clear(); }
            if a.disable != 0 { j.data[11] += 2.0 * a.disable as f32; }
            if a.drift != 0.0 { j.data[5] += (a.drift * f as f32).to_radians(); j.data[7] += 0.01 * f as f32; }
            let rebake = f == 0 || (a.rebake_every > 0 && f % a.rebake_every == 0);
            let since = if a.rebake_every > 0 { (f % a.rebake_every) as f32 * a.step } else { f as f32 * a.step };
            if a.reproject_reset == Some(f) { eng.reproject_reset(); }
            let (px, t) = eng.render(&j, rebake, since)?;
            eprintln!("{name} frame {f}: {}", t.line());
            if a.reproject && a.reproject_diff {
                // a full frame at the same sky time and bake age (no history use); the reprojection state is left as it was
                let keep = eng.opts.reproject.take();
                let (full, _) = eng.render(&j, false, since)?;
                eng.opts.reproject = keep;
                let d = px.chunks(4).zip(full.chunks(4)).map(|(p, q)| (0..3).map(|c| p[c].abs_diff(q[c]) as u64).sum::<u64>()).sum::<u64>() as f64 / (px.len() / 4 * 3) as f64;
                println!("{name} frame {f}: reprojected vs full render at the same time: mean abs diff {d:.4}/255");
                if f + 1 == a.frames { fullpx = Some(full); }
            }
            last = px; tm = t;
        }
        let _ = tm;
        if let (Some(full), Some(c)) = (&fullpx, &a.compare) {
            // reprojected | full render | diff x4
            let (w, h) = (job.pixels[0] as usize, job.pixels[1] as usize);
            let mut sbs = vec![255u8; w * 3 * h * 4];
            for y in 0..h { for x in 0..w { for ch in 0..4 {
                let i = (y * w + x) * 4 + ch; let o = (y * w * 3 + x) * 4 + ch;
                sbs[o] = last[i]; sbs[o + w * 4] = full[i]; sbs[o + w * 8] = if ch < 3 { last[i].abs_diff(full[i]).saturating_mul(4) } else { 255 };
            } } }
            image::save_buffer(c.join(format!("{name}-reproject.png")), &sbs, w as u32 * 3, h as u32, image::ColorType::Rgba8)?;
        }
        let (w, h) = (job.pixels[0], job.pixels[1]);
        let out = if multi { a.out.join(format!("{name}.png")) } else { a.out.clone() };
        image::save_buffer(&out, &last, w, h, image::ColorType::Rgba8)?;
        if let Some(r) = &job.reference {
            let rp = path.parent().unwrap_or(std::path::Path::new(".")).join(r);
            match image::open(&rp) {
                Ok(img) => {
                    let rf = img.to_rgba8();
                    if rf.dimensions() != (w, h) { eprintln!("{name}: reference is {:?}, ours {w}x{h}", rf.dimensions()); continue; }
                    let mut sum = 0u64; let mut max = 0u8;
                    let mut sbs = vec![0u8; (w * 3 * h * 4) as usize];
                    for y in 0..h as usize { for x in 0..w as usize {
                        let i = (y * w as usize + x) * 4;
                        for c in 0..4 {
                            let (p, q) = (last[i + c], rf.as_raw()[i + c]);
                            if c < 3 { let d = p.abs_diff(q); sum += d as u64; max = max.max(d); }
                            let o = (y * w as usize * 3 + x) * 4 + c;
                            sbs[o] = p; sbs[o + w as usize * 4] = q;
                            sbs[o + w as usize * 8] = if c < 3 { p.abs_diff(q).saturating_mul(4) } else { 255 };
                        }
                    } }
                    println!("{name}: mean abs diff {:.4}/255 (max {max})", sum as f64 / (w * h * 3) as f64);
                    if let Some(c) = &a.compare { image::save_buffer(c.join(format!("{name}-cmp.png")), &sbs, w * 3, h, image::ColorType::Rgba8)?; }
                }
                Err(e) => eprintln!("{name}: reference {}: {e}", rp.display()),
            }
        }
    }
    Ok(())
}

/// Bake all at once, remember frame and atlas; rebake the same job spread over frames; compare both byte for byte.
fn verify(eng: &mut sky::Engine, job: &sky::Job, name: &str, n: u32) -> Result<()> {
    anyhow::ensure!(job.light, "{name}: cache off, nothing to verify");
    let keep = eng.opts.bake_slices;
    eng.opts.bake_slices = 0;
    // fresh engine state for this job's flip/tile: the first render does the full bake (noise + atlas), then a forced all-at-once rebake is the reference
    let (p0, t0) = eng.render(job, true, 0.0)?;
    let (p0b, tb) = eng.render(job, true, 0.0)?;   // a second all-at-once rebake: the cost of a rebake without the noise tile
    let a0 = eng.read_atlas();
    eng.opts.bake_slices = n;
    let mut worst = 0f64; let mut frames = 0; let mut tot = 0f64;
    let (mut p1, mut tm) = eng.render(job, true, 0.0)?;
    loop {
        frames += 1; worst = worst.max(tm.light + tm.page2); tot += tm.light + tm.page2;
        if !eng.baking() { break; }
        let r = eng.render(job, false, 0.0)?; p1 = r.0; tm = r.1;
        anyhow::ensure!(frames < 1000, "bake never finished");
    }
    let a1 = eng.read_atlas();
    let diff = |x: &[u8], y: &[u8]| { let mut m = 0u8; let mut c = 0usize; for (p, q) in x.iter().zip(y) { let d = p.abs_diff(*q); if d > 0 { c += 1; m = m.max(d); } } (c, m) };
    let (ca, ma) = diff(&a0, &a1); let (cf, mf) = diff(&p0, &p1); let _ = (p0b, t0);
    let ref_bake = tb.light + tb.page2;
    println!("{name}: spread bake {n} slices/frame/page over {frames} frames: atlas differs in {ca} bytes (max {ma}), frame differs in {cf} bytes (max {mf}) {}; bake wall per frame: worst {worst:.0} ms, mean {:.0} ms, all-at-once {ref_bake:.0} ms",
        if ca == 0 && cf == 0 { "-> IDENTICAL" } else { "-> DIFFERENT" }, tot / frames as f64);
    eng.opts.bake_slices = keep;
    Ok(())
}
