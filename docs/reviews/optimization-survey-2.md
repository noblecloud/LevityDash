# Optimization survey 2 — new opportunities beyond tasks 20 / 21 / 24 / 76

2027-01-01. Survey branch `feat/perf-survey-2` off `dev` `eb47a0a5`. No app behaviour was changed.

This is a measurement-led list of things that are not already in tasks 20, 21, 24 or 76 or in the Quick-board notes.
The top item (`PanelBeam` repaints the whole card 30 times a second) is the largest single cost found on the Orca
bench; it is not mentioned in any of those notes. lev's `~/prof/sync19.jsonl` is **not** on this machine (search:
no `sync*.jsonl` under the home directory, no `~/prof`); the lev numbers quoted below are the ones already recorded in
`.tasks/21-separate-render-process/log.md` 12-30, labelled as such.

## How it was measured

- **Machine**: Orca (Apple M2 Pro, 10 cores, macOS 27.4, display dpr 2). Shared box: load moves; every A/B pair below
  was run in one session, alternating conditions on the same board/size.
- **Code**: worktree `/Users/noblecloud/.worktrees/LevityDash/perf-survey-2`, commit `eb47a0a5`, `.venv` (CPython 3.14.3,
  PySide6 6.11.1 — same Qt as lev). `env -u PYTHONPATH`. Headless: `LEVITY_NO_FRONT=1` (Accessory app, no activation).
- **Board**: `docs/design-references/showcase/home.levity` (the showcase home board, 10,751 scene items — same order as
  lev's ~10k), `--scenario live-week`, seed `src/LevityDash/devtools/design-seed`, size 907x567, `--mode quick` (Quick
  board) or `--mode qpainter` (default board), 20 s idle phase after boot/settle. `LEVITY_GLASS_QUICK` is off in the
  bench (no glass cards exist on this board anyway: `cards: 0, faces: 0`).
- **Tooling**: the repo's bench plus its built-in probes (`LEVITY_PROFILE=idle`, `LEVITY_VALUE_TEST`,
  `LEVITY_GLASS_QUICK_DEBUG`, `LEVITY_QUICK_BOARD_LOG`, `LEVITY_QUICK_SYNC_LOG`, `LEVITY_QUICK_SPIN`,
  `LEVITY_QUICK_SKIP_BARE`), `-X importtime`, and small throwaway probe wrappers in `/tmp/ps2/` (not committed) that
  count `QGraphicsItem.update` callers, read `PulseDriver` state, install `gc.callbacks`, and sample per-thread CPU.
- **The two A/B switches** used temporary one-line edits to freeze `PulseDriver._tick` (beams) and temporarily removed
  the bench's `LEVITY_GLASS_QUICK=0`; both were reverted (`git status` clean) and are not part of the commit.

Command shape:

```sh
env -u PYTHONPATH LEVITY_NO_FRONT=1 LEVITY_BENCH_STRICT=0 \
  .venv/bin/python src/LevityDash/devtools/quick_board.py /tmp/out \
  --mode quick --seconds 20 --size 907x567 --out-json /tmp/out.json \
  --levity docs/design-references/showcase/home.levity \
  --seed src/LevityDash/devtools/design-seed --scenario live-week
```

## Measured profile (Orca bench)

### Orca idle, 20 s, Quick board, same board

| run | condition | process CPU | GUI-thread CPU | fps | lag p95 | sync ms/s | scene.render ms/s | blocks/s | uploads/s | upload MB/s |
|---|---|---|---|---|---|---|---|---|---|---|
| qb17 | baseline, no sync log | **40.5 %** | **24.4 %** | 60.5 | 76 ms | 238.7 | 193.4 | 15.3 | 24.1 | **18.6** |
| qb18 | `PulseDriver._tick` frozen (beams off), no sync log | **15.9 %** | **7.1 %** | 61.4 | 56 ms | 26.9 | 9.3 | 0.3 | 0.6 | 0.7 |
| qb1 | baseline, sync log on | 44.2 % | 28.4 % | 61.2 | 85 ms | 215.1 | 169.6 | 15.7 | 25.2 | 19.6 |
| qb9 | beams frozen, sync log on | 18.6 % | 10.1 % | 61.5 | 54 ms | 28.2 | 3.6 | 0.3 | 0.6 | 0.7 |
| qb23 | beams frozen, `LEVITY_QUICK_SKIP_BARE=0` | 14.6 % | 6.2 % | 60.8 | 55 ms | 17.3 | 4.0 | 0.3 | 0.6 | 0.7 |

- **Beams ARE the bench's idle cost** in this board/run. Freezing them cuts process CPU 61 %, GUI-thread CPU 71 %,
  `sync()` time 89 %, `scene.render` 95 %, and tile uploads 96 % (18.6 MB/s -> 0.7 MB/s), with fps unchanged (61).
  That is an upper bound (it also removes the animation); the actual fix is in item 1.
- **Sync log is not the idle cost in `sync-ms`** (it is not counted there) but it is a large cost in `sceneChanged`:
  `ms_changes` is 0.5 ms/s with the log off (qb18) vs 34.9 ms/s with it on (qb9), i.e. ~0.55 ms per dirty rectangle
  (qb9: 714.8 ms over 2,646 rects), from the per-rect `_namesFor` in item 8.
- The **QPainter (default) board** pays the same beam cost: 20 s idle without beams 37.2 % CPU / 22.6 % GUI / 21.4 fps,
  beams frozen 18.3 % CPU / 13.3 % GUI / 14.8 fps (fps drops because the beams were driving repaints).
- **Even after beams are frozen the Quick window swaps ~61 frames/s** (it is driven by the radar-sweep RotationAnimator),
  and process CPU is 15.9 % with 7.1 % on the GUI thread. `LEVITY_QUICK_SPIN=0` with beams frozen changed that to
  13.9 % CPU / 8.8 % GUI / 12.6 fps — a wash, not an opportunity (see rejected).
- `LEVITY_QUICK_GLASS_QUICK` on/off made no difference here: the showcase board has no glass cards (`cards: 0`).

### Startup (Orca, `-X importtime`, 907x567, live-week)

