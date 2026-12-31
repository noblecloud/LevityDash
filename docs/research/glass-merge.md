# How macOS merges glass panes, and the merge in our GPU glass

Research notes, December 2026, on macOS 27.4 (Apple silicon). The measurements come from a small Swift probe app of
our own (`mergetool`): N `NSGlassEffectView`s inside a non-activating, borderless `NSGlassEffectContainerView`
window over `glass_checker`'s grid, rendered by the system and captured with `screencapture -l` of our own window.
Silhouettes were fitted against our own smooth-union model; pass-level counts come from Metal System Trace on the
same process (`xctrace`, Xcode 27.3). No Apple framework was decompiled, disassembled or copied, and no Apple shader
code or asset was inspected. Everything below is black-box observation, in our own words.

## Short version

- `spacing` is an **axis-aligned proximity window**, not a distance: two panes are linked while their axis gaps are
  under `spacing` along *both* x and y (a Chebyshev test). A visible bridge needs a gap under about `spacing / 2`.
- The merged outline is a **polynomial smooth-min (`smin`) of the members' rounded-rect SDFs**. Exponential
  smooth-min and a blurred-coverage metaball fit clearly worse. A lone pane is a plain circular rounded rect.
- The fitted smoothing width grows as the panes separate: `k ≈ min(M, M² / (2 (M − g)))` for spacing `M` and gap
  `g`; `k` runs from `M/2` at contact to `M` at the bridge threshold `g = M/2`, then stays capped, and the field is
  a plain union by `g = M`. One formula fits the spacing 100/150/60/80 sweeps to a few pixels.
- Only **similar styles** merge: `regular` + `clear` do not, while tint and corner radius differences do. Grouping
  is connected components; a chain A-B near, B-C far gives one blob plus a singleton.
- The rim and the refracted backdrop run **continuously across the neck**: one field, one backdrop for the blob.
  Near the threshold the neck thins to a narrow column and then disappears abruptly (gap 50 to 55 at spacing 100).
- Metal System Trace: the probe app submits **no Metal work at all**. WindowServer composites the glass from
  CoreAnimation backdrop layers; blur dispatch counts did not grow measurably with pane count in single runs, and
  alternating `regular`/`clear` styles cost about 2.3× same-style.

## What we measured

### Probe

`mergetool` takes a config per line on stdin and keeps one background window: `--panes`, `--sizes`, `--radii`,
`--styles`, `--tints`, `--pos`, `--gap`, `--spacing`, `--layout`, `--animate slide --seconds`. The batch driver,
silhouette fitter and analysis scripts live beside it; the raw results are `bg_matrix.json`, `bg_extra.json`,
`bg_spacing.json`, `fit_families.json`, `necks_gap.json` and `perf_apple.json` in the probe workspace.

The silhouette mask is `|capture − no-pane capture| > 0.06` on the 2× window image with light morphology. A single
260×200 pt pane measures ~260×200 with its mask ~0.5–1 px proud of the geometric edge. The fitter builds the SDF
union of the known rects on the same 2× grid and finds the `k` that maximises IoU.

Unmarked numbers are from the **background/inactive** probe window; the key window draws a slightly different
outline (finding 5), so do not mix the two sets.

### Finding 1: merge bound and grouping

Spacing sweep at fixed edge gap 40 pt (two 260×200 panes, r = 40; baseline silhouette area 101 611 px²):

| spacing | 0–40 | 50 | 60 | 70 | 80 | 100 |
|---|---|---|---|---|---|---|
| silhouette area | 101 611 | 101 719 (+107) | 102 278 (+667) | 103 513 (+1 901) | 106 283 (bridge) | 107 670 (bridge) |

Gap sweep at spacing 100 and 150 (visible bridge or not):

- spacing 100: bridged at gaps 0–50; **not** bridged at 55, 60, 70, 80, 90. The 1 px bridge at 50 is gone at 55.
- spacing 150: bridged at 20, 40, 60; not at 80 (threshold between 60 and 80, expected 75 = M/2).
- spacing 60: bridged at 0, 10, 20, 30; not at 40 (threshold 30 = M/2).
- spacing 80: bridged at 0–40 (40 = M/2 marginal).

So the influence window is `gap < spacing` (a few pixels of bulge at most) and a visible bridge needs
`gap < spacing / 2`.

The window is **per axis**, not Euclidean. Two panes whose rounded corners are far apart:

