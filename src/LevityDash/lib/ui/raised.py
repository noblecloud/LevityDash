"""Raised card faces: shadow, top-lit gradient, inner top line and a hairline edge (opt-in, `border.raised`).

The look cards had before macOS Big Sur: light comes from above, so the top of a card is a little lighter, a bright line
runs just inside the top edge, a dark hairline outlines it and a soft shadow sits below. Every size is a share of the
card's shorter side, so it looks the same on any display. The shadow (three soft layers, thrown by the sun) is one cached image; the rest is a few strokes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from LevityDash.lib import shadowstack
from LevityDash.lib.ui import corners as corner
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen

__all__ = ('Raised', 'decode', 'encode', 'shadowImage', 'paintFace', 'PRESETS', 'shadowKey', 'shadowMargin')

_FIELDS = {'shadow': 'shadow', 'shadow-blur': 'shadowBlur', 'shadow-offset': 'shadowOffset', 'gradient': 'gradient', 'highlight': 'highlight', 'edge': 'edge'}


@dataclass(frozen=True)
class Raised:
	shadow: float = 0.0          # strength of the shadow, 0 off
	shadowBlur: float = 0.05     # blur radius, share of the short side
	shadowOffset: float = 0.03   # how far it drops, share of the short side
	gradient: float = 0.0        # lighter top / darker bottom
	highlight: float = 0.0       # bright line inside the top edge
	edge: float = 0.0            # dark hairline


PRESETS = {
	'soft': Raised(shadow=0.45),
	'classic': Raised(shadow=0.40, gradient=0.35, highlight=0.55, edge=0.45),
	'rim': Raised(highlight=0.55, edge=0.45),
}


def decode(value: Any) -> Raised | None:
	if value in (None, False, '', 'off', 'none', 'false'):
		return None
	if isinstance(value, str):
		if value.casefold() not in PRESETS:
			raise ValueError(f'raised {value!r} is not one of {", ".join(PRESETS)}')
		return PRESETS[value.casefold()]
	if not isinstance(value, dict):
		raise ValueError(f'raised is a name or a mapping, not {value!r}')
	fields = {}
	for key, number in value.items():
		if key not in _FIELDS:
			raise ValueError(f'raised has no key {key!r} (one of {", ".join(_FIELDS)})')
		if float(number) < 0:
			raise ValueError(f'raised {key} cannot be negative')
		fields[_FIELDS[key]] = float(number)
	return Raised(**fields)


def encode(value: Raised):
	for name, preset in PRESETS.items():
		if value == preset:
			return name
	default = Raised()
	return {key: getattr(value, attr) for key, attr in _FIELDS.items() if getattr(value, attr) != getattr(default, attr)}


def _blur(a: np.ndarray, radius: float) -> np.ndarray:
	if a.ndim == 2:   # the compiled kernel (same arithmetic) when there is one
		from LevityDash.lib.ui import goonative
		if goonative.available():
			return goonative.boxBlur(a, radius)
	return _blurNumpy(a, radius)


def _blurNumpy(a: np.ndarray, radius: float) -> np.ndarray:
	r = max(1, int(radius))
	for axis in (0, 1):
		for _ in range(3):
			pad = [(0, 0)] * a.ndim
			pad[axis] = (r + 1, r)
			total = np.cumsum(np.pad(a, pad), axis=axis, dtype=np.float64)
			n = a.shape[axis]
			a = ((np.take(total, np.arange(2*r + 1, 2*r + 1 + n), axis=axis) - np.take(total, np.arange(0, n), axis=axis))/(2*r + 1)).astype(np.float32)
	return a


#: The most a low or hidden sun stretches (`lib/light.reach`) and softens (`lib/light.soften`) a card's shadow.
MAX_REACH, MAX_SOFT = 1.6, 2.0


def shadowKey(light=None, facing: float = None) -> tuple[float, float, float]:
	"""How the light throws a card's shadow: (degrees on the screen, clockwise from the right; reach; softness), in steps
	coarse enough that a card's shadow is built again only a few times a day. No light: straight down."""
	if light is None:
		return 90.0, 1.0, 1.0
	from LevityDash.lib import light as lightlib
	dx, dy = lightlib.lean(light, facing)
	return (round(math.degrees(math.atan2(dy, dx))/5)*5.0, round(min(MAX_REACH, lightlib.reach(light)), 1),
	        round(min(MAX_SOFT, lightlib.soften(light))*5)/5)


