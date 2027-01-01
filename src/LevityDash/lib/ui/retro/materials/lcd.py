"""`lcd`: an old liquid-crystal display, dark segments on a pale grey-green ground.

The unlit segments of the cell stay faintly visible as a ghost; the digits carry an offset shadow
under the liquid crystal layer; a slight brightness gradient across the glass is the viewing angle.
There is no glow: `stale` dims the dark segments towards the ground (the shared stale opacity does
that naturally), and the empty state is just the ghost segments.
"""
from __future__ import annotations

import numpy as np

from LevityDash.lib.ui.textlooks import lazyModule

nd = lazyModule('scipy.ndimage')

from . import common as c

REACH = (0.16, 0.15, 0.22, 0.20)

SETTINGS = {
	'colour': ('#1b2619', '', '', 'the dark liquid-crystal segments'),
	'off': ('#8f9c82', '', '', 'the unused segments, faintly visible on the ground'),
	'background': ('#c6ccb4', '', '', "the pale grey-green ground; none leaves the board through"),
	'shadow': (0.35, 0.0, 1.0, 'the LCD offset shadow under the digits'),
	'angle': (0.25, 0.0, 1.0, 'the viewing-angle brightness gradient across the glass'),
	'ghost': (0.65, 0.0, 1.0, 'how visible the unused segments are in the ghost picture'),
	'reflection': (0.08, 0.0, 1.0, 'glass reflection (up close only)'),
}


def paper(width: int, height: int, **raw) -> np.ndarray:
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(np.zeros((height, width)), np.zeros((height, width)), height, REACH)
	bg = c.colour_linear(s['background'])
	_, bg_alpha = c.hex_linear(s['background'])
	u, v = c.core_uv(fr)
	angle = float(s['angle'])
	gradient = np.clip(1.0 + angle * (0.28 * (-0.55 * u - 0.25 * v) + 0.10 * (-u * v)), 0.72, 1.28)
	base = c.paper_picture(fr, bg, alpha=bg_alpha, radius_share=0.08, gradient=gradient)
	if bg_alpha <= 0:
		return np.zeros((*fr.shape, 4), np.float32)
	# A slightly darker edge, as the liquid crystal cell sits under a bezel.
	x0, y0, x1, y1 = fr.box
	core = base[y0:y1, x0:x1]
	core[..., :3] *= c.vignette(fr, 0.10)[..., None]
	base[y0:y1, x0:x1] = core
	return c.over(c.glass_streak(fr, s['reflection'] * 0.6, centre=-0.2, width=0.2), base)


def render(lit, unlit, px: float, **raw):
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(lit, unlit, px, REACH)
	ink = c.colour_linear(s['colour'])
	off = c.colour_linear(s['off'])
	shadow_amount = float(s['shadow'])

	additive = np.zeros((*fr.shape, 4), np.float32)
	if shadow_amount > 0 and fr.lit_p.any():
		offset_y = max(1.0, 0.050 * px)
		offset_x = max(1.0, 0.030 * px)
		shifted = nd.shift(fr.lit_p, (offset_y, offset_x), order=1, mode='constant', cval=0.0)
		blur = max(0.6, 0.012 * px)
		soft = nd.gaussian_filter(shifted, blur)
		shade = c.colour_linear('#4f5947')
		alpha = np.clip(soft * shadow_amount * 0.55, 0, 1)
		additive = c.srgb_layer(shade, alpha)

	# Dark liquid-crystal segments: nearly solid, with a slightly softer edge.
	body = c.srgb_layer(ink, np.clip(fr.lit_p * 0.94, 0, 1))
	lit_pic = c.over(body, additive)

	ghost_alpha = np.clip(fr.unlit_p * float(s['ghost']) * 0.42, 0, 1)
	ghost_pic = c.srgb_layer(off, ghost_alpha)
	return np.clip(lit_pic, 0, 1).astype(np.float32), np.clip(ghost_pic, 0, 1).astype(np.float32)
