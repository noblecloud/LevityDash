# Design guide for AIs

How to design and build a LevityDash dashboard without having seen the app, and without prototyping in HTML first. Written for a model or an agent with this repository checked out. It is a map and a set of habits; every key and value is in [the dashboard reference](config/dashboard/reference.md), which this page sends you to.

LevityDash is a display engine for live data on a screen that stays on: a wall, a desk, a hallway, a second monitor. **It is not a weather app.** Weather was the first data it learned to show, and the shipped examples lean on it because those plugins came first. The same items draw a build farm, a home's power, a greenhouse, a server rack, a tide table or a fleet of sensors. Everything below treats weather as one data source among others.

## 1. The shortest path from an idea to a picture

```sh
poetry install                                    # once; needs Python 3.13 or 3.14
docs/design-references/starter/render.sh docs/design-references/starter/starter.levity out.png
```

That draws a board on made-up data and writes `out.png` (2880x1800) in about ten seconds. Open the picture, change the file, run it again. No window, no GPU, no plugins, no network.

On a bare Linux machine Qt needs its system libraries first: `apt-get install libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3 libglib2.0-0`. On macOS nothing extra is needed.

`render.sh BOARD OUT [SCENARIO] [THEME] [SIZE]`:

| Argument | Meaning | Default |
|---|---|---|
| `BOARD` | The `.levity` file | |
| `OUT` | The PNG to write | |
| `SCENARIO` | Fake data: a name from `docs/design-references/scenarios/` or a path to your own YAML | `week-ahead` |
| `THEME` | Force a theme over the board's own (`ink`, `slab-day`, `ceramic`, ...) | the board's |
| `SIZE` | The screen in points; the picture is drawn at 2x | `1440x900` |

The script checks that the file is valid YAML before it starts, because **a file that is not valid YAML makes the renderer hang until its timeout** instead of failing. Underneath it is `src/LevityDash/devtools/render_dashboard.py`, which also takes `--freeze-time ISO` (the script pins 2026-10-07T15:40 so two runs of one file agree) and `--settle SECONDS` for slow effects.

Other tools in `src/LevityDash/devtools/`:

- `render_widget.py --name NAME`: one named item instead of the whole board, so a small gauge is not 200 pixels in 5 megapixels.
- `studio.py FILE`: the visual editor, if a person is at the machine ([Studio](config/dashboard/studio.md)).
- `text_looks.py cloud out.png --vary puff=.2,.8`: a text look on its own, with variations.
- `watch_render.py` with `render_service.py`: keep a PNG current while you edit.

### Check your work like a reviewer

- **Look at the picture.** A board that parses and renders can still be ugly, ragged or empty. Do not call it done unread.
- **A missing key draws as three dots** (`...`), with nothing that `render.sh` prints. If a number reads `...`, the key is wrong or the scenario lacks it. Compare with the keys in the scenario file.
- **Render at the size the screen really is**, at 2x. Sizes written in `px` or `mm` come out half as big if you render a 2880x1800 scene at 1x. Prefer percentages and theme sizes anyway.
- **Render more than one situation**: a quiet scenario, a loud one (storm, heat, failure), and one with data missing (`live-missing`). A board that only looks right on its best day is not finished.
- **Step values through changes** if you use change animations or text looks. A still with one fixed value never shows a roll that leaves the digits missing.
- **Render in two or three themes** with the `THEME` argument. If a colour was typed as a literal instead of a token, it will stand out.

## 2. Data: keys, scenarios and your own domain

A **key** is the address of one reading: `domain.category.measure`, with `#device` to pick one of several devices (`indoor.temperature.temperature#bedroom`). Any text, gauge, graph or bar binds to a key (`key:`), or to an **expression** made of keys (`max(farm.worker.cpu#a, today)`, `a - b`, windows and units: [expressions](config/dashboard/expressions.md)). Bindings make colours, sizes and visibility follow a value ([bindings](config/dashboard/bindings.md)).

