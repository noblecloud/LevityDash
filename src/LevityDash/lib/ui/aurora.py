"""Aurora haze: the fill under a graph line turns into still green, teal, rose and violet curtains deep into the night.

Opt-in on a line's ``fill``::

	fill: {aurora: true}
	fill: {opacity: 0.2, aurora: {sun: [-12, -18], strength: 0.95, colors: [green, rose]}}

``sun`` is the sun's height in degrees where the curtains start to appear and where they are at full strength
(default nautical dusk, -12, to astronomical night, -18). ``strength`` is the most opaque they get, 0 to 1.
``colors`` pins the colour sets (``green teal rose violet lime``); without it every night picks its own few and the
mix between them shifts slowly through the night. Nothing moves: the picture is made again only when the fill
changes shape or the colours have shifted (every 20 minutes). Qt-free; painting is in
``frontends/PySide/Modules/Displays/aurora_item.py``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Optional

import numpy as np

__all__ = ('AuroraError', 'AuroraSpec', 'decode', 'level', 'curtains', 'nightPalettes', 'SUN_KEY')

SUN_KEY = 'astronomy.sun.elevation'
KEYS = frozenset({'sun', 'strength', 'colors'})
DEFAULT_SUN = (-12.0, -18.0)
# Colour sets, each (lightness, chroma, hue) in Oklch from a curtain's bright top to its foot. A night picks a few;
# the curtains drift between them along the graph and through the night.
PALETTES = {
	'green':  ((0.92, 0.25, 148.0), (0.82, 0.24, 155.0), (0.66, 0.20, 175.0), (0.50, 0.22, 305.0)),
	'teal':   ((0.90, 0.17, 185.0), (0.80, 0.17, 200.0), (0.64, 0.18, 230.0), (0.48, 0.22, 290.0)),
	'rose':   ((0.80, 0.22, 355.0), (0.74, 0.25, 15.0), (0.62, 0.24, 340.0), (0.46, 0.22, 305.0)),
	'violet': ((0.78, 0.20, 300.0), (0.70, 0.22, 285.0), (0.58, 0.22, 265.0), (0.45, 0.20, 320.0)),
	'lime':   ((0.95, 0.22, 125.0), (0.86, 0.25, 140.0), (0.70, 0.22, 160.0), (0.52, 0.22, 330.0)),
}
PALETTE_AT = (0.0, 0.25, 0.6, 1.0)


class AuroraError(ValueError):
	pass


@dataclass(frozen=True)
class AuroraSpec:
	start: float = DEFAULT_SUN[0]      # sun height where the curtains begin to show
	full: float = DEFAULT_SUN[1]       # sun height where they are at full strength
	strength: float = 0.95
	colors: Optional[tuple] = None     # pinned colour sets, or None for the night's own


def decode(value: Any) -> Optional[AuroraSpec]:
	"""``None``/``false`` is off, ``true`` the defaults, a mapping overrides them."""
	if value in (None, False):
		return None
	if isinstance(value, AuroraSpec):
		return value
	if value is True:
		return AuroraSpec()
	if not isinstance(value, Mapping):
		raise AuroraError(f'aurora is true or a mapping of sun, strength and colors, not {value!r}')
	unknown = set(value) - KEYS
	if unknown:
		raise AuroraError(f'aurora takes sun, strength and colors, not {sorted(map(str, unknown))}')
	start, full = DEFAULT_SUN
	if (sun := value.get('sun')) is not None:
		if not (isinstance(sun, (list, tuple)) and len(sun) == 2 and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in sun)):
			raise AuroraError(f'sun is [start, full], the sun heights in degrees, not {sun!r}')
		start, full = float(sun[0]), float(sun[1])
		if start <= full:
			raise AuroraError(f'sun runs from the higher sun to the lower one ([-12, -18]), not {sun!r}')
	strength = value.get('strength', 0.95)
	if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0 <= strength <= 1:
		raise AuroraError(f'strength is a number from 0 to 1, not {strength!r}')
	colors = value.get('colors')
	if colors is not None:
		if isinstance(colors, str):
			colors = [colors]
		if not isinstance(colors, (list, tuple)) or not colors or any(c not in PALETTES for c in colors):
			raise AuroraError(f'colors is a list of {", ".join(PALETTES)}, not {value.get("colors")!r}')
		colors = tuple(colors)
	return AuroraSpec(start, full, float(strength), colors)


def level(spec: AuroraSpec, elevation: Optional[float]) -> float:
	"""How much of the curtains show, 0 to ``strength``, for the sun's height (None, unknown, is none)."""
	if elevation is None or not math.isfinite(elevation):
		return 0.0
	t = (spec.start - elevation) / (spec.start - spec.full)
	t = min(max(t, 0.0), 1.0)
	return spec.strength * t * t * (3 - 2 * t)


def _oklch(lightness, chroma, hue) -> np.ndarray:
	"""Oklch (arrays broadcast) to sRGB 0..1, clipped; shape (..., 3)."""
	h = np.radians(hue)
	a, b = chroma * np.cos(h), chroma * np.sin(h)
	l_ = lightness + 0.3963377774 * a + 0.2158037573 * b
	m_ = lightness - 0.1055613458 * a - 0.0638541728 * b
	s_ = lightness - 0.0894841775 * a - 1.2914855480 * b
	l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
	rgb = np.stack((
		4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
		-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
		-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
	), axis=-1)
	rgb = np.clip(rgb, 0.0, 1.0)
	return np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * np.power(rgb, 1 / 2.4) - 0.055)


