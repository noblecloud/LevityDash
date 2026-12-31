# Heatmap

`type: heatmap` draws a grid of small squares coloured by a daily aggregate from the history store: one square per day (weeks across, weekdays down) or one square per weekday and hour (`hour-by-day`). Steps walked, hours slept, days the plants were watered, rain per day, power used: streaks, dry spells and gaps show up as texture.

![Heatmap: 365, 180 and 30 made-up garden days at close and room sizes, an hour-by-day grid and a key still collecting](../../design-references/heatmap.png)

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

A full board is `docs/design-references/heatmap.levity` (scenario `heatmap`; the frozen time is `2026-10-07T15:40:00`, the last day of its history):

```bash
poetry run python src/LevityDash/devtools/render_dashboard.py out.png \
    --levity docs/design-references/heatmap.levity --scenario heatmap \
    --size 1440x900 --scale 2 --freeze-time 2026-10-07T15:40:00
```

It holds the same made-up key at 30, 180 and 365 days in both sizes (`heat-30-close`, `heat-30-room`, `heat-180-close`, `heat-180-room`, `heat-365-close`, `heat-365-room`), an hour-by-day grid (`heat-hours`) and a key with no history (`heat-collecting`). Render any one alone with `render_widget.py --name NAME --levity docs/design-references/heatmap.levity --scenario heatmap --freeze-time 2026-10-07T15:40:00`.

## Data

Each cell is one bucket from the history store, queried in the background with `history.aggregateInBackground(key, bucket, value, start, end, zone)` (`lib/plugins/history.py`). The query covers `days` days ending today and `value` picks the aggregate: `sum`, `avg`, `min`, `max`, `count` or `last`. A completed day is cached per key and day by the store, so a refresh only reads today; the item refreshes once a minute while visible. Values come back in the key's own unit.

- Day and hour boundaries follow the configured time zone (`[Location] timezone`), including 23- and 25-hour daylight-saving days.
- **Missing is not zero.** A bucket with no samples is absent from the query and draws as a hollow cell; a bucket whose value is `0` is present and draws in the lowest colour.
- A key with fewer days of history than `days` draws only the days it has, left to right, newest on the right. A missing day inside that span is a hollow cell.
- The key's live value is read with `openCurrent`; up close, "today" shows that live value when there is one, else today's bucket.

`layout: hour-by-day` asks for hourly buckets (`bucket=1h`) over the same `days` window and averages them into seven weekday rows by 24 hour columns: each square is the mean of that weekday-hour over the window, so the pattern of "when" shows even when individual days vary. Hour columns are local clock hours 0 to 23.

Privacy: a heatmap key may be health or habit data. Examples, scenarios and tests use made-up garden counts, and the item never writes values to the log.

## Layouts

| Layout | Grid | Reads |
| --- | --- | --- |
| `calendar` (default) | Weeks across, seven weekday rows down; one square per day | Daily totals: `bucket=1d` |
| `hour-by-day` | Seven weekday rows, 24 hour columns (0–23) | Hourly buckets averaged over the window: `bucket=1h` |

`week-start: monday` (default) or `sunday` moves the weekday rows and the calendar's column breaks. `days` is how far back the window reaches, ending today (1 to 1000).

## Colour and scales

`scale` is one of:

- **A colour token**: `$series-1` (default), `$series-3`, `$accent`, ... A sequential ramp in that one hue from a dark mix with `$background` (low, a little above the background) to the full colour (high). The domain is the data range, anchored at zero when values are non-negative, so a zero day sits at the lowest colour.
- **A theme scale or named gradient**: `$load`, `$temperature`, `TemperatureGradient`, a mapping `{0: $good, 60: $warn, 85: $bad}`, or any gradient stops. The stops keep their own values as the domain.
- **`comfort`**: the temperature scale (`$temperature`) with its neutral band following `[Comfort]` of the config; unit-pinned stops convert to the unit the history returns. A centred scale, blue below the comfort range and warm above it.
- **Stops written in place**: `{0: '$bad', 5: '$warn', 12: '$good'}` or a list of `[value, colour]` pairs.

The ramp is mixed in Oklab and colours are read from the active theme, so a theme swap recolours the grid. Up close a **`less` … `more`** legend shows five steps of the scale.

## Two sizes

`detail: auto` (default) follows the dashboard's `density`; `detail: room` or `detail: close` forces one.

| Size | What it shows |
| --- | --- |
| `room` | The squares large enough for texture, today's square outlined, and one streak figure (`12 days`) beside the grid. No labels or legend. |
| `close` | Month labels across the calendar, weekday letters down the side, hour labels every three hours for `hour-by-day`, the `less … more` legend, today's value, current streak and longest streak. |

Sizes are shares of the item's box, never pixels: the cell size is solved from the columns and rows that fit.

## States

- **Loaded**: at least one day (or hour) has a value; cells and summaries draw.
- **Collecting**: no history at all for the key in the window. The grid outline draws hollow with `collecting` over it; nothing is invented and no summary is drawn. This is also what shows while the first query runs.
- **Today, in progress**: today's square is drawn at reduced opacity until the day ends. `today: outline` (default) rings it in `$accent`; `today: none` leaves the ring off.
- **Stale**: when the live reading has not renewed for `stale-after` (default `15m`; `null` or `0` never stales), today's square dims further and up close `stale 25 min ago` appears. Past days are facts and do not change.
- **Missing vs zero**: `empty: hollow` (default) draws a day with no data as an outline; `empty: blank` leaves the position empty. A zero day is always a filled square in the lowest colour.

## Streaks

The streak counts consecutive days that have a reading in the grid, ending today for the **current** streak and the longest run anywhere for **longest**. A missing day breaks a run; a zero day counts as a reading (it is a real value). For `hour-by-day`, a day counts when any hour of it has a bucket. Up close both figures show; across the room only the current streak does.

## Properties

| Property | Default | Meaning |
| --- | --- | --- |
| `key` | none | The key whose history is drawn. Required for data; a missing key shows `collecting`. |
| `days` | `180` | Days back to draw, ending today (1 to 1000). |
| `value` | `'max'` | Daily (or hourly) aggregate: `sum`, `avg`, `min`, `max`, `count`, `last`. |
| `scale` | `'$series-1'` | Colour token ramp, theme scale, `comfort`, or gradient stops. |
| `layout` | `'calendar'` | `calendar` or `hour-by-day`. |
| `week-start` | `'monday'` | `monday` or `sunday`. |
| `months` | `true` | Month labels above the calendar, up close only. |
| `today` | `'outline'` | `outline` rings today's square; `none` draws it bare. |
| `empty` | `'hollow'` | `hollow` or `blank` for a day with no data. |
| `detail` | `'auto'` | `auto`, `room` or `close`. |
| `stale-after` | `'15m'` | Age without a fresh live reading before today's square dims; `null` or `0` never stales. |

## Tests

`tests/ui/test_heatmap.py` covers setting parsing, calendar week alignment for both week starts, keys with fewer days than asked, missing vs zero cells, DST day boundaries through the history store, streaks, month-label thinning, the hour-by-day average and row order, value formatting, both sizes, today's reduced opacity and stale dimming, the collecting state, the ramp/comfort/custom scales, the scenario and the real history store with the fixture's gaps.
