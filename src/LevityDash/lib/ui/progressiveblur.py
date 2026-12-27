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

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from math import ceil, log2
from typing import Any, Mapping, Optional

from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QTransform
from PySide6.QtWidgets import QGraphicsEffect

__all__ = ('ProgressiveBlur', 'ProgressiveBlurEffect')

EDGES = ('left', 'right', 'top', 'bottom')
_KEYS = ('from', 'to', 'radius', 'dim', 'saturate', 'aberration', 'edge', 'under', 'lead', 'ramp')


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
	aberration: float = 0.0       # chromatic aberration: red and blue pulled apart by this share of the length at full blur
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
		if 'aberration' in value:
			out = replace(out, aberration=_share(value['aberration'], 'aberration'))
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
		for key, name in (('from', 'start'), ('to', 'end'), ('radius', 'radius'), ('dim', 'dim'), ('saturate', 'saturate'), ('aberration', 'aberration'), ('edge', 'edge'), ('under', 'under'), ('lead', 'lead'), ('ramp', 'ramp')):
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


def _gpu(image: QImage, setting: ProgressiveBlur, pad: int):
	"""The blur from the GPU module when it is switched on and can do this picture, else None."""
	try:
		from LevityDash.lib.ui.frontends.PySide import blurgpu
	except Exception:  # noqa: BLE001
		return None
	return blurgpu.render(image, setting, pad) if blurgpu.enabled() else None


LINEAR = os.environ.get('LEVITY_BLUR_LINEAR', '1').lower() not in ('0', 'false', 'off')   # average light, not sRGB code values


def _toLinear(image: QImage) -> QImage:
	"""Premultiplied sRGB 8-bit -> premultiplied linear light in 16 bits (8 bits would band in the darks)."""
	import numpy as np
	w, h = image.width(), image.height()
	image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
	a = np.frombuffer(image.constBits(), np.uint8, count=image.sizeInBytes()).reshape(h, image.bytesPerLine())[:, :w * 4].reshape(h, w, 4)
	alpha = a[..., 3:4].astype(np.float32) / 255
	c = a[..., :3].astype(np.float32) / 255
	c = np.where(alpha > 0, c / np.maximum(alpha, 1e-6), 0).clip(0, 1)
	c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4) * alpha
	out = np.empty((h, w, 4), np.uint16)         # BGRA -> RGBA for the 64-bit format
	out[..., 0] = np.round(c[..., 2] * 65535)
	out[..., 1] = np.round(c[..., 1] * 65535)
	out[..., 2] = np.round(c[..., 0] * 65535)
	out[..., 3] = np.round(alpha[..., 0] * 65535)
	return QImage(out.tobytes(), w, h, w * 8, QImage.Format_RGBA64_Premultiplied).copy()


