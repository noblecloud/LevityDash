---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-08T14:30:00Z"
updated: "2026-12-08T14:30:00Z"
---

# Real Oklab gradient interpolation in Qt, not a pile of precomputed stops

Neal's ask: find a way to add proper support, nothing hacky. Oklab gradients have been the default since 12-02 (#393),
but only because we fake them. This task is research first, then a staged implementation.

## How it works today (verify against dev, `2531de5`)

- `lib/ui/colors/oklch.py::oklab_stops(stops, steps=16)` inserts 15 Oklab-mixed sRGB stops between every pair.
  `lib/ui/colors/gradient.py::setStops(gradient, stops, space)` feeds them to any `QGradient`; `Gradient.space`
  (`srgb|oklab`, default oklab) is the switch. `backdrop.py` and the weathermap palette do their own variants.
- N authored stops become `16*(N-1)+1` Qt stops. Qt then blends those linearly in (premultiplied) sRGB, so the result is a
  16-piece approximation of the Oklab line, not the line.
- Canvas Painter has a hard 16-stop cap (`canvas/shim.py MAX_STOPS`). `reduceStops` picks 16 by RGBA error against a
  straight sRGB ramp, which throws away exactly the stops that made it Oklab. Quadratic, so memoised; bar gradients were
  also costly until cached (79516e89).
- Every gradient is rebuilt in Python on change (stop sets of 100+), per plot and per theme/time-of-day recolour.

So: wrong on Canvas (cap), slow-ish to build, and each new gradient site has to remember to call `setStops`.

## Goal

Interpolating in Oklab (ideally also OKLCH, `srgb-linear`, `display-p3`, like CSS `in <space>`) is a property of the
gradient, honoured by every backend LevityDash draws with, with no extra stops. Authored stops stay authored stops.

## Approaches to evaluate (write a short verdict on each in `log.md`)

### A. Upstream Qt: an interpolation colour space on QGradient
`QGradient::setInterpolationColorSpace(...)` (Qt already has `QGradient::InterpolationMode`, ColorInterpolation vs
ComponentInterpolation, so the extension point exists; CSS Color 4 `in oklab` is the model). Work spans:
1. **Raster engine** (`qdrawhelper.cpp`): the gradient table (`QGradientCache`, 1024-entry `colorTable`) is built by
   `QGradientCache::generateGradientColorTable`. Doing the stop-to-stop mix in Oklab there is the natural, cheap place:
   the per-pixel path is untouched because it samples the table. Cache key must include the space.
2. **RHI/OpenGL paint engines** (`qopenglpaintengine`, `qpaintengine_rhi`): they also upload the 1D table as a texture,
   so the same table builder may serve them. Check which ones are alive in 6.11/6.12.
3. **Canvas Painter** (`QCanvasLinearGradient` etc.): gradient is a stop list sent to a shader. Needs the space as a
   uniform and the mix in the fragment shader (or the same baked ramp texture), and ideally the stop cap lifted.
4. **QML/Qt Quick** `Gradient` and `ShaderEffect` paths if we ever move to Qt Quick (task 18).
Process: read https://wiki.qt.io/Contribute and Qt's Gerrit workflow (codereview.qt-project.org, sign in with a Qt Account,
sign the Contributor Licence Agreement, Change-Id commit hook, a JIRA task in QTBUG/QTBUG-xxxx first, new public API needs an
API review and a `\since 6.x` tag, target `dev` branch, tests in `tests/auto/gui/painting`). Realistic timeline:
a feature this size lands in the next minor after approval (6.13/6.14 at best, feature freeze cadence is ~6 months), so we
can't depend on it. Value: the right fix, and lets us delete our code. Cost: months, and review may want it done differently.
Do first: search Qt's JIRA and Gerrit for an existing `interpolation colour space` / oklab proposal and join it.
Deliverable for this approach: a patch against Qt `dev` for the raster engine only (smallest slice, easy to review),
built locally, plus a JIRA/mailing-list draft. Do NOT submit anything to Qt without Neal's go.

### B. Custom brush / RHI fragment shader doing Oklab per pixel
`QCanvasCustomBrush` is already how the cloud sky and glass shaders run (see `canvas/cloudsky.py`, memory note
volumetric-clouds). A "OklabGradientBrush": stops go in as a small uniform array (or a Nx1 texture), the fragment shader
converts sRGB to linear to Oklab, mixes, converts back. Exact, no stop cap beyond the uniform size, space is a uniform
so OKLCH and others are free. Costs: Canvas tier only (QPainter has no equivalent), GLSL/Qt shader tooling (`qsb`), and
per-pixel cube roots on a GT 750M (a 2880x1800 fill is ~5M px; Oklab is two 3x3 matmuls and two cube/power ops, fine on
Kepler but measure with a full-screen backdrop). Banding/dither: add a tiny blue-noise or hash dither.

