# Ambient

A shape, a colour field or a small living thing whose mood is a reading. No numbers, no labels: a patch of glowing mushrooms that brightens and sways when a terrarium is happy and dims and droops when it is not, a breathing orb that follows air quality, a field of grass the wind leans. You feel the state from across the room.

```yaml
- type: ambient
  geometry: {x: 60%, y: 20%, width: 36%, height: 60%}
  style: glow-orbs             # breath | glow-orbs | field | mushrooms | grass | an extension style
  mood:
    from: zones                # zones | percentile | expression
    keys: [tank.temperature, tank.ph, tank.oxygen]
    zones:                     # the comfortable band for each key, [low, high]
      tank.temperature: [68, 79]
      tank.ph: [6.8, 7.4]
      tank.oxygen: [6, 9]
    combine: worst             # worst | mean
    scale: $good-to-bad        # theme scale, 0 bad to 1 good
  motion: calm                 # calm | lively | still
  caption: false               # up close only: the strongest cause, such as "humidity low"
  detail: auto                 # auto | room | close
  stale-after: 15m             # fade to rest across this window when readings go quiet
```

![Every built-in style at bad, half and good, and the terrarium at both sizes](../../design-references/ambient.png)

Made-up example: `docs/design-references/ambient.levity` with scenario `ambient-terrarium`.

## Mood

`mood` is a number from 0 (bad) to 1 (good). The style turns that number into drawing; it never sees the readings. Three sources:

### `from: zones`

Each key gets a comfortable zone `[low, high]`. Inside the zone a key scores 1; outside, its score falls smoothly to 0 at half the zone's width past the edge, so a crease near the edge eases instead of snapping. `zones:` is a map of key to `[low, high]`, or write each key as `{key, zone: [low, high], title: ...}`:

```yaml
mood:
  from: zones
  keys:
    - {key: tank.temperature, zone: [68, 79], title: temperature}
    - {key: tank.humidity, zone: [30, 60]}   # caption word defaults to the key's last part: humidity
  combine: worst
```

The numbers are compared with the key's own value, in the unit it reports (the same number a gauge on that key uses). A temperature key in °F takes °F zones. `combine: worst` (the default) takes the most negative key, so one unhappy reading pulls the mood down; `mean` averages the scores. If any key has no value, the mood is **unknown** and the style rests.

### `from: expression`

Any expression returning 0 to 1 (clamped). Write `mood: indoor.humidity.humidity / 100` or:

```yaml
mood:
  from: expression
  expression: max(0, min(1, tank.ph - 6.8))
```

Uses [value sources](expressions.md) like any other expression.

### `from: percentile`

```yaml
mood:
  from: percentile
  keys: [tank.ph, tank.oxygen]
  scope: hour                 # season | hour | weekday-hour
  combine: worst
```

This reads `percentile(key, scope)` (0 to 100) and scales it to 0 to 1. `percentile` is the expression function from task 56 and is **not built yet**: until it lands the sources return nothing, the mood stays unknown and the style rests. It never invents a percentile.

### `scale`

Colours the picture by mood; the default is `$good-to-bad`, a theme scale `{0: $bad, 0.5: $warn, 1: $good}` that the `default` theme ships (every theme inherits it, so a theme can recolour it or `good-to-bad` under `scales:`). Any gradient spec works: `scale: {0: '#203040', 1: '#e0f0e8'}`. An unknown token logs a warning and falls back to good/warn/bad. In the `mono` theme the scale is grey; brightness, size and posture still carry the mood.

## Styles

The `style:` names the effect. Built-ins live in `src/LevityDash/lib/ui/ambient/`:

| Style | What it draws | How mood looks |
| --- | --- | --- |
| `breath` | One soft orb with a halo and one quiet ring, slowly breathing. | Bad: small, dim, shallow breath. Good: larger, brighter, a deeper breath. |
| `glow-orbs` | Three to five floating lights drifting slowly. | Bad: three tiny dim lights. Good: five larger, brighter orbs spread wider. |
| `field` | Soft horizontal ribbons of colour undulating like an aurora. | Bad: thin, low, dark ribbons. Good: taller, broader, brighter, more of them. |
| `mushrooms` | A patch of glowing mushrooms on an implied ground. | Bad: few, short, dim, drooping, no glow. Good: more, taller, upright, larger caps, bright glow, gentle sway. |
| `grass` | A field of blades leaning in the wind. | Bad: short, sparse, drooped, dim. Good: tall, dense, upright, bright; the wind sways them. |

Nothing flashes, jumps or blinks. Mood changes ease over minutes (63% of the way in 90 s for `calm`, 45 s for `lively`, 120 s for `still`); the first reading after loading is shown directly. Hue is never the only cue: brightness, size and posture always change too.

A style may take settings as a mapping:

```yaml
style: {name: glow-orbs, count: 5, size: 1.2}
```

| Style | Settings (default, range) |
| --- | --- |
| `breath` | `size` (1.0, 0.5 to 2.0) |
| `glow-orbs` | `size` (1.0, 0.5 to 2.0), `count` (0 lets mood choose 3 to 5, 0 to 9) |
| `field` | `size` (1.0, 0.5 to 2.0), `bands` (0 lets mood choose 3 to 6, 0 to 9) |
| `mushrooms` | `size` (1.0, 0.5 to 2.0), `count` (0 lets mood choose 4 to 7, 0 to 9) |
| `grass` | `size` (1.0, 0.5 to 2.0), `blades` (0 lets mood choose 22 to 36, 0 to 60) |

