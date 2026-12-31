"""`style: grass`: a field of grass blades that grows, brightens and stands up as the mood improves; the wind leans it."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

from LevityDash.lib.ui.ambient import shade

NAME = 'grass'
FPS = 10
SETTINGS = {
	'size': (1.0, 0.5, 2.0, 'Scale of the blades as a share of the item (1 is the look).'),
	'blades': (0, 0, 60, 'How many blades; 0 lets the mood choose (22 to 36).'),
}


def look(mood: float) -> dict:
	"""Taller, brighter, fully coloured blades and less droop as mood rises."""
	m = max(0.0, min(1.0, float(mood)))
	return {
		'blades': 22 + int(round(14 * m)),
		'height': 0.30 + 0.29 * m,
		'bright': 0.20 + 0.80 * m,
		'droop': 0.08 + 0.36 * (1.0 - m),
		'width': 0.014 + 0.008 * m,
	}


def _frac(i: int, salt: float) -> float:
	x = math.sin((i + 1) * 12.9898 + salt * 78.233) * 43758.5453
	return x - math.floor(x)


def draw(painter: QPainter, view, size: float = 1.0, blades: int = 0) -> None:
	rect = view.rect
	side = view.size
	params = look(view.mood)
	n = max(1, min(60, int(blades) if blades else params['blades']))
	bright = params['bright']
	t = view.time * view.pace
	wind = {'calm': 0.45, 'lively': 0.95, 'still': 0.0}.get(view.motion, 0.45) * (1.0 - view.rest)
	stroke = max(1.0, params['width'] * float(size) * side)

	painter.save()
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setBrush(Qt.BrushStyle.NoBrush)
	for i in range(n):
		base_x = rect.left() + rect.width() * (0.08 + 0.84 * (i + _frac(i, 1.0)) / max(1, n))
		base_y = rect.bottom() - side * (0.06 + 0.04 * _frac(i, 2.0))
		height = params['height'] * float(size) * side * (0.62 + 0.40 * _frac(i, 3.0))
		posture = params['droop'] * (0.68 + 0.32 * _frac(i, 5.0))
		gust = math.sin(t * 0.55 + i * 0.41 + base_x / max(1.0, rect.width()) * 2.4) * 0.30
		gust += math.sin(t * 0.23 + i * 0.17) * 0.12
		lean = posture + wind * (0.24 + gust)
		tip_x = base_x + lean * height
		tip_y = base_y - height * (1.0 - 0.12 * abs(lean))
		ctrl_x = base_x + lean * height * 0.35
		ctrl_y = base_y - height * 0.62
		path = QPainterPath(QPointF(base_x, base_y))
		path.quadTo(QPointF(ctrl_x, ctrl_y), QPointF(tip_x, tip_y))
		shade_value = 0.82 + 0.32 * _frac(i, 6.0)
		color = shade(view.color, view, bright=(0.55 + 0.65 * bright) * shade_value, opacity=0.45 + 0.50 * bright)
		painter.setPen(QPen(color, stroke * (0.8 + 0.4 * _frac(i, 7.0)), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		painter.drawPath(path)
		# a thin highlight on the taller blades: light from the sky catches the tip
		if height > params['height'] * float(size) * side * 0.78:
			highlight = shade(color, view, bright=1.18, opacity=0.55)
			painter.setPen(QPen(highlight, max(1.0, stroke * 0.45), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
			light_path = QPainterPath(QPointF(ctrl_x + (tip_x - ctrl_x) * 0.35, ctrl_y + (tip_y - ctrl_y) * 0.40))
			light_path.quadTo(QPointF(ctrl_x + (tip_x - ctrl_x) * 0.62, ctrl_y + (tip_y - ctrl_y) * 0.64), QPointF(tip_x, tip_y))
			painter.drawPath(light_path)
	painter.restore()
