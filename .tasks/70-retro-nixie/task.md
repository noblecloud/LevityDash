---
status: DONE
priority: normal
depends_on: [67]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-28T14:30:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Nixie tubes (asked for)

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

## What it shows
Cold-cathode tubes: a glass envelope with ten (or more) wire digits stacked in depth, the **lit one glowing orange**, the others **dark but visible behind it**, a faint mesh anode, rounded glass with a reflection, a warm bloom on the glass, and a small stripe of orange along the lit digit's neon haze. A row of tubes with a comma or a neon dot between them is a clock.

## Where it lives
`kind: nixie` of `type: retro`. Not the `neon` text look: that bends a glass tube into the font's letters. A nixie digit is a fixed set of wire shapes (0 to 9, some tubes have a comma, a dot, a plus and minus, or letters), each a bent wire with its own outline. Reuse `neon.py`'s glow and "light on the wall" code (as a library call), not its letter skeleton.

```yaml
- type: retro
  kind: nixie
  key: indoor.temperature.temperature#lounge
  format: '{:.0f}'
  cells: 4
  look: {tube: tall, colour: '#ff8a3a', glow: 0.6, mesh: 0.4, base: true, neon-dots: true}
  flaws: {ghost: 0.7, uneven: 0.4, flicker: 0.1}
```

## The wire digits
A set of ten bent-wire glyphs, authored as outlines in `resources/retro/nixie/` (a distinct set per tube style: a thin tall IN-12 style, a round IN-18 style, a flat Z568 style). A glyph is drawn as: back digits first (darker, thinner by perspective, offset slightly so they sit behind), the lit digit last and hottest. The stack order is the usual (0 at the back or front, selectable: `stack: standard | reverse`), which is itself a flaw readers love.

## Cathode poisoning and other flaws
`flaws.uneven` varies the glow along the digit; `flaws.ghost` the visibility of unlit digits; `flaws.flicker` an occasional slow dim; `flaws.dust` specks on the glass. **Cathode poisoning** (a digit that has not lit for a long time looks dimmer) is a real effect and a nice option (`wear: true`: unlit digits count how long since they were last lit; it needs state kept across restarts, so off by default).

## Motion
A digit change in a nixie is a quick **cross-fade** between the two glowing cathodes (a few tens of ms, one cathode dimming as the next brightens, a little overlap). Baked as a flipbook per digit pair, with a cached pair table (100 pairs), played as blits. An optional **anti-poisoning roll** ("slot machine" through all digits once an hour on a clock) reuses it.

## Characters
A tube shows 0 to 9 only; a tube with extra shapes shows `, . + -`. Anything else follows task 67's `missing:`; `-` for a value that has no minus tube becomes a small separate neon dot or follows `on-overflow`. Letters are not supported on nixies; use task 68 with 16 segments for words.

## Reuses
`lib/light` for the glow colour at night, `neon.py` glow code, the look worker and atlas, `change-animation` framework for the idea of a per-pair flipbook (not the label `_Effect`).

## Two sizes
Across the room: 2 to 4 tubes, big, the lit digit bright and the others almost invisible (ghost 0.2 so the number reads), glass reflection off. Up close: full ghost stack, mesh, base and pins, glass reflection.

## Empty and stale
Per task 67: no value means all tubes **unlit** showing only their ghost wires; stale dims the glow and stops the flicker.

## Done when
Ten digits render for each tube style; ghost digits never mislead (a contact sheet at both sizes shows the lit digit is always the brightest by a set margin, tested numerically); the cross-fade flipbook is cached by pair; cost measured on lev with a clock changing once a minute and a value changing every second.

## How to check
Stills for each digit and each style; a 12-frame change sequence; a night render beside a day render to see the light follow the sun.
