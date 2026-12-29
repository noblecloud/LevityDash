# 80: graphics on the GPU — the look renderers first

Neal, 12-29: "anything graphical needs to use the GRAPHIC processing unit".

So: the GPU is the default for drawing in LevityDash; CPU code stays only as the fallback (no adapter, wgpu
missing, headless tests). This brief is stage 1 — the wgpu substrate and the first look (`cloud`); the other looks
follow on the same substrate, one measured at a time.

## Where things stand (dev @ d302cd8e, 12-29)

- Already on wgpu/GPU in the repo: `frontends/PySide/goowgpu.py` (the goo's passes in WGSL on the `wgpu` package,
  `Engine` class: one submit and one wait per picture, readback 8-bit premultiplied RGBA top-row-first,
  `Engine.lock` because one engine at a time, the wait does not hold the GIL), `frontends/PySide/thermalgpu.py`,
  `lib/ui/slabs/gpu.py`, and the sky: `frontends/PySide/cloudgpu.py` + `canvas/shaders/clouds.frag` (GL 4.1) and the
  Rust `skyserve` (wgpu).
- `wgpu` is optional and NOT installed in the dev `.venv` yet: `poetry run pip install "wgpu==0.25.0"` (docstring of
  `goowgpu.py`: wheels for macOS Intel too). The lava effect (`lib/ui/thermal*.py`) is the existing "wgpu optional,
  CPU fallback" example.
- The text looks (`lib/ui/textlooks/*.py`: cloud, water, neon, moss, snow, wind, wool, mercury, wood; fireflies is an
  overlay) are numpy/scipy `render(canvas, **settings)` → premultiplied RGBA float array, run on the look worker
  (`frontends/PySide/lookpicture.py`), shown as one `QPixmap`. All CPU.
  Measured on M2 Pro at board size: `cloud` with the clock's icon 983×453 ~1.6 s (773×453 ~1.2 s), `wood` 300 px
  ~0.2–0.6 s; lev (2014 GT 750M, i7) is slower. Each new text/light/size re-bakes; the old picture stays up.
- Look inputs (`lib/ui/textlooks/__init__.py` `Canvas`): `mask` (float 0-1, already padded by the look's `REACH`),
  `px` (text height in samples — the unit all sizes are shares of), `ink` (sRGB 0-1), `light` (`Lit`: toward vector,
  key colour, ambient, level, overcast), `seed`; `Canvas.distance` and `stroke` are scipy EDT products, `rng(k)` is
  derived from the seed (`lib/ui/textlooks/__init__.py`).
- Moving pictures on the Quick board (lev): the goo orbit already uses `QuickBoard.setSprite` — one atlas of lit
  frames, Quick draws the loop itself, no scene item (`texteffect.py` ~1654-1785). The cloud look's orbit bulge
  (`lookpicture._showOrbit` / `_orbitFrames`) and the fireflies field (`frontends/PySide/fireflies.py`) are ordinary
  scene `QGraphicsPixmapItem`s moved on QTimers: every tick dirties a Quick tile and forces its re-capture. (Separate
  brief/task: those two go onto Quick sprites too.)

## Stage 1 — the wgpu substrate + `cloud` on the GPU

Deliver, in `lib/ui/textlooks/gpu.py` (or a layout that fits the package):

- Lazy `import wgpu`; one device/queue per process (handle the no-adapter / no-wgpu case by returning None, quietly);
  one picture at a time under a lock like `goowgpu.Engine.lock`; WGSL compute or full-screen pass; readback of
  8-bit premultiplied RGBA that `lookpicture` can turn straight into its `QImage` (it already makes one from the
  CPU array — match its row order, alpha, premultiplication).
- The inputs the look needs on the GPU: mask as a texture (R32F or rg8), uniforms (px, ink, light's toward/key/
  ambient/level/overcast, seed, the look's settings). Anything cheap may stay CPU-side (e.g. the signed distance
  field for `cloud`'s shape) — say what and why in the report; the expensive per-pixel march/sampling goes to the GPU.
- `cloud` ported: same settings (`puff`, `detail`, `wisps`, `softness`, `shade`, `storm`), same look by eye —
  compare against the CPU output on the same mask with a pixel diff and look at both (keep pictures).
- Hook in the look worker: a look module may expose a GPU renderer (`render_gpu` or similar); `lookpicture` uses it
  when wgpu is importable and an adapter exists, else the CPU `render`; CPU path untouched and still the fallback.
  One log line the first time the GPU path is used or falls back.
- Tests: existing look tests pass with the CPU path; GPU tests skip cleanly without wgpu; with wgpu: GPU vs CPU
  comparable (report mean/max abs diff and the share of opaque pixels), deterministic for a seed, no opaque black,
  premultiplied valid (`rgb <= a + eps`).
- Measure on this machine (M2 Pro): cloud at clock size (with and without icon mask), warm vs first call (shader
  compile), GPU render ms vs CPU ms; report numbers. lev's numbers come from the parent after deploy.

Then (later, same substrate, each its own brief/commit): wood, moss, snow, water, wind, neon, wool, mercury,
fireflies' sprites — port one, compare, measure, keep the CPU reference.

## Rules

- Branch off `dev` as `feat/gpu-looks`; commit; push the branch; no merge, no PR, do not touch lev or other
  checkouts (`/Users/noblecloud/.worktrees/LevityDash/*` are other tasks).
- Opt-in stays opt-in: no default look changes; the picture must look the same as today's.
- Python tabs; sizes are shares of the text height, never pixels; keep `render(canvas, **settings)` the CPU truth.
- `wgpu` stays an optional dependency (do not make it a hard requirement of the package); document the install line
  where the docs already say it for the lava (`docs/config/dashboard/text-effects.md`, the performance section).
- Do not weaken the pixel budget (`MAX_LOOK_PIXELS`) or the caching keys; a GPU render must not hold the GUI thread.
- Known failures on clean dev (ignore): `test_font_axes`, `test_goo_wgpu`, `test_icons`, `test_canvas_renderer`
  conical gradient, `test_goo_lut::test_a_flat_colon_orbits_too` (flaky), `test_memwatch` (hangs).