What publishes keys today: OpenMeteo, PirateWeather, WeatherFlow, OpenWeatherMap, Govee (Bluetooth rooms), Astronomy (sun and moon), Aircraft (nearby planes), Host (computer vitals and top processes, off until enabled), and JSON (any web address, with the keys written in its config: [JSON](config/plugins.md)). You do not need a plugin to design: a **scenario** publishes whatever keys you list.

**The names.** An **add-on** is anything you install. A **plugin** talks to something and brings data in. An **extension** gives LevityDash a new ability: items, effects, or displays (new places to show a board, such as an e-paper tag). A **pack** is themes, dashboards, presets and icons with no code. An add-on is named for its main job and can carry the others. Extensions are a name with nothing built behind it yet.

**What a plugin does today.** It brings data in: keys with their units, history and refresh, and a settings file. It may also bring presets, themes, dashboards and icons, which a board uses as `preset: power-meter/card`, `theme: autumn/leaf`. What exists, checked in the code on `dev`:

- **Where they go**: a folder `plugins/<id>/` in the config folder with a `plugin.toml` in it (`lib/addons.py`). One with code is off until the person turns it on; a pack is on at once. [Write a plugin](plugins/authoring.md) is the guide, `templates/plugin/` the thing to copy, `devtools/check_addon.py` the check.
- **Use what is built in first.** The shipped presets take any key, so a plugin needs a card of its own only for something they cannot draw. A plugin's card should be plain and take its colours from the theme.
- **A key with no reading shows as empty**, not as its last value or 0. Design for it: a tile has to look right with a dash in it, or hide with `when:`.
- **Presets and themes are found by search path**: `<config>/presets/` and `<config>/themes/` before the shipped ones. An add-on's are only found by their full name.
- **Dashboards that ship** are templates in `resources/example-config/templates/dashboards/`, copied to the config folder when it is first created.
- No registry of add-ons exists, and no extension can be loaded yet; do not write either into a board or a doc as if it could.

### Write your own scenario

`docs/design-references/starter/build-farm.yaml` is a scenario with no weather in it. A key of your own needs a `unit`; `series` is the day's 24 hourly values from midnight, `value` the current reading.

```yaml
name: build-farm
keys:
  farm.queue.depth:
    value: 14
    unit: count
    title: Queue
    series: [0, 0, 0, 0, 0, 1, 2, 5, 9, 12, 11, 10, 13, 15, 14, 14, 11, 8, 5, 3, 2, 1, 0, 0]
  farm.worker.cpu#a: {value: 91, unit: '%', series: [3, 2, 2, ...]}
```

```sh
docs/design-references/starter/render.sh docs/design-references/starter/build-farm.levity out.png \
    docs/design-references/starter/build-farm.yaml
```

Scenario tips (full format: the docstring in `lib/plugins/builtin/Fixture.py`):

- A series longer than 24 values runs on into tomorrow and beyond, which is how a forecast is faked. `start: -24` adds a yesterday.
- `extends: other-scenario` plus `drop:` and per-key `edit:` makes a variant (`live-heat`, `live-storm`, `live-missing` are made this way from `live-week`). A top-level `history:` block seeds saved history over past dates for the usual-range functions; `normal` is the example.
- Units come from `lib/plugins/schema/units.py`: `f`, `c`, `%`, `hPa`, `kW`, `kWh`, `count`, and pairs such as `[mi, hr]` for compound ones.
- Make the data realistic. Real-looking daily rhythm, a few spikes, a plausible range. A flat 50.0 hides every layout problem, and a perfect sine hides how a graph really looks.
- Weather scenarios worth knowing: `live-week` (a real week: clear, a warm storm, cold with snow; freeze times are listed in its header), `hot-clear-day`, `stormy-day`, `snowy-day`, `storm-night`, `windy-day`, `week-ahead`, `rooms`, `station-day`. Non-weather: `energy-day`, `homelab`, `busy-server`, `top-processes`, `garden-day`, `gauge-cards`, `bar-cards`, `aircraft-near`.
- Never put a real place in a scenario, a board or a picture you share. The repository is public.

