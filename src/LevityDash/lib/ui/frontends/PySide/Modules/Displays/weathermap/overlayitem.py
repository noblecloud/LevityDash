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

__all__ = ['OverlayPart', 'rampColor', 'pixelsPerMeter']

log = LevityPluginLog.getChild('MapOverlays')

_FAST_MS = 250      #: while a point is still in its flash, or a tracked thing is moving
_SLOW_MS = 4000     #: only fading: a change of alpha a person can see takes longer than this
_STEPS = 24         #: alpha is drawn in this many steps, so a point repaints only when a step changes


def pixelsPerMeter(lat: float, zoom: float) -> float:
	"""Screen pixels in one metre at a latitude, for a Viewport of this zoom (256 px tiles)."""
	return 256.0*2.0**zoom/(40075016.686*max(0.05, math.cos(math.radians(lat))))


def _parse(token: str) -> Optional[QColor]:
	color = QColor(token)
	return color if color.isValid() else None


def _themeColor(token: str) -> QColor:
	token = token.lstrip('$')
	try:
		return QColor(theme.active().color(token).QColor)
	except Exception:  # noqa: BLE001 - an unknown token must not stop the map; fall back to the accent
		return QColor(theme.active().color('accent').QColor)


def rampColor(spec: str, phase: float) -> QColor:
	"""The colour of a point `phase` (0 new .. 1 end of life) of the way through its life."""
	stops = overlays.RAMPS.get(spec)
	if stops is None:
		return _parse(spec) or _themeColor(spec)
	phase = max(0.0, min(1.0, phase))*(len(stops) - 1)
	i = min(len(stops) - 2, int(phase))
	t = phase - i
	a, b = QColor(stops[i]), QColor(stops[i + 1])
	return QColor.fromRgbF(a.redF() + (b.redF() - a.redF())*t, a.greenF() + (b.greenF() - a.greenF())*t, a.blueF() + (b.blueF() - a.blueF())*t)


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
		self.layers = layers
		self._sources = []
		for layer in layers:
			source = overlays.makeSource(layer.source)
			if source is None and layer.source not in self._warned:
				self._warned.add(layer.source)
				log.warning(f'map overlay: no source called {layer.source!r} is wired yet, so it draws nothing')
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

	def release(self):
		self._timer.stop()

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
		exposed = option.exposedRect if option is not None else self._rect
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
		strength = round(layer.strength(point, now)*_STEPS)/_STEPS
		flash = round(layer.flashing(point, now)*8)/8
		color = rampColor(layer.color, layer.phase(point, now))
		base = self._base(layer, vp)
		alpha = 255*strength
		if point.id is not None and (trail := layer.tracks.get(str(point.id))):
			self._paintTrack(painter, layer, point, trail, vp, now, color, base)
		if point.radius:   # how roughly it is placed: a soft disc and a thin ring
			rpx = max(base*1.5, point.radius*pixelsPerMeter(point.lat, vp.zoom))
			soft = QRadialGradient(QPointF(x, y), rpx)
			c0, c1 = QColor(color), QColor(color)
			c0.setAlpha(int(alpha*0.22))
			c1.setAlpha(0)
			soft.setColorAt(0.0, c0)
			soft.setColorAt(1.0, c1)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(QBrush(soft))
			painter.drawEllipse(QPointF(x, y), rpx, rpx)
			ring = QColor(color)
			ring.setAlpha(int(alpha*0.55))
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.setPen(QPen(ring, max(1.0, base*0.18)))
			painter.drawEllipse(QPointF(x, y), rpx, rpx)
		shape = layer.shape
		if shape == 'dot':
			if flash > 0:   # the pop: a halo that shrinks as the flash ends
				halo = QColor(255, 255, 255)
				halo.setAlpha(int(200*flash))
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(halo)
				radius = base*(1.0 + 2.2*flash)
				painter.drawEllipse(QPointF(x, y), radius, radius)
			fill = QColor(color)
			fill.setAlpha(int(alpha))
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(fill)
			painter.drawEllipse(QPointF(x, y), base*(1.0 + 0.6*flash), base*(1.0 + 0.6*flash))
		elif shape == 'ring':
			age = layer.age(point, now)
			grow = 1.0 + min(2.5, age/max(layer.flash, 1.0)*1.2)
			edge = QColor(color)
			edge.setAlpha(int(alpha))
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.setPen(QPen(edge, max(1.4, base*0.28)))
			painter.drawEllipse(QPointF(x, y), base*grow*1.6, base*grow*1.6)
		elif shape == 'blob':
			if not point.radius:
				rpx = base*3.0
				soft = QRadialGradient(QPointF(x, y), rpx)
				c0, c1 = QColor(color), QColor(color)
				c0.setAlpha(int(alpha*0.7))
				c1.setAlpha(0)
				soft.setColorAt(0.0, c0)
				soft.setColorAt(1.0, c1)
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(QBrush(soft))
				painter.drawEllipse(QPointF(x, y), rpx, rpx)
		elif shape in ('arrow', 'ship'):
			fill = QColor(color)
			fill.setAlpha(int(alpha))
			edge = QColor(theme.active().color('background').QColor)
			edge.setAlpha(int(alpha*0.8))
			painter.save()
			painter.translate(x, y)
			painter.rotate(point.heading or 0.0)
			length = base*(2.3 if shape == 'ship' else 2.0)
			hull = QPolygonF([QPointF(0, -length), QPointF(length*0.5, length*0.8), QPointF(0, length*0.45), QPointF(-length*0.5, length*0.8)])
			painter.setPen(QPen(edge, max(1.0, base*0.2)))
			painter.setBrush(fill)
			painter.drawPolygon(hull)
			painter.restore()
		if layer.label and point.label and strength > 0.25:
			text = theme.active().color('text').QColor
			text = QColor(text)
			text.setAlpha(int(alpha*0.9))
			font = QFont(painter.font())
			font.setPixelSize(int(max(9, base*1.5)))
			painter.setFont(font)
			painter.setPen(text)
			painter.drawText(QPointF(x + base*1.8, y + base*0.5), point.label)

	def _paintTrack(self, painter: QPainter, layer: Layer, point: Point, trail, vp, now: float, color: QColor, base: float):
		points = [(*vp.project(lat, lon), t) for lat, lon, t in trail]
		x, y = vp.project(point.lat, point.lon)
		points.append((x, y, point.time))
		for (x0, y0, t0), (x1, y1, _) in zip(points, points[1:]):
			share = max(0.0, 1.0 - (now - t0)/layer.track)
			if share <= 0:
				continue
			line = QColor(color)
			line.setAlpha(int(150*share))
			painter.setPen(QPen(line, max(1.0, base*0.28), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
			painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
