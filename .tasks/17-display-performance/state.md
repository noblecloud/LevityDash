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
