# New item types (tasks 51 to 64)

Written 12-27 by the thread "Write tasks for new display types", from a read of `docs/design-guide.md` and the code at dev 37e4dbc1. In these tasks "item" is anything on a board and "display" means a physical screen, except that the code also calls the items that draw data "displays" (`Displays/` folder); the task text says "item".

## What a board can show today
Value (`realtime.text`), gauge, bar (progress, battery, pips, thermometer), graph and mini-graph (line, area, bar, band, strip, violin, with pins and thickness), polar (rose, trail, clock, radar, carousel), map (radar, temperature, wind, clouds), marks (Ink tiles), table, clock, liquid clock, moon. Containers: group, stack, grid, switch, band (with sticky), spotlight, split, slab-wall. Buttons and sliders do not exist: if controls ever happen they come with a plugin that can send commands back, and they get their own tasks then (they are not part of this set).

## The fourteen, plus two supporting tasks (65, 66)
| # | Task | New item, or | Depends on |
|---|---|---|---|
| 51 | List or feed | preset now, item when a list value exists | 41 |
| 52 | Status lights | `marks` style plus preset | none |
| 53 | Image | new item (URL sources first) | 65 for pictures that only exist as bytes |
| 54 | Picture with live pins | image + the map's pin layer | 53, map pin thread |
| 55 | Target zone | new item | none |
| 56 | Is this normal? | expression functions plus presets | 66 |
| 57 | Sentence | text interpolation plus a preset on `switch` | 56 for the "usual" words |
| 58 | Timeline | new item | 41 |
| 59 | Countdown | preset plus an `until()` expression | timestamp keys |
| 60 | Ranking | preset plus a `sorted-stack` container | 51 |
| 61 | Shares | option on `bar` and a ring | none |
| 62 | Heatmap | new item | 66 |
| 63 | Flow | new item | 45 |
| 64 | Ambient | new item hosting "effects" as styles | 56 (optional) |
| 65 | Pictures from plugins (bytes) | wire and backend support | 41 |
| 66 | Daily totals from history | history query | none |

Order is by how much each unlocks: 51, 52 and 53 first (most non-weather plugins need one of them), then 54 and 55, then 56 (it makes nearly every number meaningful and feeds 57, 52 and 64), 57, 58, 59, then 60 to 64. If the board is mostly *felt* from across the room rather than read, move 64 up.

## Shared rules
- **Two sizes** (design rule 11-19): each item says how it looks across the room and up close. Sizes are relative, never pixels (11-27).
- **Empty is not stale is not unknown.** Every task describes: no data yet (loading placeholder), no items (quiet empty state or hide), source gone quiet (dim, keep last value, show its age), and unknown (hollow, never 0 or green).
- **Lists** use numbered slots plus a count until a list value exists (`PLUGIN-CONVENTIONS.md`); keep slot reading in one function.
- **Pins** are one record and one renderer shared by the map and picture items (tasks 47 to 50, 54).
- **Names:** plugins bring data in; extensions add items, effects or displays; packs have no code. Style looks of an item are effects.
- **Performance:** the live display is CPU-limited. Animated items state a frame rate, stop when hidden, and are measured on the real machine.
- **Colour** never carries meaning alone; the `mono` theme maps good/warn/bad to greys.
- **Privacy:** the repo is public. Examples, scenarios and tests use made-up data; never log secrets or URLs with tokens.
- Each task ends with docs (`docs/config/dashboard/<name>.md`), a row in `docs/design-guide.md`, a scenario, tests, and straight to dev when green (no PR).

## Old-school displays (tasks 67 to 75)
Added 12-28 at Neal's ask: split flap, segment displays beyond seven, nixie tubes and dot matrix (**asked for**: 68, 70, 72, 73), plus suggestions (69 materials such as VFD, numitron, plasma, old LCD and bubble LED; 71 dekatron, magic eye and edge-lit; 72 flip dots and word clock; 73 rolling drums; 74 needle meters and chart recorder; 75 green CRT and oscilloscope). `67-retro-displays` is the shared model (one `type: retro` item, glyph tables, flaws, atlas and flipbook drawing for lev, characters it cannot show). Neal's rules: sound is an option, off by default (volume, quiet hours); everything is an option (flaws, colours, speeds), per task.
