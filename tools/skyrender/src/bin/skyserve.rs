//! skyserve [--idle-exit S] [--reproject [2|4]] [--bake-slices N] [--chunks N] [--yield-ratio R] [--yield-ms MS] [--backend X]
//!
//! The wgpu engine as a drop-in sky service for the app: speaks the sky wire protocol 2 of `canvas/skywire.py` on the same socket
//! (`<user cache dir>/sky/sky.sock`, or `LEVITY_SKY_SERVICE_DIR`) and writes the same file-backed frame rings, so the unmodified
//! `SkyServiceClient` talks to it (`LEVITY_SKY_BACKEND=wgpu`, see README). The decisions the Python service makes stay the same: ground
//! cache and `need-ground`, per-window sessions with a kept picture (warm reconnect), the accumulate blend over the previous picture,
//! the light cache rebake policy (`rebakeDue` / `lightKey`), trails pictures without sky, `busy`, `failed`.
//!
//! Threads: one per client reads messages; one dispatcher owns the protocol state (sessions, queues, rings); one render thread owns the
//! wgpu engines (one `Engine` per session, sharing the device and the pipeline cache).
#[path = "../sky.rs"] mod sky;
#[path = "../serve/policy.rs"] mod policy;
#[path = "../serve/ring.rs"] mod ring;

use anyhow::{Context, Result};
use clap::Parser;
use serde_json::{json, Value};
use std::{collections::{HashMap, VecDeque}, io::{Read, Write}, path::PathBuf, sync::{atomic::{AtomicBool, Ordering}, mpsc, Arc}, thread, time::{Duration, Instant}};

const PROTOCOL: i64 = 2;
const BACKEND: &str = "wgpu";
static QUIT: AtomicBool = AtomicBool::new(false);

#[derive(Parser, Clone)]
struct Args {
    /// Accepted for the supervisor's and the client's command line (`--backend rhi|gl`); this service has the one engine.
    #[arg(long, default_value = "wgpu")] backend: String,
    /// Leave after this many seconds with no client (0: never).
    #[arg(long, default_value_t = 0.0)] idle_exit: f64,
    /// Temporal reprojection of the frame pass: 4 (2x2) or 2 phases (env LEVITY_SKYRENDER_REPROJECT=1|2|4; default off).
    #[arg(long, num_args = 0..=1, default_missing_value = "4")] reproject: Option<u32>,
    /// Voxel slices baked per frame and page after the first bake (0: a rebake in one frame). Env LEVITY_SKYRENDER_BAKE_SLICES.
    #[arg(long)] bake_slices: Option<u32>,
    /// GPU pieces: the frame march and the light bake are cut into N pieces, each its own submit (1: one piece). Env LEVITY_SKYRENDER_CHUNKS.
    #[arg(long)] chunks: Option<u32>,
    /// Pause between pieces, this many times the piece's wall time (env LEVITY_SKYRENDER_YIELD_RATIO; default 0).
    #[arg(long)] yield_ratio: Option<f32>,
    /// Pause between pieces, at least this many ms (env LEVITY_SKYRENDER_YIELD_MS; default 0).
    #[arg(long)] yield_ms: Option<f32>,
    /// Aim every piece of the march at this many ms instead of a fixed count (env LEVITY_SKYRENDER_PIECE_MS; default 0, off).
    #[arg(long)] piece_ms: Option<f32>,
    /// Cloud quality preset low|medium|high|ultra (env LEVITY_CLOUD_QUALITY; default high = the shader as it is). Compile-time: needs a restart.
    #[arg(long)] quality: Option<String>,
    /// Do not use GPU timestamp queries.
    #[arg(long)] no_gpu_timing: bool,
}

fn log(s: &str) { eprintln!("cloud sky service (wgpu): {s}"); }
fn env_f(name: &str, d: f64) -> f64 { std::env::var(name).ok().and_then(|v| v.parse().ok()).unwrap_or(d) }
fn flag(name: &str) -> bool { matches!(std::env::var(name).unwrap_or_default().to_lowercase().as_str(), "1" | "true" | "yes" | "on") }

// -- where things live (`skywire.serviceDir`, `socketName`, `lockPath`) ------------------------------------------------------

fn service_dir() -> PathBuf {
    let mut folder = match std::env::var("LEVITY_SKY_SERVICE_DIR").ok().filter(|v| !v.is_empty()) {
        Some(v) => PathBuf::from(if let Some(r) = v.strip_prefix("~/") { format!("{}/{}", home(), r) } else { v }),
        None => user_cache_dir().join("sky"),
    };
    if folder.join("sky.sock").to_string_lossy().len() > 100 { folder = PathBuf::from(format!("/tmp/levity-sky-{}", uid())); }
    let _ = std::fs::create_dir_all(&folder);
    #[cfg(unix)] { use std::os::unix::fs::PermissionsExt; let _ = std::fs::set_permissions(&folder, std::fs::Permissions::from_mode(0o700)); }
    folder
}
fn home() -> String { std::env::var("HOME").unwrap_or_else(|_| "/tmp".into()) }
/// What `appdirs.AppDirs('LevityDash', 'LevityDash.app').user_cache_dir` gives on Linux and macOS.
fn user_cache_dir() -> PathBuf {
    if cfg!(target_os = "macos") { return PathBuf::from(home()).join("Library/Caches/LevityDash"); }
    match std::env::var("XDG_CACHE_HOME").ok().filter(|v| !v.is_empty()) { Some(x) => PathBuf::from(x), None => PathBuf::from(home()).join(".cache") }.join("LevityDash")
}
#[cfg(unix)] fn uid() -> u32 { unsafe { libc::getuid() } }
#[cfg(not(unix))] fn uid() -> u32 { 0 }

// -- framing (`skywire.pack`, `Reader`) ------------------------------------------------------------------------------------

