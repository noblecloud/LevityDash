"""Liquid change animations: how one text's shape turns into another's, frame by frame. Qt-free, numpy.

A label's change animation (`frontends/PySide/valuechange._Goo`) draws the old and the new text as two masks
(floats, 0 outside the letters and 1 inside) and asks a :class:`Morph` for the shape at each moment ``t`` from 0 to 1.
The shape is a mask again; the caller paints it flat, or lights it as the label's own goo. Everything a style needs
(distance fields, noise, the region that changes) is made once in the constructor, so a frame is a few small array
operations and can run on a worker thread.

Styles:

- ``goo``: the two texts are mixed, blurred (widest halfway) and cut again, so nearby shapes run together.
- ``blob``: the digits that change melt into one noisy blob and the new digits come out of it. Fractal noise under a
  soft round mask over the changing part ruffles the edge as it swells; the rest of the text holds still.
- ``morph``: metaballs: each shape is a distance field, and the field slides from the old shape to the new, plumped
  in the middle so the strokes flow into each other rather than fading.
- ``drip``: honey: the old digits sag and run down out of view while the new ones pour in from the top, with a wavy
  front.
- ``fill``: the new digits fill up from the bottom like a glass, a wave on the surface, while the old ones drain away.
- ``boil``: lava: bubbles rise through the changing digits, which boil into a blob and settle as the new ones.
"""
from __future__ import annotations

import math

import numpy as np

__all__ = ('MORPHS', 'Morph')

MORPHS = ('goo', 'blob', 'morph', 'drip', 'fill', 'boil')

#: How steep the cut back to a hard edge is (per unit of field).
GAIN = 40.0


def _smooth(t: float) -> float:
	t = 0.0 if t < 0 else 1.0 if t > 1 else t
	return t * t * (3 - 2 * t)


def _blur(a, sigma: float):
	from scipy.ndimage import gaussian_filter
	return gaussian_filter(a, sigma) if sigma >= 0.5 else a


def _cut(field, level: float = 0.5, gain: float = GAIN):
	return np.clip((field - level) * gain + 0.5, 0.0, 1.0)


def fbm(shape: tuple[int, int], cell: float, octaves: int = 4, seed: int = 0):
	"""Fractal noise, 0-1, its largest features about ``cell`` pixels across: octaves of smooth value noise, each half
	the size and half the weight of the last."""
	from scipy.ndimage import zoom
	H, W = shape
	rng = np.random.default_rng(seed)
	out = np.zeros(shape, np.float32)
	weight, total = 1.0, 0.0
	for _ in range(octaves):
		cell = max(2.0, cell)
		gh, gw = int(H / cell) + 3, int(W / cell) + 3
		grid = rng.random((gh, gw)).astype(np.float32)
		up = zoom(grid, (cell, cell), order=3)[:H, :W]
		if up.shape != shape:
			up = np.pad(up, ((0, H - up.shape[0]), (0, W - up.shape[1])), mode='edge')
		out += weight * up
		total += weight
		weight *= 0.5
		cell *= 0.5
	out /= total
	lo, hi = float(out.min()), float(out.max())
	return (out - lo) / (hi - lo or 1.0)


