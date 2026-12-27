---
status: TODO
priority: low
depends_on: [45]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-27T16:00:00Z"
---

# Flow

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
Nodes and the stuff moving between them: solar, battery, house and grid, with link thickness and moving dots showing how much and which way. The same picture works for water between tanks, data between machines, or money between accounts (made-up examples in tests only).

## Is it new?
Yes. Nothing draws links between nodes. Related code to reuse: SVG-path drawing and `beam` along a `path:` (travelling dots), `docs/tasks/warp-along-path.md`, `marks`, `polar` glyphs, the gauge for node fill.

## Board file
```yaml
- type: flow
  geometry: {x: 4%, y: 10%, width: 60%, height: 80%}
  layout: hub                  # hub | row | custom (x/y per node)
  nodes:
    - {name: solar,   key: home.solar.power,    icon: kl:sun}
    - {name: battery, key: home.battery.power,  icon: kl:battery, fill: home.battery.level}
    - {name: house,   key: home.load.power,     icon: kl:home, hub: true}
    - {name: grid,    key: home.grid.power,     icon: kl:pylon}
  links:
    - {from: solar,   to: house}                # amount is the `from` node's value
    - {from: battery, to: house, signed: true}  # negative flows the other way
    - {from: grid,    to: house, signed: true}
  scale: {max: 6 kW}                            # thickest link
  motion: dots                                   # dots | pulse | none
```
Link amounts may be an expression (`min(solar, load)`) when the source publishes node totals rather than flows. A balance check warns on screen (a small "?") when the flows into the hub differ from its own value by more than a tolerance.

## Data it needs
Task 45 (home energy) and 44 (grid) are the first sources; any signed power keys work. Keys are in one unit (the item converts with `to()`).

## What it reuses
Path drawing and dots from `beam`, icons (`kl:` pack), `bar`-style fill inside a node, `color: {scale:}`.

## Two sizes
- **Across the room:** four nodes, big icons, link thickness only. Numbers hide. Slow motion.
- **Up close:** node values with units, signed arrows, battery level, and the balance figure.
Motion speed follows magnitude but is capped; at `motion: none` thickness alone carries the amount.

## Performance
The display machine is CPU-limited and already busy with the sky. Draw links to a cached picture, animate dots from one timer at a low frame rate, and stop all motion when the board is hidden or all flows are under a threshold. Measure CPU before and after on the real display; the cost is a task requirement, not a nice-to-have.

## Empty and stale
- **Node with no value:** drawn hollow, links to it dashed and still.
- **Stale:** all motion stops (a frozen picture reads as stale at a glance) and the node values dim.
- **Zero flow:** link drawn as a hairline, no dots.

## Done when
A scenario with sunny day, night discharge, grid export; sign changes reverse direction with no jump; balance warning appears on a doctored scenario; CPU measured; docs and design-guide row.

## How to check
Stills for the three scenarios at both sizes; a frame sequence across a sign change; record CPU with motion on and off.
