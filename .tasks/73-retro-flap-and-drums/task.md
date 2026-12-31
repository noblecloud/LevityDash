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

# Split flap (asked for) and rolling drums (suggestion)

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

## What they show
- **Split flap (asked for):** a board of cards, each hinged at the middle, the top half of one card and the bottom half of another showing one character. A change **flips through the cards in order** (the whole alphabet or digit run, not straight to the target), each card folding down, until the target is up. Flaps in the airport-board style: black card, white or yellow text, a thin hinge line and a slight shadow where each card folds, with a visible gap between the two halves.
- **Rolling drums (suggestion):** gas pump and odometer digits: a numbered drum behind a window, turning to the new digit, with the **carry** that nudges the next drum (the 9 to 0 roll on a pump). A more physical version of the existing `roll` and `drum` change animations.

## Where they live
`kind: flap` and `kind: drum` of `type: retro` (task 67). The label change animations `flip` (a whole-text fold) and `drum` (a 3D roll) already approximate these for plain text; keep them. These two kinds are the real thing: per cell, driven by a **sequence** (the card order), so the same number of flips occurs as on the hardware.

```yaml
- type: retro
  kind: flap
  text: 'DELAYED'
  cells: 8
  look: {sequence: alphanumeric, card: black, ink: '#f2efe6', hinge: true, gap: 0.02, speed: 0.07}
  flaws: {lag: 0.4, tilt: 0.1}
```
```yaml
- type: retro
  kind: drum
  key: home.energy.used
  format: '{:06.1f}'
  look: {digits: 10, window: brass, carry: true}
```

## Motion model (the core of the task)
- **Sequence:** each cell has a card list (blank, A to Z, 0 to 9, a few symbols, in a fixed order; a **colour card** list for status flaps works the same). A change plays `distance(old, new)` flips, each `speed` seconds, so a far letter takes longer: this is the charm and must be kept.
- **Per flip frames:** a flip is five to seven frames (top card falling, bottom card rising), pre-rendered as pictures for one cell size and look: *top half of the old, bottom half of the new, falling top, rising bottom, plus shadows*. That is a small, fixed atlas per character pair? No: a flip frame only needs the pair (current card, next card), so the atlas is 40 cards by 7 frames, not 40 by 40. Cost is one blit per cell per frame.
- **Cells are independent** and start at random small delays (`lag`), so the board **clatters** rather than moving in lockstep. Cap concurrent animating cells (`max-active`) so a whole-board change on lev stays under its frame budget; late cells just start later.
- **Drums:** a drum is a strip picture of the digits; roll by moving the strip, with a bit of motion blur and a tiny overshoot with `motion: spring`; the carry moves the next drum a fraction of a digit before it clicks over.
- **Static state** costs nothing: no timer when nothing flips.

## Characters
A flap has only the cards it has: `sequence:` lists them. Lowercase folds to upper; unknown characters follow `missing:` (a blank card). Numbers use digit cards plus `.`, `-`, `:`, a space. A value that does not fit: `on-overflow` as in 67; **do not** invent a long flip run to show an out-of-range number.

## Two sizes
Across the room: 4 to 8 cells, big, **no inter-card gap detail**, high contrast, fast flips (`speed` smaller). Up close: hinge line, shadows, card-edge shine and the gap between halves.

## Empty and stale
No value: blank cards (a flap board shows blank cards at rest). Stale: the board stays as it was (a flap board cannot dim), and a small unlit **lamp** (a lit or unlit LED on the frame) marks it, with no flips while stale.

## Sound
The place where sound is most obviously wanted: a `flap` cue per card (a soft clack) and an optional `board` cue for the whole-board clatter. An option, off by default, with volume and quiet hours as in task 67. Ship our own recorded or CC0 samples here, with a licence note.

## Done when
Flip sequences are exact (A to F plays five flips, F to A plays twenty-one); a whole-board change respects `max-active`; the flipbook atlas for one look is under a stated memory size; drum carry tested across 199 to 200; cost on lev measured with a full-board change each minute and a one-cell change each second; docs and design-guide rows.

## How to check
Frame strips of an `A` to `F` change and an `F` to `A` change; a drum carry strip; a clatter run of a full board with lag set to 0 and 0.4.