class Morph:
	"""The shapes of one change. ``a`` and ``b`` are the old and new masks (same size), ``px`` the text's height in
	pixels; ``blur`` the goo blur at its widest, a share of that height. ``shape(t)`` is the mask at ``t`` in 0-1."""

	def __init__(self, style: str, a, b, px: float, blur: float = 0.09, seed: int = 0):
		if style not in MORPHS:
			raise ValueError(f'liquid change must be {", ".join(MORPHS)}, not {style!r}')
		self.style, self.a, self.b, self.px, self.blur = style, a.astype(np.float32), b.astype(np.float32), max(4.0, px), blur
		H, W = a.shape
		self.H, self.W = H, W
		changed = np.abs(self.a - self.b)
		# Where the text changes: a soft round patch over each changed digit (its weight blurred about half a height),
		# 1 at its middle and 0 well away. The digits outside it hold still in every style but `goo`.
		region = _blur(changed, 0.16 * self.px)
		top = float(region.max()) or 1.0
		self.region = np.clip(region / top * 2.5, 0.0, 1.0)
		self.inside = np.clip((self.region - 0.12) * 6.0, 0.0, 1.0)   # 1 where the change runs, 0 where text holds still
		if style in ('blob', 'boil', 'drip', 'fill'):
			# One noise taller than the picture, so it can scroll (bubbles rise, a drip runs) by slicing.
			cell = (0.35 if style == 'blob' else 0.18) * self.px
			self.noise = fbm((H * 2, W), cell, seed=seed)
		if style == 'morph':
			from scipy.ndimage import distance_transform_edt
			def signed(m):
				inside = m > 0.5
				return (distance_transform_edt(inside) - distance_transform_edt(~inside)).astype(np.float32) + (m - 0.5)
			self.da, self.db = signed(self.a), signed(self.b)
		ys = np.arange(H, dtype=np.float32)[:, None]
		xs = np.arange(W, dtype=np.float32)[None, :]
		self.ys, self.xs = ys, xs
		rows = np.nonzero((self.a + self.b).max(axis=1) > 0.5)[0]
		self.top, self.bottom = (float(rows[0]), float(rows[-1])) if len(rows) else (0.0, float(H))

	def _scroll(self, offset: float):
		"""The noise shifted ``offset`` rows (positive moves the pattern up the picture)."""
		start = int(offset) % self.H
		return self.noise[start:start + self.H]

	def _keep(self, field, level: float = 0.5):
		"""Cut a style's field, holding the digits that do not change still: outside the changing part the field is
		the old text (the same as the new there), blended in before the one cut so no edge goes grey."""
		steady = (self.a - 0.5) + level
		return _cut(field * self.inside + steady * (1.0 - self.inside), level)

	def shape(self, t: float):
		if t <= 0.0:
			return self.a
		if t >= 1.0:
			return self.b
		k = _smooth(t)
		s = math.sin(math.pi * t)
		style, a, b, px = self.style, self.a, self.b, self.px
		mix = a * (1 - k) + b * k
		if style == 'goo':
			return _cut(_blur(mix, max(1.0, self.blur * px * s)), 0.3 * max(1 - k, k))
		if style == 'blob':
			# swell the changing part into a blob, its edge ruffled by noise that drifts as it melts
			field = _blur(mix, max(1.0, 0.16 * px * s))
			noise = self._scroll(t * 0.25 * px) - 0.5
			field = field + s * self.region * (0.42 + 0.7 * noise)
			return self._keep(field)
		if style == 'morph':
			d = self.da * (1 - k) + self.db * k + s * 0.07 * px
			# where the strokes are too far apart to meet, the old ones thin away as the new ones swell, so the digit
			# never vanishes halfway
			thin = 0.25 * px
			d = np.maximum(d, np.maximum(self.da - k * thin, self.db - (1 - k) * thin))
			return self._keep(0.5 + np.clip(_blur(d, max(0.5, 0.04 * px * s)), -1.0, 1.0) * 0.5)
		if style == 'drip':
			# the old text sags and runs down; the new pours in under a wavy front that moves from the top down
			sag = int(round((k ** 1.6) * 1.2 * px))
			old = np.zeros_like(a)
			if sag < self.H:
				old[sag:] = a[:self.H - sag] if sag > 0 else a
			from scipy.ndimage import gaussian_filter
			old = gaussian_filter(old, (max(0.5, 0.18 * px * s), max(0.5, 0.05 * px * s)))  # stretched downward
			old = _cut(old, 0.3 + 0.9 * k)
			wobble = (self._scroll(t * 0.6 * px)[0:1, :] - 0.5) * 0.25 * px
			front = self.top - 0.2 * px + k * (self.bottom - self.top + 0.6 * px) + wobble * s
			poured = b * np.clip((front - self.ys) / (0.08 * px) + 0.5, 0, 1)
			return self._keep(_blur(np.maximum(old, poured), max(0.5, 0.05 * px * s)))
		if style == 'fill':
			wave = np.sin(self.xs / (0.35 * px) + t * 9.0) * 0.06 * px * s
			span = self.bottom - self.top + 0.2 * px
			level = self.bottom + 0.1 * px - k * span + wave        # the new text shows below this line, rising
			drain = self.top - 0.1 * px + k * span + wave            # the old text shows below this line, falling
			new = b * np.clip((self.ys - level) / (0.06 * px) + 0.5, 0, 1)
			old = a * np.clip((self.ys - drain) / (0.06 * px) + 0.5, 0, 1)
			return self._keep(_blur(np.maximum(new, old), max(0.5, 0.04 * px * s)))
		# boil: bubbles rise through the changing part, which swells and pops into the new digits
		field = _blur(mix, max(1.0, 0.1 * px * s))
		bubbles = self._scroll(t * 1.4 * px)
		field = field + s * self.region * (0.25 + 1.1 * (bubbles - 0.5))
		return self._keep(field)