### C. Bake the ramp in Oklab, hand Qt a 1D lookup
Compute a 256 or 1024 wide ramp once (numpy, vectorised, cached by stop values + space), then:
- as a `QImage` Nx1 brush, drawn with a transform that stretches it along the gradient vector (QPainter), or
- as a texture on a canvas custom brush / `QCanvasImagePattern`, sampled by gradient parameter.
This is exactly what Qt's own raster engine does after building its table, just with a better table. Linear gradients map
cleanly to a stretched 1xN image; radial and conical need the parameter computed, so they need B's shader or a pattern
trick. Smooth-filter the stretch (`SmoothPixmapTransform`) so there is no stair-stepping. Likely the best interim for
linear gradients (most bars, backdrops, graph fills) and kills `reduceStops`.

### D. Interim: one clean gradient object in LevityDash that mirrors the future Qt API
`OkGradient` (or `ColorSpaceGradient`) with Qt-shaped methods: `setColorAt`, `setInterpolationColorSpace(space)`,
`setSpread`, linear/radial/conical subclasses. Every call site (`setStops`, backdrop, weathermap palette, graphs, canvas
shim) goes through it. Internally it picks the backend per paint device: QPainter gets baked stops or an image ramp (C),
Canvas gets shader/ramp (B/C). When Qt grows the property, only this class's internals change. This is the staging
backbone for A-C and the thing to build first. Keep stop sets authored and small; the baking lives in one place with one
cache (replace the ad hoc `_reduced` and bar caches).

### E. Other ideas to weigh
- Make fewer, smarter stops: adaptive subdivision by Oklab error (a segment between near colours needs 1-2 stops, a
  red-to-blue one needs 24). Cheap win under D for QPainter, and fixes the cap on Canvas by spending stops where the error is.
  Keep `oklab_stops(steps=16)` as the ground-truth reference in tests.
- Gamut: Oklab mixes between in-gamut sRGB colours can leave gamut only for some pairs; clamp or chroma-reduce
  consistently (palette.py already lowers chroma, same rule everywhere).
- Premultiplied alpha: mix in Oklab on straight colour, then premultiply (Qt does it the other way round). Decide, test it.
- QtGraphs / Qt Quick: skip until task 18 decides the front-end.

## Perf (lev: 2014 MBP, GT 750M, Qt 6.11.1 now, 6.12 planned, QPainter stays default)

Measure, don't guess; lev is CPU-bound and `QPainter` is currently the faster tier there.
- Build cost: time to construct each gradient flavour for the real board (count them with a counter in D), cold and cached.
  Target: no per-frame building at all; cache hits only.
- Raster cost: baked-ramp vs 16x stop list. Qt's table is built per gradient per cache miss; fewer stops should win slightly.
- Shader cost (B) on GT 750M: full-screen backdrop fill at 2880x1800 with Oklab vs plain `QCanvasLinearGradient`; also on 6.11 vs 6.12.
- Use the existing tools: `LEVITY_CANVAS_LOG`, `LEVITY_FRAME_LOG`, `LEVITY_CANVAS_PROFILE`, and the container harness in
  `devtools/canvas_dashboard.py`. Lev numbers come through the coordinator (display thread runs on lev). No change should
  regress lev's QPainter CPU (44% baseline mean, 73 ms GUI lag, from the 12-08 A/B).
- 6.11 compatibility: anything touching Canvas must keep the 6.11 fallbacks (`_nativeAddPath` pattern).

## Correctness tests (`tests/ui/test_oklab_gradient.py`)

- Golden: for sampled `t`, backend output within a tolerance (say deltaE_ok < 0.01 = about 1-2 of 255) of a float64
  reference `mix_oklab` in `oklch.py`. Ends exact. Midpoint of black/white is sRGB 99, not 128 (distinguishes Oklab from sRGB).
- Two-stop red to green must not go muddy-dark (sRGB midpoint is 128,128,0; Oklab is lighter), and blue to yellow stays
  grey-free in the middle: assert lightness is monotonic or at least within the stop lightnesses.
- Alpha: transparent to opaque colour mixes straight; no dark fringe.
- Parity: QPainter path vs Canvas path (offscreen, like `tests/ui/test_canvas_renderer.py`) agree within tolerance; stop
  counts above 16 (a 100-stop weather gradient) do not degrade on Canvas.
- Spread modes, `srgb` still exact equals plain Qt, radial and conical, HiDPI ratio 2 (`QT_SCALE_FACTOR=2` repro).
- A regression image test of the comfort-range temperature gradient (no banding, shared renders are full colour PNG).

## Staging

1. **Phase 0, research (no code in the app):** `log.md` with a verdict per approach, a JIRA/Gerrit search result, and the
   measured GT 750M shader number (a throwaway script is fine). Report to Neal before building.
2. **Phase 1, D + E:** `OkGradient` facade with adaptive stops, one cache, all call sites switched, tests above. Pure
   LevityDash, safe on lev, behaviour identical or better. Commit to dev.
3. **Phase 2, C then B:** ramp-texture backend for linear gradients and a shader brush for radial/conical on Canvas,
   behind the facade, opt-in until it beats phase 1 on lev. Lift the Canvas stop cap use.
4. **Phase 3, A:** Qt patch, only with Neal's go. When Qt ships it, the facade forwards to the native property and the
   baking code is deleted (this is the point of D).

## Rules

Commit to dev (feature branch merged straight in, no PRs). Opt-in/default unchanged: Oklab stays the default colour space.
Never delete anything in session-copies. Verify line numbers; they come from a skim of dev at 2531de5.
