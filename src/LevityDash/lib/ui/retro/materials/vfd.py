"""`vfd`: a vacuum fluorescent display, teal-blue-green phosphor behind a fine mesh.

The glass is dark green; unlit segments sit on it faintly; the phosphor is lit flat with slightly
uneven segment brightness; a fine grid and one faint filament wire cross the glass in front, and a
cool glow surrounds the digits. `mesh` and `filament` are turned off at the across-the-room size
(`materials.normalize(..., upClose=False)`), where they would alias.
"""
from __future__ import annotations

import numpy as np

from . import common as c

REACH = (0.30, 0.28, 0.30, 0.28)

SETTINGS = {
	'colour': ('#7fffd4', '', '', 'the phosphor colour'),
	'off': ('#16362f', '', '', 'the unlit segments and dark grid'),
	'background': ('#06110f', '', '', "the glass behind the digits; none leaves the board through"),
	'glow': (0.5, 0.0, 1.0, 'the cool glow on the glass around the digits'),
	'mesh': (0.6, 0.0, 1.0, 'the fine mesh grid in front of the phosphor (0 off)'),
	'filament': (True, False, True, 'the faint filament line across the glass'),
	'uneven': (0.12, 0.0, 1.0, 'slightly different brightness segment to segment'),
	'reflection': (0.15, 0.0, 1.0, 'glass reflection (up close only)'),
}


def mesh_spacing(px: float) -> float:
	"""The grid pitch in pixels: never finer than 3.2 px, so it cannot moire at 1x or 2x."""
	return max(3.2, 0.030 * float(px))


def mesh_mask(width: int, height: int, px: float) -> np.ndarray:
	"""Anti-aliased square grid coverage 0-1 at the cell's pixel size."""
	spacing = mesh_spacing(px)
	yy, xx = np.mgrid[0:height, 0:width].astype(np.float32) + 0.5
	half = max(0.35, spacing * 0.055)
	dx = np.abs(((xx + spacing / 2.0) % spacing) - spacing / 2.0)
	dy = np.abs(((yy + spacing / 2.0) % spacing) - spacing / 2.0)
	vert = np.clip(half + 0.5 - dx, 0, 1)
	horiz = np.clip(half + 0.5 - dy, 0, 1)
	return np.maximum(vert, horiz).astype(np.float32)


def _filament_mask(width: int, height: int, px: float) -> np.ndarray:
	"""A thin horizontal wire near the bottom of the glass, with a slight sag."""
	yy, xx = np.mgrid[0:height, 0:width].astype(np.float32) + 0.5
	sag = 0.018 * height * np.sin(np.pi * np.clip(xx / max(width, 1), 0, 1))
	y = height * 0.88 + sag
	half = max(0.55, 0.007 * px)
	d = np.abs(yy - y)
	cov = np.clip(half + 0.5 - d, 0, 1)
	cov[:, :1] = 0
	cov[:, -1:] = 0
	return cov.astype(np.float32)


def paper(width: int, height: int, **raw) -> np.ndarray:
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(np.zeros((height, width)), np.zeros((height, width)), height, REACH)
	bg = c.colour_linear(s['background'])
	_, bg_alpha = c.hex_linear(s['background'])
	base = c.paper_picture(fr, bg, alpha=bg_alpha, radius_share=0.09)
	if bg_alpha <= 0:
		return np.zeros((*fr.shape, 4), np.float32)
	# Cool light caught in the glass around the centre, and a darker rim.
	u, v = c.core_uv(fr)
	vignette = c.vignette(fr, 0.22)
	core = base.copy()
	x0, y0, x1, y1 = fr.box
	teal = c.colour_linear('#14443c')
	lift = np.clip(0.5 * np.exp(-((u * u + v * v) / 0.9)), 0, 1) * 0.22
	glass = core[y0:y1, x0:x1]
	glass[..., :3] = glass[..., :3] * vignette[..., None]
	overlay = c.srgb_layer(teal, lift * bg_alpha)
	core[y0:y1, x0:x1] = c.over(overlay, glass)
	base = core

	mesh = float(s['mesh'])
	if mesh > 0:
		grid = c.place(mesh_mask(width, height, height) * mesh, fr)
		line_colour = c.colour_linear(s['off'])
		base = c.over(c.srgb_layer(line_colour * 1.2, grid * 0.16), base)
	if bool(s['filament']):
		wire = c.place(_filament_mask(width, height, height), fr)
		base = c.over(c.srgb_layer(c.colour_linear('#b8d6cc'), wire * 0.22), base)
	return c.over(c.glass_streak(fr, s['reflection']), base)


def render(lit, unlit, px: float, **raw):
	s = c.merge_settings(SETTINGS, raw)
	fr = c.frame(lit, unlit, px, REACH)
	colour = c.colour_linear(s['colour'])
	off = c.colour_linear(s['off'])
	reach_px = px * REACH[0]

	# Phosphor: flat, slightly cooler at the edges, a little uneven segment to segment.
	uneven = c.segment_field(fr.lit_p, float(s['uneven']), seed=17)
	body_alpha = fr.lit_p * uneven
	body_colour = colour[None, None, :] * (0.92 + 0.08 * uneven[..., None])
	body = c.srgb_layer(body_colour, body_alpha)
	halo = c.bloom(fr.lit_p, reach_px, strength=float(s['glow']) * 0.70)
	halo_colour = c.colour_linear('#3fb8a8')
	lit_pic = c.over(body, c.srgb_layer(halo_colour, halo))

	# Mesh and filament sit in front of the phosphor.
	mesh = float(s['mesh'])
	if mesh > 0:
		grid = c.place(mesh_mask(fr.w, fr.h, px), fr) * mesh
		occlude = 1.0 - np.clip(grid * 0.28, 0, 1)
		lit_pic = lit_pic * occlude[..., None]
		line = c.srgb_layer(off * 1.5, grid * 0.24)
		lit_pic = c.over(line, lit_pic)
	if bool(s['filament']):
		wire = c.place(_filament_mask(fr.w, fr.h, px), fr)
		lit_pic = c.over(c.srgb_layer(c.colour_linear('#d7ebe2'), wire * 0.16), lit_pic)

	ghost_pic = c.srgb_layer(off, fr.unlit_p * 0.55)
	return np.clip(lit_pic, 0, 1).astype(np.float32), np.clip(ghost_pic, 0, 1).astype(np.float32)
