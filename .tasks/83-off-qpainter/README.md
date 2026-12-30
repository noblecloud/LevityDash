# 83: off QPainter — stage 0: where QPainter still paints, and the road

Neal, 12-30: "lets get started on moving everything off QPainter".

## What is true today (dev @ 814b59a5)

- **lev runs the Quick board** (`LEVITY_QUICK_BOARD=1`): the window is Qt Quick/Metal, but every picture in it is
  cut from the QGraphicsScene with QPainter on the GUI thread — tiles/faces by `scene.render(...)` into a `QImage`
  (`canvas/quickboard.py` ~1640-1660, ~2039-2046), `quickLayer` items by `renderSubtree` (`snapshot.py`: `QPixmap` +
  `item.paint`). Quick itself only draws the textures, the sprite atlases, and the layers.
- **Not QPainter any more:** the nine text looks (wgpu, `textlooks/gpu.py`), the clock orbit bulge and fireflies
  sprites (Quick sprites), the cloud sky (`skyserve` Rust/wgpu; `cloudgpu.py` GL fallback), the graph blur
  (`blurgpu`). Goo's GPU field exists (`googpu.py`/`goowgpu.py`) but is off by default (`LEVITY_GOO_GPU` unset).
- **The Canvas tier exists** — Qt 6.12 `QCanvasPainter`/QRhi recording shim (`canvas/shim.py`,
  `LEVITY_RENDERER=canvas`), runs in the 6.12 venv `~/Code/LevityDash/.venv314-qt612` (PySide6 6.12.1; dev `.venv` is
  6.11.1 and cannot run it). Measured 12-07 on Orca: QPainter paint 4.1 ms mean/frame vs canvas record 14.6 ms
  median, 1161 ms on one full repaint; lev A/B: canvas CPU 55% vs QPainter 56%, GUI lag p95 523 vs 273 ms. It is not
  the answer yet. `skia/` tier (skia-python, #271) also exists — read before choosing.
- `.tasks/20-canvas-tier-speed` (open steps: Report counters into `LEVITY_CANVAS_LOG`; profile the full repaint;
  effect rebuilds — progressive blur ~185 ms 4×/s, WeatherMap clip ~328 ms; graph bake) and
  `.tasks/21-separate-render-process` (12-08 directions; several already overtaken by the sky moving to `skyserve`
  and the Quick board landing).

## Stage 0 — the numbers that pick the road (this brief)

Do not rewrite a renderer yet. Produce the measurements + a cost table + a recommendation.

1. **Counters in the log.** Put the shim `Report` counters in the `LEVITY_CANVAS_LOG` line (`imagesUploaded`,
   `pathCacheHits`, `pathsConverted`, `convertSeconds`, lossy counts, effects built/stale) — task 20's first step.
   Small commit on the branch.
2. **Orca measurement (6.12 venv).** Same board both tiers (the seeded `home.levity`, e.g.
   `QT_QPA_PLATFORM=cocoa ~/Code/LevityDash/.venv314-qt612/bin/python -m LevityDash` with `LEVITY_CANVAS_LOG` /
   `LEVITY_FRAME_LOG`, `LEVITY_RENDERER=canvas` for canvas) — QPainter paint ms/frame vs canvas record ms/frame
   (mean, p95, full-repaint max), and cProfile of one full repaint: list the top functions and their ms. Say
   whether the 1161 ms is effects rebuilds, the Python walk, graph bakes, or the sky.
3. **lev numbers, read-only.** `~/prof/sync19.jsonl` on lev (19 MB, `LEVITY_QUICK_SYNC_LOG`, written by the running
   app) carries the Quick board's step timings — extract the QPainter share: `ms_scene_render`/tile capture ms/s,
   captures/s, top dirty rects/callers, anything about `renderSubtree`/faces. Do not restart lev, do not edit its
   board, read only (ssh levitydash). Report the numbers.
4. **Cost table by item class** — Text (glyphs via QPainter drawText / glyph runs), Graph (baked QImage), Bar/gauge,
   radar/polar, WeatherMap, glass faces, cards/borders — from the logs above plus whatever sampler exists
   (task 17's; `LEVITY_SAMPLE`). Which classes own the QPainter ms, and which have a plausible GPU path (glyph
   atlas? path fills? picture pass-through?).
5. **Recommendation → `docs/` or `.tasks/83-off-qpainter/REPORT.md`:** the road and the order, with reasons:
   finish the Canvas tier as the renderer (fix its record cost; it draws the whole scene via QRhi) vs.
   "canvas pictures" hybrid vs. moving the heaviest classes (graph, text, radar) onto GPU pictures/Quick items
   directly vs. a new wgpu scene renderer; what the first slice is and the win to expect. Then update
   `.tasks/20-canvas-tier-speed`/`.tasks/21-separate-render-process` status notes or say they are superseded.

## Rules

- Branch `feat/off-qpainter-stage0` off `dev` (the checkout is already on it); commit (`type(Scope): summary`,
  `git -c commit.gpgsign=false commit`); push the branch (`git push origin feat/off-qpainter-stage0`); no merge,
  no PR. Do not touch lev (read-only ssh is fine), do not change defaults, no board edits.
- Python tabs; report measured numbers with the command/config they came from; no invented figures.
- Known clean-dev failures (ignore): `test_font_axes`, `test_goo_wgpu`, `test_icons`, `test_canvas_renderer`
  conical gradient, `test_goo_lut::test_a_flat_colon_orbits_too` (flaky), `test_memwatch` (hangs),
  `test_a_change_animation_with_a_look` (flaky under load).
