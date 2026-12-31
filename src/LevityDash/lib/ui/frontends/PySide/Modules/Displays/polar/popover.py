"""The radar, larger, in a popover over the whole dashboard.

Clicking a radar away from any aircraft opens this: the same disc, the same blips and the same colours, drawn into
the largest square the scene allows over a dimmed backdrop. Another click on a blip names it, a click anywhere else
closes it. It draws nothing itself: the panel it belongs to paints, so the two can never disagree about a plane.
"""
from typing import TYPE_CHECKING, Any, Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import radar

if TYPE_CHECKING:  # pragma: no cover - typing only
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.item import Polar

__all__ = ['RadarPopover']

#: How much of the scene the popover leaves as a margin, as a fraction of its shorter side.
MARGIN = 0.06


class RadarPopover(QGraphicsItem):
	"""A bigger radar over the scene. Click a blip for its details, or anywhere else to close it."""

	def __init__(self, source):
		"""``source`` is the Polar panel: it paints the disc, and this only frames it."""
		super().__init__()
		self._source = source
		self.setZValue(10_000)
		self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
		sceneOf = getattr(source, 'scene', None)
		scene: Any = sceneOf() if callable(sceneOf) else None
		if scene is not None and not scene.sceneRect().isEmpty():
			base = QRectF(scene.sceneRect())
		else:
			base = QRectF(source.rect())
		self._base = base
		self.setPos(base.topLeft())
		# It covers the whole scene, so every repaint anywhere under it used to run the radar's paint again: from a
		# cached picture it is a blit. With a sweep, the sweep and the blips are layers of their own (`RadarPart`).
		from LevityDash.lib.ui.frontends.PySide.utils import cacheItem
		cacheItem(self)
		self._radarParts: tuple = ()
		# Beams under it would keep repainting a dashboard nobody can see: they wait until it closes.
		from LevityDash.lib.ui.frontends.PySide.Modules.beam.pulse_driver import PulseDriver
		PulseDriver.shared().hold(self)
		self._holding = True
		if getattr(source, '_sweep', False):
			from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.item import makeRadarParts
			self._radarParts = makeRadarParts(self, source, self.radarArea)

	def boundingRect(self) -> QRectF:
		return QRectF(0, 0, self._base.width(), self._base.height())

	def radarArea(self) -> QRectF:
		"""The square the disc is drawn in: the largest that fits with a margin, centred."""
		rect = self.boundingRect()
		side = max(40.0, min(rect.width(), rect.height()) * (1 - MARGIN * 2))
		return QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side)

	def paint(self, painter: QPainter, option, widget=None) -> None:
		rect = self.boundingRect()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QColor(0, 0, 0, 205))
		painter.drawRect(rect)
		if self._radarParts:
			self._source.drawRadarInto(painter, self.radarArea(), 'under')
		else:
			self._source.drawRadarInto(painter, self.radarArea())

	def update(self, *args) -> None:
		super().update(*args)
		for part in self._radarParts:
			part.refresh()

	def mousePressEvent(self, mouseEvent) -> None:
		if mouseEvent.button() != Qt.MouseButton.LeftButton:
			mouseEvent.ignore()
			return
		area = self.radarArea()
		hit = radar.hitBlip(area, self._source.radarBlips(), self._source.radarTop(), mouseEvent.pos(),
			facing=self._source.radarFacing())
		if hit is None:
			self.close()
		else:
			self._source.selectRadarSlot(hit.slot)
			self.update()
		mouseEvent.accept()

	def close(self) -> None:
		"""Take the popover out of the scene; the panel drops its reference to it."""
		if getattr(self, '_holding', False):
			self._holding = False
			from LevityDash.lib.ui.frontends.PySide.Modules.beam.pulse_driver import PulseDriver
			PulseDriver.shared().release(self)
		scene = self.scene()
		if scene is not None:
			# The popover can be closed from an itemChange while a paint pass is walking the
			# scene (a panel deleted mid-repaint). dispose() removes it now and holds the last
			# reference until the next event-loop turn, so the wrapper cannot die under Qt.
			from LevityDash.lib.ui.frontends.PySide import itemLifetime
			itemLifetime.dispose(self)
		if getattr(self._source, '_overlay', None) is self:
			self._source._overlay = None
