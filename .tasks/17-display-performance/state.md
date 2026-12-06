# 17 — display performance: where the frames went, and what fixed it

Session `perf17-101500` (Blackfish), branch `perf/display-17`, merged to `dev` on 2026-12-06.

## The finding (this is the part that mattered)

The handoff said every dirty event on the wall was a full-scene rect, so each frame redrew the window. That was a
misreading: two windows arm the probe (home, and the fullscreen map) and both wrote one `LEVITY_DIRTY_LOG`, so the
map's report is what was read. The map's scene holds 3 items and its `WeatherMap` updates 0.6 times a second over a
1441x901 scene — that is where the 44/44 full-scene rects came from, and it costs nothing.

The home window has no full-scene invalidator. The probe's new `scene.invalidate` / `scene.update` / viewport
`update()` hooks recorded **zero** calls from Python in 30 s steady state, so `refreshBackdrop` (the prime suspect)
never ran: its `invalidate(sceneRect)` is only on the sky's half-degree step, the haze reading, a theme change and
the five-minute star timer. What actually dirties the window, per the probe:

| source | rate | dirty rect | trigger |
|---|---|---|---|
| `MinuteProgress.tick` | 38.5 `setPath`/s | whole clock card (~8% of the window) | its own 40 ms `QTimer` |
| `RadarPart.update` / `_sweepTick` | 56.7 update/s | radar card | radar sweep timer |
| `PanelBeam.tick` | 23.6 update/s | whole card per beam frame | beam frame timer |
| `WeatherMap.update` (map window) | 0.6/s | its whole scene (3 items) | map redraw |

A card-sized repaint cost 122.2 ms, and hiding the clock's text took it to 19.4 ms. The text items themselves were
cached (`DeviceCoordinateCache`), so the cost was not the glyphs — it was the **`text-effect` children**: nine shadow
layers, six bevel strips and the goo picture, built as plain `QGraphicsPathItem`s from the text outline, none of them
cached. Every repaint of the card stroked and filled those outlines again at device resolution.

## The fix

`texteffect._child` caches each look layer (`cacheItem`, i.e. `DeviceCoordinateCache`). The layers never move except
with the sun (moves are rare and re-cache), and a rebuild makes new children, so a changed look cannot go stale.
`LEVITY_ITEM_CACHE=0` still turns it off. No visual change: a cached item paints exactly what it painted before.

## Numbers (same `/tmp/measure17.sh`, home window, 45 s load + 90 s steady window)

| run | paint mean | paint p95 | fps | lag p95 | CPU | painted share |
|---|---|---|---|---|---|---|
| before (a06119e7) | 122.2 ms | 197.7 | 6.7 | 293 ms | 59.4% | 12% |
| after, run 1 (6473eec1) | **10.0 ms** | 9.0 | 18.9 | **13.4 ms** | 36.1% | 7% |
| after, run 2 (6473eec1) | **16.1 ms** | 23.2 | 21.1 | **26.2 ms** | 13.4% | 56% |

Pass bar: paint mean < 25 ms, lag p95 < 50 ms, CPU < 50% — met in both runs. The spread between runs is the display's
own mix (a sky frame every 10 s rebuilds the glass faces one card at a time, 100–170 ms each; that is the worst p95
and it is glass, which this task does not touch).

## Plan items 3–6, each measured

- **3, `antialiasingSamples`** — already 0 on the wall, and `app.py:623` reads it only inside the `if opengl:` branch.
  On the raster viewport it is never consulted. No change made (nothing to change).
- **4, hidden handle items** — the home window holds **3,023** items, not the 10,700 the plan assumed (that count was
  a scene with every editor handle, measured elsewhere). With paint at 10–16 ms and no scene-index frame in a 30 s
  `sample`, lazily creating handles would buy nothing measurable and risks edit mode. Rejected.
- **5, coalescing data updates** — GUI lag p95 is 13–26 ms against a 50 ms bar, and the native sample puts no
  updater above the noise floor. Rejected for now; the bar is the lag, and it is met.
- **6, beam cap at 20 fps** — the beam already ticks at 23.6/s (not 30), and hiding it entirely *raised* total paint
  work per second (13.1 ms x 25.5 vs 10.0 x 18.9), because the freed frames went to the radar sweep: the display is
  throughput-bound by a mix, not by the beam. Not in the native stack. Rejected with those numbers.

## Also on the branch

- `041a4d24` — the probe itself (`LEVITY_DIRTY_PROBE`), now with scene/viewport repaint-caller stacks, per-item paint
  costs and per-process log files. Off unless asked for, every hook wrapped.
- `a06119e7` — fix 2, `corner` baked into the glyph path (pixel-identical, 81.2 → 46.6 ms local).
- `052e5409` — raster viewport is the default on macOS.

Tests: `tests/ui/test_smoke.py tests/ui/test_text_effect.py tests/ui/test_clock_change.py` — 73 passed; the full suite
minus `tests/wire` run before the merge.

## Where the wall was left

