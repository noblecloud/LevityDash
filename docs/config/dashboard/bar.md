# Bars

A bar shows one value on a straight track. It is the same idea as a gauge: a value, a range, zones, a fill, markers, ticks and labels. The track is a line instead of an arc.

![Four bars: a progress bar at 97%, a battery at 90%, a segmented bar and a thermometer](../../_images/docs/bar.webp)

Use `type: realtime.bar`. It takes the key, the title and the geometry that every `realtime` item takes. Everything below goes under `display:`.

```yaml
- type: realtime.bar
  key: system.battery.charge
  title: false
  display:
    range: {min: 0, max: 100}
    caption: Charge
    fill: {color: zone}
    zones:
      - {to: 20, color: $bad, opacity: 0}
      - {from: 20, to: 50, color: $warn, opacity: 0}
      - {from: 50, color: $good, opacity: 0}
    value-label: {position: end, format: {precision: 0}}
```

Sizes are in pixels (`12px`) or a share of the bar's cross size (`20%`). The cross size is the height of a bar that lies down and the width of a bar that stands. Colors can be tokens (`$accent`, `$rule`) or raw values. A raw value wins.

## The four styles

| Style | How to get it | Look in |
|---|---|---|
| Progress | The default. | `docs/design-references/bars/bar-progress.levity` |
| Battery | `style: battery` | `bar-battery.levity` |
| Segmented | `fill: {segments: 10}` | `bar-segmented.levity` |
| Thermometer | `style: thermometer` | `bar-thermometer.levity` |
| Pips | `style: pips` | none |

`bar-day-range.levity` shows a range bar: the fill runs from today's low to today's high, with a pointer on the current value. `bar-showcase.levity` puts all of them on one dashboard.

## Shares: a total cut into slices

`shares:` stacks several keys end to end in one track, each a labelled coloured slice of one total. Give the bar no `key:`; the keys live under `shares.items`.

```yaml
- type: realtime.bar
  geometry: {x: 4%, y: 40%, width: 60%, height: 8%}
  display:
    shares:
      total: sum                       # sum | a key (or number) holding the whole
      min-slice: 4%                    # smaller slices fold into "Other"
      items:
        - {label: Solar, key: grid.mix.solar, color: $series-1}
        - {label: Wind,  key: grid.mix.wind,  color: $series-2}
        - {label: Gas,   key: grid.mix.gas,   color: $series-3}
      sort: desc                       # optional: largest first; default is declaration order
      stale-after: 15m                 # optional: a quiet source dims after this
    labels: auto                       # none | auto | legend
```

Values are non-negative numbers in one unit; a percentage source publishes whole numbers (42 is 42 %), and a percentage slice is shown as its share of the track. A negative value is rejected and logged once. Colours default to `$series-1..6`.

**Two sizes.** `labels: auto` follows the dashboard's `density`. Across a room (`room`) a bar keeps at most five slices, largest first, with no text except the dominant slice's big percentage. Up close (`near`; the default when no density is chosen) all slices show, wide slices carry their name and value inside the track, narrower ones go into a legend line below, and missing keys add `N not reporting`.

**Empty, missing and stale.** No readings at all draws an empty outlined track. Some missing draw the known slices plus a hatched `Unknown` piece (the average known slice, once per missing key), never a silent renormalisation to 100 %. With `total:` as a key, the space it leaves is a hatched `Unreported` piece; if that key has no reading yet the bar stays an empty track rather than guessing. A source quiet past `stale-after` keeps its last value, dims its slice and shows its age. `min-slice` folds small pieces into a grey `Other` slice; `sort: desc` puts the largest first (in `room` mode slices are largest first anyway).

**A ring** is the same `shares:` on a `realtime.gauge` with an `arc:`; the gauge's arc is the track and its weight sets the ring's thickness. Slices, labels and states are identical to the bar's; labels that fit ride the arc, and the rest sit in a legend in the hollow. A big dominant percentage sits in the centre across a room. The gauge's needle, ticks and single-value labels are hidden while `shares:` is set.

```yaml
- type: realtime.gauge
  geometry: {x: 20%, y: 10%, width: 60%, height: 60%}
  display:
    arc: {start-angle: 0, end-angle: 360, weight: 15%}
    shares:
      total: sum
      min-slice: 4%
      items:
        - {label: Solar, key: grid.mix.solar, color: $series-1}
        - {label: Wind,  key: grid.mix.wind,  color: $series-2}
        - {label: Gas,   key: grid.mix.gas,   color: $series-3}
    labels: auto
```

A made-up scenario with a missing key and a tiny slice is `docs/design-references/scenarios/shares.yaml`; the reference board is `docs/design-references/shares.levity`.

## Properties

### `shares: {total, min-slice, items, sort, stale-after}`