def _fromLinear(image: QImage) -> QImage:
	"""The inverse: 16-bit linear premultiplied -> premultiplied sRGB ARGB32."""
	import numpy as np
	w, h = image.width(), image.height()
	a = np.frombuffer(image.constBits(), np.uint16, count=image.sizeInBytes() // 2).reshape(h, image.bytesPerLine() // 2)[:, :w * 4].reshape(h, w, 4)
	alpha = a[..., 3:4].astype(np.float32) / 65535
	c = a[..., :3].astype(np.float32) / 65535
	c = np.where(alpha > 0, c / np.maximum(alpha, 1e-6), 0).clip(0, 1)
	c = np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055) * alpha
	out = np.empty((h, w, 4), np.uint8)
	out[..., 0] = np.round(c[..., 2] * 255)
	out[..., 1] = np.round(c[..., 1] * 255)
	out[..., 2] = np.round(c[..., 0] * 255)
	out[..., 3] = np.round(alpha[..., 0] * 255)
	return QImage(out.tobytes(), w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()


def blend(image: QImage, setting: ProgressiveBlur, pad: int = 0) -> QImage:
	"""``image`` (premultiplied ARGB, device pixels) blurred progressively as ``setting`` says.

	``pad`` is how many pixels of empty margin the picture has on every side around the item itself: the ramp and the
	radius are laid out over the item, so the blur can spill past the item's edge into the margin instead of stopping at it."""
	horizontal = setting.edge in ('left', 'right')
	reverse = setting.edge in ('right', 'bottom')
	w, h = image.width(), image.height()
	whole = w if horizontal else h
	length = whole - 2 * pad           # the item itself
	radiusPx = setting.radius * length
	# Level k blurs over about 2**k pixels, so the last level reaches the radius.
	count = max(2, ceil(log2(max(2.0, radiusPx))) + 1)
	linear = LINEAR
	fmt = QImage.Format_RGBA64_Premultiplied if linear else QImage.Format_ARGB32_Premultiplied
	if linear:
		image = _toLinear(image)
	levels = blurLevels(image, count)
	n = len(levels)

	a, b = (1 - setting.end, 1 - setting.start) if reverse else (setting.start, setting.end)
	a, b = (pad + a * length) / whole, (pad + b * length) / whole   # as shares of the padded picture

	out = QImage(w, h, fmt)
	out.fill(Qt.transparent)
	p = QPainter(out)
	# Level k has weight 1 where the ramp is at k/(n-1), falling to 0 a level either side (tent), summing to 1 everywhere.
	for k, level in enumerate(levels):
		layer = QImage(w, h, fmt)
		layer.fill(Qt.transparent)
		lp = QPainter(layer)
		lp.drawImage(0, 0, level)
		lp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
		grad = QLinearGradient(0, 0, whole if horizontal else 0, 0 if horizontal else whole)
		stops = _tent(k, n, a, b, reverse)
		for pos, alpha in stops:
			grad.setColorAt(pos, QColor(0, 0, 0, round(alpha * 255)))
		lp.fillRect(0, 0, w, h, grad)
		lp.end()
		p.setCompositionMode(QPainter.CompositionMode_Plus)
		p.drawImage(0, 0, layer)
	if setting.dim < 1:
		p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
		grad = QLinearGradient(0, 0, whole if horizontal else 0, 0 if horizontal else whole)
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
	if linear:
		out = _fromLinear(out)
	if setting.saturate != 1 or setting.aberration:
		_finish(out, setting, a, b, length, pad, horizontal, reverse)
	return out


def _finish(image: QImage, setting: ProgressiveBlur, a: float, b: float, length: int, pad: int, horizontal: bool, reverse: bool):
	"""What glass does to what it shows, in place and growing along the ramp: saturate colour and pull red and blue apart (chromatic aberration)."""
	import numpy as np
	w, h = image.width(), image.height()
	view = np.frombuffer(image.bits(), np.uint8, count=image.sizeInBytes()).reshape(h, image.bytesPerLine())[:, :w * 4].reshape(h, w, 4)
	px = view.astype(np.float32)
	n = w if horizontal else h
	pos = (np.arange(n, dtype=np.float32) + .5) / n
	t = np.clip((pos - a) / max(b - a, 1e-6), 0, 1)
	if reverse:
		t = 1 - t
	across = (lambda v: v[None, :]) if horizontal else (lambda v: v[:, None])
	T = np.broadcast_to(across(t), (h, w))
	cols = np.broadcast_to(np.arange(w, dtype=np.float32)[None, :], (h, w))
	rows = np.broadcast_to(np.arange(h, dtype=np.float32)[:, None], (h, w))

	def shifted(img, dx):
		"""``img`` sampled `dx` pixels to the side (linear), edges clamped."""
		x = np.clip(cols + dx, 0, w - 1)
		x0 = np.floor(x).astype(np.int32)
		x1 = np.minimum(x0 + 1, w - 1)
		f = (x - x0)[..., None]
		y = rows.astype(np.int32)
		return img[y, x0] * (1 - f) + img[y, x1] * f

	rgb, alpha = px[..., :3], px[..., 3:4]  # BGRA premultiplied
	if setting.saturate != 1:
		k = (1 + (setting.saturate - 1) * T)[..., None]
		grey = rgb @ np.array([.0722, .7152, .2126], np.float32)
		rgb = grey[..., None] + (rgb - grey[..., None]) * k
	if setting.aberration:
		d = setting.aberration * length * T
		blue = shifted(rgb[..., 0:1].repeat(3, axis=2), -d)[..., 0]
		red = shifted(rgb[..., 2:3].repeat(3, axis=2), d)[..., 0]
		rgb = np.stack([blue, rgb[..., 1], red], axis=-1)
	view[..., :3] = np.clip(rgb, 0, alpha).astype(np.uint8)
	view[..., 3] = np.clip(alpha[..., 0], 0, 255).astype(np.uint8)


def _ease(u: float) -> float:
	"""Smoothstep: the blur creeps in and eases out, with no visible start or end."""
	return u * u * (3 - 2 * u)


def _tent(k: int, n: int, a: float, b: float, reverse: bool) -> list[tuple[float, float]]:
	"""Gradient stops (position 0..1 along the picture, weight 0..1) for level ``k`` of ``n``.

	Level k is the one wanted where the eased ramp is at k/(n-1); its weight falls off linearly a level either side, so the
	weights always add to 1. The sharp level holds before the ramp and the last holds after it."""
	steps = 6 * (n - 1)
	stops = [(0.0, 0.0)]
	for i in range(steps + 1):
		u = i / steps
		x = a + (b - a) * u
		v = _ease(1 - u if reverse else u) * (n - 1)
		weight = max(0.0, 1 - abs(v - k))
		stops.append((x, weight))
	stops.append((1.0, 0.0))
	first, last = (0, n - 1) if not reverse else (n - 1, 0)
	if k == first:
		stops[0] = (0.0, 1.0)
	if k == last:
		stops[-1] = (1.0, 1.0)
	return sorted(stops, key=lambda t: t[0])


PROGRESSIVE_ASYNC = os.environ.get('LEVITY_BLUR_ASYNC', '1') != '0'   # a changed source is blurred off the GUI thread (0: on it, as before)


class _Landed(QObject):
	"""Carries a finished blur from the worker thread to the GUI thread (a queued signal, as the object lives on the GUI thread)."""
	ready = Signal(object)


_WORKER: ThreadPoolExecutor | None = None


def _worker() -> ThreadPoolExecutor:
	global _WORKER
	if _WORKER is None:
		_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix='progressive-blur')
	return _WORKER


