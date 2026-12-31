# Retro displays

Old-school readouts: split-flap boards, segment displays beyond seven, nixie tubes, dot matrix, rolling drums, needle meters, green CRTs. They share one item, `type: retro`; a `kind:` picks the physical display. The shared model is task 67: the cells and glyph tables, the fallback chain for characters a display cannot show, the overflow rules, flaws, both sizes, the states, the atlas and flipbook that keep it cheap, and the `sound` option. Each kind adds its shapes, materials and motion.

![Retro displays: the shared model shown with the reference kind blocks — up close with flaws, across the room, fixed text, overflow dashes, a missing glyph box, and the loading placeholder](../../design-references/retro.png)

```yaml
- type: retro
  kind: blocks                 # the reference kind; tasks 68-75 add segments, nixie, dots, flap, drum, ...
  key: environment.temperature.temperature   # or text: 'HELLO'
  format: '{:.0f}'             # how the value becomes characters, as on a label
  cells: auto                  # character places; auto = what the format needs
  align: right                 # left | right | center inside the cells
  look: {}                     # per kind: material, colour, size of segment, ...
  flaws: 0.5                   # 0 clean .. 1 very old, or {ghost: .6, lag: .3, ...}
  on-overflow: precision       # precision | dashes | shrink
  missing: blank               # blank | dim | box for a character the table cannot show
  stale-after: 15m             # dim to 40% and stop moving after this long without a value; null never stales
  detail: auto                 # auto (dashboard density) | room (flaws off, no caption) | close
  caption: auto                # false, a string, or auto (the unit when the cells do not carry it)
  sound: {on: false}           # an option, off by default; see Sound
```

A full board is `docs/design-references/retro.levity` with the scenario `retro`.

## The cells

A retro display is a **fixed set of character places, never a flexible text box** — that is what makes it look like itself. Cell width and height come from the item's box; the glyph table fixes the cell aspect ratio (width / height) and the item letterboxes the row of cells into the box. Nothing is in pixels, so the same item reads on a phone and a wall panel.

`cells: auto` (the default) is what the format needs: the characters of the formatted value (or fixed text), or the width a format asks for (`{:06.1f}` is 6). Set `cells` when the display has a fixed number of places (a 4-tube clock, a 3-digit counter). `align` places the characters inside those places; empty places show the display's powered-off cell (dark glass, and at close its faint ghost glyph).

## A value becomes characters

`key:` reads a key or an expression (as any item does); `text:` is fixed text. `format:` formats like a label: a measurement fashions its own unit (`72°`, `46%`), a number is a Python format (`{:.1f}` or the bare `.1f`), a clock key takes an `strftime` format when it has a `%`. With no `format`, the value's own string is used.

If the text is longer than `cells`, `on-overflow` decides, so a number is never silently wrong:

| `on-overflow` | What it does |
|---|---|
| `precision` (default) | Drops decimal places first (`123.45` → `123`), then tries a shorter exponent form (`1e+05`). If nothing fits (or the text is not a number), it shows dashes. |
| `dashes` | A calculator's overflow: `----` across the cells, or `OFL` when the table can show `O`, `F` and `L` but no dash. |
| `shrink` | Uses as many cells as the text needs and scales the row down to fit the box. Not for fixed-hardware looks: a kind may set `shrinkable = false`, when it falls back to dashes. |

A sign or decimal point a real display lacks (a nixie has no minus tube) is a glyph the kind can add as a small separate part: its table maps `-` or `.` in `approximations:` to a part glyph (`minus`, `point`). Where the kind has no such part the character follows `missing:`, and a value too long for the places follows `on-overflow`.

## Characters a display cannot show

Every kind has a **glyph table** in `resources/retro/<kind>.yaml`, or `resources/retro/<kind>/<layout>.yaml` when it has layouts. Each character maps to what lights (`A: [a, b, c, e, f, g]`); the table lists its `coverage` (the characters it can show) and an `approximations` map. The fallback chain, in order:

