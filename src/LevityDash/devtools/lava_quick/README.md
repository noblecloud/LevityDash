# Live lava digits (spike)

`Lava.qml` + `shaders/lava.frag` draw one temperature as lava in a single pass: round glowing liquid, sun-like grain, cooled crust, a running
drip per digit, spilled light and heat shimmer. Not used by the board. Measure it with `devtools/lava_quick_spike.py`.

`baked/` holds what only changes with the number (here `98°`), made by `python bake.py 98°` in about half a second (Qt, numpy and scipy, all of
which the app already has). Any temperature works; `drips.json` says where the drips hang (`Lava.hang`, two at most):

- `shape.png`, upper half: height of the liquid / 0.22, signed distance to the outline / 0.16 + 0.5, normal x. Lower half: normal y, crust cover, crust thickness / 0.06.
- `light.png`, upper half: crust normal x and y, wide spill. Lower half: near spill, column of hot air, liquid light reaching the crust.
- `bumps.png`: slope x and y and height of the lumps in the skin; 512 px that repeat, 8 px border. Same for every number: `python bake.py --tiles`.
- `noise.png`: grain, slow brightness, ripples; 256 px that repeat with an 8 px border.

The pictures are opaque on purpose: Qt multiplies colour by alpha when it loads one, which would destroy the data.
`Ice.qml` + `shaders/ice.frag` draw a cold one from the same two pictures, made with `python bake.py 14° DIR --ice` (thinner, flatter digits, no crust
or drips). `frost` 0..1 says how far the frost has crept in; `frost.png` holds its crystals, grain and cracks. Set `ice: true` in `spike.qml` to see it.

Rebuild the shaders with `pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o lava.frag.qsb lava.frag` (same for `ice.frag`).

### Frost lines and cracks on the ice

`baked/lines.png` is one repeating tile, made by `python bake.py --tiles`: R frost plumes (grown by `../glass_quick/make_frost.py`, the same ones as on the
frosted glass cards), G cracks, B the broken walls that go back into the block behind each crack. The walls are baked for a
block that leans up and to the right (`deep: 0.048, -0.088`), so another angle needs the tile made again. `ferns` and `cracks` in `Ice.qml` (0..1) set how strongly each shows.

`pale` in `Ice.qml` (0..1) makes the ice light blue. `clear` (0..1) makes it like glass: what is behind is refracted through the front, the back and the side
walls (index 1.31), and walls that light hits too flat act as mirrors. `behind` in `spike.qml` puts a picture behind the numbers.

`veins` in `Ice.qml` (0..1) is for clear ice: white grows in from the edges as fur and branching roots, and the middle stays open. The strands
are grown from each number's own outline and written to `veins.png` beside `shape.png` (`bake.py N° DIR --ice`): R fur, G roots, B the haze round them. This look
(`veins: 1; clear: 1; pale: 1; frost: 0; ferns: 0; cracks: 0`, seen a little from below) is the default.

`lens.png`, also per number, is what makes the bending smooth: above, how the bulging front leans (R x, G y); below, which way the sides face. To check how clear
the ice is, set `card: false` in `spike.qml` and `behind` to a picture of a white grid on black.