fn pack(header: &Value, payload: &[u8]) -> Vec<u8> {
    let mut h = header.clone();
    h["n"] = json!(payload.len());
    let body = serde_json::to_vec(&h).unwrap();
    let mut out = Vec::with_capacity(4 + body.len() + payload.len());
    out.extend_from_slice(&(body.len() as u32).to_be_bytes());
    out.extend_from_slice(&body);
    out.extend_from_slice(payload);
    out
}

fn read_message(s: &mut impl Read) -> std::io::Result<(Value, Vec<u8>)> {
    let mut len = [0u8; 4];
    s.read_exact(&mut len)?;
    let mut body = vec![0u8; u32::from_be_bytes(len) as usize];
    s.read_exact(&mut body)?;
    let header: Value = serde_json::from_slice(&body).map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e))?;
    let mut payload = vec![0u8; header.get("n").and_then(Value::as_u64).unwrap_or(0) as usize];
    s.read_exact(&mut payload)?;
    Ok((header, payload))
}

// -- the events of the dispatcher and the jobs of the render thread ------------------------------------------------------

#[cfg(unix)] type Stream = std::os::unix::net::UnixStream;
#[cfg(not(unix))] type Stream = std::net::TcpStream;  // TODO(windows): the app's QLocalSocket is a named pipe (\\.\pipe\...); see README

enum Ev { Conn(u64, Stream), Msg(u64, Value, Vec<u8>), Gone(u64), Out(Out), Tick }

#[derive(Clone)]
struct Ground { key: String, w: u32, h: u32, px: Arc<Vec<u8>> }

enum Work {
    Sky { session: String, id: i64, pixels: [u32; 2], data: [f64; 16], alpha: f32, ground: Ground },
    Trails { session: String, id: i64, scale: f64, segments: Vec<Value>, box_: [f64; 4] },
    Drop(String),
}