- Process start to a loaded board is dominated by Python imports: **5.45 s and 3.31 s** in two traces (cold/warm, and
  the box was busy; treat as 3.3–5.5 s).
  - scipy: **0.93 s / 0.56 s** of that (self time summed over all scipy modules). The chain is
    `LevityDash.lib.utils.data` (cum 645 ms in the second trace) importing **`from scipy.signal import savgol_filter`
    at module top** (`lib/utils/data.py:15`), plus `Graph.py:33-35` importing constants/interpolate/signal. Both are
    used only inside functions (`savgol_filter` at `data.py:157`; interpolation/peaks at Graph render time).
  - `LevityDash.lib.ui.icons`: **0.41–0.43 s** — `discover()` parses all 15 icon maps at import (~7.9 MB of TOML;
    `tabler.toml` 133 ms, `font-awesome.toml` 87 ms, `lucide.toml` 52 ms, ... while `weather.toml` is 1.9 ms).
  - `LevityDash.lib.ui.fonts`: **0.25–0.29 s** — `loadFonts` registers all bundled fonts (54 `addApplicationFont`
    calls) at import.
  - PySide6 + the UI frontend stack: ~1.1–1.5 s cum (QtQuick, modules); no single obvious waste found there.
  - One trace showed `OpenMeteo` at 0.77 s; an isolated import of its module body is 48 ms and a second trace 16 ms —
    that was a load blip, not a real import cost (see rejected).
- The bench's `STARTUP` reports `boot_s` 24.6–28.2 s and first text ~32 s. After the board is built (≈6 s in the bench
  log) the bench spends ≈13 s in its boot settle: 4 s `pump`, then `_refitAllText`/`settleGraphs`. The GUI stack
  sampler at 20 s: `settleGraphs` 64 %, `Text.updateTransform` 28 %, `app._refitAllText` 15 %. That is partly
  bench-forced (re-render every plot at settled layout), but the plot bakes themselves are real worker work; I could
  not separate worker bake time from wait time.

### Log volume

- A 40 s run on this board produced **1,312 `... re-check after ...` WARNING lines** (3 s: 397, 10 s: 433, 30 s: 482;
  90 s and 240 s follow later) out of 1,470 log lines.
- They are emitted through Rich (`LEVITY_LOG` uses `RichHandler` always). In a cProfile of 13.4 s of idle,
  `rich.text.highlight_regex` alone was 3,768 calls / 0.106 s tottime.
- Worse, they run on the GUI thread via `singleShotSafe` timers: the bench's GUI-gap profiler caught **264 ms and
  416 ms gaps** whose stacks are `dispatcher.py:473 _timedCheck` -> `warning` -> Rich `console._write_buffer`
  (50–62 % of the samples). This is item 2.

### What lev's recorded logs say (not re-measured; from `.tasks/21` log 12-30)

`~/prof/sync19.jsonl` is not present locally. Recorded for run pid 95132 (127 one-minute lines, 7,625 s):
`block-render-ms` = `scene.render` into a QImage per dirty block: **56.2 ms/s** (44.3 % of logged `sync-ms`
126.8 ms/s), 4.29 captures/s, 13.1 ms/block; `renderTiles` **92.9 ms/s** (73 % of sync, scene.render is 60 % of
that); tile uploads **4.03/s, 642 k px/s**, identical-pixel tiles skipped 9.6/s (1.21 M px/s); faces 0.72 new/s,
1.46 same/s; `layer-render-ms` 0.04 ms/s; dirty rects 28.7/s with top callers `StripPlot / Figure:sky` 40,694,
`nothing` 34,538, `Polar (temp)` 18,581, `LinePlot Figure:temperature` 11,688, `ValueLabelTextBox` 12,631.
Top block sizes 277x276 (17.2 s), 451x170 (14.7 s), 272x276 (11.6 s), 452x170 (11.0 s), 269x272 (9.4 s).
The 177x175 beam block seen on Orca is not in that top-5 list, so the beam cost is unmeasured on lev; the mechanism
applies to every active beam (the Orca board has two, one of them the radar card) and should be checked with the
sync log on lev.

## Ranked opportunities

Ordered by expected value on the evidence. Effort is rough (S = under an hour, M = a session, L = more); risk is about
visual or behavioural regressions.

### 1. `PanelBeam` invalidates the whole card 30 times a second — **measured, largest**

- **Where**: `lib/ui/frontends/PySide/Modules/beam/item.py` — `PanelBeam.boundingRect()` returns the whole
  `panelRect()` (plus glow padding), and `_repaint()` calls `self.update()` with no rect from `tick()`
  (`item.py:406-419`). Siblings `_BehindLayer` do the same. `pulse_driver.py:161` ticks every subscriber every 33 ms,
  and `_adapt()` only looks at beam *paint* time (`note_paint`), not at the card re-render the Quick board pays.
- **Evidence (Orca, same board)**:
  - two active beams on the board, both on 170.8x168.3 panels (“RAIN · INCHES” at (187,388) and the polar radar at
    (718,388)); `PulseDriver` interval 33 ms, its own paint cost 3.4–5.4 ms/tick for both.
  - baseline Quick board: 15.3 blocks/s, every block ~177x175 (the card plus padding), **12.6 ms per block** on
    average (steady sync-log lines gave 10.6 ms: 177.4 ms/s over 16.7 blocks/s), 193 ms/s `scene.render`,
    24 uploads/s / 18.6 MB/s. Freezing `_tick` (qb18 vs qb17): process CPU 40.5 -> 15.9 %,
    GUI 24.4 -> 7.1 %, sync 238.7 -> 26.9 ms/s, `scene.render` 193.4 -> 9.3 ms/s, uploads 24.1 -> 0.6/s, 18.6 -> 0.7 MB/s.
  - QPainter board too: 37.2 -> 18.3 % CPU, 22.6 -> 13.3 % GUI-thread CPU with beams frozen.
  - gap stacks during the value test show the panel paints (`Panel.paint`, `raised.paintFace`, `styles.paint_ring_front`)
    inside these blocks.
- **Why it is waste**: the beam paints a thin outline band (styles.py already draws only a band); every 33 ms it also
  repaints the panel's whole content (text, radar rings/basemap/labels, glows) and uploads two full tiles.
- **Fix direction**: make `PanelBeam` a Quick layer like `RadarPart:sweep` (`quickLayer = True`; the layer pass renders
  just the beam via `renderSubtree`, no tile capture) and/or make `_repaint()` call `update(band_rect)` for the four
  edge strips on the QPainter tier; teach `PulseDriver._adapt` about layer/tile cost. Keep animation at 30 fps: the
  measured beam paint (3.4–5.4 ms for both per tick) becomes the remaining cost; the 193 ms/s card render and 18 MB/s
  uploads go away.
- **Expected win**: on this board -61 % process CPU / -71 % GUI CPU / -95 % `scene.render`; a proper fix should keep
  most of that (it still animates). On lev: unmeasured; only boards with active beams (any `beam:` with `active`, the
  RAIN card when precip > 0, the radar card) benefit, which the home board has.
- **Effort / risk**: M / low-medium (visual identity of beam over card; needs pixel comparison at dpr 2; the Quick
  layer path already exists and is used by the radar sweep). **Overlap**: none of 20/21/24/76 mention beams.

### 2. Re-check WARNINGs stall the GUI thread through Rich — **measured**