def _lab(palette) -> np.ndarray:
	stops = np.array(palette)
	h = np.radians(stops[:, 2])
	return np.stack((stops[:, 0], stops[:, 1] * np.cos(h), stops[:, 1] * np.sin(h)), axis=-1)


def _toRgb(lab: np.ndarray) -> np.ndarray:
	chroma = np.hypot(lab[..., 1], lab[..., 2])
	hue = np.degrees(np.arctan2(lab[..., 2], lab[..., 1]))
	return _oklch(lab[..., 0], chroma, hue)


def nightPalettes(night: int) -> list:
	"""The colour sets of one night (``night`` is any whole number that changes once a night, such as a day ordinal)."""
	rng = np.random.default_rng(night * 7919 + 17)
	names = list(PALETTES)
	first = 'green' if rng.random() < 0.55 else names[rng.integers(len(names))]
	others = [n for n in names if n != first]
	rng.shuffle(others)
	return [first] + others[:1 + int(rng.random() < 0.5)]


def curtains(width: int, height: int, night: int = 0, phase: float = 0.0, colors: Optional[tuple] = None) -> np.ndarray:
	"""Still curtains for a fill ``width`` x ``height`` texels: premultiplied BGRA bytes, shape (height, width, 4).

	Rays of uneven width, brightness and length hang from a folding top edge; each takes its colours from the night's
	sets, mixed by where it stands along the graph, and ``phase`` (0..1 through the night) slides that mix so the
	colours change slowly over the hours. The same night, phase and size give the same picture.
	"""
	rng = np.random.default_rng(night * 104729 + 3)
	sets = [_lab(PALETTES[n]) for n in (colors or nightPalettes(night))]
	y = (np.arange(height) + 0.5) / height
	x = np.arange(width)
	light = np.zeros((height, width, 3))
	alpha = np.zeros((height, width))
	aspect = width / height
	# Low-frequency fields along the graph: the top edge's fold and which colour set is in charge.
	def field(waves: int, seed: float) -> np.ndarray:
		u = x / max(height * 2.5, 1)
		return sum(np.sin(2 * np.pi * (u * f + seed + rng.random())) / (i + 1) for i, f in enumerate((0.37, 0.91, 1.7)[:waves]))
	fold = 0.05 * field(3, 0) / 1.8
	mix = (field(2, phase) / 1.5 + 1) / 2 * (len(sets) - 1)          # 0..len-1
	mix = np.clip(mix + 0.9 * np.sin(2 * np.pi * phase), 0, len(sets) - 1)
	count = max(8, int(aspect * 22))
	for kind, n, sigma, (lo, hi) in (('sheet', max(2, int(aspect * 2)), (0.35, 0.8), (0.2, 0.4)), ('ray', count, (0.012, 0.06), (0.35, 1.0))):
		for _ in range(n):
			cx = rng.random() * width
			sx = rng.uniform(*sigma) * height
			bright = rng.uniform(lo, hi) ** 1.3
			length = rng.uniform(0.25, 1.05) if kind == 'ray' else rng.uniform(0.5, 0.9)
			reach = int(4 * sx) + 1
			left, right = max(0, int(cx) - reach), min(width, int(cx) + reach + 1)
			if left >= right:
				continue
			cols = x[left:right]
			across = np.exp(-0.5 * ((cols - cx) / sx) ** 2)
			top = fold[int(min(max(cx, 0), width - 1))] + rng.uniform(-0.05, 0.04)
			depth = (y - top) / length
			rise = np.clip((y - top) / 0.05 + 1, 0, 1)
			rise = rise * rise * (3 - 2 * rise)
			down = np.exp(-2.2 * np.clip(depth, 0, None) ** 1.4) * (depth < 1.25)
			lam = rise * down * bright                                          # (height,)
			m = mix[int(min(max(cx, 0), width - 1))] + rng.normal(0, 0.25)
			k = int(np.clip(np.floor(m), 0, len(sets) - 1)); f = float(np.clip(m - k, 0, 1))
			palette = sets[k] * (1 - f) + sets[min(k + 1, len(sets) - 1)] * f
			t = np.clip(depth, 0, 1)
			lab = np.stack([np.interp(t, PALETTE_AT, palette[:, i]) for i in range(3)], axis=-1)
			if kind == 'ray' and bright > 0.6:                                  # hot cores whiten a touch at the top
				lab[:, 0] = np.minimum(lab[:, 0] + 0.06 * (1 - t), 0.98)
			rgb = _toRgb(lab)                                                   # (height, 3)
			w = lam[:, None] * across[None, :]                                  # (height, cols)
			light[:, left:right] += rgb[:, None, :] * w[..., None]
			alpha[:, left:right] += w
	scale = np.maximum(1.0, alpha)                                          # overlapping rays add up, then saturate
	a = np.clip(alpha, 0, 1)
	rgb = np.clip(light / scale[..., None], 0, 1)
	out = np.empty((height, width, 4), np.uint8)
	out[..., 0] = np.round(np.minimum(rgb[..., 2], a) * 255)
	out[..., 1] = np.round(np.minimum(rgb[..., 1], a) * 255)
	out[..., 2] = np.round(np.minimum(rgb[..., 0], a) * 255)
	out[..., 3] = np.round(a * 255)
	return out