1. **exact** — the character is in the table;
2. **fold case** — a lowercase character to uppercase, where the table is uppercase only;
3. **approximations** — the table's map, such as `é: E`, `µ: U`, `°: °` or a named part glyph;
4. **`missing:`** — `blank` (nothing lights), `dim` (the cell shows an unlit ghost of the kind's unknown glyph) or `box` (the kind's unknown glyph, a filled block or a top-bar, lit).

A missing glyph is logged once per character and kind at INFO, never once a frame.

## Flaws

The flaws are what sell the material and must never change the reading. One property, `flaws: 0..1` (default `0.35`), or a map of named switches:

```yaml
flaws: 0.5
flaws: {ghost: 0.6, lag: 0.3, uneven: 0.4, dust: 0, flicker: 0.05}
```

| Flaw | Default at `flaws: 1` | What it does |
|---|---|---|
| `ghost` | 0.6 | the unlit glyphs behind the lit one, and the ghost cells of an unused place |
| `uneven` | 0.35 | a different brightness on each cell |
| `dust` | 0.25 | specks on the glass |
| `flicker` | 0 | an occasional slow dim; off by default so a still display runs no timer |
| `lag` | 0 | per-cell start delays for a kind's motion (flap clatter, flip wave) |
| `wear` | 0 | age, such as cathode poisoning on a nixie |
| `dead` | 0 | a dead segment. Off by default; a kind that honours it must never let a digit read as another |
| `tilt` | 0 | slight per-cell misalignment (flap, drum) |

A number scales the defaults; a mapping sets the named flaws and leaves the rest at their defaults. A kind may add its own flaw keys. Every flaw comes from a **seeded per-cell random**, so the same board always gives the same dust and renders and tests are stable. Every flaw goes to **0 at the across-the-room size** (`detail: room`, or a dashboard `density: room`), so the number stays crisp; it shows up close.

## Two sizes