- **Where**: `lib/plugins/dispatcher.py:437-474` (`onRankChange` schedules 3/10/30/90/240 s `_timedCheck` via
  `singleShotSafe`, i.e. on the GUI thread; line 473 logs `log.warning('source re-check after ...')`, then calls the
  listener which logs another warning from `Realtime.py:716`, `Graph.py:783/797`, `valuesource.py:61`, `polar/feed.py:68`).
  `lib/log.py` attaches `RichHandler`/`Rich Console` to the console handler.
- **Evidence**: 1,312 warning lines in a 40 s run; GUI-gap profiler (beams frozen, no value test): 264 ms gap with
  50 % `_timedCheck` / 62 % warning+Rich, 416 ms gap with 35 % `_timedCheck`/Rich; cProfile idle
  `rich.text.highlight_regex` 3,768 calls / 0.106 s in 13.4 s. The bursts land together when many keys connect at
  startup (3 s groups of ~400 lines) and again at 240 s.
- **Fix direction**: log the ranking only once per key at INFO/DEBUG (the comment says WARNING is so a warnings-only
  board sees it — keep one line, not one per listener per delay), or route the warning through a queue onto a worker
  thread; do not call `describe()` while a burst is pending.
- **Expected win**: removes 0.1–0.4 s of startup CPU and the 100–250 ms GUI stalls at the check marks; console noise
  drops from ~1,300 lines to roughly one line per key (~260) or fewer. **Effort / risk**: S / very low. **Overlap**:
  none. Also improves any lev log reading taken in the first 4 minutes.

### 3. `scanLayers()` re-paints every big panel every 3 s to test whether it is “bare” — **measured**

- **Where**: `canvas/quickboard.py:1757` calls `_scanBare(scene)` every 3 s (`scanLayers`, `_layerScan` throttle).
  `_scanBare` (1081-1121) walks all 10,751 items, and for each visible `Panel` covering ≥60 % of the scene paints it
  alone into a 1/8-scale QImage with `item.paint(...)` to see whether it is blank. It recomputes this from scratch
  every time; only the later `_isBare` comparison is cached.
- **Evidence**: paired A/B with beams frozen, no sync log: qb18 (`SKIP_BARE` on) vs qb23 (`=0`): CPU 15.9 -> 14.6 %,
  GUI 7.1 -> 6.2 %, sync 26.9 -> 17.3 ms/s, `scene.render` 9.3 -> 4.0 ms/s; painted blocks/s and uploads unchanged
  (0.3/s, 0.6/s). So the scan costs **~9.6 ms/s on average (≈29 ms every 3 s)** and saved no repaint in that window.
  The VALUE-test GUI gap profiler caught **80 / 91 / 87 ms gaps every ~1–3 s whose stacks are `_tick -> sync ->
  scanLayers -> _scanBare` (~50 % each)**. (The skip itself has value when Qt raises a bare container's whole-window
  rect: the sync log counted `dirty-rect-skipped-bare` 17.6 M px over 42 s in qb9, and the docstring quotes 52 bare repaints/min on lev.)
- **Fix direction**: stop repainting in the scan every 3 s. Compute “paints nothing” from properties where possible
  (plain `Panel` with no pen/no brush/no children, the canvas tier's `_canvasPaintEmpty` test), cache each candidate's
  result keyed by `_bareSignature`, and rescan only on structure changes (item add/remove, panel resize, style
  changes) or on the existing 60 s heal. Or run the scan on a worker against an offscreen image.
- **Expected win**: removes ~10 ms/s of GUI thread and the periodic 30–90 ms jank every 3 s; larger on lev (more
  panels, 10k items). **Effort / risk**: S–M / low (a wrong “bare” answer heals in 60 s; the skip can stay behind the
  same env flag). **Overlap**: none; it is part of the Quick board's own notes only as an existing feature.

### 4. A value change still costs 64–274 ms of GUI time (text fit group refit + block renders) — **measured stall, cause partly isolated**

- **Where**: `Text.updateTransform` -> `Groups.fit_for`/`refit` (`lib/ui/Groups.py:219-260`, recomputes the whole
  group whenever any member marks dirty; `Text._layoutSignature` at `Text.py:1511` is called per member), then the
  Quick board's `sceneChanged`/`_markMoved`/`renderTiles`.
- **Evidence**: bench `LEVITY_VALUE_TEST=70,71,72` changes six temperature texts in turn. With beams frozen (so
  this is not the beam bug): GUI gaps **[124, 141, 274] ms** (70°), **[64, 73, 96] ms** (71°), **[77, 83, 91] ms**
  (72°) in one run, and [167,262,270] / [74,91,107] / [118,123,160] in the profiled run. The clean gap stack at
  +0.00 s (139 ms) is 57 % `actions.deferred_wrapper -> Realtime.updateTransform -> Text.updateTransform ->
  Groups.fit_for -> refit -> Text._layoutSignature`, 28 % `sceneChanged -> _markMoved`; the cProfile window also
  shows `QGraphicsScene.render` 5-6 calls 23-30 ms and `snapshot.renderSubtree` 14 calls 120 ms (some of that is a
  band face, not the value). This is the bench's known “hitch lev showed at every value change” (comment at
  `quick_board.py:587`), but no task entry lists it.
- **Fix direction**: cache `getTextScale`/layout signature per (text,font,box), avoid recomputing the whole fit group
  when only one member's text changed (incremental fit or cache the precomputed scales), and keep a text change to one
  dirty rect/block per label instead of forcing group apply on every member. Profile first: 6 texts -> 64-274 ms is
  far more than a 16 ms frame.
- **Expected win**: removes the visible hitch at every minute/value change; potential ~50–200 ms per change on this
  board; on lev with more labels probably larger. **Effort / risk**: M / medium (fit groups are layout-sensitive;
  needs pixel tests at dpr 2). **Overlap**: none directly; 27 is clock layout, 76 mentions clock faces but not this.

### 5. scipy is imported eagerly at startup for one smoothing call — **measured**

- **Where**: `src/LevityDash/lib/utils/data.py:15` `from scipy.signal import savgol_filter` (used only at line 157
  inside a function) and `Graph.py:33-35` (`golden`, `CubicSpline`/`interp1d`/`UnivariateSpline`, `find_peaks`/
  `savgol_filter`; all used only inside render/label functions from line 1135 on). `lib.utils` is imported during
  `LevityDash` package init, before any plot exists.
- **Evidence**: importtime totals above: scipy **0.93 s / 0.56 s self** of a 5.45 s / 3.31 s import; the chain
  `LevityDash.lib.utils.data` 645 ms cum (`scipy.signal` 644 ms cum) in the second trace. `from scipy.constants import
  golden` alone is ~0.14 s when cold; `scipy.signal` is the big one (it pulls `scipy.stats`, `scipy.interpolate`,
  `scipy.optimize`).
