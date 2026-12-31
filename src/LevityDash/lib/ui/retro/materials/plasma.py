"""`plasma`: the pinball look, flat orange digits with a soft halo.

Each segment is a bar of bright dots rather than a flat phosphor strip; the dots and their halo
shimmer a little (baked, so a still display runs no timer). `dots: 0` gives plain glowing bars.
"""
from __future__ import annotations

import numpy as np

from . import common as c

REACH = (0.36, 0.34, 0.36, 0.34)

SETTINGS = {
	'colour': ('#ff6a1f', '', '', 'the plasma gas colour'),
	'off': ('#3a1808', '', '', 'the unlit segments, faintly visible'),
	'background': ('#100705', '', '', "the cell's dark glass; none leaves the board through"),
	'glow': (0.6, 0.0, 1.0, 'the soft orange halo around the digits'),
	'dots': (0.7, 0.0, 1.0, 'dots-in-a-bar: 0 flat bars, 1 strong bright dots'),
	'shimmer': (0.25, 0.0, 1.0, 'a little uneven sparkle across the dots'),
	'reflection': (0.12, 0.0, 1.0, 'glass reflection (up close only)'),
}


def _dots(width: int, height: int, px: float, dots: float) -> np.ndarray:
	if dots <= 0:
		return np.zeros((height, width), np.float32)
	spacing = max(2.4, 0.070 * float(px))
	radius = spacing * (0.20 + 0.20 * float(dots))
	return c.dot_grid(height, width, spacing, radius)


def paper(width: int, height: int, **raw) -> np.ndarray:
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(np.zeros((height, width)), np.zeros((height, width)), height, REACH)
	bg = c.colour_linear(s['background'])
	_, bg_alpha = c.hex_linear(s['background'])
	base = c.paper_picture(fr, bg, alpha=bg_alpha, radius_share=0.10)
	if bg_alpha <= 0:
		return np.zeros((*fr.shape, 4), np.float32)
	x0, y0, x1, y1 = fr.box
	vig = c.vignette(fr, 0.20)
	glass = base[y0:y1, x0:x1]
	glass[..., :3] *= vig[..., None]
	base[y0:y1, x0:x1] = glass
	u, v = c.core_uv(fr)
	warm = c.colour_linear('#3a1408')
	lift = np.clip(0.45 * np.exp(-(u * u + v * v) / 1.1), 0, 1) * 0.35
	base = c.over(c.place(c.srgb_layer(warm, np.clip(lift * bg_alpha, 0, 1)), fr), base)
	return c.over(c.glass_streak(fr, s['reflection']), base)


def render(lit, unlit, px: float, **raw):
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(lit, unlit, px, REACH)
	colour = c.colour_linear(s['colour'])
	deep = c.colour_linear('#c43a0c')
	hot = c.colour_linear('#ffe0a0')
	off = c.colour_linear(s['off'])
	reach_px = px * REACH[0]

	dot_core = _dots(fr.w, fr.h, px, float(s['dots']))
	dot_core = c.place(dot_core, fr)
	dots = np.clip(fr.lit_p * dot_core * 1.15, 0, 1)
	body_alpha = fr.lit_p * (0.40 * (1.0 - 0.35 * dots)) * np.clip(0.55 + 0.45 * dot_core, 0, 1)
	shimmer = float(s['shimmer'])
	if shimmer > 0:
		field = c.segment_field(fr.lit_p, shimmer * 0.55, seed=31)
		# fine shimmer across the dots, stable for the same board
		rng = np.random.default_rng(31)
		grain = c.noise(fr.shape, max(2.0, px * 0.035), rng)
		body_alpha *= np.clip(1.0 + shimmer * 0.12 * grain, 0.75, 1.2)
		dot_alpha = np.clip(dots * 0.95 * field * np.clip(1.0 + shimmer * 0.18 * grain, 0.8, 1.25), 0, 1)
	else:
		field = np.ones_like(fr.lit_p)
		dot_alpha = np.clip(dots * 0.95 * field, 0, 1)

	hotness = np.clip(0.35 + 0.65 * dot_core, 0, 1)
	dot_colour = c.blend_linear(deep[None, None, :], hot[None, None, :], hotness[..., None])
	dot_layer = c.srgb_layer(dot_colour, dot_alpha)
	body_layer = c.srgb_layer(colour, body_alpha)

	halo = c.bloom(fr.lit_p, reach_px, strength=float(s['glow']) * 0.75, soften=0.34)
	halo_layer = c.srgb_layer(c.colour_linear('#b84a14'), halo)
	dot_halo = c.bloom(dots, reach_px * 0.55, strength=float(s['glow']) * 0.45, soften=0.3)
	lit_pic = c.over(dot_layer, c.over(body_layer, c.over(c.srgb_layer(deep * 0.9, dot_halo), halo_layer)))

	ghost_alpha = fr.unlit_p * (0.22 + 0.18 * dot_core)
	ghost_pic = c.srgb_layer(c.blend_linear(off, colour, 0.18), np.clip(ghost_alpha, 0, 1))
	return np.clip(lit_pic, 0, 1).astype(np.float32), np.clip(ghost_pic, 0, 1).astype(np.float32)
