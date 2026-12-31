# Timeline

`type: timeline` draws a horizontal or vertical strip of time with dated things as blocks: a meeting, a washing cycle, a printer job, rain windows, daylight, cheap-power hours. Overlapping events stack into lanes, a **now** line moves across the strip, and the past is dimmed. It reads numbered event slots, series conditions in `ranges:`, and sunrise/sunset for daylight.

![Timeline: a graph above two aligned strips at close and room sizes, a vertical side column, an empty strip and a never-loaded placeholder](../../design-references/timeline.png)

```yaml
- type: timeline
  geometry: {x: 4%, y: 36%, width: 60%, height: 19%}
  window: {hours: 12, offset: -1}       # an hour of past, eleven ahead
  time-axis: main-graph                 # optional: share a named graph's hours
  lanes: auto                           # overlapping events stack in lanes
  detail: close                         # close or room; auto follows the dashboard
  sources:
    - {prefix: cal, color: $series-1}               # slots cal.N.start, .end, .title, .kind, .all_day
    - {ranges: 'environment.precipitation.precipitation > 0.2', color: $info, title: Rain}
    - {daylight: true, color: $faint}
  now: {line: true, label: false}
```

A full board is `docs/design-references/timeline.levity` (scenario `timeline`; render with `render_dashboard.py` at `1440x900`, `--scale 2`, `--freeze-time 2026-10-07T15:40:00`).

## Sources

`sources` is a list; each entry draws independently and can share the strip.

| Source | Reads | Notes |
| --- | --- | --- |
| `{prefix: cal, color: $series-1}` | `cal.count` and `cal.N.start`, `.end`, `.title`, `.kind`, `.all_day` for `N = 1..count` | A numbered list of events, the same slot convention as the feed. `color` colours the blocks; `title` overrides their titles. |
| `{ranges: 'a.b > 0.2', color: $info, title: Rain}` | A series condition, evaluated by the polar feed's derived series | Each run of true samples becomes one block from the first sample's time to the sample after the run. `title` names the block; `color` fills it. |
| `{daylight: true, color: $faint}` | `environment.light.sunrise` and `environment.light.sunset` (`type: datetime`) | Daylight stretches behind blocks, one band per day across the window. |

The ranges expression must mention at least one series key and compare it to a number or another series, e.g. `'price.hourly < 0.15'` or `'environment.precipitation.precipitation > 0.2'`. An expression that names no key is rejected at load; a series that has not arrived yet simply draws nothing.

Event fields:

- **`start` and `end`**: date-time keys (`type: datetime`). An event with an end before its start, or no start, is skipped. An event with an end and no start cannot be placed unless it is all-day.
- **`title`**: a word or phrase; the block's label and the room-size header.
- **`kind`**: optional word (`meeting`, `task`, `home`); kept on the event for styling and future grouping, not drawn by default.
- **`all_day: true`**: drawn as a pill in a strip above the plot (also at the top of a vertical strip) across the whole local day, clamped to the window; close size only. `start`/`end` are optional for an all-day event.
- **`count`**: how many numbered slots are filled, `0..slots`. A missing count means the source has never loaded.

An event crossing either edge of the window is clipped to the window, not dropped; an event entirely outside it is dropped. An ended block stays in the window, dimmed, until it leaves the window.

## Window and alignment

`window: {hours: 12, offset: -1}` is the fallback time span: `offset` is in hours from now (negative goes into the past) and `hours` is its length. The default is 12 hours starting one hour ago.

`time-axis: main-graph` (or `{graph: main-graph, at: 0}` for the existing form) shares a graph's hour axis: the timeline takes the graph's left time, width and pixels per second instead of its own window, and follows it when the graph scrolls. The graph is found by its `name` in the dashboard, so the timeline and graph can sit in different containers. Without the graph placed yet, the timeline falls back to its `window` and the next layout pass binds the graph.

Close-size ticks and hour labels use the graph's style — `2p`, `4p`, `Thu` at midnight — aligned on local midnight and thinned to at most seven labels (two-hour steps on a 12-hour window). The timeline's time to x mapping is the graph's `timeToX`, so rain bars and event blocks share the same vertical line.

## Lanes

