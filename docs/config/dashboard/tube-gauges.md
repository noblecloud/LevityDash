# Tube gauges and edge-lit acrylic

Three glowing kinds of [`type: retro`](retro.md): a **dekatron** ring of neon dots that hops, a green **magic eye** (tuning eye) whose dark fan closes over a 0–100 reading, and **edge-lit acrylic** sheets with engraved digits glowing white-blue. Read the retro page first for the shared cells, atlas, flipbook, states and flaws.

```yaml
- type: retro
  kind: eye
  key: indoor.humidity.humidity#lounge
  format: '{:.0f}'
  look: {range: [0, 100], close-on: rise, colour: '#86ff6a', glass: true, bezel: brass}
```

![Tube gauges: the magic eye at 0, 25, 50, 75 and 100; dekatron rings and seconds; edge-lit acrylic digits and symbols](../../design-references/tube-gauges.png)

The full board is `docs/design-references/tube-gauges.levity` with scenario `tube-gauges`. The contact sheet and the edge-lit fade strip are made headless by `devtools/render_retro_tube_gauges.py`:

```sh
poetry run python src/LevityDash/devtools/render_dashboard.py \
  docs/design-references/tube-gauges.png \
  --levity docs/design-references/tube-gauges.levity --scenario tube-gauges --size 1440x900
poetry run python src/LevityDash/devtools/render_retro_tube_gauges.py
```

![Tube gauges contact sheet: eye 0–100, dekatron positions 0–9 and 60-step seconds, edge-lit digits, symbols, ghost and box](../../design-references/retro-tube-gauges.png)

## Magic eye (`kind: eye`)

A green fluorescent disc with a dark fan that **closes as the value rises** (`close-on: rise`, the default) or **opens as the value rises** (`close-on: fall`). It is a value gauge for any range, usually 0–100.

```yaml
- type: retro
  kind: eye
  key: indoor.humidity.humidity#lounge
  format: '{:.0f}'
  look:
    range: [0, 100]            # value range mapped across the fan
    close-on: rise             # rise: closes as the value rises | fall: opens as it rises
    colour: '#86ff6a'          # phosphor green (theme tokens work)
    off: '#17331f'             # dark fan tint, scale marks and the unlit glass
    background: '#0a0f0b'      # glass interior; 'none' leaves the board showing through
    glow: 0.55                 # 0..1 bloom around the eye
    fan-angle: 300             # degrees of dark fan when fully open (30..350)
    bezel: brass               # brass | black | steel | none (up close only)
    glass: true                # gloss and glint on the glass (up close)
    scale: true                # tick marks around the eye (up close)
    fade: 0.10                 # seconds for the one-frame angle crossfade
  flaws: {flicker: 0.05, dust: 0.3}
```

### The angle

The fan's dark angle is a straight mapping of the value: `closed = (value - low) / (high - low)`, clamped to 0..1 (or `1 - closed` for `close-on: fall`), and `fanAngle = fan-angle * (1 - closed)`. With the default 0–100 range and a 300° fan, a value of 25 closes the fan a quarter of the way: 225° of dark fan remain. A value of 0 leaves 300° dark (the fan is wide open), and 100 closes it completely (0° dark, the whole disc green). The same linear mapping drives every baked angle picture; the tests check the quarter point and both `close-on` directions.

`fan-angle` sets how much of the disc the dark fan can cover when open; 300° leaves a small lit target at 0, while 350° nearly fills it. A value outside `range` clamps to the ends. The eye takes **only numbers**; a non-numeric text follows `missing:` (`blank`/`dim` show the dark eye, `box` lights an unknown frame across the face).

### Motion and cost

The fan is a smooth function of the value, so the eye draws one of **64 pre-baked fan angle pictures** from the shared atlas and picks the nearest. When the value moves the old and new pictures are cross-faded across one frame (`fade`, default 0.10 s, on the shared slow timer) — no per-frame drawing. A slight flicker/jitter (`flaws.flicker`, default 0.10 at `flaws: 1`) runs only while `flaws > 0`; at `flaws: 0` a still eye runs no timer. The shared `_cellOpacity` flicker gently dims the whole eye and a small seeded wobble shifts between adjacent baked fan angles.

### Two sizes and states

- **Up close** (`detail: close`): brass/black/steel bezel with a metallic sheen, tick marks around the eye (`scale`), glass gloss and glint (`glass`), dust and the slight flicker/jitter.
- **Across the room** (`detail: room`, or a dashboard `density: room`): one big disc, no bezel detail, no scale marks, no glass reflection, flaws at 0. The phosphor and fan stay high contrast.
- **Never loaded**: dark eye with a dim green centre mark.
- **No value**: a dark eye with its fan faintly visible (`off`), never 0.
- **Stale**: the lit disc dims to about 40%, the flicker/jitter stops.

## Dekatron (`kind: dekatron`)

A ring of neon dots with one glow that hops from cathode to cathode. As a counter it is one ten-dot ring per decimal digit, so a second ring shows the tens; as a seconds hand it is one ring of 30 or 60 positions with the value walking around it.

```yaml
- type: retro
  kind: dekatron
  key: astronomy.second
  steps: 60                      # 10 (digits, default) | 30 | 60 (one ring of positions)
  look: {colour: '#ff7a3d', trail: 0.4}
```

`steps:` is a top-level property of the item:

| `steps` | What it draws |
|---|---|
| `10` (default) | One ten-dot ring per character place: the glow sits at the dot for each digit, so `cells: 2` shows tens and units. |
| `30` / `60` | One ring of 30 or 60 positions; the numeric value modulo `steps` is the glow's position (`59` is at 59, `60` wraps to 0). |