- **Fix direction**: move the scipy imports inside the functions that use them (or a small lazy proxy); `golden` is a
  constant (1.618033988749895). Nothing at startup needs scipy.
- **Expected win**: ~0.6–1.1 s off every process start (out of the 3.3–5.5 s import, and the ~25 s bench boot) with no
  behaviour change; on a cold start possibly more. **Effort / risk**: S / very low (imports only; a test can assert
  `scipy` not in `sys.modules` after a headless boot). **Overlap**: none.

### 6. All icon packs and bundled fonts are loaded at import — **measured**

- **Where**: `lib/ui/icons.py:937` calls `discover()` at module import, which reads every `resources/icons/maps/*.toml`
  (15 files, ~7.9 MB); `lib/ui/fonts.py` bottom `fontDict = {f: database.font(...) for f in loadFonts(*builtInFonts,
  *userFonts)}` registers all bundled fonts at import.
- **Evidence**: `-X importtime`: icons **408–430 ms**, fonts **254–289 ms** (two runs). TOML parse microbench:
  `tabler.toml` 133 ms, `font-awesome.toml` 87 ms, `lucide.toml` 52 ms, `iconoir.toml` 35 ms, `mdi6.toml` 22 ms,
  `meteocons.toml` 26 ms, `weather.toml` 1.9 ms `vector.toml` 1.8 ms. The showcase board references only `mdi` and
  `vec` (`icon:` values in home.levity); weather icons may use `wi`. So > 0.3 s is spent parsing packs never looked at.
  Fonts: 54 `addApplicationFont` calls (0.21 s in the first-import pstats), all families even though the board uses
  three (Nunito, Roboto Mono, Barlow Condensed).
- **Fix direction**: load an icon pack lazily on first lookup of its prefix (`IconPack.get`/`discover(prefix)`), or
  read the map only when a glyph is missing; register fonts on first use per family or in an idle callback after the
  first frame.
- **Expected win**: ~0.5–0.7 s off startup (icons ~0.35-0.4 s, fonts ~0.2 s), without changing what is available when
  a dashboard asks. **Effort / risk**: S–M / low (icons: an error path for a pack not yet loaded must log the same
  message; fonts: a first-use call must not race the GUI thread). **Overlap**: none.

### 7. Whole-tile texture uploads for small dirty blocks — **measured, overlaps 76 (renderTiles)**

- **Where**: `canvas/quickboard.py:1670-1700` (`renderTiles`): for each changed block the part is copied into the full
  tile `QImage` (`piece = old[1]`) and the whole tile is replaced in the image provider for a new revision; Quick then
  uploads the whole texture. Tiles are 384 CSS px -> 768 px at dpr 2 (`tile_px` 768x768 = 2.36 MB, 768x366, 278x768,
  278x366; six tiles = 8.2 MB).
- **Evidence**: baseline 24.1 uploads/s = **18.6 MB/s** on the Orca board (planar: the beams cause 2 tiles per tick;
  qb17). With beams frozen 0.6 uploads/s / 0.7 MB/s. On lev (recorded `.tasks/21`): 4.03 uploads/s, 642 k px/s
  uploaded, 9.6/s tiles compared identical (1.21 M px/s). A tile that receives a 100x40 change still uploads its full
  0.3–2.4 MB. The same-tile compare itself is cheap (microbench `numpy.array_equal`: 0.015 ms for 354x350, 0.075 ms
  for 768x768), so the cost is the copy/replace/upload, not hashing.
- **Fix direction**: smaller tiles (e.g. 192 px) so a small animated block uploads a quarter of the bytes, or a
  per-region texture/layer for hot animated items (the radar sweep and beams are already Quick layers in effect or
  could be), or a custom scene-graph texture path if Qt 6.11 allows reusing a texture with a partial upload. This is the
  upload-bytes half of task 76's “renderTiles still leads”; the notes there talk about
  comparing/copying identical tiles, not the texture granularity.
- **Expected win**: 2–4x fewer upload bytes on animated small regions; on lev's 4 uploads/s maybe a few MB/s and CPU
  in the render thread. **Effort / risk**: M–L (Quick image provider has no partial update; tile count/memory trade-off)
  / medium. **Overlap**: 76 (renderTiles / hash tiles), 21.

### 8. The sync log's `_namesFor` costs 35–55 ms/s and inflates readings — **measured**

- **Where**: `canvas/quickboard.py:1193` `_namesFor(rect)` is called for every dirty rect when
  `LEVITY_QUICK_SYNC_LOG` is on (`syncstats.ON`); it calls `scene.items(rect)` and `sceneBoundingRect()` on ~10k items
  (see qb9/qb18 difference: `ms_changes` 34.9 vs 0.5 ms/s).
- **Evidence**: beams-frozen pair qb9 (log on) vs qb18 (log off): `sceneChanged` total 34.9 vs 0.5 ms/s; 2,646 dirty
  rects in 42 s -> **0.55 ms per rect**; baseline qb1 vs qb17: 55.3 vs 2.2 ms/s. A full-name call also runs two
  `scene.items`-style walks and builds strings.
- **Fix direction**: sample names (e.g. every nth rect or one per kind per 5 s), or gate names behind a second env
  (`LEVITY_QUICK_SYNC_NAMES`), or reuse the `_namesFor` result for identical rects in a window. The counts and ms are
  the useful part of the log; names are diagnostic.
- **Expected win**: only when the log is on, but removes 34 ms/s from lev/bench readings and from any dev session; the
  run 19 sync numbers may include this if the log was left on. **Effort / risk**: S / very low (log only).
  **Overlap**: none.

### 9. Per-change bookkeeping: `_remember` scene query + `_markMoved` all-items scan — **measured**

- **Where**: `canvas/quickboard.py:1356-1372` `_remember(block)` calls `scene.items(sceneRect, _BY_BOX)` and
  `_painted(item)` (Python `boundingRect`) for every item in every block; `_markMoved` (1410) loops over all 648
  `_boundItems` on every scene change; `_reap` scans all remembered items every 0.2 s when changes keep coming.
- **Evidence**: baseline qb17 `ms_moved` 12.3 ms/s + `ms_remember` 13.3 ms/s; beams-frozen qb18 1.0 + 0.5 ms/s (so it
  scales with dirty events). cProfile idle: `QGraphicsScene.items` 0.203 s / 211 calls, `Panel.boundingRect` 209k calls
  / 0.24 s in 13.4 s. Sizes on the Orca board: 10,751 scene items, 648 bound items.
- **Fix direction**: index bound items by painted rect (grid/bucket or a QRegion map) so `_markMoved` only visits
  items under the changed rect; skip `_remember` for items that cannot move (no `ItemIsMovable`, no parent motion) or
  remember lazily on first move; make `_reap` check only items with a change of parent/scene since last pass.
