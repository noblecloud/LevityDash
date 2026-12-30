## Resume point — 2026-12-30T11:40:00Z

Branch `feat/canvas-why` (off dev `64445134`). Steady Canvas record work landed: `ItemPictureCache` for `cacheItem` (`cacheMode`) items, shim state/transform/brush/clip caching, Panel/native no-op fast paths, `NoIndex` item-index method in canvas mode, StarLayer pixmap fast key, and diagnostics (`LEVITY_CANVAS_CPU=1`, `LEVITY_CANVAS_TIMERS=1`, `LEVITY_CANVAS_PROFILE_AFTER=<s>`, `item_cache_built/hits`, `query_items`).

Measured (Orca, seed home board sha 07c1998f, live-week, 907x567, 6.12.1, box loaded by other agents so CPU-clock used): calm CPU record 4.74 ms/frame (57.8 items/frame, 34.6k px); baseline cProfile attribution and after timers in `log.md` 2026-12-30T11:40Z. Final no-timer wall run 7.61 ms/frame vs baseline 9.37 ms/frame at the same activity mix. `tests/ui/test_canvas_renderer.py` 18 passed; canvas_dashboard mean diff 46.7 -> 46.1/255 on the same command.

Remaining: effect picture builds (`Border[]/clip` ~25/s, progressiveblur owned by feat/off-qpainter-slice1), `scene.items` linear scan ~0.7-1.0 ms/frame, ~1.0 ms/frame of non-cacheMode label/panel paints, and ~1.1 ms/frame walk state/clip/xform. Do not cache `QCanvasGradient` objects.
