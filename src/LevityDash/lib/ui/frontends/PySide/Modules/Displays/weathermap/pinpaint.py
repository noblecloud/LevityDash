"""Drawing one point of an overlay: a dot, ring, blob, arrow or ship at item pixels, with its life (flash, fade, ramp)
and a track behind it. Knows nothing of maps or viewports, so a picture with pins can use the same drawing: give it
the pixel place of each point.

The same renderer also draws the shared pin kinds: `value` puts the reading in a bubble beside the dot (a hollow dot
when the key has no reading, never a zero) and `alert` rings the dot; `pointBox` says how much room a point takes and
`paintLeader` the hairline from a nudged pin back to its true place.
"""
from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPen, QPolygonF, QRadialGradient

from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import overlays
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.overlays import Layer, Point

__all__ = ['paintPoint', 'paintTrack', 'paintLeader', 'pointBox', 'rampColor', 'pixelsPerMeter']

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


def _kind(layer: Layer, point: Point) -> str:
	kind = str(point.kind or layer.kind or 'dot').strip().lower()
	return kind if kind in overlays.KINDS else 'dot'


def _text(point: Point) -> Optional[str]:
	if point.text is not None:
		return point.text or None
	return overlays.formatValue(point.value)


def _clamp01(value: float) -> float:
	return 0.0 if value < 0 else 1.0 if value > 1 else value


def _ease(t: float) -> float:
	return t*t*(3.0 - 2.0*t)


def _withAlpha(colour: QColor, factor: float) -> QColor:
	c = QColor(colour)
	c.setAlphaF(_clamp01(factor*c.alphaF()))
	return c


def _bubbleFont(base: float) -> QFont:
	font = QFont(theme.active().font('body'))
	font.setPixelSize(int(max(9.0, round(base*1.15))))
	font.setWeight(QFont.Weight.DemiBold)
	return font


def _labelFont(layer: Layer, base: float) -> QFont:
	font = QFont(theme.active().font('body'))
	font.setPixelSize(int(max(8.0, round(base*max(0.8, layer.label_size)))))
	return font


def _bubbleLayout(text: str, font: QFont, base: float, x: float, y: float, bounds: Optional[QRectF] = None,
                  kind: str = 'value'):
	metrics = QFontMetricsF(font)
	pad_x = max(3.0, base*0.6)
	pad_y = max(1.5, base*0.32)
	width = metrics.horizontalAdvance(text) + 2*pad_x
	height = metrics.height() + 2*pad_y
	gap = base*(2.35 if kind == 'alert' else 1.6)
	left = x + gap
	if bounds is not None and left + width > bounds.right() - 2:
		left = x - gap - width
	top = y - height/2
	if bounds is not None:
		left = max(bounds.left() + 2, min(left, bounds.right() - 2 - width))
		top = max(bounds.top() + 2, min(top, bounds.bottom() - 2 - height))
	return QRectF(left, top, width, height), metrics, pad_x, pad_y


def _labelLayout(point: Point, layer: Layer, base: float, x: float, y: float, bubble: bool, bounds: Optional[QRectF] = None):
	font = _labelFont(layer, base)
	metrics = QFontMetricsF(font)
	text = str(point.label)
	if bounds is not None:
		text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(10.0, bounds.width() - 8))
	width = metrics.horizontalAdvance(text)
	height = metrics.height()
	if bubble:
		left = x - width/2
		top = y + base*2.1
	else:
		left = x + base*1.8
		top = y - height/2
	if bounds is not None:
		left = max(bounds.left() + 2, min(left, bounds.right() - 2 - width))
		top = max(bounds.top() + 2, min(top, bounds.bottom() - 2 - height))
	return QRectF(left, top, width, height), font, metrics, text


