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
_KEYS = ('from', 'to', 'radius', 'dim', 'saturate', 'edge', 'under', 'lead', 'ramp')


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
	saturate: float = 1.0          # colour boost where fully blurred, as liquid glass has (glass.py's `saturate`, 1.5)
	edge: str = 'left'
	under: tuple[str, ...] = ()   # sibling item names: the blur follows their near edge instead of `from`/`to`
	lead: float = 0.035           # with `under`: how far before their edge the blur starts, share of the item's length
	ramp: float = 0.08            # with `under`: from the start to full blur, share of the item's length

	def at(self, edgeShare: float) -> 'ProgressiveBlur':
		"""This setting with `from`/`to` placed around the overlay's near edge, at ``edgeShare`` of the item's length."""
		if self.edge in ('right', 'bottom'):
			# Measured from the far side: the overlay's edge sits at ``edgeShare`` from the left/top.
			start = max(0.0, (1 - edgeShare) - self.lead)
			return replace(self, start=start, end=min(1.0, start + self.ramp))
		start = max(0.0, edgeShare - self.lead)
		return replace(self, start=start, end=min(1.0, start + self.ramp))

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
		if 'under' in value:
			names = value['under']
			names = (names,) if isinstance(names, str) else tuple(str(n) for n in names)
			out = replace(out, under=names)
		if 'saturate' in value:
			number = float(value['saturate'])
			if not 0 <= number <= 4:
				raise ValueError(f'progressive-blur saturate is 0 to 4, not {value["saturate"]!r}')
			out = replace(out, saturate=number)
		for key in ('lead', 'ramp'):
			if key in value:
				out = replace(out, **{key: _share(value[key], key)})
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
		for key, name in (('from', 'start'), ('to', 'end'), ('radius', 'radius'), ('dim', 'dim'), ('saturate', 'saturate'), ('edge', 'edge'), ('under', 'under'), ('lead', 'lead'), ('ramp', 'ramp')):
			if getattr(self, name) != getattr(d, name):
				out[key] = list(getattr(self, name)) if name == 'under' else getattr(self, name)
		return out


def blurLevels(image: QImage, count: int) -> list[QImage]:
	"""``image`` and ``count - 1`` blurrier copies, level k blurred over about 2**k pixels.

	Each level halves the last with smoothing (a mip chain), then climbs back to full size one doubling at a time, so the
	upscale is smooth rather than blocky, as in a dual-filter (Kawase) blur."""
	w, h = image.width(), image.height()
	chain = [image]
	for _ in range(1, count):
		last = chain[-1]
		chain.append(last.scaled(max(1, last.width() // 2), max(1, last.height() // 2), Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
	out = [image]
	for k in range(1, count):
		up = chain[k]
		for j in range(k - 1, -1, -1):
			size = chain[j].size() if j else image.size()
			up = up.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
		out.append(up)
	return out


def blend(image: QImage, setting: ProgressiveBlur, dpr: float = 1.0) -> QImage:
	"""``image`` (premultiplied ARGB, device pixels) blurred progressively as ``setting`` says."""
	horizontal = setting.edge in ('left', 'right')
	reverse = setting.edge in ('right', 'bottom')
	w, h = image.width(), image.height()
	length = w if horizontal else h
	radiusPx = setting.radius * length
	# Level k blurs over about 2**k pixels, so the last level reaches the radius.
	count = max(2, ceil(log2(max(2.0, radiusPx))) + 1)
	levels = blurLevels(image, count)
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
	if setting.saturate != 1:
		_saturate(out, setting, a, b, horizontal, reverse)
	return out


def _saturate(image: QImage, setting: ProgressiveBlur, a: float, b: float, horizontal: bool, reverse: bool):
	"""Boost colour in place, by nothing before the ramp up to `saturate` at its end, as liquid glass does to what it shows."""
	import numpy as np
	w, h = image.width(), image.height()
	view = np.frombuffer(image.bits(), np.uint8, count=image.sizeInBytes()).reshape(h, image.bytesPerLine())[:, :w * 4].reshape(h, w, 4)
	px = view.astype(np.float32)
	n = w if horizontal else h
	pos = (np.arange(n, dtype=np.float32) + .5) / n
	t = np.clip((pos - a) / max(b - a, 1e-6), 0, 1)
	if reverse:
		t = 1 - np.clip((pos - a) / max(b - a, 1e-6), 0, 1)
	k = 1 + (setting.saturate - 1) * t
	k = k[None, :, None] if horizontal else k[:, None, None]
	rgb, alpha = px[..., :3], px[..., 3:4]  # BGRA premultiplied
	grey = rgb @ np.array([.0722, .7152, .2126], np.float32)
	rgb = grey[..., None] + (rgb - grey[..., None]) * k
	view[..., :3] = np.clip(rgb, 0, alpha).astype(np.uint8)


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

	def __init__(self, setting: ProgressiveBlur, owner=None, parent=None):
		super().__init__(parent)
		self._owner = owner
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
		setting = self._placed()
		# Where the item itself lands on the device. The source picture can be far larger (a graph's scrolling proxy
		# holds days beyond the clip), so the blur is laid out over, and only drawn in, the item's own rect.
		box = transform.mapRect(self._owner.rect()).toAlignedRect() if self._owner is not None else None
		key = (round(transform.m11(), 4), round(transform.m22(), 4), round(transform.dx(), 2), round(transform.dy(), 2), setting)
		if self._cache is None or self._key != key:
			pixmap, offset = self._grab()
			if pixmap.isNull():
				return
			image = pixmap.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
			if box is not None:
				local = box.translated(-offset).intersected(image.rect())
				if local.isEmpty():
					return
				image = image.copy(local)
				offset = local.topLeft() + offset
			self._cache = blend(image, setting)
			self._offset = offset
			self._key = key
		painter.save()
		painter.setWorldTransform(QTransform())
		painter.drawImage(self._offset, self._cache)
		painter.restore()

	def _placed(self) -> ProgressiveBlur:
		"""The setting with `from`/`to` set from the `under` items' near edge, as it is now. Without `under`, or when none is
		found, the setting as written."""
		setting, owner = self._setting, self._owner
		if not setting.under or owner is None or owner.parentItem() is None:
			return setting
		rect = owner.sceneBoundingRect()
		horizontal = setting.edge in ('left', 'right')
		length = rect.width() if horizontal else rect.height()
		if length <= 0:
			return setting
		edges = []
		for item in owner.parentItem().childItems():
			if item is owner or getattr(item, 'stateName', None) not in setting.under or not item.isVisible():
				continue
			r = item.sceneBoundingRect()
			near = {'left': r.left() - rect.left(), 'right': r.right() - rect.left(), 'top': r.top() - rect.top(), 'bottom': r.bottom() - rect.top()}[setting.edge]
			edges.append(near / length)
		if not edges:
			return setting
		placed = setting.at(min(edges) if setting.edge in ("left", "top") else max(edges))
		return placed

	def _grab(self):
		offset = QPoint()
		pixmap = self.sourcePixmap(Qt.DeviceCoordinates, offset, QGraphicsEffect.NoPad)
		return pixmap, offset
