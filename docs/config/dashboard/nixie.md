# Nixie tubes

Cold-cathode tubes: a glass envelope holds ten bent-wire digits stacked in depth, the **lit one glowing orange**, the others dark but visible behind it. A faint mesh anode, rounded glass with a reflection, a warm bloom on the glass, a base with pins and a small stripe of orange along the lit digit's neon haze make the material. A row of tubes with a comma or a neon dot between them is a clock.

`kind: nixie` is one kind of [`type: retro`](retro.md); read that page first for the shared cells, glyph fallback, overflow, flaws, states and the atlas/flipbook model.

```yaml
- type: retro
  kind: nixie
  key: indoor.temperature.temperature#lounge
  format: '{:.0f}'
  cells: 4
  look: {tube: tall, colour: '#ff8a3a', glow: 0.6, mesh: 0.4, base: true, neon-dots: true}
  flaws: {ghost: 0.7, uneven: 0.4, flicker: 0.1}
```

![Nixie tubes: tall up close with the ghost stack, round across the room, flat with all ten wire digits, a signed decimal, overflow dashes and the missing-glyph box](../../design-references/nixie.png)

Made-up example: `docs/design-references/nixie.levity` with scenario `nixie`.

## The tubes

Each tube draws its ten wire cathodes in depth. The order is selectable: `stack: standard` puts 0 at the back and 9 at the front; `stack: reverse` puts 0 at the front. Back digits are drawn first, a little thinner and offset for perspective; the lit digit is drawn last and hottest. The wire outlines live in `resources/retro/nixie/`, one table per style:

| `look.tube` | Style | Envelope and digits |
|---|---|---|
| `tall` (default) | thin tall IN-12 style | narrow capsule, slim upright digits, small base |
| `round` | round IN-18 style | bulbous envelope, rounder digits, wider base |
| `flat` | flat Z568 style | squarer envelope, angular chamfered digits |

## The characters

A tube shows the digits 0–9, plus the extra shapes `+`, `-`, `.`, `,` and space. The minus is a wire shape inside the tube; a period or comma burns as a little neon dot beside the digits (`neon-dots: true`). Letters and the degree sign are not supported on nixies: `missing:` decides what happens (`blank`, `dim` shows the ghost of the box, `box` lights the unknown frame). Use [segments](retro.md#kinds) when you need words.

Numbers that do not fit follow `on-overflow`: `precision` drops decimal places then tries an exponent, `dashes` shows the dash wire across the cells (or `OFL` if the table could not show a dash), and `shrink` is refused because a tube layout is fixed hardware. For a measurement whose formatted string carries `°` or `%`, either put the unit in the caption instead of the cells or use a key whose unit is unitless; otherwise that symbol follows `missing:`.

## Look

Every detail has a property; the defaults give the classic orange tube:

| Property | Default | What it does |
|---|---|---|
| `tube` | `tall` | `tall`, `round` or `flat`; picks the wire-digit table and envelope |
| `colour` | `'#ff8a3a'` | the lit cathode gas colour (`$tokens` and modifiers work) |
| `off` | `'#4a2b18'` | the unlit wires and base/pin ink behind the lit digit |
| `background` | `'#0d0c0b'` | tube glass interior; `none` leaves the board showing through |
| `glow` | `0.6` | 0..1 warm bloom on the glass and light spilling around it |
| `mesh` | `0.4` | 0..1 strength of the faint mesh anode inside the glass |
| `base` | `true` | base cap and pins under the tube |
| `neon-dots` | `true` | `.` and `,` burn as little neon dots with a stronger halo |
| `stack` | `standard` | `standard` (0 at the back, 9 at the front) or `reverse` |
| `reflection` | `true` | glass gloss and glint up close (off across the room) |
| `speed` | `0.08` | seconds for a digit change's cross-fade |

The glow follows the light, not a fixed daylight: the warm bloom is stronger after dark, and the cool glass reflection and glint are stronger in daylight (`lib/light`). The style key includes the light level, so a day and a night render bake their own pictures.

## Flaws

All the shared flaws apply (see [Flaws](retro.md#flaws)); the nixie adds the material use:

- `ghost` — visibility of the unlit cathode stack behind the lit digit. Across the room a fixed faint ghost (about 0.2) stays so the stack reads as wires; up close the setting applies in full. The lit digit is always the hottest; a numeric contact sheet test checks it stays brighter than the ghost at both sizes.
- `uneven` — each wire of the digit burns with its own seeded brightness along the glyph.
- `flicker` — the shared slow dim; off by default so a still display runs no timer.
- `dust` — specks on the glass (shared `_paintDust`).
- `wear` — cathode poisoning: a digit that has not lit for an hour or more looks dimmer. Off by default; counted for the running app in this build (the timestamps are not yet saved across restarts).

The other shared flaws (`dead`, `lag`, `tilt`) do not change the nixie reading.

## Motion

A digit change is a quick **cross-fade** between the two glowing cathodes: the old one dims as the new one brightens, with a little overlap (a few tens of ms, `speed: 0.08`). It is baked as a five-frame flipbook per digit pair on the shared flipbook cache (`flipbook.py`) and played as blits; the fixed set of digit pairs is cached by pair, so the second time a pair appears it is a cache hit. Until a pair's frames land the shared item draws the frame live.

The optional anti-poisoning roll (a "slot machine" through all digits once an hour on a clock) is a follow-up on top of the same pair flipbook; it is not built in this task.

## Two sizes and states

- **Across the room** (`detail: room`, or a dashboard `density: room`): flaws go to 0, the ghost stack is almost invisible (about 0.2), the reflection and mesh drop away, and the lit digit stays crisp and bright.
- **Up close** (`detail: close`): the full stack of ghost wires, mesh anode, base and pins, glass reflection and glint, dust and uneven glow, and the small caption line (`caption: auto` shows the unit when the cells do not carry it).

States follow the shared model: **never loaded** lights the placeholder (a dim 8) in the first tube with the rest blank; **no value** leaves every tube unlit showing only its ghost wires; **normal** lights the reading; **stale** dims the lit cells to about 40% and stops the flicker. Space cells and unused places are powered-off glass.

## What it costs

Nothing runs while the reading is still. A character change swaps cached glyph pictures; a digit change plays the cached pair flipbook; the shared slow timer serves flicker and transitions across every retro item and stops when the board is hidden. Cost on the 2014 laptop ("lev") has not yet been measured.
