"""Painting for the polar plots: a wind rose, a wind trail and a clock face.

Every function paints into the square the plot owns and returns nothing. The data arrives as
plain numbers and the colours as a `Look`, so none of this reads a plugin, a theme or a
dashboard; `item.py` does that and hands the results over. Angles are degrees clockwise from the
top (see `geometry`); Qt's own arcs run anticlockwise from three o'clock, which is why `_qtAngle`
exists and nothing else converts.

Type is sized from the plot's radius (`labels`), never in pixels, so one card reads the same in a
Studio preview and on a display across the room.
"""
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QRadialGradient

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.geometry import (
	RoseData, bezierThrough, carouselMarks, clockAngle, compassName, niceStep, polarPoint, timeOfDay,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.labels import (
	boldCompassLabels, boldPlotRadius, compassLabels, compassRadius, labelSizes, ringLabelAngle, ringLabelRadius,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import runs

__all__ = [
	'Look', 'ROSE_FORMS', 'drawCarousel', 'drawClock', 'drawRose', 'drawRoseDial', 'drawRosePetals', 'drawRoseSpokes',
	'drawTrail', 'plotCircle', 'rampColor', 'roseSpread',
]


@dataclass
class Look:
	"""The colours and type of one plot. Built from the theme at paint time, so a theme change follows."""
	text: QColor
	muted: QColor
	faint: QColor
	rule: QColor
	accent: QColor
	display: str = 'Roboto'
	mono: str = 'Roboto Mono'
	ramp: Sequence[QColor] = field(default_factory=tuple)
	background: Optional[QColor] = None

	def ground(self, alpha: float = 1.0) -> QColor:
		"""The colour things are knocked out against: the dashboard's ground, or black when a caller gave none."""
		return _alpha(self.background if self.background is not None else QColor(0, 0, 0), alpha)


def _qtAngle(degrees: float) -> float:
	"""Qt's arc angle for an angle clockwise from the top."""
	return 90.0 - degrees


def _alpha(color: QColor, alpha: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, alpha * color.alphaF())))
	return out


def _blend(a: QColor, b: QColor, t: float) -> QColor:
	"""``t`` of the way from ``a`` to ``b`` in sRGB, opaque: a grid that follows the theme but reads."""
	t = max(0.0, min(1.0, t))
	return QColor.fromRgbF(
		a.redF() + (b.redF() - a.redF()) * t,
		a.greenF() + (b.greenF() - a.greenF()) * t,
		a.blueF() + (b.blueF() - a.blueF()) * t,
	)


def _font(family: str, pixels: float, bold: bool = False) -> QFont:
	font = QFont(family)
	font.setPixelSize(max(1, round(pixels)))
	font.setBold(bold)
	return font


def rampColor(colors: Sequence[QColor], t: float) -> QColor:
	"""A colour ``t`` (0 to 1) of the way along ``colors``, mixed in sRGB."""
	if not colors:
		return QColor('#ffffff')
	if len(colors) == 1:
		return QColor(colors[0])
	t = max(0.0, min(1.0, t)) * (len(colors) - 1)
	i = min(int(t), len(colors) - 2)
	f = t - i
	a, b = colors[i], colors[i + 1]
	return QColor.fromRgbF(
		a.redF() + (b.redF() - a.redF()) * f,
		a.greenF() + (b.greenF() - a.greenF()) * f,
		a.blueF() + (b.blueF() - a.blueF()) * f,
		a.alphaF() + (b.alphaF() - a.alphaF()) * f,
	)


def plotCircle(rect: QRectF, pad: float) -> tuple[float, float, float]:
	"""Centre and radius of the largest circle that fits in ``rect`` with ``pad`` pixels to spare."""
	return rect.center().x(), rect.center().y(), max(1.0, min(rect.width(), rect.height()) / 2 - pad)


def _text(painter: QPainter, text: str, x: float, y: float, color: QColor, font: QFont, align: str = 'center') -> QRectF:
	"""Draw ``text`` with its horizontal centre (or left or right edge) at x and its vertical centre at y."""
	painter.setFont(font)
	painter.setPen(color)
	metrics = QFontMetricsF(font)
	width = metrics.horizontalAdvance(text)
	height = metrics.height()
	left = x - width / 2 if align == 'center' else (x if align == 'left' else x - width)
	box = QRectF(left, y - height / 2, width, height)
	painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
	return box


def _sector(cx: float, cy: float, inner: float, outer: float, start: float, span: float) -> QPainterPath:
	"""An annular sector from ``start`` degrees (clockwise from the top) for ``span`` degrees."""
	path = QPainterPath()
	outerRect = QRectF(cx - outer, cy - outer, 2 * outer, 2 * outer)
	path.arcMoveTo(outerRect, _qtAngle(start))
	path.arcTo(outerRect, _qtAngle(start), -span)
	if inner > 0.01:
		innerRect = QRectF(cx - inner, cy - inner, 2 * inner, 2 * inner)
		path.arcTo(innerRect, _qtAngle(start + span), span)
	else:
		path.lineTo(cx, cy)
	path.closeSubpath()
	return path


