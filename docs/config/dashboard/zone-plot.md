# Target zone

Two readings plotted against each other on one small square, with a shaded area for "happy", a bright dot for now, and a fading trail of where the pair has been. A fish tank's temperature against its pH, a greenhouse's temperature against its humidity: you see it drifting toward the edge before either number looks bad on its own.

```yaml
- type: zone-plot
  geometry: {x: 6%, y: 10%, width: 36%, height: 60%}
  x: {key: tank.temperature, range: [18, 34], zone: comfort, title: Temp}
  y: {key: tank.ph,          range: [6.0, 8.0], zone: [6.8, 7.4], title: pH}
  trail: {hours: 12, fade: true}
  shape: ellipse            # rect | ellipse | a list of [x, y] points
  heading: true             # arrow and an ETA when the trend leaves the zone
  detail: auto              # auto follows dashboard density; room | close forces one
  stale-after: 15m
```

## The readings

`x` is the horizontal reading and `y` the vertical one. Each is a mapping:

| Key | What it does |
|---|---|
| `key` | The key or expression to read. Both keys need history on a common time grid. |
| `range` | `[low, high]` for the axis. Left out, the scale fits the trail, zone and current value with a little padding. |
| `zone` | `[low, high]` for the happy area, `comfort` to follow `[Comfort]` of the config, or a list of two numbers/expressions. `comfort` is converted to the axis' unit (F, C or K) from the temperature the key reports; if the axis has not reported yet it uses `[Units] temperature`. |
| `title` | The axis' name. Defaults to the key's last part, capitalized. |
| `decimals` | Digits after the point for numbers on this axis (0 to 6). Left out, it follows the range's width. |

The trail is both keys resampled onto the slower key's interval over the last `hours` (default 12), up to now. `fade: false` draws one even line instead of a tail thinning toward the past. If one key has no history yet, the dot is still drawn; with both histories missing, only the zone outline is drawn.

`zone` may be written as expressions of keys (`[tank.low + 1, tank.high - 1]`), which are read as live values so the shaded box moves with them. `[Comfort]` is the usual way to make a temperature zone follow the user's setting:

```yaml
x: {key: tank.temperature, range: [52, 78], zone: comfort, title: Temp}
```

## Shape

`shape: rect` (the default) draws the zone as the box between the two zone ranges. `shape: ellipse` draws the ellipse that fits inside that box. A list of `[x, y]` points, in the axes' own units, draws a custom polygon:

```yaml
shape: [[18, 6.9], [26, 6.9], [30, 7.1], [26, 7.3], [18, 7.3]]
```

For a custom shape, the polygon is the zone: the dot's state and the ETA follow its boundary rather than `x.zone`/`y.zone`. The `x.zone`/`y.zone` limits are still the ones labelled on the axes when they are set.

## Colour and the states

The zone is shaded in the theme's `$good`. The dot uses the same token scale, but shape and fullness carry the state too, so the `mono` theme (good, warn and bad are greys) still reads:

| State | Dot | Notes |
|---|---|---|
| inside | filled `$good` | comfortably inside the zone |
| near edge | filled `$warn` | within 15% of the zone's edge on either axis (or 15% of the ellipse's radius) |
| outside | filled `$bad` | outside the zone |
| stale | hollow ring in the state's colour | the trail dims and stops at the last sample; the zone stays; the age is written up close |
| one key missing | a line across the plot at the axis that has a value | muted `no pH` (or the missing axis' title) |
| both keys missing | the zone outline alone | nothing invented, never 0 or green |
| unknown | hollow / never green | a key with no value is never drawn as a good one |

Stale means the newest sample on either axis is older than `stale-after` (default `15m`) and older than one and a half sample intervals. `null` or `0` never stales. A dot that arrives stale from history is hollow immediately.

## Two sizes

`detail` chooses the look, or follows the dashboard's `density` when left `auto` (`density: room` gives the across-the-room look):

- **Across the room:** the square, the zone and a big dot only. No axes, no numbers. Green inside, amber near the edge, red outside, with a faint fading tail. The heading arrow still shows when the trend is leaving the zone, without a number.
- **Up close:** axis titles and ticks, both numbers at the dot, the zone limits labelled in green inside the frame, small dots on the trail for every whole hour, and the ETA in the corner ("about 40 min") when the trend is leaving the zone within the next six hours.

## Heading and `zone-plot.eta`

With `heading: true`, the trend over the last hour (or the trail's last few points) is projected forward from the dot. If the pair is inside or near the edge of the zone and the drift leaves it within six hours, an arrow points along the drift and, up close, the time is written `about 40 min` (or `under a min`, `about 1h 20m`).

The same time in minutes is published as a key for other items: `zone-plot.eta` for an unnamed item, or `<name>.eta` when the item has a `name:` (so a `realtime.text` can read `tank-room.eta`). It stays silent until a drift leaves the zone, is `None` when there is no ETA, and is read as minutes.

The numbers at the dot can animate with `change-animation` (`fade`, `slide`, `pop` and the rest of the text-effect styles, or `none`; the first value after loading does not animate).

## Trying it

The scenario `docs/design-references/scenarios/zone-walk.yaml` is a made-up fish tank whose temperature drifts out of `[Comfort]` and back over a day, with pH staying in its zone. The board `docs/design-references/zone-plot.levity` shows it at both sizes:

```bash
poetry run LevityDash --dashboard docs/design-references/zone-plot.levity
# four stills along the walk, both sizes in each. Give history a few seconds to load (--settle 15):
poetry run python src/LevityDash/devtools/render_dashboard.py inside.png --levity docs/design-references/zone-plot.levity --scenario zone-walk --freeze-time 2025-06-18T03:00:00 --settle 15
poetry run python src/LevityDash/devtools/render_dashboard.py near.png --levity docs/design-references/zone-plot.levity --scenario zone-walk --freeze-time 2025-06-18T06:00:00 --settle 15
poetry run python src/LevityDash/devtools/render_dashboard.py out.png --levity docs/design-references/zone-plot.levity --scenario zone-walk --freeze-time 2025-06-18T13:00:00 --settle 15
poetry run python src/LevityDash/devtools/render_dashboard.py back.png --levity docs/design-references/zone-plot.levity --scenario zone-walk --freeze-time 2025-06-18T21:00:00 --settle 15
```

The code is `Modules/Displays/zoneplot/`: `model.py` holds the Qt-free maths (parsing, comfort conversion, resampling, zone shapes, ETA and its formatting) and `item.py` reads the feeds, paints, and publishes the ETA. It reuses the polar trail's series feed (`polar/feed.py`, `polar/series.py`) for history and the TSDB backfill graphs use.
