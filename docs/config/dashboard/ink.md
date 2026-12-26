# Ink tiles

The `ink` theme and the `ink-*` presets make a dashboard of tiles in three colours only: ink (`#111110`), paper (`#f4f2ed`) and one red-orange accent. Tiles alternate dark and light, in squircle, pill and circle shapes, and the drawing is the data: fine lines, dots and ticks, one number in medium weight, one small muted word.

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

Gauge-style circles use `realtime.gauge` ticks. The line, dot, hair, wave, tick and range drawings use the `marks` display (`style: rules | dots | hairs | waves | ticks | ranges`); a build without `marks` leaves those spaces as an outline.

Edit `docs/design-references/showcase/inkkit.py` (the presets), `ink.py` and `inkwidgets.py` (the dashboards) and run `build.py`; the files are generated.

## Colour variants

A variant is a theme that extends `ink` and changes only the ground and the one accent; the tiles stay ink and paper. Shipped: `ink-sand`, `ink-slate`, `ink-moss` and `ink-night`. Pick one under Dashboard > Theme > ink, or write `theme: ink-slate` at the root of the dashboard. To add your own, copy `resources/themes/ink-slate.yaml` (or put it in `<config>/themes/`), rename it `ink-<name>`, give it a `title` under `variant:` and change `background`, `accent` and `accent-text`. A dark ground also needs `muted` and `faint` set light (see `ink-night.yaml`), because the palette check measures them against the ground.