For `steps: 10` the formatted text becomes characters through the shared rules (`cells`, `align`, `format`, `on-overflow`, `missing`); for `steps: 30` / `60` the ring reads the numeric value directly. Position is `round(value) % steps`. The digits 0–9 are the only characters; everything else follows `missing:` (`blank`/`dim` leave the ring unlit, `box` lights an unknown square in the hub).

### Look

| Property | Default | What it does |
|---|---|---|
| `colour` | `'#ff7a3d'` | the lit neon glow (theme tokens such as `$accent` work) |
| `off` | `'#3a2418'` | unlit cathode dots, hub and guide ring |
| `background` | `'#0c0a09'` | glass interior; `none` leaves the board showing through |
| `glow` | `0.55` | 0..1 bloom around the lit dot |
| `trail` | `0.15` | seconds the previous position's afterglow lingers (0..2); `0` hops with no trail |
| `dot` | `0.55` | 0.2..1: dot size, smaller for 60 dots |
| `bezel` | `none` | `none`, `brass`, `black` or `steel` (up close) |
| `glass` | `true` | glass gloss up close |
| `reflection` | `true` | glint on the glass up close |

### Motion and cost

The ring is a separate baked picture and every position's glow is baked too (ten for decimal digits, 30 or 60 for a seconds ring), all cached in the shared atlas and padded by the kind's glow. A hop changes the lit position and leaves the **previous position's glow fading over `trail` seconds** (default 150 ms) — two blits, driven by the value change, not a free timer. The shared slow timer is subscribed only while a trail is fading (or when `flaws.flicker > 0`); a still dekatron runs nothing. A seconds hand moving once a second is one atlas blit plus one fading glow per second.

### Two sizes and states

- **Up close**: bezel if set, glass reflection, hub and pin, glow on the glass, dust and uneven.
- **Across the room**: one bold ring with no bezel detail or reflection; unlit dots stay faintly visible.
- **Never loaded**: a dim placeholder glow at position 0.
- **No value**: no glow; the ring dots are dimly lit, never a `0`.
- **Stale**: dims to about 40% and the trail is ignored.

## Edge-lit acrylic (`kind: edge-lit`)

Several clear sheets in a stack, each engraved with a character; an LED at the edge lights the sheet for the reading, and the fine engraved lines glow white-blue, fading into the plastic. It looks like a flat nixie.

```yaml
- type: retro
  kind: edge-lit
  key: outdoor.temperature.temperature
  format: '{:.1f}'
  cells: 4
  look: {colour: '#d8efff', glow: 0.55, edge: '#7fd8ff', stack: true}
  flaws: {ghost: 0.5, dust: 0.3}
```

### Look

| Property | Default | What it does |
|---|---|---|
| `colour` | `'#d8efff'` | lit engraving, white-blue (theme tokens work) |
| `off` | `'#28323b'` | unlit engraving ghost and sheet edges |
| `background` | `'#0e1318'` | acrylic panel; `none` leaves the board showing through |
| `edge` | `'#7fd8ff'` | LED glow along the lit sheet's edge |
| `glow` | `0.55` | 0..1 halo around the engraving |
| `thickness` | `0.028` | engraving stroke, a share of the cell height (0.005..0.12) |
| `stack` | `true` | draw the stacked sheets behind the front sheet (up close) |
| `reflection` | `true` | gloss on the acrylic (up close) |
| `speed` | `0.25` | seconds for a digit change's fade (pair flipbook) |

### Characters

The table at `resources/retro/edge-lit.yaml` holds fine single-stroke glyphs for the digits **0–9** and the symbols **`+ - . , : / % °`**; `−`, `–`, `—` and `·` are approximated to `-` and `.`. Anything else follows `missing:` (`blank`, `dim` — the unlit ghost of `8`, `box` — the lit box outline). `on-overflow: shrink` is refused because an engraved sheet is fixed hardware; a number too long for its cells follows `precision` first, then `dashes` (which the table can draw), as on the shared model.

### Motion and cost

A digit change **fades the old engraving out and the new engraving in** over `speed` seconds, as a six-frame pair flipbook baked on the shared `flipbook.py` when the new value is known and played as blits. The fixed digit pairs of a clock or counter stay cached. Each glyph's lit and ghost picture, plus the sheet panel and LED edge, is baked once by the shared atlas from `drawCell`; a static display runs no timer.

### Two sizes and states

- **Up close**: the stacked sheet edges, unlit ghost engravings of `8` behind the lit digit (driven by `flaws.ghost`), the LED glow along the bottom edge, acrylic gloss and dust.
- **Across the room**: one lit engraving per cell, no stacked sheets, no gloss, flaws at 0; the faint ghost of an empty display stays at `ROOM_GHOST` so an unlit cell still reads as a sheet.
- **Never loaded**: the dim `8` placeholder in the first cell, the rest unlit.
- **No value**: a dark sheet with the faint ghost engraving; no sheet lit, never a `0`.
- **Stale**: the lit picture dims to about 40% and the fade stops.

![Edge-lit acrylic 1 → 7 digit change, six pair-flipbook frames at 0–250 ms](../../design-references/retro-edge-lit-fade.png)

## What they cost

All three kinds are fixed pictures on the shared atlas: the eye's 64 fan angles, the dekatron's ring plus each position's glow, and the edge-lit glyph/state cells. A change is a blit (or, for the eye and edge-lit, a one-frame cross-fade / six-frame pair flipbook); idle runs no timer except the eye's flicker while `flaws > 0` and the dekatron's trail while a hop fades. Cost on the 2014 laptop ("lev") has **not yet been measured** — measure it with the item changing once a second and once a minute before calling these kinds done on that machine.
