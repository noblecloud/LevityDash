"""The frosted sheen of the cold thermal goo (``lib/ui/thermal.py``). Numpy only, no Qt, so a test can run it and a lab can
call it.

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

__all__ = ['paint', 'layer', 'sheen', 'vnoise', 'fbm']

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
