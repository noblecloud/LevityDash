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
}

fn main() -> Result<()> {
    let a = Args::parse();
    anyhow::ensure!(!a.jobs.is_empty(), "give at least one job.json");
    let mut eng = sky::Engine::new()?;
    eng.opts.frame_y_up = a.y_up;
    eprintln!("adapter: {}", eng.adapter);
    let multi = a.jobs.len() > 1;
    if multi { std::fs::create_dir_all(&a.out)?; }
    if let Some(c) = &a.compare { std::fs::create_dir_all(c)?; }
    for path in &a.jobs {
        let job: sky::Job = serde_json::from_str(&std::fs::read_to_string(path)?).with_context(|| format!("job json {}", path.display()))?;
        let name = if job.name.is_empty() { path.file_stem().unwrap().to_string_lossy().to_string() } else { job.name.clone() };
        let mut last = Vec::new();
        let mut tm = sky::Timings::default();
        for f in 0..a.frames {
            let mut j = job.clone();
            j.data[15] += f as f32 * a.step;
            let rebake = f == 0 || (a.rebake_every > 0 && f % a.rebake_every == 0);
            let since = if a.rebake_every > 0 { (f % a.rebake_every) as f32 * a.step } else { f as f32 * a.step };
            let (px, t) = eng.render(&j, rebake, since)?;
            eprintln!("{name} frame {f}: noise {:.0} light {:.0} frame {:.0} contrails {:.0} readback {:.0} ms (pipeline {:.0} ms)", t.noise, t.light, t.frame, t.contrails, t.readback, t.compile);
            last = px; tm = t;
        }
        let _ = tm;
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
