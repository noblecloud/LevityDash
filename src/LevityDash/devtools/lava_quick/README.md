# Live lava digits (spike)

`Lava.qml` + `shaders/lava.frag` draw one temperature as lava in a single pass: round glowing liquid, sun-like grain, cooled crust, a running
drip per digit, spilled light and heat shimmer. Not used by the board. Measure it with `devtools/lava_quick_spike.py`.

`baked/` holds what only changes with the number (here `98°`), made by `python bake.py 98°` in about half a second (Qt, numpy and scipy, all of
which the app already has). Any temperature works; `drips.json` says where the drips hang (`Lava.hang`, two at most):

- `shape.png`, upper half: height of the liquid / 0.22, signed distance to the outline / 0.16 + 0.5, normal x. Lower half: normal y, crust cover, crust thickness / 0.06.
- `light.png`, upper half: crust normal x and y, wide spill. Lower half: near spill, column of hot air, liquid light reaching the crust.
- `noise.png`: grain, slow brightness, ripples; 256 px that repeat with an 8 px border.

The skin boils like the sun's. `boil.png` holds one round of it, 32 pictures of 256 px that repeat in space and time (`python bake.py --tiles`): cells well up,
spread, push each other aside and sink; slope x and y and height. `Lava.qml`: `churn` is how fast, `billow` how far the cells
swell. The grain rides outwards from the tops of the cells. `time` wraps after an hour and every rate fits into that, so nothing jumps.
`rays.png` (made with every number) holds two sets of broad streamers and two of fine ones; they stand off the outline and swell and fade. In `Lava.qml`, `rays` is how bright they are (0 = none), `rayContrast` how separate, `rayLength` how long, `rayFine` how thin.

The pictures are opaque on purpose: Qt multiplies colour by alpha when it loads one, which would destroy the data.
`Ice.qml` + `shaders/ice.frag` draw a cold one from the same two pictures, made with `python bake.py 14° DIR --ice` (thinner, flatter digits, no crust
or drips). `frost.png` holds crystals and grain. Set `ice: true` in `spike.qml` to see it.

Rebuild the shaders with `pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o lava.frag.qsb lava.frag` (same for `ice.frag`).

### Ice

`python bake.py 14° DIR --ice` runs `freeze.py`, which writes everything `Ice.qml` reads for one number. Chips are bitten out of the outline first, then
the rest follows from it:

- `shape.png`, `light.png`: as for the lava.
- `veins.png`: R fur, G roots, B the haze round them, all growing in from the edges.
- `lens.png`: what makes the bending smooth. Above, how the bulging front leans (R x, G y); below, which way the sides face.
- `breaks.png`: R sharp edges of cracks and chips, G crack faces that slant into the block, B faces of the chips.

`freeze()` takes the font, how lumpy the outline is, how many chips and cracks there are and how much the roots wander. `Ice.qml` has the rest, live: `veins`,
`cracks`, `powder`, `clear`, `pale`, `deep` (which way and how far the block goes back; the default is straight on, a little from below). `ferns` draws window
frost from `baked/lines.png` (made by `python bake.py --tiles` with `../glass_quick/make_frost.py`), off by default, like the cloudy `frost`.

`weather(celsius)` in `freeze.py` ties the look to the temperature. It returns arguments for `freeze()` and properties for `Ice.qml`: sharp, powdery, chipped
and cracked when it is bitter; from about 15 °F up the corners round off, the powder goes, a wet shine comes (`wet`) and the lower strokes sag (`thaw`); near
freezing drops hang from the lowest edges. The third channel of the upper half of `lens.png` is the distance to those drops / 0.16 + 0.5.

`bevel` in `Ice.qml` is how wide the front edge rolls over into the sides; `rounded` in `freeze()` is something else, the corners of the digits' outline.

### Stone

`Stone.qml` + `shaders/stone.frag` are the one material between lava and ice, for `lava-ice: {stone: true}` in the mild range. Above it is lava
(86 °F and up in the default table), below it ice (14 °F and down); between, the temperature walks it through warm seams, cool dry basalt, damp
film, beads and a slow runner, frost and widening cracks, an ice skin growing in from edges and seams, and finally the core breaking up until
only ice is left. The twelve channels come from `lib/ui/thermal_state.py` (`stateAt(celsius, span)`), Qt-free and driven by temperature only.
`Stone.qml` smooths them with a critically damped spring: 30 fps while a new reading glides or crumbles, 20 fps while seams glow, 15 for a
runner, 10 for sparkle, otherwise still.

`python bake.py --tiles` writes the two repeating 512 px tiles (8 px wrap border, opaque RGB): `stone.png` holds R height (strata, fractured
facets, 14 vesicle pits, fine grain), G sparse flecks and B porosity; `beads.png` holds R hemisphere height, G the threshold that makes a bead
appear and B the order droplets freeze (three radius classes, 30/15/7 px, drawn at `beadScale` 2.6 so a large bead is about 1/8 of a stroke).
`python bake.py 62° DIR --stone 62` (62 °F; or `bakery.py` with `look='stone'`) runs `bake.stonepictures`: the same
ice pictures as `bake.py 62° DIR --ice` at that temperature (`shape`/`light` are `iceshape`/`icelight` for the ice skin), a hewn basalt
`shape.png`/`light.png` from `chip()` at the ice's chip size, and `stoneseams.png` (opaque, upper half R seam distance / 0.06 + 0.5, G seam
width / 0.06, B plate hash; lower half R plate thickness / 0.06, G ice reach 0 at outline and seams .. 1 mid-stroke, B 0.5), built from the
lava crust idea with fewer, larger plates (scale 0.30). The same pictures are cached per number and per degree up and down by `bakery.py`;
its cache key includes `look='stone'` and the bake code hash.

