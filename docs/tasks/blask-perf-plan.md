# Blask plan: measure LevityDash smoothness on lambda (Orca)

Neal finds the animations juddery and scrolling the main graph slow and choppy on the room display. Claude
could not test on lambda, so this plan has you run the measurements there and report back. Nothing here
changes the live dashboard permanently; every step can be undone.

## What we believe, and what you are testing

1. A full repaint of the dashboard runs about 10,000 items' `paint()` in Python. In a fast cloud container
   that is ~30 ms per frame; lambda is slower and draws at 2x, so a frame may be 60-150 ms.
2. If lambda's viewport repaints the whole window on every small change (a QOpenGLWidget viewport may do this
   on macOS), then every animation tick and every scroll step costs a full frame. If it repaints only the
   changed region, a scroll step should be ~5 ms. **Which one lambda does is the key unknown.**
3. Branch `claude/project-thread-sxnxrh` (merged to `dev` when its tests pass) adds: pixmap caching of bars,
   gauge arcs and polar plots (`[QtOptions] itemCache`, default on), an opt-in frame log, and `perf_probe.py`.

Free-threaded Python (3.14t) is not part of this plan: PySide6 has no free-threaded wheels, and the display
already runs its backend in a separate process. Do not install 3.14t.

## 0. Get the code

On lambda, in `~/Code/LevityDash`:

```bash
git status                      # must be clean; if not, stop and tell Neal
git remote -v                   # a `lambda` remote is only for pushes INTO this box
git fetch origin dev claude/project-thread-sxnxrh 2>&1 | tail -2
```

- If `origin` exists: `git checkout dev && git merge --ff-only origin/dev` (use the branch
  `claude/project-thread-sxnxrh` instead if the perf PR has not merged yet).
- If there is no `origin` (the checkout is fed by `git push lambda dev` from Neal's Mac): ask Neal to run
  `git push lambda dev` from his LevityDash checkout, then continue.

Use the venv (`.venv/bin/python`, Python 3.14). `poetry` is not on PATH over SSH.

**GUI rule:** anything that opens a window must be started from **iTerm on lambda's own screen** (a
Bluetooth/TCC and GUI-session requirement), not from a plain SSH shell. Ask Neal to open iTerm, or use
whichever route you already use to start the stack there.

## 1. Frame log on the real display (the main measurement)

The live app can now write its own frame timing. Stop the running stack, then start it again the way it is
normally started, but with the variable set:

```bash
LEVITY_FRAME_LOG=$HOME/levity-frames.jsonl LEVITY_FRAME_LOG_EVERY=10 .venv/bin/LevityDash-run
```

(or the same variable in front of whatever starts the frontend). One JSON line is written every 10 s. Fields:
`fps`, `paint_ms` (mean/p95/max of the scene paint), `painted_share` (1.0 = every paint covered the whole
window), `gap_ms` (time between successive paints while animating; over 33 ms is a dropped frame),
`lag_ms` (how late an 8 ms timer fired: how long the GUI thread was busy with something else),
`lag_over_16ms` (count), `viewport` (`QOpenGLWidget` or `QWidget`).

Run each condition for **60 s** and keep the last 4 lines of each:

| step | do | note |
|---|---|---|
| A. idle | leave the display alone | includes data updates and the clock |
| B. scroll | scroll the main graph steadily with the helper below | the user-visible case |
| C. animate | wait for a needle sweep or switch fade, or touch a value | whatever animates on the board |

Scroll helper (needs `pip install pyobjc-framework-Quartz` into the venv; it posts real wheel events at a
screen point; set X, Y to a spot on the main graph, in screen points, and use a screenshot to find it):

```python
import time, Quartz
X, Y = 800, 500
for i in range(600):                      # ~20 s at 30 events/s
    d = -3 if (i // 100) % 2 == 0 else 3   # reverse every ~3 s
    e = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, d * 4)
    Quartz.CGEventSetLocation(e, (X, Y))
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, e)
    time.sleep(1 / 30)
```

(If the graph does not move, it is probably `scrollable: false` or at its data limit; say so.)

## 2. The viewport A/B (the cheapest, likely decisive change)

