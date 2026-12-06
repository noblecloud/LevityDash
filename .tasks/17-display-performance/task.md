---
status: DONE
priority: high
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-06T13:15:00Z"
updated: "2026-12-06T15:37:54Z"
---

# Display performance: fix plan for Blask (2026-12-06)

Goal: the wall display (MacBookPro11,3, i7-4850HQ, Retina 2880x1800, macOS 15) runs the home board smoothly. Before this
plan: home process 93-135% CPU, 4-10 fps, 70-195 ms per paint for ~12% of the window, GUI lag p95 250-530 ms.

Work on a branch off `dev`, merge into `dev` yourself (no PRs). Never change the default look; anything visual is opt-in.

## 0. What the profile said (read this first)

Profile files: `~/Code/session-copies/perf/display-1206/` on Neal's Mac (levity-sample.txt, .folded, levity-frames.jsonl,
levity-native.txt).

- The Python sampler showed "Panel.boundingRect 43%". **That is an artefact**: the GUI thread holds the GIL through long
  native paints, and the sampler only gets in at the next Python callback (boundingRect). Do not optimise boundingRect.
- The macOS `sample` is the truth: ~88% of each viewport paint was `QGraphicsPathItem::paint` -> `QPaintEngineEx::stroke`
  / `fill` -> `QRasterPaintEngine`, i.e. **Qt raster drawing Text glyph outlines**. `font-axes: {corner}` makes it worse:
  it strokes every glyph with a wide round-join pen (`QStroker`, `QBezier::addToPolygon` in the stack).
- The rest: event loop, data-update work (Text.updateTransform ~6%, wire marshal ~5%, SizeGroup.apply 3%, goo rebuild
  2%, glass distance transform 1%).

## 1. Already on dev (deploy these first, then measure)

| commit | what |
|---|---|
| 113b77aa | Text items use `DeviceCoordinateCache` (`cacheItem`): a repaint caused by something else is a blit. Container at dpr 2: full repaint 80 -> 37 ms |
| 0b13a9d6 | Ring beam (md/sm): inset shadow cached, stroke/bloom filled only in a 4 px edge band: frame ~2x cheaper |
| ebd63651, 36699178 | Radar: sweep is its own small layer (whole-radar redraw 15x/s -> slice), popover cached, basemap per disc size (stopped endless re-render), beams pause while the popover is open |
| 4d0b150e, 58a7e8b8 | GPU glass shader matches the CPU face; `[Sky] gpu-glass = true` skips the CPU face builds |
| 6629bb73 | `LEVITY_SAMPLE_DELAY` (sampler skips the 45 s load) |

Rollback switch for the caches: `LEVITY_ITEM_CACHE=0` (or `[QtOptions] itemCache = false`).

## 2. Measure (same command every time, so runs compare)

Stop LevityDash-run (Ctrl+C in its iTerm tab), then from the repo folder:

```
(sleep 90; sample $(pgrep -f -- '-m LevityDash$' | head -1) 30 -file /tmp/levity-native.txt >/dev/null 2>&1) & LEVITY_SAMPLE=/tmp/levity-sample LEVITY_SAMPLE_SECONDS=90 LEVITY_FRAME_LOG=/tmp/levity-frames.jsonl .venv/bin/LevityDash-run
```

Leave it 2.5 min untouched. Record: process CPU (`top -l 2 -pid <pid> -stats cpu`), frames.jsonl `fps`, `paint_ms` mean/p95,
`painted_share`, `lag_ms` p95. In levity-native.txt read the main thread tree under `QGraphicsView::paintEvent`, not the
Python sample's top line. Write the numbers into `.tasks/` with the commit you measured.

Pass bar: paint_ms mean < 25 ms, lag p95 < 50 ms, CPU < 50% idle (no popover, aircraft present).

## 3. Next fixes, in order (do one, measure, then the next)

1. **Find what repaints when nothing changes.** The display paints 4-10 times a second with only ~12% of the window
   dirty. Hook `QGraphicsScene.changed` (or wrap `QGraphicsItem.update`) for 30 s and count dirty rects by item class and
   caller. Expected suspects: the clock's minute-progress arc (`DateTime.MinuteProgress`), goo/milk clock frames,
   change-animations, beam ticks, `CloudSky._checkGlass` (glass card rect polling), stars/sky backdrop. Each source
   should repaint only its own rect and no faster than it visibly changes. Throttle anything under ~1 px of change per
   tick.
2. **`font-axes: {corner}` once, not per paint.** Even with the cache, a changed value re-strokes the glyphs. Bake the
   rounded outline into the path when the text changes (`QPainterPathStroker` round-join outline united with the
   glyphs, or keep the stroke as a second cached path) and drop the pen. Keep it optional: the current pen method
   exists because path booleans were unreliable on some fonts, so fall back to the pen when `united()` gives an empty
   or broken path. Check the five `corner:` uses on the home board look identical (render before/after, full colour).
3. **Antialiasing samples.** `[QtOptions] antialiasingSamples = 8` only matters for a GL viewport; the display uses
   `openGL = false`. Confirm it is unused on the raster path and set it to 0 if so (no visual change expected).
4. **Hidden handle items.** The scene holds ~10,700 items, ~720 visible; most are Resize/Margin handles created for
   every panel. Create them lazily on first edit-mode focus. Cuts scene-index and update bookkeeping.
5. **Data-update work on the GUI thread** (Text.updateTransform 6%, wire apply_container_update 5%, SizeGroup.apply 3%):
   coalesce updates that arrive in the same 100 ms into one layout pass.
6. **Border beam to the GPU.** Remaining beam cost is CPU raster masks/blurs at up to 30 fps. The long-term fix is the
   Canvas Painter port thread (custom brush shader); do not duplicate that here. Short term, cap the beam at 20 fps on
   this display if it still shows in the native stacks.

## 4. Rules

- One change per commit, with the before/after numbers in the message.
- Never quantize shared PNG renders (full colour only).
- Don't edit glass (`lib/ui/glass.py`, `glass.frag`, `cloudsky.py`) or the Canvas Painter port files without telling
  the glass/port threads; if `glass.py`'s face changes, mirror it in `glass.frag` and check with
  `devtools/glass_gpu_compare.py --smooth` (target mean < 1/255).