| axis gaps (dx, dy) | rect Euclidean gap | rounded-SDF gap | effect at spacing 100 |
|---|---|---|---|
| 20, 10 | 22.4 | ≈54 | bulge, no bridge (`k` fit 96) |
| 70, 70 | 99 | ≈132 | bulge, no bridge (`k` fit 144) |
| 90, 90 | 127 | ≈160 | **still bulge**, no bridge (`k` fit 176) |
| 0, 90 | 90 | 90 | bulge (`k` fit 100) |
| 0, 110 | 110 | 110 | none (`k` fit 0) |

`(90, 90)` has Euclidean rect distance 127 > 100 yet still shows a merged field, while `(0, 110)` does not: merging
is gated by **both** axis gaps under `spacing`.

Grouping and the "similar" condition:

- 3 panes, A-B gap 20, B-C gap 120, spacing 100 → one blob over A+B, C separate.
- 3 panes, gaps 60 and 60, spacing 100 → three lobes close together, within the proximity window but no pair
  bridges (60 > 50); each gets the unbridged bulge.
- Style `regular` + `clear` at gap 40, spacing 100 → **no merge at all** (two separate silhouettes, no bulge).
- Tint mismatch (red 0.4 vs blue 0.4) → merges (single connected run).
- Corner radius mismatch (40 vs 10) merges.
- Size mismatch (260×120 vs 120×200, gap 40, spacing 100) merges; fitted `k` 80 vs 82 for equal sizes.

### Finding 2: smooth-min family and `k`

A single pane (260×200, radius 40) fits a plain rounded rect with circular corners at IoU 0.9965; a squircle
variant fits worse. The pane is a plain rounded rect and the corner radius is exact.

Pair silhouettes fitted with families (`fit_families.json`):

- **polynomial smin** `h = clamp(0.5 + 0.5 (b − a) / k); mix(b, a, h) − k h (1 − h)`: IoU **0.994–0.997** for gap
  0–40 at spacing 100 (0.981 at the marginal gap 50); 0.994–0.996 for spacing 60/80.
- **exponential smin** `−k log(e^{−a/k} + e^{−b/k})`: IoU 0.985 at best (gap 40, spacing 100), and it bulges the
  entire outline, predicting a bigger bounding box than the captures show.
- **blurred-coverage metaball** (Gaussian blur of the union mask, threshold): IoU 0.85–0.94. Rejected.

Fitted polynomial `k` (pt) versus gap, background-window captures:

| spacing | gap 0 | 5 | 10 | 15 | 20 | 25 | 30 | 35 | 40 | 45 | 50 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 100 | 54 | 56 | 60 | 62 | 66 | 70 | 74 | 76 | 82 | 90 | 100 |
| 60 | 36 | | 42 | | 46 | | 60 | | none | | |
| 80 | 46 | | 52 | | 56 | | 64 | | 80 | | |
| 150 | | | | | 88 | | | | 102 | | 122 (g 60) |

`k ≈ min(M, M² / (2 (M − g)))` reproduces these within a few pixels (spacing 100: 50, 52.6, 55.6, 58.8, 62.5,
66.7, 71.4, 76.9, 83.3, 90.9, 100; spacing 150: 86.5, 102.3, 125; spacing 80: 40, 45.7, 53.3, 64, 80). At `g = M/2`
it reaches `k = M = 2g`, the polynomial bridging limit; for `g > M/2` the cap keeps `k < 2g`, no bridge, and the
remaining bulge fades to nothing by `g = M` because `|a − b| ≥ k` there.

Caveats: a 15–20 % increase of fitted `k` when the second pane is offset diagonally (rect gaps x = 40 with y offset
20 → 84, offset 60 → 92), and diagonal corner fits (96, 144, 176 for SDF gaps 54, 132, 160) are not all captured
by the single `k(M, g)` formula. Treat it as an accurate axis-aligned fit, approximate off-axis. Radius has no
effect on `k`: radius 20 and radius 60 both fit `k = 82` at gap 40, spacing 100.

### Finding 3: what the trace shows — no measurable pane scaling; mixed styles cost ~2× (also the "similar" rule)

The public header says the container "merges descendants together if the views are sufficiently similar and within
the proximity specified in `spacing`" and "processes similar glass effect views as a batch to improve performance".
The style-mismatch result above is the observable form of "sufficiently similar".

Metal System Trace on the probe (3 s slide, 5 panes 180×130, spacing 100, background window):

