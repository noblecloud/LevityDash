## 2026-12-06T13:16:35Z blackfish s:perf17-081629
claim: TODO → IN_PROGRESS

## 2026-12-06T15:14:08Z blackfish s:perf17-101500
claim: IN_PROGRESS → IN_PROGRESS
supersedes blackfish s:perf17-081629, last seen 2026-12-06T13:16:35Z

## 2026-12-06T15:20:13Z blackfish s:perf17-101500
Found it: the home window has no full-scene invalidator. The 44/44 1441x901 rects were the map window's probe (both windows wrote one log path). Home dirties only cards: MinuteProgress.tick 38.5 setPath/s over the clock card, RadarPart 56.7 update/s, PanelBeam.tick 23.6 update/s; zero scene.invalidate/viewport.update calls from Python, so refreshBackdrop never ran. A card repaint cost 122.2 ms because the text-effect children (9 shadow layers, 6 bevel strips, the goo picture) were uncached path items re-stroked at device resolution. Cached them (6473eec1): paint 122.2 -> 10.0/16.1 ms, fps 6.7 -> 18.9/21.1, lag p95 293 -> 13.4/26.2 ms, CPU 59.4% -> 36.1/13.4%. Pass bar met.

## 2026-12-06T15:37:54Z blackfish s:perf17-101500
done: IN_PROGRESS → DONE
Task 17 done: the wall runs the home board well inside the pass bar.

Where the frames went: not a full-scene invalidate. MinuteProgress.tick re-pathed the clock arc 38.5 times a second,
dirtying the whole clock card, and every one of those repaints re-stroked the text-effect layers (nine shadow layers,
six bevel strips, the goo picture) because they were plain, uncached path items. Cached them at device resolution
(6473eec1); nothing visual changed, a cached look blits.

Numbers, same /tmp/measure17.sh on the wall, before -> after:
  paint mean   122.2 ms -> 10.0 / 16.1 ms
  fps          6.7      -> 18.9 / 21.1
  lag p95      293 ms   -> 13.4 / 26.2 ms
  CPU          59.4%    -> 36.1% / 13.4%
The live run left on the wall logs 5.3-6.1 ms paints at 8.5% of the window.

Plan items 3-6 measured and rejected with numbers (state.md has the detail): antialiasingSamples is OpenGL-only and
already 0; the board holds 3,023 items, not 10,700, and no scene-index time appears in the sample; lag p95 is 13-26 ms
against a 50 ms bar; the beam already ticks at 23.6/s and hiding it raised total paint work.

Merged to dev: 93f8deae. Wall left on dev, both windows up, no probe or sampler env.