- **Expected win**: ~20 ms/s at the beam-driven change rate, ~1.5 ms/s calm on this board; more on lev's 28.7 dirty
  rects/s and 10k items (the canvas profile already measured `scene.items` at 11 %). **Effort / risk**: M / low–medium
  (the tracking exists so moved/resized items don't leave stale tiles; a wrong index leaves ghosts). **Overlap**: not
  20/21/76; related to 20's scene-query notes.

### 10. `syncGround` rebuilds and uploads the full-window ground image every 5 s — **measured, small**

- **Where**: `canvas/glassquick.py:425-450` `syncGround()`; its key includes `int(time.monotonic() // 5)` (“stars and
  trails move”), so every 5 s it allocates an 1814x1134 RGB32 image, paints `scene.drawBackground` into it and assigns
  it to the Quick image provider (`skyRev` bump = full texture upload).
- **Evidence**: `LEVITY_GLASS_QUICK_DEBUG=1`: 12 ground renders in a ~40 s run, 1–12 ms each (one 177 ms during
  boot), each an **8.2 MB** image → ~2.4 MB/s of uploads while idle, larger than the post-beam-fix tile uploads
  (0.7 MB/s).
- **Fix direction**: key on an actual background/star-change generation (not a 5 s clock) and/or lower the ground
  resolution when only stars/trails move; upload only the changed region if the provider allows.
- **Expected win**: ~1.6–2.4 MB/s texture uploads and a small CPU/GPU copy every 5 s when the background is still;
  **effort** S–M, **risk** low (stars used to need the redraw; verify they still animate). **Overlap**: none.

### 11. `renderLayers` updates the QML layer model on every sync even when no layer changed — **code-read, small**

- **Where**: `canvas/quickboard.py:1844-1849`: `renderLayers()` builds the row list and calls
  `self.layerRows.update(rows)` on every sync unconditionally; `_Rows.update` diffs in Python so unchanged rows do
  not notify QML, but the list/dicts are rebuilt every time.
- **Evidence**: sync log `step-ms layerRows.update`: one boot window showed **723 ms over 2 calls** (t≈17 s, during
  load), then 0–2 ms per sync. Code: no dirty check before building rows. This is mostly a startup spike and tiny at
  steady state; listed for completeness.
- **Fix direction**: return early when no entry is dirty; build rows only on change. **Expected win**: the boot
  spike may be a first-delegate/QML cost rather than this call; measure before/after. **Effort/risk** S / low.
  **Overlap**: none.

### 12. Startup: the boot settle after imports is ~13 s on the bench (graph re-bake + text refit) — **observed, needs profiling**

- **Where**: `devtools/_boot.py` calls `_refitAllText()` and `settleGraphs()` after the board loads; the app's real
  startup does the same bakes once data arrives (`Graph.GraphItemData` schedules worker renders after a 333 ms
  debounce). GUI stack at 20 s: `settleGraphs` 64 %, `Text.updateTransform` 28 %, `_refitAllText` 15 %.
- **Evidence**: bench log: board built ~6 s, bench starts at ~19.2 s, idle at ~31.7 s; `STARTUP.boot_s` ~25 s.
  Importtime is 3.3–5.5 s of that; the rest is settle. I could not separate worker bake CPU from the bench's wait.
- **Fix direction**: profile one graph bake (sky/surface + line + annotations) and `_refitAllText` passes; cache text
  layout across refit passes; batch plot re-renders. **Expected win**: unknown; startup only. **Effort/risk**: M /
  medium. **Overlap**: 76 asks why the graph strip repaints so often (a different question); the graph bake work is
  already noted as remaining in task 20/21.

## Tried and rejected

- **Freezing the beams as the fix** — that is an upper bound (it removes the animation); the real fix keeps 30 fps and
  the look. Do not ship “beams off”.
- **Hashing tiles instead of `_samePixels`** — the compare is already cheap in numpy: 0.015 ms for a 354x350 piece,
  0.075 ms for 768x768 (200 reps). 1,082 identical tiles/min at 0.075 ms is ~0.08 s/min, not the 3 s/min quoted from
  run 17; the remaining cost there is the block render + tile copy/upload, not the comparison. Hashing would add work.
- **`OpenMeteo` import 0.77 s** — seen once in `-X importtime`; isolated module body is 48 ms and the second full trace
  showed 16 ms. Load blip; not an item.
- **Wire encode of a full timeseries** — `encode_timeseries_values` measured 1.06 ms for 2,880 points and 5.88 ms for
  10,000 points (Orca, `.venv`). Not a bottleneck; per-point `astimezone` is not worth changing.
- **Cyclic GC tuning** — first 12 s window caught one generation-1 collection of 65.7 ms; a second 30 s run recorded
  only ~1 µs events (thresholds 2000/10/0), so I could not reproduce a pause. Do not change gc thresholds on this.
- **Disabling the radar sweep spin (`LEVITY_QUICK_SPIN=0`)** — with beams frozen: spin on 15.9 % CPU / 7.1 % GUI /
  61 fps vs spin off 13.9 % / 8.8 % / 12.6 fps (sweep layer rendered 13/s by tick). A wash; keep the GPU spin.
- **`LEVITY_GLASS_QUICK` on/off on this board** — identical (no glass cards on the showcase board); not an A/B for
  lev's card costs.
- **QPainter-vs-Quick baseline** — Quick uses more CPU than QPainter on this board but presents 60 fps vs 21 fps;
  already covered by tasks 20/21, not repeated here.

## Could not measure (and why)

- **lev live CPU/GUI lag and sync19 detail** — no access to lev; `~/prof/sync19.jsonl` is not present locally. Used
  the numbers already in `.tasks/21`; the beam mechanism is unmeasured on lev (its top block sizes do not show a
  177x175 block).
- **Glass cards / faces capture, map paint, quickLayer detail on lev** — the Orca showcase board has no glass cards
  (`cards: 0, faces: 0`), and the bench forces `LEVITY_GLASS_QUICK=0`; enabling it changed nothing here. The recorded
  lev figure is `cards+faces` 16.45 ms/s, faces 0.72 new/s, not re-measured.
- **Sky / skyserve / cloud accumulate / half-res transitions** — the design seed has no cloud service running on
  Orca (and lev's Rust/wgpu `skyserve` is not available here). Not measured; no new sky claim.
- **GPU looks (`lookpicture.render_gpu`, atlas churn) and bakery/stone numbers** — the fixture board uses no
  text-looks or thermal/stone labels, so those workers are idle; look prep numbers exist only in
  `docs/reviews/python-acceleration.md` (cloud 825 ms, wool 1280 ms).
- **Backend fetch/parse CPU, history writes, live wire traffic** — the bench runs the in-process fixture (published
  once: “207 values, 77 series, 0 minutely rows, 0 history rows”); no HTTP fetch, backend process, or history backend
  was exercised. Only the pure encode function was microbenched (rejected above).
- **Preset expansion / schema build cost** — not separated from the import/board-build timings; importtime shows
  `LevityDash.lib.ui.frontends.PySide.app` 1.13 s cum and module bodies, but no per-preset or per-schema figure.
- **Text shaping/QPainterPath cache internals** — I measured the value-change stall and profiled stacks, but did not
  count glyph-path cache hits or `QFontMetrics` constructions directly; the `Groups.refit` attribution is partial.

## Implemented in `feat/perf-wins-1` (2027-01-01)

Measured on the same Orca bench as above (`--mode quick --seconds 20 --size 907x567`, showcase home, `live-week`), baseline
`1557519d` vs this branch. Numbers in the table are the idle phase (20.7 s); every run was `env -u PYTHONPATH LEVITY_NO_FRONT=1`.

| run | process CPU | GUI CPU | sync ms/s | scene.render ms/s | blocks/s | uploads/s | tile MB/s | fps |
|---|---|---|---|---|---|---|---|---|
| baseline (qb-style) | 39.9 % | 23.8 % | 243.1 | 196.2 | 16.6 | 25.3 | 19.58 | 60.4 |
| after beams (item 1) | 30.9 % | 15.1 % | 199.6 | 2.9 | 0.3 | 0.6 | 0.64 | 59.5 |
| final (all four) | **31.3 %** | **14.5 %** | **164.4** | **4.0** | **0.3** | **0.6** | **0.66** | 59.8 |

The remaining beam cost is the beam's own paint and its layer picture (one texture per beam frame at 30 fps, not counted in the
bench's tile-upload fields); the card's scene render and tile uploads are gone.

1. **PanelBeam (doc #1 — done).**
   - `Modules/beam/item.py`: `PanelBeam.quickLayer = True`; `paint()` returns early in the tile/card pass (`_quickSkip`) and
     paints only when `renderLayers` draws its own picture (`_quickDrawing`). `_repaint()` now updates the outline band (four
     edge strips, `_repaintRects()`; `FRAME_BAND`+10 px or halo+10 px) instead of the whole card on the QPainter tier; `line`,
     `pulse-outside` and custom paths keep the whole item rect. `boundingRect()` is unchanged.
   - `canvas/quickboard.py`: `scanLayers()` marks an adopted layer's box dirty once, so the last frame the card painted into a
     tile is removed.
   - `devtools/glass_quick/layer.qml`: the `layerRows` repeater moved after `tileRows`. It sat *under* the tiles, so an opaque
     tile (an ordinary card) hid any layer above it; radar/map/sweep layers were only visible where their card was transparent.
     A beam layer now paints over its card. `LEVITY_QUICK_BOARD` QML reload confirmed all five sizes/render hints load.
   - Frame check: `docs/design-references/presets/border-beam.levity` rendered through the Quick board before/after at
     907x567 dpr 2 (`LEVITY_BENCH_PICTURE`). All five cards match in layout, text, fill and beam colours; per-pixel mean
     difference is ~1/255 in the soft glow gradients (the layer image is sampled by QML over a fractional box), max at glow
     edges. The 20 s bench's tile uploads fell 25.3 -> 0.6/s and `scene.render` 196.2 -> 4.0 ms/s.
2. **Re-check WARNING bursts (doc #2 — done).**
   - `plugins/dispatcher.py`: one WARNING per key, at its first re-check (still WARNING so warnings-only boards see the ranking),
     with "(later re-checks and listener detail at DEBUG)". Later delays log the same `describe()` at DEBUG, and `describe()` is
     not built when DEBUG is off. `Realtime.reconsiderSource`, `GraphItem.reconsiderSource`, `valuesource` and `polar/feed`
     log their "stayed put" lines at DEBUG; only an actual move stays WARNING. Re-check timing/behaviour unchanged.
   - `lib/log.py`: the console handler now emits on its own queue listener thread, like the file handler (Rich formatting of a
     burst was on the GUI thread). `drainLog()` stops both listeners; `LEVITY_LOG_SYNC=1` still writes both synchronously.
   - Probe wrapping `MultiSourceContainer._timedCheck` (4 s after boot, home board): 3 s delay 284 calls, total 328.9 ms,
     max 5.4 ms -> total 120.0 ms, max 2.4 ms; 10 s delay total 338.8 ms, max 28.0 ms -> total 54.6 ms, max 2.0 ms; 30 s delay
     total 305.3 ms, max 112.8 ms -> total 89.6 ms, max 2.2 ms. Log lines in the run: 1002 -> 236 (`re-check after` count).
3. **`scanLayers()` bare sweep (doc #3 — done).**
   - `canvas/quickboard.py`: `_scanBare` tests `Panel._canvasPaintEmpty()` first (a blank card's own paint returns before
     drawing), so no probe image is made for it; results are cached per item keyed by (box, `_bareSignature`) for `_BARE_HEAL`
     seconds (60), and the type test runs before `getattr` (10k items). `scanLayers` calls `_scanBare` every `_BARE_RESCAN`
     (60 s, env `LEVITY_QUICK_BARE_RESCAN`) instead of every 3 s; `_isBare` still checks the signature on every changed rect,
     so a changed card is never skipped and the 60 s heal is unchanged. Found set and `_isBare` answers are the same.
   - Probe on the home board: each scan made 6 1/8-scale probe QImages before and 0 after the first; median scan time ~13 ms
     -> ~7 ms, and scans happen once a minute instead of every 3 s. Bench `sync` fell 199.6 -> 189.2 ms/s after this change
     (run all2 vs beam).
4. **scipy at start-up (doc #5 — done).**
   - `lib/utils/data.py` (`savgol_filter`), `Graph.py` (`interp1d`/`CubicSpline`/`UnivariateSpline`/`find_peaks`/`savgol_filter`;
     `golden` is now the constant `_GOLDEN = 1.618033988749895`). The trace after those two still showed 861 ms of scipy:
     the actual first importer at start-up was the retro materials chain, `Displays/retro/materials.py` ->
     `lib/ui/retro/materials/*` (`ndimage`) -> `lib/ui/textlooks/neon.py` (`ndimage`, `scipy.signal.fftconvolve`) and
     `lib/ui/textlooks/__init__.py` (`ndimage`). Those now use a `lazyModule` proxy (first attribute access imports it) and a
     small `fftconvolve` wrapper, so nothing at start-up touches scipy.
   - `-X importtime` of `import LevityDash; from ...PySide import app`: scipy self time **861 ms -> 0 ms** (526 modules -> 0);
     the PySide frontend subtree cumulative **2.74 s -> 1.89 s** (~0.85 s). Bench `boot_s` 26.5 -> 24.6, `full_board_s`
     33.7 -> 31.7 (shared box; treat as load-noisy; importtime is the clean comparison).
   - Regression tests: `tests/test_import_laziness.py` (fresh interpreter, scipy absent after importing the app modules),
     `tests/test_recheck_logging.py`, `tests/ui/test_quick_bare_cache.py` (no repaint of unchanged cards), and two beam tests
     in `tests/ui/test_border_beam.py` (layer pass skip and edge-strip rects). Done: 42 beam tests, `test_retro_materials.py`,
     `test_text_looks.py`, graph render/envelope/label/rank tests, `test_log.py`/`test_log_defaults.py`, dispatcher rank and
     backfill tests, Quick board/tick/pause tests; the `qapp`-fixture Quick tests (`test_quick_bare.py`,
     `test_quick_capture_guard.py`, `test_quick_covered.py`) already fail collection on this machine for a missing `qapp`
     fixture. Not done: doc #4 (value-change refactor), #6 (icons/fonts lazy), #7 (tiles), #9 (bookkeeping), #10 (syncGround),
     #11 (layer rows early return), #12 (boot settle) and sky work.

## Artifacts

- This review. Bench JSON/logs and probe wrappers from the runs are in `/tmp/ps2/` on Orca (not committed):
  `qb17.json` baseline, `qb18.json` beams frozen, `qb23.json` skip-bare off, `qb11.imports`/`qb19.imports`
  importtime traces, `qbv2.log` value-test gaps, `qb1.json.log`/`qb9.json.log` bench logs with GUI stack samples.

## Cloud layer — sky frame / trails / host hand-off (2027-01-02)

Branch `feat/cloud-layer-opt` off `dev` `3563eb80`, worktree `/Users/noblecloud/.worktrees/LevityDash/cloud-layer-opt`.
Survey 2 could not measure the sky (`skyserve` / cloud accumulate). This section measures it on the Orca bench and
implements two low-risk host-side wins. No shader, engine output or look was changed.

### How it was measured

- **Orca** (Apple M2 Pro, 10 cores, macOS 27.4, Metal), `env -u PYTHONPATH`, `.venv` (CPython 3.14.3, PySide6 6.11.1).
  Lev is a 2014 Intel MacBook with an NVIDIA GT 750M; its logged frame (1937 ms, longest GPU piece 341 ms of 9 submits)
  is quoted below where it matters, not re-measured on lev.
- **Engine per piece**: `tools/skyrender/target/release/skyjob` (built here, 1 m 52 s) on the repo's `jobs/*.json`
  scaled to **864 x 540**, which is lev's window (2880 x 1660) x `clouds-scale` 0.3 capped at `cloud-gpu-max` 1280.
  `--reproject` (lev sets `engine-reproject = 4`), `--bake-slices 12`; GPU timestamp queries plus wall clock.
  Job files were `/tmp/skybench/*-864.json` (copies of `tools/skyrender/jobs/*.json` with pixels 864x540; not committed).
- **Service per frame**: `cloud_gpu_probe.py OUT --host service --backends rhi --size 864x540` with
  `LEVITY_SKY_BACKEND=wgpu` and `LEVITY_SKYRENDER_REPROJECT=4`, `LEVITY_SKYRENDER_LOG=1` (real `skyserve`, real
  `SkyServiceClient`, Metal; `--host service` starts a private service).
- **Host hand-off**: `devtools/sky_paint_bench.py --mode driver --size 2880x1660 --clouds-scale 0.3` (real
  `CloudSkyDriver`, stand-in engine so GL/GPU time does not blur the GUI-thread work), and a copy of it with real
  aircraft rows for trails. Microbenchmarks of `QPixmap.fromImage`, `QImage.scaled` and `QPainter` scaling at 2880x1590.
- **Cadence A/B**: a throwaway probe (`/tmp/skybench/cadence_bench.py`) drove the real `CloudSkyDriver` for one simulated
  hour at `clouds-fps` 0.1 (and 1.0), `clouds-drift` 0.01 (and 0.05), with the real Astronomy cadence (sun elevation
  +0.125 deg / 30 s, azimuth +0.02 deg / 5 s), counting `requestSky` calls with `clouds-step` 0 (old) and 0.2 (new).

### Where the cloud frame's work goes

`skyserve` runs the same multi-pass protocol as the Qt host: noise tile (once), light bake (only when
`cloud-light-cache` is on; spread 12 slices/frame, 96 slices per page), frame pass, then per-session GPU composite
(ground + frame over it, lerp into the accumulated sky) and one full RGBA8 readback. Trails are a separate mode-1
picture (strokes in their box, no sky); the cloud engine and the trail picture are both served by the one worker thread.

**Engine frame pass at 864 x 540, steady sky (ms, wall; GPU in brackets):**

| job | light cache | full reset frame | reprojected phase (1/4 px) | readback |
|---|---|---|---|---|
| cumulus (cover 0.66) | off (default) | 189 (165) | 46-60 (37-49) | 3-10 |
| cumulus | on | 64 (53) + noise 14 + light 34 + page2 14 | 25-39 (14-24) | 6-9 |
| storm | on | 88 (82) + light 20 + page2 10 | 28-42 (15-23) | 3-9 |
| clear (all covers 0) | either | 5-12 (0.6-1.2) | - | 3-10 |

- **The cloud march is ~95% of the frame**; the light bake is a few ms/frame while spread, the readback 3-10 ms, and
  the service composite is inside the total below (clear steady total 15-32 ms = frame 6-13 ms + composite/readback).
- **Reprojection is the big lever and is already on for lev** (`engine-reproject = 4`): a phase is ~3.5x cheaper than
  a full reset without the light cache (189 -> 50 ms) and ~2.5x with it (64 -> 30 ms), at 1.35/255 mean difference from a
  full render at the same sky time. Reset frames are the expensive ones: first frame, a size/type/structure change, and
  the weather key changing (sun 2 deg, wind angle 0.5 rad, covers 0.1). A spread-bake swap does *not* bump `atlas_gen`
  and does not reset the history (`sky.rs` `bake_advance` comment matches the code).
- **Service totals** (`cloud_gpu_probe`, 864x540, reproject 4, light cache off): first frame 2381 ms (1359 ms pipelines,
  first-frame compile; not steady state); cumulus first frame 337 ms render + 1.6 ms readback; storm 157 + 9 ms;
  steady clear 21.2 + 9.0 ms; reprojected clear phases 22-32 ms total. **Trails**: first trail picture 451 ms render
  (mode-1 pipeline compile), box 86x12; on lev the steady trail log is 5 ms render + 9 ms readback.
- **A cloud frame at 864x540 is therefore dominated by the reprojected cloud march (~50 ms on Orca's M2 Pro);** on lev
  the logged 1937 ms frame with 9 submits and a 341 ms longest piece is the same march with `engine-chunks`/pieces on
  the GT 750M, and the 2.9 s `request to picture` for the first trails is that sky frame holding the single worker
  thread (trails itself is 5 + 9 ms).

**Host hand-off (GUI thread, 2880x1660 window, cloud picture 864x477, Orca):**

| step | cost |
|---|---|
| `_skyDone` total (copy check, pixmap, device scale, glass offer, invalidate) | 38.8 ms mean (p95 50.7, max 140.7) |
| `sky to device size` (`_scaledSky`: `QImage.scaled` 864x477 -> 2880x1590 + pixmap) | 50 ms logged in the bench; 3.6 ms + 3.6 ms in isolation |
| `offer to glass` (`_compose` at device size: picture scaled + stars + trails) | 63-65 ms logged; matches lev's 65 ms log |
| cloud frame repaint (full window, `paintSky` blit + items) | 83 ms mean in the bench (82.9 ms; includes the 10k-item board) |
| trail head handler `_trailsDone` (557x287) | 0.26 ms mean (0.97 max) on Orca |
| `QPixmap.fromImage` 612x508 | 0.07-0.5 ms on Orca; the lev 397 ms log is not reproducible here (it is wall time under load/contention, not conversion cost) |

The 397 ms `trails to pixmap` on lev is the one host step that does not reproduce on Orca (same image size converts in
<0.5 ms); the host work that does show up is the device-size smooth scale (~50 ms logged) and the glass compose
(~65 ms, every `glass-refresh`), not the trail conversion. Those are once per cloud frame/glass refresh; the frame
count itself is what multiplies them.

### What was changed (host only, look unchanged)

1. **Cloud frames wait for a visible change (`skydriver.py`, `[Sky] clouds-step`, default 0.2 s of sky time).**
   `CloudSkyDriver.renderFrame` now compares the new shader data with the data of the last frame asked for
   (`_cloudFrameStill`). If the window size, ground key, view/flags, types, wisp, wind angle/speed, storm and clear
   window are unchanged (exact), the sun is within 0.25 deg and the three covers within 0.005, and the sky clock moved
   less than `clouds-step` seconds, no request is sent; the next tick asks again. The clock already includes
   `clouds-drift`, so the step is a fixed tiny change of the sky at any drift (0.2 s = 20 s of real time at the default
   0.01). `clouds-step = 0` restores a frame every tick. Tolerances were chosen from measured frame differences:
   +0.25 deg sun = 0.22/255 mean, +0.005 cover = 0.33/255, +0.0005 rad wind = 4.9/255 (so wind is compared exactly).
   At the step itself (0.2 s of sky time) the picture differs from the previous one by **1.70/255 mean** against
   **1.26/255** between two frames one tick apart (0.1 s) — both dominated by the shader's per-frame grain; the extra
   drift is ~0.4/255. Frame count for one simulated hour with live sun creep at `clouds-fps` 0.1 / `clouds-drift` 0.01:
   **360 -> 145 requests (60% fewer; 2.48x)**. At `clouds-fps` 1.0 the same rule gives 3600 -> 178 (20x); at
   `clouds-drift` 0.05 it gives 360 -> 360 (no change: the clock moves 0.5 s per tick, above the step). On lev, 215 fewer
   frames an hour at the logged 1937 ms/frame is up to ~416 s/hour less sky-engine time (the duty cycle of the logged
   frame drops from ~19% to ~8%; steady reprojected frames are cheaper than the logged reset frame, so treat it as the
   upper bound).
2. **Pause cloud and trail frames while the window is off screen (`skydriver.py`).**
   `renderFrame` and `_trailTick` call `_offScreen()`: if the window has been exposed once and is visible but
   `QWindow.isExposed()` is false (fully occluded, minimised, another Space; the same signal `quickboard._watchExposure`
   uses), no request is made and a 500 ms `_soon` check looks for it coming back. The first frame after returning is
   `_fresh` (alpha 1.0), so the old sky is replaced whole instead of fading in over several frames. A window hidden on
   purpose (the Qt Quick board hides this main window) is *not* treated as off screen; anything unclear keeps drawing.
   While hidden this removes all cloud/trail work (0 requests against 145/hour at the new cadence); it does not change
   the visible picture.

### Tests

- `tests/ui/test_sky_driver.py` (headless, no GL): `test_cloud_frames_are_skipped_until_the_sky_clock_moves_enough`
  (first frame whole; 0.1 s skipped; 0.2 s drawn; a cover change drawn at once; `_fresh` always drawn; `clouds-step` 0
  draws every tick) and `test_cloud_and_trail_frames_pause_while_the_window_is_off_screen` (no cloud or trail request
  while off, `_soon` re-checks, first frame back has alpha 1.0). Both pass with `QT_QPA_PLATFORM=offscreen`; the GL
  `driver` tests skip on the offscreen platform as before.
- `tests/ui/test_sky_settings.py` 29 passed, `tests/ui/test_sky_service.py` 6 passed / 18 skipped (no GL here),
  `tests/ui/test_sky_driver.py` 3 passed / 34 skipped (no GL here; the 2 new headless tests pass).
- Frame comparison: `skyjob --reproject` on 864x540 cumulus-cache (baseline vs `--frames 8 --step 0.1`) and the
  parameter-difference table above (sun/cover/wind); no shader or engine output changed.

### Left / considered and rejected

- **Enabling reprojection** is not a new win: lev already sets `engine-reproject = 4` (CLAUDE.md). The remaining
  resets are structural/weather-key changes and the first frame; a spread-bake swap already keeps the history.
- **Lower cloud resolution / quality presets / no light cache**: change the look (clouds-scale, `cloud-quality`,
  light cache) and are user settings; not touched.
- **Trails hand-off off-thread / QImage instead of QPixmap**: measured conversion is <0.5 ms on Orca for a 612x508
  picture and the trail handler is 0.26 ms; the lev 397 ms line looks like wall-clock contention (the frame lands
  right after a 1.9 s sky frame on a busy CPU), not the conversion itself. Worth re-checking on lev with the sky
  engine paused if it recurs.
- **Prioritising trails ahead of an in-flight sky frame** in `skyserve` (one worker thread): would cut the 2.9 s
  request-to-picture, but the trail picture hides behind the cloud atlas and needs the session engine; a second engine
  would duplicate atlas/light state. Not low-risk.
- **Clear-sky shortcut** (all covers 0 for consecutive frames returning the ground without a march/composite/readback):
  exact, but needs the accumulation convergence tracked per session; clear frames already cost only 5-12 ms of frame
  pass and ~15-30 ms total, and the accumulation fade must still run when the sky clears from cloudy. Left for a
  follow-up if clear-day duty shows up in the lev logs.
- **The Canvas Painter widget path (`CloudSky`)** still draws every tick; the skip/pause are in the widget-free driver
  (`cloud-gpu-host = service/thread`) that lev's logs and `skydriver.py` come from.
