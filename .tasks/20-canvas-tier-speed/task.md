---
status: TODO
priority: high
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-07T02:35:00Z"
updated: "2026-12-07T02:35:00Z"
---

# Make the Canvas tier faster than QPainter, and prove it

Canvas is the reason to be on Qt 6.12 (it left technical preview there). It is not faster yet, and until
tonight there was no instrument that could say so.

## Measured 2026-12-07, Orca (M2 Pro), windowed, the display's own `home.levity` seeded

| what | number |
|---|---|
| QPainter, 6.12.1, paint cost | 4.1 ms mean per frame (`LEVITY_FRAME_LOG`) |
| Canvas, 6.12.1, Python record cost | 14.6 ms median per frame, ~11 frames/s (`LEVITY_CANVAS_LOG`) |
| Canvas, worst single record | 1161 ms on a full repaint (a visible stall) |
| `canvas_dashboard.py` on `atmos`, 6.12.1 | Qt 5.3 ms vs canvas record 19.4 ms, mean image diff 28.7/255 |
| Canvas on 6.11.1 | broken: 10,842 `QCanvasPath.addPath(QPainterPath, int, transform)` errors in 2 min |
| `tests/ui/test_canvas_renderer.py` | 16 passed on 6.12.1, 2 fail on 6.11.1 (pies/chords, conical gradient) |

The canvas record is the Python scene walk only; the GPU raster is separate. So today's canvas spends ~3.5x
QPainter's whole frame budget before the GPU draws anything, and a full repaint (new size, transform change)
costs over a second.

## Do

1. **Find what a full repaint spends its second on.** `LEVITY_CANVAS_LOG` now reports `full`, `area` and
   `items` per second (commit 02084881). Record once with `LEVITY_GLASS_DEBUG=1` and `cProfile` around
   `prePaint`; the suspects are the glass/effect rebuilds inside the walk and the sky's own frames.
2. **Cut the per-frame record.** The path-conversion cache (`CanvasPainterShim.cache`) already exists; measure
   its hit rate per board. Items that only move (`ItemIgnoresTransformChanges`, translated cards) should not
   re-record at all.
3. **Only then compare fps under a gesture**, not an idle board: a band step or a drag, both tiers, same board,
   `paint_ms` against `record_ms`.
4. Keep 6.11.1 out of the canvas story: it errors (`addPath`) and its two failing tests say the tier is 6.12+.

## Verification

- `LEVITY_CANVAS_LOG=/tmp/canvas.jsonl LEVITY_RENDERER=canvas <venv>/bin/python -m LevityDash`
- `QT_QPA_PLATFORM=cocoa <venv>/bin/python src/LevityDash/devtools/canvas_dashboard.py OUT BOARD --scenario hot-clear-day --size 1400x800`
- `tests/ui/test_canvas_renderer.py` green on 6.12.1.

## Notes

- Canvas draws correctly on 6.12.1: the seeded `home.levity` renders whole (screenshot, 446 KB).
- The 6.12 upgrade is still justified for this tier alone, because 6.11.1 cannot run it.

## What is still CPU in canvas mode (audit, 2026-12-07)

Read from the code, not measured per item. Each row is a per-frame CPU cost that survives `renderer = canvas`.

| still CPU | where | move it? |
|---|---|---|
| Graph series images: line, area and glow baked into a `QImage` on a worker, converted to `QPixmap`, blitted | `Modules/Displays/Graph.py:1971 _render_paint`, `:1993 _render_finish` | The big one. Wants a retained canvas path and a glow that is not a raster blur; today the glow forces the whole bake. |
| Item effects: any `QGraphicsEffect` that is not a plain drop shadow renders its subtree with real `QPainter` into a QImage | `canvas/effects.py:175`, counted at `canvas/shim.py:1062` | Partly. Opacity and box shadows are GPU already (`shim.py:938`); blurs and progressive blur are CPU by design. |
| Frost glass faces: numpy `glass.py` per card, queued on the `glass-faces` thread | `Modules/Panel.py:146` (`_GlassFaces._run`) | Liquid glass has a fragment shader (`shaders/glass.frag`); frost does not. A shader version is real work with a template to copy. |
| Value-change effects (goo, blur, wipe): QImage passes | `valuechange.py` around `:1200` | No. Image algorithms with no Canvas Painter equivalent. |
| Pixmap uploads: every icon and cached picture becomes a texture | `Report.imagesUploaded` | Not removable; countable. |

Already on the GPU in canvas mode: the cloud/contrail/star sky layer (fragment shader), liquid glass, text (as
paths), and the ordinary fills, strokes and gradients the shim records.

### Canvas Painter limits that decide what can move

All three are reported as lossy by the shim today, and each one blocks a specific conversion:

- **No clip paths**: `setClipPath` becomes a clip to the bounding rect (`canvas/shim.py:294`).
- **Gradients are cut to 16 stops** (`shim.py:337`; the `atmos` board reports `33 stops cut to 16`, 1 per frame).
- **`CompositionMode_Plus` is missing** (`shim.py:216`) — the star field uses it (`shim.py:976`, `stars added with
  SourceOver (no Plus)`).

## Instrument already in place

`LEVITY_CANVAS_LOG=<path>` (landed on `dev`, commit `02084881`) appends one JSON line a second:

```json
{"time": "…", "seconds": 1.52, "frames": 11, "record_ms": {"mean": 30.43, "max": 55.28}, "full": 0, "area": 1029900.6, "items": 326.0}
```

The shim's `Report` already counts `imagesUploaded`, `pathCacheHits`, `pathsConverted`, `convertSeconds` and
the lossy cases; they are not in that line yet. Wiring them in is the first cheap step: it separates "the Python
walk costs 25–30 ms" from "the CPU images inside it cost most of that".

## For Claude

- The tier is 6.12+: `tests/ui/test_canvas_renderer.py` is 16 passed on 6.12.1 and 2 failed on 6.11.1 (pies and
  chords, conical gradient), and 6.11.1 throws `QCanvasPath.addPath(QPainterPath, int, transform)` signature
  errors in the thousands. Do not chase 6.11 support for canvas.
- Canvas draws a whole board correctly on 6.12.1 (`home.levity` seeded, screenshot verified), so rendering
  correctness is not what is missing; cost is.
- Numbers to beat, same board, same machine (Orca, M2 Pro): QPainter paint 4.1 ms mean per frame; canvas record
  14.6 ms median overall, 25–30 ms on a ~1 M px partial region touching ~300 items, and 1161 ms on one full
  repaint.
- Suggested order: (1) put the `Report` counters in the log line; (2) find what the 1161 ms full repaint spends
  its time on (profile `prePaint` once, effects rebuild is the suspect); (3) the graph bake, because it is both
  the largest remaining CPU raster and the most repeated content on the wall.
