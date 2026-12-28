"""Drawing one point of an overlay: a dot, ring, blob, arrow or ship at item pixels, with its life (flash, fade, ramp)
and a track behind it. Knows nothing of maps or viewports, so a picture with pins can use the same drawing: give it
the pixel place of each point."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF, QRadialGradient

from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import overlays
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.overlays import Layer, Point

__all__ = ['paintPoint', 'paintTrack', 'rampColor', 'pixelsPerMeter']

_STEPS = 24         #: alpha is drawn in this many steps, so a point repaints only when a step changes


def _lightBackground() -> bool:
	try:
		c = theme.active().color('background').QColor
		return (0.2126*c.red() + 0.7152*c.green() + 0.0722*c.blue())/255.0 > 0.5
	except Exception:  # noqa: BLE001
		return False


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
	if isinstance(stops[0], tuple):   # positioned stops
		phase = max(0.0, min(1.0, phase))
		for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
			if phase <= p1:
				t = (phase - p0)/max(1e-9, p1 - p0)
				a, b = QColor(c0), QColor(c1)
				return QColor.fromRgbF(a.redF() + (b.redF() - a.redF())*t, a.greenF() + (b.greenF() - a.greenF())*t, a.blueF() + (b.blueF() - a.blueF())*t)
		return QColor(stops[-1][1])
	phase = max(0.0, min(1.0, phase))*(len(stops) - 1)
	i = min(len(stops) - 2, int(phase))
	t = phase - i
	a, b = QColor(stops[i]), QColor(stops[i + 1])
	return QColor.fromRgbF(a.redF() + (b.redF() - a.redF())*t, a.greenF() + (b.greenF() - a.greenF())*t, a.blueF() + (b.blueF() - a.blueF())*t)


def paintPoint(painter: QPainter, layer: Layer, point: Point, now: float, x: float, y: float, base: float, radiusPx: float = 0.0, trail=()):
	"""Draw one point at item pixels `(x, y)`. `base` is the size of a dot in pixels; `radiusPx` is the point's `radius` in
pixels (0 for none); `trail` is the path behind it as `(x, y, time)` in pixels, oldest first. Knows nothing of maps."""
	strength = round(layer.strength(point, now)*_STEPS)/_STEPS
	flash = round(layer.flashing(point, now)*8)/8
	color = rampColor(layer.color, layer.phase(point, now))
	alpha = 255*strength
	if trail:
		paintTrack(painter, layer, point, trail, x, y, now, color, base)
	if point.radius and layer.shape != 'ring':   # how roughly it is placed: a soft disc and a thin ring
		rpx = max(base*1.5, radiusPx)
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
	elif shape == 'spark':   # a small bright core in a soft glow; glows add up where strikes pile on each other
		core = base*0.55
		rpx = base*(2.2 + 2.0*flash)
		glow = QRadialGradient(QPointF(x, y), rpx)
		g0, g1 = QColor(color), QColor(color)
		fresh = max(0.0, 1.0 - layer.phase(point, now)*5.0)**2   # only young strikes glow: brightness means new, not many
		g0.setAlpha(int(alpha*0.3*fresh))
		g1.setAlpha(0)
		glow.setColorAt(0.0, g0)
		glow.setColorAt(1.0, g1)
		painter.setPen(Qt.PenStyle.NoPen)
		light = _lightBackground()
		painter.save()
		if not light:   # on dark, glows add up; on light, adding would only whiten the map, so they lay over it
			painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
		painter.setBrush(QBrush(glow))
		painter.drawEllipse(QPointF(x, y), rpx, rpx)
		painter.restore()
		fill = QColor(color)
		fill.setAlpha(int(min(255, alpha*1.1)))
		painter.setBrush(fill)
		if light:   # a thin dark edge keeps yellow readable on a pale map
			edge = QColor(60, 20, 10)
			edge.setAlpha(int(alpha*0.45))
			painter.setPen(QPen(edge, max(0.8, base*0.12)))
		painter.drawEllipse(QPointF(x, y), core*(1.0 + 0.8*flash), core*(1.0 + 0.8*flash))
	elif shape == 'ring':
		edge = QColor(color)
		edge.setAlpha(int(alpha))
		painter.setBrush(Qt.BrushStyle.NoBrush)
		if radiusPx > 0:   # a distance without a direction: the thing is somewhere on this circle
			painter.setPen(QPen(edge, max(1.6, base*(0.3 + 0.5*flash))))
			painter.drawEllipse(QPointF(x, y), radiusPx, radiusPx)
		else:
			age = layer.age(point, now)
			grow = 1.0 + min(2.5, age/max(layer.flash, 1.0)*1.2)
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

def paintTrack(painter: QPainter, layer: Layer, point: Point, trail, x: float, y: float, now: float, color: QColor, base: float):
	points = list(trail) + [(x, y, point.time)]
	for (x0, y0, t0), (x1, y1, _) in zip(points, points[1:]):
		share = max(0.0, 1.0 - (now - t0)/layer.track)
		if share <= 0:
			continue
		line = QColor(color)
		line.setAlpha(int(150*share))
		painter.setPen(QPen(line, max(1.0, base*0.28), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
