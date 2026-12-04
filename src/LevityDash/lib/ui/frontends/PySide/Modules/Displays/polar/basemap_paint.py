"""Painting `basemap.py`'s vectors into one transparent image, in the radar's own colours.

Kept apart from `basemap.py` so the fetching and projection stay Qt-free and can run on a worker, and apart from
`radar.py` so the radar does not grow a second map engine. The image is north-up and exactly the plot's diameter;
`drawRadar` turns it with the plot's `facing` and draws it under the spokes and rings. Every stroke is a fraction of
the plot radius, never a pixel count, and every colour comes from the theme through a `draw.Look`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import basemap

__all__ = ['Style', 'render', 'styleFor']

#: Stroke width as a share of the plot radius, and opacity, per road class (the order of `basemap.ROAD_CLASSES`).
_ROAD_WIDTH = (0.009, 0.008, 0.0065, 0.005)
_ROAD_ALPHA = (0.26, 0.22, 0.18, 0.14)


@dataclass(frozen=True)
class Style:
	"""The colours a basemap is drawn in. Plain QColors, so a worker can paint with them off the GUI thread."""

	land: QColor
	coast: QColor
	border: QColor
	state: QColor
	road: QColor


def _fade(color: QColor, alpha: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, alpha*color.alphaF())))
	return out


def styleFor(look) -> Style:
	"""The radar's `Look` as a quiet basemap: land barely there, coasts and borders a shade stronger, roads quieter."""
	return Style(
		land=_fade(look.faint, 0.10),
		coast=_fade(look.muted, 0.34),
		border=_fade(look.faint, 0.26),
		state=_fade(look.faint, 0.14),
		road=QColor(look.muted),  # the per-class opacities in `_ROAD_ALPHA` fade it
	)


def _path(lines: Iterable[basemap.Line], center, top: float, radius: float, cx: float, cy: float) -> QPainterPath:
	path = QPainterPath()
	for line in lines:
		point = None
		first = None
		for lon, lat in line.points:
			x, y = basemap.plotPoint(lat, lon, center, top, radius, cx, cy)
			point = QPointF(x, y)
			if first is None:
				path.moveTo(point)
				first = point
			else:
				path.lineTo(point)
		if line.closed and first is not None:
			path.closeSubpath()
	return path


def render(
	radius: float, data: basemap.Basemap, center: tuple[float, float], top: float, style: Style,
) -> QImage:
	"""A transparent `2*radius` square of the basemap, north up, ready to blit at the radar's centre."""
	side = max(1, int(round(radius*2)))
	image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(Qt.GlobalColor.transparent)
	if radius < 4 or top <= 0 or not data.lines:
		return image
	cx = cy = side/2.0
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setBrush(Qt.BrushStyle.NoBrush)
	# Everything is kept inside the rim, so a line running off the edge does not paint the card's corners.
	disc = QPainterPath()
	disc.addEllipse(QPointF(cx, cy), radius - 1.0, radius - 1.0)
	painter.setClipPath(disc, Qt.ClipOperation.IntersectClip)

	land = [line for line in data.lines if line.kind == 'land']
	if land:
		area = _path(land, center, top, radius, cx, cy)
		area.setFillRule(Qt.FillRule.OddEvenFill)  # lakes and holes read as water, islands in them as land
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(style.land)
		painter.drawPath(area)

	roads = [line for line in data.lines if line.kind == 'road']
	# Minor classes first, so a motorway's heavier stroke stays whole where a lesser road crosses it.
	for rank in reversed(range(len(_ROAD_WIDTH))):
		width, alpha = _ROAD_WIDTH[rank], _ROAD_ALPHA[rank]
		kind = [line for line in roads if line.rank == rank]
		if not kind:
			continue
		pen = QPen(_fade(style.road, alpha))
		pen.setWidthF(max(0.7, radius*width))
		pen.setCapStyle(Qt.PenCapStyle.RoundCap)
		pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
		painter.setPen(pen)
		painter.drawPath(_path(kind, center, top, radius, cx, cy))

	for kind, color, width, dash in (
		('state', style.state, 0.003, Qt.PenStyle.DashLine),
		('border', style.border, 0.0035, Qt.PenStyle.SolidLine),
		('coast', style.coast, 0.0045, Qt.PenStyle.SolidLine),
	):
		lines = [line for line in data.lines if line.kind == kind]
		if not lines:
			continue
		pen = QPen(color)
		pen.setWidthF(max(0.8, radius*width))
		pen.setStyle(dash)
		pen.setCapStyle(Qt.PenCapStyle.RoundCap)
		painter.setPen(pen)
		painter.drawPath(_path(lines, center, top, radius, cx, cy))

	painter.end()
	return image