def _drawLabel(painter: QPainter, point: Point, layer: Layer, x: float, y: float, base: float, alpha: float,
               bounds: Optional[QRectF] = None, bubble: bool = False):
	if not (layer.label and point.label and alpha > 0.25):
		return
	text_colour = theme.active().color('text').QColor
	if bounds is None and not bubble:
		text_colour = QColor(text_colour)
		text_colour.setAlpha(int(alpha*0.9))
		font = QFont(painter.font())
		font.setPixelSize(int(max(9, base*layer.label_size)))
		painter.setFont(font)
		painter.setPen(text_colour)
		painter.drawText(QPointF(x + base*1.8, y + base*0.5), point.label)
		return
	rect, font, metrics, text = _labelLayout(point, layer, base, x, y, bubble, bounds)
	pad = max(1.5, base*0.24)
	back = theme.active().color('background').QColor
	back.setAlpha(int(min(255, 175*alpha)))
	painter.save()
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(QBrush(back))
	painter.drawRoundedRect(rect.adjusted(-pad, -pad*0.35, pad, pad*0.35), max(2.0, base*0.3), max(2.0, base*0.3))
	ink = QColor(text_colour)
	ink.setAlpha(int(min(255, 240*alpha)))
	painter.setFont(font)
	painter.setPen(ink)
	painter.drawText(QPointF(rect.left(), rect.top() + metrics.ascent()), text)
	painter.restore()


def _drawBubbleText(painter: QPainter, point: Point, rect: QRectF, font: QFont, metrics: QFontMetricsF,
                    pad_x: float, pad_y: float, text: str, alpha: float):
	ink = theme.active().color('text').QColor
	ink.setAlpha(int(min(255, 245*alpha)))
	painter.setFont(font)
	left = rect.left() + pad_x
	baseline = rect.top() + pad_y + metrics.ascent()
	phase = _clamp01(float(point.text_phase))
	old = point.prev_text
	if not old or old == text or phase >= 1.0:
		painter.setPen(ink)
		painter.drawText(QPointF(left, baseline), text)
		return
	style = str(point.text_style or 'fade').lower()
	if style not in ('fade', 'slide', 'pop', 'flash', 'tint'):
		style = 'fade'
	end = _ease(phase)
	direction = 1 if (point.text_direction or 1) >= 0 else -1

	def draw(value: str, colour: QColor, dx: float = 0.0, dy: float = 0.0, scale: Optional[float] = None):
		painter.save()
		painter.setPen(colour)
		if scale is not None:
			centre = rect.center()
			painter.translate(centre + QPointF(dx, dy))
			painter.scale(scale, scale)
			painter.translate(-centre)
		else:
			painter.translate(dx, dy)
		painter.drawText(QPointF(left, baseline), value)
		painter.restore()

	painter.save()
	painter.setClipRect(rect.adjusted(-2, -2, 2, 2))
	if style == 'slide':
		travel = rect.height()*0.55
		draw(old, _withAlpha(ink, 1.0 - phase), 0, -direction*travel*end)
		draw(text, _withAlpha(ink, phase), 0, direction*travel*(1.0 - end))
	elif style == 'pop':
		draw(old, _withAlpha(ink, max(0.0, 1.0 - 2.0*phase)))
		draw(text, _withAlpha(ink, phase), scale=0.8 + 0.2*end)
	elif style in ('flash', 'tint'):
		draw(text, ink)
		if style == 'tint':
			token = 'good' if direction > 0 else 'bad'
			try:
				accent = QColor(theme.active().color(token).QColor)
			except Exception:  # noqa: BLE001
				accent = QColor(theme.active().color('accent').QColor)
		else:
			accent = QColor(theme.active().color('accent').QColor)
		accent = _withAlpha(accent, max(0.0, 1.0 - phase)*0.85)
		painter.setPen(accent)
		painter.drawText(QPointF(left, baseline), text)
	else:
		draw(old, _withAlpha(ink, 1.0 - phase))
		draw(text, _withAlpha(ink, phase))
	painter.restore()


