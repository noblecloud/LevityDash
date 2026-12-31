# Status lights

A grid of lights for state, not quantity: on or off, open or closed, up or down, OK, warn, bad or unknown. One look tells you whether anything is wrong. It is the `marks` display with `style: lights` and the preset `status-grid`.

```yaml
- preset: status-grid
  geometry: {x: 4%, y: 70%, width: 92%, height: 22%}
  props:
    columns: 8
    label: below
    items:
      - {label: API, key: net.api.up, ok: 'value == 1'}
      - {label: Disk, key: host.disk.used, ok: 'value < 80', warn: 'value < 92'}
      - {label: Door, key: home.door.open, ok: 'value == 0', bad: 'value == 1 and age > 10m'}
```

## Rules

Each entry in `items` is a light: `label`, `key`, and optional `ok`, `warn`, `bad` and `zones`.

- `ok`, `warn`, `bad` are [expressions](expressions.md). `value` is the key's value; a percentage is 0 to 100, whatever unit the source publishes. `age` is how long the value has been what it is, as a duration: `value == 1 and age > 10m`.
- The rules are checked in the order **ok**, then **warn**, then **bad**; the first that holds wins.
- If none holds: with no `bad` rule the light is **bad**; with a `bad` rule but no `warn` rule it is **warn**; with all three written it is **ok**. This makes the common two-rule ladders work: `ok` + `warn` leaves anything past `warn` bad, and `ok` + `bad` leaves the time between them warn.
- A light with only `zones: [low, high]` is ok inside the range and bad outside it.
- A light with no rules at all reads the value directly: true or non-zero is **ok**, false or zero is **off**; the words `ok`, `warn`, `bad`, `off`, `unknown` (and `up`, `on`, `open`, `degraded`, `down`, `offline`, `running`, `disabled`, …) are understood.
- A key with no value yet, or one a plugin publishes as `None`, is **unknown**. Never green.

The preset's `stale_after` (also written `stale-after` on the `marks` item) is how long a key with no delivery is stale, default `15m`. A stale light keeps its last value, dims and gets a hairline ring around its shape. An unknown light (no value yet, or a key that stays `None`) is hollow and is not marked stale; once it has a value, a stale light never looks like an ok one.

## The states

Colour is never the only cue. The shape carries the state, so the `mono` theme (good, warn and bad are greys) and any colour way read the same:

| State | Shape | Colour | Detail text |
|---|---|---|---|
| ok | filled dot | `$good` | the name |
| warn | half-filled dot | `$warn` | reading and how long in this state, e.g. `86 · 4m` |
| bad | filled square with `!` | `$bad` | reading and how long, e.g. `1 · 12m` |
| off | small dim dot | ink, dimmed | the name |
| unknown | hollow ring | muted ink | `unknown` |
| stale | add a hairline outer ring, dim the shape | | `stale 20m` on ok and off |

A bad light is larger than the others and, with `animate: true`, pulses slowly. A light that changes state flashes once (also with `animate: true`). Put `animate: true` on the `marks` item, or beside `props:` on a preset instance. The animation runs at about 30 frames a second.

## Two sizes

- **Across the room:** `label: none`, `columns: 8` or more, a tall band. No names, 8 to 12 big lights; the bad square stands out by size, shape and pulse.
- **Up close:** `label: below` or `beside`, fewer columns, a shorter band. Each light gets its name, and warn and bad also get the reading and how long they have been so. `label: on-bad` names only the unhealthy lights.

No items and no prefix: the grid draws nothing and the item reports itself empty.

## A changing set of slots

A plugin that publishes a set of readings uses numbered slots. Write `prefix` and `slots` instead of `items`; the grid reads `<prefix>.N.name` for the label and `<prefix>.N.state` for the light, for N from 1 to `slots`. State values use the no-rules reading above, so a plugin publishing `1`/`0`, `true`/`false` or `up`/`down`/`ok`/`warn`/`bad` works without expressions.

```yaml
- preset: status-grid
  geometry: {x: 4%, y: 70%, width: 92%, height: 22%}
  props: {columns: 8, label: below, prefix: svc, slots: 24}
```

A slot a plugin no longer fills (its name and state gone) hides.

## Write the `marks` item directly

```yaml
- type: marks
  style: lights
  lights:
    - {label: API, key: net.api.up, ok: 'value == 1'}
  columns: 8
  label: below             # none | below | beside | on-bad
  stale-after: 15m
  animate: false
```

`color` is the ink for names, the off dot and the hollow ring; the three state colours come from the theme's `$good`, `$warn` and `$bad`. Use the `ink`, a dark and the `mono` theme to check a board: the shape and brightness must still tell the states apart with the colours taken away.

A scenario with every state is `docs/design-references/scenarios/status-lights.yaml`.