enum Out {
    Started(Value),
    Failed(String),
    Frame { kind: &'static str, session: String, id: i64, w: u32, h: u32, px: Vec<u8>, timings: Value },
}

// -- the render thread ----------------------------------------------------------------------------------------------

struct Light { data: policy::Data, key: policy::Key, wall: Instant }

/// One window's engine: atlas, noise tile, frame, history, ground and accumulated sky are its own; device and pipelines are shared.
struct WSession {
    eng: sky::Engine, ground_key: Option<String>, frames: u64, light: Option<Light>,
    /// the clock of the atlas in front, and of a bake asked for that has not been swapped in (a spread bake)
    front_clock: f64, pending_clock: Option<f64>,
}

fn worker(rx: mpsc::Receiver<Work>, tx: mpsc::Sender<Ev>, args: Args) {
    thread_utility_qos();
    let began = Instant::now();
    let quality = args.quality.clone().or_else(|| std::env::var("LEVITY_CLOUD_QUALITY").ok()).unwrap_or_default().trim().to_lowercase();
    let mut defines = std::env::var("LEVITY_SKYRENDER_DEFINES").unwrap_or_default();
    // `[Sky] cloud-clumps`: the ragged, clumpy fringe of cumulus (Q_CLUMP; unset = 1.5, 0 = the smooth old edge)
    if !defines.contains("Q_CLUMP=") {
        if let Some(c) = Some(env_f("LEVITY_CLOUD_CLUMPS", 1.5) as f32).filter(|c| *c > 0.0 && *c <= 4.0) { defines = format!("{defines},Q_CLUMP={c}"); }
    }
    // `[Sky] cloud-natural`: Perlin-Worley base + warp + edge Worley carve for cumulus (Q_NAT/Q_NATURAL); 0 = off (default)
    let natural = env_f("LEVITY_CLOUD_NATURAL", 0.0);
    if natural > 0.0 && natural <= 3.0 && !defines.contains("Q_NAT=") { defines = format!("{defines},Q_NAT=2,Q_NATURAL={natural},Q_CLUMP=0,Q_EDGE=0.3,Q_COV_TURN=1,Q_BODY={},Q_BODY_FREQ={}", env_f("LEVITY_CLOUD_TEXTURE", 0.6).clamp(0.0, 1.0), env_f("LEVITY_CLOUD_PUFF", 11.0).clamp(2.0, 30.0)); }
    // `[Sky] cloud-form`: the old cumulus kept, plus soft folds, a little edge billow and creases inside the body (Q_HYB, with the turned coverage field); 0 = off
    let form = env_f("LEVITY_CLOUD_FORM", 0.0);
    if form > 0.0 && form <= 1.5 && natural <= 0.0 && !defines.contains("Q_HYB=") { defines = format!("{defines},Q_HYB={form},Q_COV_TURN=1,Q_AMB=0.7,Q_HYB_CREASE=0.16,Q_HYB_FOLD=0.08,Q_HYB_FINE=0.4,Q_HYB_FREQ={}", env_f("LEVITY_CLOUD_FORM_SIZE", 7.0).clamp(1.5, 12.0)); }
    // `[Sky] cloud-side`: the heaped clouds of the side view (Q_HEAP); the host sends the matching upright camera. Replaces the two above.
    if flag("LEVITY_CLOUD_SIDE") && !defines.contains("Q_HEAP=") { defines = format!("{defines},Q_HEAP=1,Q_HEAP_SMOOTH={},Q_HEAP_LITE={},Q_HEAP_EDGE={}", env_f("LEVITY_CLOUD_SIDE_SMOOTH", 0.5).clamp(0.0, 1.0),
        i32::from(std::env::var("LEVITY_CLOUD_SIDE_QUALITY").map_or(true, |v| !v.trim().eq_ignore_ascii_case("full"))),
        env_f("LEVITY_CLOUD_SIDE_EDGE", 1.0).clamp(0.0, 2.0)); }
    match sky::set_quality(&quality, &defines) {
        Ok(d) => log(&format!("quality {}{}", if quality.is_empty() { "high" } else { &quality }, if d.is_empty() { String::new() } else { format!(": {}", d.iter().map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join(" ")) })),
        Err(e) => { log(&format!("{e:#}; using high")); let _ = sky::set_quality("high", ""); }
    }
    let mut base = match sky::Engine::new() { Ok(e) => e, Err(e) => { let _ = tx.send(Ev::Out(Out::Failed(format!("no GPU adapter: {e:#}")))); return; } };
    base.opts.gpu_timing = !args.no_gpu_timing;
    let rp = args.reproject.or_else(|| match std::env::var("LEVITY_SKYRENDER_REPROJECT").unwrap_or_default().to_lowercase().as_str() {
        "" | "0" | "false" | "no" | "off" => None, "2" => Some(2), _ => Some(4) });
    let blend = env_f("LEVITY_SKYRENDER_REPROJECT_BLEND", 0.25).clamp(0.0, 1.0) as f32;
    if let Some(p) = rp { base.opts.reproject = Some(sky::Reproject { phases: if p == 2 { 2 } else { 4 }, blend, ..Default::default() }); base.warm_resolve(); }
    base.opts.bake_slices = args.bake_slices.unwrap_or_else(|| env_f("LEVITY_SKYRENDER_BAKE_SLICES", 12.0) as u32);
    base.opts.chunks = args.chunks.unwrap_or_else(|| env_f("LEVITY_SKYRENDER_CHUNKS", 1.0).max(1.0) as u32).max(1);
    base.opts.yield_ratio = args.yield_ratio.unwrap_or_else(|| env_f("LEVITY_SKYRENDER_YIELD_RATIO", 0.0) as f32).clamp(0.0, 100.0);
    base.opts.yield_ms = args.yield_ms.unwrap_or_else(|| env_f("LEVITY_SKYRENDER_YIELD_MS", 0.0) as f32).clamp(0.0, 2000.0);
    base.opts.piece_ms = args.piece_ms.unwrap_or_else(|| env_f("LEVITY_SKYRENDER_PIECE_MS", 0.0) as f32).clamp(0.0, 1000.0);
    log(&format!("settings: reproject {}, blend {blend}, bake slices {}, chunks {}, piece {} ms, yield ratio {} + {} ms, nice {}", rp.map(|p| p as i64).unwrap_or(0), base.opts.bake_slices, base.opts.chunks, base.opts.piece_ms, base.opts.yield_ratio, base.opts.yield_ms, std::env::var("LEVITY_SKYRENDER_NICE").unwrap_or_else(|_| "15".into())));
    let info = json!({"adapter": base.adapter, "engine": BACKEND, "gpu_timing": base.gpu_timing(), "reproject": rp.map(|p| p as i64).unwrap_or(0), "reproject_blend": blend, "quality": quality, "bake_slices": base.opts.bake_slices, "chunks": base.opts.chunks, "piece_ms": base.opts.piece_ms, "yield_ratio": base.opts.yield_ratio, "yield_ms": base.opts.yield_ms,
                      "up_ms": (began.elapsed().as_secs_f64() * 1000.0).round()});
    // compile the pipelines of a cache sky with contrails in the background: a first frame then waits for what is left, not for all of it
    let mut d = vec![0.0f32; 16]; d[0] = 640.0; d[1] = 400.0; d[3] = 2500125.0;
    let mut c = vec![0.0f32; 16]; c[12] = 100.0;
    let warm = sky::Job { name: String::new(), pixels: [640, 400], data: d, light: true, flip: false, contrails: vec![sky::Contrail { data: c, width: 1.0, a: [0.0; 2], b: [1.0; 2] }], reference: None };
    if !flag("LEVITY_SKYRENDER_NO_WARM") { let _ = base.warm_async(&warm); }
    let _ = tx.send(Ev::Out(Out::Started(info)));
    let interval = env_f("LEVITY_CLOUD_LIGHT_INTERVAL", 60.0);
    let mut sessions: HashMap<String, WSession> = HashMap::new();
    while let Ok(work) = rx.recv() {
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| -> Result<Option<Out>> {
            match work {
                Work::Drop(key) => { sessions.remove(&key); Ok(None) }
                Work::Sky { session, id, pixels, data, alpha, ground } => {
                    let s = sessions.entry(session.clone()).or_insert_with(|| WSession { eng: base.sibling(), ground_key: None, frames: 0, light: None, front_clock: 0.0, pending_clock: None });
                    Ok(Some(render_sky(s, session, id, pixels, data, alpha, ground, interval)?))
                }
                Work::Trails { session, id, scale, segments, box_ } => {
                    let s = sessions.entry(session.clone()).or_insert_with(|| WSession { eng: base.sibling(), ground_key: None, frames: 0, light: None, front_clock: 0.0, pending_clock: None });
                    Ok(Some(render_trails(s, session, id, scale, &segments, box_)?))
                }
            }
        }));
        match result {
            Ok(Ok(Some(out))) => { let _ = tx.send(Ev::Out(out)); }
            Ok(Ok(None)) => {}
            Ok(Err(e)) => { let _ = tx.send(Ev::Out(Out::Failed(format!("{e:#}")))); }
            Err(p) => { let msg = p.downcast_ref::<String>().cloned().or_else(|| p.downcast_ref::<&str>().map(|s| s.to_string())).unwrap_or_default(); let _ = tx.send(Ev::Out(Out::Failed(format!("the engine panicked: {msg}")))); }
        }
    }
}

