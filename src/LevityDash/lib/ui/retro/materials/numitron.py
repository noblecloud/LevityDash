"""`numitron`: incandescent filament segments, warm yellow-white, visible wires.

Each segment is a tiny filament: a bright ridge along its middle, a dimmer warm body and a short
warm-up (120 ms) but a long cool-down (400 ms) after the value changes. The still picture takes
`heat` (0 cold .. 1 white hot, same shape as the masks) so the shared pair flipbook can bake the
frames; with no `heat` the lit mask is fully hot. `pixels`/`antialias` only matter for coarse tests.
"""
from __future__ import annotations

import numpy as np

from LevityDash.lib.ui.textlooks import lazyModule

nd = lazyModule('scipy.ndimage')

from . import common as c

REACH = (0.26, 0.26, 0.26, 0.26)

SETTINGS = {
	'colour': ('#ffd48a', '', '', 'the hot filament colour (white-hot yellow)'),
	'off': ('#3b1a0d', '', '', 'the unlit wire colour'),
	'background': ('#0c0906', '', '', "the cell's dark glass; none leaves the board through"),
	'glow': (0.5, 0.0, 1.0, 'the warm glow around a lit filament'),
	'warm': (0.12, 0.02, 2.0, 'seconds a segment takes to warm up'),
	'cool': (0.40, 0.02, 4.0, 'seconds a segment takes to cool down'),
	'wires': (True, False, True, 'show the unlit filament wires (up close only)'),
	'uneven': (0.10, 0.0, 1.0, 'slightly different heat segment to segment'),
	'reflection': (0.12, 0.0, 1.0, 'glass reflection (up close only)'),
}


def _ridge(mask: np.ndarray, px: float) -> np.ndarray:
	"""A thin bright centre line inside each lit bar (the filament), 0-1."""
	inside = mask > 0.35
	if not inside.any():
		return np.zeros_like(mask, np.float32)
	dist = nd.distance_transform_edt(inside)
	ridge = inside & (dist >= nd.maximum_filter(dist, 3) - 1e-6)
	out = ridge.astype(np.float32)
	sigma = max(0.30, 0.009 * float(px))
	if sigma > 0:
		out = nd.gaussian_filter(out, sigma)
	peak = float(out.max())
	return (out / peak).astype(np.float32) if peak > 0 else out


def paper(width: int, height: int, **raw) -> np.ndarray:
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(np.zeros((height, width)), np.zeros((height, width)), height, REACH)
	bg = c.colour_linear(s['background'])
	_, bg_alpha = c.hex_linear(s['background'])
	base = c.paper_picture(fr, bg, alpha=bg_alpha, radius_share=0.10)
	if bg_alpha <= 0:
		return np.zeros((*fr.shape, 4), np.float32)
	u, v = c.core_uv(fr)
	x0, y0, x1, y1 = fr.box
	vig = c.vignette(fr, 0.18)
	glass = base[y0:y1, x0:x1]
	glass[..., :3] *= vig[..., None]
	base[y0:y1, x0:x1] = glass
	# Warm amber light in the glass, stronger near the bottom where the filaments sit.
	warm = c.colour_linear('#3a1d0a')
	lift = np.clip(0.35 * (0.45 + 0.55 * (v + 1.0) / 2.0) * np.exp(-(u * u) / 1.4), 0, 1) * 0.35
	base = c.over(c.place(c.srgb_layer(warm, np.clip(lift * bg_alpha, 0, 1)), fr), base)
	return c.over(c.glass_streak(fr, s['reflection']), base)


