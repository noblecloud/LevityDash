# skyrender (spike)

Out-of-process sky renderer for LevityDash. Runs the **same** `clouds.frag` the Qt layer uses (one source of truth,
`#version`/`QC_INCLUDE` swapped for a small shim) through [wgpu](https://wgpu.rs): Metal on macOS (Intel too),
Direct3D 12 on Windows, Vulkan on Linux. Finished frames go into a memory-mapped ring file; the app maps it and
wraps the newest frame in a `QImage` with no copy.

    cargo build --release                       # needs Rust (rustup, no Homebrew needed)
    ./target/release/skyrender --frames 20 --width 1440 --height 900 --out /tmp/sky   # timing + PNGs
    python bench_gui_side.py target/release/skyrender 5                                # GUI-side cost

`skyclient.py` is the app side (`SkyRing`): `set_params(data1..data4)`, `latest_image()`.
Uniform packing is exactly the shader's `data1..data4` (see the header of `clouds.frag`); the renderer owns `data4.w`
(sky time) and free-runs it from the time given in `set_params`.

## Sky jobs: the Qt host's multi-pass protocol on wgpu (`skyjob`, `src/sky.rs`)

`clouds.frag` is no longer one pass (light cache, noise tile, realism pack, rebuilt contrails; see its header and CLAUDE.md "Light cache").
`src/sky.rs` (`Engine`) runs the same protocol with the same shader, unmodified (no edits to `clouds.frag` were needed; naga takes it as is):

1. noise tile (mode 5) into its own 1152x768 texture, once (kept per flip / NOISE_TILE build);
2. when the cache is on and a bake is due: clear the 1152x2304 atlas, light bake (mode 3/4) into rows 0..767 reading the noise texture as `tex`,
   copy the noise tile to rows 768..1535, second page (mode 6/7) into rows 1536..2303;
3. the frame (mode 0/2) at `pixels` size with the atlas as `tex` (`frameData`: flip bit and bake age added);
4. each contrail segment (mode 1) as a quad over its stroke rectangle (`width`, a to b, butt caps), premultiplied over the frame, in order.

The Qt header's `tex` (sampler2D at binding 2) becomes a separate texture + sampler and a `tex` macro; `fragCoord` is computed from `gl_FragCoord`
per pass from a pass uniform (x origin, y sign, y offset), so a sub-rectangle of the atlas sees the canvas coordinates Qt gives it. One
pipeline serves every pass: all draw over a cleared transparent target, where premultiplied blending leaves the shader's output (the bake
passes' data in alpha included) exactly as is. `NOISE_TILE` (flag bit 6 in the data) selects the second build of the shader, as the Qt host loads
`clouds-tile.frag.qsb`. Pipelines, atlas and noise stay alive between frames, so a long-running process pays compile and bake once.

**Orientation**: Qt's `fragCoord` counts rows from the top of the picture. The old shim here (`data1.y - gl_FragCoord.y`) drew the sky upside
down against the new shader (`engine` and `skyrender` now use `sky.rs`, which fixes that). `flip` (atlas stored bottom-up) is honoured both ways.

    cargo build --release
    VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json \      # software Vulkan, no GPU
    ./target/release/skyjob JOB.json --out out.png [--frames N --step 1 --rebake-every K]
    ./target/release/skyjob jobs/*.json --out outdir --compare cmpdir     # one engine, compares each job's `reference`

Job: `{name, pixels:[w,h], data:[16 floats = data1..4 of SkySource._skyData, frame mode 0 or 2, cache flags set], light:bool, flip:bool,
contrails:[{data:[16], width, a:[x,y], b:[x,y]}], reference:"path.png"}`. Parity against the Qt references (640x400): 0.0006 to 0.0025 /255 mean
for all ten jobs (cache off or on, the three contrail frames; differences are llvmpipe float rounding); `flip: true` gives the same picture.
The ring process (`skyrender`) draws through the same engine: it rebakes when the app writes a parameter block and after 60 s; contrail
strokes and the host's rebake policy (`rebakeDue`) are not on the ring yet.

### Temporal reprojection of the frame pass (`--reproject`, off by default)

The frame pass (the cloud march, mode 0/2) dominates (100-490 ms at 640x400 on the 2014 MBP). `skyjob --reproject [--phases 4|2]` marches only one
sub-pixel phase per frame and rebuilds the rest from a persistent full-resolution history. Without the flag nothing changes: the Qt parity
(0.0006-0.0025/255) and `--verify-spread` IDENTICAL are as before. `clouds.frag` is **not** edited.

- **March**: into a (w/2 x h/2) target (`--phases 4`, 2x2 checkerboard, visited (0,0) (1,1) (1,0) (0,1)) or (w/2 x h) (`--phases 2`, columns).
  The pass block of the shim got a fifth vec4 `pph` = (sx, sy, ox, oy); `fragCoord = s * (gl_FragCoord - 0.5) + 0.5 + o`, so target pixel (i,j)
  is the picture pixel (2i+ox, 2j+oy) and data1.xy stays the full resolution (uv maths untouched). The identity (1,1,0,0) returns `gl_FragCoord` exactly.
- **Resolve** (small WGSL pass, `sky.rs` `RESOLVE`): pixels of the active phase take the new sample; the others take the history (zero motion
  compensation), clamped to the min/max of the surrounding new samples +- `--reproject-eps` (2/255, covers the shader's per-frame grain), then mixed
  `--reproject-blend` (0.25) towards the interpolated new samples. It writes two targets: the next history (ping-pong) and the frame.
- **Contrails** are stroked after the resolve onto the frame only; the history never contains them.
- **Reset** (one full march, copied into the history): first frame, size/phase change, `--reproject-reset N` / `Engine::reproject_reset()`, a new atlas
  (bake finished or swapped), or any change of the job's sky parameters other than the clock (data4.w) and the bake age. A moving host changing wind,
  sun, cover or flags therefore resets by itself.
- No wind-shift compensation: with 1 s steps (and 5 s) the clamp alone keeps the error at 1-2/255, which comes mostly from cloud edges shimmering
  with sky time rather than from drift. Add a shift only if lev shows streaking at edges.

    skyjob jobs/cumulus-cache.json --reproject --reproject-diff --frames 8 --step 1 --out o.png --compare cmp/
    # --reproject-diff renders a normal frame at the same sky time after each frame and prints the mean abs diff; cmp/ gets <name>-reproject.png (reprojected | full | diff x4)

Results (llvmpipe, 640x400, steady-state frame pass; see `perf-1217.md` in the project files for the full table): about 0.3x the full frame pass,
mean abs diff to a full render at the same time 0.9-1.6/255 (blend 0.25), 0.08/255 when the sky is static.

## `skyserve`: the engine as the app's sky service (drop-in)

`target/release/skyserve` speaks protocol 2 of `canvas/skywire.py` on the same socket (`<user cache dir>/sky/sky.sock`, or `LEVITY_SKY_SERVICE_DIR`; the
`sky.lock` flock is shared with the Python service, so only one of them runs per user) and writes the same file-backed frame rings
(`frames-<pid>-wgpu-<sky|trails>-<gen>.bin`, 3 slots, 16 byte slot headers, generations). The unmodified `SkyServiceClient` talks to it.

    cargo build --release                       # skyserve, skyjob, ...
    LEVITY_SKY_BACKEND=wgpu LevityDash          # the app: serviceCommand() launches skyserve instead of skyservice.py
    # LEVITY_SKYRENDER_BIN=/path/skyserve       # default tools/skyrender/target/release/skyserve in the repo
    skyserve [--idle-exit S] [--reproject [2|4]] [--bake-slices N] [--chunks N] [--yield-ratio R] [--yield-ms MS] [--no-gpu-timing]

Env: `LEVITY_SKYRENDER_REPROJECT=1|2|4` (reprojection, default off), `LEVITY_SKYRENDER_BAKE_SLICES` (default 12; 0 bakes whole), `LEVITY_CLOUD_LIGHT_INTERVAL`
(60), `LEVITY_SKY_SESSION_IDLE` (600), `LEVITY_CLOUD_GPU_LOG=1` (per-minute averages), `LEVITY_SKYRENDER_NO_WARM`. Default behaviour of the app is unchanged without
`LEVITY_SKY_BACKEND=wgpu` (only `skywire.serviceCommand` looks at it; the supervisor's `sky` child uses it too since it calls `serviceCommand`). The `[Sky]` options `sky-engine`, `engine-nice`, `engine-reproject`, `engine-reproject-blend`, `engine-bake-slices`, `engine-chunks`, `engine-yield-ratio`, `engine-yield-ms`, `engine-log` and `cloud-quality` set these variables (CLAUDE.md "Sky settings"); `LEVITY_SKYRENDER_REPROJECT_BLEND` (0.25), `LEVITY_CLOUD_QUALITY` (low|medium|high|ultra), `LEVITY_SKYRENDER_DEFINES` (`Q_NAME=value` list, dev) are new. `skyjob` takes `--quality`, `--define`, `--disable BITS`, `--wisp`, `--no-contrails`.

### Yielding the GPU (`engine-chunks`, `engine-yield-ratio`, `engine-yield-ms`; `LEVITY_SKYRENDER_CHUNKS`, `_YIELD_RATIO`, `_YIELD_MS`; `skyjob --chunks --yield-ratio --yield-ms`)
`nice` governs the CPU only; on a GPU shared with the compositor and the board a single long pass (546 ms of cloud frame on lev's GT 750M at clouds-scale 0.3) cannot
be interleaved with their work. With `chunks` N the frame march (full march at reset, and the reprojected quarter-pixel march), each page of the first light bake and
each spread bake step (the 12 slices of a frame, per page) are drawn in N pieces: horizontal bands (a sub-rectangle with the same fragCoord map; the first band clears,
the others `LoadOp::Load`) or groups of slices, each its own encoder, submit and wait. After each piece the engine sleeps `max(yield_ms, yield_ratio x the piece's wall
ms)`. Defaults 1 / 0 / 0 change nothing, and the output is byte for byte the same for any N (checked: all 11 jobs, plain, `--reproject --frames 6 --rebake-every 3`,
`--y-up`). `Timings.max_chunk` / `submits` (the longest single submit + wait of the call, wall ms) are in the `engine-log` line ("longest piece"), in the `timings` the service
sends (`max_chunk_ms`, `submits`) and in the per-minute log (`sky-max-chunk`). Choosing values on lev: run with `engine-log = true`, read "longest piece", and raise
`engine-chunks` until it is under ~40 ms (the piece time falls roughly as 1/N; the cost of splitting is per-submit overhead, on llvmpipe 864x540 reprojected frame
49 ms at 1 piece, 60 at 4, 65 at 8, 78 at 16, so prefer the smallest N that meets the budget). Then add `engine-yield-ratio` 0.5 to 1.0 (the display gets 1/3 to 1/2 of the GPU
while the sky renders, the sky frame takes (1 + ratio) x as long wall-clock) and watch the board's paint time gap; `engine-yield-ms` 2-5 is a fixed pause when the piece
time is steady. A pause adds latency to the sky frame only, the service already runs frames off the UI thread.

What it does as `skyservice.py` does: `hello`/`started` (the engine, one `wgpu::Device`, comes up on a thread; clients get `started`), `sky` jobs (ground upload and
`groundKey` cache with `need-ground`; ground composited under the frame on the GPU; `clouds-accumulate` lerp over the session's previous picture; frame ring with
`timings` render/readback/ring/light/noise/page2/frame/composite/compile/gpu-*), `trails` (segments rescaled as `RhiWorker._scaled` does and stroked into a transparent
box-sized target, no sky; `origin`, `segments` timings), sessions by the hello `session` (one `Engine` each: atlas, noise tile, frame, history, ground, accumulated sky, last
picture; they share the device and the pipeline cache; idle sessions freed; warm reconnect hands the last picture over through the ring), `ground-cpu` (accepted, ignored),
`quit`, `failed {reason}` (no adapter, a panic, a render error). The light policy is ported (`src/serve/policy.rs`: `lightKey`, `rebakeDue`, MIN_REBAKE, LIGHT_INTERVAL,
unit tests): a changed structure (view, flags, types) bakes the whole atlas in one frame; a weather change bakes spread over `--bake-slices` slices a frame and the frame keeps
drawing from the old atlas, with the age counted from the bake's request, until the new one swaps in.

Differences from the Python service: a request replaced in the queue by a newer one of the same window is answered `busy` (the Python one only does that for another client;
the real client never double-sends); `ground-cpu` does nothing; frames report `backend: wgpu`.

Check: `VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json QT_QPA_PLATFORM=offscreen python src/LevityDash/devtools/sky_service_wgpu_check.py [--reproject]` (real client spawning
the binary, the 11 jobs vs the Qt PNGs, accumulate, sessions, reconnect, trails box, ring generation, `need-ground`/`busy` over a raw socket, spread bake, reprojection).
Note a cache frame that does not rebake draws the old atlas at its age (the contrail jobs t20/t40 share t00's weather), so it differs from Qt's fresh-baked reference by design.

**Windows**: the app's `QLocalSocket` is a named pipe (`\\.\pipe\...`); `skyserve` listens on Unix sockets only (`cfg(unix)`). TODO in `skyserve.rs`: a `cfg(windows)` listener
over `CreateNamedPipeW` (or the `interprocess` crate), with `socketName()`'s pipe name. The protocol and mmap rings are portable.

## Building on a board
`tools/skyrender/build.sh` builds only when a source is newer than `target/release/skyserve` (nice 15, -j2). Put it in the start script after the pull, export `LEVITY_SKY_BACKEND=wgpu` (and `LEVITY_SKYRENDER_REPROJECT=4`); a missing binary falls back to the Python sky service with a warning.
