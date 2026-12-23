# Live lava digits (spike)

`Lava.qml` + `shaders/lava.frag` draw one temperature as lava in a single pass: round glowing liquid, sun-like grain, cooled crust, a running
drip per digit, spilled light and heat shimmer. Not used by the board. Measure it with `devtools/lava_quick_spike.py`.

`baked/` holds what only changes with the number (here `98°`), made by `python bake.py 98°` in about half a second (Qt, numpy and scipy, all of
which the app already has). Any temperature works; `drips.json` says where the drips hang (`Lava.hang`, two at most):

- `shape.png`, upper half: height of the liquid / 0.22, signed distance to the outline / 0.16 + 0.5, normal x. Lower half: normal y, crust cover, crust thickness / 0.06.
- `light.png`, upper half: crust normal x and y, wide spill. Lower half: near spill, column of hot air, liquid light reaching the crust.
- `bumps.png`: slope x and y and height of the lumps in the skin; 512 px that repeat, 8 px border. Same for every number: `python bake.py --bumps`.
- `noise.png`: grain, slow brightness, ripples; 256 px that repeat with an 8 px border.

The pictures are opaque on purpose: Qt multiplies colour by alpha when it loads one, which would destroy the data.
Rebuild the shader with `pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o lava.frag.qsb lava.frag`.