class ProgressiveBlurEffect(QGraphicsEffect):
	"""The effect. Draws the source blurred as ``setting`` says; the result is kept until the source or the scale changes."""

	def __init__(self, setting: ProgressiveBlur, owner=None, parent=None):
		super().__init__(parent)
		self._owner = owner
		self._setting = setting
		self._cache: QImage | None = None
		self._key = None
		self._offset = QPoint()
		# The source changed (a value on the graph ticked) but the scale and the setting did not: the last picture stays up while the
		# new one is blurred on a worker thread, so the GUI thread is not held for the blend (800 ms on lev's 2014 Mac). A change of
		# scale or setting is blurred at once: the old picture would be the wrong size.
		self._stale = False
		self._pending = False
		self._generation = 0
		self._sourceVersion = 0
		self._spare: dict = {}   # key -> (picture, offset): the other scale a screenshot draws at (see `draw`)
		self._landed = _Landed()
		self._landed.ready.connect(self._land)

	def setting(self) -> ProgressiveBlur:
		return self._setting

	def setSetting(self, setting: ProgressiveBlur):
		if setting != self._setting:
			self._setting = setting
			self._cache = None
			self.updateBoundingRect()
			self.update()

	def _margin(self) -> float:
		"""Logical pixels the blur may spill past the item on every side."""
		owner = self._owner
		if owner is None:
			return 0.0
		r = owner.rect()
		length = r.width() if self._setting.edge in ('left', 'right') else r.height()
		spill = self._setting.radius * length * 1.5 + self._setting.aberration * length
		return max(0.0, spill)

	def boundingRectFor(self, rect):
		m = self._margin()
		return rect.adjusted(-m, -m, m, m)

	def sourceChanged(self, flags):
		self._sourceVersion += 1
		self._spare.clear()
		if self._cache is not None and PROGRESSIVE_ASYNC:
			self._stale = True   # `draw` makes the new picture off the GUI thread and keeps this one up meanwhile
		else:
			self._cache = None
		super().sourceChanged(flags)

	def _repaint(self) -> None:
		"""Ask for a repaint of the strip without invalidating the source: `QGraphicsEffect.update()` (and an item's) tells the effect that its
		source changed, which, after every landed blur, made the next blur, for ever (47 blurs a second on an idle board). The scene's own
		`update(rect)` repaints the region and leaves the items' caches alone."""
		owner = self._owner
		scene = owner.scene() if owner is not None else None
		if scene is None:
			return
		m = self._margin()
		scene.update(owner.sceneBoundingRect().adjusted(-m, -m, m, m))

	def _land(self, result) -> None:
		generation, image, offset, key, version = result
		self._pending = False
		if generation != self._generation or key != self._key:
			self._repaint()
			return
		if image is not None:
			self._cache, self._offset = image, offset
		self._stale = version != self._sourceVersion   # the source moved on while it was blurred: draw makes ONE more, of the newest source (never a queue of old ones)
		self._repaint()

	def draw(self, painter: QPainter):
		if not self.sourceIsPixmap() and self.sourceBoundingRect().isEmpty():
			return
		transform = painter.worldTransform()
		setting = self._placed()
		# Where the item itself lands on the device. The source picture can be far larger (a graph's scrolling proxy
		# holds days beyond the clip), so the blur is laid out over, and only drawn in, the item's own rect.
		margin = self._margin()
		box = transform.mapRect(self._owner.rect().adjusted(-margin, -margin, margin, margin)).toAlignedRect() if self._owner is not None else None
		# not the translation: the picture is kept relative to where the item lands, so painting the item again at another place (a
		# scene.render of a region, a different block of the Quick board) reuses it instead of blurring the whole strip again
		key = (round(transform.m11(), 4), round(transform.m22(), 4), round(transform.m12(), 4), round(transform.m21(), 4), setting)
		here = QPoint(round(transform.dx()), round(transform.dy()))
		if self._cache is not None and self._key != key and not self._stale and not self._pending:
			# Painted at another scale than the picture on hand: a screenshot of the board at scale 1 while the board is at 2 (or the reverse).
			# Each scale keeps its own picture, so alternating between them does not blur the whole strip again every time (it was 800 ms).
			self._spare[self._key] = (self._cache, self._offset)
			if len(self._spare) > 3:
				self._spare.pop(next(iter(self._spare)))
			if key in self._spare:
				self._cache, self._offset = self._spare.pop(key)
				self._key = key
		if self._cache is not None and self._key == key and self._stale and self._pending:
			pass   # a newer picture is being made: this one stays up
		elif self._cache is None or self._key != key or self._stale:
			asynchronous = self._cache is not None and self._key == key and self._stale
			pixmap, offset = self._grab()
			if pixmap.isNull():
				return
			image = pixmap.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
			pad = 0
			if box is not None:
				# Cut the picture to the item plus its margin (the source of a scrolling graph is far wider), and where the
				# source stops short of the margin, add empty room, so the blur has space to spread into.
				canvas = QImage(box.size(), QImage.Format_ARGB32_Premultiplied)
				canvas.fill(Qt.transparent)
				cp = QPainter(canvas)
				cp.drawImage(offset - box.topLeft(), image)
				cp.end()
				image, offset = canvas, box.topLeft()
				pad = int(round(transform.m11() * margin)) if setting.edge in ('left', 'right') else int(round(transform.m22() * margin))
			if asynchronous:
				self._generation += 1
				self._pending = True
				generation, landed, shift, version = self._generation, self._landed, offset - here, self._sourceVersion
				def job():
					try:
						landed.ready.emit((generation, _gpu(image, setting, pad) or blend(image, setting, pad), shift, key, version))
					except Exception:   # noqa: BLE001 - a failed blur keeps the old picture; the next change tries again
						landed.ready.emit((generation, None, shift, key, version))
				_worker().submit(job)
			else:
				self._cache = _gpu(image, setting, pad) or blend(image, setting, pad)
				self._offset = offset - here
				self._key = key
				self._stale = False
		painter.save()
		painter.setWorldTransform(QTransform())
		painter.drawImage(self._offset + here, self._cache)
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
		pixmap = self.sourcePixmap(Qt.DeviceCoordinates, offset, QGraphicsEffect.NoPad)  # the item and its children, as clipped
		return pixmap, offset
