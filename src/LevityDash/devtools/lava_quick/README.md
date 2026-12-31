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

`rock.py`, `Rock.qml` and `shaders/rock.frag` are what lies between, for `lava-ice: {stone: true}`: one solid block, carved from below 86 °F down to the
last degree before clear ice (13.7 °F). Its cracks tell the temperature, and they are the same cracks at every temperature:

| °F | |
|----|--|
| 97 → 86 | still `Lava.qml`: the crust grows from a few plates to most of the surface (`bake.crusted`), with melt between them |
| 85 → 63 | the melt has sunk into the cracks of the block: orange, then red, then only in the deepest, then dark |
| 63 → 58 | dry stone, nothing moves |
| 58 → 37 | water comes out of the cracks, soaks the stone dark round them and runs down the face |
| 35 → 14 | that water freezes: ice grows out of the cracks and from the edges, pries the pieces apart, and the stone inside gets less and less |
| 13 and down | `Ice.qml` alone |

`rock.weathering(celsius)` has those numbers. A label with its own `lava-from` and `ice-until` stretches all of it between the two (`bakery.job`, `felt`).

The digit is cut from a slab with scattered tilted planes and traced once from a nearly parallel eye. As it cools, the eye and the depth turn to those of
the ice, so that the stone is inside the ice and not beside it. All pictures are opaque and have two halves:

- `rock.png`: above the normal's x and y and the occlusion, below tone, depth and coverage.
- `seams.png`: above the distance to the nearest crack (its square root), the running water and the wet film, below the sun's shadow, when the ice gets there, and unevenness.
- `shape.png`: the ink mask. Below freezing also the pictures of `freeze.py` for the ice round it.

`Ice.qml` draws that ice with `holds: 1`: `held` is the picture of the stone it bends and dims, `reach` says where it has grown to and `grown` how far. Without them it is the plain ice.

`python bakery.py` bakes it as `look='rock'`. Rebuild the shader with `pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o rock.frag.qsb rock.frag`.

Thermal playground: `python ../thermal_playground.py` plays all of it as the board does. One -10..110 °F control (slider, spin box, typed `62°`)
drives the real `lava_ice.read`, `Bakery` and `glass_quick/ThermalValue.qml`, so the numeral follows the temperature. It has a 24 s sweep 98 → 10 → 98,
scenario buttons (98, 90, 84, 62, 46, 28, 14, 8, -5), grounds (black grid, night sky, day, card), and a readout of the look, where it changes, how far
each thing has gone, the bake and the fps cap. `--shot OUT.png [--temp F] [--ground G]`, `--selftest` and `--list`; shot and selftest never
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