def _drawBubble(painter: QPainter, point: Point, x: float, y: float, base: float, color: QColor, alpha: float,
                text: str, bounds: Optional[QRectF] = None, kind: str = 'value'):
	font = _bubbleFont(base)
	rect, metrics, pad_x, pad_y = _bubbleLayout(text, font, base, x, y, bounds, kind)
	back = theme.active().color('background').QColor
	back.setAlpha(int(min(255, 215*alpha)))
	edge = QColor(color)
	edge.setAlpha(int(min(255, 150*alpha)))
	painter.save()
	painter.setPen(QPen(edge, max(1.0, base*0.18)))
	painter.setBrush(QBrush(back))
	painter.drawRoundedRect(rect, rect.height()/2, rect.height()/2)
	_drawBubbleText(painter, point, rect, font, metrics, pad_x, pad_y, text, alpha)
	painter.restore()


def pointBox(layer: Layer, point: Point, x: float, y: float, base: float, bounds: Optional[QRectF] = None) -> QRectF:
	"""The rectangle a point's drawing takes at `(x, y)` in pixels: dot, alert ring, value bubble and label."""
	kind = _kind(layer, point)
	reach = base*2.3 if kind == 'alert' else base*1.2
	box = QRectF(x - reach, y - reach, reach*2, reach*2)
	text = _text(point) if kind in ('value', 'alert') else None
	bubble = bool(text)
	if bubble:
		font = _bubbleFont(base)
		rect, _, _, _ = _bubbleLayout(text, font, base, x, y, bounds, kind)
		box = box.united(rect)
	if layer.label and point.label:
		rect, _, _, _ = _labelLayout(point, layer, base, x, y, bubble, bounds)
		box = box.united(rect.adjusted(-2, -2, 2, 2))
	return box


def paintLeader(painter: QPainter, x0: float, y0: float, x1: float, y1: float, color: QColor, width: float = 1.0):
	"""A hairline from a nudged pin back to its true place."""
	line = QColor(color)
	painter.save()
	painter.setPen(QPen(line, max(1.0, float(width)), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
	painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
	painter.restore()


def paintPoint(painter: QPainter, layer: Layer, point: Point, now: float, x: float, y: float, base: float, radiusPx: float = 0.0, trail=(), *, bounds: Optional[QRectF] = None):
	"""Draw one point at item pixels `(x, y)`. `base` is the size of a dot in pixels; `radiusPx` is the point's `radius` in
	pixels (0 for none); `trail` is the path behind it as `(x, y, time)` in pixels, oldest first. Knows nothing of maps.
	`bounds`, when given, keeps a value bubble and label inside the card."""
	strength = round(layer.strength(point, now)*_STEPS)/_STEPS
	flash = round(layer.flashing(point, now)*8)/8
	color = rampColor(point.color or layer.color, layer.phase(point, now))
	alpha = 255*strength
	kind = _kind(layer, point)
	text = _text(point) if kind in ('value', 'alert') else None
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
	hollow = kind == 'value' and not text
	shape = layer.shape
	if hollow:   # no reading: a hollow dot, never a zero
		edge = QColor(color)
		edge.setAlpha(int(alpha))
		back = theme.active().color('background').QColor
		back.setAlpha(int(alpha*0.8))
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.setPen(QPen(back, max(2.8, base*0.68)))
		painter.drawEllipse(QPointF(x, y), base, base)
		painter.setPen(QPen(edge, max(1.4, base*0.28)))
		painter.drawEllipse(QPointF(x, y), base, base)
	elif shape == 'dot':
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
	if kind == 'alert':   # an alert pin is ringed, so the shape says "look" as well as the colour
		ring = QColor(color)
		ring.setAlpha(int(alpha*0.9))
		back = theme.active().color('background').QColor
		back.setAlpha(int(alpha*0.55))
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.setPen(QPen(back, max(2.4, base*0.5)))
		painter.drawEllipse(QPointF(x, y), base*2.05, base*2.05)
		painter.setPen(QPen(ring, max(1.6, base*0.32)))
		painter.drawEllipse(QPointF(x, y), base*2.05, base*2.05)
	bubble = False
	if kind in ('value', 'alert') and text:
		bubble = True
		_drawBubble(painter, point, x, y, base, color, strength, text, bounds, kind)
	_drawLabel(painter, point, layer, x, y, base, strength, bounds, bubble)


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
