---
status: DONE
priority: low
depends_on: [51]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Ranking

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
The biggest few of a set, sorted, with a bar behind each: what is using the most power, which room is warmest, the top processes, the busiest sensors. When the order changes the rows glide past each other.

## Is it new?
**Mostly a preset on top of one small container.** `bar-stack` and `readout-bar` draw a column of captioned bars but in the order you wrote them; `table` has no sort. The new piece is a `sorted-stack` container that orders its children by a key and animates the move (the `switch` and `band` code already animate between positions). Preset `ranking` is the stack plus bars.

## Board file
```yaml
- preset: ranking
  geometry: {x: 4%, y: 20%, width: 40%, height: 60%}
  props:
    limit: 5
    order: desc
    scale: shared               # shared | each | fixed
    rows:                       # a fixed set of keys ...
      - {label: Kitchen, key: power.kitchen}
      - {label: Garage,  key: power.garage}
      - {label: Office,  key: power.office}
    # ... or a changing set from numbered slots
    # prefix: system.process.top   (reads .N.name and .N.cpu)
    other: true                 # fold the rest into one "Others" row
```

## Data it needs
A fixed set of keys, or slots from a plugin (`system.process.top.N.*` exists today for `Host`; slots arrive pre-sorted, but the item sorts anyway because slot order is a plugin detail). Waits on task 51 for the slot-reading helper.

## What it reuses
`bar` / `readout-bar`, size groups so values align, the reorder animation, `change-animation` for numbers, unit-aware formatting.

## Two sizes
- **Across the room:** three rows, label and bar only, no numbers; the leader's bar is the accent colour.
- **Up close:** five to eight rows with the values, the change since a minute ago (an up or down tick), and "Others".

## Empty and stale
- Fewer than `limit` rows: draw only those; none: hide.
- A key with no value sorts last and shows an empty bar, not 0.
- Stale: the whole list dims; never re-sort on stale numbers (a frozen list that moves is a lie).
- Ties keep their previous order (no flicker).

## Done when
Order changes animate without a row ever being drawn twice; ties are stable; `scale` modes tested; with 30 slots only `limit` are drawn; docs page, design-guide row.

## How to check
A scenario that swaps the leader every few seconds; capture frames mid-swap; assert no overlapping row text in the stills.
