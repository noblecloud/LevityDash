---
status: TODO
priority: low
depends_on: [68]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-28T14:30:00Z"
updated: "2026-12-28T14:30:00Z"
---

# Segment materials: VFD, numitron, plasma, old LCD, bubble LED (suggestions)

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

## What it shows
The same segment layout (task 68) made of different stuff. Each is a `material:` of `kind: segments`, not a new kind.
- **led-red / led-green / led-amber:** flat glowing bars, a soft bloom, the classic.
- **vfd (vacuum fluorescent):** teal-blue-green phosphor, a fine **mesh grid** in front, a faint filament line across the glass, slightly uneven brightness segment to segment, a cool glow on the glass around the digits.
- **numitron:** each segment is a tiny **filament** that warms up and cools down: a short fade in and a longer fade out, warm yellow-white, with the wires visible.
- **plasma:** flat **orange** digits with a soft halo, the pinball look; segments are bright dots-in-a-bar, a little shimmer.
- **lcd (old):** grey-green, dark segments on a pale ground, the **unused segments faintly visible**, a **shadow** under the digits (the LCD's offset), a slight viewing-angle gradient across the glass.
- **bubble-led:** a tiny red dot row under a **magnifying dome**, so the digits look bigger and curved with a highlight, as on 70s calculators. This one is a dot grid (task 72) with a lens, so build it there if shared code is easier.

## Where it lives
A `material:` is a small module in `lib/ui/retro/materials/` that, given one glyph's lit mask and unlit mask, returns the lit and ghost pictures (RGBA, premultiplied). Numpy only, like the text looks, made on the look worker and cached. A material declares `REACH` (how far its glow goes) and `SETTINGS`. Reuse the tube/glow code in `lib/ui/textlooks/neon.py`; do not copy it.
```yaml
look: {material: vfd, colour: '#7fffd4', mesh: 0.6, filament: true, glow: 0.5}
```

## Motion
Only `numitron` needs it: the fade is a short flipbook between the two states per segment (warm up 120 ms, cool 400 ms), baked for each digit change, or one shader pass on the Quick board. The others change instantly, optionally with a one-frame afterglow.

## Two sizes
Across the room: bold bars, glow strength lowered, mesh and filament off (they alias). Up close: mesh, filament, glass reflection, ghost segments.

## Empty and stale
Per task 67. For LCD the empty state is natural (ghost segments only); stale LCD fades its dark segments toward the ground rather than dimming glow.

## Done when
Each material renders the same 16-segment sample; the mesh does not moire at the common sizes (check at 1x and 2x); numitron fade is a flipbook and its cost is measured on lev; docs table with a picture per material.

## How to check
Render one contact sheet, six materials by three sizes, and a before/after of a value change for numitron.
