"""The aurora haze under a graph line: a child of the plot that paints still curtains inside its fill, at night.

Kept apart from the plot's own picture: the plot is baked into a pixmap, and this item draws one cached picture of
the curtains clipped to the fill. The picture is made again only when the fill changes size or the colours have
shifted (every 20 minutes through the night). By day the item is hidden and makes nothing.
"""
from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.ui import aurora

__all__ = ('AuroraHaze',)

TEXELS_HIGH = 96
MAX_TEXELS_WIDE = 4096
SHIFT_MINUTES = 20
#: How much of the plain fill's grey wash is taken back where the curtains show, so the colours stand on dark.
UNDERLAY = 0.55


def nightClock(now: Optional[float] = None) -> tuple[int, float]:
	"""(night, phase): a number that changes once a night (at noon) and how far through it we are, 0..1, in steps."""
	local = time.localtime(now)
	hours = local.tm_hour + local.tm_min / 60
	night = local.tm_year * 400 + local.tm_yday - (1 if hours < 12 else 0)
	since = (hours - 18) % 24
	step = SHIFT_MINUTES / 60
	return night, min(1.0, (since // step) * step / 12)


class AuroraHaze(QGraphicsItem):
	"""Paints inside ``path`` (the plot's fill, in logical pixels of the plot's picture); ``scale`` is the picture's device ratio."""

	def __init__(self, parent: QGraphicsItem, spec: aurora.AuroraSpec):
		super().__init__(parent)
		self.spec = spec
		self._path = QPainterPath()
		self._box = QRectF()
		self._scale = 1.0
		self._level = 0.0
		self._elevation: Optional[float] = None
		self._image: Optional[QImage] = None
		self._bytes = None
		self._made = None
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setZValue(1)
		self.setVisible(False)

	def boundingRect(self) -> QRectF:
		s = self._scale
		return QRectF(self._box.x() * s, self._box.y() * s, self._box.width() * s, self._box.height() * s)

	def setSpec(self, spec: aurora.AuroraSpec):
		self.spec = spec
		self._made = None
		self.setElevation(self._elevation)

	def setFill(self, path: QPainterPath, scale: float):
		"""A new fill shape (after every render of the plot)."""
		self.prepareGeometryChange()
		self._path = QPainterPath(path)
		self._box = path.boundingRect()
		self._scale = scale
		self.update()

	def setElevation(self, elevation: Optional[float]):
		self._elevation = elevation
		self._level = aurora.level(self.spec, elevation)
		show = self._level > 0.005
		if show != self.isVisible():
			self.setVisible(show)
		self.update()

	def stop(self):
		self._image = self._bytes = None

	def _picture(self) -> Optional[QImage]:
		box = self._box
		if box.height() <= 0:
			return None
		wide = max(8, min(MAX_TEXELS_WIDE, int(round(TEXELS_HIGH * box.width() / box.height() / 8)) * 8))
		key = (wide, *nightClock(), self.spec.colors)
		if key != self._made:
			data = aurora.curtains(wide, TEXELS_HIGH, night=key[1], phase=key[2], colors=self.spec.colors)
			self._bytes = data.tobytes()
			self._image = QImage(self._bytes, wide, TEXELS_HIGH, wide * 4, QImage.Format.Format_ARGB32_Premultiplied)
			self._made = key
		return self._image

	def paint(self, painter: QPainter, option, widget=None):
		if self._level <= 0.005 or self._box.isEmpty() or (image := self._picture()) is None:
			return
		painter.save()
		painter.scale(self._scale, self._scale)
		painter.setClipPath(self._path)
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.setOpacity(self._level * UNDERLAY)
		painter.fillRect(self._box, QColor(0, 0, 0))
		painter.setOpacity(min(1.0, self._level))
		painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
		painter.drawImage(self._box, image, QRectF(image.rect()))
		painter.restore()