def _haloText(painter: QPainter, text: str, x: float, y: float, color: QColor, font: QFont, align: str = 'center') -> None:
	"""Text with a dark outline, for labels that sit on top of data."""
	metrics = QFontMetricsF(font)
	width = metrics.horizontalAdvance(text)
	left = x - width / 2 if align == 'center' else (x if align == 'left' else x - width)
	path = QPainterPath()
	path.addText(left, y + (metrics.ascent() - metrics.descent()) / 2, font, text)
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.setPen(QPen(QColor(0, 0, 0, 240), font.pixelSize() * 0.32, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
	painter.drawPath(path)
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(color)
	painter.drawPath(path)


def _rings(
	painter: QPainter, look: Look, cx: float, cy: float, outer: float,
	values: Sequence[float], toRadius: Callable[[float], float],
) -> None:
	"""Concentric rings at ``values``: visible from a few steps back, never a hairline."""
	painter.setPen(QPen(_blend(look.rule, look.muted, 0.35), max(1.5, outer * 0.006)))
	painter.setBrush(Qt.BrushStyle.NoBrush)
	for value in values:
		radius = toRadius(value)
		painter.drawEllipse(QPointF(cx, cy), radius, radius)


def _rim(painter: QPainter, look: Look, cx: float, cy: float, radius: float, accent: bool = False) -> None:
	"""The edge of the plot, so the plot has a shape instead of fading into the card."""
	colour = look.accent if accent else _blend(look.rule, look.muted, 0.45)
	painter.setPen(QPen(colour, max(1.5, radius * 0.007)))
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.drawEllipse(QPointF(cx, cy), radius, radius)


def _ringLabels(
	painter: QPainter, look: Look, cx: float, cy: float, radius: float,
	values: Sequence[float], toRadius: Callable[[float], float],
	label: Callable[[float], str], size: float, degrees: float,
) -> None:
	"""The ring values on one spoke, bold with a halo, written last so a petal or a line never covers one."""
	font = _font(look.mono, size, bold=True)
	for value in values:
		x, y = polarPoint(cx, cy, ringLabelRadius(radius, toRadius(value), size), degrees)
		_haloText(painter, label(value), x, y, look.text, font)


def _spokes(painter: QPainter, look: Look, cx: float, cy: float, inner: float, outer: float, count: int) -> None:
	painter.setPen(QPen(_alpha(_blend(look.rule, look.muted, 0.2), 0.9), max(1.0, outer * 0.004)))
	for i in range(count):
		a = polarPoint(cx, cy, inner, i * 360 / count)
		b = polarPoint(cx, cy, outer, i * 360 / count)
		painter.drawLine(QPointF(*a), QPointF(*b))


def _compass(painter: QPainter, look: Look, cx: float, cy: float, radius: float, points: int, facing: float = 0.0) -> None:
	"""Compass letters round the rim: all bright, the cardinals larger and bolder so the two axes read first."""
	for mark in compassLabels(cx, cy, radius, points, facing):
		_text(painter, mark.text, mark.x, mark.y, look.text, _font(look.display, mark.size, bold=True))


def _centreReadout(
	painter: QPainter, look: Look, cx: float, cy: float, hub: float,
	value: Optional[float], unit: str, bearing: Optional[float], sizes,
) -> None:
	"""A calm well in the middle: the current value and the bearing it comes from, with the ground knocked out.

	The value and its unit share one line, sized from the radius, so the number a room reads is a number with
	its unit and not a number with a caption. The bearing sits under it, small enough to stay second.
	"""
	if value is None and bearing is None:
		return
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(look.ground(0.92))
	painter.drawEllipse(QPointF(cx, cy), hub, hub)
	if value is None:
		# Nothing but a bearing: the readout is the direction itself.
		assert bearing is not None
		line = f'{round(bearing % 360):d}° {compassName(bearing, 16)}'
		_text(painter, line, cx, cy, look.text, _font(look.display, sizes.direction, bold=True))
		return
	number = _format(value)
	if len(number) > 3:
		number = f'{value:.0f}'
	suffix = _suffix(unit).strip()
	valueFont = _font(look.mono, sizes.value, bold=True)
	unitFont = _font(look.display, sizes.direction)
	gap = sizes.direction * 0.35 if suffix else 0.0
	numberWidth = QFontMetricsF(valueFont).horizontalAdvance(number)
	total = numberWidth + gap + (QFontMetricsF(unitFont).horizontalAdvance(suffix) if suffix else 0.0)
	top = cy - (sizes.direction * 0.55 if bearing is not None else 0.0)
	left = cx - total / 2
	_text(painter, number, left, top, look.text, valueFont, 'left')
	if suffix:
		# The unit rides the number's lower half, so the pair reads as one reading.
		_text(painter, suffix, left + numberWidth + gap, top + sizes.value * 0.24, look.muted, unitFont, 'left')
	if bearing is not None:
		_text(
			painter, f'{round(bearing % 360):d}° {compassName(bearing, 16)}',
			cx, top + sizes.value * 0.78, look.muted, _font(look.display, sizes.direction * 0.9),
		)


def _legend(
	painter: QPainter, look: Look, left: float, top: float, labels: Sequence[str], colors: Sequence[QColor],
	title: str, fontPx: float,
) -> None:
	font = _font(look.mono, fontPx)
	if title:
		_text(painter, title, left, top, look.muted, _font(look.display, fontPx), 'left')
	row = fontPx * 1.55
	for i, (text, color) in enumerate(zip(labels, colors)):
		y = top + row * (i + 1.2)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(color)
		painter.drawRoundedRect(QRectF(left, y - fontPx * 0.45, fontPx * 1.1, fontPx * 0.9), fontPx * 0.2, fontPx * 0.2)
		_text(painter, text, left + fontPx * 1.6, y, look.text, font, 'left')


def _format(value: float) -> str:
	return f'{value:.0f}' if abs(value - round(value)) < 0.05 else f'{value:.1f}'


def _suffix(unit: str) -> str:
	return {'f': '°', 'c': '°', 'º': '°', '%': '%'}.get(unit, f' {unit}' if unit else '')


def _quietSpoke(points: Sequence[tuple[float, float]], cx: float, cy: float, radius: float, spokes: int) -> float:
	"""The gap between two spokes with the fewest of ``points`` near it, for the ring values to live in.

	A clock's line can run anywhere; its ring values cannot. The default is the top-right gap (where the
	rose and trail always put theirs), and a gap only wins when it is measurably quieter, so a plain day
	keeps the familiar angle. The caller passes the high and low labels rather than the line itself: a
	closed contour has a point near every spoke, and it is the writing that the ring values must miss.
	"""
	step = 360.0 / max(1, spokes)
	default = step / 2
	if not points:
		return default
	best = None
	for i in range(spokes):
		degrees = default + i * step
		probes = [polarPoint(cx, cy, radius * f, degrees) for f in (0.45, 0.65, 0.85, 1.0)]
		clearance = min((math.hypot(px - x, py - y) for px, py in probes for x, y in points), default=radius)
		key = (-round(clearance / max(radius, 1.0) * 24), abs(((degrees - default + 180) % 360) - 180))
		if best is None or key < best[0]:
			best = (key, degrees)
	return best[1] if best is not None else default


def _plot(rect: QRectF) -> tuple[float, float, float]:
	"""Centre and radius of a plot that leaves room for the compass letters just outside the rim."""
	pad = min(rect.width(), rect.height()) * 0.14
	return plotCircle(rect, pad)


# Wind rose ---------------------------------------------------------------------------------


ROSE_FORMS = ('spokes', 'petals', 'dial', 'classic')


def _roseMeans(rose: RoseData) -> list[Optional[float]]:
	"""Each sector's average speed as a position among the speed bins (0 = the first bin, 3.5 = halfway between the
	fourth and fifth), or None where nothing was counted. Colours are read off the bins at that position."""
	out = []
	for row in rose.share:
		total = sum(row)
		out.append(sum(i * share for i, share in enumerate(row)) / total if total > 0 else None)
	return out


def _binColor(binColors: Sequence[QColor], position: float) -> QColor:
	if not binColors:
		return QColor('#ffffff')
	return rampColor(binColors, position / max(1, len(binColors) - 1))


def _boldCompass(painter: QPainter, look: Look, cx: float, cy: float, radius: float, facing: float) -> None:
	"""N, E, S and W, large and bold with a dark halo so they hold up over a sky."""
	for mark in boldCompassLabels(cx, cy, radius, facing):
		font = _font(look.display, mark.size, bold=True)
		metrics = QFontMetricsF(font)
		path = QPainterPath()
		path.addText(mark.x - metrics.horizontalAdvance(mark.text) / 2, mark.y + metrics.capHeight() / 2, font, mark.text)
		# A soft, thin edge of the ground colour: enough to lift the letter off a cloud, not a black sticker.
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.setPen(QPen(look.ground(0.45), mark.size * 0.14, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
		painter.drawPath(path)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(look.text)
		painter.drawPath(path)


def _boldRim(painter: QPainter, look: Look, cx: float, cy: float, radius: float, alpha: float = 0.38) -> None:
	painter.setPen(QPen(_alpha(look.text, alpha), max(1.5, radius * 0.02)))
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.drawEllipse(QPointF(cx, cy), radius, radius)


def _roseTop(rose: RoseData, ringMax: Optional[float]) -> float:
	"""The share, 0 to 1, a spoke or petal as long as the rim stands for."""
	if ringMax:
		return max(1e-6, ringMax / 100.0)
	return max(1e-6, rose.peak * 1.1)


def _hubReadout(
	painter: QPainter, look: Look, cx: float, cy: float, hub: float, value: Optional[float], bearing: Optional[float],
) -> None:
	"""The speed now in a dark well, and the point of the compass it comes from under it."""
	if value is None and bearing is None:
		return
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(look.ground(0.72))
	painter.drawEllipse(QPointF(cx, cy), hub, hub)
	if value is None:
		_text(painter, compassName(bearing, 16), cx, cy, look.text, _font(look.display, hub * 0.8, bold=True))
		return
	number = _format(value) if value < 10 else f'{value:.0f}'
	size = min(hub * 1.05, hub * 2.2 / max(1, len(number)))
	_text(painter, number, cx, cy - (hub * 0.20 if bearing is not None else 0.0), look.text, _font(look.mono, size, bold=True))
	if bearing is not None:
		_text(painter, compassName(bearing, 16), cx, cy + hub * 0.56, look.muted, _font(look.display, hub * 0.36, bold=True))


def drawRoseSpokes(
	painter: QPainter, look: Look, rect: QRectF, rose: RoseData, binColors: Sequence[QColor], ringMax: Optional[float],
	current: Optional[float], currentSpeed: Optional[float], facing: float = 0.0,
) -> None:
	"""One thick, round-ended spoke for each sector: how long it is says how often the wind came from there,
	the colour says how hard it blew on average. Only N, E, S and W are written, large; the speed now sits in the hub."""
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	cx, cy = rect.center().x(), rect.center().y()
	R = boldPlotRadius(rect.width(), rect.height())
	hub = R * 0.32
	_boldRim(painter, look, cx, cy, R, 0.28)
	top = _roseTop(rose, ringMax)
	width = min(R * 2.7 / max(rose.sectors, 1), R * 0.2)
	means = _roseMeans(rose)
	for sector, (total, mean) in enumerate(zip(rose.sectorTotals, means)):
		if total <= 0 or mean is None:
			continue
		reach = hub + (R - hub) * min(1.0, total / top)
		tip = max(hub, reach - width / 2)
		angle = (rose.sectorAngle(sector) - facing) % 360.0
		painter.setPen(QPen(_binColor(binColors, mean), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		painter.drawLine(QPointF(*polarPoint(cx, cy, hub, angle)), QPointF(*polarPoint(cx, cy, tip, angle)))
	_hubReadout(painter, look, cx, cy, hub, currentSpeed, current)
	if current is not None:
		_roundPointer(painter, look, cx, cy, R, (current - facing) % 360.0, colour=_binColor(binColors, _speedPosition(rose, currentSpeed)))
	_boldCompass(painter, look, cx, cy, R, facing)


def _roundPointer(painter: QPainter, look: Look, cx: float, cy: float, R: float, turn: float, colour: QColor) -> None:
	"""The bearing the wind comes from: a small triangle straddling the rim, tip towards the plot, its corners rounded
	by a stroke of its own colour so it matches the spokes' round ends. Filled in the speed's colour with a light edge."""
	edge = R * 0.035
	tip = polarPoint(cx, cy, R * 0.90 + edge, turn)
	left = polarPoint(cx, cy, R * 1.10 - edge, turn - 6.5)
	right = polarPoint(cx, cy, R * 1.10 - edge, turn + 6.5)
	path = QPainterPath(QPointF(*tip))
	path.lineTo(QPointF(*left))
	path.lineTo(QPointF(*right))
	path.closeSubpath()
	painter.setPen(QPen(look.ground(0.5), edge * 2 + max(1.0, R * 0.03), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.drawPath(path)
	painter.setPen(QPen(look.text, edge * 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
	painter.setBrush(look.text)
	painter.drawPath(path)


def drawRosePetals(
	painter: QPainter, look: Look, rect: QRectF, rose: RoseData, binColors: Sequence[QColor], ringMax: Optional[float],
	current: Optional[float], facing: float = 0.0, style: str = 'plain',
) -> None:
	"""The calm petal rose: speed-banded petals with no outlines and no hub, two faint rings, bold N/E/S/W and a
	white pointer on the rim at the bearing the wind is coming from."""
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	cx, cy = rect.center().x(), rect.center().y()
	R = boldPlotRadius(rect.width(), rect.height())
	hub = R * 0.10
	top = _roseTop(rose, ringMax)
	ringPen = QPen(_alpha(look.text, 0.22), max(1.5, R * 0.018))
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.setPen(ringPen)
	painter.drawEllipse(QPointF(cx, cy), R * 0.5, R * 0.5)
	_boldRim(painter, look, cx, cy, R, 0.38)
	painter.setPen(ringPen)
	for k in range(4):
		painter.drawLine(QPointF(*polarPoint(cx, cy, hub, k * 90.0)), QPointF(*polarPoint(cx, cy, R, k * 90.0)))
	span = 360 / rose.sectors * 0.84
	vivid = style == 'vivid'
	for sector, row in enumerate(rose.share):
		start = rose.sectorAngle(sector) - facing - span / 2
		cumulative = 0.0
		for bin, share in enumerate(row):
			if share <= 0:
				continue
			inner = hub + (R - hub) * min(1.0, cumulative / top)
			cumulative += share
			outer = hub + (R - hub) * min(1.0, cumulative / top)
			path = _sector(cx, cy, inner, max(inner, outer), start, span)
			colour = binColors[min(bin, len(binColors) - 1)]
			if vivid:
				painter.setPen(QPen(_alpha(colour, 0.14), R * 0.05, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
				painter.setBrush(Qt.BrushStyle.NoBrush)
				painter.drawPath(path)
			painter.setPen(QPen(look.ground(0.45), max(0.8, R * 0.01)))
			painter.setBrush(colour)
			painter.drawPath(path)
	if current is not None:
		turn = (current - facing) % 360.0
		arrow = QPainterPath(QPointF(*polarPoint(cx, cy, R * 0.93, turn)))
		arrow.lineTo(QPointF(*polarPoint(cx, cy, R * 1.14, turn - 5.5)))
		arrow.lineTo(QPointF(*polarPoint(cx, cy, R * 1.14, turn + 5.5)))
		arrow.closeSubpath()
		painter.setPen(QPen(look.ground(0.8), max(1.0, R * 0.02), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
		painter.setBrush(look.text)
		painter.drawPath(arrow)
	_boldCompass(painter, look, cx, cy, R, facing)


def roseSpread(rose: RoseData, current: Optional[float], floor: float = 12.0, ceiling: float = 70.0) -> float:
	"""Half the width, in degrees, of the wedge the dial draws behind its arrow: how far the wind has wandered from
	the bearing it blows from now (the share-weighted spread of the sectors within a quarter turn of it)."""
	if current is None:
		return floor
	weight = total = 0.0
	for sector, share in enumerate(rose.sectorTotals):
		off = (rose.sectorAngle(sector) - current + 180.0) % 360.0 - 180.0
		if abs(off) <= 90.0:
			weight += share
			total += share * off * off
	return max(floor, min(ceiling, math.sqrt(total / weight) if weight > 0 else floor))


def drawRoseDial(
	painter: QPainter, look: Look, rect: QRectF, rose: RoseData, binColors: Sequence[QColor],
	current: Optional[float], currentSpeed: Optional[float], facing: float = 0.0,
) -> None:
	"""A compass ring with one big arrow at the bearing the wind comes from, in the colour of its speed, over a soft
	wedge that shows how far the direction has wandered. Plain and readable at a glance; no history of speeds."""
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	cx, cy = rect.center().x(), rect.center().y()
	R = boldPlotRadius(rect.width(), rect.height())
	speedColour = _binColor(binColors, _speedPosition(rose, currentSpeed))
	if current is not None:
		turn = (current - facing) % 360.0
		half = roseSpread(rose, current)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(_alpha(speedColour, 0.42))
		painter.drawPath(_sector(cx, cy, 0, R * 0.94, turn - half, half * 2))
	_boldRim(painter, look, cx, cy, R, 0.8)
	for k in range(8):
		big = k % 2 == 0
		painter.setPen(QPen(_alpha(look.text, 0.9 if big else 0.5), R * (0.07 if big else 0.045), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		a = k * 45.0 - facing
		painter.drawLine(QPointF(*polarPoint(cx, cy, R * (0.80 if big else 0.87), a)), QPointF(*polarPoint(cx, cy, R * 0.97, a)))
	if current is not None:
		turn = (current - facing) % 360.0
		painter.setPen(QPen(look.text, R * 0.10, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		painter.drawLine(QPointF(*polarPoint(cx, cy, R * 0.35, turn + 180.0)), QPointF(*polarPoint(cx, cy, R * 0.55, turn)))
		head = QPainterPath(QPointF(*polarPoint(cx, cy, R * 0.88, turn)))
		head.lineTo(QPointF(*polarPoint(cx, cy, R * 0.45, turn - 14.0)))
		head.lineTo(QPointF(*polarPoint(cx, cy, R * 0.45, turn + 14.0)))
		head.closeSubpath()
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(look.text)
		painter.drawPath(head)
	_boldCompass(painter, look, cx, cy, R, facing)


def _speedPosition(rose: RoseData, speed: Optional[float]) -> float:
	"""Where a speed falls among the rose's bins, as the position `_binColor` reads."""
	if speed is None or len(rose.edges) < 2:
		return 0.0
	edges = rose.edges
	for i in range(len(edges) - 1):
		if speed < edges[i + 1]:
			return i + max(0.0, (speed - edges[i]) / max(1e-9, edges[i + 1] - edges[i]))
	return float(len(edges) - 1)


def drawRose(
	painter: QPainter, look: Look, rect: QRectF, rose: RoseData, binColors: Sequence[QColor], unit: str,
	ringMax: Optional[float], rings: int, compass: int, current: Optional[float], legend: bool = True,
	currentSpeed: Optional[float] = None, facing: float = 0.0, style: str = 'plain', form: str = 'classic',
) -> None:
	"""A wind rose in one of `ROSE_FORMS`: ``spokes``, ``petals`` or ``dial`` (bold N/E/S/W round the rim, sized from
	the radius) or ``classic``, the original stacked petals described below.

	Stacked petals: how often the wind came from each direction, split by how hard it blew.

	``current`` and ``currentSpeed`` are the wind now, written in the middle. ``facing`` is the
	bearing drawn at the top. ``style`` is ``plain`` or ``vivid``; only `vivid` adds the glow, so the
	quiet default stays the default.
	"""
	if form == 'spokes':
		return drawRoseSpokes(painter, look, rect, rose, binColors, ringMax, current, currentSpeed, facing)
	if form == 'petals':
		return drawRosePetals(painter, look, rect, rose, binColors, ringMax, current, facing, style)
	if form == 'dial':
		return drawRoseDial(painter, look, rect, rose, binColors, current, currentSpeed, facing)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	showLegend = legend and rect.width() > rect.height() * 1.25
	plot = QRectF(rect.left(), rect.top(), rect.width() - (rect.width() * 0.2 if showLegend else 0), rect.height())
	cx, cy, R = _plot(plot)
	sizes = labelSizes(R)
	hub = R * 0.20
	vivid = style == 'vivid'

	peak = rose.peak * 100
	top = ringMax if ringMax else niceStep(peak, rings) * math.ceil(max(peak, 1e-6) / niceStep(peak, rings))
	step = niceStep(top, rings)
	values = [step * i for i in range(1, int(round(top / step)) + 1)]
	top = values[-1] if values else top

	def radius(percent: float) -> float:
		return hub + (R - hub) * min(1.0, percent / top)

	_spokes(painter, look, cx, cy, hub, R, 16 if compass >= 8 else 8)
	_rings(painter, look, cx, cy, R, values, radius)

	width = 360 / rose.sectors
	span = width * 0.8
	dominant = rose.dominant
	for sector, row in enumerate(rose.share):
		start = rose.sectorAngle(sector) - span / 2
		cumulative = 0.0
		for bin, share in enumerate(row):
			if share <= 0:
				continue
			inner = radius(cumulative * 100) if cumulative else hub
			cumulative += share
			outer = max(inner, radius(cumulative * 100) - R * 0.006)
			path = _sector(cx, cy, inner, outer, start, span)
			colour = binColors[min(bin, len(binColors) - 1)]
			# A soft halo under the petal is the opt-in look; plain keeps the fill and its dark seams.
			if vivid:
				glow = _alpha(colour, 0.16 if sector == dominant else 0.09)
				painter.setPen(QPen(glow, R * 0.055, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
				painter.setBrush(Qt.BrushStyle.NoBrush)
				painter.drawPath(path)
			painter.setPen(QPen(look.ground(0.85), max(1.0, R * 0.005)))
			painter.setBrush(colour)
			painter.drawPath(path)

	# The current direction: an arrow just inside the rim, tip inwards, with a stem so it reads as a
	# pointer rather than a stray fleck where a petal happens to be the same colour.
	if current is not None:
		turn = (current - facing) % 360.0
		stemStart = QPointF(*polarPoint(cx, cy, R * 0.74, turn))
		stemEnd = QPointF(*polarPoint(cx, cy, R * 0.94, turn))
		painter.setPen(QPen(look.ground(0.9), R * 0.020, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		painter.drawLine(stemStart, stemEnd)
		painter.setPen(QPen(look.accent, R * 0.012, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		painter.drawLine(stemStart, stemEnd)
		tip = polarPoint(cx, cy, R * 0.90, turn)
		left = polarPoint(cx, cy, R * 0.995, turn - 2.6)
		right = polarPoint(cx, cy, R * 0.995, turn + 2.6)
		arrow = QPainterPath(QPointF(*tip))
		arrow.lineTo(QPointF(*left))
		arrow.lineTo(QPointF(*right))
		arrow.closeSubpath()
		painter.setPen(QPen(look.ground(0.9), max(1.0, R * 0.007)))
		# White on the rim, not the accent: the petal under the current bearing is often the accent's own hue.
		painter.setBrush(look.text)
		painter.drawPath(arrow)

	_rim(painter, look, cx, cy, R, accent=vivid)
	_ringLabels(painter, look, cx, cy, R, values, radius, lambda v: f'{_format(v)}%', sizes.ring, ringLabelAngle(rose.sectors))
	_compass(painter, look, cx, cy, R, compass, facing)
	_centreReadout(painter, look, cx, cy, hub, currentSpeed, unit, current, sizes)

	if showLegend:
		edges = rose.edges
		labels = [
			f'{_format(edges[i])}–{_format(edges[i + 1])}' if i + 1 < len(edges) else f'{_format(edges[i])}+'
			for i in range(len(edges))
		]
		_legend(painter, look, plot.right() + R * 0.10, cy - R * 0.55, labels, list(binColors)[:len(labels)], unit, sizes.detail)


# Wind trail --------------------------------------------------------------------------------


def drawTrail(
	painter: QPainter, look: Look, rect: QRectF,
	times: Sequence[datetime], directions: Sequence[float], speeds: Sequence[float], unit: str,
	colorFor: Callable[[float], QColor], ringMax: Optional[float], rings: int, compass: int, stamps: int,
	currentSpeed: Optional[float] = None, facing: float = 0.0, style: str = 'plain',
) -> None:
	"""Where the wind has pointed, oldest to newest: angle is the direction, distance from the centre the speed."""
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	cx, cy, R = _plot(rect)
	sizes = labelSizes(R)
	hub = R * 0.19
	vivid = style == 'vivid'
	top = ringMax or (niceStep(max(speeds, default=1.0), rings) * math.ceil(max(max(speeds, default=1.0), 1e-6) / niceStep(max(speeds, default=1.0), rings)))
	step = niceStep(top, rings)
	values = [step * i for i in range(1, int(round(top / step)) + 1)]
	top = values[-1] if values else top

	def radius(speed: float) -> float:
		return R * min(1.0, speed / top)

	_spokes(painter, look, cx, cy, 0, R, 16 if compass >= 8 else 8)
	_rings(painter, look, cx, cy, R, values, radius)

	count = len(speeds)
	if not count:
		_rim(painter, look, cx, cy, R)
		_compass(painter, look, cx, cy, R, compass, facing)
		_ringLabels(painter, look, cx, cy, R, values, radius, lambda v: f'{_format(v)}', sizes.ring, ringLabelAngle(16 if compass >= 8 else 8))
		return
	points = [polarPoint(cx, cy, radius(s), (d - facing) % 360.0) for d, s in zip(directions, speeds)]
	painter.setBrush(Qt.BrushStyle.NoBrush)
	for i in range(1, count):
		age = i / (count - 1)
		colour = colorFor(speeds[i])
		if vivid:
			pen = QPen(_alpha(colour, 0.10 + 0.14 * age), R * (0.035 + 0.035 * age))
			pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			painter.setPen(pen)
			painter.drawLine(QPointF(*points[i - 1]), QPointF(*points[i]))
		pen = QPen(_alpha(colour, 0.28 + 0.72 * age), R * (0.010 + 0.020 * age))
		pen.setCapStyle(Qt.PenCapStyle.RoundCap)
		painter.setPen(pen)
		painter.drawLine(QPointF(*points[i - 1]), QPointF(*points[i]))
	stampFont = _font(look.mono, sizes.detail, bold=True)
	for i, (x, y) in enumerate(points):
		age = i / max(1, count - 1)
		dot = R * (0.014 + 0.016 * age)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(_alpha(colorFor(speeds[i]), 0.35 + 0.65 * age))
		painter.drawEllipse(QPointF(x, y), dot, dot)
		when = times[i]
		if stamps and when.minute == 0 and when.hour % stamps == 0 and i != count - 1:
			away = polarPoint(0, 0, 1, (directions[i] - facing) % 360.0)
			_haloText(
				painter, f'{when.hour}h', x + away[0] * sizes.detail * 1.6, y + away[1] * sizes.detail * 1.6,
				_alpha(look.text, 0.85), stampFont,
			)

	_rim(painter, look, cx, cy, R, accent=vivid)
	_ringLabels(painter, look, cx, cy, R, values, radius, lambda v: f'{_format(v)}', sizes.ring, ringLabelAngle(16 if compass >= 8 else 8))
	_compass(painter, look, cx, cy, R, compass, facing)

	# Where the wind is now: a hand from the middle to the newest point, and that point picked out.
	x, y = points[-1]
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.setPen(QPen(_alpha(look.accent, 0.85), R * 0.012))
	painter.drawLine(QPointF(cx, cy), QPointF(x, y))
	painter.setBrush(look.accent)
	painter.setPen(QPen(look.ground(0.9), R * 0.008))
	painter.drawEllipse(QPointF(x, y), R * 0.045, R * 0.045)
	_centreReadout(painter, look, cx, cy, hub, currentSpeed, unit, directions[-1] if directions else None, sizes)


# 24 hour clock -----------------------------------------------------------------------------


def drawClock(
	painter: QPainter, look: Look, rect: QRectF,
	times: Sequence[datetime], values: Sequence[float], unit: str, span: int, top: str,
	lo: float, hi: float, rings: int, colorFor: Optional[Callable[[float], QColor]],
	now: Optional[datetime], current: Optional[float], smooth: bool, marks: bool,
	daylight: Optional[tuple[float, float]] = None,
) -> None:
	"""A value over a day, wrapped round a clock face: angle is the time of day, distance from the centre the value.

	``daylight`` is (sunrise, sunset) as hours of the day: the face behind the line is lit between them, a soft
	pie of day against the night."""
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	cx, cy, R = _plot(rect)
	sizes = labelSizes(R)
	hole = R * 0.32

	if daylight is not None:
		rise, sset = daylight
		start, end = clockAngle(rise, span, top), clockAngle(sset, span, top)
		sweep = (end - start) % 360
		day = QPainterPath(QPointF(cx, cy))
		day.arcTo(QRectF(cx - R, cy - R, 2 * R, 2 * R), 90 - start, -sweep)
		day.closeSubpath()
		glow = QRadialGradient(QPointF(cx, cy), R)
		sun = QColor(255, 200, 110)
		glow.setColorAt(0.0, _alpha(sun, 0.0))
		glow.setColorAt(0.35, _alpha(sun, 0.14))
		glow.setColorAt(1.0, _alpha(sun, 0.34))
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QBrush(glow))
		painter.drawPath(day)

	if hi <= lo:
		hi = lo + 1
	step = niceStep(hi - lo, rings)
	first = math.ceil(lo / step) * step
	ringValues = [first + step * i for i in range(int((hi - first) / step) + 1) if first + step * i <= hi + 1e-9]

	def radius(value: float) -> float:
		return hole + (R - hole) * max(0.0, min(1.0, (value - lo) / (hi - lo)))

	# Hour spokes and their numbers, all on one circle just outside the rim.
	every = 3 if span == 24 else 1
	spokes = span // every
	for h in range(0, span, every):
		degrees = clockAngle(h, span, top)
		strong = h % (6 if span == 24 else 3) == 0
		painter.setPen(QPen(_alpha(look.rule, 0.9 if strong else 0.5), max(1.0, R * 0.004)))
		painter.drawLine(QPointF(*polarPoint(cx, cy, hole, degrees)), QPointF(*polarPoint(cx, cy, R, degrees)))
		x, y = polarPoint(cx, cy, compassRadius(R), degrees)
		label = str(h if span == 24 else (h or 12))
		_text(
			painter, label, x, y, look.text if strong else _alpha(look.text, 0.9),
			# Read across the room (Neal 12-07: "i can't see the numbers"): the six-hour marks at cardinal size.
			_font(look.display, sizes.cardinal * 1.15 if strong else sizes.point * 1.25, bold=True),
		)
	if values:
		_rings(painter, look, cx, cy, R, ringValues, radius)

	points = []
	for when, value in zip(times, values):
		x, y = polarPoint(cx, cy, radius(value), clockAngle(timeOfDay(when), span, top))
		points.append((x, y))
	# Each run of hours with no hole in it is drawn on its own: a missing hour is a gap, never a straight
	# chord or a smoothed curve through data the card does not have.
	groups = [points[start:stop + 1] for start, stop in runs(times)]
	covered = (times[-1] - times[0]).total_seconds() / 3600 if len(times) > 1 else 0
	closed = len(groups) == 1 and len(points) >= 3 and covered >= span * 0.9

	if groups:
		# A value-keyed gradient colours the line and the area by distance from the centre, so a warm hour reads warm.
		if colorFor is not None:
			shade = QRadialGradient(QPointF(cx, cy), R)
			shade.setColorAt(0.0, colorFor(lo))
			for i in range(0, 13):
				shade.setColorAt(max(hole / R, 0) + (1 - hole / R) * i / 12, colorFor(lo + (hi - lo) * i / 12))
			line = QBrush(shade)
			fillShade = QRadialGradient(QPointF(cx, cy), R)
			for stop in shade.stops():
				fillShade.setColorAt(stop[0], _alpha(stop[1], 0.30))
			fill = QBrush(fillShade)
		else:
			line = QBrush(look.accent)
			fill = QBrush(_alpha(look.accent, 0.22))
		disc = QPainterPath()
		disc.addEllipse(QPointF(cx, cy), hole, hole)
		pen = QPen(line, max(2.0, R * 0.022))
		pen.setCapStyle(Qt.PenCapStyle.RoundCap)
		pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
		for group in groups:
			curve = QPainterPath(QPointF(*group[0]))
			if len(group) >= 2:
				if smooth:
					for c1, c2, end in bezierThrough(group, closed=closed):
						curve.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*end))
				else:
					for x, y in group[1:]:
						curve.lineTo(x, y)
					if closed:
						curve.lineTo(*group[0])
				area = QPainterPath(curve)
				if not closed:
					area.lineTo(cx, cy)
					area.closeSubpath()
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(fill)
				painter.drawPath(area.subtracted(disc))
			painter.setPen(pen)
			painter.setBrush(line if len(group) == 1 else Qt.BrushStyle.NoBrush)
			if len(group) >= 2:
				painter.drawPath(curve)
			else:
				# A lone hour has no line to belong to: mark it where it is.
				painter.drawEllipse(QPointF(*group[0]), R * 0.016, R * 0.016)

	# The centre: not a drawn circle but a soft pool of the line's own colour, each way taking the colour of the
	# hour the line passes there (a conical gradient), fading out to nothing as it leaves the middle.
	if values and colorFor is not None:
		r = hole * 1.25
		size = max(4, int(math.ceil(2 * r * painter.device().devicePixelRatioF() if painter.device() else 2 * r)))
		pool = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
		pool.fill(Qt.GlobalColor.transparent)
		pp = QPainter(pool)
		pp.setRenderHint(QPainter.RenderHint.Antialiasing)
		c = QPointF(size / 2, size / 2)
		cone = QConicalGradient(c, 90)
		for when, value in zip(times, values):
			# Qt's conical angle runs anticlockwise from three o'clock; ours clockwise from the top.
			at = ((90 - clockAngle(timeOfDay(when), span, top)) % 360) / 360
			cone.setColorAt(at, colorFor(value))
		pp.setPen(Qt.PenStyle.NoPen)
		pp.setBrush(QBrush(cone))
		pp.drawEllipse(c, size / 2, size / 2)
		# Fade it out from the middle to nothing at the edge, so it is a glow, not a drawn disc.
		pp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
		mask = QRadialGradient(c, size / 2)
		mask.setColorAt(0.0, QColor(0, 0, 0, 150))
		mask.setColorAt(0.55, QColor(0, 0, 0, 95))
		mask.setColorAt(1.0, QColor(0, 0, 0, 0))
		pp.setBrush(QBrush(mask))
		pp.drawEllipse(c, size / 2, size / 2)
		pp.end()
		painter.drawImage(QRectF(cx - r, cy - r, 2 * r, 2 * r), pool)
	_rim(painter, look, cx, cy, R)
	# Where the high and low values get written, chosen before the ring values are placed so the two
	# label sets can keep out of each other's way.
	placement = []
	if marks and values:
		for pick in (max, min):
			i = values.index(pick(values))
			degrees = clockAngle(timeOfDay(times[i]), span, top)
			labelRadius = min(radius(values[i]) + sizes.ring * 1.55, R - sizes.ring * 0.9)
			lx, ly = polarPoint(cx, cy, labelRadius, degrees)
			placement.append((i, f'{_format(values[i])}{_suffix(unit)}', lx, ly))
	if values:
		angle = _quietSpoke([(x, y) for _, _, x, y in placement], cx, cy, R, spokes) if placement else ringLabelAngle(spokes)
		_ringLabels(
			painter, look, cx, cy, R, ringValues, radius,
			lambda v: f'{_format(v)}{_suffix(unit) if v == ringValues[-1] else ""}', sizes.ring, angle,
		)

	# The highest and lowest hours, written where they happen, pulled inside the rim so they cannot
	# collide with the hour numbers hung just beyond it.
	for i, text, lx, ly in placement:
		x, y = points[i]
		painter.setPen(QPen(look.ground(0.9), R * 0.007))
		painter.setBrush(look.text)
		painter.drawEllipse(QPointF(x, y), R * 0.024, R * 0.024)
		_haloText(painter, text, lx, ly, look.text, _font(look.mono, sizes.ring * 0.9, bold=True))

	# Now: a hand to the rim and a bright dot where the value is.
	if now is not None:
		degrees = clockAngle(timeOfDay(now), span, top)
		painter.setPen(QPen(look.accent if colorFor is None else look.text, max(1.0, R * 0.008), Qt.PenStyle.DashLine))
		painter.drawLine(QPointF(*polarPoint(cx, cy, hole, degrees)), QPointF(*polarPoint(cx, cy, R, degrees)))
		if current is not None:
			x, y = polarPoint(cx, cy, radius(current), degrees)
			painter.setPen(QPen(look.ground(0.9), R * 0.012))
			painter.setBrush(look.accent if colorFor is None else colorFor(current))
			painter.drawEllipse(QPointF(x, y), R * 0.042, R * 0.042)

	if current is not None:
		_text(painter, f'{_format(current)}{_suffix(unit)}', cx, cy, look.text, _font(look.mono, sizes.value * 1.25, bold=True))


# Carousel ----------------------------------------------------------------------------------


def drawCarousel(
	painter: QPainter, look: Look, rect: QRectF, shown: Optional[float], view: float, points: int, readout: bool = True,
) -> None:
	"""A strip of compass letters that slides so ``shown`` (degrees) stays under the pointer in the middle.

	The ticks sit on a rule along the lower part of the strip, the letters above them, a triangle in the
	accent colour marks the middle and, when ``readout`` is on, the bearing and its name are written under it.
	Marks fade towards the edges so a letter never appears at full strength cut by the box."""
	if shown is None:
		return
	width, height = rect.width(), rect.height()
	fontPx = max(8.0, min(height * (0.24 if readout else 0.36), width / 16))
	baseline = rect.top() + height * (0.62 if readout else 0.74)
	tickLong, tickShort = fontPx * 0.5, fontPx * 0.28
	painter.setPen(QPen(_alpha(look.rule, 0.9), max(1.0, fontPx * 0.06)))
	painter.drawLine(QPointF(rect.left(), baseline), QPointF(rect.right(), baseline))
	for mark in carouselMarks(shown, view, points):
		x = rect.center().x() + mark.offset * width
		fade = max(0.0, min(1.0, (0.5 - abs(mark.offset)) / 0.18))
		if mark.kind == 'minor':
			painter.setPen(QPen(_alpha(look.faint, fade), max(1.0, fontPx * 0.05)))
			painter.drawLine(QPointF(x, baseline), QPointF(x, baseline - tickShort))
			continue
		cardinal = mark.kind == 'cardinal'
		painter.setPen(QPen(_alpha(look.muted if cardinal else look.faint, fade), max(1.0, fontPx * 0.07)))
		painter.drawLine(QPointF(x, baseline), QPointF(x, baseline - tickLong))
		font = _font(look.display, fontPx * (1.0 if cardinal else 0.72), bold=cardinal)
		_text(painter, mark.label, x, baseline - tickLong - fontPx * 0.62, _alpha(look.text if cardinal else look.muted, fade), font)
	# The pointer, tip down onto the rule.
	cx, size = rect.center().x(), fontPx * 0.32
	pointer = QPainterPath(QPointF(cx, baseline + size * 0.2))
	pointer.lineTo(QPointF(cx - size, baseline + size * 1.6))
	pointer.lineTo(QPointF(cx + size, baseline + size * 1.6))
	pointer.closeSubpath()
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(look.accent)
	painter.drawPath(pointer)
	if readout:
		text = f'{round(shown) % 360}\u00b0 {compassName(shown, 16)}'
		_text(painter, text, cx, baseline + size * 1.6 + fontPx * 0.75, look.text, _font(look.mono, fontPx * 0.8))
