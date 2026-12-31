# Retro displays

Old-school readouts: split-flap boards, segment displays beyond seven, nixie tubes, dot matrix, flip dots, a word clock, rolling drums, needle meters, green CRTs. They share one item, `type: retro`; a `kind:` picks the physical display. The shared model is task 67: the cells and glyph tables, the fallback chain for characters a display cannot show, the overflow rules, flaws, both sizes, the states, the atlas and flipbook that keep it cheap, and the `sound` option. Each kind adds its shapes, materials and motion; the dot matrix, flip dots and word clock are task 72, and the split-flap board and rolling drums are task 73 (below).

![Retro displays: the shared model shown with the reference kind blocks — up close with flaws, across the room, fixed text, overflow dashes, a missing glyph box, and the loading placeholder](../../design-references/retro.png)

![Retro dots: a 5x7 LED matrix, a 7x9 matrix, flip dots across the room, an LCD dot panel, an 80x12 LED sign and the word clock](../../design-references/retro-dots.png)

![Retro split-flap and rolling drums: cards up close with hinge and fold shadow, yellow cards across the room, a colon card, brass windows with 0199.0, chrome windows across the room and black windows with a decimal place](../../design-references/retro-flap-drums.png)

```yaml
- type: retro
  kind: blocks                 # the reference kind; tasks 68-75 add segments, nixie, dots, flap, drum, ...
  key: environment.temperature.temperature   # or text: 'HELLO'
  format: '{:.0f}'             # how the value becomes characters, as on a label
  cells: auto                  # character places; auto = what the format needs
  align: right                 # left | right | center inside the cells (dots centre by default)
  layout: auto                 # a kind's table layout (dots: 5x7 | 7x9)
  grid: auto                   # dots: {cols, rows}; wordclock: a list of letter rows
  scroll: {when: overflow, speed: 6}   # dots: scroll an overflowing message, dots per second
  phrase: english-five-minute  # wordclock: a rule set from resources/retro/wordclock/
  steps: auto                  # dekatron: ring positions 10 | 30 | 60
  look: {}                     # per kind: material, colour, size of segment, ...
  flaws: 0.5                   # 0 clean .. 1 very old, or {ghost: .6, lag: .3, ...}
  on-overflow: precision       # precision | dashes | shrink | scroll (scroll is the dots default)
  missing: blank               # blank | dim | box for a character the table cannot show
  stale-after: 15m             # dim to 40% and stop moving after this long without a value; null never stales
  detail: auto                 # auto (dashboard density) | room (flaws off, no caption) | close
  caption: auto                # false, a string, or auto (the unit when the cells do not carry it)
  sound: {on: false}           # an option, off by default; see Sound
```

A full board is `docs/design-references/retro.levity` with the scenario `retro`, the dots and word-clock kinds are `docs/design-references/retro-dots.levity` with the scenario `retro-dots`, and the split-flap board and rolling drums are `docs/design-references/retro-flap-drums.levity` with the scenario `retro-flap-drums`.

## The cells

A retro display is a **fixed set of character places, never a flexible text box** — that is what makes it look like itself. Cell width and height come from the item's box; the glyph table fixes the cell aspect ratio (width / height) and the item letterboxes the row of cells into the box. Nothing is in pixels, so the same item reads on a phone and a wall panel.

`cells: auto` (the default) is what the format needs: the characters of the formatted value (or fixed text), or the width a format asks for (`{:06.1f}` is 6). Set `cells` when the display has a fixed number of places (a 4-tube clock, a 3-digit counter). `align` places the characters inside those places; empty places show the display's powered-off cell (dark glass, and at close its faint ghost glyph). The fixed-cell kinds default to `align: right`; `dots` centres a message that fits by default (`align: left | right | center` works as you would expect there too). `kind: dots` and `kind: wordclock` paint a grid instead of one row of cells and take `grid:`, `layout:`, `scroll:` and `phrase:` — see **Dot matrix and flip dots** and **Word clock** below.

## A value becomes characters

`key:` reads a key or an expression (as any item does); `text:` is fixed text. `format:` formats like a label: a measurement fashions its own unit (`72°`, `46%`), a number is a Python format (`{:.1f}` or the bare `.1f`), a clock key takes an `strftime` format when it has a `%`. With no `format`, the value's own string is used.

If the text is longer than `cells`, `on-overflow` decides, so a number is never silently wrong:

| `on-overflow` | What it does |
|---|---|
| `precision` (default for fixed cells) | Drops decimal places first (`123.45` → `123`), then tries a shorter exponent form (`1e+05`). If nothing fits (or the text is not a number), it shows dashes. |
| `dashes` | A calculator's overflow: `----` across the cells, or `OFL` when the table can show `O`, `F` and `L` but no dash. |
| `shrink` | Uses as many cells as the text needs and scales the row down to fit the box. Not for fixed-hardware looks: a kind may set `shrinkable = false`, when it falls back to dashes. |
| `scroll` | `dots` only (and its default): the message is not cut; it scrolls as a strip one dot at a time (see `scroll:`). Other kinds treat it as `dashes`. With `scroll: {when: never}` an overflowing message sizes by `precision` / dashes instead. |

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
| `segments` | 68, 69 | 7, 9, 14 and 16 segment layouts, battery and weather shapes; led, VFD, LCD, plasma materials |
| `nixie` | 70 | [cold-cathode wire digits and tubes](nixie.md) |
| `dekatron`, `eye` (magic eye), `edge-lit` | 71 | [tube gauges](tube-gauges.md): a neon dot ring that hops, a green tuning eye, edge-lit engraved acrylic |
| `dots`, `wordclock` | 72 | dot matrix and flip dots (`look.mode: led \| flip \| lcd`), and the word clock letter grid — see below |
| `flap`, `drum` | 73 | split-flap board and rolling drums — see **Split-flap board** and **Rolling drums** below |
| `needle`, `chart` | 74 | needle meters and paper chart recorder |
| `crt` | 75 | [green CRT and oscilloscope](crt.md): `look.mode: scope \| vector \| text`, phosphor persistence, curved glass |

The [`segments`](segments.md) kind has its own page, **Segment displays**: `layout: 7 | 9 | 14 | 16 | battery | weather` (or a file name), the segment geometry in `resources/retro/segments/<layout>.yaml`, the `thickness`, `gap`, `slant`, `dp` and `colon` options, and a contact sheet of every glyph. Its full board is `docs/design-references/segments.levity` with the scenario `segments`.

The [`crt`](crt.md) kind has its own page, **CRT and oscilloscope**: `look.mode: scope | vector | text` — a phosphor trace of a key's series with flipbook persistence, stroke letters and a pixel terminal — with `phosphor`, `persistence`, `graticule`, `curvature`, `scanlines`, `glow`, `bezel`, `reflection` and `window`. Its full board is `docs/design-references/retro-crt.levity` with the scenario `retro-crt`.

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

## Dot matrix and flip dots (`kind: dots`)

A grid of dots, each on or off, drawing characters, small graphics or a sentence, as on old printers, LED signs and bus display boards.

```yaml
- type: retro
  kind: dots
  key: environment.condition.text          # or text: 'HELLO'
  grid: {cols: 64, rows: 16}               # the dot grid, in dots (cols x rows); default 64 x 16
  layout: 5x7                              # 5x7 (default) | 7x9 — the bitmap font
  scroll: {when: overflow, speed: 6}       # when: overflow | always | never; speed in dots/second
  look: {mode: led, shape: round, pitch: 0.9, on: '#ffb000', off: auto, background: '#15120d'}
```

`grid` is in **dots**, not characters: characters are 5x7 (or 7x9) dot cells followed by a one-dot gap, and another line of characters is separated by one dot row. Text is drawn as lines (`\n` breaks a line while it all fits); a message that fits is centred by default (`align: left | right | center`). With `grid: {cols: 48, rows: 7}` about eight 5x7 characters fit in one line.

The bitmap fonts are ours, in `resources/retro/dots/5x7.yaml` and `7x9.yaml` (see `resources/retro/dots/README.md`): printable ASCII, `°`, and Latin-1 letters and common symbols through `approximations:` (`é: E`, `ñ: N`, `×: X`, …). A character the table cannot show follows `missing:` (`blank`, `dim` — the unknown box in the `off` colour, or `box` — the hollow box lit). The `placeholder` glyph is the loading diamond in the first cell. `layout: 7x9` is a wider, taller cut of the same 5x7 shapes; `aspect` and `gap` in the table put one dot of space between cells.

The `look:` of `dots`:

| Property | Default | What it does |
|---|---|---|
| `mode` | `led` | `led`: lit dots with a soft halo; `flip`: bus-sign discs, black on one side and bright on the other, with a flip wave on a change; `lcd`: flat dots with no halo or bloom |
| `shape` | `round` | `round` or `square` dots; `flip` discs are always round |
| `pitch` | `0.9` | 0.2..1: the share of a dot slot the dot fills (smaller is a coarser, airier grid) |
| `on` | `'#ffb000'` | lit dot / bright disc colour (theme tokens such as `$accent` work) |
| `off` | `auto` | unlit dot colour. `auto` is a dark version of `on` mixed with the background, or black for `flip` |
| `background` | `'#15120d'` | panel behind the dots; `none` leaves the board showing through |
| `glow` | `0.35` | 0..1 soft halo around lit dots; `lcd` is always flat |
| `wave` | `0.45` | flip only: 0..3 seconds the row-by-row flip wave takes |

### Scrolling

A message wider than the grid scrolls instead of overflowing: the dots-specific default is `on-overflow: scroll`. `scroll:` says when and how fast:

- `when: overflow` (default) — scroll only when the message does not fit; `always` scrolls even a short message; `never` disables scrolling and an overflowing message falls back to `on-overflow: precision` / dashes.
- `speed` — dots per second, 0.1 to 120 (default 6). The shared slow timer advances the strip; the step is a dot at a time.

The message is baked once into a **strip image** (our dot renderer, cached by bytes) and painted as two blits shifted by the current dot offset; a new reading bakes a new strip, not a frame. The strip wraps after the last character plus one blank character of gap. Automatic line breaks are ignored while scrolling (newlines become spaces), so the whole message shows as one line. A **stale** display freezes at its last offset, dims to 40% and lets the shared timer go (the moving sign stopping is the cue).

### Flip dots

With `look.mode: flip`, each dot is a disc whose two sides are `on` (bright) and `off` (black). On a reading change only the discs whose bit changed flip, in a **wave** down the board: a dot's start is delayed by its row (a share of `wave` seconds) with a little seeded jitter (the `lag` flaw widens it), and it squashes through a three-frame turn (old side, edge, new side). The unchanged dots are blitted from the old strip; the animation's cost is bounded by the number of changed dots, not the grid. A still board runs no timer; a scrolling board does not also flip. At the across-the-room size the flip discs still read as bold discs, while with `led` / `lcd` the flaws go to 0 and unlit dots disappear.

### Empty, stale and sizes

- **Never loaded**: the loading diamond in the first cell, the rest of the grid unlit (powered but blank).
- **No value**: the unlit dot field only (never `0`); at close the faint unlit dots show, at `detail: room` they vanish with the flaws.
- **Stale**: 40% opacity, scrolling and flipping stop, the picture stays where it was.
- **Across the room**: bold dots, no unlit dots, no flaws. **Up close**: faint unlit dots, glow, dust and uneven dots.

## Word clock (`kind: wordclock`)

A grid of letters where the words of the time light up and the other letters stay dim. The phrase rules are a small rule set; the grid is data, so it can be any language or a custom puzzle.

```yaml
- type: retro
  kind: wordclock
  grid: ['ITLISASTIME', 'ACQUARTERDC', ...]    # optional: the rule's own grid is the default
  phrase: english-five-minute                  # a rule set from resources/retro/wordclock/
  look: {on: '#ffb000', off: '#4a3e2c', background: '#0f0e0c', shape: round, pitch: 0.85, glow: 0.35, fade: 0.35}
```

- `grid` is a list of equal-length letter rows. Omitted, the rule's default grid is used. Every row must be the same length, every letter must be one the dots font can show (or an approximation it folds), and the grid must be able to spell every word the rule uses, left to right on one row.
- `phrase` names a JSON rule set in `resources/retro/wordclock/`; `english-five-minute` is the default and the only one shipped. Its grid is 11 x 10 and spells `IT IS`, `A QUARTER`, `TWENTY FIVE`, `HALF`, `PAST`, `TO`, the hours and `OCLOCK`, with separate minute and hour `TEN` and `FIVE` cells so phrases like `IT IS TEN PAST TEN` read in order.
- Words are lit in **reading order** (row by row): each word lights the first occurrence that starts after the previous word's last cell. The time rounds to the **nearest five minutes** (ties up), so 09:15 is `IT IS A QUARTER PAST NINE`, 15:40 is `IT IS TWENTY TO FOUR`, 23:55 is `IT IS FIVE TO TWELVE`, and both noon and midnight are `IT IS TWELVE OCLOCK`. A custom rule names its own `grid`, `it` prefix, twelve `hours` words and a `minutes` map with `before` / `after` words and an optional `hourOffset: 1` for "to" phrases (see the file and `retro/wordclock.py` for the format). A phrase or grid that cannot show the words it needs is an error tile naming the problem.
- `look:` — `on`, `off` (the dim letter colour), `background`, `shape` (`round` | `square`), `pitch` (0.2..1), `glow` (0..1) and `fade` (0..5 seconds the lit set takes to change). The letters are drawn with the dots 5x7 bitmap font and cached in the shared glyph atlas.
- It draws from the clock, not a key: there is no `key:`/`text:`, no value to go stale, and the loading/empty states do not apply. The shared slow timer wakes it each tick, but it only **repaints when the five-minute phrase changes**; the change fades over `look.fade` seconds and then the display is idle again. Hidden, it costs nothing.
- Across the room the flaws go to 0 and the phrase stays bold; up close the whole matrix shows faintly behind the lit words.