Cut the track into slices of one total. `items` is a list of `{label, key, color}`; `label` defaults to the key's last part and `color` to `$series-1..6`. `total` is `sum` (default), a number, or a key/expression holding the whole (its gap is `Unreported`). `min-slice` (default none) folds smaller slices into `Other`. `sort: desc` orders largest first; by default slices stay in declaration order, so their colours do not shuffle. `stale-after` (default `15m`) dims a slice whose source has gone quiet and shows its age. See [Shares](#shares-a-total-cut-into-slices) above for the states and the ring form.

### `labels: none | auto | legend`

Text on a shares bar: `none` draws no text; `auto` draws the dominant percentage across a room and, up close, names and values on wide slices with a legend line below; `legend` always draws the legend. Ignored without `shares:`.

### `orientation: horizontal | vertical`

A horizontal bar has its minimum at the left. A vertical bar has its minimum at the bottom. A thermometer always stands.

### `style: bar | battery | pips | thermometer`

`battery` draws a solid cell with a small terminal nub at the maximum end. There is no outline: the empty part is the track colour, or `$faint` at low alpha when the track has no colour, so it reads on a card or on the sky. The fill is the cell's own rounded shape cut off at the value. `pips` draws a row of rounded cells, five unless the fill or the track gives `segments`, and lights the first `round(share × count)` of them (at least one above the minimum). Both take `fill: {color: zone}` to colour by the zones, so a battery can stay grey and turn amber or red only when low (zones with `opacity: 0` set the colour without drawing a band). `thermometer` draws a tube that stands on a bulb. The scale starts where the tube meets the bulb.

### `range: {min, max}`

The same as on a gauge. The bar rounds the range the way a gauge does, so the ticks fall on round numbers.

### `track: {color, weight, cap, segments, gap}`

The track under the data. `weight` is a size (default 28% of the cross size). `cap` is `round` (default), `square` or `flat`. `color` defaults to `$rule`.

`segments` and `gap` cut the track into cells. A fill that has `segments` cuts the track the same way, unless the track says `segments: false`.

### `fill: {from, to, color, gradient, weight, cap, segments, gap, opacity, glow}`

The part of the track from `from` to `to`.

- `from` and `to` are numbers, keys or expressions. `from` defaults to the range minimum. `to` defaults to the value of the bar.
- `color: zone` uses the color of the zone where the fill ends. With `segments`, each cell uses the color of the zone at its middle.
- `gradient` is a gradient or a token such as `$temperature`. The gradient is laid along the whole track, so a fill shows only as much of it as it reaches.
- `cap` defaults to `round`. It is `flat` when there are `segments`, and in a battery or a thermometer.

A fill whose `from` or `to` comes from a key stays hidden until the key has a value.

### `zones: [{from, to, color, weight, opacity}]`

Colored bands on the track. A missing end is the end of the range. A zone with `opacity: 0` draws nothing but still gives its color to `fill: {color: zone}`.

### `markers: [{value, type, color, size, side}]`

Extra indicators, each at its own value. `value` is a number, a key or an expression such as `min(key, today)`. `type` is `line` (across the track), `notch`, `triangle`, `dot` or `knob` (a round raised disc sitting on the track, coloured `$surface` unless set; a channel's live value). `side` is `before` (above a lying bar, left of a standing one) or `after`. A marker with no value yet is hidden.

### `pointer: {type, color, size, side}`

A marker that follows the value of the bar, as a needle does on a gauge. It takes the same types as a marker.

### `major` and `minor`

Ticks. There are none unless you set them.

- `major: {interval, count, length, width, side, color, labels, format, size, every}`. `interval` is in the unit of the data. If you leave it out, the bar picks a round step that gives about five. `count` splits the range instead. `side` is `before`, `after` or `both`. With `labels: true` each tick has a number. The bar leaves out labels that would touch, unless you set `every`.
- `minor: {count, length, width, side, color}`. `count` is the number of steps in each major step (default 5).

### `value-label: {visible, position, align, size, color, format}`

The value as text. `position` is `end` (default), `start`, `above`, `below`, `left`, `right` or `inside`. On a standing bar, `end` is the top and `start` is the bottom. In a thermometer, `inside` is the bulb. `size` is the height of the text as a share of the cross size. `format` is the format of the unit, as on a gauge. Text on the track or in the bulb changes to dark or light so it stays readable.

### `unit-label: {visible, text, size, color}`

The unit word (`mph`) beside the value. It is off unless you set `visible: true`.

### `caption` and `sub-label`

Small text above and below the bar, at its start. Give a string, or `{text, value, format, size, color}`.

### `font`

A font family or a theme font token (`$mono`).

### `glow`

The same as on a gauge. The fill, the zones and the markers inherit it.
