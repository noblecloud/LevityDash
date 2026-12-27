"""Draws a well through its glass lens (`sunken.lens`): a graphics effect on the well's item.

Qt keeps the picture of the item and all in it, and remakes it only when something in it changes, so a lens over a still
well costs one blit. The picture is bent in the window's own pixels (`lib/ui/lens.py`); on a turned board the lens is
worked out flat and then mapped with the same transform as the item.
"""
from __future__ import annotations

import logging
import math
from dataclasses import replace

import numpy as np
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QTransform
from PySide6.QtWidgets import QGraphicsEffect

from LevityDash.lib.ui import lens as lenses

__all__ = ['LensEffect']

log = logging.getLogger('LevityDash.lens')

#: The reflections on a dark glaze, as a share of those on a pale one.
NIGHT_SHINE = 0.6


class LensEffect(QGraphicsEffect):
	def __init__(self, panel, parent=None):
		super().__init__(parent)
		self._panel = panel
		self._kept: tuple = None      # (key, picture)
		self._map: tuple = None       # (key, LensMap)
		self.renders = 0              # how often the picture was bent, for tests and timing

	def _look(self) -> 'tuple | None':
		"""(rect in the item, radius, lens, board unit, lamp, squircle) of the lens to draw, or None for none."""
		border = getattr(self._panel, '_border', None)
		if border is None or not border.isVisible() or not border._sunken() or (lens := border._sunkenStyle.lens) is None or lens.enabled is False:
			return None
		path = border.path().boundingRect()
		if path.isEmpty():
			return None
		fill = getattr(border, '_fill', None)
		dark = fill is not None and fill.QColor.lightnessF() < 0.5
		if dark:
			lens = replace(lens, shine=lens.shine * NIGHT_SHINE)
		return (border.mapRectToParent(path), border.radius_px(path), lens, border._boardUnit(), border._lampKey(), border.corners != 'round',
		        shadeOf(border), dark)

	def draw(self, painter: QPainter):
		if (look := self._look()) is None:
			self._kept = None
			self.drawSource(painter)
			return
		offset = QPoint()
		source = self.sourcePixmap(Qt.CoordinateSystem.DeviceCoordinates, offset)
		if source.isNull():
			return
		transform = painter.worldTransform()
		key = (source.cacheKey(), offset.x(), offset.y(), *_elements(transform), *look)
		if self._kept is None or self._kept[0] != key:
			try:
				picture = self._bend(source, offset, transform, *look)
			except Exception:  # noqa: BLE001 - the well is drawn without its glass
				log.exception('A lens could not be drawn')
				self.drawSource(painter)
				return
			self._kept = key, picture
		painter.save()
		painter.setWorldTransform(QTransform())
		painter.drawImage(offset, self._kept[1])
		painter.restore()

	def _bend(self, source, offset: QPoint, transform: QTransform, rect, radius, lens, unit, lamp, squircle, shade, dark) -> QImage:
		ratio = source.devicePixelRatio()
		picture = source.toImage()
		if picture.format() != QImage.Format.Format_ARGB32_Premultiplied:
			picture = picture.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
		picture.setDevicePixelRatio(ratio)
		origin = np.array((offset.x() * ratio, offset.y() * ratio))
		flat = transform.isAffine() and abs(transform.m12()) < 1e-9 and abs(transform.m21()) < 1e-9 and transform.m11() > 0 and transform.m22() > 0
		if flat:
			box = transform.mapRect(rect)
			x0, y0 = round(box.left() * ratio - origin[0]), round(box.top() * ratio - origin[1])
			w, h = round(box.width() * ratio), round(box.height() * ratio)
			scale = transform.m11() * ratio
			lensMap = self._mapFor(w, h, radius * scale, lens, unit, scale, lamp, squircle, shade, dark)
		else:
			corners = [transform.map(p) for p in (rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft())]
			box = transform.mapRect(rect)
			x0, y0 = math.floor(box.left() * ratio - origin[0]), math.floor(box.top() * ratio - origin[1])
			w = math.ceil(box.right() * ratio - origin[0]) - x0
			h = math.ceil(box.bottom() * ratio - origin[1]) - y0
			edge = lambda a, b: math.hypot(a.x() - b.x(), a.y() - b.y())
			scale = ratio * max((edge(corners[0], corners[1]) + edge(corners[3], corners[2])) / 2 / rect.width(),
			                    (edge(corners[0], corners[3]) + edge(corners[1], corners[2])) / 2 / rect.height())
			key = ('turned', w, h, x0 + origin[0], y0 + origin[1], ratio, *_elements(transform), rect, radius, lens, unit, lamp, squircle, shade, dark)
			if self._map is None or self._map[0] != key:
				flatMap = lenses.lensMap(round(rect.width() * scale), round(rect.height() * scale), radius * scale, lens, unit, scale, lamp, squircle, shade, dark)
				# picture pixel -> device -> item -> the flat map's pixel
				toDevice = np.array(((1 / ratio, 0, (x0 + origin[0]) / ratio), (0, 1 / ratio, (y0 + origin[1]) / ratio), (0, 0, 1)))
				toItem = np.linalg.inv(_matrix(transform))
				toMap = np.array(((scale, 0, -rect.left() * scale), (0, scale, -rect.top() * scale), (0, 0, 1)))
				self._map = key, flatMap.warped(toMap @ toItem @ toDevice, w, h)
			lensMap = self._map[1]
		W, H = picture.width(), picture.height()
		pixels = np.ndarray((H, picture.bytesPerLine() // 4, 4), np.uint8, picture.bits())
		# the part of the well the picture holds (all of it, unless the window cut it off)
		left, top, right, bottom = max(0, x0), max(0, y0), min(W, x0 + lensMap.width), min(H, y0 + lensMap.height)
		if right <= left or bottom <= top:
			return picture
		inside = (slice(top - y0, bottom - y0), slice(left - x0, right - x0))
		if (bottom - top, right - left) == (lensMap.height, lensMap.width):
			pixels[top:bottom, left:right] = lenses.refract(pixels[top:bottom, left:right], lensMap, bgr=True)
		else:
			whole = np.zeros((lensMap.height, lensMap.width, 4), np.uint8)
			whole[inside] = pixels[top:bottom, left:right]
			pixels[top:bottom, left:right] = lenses.refract(whole, lensMap, bgr=True)[inside]
		self.renders += 1
		return picture

	def _mapFor(self, w, h, radius, lens, unit, scale, lamp, squircle, shade, dark) -> 'lenses.LensMap':
		"""The map for this size; a well that only changed height or width is cut from the one before."""
		params = (round(radius, 2), lens, round(unit, 5), round(scale, 5), tuple(lamp), squircle, shade, dark)
		if self._map is not None and self._map[0] == params:
			last = self._map[1]
			if (last.width, last.height) == (w, h):
				return last
			if lens.shape == 'pane' and w <= last.width and h <= last.height:
				return last.sliced(h, w)
		made = lenses.lensMap(w, h, radius, lens, unit, scale, lamp, squircle, shade, dark)
		self._map = params, made
		return made


def shadeOf(border) -> tuple:
	"""The RGB (0 to 1) of the well's shade, for the glass's dark lines."""
	colour = border._themeColour(border._sunkenStyle.shade)
	return colour.redF(), colour.greenF(), colour.blueF()


def _elements(t: QTransform) -> tuple:
	return tuple(round(v, 6) for v in (t.m11(), t.m12(), t.m13(), t.m21(), t.m22(), t.m23(), t.m31(), t.m32(), t.m33()))


def _matrix(t: QTransform) -> np.ndarray:
	"""The transform as a matrix on column vectors."""
	return np.array(((t.m11(), t.m21(), t.m31()), (t.m12(), t.m22(), t.m32()), (t.m13(), t.m23(), t.m33())), np.float64)
