---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-07T00:40:00Z"
updated: "2026-12-07T00:40:00Z"
---

# Qt Quick / QML feasibility spike: one glass card over the sky

Branch off `dev`: `spike/qt-quick`. Merge into `dev` yourself when done (no PRs). This is a **spike**: opt-in, never
replaces the default renderer, never changes the default look. Output is a measured answer, not a port.

## Why

Neal would love to move the front end to Qt Quick (QML) but is not sure it is possible. It is: PySide6 runs QML, the
Python side (plugins, data, config, units, history) stays as is and feeds models to QML, custom drawing goes through
`QQuickPaintedItem` (reuse existing QPainter code) or `QQuickRhiItem`/`ShaderEffect` (GPU), blur via
`MultiEffect`/`ShaderEffect`. The real cost is rebuilding panel types and layout in QML, which is why we spike first.

The Qt Canvas Painter port on `dev` measured *worse* than QPainter on the display (CPU 54% vs 38%, GUI-thread lag
687 vs 434 ms; see `.tasks/17-display-performance/`). So the question is not "is it newer" but **does the scene graph
(Metal via RHI) actually beat QPainter on this old GPU for our workload**. Measure, do not assume.

## Question to answer

Can Qt Quick draw a liquid-glass card over the live sky at a lower CPU cost and GUI-thread lag than the current
QPainter + `cloudsky.py` path, on the wall display, and how hard is the rest of the port?

## Build (keep it small)

1. `src/LevityDash/lib/ui/frontends/PySide/quick/` (new, self-contained): a `QQuickView`/`QQuickWindow` app entry,
   started by `LEVITY_QUICK=1` or a standalone script `src/LevityDash/devtools/quick_spike.py`. Do not touch the default
   startup path.
2. **Sky layer**: reuse what exists. Easiest: a `QQuickPaintedItem` that draws `LevityScene.backdrop` (colour, gradient,
   sunset mood) and the stars, plus the cloud march from `canvas/shaders/clouds.frag` ported to a `ShaderEffect`
   (Qt 6 needs `.qsb`: compile with `pyside6-qsb`/`qsb` from GLSL 440; keep sources in `quick/shaders/`). If the
   cloud shader port is slow going, start with the backdrop only and note it; the glass card is the point.
3. **One glass card**: port `canvas/shaders/glass.frag` (liquid, Snell's-law rim, dispersion) to a `ShaderEffect` whose
   source is a `ShaderEffectSource` of the sky item, so the sky bends through the rim live. Put a clock or a
   temperature readout (a QML `Text` with the real font) on it, fed from the real Python data (a small
   `QObject` with `Property`/signals wrapping one or two live keys, not hardcoded numbers).
4. A live data binding: prove the Python to QML path with one key updating (e.g. outdoor temperature), including the
   existing value-change animation if cheap (odometer is *not* required).

## Measure (the whole point)

On the display (MacBookPro11,3, GT 750M, macOS 15.8.3, Retina 2880x1800), same window size, same time of day, 60 s
steady state each, three runs:

- A: current QPainter renderer, `[Sky] clouds = true`, `gpu-glass` on, one liquid card (baseline).
- B: the Qt Quick spike with the same sky and one card.
- C: B with the sky at a fixed fps (match A's `clouds-fps`) if B animates faster, so it is apples to apples.

Record per run: process CPU % (`top`/`ps`), GUI-thread lag p50/p95 (use `frametiming.py` / `LEVITY_SAMPLE` as in task 17;
for Quick use `QQuickWindow.frameSwapped` deltas and the scene graph's `QSG_RENDER_TIMING=1`), GPU activity if you can get
it (Activity Monitor GPU history or `powermetrics --samplers gpu_power` if Neal runs it), memory. Note the Qt Quick
render loop in use (`QSG_RHI_BACKEND=metal`, `QSG_RENDER_LOOP=threaded` vs `basic`) and try both.

Environment: PySide6 6.11.1 on Python 3.13 (main venv); `.venv314` has Python 3.14.10 + PySide6 6.12.1. Try both,
6.12 has newer Quick/RHI fixes. Display rules: Neal must launch LevityDash-run himself for the profiler (`LEVITY_SAMPLE`);
deploys to the display go through the display thread (Tailscale), which may deploy `dev` on its own. Display uses
Terminal.app, no iTerm.

## Deliverable

`docs/design-references/qt-quick-spike.md` (short): what was built, the numbers table (A/B/C), what was easy, what was
hard, anything Qt Quick cannot do that we use now (per-item `QGraphicsEffect`s, `QGraphicsScene` item model, text
effects, `QPainterPath` heavy panels like graphs and gauges, multi-window/workspace), and a plain recommendation:
**go / no-go / go-with-hybrid**, plus a rough port plan if go (what stays QPainter via `QQuickPaintedItem`, what becomes
QML, in what order). Also save the numbers and the PNG(s) next to it (full-colour PNG, never quantized).

## Constraints and conventions

- Repo `noblecloud/LevityDash`. Read `AGENTS.md` first. Sync with `dev`, branch off `dev`.
- Sizes relative, never pixels. New looks opt-in. Never commit coordinates. Apple containers only, never Docker.
- Gate for what you commit: `poetry run pytest` green; the spike must not import into the default startup path.
- Neal is conserving tokens: minimal verification beyond the measurements above, no before/after screenshot sets (one
  screenshot of the spike is enough), no scope creep into porting more panels. If the card cannot be made faster than A
  after a fair try of both render loops and both Qt versions, stop and write that up: a clear "no" is a good result.
- Do **not** start the Canvas Painter rebuild or any other backlog work; that stays on hold.

## Acceptance criteria

- [ ] Spike runs on the display behind `LEVITY_QUICK=1` (or the devtools script), one glass card over the sky, one live key.
- [ ] A/B/C numbers recorded in `docs/design-references/qt-quick-spike.md`, with render loop and Qt version noted.
- [ ] Written go / no-go / hybrid recommendation with a port outline.
- [ ] Default renderer untouched; tests green; merged to `dev`.

## Notes

- 2026-12-07, Neal: "would love" a Qt Quick/QML front end; do this as the feasibility spike only. Full move comes later,
  on another usage reset.