### Looking at real data

`LevityDash --dashboard FILE` opens the file in the app on live plugins. `render_dashboard.py --plugins` renders against live values. Use fixtures for design and live data only to confirm.

## 3. What it can draw

Everything on screen is an **item** (`type:`), nested under `items:`. A **container** places other items; a **display** draws data.

| You want | Use | Look at |
|---|---|---|
| A big number, a label, a unit | `realtime.text` (also `text` for fixed words) | `starter.levity`, any `dashboards/*.levity` |
| A dial, arc, ring | `realtime.gauge`: arc, ticks, needle, zones, markers, fills | `gauge-showcase.levity`, `presets/needle-designs` |
| A progress bar, battery, thermometer, segmented meter | `realtime.bar` | `design-references/bars/` |
| A total cut into labelled slices, on a bar or a ring | `shares:` on `realtime.bar` or `realtime.gauge` | [Shares](config/dashboard/bar.md#shares-a-total-cut-into-slices), `design-references/shares.levity` |
| A line, area, bars or a band over time, forecast and history | `graph` (many plots and axes), `mini-graph` (a sparkline) | `graph-styles.levity`, `mini-graphs.levity`, `forecast.levity` |
| Pins on a line, thickness following a second key | `pins:`, `thickness:` on a plot | `line-pins.levity`, `line-thickness.levity` |
| Dots, rules, waves, ticks as the drawing itself | `type: marks` (ink tiles) | [Ink tiles](config/dashboard/ink.md) |
| Whether many things are OK / warn / bad / off / unknown | `marks` with `style: lights`, preset `status-grid` | [Status lights](config/dashboard/status-lights.md) |
| Is this value usual? A word with an arrow, or a 10th-to-90th strip with now marked | presets `normal-badge`, `normal-bar`; `percentile(...)` and friends | [Is this normal?](config/dashboard/normal.md), `design-references/normal.levity`, [expressions](config/dashboard/expressions.md#history) |
| One line of plain language chosen by rules, with live readings inside the words | `preset: sentence` (a `switch` of text items); `{key}` and `{expression}` fields with `:time`, `:in`, `:ago`, `:rounded`, `:unit`, `:and`, `:plural`, `:words` in any text | [Sentence](config/dashboard/sentence.md), `design-references/sentence.levity` |
| Old-school readouts: split flap, segments, nixie, dot matrix, drums, needle meters, CRT | `type: retro` with `kind:` (shared model: tables, flaws, states, overflow; segment materials VFD, numitron, plasma, LCD, bubble LED) | [Retro displays](config/dashboard/retro.md), `design-references/retro.levity`, `design-references/retro-materials.levity` |
| A split-flap board that flips through its cards, a rolling drum counter | `type: retro` with `kind: flap` or `kind: drum` (card sequences, `max-active`, `lag`, drum carry) | [Retro displays](config/dashboard/retro.md), `design-references/retro-flap-drums.levity` |
| An analog needle meter: VU, peak or panel meter | `realtime.gauge` with `display: {face: ...}` and `needle: {ballistics: {rise, fall}}`; `preset: vu-meter` — not a retro kind | [Retro displays](config/dashboard/retro.md#needle-meters-and-chart-recorders), `design-references/retro-needle.levity` |
| A paper chart recorder on scrolling ruled paper | `graph` with `paper: {colour, grid, speed, pen, holes, drum}`; `preset: chart-recorder` — not a retro kind | [Retro displays](config/dashboard/retro.md#needle-meters-and-chart-recorders), `design-references/retro-needle.levity` |
| Cold-cathode wire digits stacked in a glass tube, glowing orange | `type: retro` with `kind: nixie` (`tube: tall / round / flat`) | [Nixie tubes](config/dashboard/nixie.md), `design-references/nixie.levity` |
| A ring of neon dots that hops, a green tuning eye, edge-lit engraved acrylic digits | `type: retro` with `kind: dekatron` (`steps: 10 \| 30 \| 60`), `kind: eye` or `kind: edge-lit` | [Tube gauges](config/dashboard/tube-gauges.md), `design-references/tube-gauges.levity` |
| A dot-matrix LED sign, flip dots, an LCD dot panel, a word clock | `type: retro` with `kind: dots` (`look.mode: led \| flip \| lcd`) or `kind: wordclock`, its own bitmap fonts and phrase rules | [Retro displays](config/dashboard/retro.md), `design-references/retro-dots.levity` |
| A glowing CRT trace with phosphor persistence, or vector/pixel terminal text | `type: retro` with `kind: crt` (`look.mode: scope \| vector \| text`, phosphor green / amber / white) | [CRT and oscilloscope](config/dashboard/crt.md), `design-references/retro-crt.levity` |
| A radial plot of directions, hours or contacts | `polar` (rose, trail, clock, radar, carousel) | `presets/polar-*` |
| Two readings against each other, with a target zone and a trend ETA | `zone-plot` | [Target zone](config/dashboard/zone-plot.md) |
| A mood as a colour field or living thing, felt across the room | `ambient` | [Ambient](config/dashboard/ambient.md) |
| A table with aligned columns | `preset: table` | [table](config/dashboard/table.md) |
| A list or feed of things with a time and a mark | `preset: feed` | [feed](config/dashboard/feed.md) |
| Time until a thing, getting louder as it gets close | `preset: countdown` | [countdown](config/dashboard/countdown.md) |
| Dated events on a strip of time, with lanes, daylight and a now line | `type: timeline` | [timeline](config/dashboard/timeline.md), `design-references/timeline.levity` |
| A calendar or hour-by-day grid of daily totals, streaks and gaps | `type: heatmap` | [Heatmap](config/dashboard/heatmap.md), `design-references/heatmap.levity` |
| Flows between nodes (solar, battery, house, grid; water, data, money), with thickness and dots | `type: flow` | [Flow](config/dashboard/flow.md), `design-references/flow.levity` |
| The biggest few of a set, sorted, with a bar behind each | `preset: ranking`, or `type: sorted-stack` | [ranking](config/dashboard/ranking.md) |
| A clock, a moon | `clock`, `liquid-clock`, `moon` | [liquid clock](config/dashboard/liquid-clock.md), [moon](config/dashboard/moon.md) |
| A map with a radar layer | `map` | [maps](config/dashboard/map.md) |
| A picture from a URL or file | `image` | [image](config/dashboard/image.md) |
| A picture with live readings pinned on it | `image` with `pins:` | [image pins](config/dashboard/image.md#pins-readings-on-the-picture), `picture-pins.levity` |
| Icons and glyphs | `icon:` on a label; packs with `kl:` keyline icons | [icons](config/dashboard/icons.md) |
| Free layout, layers | `group` plus `geometry` | below |
| Flex or CSS grid layout | `stack`, `grid` (named `areas`) | [layout](config/dashboard/layout.md) |
| Show one thing, or the one that matters | `switch` with `when:`, `cycle`, `style: slide | spring | flap | pages | coin | cube | deck` | [switch](config/dashboard/switch.md) |
| A strip that cycles cards and pins an urgent one | `band`, with `sticky:` | [band](config/dashboard/band.md) |
| One big subject and small waiting ones | `spotlight` | [spotlight](config/dashboard/spotlight.md) |
| A draggable divider | `split` | [split](config/dashboard/split.md) |
| A glass wall of slabs | `slab-wall` | [slabs](config/dashboard/slabs.md) |

Behaviour that any item can take: `when:` (show only while true), `opacity`, `border` (radius, fill, glass, raised, sunken), `glow`, `beam` (a travelling outline), `align-to`, `time-axis`, `change-animation` (roll, flap, goo, blob, morph, drip and more: [text effects](config/dashboard/text-effects.md#goo-as-a-change-animation)), `text-effect`, `matchingGroup` (shared text size).

### Presets: whole tiles in one line

About sixty presets ship in `src/LevityDash/resources/presets/` and the list with their properties is in [presets](config/dashboard/presets.md). An instance is `preset: name` plus only what differs:

```yaml
- preset: ink-room
  props: {tone: dark, label: bedroom, key: indoor.temperature.temperature#bedroom, row_key: indoor.humidity.humidity#bedroom}
  geometry: {x: 2%, y: 80%, width: 30%, height: 14%}
```

Families: `ink-*` (tiles of marks), `widget-*` (single-job boards for the weather, drawn on the sky), `graph-*`, `ring*`/`zone-dial`/`compass` (dials), `hero-readings`/`metric-tile`/`stat-row`/`readout-bar`/`reading-list` (numbers), `day-column`/`hour-column` (forecast columns), `room-card`/`climate-card`/`meter-card`/`callout`/`alert-strip`, `clock`/`milk-clock`/`ink-clock`. Presets read any key you pass as a prop (`key:`), so most of them are not weather-only: `ring`, `metric-tile`, `sparkline`, `meter-card` and `zone-dial` work on a CPU, a battery or a tank level. Open the preset file to see its props; each has a `doc:`. To make your own, write `presets/<name>.yaml` (`props:` plus `template:`).

### Layout in one paragraph

Percent is of the parent. `geometry: {x, y, width, height}` places an item; siblings that overlap draw in file order, **last on top**. Inside a `stack` or `grid` the container places children and `geometry` is ignored (use `flex`, `size`, `grid:`). Name anything that another item points at (`align-to`, `time-axis`, `@name` size groups). Units: `%`, `px`, `mm`, `cm`, `in`. Sizes in the theme (`$space_3`, `$type_head`) keep a board consistent; see [themes](config/dashboard/themes.md#sizes).

## 4. Getting a look

A look is made of three things: a **theme** (colours, fonts, scales, card styles, motion), a **ground** (`background:`), and the **items and presets** that draw on it. Swap one and the board changes character while the data stays.

### Themes (`theme:` at the top of the file, or `--theme`)

- **Plain and dark**: `default` (white on black), `dusk` (cool blue, one warm accent), `mono`, `contrast`, `ember` (reds only, for night), `neon` and `neon-day` (bright cyan on indigo-tinted darks).
- **Paper and ink**: `paper`, `eink` (no animation).
- **Tiles of ink and paper**, three colours and one accent, 13 colour ways, each with a `-night` half: `ink`, `ink-sand`, `ink-slate`, `ink-moss`, `ink-signal`, `ink-butter`, `ink-cobalt`, `ink-pine`, `ink-lagoon`, `ink-rose`, `ink-lilac`, `ink-dawn`, `ink-polar`.
- **Household**: `household`, `household-night`. Plain white tiles by day, black at night.
- **Glazed ceramic**: `ceramic`, `ceramic-night`. Raised tiles for live readings, wells for history.
- **Frosted slabs**: `slab-day` family (Tide, Aurora, Cobalt, Ember, Graphite, Moss, Rose), each with day and night halves.
- **Frosted glass cards over a gradient or the sky**: `glass`.

A theme of your own is a YAML file in `<config>/themes/` (or the repo's `resources/themes/`) that `extends:` another and changes a few tokens; a family of colour ways is plain themes that change only the ground and the accent (`variant: {of, title}` groups them in the menu). Make one with `theme: {extends: ink, colors: {accent: '#00c2a8'}}` inline in a board.

Tokens: colours (`$background $surface $sunk $text $muted $faint $rule $accent $good $warn $bad $info $series-1..6`), fonts (`$display $mono $body`), scales (`$temperature $load $humidity $wind $pressure $uv $cloud $precip $aqi $good-to-bad`), sizes. **Write tokens, not literals**, and a theme swap recolours the whole board. For a reading that changes colour with its value: `color: {scale: $load, of: farm.worker.cpu#a}`, or hard thresholds with `{scale: {0: $good, 80: $warn, 95: $bad}, of: key, step: true}`.

Other theme switches: `night:` (dim, or change theme, after dark by the sun or the clock), `density: room | near`, `motion:` (`curve`, `change`, `duration`), `cards:` (a card style the board writes as `border: $card`).

### Grounds (`background:`)

- A colour or token; a gradient with stops; a gradient that **follows a key** (`background: {by: key, top: ..., bottom: ...}`).
- `background: sky`: sun, moon, planets, real stars, cloud haze and dawn and dusk colours from the time and the weather. Settings in [themes](config/dashboard/themes.md#a-ground-that-follows-a-value). A sky is the natural ground for time and weather, and a good atmospheric ground for anything else that has a day to it.
- `background: {image: file.jpg, blur, dim, tint}`: a picture, usually under glass cards.

### Cards and surfaces (`border:` on a group)

`border: {enabled: true, radius: 14%, weight: 0, fill: $surface}` is a flat card. Add `glass: frost` (blurs and stains what is behind) or `glass: liquid` (a clear middle with refracting edges); `raised: ceramic` for a glazed tile; `sunken` for a well; `corners: squircle | round`; any radius up to a pill or a circle. Shadows are stacked layers that fall as the sun does: long and soft at a low sun, near nothing under cloud.

### Whole looks that exist (start from one when the brief matches)

| Look | Start from | What it is |
|---|---|---|
| Plain and fast, dark, dense | `dashboards/glance`, `station`, `kiosk`, `desk` | readable across a room; layered number over graph |
| Household tiles | template `Household`, `HouseholdSpotlight` | white by day, black at night, a band of cards that turns through what matters |
| Ink | template `Ink`, `InkWidgets` (all tiles on one screen) | ink, paper and one accent; the drawing is the data |
| Slabs | template `Slabs` | thick smoked or pale glass; colour only as light spilling onto neighbours |
| Ceramic / plateau | template `Ceramic` | raised glazed tiles, pressed wells, one orange accent, a liquid clock |
| Neon night | `dashboards/neon-night`, theme `neon` | bright cyan, magenta used sparingly, glow on plots |
| Sky and glass | `background: sky` with `glass` cards | the dashboard floats on a live sky |
| Domain showcases, invented data | `design-references/showcase/{rack,grow,grid,tide,atmos}` | homelab, greenhouse, home energy, coast and weather, each with its own type and palette |

Open any of them with `LevityDash --dashboard FILE`, or render with `render.sh`. Several are generated by Python from a kit (`showcase/*.py`, built by `build.py`); change the generator, not the `.levity`, when it says so in its header.

### Type and text effects

Use more than one face on a board. Bundled: Nunito, Roboto, Roboto Mono, Barlow Condensed, Inter, Urbanist, Allo. A face that is not bundled is not on the next person's machine. `font`, `weight` (Thin to Black, or a number), `tracking`, `decimal-scale` (digits after the point smaller), `outline` (hollow letters), `condense`, `text:` as a list longest-first so the one that fits is used.

`text-effect:` changes what the letters are made of, as a still picture made off the screen thread:

- Light and shape: `shadow`, `emboss`, `bevel`, `extrude`, `goo` (liquid metaballs; `core`, `lit surface`, presets such as milk, mercury, honey, chocolate).
- Material looks: `cloud`, `water`, `neon`, `moss`, `dirt`, `snow`, `wind`, `wool`, `mercury`, `wood`.
- Temperature: `lava-ice: true` on a temperature, glowing lava when hot and clear ice when it freezes.
- Change animations on a value: `roll`, `flap`, `goo`, `blob`, `morph`, `drip`, `fill`, `boil`, `shuffle`.

Settings are tables in [text effects](config/dashboard/text-effects.md). They light themselves from the sun's position when `light: sun`.

### What needs what

| Feature | Needs |
|---|---|
| Everything in sections 1 to 3, all themes, gauges, graphs, presets, ink, household, ceramic | Nothing beyond `poetry install`. |
| Slab glass, `lava-ice`, goo on the GPU, the GPU sky and clouds (`[Sky] cloud-gpu`, off by default) | The optional `wgpu` package (`pip install "wgpu==0.25.0"`). Slab glass falls back to the CPU (about 4 s a picture instead of under 1 s); `lava-ice` and the GPU sky simply do not draw without it. |
| `view: angled` on a slab wall or any group | Nothing; it costs about 1.5x a flat repaint. |
| The Qt Quick board and Quick glass (`LEVITY_GLASS_QUICK`, `canvas/quickboard.py`) | Experimental, behind environment switches, still being tested. **Do not design for them.** Anything in this guide works on the ordinary board. |
| A low-power or old display | Keep effects few: a text effect on the hero values only, no more than a couple of animated items in view, quality settings left scalable. |

## 5. The rules that were settled by trial

These come from the owner's verdicts on real boards. Where taste changed over time, the newest rule is the one listed.

### The board as a whole

1. **A dashboard is one fixed landscape screen.** No scrolling, no pages. A clear hierarchy: one thing you read across the room, a second tier for standing in front of it, a third for detail. Do the layout for the screen's real size and aspect (the reference screens are 16:10 at 1440x900 points).
2. **Take a reference's taste, not its widgets.** When given a picture or video to be inspired by, apply its way of drawing, colour and spacing to a whole board of the subject at hand. Copying its widgets, or making one dramatic scene instead of a dashboard, was rejected every time.
3. **A normal, dense, clean board beats a concept.** Show a decent amount of information with clear hierarchy. People live with these screens.
4. **Use only data that exists.** Keys a plugin or the scenario really publishes. A tile for a source nobody has is captioned as such in a gallery, and left out of a real board.
5. **Opt-in new looks.** A new theme or effect never replaces the default look.
6. **Build the layout for the look, do not slap the look on.** Glass laid under an existing grid reads as a filter. Slabs, ceramic and ink each have their own layout logic: choose tile sizes and the number of tiles to suit.
7. **Layer.** Put a value over its own graph, a ring behind a number, a huge dim label behind a plot. Grids and stacks alone read as boxes.
8. **Cards with nothing to show hide** (`when:`), or turn into something useful (a `switch` or a band that falls back to tomorrow, or to another reading).
9. **Let urgency pick the view.** A `band` with `sticky:` brings rain, a failing build or a low battery to the front and holds it while it matters, then lets go.
10. **Sun-reactive where it makes sense.** Clocks, shadows, glass rims, clouds and text effects take colour and direction from the sun and sky through one shared light. Shadows lengthen and soften as the sun lowers, and nearly vanish under cloud. Board-wide `night:` handles dimming and the night theme.

### Type, numbers and alignment

11. **Two readable sizes**: one you can read across the room, one for close up. At most five type sizes on a board, a ratio of 1.25 to 1.33 apart. Use size groups (`matchingGroup`, `matchAll`) so every value of a tier is the same size, and sizes relative to the screen (`%`, theme tokens), never pixel values.
12. **Numbers align.** Right-align a column of numbers or align on the decimal (`number-align: decimal`). Say the unit once, at the head of a column, not on every row. Use `format-hint` so 7, 13 and 101 are sized together. Use `preset: table` for multi-row numbers.
13. **A time and its am/pm share a baseline**, boxes ending at one edge.
14. **Big numbers are big.** A hero fills its cell. No hairline weights on key numbers; use weight for emphasis (heavier when hotter, thin units beside heavy digits).
15. **The gap from a label to its value is smaller than the gap to the next group.** Inner corner radius equals outer radius minus padding. Button side padding is twice the top.

### Colour

16. **Colour means a quantity.** One hue per measure on the whole board (a temperature orange, a rain blue, a wind teal); red only for an alert. One accent per tile in ink-style boards.
17. **Bright, not muted, on dark.** Neon and cyberpunk beats muddy pastels; magenta sparingly. Over a coloured sky, tint the neutrals the same way instead of using dead greys. Oklch palettes made from pure maths were called "vomit-y"; choose a few hues by eye and check them.
18. **Plain beats over-designed.** Well-aligned, colours harmonised with the ground. If two options differ in cleverness, show the plainer one.
21. Quote hex colours in YAML (`'#ff9124'`).

### Motion and effects

19. **Card motion is quick and settled.** No pull-back, no wobble, no squash and stretch; overshoot at most about 1%. "Cartoon" is the failure mode. `switch` styles `slide`, `flap`, `pages`, `coin`, `cube` and `deck` exist; choose one per board and stay with it.
20. **Effects on the hero values only.** A text effect on the one or two numbers that matter, never on every figure, and not on small High/Low, humidity or dew-point style readings. A cloud-made temperature was "silly" next to a neon one; match the effect to the subject (moss for a terrarium, water for rain, lava and ice for temperature, cloud for cloud cover).
21. **Shadows are stacks.** Three layers, each softer and further out (for example 0 1px 2px, 0 4px 8px, 0 16px 32px at about 6% black), never one hard shadow. A fill or a glow never throws a shadow; only lines, icons and bars do.
22. **Liquid and glass: if it looks like a filter, it is wrong.** The clock row in ceramic is liquid; text goo is milk or mercury, not green. Bevel and emboss, spikes and jagged changes were rejected.

### Traps that cost real time

- A mini-graph's `figure:` name is shared across graphs, so two graphs with one name distort each other; give each its own.
- A humidity series on a fixed 20 to 100 scale flattens; leave `min` and `max` unset unless the range is truly fixed.
- A tile with no `format-hint` is sized for a wide default, so its number comes out small.
- Quote hex; unquoted `#` starts a comment.
- A bad YAML file hangs the renderer: use `render.sh`, which checks first.
- A missing key shows `...`; there is no error. Check key spelling against the scenario.
- A `realtime.gauge` on a key with a float unit can fail to round; prefer plain numbers for dial values if a render errors there.
- The `kl:` icon pack and weather condition icons depend on the `Icons` setting; check a render before relying on a glyph.
- Several effects at once cost time on a slow machine. Time them on the target before shipping.

## 6. A good first hour

1. Read the brief; list the readings and the **one** thing that matters.
2. Write or pick a scenario with realistic data for those readings (section 2).
3. Copy `starter.levity` or the closest shipped board (section 4's table). Replace keys, titles, units.
4. Render. Fix hierarchy and alignment first, colour second, effects last.
5. Render again in a loud scenario, a missing-data scenario and a second theme.
6. Put anything shared in `vars:` and use tokens, so the board can be re-themed.
7. Say what the board does when data is missing, and which look needs `wgpu`.

## Where to go next

| Need | Page |
|---|---|
| Every key of every item | [Dashboard reference](config/dashboard/reference.md) |
| Themes, tokens, density, night mode | [Themes](config/dashboard/themes.md) |
| Presets and writing your own | [Presets](config/dashboard/presets.md) |
| Text effects, goo, lava and ice | [Text effects](config/dashboard/text-effects.md) |
| Values from expressions, unit maths | [Value sources](config/dashboard/expressions.md) |
| Layout: flex, grid, align-to | [Flex and grid](config/dashboard/layout.md) |
| The visual editor | [Studio](config/dashboard/studio.md) |
| Examples with pictures | `docs/design-references/` and [Gallery](gallery.md) |
| Repository layout and rules for agents | `AGENTS.md`, `CLAUDE.md` |
