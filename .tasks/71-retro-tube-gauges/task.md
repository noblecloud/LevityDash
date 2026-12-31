---
status: DONE
priority: low
depends_on: [67, 70]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-28T14:30:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Glowing tube gauges: dekatron, magic eye, edge-lit acrylic (suggestions)

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

## What they are
- **Dekatron:** a ring of ten neon dots with a glow that jumps from cathode to cathode. As a seconds hand, one glow chasing around the ring; as a counter or value, the glow sits at the dot for the value's last digit, and a second ring or a count shows the tens.
- **Magic eye (tuning eye):** a green fluorescent disc with a dark fan that **closes as the value rises** (or opens, selectable). A value gauge for any 0 to 100 reading.
- **Edge-lit acrylic:** several sheets of clear plastic each engraved with a number; an LED at the edge lights one sheet, the engraving glows white-blue. It looks like a flat nixie. Digits are fine-engraved line shapes with a glow that is strongest at the engraving and fades into the plastic.

## Where they live
All three are `kind:` of `type: retro` (task 67): `dekatron`, `eye`, `edge-lit`. They share the glow and glass code from the nixie task (70) and so depend on it landing first (or on the shared glow module, if that is split out first).
```yaml
- type: retro
  kind: eye
  key: indoor.humidity.humidity#lounge
  look: {range: [0, 100], close-on: rise, colour: '#86ff6a', glass: true, bezel: brass}
```
```yaml
- type: retro
  kind: dekatron
  key: astronomy.second          # or any 0..9 or 0..59 value; `steps: 10 | 30 | 60`
  look: {colour: '#ff7a3d', trail: 0.4}
```

## Behaviour
- **Dekatron:** discrete positions, so the motion is a hop with a short afterglow trail (the previous position fades over 150 ms), driven by value changes, not a free timer. As a seconds hand it moves once a second, which is cheap; bake the ten (or 60) positions as pictures.
- **Magic eye:** the fan angle is a smooth function of value; draw it as a small set of pre-baked pictures (e.g. 64 fan angles) and pick the nearest, with a one-frame crossfade, so there is no per-frame drawing. The eye has a slight **flicker/jitter** at a low rate only if `flaws` > 0.
- **Edge-lit:** a digit change fades one engraving out and another in; flipbook per digit pair as in task 70.

## Characters
Dekatron and eye take only numbers. Edge-lit takes digits and a short table of symbols; unknown characters follow `missing:`.

## Two sizes
Across the room: one big eye or ring, one colour, no bezel detail. Up close: bezel, glass reflection, scale marks around the eye, engraved numerals.

## Empty and stale
No value: the eye is dark with its fan faintly visible; the dekatron has no glow, ring dots dimly lit; edge-lit shows no sheet lit. Stale: slow dim, no flicker.

## Done when
Each kind renders a contact sheet across its range; the eye is accurate (a value 25 closes the fan a quarter; test the angle mapping); every motion is a flipbook with measured cost on lev; docs and design-guide rows.

## How to check
Render the eye at 0, 25, 50, 75, 100; a dekatron going around once; an edge-lit digit change.
