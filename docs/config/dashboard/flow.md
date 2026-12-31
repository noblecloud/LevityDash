# Flow

`type: flow` draws nodes and the flows between them: solar, battery, house and grid; water between tanks; data between machines; money between accounts. Each node is a circle with an icon and a label, and each link is a curved band whose thickness shows how much is moving and whose dots show which way. It is the Sankey picture for a dashboard that stays on.

![Flow: three made-up energy moments at close and room sizes, row and custom layouts, a missing node and a doctored balance](../../design-references/flow.png)

```yaml
- type: flow
  geometry: {x: 4%, y: 10%, width: 60%, height: 80%}
  layout: hub                  # hub | row | custom (x/y per node)
  nodes:
    - {name: solar,   key: home.solar.power,    icon: kl:sun}
    - {name: battery, key: home.battery.power,  icon: kl:battery, fill: home.battery.level}
    - {name: house,   key: home.load.power,     icon: kl:home, hub: true}
    - {name: grid,    key: home.grid.power,     icon: kl:power}
  links:
    - {from: solar,   to: house}                # amount is the `from` node's value
    - {from: battery, to: house, signed: true}  # negative flows the other way
    - {from: grid,    to: house, signed: true}
  scale: {max: 6 kW}                            # thickest link
  motion: dots                                  # dots | pulse | none
```

A full board is `docs/design-references/flow.levity` (scenario `flow`; render at `1440x900`, `--scale 2`, `--freeze-time 2026-10-07T15:40:00`):

```bash
poetry run python src/LevityDash/devtools/render_dashboard.py out.png \
    --levity docs/design-references/flow.levity --scenario flow \
    --size 1440x900 --scale 2 --freeze-time 2026-10-07T15:40:00
```

The board holds the same made-up home energy flow at sunny midday, night discharge and solar export, each at `close` and `room` sizes, plus row and custom layouts, a node whose key never arrives (`flow-missing`) and a doctored set whose flows do not add up (`flow-doctored`). Render any one alone with `render_widget.py --name NAME`.

## Data it needs

Each node names a **key**; the item reads the current reading with `openCurrent`. Any signed power keys work: task 45 (home energy) and task 44 (grid) are the first sources, and the JSON plugin can publish the same keys from any meter. What the home-energy plugin will feed:

| Node | Key in the example | Sign convention |
| --- | --- | --- |
| solar | `home.solar.power` | positive when producing |
| battery | `home.battery.power` | positive when discharging to the house, negative when charging (`signed: true` on its link). `fill:` reads the charge level, `0..100` or `0..1`. |
| house | `home.load.power` | positive consumption; marked `hub: true` |
| grid | `home.grid.power` | positive import from the grid, negative export (`signed: true`) |

The scenario `docs/design-references/scenarios/flow.yaml` makes all of this up: `day.*` is sunny midday (solar 4.2 kW → house 2.4 kW and battery −1.8 kW), `night.*` is battery discharge (1.4 kW from the battery, solar and grid zero), `export.*` is solar export (solar 5 kW, grid −2.2 kW) and `doctored.*` adds only 2.4 kW into a house that reads 3.4 kW. Nothing in it is a real home.

Readings may arrive in any unit with the same dimension: every value, link amount and the scale are converted into one **display unit** (`to()` semantics, through unitcorn). The display unit is the unit written on `scale.max` (e.g. `6 kW`); without one it is the first reading's own unit. Plain numbers are taken as already in the display unit. `battery` fill values over 1 are whole percents (`78` is 78%).

### Link amounts

- **No `amount`**: the link carries the `from` node's value. `{from: solar, to: house}` on a 4.2 kW solar node moves 4.2 kW.
- **`signed: true`**: a negative amount flows the other way. The battery's −1.8 kW on `{from: battery, to: house, signed: true}` draws as 1.8 kW from the house to the battery. Unsigned links take a negative as zero.
- **`amount` as a key or expression**: use it when the source publishes node totals rather than flows. An expression may name nodes (`min(solar, house)`); those names are replaced with the nodes' keys before it is parsed, and any other key it names is followed like a node key. Expressions are the [value-source expressions](expressions.md), including `to()` and arithmetic: `{from: solar, to: grid, amount: 'max(0, solar - house)'}`.

## Layouts

| Layout | Where nodes go |
| --- | --- |
| `hub` (default) | The node marked `hub: true` sits at the centre and the others surround it: left and a pair above and below on the right for three, on an ellipse for four or more. With no hub marked, the first node is the hub. |
| `row` | Nodes left to right in listed order along the centre line. Use it for a chain (`solar → battery → house`). |
| `custom` | Each node's `x` and `y` as shares of the item box (`x: 30%` or `0.3`). A node without a position falls back to its row position. |

Node labels sit under the circles, so keep custom nodes off the bottom edge. Node size is a share of the shorter side of the layout box: nodes never pixel sizes, so the same board reads at any screen size.

## Colour

