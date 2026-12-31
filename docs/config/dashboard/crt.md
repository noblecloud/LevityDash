# CRT and oscilloscope

`kind: crt` is a glowing line screen: a **phosphor** trace that lingers and fades, a fine scanline texture, a curved glass bezel with a soft reflection, an oscilloscope graticule, and green P1, amber or white phosphor. It is a kind of [`type: retro`](retro.md); read that page first for the shared cells, fallback chain, overflow, flaws, states, atlas and sound option.

![Retro CRT: green, amber and white scope traces at three persistence values, the white vector stroke font and the green pixel terminal](../../design-references/retro-crt.png)

The three faces are `look.mode: scope` (an oscilloscope trace of a key's series), `vector` (lines of text in a stroke font) and `text` (a terminal readout in the 5x7 pixel font):

```yaml
- type: retro
  kind: crt
  key: environment.pressure.pressure        # scope: reads the key's series
  format: '{:.0f}'
  look:
    mode: scope                              # scope | vector | text
    phosphor: green                          # green (P1) | amber | white | a colour
    persistence: 1.2s                        # phosphor afterglow of old traces (0 = none)
    graticule: true                          # the scope grid (up close only)
    curvature: 0.04                          # 0 flat .. 0.15 bulbous glass
    scanlines: 0.3                           # 0..1 scanline strength
    glow: 0.55                               # 0..1 phosphor bloom
    bezel: true                              # curved glass frame, vignette and reflection
    reflection: 0.2                          # 0..1 glass reflection
    background: auto                         # dark glass; `none` leaves the board showing through
    window: 24h                              # how much of the series the scope draws
    readout: true                            # value and unit in a corner (scope, up close)

- type: retro
  kind: crt
  text: RETRO                                # vector and text: `key:` / `text:` as any retro item
  look: {mode: text, phosphor: green}        # or mode: vector for the stroke letters
```

The gallery is `docs/design-references/retro-crt.levity` with scenario `retro-crt`; render it with:

```sh
poetry run python src/LevityDash/devtools/render_dashboard.py docs/design-references/retro-crt.png \
  --levity docs/design-references/retro-crt.levity --scenario retro-crt \
  --freeze-time 2026-12-31T00:00:00 --size 1440x900
poetry run python src/LevityDash/devtools/render_retro_crt.py   # persistence, fade strip and cost
```

## Scope

In `mode: scope` the item opens the key's **series** through the polar feed (`feed.openFeed`, as `marks` `line` does) and paints the history in the last `window` as a polyline. The series is scaled to its own minimum and maximum with 10% headroom; a flat series gets a small pad instead of a division by zero. A `key:` with no history is the flat baseline. The corner readout shows the current formatted value and its unit (`caption: auto`); `readout: false` hides it.

### Phosphor persistence

Persistence is a **flipbook of old traces**, not a per-pixel buffer: when a new path arrives, the previous path is kept with its timestamp and drawn under the current trace with alpha falling from `0.55` to `0` over `persistence` seconds (at most eight old paths). A time series' older traces are just the nearby previous values, which is the look of a stored analog scope. No full-screen decay pass and no per-pixel buffer are needed; the shared slow timer runs only while a trace is actually fading (`wantsTick`), so a still scope runs no timer.

The frame strip shows a trace 0.4 s after a change at three persistence settings, and the fade after the source stops:

![Phosphor persistence: 0s, 0.5s and 1.2s at 0.4 s after a change](../../design-references/retro-crt-persistence.png)

![Stale fade: the current trace pulled to the baseline over 1.2 s, frames at 0, 0.24, 0.48, 0.72, 0.96 and 1.2 s](../../design-references/retro-crt-fade.png)

### Empty and stale

- **Never loaded / no value**: a dim flat line at the baseline — a scope with no input. Never `0`.
- **Stale** (`stale-after`, default `15m`): the trace freezes, the shared item dims it to 40%, and over one `persistence` time it is pulled smoothly down to the flat baseline and then stops ticking, so a dead source looks like a dead scope. The last reading stays in the corner.

## Vector and text

`mode: vector` draws each cell as glowing polylines from the stroke font in `resources/retro/crt/vector.yaml`: uppercase A–Z, digits 0–9 and `- + _ . , : / % °`, with approximations for Latin-1 (`é: E`, `µ: U`, `×: X`, …) and the `box` / `placeholder` glyphs. `mode: text` draws a terminal readout in the task 72 `dots/5x7.yaml` pixel font (or `layout: 7x9`). Both use the shared `prepare` rules — `cells`, `align`, `format`, `on-overflow` and `missing` — and the shared glyph atlas: a letter's picture is baked once on the worker and blitted on change. Lowercase folds to uppercase, a character the table cannot show follows `missing: blank | dim | box`, and a value longer than `cells` follows `on-overflow` (`shrink` is not allowed on the fixed glass, so it falls back to dashes).

## Look

| Property | Default | Range / values | What it does |
|---|---|---|---|
| `mode` | `scope` | `scope`, `vector`, `text` | the face: series trace, stroke text or pixel text |
| `phosphor` | `green` | `green` (P1), `amber`, `white`, a hex colour or a theme token | the lit colour and its tinted glass |
| `persistence` | `0.8s` | `0s`..`10s` (a duration such as `1.2s`) | how long old traces linger; `0s` none |
| `graticule` | `true` | true / false | the scope grid; never drawn across the room |
| `curvature` | `0.04` | 0..0.15 | how bulbous the glass is; 0 is flat |
| `scanlines` | `0.3` | 0..1 | scanline darkness; never drawn across the room |
| `glow` | `0.55` | 0..1 | phosphor bloom (lower at the across-the-room size) |
| `bezel` | `true` | true / false | the curved frame, vignette and glass reflection |
| `reflection` | `0.2` | 0..1 | strength of the glass sheen |
| `background` | `auto` | `auto`, a colour or `none` | dark glass tinted from the phosphor; `none` leaves the board showing through |
| `window` | `24h` | `0.1s`..`7d` | how much of the key's series the scope shows |
| `readout` | `true` | true / false | current value and unit in a corner (scope, up close) |

The glass: the curvature, scanlines, vignette and reflection are baked once into a **bezel picture** — cached in the shared atlas and built on a worker, keyed by pixel size, colours, `curvature`, `scanlines` and `reflection`. Painting blits the cached picture; it is not redrawn per frame. The curve is also the clip of the trace and letters, so the screen edges are the glass edge. The graticule is drawn live (ten vertical and five horizontal divisions, brighter centre lines), which is cheap and needs no picture.

Across the room (`detail: room`, or a dashboard `density: room`) the graticule, scanlines, curvature, reflection, bezel and corner readout drop away: one trace, one colour, flat and crisp. Up close the full material shows: curved glass, scanlines, graticule, reflection and the readout.

## What it costs

Measured on the development machine (not yet on lev): a 377 × 234 gallery scope with **eight fading old traces plus the current one** and the cached bezel picture repaints in **9.6 ms average** (10.6 ms worst) in the devtools render; at the shared timer's 6 fps that is about **5.8% of one core** while a trace is fading. Stated budget: **under 15 ms per repaint** at this size and **under 10% of one core at 6 fps**. A still scope with `persistence: 0s` and no flicker runs no timer at all; the flipbook only ticks while a trace fades or a stale trace pulls to its baseline. The old traces are single core strokes without bloom; only the current trace pays for the glow passes.

## Flaws

All the shared flaws apply (`dust` specks on the glass, `flicker`, `uneven`; `ghost` is the phosphor's own persistence instead). The CRT adds no flaw keys of its own.