Rebuild with the same line as the others: `pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o stone.frag.qsb stone.frag`.
`stone.frag` is assembled from `stone.frag.in` and `shaders/_ice_body.inc` (the ice code copied from `ice.frag`, with `ground` calls written
as `beneath(...)` so the stone shows through; `tests/ui/test_stone_bake.py` fails if the shared functions drift). While the stone core is
still there, `clearIce()` in `stone.frag.in` runs the same refraction over the embedded rock: the rock is sampled 1.45× smaller and shifted
along `deep` (a deep parallax), blurred by five small taps, and the clear rim bends the grid behind it; it fades in by `core` and hands over
to the ice look exactly as `core` reaches 0. Frost fur and white cracks are added after the ice mix: needles from `veins.png` along the
outline, plumes from `lines.png` along a subset of seams, so the 24–30 °F frame reads as rock in clear ice with fur at the edges, not as a
speckled coat. `moss` is a 0..0.6 green-grey stipple in the pits and lower plate edges, default 0, not wired to data (humidity of the same
place is the likely key).

Dry stone (44–86 °F) is a carved solid block instead: `rock.py` cuts each digit out of a slab (`max(outline(x, y), |z| - T/2)`,
T 0.32) with the minimum/maximum of scattered tilted planes and fine grain, sphere-traces it once from a nearly parallel eye and
bakes `rock.png` (upper: normal x, normal y, occlusion; lower: albedo tone, depth, coverage) plus a `shape.png` ink mask.
`Rock.qml` + `shaders/rock.frag` light those pictures: a warm upper-left key with a 16-step shadow march over the depth picture,
cool sky fill, albedo `#404145`–`#858078`, near-zero specular. `bakery.py` bakes it under `look='rock'`; `lava-ice: {stone: true}`
routes 44 °F up to `lava-from` to it and keeps the stone look below 44 °F for wet, frost and ice. Rebuild the shader with
`pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o rock.frag.qsb rock.frag`.

Playground: `python playground.py --mode stone` (or the Stone radio) has a temperature slider -10..110 °F showing all twelve channels, a 24 s
sweep 98 → 10 → 98, pin-a-channel for damp/beads/rime/skin/core, black-grid ground by default, and live sliders for `relief`, `beadScale`,
`reach`, `moss`, `stoneScale`, `shimmer` and the stone/edge colours. The playground's stone pictures carry 26 °F ice weather so the layers are
cheap to tune; the board bakes each number at its own temperature.

Thermal playground: `python ../thermal_playground.py` plays the board's temperature reactivity end to end. One -10..110 °F control (slider,
spin box, typed `62°`) drives the real `lava_ice.read`, `thermal_state.stateAt`, `Bakery` and `glass_quick/ThermalValue.qml`, so the numeral
follows the temperature (`98°` at 98 … `12°` at 12), lava is 86 °F and up, stone between, and ice at the table's ice end (13.7 °F for the
default span; 14 °F is still stone at 1% core, 8 °F is ice). The state glides, a new stone number crumbles in, both stone and lava are baked
and cross-dissolved from 82 °F, and nothing moves while nothing changes. It has a 24 s sweep 98 → 10 → 98, scenario buttons (98, 90, 84, 62,
46, 28, 14, 8, -5), grounds (black grid, night sky, day, card), and a readout of the active look, the hand-over boundaries, the twelve
channels, the Bakery state and the fps cap. `--shot OUT.png [--temp F] [--ground G]`, `--selftest` and `--list`; shot and selftest never
open a visible window or take focus (NSApp Accessory, Tool / WindowDoesNotAcceptFocus, WA_DontShowOnScreen). The Bakery cache lives in
`LEVITY_THERMAL_CACHE` or `<temp>/levity-thermal-playground`.

`bakery.py` is how a program should bake: `Bakery` runs a process of its own at low priority, keeps the finished numbers on disk, bakes the numbers one degree
up and down ahead of time, and says `ready` when there is something to show. Keep the old number up until then. `still` in `Ice.qml` keeps the finished picture
of the ice, so it is only drawn again when what is behind it changes.

To check how clear the ice is, set `card: false` in `spike.qml` and `behind` to a picture of a white grid on black.

`fonts/` holds candidates for the ice, all under the Open Font License.

`python playground.py` opens a window with the live number and a control for everything here, for ice and lava: font, damage, look, angle and ground. It needs
PySide6, numpy and scipy, not the app. `rim` in `Ice.qml` is how white and solid the edges are.

Place `Ice` and `Lava` on whole pixels (x, y, width and height): `Ice` keeps its finished picture, and between pixels everything behind it lands one pixel off.

In the app: `lava-ice: true` on a label (`lib/ui/lava_ice.py`), drawn on the Quick board by `canvas/quickthermal.py` and `glass_quick/ThermalValue.qml`. `inner` in `Ice.qml` is
light the ice gives off itself; the board raises it with a dark sky behind, where clear ice would be as dark as the night. `LEVITY_LAVA_TEST=98,99,60,31,8` in
`devtools/quick_board.py` steps every such label through those readings; `LEVITY_THERMAL_FPS` (30) is how often lava moves.
