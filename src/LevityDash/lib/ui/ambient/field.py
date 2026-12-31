"""`style: field`: soft ribbons of colour that widen, brighten and swell as the mood improves."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath

from LevityDash.lib.ui.ambient import mix, shade

NAME = 'field'
FPS = 10
SETTINGS = {
	'size': (1.0, 0.5, 2.0, 'Scale of the ribbons as a share of the item (1 is the look).'),
	'bands': (0, 0, 9, 'How many ribbons; 0 lets the mood choose (3 to 6).'),
}


def look(mood: float) -> dict:
	"""Taller, broader, brighter ribbons, with a larger slow swell, as mood rises."""
	m = max(0.0, min(1.0, float(mood)))
	return {
		'bands': 3 + int(round(3 * m)),
		'height': 0.075 + 0.100 * m,
		'bright': 0.20 + 0.80 * m,
		'amp': 0.018 + 0.034 * m,
		'spread': 0.62 + 0.34 * m,
	}


def _ribbon(rect, cy: float, half: float, amp: float, phase: float, t: float) -> QPainterPath:
	steps = 26
	top: list[QPointF] = []
	bottom: list[QPointF] = []
	for i in range(steps + 1):
		x = rect.left() + rect.width() * i / steps
		u = i / steps
		wave = math.sin(math.tau * (u * 1.35 + phase) + t * 0.22) * 0.72 + math.sin(math.tau * (u * 2.6 - phase) - t * 0.13) * 0.28
		y = cy + amp * wave
		swell = 1.0 + 0.28 * math.sin(math.tau * (u * 0.85 + phase) + t * 0.17)
		top.append(QPointF(x, y - half * swell))
		bottom.append(QPointF(x, y + half * swell))
	path = QPainterPath()
	path.moveTo(top[0])
	for point in top[1:]:
		path.lineTo(point)
	for point in reversed(bottom):
		path.lineTo(point)
	path.closeSubpath()
	return path


def draw(painter: QPainter, view, size: float = 1.0, bands: int = 0) -> None:
	rect = view.rect
	side = view.size
	params = look(view.mood)
	n = max(1, min(9, int(bands) if bands else params['bands']))
	cy = rect.center().y()
	span = rect.height() * params['spread']
	t = view.time * view.pace
	half = max(1.5, params['height'] * float(size) * side * 0.5)
	amp = params['amp'] * float(size) * side
	bright = params['bright']
	color = shade(view.color, view, bright=0.55 + 0.65 * bright, opacity=0.30 + 0.70 * bright)

	painter.save()
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setPen(Qt.PenStyle.NoPen)
	for i in range(n):
		offset = ((i + 0.5) / n - 0.5) * span + math.sin(t * 0.08 + i * 1.9) * side * 0.012
		phase = 0.11 * i + 0.07
		y = cy + offset
		ribbon = _ribbon(rect, y, half * (0.72 + 0.4 * ((i * 0.618 + 0.2) % 1.0)), amp, phase, t)
		tint = mix(color, QColor('#ffffff'), 0.04 + 0.10 * ((i + 1) % 2))
		gradient = QLinearGradient(0.0, y - half * 1.5, 0.0, y + half * 1.5)
		gradient.setColorAt(0.0, _clear(tint))
		gradient.setColorAt(0.35, _with(tint, 0.36 + 0.32 * bright))
		gradient.setColorAt(0.65, _with(tint, 0.26 + 0.28 * bright))
		gradient.setColorAt(1.0, _clear(tint))
		painter.setBrush(gradient)
		painter.drawPath(ribbon)
	painter.restore()


def _with(color: QColor, alpha: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, out.alphaF() * alpha)))
	return out


def _clear(color: QColor) -> QColor:
	out = QColor(color)
	out.setAlpha(0)
	return out
