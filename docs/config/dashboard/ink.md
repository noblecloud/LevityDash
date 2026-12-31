# Ink tiles

The `ink` theme and the `ink-*` presets make a dashboard of tiles in three colours only: ink (`#111110`), paper (`#f4f2ed`) and one red-orange accent (or another of the [colour ways](#colour-ways)). Tiles alternate dark and light, in squircle, pill and circle shapes, and the drawing is the data: fine lines, dots and ticks, one number in medium weight, one small muted word.

![The Ink dashboard](../../design-references/showcase/ink.png)

Two dashboards ship as templates:

- `Ink` is a whole board of tiles that read keys the app publishes today (OpenMeteo, Astronomy and two Govee sensors named bedroom and terrarium). The clock and the outside temperature lead; every other number is one size.
- `InkWidgets` shows every `ink-*` preset on one screen so you can pick. A tile captioned "needs a source" reads made-up keys (`home.energy.kw`, `home.water.used`, `home.dryer.progress`, ...) that no plugin publishes; the scenario supplies them, and on a real dashboard a plugin or an expression has to.

![Every ink tile](../../design-references/showcase/ink-widgets.png)

## Swap a tile

A tile is one preset. Change `preset:` to change what it is, and `props:` to change what it reads. `tone` is `dark` or `light` and `accent` is the one mark in the accent colour.

```yaml
theme: ink
items:
- preset: ink-room            # a temperature and a comfort scale
  props:
    tone: dark
    label: bedroom
    key: indoor.temperature.temperature#bedroom
    row_key: indoor.humidity.humidity#bedroom
  geometry: {x: 2%, y: 80%, width: 30%, height: 14%}
```

Swap it for a round battery dial of the same sensor, or point it at another room:

```yaml
- preset: ink-dial
  props:
    tone: light
    key: indoor.battery.battery#bedroom
    caption: bed cells
  geometry: {x: 2%, y: 80%, width: 7%, height: 11%}
```

## The presets

`ink-clock`, `ink-outside`, `ink-rain`, `ink-daylight`, `ink-hero`, `ink-hero-wide`, `ink-ring`, `ink-humidity`, `ink-room`, `ink-week`, `ink-pill`, `ink-strip`, `ink-bars`, `ink-dial`, `ink-moon`, `ink-state`, `ink-note`. Every one has `tone` and `accent`; the others are listed in the file's `props:` with a note each. A tile is drawn for a size in cells but takes whatever `geometry` it is given, so a tile keeps its shape if you give it a shape that fits.

Every drawing is the `marks` display (`style: rules | dots | hairs | waves | ticks | ranges | ring | compass | line | bars | moon | lights`), which you can also use on its own. `line` and `bars` take `hours` and `offset`: `hours: 24, offset: -24` is the day that has gone, and the accent marks now. For many states at once (OK, warn, bad, off, unknown), `style: lights` with `preset: status-grid`: [status lights](status-lights.md).

Edit `docs/design-references/showcase/inkkit.py` (the presets), `ink.py` and `inkwidgets.py` (the dashboards) and run `build.py`; the files are generated.

## Colour ways

Thirteen, each with its own ground, its own two tiles and one accent. Pick one under Dashboard > Theme > ink, or write `theme: ink-cobalt` at the root of the dashboard. The templates say `night: true`, so after dark each turns to its own dark half; for the dark half alone, add `-night` to the name.

![The colour ways](../../design-references/showcase/ink-colours.png)

| Colour way | Theme | By day | After dark |
|---|---|---|---|
| Grey | `ink` | grey, with ink and paper tiles | near black |
| Sand | `ink-sand` | warm sand, burnt orange | brown |
| Slate | `ink-slate` | cool grey, cobalt | blue-grey |
| Moss | `ink-moss` | olive, leaf green | dark olive |
| Signal | `ink-signal` | the red-orange itself | deep brick |
| Butter | `ink-butter` | egg yellow, tomato | dark ochre |
| Cobalt | `ink-cobalt` | bright blue, yellow | navy |
| Pine | `ink-pine` | bottle green, cream, amber | dark green |
| Lagoon | `ink-lagoon` | sea green, coral | deep teal |
| Rose | `ink-rose` | pink, oxblood | wine |
| Lilac | `ink-lilac` | lilac, aubergine, peach | violet |
| Dawn | `ink-dawn` | a sky from peach to violet | indigo to ember |
| Polar | `ink-polar` | ice blue to white | aurora green |

To make your own, copy `resources/themes/ink-cobalt.yaml` to `<config>/themes/`, rename it, give it a `title` under `variant:` and change the colours. `tile-dark` and `tile-light` are the two tiles, `ink-` and `cap-` the writing on each, and `accent-dark` and `accent-light` the mark on each (yellow shows on navy but not on paper). `scales: {backdrop: {0: '#ffc08a', 1: '#a995dc'}}` makes the ground a gradient. The shipped ones are written by `docs/design-references/showcase/inkthemes.py`, one row each.