fn timings_json(tm: &sky::Timings, rebaked: bool, total: f64, ground_ms: f64) -> Value {
    let mut t = serde_json::Map::new();
    let r = |v: f64| (v * 100.0).round() / 100.0;
    t.insert("render".into(), json!(r(total - tm.readback)));
    t.insert("readback".into(), json!(r(tm.readback)));
    t.insert("record".into(), json!(0.0));
    if rebaked { t.insert("light".into(), json!(r(tm.noise + tm.light + tm.page2))); }
    for (k, v) in [("noise", tm.noise), ("page2", tm.page2), ("frame", tm.frame), ("composite", tm.composite), ("contrails", tm.contrails), ("compile", tm.compile), ("ground", ground_ms)] {
        if v > 0.0 { t.insert(k.into(), json!(r(v))); }
    }
    if tm.gpu_ok {
        for (i, n) in sky::STAGES.iter().enumerate() { if tm.gpu[i] > 0.0 { t.insert(format!("gpu-{n}"), json!(r(tm.gpu[i]))); } }
    }
    if tm.submits > 0 { t.insert("max_chunk_ms".into(), json!(r(tm.max_chunk))); t.insert("submits".into(), json!(tm.submits)); }
    if tm.slices > 0 { t.insert("slices".into(), json!(tm.slices)); }
    if let Some(why) = tm.repro.strip_prefix("reset:") { t.insert("reproject-reset".into(), json!(1)); t.insert("reproject-reset-why".into(), json!(why)); }
    Value::Object(t)
}

fn render_sky(s: &mut WSession, session: String, id: i64, pixels: [u32; 2], data: [f64; 16], alpha: f32, ground: Ground, interval: f64) -> Result<Out> {
    let t0 = Instant::now();
    let tg = Instant::now();
    if s.ground_key.as_deref() != Some(ground.key.as_str()) {
        s.eng.set_ground(ground.w, ground.h, &ground.px);
        s.ground_key = Some(ground.key.clone());
    }
    let ground_ms = tg.elapsed().as_secs_f64() * 1000.0;
    // `RhiWorker._bakeLight`: bake when missing, stale or for another sky
    let wants = policy::light_request(&data);
    let clock = data[15];
    s.eng.set_sky_air(&data.map(|v| v as f32));
    let mut rebake = false;
    let mut whole = false;
    let spread = s.eng.opts.bake_slices;
    if wants {
        let now = Instant::now();
        let (last, key, since) = match &s.light { Some(l) => (Some(&l.data), Some(&l.key), now.duration_since(l.wall).as_secs_f64()), None => (None, None, 0.0) };
        if policy::rebake_due(last, &data, key, since, interval, policy::MIN_REBAKE) {
            rebake = true;
            // a changed view, flags or cloud types (or no bake yet) leaves the atlas in front wrong for this frame: bake it in one go;
            // a weather drift is spread over frames (the frame keeps drawing from the old atlas until the new one swaps in)
            whole = key.map_or(true, |k| k.structure != policy::light_key(&data).structure || k.clear != policy::light_key(&data).clear);
            s.light = Some(Light { data, key: policy::light_key(&data), wall: now });
            s.pending_clock = Some(clock);
        }
    }
    let d32: Vec<f32> = data.iter().map(|v| *v as f32).collect();
    let job = sky::Job { name: String::new(), pixels, data: d32, light: wants, flip: false, contrails: Vec::new(), reference: None };
    if whole { s.eng.opts.bake_slices = 0; }
    let mut t_extra = 0.0;
    if wants {
        // the frame of the call that swaps a bake in draws from it: its age counts from the bake's request
        if s.eng.bake_swaps(&job, rebake) { if let Some(p) = s.pending_clock.take() { s.front_clock = p; } }
        t_extra = (clock - s.front_clock).max(0.0) as f32;
    }
    let tm = s.eng.render_gpu(&job, rebake, t_extra);
    s.eng.opts.bake_slices = spread;
    let mut tm = tm?;
    let a = if alpha >= 0.999 || s.frames == 0 { 1.0 } else { alpha.clamp(0.05, 1.0) };
    let px = s.eng.composite(a, &mut tm)?;
    s.frames += 1;
    let total = t0.elapsed().as_secs_f64() * 1000.0;
    {
        static LOGGED: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
        let n = LOGGED.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let verbose = std::env::var("LEVITY_SKYRENDER_LOG").map(|v| v == "1").unwrap_or(false);
        // every frame with LEVITY_SKYRENDER_LOG=1; otherwise the first 3 and then one in 300, each with why the reprojection history restarted (if it did)
        if verbose || n < 3 || n % 300 == 0 { log(&format!("frame {n} {}x{} total {total:.0} ms: {}", pixels[0], pixels[1], tm.line())); }
    }
    let mut timings = timings_json(&tm, rebake, total, ground_ms);
    if sky::side_view() { timings["openSky"] = json!(1); }  // the alpha channel carries the open sky (`Engine::composite`); never on a trail picture, whose alpha is its own
    Ok(Out::Frame { kind: "sky", session, id, w: pixels[0], h: pixels[1], px, timings })
}