The config is `~/Library/Application Support/LevityDash/config.ini`, section `[QtOptions]`. Back it up first
(`cp config.ini config.ini.bak-perf`). Repeat step 1 (A, B, C) for each variant, changing ONE key at a time,
restarting the frontend each time:

| variant | `[QtOptions]` |
|---|---|
| V0 baseline | as it is now (note the current `openGL`, `antialiasingSamples`, `itemCache`) |
| V1 | `openGL = false` |
| V2 | `openGL = true`, `antialiasingSamples = 0` |
| V3 | `openGL = true`, `antialiasingSamples = 8`, `itemCache = false` (isolates the new cache) |
| V4 | `renderer = canvas` (GPU tier; only if `PySide6.QtCanvasPainter` imports; note any blank window) |

The frame log's `painted_share` answers question 2 directly: ~1.0 with GL and ~0.05 without would mean GL
forces full repaints. Take one screenshot per variant (`curl -s localhost:8671/screenshot > v1.png`) and look
for blur, missing glow or clipped marks; Neal cares about picture quality too.
**Restore `config.ini` from the backup when done** unless Neal picks a winner.

## 3. Where the time goes (py-spy, if it works)

```bash
.venv/bin/pip install py-spy          # needs a release that supports Python 3.14
sudo .venv/bin/py-spy record -d 30 -r 200 -f raw -o spy-scroll.txt --pid <frontend pid>   # while scrolling
sudo .venv/bin/py-spy dump --pid <frontend pid>                                          # snapshot
```

`pgrep -f LevityDash` finds the frontend (the one that is not `LevityDash-backend`). Report the top 15
frames by self time. If py-spy does not support 3.14 or sudo is refused, skip this step and do 4.

## 4. Offline probe (no live data needed)

`perf_probe.py` boots a dashboard on a built-in weather scenario and reports paint cost, scroll cost,
pointer cost and a cProfile. It uses a throwaway config and never touches Neal's. From iTerm:

```bash
cd ~/Code/LevityDash
.venv/bin/python src/LevityDash/devtools/perf_probe.py \
  --levity "$HOME/Library/Application Support/LevityDash/saves/dashboards/default.levity" \
  --scenario hot-clear-day --size 1680x1050 --idle 15 --scroll 120 --profile 10 --census --json perf-lambda.json
```

(Use `docs/tasks/lambda-cross-section.levity` as `--levity` if that is not the active board.) The file the
active board lives in may differ; check `[Dashboard]` / the saves folder. Then run the same command with
`LEVITY_ITEM_CACHE=0` in front. The two `census.frame_ms` values are the cost of one full repaint with and
without the cache; `scroll_real.per_step` is a real scroll step (and `scroll_real.mean_painted_share` shows
whether only the changed region was painted).

## 5. Report back

Write `~/levity-perf-report.md` and send Neal (and the coordinator thread) a short summary with:

1. Commit hash tested (`git rev-parse --short HEAD`), macOS version, display scale, `[QtOptions]` as found.
2. A table: variant x condition (A idle, B scroll, C animate) -> `fps`, `paint_ms.mean/p95/max`,
   `painted_share`, `lag_ms.p95/max`, `lag_over_16ms`. Raw `levity-frames.jsonl` attached.
3. Probe numbers from step 4 (`frame_ms` cache on/off, `scroll_real`).
4. py-spy top frames, or why it was skipped.
5. Your judgement in one paragraph: does the viewport mode change things, does `itemCache` help, is the GUI
   thread blocked by something other than painting (`lag_ms` high while `paint_ms` is low means yes, say
   what the py-spy frames show), and what felt different when Neal looked.

## Safety

- Do not edit any file under `src/`; this plan only sets config keys and environment variables.
- Restore `config.ini` before you finish. Do not leave `LEVITY_FRAME_LOG` set permanently.
- No `git push`, no merge, no force anything. If `git status` is dirty, stop and ask.
- Do not run the Govee/BLE stack from a non-iTerm host (it aborts with SIGABRT, a known macOS issue).
- If a variant makes the display blank or crash-loops, revert to V0 immediately and report it.
