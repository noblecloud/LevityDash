---
status: DONE
priority: low
depends_on: [56]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Ambient

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
No numbers and no labels: a shape, a colour field or a small living thing whose mood is the value. Example: a patch of glowing mushrooms that brightens and sways when a terrarium is happy and dims and droops when it is not; a breathing orb whose colour drifts with the air quality; a field of grass that leans with the wind. You feel the state from across the room.

## Is it new?
Yes, and it is the one display type that is a platform for *looks*, so it fits the extension split: the **item** is the host (`type: ambient`) and each **style** is an **effect** that an extension can add. Existing pieces to build on: the goo and text effects, the GPU sky/cloud and glass layers, `marks`, and the sun-reactive light source (`lib/light.py`) so it takes its light from the sky.

## Board file
```yaml
- type: ambient
  geometry: {x: 60%, y: 20%, width: 36%, height: 60%}
  style: glow-orbs             # glow-orbs | breath | field | mushrooms | grass | (extension styles)
  mood:
    from: zones                # zones | percentile | expression
    keys: [tank.temperature, tank.ph, tank.oxygen]
    combine: worst             # worst | mean
    scale: $good-to-bad        # theme scale
  motion: calm                 # calm | lively | still
```
`mood` is a number from 0 (bad) to 1 (good). It comes from the keys' zones, from `percentile(...)` (task 56), or from any expression. The style turns mood into drawing; it never sees the numbers.

## Rules (calm technology)
- Nothing flashes, jumps or blinks; mood changes ease over minutes.
- Never rely on hue alone: mood also changes brightness, size or posture, so it works for colour-blind viewers and at night.
- Quiet when all is well; a style may add one slow, subtle cue when it is not.
- Honour the board's night mode and sun-reactive light; at night it dims.
- Cost: a style must declare its frame rate and pass the CPU budget on the display machine; default 10 fps, off when the board is hidden.

## Data it needs
Any keys; the style needs only `mood`. Mood from `percentile` waits on task 56; zones work today.

## Two sizes
This item is made for **across the room**; at the up-close size it adds nothing but a tiny caption on request (`caption: true` shows the strongest cause: "humidity low") so the up-close reader can tell why. Never put numbers in the picture.

## Empty and stale
- **No data:** the style's neutral resting state (dim, still), not "sad".
- **Stale:** slowly fades to the resting state over the stale window; a plant that looks happy on dead data is the worst failure.

## Done when
Two styles ship (a simple `breath` / `glow-orbs`, and one creature-like style such as `mushrooms`); the mood-to-look mapping is unit-tested; each style is rendered at mood 0, 0.5 and 1; CPU measured on the display machine; the style hook is documented so an extension can add one; docs and design-guide row.

## How to check
Renders at three moods and at night; a frame sequence of a mood change to confirm no sudden jump; measured CPU on the display machine. Ask Neal: is the board mostly read or felt from across the room? If felt, move this task up the order.
