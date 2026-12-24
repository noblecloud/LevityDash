"""Raised card faces: shadow, top-lit gradient, inner top line and a hairline edge (opt-in, `border.raised`).

The look cards had before macOS Big Sur: light comes from above, so the top of a card is a little lighter, a bright line
runs just inside the top edge, a dark hairline outlines it and a soft shadow sits below. Every size is a share of the
card's shorter side, so it looks the same on any display. The shadow is one cached image; the rest is a few strokes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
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


#: The most a card's shadow can stretch and soften with a low sun (`lib/light.reach` tops out at 1.6, and `soften` is held here).
MAX_REACH, MAX_SOFT = 1.6, 2.6


def shadowMargin(width: float, height: float, style: Raised) -> float:
	"""How far the shadow can reach past the card, in scene units: the worst case, so the card's bounds never change with the sun."""
	short = min(width, height)
	return (style.shadowBlur*2*MAX_SOFT + style.shadowOffset*MAX_REACH)*short


def shadowKey(light=None, facing=None) -> tuple:
	"""What a built shadow depends on, in steps coarse enough that it is rebuilt a few times a day: the direction (15 degrees),
	the reach (0.1) and the softness (0.25). No light is the plain shadow straight down."""
	if light is None:
		return (0, 1.0, 1.0, 0.0)
	import math
	from LevityDash.lib import light as lightlib
	dx, dy = lightlib.lean(light, facing)
	angle = round(math.degrees(math.atan2(dy, dx))/15)*15
	reach = round(min(MAX_REACH, lightlib.reach(light))/0.1)*0.1
	soft = round(min(MAX_SOFT, lightlib.soften(light))/0.25)*0.25
	return (angle, round(reach, 2), round(soft, 2), 1.0)


def shadowImage(width: float, height: float, radius: float, style: Raised, scale: float = 1.0, corners: str = 'squircle', key: tuple = None) -> tuple[QImage, float]:
	"""The shadow as an image the size of the card plus a margin, and that margin in scene units. Draw it at the card's top left minus the margin.

	It is a stack of three layers (`lib/shadowstack.py`): a tight one, a middle one and a far one, each its own offset and blur, in one image.
	``key`` is :func:`shadowKey` (the sun's direction, reach and softness); without it the shadow falls straight down. The image is black at
	full strength; draw it with the light's `shadowStrength` as opacity."""
	import math
	from LevityDash.lib import shadowstack
	short = min(width, height)
	margin = shadowMargin(width, height, style)
	angle, reach, soft, _ = key or (90, 1.0, 1.0, 0.0)
	dirx, diry = math.cos(math.radians(angle)), math.sin(math.radians(angle))
	w, h = max(1, round((width + 2*margin)*scale)), max(1, round((height + 2*margin)*scale))
	total = np.zeros((h, w), np.float32)
	for layer in shadowstack.LAYERS:
		mask = QImage(w, h, QImage.Format_Alpha8)
		mask.fill(0)
		painter = QPainter(mask)
		painter.setRenderHint(QPainter.Antialiasing)
		painter.setPen(Qt.NoPen)
		painter.setBrush(QColor(255, 255, 255))
		shape = QPainterPath()
		drop = style.shadowOffset*short*reach*layer.scale
		corner.addCard(shape, QRectF((margin + dirx*drop)*scale, (margin + diry*drop)*scale, width*scale, height*scale), radius*scale, corners)
		painter.drawPath(shape)
		painter.end()
		raw = np.frombuffer(mask.constBits(), np.uint8).reshape(h, mask.bytesPerLine())[:, :w].astype(np.float32)/255
		total += np.clip(_blur(raw, max(1.0, style.shadowBlur*short*soft*layer.scale*scale)), 0, 1)*layer.weight
	alpha = np.ascontiguousarray((np.clip(total, 0, 1)*min(1.0, style.shadow*shadowstack.STRENGTH*0.8)*255 + .5).astype(np.uint8))
	rgba = np.zeros((h, w, 4), np.uint8)
	rgba[..., 3] = alpha                      # black, premultiplied: colour stays 0
	image = QImage(rgba.data, w, h, w*4, QImage.Format_RGBA8888_Premultiplied).copy()
	image.setDevicePixelRatio(scale)
	return image, margin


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
