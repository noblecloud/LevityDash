"""The Qt side of a map's overlays: one child item that holds the layers, polls their sources and paints the points.

It is a child of the map, not part of the map's own `paint()`, so a moving ship or a new strike repaints only that
child's small rectangles; the base map and the radar stay in the map's cached picture and are only blitted. With
nothing to show (no overlays, or no points) it does not tick at all.
"""
from __future__ import annotations

import math
import time
from typing import Callable, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import overlays
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.overlays import Layer, Point
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.pinpaint import _STEPS, paintPoint, pixelsPerMeter, rampColor

__all__ = ['OverlayPart']

log = LevityPluginLog.getChild('MapOverlays')

_FAST_MS = 250      #: while a point is still in its flash, or a tracked thing is moving
_SLOW_MS = 4000     #: only fading: a change of alpha a person can see takes longer than this


class OverlayPart(QGraphicsItem):
	"""The overlays of one map. `host` is the map item; it supplies the viewport and the size."""

	quickLayer = True   # the Quick board shows this as a picture of its own, so a strike does not capture the whole card again

	def __init__(self, host: QGraphicsItem, clock: Callable[[], float] = time.time):
		super().__init__(host)
		self.host = host
		self.clock = clock
		self.layers: list[Layer] = []
		self._sources: list = []
		self._warned: set = set()
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setAcceptHoverEvents(False)
		self.setZValue(2)
		self._rect = QRectF(host.rect())
		self._timer = QTimer(singleShot=True)
		self._timer.timeout.connect(self.tick)

	# -- setup --------------------------------------------------------------------------------

	def setLayers(self, layers: list[Layer]):
		self._releaseSources()
		self.layers = layers
		self._sources = []
		for layer in layers:
			try:
				source = overlays.makeSource(layer.source)
			except Exception as error:  # noqa: BLE001 - a bad source name must not take the board down
				source = None
				log.warning(f'map overlay: source {layer.source!r} could not be opened: {error!r}')
			if source is None and layer.source not in self._warned:
				self._warned.add(layer.source)
				log.warning(f'map overlay: no source named {layer.source!r}, so it draws nothing')
			if hasattr(source, 'watch'):
				source.watch(self._arrived)
			self._sources.append(source)
		self.refresh()

	def refresh(self):
		"""The map moved, resized or changed: follow it and repaint everything."""
		rect = QRectF(self.host.rect())
		if rect != self._rect:
			self.prepareGeometryChange()
			self._rect = rect
		vp = self.host._viewport()
		if vp is not None:
			span = 111.0*max(1e-3, self._latSpan(vp))
			for source in self._sources:
				if hasattr(source, 'aim'):
					source.aim(vp.lat, vp.lon, span)
		for layer in self.layers:
			for point in layer.points.values():
				point.drawn = None
		self.update()
		self._schedule(0)

	@staticmethod
	def _latSpan(vp) -> float:
		top = vp.unproject(vp.width/2, 0)[0]
		bottom = vp.unproject(vp.width/2, vp.height)[0]
		return abs(top - bottom)

	def _releaseSources(self):
		for source in self._sources:
			if hasattr(source, 'release'):
				source.release()

	def _arrived(self):
		"""A plugin published or took back points: look now, not at the next tick."""
		if not self._timer.isActive() or self._timer.remainingTime() > _FAST_MS:
			self._timer.start(0)

	def release(self):
		self._timer.stop()
		self._releaseSources()

	def boundingRect(self) -> QRectF:
		return self._rect

	# -- time ---------------------------------------------------------------------------------

	def _schedule(self, ms: Optional[int] = None):
		if not self.layers:
			self._timer.stop()
			return
		if ms is None:
			now = self.clock()
			fast = any(layer.busy(now) or layer.track > 0 and layer.points for layer in self.layers)
			ms = _FAST_MS if fast else _SLOW_MS
		self._timer.start(ms)

	def tick(self):
		"""Poll the sources, drop what has lived out its life and repaint only the points that look different."""
		now = self.clock()
		vp = self.host._viewport()
		if vp is None:
			self._schedule()
			return
		dirty: Optional[QRectF] = None
		for layer, source in zip(self.layers, self._sources):
			if source is not None:
				try:
					layer.add(source.poll(now), now)
				except Exception as error:  # noqa: BLE001 - a bad source must not take the board down
					if (layer.source, repr(error)) not in self._warned:
						self._warned.add((layer.source, repr(error)))
						log.warning(f'map overlay {layer.source!r} failed: {error!r}')
			if source is not None and hasattr(source, 'takeGone') and layer.drop(source.takeGone()):
				dirty = self._merge(dirty, QRectF(self._rect))
			if layer.expire(now):
				dirty = self._merge(dirty, QRectF(self._rect))   # something went: repaint (rare, and cheap: only dots)
			for point in layer.points.values():
				rect = self._pointRect(layer, point, vp, now)
				signature = self._signature(layer, point, vp, now)
				if point.drawn is None or point.drawn[0] != signature:
					dirty = self._merge(dirty, rect)
					if point.drawn is not None:
						dirty = self._merge(dirty, point.drawn[1])
					point.drawn = (signature, rect)
		if dirty is not None:
			self.update(dirty.intersected(self._rect))
		self._schedule()

	@staticmethod
	def _merge(a: Optional[QRectF], b: QRectF) -> QRectF:
		return b if a is None else a.united(b)

	def _signature(self, layer: Layer, point: Point, vp, now: float) -> tuple:
		x, y = vp.project(point.lat, point.lon)
		return round(x), round(y), round(layer.strength(point, now)*_STEPS), round(layer.flashing(point, now)*8), len(layer.tracks.get(str(point.id), ())) if point.id is not None else 0

	def _pointRect(self, layer: Layer, point: Point, vp, now: float) -> QRectF:
		x, y = vp.project(point.lat, point.lon)
		reach = self._base(layer, vp)*(3.2 + 2.0*layer.size) + 6
		if point.radius:
			reach = max(reach, point.radius*pixelsPerMeter(point.lat, vp.zoom) + 4)
		rect = QRectF(x - reach, y - reach, reach*2, reach*2)
		if layer.label and point.label:
			rect.adjust(0, 0, 160, 0)
		trail = layer.tracks.get(str(point.id)) if point.id is not None else None
		if trail:
			for lat, lon, _ in trail:
				tx, ty = vp.project(lat, lon)
				rect = rect.united(QRectF(tx - 2, ty - 2, 4, 4))
		return rect

	@staticmethod
	def _base(layer: Layer, vp) -> float:
		return max(3.0, min(vp.width, vp.height)*0.012)*layer.size

	# -- painting -----------------------------------------------------------------------------

	def paint(self, painter: QPainter, option, widget=None):
		if not self.layers:
			return
		vp = self.host._viewport()
		if vp is None:
			return
		now = self.clock()
		if getattr(self, '_quickSkip', False) and not getattr(self, '_quickDrawing', False):
			return   # hosted by the Quick board: it paints this as a picture of its own, not inside the map's
		exposed = option.exposedRect if option is not None else QRectF()
		if exposed.isEmpty():
			exposed = self._rect   # a picture of the whole item (the Quick board) gives no exposed rectangle
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		try:
			for layer in self.layers:
				for point in sorted(layer.points.values(), key=lambda p: -layer.age(p, now)):   # newest on top
					rect = point.drawn[1] if point.drawn else self._pointRect(layer, point, vp, now)
					if not rect.intersects(exposed):
						continue
					self._paintPoint(painter, layer, point, vp, now)
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if getattr(self, '_paintError', None) != repr(error):
				self._paintError = repr(error)
				log.exception(f'map overlay failed to paint: {error!r}')

	def _paintPoint(self, painter: QPainter, layer: Layer, point: Point, vp, now: float):
		x, y = vp.project(point.lat, point.lon)
		if not (-40 <= x <= vp.width + 40 and -40 <= y <= vp.height + 40):
			return
		radius = point.radius*pixelsPerMeter(point.lat, vp.zoom) if point.radius else 0.0
		trail = ()
		if point.id is not None and (steps := layer.tracks.get(str(point.id))):
			trail = [(*vp.project(lat, lon), t) for lat, lon, t in steps]
		paintPoint(painter, layer, point, now, x, y, self._base(layer, vp), radius, trail)
