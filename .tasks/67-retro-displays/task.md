---
status: DONE
priority: normal
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-28T14:30:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Old-school displays: the shared model

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

Neal asked for: **split flap**, **segment displays beyond the usual 7**, **nixie tubes**, **dot matrix**, and "what else?". Claude's additions (suggestions, none picked yet): vacuum fluorescent, numitron, dekatron, magic eye, edge-lit acrylic, plasma, flip dots, rolling drums, needle (VU) meters, paper chart recorder, old LCD, bubble LED, green CRT / oscilloscope, word clock. Buttons and sound are separate (below).

## What exists today, and what it is good for
- **Text looks** (`lib/ui/textlooks/`, `text-effect: neon|cloud|...`): one still picture made by numpy from the letters' **outline** and lit by `lib/light`; made on one worker (`frontends/PySide/lookpicture.py`, 48 MB cache), no motion. Right for "letters made of something" but wrong for these displays, because a segment, nixie or dot-matrix display does not draw the font's letters: it draws its own glyph shapes, and unlit parts show. Reuse the machinery (worker, cache, light, glow code in `neon.py`), not the outline step.
- **Change animations** (`change-animation:`, `valuechange.py`, one `_Effect` per style): `flip` (a whole-text fold), `roll` (odometer), `slot`, `drum` (a 3D drum), `count`, `scramble`. These move the whole label's text. A real split flap or drum moves **per character through a fixed alphabet**, and a nixie swaps tubes; so these displays own their change motion. Where a style is a cheap approximation, say so in the docs and keep the existing `flip`/`drum`.
- **`marks`** (`Displays/Marks.py`) already draws dot grids as data graphics (`dots`: a bar chart of dots), and `bar` has `pips`/`segments`. Related but not characters.
- **Gauge needles and `motion: spring`** (`lib/ui/motion.py`, overshoot) cover most of a VU meter.
- **"Text effects work on anything"** (thread "Make text effects work on anything", paused, on its branch): looks applied to any shape, not only letters. If it lands, the glow, tube and lit-material code here should be asked to use it; do not depend on it.

## One item for all of them
`type: retro` with `kind:` (segments, nixie, dots, flap, drum, vfd, ...). One item because the shared properties are most of the work and a user swaps kind without touching the rest.
```yaml
- type: retro
  kind: segments               # segments | dots | nixie | flap | ...  (see tasks 68 to 75)
  key: environment.temperature.temperature     # or text: 'HELLO'
  format: '{:.0f}'             # how the value becomes characters, as for any label
  cells: auto                  # number of character places; auto = what the format needs
  align: right                 # left | right | center inside the cells
  look: {}                     # per kind: material, colour, size of segment, and so on
  flaws: 0.5                   # 0 clean .. 1 very old; see Flaws
  on-overflow: precision       # precision | dashes | shrink
  missing: blank               # blank | dim | box   for a character the table cannot show
  sound: {on: false}           # an option, off by default; see Sound
```
A fixed set of character places, never a flexible text box: that is what makes these displays look like themselves. Cell width and height come from the item's box; the glyph tables fix the aspect ratio and the item letterboxes.

## Glyph tables
Each kind has a table from character to what lights, in a small data file (`resources/retro/<kind>.yaml`), not in code: `A: [a,b,c,e,f,g]`. A table lists **coverage** (the characters it can show) and an **approximations** map (`é: e`, `°: ring` or a defined small-top-left shape, `µ: u`, lowercase to upper). A new segment layout is a new data file and one shape file.

## Characters a display cannot show
In order: fold case (lower to upper where the table is upper only), the table's approximations, then `missing:`: `blank` (nothing lights), `dim` (the cell shows an unlit ghost), `box` (the kind's "unknown" glyph, a filled block or a top-bar). Log once per character and kind at INFO, never per frame. **Numbers are never wrong silently**: if the text is longer than `cells`, `on-overflow` decides: `precision` drops decimals first, then switches to a shorter unit or exponent, `dashes` shows `----` or `OFL` as a calculator would, `shrink` (not for fixed hardware looks) scales the display. A value that cannot be shown must say so, not show another number. A sign and a decimal point that real hardware lacks (a nixie has no minus tube) are added as a small separate part where the kind allows it, else follow `on-overflow`.

