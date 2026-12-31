"""`style: glow-orbs`: a few soft floating lights that multiply, grow and brighten with the mood."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QRadialGradient

from LevityDash.lib.ui.ambient import alpha, mix, shade

NAME = 'glow-orbs'
FPS = 10
SETTINGS = {
	'size': (1.0, 0.5, 2.0, 'Scale of the orbs as a share of the item (1 is the look).'),
	'count': (0, 0, 9, 'How many orbs; 0 lets the mood choose (3 to 5).'),
}


def look(mood: float) -> dict:
	"""More orbs, larger, brighter and spread wider as mood rises."""
	m = max(0.0, min(1.0, float(mood)))
	return {
		'count': 3 + int(round(2 * m)),
		'size': 0.055 + 0.085 * m,
		'bright': 0.20 + 0.80 * m,
		'spread': 0.20 + 0.16 * m,
	}


def draw(painter: QPainter, view, size: float = 1.0, count: int = 0) -> None:
	rect = view.rect
	side = view.size
	params = look(view.mood)
	n = max(1, min(9, int(count) if count else params['count']))
	center = rect.center()
	t = view.time * view.pace
	bright = params['bright']
	body = shade(view.color, view, bright=0.55 + 0.65 * bright, opacity=0.20 + 0.80 * bright)
	hot = mix(body, QColor('#ffffff'), 0.28 + 0.25 * bright)

	painter.save()
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setPen(Qt.PenStyle.NoPen)
	for i in range(n):
		# a golden-angle scatter, so any number of orbs fills the field evenly
		angle = i * 2.399963 + 0.35
		reach = params['spread'] * side * (0.35 + 0.65 * ((i * 0.6180339 + 0.23) % 1.0))
		base_x = center.x() + math.cos(angle) * reach
		base_y = center.y() + math.sin(angle) * reach * 0.82
		drift_x = math.sin(t * 0.11 + i * 1.7) * side * 0.025 * (0.5 + 0.5 * bright)
		drift_y = math.cos(t * 0.09 + i * 2.3) * side * 0.030 * (0.5 + 0.5 * bright)
		radius = params['size'] * float(size) * side * (0.68 + 0.42 * ((i * 0.381966 + 0.4) % 1.0))
		radius *= 0.82 + 0.18 * bright
		pos = QPointF(base_x + drift_x, base_y + drift_y)
		glow = QRadialGradient(pos, max(1.0, radius * 2.1))
		glow.setColorAt(0.0, alpha(hot, 0.62 + 0.36 * bright))
		glow.setColorAt(0.42, alpha(body, 0.38 + 0.42 * bright))
		glow.setColorAt(1.0, alpha(body, 0.0))
		painter.setBrush(glow)
		painter.drawEllipse(pos, radius * 2.1, radius * 2.1)
		core = QRadialGradient(pos, radius * 0.75)
		core.setColorAt(0.0, alpha(hot, 0.75 + 0.25 * bright))
		core.setColorAt(1.0, alpha(body, 0.0))
		painter.setBrush(core)
		painter.drawEllipse(pos, radius * 0.75, radius * 0.75)
	painter.restore()
