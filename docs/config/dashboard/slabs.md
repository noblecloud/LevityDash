# Slab board

A slab board is a wall of thick frosted glass slabs. The glass is smoked after dark and pale by day. The only colour on it is light from what is drawn on the slabs, such as a lit line, a tick ring or a picture of the sky. That light also falls on the slabs around it. Text and unlit marks are painted on top of the glass and stay sharp.

It is an opt-in look. A dashboard has it only when it uses `type: slab-wall`.

## Picking the template

The template is called `Slabs`. Choose **File > Open Template > Slabs** and save the copy. The menu lists the templates in your config folder, and they are copied there only when that folder is first created. If yours is older and `Slabs` is not listed, open the file from the source tree instead:

```bash
poetry run LevityDash --dashboard src/LevityDash/resources/example-config/templates/dashboards/Slabs.levity
```

The template needs the OpenMeteo and Astronomy plugins. The two room slabs read Govee sensors named `bedroom` and `terrarium`. Without them the board shows the dew point and cloud cover in their place. The template uses the `slab-day` theme and changes to the `slab` theme after dark.

## Variants

Pick one under **Dashboard > Theme > slab**. The light ones change to their dark half after dark. The dark ones stay dark all day.

| Variant | Theme | By day | After dark |
|---|---|---|---|
| Tide | `slab-day` | pale blue-grey | blue-green curtains of light |
| Aurora | `slab-aurora-day` | mint and lilac | green and violet light on indigo |
| Cobalt | `slab-cobalt-day` | clear high blue | the lit edge of a planet |
| Ember | `slab-ember-day` | sand and clay dunes | a low fire |
| Graphite | `slab-graphite-day` | paper and shadow | one white light across black |
| Moss | `slab-moss-day` | sage hills in mist | dark pine hills |
| Rose | `slab-rose-day` | blush silk | plum and wine silk |

For the dark half alone, leave `-day` off the name.

### Make a variant

Copy `resources/themes/slab-ember.yaml` to `<config>/themes/`, rename it and change the colours. The room behind the slabs and the colour of the glass are under `slabs:`:

```yaml
slabs:
  glass: '#1c1613'            # the body of the glass
  night:                      # also dusk; a light theme has day and pale (a low sun)
    shape: horizon            # curtains | orbs | horizon | beams | ridges | folds
    stops: ['#0d0807', '#170d0a', '#2a140c', '#120a08']   # top to bottom
    lights: ['#a8441c', '#e8873c']
    strength: 0.68            # how much the lights cover
```

If a theme gives only one of `night` and `dusk`, or of `day` and `pale`, it is used for both. Colours are written as `'#rrggbb'`.

## The glass renderer

The glass is drawn with the optional `wgpu` package. On a Mac install it with:

```bash
poetry run pip install "wgpu==0.25.0"
```

Newer versions do not run on some older Mac graphics chips. Without `wgpu`, or when there is no usable graphics adapter, the CPU draws the same picture more slowly. The picture is made on a worker thread, and only when the light, a slab or the background changes.

## The wall: `slab-wall`

```yaml
- type: slab-wall
  geometry: {x: 0%, y: 0%, width: 100%, height: 100%}
  view: flat
  items:
    - type: slab
      geometry: {x: 3%, y: 3%, width: 19%, height: 51%}
      items: []
```

| Setting | Default | What it does |
|---|---|---|
| `view` | `flat` | `flat` keeps the faces square to the screen and shows the sides at the left and below. `angled` looks at the wall with a camera from one side. |
| `depth` | `56` | How thick the slabs are, `0` to `200`. |
| `lean` | `[0.30, 0.27]` | Flat view only. How much of the left side and of the lower side shows. |
| `turn` | `10` | Angled view only. Degrees to the side, `-35` to `35`. |
| `quality` | `1` | The resolution of the glass, `0.25` to `1`. A lower number is faster. Text is always sharp. |
| `ground` | `auto` | The room behind the slabs: `auto` follows the sun, or choose `night`, `dusk` or `day`. |

Lengths such as `depth` and `radius` are in units of 1/900 of the dashboard's height, so a board looks the same at any size. The theme's `mode` chooses dark or pale glass.

## One slab: `slab`

A `slab` is a plain container. Its rectangle becomes one piece of glass. Slabs must be direct items of the wall, and one wall holds at most 32 of them.