## Motion and cost

`motion: calm` (default) is a slow drift; `lively` runs the style's own sway a little over twice as fast; `still` stops sway and breath completely (mood easing still runs).

A style declares its frame rate with `FPS`; the built-ins declare 10 frames a second. `fps:` on the item overrides it (above 0, at most 30). The item only ticks while it is visible, in a scene and on screen, and stops its timer when resting still; a hidden board costs nothing.

Measured on the development machine (macOS, PySide6 6.11.1, offscreen raster, 1440x900):

- One frame at 480x300: `breath` 1.4 ms, `glow-orbs` 1.4 ms, `field` 1.0 ms, `mushrooms` 3.0 ms, `grass` 4.1 ms. At 10 fps that is about 1 to 4% of one core per moving item.
- The 17-item reference sheet (five styles x three moods plus two terrariums): 1.76 s of CPU over 8 s of wall time (21.9% of one core); hidden, with visibility off: 0.07 s over the same 8 s (0.9%). The ambient share is about 1.2% of one core per item at that size.
- Each style's look table (`look(mood)`) is unit-tested for monotonic brightness and size or posture; the three moods are rendered and compared in `tests/ui/test_ambient.py`.

## States

| State | Picture | Caption up close, on request |
| --- | --- | --- |
| Good / half / bad | Mood from the readings, eased. | Strongest cause when any key is outside its zone, e.g. `humidity low`, `ph high`; empty when all are inside. |
| No data yet | The style's neutral resting state: neutral mood (0.45), dim and still. Not "sad". | `no data` (or `no humidity` when one of several keys is missing). |
| Unknown (a key published `None`) | Same resting state; never drawn as good or green. | `no <key>`; several missing shows `no data`. |
| Stale | Once the oldest reading is older than `stale-after` (default `15m`), the picture eases to the same dim still resting state across the next stale window. The last reading is not kept bright. | `stale 20m` (`stale-after: null` or `0` never stales). |

Partial data is unknown, not a guess: with several keys, any missing key leaves the mood unknown until it returns.

## Two sizes

`detail: auto` follows the dashboard's `density` (`room` counts as across the room, `near` as up close); `room` and `close` force one. This item is made for **across the room**: the picture only, no text at all. At the up-close size it adds nothing but a tiny caption when the board asks for it:

```yaml
- type: ambient
  style: mushrooms
  detail: close
  caption: true             # "temperature low", "no humidity", "stale 20m"; only up close
  mood: {from: zones, keys: [tank.temperature, tank.humidity], zones: {tank.temperature: [68, 79], tank.humidity: [30, 60]}}
```

The caption is the strongest cause by how far the worst key is outside its zone; it never shows a reading, and there is no caption when all reads well.

## Night and light

The picture takes its light from `lib/light.py` like shadows and glass: from the sky's level it dims at night (down to about 42% by day's full brightness), and its highlights lean toward the sky's key colour (warm at a low sun, cool under the moon). With no `[Location]` or a fixed light it is plain daylight. A board's `night:` also switches the theme, so the mood colour follows the night theme and the whole scene dims with it.

## Adding a style (extension hook)

A style is an **effect**: a module or object with `NAME`, `FPS` and `draw(painter, view, **settings)`, plus optional `look(mood)` and `SETTINGS`. The item loads it, uses its `FPS` unless `fps:` overrides it, merges settings from `style: {name: ..., ...}` over `SETTINGS`, and calls `draw` at that frame rate while visible. `view` carries only the eased mood, the resting amount, the animation clock, the night level, the theme colours and the mood colour; an effect never reads keys.

```python
from LevityDash.lib.ui import ambient

class Kelp:
    NAME = 'kelp'
    FPS = 8                                  # a style must declare its frame rate
    SETTINGS = {'height': (1.0, 0.5, 2.0, 'How tall the fronds stand')}

    @staticmethod
    def look(mood):
        m = max(0.0, min(1.0, mood))
        return {'bright': 0.25 + 0.75 * m, 'height': 0.3 + 0.4 * m}

    @staticmethod
    def draw(painter, view, height=1.0):
        ...                                  # paint in view.rect, sizes as shares of view.size

ambient.register('kelp', Kelp)               # a board then writes `style: kelp`
```

`ambient.load(name)` reads registered effects and the built-ins beside it; `ambient.available()` lists them; `ambient.unregister(name)` removes a test one. Extensions are not loaded from add-ons yet (their manifests can name effects, but no code loader exists); this Python hook is the contract the item uses today. Built-in contract notes: `draw` gets a `View` (`rect`, `mood` 0..1, `rest` 0..1, `pace` 0 still / ~1 calm / ~2.3 lively, `time`, `motion`, `light` 0 night..1 day, `tone`, `colors`, `color`, `brightness`); the item clips to its rectangle and draws the caption itself.

## Trying it

```bash
poetry run python src/LevityDash/devtools/render_dashboard.py /tmp/ambient.png \
  --levity docs/design-references/ambient.levity --scenario ambient-terrarium \
  --freeze-time 2025-06-18T09:00:00    # the terrarium at half, caption "ph high"
# 2025-06-18T03:00:00 is good; 2025-06-18T14:30:00 is bad, caption "temperature low"
# for night: --freeze-time 2025-06-18T23:30:00
```

The scenario is a made-up terrarium whose temperature, pH and humidity drift over a day, plus three fixed mood readings for the sheet; everything in repo examples is invented.
