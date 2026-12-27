---
status: TODO
priority: high
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-27T16:00:00Z"
---

# Status

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
State, not quantity: on/off, open/closed, up/down, OK/warn/bad/unknown. One big light with a word, or a grid of many small lights (thirty services, twelve sensors, every window). A glance tells you whether anything is wrong.

## Is it new?
Mostly a new look on things that exist. `ink-state` shows a word with an accent dot, and `alert-strip` shows a headline with a reading. The `marks` display already draws dots. What is missing is the *state mapping* (value to ok / warn / bad / unknown) and a grid that lays out any number of lights. Build it as a `marks` style `lights` plus a preset `status-grid`, not a whole new display family.

## Board file
```yaml
- preset: status-grid
  geometry: {x: 4%, y: 70%, width: 92%, height: 22%}
  props:
    columns: 8
    label: below              # none | below | beside | on-bad (only unhealthy ones get a name)
    items:
      - {label: API,  key: net.api.up,      ok: 'value == 1'}
      - {label: Disk, key: host.disk.used,  ok: 'value < 80', warn: 'value < 92'}
      - {label: Door, key: home.door.open,  ok: 'value == 0', bad: 'value == 1 and age > 10m'}
```
`ok`, `warn`, `bad` are expressions (see `docs/config/dashboard/expressions.md`); first match wins; `value` is the key's value and `age` its time since the last change. Left out, a numeric key with `[low, high]` zones uses those zones.
A slot form (`prefix: svc` reading `svc.N.name` and `svc.N.state`) is the way a plugin publishes a changing set.

## Data it needs
Any key. For unknown, a plugin must publish `None` when a thing is unreachable, never 0 (conventions). Sources: 33 network services, 36 printer, 29 MQTT and 30 Home Assistant (door, window, light entities).

## What it reuses
Theme tokens `$good`, `$warn`, `$bad` (note: the `mono` theme maps these to greys, which loses the meaning; this item needs a shape or brightness cue as well as hue), `when:`, `change-animation` (a short pulse on a change), `ink-state` styling, `marks` dots.

## Two sizes
- **Across the room:** no labels, 8 to 12 big lights, bad ones larger and pulsing slowly. The point is "is anything red".
- **Up close:** each light gets its label and, for warn and bad, the reading and how long it has been so.
Colour is never the only cue: bad is a filled square or has an exclamation glyph, warn is half-filled, unknown is hollow.

## Empty and stale
- **No key yet or `None`:** hollow grey, "unknown". Never green.
- **Stale** (key older than `stale-after`): the light dims and gets a hairline ring; one stale light must not look the same as an ok one.
- **No items:** the grid hides.

## Done when
A scenario with every state; `hollow` is distinct from `off`; a swapped-in colour theme and the mono theme both stay legible; docs page and design-guide row.

## How to check
Render the scenario in the `ink`, a dark and the `mono` theme at two sizes, and view them squinting (blur the picture): the bad lights must still stand out.