## Split-flap board (`kind: flap`)

A board of cards, each hinged at the middle: the top leaf of one card and the bottom leaf of another show one character. A change flips through the cards in order, one at a time, each card folding down until the target is up, like an airport departure board.

```yaml
- type: retro
  kind: flap
  text: 'DELAYED'                  # or key: with format:
  cells: 8
  look: {sequence: alphanumeric, card: '#12110f', ink: '#f2efe6', hinge: true, gap: 0.02, speed: 0.07}
  flaws: {lag: 0.4, tilt: 0.1}
  sound: {on: false, cue: flap}
```

![Split flap frame strips: A to F in 5 flips (all 5 frames of every card) and F to A in 21 flips (the mid frame of each)](../../design-references/retro-flap-frames.png)

The `look:` of `flap`:

| Property | Default | Range | What it does |
|---|---|---|---|
| `sequence` | `alphanumeric` | a named order or a card string/list | the cell's cards, in flip order. Named orders in `resources/retro/flap.yaml`: `alphanumeric` (blank, A–Z, 0–9, `.`, `,`, `-`, `:`, `+`, `/`, `%`, `°`), `alphabet`/`letters` (A–Z), `digits` (0–9), `numeric` (0–9, `.`, `-`, `:`). An explicit string or list makes a colour-card or status-card order of your own. |
| `card` | `'#12110f'` | colour | the card stock (theme tokens such as `$accent` work) |
| `ink` | `'#f2efe6'` | colour | the character colour (white or yellow, as on the board) |
| `hinge` | `true` | true/false | the thin hinge line across the middle (up close) |
| `gap` | `0.02` | 0–0.2 | the slit between the two leaves, a share of the cell height (up close) |
| `speed` | `0.07` | 0.01–1 s | seconds for one card to flip; a change is `distance` x `speed` |
| `frames` | `5` | 4–8 | frames baked per card flip |
| `shadow` | `0.35` | 0–1 | the fold shadow below the top leaf and above the bottom leaf |
| `shine` | `0.25` | 0–1 | the card-edge highlight and leaf shading |
| `max-active` | `4` | 1–64 | how many cells may flip at once; late cells start later |
| `lamp` | `true` | true/false | the small lamp on the frame (lit, and unlit when stale) |
| `lamp-color` | `'#ff4d3a'` | colour | the lamp's lit colour |

### Sequences and motion

A change plays `distance(old, new)` flips, each `speed` seconds, wrapping round the card order: with `sequence: alphabet`, A to F plays five flips and F to A plays twenty-one (`(1 - 5) mod 26 = 21`). A one-card step is one flip, so 9 to 0 on `digits` is a single flip. A number too long for `cells` still follows `on-overflow` (dashes or `precision`); it never invents a long run to show a wrong value.

Each flip is a pair flipbook baked once for the cell size and look: the pair is only `(current card, next card)`, so the atlas is one pair per card step x `frames`, not every card against every other card. A full `alphanumeric` look at 96 x 160 px is about 13.5 MB (44 cards x 5 frames x 4 bytes/px), under the shared 16 MB flipbook LRU (`flipbook.py`); pairs bake lazily as they are first used. The shared slow timer stops as soon as the last flip lands; a still board runs no timer.

`flaws.lag` adds a **seeded per-cell start delay** of up to `lag` seconds, so a whole-board change clatters instead of moving in lockstep: `flaws: {lag: 0.4}` gives cells different starts; `lag: 0` moves together. `look.max-active` caps how many cells animate at once — the rest wait in delay order and start as slots free up.

