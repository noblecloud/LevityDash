# Task 22 log — native Oklab gradient interpolation

## Research verdicts (2026-12-31)

- **Qt 6.11.1 / 6.12.1:** no interpolation colour space on `QGradient`. Stops mix in premultiplied sRGB; the only
  `InterpolationMode` is Qt 4.5's private premultiplied-vs-component choice. `QColor.fromString` rejects
  `oklab()`/`oklch()`; Canvas gradients remain capped at 16 stops. No Qt JIRA/Gerrit colour-space proposal found
  (QTBUG-68879 is only an intermediate-colour lookup).
- **A (upstream Qt):** right long-term fix, unavailable now; not started (needs Neal's go, API review, a minor release).
- **B (RHI shader per pixel):** exact and lifts Canvas's cap, Canvas-only; QPainter stays default on lev. Deferred.
- **C (baked image ramp):** the raster engine already builds a stop table; E makes that table accurate. Superseded.
- **D (OkGradient facade):** built in `src/LevityDash/lib/ui/colors/okgradient.py`; Qt-shaped API, authored stops,
  one cache; when Qt grows the property only this file changes.
- **E (adaptive stops by Oklab error):** built in `oklch.adaptive_stops`; keeps authored stops, adds stops only where
  the Oklab curve bends away from Qt's sRGB chord (measured error < 0.01), and spends Canvas's 16-stop budget on the
  worst error first. `oklab_stops(steps=16)` stays as the dense test reference.

## Result

17 built-in presets: **1265 → 189 stops** handed to Qt (166 after Canvas's 16-stop cap); `TemperatureGradient` 161 → 11.
All call sites (`gradient.py`, `backdrop.py`, Canvas shim) go through the facade. Full write-up, numbers, tests and
open questions: `docs/reviews/native-oklab-gradients.md`.