- **The app does no Metal work.** `mergetool` has zero Metal command buffers and encoders. WindowServer (pid 673)
  composites the desktop in one command buffer per frame (164–177 frames over 3 s, ~57 fps), reading our
  2360×1640 window surface with one `coreanimation.offscreen-encoder` or `coreanimation.assembly-encoder` per
  frame (about 0.1 ms GPU each). Nothing in WindowServer writes that surface with Metal; the app's own content
  is CoreGraphics.
- **Backdrop blur is compute on display-sized surfaces** (for the surfaces the trace can see): WindowServer has
  `coreanimation.ImageCaptureBackdrop` / `ImageFilterBackdrop` layer objects and pairs of compute encoders
  `coreanimation.compute-downsample-blur-cdm-copy` / `…-no-base-mip` (294 + 292 encoder objects in a 4.25 s
  trace). Every tracked IOSurface they access is display-sized (421 accesses on 6016×3384, 1 on 5120×2880).
  Cropped or memoryless render targets are invisible to `metal-io-surface-access`, so this does not establish
  where the capture is cropped from or rule out a smaller capture surface.
- **Blur dispatches did not grow measurably with pane count in single runs.** Counting blur-copy compute encoders
  in frames where our window was composited: sweep (spacing 0) 1 pane 3.5/frame (172 frames), 2 panes 1.6/frame
  (87), 5 panes 2.7/frame (170), 10 panes 3.6/frame (161). Slide: 5 panes spacing 0 4.5/frame, spacing 100
  3.8/frame, spacing 300 3.5/frame; 10 panes spacing 0 3.3/frame, spacing 100 3.1/frame. Labels are system-wide
  per frame (Dock and menu-bar glass included), there is no 0-pane or hidden-window control and no repeats, so
  absolute counts cannot show whether our panes add blur work; they only rule out a 5–10× growth.
- **Mixed styles cost ~2.3×.** 10 panes alternating `regular`/`clear` at spacing 100 gave 7.1 blur
  dispatches/frame (1222 in 172 frames) vs 3.1/frame for same-style 10 panes. Whether that batching is per style
  group or per contiguous style run has not been tested.
- A static 10-pane window was recomposited only 62 times in 4.7 s and the blur work appeared only in those frames
  (3.6/frame): the work follows redraws, not display vsyncs.

These single-run counts are consistent with backdrop work shared across panes rather than one capture per pane,
but that is not proven without a 0-pane baseline, repeats and a grouped-vs-alternating pair; the solid measurement
is the mixed-style ~2.3× cost. Merging (`spacing`) shows no measurable change (within noise). This does **not**
count shape draws per group: all encoders of a frame share one command buffer and labels do not expose per-window
draw counts. One quad per merged blob remains our design (a continuous field has one outline), not a measured
Apple pass count.

### Finding 4: SDF caching

Metal System Trace shows the same backdrop/filter layer objects and blur encoders recurring every frame, and no
texture that looks like a baked SDF among the tracked IOSurfaces; but memoryless render targets and private
CoreAnimation textures are invisible to the trace, so this is not proof either way. What the silhouettes show:
the merge is a pure function of the current layout (the shape at a given gap is identical across runs, with no
hysteresis between repeated captures), and every capture is stable ~0.5 s after a configuration change. Whether
Apple bakes the group's distance field to a texture per layout change or evaluates it per frame is still unknown.
For us the analytic field is cheap at dashboard card counts (≤ 10 panes); a baked field is the obvious next step
if refraction needs many more members.

### Finding 5: stability while morphing

- As panes separate at spacing 100 the neck thins: the top of the neck (lowest point of the valley at the gap
  centre line, panes at y 310–510) moves from y = 340.2 at gap 40 to 348.8 at gap 45 and 361.8 at gap 50; the
  bridge is gone at 55. At gap 50 it is only a narrow column near the middle of the facing edges (96 pt tall,
  apex 361.5 to bottom 457, vs the full 200 pt pane). The bevel/rim is continuous around the neck in every
  capture: the dark rim hairline and bright bevel follow the merged contour with no seam or doubled rim, and the
  refracted backdrop bends continuously across the neck (no straight seam line between the panes). That is what
  a single SDF gradient gives for free.
- **The key window state changes the outline.** The same config (gap 40, spacing 100) in an active/key titled
  window fits `k = 80.6` with neck apex y = 345.5 and silhouette area 107 252 px²; in the background window apex
  is 340.2 and area 107 670 px² (~0.4 % more area, ~5 px taller neck). Not investigated further; keep the window
  state fixed when comparing runs.