def _shadowLayers(width: float, height: float, style: Raised, key: tuple) -> tuple:
	angle, reach, soft = key
	short = min(width, height)
	far = style.shadowOffset*short*reach*shadowstack.REACH
	return shadowstack.stack(math.cos(math.radians(angle))*far, math.sin(math.radians(angle))*far, style.shadowBlur*short*soft)


def shadowMargin(width: float, height: float, style: Raised) -> float:
	"""How far the shadow can ever reach past the card, in scene units, so the card's bounds do not change with the sun."""
	return (style.shadowBlur*MAX_SOFT*shadowstack.EXTENT + style.shadowOffset*MAX_REACH*shadowstack.REACH)*min(width, height)


def shadowImage(width: float, height: float, radius: float, style: Raised, scale: float = 1.0, corners: str = 'squircle', key: tuple = None, others: list = ()) -> tuple[QImage, QRectF]:
	"""The card's shadow at full light, and the rectangle to draw it in, for a card whose top left is (0, 0): the three
	layers of `lib/shadowstack.py` in one picture. ``key`` is :func:`shadowKey`. Nothing is drawn under the card itself, so a
	see-through card is not darkened by its own shadow, nor on the outlines in ``others``, the cards beside it."""
	from LevityDash.lib.ui import shadows
	shape = QPainterPath()
	corner.addCard(shape, QRectF(0, 0, width, height), radius, corners)
	image, bounds = shadows.stackImage(shape, _shadowLayers(width, height, style, key or shadowKey()), scale, strength=style.shadow)
	inside, seam = QPainterPath(), 1.0/scale      # under the card's edge by a pixel, or the sky shows through the seam
	corner.addCard(inside, QRectF(seam, seam, width - 2*seam, height - 2*seam), max(0.0, radius - seam), corners)
	for shape in (inside, *others):
		shadows.knockOut(image, bounds, shape)
	return image, bounds


def paintFace(painter: QPainter, rect: QRectF, radius: float, style: Raised, corners: str = 'squircle') -> None:
	short = min(rect.width(), rect.height())
	painter.save()
	painter.setRenderHint(QPainter.Antialiasing)
	path = QPainterPath()
	corner.addCard(path, rect, radius, corners)
	if style.gradient > 0:
		grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
		grad.setColorAt(0, QColor(255, 255, 255, round(70*style.gradient)))
		grad.setColorAt(0.5, QColor(255, 255, 255, 0))
		grad.setColorAt(1, QColor(0, 0, 0, round(80*style.gradient)))
		painter.fillPath(path, grad)
	hair = max(1.0, .006*short)
	if style.highlight > 0:                   # a line just inside the top edge, brightest across the middle, gone at the corners
		inset = hair*1.2
		line = QPainterPath()
		corner.addCard(line, rect.adjusted(inset, inset, -inset, -inset), max(0.0, radius - inset), corners)
		grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
		grad.setColorAt(0, QColor(255, 255, 255, round(200*style.highlight)))
		grad.setColorAt(min(0.5, 3*radius/rect.height()), QColor(255, 255, 255, 0))
		grad.setColorAt(1, QColor(255, 255, 255, 0))
		pen = QPen()
		pen.setBrush(grad)
		pen.setWidthF(hair)
		painter.setPen(pen)
		painter.setBrush(Qt.NoBrush)
		painter.drawPath(line)
	if style.edge > 0:
		painter.setPen(QPen(QColor(0, 0, 0, round(150*style.edge)), hair))
		painter.setBrush(Qt.NoBrush)
		edge = QPainterPath()
		corner.addCard(edge, rect.adjusted(hair/2, hair/2, -hair/2, -hair/2), radius, corners)
		painter.drawPath(edge)
	painter.restore()
