"""Qt gradients that mix stops in a chosen colour space instead of Qt's own sRGB chord.

``OkGradient`` mirrors the API Qt would grow for this (``setColorAt``, ``setStops``, ``setSpread``,
``setInterpolationColorSpace``) on a ``QLinearGradient`` / ``QRadialGradient`` / ``QConicalGradient``, so it can go
wherever a Qt gradient is used (``QBrush``, ``QPen``, the Canvas shim).

Authored stops stay authored: ``authoredStops`` is exactly what the caller set, and ``stops()`` returns the baked
stops Qt paints. Baking adds stops only where the Oklab curve departs from Qt's straight sRGB chord, so a near-flat
pair costs none and a strongly curved pair gets the few it needs; see ``oklch.adaptive_stops``. The result is cached
by authored stops and space, so rebuilding a gradient on a theme change or per plot is a cache hit.

When Qt grows a native interpolation space, only this file's baking changes: callers keep the same methods.
"""
from functools import lru_cache

from PySide6.QtGui import QColor, QConicalGradient, QGradient, QLinearGradient, QRadialGradient

from LevityDash.lib.ui.colors.oklch import adaptive_stops

__all__ = ('OkGradient', 'OkLinearGradient', 'OkRadialGradient', 'OkConicalGradient', 'INTERPOLATION_SPACES', 'bake_stops')

#: CSS Color 4 style names, limited to the spaces LevityDash paints in so far (``srgb`` is Qt's own mix).
INTERPOLATION_SPACES = ('srgb', 'oklab')


def _asQColor(color) -> QColor:
	if isinstance(color, QColor):
		return QColor(color)
	if hasattr(color, 'QColor'):
		return QColor(color.QColor)
	return QColor(color)


@lru_cache(maxsize=2048)
def _baked(space: str, authored: tuple, limit: int | None) -> tuple:
	"""Baked `(position, QColor)` stops for a tuple of `(position, r, g, b, a)` authored stops."""
	baked = adaptive_stops([(p, (r, g, b, a)) for p, r, g, b, a in authored], space, limit=limit)
	return tuple((p, QColor.fromRgbF(r, g, b, a)) for p, (r, g, b, a) in baked)


def _authoredKey(stops) -> tuple:
	return tuple((float(p), c.redF(), c.greenF(), c.blueF(), c.alphaF()) for p, c in stops)


def bake_stops(stops, space: str = 'oklab', limit: int | None = None) -> list:
	"""Baked `(position, QColor)` stops for authored `stops`, cached by stops, space and limit.

	The one cache every gradient path goes through (plot gradients, backdrops, gauges, the Canvas fallback).
	"""
	space = OkGradient._checkSpace(space)
	ordered = sorted(((min(1.0, max(0.0, float(p))), _asQColor(c)) for p, c in stops), key=lambda s: s[0])
	return list(_baked(space, _authoredKey(ordered), limit))


class OkGradient:
	"""Mixin for Qt gradient subclasses: authored stops, an interpolation colour space, cached baking."""

	_ok_space: str = 'oklab'
	_ok_stops: dict

	def _okInit(self, space: str):
		self._ok_stops = {}
		self._ok_space = 'oklab'
		self.setInterpolationColorSpace(space)

	@classmethod
	def _checkSpace(cls, space: str) -> str:
		space = str(space).lower()
		if space not in INTERPOLATION_SPACES:
			raise ValueError(f'gradient interpolation space must be one of {", ".join(INTERPOLATION_SPACES)}, not {space!r}')
		return space

	@property
	def interpolationColorSpace(self) -> str:
		"""The space stop-to-stop mixes happen in: ``oklab`` (default) or ``srgb`` (Qt's own)."""
		return self._ok_space

	def setInterpolationColorSpace(self, space: str) -> 'OkGradient':
		space = self._checkSpace(space)
		if space != getattr(self, '_ok_space', None):
			self._ok_space = space
			self._okApply()
		return self

	@property
	def authoredStops(self) -> list:
		"""The stops the caller set, sorted by position: ``(position, QColor)``."""
		return [(p, QColor(c)) for p, c in sorted(self._ok_stops.items())]

	@property
	def stopCount(self) -> int:
		return len(self._ok_stops)

	@property
	def bakedStopCount(self) -> int:
		return len(self.bakedStops())

	def bakedStops(self, limit: int | None = None) -> list:
		"""The Qt stops to paint: authored stops plus the extra ones baking in the current space needs.

		``limit`` caps the list (Canvas Painter holds 16): the worst error is split first.
		"""
		if not self._ok_stops:
			return []
		return list(_baked(self._ok_space, _authoredKey(self.authoredStops), limit))

	def _okApply(self):
		QGradient.setStops(self, self.bakedStops())

	def setColorAt(self, position: float, color) -> None:
		self._ok_stops[min(1.0, max(0.0, float(position)))] = _asQColor(color)
		self._okApply()

	def setStops(self, stops) -> None:
		self._ok_stops = {min(1.0, max(0.0, float(p))): _asQColor(c) for p, c in stops}
		self._okApply()


class OkLinearGradient(OkGradient, QLinearGradient):
	def __init__(self, *args, space: str = 'oklab', **kwargs):
		QLinearGradient.__init__(self, *args, **kwargs)
		self._okInit(space)


class OkRadialGradient(OkGradient, QRadialGradient):
	def __init__(self, *args, space: str = 'oklab', **kwargs):
		QRadialGradient.__init__(self, *args, **kwargs)
		self._okInit(space)


class OkConicalGradient(OkGradient, QConicalGradient):
	def __init__(self, *args, space: str = 'oklab', **kwargs):
		QConicalGradient.__init__(self, *args, **kwargs)
		self._okInit(space)