### Finding 6: backdrop cost

At the sizes tested (180×130 panes, 1/2/5/10 panes, slide animation at 60 Hz) the probe's `CADisplayLink`
stayed at 57–60 fps for every configuration and spacing (0, 100, 300) and for mixed styles. WindowServer CPU was
1.21–1.54 s per 2.3 s window both idle and animating (idle baseline 1.51 s per 2.5 s), and machine-wide GPU
utilisation was 66–83 % against a 74 % idle baseline from other apps on a 5 K display; the compositor never showed
a frame-rate cost above the machine's baseline. The app process contributes no Metal commands (finding 3) and
single-run blur dispatches did not grow with pane count while mixed styles cost ~2.3×. The merged silhouette being
a single continuous refraction (no doubled image or seam in the neck) is consistent with one backdrop per blob;
our prototype takes that route (one copy + mip chain per group). Summed WindowServer GPU channel time varied
0.7–2.4 s across 3.5–4.7 s traces with other desktop activity and is not a usable absolute cost.

## What we could not measure

- **Per-window draw counts and shader inspection**: Metal System Trace gives system-level encoder labels and
  surfaces, not a per-window frame-debugger view; all encoders in a frame share one command buffer. No Apple
  shader code, disassembly or assets were inspected.
- **In-process capture**: `CGWindowListCreateImage` is unavailable in the macOS 27 SDK; `NSView.cacheDisplay`
  does not include the system-rendered glass. `screencapture -l <windowNumber>` of our own window works and is
  what all silhouette analysis uses. A partially off-screen window captures wrong.
- **`MTLCaptureManager` / GPU frame debugger** was not usable on the compositor path: WindowServer renders the
  glass, not our process's Metal queue (the probe has zero command buffers).
- **Why the key window's silhouette differs** (finding 5) is not diagnosed; one candidate is shading (inactive
  glass has a dimmer rim, which a low mask threshold picks up as a slightly larger outline) rather than geometry.

## Merge design for our shader (implemented in `src/LevityDash/devtools/glass_gpu.py`)

`GpuGround.merge` (default `False`) and `GpuGround.mergeDistance` (default `80.0`, logical px, scaled by the device
pixel ratio). In the playground: checkbox **merge nearby panes** and slider **merge distance** (0–160 px), or
`--merge [--merge-distance N]` on the command line. Off is the default and the per-card path is unchanged.

- **Grouping (CPU, `planOps` / `mergeLinks`)**: only consecutive liquid GPU cards with the same whole style
  (`Glass.key()`: tint, lens, bevel, edge and the rest) group; a frost card, CPU card or differently-styled card
  breaks the run, keeping z-order safe. Two rects are linked when `dx < M` and `dy < M` (both axis gaps, Chebyshev)
  for the distance in device px. Connected components (union-find) are the groups. Radius and squircle may differ
  between members. Joining has hysteresis: a pair linked last frame stays linked while both axis gaps are under
  `1.05 M` (`MERGE_LEAVE`), with its `k` held at `M`; past that it leaves and must come back under `M` to join.
  A group larger than 8 is chunked in stacking order with a `RuntimeWarning` (chunks may show a seam).
- **Kernel (`mergeK`, `mergePairs`)**: for each linked pair with `g = max(dx, dy)`,
  `k = min(M, M² / (2·(M − g)))` (0 at or beyond `M`). The shader evaluates `min_{i<j} smin(d_i, d_j, k_ij)` with a
  per-pair 8×8 kernel matrix (`uK[64]`), order-independent, matches the pair fits, and never dips more than
  `k_max/4` below the nearest member, so the scissor margin is `ceil(k_max/4) + 4` device px. A bridge exists for
  `g < M/2`, matching the measured threshold; `k` is capped at `M` through `M/2..M`, where the field stays a plain
  union by `M`.
