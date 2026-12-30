---
status: IN_PROGRESS
priority: normal
depends_on: []
finishes_after: [20-canvas-tier-speed]
assignee: null
claimed_by: noblecloud
claimed_at: "2026-12-30T15:20:00Z"
claimed_session: null
created: "2026-12-08T13:30:00Z"
updated: "2026-12-30T15:20:00Z"
---

# Take rendering off the GUI thread: separate render thread/process, and maybe a real graphics engine

## 2026-12-30 note (Blask)
The 12-08 sky-first direction is largely realised: the sky/clouds run off the GUI thread in the sky service
(`canvas/skyservice.py` + `skyclient.py`), on lev the Rust wgpu `skyserve` process (`LEVITY_SKY_BACKEND=wgpu`,
`[Sky] cloud-gpu = true`; `cloudgpu.py` is the in-process GL fallback); contrails and stars are part of that sky
service's picture, glass faces remain a cheap blit/sampling of the handed-over frame in the GUI widget, and
`skyproc.py` (`[Sky] sky-process`) is deprecated and off. The Quick board (`LEVITY_QUICK_BOARD=1`) gives the Qt
Quick presentation layer; its tiles/faces/quickLayer pictures are still cut with QPainter `scene.render` /
`renderSubtree`. Stage 0 (baseline + instrument + cost table) is done in this branch today — Orca numbers are in
`.tasks/20-canvas-tier-speed/log.md` 12-30, lev sync-log numbers, the cost table and the recommendation are in the
12-30 entry of `log.md` here. Neal 12-30 gave the go for the move off QPainter ("lets get started on moving
everything off QPainter"), so the "do not start stage 3 until Neal has seen the stage 2 numbers" gate is lifted for
that work; the recommendation supersedes the Canvas-tier and pictures-hybrid plans in favour of per-class GPU/Quick
moves behind the Quick board, starting with the graph strip + progressive blur.

Branch off `dev`: `spike/render-process`. Merge into `dev` yourself when a stage lands (no PRs). Everything is
opt-in; the default QPainter tier and the default look never change. **Stages 0-2 are measurement and spikes.
Do not start stage 3 until Neal has seen the stage 2 numbers.** Neal 12-08: "a truly separate renderer
thread/process would probably make things way smoother. What if we used a proper graphics/game engine for some of the
rendering?"

## The problem (measured, see `.tasks/20-canvas-tier-speed/log.md`)

Lev (the live display; 2014 MBP, i7-4850HQ 4c/8t, GT 750M 2 GB Metal 2, macOS 15.8, PySide6 6.11.1, Python 3.13) is
**GUI-thread bound**:

- Every item `paint()` (~6-10k `QGraphicsItem`s) runs on the GUI thread, serialised with input, timers, data
  callbacks and the sky. Frame log: QPainter CPU 44% but GUI lag mean 73 ms with clouds + gpu-glass; with gpu-glass
  off, CPU 120% and lag 32 ms. One frame stall is felt as judder everywhere at once.
- Workers already take the heavy *pure* jobs: graph bakes, numpy glass faces, stars, map tiles, the radar flipbook
  (`PySide/flipbook.py`, b2510ab4). These work because their inputs are plain values.
- **Item painting cannot simply move to a thread.** `paint()` reads live state (units, `_Measurement`, parent
  chains, `scene()`), and `scene.render` / `QGraphicsScene` are not thread-safe. A `QImage` + `QPainter` on it *is*
  safe off-thread once the inputs are plain values.
- **The GIL.** PySide6 has no free-threaded wheels (6.12 still "ongoing"), so Python in a worker thread still
  serialises with the GUI thread's Python. Only native work (Qt raster, numpy, GPU) overlaps. This is why a *thread*
  helps for baking but a *process* is the only way to get a second Python.
- Canvas (Qt Canvas Painter) lost to QPainter in every lev A/B: clouds on + gpu-glass: QP 44% / 73 ms lag vs canvas
  61% / 122 ms; gpu-glass off: QP 120% / 32 ms vs canvas 148% / 60 ms. The cloud `QCanvasPainterWidget`'s
  `QRhi::endOffscreenFrame` GPU wait dominates. Pictures mode (`LEVITY_CANVAS_PICTURES=1`) still drops the lower 40%
  of the deck. Canvas is also still driven from the GUI thread, so it never addressed the real bottleneck.
- A Skia tier exists (`PySide/skia/`, `skia-python`, #271); read it and the canvas tier before inventing a new seam.

## Goal

Find the cheapest design where **the GUI thread only does input, layout and light bookkeeping, and pixels are
produced elsewhere** (another thread, another process, or the GPU's own queue), and decide whether any of that
should use a real engine. Output is a measured answer plus the first stage that pays for itself on lev, not a full
port.

## Neal's directions 12-08 (these override the stage ordering below)

**The sky/cloud layer is the primary outsourced render layer, and it goes first**, pulled forward ahead of the rest of
stage 1. Neal: "the cloud and sky layer is what causes most of the issues." Design, in his words and order:

1. **A separate render thread (or process) draws the sky and clouds.** Start with a thread/QRhi offscreen path;
   the process variant (stage 2A, sky-only scope) is the fallback if the GIL or GPU context sharing gets in the way.
2. **It renders ahead of time.** The sky is slow and predictable: it is a function of wall-clock time (`5c3abd99`,
   the cloud clock follows the wall clock), wind drift, the sun/moon from `lib/light.py` and weather inputs, at
   roughly 0.1-15 fps for clouds. So the renderer keeps a small queue of frames for the next N seconds, rebuilds
   it when inputs (weather, cloud cover, config) change, and the GUI just picks the frame for "now". Nothing about
   the sky needs to be produced on demand.
3. **It hands finished frames over as images** (pixmap / `QImage`, or a shared texture), never as live paint
   calls. The GUI thread's whole cost for the sky becomes one blit (plus a cross-fade between queued frames).
4. **The glass samples that image instead of the live sky.** "Can't the glass just react to the pixmap?": yes.
   CPU glass faces already read the sky back (`CloudSky._requestGrab` -> `grabCanvas`, fixed for 6.11 in
   `29927696`), so they move to the handed-over frame directly. **GPU glass** (`gpu-glass = 1` on lev) currently
   draws inside the cloud layer; it switches to sampling the handed-over frame (texture upload or the same pixmap)
   so it no longer shares a GPU frame with the clouds. The glass look must stay **identical** (Neal approved it);
   verify with before/after crops.
5. **Contrails stay cheap**: ~3 fps, look decided once at spawn (`b8191520`), drawn from the same layer or as a
   light overlay. They do not need the render-ahead queue.

**Evidence that this is the right first target (lev):** with QPainter and clouds on, the cloud
`QCanvasPainterWidget` is ~48% of main-thread samples, mostly `QRhi::endOffscreenFrame` (the GPU wait). Clouds off
cut QPainter mean GUI lag from 73 ms to 8 ms. So the sky alone is most of the lag; moving it off the GUI thread
is the largest single saving available, larger than any item-paint work. Expect GUI lag to approach the clouds-off
figure (single digits to low tens of ms) if the handoff stays cheap; the new GUI-thread cost is the blit and the
glass sampling, and must be measured, not assumed.

**Rules for this slice:** commit to `dev`, opt-in behind a flag (suggest `[Sky] render-thread = off|on`, env
`LEVITY_SKY_THREAD`) until proven on lev; the default look and default path do not change. Measure GUI lag p95 and
band-step lag vs the current QPainter + clouds baseline (same recipe as `.tasks/20`: clouds on, gpu-glass on and off).
Neal said (12-08, later) not to start this immediately: **do not begin implementation until Neal says go.**

## Stage 0: baseline and instrument (do this first, 1 session)

1. Reuse `LEVITY_FRAME_LOG`, `LEVITY_CANVAS_LOG`, `LEVITY_SAMPLE` and the lev recipe from `.tasks/20` (QPainter,
   clouds on, gpu-glass on and off, graph blur off). Record per config: process CPU, GUI-thread lag mean/p95, paint
   ms, frames/s, band-step (slide) lag.
2. Add one **GUI-thread occupancy** number: share of wall time the main thread spends inside `paint`/`scene.render`
   vs Python event callbacks vs idle (use `pacing.py` / `frametiming.py`, or a `QElapsedTimer` around the main
   loop's `processEvents`-equivalent hooks). The answer decides everything: if paint is under ~40% of the
   main thread, a render process cannot give more than that back and the cost is elsewhere.
3. Write a **cost table by item class** (Text, Bar, GraphPanel, CloudSky, Glass, MinuteProgress/clock, WeatherMap,
   radar) from the sampler: ms/s each, and whether its inputs are already plain values. This is the migration
   ordering for every option below.

## Stage 1: cheap wins that need no new architecture (1-2 sessions)

- **Flipbooks for periodic things** beyond the radar: the clock (digits and the goo `:`), the minute nodule idea,
  band-card slide, spinners. Baking is on workers, the GUI blits one frame. Measure CPU and GUI lag change on lev.
- **Snapshot model for paint**: items whose paint is a pure function of a small immutable value (text string, font,
  colour, size) get a `snapshot()` -> frozen dataclass, and a `paint(snapshot, painter)` that can run on a worker
  against a `QImage`. Convert the 3 hottest classes from the stage 0 table; keep live `paint()` as the fallback.
  This is the seam every later stage needs, and it helps QPainter on its own.
- **Sky render thread with render-ahead and image handoff: this is now the FIRST slice**, see "Neal's directions
  12-08" above. Glass (CPU and GPU) samples the handed-over frame.

## Stage 2: feasibility spikes, each time-boxed to one session, one measured table each

Each spike renders **the same fixed content** (sky + clouds + 7 glass cards + graph strip, from `home.levity` with
`--seed src/LevityDash/devtools/design-seed --scenario hot-clear-day`) and is compared to the QPainter baseline on lev:
CPU, GUI lag, GPU time, frame time p95, memory, and effort to wire it.

### A. Render process with shared-memory frames (the "truly separate" option)

- Parent (GUI): owns data, config, layout, input. Each tick it builds a **scene snapshot**: a flat, picklable /
  msgpack display list of plain values (rects, paths as point arrays, brushes, text runs with resolved glyph
  runs/fonts, effect params, per-item dirty flags).
- Child (render process, its own Python, own GIL): `multiprocessing` spawn (works under macOS; see
  `__main__.freeze_support`), consumes the display list, paints with QPainter on a `QImage` (or Skia/QRhi), writes
  into a **`multiprocessing.shared_memory` ring of 3 BGRA frames** (triple buffer, with a seq counter).
- Parent shows the newest frame by wrapping the shared buffer in a `QImage` and drawing it in one blit (`QWidget`
  or a `QOpenGLWidget` texture upload). Input stays in the parent; hit-testing uses the parent's layout.
- Spike scope: **only the sky + clouds + glass cards behind the UI**, not the whole scene. That already moves the
  heaviest GPU/CPU glass work out of the GUI process. Measure: snapshot build cost (this is the new GUI-thread tax),
  IPC latency, frame sync/judder at 60 fps, shared-memory-to-texture upload on the GT 750M.
- Risks to answer: macOS fork/spawn + Bluetooth permission (stack only starts from Terminal.app per memory; the
  child must inherit it or not need it), Retina scaling, colour space, shutdown cleanup, frame pacing with
  `CVDisplayLink`/`QWindow` vsync across two processes, memory (3 x 2880x1800x4 = 62 MB).

### B. Qt Quick scene graph / QRhi render thread

Qt Quick's scene graph already has a **render thread** (threaded renderer on Metal) so the GUI thread is free while
the GPU frame is built. Overlaps with `.tasks/18-qt-quick-spike`; do not duplicate it: **link that spike's
result here**, and add the question "does the threaded renderer actually decouple GUI lag from frame time on lev,
using `QQuickRhiItem`/`ShaderEffect` for sky and glass and `QQuickPaintedItem` for legacy items?" Note
`QQuickPaintedItem` painting still runs on the GUI thread (FBO render target on the main thread): do not count it as
decoupled. Check that `QSG_RENDER_LOOP=threaded` is honoured on macOS 15 and what it costs in Python (QML items
subclassed in Python still run Python on the GUI thread).

### C. Skia (skia-python) on a worker thread / in the render process

The Skia tier exists. Question: can its `GrDirectContext` run on **its own thread with its own GL/Metal context** and
blit to a shared texture or a `QImage`, fed by a display list? skia-python releases the GIL in native draw calls
(verify), so a worker thread may overlap with the GUI thread for the native part. Also measure Skia's real blur and
one-pass glow vs the CPU glass faces. Check Metal backend availability for skia-python on Intel macOS 15 (GL is
deprecated on macOS; a GL-only Skia is a dead end).

### D. A real engine, behind a clean boundary

Candidates, in order of how much they fit "must work with Python, runs on Intel Mac + GT 750M (Metal 2, no
hardware RT, GPU is 2014)":

| engine | Python story | Fit | Main risk |
|---|---|---|---|
| **pygfx / wgpu-py** (wgpu-native, Metal backend) | native Python API, shader (WGSL) based, offscreen render to numpy/texture | best fit for sky/clouds/glass as shaders; render loop can sit on its own thread/process | maturity, text rendering quality, Metal 2 / Intel Mac wheel availability |
| **moderngl** + GL 4.1 | thin GL wrapper | easy offscreen shaders | macOS GL is frozen at 4.1 and deprecated |
| **Godot 4** headless, Python via sockets/GDExtension | none native; IPC to a Godot process | real engine, particles, 3D clouds | Vulkan/MoltenVK vs Metal on a GT 750M, heavy runtime, kiosk packaging |
| **Bevy / wgpu (Rust)** as a separate renderer process | bindings via PyO3 or IPC of the display list | fastest, no GIL, sits naturally behind option A | new toolchain (no Rust in repo today), maintenance |
| **raylib** (`raylib` / `pyray`) | C lib with Python bindings | simple 2D/3D, offscreen render textures | GL 3.3 on macOS (deprecated), text/layout weak |
| **Vello / Skia-Metal via C++** | via bindings | high-quality 2D | effort, GPU compute need (Vello wants compute; GT 750M Metal 2 ok but untested) |

Do **not** pick on paper. For the top two (suggest pygfx/wgpu-py and a minimal Rust wgpu process), build a
1-hour "hello sky" spike: render the existing cloud shader (`canvas/cloudsky.py`, `canvas/shaders/`) and one blurred
glass card to an offscreen texture, read it back (or share via IOSurface/shared memory), and **record: does it
run at all on lev, frame time on the GT 750M, GPU memory, cost of readback, install size and how it packages into
the build-to-app bundle**. Kill any engine that fails on lev in one session.

## Stage 3: build the winner (only after Neal reviews stage 2)

Pick **one**: the render-process split (A) with whichever backend won (QPainter, Skia, or an engine), or the Qt Quick
path (B). Migrate by item class in the stage 0 cost order, **sky first, then glass, then graph strip, then text**.
Keep a `[QtOptions] renderer-process = off|sky|full` switch (and `LEVITY_RENDER_PROCESS` env), with automatic
fallback to in-process painting if the child dies or lags more than N frames. Hit testing, tooltips, editing in
Studio and screenshots (`screenshot.py` on port 8671) must keep working; the child never owns input.

## Measurement plan on lev (applies to every stage)

- Same board (`home.levity` as lev runs it, graph blur off), same config toggles as `.tasks/20`: clouds on/off,
  gpu-glass on/off, QT_SCALE_FACTOR=2.
- Get lev data through the coordinator (the display thread runs on lev). Never ask Neal to type commands; he hates
  stop-and-ask. Reuse one Terminal window, close it when done (rule 12-07).
- Compare **GUI-thread lag p95 and band-step lag first**, CPU second. CPU alone is misleading: the display can burn more
  total CPU across cores and still feel smoother, which is the whole point of this task.
- Also report GPU time if available (`MTL_HUD_ENABLED=1`, or `QRhi` timestamps) and memory.
- Success bar for a stage to ship on lev: GUI lag p95 down by at least 30% **and** no visible tearing/judder in a
  band step, **and** total CPU not above QPainter's +20%. Otherwise document and park it, like canvas.
- Keep numbers in `.tasks/21-separate-render-process/log.md` (append-only, one block per stage) with the exact commit.

## Notes / constraints

- No Docker (Apple containers if containers are ever needed). No coordinates in the repo.
- 6.11.1 is what lev runs (6.12 venv segfaults, task 19); any Qt API used must have a 6.11 path.
- Shared renders must be full-colour PNG, no palette quantisation.
- Neal's standing rules: new looks opt-in; everything sun-reactive via `lib/light.py` stays one shared source (the
  snapshot must carry the light state as plain values, not read it from the child).
- Related: `.tasks/17-display-performance`, `.tasks/18-qt-quick-spike`, `.tasks/20-canvas-tier-speed`, memory notes on
  Flipbook (b2510ab4), glass cache (34bf6263), and the lev A/B tables in `.tasks/20/log.md`.