fn render_trails(s: &mut WSession, session: String, id: i64, scale: f64, segments: &[Value], b: [f64; 4]) -> Result<Out> {
    let t0 = Instant::now();
    let pyround = |v: f64| v.round_ties_even();
    let (x0, y0) = ((b[0] * scale) as i64, (b[1] * scale) as i64);
    let ceil_k = |v: f64| { let r = pyround(v * 1000.0) as i64; -((-r).div_euclid(1000)) };  // -(-round(v * 1000) // 1000)
    let (x1, y1) = (ceil_k((b[0] + b[2]) * scale), ceil_k((b[1] + b[3]) * scale));
    let (pw, ph) = (x1.max(1), y1.max(1));
    let size = ((pw - x0).max(1) as u32, (ph - y0).max(1) as u32);
    // `RhiWorker._scaled`: sizes and ends in the pixels of the canvas, the ends repacked into data4.yz
    let pk = |x: f64, y: f64| (pyround(x + 1024.0).clamp(0.0, 4095.0) * 4096.0 + pyround(y + 1024.0).clamp(0.0, 4095.0)) as f32;
    let mut segs = Vec::with_capacity(segments.len());
    for seg in segments {
        let g = |i: usize| -> Result<Vec<f64>> { Ok(seg[i].as_array().context("segment part")?.iter().map(|v| v.as_f64().unwrap_or(0.0)).collect()) };
        let (d1, d2, d3, d4) = (g(0)?, g(1)?, g(2)?, g(3)?);
        let lw = seg[4].as_f64().unwrap_or(1.0);
        let (a, bb) = (g(5)?, g(6)?);
        let (a2, b2) = ((a[0] * scale, a[1] * scale), (bb[0] * scale, bb[1] * scale));
        let data: Vec<f32> = vec![(d1[0] * scale) as f32, (d1[1] * scale) as f32, d1[2] as f32, d1[3] as f32, d2[0] as f32, d2[1] as f32, d2[2] as f32, d2[3] as f32,
                                  d3[0] as f32, d3[1] as f32, d3[2] as f32, d3[3] as f32, d4[0] as f32, pk(a2.0, a2.1), pk(b2.0, b2.1), d4[3] as f32];
        segs.push(sky::Contrail { data, width: (lw * scale) as f32, a: [a2.0 as f32, a2.1 as f32], b: [b2.0 as f32, b2.1 as f32] });
    }
    let mut tm = sky::Timings::default();
    let px = s.eng.render_trails(&segs, (x0.max(0) as u32, y0.max(0) as u32), size, &mut tm)?;
    let total = t0.elapsed().as_secs_f64() * 1000.0;
    let mut t = timings_json(&tm, false, total, 0.0);
    t["segments"] = json!(segments.len());
    t["origin"] = json!([x0 as f64 / scale, y0 as f64 / scale]);
    Ok(Out::Frame { kind: "trails", session, id, w: size.0, h: size.1, px, timings: t })
}

// -- the dispatcher ---------------------------------------------------------------------------------------------------

struct Client { stream: Stream, pid: i64, session: Option<String>, since: Instant, waiting: bool }
impl Client {
    fn send(&mut self, header: Value) { let _ = self.stream.write_all(&pack(&header, &[])); }
}

struct Last { w: u32, h: u32, px: Arc<Vec<u8>> }
struct Session { client: Option<u64>, ground: Option<Ground>, last: Option<Last>, frames: u64, idle_since: Instant }

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Kind { Sky, Trails }
impl Kind { fn name(self) -> &'static str { match self { Kind::Sky => "sky", Kind::Trails => "trails" } } }

struct Service {
    clients: HashMap<u64, Client>, sessions: HashMap<String, Session>,
    pending: HashMap<Kind, VecDeque<(String, u64, Value)>>,       // each window's newest request, oldest first
    inflight: HashMap<Kind, Option<(u64, i64, Instant, String)>>,
    rings: HashMap<Kind, ring::Ring>, work: mpsc::Sender<Work>,
    ready: bool, dead: bool, reason: String, info: Value, frames: u64,
    last_client: Instant, idle_exit: f64, session_idle: f64, sums: HashMap<String, (f64, u64)>, began: Instant,
}

impl Service {
    fn session(&mut self, key: &str) -> &mut Session {
        self.sessions.entry(key.to_string()).or_insert_with(|| Session { client: None, ground: None, last: None, frames: 0, idle_since: Instant::now() })
    }

    fn handle(&mut self, id: u64, header: Value, payload: Vec<u8>) {
        let kind = header.get("type").and_then(Value::as_str).unwrap_or("").to_string();
        match kind.as_str() {
            "hello" => self.hello(id, &header),
            _ if self.clients.get(&id).map_or(true, |c| c.session.is_none()) => {}
            "sky" => self.submit(Kind::Sky, id, header, payload),
            "trails" => self.submit(Kind::Trails, id, header, payload),
            "ground-cpu" => {}  // the ground is composited on the GPU here; nothing to switch
            "quit" => { log(&format!("asked to quit by client {}", self.clients[&id].pid)); QUIT.store(true, Ordering::SeqCst); }
            _ => {}
        }
    }

    fn hello(&mut self, id: u64, h: &Value) {
        let pid = h.get("pid").and_then(Value::as_i64).unwrap_or(0);
        if let Some(c) = self.clients.get_mut(&id) { c.pid = pid; }
        if h.get("protocol").and_then(Value::as_i64) != Some(PROTOCOL) {
            if let Some(c) = self.clients.get_mut(&id) { c.send(json!({"type": "hello", "protocol": PROTOCOL, "pid": std::process::id(), "error": "protocol"})); }
            return;
        }
        let mut key = h.get("session").and_then(Value::as_str).filter(|s| !s.is_empty()).map(String::from).unwrap_or_else(|| format!("pid-{pid}"));
        if let Some(holder) = self.sessions.get(&key).and_then(|s| s.client) {
            if holder != id && self.clients.get(&holder).map_or(false, |c| c.pid != pid) { key = format!("{key}#{pid}"); }  // another live process shows this key
        }
        let ready = self.ready;
        self.session(&key).client = Some(id);
        let warm = self.sessions[&key].last.is_some();
        let last = if ready { self.hand_over(&key) } else { None };
        let ground_key = self.sessions[&key].ground.as_ref().map(|g| g.key.clone());
        log(&format!("client {pid} connected, session {key:?}: engine {}, session {}{} ({} client(s), {} session(s))", if ready { "up" } else { "starting" },
            if warm { "warm" } else { "new" }, last.as_ref().map(|l: &Value| format!(", last picture {}x{} handed over", l["w"], l["h"])).unwrap_or_default(), self.clients.len(), self.sessions.len()));
        let info = self.info.clone();
        let dead = self.dead; let reason = self.reason.clone();
        let c = self.clients.get_mut(&id).unwrap();
        c.session = Some(key.clone());
        c.waiting = !ready;
        c.send(json!({"type": "hello", "protocol": PROTOCOL, "pid": std::process::id(), "backend": BACKEND, "ready": ready, "warm": warm, "info": info, "groundKey": ground_key, "last": last, "session": key}));
        if dead { c.send(json!({"type": "failed", "reason": reason})); }
    }