`dev` at 93f8deae (the merge), both windows up on the supervisor, the home window logging 154-179 paints per 10 s at
5.3-6.1 ms mean (p95 5.8) and 8.5% of the window painted — a normal run, no probe or sampler env. Footprint ~1.0 GB
(peak 1.33 GB) with 391 MB of it reusable malloc space, steady over minutes rather than growing.

## Band step stall — 2026-12-06, second pass (branch `perf/display-17`, NOT merged)

Paint cost was already fixed and is not reopened. This pass named the 2.5 s block at every band step.

### Measured cause (wall, `LEVITY_PACING=70 LEVITY_PACING_STEPS=1`)

`LEVITY_PACING_STEPS=1` prints one line per step: `advance`, `_freeze`, every paint (its duration and the share of the
window it covered), every `place`, `_arrive`, each as ms since the one before. Before any fix, a step read:

    [step] 2511 ms, worst interval 2417 before paint | advance +0 _freeze +1(7.9) paint +17(4ms 4%) place +12(2.8)
           paint +2417(53ms 100%) place +62(3.0) arrive +3 _thaw +0(5.5) place +5(0.1)

So `place`/`_freeze`/`_thaw` are 3-8 ms as before; each frame's `paintEvent` is 20-50 ms; the 200-2400 ms sits
**between** paints, in C++ (`sample`: `QWidgetRepaintManager::flush -> rhiFlush -> QImage::detach/copy` 1.1 s,
`-[_MTLCommandBuffer waitUntilCompleted]` 0.8 s, `QLatch::waitInternal` 0.4 s per 12 s). A frame is a whole-window
composite (share 90-100%) because a band card's liquid face is drawn by the sky layer: every `place()` called
`layer.update()` (`Band.place`), and one layer frame redraws the whole sky plus five glass shader fills. A/B on the
wall: with `LEVITY_CLOUDS=0` the same step ran 18 places in 900 ms at 6-40 ms a frame; with
`LEVITY_GPU_GLASS=0` it ran 8 places at 46-60 ms.

Second, independent cost found on the way: `LevityScene.groundArray()` reads the sky back with
`CloudSky.snapshot()` → `QWidget.grabFramebuffer()`; **the first such read-back costs 2219 ms** on the wall (later ones
170-280 ms), plus 12-110 ms of float conversion. Anything that builds a glass face inside a step inherits that stall.

### Changed (commits on `perf/display-17`)

- `6c98aec6` a band marks `_stepping` for the length of a step; while it is set its borders draw the face they carry
  (`Border.glassHeld`, a CPU image from `lib/ui/glass.py`) instead of leaving it to the layer, so glass cards are
  snapshotted like any other card and the slide is a few blits; `Band.place` stops asking the layer for a frame, and
  `CloudSky._glassCards` stops drawing those panes. The layer draws the real faces again when the step ends.
- `c58da04e` `Band._restart` warms each card's carried face while the board loads, so the 2.2 s first read-back lands
  at load and never inside a step (`Border.carriedFace` asks for nothing once a face exists).
- `af5ccc77` `_checkGlass` repaints only the cards that came or went, not the whole window.
- `5f5e8e3b`, `7b3f7dce` probes: the per-step trace (`LEVITY_PACING_STEPS`), and `LEVITY_GLASS_DEBUG=1` timing of the
  ground read-back. Both env-gated, off by default.

### Where it got to (steady steps, wall, trace on)

    [step]  973 ms, ~14 places, worst interval 108 before paint
    [step]  995 ms, ~13 places, worst interval 133 before place
    [step]  967 ms, ~13 places, worst interval 136 before paint

Against the bar (>= 12 place frames, worst gap < 100 ms) this is **not met yet**: frames are there and most gaps are
1-30 ms, but one or two ~110-190 ms intervals remain per step, and the **first step after a load is still 1-2.5 s**
(cold: first snapshot of these cards, `_freeze` 300 ms, one 387-1058 ms frame). Two runs also showed a single
1.9-2.0 s interval mid-step with `band` that had not yet placed — not explained yet.

### Open, recorded not fixed

- **Owner, new:** the card glass effect disappears right *after* a slide finishes, and the cards get **darker just
  before** a slide starts. Both arrived after `063eb463 fix(Glass): a card keeps its face while it moves` (merged in
  `2a0204e9`); the owner says the liquid glass was smooth on the wall before that. First suspect for the next reader:
  `Border._paintGlass` now draws the last face whenever the key differs at all — a face built under a different
  light/sky is darker (the night/`strength` terms in `glassFace`), and on the wall a rebuild after a step can take
  seconds, so a stale, dark face reads as the effect vanishing. The narrower rule to try: reuse the face only when the
  key differs in **origin alone**, else fall through to the stand-in (`_paintStandIn`).
- The `LEVITY_GLASS_DEBUG` prints in `app.py`/`cloudsky.py` are diagnostic scaffolding, safe to drop.

### Wall

Left on a normal `nohup .venv/bin/LevityDash-run`, no probe env, supervisor 200, home and map windows 200, home
frontend 42% CPU / 1.2 GB, no traceback in the run's log. `dev` is untouched by this pass.
