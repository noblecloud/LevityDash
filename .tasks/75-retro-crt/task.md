---
status: DONE
priority: low
depends_on: [67]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-28T14:30:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Green CRT and oscilloscope (suggestion)

Written 12-28 by the thread "Write tasks for new display types", at Neal's ask for old-school displays. Read `.tasks/67-retro-displays/task.md` first: it holds the shared model (one item, glyph tables, flaws, cheap drawing, characters it cannot show, sound). Marked **asked for** when Neal named it himself, **suggestion** when it came from Claude's list and Neal has not picked it yet. Examples are made up. Code facts are from a read of dev at 12-28; verify names before building.

## What it shows
A glowing line screen: a **phosphor** trace that **lingers and fades** (persistence), a faint scanline texture, a curved glass bezel with reflection, a graticule (the grid of an oscilloscope), and phosphor colours (green P1, amber, white). Uses: a trace of any key's history as an **oscilloscope waveform**, a **vector display** (lines of text in a vector font), or a **terminal readout** of a few lines in a monospace pixel font.

## Where it lives
`kind: crt` of `type: retro` (task 67) with `look.mode: scope | vector | text`. The trace is data like the `line` plot: read the series through `polar/feed.openFeed` (as `marks` `line` does) and draw it as a path with a **glow** whose intensity decays; **persistence** is the key idea and the costly one.

```yaml
- type: retro
  kind: crt
  key: environment.pressure.pressure
  look: {mode: scope, phosphor: green, persistence: 1.2s, graticule: true, curvature: 0.04, scanlines: 0.3}
```

## Cheap persistence
True per-pixel decay is a full-screen pass each frame, which is too dear for lev's CPU. Alternatives, in order:
1. **Few frames:** draw the trace into one buffer and, about every 200 ms, multiply the buffer by a decay and draw the new trace in; four to six frames a second is enough for a slow data trace (the data changes slowly), done on a worker as numpy on a small image, then scaled up.
2. **Flipbook of old traces:** keep the last N traces as paths and draw them with falling alpha (N of 6 to 10); no buffer. For a time series the older traces are just the previous values of the line, which is exactly how a stored scope looks.
3. **GPU (Quick board / wgpu worker):** a real feedback buffer with a decay shader; the nicest.
Pick (2) first, since a time-series trace needs no real buffer, and measure; (1) and (3) are options.

## Characters
Text mode uses a pixel font table (task 72's) and a vector font for `vector` mode (stroke letters, which needs its own small table). Unknown characters follow `missing:`.

## Two sizes
Across the room: one trace, one colour, no graticule detail, no scanlines (they alias). Up close: graticule, scanlines, curvature, bezel, readout of the value and unit in a corner.

## Empty and stale
Empty: a dim flat line at the baseline (a scope with no input). Stale: the trace freezes and fades to the baseline over the persistence time, so a dead source looks like a dead scope.

## Done when
The three modes render; persistence cost measured on lev at the chosen method, and the display stays under a stated CPU budget; curvature and scanlines are cached in the bezel picture, not redrawn; docs and design-guide row.

## How to check
A trace of the live-week pressure at three persistence values; a frame strip of the fade after the source stops.
