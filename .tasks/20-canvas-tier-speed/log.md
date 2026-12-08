## 2026-12-07T02:35:00Z noblecloud
created. Numbers from the display-config repro on Orca; instrument LEVITY_CANVAS_LOG landed on dev (02084881).

## 2026-12-07T03:30:00Z claude
- `LEVITY_CANVAS_LOG` lines now carry per-second deltas of the shim `Report` and effect cache: `paths_converted`, `path_cache_hits`, `convert_ms`, `images_uploaded`, `effects_built/hits/ms/source_ms`, `lossy`, `paths_drawn`, `text_drawn`.
- `LEVITY_CANVAS_PROFILE=<path>` dumps a cProfile of every full repaint to `<path>.<n>`.
- Profile of a full repaint of showcase `home.levity` (hot-clear-day, xvfb Mesa): `reduceStops` (16-stop gradient cut, quadratic) was ~45% of the walk under cProfile (~55 ms of ~180 ms unprofiled): 120 calls per repaint on the same bar/glow gradients. Memoised by stop values: 0.47 ms -> 0.011 ms per call.
- Next in the profile: `_effectRoot`/`clipsToCurve` ~10k calls per full repaint (~20%), `paintGlow` strokes through `_applyStroke`, `weathermap/motion.py _sample` (numpy, not canvas).
- Not done: M2/display numbers (this was a Linux software-GL container: record cost only), graph bake, gesture comparison.

## 2026-12-07T14:30:00Z claude
- Full repaint of showcase `home.levity` under cProfile: `_effectRoot`/`clipsToCurve` were 37% (Python Qt flag-enum `&`/`|` on ~10k items). `clipsToCurve` now tests the int flag value: median 0.467 s -> 0.302 s profiled. Mean diff still 0.9/255, 16 canvas tests pass.
- Remaining: `_paintScene` walk itself (~0.03 s own), `parentItem`/`flags` calls per item; effects/graph bake unchanged.

## 2026-12-07T14:50:00Z claude
- Lev A/B on 6211541e (display thread): canvas CPU 55% vs QPainter 56%, GUI lag p95 523 vs 273 ms; canvas record 136 ms/frame, 69 image uploads/s.
- Reviewed and merged the three wip commits from claude/canvas-port-cpu-wip (image cache across frames, disjoint dirty rects, sunset backdrop skip). Conflict in layer.py resolved (per-region loop keeps the profile hook and per-region log line). 16 canvas tests pass, home diff 0.8/255.
- Still open: effects_built ~= frames in the log (an effect picture is rebuilt on nearly every frame), beam per-tick mask image uploads, graph bake.

## 2026-12-07T19:30:00Z claude
- IDEA, reverted for now (54bda779, Neal 12-07: find the real invalidation first): throttle costly effect/clip pictures. `EffectPicture` got `builtAt` and `cost`; `EffectCache.picture` and `clipPicture` showed the last picture while it was stale and `cost > 0.03 s` and `now - builtAt < min(2 s, 8 x cost)`; the stale flag stayed so it was remade soon after. Trade-off: a change inside the blurred graph shows up to ~1.5 s late. Revert of the revert (`git revert <the revert>`) brings it back.
- Lev log (05f9069d): `GraphPanel/ProgressiveBlurEffect` rebuilt ~4x/s at ~185 ms; `WeatherMap/clip` 2 per line at ~328 ms.
- `LEVITY_CANVAS_WHY=1` logs which changed scene regions make an effect picture stale. In the graph-blur board (container) the regions seen are whole-scene (0,0,1400,730) ones, plus the graph's own.
- Suspect: `LevityScene.refreshBackdrop` calls `scene.invalidate(sceneRect, BackgroundLayer)`, which reaches the canvas layer as a whole-scene change. Not proven on lev.

## 2026-12-07T19:50:00Z claude
- Lev profile (canvas4, blur off): most logging time (rich, 14 s of 36) was my own `LEVITY_CANVAS_WHY` warning per stale picture (829 lines). WHY now counts quietly (`effects_stale` in the frame log) and logs at most 40 whole-scene callers.
- Lev still shows 186 of 234 stale lines as a whole-scene (0,0,1440,900) region. Fixed one source: `LevityScene.refreshBackdrop` no longer calls `scene.invalidate(sceneRect, BackgroundLayer)` when a sky layer and a canvas layer are both present (the sky draws its own ground; items' picture has none). In the container the other whole-scene changes have no Python caller (`LEVITY_CANVAS_WHY=1` lists callers of `scene.update/invalidate` and `CentralPanel.update`): the source is not found yet.
- Lev profile also shows 2 `logging.exception` calls costing 7.5 s: a real exception logged with a rich traceback every so often. Needs the message from the lev log.
- Other lev numbers: `polar/item.py:874` paint 42 ms x 200; `WeatherMap/clip` 173-1493 ms/s.

## 2026-12-07T20:00:00Z claude
- Lev (PySide6 6.11.1) canvas log, 40e6c99c: ~11k "Bar ... not drawn" (`QCanvasPath.addPath(QPainterPath)` TypeError: that signature is 6.12) and 642 `AttributeError: setFillRule` (6.12). So under 6.11 no bar was drawn and all canvas numbers on lev undercount.
- Fixed: `_nativeAddPath` tries the native path conversion once and falls back to the Python loop on a TypeError; `setFillRule` only when it exists. In a 6.11.1 venv: home board mean diff 0.8/255, no errors, 15 of 16 canvas tests pass (conical gradient direction still fails). Task 20's "keep 6.11 out of the canvas story" no longer holds for the stroke/fill path; lev can run canvas on 6.11.
- Lev whole-scene invalidate comes from `resizeDoneEvent` (app.py:845) at start, not steady state. Remaining PlotLabel SoftShadow stales by whole scene: source not found.

## 2026-12-08T12:10:00Z claude
- Bar gradient stops cached (79516e89): bar paint 2.2 s -> 0.5 s of a 9.3 s profiled run.
- PROTOTYPE `LEVITY_CANVAS_PICTURES=1` (Neal's idea: QPainter draws, canvas composites): `CanvasSceneLayer._recordPicture` renders the dirty region with `scene.render` into one QImage and the canvas draws it as a texture; no shim walk. Container, home board, steady state (xvfb, software GL): record mean 81 -> 22 ms, max 201 -> 44 ms, ~4.7 fps; output closer to QPainter (mean diff 0.3 vs 0.7/255). Cost: whole dirty rect uploaded per frame, QPainter's own cost per region, no GPU effects/clip (they are QPainter's).
