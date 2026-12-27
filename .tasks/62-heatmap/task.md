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

# Heatmap

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
A grid of small squares, one per day (weeks across, weekdays down), coloured by a value: steps walked, hours slept, whether the plants were watered, rain per day, power used. Or hours of day against days of week, to show when something happens. Streaks and gaps show up as texture.

## Is it new?
Yes. Nothing draws a calendar grid, and the `marks` display has no cell style (a `cells` style would suit the Ink look). The hard part is not the drawing but the **daily aggregate**: each cell is `sum`, `avg`, `max` or `count` of a key over one day, from the time-series store.

## Board file
```yaml
- type: heatmap
  geometry: {x: 4%, y: 30%, width: 92%, height: 38%}
  key: garden.watered            # per day
  days: 180
  value: max                     # sum | avg | max | min | count | last
  scale: $series-1               # a sequential ramp in one hue; `comfort` for a centred scale
  layout: calendar               # calendar | hour-by-day
  week-start: monday
  months: true                   # month labels
  today: outline
  empty: hollow                  # a day with no data
```

## Data it needs
A daily aggregate query against the history store (InfluxDB, QuestDB, SQLite): `aggregate(key, bucket=1d, fn, range)`. Confirm the history layer has a bucketed query; if it does not, that is the first piece to add, and it also feeds graphs. A key with fewer days than asked draws only the days it has (left to right, newest on the right).
Health and habit data is private: examples and tests use made-up garden or build-count data, and the item never writes values to logs.

## What it reuses
The time-series read path from graph backfill, theme sequential scales, the `[Comfort]` range for centred scales, `time-axis` for the hour-by-day layout.

## Two sizes
- **Across the room:** squares large enough to show texture only; today's square outlined; one streak figure ("12 days") beside it.
- **Up close:** month labels, weekday letters, the scale legend ("less, more"), today's value, current and longest streak.

## Empty and stale
- **Missing day vs zero day:** different. Missing is a hollow cell; zero is the lowest colour. Today, still in progress, is drawn at reduced opacity until the day ends.
- **No history at all:** an empty grid outline with "collecting".
- **Stale:** today's square dims; past days are facts and do not change.

## Done when
Aggregation tests on a fixture series (day boundaries in the configured time zone, DST days); both layouts render; streak numbers match the fixture; docs and design-guide row.

## How to check
Render 30, 180 and 365 days at both sizes; a fixture with gaps; compare today's cell against the key's live value.
