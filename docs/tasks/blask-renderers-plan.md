# Blask plan: test the new renderer front ends on lambda (Orca)

LevityDash can now draw the dashboard three ways, chosen with `[QtOptions] renderer` or the environment
variable `LEVITY_RENDERER`:

| value | what it is | needs |
|---|---|---|
| `qpainter` (default) | the stock Qt `QGraphicsView`, CPU raster or a `QOpenGLWidget` viewport | nothing extra |
| `canvas` | Qt Canvas Painter (GPU, HTML-canvas style API) in a layer under a transparent, input-only view | PySide6 6.11+ (`PySide6.QtCanvasPainter` must import) |
| `skia` | Skia on OpenGL in the same kind of layer (real blur, every blend mode) | `pip install skia-python` into the venv |

Both GPU tiers redraw only the changed region into a retained offscreen surface, so they are meant to be
cheap when little changes. Neal wants them for richer effects on high-end displays; lambda is the
low-power always-on kiosk, so the question here is **does each tier run correctly on lambda, look right,
and not cost more CPU than the default**. Nothing here changes the live dashboard permanently; every step
can be undone. Claude could not test on lambda (and a cloud container has no real GPU), so this plan has
you do it.

The skia tier got a macOS fix (request a GL 3.2 core profile; macOS otherwise hands out a legacy 2.1
context and every Skia shader fails to compile). It is in `dev` as #279 (merge `c49bb351`). Make sure the
checkout you test contains it.

## What we believe, and what you are testing

1. `canvas` and `skia` start on macOS without shader or RHI errors and draw the same picture as `qpainter`
   (mean pixel difference in the cloud container was 1-3 out of 255; fonts, glow and the main graph are the
   things most likely to differ).
2. Idle CPU of a GPU tier is at or below `qpainter`, because only dirty regions are re-recorded.
3. Unknown on lambda: whether the GPU tier is smooth while scrolling the main graph and animating, and
   whether the `Could not create NSOpenGLContext with shared context, falling back to unshared context`
   warning Neal's Mac logs under `skia` has any visible effect (blank or flickering window).
4. Known gaps, so do not report them as new bugs: Canvas Painter has no line dash, no blur and only three
   blend modes (the shim approximates them); `QGraphicsEffect` glow is skipped in both GPU tiers; on
   `qpainter` the `?mode=scene` screenshot is flat for the same reason. Report if any of these look
   *worse than described*.

## 0. Get the code

On lambda, in `~/Code/LevityDash`:

```bash
git status                      # must be clean; if not, stop and tell Neal
git remote -v                   # a `lambda` remote is only for pushes INTO this box
git fetch origin dev 2>&1 | tail -2
git merge-base --is-ancestor c49bb351 origin/dev && echo "has the skia macOS fix"
```

- If `origin` exists: `git checkout dev && git merge --ff-only origin/dev`.
- If there is no `origin` (the checkout is fed by `git push lambda dev` from Neal's Mac): ask Neal to run
  `git push lambda dev` from his LevityDash checkout, then continue.

Use the venv (`.venv/bin/python`, Python 3.14). `poetry` is not on PATH over SSH.

```bash
.venv/bin/python -c "import PySide6; print('PySide6', PySide6.__version__)"
.venv/bin/python -c "import PySide6.QtCanvasPainter; print('canvas ok')"      # needs PySide6 >= 6.11
.venv/bin/python -c "import skia; print('skia', skia.__version__)"            # else: .venv/bin/pip install skia-python
uname -m; sw_vers -productVersion; system_profiler SPDisplaysDataType | head -20
```

If `PySide6.QtCanvasPainter` does not import, skip the `canvas` rows and say so (do not upgrade PySide6
without asking Neal). If `pip install skia-python` has no wheel for this Python/arch, skip `skia` and report
the pip error. Installing `skia-python` into the venv is the only change allowed outside config.

**GUI rule:** anything that opens a window must be started from **iTerm on lambda's own screen** (a
Bluetooth/TCC and GUI-session requirement), not from a plain SSH shell. Ask Neal to open iTerm, or use
whichever route you already use to start the stack there.

## 1. Does each renderer start and draw? (smoke test, do this first)

Back up the config (`cp config.ini config.ini.bak-renderers`, in `~/Library/Application Support/LevityDash/`).
For each renderer in this order: `qpainter`, `skia`, `canvas`, stop the running frontend and start it the
normal way with the variable in front (the variable overrides `[QtOptions] renderer`, so config stays
untouched):

```bash
LEVITY_RENDERER=skia LEVITY_FRAME_LOG=$HOME/levity-frames-skia.jsonl LEVITY_FRAME_LOG_EVERY=10 \
  .venv/bin/LevityDash-run 2>&1 | tee ~/levity-skia.log
```

Let it run 2 minutes on the active board, then record:

1. **Startup log.** Grep the log for `shader`, `GLSL`, `RHI`, `QRhi`, `NSOpenGLContext`, `skia`, `canvas`,
   `Traceback`, `ERROR`, `falling back`, `using QPainter`. A line saying `using QPainter` means the tier
   was refused and you are looking at the default renderer: record which tier and why. Quote every distinct
   warning once. (`Could not create NSOpenGLContext with shared context ...` is already known on skia.)
2. **Does the window draw?** Take a screenshot of each renderer (below). Describe the picture: blank,
   white, black, half-drawn, flickering, or fine.
3. **Main graph, polar clock, Govee room graphs, big number tiles, text alignment, glow.** For each, one
   line: same as `qpainter`, or what differs (blur, clipping, missing glow, wrong font weight, off-by-a-few-
   pixels text, tearing at the window edge).
4. **Idle cost.** 60 s after startup, with the display untouched:
   `top -l 12 -s 5 -pid <frontend pid> -stats pid,cpu,mem,threads | tail -12` and take the mean CPU and the
   last memory value. `pgrep -f LevityDash` finds the frontend (the one that is not `LevityDash-backend`).
   Also note whether the backend process CPU changed (it should not).

**Screenshots.** The live app has a screenshot server on `localhost:8671`:

```bash
curl -s "localhost:8671/screenshot?mode=window" > shot-skia-window.png     # the real window (QWidget.grab)
curl -s "localhost:8671/screenshot"            > shot-skia-scene.png       # QGraphicsScene.render, always QPainter
```

`?mode=window` is the one that shows what the GPU tier drew (`mode=scene` is the QPainter reference, the
same for every renderer). A window grab of a GL/RHI widget can come out blank on macOS even when the screen
is fine. If `mode=window` is blank or black, try `screencapture -x shot.png` **from iTerm on lambda's
screen**; if that is also blank say so and ask Neal to send a phone photo or screenshot of the real
display, which is the final word.

## 2. Frame log, scroll and animation (only for renderers that passed step 1)

Same procedure as `blask-plan.md` step 1 (60 s each, keep the last 4 lines), with conditions
A idle, B scroll the main graph (use the Quartz scroll helper from that plan), C animate (needle sweep,
fade, or touch a value). Run it for `qpainter` (current config, the baseline), `skia` and `canvas`.

**How to read the frame log under a GPU tier.** The frame log measures the `QGraphicsView`'s own paint. In
`skia`/`canvas` that view is an input-only overlay, so `paint_ms`, `fps`, `gap_ms` and `painted_share` may be
~0 or meaningless there. Say so in the report instead of comparing them. `lag_ms` and `lag_over_16ms`
(how late an 8 ms timer fires: how long the GUI thread was busy) **are** valid for every renderer and are
the number to compare. Add the `top` CPU mean for each condition (A/B/C) so there is one comparable
number. Describe smoothness as Neal would see it: steps in the scroll, dropped frames, flicker on update.

If py-spy works (see `blask-plan.md` step 3), record one 30 s scroll profile under `skia` and under `canvas`
and give the top 10 frames by self time. If not, skip it.

## 3. Soak (leave `skia` or `canvas` running, whichever looked best, 30 minutes)

Watch for: window going blank, CPU creeping up, RSS growing by more than ~200 MB, the log filling with the
same warning, or a crash. Record `top` CPU/RSS at 0, 10, 20 and 30 minutes and any new log lines. This
catches a GL context loss or a leak that a 2 minute test cannot.

## 4. Report back

Write `~/levity-renderers-report.md` and send Neal (and the coordinator thread) a short summary with:

1. Commit tested (`git rev-parse --short HEAD`), macOS version, chip, display scale, PySide6 and
   skia-python versions, `[QtOptions]` as found.
2. A table, one row per renderer (`qpainter`, `skia`, `canvas`): starts clean (y/n and the warnings);
   picture quality (fine / what differs); idle CPU %; CPU % while scrolling; CPU % while animating;
   `lag_ms.p95/max` and `lag_over_16ms` for A/B/C; soak result.
3. Screenshots attached (`mode=window` and, if used, `screencapture`), raw `levity-frames-*.jsonl`, and the
   three startup logs.
4. One paragraph of judgement: which tier, if any, is fit to run on lambda; whether the idle cost is lower
   or higher than `qpainter`; and which differences Neal should look at with his own eyes.

## Safety

- Do not edit any file under `src/`. Allowed changes: `pip install skia-python` into the venv, config keys,
  environment variables.
- Restore `config.ini` from `config.ini.bak-renderers` and stop any test instance before you finish; leave
  lambda running the default renderer (`qpainter`). Do not leave `LEVITY_RENDERER` or `LEVITY_FRAME_LOG`
  set permanently.
- No `git push`, no merge, no force anything. If `git status` is dirty, stop and ask.
- Do not run the Govee/BLE stack from a non-iTerm host (it aborts with SIGABRT, a known macOS issue).
- If a renderer leaves the display blank or crash-loops, revert to `qpainter` immediately and report it.
- Canvas Painter is GPLv3/commercial; do not copy its files or package anything built with it anywhere.