    /// This session's last picture written into the sky ring again, as a notice a reconnecting client reads.
    fn hand_over(&mut self, key: &str) -> Option<Value> {
        let (w, h, px) = { let l = self.sessions.get(key)?.last.as_ref()?; (l.w, l.h, l.px.clone()) };
        let slot = self.rings.get_mut(&Kind::Sky)?.write(&px).ok()?;
        Some(json!({"type": "frame", "kind": "sky", "id": Value::Null, "path": slot.path, "slot": slot.slot, "frameId": slot.frame_id, "nbytes": slot.nbytes, "w": w, "h": h, "timings": {"restored": 1}}))
    }

    fn submit(&mut self, kind: Kind, id: u64, msg: Value, payload: Vec<u8>) {
        if self.dead { let r = self.reason.clone(); if let Some(c) = self.clients.get_mut(&id) { c.send(json!({"type": "failed", "reason": r})); } return; }
        let key = self.clients[&id].session.clone().unwrap();
        let mid = msg.get("id").and_then(Value::as_i64).unwrap_or(0);
        if kind == Kind::Sky {
            let px = msg.get("pixels").and_then(Value::as_array).map(|a| a.iter().map(|v| v.as_u64().unwrap_or(0) as u32).collect::<Vec<_>>()).unwrap_or_default();
            if px.len() != 2 { return; }
            let gkey = msg.get("groundKey").and_then(Value::as_str).unwrap_or("").to_string();
            if msg.get("ground").and_then(Value::as_bool).unwrap_or(false) {
                let gs = msg.get("groundSize").and_then(Value::as_array).map(|a| (a[0].as_u64().unwrap_or(0) as u32, a[1].as_u64().unwrap_or(0) as u32)).unwrap_or((px[0], px[1]));
                if payload.len() != gs.0 as usize * gs.1 as usize * 4 { log("a ground of the wrong size; dropped"); return; }
                self.session(&key).ground = Some(Ground { key: gkey, w: gs.0, h: gs.1, px: Arc::new(payload) });
            } else if self.session(&key).ground.as_ref().map(|g| g.key.as_str()) != Some(gkey.as_str()) {
                if let Some(c) = self.clients.get_mut(&id) { c.send(json!({"type": "need-ground", "id": mid})); }
                return;
            }
        }
        let q = self.pending.get_mut(&kind).unwrap();
        // a newer request of this window replaces its older one and goes to the back of the line; the replaced one is told `busy`
        let old = q.iter().position(|e| e.0 == key).and_then(|i| q.remove(i));
        q.push_back((key, id, msg));
        if let Some((_, oid, om)) = old {
            if let Some(c) = self.clients.get_mut(&oid) { c.send(json!({"type": "busy", "kind": kind.name(), "id": om.get("id").cloned().unwrap_or(Value::Null)})); }
        }
        self.pump();
    }

    fn pump(&mut self) {
        if !self.ready || self.dead { return; }
        for kind in [Kind::Sky, Kind::Trails] {
            while self.inflight[&kind].is_none() {
                let Some((key, cid, msg)) = self.pending.get_mut(&kind).unwrap().pop_front() else { break };
                if !self.clients.contains_key(&cid) || !self.sessions.contains_key(&key) { continue; }
                let id = msg.get("id").and_then(Value::as_i64).unwrap_or(0);
                let f = |v: &Value| v.as_f64().unwrap_or(0.0);
                let work = if kind == Kind::Sky {
                    let px = msg["pixels"].as_array().unwrap();
                    let mut data = [0.0f64; 16];
                    for (i, row) in msg["data"].as_array().into_iter().flatten().take(4).enumerate() { for (j, v) in row.as_array().into_iter().flatten().take(4).enumerate() { data[i * 4 + j] = f(v); } }
                    let Some(ground) = self.sessions[&key].ground.clone() else { continue };
                    Work::Sky { session: key.clone(), id, pixels: [px[0].as_u64().unwrap_or(1) as u32, px[1].as_u64().unwrap_or(1) as u32], data, alpha: f(&msg["alpha"]) as f32, ground }
                } else {
                    let b = msg["box"].as_array().map(|a| [f(&a[0]), f(&a[1]), f(&a[2]), f(&a[3])]).unwrap_or([0.0; 4]);
                    Work::Trails { session: key.clone(), id, scale: f(&msg["scale"]).max(1e-6), segments: msg["segments"].as_array().cloned().unwrap_or_default(), box_: b }
                };
                if self.work.send(work).is_ok() { self.inflight.insert(kind, Some((cid, id, Instant::now(), key))); }
            }
        }
    }

