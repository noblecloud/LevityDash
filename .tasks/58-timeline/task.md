---
status: TODO
priority: normal
depends_on: [41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-27T16:00:00Z"
---

# Timeline

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
A strip of time with things laid out as blocks: meetings, a washing cycle, a printer job, the school run, rain windows, daylight, the cheap-power hours. A "now" line moves across it; the past is dimmed. Horizontal for a wide strip, vertical for a side column.

## Is it new?
Yes. `graph` has a `strip` plot (a row of marks, one per sample) and a `band` plot, but they draw one value per sample, not events with a start and an end that may overlap. The `time-axis` setting that aligns items to a graph's time axis already exists: use it so a timeline can sit exactly under or over a graph and share its hours.

## Board file
```yaml
- type: timeline
  geometry: {x: 2%, y: 74%, width: 96%, height: 16%}
  window: {hours: 12, offset: -1}       # an hour of past, eleven ahead
  time-axis: main-graph                 # optional: align to a named graph
  lanes: auto                           # overlapping events stack in lanes
  sources:
    - {prefix: cal, color: $series-1}               # slots cal.N.start, .end, .title, .kind
    - {ranges: 'precipitation.hourly > 0.2', color: $info, title: Rain}   # from a series
    - {daylight: true, color: $faint}
  now: {line: true, label: false}
```
Event slots: `<prefix>.N.start`, `.end`, `.title`, `.kind`, `.all_day`, plus `<prefix>.count`.

## Data it needs
Event slots (calendar task 31, printer 36, appliance sources) or a series turned into ranges by an expression (rain windows, price bands). The `ranges:` form needs the series history/forecast the graph already reads, so it is cheap and shows weather without a new plugin.

## What it reuses
`time-axis` alignment, the graph's hour ticks and day names, `band`/`stack` styling, `change-animation` for a block that moves, theme colours, `$series-1..6`.

## Two sizes
- **Across the room:** blocks and the now line only. The *next* event's title is the one label, large, with "in 40 min".
- **Up close:** every block with its title (elided to fit), start and end ticks, and all-day items in a strip above.
Blocks under a minimum width merge into a count ("+3") rather than drawing as slivers.

## Empty and stale
- **No events:** the axis and now line stay (a quiet strip tells you the day is free); optionally "Nothing planned".
- **Never loaded:** placeholder glyph.
- **Stale:** the blocks dim and a "synced 25 min ago" label shows; the now line continues, because time still passes.
- A block that has ended is dimmed, not removed, until it leaves the window.

## Done when
Overlap packing is tested (3 overlapping events, back-to-back events, an event that crosses the window edge); a `ranges:` source from a series draws; the strip lines up under a graph with `time-axis`; docs and design-guide rows.

## How to check
Scenario with six events, two overlapping, one all-day, one across midnight; render at both sizes with the now line at three times; check pixel alignment with a graph above it.
