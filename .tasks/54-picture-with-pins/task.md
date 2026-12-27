---
status: TODO
priority: normal
depends_on: [53]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-27T16:00:00Z"
---

# Picture with live pins

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
Any image with readings sitting on it where they belong: a floor plan with a temperature in each room, a photo of a shelf with a sensor on each plant, a diagram of a machine with its temperatures, a street map you drew yourself. A pin is a dot, a value, a label, or all three.

## Is it new?
It is the image item (task 53) plus a pin layer, and the map thread has now settled the shared pieces (on dev: `weathermap/overlays.py`, `overlayitem.py`, docs in `docs/config/dashboard/map.md`):
- the record is `Point` (id, lat, lon, time, heading, speed, altitude, radius, label, weight, extra), Qt-free and not tied to the map;
- style and life are a `Layer`: `shape` (dot, ring, blob, arrow, ship), `color` (ramp name, theme colour or hex), `size`, `flash`, `fade`, `floor`, `ttl`, `track`, `label`, `max`; ageing is Qt-free too;
- painting is `OverlayPart._paintPoint`, still map-bound (it projects lat/lon through the map's viewport). Not built yet there: value bubbles, collision nudging, clustering.

Landed on dev (6017125): `Point` has optional `x`, `y` (0 to 1 shares of a picture), and drawing is in `weathermap/pinpaint.py`: `paintPoint(painter, layer, point, now, x, y, base, radiusPx, trail)` and `paintTrack`, which know nothing of maps; the caller gives the pixel place of each point. `Point`, `Layer` and `parseLayer` stay in `weathermap/overlays.py`. This task then adds what the picture needs and the map will want too: **value bubbles** (a pin that shows a reading), collision nudging with leader lines, and a `value`/`key` on a pin. Do not fork the painter; extend `Layer` and `Point`. Clustering stays off for pictures.

## Board file
```yaml
- type: image
  source: plans/two-room-flat.svg      # a made-up picture
  geometry: {x: 4%, y: 8%, width: 56%, height: 84%}
  pins:
    - {x: 0.22, y: 0.35, label: Lounge,  key: indoor.temperature.temperature#lounge,  style: value}
    - {x: 0.71, y: 0.52, label: Study,   key: indoor.temperature.temperature#study,   style: value}
    - {x: 0.40, y: 0.80, label: Hall,    key: indoor.humidity.humidity#hall, style: dot}
  pin-defaults: {size: 5%, color: {scale: $temperature, of: value}, label: on-near}
```
Pins can also come from slots: `pins: {prefix: room}` reads `room.N.x`, `.y`, `.label`, `.value`.

## Data it needs
Only the keys the pins show. Placing pins by hand in a file is tedious: Studio (`studio.py`) already has snapping guides; adding "click on the picture to drop a pin and write its x/y back" belongs in a follow-up, not here.

## What it reuses
The image item, the map thread's pin layer, `color: {scale:, of:}` for colouring a pin by value, `precision`/units from the key, `change-animation` on the value text.

## Two sizes
- **Across the room:** value-only pins, big, coloured by scale, no labels (the plan itself is the label). Hide the picture's detail with `tint: mono` and lower opacity so the pins carry it.
- **Up close:** labels and units appear, the picture at full strength.
Pins keep a minimum tap-free size; if two pins would overlap, the later one nudges away and a hairline leader points back.

## Empty and stale
- **Pin with no value:** hollow dot with its label, never a zero.
- **Stale pin:** dim with a small age; the others stay normal. A whole-source outage dims the layer together.
- **Picture failed to load:** the pins still draw on a plain card, so the readings are never hidden by a broken image.

## Done when
A scenario with five pins on a generated floor-plan SVG; pins from slots and fixed pins in the same picture; one pin with no value; the same board renders at both sizes; the map and the picture show a `kind: alert` pin the same way (one shared pin renderer).

## How to check
Stills at both sizes; a test that moves a pin's `x` and checks its pixel position scales with the box; ask the map thread to render one pin style on both surfaces and compare.
