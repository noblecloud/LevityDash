"""What sits behind a label, and how much help it needs to stay readable. Qt-free (numpy only).

The measuring follows Borosilicate's `readability.measure_levels` (github.com/noblecloud/Borosilicate, same author): a
small deterministic grid of samples from a backdrop region gives its mean luma, its contrast and the share of bright
samples. `halo` turns that and the label's own ink into how strong a halo the label wants, in steps, so a slow
change of sky never makes the halo flicker.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

__all__ = ['LUMA', 'GRID', 'STEP', 'Levels', 'measure', 'smoothstep', 'inkLuma', 'halo']

LUMA = np.array((0.2126, 0.7152, 0.0722), np.float32)
GRID = 16        # samples per side
STEP = 0.1       # halo strength moves in steps this big
#: Ink and backdrop lumas closer than this need the whole halo; further apart than FINE need none.
NEEDY, FINE = 0.22, 0.55


@dataclass(frozen=True)
class Levels:
	"""Backdrop statistics for one region, all 0..1."""

	luma: float = 0.0
	contrast: float = 0.0   # twice the standard deviation of the luma
	bright: float = 0.0     # the share of samples brighter than 0.6


def smoothstep(edge0: float, edge1: float, x: float) -> float:
	"""Hermite step from 0 at `edge0` to 1 at `edge1` (either way round)."""
	if edge1 == edge0:
		return 0.0 if x < edge0 else 1.0
	t = min(1.0, max(0.0, (float(x) - edge0) / (edge1 - edge0)))
	return t * t * (3.0 - 2.0 * t)


def measure(rgb: np.ndarray) -> Levels | None:
	"""Levels of an H x W x 3 (or 4) picture, 0..1 floats or 0..255 integers; `None` for an empty one."""
	if rgb.ndim != 3 or rgb.shape[0] < 1 or rgb.shape[1] < 1:
		return None
	ys = np.linspace(0, rgb.shape[0] - 1, min(GRID, rgb.shape[0])).round().astype(int)
	xs = np.linspace(0, rgb.shape[1] - 1, min(GRID, rgb.shape[1])).round().astype(int)
	sample = rgb[ys][:, xs, :3].astype(np.float32)
	if rgb.dtype == np.uint8:
		sample /= 255.0
	luma = sample @ LUMA
	return Levels(float(luma.mean()), float(min(1.0, 2.0 * luma.std())), float((luma > 0.6).mean()))


def inkLuma(r: float, g: float, b: float) -> float:
	"""Luma of a colour given as 0..1 channels."""
	return float(r * LUMA[0] + g * LUMA[1] + b * LUMA[2])


def halo(ink: float, levels: Levels | None) -> tuple[str, float]:
	"""(tone, strength): the halo a label wants. `tone` is `'dark'` for a light ink and `'light'` for a dark one, the
	opposite of the ink; `strength` is 0..1 in steps of `STEP`: none where ink and backdrop are far apart in luma, all of
	it where they match, and a little more where the backdrop is busy."""
	tone = 'dark' if ink >= 0.5 else 'light'
	if levels is None:
		return tone, 0.0
	need = 1.0 - smoothstep(NEEDY, FINE, abs(ink - levels.luma))
	need = min(1.0, need * (1.0 + 0.35 * levels.contrast))
	return tone, round(need / STEP) * STEP
