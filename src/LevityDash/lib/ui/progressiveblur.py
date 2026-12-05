"""Progressive blur: an item that is sharp on one side and blurs more and more toward the other.

Built for a graph strip that runs the whole width of the board and passes behind a card: the part under the card
melts away instead of fighting the card's own numbers. It is a ``QGraphicsEffect`` and costs one pass per source
change: the item is grabbed once, shrunk into a few blur levels (each half the size of the last, scaled back up with
smoothing), and blended column by column with tent-shaped weights, so a frame is a single blit.

YAML (on a graph)::

	progressive-blur: true                        # the defaults below
	progressive-blur: {from: 68%, to: 100%, radius: 2.5%, dim: 0.5}
	progressive-blur: false                       # or leave it out

``from`` and ``to`` are shares of the item's width, ``radius`` the blur radius at ``to`` as a share of that width (so
it looks the same on any display), ``dim`` the opacity left at ``to`` (1 = none dimmed). ``edge`` picks the sharp side:
``left`` (the default, blur grows toward the right edge), ``right``, ``top`` or ``bottom``.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import ceil, log2
from typing import Any, Mapping, Optional

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QTransform
from PySide6.QtWidgets import QGraphicsEffect

__all__ = ('ProgressiveBlur', 'ProgressiveBlurEffect')

EDGES = ('left', 'right', 'top', 'bottom')
_KEYS = ('from', 'to', 'radius', 'dim', 'edge')


def _share(value: Any, name: str) -> float:
	if isinstance(value, str):
		text = value.strip()
		number = float(text[:-1]) / 100 if text.endswith('%') else float(text)
	else:
		number = float(value)
	if not 0 <= number <= 1:
		raise ValueError(f'progressive-blur {name} is a share between 0 and 1 (or 0% to 100%), not {value!r}')
	return number


@dataclass(frozen=True)
class ProgressiveBlur:
	start: float = 0.68
	end: float = 1.0
	radius: float = 0.025
	dim: float = 1.0
	edge: str = 'left'

	@classmethod
	def decode(cls, value: Any) -> Optional['ProgressiveBlur']:
		if value in (None, False, 0, '', 'off', 'none', 'false'):
			return None
		if isinstance(value, ProgressiveBlur):
			return value
		if value is True:
			return cls()
		if not isinstance(value, Mapping):
			raise ValueError(f'progressive-blur is true, false or a mapping of {", ".join(_KEYS)}, not {value!r}')
		unknown = set(value) - set(_KEYS)
		if unknown:
			raise ValueError(f'progressive-blur has no {sorted(map(str, unknown))}; use {", ".join(_KEYS)}')
		out = cls()
		if 'from' in value:
			out = replace(out, start=_share(value['from'], 'from'))
		if 'to' in value:
			out = replace(out, end=_share(value['to'], 'to'))
		if 'radius' in value:
			out = replace(out, radius=_share(value['radius'], 'radius'))
		if 'dim' in value:
			out = replace(out, dim=_share(value['dim'], 'dim'))
		if 'edge' in value:
			edge = str(value['edge']).casefold()
			if edge not in EDGES:
				raise ValueError(f'progressive-blur edge is one of {", ".join(EDGES)}, not {value["edge"]!r}')
			out = replace(out, edge=edge)
		if out.end <= out.start:
			raise ValueError('progressive-blur needs `to` after `from`')
		return out

	def encode(self) -> Any:
		if self == ProgressiveBlur():
			return True
		d = ProgressiveBlur()
		out = {}
		for key, name in (('from', 'start'), ('to', 'end'), ('radius', 'radius'), ('dim', 'dim'), ('edge', 'edge')):
			if getattr(self, name) != getattr(d, name):
				out[key] = getattr(self, name)
		return out


def blurLevels(image: QImage, factors: list[int]) -> list[QImage]:
	"""``image`` at each blur level: shrunk by the factor (area-averaged) and scaled back up with smoothing."""
	w, h = image.width(), image.height()
	out = []
	for f in factors:
		if f == 1:
			out.append(image)
			continue
		small = image.scaled(max(1, w // f), max(1, h // f), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
		out.append(small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
	return out


def blend(image: QImage, setting: ProgressiveBlur, dpr: float = 1.0) -> QImage:
	"""``image`` (premultiplied ARGB, device pixels) blurred progressively as ``setting`` says."""
	horizontal = setting.edge in ('left', 'right')
	reverse = setting.edge in ('right', 'bottom')
	w, h = image.width(), image.height()
	length = w if horizontal else h
	radiusPx = setting.radius * length
	top = max(2, int(radiusPx))
	count = max(2, ceil(log2(top)) + 1)
	factors = [1] + [2 ** k for k in range(1, count)]
	levels = blurLevels(image, factors)
	n = len(levels)

	a, b = (1 - setting.end, 1 - setting.start) if reverse else (setting.start, setting.end)

	out = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
	out.fill(Qt.transparent)
	p = QPainter(out)
	# Level k has weight 1 where the ramp is at k/(n-1), falling to 0 a level either side (tent), summing to 1 everywhere.
	for k, level in enumerate(levels):
		layer = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
		layer.fill(Qt.transparent)
		lp = QPainter(layer)
		lp.drawImage(0, 0, level)
		lp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
		grad = QLinearGradient(0, 0, length if horizontal else 0, 0 if horizontal else length)
		stops = _tent(k, n, a, b, reverse)
		for pos, alpha in stops:
			grad.setColorAt(pos, QColor(0, 0, 0, round(alpha * 255)))
		lp.fillRect(0, 0, w, h, grad)
		lp.end()
		p.setCompositionMode(QPainter.CompositionMode_Plus)
		p.drawImage(0, 0, layer)
	if setting.dim < 1:
		p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
		grad = QLinearGradient(0, 0, length if horizontal else 0, 0 if horizontal else length)
		lo, hi = (a, b)
		near, far = (1.0, setting.dim)
		if reverse:
			grad.setColorAt(0, QColor(0, 0, 0, round(far * 255)))
			grad.setColorAt(lo, QColor(0, 0, 0, round(far * 255)))
			grad.setColorAt(hi, QColor(0, 0, 0, 255))
			grad.setColorAt(1, QColor(0, 0, 0, 255))
		else:
			grad.setColorAt(0, QColor(0, 0, 0, 255))
			grad.setColorAt(lo, QColor(0, 0, 0, 255))
			grad.setColorAt(hi, QColor(0, 0, 0, round(far * 255)))
			grad.setColorAt(1, QColor(0, 0, 0, round(far * 255)))
		p.fillRect(0, 0, w, h, grad)
	p.end()
	return out


def _tent(k: int, n: int, a: float, b: float, reverse: bool) -> list[tuple[float, float]]:
	"""Gradient stops (position 0..1 along the item, weight 0..1) for level ``k`` of ``n``."""
	def pos(j):
		t = j / (n - 1)
		return (b - (b - a) * t) if reverse else (a + (b - a) * t)

	stops: list[tuple[float, float]] = []
	if k == 0:
		# Sharp level: full up to the ramp's start, easing out to level 1.
		if reverse:
			stops = [(pos(1), 0.0), (pos(0), 1.0), (1.0, 1.0)]
		else:
			stops = [(0.0, 1.0), (pos(0), 1.0), (pos(1), 0.0)]
	elif k == n - 1:
		if reverse:
			stops = [(0.0, 1.0), (pos(k), 1.0), (pos(k - 1), 0.0)]
		else:
			stops = [(pos(k - 1), 0.0), (pos(k), 1.0), (1.0, 1.0)]
	else:
		pts = sorted([(pos(k - 1), 0.0), (pos(k), 1.0), (pos(k + 1), 0.0)])
		stops = pts
	stops = sorted((min(1.0, max(0.0, p)), v) for p, v in stops)
	# Qt holds the colour flat outside the first and last stop, so pad both ends to span 0..1.
	outer = 1.0 if k in (0, n - 1) else 0.0
	if stops[0][0] > 0:
		stops.insert(0, (0.0, stops[0][1] if k == 0 and not reverse or k == n - 1 and reverse else 0.0))
	if stops[-1][0] < 1:
		stops.append((1.0, stops[-1][1] if k == n - 1 and not reverse or k == 0 and reverse else 0.0))
	return stops


class ProgressiveBlurEffect(QGraphicsEffect):
	"""The effect. Draws the source blurred as ``setting`` says; the result is kept until the source or the scale changes."""

	def __init__(self, setting: ProgressiveBlur, parent=None):
		super().__init__(parent)
		self._setting = setting
		self._cache: QImage | None = None
		self._key = None
		self._offset = QPoint()

	def setting(self) -> ProgressiveBlur:
		return self._setting

	def setSetting(self, setting: ProgressiveBlur):
		if setting != self._setting:
			self._setting = setting
			self._cache = None
			self.updateBoundingRect()
			self.update()

	def boundingRectFor(self, rect):
		return rect

	def sourceChanged(self, flags):
		self._cache = None
		super().sourceChanged(flags)

	def draw(self, painter: QPainter):
		if not self.sourceIsPixmap() and self.sourceBoundingRect().isEmpty():
			return
		transform = painter.worldTransform()
		key = (round(transform.m11(), 4), round(transform.m22(), 4), painter.device().devicePixelRatioF() if painter.device() else 1.0)
		if self._cache is None or self._key != key:
			pixmap, offset = self._grab()
			if pixmap.isNull():
				return
			image = pixmap.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
			self._cache = blend(image, self._setting, pixmap.devicePixelRatio())
			self._offset = offset
			self._key = key
		painter.save()
		painter.setWorldTransform(QTransform())
		painter.drawImage(self._offset, self._cache)
		painter.restore()

	def _grab(self):
		offset = QPoint()
		pixmap = self.sourcePixmap(Qt.DeviceCoordinates, offset, QGraphicsEffect.NoPad)
		return pixmap, offset
