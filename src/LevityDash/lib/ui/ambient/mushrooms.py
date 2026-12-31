"""`style: mushrooms`: a patch of glowing mushrooms that brightens, grows and stands up as the mood improves."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from LevityDash.lib.ui.ambient import alpha, mix, shade

NAME = 'mushrooms'
FPS = 10
SETTINGS = {
	'size': (1.0, 0.5, 2.0, 'Scale of the patch as a share of the item (1 is the look).'),
	'count': (0, 0, 9, 'How many mushrooms; 0 lets the mood choose (4 to 7).'),
}


def look(mood: float) -> dict:
	"""Taller, wider caps, brighter and glowing more, standing up (less droop) and swaying more as mood rises."""
	m = max(0.0, min(1.0, float(mood)))
	return {
		'count': 4 + int(round(3 * m)),
		'height': 0.30 + 0.27 * m,
		'cap': 0.10 + 0.075 * m,
		'bright': 0.20 + 0.80 * m,
		'glow': 0.12 + 0.38 * m,
		'droop': 0.58 * (1.0 - m),
		'sway': 0.018 + 0.050 * m,
	}


def _frac(i: int, salt: float) -> float:
	"""A stable number in 0..1 for the i-th part, so the patch never reshuffles between frames."""
	x = math.sin((i + 1) * 12.9898 + salt * 78.233) * 43758.5453
	return x - math.floor(x)


def _geometry(view, index: int, count: int, params: dict, size: float):
	rect = view.rect
	side = view.size
	base_x = rect.left() + rect.width() * (0.16 + 0.68 * (index + 0.5 + 0.28 * (_frac(index, 1.0) - 0.5)) / count)
	base_y = rect.bottom() - side * (0.10 + 0.05 * _frac(index, 2.0))
	height = params['height'] * float(size) * side * (0.62 + 0.42 * _frac(index, 3.0))
	tilt = params['droop'] * (0.55 + 0.45 * _frac(index, 4.0)) * (1.0 if base_x >= rect.center().x() else -1.0)
	t = view.time * view.pace
	sway = params['sway'] * float(size) * side * math.sin(t * 0.72 + index * 1.37) * (0.5 + 0.5 * params['bright'])
	cap_x = base_x + math.sin(tilt) * height + sway
	cap_y = base_y - math.cos(tilt) * height
	cap_w = params['cap'] * float(size) * side * (0.72 + 0.55 * _frac(index, 5.0))
	stem_w = max(1.2, 0.030 * side * (0.8 + 0.5 * _frac(index, 6.0)))
	return {
		'base': QPointF(base_x, base_y), 'cap': QPointF(cap_x, cap_y), 'height': height, 'tilt': tilt,
		'cap_w': cap_w, 'stem_w': stem_w, 'index': index,
	}


def draw(painter: QPainter, view, size: float = 1.0, count: int = 0) -> None:
	rect = view.rect
	params = look(view.mood)
	n = max(1, min(9, int(count) if count else params['count']))
	bright = params['bright']
	parts = [_geometry(view, i, n, params, size) for i in range(n)]
	lit = shade(view.color, view, bright=0.55 + 0.70 * bright, opacity=0.30 + 0.70 * bright)
	cap_color = mix(lit, QColor('#ffffff'), 0.10 + 0.16 * bright)
	stem_color = shade(mix(QColor('#ece2cf'), view.color, 0.28), view, bright=0.55 + 0.50 * bright, opacity=0.50 + 0.42 * bright)
	spot_color = mix(cap_color, QColor('#ffffff'), 0.55)
	glow_alpha = params['glow'] * (0.40 + 0.60 * bright)

	painter.save()
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setPen(Qt.PenStyle.NoPen)
	# the light each cap throws first, so stems and caps sit inside it
	for part in parts:
		radius = max(1.0, part['cap_w'] * (1.9 + 1.1 * params['glow']))
		grad = QRadialGradient(part['cap'], radius)
		grad.setColorAt(0.0, alpha(cap_color, 0.50 * glow_alpha))
		grad.setColorAt(0.45, alpha(lit, 0.22 * glow_alpha))
		grad.setColorAt(1.0, alpha(lit, 0.0))
		painter.setBrush(grad)
		painter.drawEllipse(part['cap'], radius, radius)

	for part in parts:
		base, cap = part['base'], part['cap']
		dx, dy = cap.x() - base.x(), cap.y() - base.y()
		stem = QPainterPath(base)
		stem.quadTo(QPointF(base.x() + dx * 0.22, base.y() + dy * 0.58), cap)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.setPen(QPen(stem_color, part['stem_w'], Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		painter.drawPath(stem)

		painter.save()
		painter.translate(cap.x(), cap.y())
		painter.rotate(math.degrees(part['tilt']) * 0.85)
		w, h = part['cap_w'], part['cap_w'] * 0.60
		grad = QLinearGradient(QPointF(-w * 0.2, -h * 0.60), QPointF(w * 0.1, h * 0.42))
		grad.setColorAt(0.0, mix(cap_color, QColor('#ffffff'), 0.24 * bright))
		grad.setColorAt(0.55, cap_color)
		grad.setColorAt(1.0, mix(lit, QColor('#202020'), 0.32))
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(grad)
		painter.drawEllipse(QPointF(0.0, -h * 0.08), w * 0.5, h * 0.5)
		painter.setBrush(alpha(spot_color, 0.35 + 0.45 * bright))
		spots = 2 + int(round(2 * _frac(part['index'], 7.0)))
		for s in range(spots):
			ux = (_frac(part['index'] * 3 + s, 8.0) - 0.5) * w * 0.62
			uy = (_frac(part['index'] * 5 + s, 9.0) - 0.5) * h * 0.42
			r = max(0.7, w * (0.055 + 0.06 * _frac(part['index'], 10.0 + s)))
			painter.drawEllipse(QPointF(ux, uy), r, r * 0.72)
		painter.restore()
	painter.restore()