- **One pass per group (`_group`, `GLASS_GROUP`)**: the group's union bbox is scissored and the scene so far is
  copied to the mipmapped copy texture **once per group** (the per-card path copies once per card). One full-screen
  quad evaluates the pairwise smooth-min over up to eight member rounded-rect SDFs (uniform `uRects[8]`,
  `uRadii[8]`, `uK[64]`, `uCount`, `uShort`, `uSquircle`). Silhouette, bevel field, gradient, corner damping
  (`into`) and rim normal all read the merged field; the Snell table, lens, tint and rims come from the group's
  first member (styles are identical). Each member's own short side sets its bevel depth, blended by the field
  weights, so a large pane keeps its bevel when a small pane joins it; blur, rim and edge-bleed sizes use the
  smallest member's short side. The per-pixel centre/size used for zoom, dispersion and the key light is a
  soft-min over members with sharp weights (`tau = 0.05 · shortSide`), so away from a neck each pane keeps its
  own centre and a barely-linked pair (gap near `M`) looks like merge-off except at the contact (the weights are
  narrower than Borosilicate's 0.3·short side, which visibly changed the facing rims at gap 0.99·M).
- **Limits**: 8 members per pass (larger groups chunk in stacking order and warn); frost cards and CPU faces never
  merge; a group's lens/tint/Snell come from its first member; blur/rim/edge-bleed sizes take the smallest member's
  short side; rim shine uses the merged field normal rather than the single-card corner normal (the rim corners of
  a squircle card differ slightly from a lone card); no baked SDF cache; the per-member squircle-normalisation
  branch runs for the whole group when any member is squircle. With panes *touching* (gap 0) the smooth-min field
  is shallow along the contact line, so a faint bevel band can remain across the middle of the union; at any
  positive gap the neck is a real thin column and reads as one continuous surface. Dragging a card updates the
  group every frame (pure CPU grouping); the `1.05 M` leave band stops flicker at the threshold.

The prototype render sweep (two 260×200 liquid cards, M = 80, gap 0..90, `--shot`) confirms the measured behaviour:
a broad neck at gap 0–20, a thin neck at 30–39, a point contact at 40 (= M/2), no bridge from 41 on, and the output
at gap 80 is byte-identical to merge-off in the canvas. The `1.05 M` leave band keeps a pair joined from 80 to 84
once linked; fresh at 84 it is not linked.

## Frame times: ours vs Apple's (macOS, Apple silicon, 2026-12-31)

**Ours** (`bench_ours.py` in the probe workspace, pointed at this worktree's `glass_gpu`: 1180×820 playground
window, 180×130 panes in a 5-column grid, gap 20, merge distance 80 px, 60 timed `grabFramebuffer` calls after
warm-up, best median of 3 trials; `grabFramebuffer` forces a synchronised readback, so it is an upper bound on
frame cost; `paint` is `paintGL`'s wall time, i.e. CPU submit time, not GPU time):

| panes | merge off: grab median / paint | merge on: grab median / paint |
|---|---|---|
| 1 | 7.35 ms / 0.46 ms | 6.56 ms / 0.41 ms (singleton path) |
| 2 | 6.93 ms / 0.52 ms | 6.75 ms / 0.43 ms |
| 5 | 8.67 ms / 0.88 ms | 9.20 ms / 0.46 ms |
| 10 | 12.51 ms / 1.70 ms | 15.76 ms / 0.67 ms (chunked 8 + 2, warning) |

One backdrop copy + mip chain + one pass per group instead of one per card cuts CPU submit time at 2–10 panes
(0.88 → 0.46 ms at 5, 1.70 → 0.67 ms at 10). The grab medians are readback-dominated and noisy (at 5 and 10 the
merged runs are within ~1–3 ms of unmerged, and the 10-pane grid exceeds the 8-member limit so it takes two group
passes); the CPU submit is the clear win. Earlier measurements on the same probe with the bigger Borosilicate
shader showed 16.02 → 8.43 ms grab at 5 and 16.39 → 13.00 ms at 10.

**Apple** (`perf_apple.py`, same pane size and grid, `NSGlassEffectContainerView`, slide animation at 60 Hz):
`CADisplayLink` 57.3–60.1 fps for 1, 2, 5 and 10 panes at spacing 0/100/300 and with mixed `regular/clear` styles;
WindowServer CPU 1.21–1.54 s per ~2.3 s window (idle baseline 1.51 s per 2.5 s); machine-wide GPU utilisation
66–83 % against a 74 % idle baseline. In short: at these sizes Apple sustains display cadence with cost under this
machine's noise floor. The two sides are not like-for-like: ours is CPU submit time plus a readback-inclusive
grab, while Apple's is WindowServer's full composite; a GPU-vs-GPU comparison would need GL timer queries on our
side.

## Related

Borosilicate's `docs/glass-merge.md` is the full probe write-up, and its `src/borosilicate/gpu.py` (OpenGL) and
`rhi.py` tiers implement the same merge with shadows, capture scaling and retained group captures.
