---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-27T16:00:00Z"
---

# Target zone

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
Two readings plotted against each other on one small square, with a shaded area for "happy", a bright dot for now, and a fading trail for where it has been. Example (made up): a fish tank's water temperature against its pH, or a greenhouse's temperature against its humidity. You see it drifting toward the edge before either number looks bad on its own.

## Is it new?
Yes. `graph` is always time on one axis, and the `zone-dial` preset zones one value. The nearest existing code is the `polar` trail (`Displays/polar/series.py`, `item.py`), which already draws a fading trail of a path from history. Reuse its history read and fade; the axes are Cartesian.

## Board file
```yaml
- type: zone-plot
  geometry: {x: 6%, y: 10%, width: 36%, height: 60%}
  x: {key: tank.temperature, range: [18, 34], zone: [24, 28], title: Temp}
  y: {key: tank.ph,          range: [6.0, 8.0], zone: [6.8, 7.4], title: pH}
  trail: {hours: 12, fade: true}
  shape: ellipse           # rect | ellipse | custom (a list of points)
  heading: true            # an arrow and `zone-plot.eta` when the trend leaves the zone
```
Zones may be an expression or the board's `[Comfort]` range (for temperature), so the shaded area follows the user's setting.

## Data it needs
History of two keys on a common time grid. Samples arrive at different times; resample the trail to the slower key's interval (the `Series alignment` note in `data-model-spec.md` applies). If one key has no history yet, draw only the dot.

## What it reuses
Polar trail history and fade, the TSDB backfill path graphs use (task 04's fix), `$good`/`$warn`/`$bad`, the `[Comfort]` range, `change-animation` for the dot's value labels.

## Two sizes
- **Across the room:** the square, the zone and a big dot only. The dot is green inside, amber near the edge, red outside; the trail is a faint tail. No axes, no numbers.
- **Up close:** axis titles and ticks, both numbers at the dot, zone limits labelled, hourly ticks on the trail, and the time until it leaves the zone if it is heading out ("about 40 min").

## Empty and stale
- **One key missing:** the dot becomes a line along the axis that has a value, with "no pH" muted.
- **Both missing:** the zone outline alone.
- **Stale:** dot hollow and trail frozen, the zone stays.

## Done when
A scenario that walks out of the zone over a day; the ETA is within a few minutes on a straight-line drift; the zone follows `[Comfort]`; docs page and design-guide row.

## How to check
Render four stills along the walk (inside, near edge, out, back in) at both sizes; unit-test the ETA on a known line.