`lanes: auto` (default) packs overlapping events into the lowest free lane; back-to-back events (one ends exactly when the next starts) share a lane. A whole number (e.g. `lanes: 2`) caps the lanes and drops blocks that fall past the cap. The model's packer is shared by the strip and tested directly.

Blocks narrower than `minBlock` (default `1.5%` of the strip) merge into a `+N` count instead of drawing as slivers; a lone narrow block stays, because a count of one would hide it.

## Two sizes

| Size | What it shows |
| --- | --- |
| `room` | Blocks and the now line only, plus the **next** event's title as one large label with `in 40 min` under it (or `now` when only an event under way is left). No all-day strip or tick labels. |
| `close` | Every block with its title elided to fit, start and end ticks extending from the block, hour labels beneath the plot, and all-day items as a readable strip above. |

`detail: auto` (default) follows the dashboard's density; set `detail: close` or `detail: room` to pick one. `orientation: horizontal` (default for a wide box), `vertical` (a side column) or `auto` (follows the box's shape) rotates the time axis; the same sources, lanes and states apply.

Colours, fonts and spacing come from theme tokens: `$series-1..6`, `$info`, `$faint`, `$text`, `$muted`, `$surface`, `$accent`, and the `nowColor` override. Blocks are translucent so daylight shows through; ended blocks dim to 40% and stale blocks to 55%.

## States

- **Loaded**: events from at least one source; blocks and the now line draw.
- **Empty**: a slots source reports `count: 0` and no other source has events. The axis and the now line stay so the strip still says time is passing; `empty` (default `Nothing planned`) adds a muted note; `empty: null` draws only the axis and now line.
- **Never loaded**: no source has reported a value yet. A muted placeholder glyph (`placeholderIcon`) sits in the centre; no axis or now line.
- **Stale**: when a slots source's `reading_age(<prefix>.count)` is at least `stale-after` (default `15m`, parsed like `parseSeconds`; `null` or `0` never stales), blocks dim and a `synced 25 min ago` label appears. The now line keeps moving because time still passes. A source that never reports an age is never stale.
- **Ended**: blocks whose end is at or before now dim but remain until they leave the window.

## Properties

| Property | Default | Meaning |
| --- | --- | --- |
| `window` | `{hours: 12, offset: -1}` | Fallback span: `offset` hours from now and `hours` long; used unless a graph axis is bound. |
| `orientation` | `auto` | `horizontal`, `vertical`, or `auto` (follows the box's shape). |
| `detail` | `auto` | `close`, `room`, or `auto` (follows the dashboard density). |
| `lanes` | `auto` | `auto` for as many lanes as overlaps need, or a whole number to cap them. |
| `sources` | `[]` | List of `{prefix, color}` slots, `{ranges, color, title}` series conditions, or `{daylight, color}`. |
| `now` | `{line: true, label: false}` | Whether to draw the now line and its word. |
| `slots` | `24` | Most numbered event slots read per prefix. |
| `stale-after` | `15m` | Age without a fresh slots publish before blocks dim and the synced note appears; `null` or `0` disables staleness. |
| `empty` | `Nothing planned` | Muted words for the empty state; `null` hides them. |
| `minBlock` | `1.5%` | Share of the strip below which narrow blocks merge into a `+N` count. |
| `nowColor` | `$accent` | Colour of the now line and its label. |

## Expressions and data

- **Slots** come from the calendar plugin's numbered list (`cal.count`, `cal.N.*`) or any plugin that publishes the same numbered slots. The model reads slots through one function (`slotEvent`).
- **Ranges** use the polar feed's derived series: the same history/forecast the graph reads, with no extra plugin. A derived series is keyed like `price.hourly < 0.15`; the expression's inputs are the series keys.
- **Daylight** uses timestamp keys `environment.light.sunrise` and `environment.light.sunset` (as in the garden and sky scenarios). The item itself has no astronomy plugin dependency.

## Tests

`tests/ui/test_timeline.py` covers overlap packing (three overlapping events, back-to-back, an edge-crossing event), all-day clipping, series conditions becoming ranges, merging narrow blocks, daylight across days, the next-event words, settings validation, the scenario's six events (overlap, all-day, across midnight, rain series), both sizes and the vertical column, empty/loading/stale states, and `time-axis` sharing a graph's hours and pixel mapping. `tests/ui/test_time_axis.py` covers the bare graph-name shorthand for `time-axis`.
