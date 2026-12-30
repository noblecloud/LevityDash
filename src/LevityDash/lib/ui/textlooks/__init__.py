"""Letters made of something: cloud, water, neon, moss... Each look is one still picture worked out from the letters' outline.

A look is a module here with a `render(canvas, **settings)` that returns premultiplied RGBA, and the constants `REACH` (how far it may go past
the letters, a share of the text's height, as `(left, top, right, bottom)`) and `SETTINGS` (name: (default, lowest, highest, what it does)).
Numpy and scipy only, no Qt: a look is made on a worker thread, once per text, size and light, and then it is just a picture.

An **overlay** look (`overlay = True`, `fireflies`) is not a picture of the letters: it stacks over them and whatever look is under it. Its
`render` returns `(rgba, extras)`: the picture (sprite cells, say) and a plain dict of whatever its moving part needs; `lookpicture` hands
both to the layer (`frontends/PySide/fireflies.py`), and the picture is never shown as the letters.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from importlib import import_module

import numpy as np
from scipy import ndimage as nd

#: Every look, by the name a dashboard writes in `text-effect`.
LOOKS = ('cloud', 'water', 'neon', 'moss', 'snow', 'wind', 'wool', 'mercury', 'wood', 'fireflies')
#: Other names a dashboard may write that are one variant of a look: name -> (look, the settings the name alone sets).
ALIASES = {'firefly': ('fireflies', {'style': 'firefly'}), 'fairy': ('fireflies', {'style': 'fairy'})}

__all__ = ['ALIASES', 'Canvas', 'LOOKS', 'Lit', 'castShadow', 'load', 'noise', 'over', 'smoothstep']


@dataclass(frozen=True)
class Lit:
	"""The light, from `lib/light.py`: `toward` is the unit vector to it (x right, y DOWN, z out of the screen), `key` its colour and `ambient`
	the sky's (linear RGB, brightest channel about 1), `level` how bright the sky is (0 night, 1 day), `overcast` 0 clear to 1 grey."""
	toward: tuple = (-0.5, -0.62, 0.6)
	key: tuple = (1.0, 0.95, 0.86)
	ambient: tuple = (0.59, 0.73, 1.0)
	level: float = 1.0
	overcast: float = 0.0


@dataclass
class Canvas:
	"""What a look draws from. `mask` is the letters' coverage, 0-1, already padded by the look's `REACH`; `px` the text's height in samples, the
	unit every size is a share of; `ink` the label's own colour (sRGB 0-1); `seed` stays the same for the same label, so the picture never
	reshuffles when it is made again."""
	mask: np.ndarray
	px: float
	ink: tuple = (1.0, 1.0, 1.0)
	light: Lit = field(default_factory=Lit)
	seed: int = 1

	@property
	def shape(self) -> tuple:
		return self.mask.shape

	@cached_property
	def distance(self) -> np.ndarray:
		"""Signed distance to the outline as a share of the text's height, negative inside."""
		inside = self.mask > 0.5
		if not inside.any():
			return np.full(self.shape, 9.0, np.float32)
		signed = nd.distance_transform_edt(~inside) - nd.distance_transform_edt(inside)
		edge = np.abs(signed) <= 1.0
		signed = np.where(edge, 0.5 - self.mask, signed - 0.5 * np.sign(signed))
		return (signed / self.px).astype(np.float32)

	@cached_property
	def stroke(self) -> float:
		"""Half the width of the letters' main strokes, a share of the height."""
		inside = np.maximum(-self.distance, 0)
		ridge = (inside > 0) & (inside >= nd.maximum_filter(inside, 3) - 1e-6)
		return float(np.median(inside[ridge])) if ridge.any() else 0.05

	def rng(self, salt: int = 0) -> np.random.Generator:
		return np.random.default_rng((self.seed, salt))

	def noise(self, size: float, salt: int = 0, octaves: int = 1, gain: float = 0.5, stretch: tuple = (1.0, 1.0)) -> np.ndarray:
		"""Smooth noise over the canvas, zero mean and unit spread; `size` of its largest blobs as a share of the text's height."""
		return noise(self.shape, max(size * self.px, 1.0), self.rng(salt), octaves, gain, stretch)


def noise(shape, size: float, rng, octaves: int = 1, gain: float = 0.5, stretch=(1.0, 1.0)) -> np.ndarray:
	total, weight = np.zeros(shape, np.float32), 1.0
	for _ in range(octaves):
		sy, sx = max(size * stretch[1], 1.0), max(size * stretch[0], 1.0)
		grid = rng.standard_normal((int(shape[0] / sy) + 5, int(shape[1] / sx) + 5)).astype(np.float32)
		y = np.arange(shape[0], dtype=np.float32)[:, None] / sy + 1.5
		x = np.arange(shape[1], dtype=np.float32)[None] / sx + 1.5
		total += weight * nd.map_coordinates(grid, np.broadcast_arrays(y, x), order=3, mode='nearest', prefilter=False)
		size, weight = size / 2.03, weight * gain
	return (total - total.mean()) / (total.std() + 1e-6)


def smoothstep(low: float, high: float, x):
	t = np.clip((x - low) / (high - low), 0, 1)
	return t * t * (3 - 2 * t)


def over(top: np.ndarray, under: np.ndarray) -> np.ndarray:
	"""Premultiplied `top` laid over premultiplied `under`."""
	return top + under * (1 - top[..., 3:])


def castShadow(out: np.ndarray, depth: float, softness: float, color, strength: float, px: float) -> np.ndarray:
	"""A look's cast shadow laid behind its premultiplied RGBA `out`: its own alpha blurred by `softness`, moved down
	by `depth`, tinted `color` (sRGB 0-1) and scaled by `strength`. Sizes are shares of the text height `px`."""
	alpha = np.clip(out[..., 3], 0.0, 1.0).astype(np.float32)
	sigma = softness * px
	if sigma > 0.3:
		alpha = nd.gaussian_filter(alpha, sigma, mode='constant', cval=0.0, truncate=3.0)
	down = int(round(depth * px))
	if down > 0:
		if down >= alpha.shape[0]:
			return out
		moved = np.zeros_like(alpha)
		moved[down:] = alpha[:-down]
		alpha = moved
	alpha = np.clip(alpha * strength, 0.0, 1.0)
	if not alpha.any():
		return out
	shadow = np.empty_like(out)
	shadow[..., :3] = np.asarray(color, np.float32) * alpha[..., None]
	shadow[..., 3] = alpha
	return over(out, shadow)


def load(name: str):
	return import_module(f'{__name__}.{name}')
