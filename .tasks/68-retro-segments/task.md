---
status: TODO
priority: normal
depends_on: [67]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-28T14:30:00Z"
updated: "2026-12-28T14:30:00Z"
---

# Segment displays beyond seven (asked for)

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

## What it shows
The glowing bars of calculators, clocks, gauges and test gear, but with more than the usual seven: **7** (digits), **9** (digits with a better 4, 7 and 9), **14** (letters and digits, a star in the middle), **16** (full alphanumeric, split top and bottom bars), plus the odd shapes: **battery and bar segments**, **a clock with a colon and AM/PM marks**, **weather glyphs made of fixed segments** (sun, cloud, rain on an LCD), **dial scales** and **13-segment style stars**. Letters work, so a plain word can be written.

## Where it lives
`kind: segments` of `type: retro` (task 67). Not a text look, because the shape is a fixed set of bars, not the font outline. The geometry is data: a segment is a small polygon on a unit cell, so a new layout is a new file in `resources/retro/segments/` and nothing else. The material (task 69) is a separate property, so the same layout can be a red LED, a VFD, an LCD or plasma.
```yaml
- type: retro
  kind: segments
  layout: 16                   # 7 | 9 | 14 | 16 | battery | weather | file name
  key: indoor.temperature.temperature#lounge
  format: '{:.1f}'
  cells: 5
  look: {material: led-red, slant: 6deg, gap: 0.06, thickness: 0.14, dp: true, colon: false}
```

## Details
- Cell geometry: bevelled hexagon bars with a gap, an optional slant (italic, as on old watches), a decimal point and a comma tail, and a colon cell for clocks. Thickness and gap are shares of the cell, so a display scales cleanly.
- Tables: digits, `A-Z`, `-`, space, `_`, `°` (the top-left square), `%`, `+`, `/`, `.`, `,`, `:`. A 7-segment table that lacks `K`, `M`, `W`, `X` uses the usual approximations (`M` as `n` pair is *not* used: those become `missing:`), because a wrong guess misreads.
- Letters on a 7-segment are allowed but flagged in the docs as hard to read; the docs suggest 14 or 16 for words.
- A minus sign is the `g` bar; a value with no room for a sign goes through the overflow rule.

## Data
Any key or fixed text, formatted like a label. A key that publishes a time can use a clock format.

## Reuses
`format:` and unit-aware formatting, the glyph table loader and atlas of task 67, `lib/light` for the lit material, `marks` hairline conventions for the gap rule.

## Two sizes
Across the room: 3 or 4 cells of 7-segment, thick bars, no ghost segments. Up close: all cells, the unlit segments faintly showing, a bevel, the decimal point and a small unit caption.

## Empty and stale
As in task 67: blank cells with ghost segments; stale dims to 40 percent.

## Done when
All four layouts and two odd ones render every character in their tables (a contact sheet test); the fallback chain is tested with `é`, `µ`, `%` and a lowercase word; overflow shows dashes on a 3-cell display with `1234`; atlas blit measured on lev.

## How to check
Render a contact sheet of every glyph per layout at both sizes; render a clock board with colon and AM/PM; confirm that the same board changes only the `material:` to change the look.
