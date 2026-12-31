# Segment displays

`kind: segments` is the old-school glowing bar display of calculators, clocks, gauges and test gear, with more than the usual seven segments. It is a kind of [`type: retro`](retro.md): the shared item owns the value, cells, formatting, fallback chain, overflow, flaws, states, atlas and sound option; this kind adds the layout's shapes and look.

![Segment displays: 16-segment word up close, 7-segment across the room, a clock with colon and PM, 9-segment digits, 14-segment fallback and battery and weather shapes](../../design-references/segments.png)

```yaml
- type: retro
  kind: segments
  layout: 16                   # 7 | 9 | 14 | 16 | battery | weather, or a file in resources/retro/segments/
  key: indoor.temperature.temperature#lounge
  format: '{:.1f}'
  cells: 5
  look:
    slant: 6deg                # italic, as on old watches
    thickness: 0.11            # bar thickness, a share of the cell height
    gap: 0.04                  # gap between bar ends, a share of the cell height
    dp: true                   # decimal point and comma parts
    colon: false               # the colon parts (turn on for a clock)
```

A full board is `docs/design-references/segments.levity` with the scenario `segments`; render it with `docs/design-references/starter/render.sh`.

## Layouts

`layout:` picks a table in `resources/retro/segments/`. With no `layout`, the item uses `7`.

| `layout` | What it is | Letters |
|---|---|---|
| `7` | seven-segment digits (the calculator display) | some letters, the classic approximations; hard to read, use `14` or `16` for words |
| `9` | seven segments plus two diagonals: a better `4`, `7` and `9` | more letters, still approximations |
| `14` | fourteen-segment starburst: letters and digits, a star in the middle | full `A-Z` |
| `16` | sixteen-segment: fourteen plus split top and bottom bars | full `A-Z`, the clearest for words |
| `battery` | a battery outline with ten fill bars | digits `0`-`9` are levels (0 is empty, 9 is nine bars); `%` is full |
| `weather` | fixed-segment weather glyphs on an LCD | `S` sun, `P` partly cloudy, `C` cloud, `R` rain, `T` storm, `N` snow, `F` fog, `W` wind, `M` moon |

Any other name is a file in `resources/retro/segments/`: put `<name>.yaml` there and `layout: <name>` works with no code change.

The weather layout takes its glyphs as text (`text: 'SRT'`), and the battery takes a 0–9 reading (`format: '{:.0f}'`, for a percentage scale it first into 0–9 in an expression or `format`). A clock uses a key that publishes a time and an `strftime` format such as `format: '%H:%M'`; set `colon: true` to light the colon cell and add a separate `PM`/`AM` tile or text if the board wants 12-hour marks.

## Characters a segment display can show

Every layout's table has `coverage` (the characters it can show) and `approximations` (characters mapped to one it can): accented letters to their base (`é: E`, `ñ: N`), `µ: U`, `×: X`, `£: L`, `−` to `-`. Lowercase folds to uppercase. `%` is a real glyph (a slash and two dots), and the tables cover digits, `-`, space, `_`, `°`, `+`, `/`, `.`, `,` and `:`.

The **7-segment** table deliberately has no `K`, `M`, `W` or `X`: they are not guessed (an `M` drawn as two n-shapes misreads) and follow the item's `missing:` policy as `missing:`. The other text layouts cover all of `A-Z`. The 7 and 9 segment letters are the usual approximations of digits; they are allowed, but use 14 or 16 segments for a word.

The minus sign is the middle `g` bar. A decimal point, comma or colon sits in its own cell: `.` and `,` light the decimal point and comma-tail parts (off with `dp: false`), and `:` lights the colon dots (on with `colon: true`). If the text is longer than `cells`, the shared `on-overflow` rule applies; segments are fixed hardware, so `shrink` falls back to dashes.

## Look

The default look is a red LED until the materials of task 69 are built (a `material:` will be a property of this kind). Every other detail is an option:

| Property | Default | Range / values | What it does |
|---|---|---|---|
| `color` | `'#ff3b1e'` | a colour or theme token such as `$accent` | lit segments |
| `off` | `'#3a0c07'` | a colour or `none` | unlit ghost segments behind the lit ones, and an empty display |
| `background` | `'#140a08'` | a colour or `none` | cell glass; `none` leaves the board showing through |
| `glow` | `0.35` | 0..1 | soft halo around lit bars |
| `thickness` | `0.11` | 0.02..0.30 | bar thickness, a share of the cell height |
| `gap` | `0.03` | 0..0.20 | gap between bar ends, a share of the cell height |
| `slant` | `0` | -30..30 degrees, number or `'6deg'` | italic shear |
| `dp` | `true` | true / false | the decimal point and comma parts light `.` and `,` |
| `colon` | `false` | true / false | the colon parts light `:` |

All sizes are shares of the cell, never pixels: the glyph table's `aspect` fixes the cell shape and the item letterboxes the row to its box.

## Two sizes, empty and stale

- **Across the room:** 3 or 4 cells of 7-segment, thick bars, flaws at 0, no ghost segments behind the lit bars, no caption.
- **Up close:** all cells, the unlit segments faintly showing, a bevel and a small unit caption (`caption: auto`).
- **Empty and stale:** as in the shared model — blank cells with ghost segments when there is no value, a loading placeholder in the first cell, and stale lit cells dim to about 40%.

## Geometry is data

A layout file is the whole shape. `segments` maps each segment to a polygon on a unit cell, with `x` from `0` to `aspect` and `y` from `0` to `1` (top to bottom); `glyphs` maps a character to the segment names it lights; `fixed` names the parts (dots, punctuation, weather icons) that keep their shape while `thickness`, `gap` and `slant` reshape the bars:

```yaml
kind: segments
layout: '7'
aspect: 0.64
gap: 0.08                      # space between cells, a share of the cell height
thickness: 0.11                # nominal bar thickness the polygons were drawn at
segments:
  a: [[0.03, 0.08], [0.074, 0.025], [0.506, 0.025], [0.55, 0.08], ...]
  dp: [[0.635, 0.875], ...]
fixed: [dp, comma, colonTop, colonBot, deg, slash, pctTop, pctBot, plusV]
coverage: "0123456789ABCDEFGHIJLNOPQRSTUVYZ-+_.,:/%° "
approximations: {"é": "E", "µ": "U", ...}
ghost: '8'
placeholder: placeholder
default-cells: 4
glyphs:
  '0': ['a', 'b', 'c', 'd', 'e', 'f']
  A: ['a', 'b', 'c', 'e', 'f', 'g']
  '%': ['slash', 'pctTop', 'pctBot']
  box: ['a', 'b', 'c', 'd', 'e', 'f', 'g']
```

To add a layout, copy a file, change `segments` and `glyphs`, and set `layout:` to its file name. The shared model does the rest.

## Tests

`tests/ui/test_retro_segments.py` renders a contact sheet of every character in every layout at both sizes, checks the fallback chain with `é`, `µ`, `%` and a lowercase word, checks overflow dashes on a three-cell `1234`, the colon and decimal-point options, the clock with colon and AM/PM, the battery levels and weather glyphs, the look geometry, and the shared atlas blit.
