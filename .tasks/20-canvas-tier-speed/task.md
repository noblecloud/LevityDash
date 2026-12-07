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