- A node's default colour is `$accent` for the hub, and the theme's series palette (`$series-1..6`) for the others in order, skipping a series whose colour is the same as the accent (dusk's `series-2` is its accent). Links take the nominal `from` node's colour, so a sign change does not change the hue.
- Every node and link may set `color:`: a token (`$series-4`), a literal (`'#3ddc97'`), or a bound colour that follows a reading: `color: {scale: $load, of: system.cpu.load}`, the same [bound colour](bindings.md) other items use.
- Icons are any pack glyph (`kl:sun`, `kl:battery`, `kl:home`, `kl:power`, `kl:droplet`), drawn in the node's colour. A node without an icon, or with one the pack lacks, draws the first letter of its label.

## Two sizes

`detail: auto` (default) follows the dashboard's `density`; `detail: room` or `detail: close` forces one.

| Size | What it shows |
| --- | --- |
| `room` | Four nodes with big icons, labels and link thickness, slow dots. Numbers, battery fill, arrows, balance and the net figure hide. |
| `close` | Smaller icons with values and units under each label, the battery level as a fill and a percentage inside its circle, an arrowhead on every moving link, the signed values, `in 2.4 kW` under the hub (the net inflow) and the balance warning. |

Dots travel faster as the flow grows relative to `scale.max`, capped at a slow maximum (about 0.22 link lengths a second up close, 0.10 across the room), and slow to a stop as the flow approaches zero.

## Balance

When a node is the hub and has a value, the item adds the flows touching it (positive into the hub, negative out of it) and compares the total with the hub's own value. If they differ by more than the **tolerance** the hub gets a small `?` badge in `$warn`, and up close the `in …` figure turns warn-coloured. `tolerance` is `0.3 kW` or a number in the display unit; omitted, it is 5% of `scale.max` (0.3 kW on a 6 kW scale). The balance figure (`in 2.4 kW`) always shows up close when the flows add up; the warning shows at both sizes. A link with no known amount makes the net unknown and no warning is shown.

## States

- **Loaded**: at least one node has a value; nodes, links and flow dots draw.
- **Never loaded**: no node has reported a reading yet. A muted placeholder glyph (`placeholderIcon`) sits in the centre; nothing is invented.
- **Node with no value**: drawn hollow (no fill, muted ring and icon), its label and value muted (value shows `—`), and every link to it dashed and still. A zero reading is a value: the node draws normally and its link is a hairline.
- **Zero flow**: a link whose magnitude is zero draws as a hairline with no dots or arrowhead; below 1% of `scale.max` a link also carries no motion.
- **Stale**: when every valued node has been quiet for at least `stale-after` (default `15m`; `null` or `0` never stales), all motion stops, the picture freezes, node values, labels and rings dim, and up close a muted `stale 25 min ago` label sits at the top left. Data that resumes starts the dots again.
- **No nodes**: `nodes: []` draws nothing quietly.

## Motion and performance

`motion` is `dots` (default: dots moving along every active link), `pulse` (a soft glow breathing on the active links, no travelling dots) or `none` (thickness alone carries the amount).

The links, nodes, icons and text are drawn once into a cached picture, keyed by the item's size, data, theme and `detail`; a frame is that picture blitted, then the dots drawn over it. One timer at 8 frames a second (125 ms) advances every link's dot phase; it stops when the item is hidden, when the readings are stale, when `motion` is `none`, or when every flow is under the 1% threshold, and restarts on the next change or show. Dot positions are continuous through a zero crossing: velocity is proportional to the signed amount, so at a sign change it passes through zero and reverses without a jump.

Measured headless on this checkout (macOS, offscreen Qt, one item with three active links and up to 24 dots; `time.process_time` per frame over 200 frames after warming the cache):

| Frame | 432×249 (a close item on a 1440×900 board) | 1152×664 (a large item) |
| --- | --- | --- |
| Picture cached, `motion: none` | 0.34 ms | 1.65 ms |
| Picture cached, `motion: dots` | 0.38 ms | 1.66 ms |
| Picture rebuilt every frame (no cache) | 1.81 ms | 5.0 ms |

Blitting the cached picture is most of a frame; the dots add about 0.04 ms (432×249) to 0.01 ms (1152×664) per frame. At 8 fps a 432×249 item spends about 3 ms of CPU a second on motion, roughly 0.3% of one core. Caching the static picture is what keeps a repaint cheap. On the real display, leave `motion: none` or `pulse` for a board that is always on if the sky is busy.

## Properties

| Property | Default | Meaning |
| --- | --- | --- |
| `nodes` | `[]` | The nodes: `{name, key, icon, fill, hub, color, x, y, label}`. `name` is unique and links name it; `key` is the reading; `fill` a level key; `hub: true` marks the hub; `x`/`y` are used by `layout: custom`. |
| `links` | `[]` | `{from, to, amount, signed, color}`. `from`/`to` are node names; `amount` defaults to the `from` node's value and may be a key, expression (node names allowed) or number; `signed: true` reverses a negative flow. |
| `layout` | `'hub'` | `hub`, `row` or `custom`. |
| `motion` | `'dots'` | `dots`, `pulse` or `none`. |
| `scale` | none | `{max: 6 kW}`: the magnitude that draws the thickest link, and the display unit if given. Omitted, the largest flow is full thickness. |
| `tolerance` | none | How far the hub's inflow may differ from its value before the `?` badge, e.g. `0.3 kW`; omitted, 5% of `scale.max`. |
| `detail` | `'auto'` | `auto`, `room` or `close`. |
| `stale-after` | `'15m'` | Quiet time before motion stops and values dim; `null` or `0` never stales. |

## Tests

`tests/ui/test_flow.py` covers setting parsing and errors, the hub/row/custom layouts, unit conversion (W to kW, percentages as fractions), signed direction reversal with no jump in dot phase or thickness, link amount expressions over node names, the balance check and doctored warning, hollow nodes with dashed links, zero-flow hairlines, stale and never-loaded states, both sizes, all three motion modes, the timer stopping when hidden/stale/under threshold, a bound node colour, a real paint, and the scenario and board agreeing.