def render(lit, unlit, px: float, heat=None, **raw):
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(lit, unlit, px, REACH)
	# Temperature per pixel: lit * heat. A still glyph with no heat map is fully hot.
	if heat is None:
		heat_p = np.ones_like(fr.lit_p)
	else:
		heat_arr = np.clip(np.asarray(heat, np.float32), 0.0, 1.0)
		if heat_arr.ndim == 0:
			heat_p = np.full_like(fr.lit_p, float(heat_arr))
		elif heat_arr.shape == (fr.h, fr.w):
			heat_p = c.place(heat_arr, fr)
		elif heat_arr.shape == fr.shape:
			heat_p = heat_arr
		else:
			raise c.MaterialError(f'numitron heat is {heat_arr.shape}, not {(fr.h, fr.w)}')
	temp = fr.lit_p * heat_p
	# Slightly uneven filaments.
	if float(s['uneven']) > 0:
		field = c.segment_field(fr.lit_p, float(s['uneven']), seed=23)
		temp = np.clip(temp * field, 0, 1)

	ridge = _ridge(fr.lit_p, px)
	ridge_soft = np.clip(ridge, 0, 1)
	# A dim amber body and a thin pale hot filament down the middle of each bar.
	body = temp * 0.42 * np.clip(0.5 + 0.5 * ridge_soft, 0, 1)
	core_alpha = np.clip(temp * ridge_soft * 0.95, 0, 1)
	alpha = np.clip(body + core_alpha * 0.72, 0, 1) * (fr.lit_p > 0.01)

	# Colour runs from a dull red-orange at the first heat to a white-hot yellow at 1.
	deep = c.colour_linear('#ff4310')
	hot = c.colour_linear(s['colour'])
	hotness = np.clip(temp * 0.30 + ridge_soft * 0.75 * np.clip(temp * 1.4, 0, 1), 0, 1)
	colour = c.blend_linear(deep[None, None, :], hot[None, None, :], hotness[..., None])
	body_layer = c.srgb_layer(colour, alpha)

	halo_alpha = c.bloom(temp * (0.6 + 0.4 * ridge_soft), px * REACH[0], strength=float(s['glow']) * 0.65, soften=0.26)
	halo_colour = c.blend_linear(deep, hot, 0.40)
	lit_pic = c.over(body_layer, c.srgb_layer(halo_colour, halo_alpha))

	# The unlit wires: a dim red-brown filament line, barely visible unless flaws show it.
	wire = _ridge(fr.unlit_p, px)
	ghost_alpha = fr.unlit_p * (0.10 if bool(s['wires']) else 0.18) + wire * (0.42 if bool(s['wires']) else 0.0) * fr.unlit_p
	ghost_colour = c.blend_linear(c.colour_linear(s['off']), deep, 0.25)
	ghost_pic = c.srgb_layer(ghost_colour, np.clip(ghost_alpha, 0, 1))
	return np.clip(lit_pic, 0, 1).astype(np.float32), np.clip(ghost_pic, 0, 1).astype(np.float32)


def transition(old_lit, new_lit, unlit, px: float, t: float, **raw):
	"""Bake one frame of a change at `t` 0..1 over the longer of warm/cool.

	New segments warm in `warm` seconds, old segments cool in `cool` seconds; segments lit in
	both stay hot. Returns the same `(lit_picture, ghost_picture)` as `render`.
	"""
	s = c.merge_settings(SETTINGS, raw)
	old = np.clip(np.asarray(old_lit, np.float32), 0, 1)
	new = np.clip(np.asarray(new_lit, np.float32), 0, 1)
	warm, cool = float(s['warm']), float(s['cool'])
	duration = max(warm, cool, 1e-3)
	seconds = max(0.0, min(1.0, float(t))) * duration
	old_only = np.clip(old - new, 0, 1)
	new_only = np.clip(new - old, 0, 1)
	shared = np.minimum(old, new)
	up = np.clip(seconds / max(warm, 1e-3), 0, 1)
	down = np.clip(1.0 - seconds / max(cool, 1e-3), 0, 1)
	heat = np.clip(shared + new_only * up + old_only * down, 0, 1)
	union = np.clip(shared + new_only + old_only, 0, 1)
	return render(union, unlit, px, heat=heat, **raw)
