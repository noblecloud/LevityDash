"""The look of the thermal goo's surface (``lib/ui/thermal.py``): the colour gradient across each glyph, the frosted sheen and
the hard-cut ice bevel. Numpy only, no Qt, so a test can run it and a lab can call it.

``base`` is the gradient as a colour for every pixel (the goo is lit over it); ``ice`` makes the whole solid cold letter
(gradient, chamfer facets, frost) as one picture.

Frost here is a surface finish, not a pattern: a pale tint over the letters, a fine frosted haze that gathers toward the
edges (a soft fine grain, whiter where it is thin), and a pale line just inside the edge. No flakes, no crystals, no cracks.

``sheen(blob, px, p)`` gives the sheen as a colour and an opacity, from the blob's own alpha and the distance to its edge.
``paint`` lays it over the lit body of a goo; ``layer`` makes it a picture of its own (premultiplied RGBA), for the solid
letters that are drawn by the bevel and not by the goo.

The lava (hot) side has no overlay: it is the goo's own surface lighting and core glow.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Optional

import numpy as np

from LevityDash.lib.ui import goonative as _native

__all__ = ['paint', 'layer', 'sheen', 'vnoise', 'fbm', 'base', 'gradient', 'ice']

_lattices: dict = {}
_grids: dict = {}
_LATTICE = 256
_CACHE_MAX = 16


def _lattice(seed: int, octave: int) -> np.ndarray:
	"""A fixed random lattice for (seed, octave), made once and kept."""
	key = (int(seed), int(octave))
	found = _lattices.get(key)
	if found is None:
		if len(_lattices) > 4 * _CACHE_MAX:
			_lattices.clear()
		found = np.random.default_rng(1000003 * (key[0] + 1) + 7919 * key[1] + 13).random((_LATTICE, _LATTICE), dtype=np.float32)
		_lattices[key] = found
	return found


def _grid(H: int, W: int):
	"""The pixel coordinates (x, y) of an H by W picture, kept per size."""
	found = _grids.get((H, W))
	if found is None:
		if len(_grids) > _CACHE_MAX:
			_grids.clear()
		found = (np.broadcast_to(np.arange(W, dtype=np.float32)[None, :], (H, W)), np.broadcast_to(np.arange(H, dtype=np.float32)[:, None], (H, W)))
		_grids[(H, W)] = found
	return found


def vnoise(x, y, seed: int = 0, octave: int = 0) -> np.ndarray:
	"""Smooth value noise in 0..1 at lattice coordinates (x, y), tiling every 256 cells."""
	lat = _lattice(seed, octave)
	x0, y0 = np.floor(x), np.floor(y)
	fx, fy = (x - x0).astype(np.float32), (y - y0).astype(np.float32)
	fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
	ix, iy = x0.astype(np.int32) & 255, y0.astype(np.int32) & 255
	jx, jy = (ix + 1) & 255, (iy + 1) & 255
	flat = lat.ravel()
	a, b, c, d = flat[(iy << 8) | ix], flat[(iy << 8) | jx], flat[(jy << 8) | ix], flat[(jy << 8) | jx]
	return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy


def fbm(x, y, seed: int = 0, octaves: int = 3) -> np.ndarray:
	"""Fractal value noise in about 0..1 (each octave twice as fine and half as strong)."""
	total, amp, norm = 0.0, 1.0, 0.0
	for octave in range(octaves):
		total = total + amp * vnoise(x * (2 ** octave) + 17.3 * octave, y * (2 ** octave) - 9.1 * octave, seed, octave)
		norm += amp
		amp *= 0.5
	return total / norm


def _smooth(a, b, x):
	t = np.clip((x - a) / (b - a), 0.0, 1.0)
	return t * t * (3.0 - 2.0 * t)


def _inside(blob: np.ndarray) -> np.ndarray:
	"""Distance in (to the edge, for pixels in the letters), in pixels."""
	inside = blob > 0.5
	din = _native.edt(inside) + (blob - 0.5).clip(-0.5, 0.5)
	return np.maximum(din, 0.0).astype(np.float32)


def sheen(blob: np.ndarray, px: float, p: dict, seed: int = 0) -> SimpleNamespace:
	"""The frosted finish of `blob` (H, W, 0..1) at `px` pixels of text height, from the ``frost`` parameters `p`:
	``colour`` (H, W, 3) and ``alpha`` (H, W, the share of the body's colour replaced by it, to be weighed by the blob)."""
	H, W = blob.shape
	din = _inside(blob)
	X, Y = _grid(H, W)
	s = max(1.0, p['scale'] * px)
	grain = fbm(X / s, Y / s, seed + 11, 2)            # fine and soft: 0..1, mean about 0.5
	width = max(1.0, p['width'] * px)
	near = 1.0 - _smooth(0.0, width * (0.75 + 0.5 * grain), din)      # 1 at the edge, 0 well inside, a ragged reach
	haze = near * (0.35 + 1.1 * p['grain'] * (grain - 0.15))            # fine haze, gathered at the edge
	line = np.exp(-(din / max(1.0, 0.012 * px)) ** 2) * p['rim']        # the pale line just inside the edge
	amount = p['amount']
	alpha = np.clip(amount * (0.3 + 0.6 * np.clip(haze, 0.0, 1.0)) + amount * line * 0.7, 0.0, 1.0) * (blob > 0)
	tint = np.array(p['tint'], np.float32)
	white = tint + (1.0 - tint) * 0.65
	colour = tint + (white - tint) * np.clip(near * 0.7 + line, 0.0, 1.0)[..., None]
	return SimpleNamespace(colour=colour.astype(np.float32), alpha=alpha.astype(np.float32))


def paint(rgb: np.ndarray, blob: np.ndarray, px: float, overlay: dict) -> np.ndarray:
	"""The frost laid over `rgb` (H, W, 3, encoded sRGB, the lit goo). Returns the new colour."""
	frost = overlay.get('frost') if overlay else None
	if not frost or frost['amount'] <= 0:
		return rgb
	s = sheen(blob, px, frost, int(overlay.get('seed', 0)))
	return np.clip(rgb + (s.colour - rgb) * s.alpha[..., None], 0.0, 1.0).astype(np.float32)


def layer(blob: np.ndarray, px: float, overlay: dict) -> Optional[np.ndarray]:
	"""The frost as a picture of its own: premultiplied float RGBA (H, W, 4), to lay over solid letters. None when off."""
	frost = overlay.get('frost') if overlay else None
	if not frost or frost['amount'] <= 0:
		return None
	s = sheen(blob, px, frost, int(overlay.get('seed', 0)))
	out = np.empty(blob.shape + (4,), np.float32)
	a = s.alpha * blob
	out[..., :3] = s.colour * a[..., None]
	out[..., 3] = a
	return out


# -- the colour gradient across each glyph --

def _lut(stops, n: int = 256) -> np.ndarray:
	"""`n` colours along a ramp of (position, rgb) stops, mixed in Oklab (encoded sRGB, (n, 3))."""
	from LevityDash.lib.ui.thermal import fromOklab, toOklab
	pos = np.array([p for p, _ in stops], np.float64)
	lab = toOklab(np.array([c for _, c in stops], np.float64))
	t = np.linspace(0.0, 1.0, n)
	return fromOklab(np.stack([np.interp(t, pos, lab[:, i]) for i in range(3)], axis=-1)).astype(np.float32)


def gradient(blob: np.ndarray, px: float, g: dict) -> np.ndarray:
	"""Where each pixel sits on the glyphs' colour ramp, 0 to 1 (H, W): along the direction `angle` (degrees, 90 up, 270
	down: the end the heat or the light comes from is 1) across the text's box, blended by `inside` with how deep the pixel
	is in the letter (deep is 1, or 0 when `invert`), then `contrast` about the middle and `bias`."""
	H, W = blob.shape
	solid = blob > 0.5
	if not solid.any():
		return np.zeros((H, W), np.float32)
	rows, cols = np.where(solid.any(axis=1))[0], np.where(solid.any(axis=0))[0]
	top, bottom, left, right = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
	cx, cy = (left + right) / 2.0, (top + bottom) / 2.0
	a = np.radians(g['angle'])
	dx, dy = np.cos(a), -np.sin(a)
	X, Y = _grid(H, W)
	half = max(1.0, 0.5 * ((right - left) * abs(dx) + (bottom - top) * abs(dy)))
	s = np.clip(0.5 + 0.5 * ((X - cx) * dx + (Y - cy) * dy) / half, 0.0, 1.0)
	m = float(g['inside'])
	if m > 0:
		deep = np.clip(_inside(blob) / max(1.0, g['depth'] * px), 0.0, 1.0)
		deep = _native.gaussian(deep, max(1.0, 0.05 * g['depth'] * px)) if g['depth'] * px > 6 else deep
		deep = deep * deep * (3.0 - 2.0 * deep)
		if g.get('invert'):
			deep = 1.0 - deep
		s = (1.0 - m) * s + m * deep
	q = 0.5 + (s - 0.5) * g['contrast'] + g['bias']
	return np.clip(q, 0.0, 1.0).astype(np.float32)


def base(blob: np.ndarray, px: float, overlay: dict) -> Optional[np.ndarray]:
	"""The colour of every pixel of the letters before the light falls on them (H, W, 3, encoded sRGB), from the
	overlay's ``gradient``; None when it has none (the flat ink stands)."""
	g = overlay.get('gradient') if overlay else None
	if not g:
		return None
	lut = _lut(g['stops'])
	q = gradient(blob, px, g)
	return np.ascontiguousarray(lut[np.rint(q * (len(lut) - 1)).astype(np.int32)])


# -- the cold solid letters: gradient face, hard chamfer, frost --

def _mix(a, b, t):
	return a + (b - a) * t[..., None]


def ice(blob: np.ndarray, px: float, overlay: dict, solid: dict) -> np.ndarray:
	"""The solid cold letters as one picture: premultiplied float RGBA (H, W, 4) of `blob` (the letters' alpha, 0..1) at `px`
	pixels of text height. The face carries the ice gradient; a crisp chamfer `depth` wide runs round the edge, cut in flat
	facets: the ones that face the light (`angle`) go bright and the ones that face away go dark with no ramp between them
	(`hardness`), a thin sharp line on the lit edge and the dark one opposite (`line`), and the flat face gets the frost."""
	H, W = blob.shape
	face = base(blob, px, overlay)
	if face is None:
		face = np.full((H, W, 3), 0.8, np.float32)
	din = _inside(blob)
	wide = max(1.5, solid['depth'] * px)
	soft = solid['spread'] * px
	sm = _native.gaussian(din, max(1.0, 0.008 * px))   # smooth enough that a curve's facets do not hatch
	gy, gx = np.gradient(sm)
	norm = np.sqrt(gx * gx + gy * gy)
	norm = np.where(norm < 1e-4, 1.0, norm)
	ox, oy = -gx / norm, -gy / norm                       # the way the edge faces: out of the letter
	facets = int(solid['facets'])
	if facets > 0:
		step = 2 * np.pi / facets
		ang = np.round(np.arctan2(oy, ox) / step) * step
		ox, oy = np.cos(ang), np.sin(ang)
	a = np.radians(solid['angle'])
	lit = ox * np.cos(a) + oy * -np.sin(a)                # 1 facing the light, -1 facing away
	lit = _native.gaussian(lit.astype(np.float32), max(0.8, 0.003 * px))
	hd = float(solid['hardness'])
	hard = np.clip(lit * 9.0, -1.0, 1.0)
	tone = (1.0 - hd) * lit + hd * hard
	if soft > 0.3:
		tone = _native.gaussian(tone.astype(np.float32), soft)
	bevel = np.clip(wide - din + 0.5, 0.0, 1.0)
	if soft > 0.3:
		bevel = _native.gaussian(bevel.astype(np.float32), soft * 0.7)
	bevel = bevel * (blob > 0)
	strength = float(solid['strength'])
	brighter = np.clip(tone, 0.0, 1.0) * solid['lit'] * strength
	darker = np.clip(-tone, 0.0, 1.0) * solid['shade'] * strength
	# a facet is a flat slope: its colour is the face's at that place, lightened or darkened (Oklab, as the rest)
	from LevityDash.lib.ui.thermal import fromOklab, toOklab
	lab = toOklab(face)
	whiteLab = toOklab(np.array([0.97, 0.99, 1.0]))
	darkLab = toOklab(np.array(_hexRGB(solid['color'])))
	lit_lab = lab + (whiteLab - lab) * brighter[..., None]
	dark_lab = lab + (darkLab - lab) * darker[..., None]
	facetLab = np.where((tone >= 0)[..., None], lit_lab, dark_lab)
	out = _mix(face, fromOklab(facetLab).astype(np.float32), bevel)
	# a thin sharp line along the very edge: bright where the edge faces the light, dark opposite
	line = solid['line']
	if line > 0:
		lw = max(1.0, 0.011 * px)
		edge = np.clip(1.0 - np.maximum(din - 0.5, 0.0) / lw, 0.0, 1.0) * (blob > 0)
		bright = edge * np.clip(tone * 1.2, 0.0, 1.0) * line
		dim = edge * np.clip(-tone * 1.2, 0.0, 1.0) * line
		out = _mix(out, np.broadcast_to(np.array([1.0, 1.0, 1.0], np.float32), out.shape), bright * 0.9)
		out = _mix(out, np.broadcast_to(np.array(_hexRGB(solid['color']), np.float32) * 0.55, out.shape), dim * 0.85)
	frost = overlay.get('frost') if overlay else None
	if frost and frost['amount'] > 0:
		sh = sheen(blob, px, frost, int(overlay.get('seed', 0)))
		out = _mix(out, sh.colour, sh.alpha * (1.0 - bevel))
	rgba = np.empty((H, W, 4), np.float32)
	rgba[..., :3] = np.clip(out, 0.0, 1.0) * blob[..., None]
	rgba[..., 3] = blob
	return rgba


def _hexRGB(value):
	from LevityDash.lib.ui.thermal import hexToRgb
	return hexToRgb(value)