    fn out(&mut self, out: Out) {
        match out {
            Out::Started(info) => {
                self.ready = true; self.info = info.clone();
                log(&format!("engine up after {:.0} ms: {}", self.began.elapsed().as_secs_f64() * 1000.0, info));
                for c in self.clients.values_mut() { if c.waiting { c.waiting = false; c.send(json!({"type": "started", "info": info})); } }
                self.pump();
            }
            Out::Failed(reason) => {
                self.dead = true; self.reason = reason.clone();
                log(&format!("the engine failed: {reason}"));
                for c in self.clients.values_mut() { c.send(json!({"type": "failed", "reason": reason})); }
                for q in self.pending.values_mut() { q.clear(); }
                for v in self.inflight.values_mut() { *v = None; }
            }
            Out::Frame { kind, session, id, w, h, px, mut timings } => {
                let k = if kind == "sky" { Kind::Sky } else { Kind::Trails };
                let inflight = self.inflight.insert(k, None).flatten();
                let started = inflight.as_ref().map_or(Instant::now(), |i| i.2);
                let before = Instant::now();
                let slot = self.rings.get_mut(&k).unwrap().write(&px);
                let ring_ms = before.elapsed().as_secs_f64() * 1000.0;
                match slot {
                    Ok(slot) => {
                        timings["ring"] = json!((ring_ms * 100.0).round() / 100.0);
                        if k == Kind::Sky {
                            if let Some(s) = self.sessions.get_mut(&session) { s.last = Some(Last { w, h, px: Arc::new(px) }); s.frames += 1; }
                            if self.frames == 0 { log(&format!("first frame {w}x{h}: render {} ms (the shader compiles here), readback {} ms, request to notice {:.0} ms", timings["render"], timings["readback"], started.elapsed().as_secs_f64() * 1000.0)); }
                            self.frames += 1;
                        }
                        for (n, v) in [("render", &timings["render"]), ("readback", &timings["readback"]), ("max-chunk", &timings["max_chunk_ms"])] { if let Some(v) = v.as_f64() { let e = self.sums.entry(format!("{}-{n}", kind)).or_default(); e.0 += v; e.1 += 1; } }
                        let e = self.sums.entry(format!("{kind}-request-to-notice")).or_default(); e.0 += started.elapsed().as_secs_f64() * 1000.0; e.1 += 1;
                        if let Some((cid, _, _, _)) = inflight {
                            if let Some(c) = self.clients.get_mut(&cid) {
                                c.send(json!({"type": "frame", "kind": kind, "id": id, "path": slot.path, "slot": slot.slot, "frameId": slot.frame_id, "nbytes": slot.nbytes, "w": w, "h": h, "timings": timings}));
                            }
                        }
                    }
                    Err(e) => self.out(Out::Failed(format!("the frame ring: {e:#}"))),
                }
                self.pump();
            }
        }
    }

    fn gone(&mut self, id: u64) {
        let Some(c) = self.clients.remove(&id) else { return };
        self.last_client = Instant::now();
        for q in self.pending.values_mut() { q.retain(|e| e.1 != id); }
        if let Some(key) = &c.session {
            if let Some(s) = self.sessions.get_mut(key) { if s.client == Some(id) { s.client = None; s.idle_since = Instant::now(); } }
        }
        log(&format!("client {} (session {:?}) left after {:.0} s ({} left)", c.pid, c.session, c.since.elapsed().as_secs_f64(), self.clients.len()));
    }

    fn tick(&mut self) {
        let now = Instant::now();
        let idle = self.session_idle;
        let stale: Vec<String> = self.sessions.iter().filter(|(_, s)| s.client.is_none() && now.duration_since(s.idle_since).as_secs_f64() > idle).map(|(k, _)| k.clone()).collect();
        for k in stale { self.sessions.remove(&k); let _ = self.work.send(Work::Drop(k.clone())); log(&format!("session {k:?} idle for {idle:.0} s; freed ({} left)", self.sessions.len())); }
        if !self.clients.is_empty() { self.last_client = now; }
        else if self.idle_exit > 0.0 && now.duration_since(self.last_client).as_secs_f64() > self.idle_exit { log(&format!("no client for {:.0} s; leaving", self.idle_exit)); QUIT.store(true, Ordering::SeqCst); }
    }

    fn report(&mut self) {
        let mut v: Vec<_> = self.sums.drain().filter(|(_, (_, n))| *n > 0).map(|(k, (t, n))| format!("{k} {:.1} ms avg over {n}", t / n as f64)).collect();
        v.sort();
        if !v.is_empty() { log(&format!("last minute: {}", v.join(", "))); }
    }
}

impl std::fmt::Display for Kind { fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result { f.write_str(self.name()) } }

// -- sockets ------------------------------------------------------------------------------------------------------------

#[cfg(unix)]
fn listen(dir: &std::path::Path) -> Result<std::os::unix::net::UnixListener> {
    use std::os::unix::{fs::PermissionsExt, net::UnixListener};
    let path = dir.join("sky.sock");
    if path.exists() {
        if std::os::unix::net::UnixStream::connect(&path).is_ok() { log("another one is listening; leaving"); std::process::exit(0); }
        let _ = std::fs::remove_file(&path);  // a stale socket file of a dead service
    }
    let l = UnixListener::bind(&path).with_context(|| format!("cannot listen on {}", path.display()))?;
    let _ = std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600));
    Ok(l)
}

// TODO(windows): the app's `QLocalSocket`/`QLocalServer` is a named pipe there (`\\.\pipe\<name>`); listen with `CreateNamedPipeW` (or the `windows-sys` /
// `interprocess` crate) in a `#[cfg(windows)] fn listen`, give the reader threads a `Read + Write` over the pipe handle, and take `skywire.socketName()`'s
// pipe name from the same rule. The protocol and the file rings are the same; nothing else here is Unix-specific.
#[cfg(not(unix))]
fn listen(_dir: &std::path::Path) -> Result<std::net::TcpListener> { anyhow::bail!("skyserve: named pipes (Windows) are not implemented yet; see the TODO in skyserve.rs and the README") }

/// The `sky.lock` flock the Python service takes: one service per user (a Python one holding it keeps this one out, and the other way round).
#[cfg(unix)]
fn lock(dir: &std::path::Path) -> Option<std::fs::File> {
    use std::os::unix::io::AsRawFd;
    let f = std::fs::OpenOptions::new().create(true).write(true).truncate(true).open(dir.join("sky.lock")).ok()?;
    if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 { log("another one is running; leaving"); std::process::exit(0); }
    Some(f)
}

