# Native Oklab gradient interpolation — what Qt offers, and what we built

## What Qt 6.11/6.12 actually supports

Checked against the installed Qt 6.11.1 (`PySide6.QtGui.QGradient`) and Qt 6.12.1's `qgradient.html`:

- `QGradient` has no interpolation colour space. Its public API is `setColorAt`, `setStops`, `stops`, `setSpread`,
  `setCoordinateMode` and the four gradient types. Between stops Qt interpolates in premultiplied sRGB — the exact
  behaviour we measured by painting a gradient and reading the midpoint: opaque black to white gives 127, opaque red
  to blue gives (128, 0, 127), transparent black to opaque white gives white at half alpha.
- `QGradient.InterpolationMode` (still exposed in 6.11, undocumented in the 6.12 docs) is Qt 4.5's private choice of
  premultiplied `ColorInterpolation` versus independent `ComponentInterpolation`. It has no colour-space notion and
  is not a public extension point we can rely on.
- `QColor.fromString` does not parse `oklab(...)`, `oklch(...)` or `color(display-p3 ...)`; those return an invalid
  colour. Parsing CSS colours would not help interpolation anyway.
- Qt Canvas Painter's gradient stops are hard-capped at 16 (`QCanvasGradient::setColorAt` prints "The maximum amount
  of color stops is: 16" and refuses the rest); no colour space on `QCanvasGradient`.
- A search of Qt's public issue tracker for `QGradient` + Oklab/colour space found no colour-space proposal; the
  nearest, QTBUG-68879, only asks to read a colour at an intermediate position. Upstream (approach A in the brief)
  would be a new public API needing JIRA, Gerrit, API review and a minor release, so it cannot be a dependency now.

## Verdicts on the approaches in `.tasks/22-native-oklab-gradients/task.md`

- **A — upstream Qt `setInterpolationColorSpace`:** the right long-term fix, not available in 6.11 or 6.12; a patch
  against Qt's raster table builder is a multi-month API process. Not started (needs Neal's go; nothing submitted).
- **B — custom RHI shader doing Oklab per pixel:** exact and removes the stop cap on Canvas, but Canvas-only; the
  QPainter tier stays default on lev and would still need a separate solution. Not needed while C/E meets the
  tolerance and the QPainter path is the default.
- **C — bake the ramp and feed an image/texture:** Qt's raster engine already builds a lookup table from stops; a
  better table is what E produces. A texture brush only helps if the table is too coarse; with adaptive stops the
  table is accurate, and radial/conical need the parameter computed anyway. Superseded by E for now.
- **D — one `OkGradient` facade mirroring the future Qt API:** built (`lib/ui/colors/okgradient.py`). It subclasses
  `QLinearGradient`/`QRadialGradient`/`QConicalGradient` so it drops into every Qt call site, keeps authored stops,
  exposes `setInterpolationColorSpace('oklab'|'srgb')`, and has one LRU cache for baking. When Qt grows the property
  only this file changes.
- **E — adaptive subdivision by Oklab error:** built in `oklch.adaptive_stops`. A segment keeps its authored ends
  and adds a stop only where Qt's sRGB chord strays from the Oklab curve by more than `ADAPTIVE_TOLERANCE` (0.0075,
  measured output < 0.01 Oklab distance). A Canvas budget (`limit=16`) splits the worst remaining error first.
  `oklab_stops(steps=16)` stays as the dense reference in tests.

## Implementation

- `lib/ui/colors/oklch.py`: `adaptive_stops`, `interpolate_stops` (models Qt's premultiplied sRGB chord), `delta_e_ok`,
  and the budgeted reduction used when a gradient has more authored stops than Canvas can hold. `oklab_stops` is
  unchanged as the reference.
- `lib/ui/colors/okgradient.py`: `OkGradient` mixin + `OkLinearGradient`, `OkRadialGradient`, `OkConicalGradient`;
  `setColorAt`/`setStops` record authored stops and rebake through `bake_stops`, one `lru_cache(maxsize=2048)` keyed
  by space, stops and limit. `srgb` mode is exactly Qt's own stops.
- `lib/ui/colors/gradient.py`: plot gradients (`QtGradient`), `gen_gradient_image` and `toQConicalGradient` use the
  facade; `setStops` recognises a facade and keeps authored stops, with an adaptive fallback for plain Qt gradients.
- `lib/ui/colors/backdrop.py`: `linearGradient` returns an `OkLinearGradient`.
- `lib/ui/frontends/PySide/canvas/shim.py`: an `OkGradient` supplies `bakedStops(MAX_STOPS)` (16); plain Qt
  gradients keep the sRGB `reduceStops` fallback, now through the same cache. Lossy reporting only fires when
  authored stops themselves exceed 16.

## Measured stop counts and quality

All 17 built-in `Gradient` presets, authored stops → stops handed to Qt (old 16-per-pair `oklab_stops` vs adaptive):

| Preset | Authored | Old | New | Canvas (≤16) |
|---|---|---|---|---|
| TemperatureGradient | 11 | 161 | 11 | 11 |
| RipeMalinkaGradient | 11 | 161 | 21 | 16 |
| PrecipitationRateGradient | 10 | 145 | 10 | 10 |
| FabledSunsetGradientLux | 7 | 97 | 18 | 16 |
| UVIndexGradient | 6 | 81 | 10 | 10 |
| WindSpeedGradient | 6 | 81 | 6 | 6 |
| RainbowDefault | 4 | 49 | 20 | 16 |
| **17 presets total** | — | **1265** | **189** | **166** |

Worst Oklab distance of the adaptive ramp from the float64 `mix_oklab` reference over 101 samples: black→white
0.0060 (10 stops), red→green 0.0048 (9), blue→yellow 0.0064 (10), red→blue 0.0067 (9). A 100-authored-stop curved
weather ramp reduced to Canvas's 16 stops stays within 0.0023. Midpoints: black/white renders sRGB 99 (not 128),
red→green renders (208, 168, 0) not the sRGB (128, 128, 0), blue→yellow keeps chroma 0.077.

Tests: `tests/ui/test_oklab_gradient.py` (25 tests) covers golden sampled output, Qt render vs baked model, midpoint
character, alpha straight-mix, `srgb` exactness, the facade/cache, radial/conical/spread, HiDPI ratio 2, the Canvas
shim path and 100→16 stop budget, and a comfort-temperature PNG round trip. Rendering `starter.levity` through
`docs/design-references/starter/render.sh` looked correct (background and line gradients, no banding).

## Open questions

- Whether to add OKLCH / `srgb-linear` / `display-p3` interpolation to the facade (Oklab and sRGB are implemented;
  the Qt-shaped API leaves room). OKLCH needs a hue-wrap rule before it is worth exposing as a dashboard setting.
- Whether Phase 2 (ramp texture / shader brush on Canvas) is worth it on lev once adaptive stops already reach the
  tolerance with ≤16 stops for the shipped presets; only gradients with >16 authored stops lose detail on Canvas.
- Upstream Qt: if Neal wants approach A pursued, the raster table builder change is the smallest slice, but it is a
  new public API and cannot land before 6.13/6.14.
