# Ranking

The biggest few, or the smallest few, of a set: rows sorted by their reading, a bar behind each, and the rows gliding past each other when the order changes. It is the preset `ranking` on a `sorted-stack` container.

```yaml
- preset: ranking
  geometry: {x: 4%, y: 6%, width: 44%, height: 40%}
  props:
    title: Power now
    limit: 5
    order: desc
    scale: shared
    other: true
    rows:
      - {label: Kitchen, key: power.kitchen}
      - {label: Garage, key: power.garage}
      - {label: Office, key: power.office}
      - {label: Hall, key: power.hall}
      - {label: Sunroom, key: power.sunroom}
      - {label: Workshop, key: power.workshop}
```

A row is a name, a bar, a reading and — up close — the change since a minute ago with a ▲ or ▼ tick. The leader's bar is `$accent`; the other bars are `$muted`. Colour is never the only cue: the order, the bar length and the signed change carry it too.

## Two sizes

- **Up close (`size: close`, default):** 5 to 8 rows with readings, change ticks and an optional Others row. `limit` defaults to 5. The readings use the `valueGroup` size group and roll on change.
- **Across the room (`size: room`):** 3 rows, label and bar only, the row labels share `titleGroup`. `limit` defaults to 3.

## Properties

| Property | Default | What it does |
|---|---|---|
| `rows` | `[]` | Fixed rows: `{label, key}` mappings, in any order (the stack sorts them) |
| `prefix`, `slots` | unset, `12` | Numbered-slot form: read `<prefix>.N.name` and `<prefix>.N.cpu` for N from 1 to `slots`, and `<prefix>.count` |
| `limit` | 5 close, 3 room | Most rows drawn; the rest are hidden (never counted, never drawn) |
| `order` | `desc` | `desc` (largest first) or `asc` (smallest first); a key with no value sorts last either way |
| `scale` | `shared` | `shared` (every bar uses the largest row), `each` (each bar its own unit range) or `fixed` (`min` to `max`) |
| `min`, `max` | `0`, `100` | Shared scale floor and the fixed scale range; `max` is the biggest value the bar is drawn against |
| `other` | `false` | Fold the rows past `limit` into one Others row, placed last, showing their total |
| `otherLabel` | `Others` | Label of the folded row |
| `title` | none | Card header; `null` leaves it out |
| `change`, `changeWindow` | `true`, `1m` | Up-close change reading and its tick, measured over this window |
| `changeAnimation` | `roll` | `change-animation` of the readings; `none` turns it off |
| `staleAfter` | `15m` | No new value for this long dims the list and freezes its order (`null` turns it off) |
| `transition` | `350ms` | How long a moved row takes to glide; `0` jumps |
| `spacing`, `padding` | `2%`, `$space_3` | Gap between rows and the inset from the card edge |
| `titleColor`, `rowColor`, `valueColor`, `changeColor` | `$muted`, `$text`, `$text`, `$muted` | Colours of the header, labels, readings and change |
| `barColor`, `leaderColor`, `trackColor` | `$muted`, `$accent`, `$rule` | Bar fills, the leader and the track; set `leaderColor` to `barColor` for no highlight |
| `barWeight`, `barRadius` | `42%`, `round` | Bar thickness as a share of the row and the end shape: `round`, `square` or `flat` |
| `titleFont`, `valueFont`, `changeFont` | `$display`, `$display`, `$body` | Fonts |
| `titleGroup`, `valueGroup` | `global.title`, `global.value` | Size groups shared across the room and up close |
| `titleHeight` | `0.55cm` | Height of the header |

## The states

- **No data yet:** a slot row hides until its name arrives; the stack itself hides while it holds no row that can be drawn.
- **No rows:** with nothing present (or every row folded away by a `when:`), the sorted stack hides. A card header, if any, keeps its place.
- **A key with no value:** sorts last and draws an empty bar — never zero. With `other: true` that value is left out of the Others total.
- **Stale:** after `staleAfter` with no value from any sort key the whole list dims to `0.6` opacity and keeps its order. A frozen list that moves is a lie; a fresh value restores both the order and the brightness.
- **Ties:** keep the order they had before; the first sort keeps the file's order within a tie, so there is no flicker.
- **Unknown:** a non-numeric or missing reading sorts last; the row's own display shows its unknown placeholder.

## Scale

`scale: shared` gives every drawn bar one maximum: the largest reading among the visible rows (and the Others total). `scale: each` leaves each bar to its own range. `scale: fixed` draws every bar against `min`–`max`. The leader's bar is the accent one.

## A changing set of slots

Write `prefix` and `slots` instead of `rows`; the preset reads `<prefix>.N.name` for the label and `<prefix>.N.cpu` for the reading, N from 1 to `slots`. The rows arrive pre-sorted by the source, but the stack sorts them again so the order is right while it changes. Rows the source clears hide; `other: true` sums the rows past `limit` that have values. The slot spelling lives in `lib/ranking.py` (`slot`, `countKey`), the same reader `feed` uses.

```yaml
- preset: ranking
  geometry: {x: 52%, y: 6%, width: 44%, height: 40%}
  props: {title: Busiest processes, prefix: system.process.top, slots: 12, limit: 4, other: true, change: false}
```

## The `sorted-stack` container

The preset is a thin layer over a container you can write yourself. Each child names the value it is ranked by with `sort-key:` (a key or an expression); the stack keeps those children in one list, sorted by that value, and only ever translates them: a row is made once and moved to its new slot, so nothing is rebuilt or drawn twice.

```yaml
- type: sorted-stack
  order: desc               # desc (default) or asc
  limit: 4                  # most rows drawn; unset draws all
  scale: shared             # shared, each or fixed
  transition: 350ms         # a row's glide to its new slot; 0 jumps
  stale-after: 15m          # dim and freeze the order when no sort key reports
  spacing: 2%
  items:
    - type: group
      sort-key: power.kitchen
      ...
    - type: group           # an aggregate row, always last
      sort-other: true
      sort-key: power.office
      ...
```

- Hidden children (a row whose `when:` is false) take no slot and are not counted by `limit`.
- A `sort-other: true` child is never ranked: it sits after the ranked rows and is drawn only when a ranked row is folded out by `limit`. The stack writes the sum of the folded rows' sort keys into that child's `realtime` descendants, so the aggregate shows the real total.
- The first sort orders rows by value; ties keep the file order, then later ties keep their previous order.
- While stale the stack is dimmed and its order frozen; a fresh value returns both.

## Check it

The board is `docs/design-references/ranking.levity`; render it with the made-up data in `docs/design-references/scenarios/ranking.yaml`:

```sh
docs/design-references/starter/render.sh docs/design-references/ranking.levity docs/design-references/ranking.png ranking
```

The scenario has six rooms and six process slots, with hourly series and a minute of minutely rows so the up-close change tick has a minute to compare against.
