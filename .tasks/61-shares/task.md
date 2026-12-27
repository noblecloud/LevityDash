---
status: TODO
priority: low
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-27T16:00:00Z"
---

# Shares

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
How a total divides: where the grid's power comes from (solar, wind, gas), what fills a disk, how the day's hours were spent, a household's use by room. One bar or one ring, cut into labelled coloured slices.

## Is it new?
**No: an option on `bar` and a ring variant.** `bar` already has `zones`, `fill`, `segments` and `pips` for one value; what it cannot do is stack several keys in one track. Add `shares:` to `bar` (a list of keys that stack end to end) and a `ring` form that reuses the gauge arc for the same data. It is a display, not a new family.

## Board file
```yaml
- type: realtime.bar
  geometry: {x: 4%, y: 40%, width: 60%, height: 8%}
  display:
    shares:
      total: sum                       # sum | a key holding the whole
      min-slice: 4%                    # smaller slices fold into "Other"
      items:
        - {label: Solar, key: grid.mix.solar, color: $series-1}
        - {label: Wind,  key: grid.mix.wind,  color: $series-2}
        - {label: Gas,   key: grid.mix.gas,   color: $series-3}
    labels: auto                         # none | auto | legend
```
For a ring: the same `shares:` on a `realtime.gauge` with `arc:` set.

## Data it needs
Several non-negative keys in one unit. A source that publishes percentages must publish whole numbers (conventions: 45.8 for 45.8 %). Task 44 (power grid) and 45 (home energy) are the first sources. Negative values are rejected and logged once (a battery can charge or discharge: that is the `flow` item, task 63).

## What it reuses
Bar track and rounded caps, `segments`/`gap`, gauge arc code, theme `$series-1..6` (colour-blind safe order), `change-animation` for numbers, `matchingGroup` for labels.

## Two sizes
- **Across the room:** at most five slices, no text, largest slice first, the dominant one labelled with a big percentage.
- **Up close:** all slices, labels on slices wide enough else a legend line below, values with units.
Slice order is stable (by declaration) unless `sort: desc` is set, so colours do not shuffle.

## Empty and stale
- **All values missing:** an empty outlined track.
- **Some missing:** draw the known slices, mark the rest as a hatched "unknown" piece, and say "2 not reporting" at the up-close size; never silently renormalise to 100 %.
- **Stale slice:** that slice dims.

## Done when
Slices sum to the track; `min-slice` folding works; `total` as a key leaves a gap for "unreported"; ring and bar agree for the same data; docs added to `bar.md`, design-guide row.

## How to check
Render one dataset as bar and ring at both sizes, with one missing key, one tiny slice and one stale slice.
