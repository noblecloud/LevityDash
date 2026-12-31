"""`style: breath`: one soft orb that grows, brightens and breathes a little more as the mood improves."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient

from LevityDash.lib.ui.ambient import alpha, mix, shade

NAME = 'breath'
FPS = 10
SETTINGS = {
	'size': (1.0, 0.5, 2.0, 'Scale of the orb as a share of the item (1 is the look).'),
}


def look(mood: float) -> dict:
	"""Mood changes the orb's radius, brightness, halo and how deep it breathes; never hue alone."""
	m = max(0.0, min(1.0, float(mood)))
	return {
		'radius': 0.16 + 0.15 * m,
		'bright': 0.24 + 0.76 * m,
		'halo': 0.12 + 0.44 * m,
		'breath': 0.022 + 0.040 * m,
		'period': 9.0 - 2.5 * m,
	}


def draw(painter: QPainter, view, size: float = 1.0) -> None:
	rect = view.rect
	side = view.size
	params = look(view.mood)
	center = rect.center()
	t = view.time * view.pace
	phase = math.tau * t / params['period'] + 0.8
	radius = params['radius'] * float(size) * side * (1.0 + params['breath'] * math.sin(phase))
	bright = params['bright']
	glow = shade(view.color, view, bright=0.55 + 0.65 * bright, opacity=0.22 + 0.78 * bright)

	painter.save()
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setPen(Qt.PenStyle.NoPen)

	# the soft halo, fading out past the orb
	halo = QRadialGradient(center, max(1.0, radius * 2.25))
	halo.setColorAt(0.0, alpha(glow, 0.55 + 0.35 * params['halo']))
	halo.setColorAt(0.38, alpha(glow, 0.34 * params['halo']))
	halo.setColorAt(1.0, alpha(glow, 0.0))
	painter.setBrush(halo)
	painter.drawEllipse(center, radius * 2.25, radius * 2.25)

	# the body of the orb, a little whiter toward the middle
	core_color = mix(glow, QColor('#ffffff'), 0.18 + 0.30 * bright)
	body = QRadialGradient(QPointF(center.x() - radius * 0.18, center.y() - radius * 0.22), radius * 0.95)
	body.setColorAt(0.0, alpha(core_color, 0.55 + 0.45 * bright))
	body.setColorAt(0.58, alpha(glow, 0.42 + 0.48 * bright))
	body.setColorAt(1.0, alpha(glow, 0.0))
	painter.setBrush(body)
	painter.drawEllipse(center, radius, radius)

	# one quiet ring: a breath out, never a blink
	ring = alpha(glow, 0.10 + 0.28 * bright)
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.setPen(QPen(ring, max(1.0, side * 0.010)))
	rr = radius * (1.0 + 0.20 + 0.10 * bright + 0.05 * math.sin(phase - 0.9))
	painter.drawEllipse(center, rr, rr)
	painter.restore()
