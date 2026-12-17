---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-11T21:40:00Z"
updated: "2026-12-11T21:40:00Z"
---

# Give the clouds and contrails the same off-widget GPU treatment as the graph blur

Neal's ask (12-11): "can we apply the same compiled GPU optimization to the cloud and contrail layer?" The graph strip's
progressive blur got ~9x faster on lev (79 ms vs 684 ms CPU) by moving to a GPU pass that does NOT sync with the window's
repaint. The sky layer is the thing that stalled lev for seconds when it did sync. Do the same for it. Opt-in, off by default.
Delegate the implementation to Sonnet subagents (Neal's rule). Commit straight to dev, no PRs.

## Why the sky is slow on lev (verified in memory and code comments, re-check)

- Lev = the live display machine: 2014 MBP, i7-4850HQ, GT 750M (Metal 2), PySide6 6.11.1. Cloud container GL is software, so its timings mean nothing.
- Clouds were ~48% of main-thread time; clouds off cut QPainter lag 73 -> 8 ms.
- The cloud layer is a `QCanvasPainterWidget` (`canvas/cloudsky.py`, `CloudSkyLayer`), a QRhiWidget. Every repaint ends in a
  synchronous offscreen GPU frame the main thread waits on (`QRhi::endOffscreenFrame`, 46% of main-thread time, 12-09).
  Contrail ticks and glass cards repaint the layer often, so it stalls constantly. `_blitKept` documents this.
- Lev therefore runs `[Sky] cloud-draw = false` (dev 2cdb0d5a): no GPU sky widget, so no clouds, no contrails, no GPU glass.
- A child-process sky (`skyproc.py`, `[Sky] sky-process`) froze the board; parked. The wgpu spike (`tools/skyrender`,
  branch claude/project-thread-0cxo1n, not on dev) is a separate thread; do not mix.

## What the graph blur did (copy this pattern)

`src/LevityDash/lib/ui/frontends/PySide/blurgpu.py`, read it first:

1. Its OWN `QOpenGLContext` (GL 4.1 core) on a `QOffscreenSurface`: no widget, nothing in the window's RHI frame, so no
   sync with the window repaint. Made lazily on the GUI thread; `render()` refuses other threads.
2. A handful of fullscreen-triangle fragment passes into FBO textures (RGBA16F in between, RGBA8 out), one `glReadPixels`
   into a numpy buffer, wrapped as a premultiplied QImage. The caller keeps the old picture until the new one lands.
3. CPU path stays the reference and the fallback: `render()` returns None on any failure (no GL 4.1, picture past
   `GL_MAX_TEXTURE_SIZE`) and the caller uses the CPU result. `_failed` latches so it never retries every frame.
4. Opt-in switch: `LEVITY_BLUR_GPU=1` (or `enable()`); `0` off for good. A compare script prints GPU vs CPU difference
   (`devtools/blur_gpu_compare.py`). Same shape in `googpu.py` (goo text).

The "compiled" part: the shader IS the compiled code (GLSL compiled by the driver); the C kernels in `lib/native/kernels.c`
are the CPU tier (`backend()`: Rust > C > numpy), also reusable for contrail geometry if needed.

## What to build

1. **Cloud pass in an own-context renderer.** Port `canvas/shaders/clouds.frag` (raymarched cumulus slab + cirrus + halo,
   Canvas Painter custom-brush dialect, `QC_INCLUDE` shim, uniforms in `data1..data4` + `iTime`) to a plain GLSL 4.1
   program run in a new module next to `blurgpu.py` (e.g. `cloudgpu.py`): own offscreen context, render at half
   resolution as the layer already does, readback async-ish: render on a timer at `clouds-fps` (default 0.1, one frame per
   10 s) and keep the picture. Reuse `shim.py` / the `build_shaders.py` expansion so there is ONE shader source, not two
   diverging copies (mirror rule from glass: any change must land in both or in the shared source).
   Keep temporal accumulation (`clouds-accumulate`) and the `_fresh` whole-frame rule when the light changes a lot.
2. **Feed it to the existing layer as a picture.** `_prePaint` already accepts a `picture` (the sky-process path,
   `_procTake`) and draws it instead of marching. Reuse that seam: the GPU renderer hands finished frames the same way.
   The window's own Canvas frame then only blits an image (cheap), and with `cloud-draw` effectively served by the own
   context there is no raymarch inside the window RHI.
3. **Re-evaluate the "no widget" rule.** The 12-09 fix dropped the whole QRhiWidget when `cloud-draw=false` because ANY blit
   is a sync frame. Goal: clouds visible with NO QRhiWidget in the window, i.e. the picture is painted by the normal
   QPainter sky (`paintSky`) from the GPU renderer's QImage, like the plain sky today. If that is not achievable, say so
   and measure the least-bad variant; do not bring back per-repaint sync.
4. **Contrails.** `paintContrails` is QPainter work done on every contrail tick (`contrail-fps`, default 3). Options in
   order: (a) bake trails into the same own-context pass (instanced soft quads/ribbons from the aircraft path list and
   upper-air life/spread already computed), (b) keep QPainter but draw into a cached image at its own rate and only
   re-blit it. Pick by measurement; keep the upper-air physics (`lib/upperair.py`) untouched.
5. **Sun/sky-lit stays.** Colour comes from the shared light source `lib/light.py` (sun elevation/azimuth relative to
   `[Sky] facing`, `sunPlace`, `sunAzimuth`, diffuse share via OpenMeteo). The GPU renderer takes the same uniforms the
   Canvas brush gets today (`_skyData`); do not fork a second lighting model. Neal: everything sun-reactive, clouds lit by
   the sky, no forced night darkening once lit.
6. **Opt-in, off by default.** `LEVITY_CLOUD_GPU=1` / `[Sky] cloud-gpu = true`, `0` off. Default behaviour unchanged. Falls
   back to the current path when GL 4.1 or the context is unavailable. Document in the sky settings docstring at the top of
   `cloudsky.py` and in docs.
7. **Parity.** Add a compare script (like `devtools/blur_gpu_compare.py`) rendering the same scenario through the Canvas
   brush path and the own-context path; report mean/max diff. Tests must not need a GPU (skip when no GL).

## Measuring (this is what Neal cares about)

Container numbers do not count. Real numbers come from lev's GT 750M:
- Before/after on lev: main-thread time in the sky, QPainter lag ms, stalls > 300 ms (12-09 baseline: 481/643 -> ~18/170 with
  cloud-draw=false), CPU %. Use `LEVITY_FRAME_LOG` / `LEVITY_SAMPLE` as in task 17; no screenshots needed (Neal: minimal
  verification), a one-line numbers table is enough.
- Report per-frame GPU render ms and readback ms for the cloud pass at lev's window size, separately.
- Success = clouds + contrails on with stall counts near the cloud-draw=false baseline. If the clouds cannot be had without
  the stalls, say so with numbers; do not ship it on.

## Rules for lev (read twice)

- Deploys and relaunches on lev go ONLY through the "Managing LevityDisplay" thread; relay "ready to deploy" via the
  coordinator. Do not SSH in yourself.
- After EVERY test run or launch the board must be verified back up (health + a screenshot via `localhost:8671/screenshot`).
  Tests never leave the board down (lev was dark ~20 min on 12-08). Do not pile up Terminal windows; reuse one or go over SSH
  headless, close what you open.
- Lev stays on `[Sky] cloud-draw = false` and the new flag off until Neal has seen the numbers and says so.
- Lev's config.toml is Neal's; never put coordinates in the repo.

## Out of scope

The Rust/wgpu engine spike, the child-process sky, Qt Quick/QML move, canvas renderer tier. Mention in the report if the
result changes their case.
