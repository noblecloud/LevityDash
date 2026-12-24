# Widgets

Small boards that each do one job and fill the window they are in: a corner of a second screen, a small tablet, or a card inside a bigger dashboard. Each is a preset (`src/LevityDash/resources/presets/widget-<name>.yaml`) and a short dashboard here that puts it on the sky, full window.

| Widget | Shows | When there is nothing to show |
|---|---|---|
| `now` | Outside temperature made of the weather (snow, rain water, wind, cloud, else plain), with feels, high and low | "No reading" |
| `clouds` | Cloud cover in cloud letters, low, mid and high layers, the next 24 hours as a soft bank | "Clear" under 5% cover |
| `rain` | Rain rate, or today's or tomorrow's total, in water letters, two more readings, and the next 24 hours as bars | A large "Dry" and when rain is next |
| `snow` | Snow depth in snow letters, or "Snow" while it first falls, with the freezing level and the low | A large "No snow" and whether any comes within 24 hours |
| `wind` | Wind speed in wind letters inside a compass ring, with direction and gust | "Calm" under 3 mph, "No data" without a reading |
| `terrarium` | A terrarium's humidity in moss letters, with temperature, dew point and the last 24 hours | See the preset file |
| `neon-clock` | The time in neon tube, with the day and date | A clock always has the time |
| `outside` | One or two words for what to take outside, from the next 12 hours | "Check the sky" without a forecast |
| `overhead` | The nearest aircraft, its type, a bearing needle, height and distance | "Clear skies" |

## Open one

```sh
LevityDash --dashboard docs/design-references/widgets/now.levity
```

## Use one inside a dashboard

Give the preset a box. Its contents are sized relative to that box. In a box at least 1.5 times as wide as it is tall, `now`, `clouds`, `rain`, `snow`, `wind` and `overhead` move their readings beside the number.

```yaml
- preset: widget-rain
  geometry: {x: 0%, y: 0%, width: 33%, height: 50%}
```

The weather widgets are drawn for `background: sky`. Their captions share the `global.cap` size group and their small numbers `global.detail`, so several widgets on one dashboard read at matching sizes.
