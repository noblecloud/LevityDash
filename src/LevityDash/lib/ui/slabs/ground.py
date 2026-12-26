"""The room behind the slab wall: a soft gradient with blurred curtains of colour, painted from the sun's height. Qt-free.

	ground = paintGround(1440, 900, sun=-30, day=False)     # H x W x 3 uint8 sRGB

`sun` is degrees above the horizon (None: night on a dark theme, day on a light one). `day` is True on a light theme,
which moves between the day palette and a warm pale one; a dark theme moves between dusk and night.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

import numpy as np

__all__ = ['paintGround', 'gaussian', 'upscale', 'smooth']

#: Design units the picture is high; widths follow the aspect.
HEIGHT = 900.0
#: Design units per working pixel. Everything here is blurred by 46 units, so a quarter is plenty.
STEP = 4.0

STOPS = {
	'night': ('#0b161c', '#182c34', '#1c333a', '#0d181d'),
	'dusk': ('#12182c', '#2a2942', '#4b3a4c', '#6d4f4e'),
	'day': ('#86a8c2', '#b3c6cf', '#cfd5d3', '#e8ddd0'),
	# only the light theme uses this: its evening and night stay pale enough for dark ink
	'pale': ('#97a0b8', '#c4bcc6', '#e3c9bd', '#efd9c4'),
}


def smooth(a: float, b: float, x):
	t = np.clip((x - a)/(b - a), 0.0, 1.0)
	return t*t*(3 - 2*t)


def gaussian(image: np.ndarray, sigma: float) -> np.ndarray:
	"""Separable blur of the first two axes, everything outside taken as zero (as a canvas filter does)."""
	if sigma <= 0:
		return image
	reach = int(sigma*3) + 1
	kernel = np.exp(-0.5*(np.arange(-reach, reach + 1)/sigma)**2).astype(np.float32)
	kernel /= kernel.sum()
	for axis in (0, 1):
		n = image.shape[axis]
		size = n + 2*reach
		spectrum = np.fft.rfft(image, size, axis=axis)
		shape = [1]*image.ndim
		shape[axis] = -1
		spectrum *= np.fft.rfft(kernel, size).reshape(shape)
		image = np.fft.irfft(spectrum, size, axis=axis).take(range(reach, reach + n), axis=axis).astype(np.float32)
	return image


def upscale(image: np.ndarray, width: int, height: int) -> np.ndarray:
	"""Bilinear resize of an H x W x C float array, pixel centres lined up."""
	h, w = image.shape[:2]
	if (w, h) == (width, height):
		return image
	def axis(n, m):
		at = np.clip((np.arange(m, dtype=np.float32) + 0.5)*n/m - 0.5, 0, n - 1)
		lo = np.minimum(at.astype(int), max(n - 2, 0))
		return lo, np.minimum(lo + 1, n - 1), (at - lo).astype(np.float32)
	y0, y1, fy = axis(h, height)
	x0, x1, fx = axis(w, width)
	rows = image[y0]*(1 - fy)[:, None, None] + image[y1]*fy[:, None, None]
	return rows[:, x0]*(1 - fx)[None, :, None] + rows[:, x1]*fx[None, :, None]


def _hex(value: str) -> np.ndarray:
	return np.array([int(value[i:i + 2], 16) for i in (1, 3, 5)], np.float32)


def _curtains(palette: str, width: float):
	"""The page's 34 soft rectangles: (x, y, w, h, rgb, alpha) in design units, from the same seeded generator."""
	seed = 5

	def R():
		nonlocal seed
		seed = (seed*16807)%2147483647
		return seed/2147483647

	for _ in range(34):
		x, w, b, h = R()*width, 30 + R()*120, R()*HEIGHT*.7, 200 + R()*500
		if palette == 'night':
			if R() < .8:
				rgb, alpha = (70 + R()*40, 130 + R()*40, 145 + R()*30), .05 + R()*.17
			else:
				rgb, alpha = (0, 0, 0), .35
		elif palette == 'dusk':
			rgb, alpha = (230 + R()*25, 140 + R()*50, 130 + R()*50), .04 + R()*.10
		else:
			rgb, alpha = (255, 255, 255), .10 + R()*.25
		yield x, b - h/2, w, h, rgb, alpha


@lru_cache(maxsize=16)
def _room(palette: str, w: int, h: int) -> np.ndarray:
	"""One palette at working size, without the vignette, as floats 0..255."""
	width = HEIGHT*w/h
	v = (np.arange(h, dtype=np.float32) + 0.5)/h
	stops = np.stack([_hex(c) for c in STOPS[palette]])
	base = np.stack([np.interp(v, np.linspace(0, 1, 4), stops[:, i]) for i in range(3)], axis=-1).astype(np.float32)
	base = np.repeat(base[:, None, :], w, axis=1)
	layer = np.zeros((h, w, 4), np.float32)  # premultiplied
	step = HEIGHT/h
	xs, ys = np.arange(w)*step, np.arange(h)*step
	for x, y, cw, ch, rgb, alpha in _curtains('day' if palette == 'pale' else palette, width):
		# coverage of each working pixel, so thin edges do not snap to the grid
		cx = np.clip((np.minimum(xs + step, x + cw) - np.maximum(xs, x))/step, 0, 1).astype(np.float32)
		cy = np.clip((np.minimum(ys + step, y + ch) - np.maximum(ys, y))/step, 0, 1).astype(np.float32)
		a = (cy[:, None]*cx[None, :]*alpha)[..., None]
		layer = layer*(1 - a) + a*np.array([*rgb, 1.0], np.float32)
	layer = gaussian(layer, 46.0/step)
	return base*(1 - layer[..., 3:]) + layer[..., :3]


def _weights(sun: Optional[float], day: bool) -> dict:
	if sun is None:
		return {'day' if day else 'night': 1.0}
	high = float(smooth(2.0, 10.0, sun))
	if day:
		return {'day': high, 'pale': 1 - high}
	low = float(1 - smooth(-9.0, -1.0, sun))
	return {'night': low, 'dusk': 1 - low}


def paintGround(width: int, height: int, sun: Optional[float], day: bool) -> np.ndarray:
	"""The room behind the wall, `height` x `width` x 3 uint8."""
	width, height = max(1, int(width)), max(1, int(height))
	h = max(8, round(HEIGHT/STEP))
	w = max(8, min(1600, round(h*width/height)))
	picture = sum(_room(name, w, h)*weight for name, weight in _weights(sun, day).items() if weight > 1e-4)
	if not day:
		W = HEIGHT*w/h
		x = (np.arange(w, dtype=np.float32) + 0.5)*W/w
		y = (np.arange(h, dtype=np.float32) + 0.5)*HEIGHT/h
		d = np.hypot(x[None, :] - W/2, y[:, None] - HEIGHT*.48)
		shade = .62*np.clip((d - HEIGHT*.35)/(HEIGHT*.70), 0, 1)
		picture = picture*(1 - shade)[..., None]
	picture = upscale(picture.astype(np.float32), width, height)
	# a little noise, the same every time, so the long gradients do not band
	noise = np.random.default_rng(7).random((height, width, 1), np.float32) - 0.5
	return np.clip(picture + noise + 0.5, 0, 255).astype(np.uint8)