- **Across the room** (`detail: room`): few cells, big and high contrast, flaws at 0, no caption. No labels.
- **Up close** (`detail: close`, or the default `auto` when the dashboard's density is not `room`): the full material — ghost glyphs behind the lit ones, dust, uneven glow, and a small caption line under the cells (`caption: auto` shows the unit when the cells do not already carry it; a string writes your own; `false` turns it off).

Sizes are shares of the item's box, never pixels.

## Empty and stale

| State | What it shows |
|---|---|
| **Never loaded** | The loading placeholder glyph in the first cell; the rest of a clean display is dark glass. |
| **No value** (the source published `None`) | An unlit display with its ghost glyphs — powered but blank. Never `0`. |
| **Normal** | The reading. |
| **Stale** (no delivery for `stale-after`, default `15m`; `null` never stales) | The lit cells dim to about 40 percent, flicker and breathing stop, and the reading stays visible. |

## Cheap on an old display

A retro display is mostly fixed pictures:

- **Atlas.** For one kind, table, cell size, look, theme and flaw setting, a glyph's lit picture and its unlit/ghost picture are made once on a worker (`atlas.py`) and kept by the bytes of that description (LRU, 24 MB). A character change swaps pictures; painting is a blit. Until a picture lands the live draw carries on, so nothing waits.
- **Pair flipbook.** A motion kind's change from glyph A to glyph B is a short sequence of frames baked once per pair on a worker (`flipbook.py`, LRU, 16 MB) and played as blits; a clock's 60 digit pairs are a fixed set. Until the frames land the kind draws the frame live.
- **Idle is free.** A static display runs no timer. Flicker, breathing, a flip: one shared slow timer (`ticker.py`, ~6 fps) serves every retro item on the board and stops as soon as no moving item is visible (a hidden board costs nothing).
- **GPU only where it pays.** A CRT's phosphor persistence or a nixie's glow may be shader work on the Quick board; on the ordinary board it is baked.
- Measure on the target machine before calling a kind done, with the item changing once a second and once a minute.

## Kinds

| `kind` | Task | What it is |
|---|---|---|
| `blocks` | 67 (this model) | the reference kind: chunky 3×5 square blocks. It exists to exercise and demonstrate the model (table, atlas, flaws, states, overflow) before the old-school kinds. |
| `segments` | 68, 69 | 7, 9, 14 and 16 segment layouts, battery and weather shapes; made of the six segment materials below (shared, task 69) |
| `nixie` | 70 | cold-cathode wire digits and tubes |
| `dekatron`, `magic-eye`, `edge-lit` | 71 | tube gauges and edge-lit acrylic |
| `dots`, `wordclock` | 72 | dot matrix, flip dots, word clock |
| `flap`, `drum` | 73 | split-flap board and rolling drums |
| `needle`, `chart` | 74 | needle meters and paper chart recorder |
| `crt` | 75 | green CRT and oscilloscope |

The [`segments`](segments.md) kind has its own page, **Segment displays**: `layout: 7 | 9 | 14 | 16 | battery | weather` (or a file name), the segment geometry in `resources/retro/segments/<layout>.yaml`, the `thickness`, `gap`, `slant`, `dp` and `colon` options, and a contact sheet of every glyph. Its full board is `docs/design-references/segments.levity` with the scenario `segments`.

The `blocks` kind's `look:`:

| Property | Default | What it does |
|---|---|---|
| `color` | `'#ffb000'` | lit blocks (theme tokens such as `$accent` work) |
| `off` | `'#3a2a10'` | ghost blocks behind the lit ones, and an unlit display |
| `background` | `'#15120d'` | cell glass; `none` leaves the board showing through |
| `shape` | `square` | `square` or `round` blocks |
| `glow` | `0.35` | 0..1 soft halo around lit blocks |
| `material` | none | a segment material (below); with it the cell is drawn from the material's lit/ghost pictures instead of vector blocks |

## Segment materials (task 69)

The same segment layout made of different stuff. A **material** is a look, not a kind: given one glyph's lit mask and unlit mask it returns the lit picture, the ghost picture (the unlit segments faintly visible on the glass) and the glass `paper` under them, as premultiplied RGBA. Numpy only, like the text looks (`lib/ui/retro/materials/`), made on the atlas worker and cached by picture key. A material declares `REACH` (how far its glow reaches past the cell, shares of the cell height, as a text look does) and `SETTINGS`; the shared item pads the atlas picture by `REACH` so the glow is not clipped.

![Segment materials: LED, VFD, numitron, plasma, old LCD and bubble LED, each drawing the same 16-segment "16" sample at three cell sizes](../../design-references/retro-materials.png)

Six materials, all sharing the 16-segment sample at `lib/ui/retro/materials/sample.py`:

| Material | Picture | What it is | Settings (default) |
|---|---|---|---|
| `led` | ![LED](../../design-references/retro-materials/led.png) | flat glowing bars with a soft bloom, the classic. Aliases `led-red`, `led-green` and `led-amber` only change the default colour. | `colour` (`#ff3b1f`), `off` (`#3a100a`), `background` (`#0b0908`), `glow` (0.5), `reflection` (0.12) |
| `vfd` | ![VFD](../../design-references/retro-materials/vfd.png) | teal-blue-green phosphor, a fine **mesh grid** in front, a faint filament line across the glass, slightly uneven brightness segment to segment, a cool glow on the glass round the digits. | `colour` (`#7fffd4`), `off` (`#16362f`), `background` (`#06110f`), `glow` (0.5), `mesh` (0.6), `filament` (true), `uneven` (0.12), `reflection` (0.15) |
| `numitron` | ![Numitron](../../design-references/retro-materials/numitron.png) | each segment is a tiny incandescent **filament**: a thin pale hot core in an amber body, wires visible; warms in 120 ms and cools in 400 ms. | `colour` (`#ffd48a`), `off` (`#3b1a0d`), `background` (`#0c0906`), `glow` (0.5), `warm` (0.12 s), `cool` (0.40 s), `wires` (true), `uneven` (0.10), `reflection` (0.12) |
| `plasma` | ![Plasma](../../design-references/retro-materials/plasma.png) | flat orange digits with a soft halo, the pinball look; each segment is bright **dots-in-a-bar** and shimmers a little (baked, so no timer). `dots: 0` gives plain bars. | `colour` (`#ff6a1f`), `off` (`#3a1808`), `background` (`#100705`), `glow` (0.6), `dots` (0.7), `shimmer` (0.25), `reflection` (0.12) |
| `lcd` | ![Old LCD](../../design-references/retro-materials/lcd.png) | old grey-green liquid crystal: dark segments on a pale ground, unused segments faintly visible, a liquid-crystal offset **shadow** under the digits, a slight viewing-angle gradient across the glass. No glow. | `colour` (`#1b2619`), `off` (`#8f9c82`), `background` (`#c6ccb4`), `shadow` (0.35), `angle` (0.25), `ghost` (0.65), `reflection` (0.08) |
| `bubble-led` | ![Bubble LED](../../design-references/retro-materials/bubble-led.png) | a tiny red dot row under a **magnifying dome**: the digits are a dot grid, magnified and bowed by the lens, with a curved glass highlight. `dome: 0` leaves the dots flat. | `colour` (`#ff2a1a`), `off` (`#360d08`), `background` (`#0a0706`), `glow` (0.5), `dome` (0.55), `dot` (0.55), `highlight` (true), `reflection` (0.04) |

Every colour setting takes a `#rrggbb` hex or a theme token such as `$accent`; `background: none` leaves the board showing through. A material's settings are validated on load (an unknown material or setting is an error tile naming what exists), and saved back exactly as written.

### The look

```yaml
- type: retro
  kind: segments             # when task 68 lands; today `kind: blocks` demonstrates it
  look:
    material: vfd
    colour: '#7fffd4'
    mesh: 0.6
    filament: true
    glow: 0.5
```

Material pictures are made once per glyph, cell size, look, theme and flaw setting on the atlas worker and cached by bytes; the same look on two items shares one picture. The lit and ghost pictures are drawn as layers over `paper`: paper first, the unlit ghost (faintly behind lit segments, fully for an empty display), then the lit segments and their glow. `REACH` pads each picture; the shared item gives the atlas picture that padding and blits it over the cell plus its padding, so the bloom is never cut off at the cell edge.

### Two sizes

- **Across the room** (`detail: room`): the glow is lowered to about half (`glow × 0.55`), and `mesh`, `filament`, `wires` and `reflection` are turned off so they do not alias. Bars stay bold and high contrast.
- **Up close**: the full material — mesh, filament wires, glass reflection, ghost segments, shadow and viewing-angle gradient.

### Motion

Only `numitron` moves: the fade is a short **pair flipbook** between the two states, baked per digit change by the shared `flipbook.py` (10 frames, 400 ms). Shared segments stay hot; new segments warm in 120 ms; old segments cool in 400 ms, so the old segment lingers while the new one arrives. The other materials change instantly; `plasma`'s shimmer is baked into the still picture, so a static display runs no timer.

![Numitron fade, 1 to 6, frames at 0, 60, 120, 200, 300 and 400 ms](../../design-references/retro-numitron-fade.png)

### Empty and stale

Per the shared model: an empty display is paper plus the ghost picture (for `lcd` that is natural — the ghost segments on the pale ground); never `0`. Stale dims the cells to about 40% and stops timers. For `lcd` the dark segments fade towards their pale ground rather than losing a glow (the ghost stays on the glass); for the glowing materials the lit bars and their halo dim to 40%.

### Wiring when task 68 lands

Task 69 is the material layer, independent of the segment kind. `kind: blocks` accepts `look: {material: ...}` today so the materials are exercised through the real item, atlas, padding and flipbook. Task 68's `segments` kind should:

1. resolve its look with `material.resolveStyle(name, look, upClose)` and return `material.cellPad(style)` from `cellPad(style)`;
2. build its glyph's lit mask and the cell's other-segment mask (its 16-segment geometry), then call `material.pictures`, `material.paper` and `material.drawLayer` exactly as `kinds/blocks.py` does;
3. override `hasTransition(look)` for `material: numitron`, use `transitionDuration` from `warm`/`cool`, and in `drawTransitionFrame` call `material.transition(...)` with the old and new masks.

The padded atlas and pair flipbook support in `item.py` (`kind.cellPad(style)` and `kind.hasTransition(look)`) is general and already done; other kinds get it free when they return scale masks.

### Example and render

`docs/design-references/retro-materials.levity` with scenario `retro-materials` shows all six on the `blocks` kind; the contact sheet, per-material pictures and numitron fade are generated headless by:

```sh
poetry run python src/LevityDash/devtools/render_retro_materials.py
poetry run python src/LevityDash/devtools/render_dashboard.py \
  docs/design-references/retro-materials-board.png \
  --levity docs/design-references/retro-materials.levity --scenario retro-materials --size 1440x900
```

## Sound

An option, off by default, on every kind:

```yaml
sound: {on: false, volume: 0.4, quiet-hours: night, cue: auto}
```

- `volume` is 0 to 1; `[Display] sound-volume` in `config.toml` is a master volume that scales every item (default 1).
- `quiet-hours` is `night` (follow the display's night mode), an explicit range `22:00-07:00`, or `never`. Silent in quiet hours.
- `cue` is `auto`, `none`, or a named cue (`flap`, `click`, `relay`, `hum`, `tick`), shipped by each kind task.
- The shared item provides the property and the hook (`soundCue`), and never delays a visual change; each kind ships its cues and the one shared player. If audio is unavailable it logs once and stays silent, never fails the item.

## Writing a kind

The item owns the reading and the rules; a kind owns shapes, material and motion.

1. **The table** at `resources/retro/<kind>.yaml` (or `<kind>/<layout>.yaml` for a layout):

   ```yaml
   kind: segments
   aspect: 0.62                 # cell width / height; the item letterboxes to this
   gap: 0.06                    # space between cells, a share of the cell height
   coverage: "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-+_.:,/%° "
   approximations: {é: E, µ: U, '°': '°'}
   ghost: '8'                   # the unlit glyph for an empty display (default 8, if in the table)
   placeholder: placeholder     # the loading glyph (default: `placeholder`, else `box`)
   default-cells: 4
   glyphs:
     0: [a, b, c, d, e, f]
     A: [a, b, c, e, f, g]
     box: {…}                  # the kind's unknown glyph, for `missing: box`
     placeholder: {…}          # optional loading glyph
     minus: {…}                # optional separate part, named by `approximations`
     point: {…}
   ```

   The glyph values are yours — segment lists, wire outlines, bitmaps; the shared model only passes the glyph key through. Any top-level key that is not table metadata is a glyph too (the brief's `A: [...]` form). Extra geometry for a layout goes in the same file (`table.data`).

2. **The kind** in `Displays/retro/kinds/<kind>.py`, a `RetroKind` (`kinds/base.py`):

   - `name`, `DEFAULT_LOOK`, `DEFAULT_FLAWS`, `shrinkable`;
   - `normalizeLook` and `resolveStyle` — validate `look:` and turn it into plain values (theme tokens `$accent` resolved to colours) for a picture key and a paint;
   - `drawCell(painter, rect, glyph, state, style, flaws, table, upClose)` — one cell, with states `lit`, `ghost`, `blank`, `missing-blank`, `box`, `placeholder`;
   - for motion: `TRANSITION = True` and `drawTransitionFrame(painter, rect, oldGlyph, newGlyph, t, ...)` (plus `transitionFrames` / `transitionDuration`); the shared pair flipbook bakes and plays the frames;
   - `wantsTick(item)` for a kind that needs the shared slow timer besides flicker;
   - top-level kind properties (segments' `layout:`) are added to `Retro` in the kind's task and read there to pick the table.

3. **Register** the instance in `kinds/__init__.py`. An unknown `kind:` is an error tile naming the kinds that exist.