Characters the table cannot show follow `missing:`; lowercase folds to upper, and the table's `approximations` map accented letters and dashes to the cards the board has. A blank card is the space card (`ghost: ' '`), so an empty board shows blank cards at rest, never a zero.

### Sizes, states and sound

- **Up close**: hinge line, the gap between leaves, fold shadows, card-edge shine, a slight seeded `tilt` per cell, dust and uneven brightness.
- **Across the room** (`detail: room`): bold dark cards, high-contrast ink, no hinge, gap, shadow or shine detail; flaws go to 0.
- **Stale**: the board stays exactly as it was — a flap board cannot dim — and the small lamp on the frame goes out; no flips start while stale. The reading stays visible.
- **Sound**: off by default. `sound: {on: true, cue: flap}` plays a soft clack per card (five for A to F, one per flip step); `cue: board` plays the shorter whole-board clatter once for a multi-cell change instead. `volume`, `quiet-hours` and the master `[Display] sound-volume` work as in **Sound** below. The samples are ours: `resources/retro/sounds/flap.wav` and `board.wav`, generated procedurally and released CC0 (see `resources/retro/sounds/README.md`).

## Rolling drums (`kind: drum`)

Gas-pump and odometer digits: a numbered drum behind a glass window, turning to the new digit, with a carry that nudges the next drum early — the 9 to 0 roll on a pump.

```yaml
- type: retro
  kind: drum
  key: home.energy.used
  format: '{:06.1f}'
  look: {digits: 10, window: brass, carry: true, motion: spring}
```

![Drum carry: the three rolls of 199 to 200 (hundreds 1 to 2, tens 9 to 0, ones 9 to 0) and board snapshots showing the carry starting the tens and hundreds drums at 0.144 s and 0.288 s](../../design-references/retro-drum-carry.png)

The `look:` of `drum`:

| Property | Default | Range | What it does |
|---|---|---|---|
| `digits` | `10` | `10` | the ten digit cards 0–9 on the strip |
| `window` | `brass` | `brass`, `chrome`, `black`, `none` | the bezel material around the glass (`none` leaves the dark glass only) |
| `carry` | `true` | true/false | overlap the next drum's start during a 9 to 0 carry |
| `speed` | `0.22` | 0.01–2 s | seconds for one full digit roll |
| `motion` | `spring` | `spring`, `ease`, `linear` | `spring` eases out with a tiny overshoot (about 2.6% of a digit) and settles |
| `blur` | `0.35` | 0–1 | motion-blur copies of the moving digit |
| `frames` | `7` | 4–10 | frames baked per digit pair |
| `ink` | `'#f2efe6'` | colour | the printed digit colour |
| `background` | `'#12100d'` | colour | the module and glass ground |
| `max-active` | `6` | 1–64 | how many drums may turn at once |

The strip is the ten digits in order; a change rolls **forward** through it (9 to 0 is one step, 1 to 6 is five) behind a clipped window, with cylinder shading top and bottom and a glass highlight at the close size. `.` `-` `:` and space do not roll; they change in one frame. `flaws.ghost` shows a faint unlit digit behind the lit one (more visible up close), and `flaws.tilt` tilts a cell slightly.

### Carry

With `carry: true` and the default `0.72` lead, a drum whose right-hand neighbour wraps 9 to 0 starts at 72% of a roll after that neighbour starts, so it is already moving a fraction of a digit when the right drum clicks over. Across 199 to 200 the starts are 0, 0.144 s and 0.288 s at `speed: 0.2`; with `carry: false` all three start together. This is the same right-to-left rule for any length of carry (999 to 1000 chains the delays).

### Sizes and states

- **Across the room**: bold windows, high-contrast digits, no small glass reflections or shading detail; flaws go to 0.
- **Up close**: brass/chrome/black bezel gradients, cylinder shadow, highlight, ghost digit behind the lit one, dust.
- **No value**: dark glass with the ghost 8 (at close), never `0`; **never loaded** shows the placeholder `·` in the first window; **stale** follows the shared model (lit cells dim to about 40% and timers stop). Overflow follows `on-overflow`, so a value too long for the places shows dashes rather than a wrong reading.

### Checks

`src/LevityDash/devtools/render_retro_flap_drums.py` writes the three check sheets (the A to F and F to A frame strips, the drum carry sheet, and the full-board clatter with `lag: 0` and `lag: 0.4`):