/// Frame files of services that are gone (a killed one cannot unlink its own).
#[cfg(unix)]
fn clean_stale(dir: &std::path::Path) {
    let Ok(rd) = std::fs::read_dir(dir) else { return };
    for e in rd.flatten() {
        let name = e.file_name().to_string_lossy().to_string();
        if !(name.starts_with("frames-") && name.ends_with(".bin")) { continue; }
        let pid = name.split('-').nth(1).and_then(|p| p.parse::<i32>().ok());
        let dead = match pid { Some(p) => unsafe { libc::kill(p, 0) != 0 && std::io::Error::last_os_error().raw_os_error() == Some(libc::ESRCH) }, None => true };
        if dead { let _ = std::fs::remove_file(e.path()); }
    }
}

#[cfg(unix)] extern "C" fn on_signal(_: libc::c_int) { QUIT.store(true, Ordering::SeqCst); }

/// The sky is slow background work (one frame every few seconds): it runs at low OS priority so it cannot starve the board. `LEVITY_SKYRENDER_NICE`
/// (default 15, 0 leaves the priority alone). On macOS the render thread also takes the utility QoS class (`worker`). The GPU itself has no priority we can set,
/// so the frame passes are kept in small submits (reprojection) and the CPU side yields.
#[cfg(unix)]
fn lower_priority() {
    let nice: i32 = std::env::var("LEVITY_SKYRENDER_NICE").ok().and_then(|v| v.trim().parse().ok()).unwrap_or(15);
    if nice <= 0 { return; }
    let r = unsafe { libc::setpriority(libc::PRIO_PROCESS, 0, nice) };
    log(&if r == 0 { format!("priority: nice {nice}") } else { format!("priority: could not set nice {nice} ({})", std::io::Error::last_os_error()) });
}
#[cfg(not(unix))] fn lower_priority() {}

/// The calling thread to the utility QoS class (macOS only; elsewhere nothing).
fn thread_utility_qos() {
    #[cfg(target_os = "macos")]
    if std::env::var("LEVITY_SKYRENDER_NICE").ok().and_then(|v| v.trim().parse::<i32>().ok()).unwrap_or(15) > 0 {
        unsafe { libc::pthread_set_qos_class_self_np(libc::qos_class_t::QOS_CLASS_UTILITY, 0); }
    }
}

fn main() -> Result<()> {
    let args = Args::parse();
    lower_priority();
    let dir = service_dir();
    #[cfg(unix)] let _lock = lock(&dir);
    #[cfg(unix)] clean_stale(&dir);
    #[cfg(unix)] unsafe { libc::signal(libc::SIGTERM, on_signal as *const () as usize); libc::signal(libc::SIGINT, on_signal as *const () as usize); }
    let listener = listen(&dir)?;
    log(&format!("pid {} listening on {}{}", std::process::id(), dir.join("sky.sock").display(), if args.idle_exit > 0.0 { format!(", leaves after {:.0} s without a client", args.idle_exit) } else { String::new() }));
    let (tx, rx) = mpsc::channel::<Ev>();
    let (wtx, wrx) = mpsc::channel::<Work>();
    { let (tx, args) = (tx.clone(), args.clone()); thread::spawn(move || worker(wrx, tx, args)); }
    { let tx = tx.clone(); thread::spawn(move || loop { thread::sleep(Duration::from_millis(250)); if tx.send(Ev::Tick).is_err() { break; } }); }
    {
        let tx = tx.clone();
        thread::spawn(move || {
            let mut next = 0u64;
            for conn in listener.incoming() {
                let Ok(conn) = conn else { continue };
                next += 1; let id = next;
                let Ok(mut reader) = conn.try_clone() else { continue };
                let _ = tx.send(Ev::Conn(id, conn));
                let tx = tx.clone();
                thread::spawn(move || {
                    loop {
                        match read_message(&mut reader) {
                            Ok((h, p)) => { if tx.send(Ev::Msg(id, h, p)).is_err() { break; } }
                            Err(_) => break,
                        }
                    }
                    let _ = tx.send(Ev::Gone(id));
                });
            }
        });
    }
    let mut svc = Service {
        clients: HashMap::new(), sessions: HashMap::new(),
        pending: HashMap::from([(Kind::Sky, VecDeque::new()), (Kind::Trails, VecDeque::new())]), inflight: HashMap::from([(Kind::Sky, None), (Kind::Trails, None)]),
        rings: HashMap::from([(Kind::Sky, ring::Ring::new(&format!("{BACKEND}-sky"), dir.clone())), (Kind::Trails, ring::Ring::new(&format!("{BACKEND}-trails"), dir.clone()))]),
        work: wtx, ready: false, dead: false, reason: String::new(), info: json!({}), frames: 0, last_client: Instant::now(), idle_exit: args.idle_exit,
        session_idle: env_f("LEVITY_SKY_SESSION_IDLE", 600.0), sums: HashMap::new(), began: Instant::now(),
    };
    let report = flag("LEVITY_CLOUD_GPU_LOG");
    let mut last_report = Instant::now();
    while !QUIT.load(Ordering::SeqCst) {
        let Ok(ev) = rx.recv_timeout(Duration::from_millis(500)) else { continue };
        match ev {
            Ev::Conn(id, stream) => { svc.clients.insert(id, Client { stream, pid: 0, session: None, since: Instant::now(), waiting: false }); }
            Ev::Msg(id, h, p) => svc.handle(id, h, p),
            Ev::Gone(id) => svc.gone(id),
            Ev::Out(o) => svc.out(o),
            Ev::Tick => { svc.tick(); if report && last_report.elapsed() > Duration::from_secs(60) { last_report = Instant::now(); svc.report(); } }
        }
    }
    for r in svc.rings.values_mut() { r.close(); }
    let _ = std::fs::remove_file(dir.join("sky.sock"));
    std::process::exit(0);
}