## Flaws are the sell, and must not change the reading
Unlit digits showing behind a lit nixie, a flap that lands a beat late, uneven glow, a faint grid of unlit LCD segments, ghosting on a VFD. One property, `flaws: 0..1`, plus named switches (`flaws: {ghost: 0.6, lag: 0.3, uneven: 0.4, dust: 0}`). Rules:
- Flaws are drawn from a **seeded per-cell random** (the same board always gives the same dust), so renders and tests are stable.
- A flaw may never make one digit read as another. No dead segments by default (`dead: 0`); if a user turns it on it is a visible, labelled setting.
- Flaws go to 0 automatically at the smallest "across the room" size so the number stays crisp, and show at the "up close" size.

## Cheap on lev
The live display is a CPU-limited 2014 laptop; a retro display is mostly *fixed pictures*:
1. **Atlas:** for one size, light and look, make every glyph's lit picture and the unlit "ghost" picture once on the look worker (numpy, as the text looks are), cache by bytes, and blit. A character change is a swap of pictures, no drawing per frame.
2. **Motion as a flipbook:** a flap fold, a drum roll or a nixie fade between two characters is a short sequence of pictures baked for that pair on the worker when the new value is known, played as blits (the clock melt works this way). Cache pairs; a clock's 60 digit pairs are a fixed set.
3. **Idle is free:** no timer runs while nothing changes. Flicker and glow breathing, if any, are one shared slow timer (a few frames a second) for every retro item, not one each, and stop when the board is hidden.
4. **GPU only where it pays:** a CRT's phosphor persistence and a nixie's glow are shader work; on the Quick board (see `.tasks/HANDOFF-qt-quick.md`) use a shader, on the ordinary board bake it.
5. Measure on lev before calling a kind done: CPU with the item changing once a second and once a minute.

## Two text sizes
- **Across the room:** few cells, big, high contrast, flaws near 0, no labels.
- **Up close:** the full material: ghost glyphs, glass reflections, flap seams, a small caption line.
Sizes are relative to the item's box, never pixels (design rule 11-27).

## Empty and stale
- **No value:** an unlit display with its ghost glyphs ("powered but blank"); a flap board shows blank cards; never `0`.
- **Stale:** lit parts dim to about 40 percent, idle flicker and breathing stop, so a frozen display reads as asleep; the reading stays visible.
- **Never loaded:** the loading placeholder glyph in the first cell.

## Sound: an option (Neal 12-28: "no, always options")
Sound is wanted as an **option**, **off by default**. One property, `sound`, on every kind:
```yaml
sound: {on: false, volume: 0.4, quiet-hours: night, cue: auto}   # cue: flap | click | relay | hum | tick | none
```
- `volume` 0 to 1, and a global master volume in config (`[Display] sound-volume`) that scales every item.
- `quiet-hours`: `night` follows night mode (`lib/ui/nightmode.py`, the sun or the clock), or an explicit `22:00-07:00`, or `never`. Silent in quiet hours.
- A kind emits named cues per changed cell (`flap` per card, `click` per relay or flip dot, `tick` per dekatron hop, `hum` as a very quiet bed for tubes, off unless set), rate-limited (a whole-board change plays a clatter of at most N sounds, not one per cell) and with a little random variation in pitch and timing so it does not machine-gun.
- Play through Qt Multimedia on the display machine; if audio is unavailable, log once and stay silent, never fail the item.
- Samples: record our own or use CC0, and keep a licence note in `resources/retro/sounds/README.md`; never copied clips. Sounds are small files, loaded once, played from one shared player with a voice cap.
- Not built in the shared task beyond the hook and the property, so each kind task can ship its cues; sound must never delay a visual change.

## Options everywhere (Neal 12-28: "always options")
Every look detail is a property with a default, in each kind task: the flaws (`ghost`, `lag`, `uneven`, `flicker`, `dust`, `wear`, `dead`), colours and materials, glow and bloom, bezel and glass, gap and thickness, speed and ease, scroll, stacking order of nixie cathodes, card sequence, and sound. Defaults give the classic look; nothing is hard-coded to one taste. Each kind's docs list its properties in a table with the default and the range, and Studio gets the controls from the same property introspection as other items.

## Buttons and controls
Not part of this set. If controls ever happen, a toggle switch, a rotary knob and a push button in these materials are natural follow-ups.

## Done when (for the shared part)
- `type: retro` loads, takes `kind`, `key`/`text`, `format`, `cells`, `align`, `flaws`, `on-overflow`, `missing`, and shows an error tile naming an unknown kind.
- The glyph table loader, the fallback chain and the overflow rules are unit-tested with every kind's table.
- The atlas cache, the shared timer and the stale state are built once here, then each kind task only adds shapes, materials and its motion.
- Docs page `docs/config/dashboard/retro.md`, a design-guide row, a gallery board with one of each finished kind.
