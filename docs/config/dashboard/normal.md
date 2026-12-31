# Is this normal?

Today's value placed among what it usually is, in words and in a small picture: "Warm ↑", "Usual →", "Cold ↓", or a strip from the 10th to the 90th percentile with a tick at the median and a dot for now. It works for any key with saved history, not only the weather.

![The usual-range badge and strip at two sizes for a cold, usual and very warm reading, and one still learning](../../design-references/normal.png)

Made-up example: `docs/design-references/normal.levity` with scenario `normal`, rendered by `docs/design-references/starter/render.sh docs/design-references/normal.levity normal.png normal`.

Three [expression functions](expressions.md#history) make the comparison, and two presets draw it. The functions read the key's own history in the [saved time-series store](../plugins.md#daily-totals-and-percentiles), so a new install starts with weeks rather than years and the comparison says so while it learns.

## Presets

### `normal-badge`

One line of words with an arrow. The box size sets the size: across the room it is one word and an arrow ("Usual", "Warm", "Very warm", "Cool", "Cold"), and up close it can sit over the strip. A usual reading is muted; an unusual end takes its colour from the theme's `$temperature` scale through `anomaly(...)`. It hides while the scope holds fewer than `min_samples` samples.

```yaml
- preset: normal-badge
  props: {key: environment.temperature.temperature, scope: season}
  geometry: {x: 25%, y: 20%, width: 17%, height: 13%}
```

| Property | Default | What it does |
|---|---|---|
| `key` | `environment.temperature.temperature` | The reading to compare |
| `scope` | `season` | `season`, `hour` or `weekday-hour` |
| `min_samples` | `14` | Scope samples needed before the badge shows |
| `stale_after` | `1h` | A reading older than this dims the badge; it is never compared as if current |
| `words` | `true` | Show the word badge |
| `numbers` | `false` | Show the percentile (0 to 100) instead; pair with `words: false` |
| `very_high_word`, `high_word`, `usual_word`, `low_word`, `very_low_word` | `Very warm`, `Warm`, `Usual`, `Cool`, `Cold` | The five words, for the top 5%, upper quarter, middle half, lower quarter and bottom 5% |
| `font`, `weight`, `usual_color` | `$display`, `Bold`, `$muted` | Type and the usual word's colour |

To show words across the room and a number up close, put `words: false` and `numbers: true` on the close instance.

### `normal-bar`

A thin distribution strip: the 10th to 90th percentile as a soft band, the median as a tick, and a dot for the reading now (coloured by its anomaly). The bar needs a fixed scale, so give `min` and `max` the range to draw. With too little history it shows "learning, 9 of 14 days" and no invented percentile. An old reading dims.

```yaml
- preset: normal-bar
  props: {key: environment.temperature.temperature, scope: season, min: 50, max: 70}
  geometry: {x: 25%, y: 52%, width: 17%, height: 9%}
```

| Property | Default | What it does |
|---|---|---|
| `key` | `environment.temperature.temperature` | The reading to place |
| `scope` | `season` | `season`, `hour` or `weekday-hour` |
| `min_samples` | `14` | Scope samples needed before the strip draws; below it, the learning count shows |
| `min`, `max` | `0`, `100` | Bottom and top of the bar's scale |
| `stale_after` | `1h` | An old reading dims the strip |
| `band_color`, `median_color`, `track_color` | `$info`, `$muted`, `$rule` | Colours of the band, median tick and track |
| `track_weight` | `12%` | Thickness of the track and band |
| `font` | `$body` | Font of the learning text |

## The expressions

The presets are built from these functions; use them directly in `when:`, colours and readings.

| Function | Result |
|---|---|
| `percentile(key, scope)` | Where the key's current value falls, 0 to 100, among the scope's values |
| `typical(key, scope)` | The median of the scope, in the key's unit |
| `p10(key, scope)`, `p90(key, scope)` | The 10th and 90th percentiles, in the key's unit |
| `spread(key, scope)` | The gap from the 10th to the 90th percentile (`p90 - p10`), in the key's unit |
| `anomaly(key, scope)` | The current value minus the typical value, in the key's unit (a change for a temperature) |
| `basis(key, scope)` | How many samples the scope held, even below `min_samples` |

Scopes are `season` (the same date, 15 days either side, in every stored year), `hour` (the same hour of day over the last 30 days) and `weekday-hour` (the same weekday and hour over the last 52 weeks). The comparison functions return nothing below `min_samples` (14 unless a call sets another, as in `percentile(a.b, season, min_samples=20)`); `basis()` always answers so a sentence can say "based on 41 days". The functions are unit-aware: a Celsius key and a Fahrenheit display agree. Full syntax and examples are in [Value sources](expressions.md#history).

```yaml
- type: text
  text: Very warm
  when: 'percentile(environment.temperature.temperature, season) > 90'
```

## Empty and stale

- **Too little history:** the badge hides; the strip shows the learning count. No function gives a made-up percentile.
- **Key stale:** the badge and strip dim and do not treat the old reading as current.
- **No value:** the badge hides and the strip stays in its learning state if the scope has too few samples, otherwise its dot hides.
