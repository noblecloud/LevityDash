"""`led`: flat glowing bars with a soft bloom, the classic calculator readout.

```yaml
look: {material: led, colour: '#ff3b1f', glow: 0.5}
```

`led-red`, `led-green` and `led-amber` are aliases that only change the default colour.
"""
from __future__ import annotations

import numpy as np

from . import common as c

REACH = (0.24, 0.24, 0.24, 0.24)

SETTINGS = {
	'colour': ('#ff3b1f', '', '', "the LED's lit colour, '#rrggbb' or a $theme token"),
	'off': ('#3a100a', '', '', 'the unlit segments, faintly visible'),
	'background': ('#0b0908', '', '', "the cell's dark glass; none leaves the board showing through"),
	'glow': (0.5, 0.0, 1.0, 'soft bloom around the lit bars'),
	'reflection': (0.12, 0.0, 1.0, 'glass reflection (up close only)'),
}


def paper(width: int, height: int, **raw) -> np.ndarray:
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(np.zeros((height, width)), np.zeros((height, width)), height, REACH)
	bg = c.colour_linear(s['background'])
	_, bg_alpha = c.hex_linear(s['background'])
	base = c.paper_picture(fr, bg, alpha=bg_alpha, radius_share=0.10)
	if bg_alpha > 0:
		u, v = c.core_uv(fr)
		glass = base.copy()
		glass[fr.box[1]:fr.box[3], fr.box[0]:fr.box[2], :3] *= c.vignette(fr, 0.16)[..., None]
		base = glass
	return c.over(c.glass_streak(fr, s['reflection']), base)


def render(lit, unlit, px: float, **raw):
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(lit, unlit, px, REACH)
	colour = c.colour_linear(s['colour'])
	off = c.colour_linear(s['off'])
	reach_px = px * REACH[0]
	glow = float(s['glow'])

	halo = c.bloom(fr.lit_p, reach_px, strength=glow * 0.75)
	halo_layer = c.srgb_layer(colour * 0.85, halo)
	body = c.srgb_layer(colour, fr.lit_p * 0.98)
	lit_pic = c.over(body, halo_layer)

	ghost_pic = c.srgb_layer(off, fr.unlit_p * 0.55)
	return np.clip(lit_pic, 0, 1).astype(np.float32), np.clip(ghost_pic, 0, 1).astype(np.float32)
