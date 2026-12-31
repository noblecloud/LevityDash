---
status: DONE
priority: low
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-28T14:30:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Needle meters and paper chart recorder (suggestions)

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

## What they show
- **Needle meters:** the moving-coil meters of audio gear, with a printed scale, a thin needle, and the swing: the needle **overshoots and settles**, with a faint inertia lag and, for a VU meter, ballistics (about 300 ms to rise, about the same to fall). Variants: **VU**, a **peak** meter with a red zone, and a **panel meter** in a rounded case with a mirror strip.
- **Paper chart recorder:** a pen draws the reading on paper that **scrolls past** (a roll of gridded paper with a faint print texture), the line growing at the pen and moving left as time passes. It looks like the barograph and thermograph of weather stations, and suits temperature and pressure best.

## Is it new? Mostly not
- **Needle meters** are mostly a **gauge preset** with new art, not a retro kind. The gauge item already has needles, zones, markers, glow and `motion: spring` overshoot (`lib/ui/motion.py`, `meter/elements.py`). The pieces to add: a **meter face** background (cream or black with printed scale and the maker's logo area left blank), a **bezel and glass** with a reflection, and a **ballistics** mode (separate rise and fall times, in `lib/ui/motion.py`) so a fast reading is not just eased. Start with a preset `vu-meter` and a small `ballistics:` property on the needle; do not add a kind to `type: retro`.
- **Chart recorder** is a **graph preset**: the graph already draws a line over a time window with `time-axis`. Add a `paper:` background style (ruled grid, margin holes optional, a slow scroll, the pen as a bright dot with a small ink bleed) and a **pen** that sits at the right edge while the line scrolls left, with an optional drum look. It is a style of an existing item, so the timeline and data are already right.

```yaml
- preset: vu-meter
  props: {key: audio.level, range: [-20, 3], scale: vu, face: cream, ballistics: {rise: 0.3, fall: 0.3}}
```
```yaml
- type: graph
  paper: {colour: '#efe6c8', grid: red, speed: auto, pen: black}
  timeframe: 24h
  figures: ...
```

## Data
Any numeric key; for ballistics, a key that updates often. Slow keys look best on the chart recorder.

## Reuses
Gauge needle, zones and glow, the spring motion curve, graph timeframes and `time-axis`, `lib/light` for the bezel highlight.

## Two sizes
Across the room: one needle on a big face with only the zone colours and three numbers. Up close: all scale marks, label text, glass reflection, and for the recorder the grid and hour marks.

## Empty and stale
Empty: needle rests at the left stop (zero), as a de-energised meter would. Stale: the needle stays but the face lamp (a small lit window) turns off; the recorder pen lifts (pen drawn raised and the line stops).

## Done when
Ballistics tested (rise to 90 percent within the set time); the face, bezel and glass render in one cached picture, with only the needle drawn per frame; the recorder scrolls at a steady slow rate with no per-frame redraw of the paper (the paper is one picture moved by blits); docs and design-guide rows; a note recording that no new item kind was needed.

## How to check
Stills at rest and at full scale; a needle swing frame strip for step input; a recorder after 24 hours of the live-week scenario.
