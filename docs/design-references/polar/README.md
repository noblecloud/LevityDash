# Before and after: the wind polar plots

`polar-dashboard.levity` rendered from the same seed and scenario, before and after the
polar restyle. Each board shows the wind rose, the wind trail and the 24 hour temperature clock,
so one pair covers all three plots at a given size.

```sh
PYTHONPATH=src QT_QPA_PLATFORM=offscreen python src/LevityDash/devtools/render_dashboard.py OUT.png \
  --levity docs/design-references/polar-dashboard.levity \
  --seed src/LevityDash/devtools/design-seed --scenario polar-day --size 1680x1000 --freeze-time default
```

- `rose-trail-clock-1680-{before,after}.png` — 1680×1000, the board's everyday size.
- `rose-trail-clock-2880-{before,after}.png` — 2880×1800, a wall display.
- `rose-trail-clock-1680-vivid-facing.png` — the opt-in `style: vivid` look with `facing: S` (south
  at the top), which is not the default.

The labels are sized from the plot's radius, so the same proportions hold at both sizes. The
default is the plain look; `vivid` only adds a glow under the petals and the trail.