| Setting | Default | What it does |
|---|---|---|
| `radius` | `34` | The corner radius. More than half of the short side makes a pill or a circle. |
| `smoke` | `1` | How much body the glass has, `0` to `4`. `0` is almost clear. |

## The instruments

An instrument is an item that draws one reading with ticks, lines or light. It also works outside a slab wall, where its lit parts are painted like the rest of it. Every instrument takes `font`, which is the theme's `display` font when left out. Colours named by a token come from the theme.

| Type | What it shows | Settings (default) |
|---|---|---|
| `tick-ring` | A ring of fine ticks, lit up to the current value. | `key` (none), `min` (`0`), `max` (`100`), `ticks` (`72`), `length` (`10`), `sweep` in degrees (`270`), `color` (`water`), `bead` (`true`), `tail`, the strength of the first lit tick (`0.3`) |
| `lamp-scale` | A vertical temperature scale with a lamp glowing inside the glass. Cover the whole slab with it. | `key` (`environment.temperature.temperature`), `span` (`today`, the only choice), `above` and `below`, room over the high and under the low in °F (`9`, `25`), `labels` (`true`), `inset` (`26`) |
| `tape` | A sliding scale under a fixed pointer, with the recent change as a dim line. | `key` (`environment.pressure.pressure`), `step` and `major`, the value between ticks (from the unit), `spacing` (`7`), `hours` (`3`) |
| `trend-word` | `rising`, `falling` or `steady`. | `key` (`environment.pressure.pressure`), `hours` (`3`), `threshold` (from the unit), `size` (`15`), `align`: `left`, `center` or `right` (`right`) |
| `sun-arc` | The sun on its arc, and the time until it rises or sets. | `sunrise` (`environment.light.sunrise`), `sunset` (`environment.light.sunset`), `clock`: `12` or `24` (`12`) |
| `minute-ticks` | Sixty ticks for the hour, with the current minute lit. | none |
| `outlook` | The next two days of temperature as a lit line, with rain as a curtain. Cover the whole slab with it. | `key` (`environment.temperature.temperature`), `rain` (`environment.precipitation.precipitation`), `past` hours shown (`5`), `hours` ahead (`43`) |
| `week-range` | Each day's low to high as a bar, all on one scale. Cover the whole slab with it. | `key` (`environment.temperature.temperature`), `days` (`6`) |
| `rain-wave` | The rain to come as a waveform. | `key` (`environment.precipitation.precipitation`), `hours` (`36`), `labels` (`true`) |
| `wind-lines` | Thin woven lines that swing wider as the gusts rise. Cover the whole slab with it. | `key` (`environment.wind.speed.gust`), `full`, the speed in mph for the widest swing (`30`) |
| `forecast-phrase` | One line of words from the forecast. | `line`: `headline`, `detail`, `gusts` or `sky` (`headline`), `size` (`32` for headline, else `18`), `weight` (`450`), `align` (`left`), `color`, a token or `#rrggbb`, and the keys `rain`, `cover`, `temperature`, `gust`, `direction` |
| `sky-picture` | A painting of the sky from the sun's height and the cloud cover, with the sun or moon. | `sun` (`astronomy.sun.elevation`), `cover` (`environment.clouds.cover.cover`), `moon` (`true`) |

## Writing your own slab

Put any items in a slab. Instruments give light, and everything else, such as `text` and `realtime.text`, is painted over the glass. An item's `geometry` is a share of the slab.

```yaml
theme: slab
items:
  - type: slab-wall
    geometry: {x: 0%, y: 0%, width: 100%, height: 100%}
    items:
      - type: slab
        geometry: {x: 30%, y: 20%, width: 40%, height: 60%}
        items:
          - type: tick-ring
            key: environment.humidity.humidity
            color: water
            geometry: {x: 10%, y: 10%, width: 80%, height: 80%}
          - type: realtime.text
            key: environment.humidity.humidity
            title: false
            geometry: {x: 30%, y: 40%, width: 40%, height: 20%}
          - type: text
            text: Humidity
            geometry: {x: 5%, y: 4%, width: 40%, height: 10%}
```

The shipped template is written by `docs/design-references/showcase/slabs.py`, which is a longer example. It fades its large numbers with [`fill-gradient: {fade: 0.6}`](reference.md), which keeps the text's colour and makes it weaker toward the foot.