```sh
poetry run python src/LevityDash/devtools/render_retro_flap_drums.py
poetry run python src/LevityDash/devtools/render_dashboard.py \
  docs/design-references/retro-flap-drums.png \
  --levity docs/design-references/retro-flap-drums.levity --scenario retro-flap-drums --size 1440x900
```

## Needle meters and chart recorders

These two old-school reads are **not `type: retro` kinds** — no new kind was needed
(and none was added). The needle meter is a `realtime.gauge` with a printed face and
moving-coil ballistics; the chart recorder is a `graph` with ruled paper and a pen.
Both keep the existing data, timeline, range, zones, bindings, empty and stale rules.

### Needle meter (`face:` + `ballistics:`)

```yaml
- type: realtime.gauge
  key: studio.audio.level
  title: Output
  display:
    radius: 94%
    arc: {start-angle: -55, end-angle: 55, weight: 0}
    range: {min: -20, max: 3}
    face: {style: cream, scale: vu}
    needle: {type: needle, length: 76%, width: 1.5%, ballistics: {rise: 0.3, fall: 0.3}}
```

or as the shipped preset:

```yaml
- preset: vu-meter
  props: {key: studio.audio.level, min: -20, max: 3, face: cream, scale: vu, title: Output}
```

- **`face:`** draws the dial art — paper, printed scale, bezel and glass reflection —
  as **one cached picture** per size, pixel ratio, style, range and angles. The gauge's
  own arc and ticks are hidden while the face prints the scale. Options:
  `style: cream | black`, `bezel: true | false`, `glass: true | false`,
  `mirror: true | false` (the curved reflective band under the scale on a panel meter),
  `logo: true | false` (blank maker's-logo area at the bottom), and
  `scale: auto | vu | none`. `paper`, `ink`, `red`, `metal` (and `-light`, `-edge`,
  `-hi`, `-lo`) override the style's colours if wanted.
- **`scale: vu`** prints the VU dB marks (`-20 … +3`, red above zero) and maps the
  needle as a real moving-coil VU movement does: deflection is linear in voltage, so
  `0 VU` sits about two-thirds along the scale and the marks crowd at the low end. The
  needle and the face share the same mapping. `scale: auto` uses a linear `niceTicks`
  scale; `scale: none` prints no scale (the native ticks stay visible).
- **`ballistics: {rise, fall}`** (on any needle) is a swinging meter movement: the hand
  overshoots a little and settles. `rise` is the seconds to reach 90 % of a step going
  up, `fall` going down (`300ms` shown); a single number sets both. The swing runs
  until the error is under 0.5 % (about three times the 90 % time). Absent, `animate:`
  easing and jumping behave as before. `preset: vu-meter` exposes `rise` / `fall`.
- **Empty** shows the loading dash and the needle rests at the left stop. **Stale** keeps
  the last reading and the needle stays where it is; the small pilot lamp low on the face
  goes dark (and comes back on the next reading). `face: false` / `face: none` turns the
  face off altogether.
- Variants are properties, not kinds: cream VU (`face: cream`), black faced peak meter
  with the red zone (`face: black`), and a panel meter in a rounded case with a mirror
  strip (`face: {style: cream, mirror: true}`). Two sizes ship in the gallery: a room
  card and a close view; both are the same item at a different `geometry`/`radius`.
- Check: `docs/design-references/retro-needle.levity` (scenario `retro-needle`) shows
  rest and full scale, and the black panel meter with mirror. `render.sh` or
  `render_dashboard.py --scenario retro-needle --freeze-time 2026-12-24T13:00:00 --size 1440x900`.

### Chart recorder (`paper:` on a graph)

```yaml
- type: graph
  timeframe: {hours: 24}
  paper: {colour: '#efe6c8', grid: '#b23a2a', speed: auto, pen: '#1b1a17', holes: false, drum: false}
  figures:
  - figure: temperature
    margins: {left: 0%, right: 0%, top: 6%, bottom: 8%}
    environment.temperature.temperature: {plot: {type: plot, color: '#1b1a17', weight: 0.9}}
```

or `preset: chart-recorder` with `props: {key: environment.temperature.temperature, hours: 24, title: Temperature}`.

- The paper is **one cached picture** (panel width + one feed period, at the pixel
  ratio). As the graph's own time axis advances, the picture is blitted at a shifted
  offset; no grid is redrawn per frame. Rules sit on absolute time (`speed: auto` picks
  one hour for a day-wide window, half an hour for ≥ 3 h, ten minutes for ≥ 1 h, five
  minutes for shorter; or give a span such as `30m` or `2h`). `grid: none` leaves the
  paper plain. `colour`, `grid` and `pen` take theme tokens too. `holes: true` punches
  the margin holes; `drum: true` shades the curved platen edges; `grain` (0..1,
  default 0.35) sets the paper fibre.
- The **pen** is a bright ink dot with a small bleed at the line's right end, drawn by a
  light item above the plot. On a **stale** source it lifts off the paper (muted nib
  over a shadow) and leaves the line stopped; when no data has arrived it is not drawn.
- The plot itself scrolls with the same timeframe; a recorder is just a graph with
  `paper:` plus `indicator: {enabled: false}` and `annotations: {dayLabels: {enabled: false},
  hourLabels: {enabled: false}}` (which `chart-recorder` sets for you). Slow keys
  (temperature, pressure) suit it best.
- Check: after 24 hours of live-week, `docs/design-references/retro-needle.png`
  (`retro-needle.levity`, scenario `retro-needle`, freeze `2026-12-24T13:00:00`).

## Sound

An option, off by default, on every kind:

```yaml
sound: {on: false, volume: 0.4, quiet-hours: night, cue: auto}
```

- `volume` is 0 to 1; `[Display] sound-volume` in `config.toml` is a master volume that scales every item (default 1).
- `quiet-hours` is `night` (follow the display's night mode), an explicit range `22:00-07:00`, or `never`. Silent in quiet hours.
- `cue` is `auto`, `none`, or a named cue (`flap`, `board`, `click`, `relay`, `hum`, `tick`), shipped by each kind task.
- The shared item provides the property and the hook (`soundCue`), and never delays a visual change; each kind ships its cues and the one shared player. If audio is unavailable it logs once and stays silent, never fails the item. A kind's samples live in `resources/retro/sounds/` with a licence note.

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
   - for motion: `TRANSITION = True` and `drawTransitionFrame(painter, rect, oldGlyph, newGlyph, t, ...)` (plus `transitionFrames` / `transitionDuration`); the shared pair flipbook bakes and plays the frames. A sequence-driven kind (a split-flap board) overrides `transitionPath(look, table, oldGlyph, newGlyph)` to return every glyph it passes through, one pair flip per step; `transitionDelays(look, table, oldUses, newUses)` adds per-cell start delays in seconds (a drum carry) and `maxActive(look)` caps concurrent cells. `DIM_ON_STALE = False` keeps a kind's picture from dimming when stale; `drawOverlay(...)` paints on the item frame (the flap lamp); `STEP_CUE` / `BOARD_CUE` and `playCue(...)` are the sound hooks;
   - `wantsTick(item)` for a kind that needs the shared slow timer besides flicker;
   - `SERIES = True` for a kind that reads the key's whole history through `polar.feed.openFeed` (the CRT scope); `wantsTickWhileStale(item)` for a kind that still animates after the reading went stale (the CRT fading to its baseline);
   - a kind whose display is a **grid** instead of one row of cells (a dot grid, a letter grid) sets `WHOLE = True` and paints in `drawDisplay(item, painter, rect, table, style, flaws, upClose, mode, raw, stale)` — it reads `item._grid`, `item._scroll` and `item._phrase`, caches its pictures in the shared atlas (`wordclock`) or a blit cache (`dots`), and calls `item._syncTick()` after a paint that changes whether it needs the timer (the shared item does that for it). `SELF_SOURCED = True` for a kind that draws from the clock with no `key:`/`text:` (`wordclock`); `DEFAULT_ALIGN`, `DEFAULT_OVERFLOW` and `SCROLL` set the kind's defaults, and `validateLayout` / `validatePhrase` / `validateGridSetting` refuse a setting at decode so it becomes an error tile;
   - `tick(item, now)` is called on each shared-clock tick; return True to repaint. Returning False until something changes (the word clock's minute) keeps a kind cheap;
   - top-level kind properties (segments' `layout:`, dots' `grid:` / `scroll:` / `layout:`, wordclock's `grid:` / `phrase:`) are added to `Retro` in the kind's task and read there to pick the table or the display.

3. **Register** the instance in `kinds/__init__.py`. An unknown `kind:` is an error tile naming the kinds that exist.
