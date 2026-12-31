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

# Dot matrix, flip dots and word clock (dot matrix asked for; flip dots and word clock suggestions)

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

## What they show
A grid of cells, each on or off, drawing characters, small graphics or a sentence.
- **Dot matrix (asked for):** 5x7, 5x8 or 7x9 character cells, as on old printers and LED signs, with the dot **shape** (round or square), **pitch**, an on/off colour, a faint **unlit dot** showing, and optional **scrolling** text. Also big LED boards (16x64) for a scrolling sign.
- **Flip dots (suggestion):** the bus-sign kind: each dot is a disc that is black on one side and bright yellow or white on the other and **flips** over with a click; a change is a **wave** of discs turning, row by row, not all at once. Cheap to fake: the flip is a three-frame squash of the disc.
- **Word clock (suggestion):** a grid of letters (for example 11 by 10) where the letters that spell "it is twenty past nine" light up and the others stay dim; the phrase is computed from the time. The grid text is data, so it can be any language or a custom puzzle.

## Where it lives
`kind: dots` of `type: retro` (task 67) for dot matrix and flip dots (`look.mode: led | flip | lcd`), and `kind: wordclock` for the letter grid. Dot matrix characters come from font tables (5x7 and 7x9 bitmap fonts) in `resources/retro/dots/`, which must be a freely licensed font set: write our own 5x7 and 7x9 tables, do not copy a font's data without checking its licence. Related, not the same: `marks` `dots` (a bar chart of dots) draws data as a grid; share the dot-cell drawing code (`Marks` hairline and dot helpers) rather than duplicating it.

```yaml
- type: retro
  kind: dots
  text: '{environment.condition.text}'
  grid: {cols: 24, rows: 7}      # character cells are 5x7 plus a one-dot gap
  look: {shape: round, pitch: 0.9, on: '#ffb000', off: auto, mode: led}
  scroll: {when: overflow, speed: 6}    # dots per second
```
```yaml
- type: retro
  kind: wordclock
  grid: ['ITLISASTIME', 'ACQUARTERDC', ...]     # the letters
  phrase: english-five-minute                   # a rule set that picks the lit words
```

## Behaviour
- **Scrolling** a message wider than the grid: smooth pixel scroll, a one-dot-at-a-time step, or a page change; drawn as a **flipbook of the whole grid shifted** by one dot (a baked strip image moved by blits, not redrawing dots), so cost is a blit a frame at a few fps.
- **Flip wave:** each dot has a flip animation (a few frames), triggered at a delay by its row or distance from the changing dots; the cost is bounded by only animating dots whose state changes.
- **Word clock:** the phrase rules (five-minute steps, "half past", "quarter to", noon and midnight) are a small rule file; the lit letter set updates once a minute with a short fade.

## Characters
5x7 covers ASCII; a table of accented letters is added for the usual Latin set; unknown characters follow `missing:` (a hollow box in dots). Scrolling lets long text show in full, so `on-overflow: scroll` is the dots-specific default.

## Reuses
Task 67's atlas for glyph pictures, `marks` dots, the look worker for LED bloom, `lib/light`.

## Two sizes
Across the room: a coarse grid, only 5 to 8 characters wide, bold dots, no unlit dots, no scroll (or very slow). Up close: fine pitch, visible unlit dots, bloom, scroll.

## Empty and stale
Empty: all dots off, unlit dots faint. Stale: dim, scroll stops and the display shows a static "last" frame (a moving sign that stops is the cue).

## Done when
A bitmap font for ASCII and Latin-1; scrolling measured on lev; flip wave runs without exceeding a set frame cost; the word clock gives correct phrases at every five minutes and across midnight (a test over 24 hours); docs and design-guide rows.

## How to check
Contact sheet of the font; a scroll frame strip; a flip wave over five frames; the word clock at ten sample times.
