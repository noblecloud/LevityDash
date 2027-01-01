"""`bubble-led`: a red dot-matrix under a magnifying dome, as on 70s calculators.

The digit is a row of tiny red LED dots, warped slightly larger and higher in the middle by a
convex lens, with a curved white highlight and darker rim on the glass. `dome: 0` leaves the dots
flat (no lens), `dot` sizes the little LEDs, `highlight` shows the dome's glint.
"""
from __future__ import annotations

import numpy as np

from LevityDash.lib.ui.textlooks import lazyModule

nd = lazyModule('scipy.ndimage')

from . import common as c

REACH = (0.26, 0.26, 0.26, 0.26)

SETTINGS = {
	'colour': ('#ff2a1a', '', '', 'the red LED dot colour'),
	'off': ('#360d08', '', '', 'the unlit dots, faintly visible'),
	'background': ('#0a0706', '', '', "the cell's dark glass; none leaves the board through"),
	'glow': (0.5, 0.0, 1.0, 'the red bloom around the lit dots'),
	'dome': (0.55, 0.0, 1.0, 'the magnifying lens: 0 flat, 1 strong bulge'),
	'dot': (0.55, 0.0, 1.0, 'the size of each LED dot in the dot grid'),
	'highlight': (True, False, True, "the dome's curved white highlight"),
	'reflection': (0.04, 0.0, 1.0, 'glass reflection (up close only)'),
}


def _warp(mask: np.ndarray, dome: float) -> np.ndarray:
	"""Magnify the centre of the cell and bow the edges outward, as a convex lens does."""
	if dome <= 0:
		return mask
	h, w = mask.shape
	yy, xx = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
	cy, cx = (h - 1) / 2.0 + 0.5, (w - 1) / 2.0 + 0.5
	ny = (yy - cy) / max(h / 2.0, 1.0)
	nx = (xx - cx) / max(w / 2.0, 1.0)
	r2 = np.clip(nx * nx + ny * ny, 0.0, 1.0)
	scale = 1.0 + float(dome) * 0.34 * (1.0 - r2)
	src_y = cy + (yy - cy) / scale
	src_x = cx + (xx - cx) / scale
	return nd.map_coordinates(mask, [src_y - 0.5, src_x - 0.5], order=1, mode='constant', cval=0.0).astype(np.float32)


def _highlight_layer(fr: c.Frame, dome: float, highlight: bool) -> np.ndarray:
	if not highlight or dome <= 0:
		return np.zeros((*fr.shape, 4), np.float32)
	u, v = c.core_uv(fr)
	# A bowed crescent high on the dome and a thinner inner glint; no closed rim, so an unlit
	# cell's glass reads as a curved highlight rather than a separate oval.
	arc = -0.50 + 0.30 * u * u - 0.10 * u
	streak = np.exp(-((v - arc) / 0.10) ** 2) * np.exp(-(u / 0.82) ** 4)
	inner = np.exp(-((v - (arc + 0.14)) / 0.035) ** 2) * np.exp(-(u / 0.52) ** 4)
	alpha = np.clip((streak * 0.42 + inner * 0.26) * float(dome), 0, 1)
	alpha = alpha * c.rounded_mask(fr.h, fr.w, min(fr.h, fr.w) * 0.10)
	return c.place(c.srgb_layer(c.colour_linear('#ffffff'), alpha.astype(np.float32)), fr)


def paper(width: int, height: int, **raw) -> np.ndarray:
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(np.zeros((height, width)), np.zeros((height, width)), height, REACH)
	bg = c.colour_linear(s['background'])
	_, bg_alpha = c.hex_linear(s['background'])
	base = c.paper_picture(fr, bg, alpha=bg_alpha, radius_share=0.10)
	if bg_alpha <= 0:
		return np.zeros((*fr.shape, 4), np.float32)
	x0, y0, x1, y1 = fr.box
	u, v = c.core_uv(fr)
	# A dome darkens its rim and catches a little red from the LEDs in the middle.
	core = base[y0:y1, x0:x1]
	core[..., :3] *= c.vignette(fr, 0.30)[..., None]
	base[y0:y1, x0:x1] = core
	red = c.colour_linear('#3a100a')
	lift = np.clip(0.35 * np.exp(-(u * u + v * v) / 0.9), 0, 1) * 0.32
	base = c.over(c.place(c.srgb_layer(red, np.clip(lift * bg_alpha, 0, 1)), fr), base)
	base = c.over(c.glass_streak(fr, s['reflection'] * 0.6), base)
	return c.over(_highlight_layer(fr, float(s['dome']) * 0.55, bool(s['highlight'])), base)


def render(lit, unlit, px: float, **raw):
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(lit, unlit, px, REACH)
	dome = float(s['dome'])
	lit_core = _warp(fr.core(fr.lit_p), dome)
	unlit_core = _warp(fr.core(fr.unlit_p), dome)
	lit_w = c.place(lit_core, fr)
	unlit_w = c.place(unlit_core, fr)
	colour = c.colour_linear(s['colour'])
	off = c.colour_linear(s['off'])

	spacing = max(2.6, 0.075 * px)
	radius = spacing * (0.18 + 0.28 * float(s['dot']))
	dot_core = c.dot_grid(fr.h, fr.w, spacing, radius)
	dot_p = c.place(dot_core, fr)
	dots = np.clip(lit_w * dot_p * 1.2, 0, 1)
	body_alpha = lit_w * (0.28 + 0.30 * dot_p)
	dot_alpha = np.clip(dots * 0.95, 0, 1)
	field = c.segment_field(lit_w, 0.12, seed=41)
	dot_alpha *= np.clip(field, 0.75, 1.15)

	hot = c.colour_linear('#ffb090')
	hotness = np.clip(dot_p, 0, 1)
	dot_colour = c.blend_linear(colour[None, None, :], hot[None, None, :], hotness[..., None])
	lit_pic = c.over(c.srgb_layer(dot_colour, dot_alpha), c.srgb_layer(colour, np.clip(body_alpha, 0, 1)))
	halo = c.bloom(lit_w, px * REACH[0], strength=float(s['glow']) * 0.75, soften=0.30)
	lit_pic = c.over(c.srgb_layer(colour * 0.85, halo), lit_pic)
	lit_pic = c.over(_highlight_layer(fr, dome, bool(s['highlight'])), lit_pic)

	ghost_alpha = np.clip(unlit_w * (dot_p * 0.45 + 0.12), 0, 1)
	ghost_pic = c.srgb_layer(off, ghost_alpha)
	ghost_pic = c.over(_highlight_layer(fr, dome * 0.5, bool(s['highlight'])), ghost_pic)
	return np.clip(lit_pic, 0, 1).astype(np.float32), np.clip(ghost_pic, 0, 1).astype(np.float32)
