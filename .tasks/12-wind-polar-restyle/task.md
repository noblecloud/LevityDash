---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-02T17:25:00Z"
updated: "2026-12-02T17:25:00Z"
---

# Make the wind polar graph look good and its labels readable

## Description

**Branch:** `feat/polar-wind-restyle`. Neal: the polar graph for wind "looks super cheap" and the labels are almost unreadable.

### Goal
Restyle the wind polar plot (rose, and the trail variant) so it looks polished, and make every label readable across the room. Because the clock plot shares the same polar engine, the label fix should apply to it too (see below).

### Context
- Engine: `src/LevityDash/lib/ui/frontends/PySide/Modules/Displays/polar/` (`draw.py`, `geometry.py`, `series.py`, `feed.py`, `item.py`, `glyphs.py`). Preset: `resources/presets/polar-card.yaml` (`plot: rose | trail | clock`, `gradient` stops, title). References: `docs/design-references/presets/polar-rose.levity`, `polar-trail.levity`, `polar-spread.levity`, `docs/design-references/polar-dashboard.levity`.
- The reference screenshot `../11-round-the-clock-card-nonsense/round-the-clock-1202.png` shows the clock variant on the display (bottom right card). Its problems are representative: the ring labels (3, 6, 9, 12, 15, 18, 21) and the radial value labels are tiny and low contrast against the dark card, the grid rings are faint, the data blob is a flat muted purple, and the centre number competes with the ring. Expect the wind rose to share those faults. Look at an actual wind rose render on the display (`ssh <display-host> curl -s localhost:8671/screenshot?scale=2 > shot.png`) before designing.
- Directions to consider (Neal dislikes over-designed; keep plain and well-aligned):
  - Labels: cardinal N/E/S/W large and bright (and intercardinals smaller), ring value labels at a readable size with enough contrast, and a halo or backing so they stay legible over the data. Follow the two readability sizes: one readable across the room, one for standing detail. Sizes relative to the plot radius (percent or em), never pixels; use the board's size groups where they exist.
  - Rose: filled petals with a speed gradient (neon, harmonized with the sky background, OKLCH), soft glow on the strongest petal, a clear "from" arrow or marker for current direction and speed, calm centre readout of current speed with units.
  - Rings: fewer, clearer speed rings with labels on one radial spoke; subtle but visible grid; no hairline strokes.
  - Respect the facing-direction setting once task 07 lands (do not build it here; keep orientation in one place so it is easy to hook).
- A restyle that changes the default look must be careful: label legibility and obvious defects are fixes and can change the default. A bolder redesign (glow, petal style) ships as an opt-in theme/preset param, not the default.

### Constraints and conventions
- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev`, branch off `dev`.
- Gate: `poetry run pytest` green, tests added (label placement/size maths at several plot sizes). Before/after full-colour PNGs at 1680x1000 and 2880x1800, rose and trail, plus the clock variant.
- Sizes relative, never pixels. New looks opt-in; fixes are not. Never commit coordinates. Apple containers only, never Docker.
- Push your branch and stop; do not merge to `dev` (AGENTS.md).

## Acceptance criteria

- [ ] Wind rose and trail labels are readable from across the room at the board's normal size (cardinals large, ring labels at the readable size, good contrast).
- [ ] All label sizes are relative to the plot radius; no pixel values.
- [ ] The clock plot's labels get the same fix.
- [ ] A visibly better wind rose, with the bolder styling opt-in and the default changed only for legibility fixes.
- [ ] Before/after PNGs at two sizes; tests for label sizing/placement.

## Notes

- 2026-12-02, Neal: wind polar looks cheap, labels almost unreadable. Not to be started until Neal says go (budget).
