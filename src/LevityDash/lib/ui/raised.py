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

__all__ = ('Raised', 'Ceramic', 'Sunken', 'decode', 'encode', 'decodeSunken', 'encodeSunken', 'shadowImage', 'paintFace', 'PRESETS', 'shadowKey', 'shadowMargin',
           'lampKey', 'currentLamp', 'ceramicShadow', 'ceramicFace', 'sunkenFace', 'ceramicMargin')

_FIELDS = {'shadow': 'shadow', 'shadow-blur': 'shadowBlur', 'shadow-offset': 'shadowOffset', 'gradient': 'gradient', 'highlight': 'highlight', 'edge': 'edge'}


@dataclass(frozen=True)
class Raised:
	shadow: float = 0.0          # strength of the shadow, 0 off
	shadowBlur: float = 0.05     # blur radius, share of the short side
	shadowOffset: float = 0.03   # how far it drops, share of the short side
	gradient: float = 0.0        # lighter top / darker bottom
	highlight: float = 0.0       # bright line inside the top edge
	edge: float = 0.0            # dark hairline


@dataclass(frozen=True)
class Ceramic:
	"""A tile standing off the board. Colours are as written (`$tokens` allowed); their alpha is the strength."""
	shade: str = '#2c36502b'    # the three dark layers, away from the light
	shine: str = '#fffffff2'    # the two light layers, toward the light
	lip: str = '#fffffff2'      # a thin bright line inside the edge the light bounces back onto
	glaze: str = '#ffffffbf'    # a gradient over the face, fading from the far corner
	lift: float = 1.0           # how far it stands off: 1 a tile, 0.38 a small thing on one


@dataclass(frozen=True)
class Sunken:
	"""A well pressed into a face: dark along the lit side, bright along the far one."""
	shade: str = '#2c36502b'
	shine: str = '#fffffff2'
	depth: float = 1.0


_CERAMIC = ('shade', 'shine', 'lip', 'glaze', 'lift')
_SUNKEN = ('shade', 'shine', 'depth')

PRESETS = {
	'ceramic': Ceramic(),
	'soft': Raised(shadow=0.45),
	'classic': Raised(shadow=0.40, gradient=0.35, highlight=0.55, edge=0.45),
	'rim': Raised(highlight=0.55, edge=0.45),
}


def _colourOrNumber(where: str, key: str, value: Any, number: str):
	if key == number:
		if float(value) < 0:
			raise ValueError(f'{where} {key} cannot be negative')
		return float(value)
	if not isinstance(value, str) or not value.strip():
		raise ValueError(f'{where} {key} is a colour, not {value!r}')
	return value.strip()


def decode(value: Any) -> 'Raised | Ceramic | None':
	if value in (None, False, '', 'off', 'none', 'false'):
		return None
	if isinstance(value, str):
		if value.casefold() not in PRESETS:
			raise ValueError(f'raised {value!r} is not one of {", ".join(PRESETS)}')
		return PRESETS[value.casefold()]
	if not isinstance(value, dict):
		raise ValueError(f'raised is a name or a mapping, not {value!r}')
	if str(value.get('style', '')).casefold() == 'ceramic':
		rest = {k: v for k, v in value.items() if k != 'style'}
		for key in rest:
			if key not in _CERAMIC:
				raise ValueError(f'raised ceramic has no key {key!r} (one of {", ".join(_CERAMIC)})')
		return Ceramic(**{k: _colourOrNumber('raised', k, v, 'lift') for k, v in rest.items()})
	if 'style' in value:
		raise ValueError(f'raised style {value["style"]!r} is not ceramic')
	fields = {}
	for key, number in value.items():
		if key not in _FIELDS:
			raise ValueError(f'raised has no key {key!r} (one of {", ".join(_FIELDS)})')
		if float(number) < 0:
			raise ValueError(f'raised {key} cannot be negative')
		fields[_FIELDS[key]] = float(number)
	return Raised(**fields)


def encode(value: 'Raised | Ceramic'):
	for name, preset in PRESETS.items():
		if value == preset:
			return name
	if isinstance(value, Ceramic):
		base = Ceramic()
		return {'style': 'ceramic', **{k: getattr(value, k) for k in _CERAMIC if getattr(value, k) != getattr(base, k)}}
	default = Raised()
	return {key: getattr(value, attr) for key, attr in _FIELDS.items() if getattr(value, attr) != getattr(default, attr)}


def decodeSunken(value: Any) -> Sunken | None:
	if value in (None, False, '', 'off', 'none', 'false'):
		return None
	if value is True or (isinstance(value, str) and value.casefold() in ('true', 'on', 'sunken')):
		return Sunken()
	if not isinstance(value, dict):
		raise ValueError(f'sunken is true or a mapping, not {value!r}')
	for key in value:
		if key not in _SUNKEN:
			raise ValueError(f'sunken has no key {key!r} (one of {", ".join(_SUNKEN)})')
	return Sunken(**{k: _colourOrNumber('sunken', k, v, 'depth') for k, v in value.items()})


def encodeSunken(value: Sunken):
	base = Sunken()
	changed = {k: getattr(value, k) for k in _SUNKEN if getattr(value, k) != getattr(base, k)}
	return changed or True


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


# -- ceramic and sunken -------------------------------------------------------------------------------------------
# All lengths are the mockup's, in board units (1/900 of the dashboard's height); `unit` is one of them in scene units.

#: The lamp at night, or when the sun is too low to say anything: from the top left (degrees the shadow falls, clockwise from the right).
LAMP_ANGLE, LAMP_REACH = 55.0, 0.8
#: The most the sun stretches a ceramic shadow, so a card's bounds never change.
MAX_CERAMIC_REACH = 1.6
_DARK = ((1.0, 1.0, 0.9), (4.0, 4.5, 0.9), (16.0, 17.0, 1.0))     # (distance, sigma, share of the shade's alpha)
_LIGHT = ((1.5, 1.5, 1.0), (5.0, 5.0, 1.0))
_INSET = ((-3.0, 3.0, 'shine', 1.0), (1.0, 1.0, 'shade', 0.8), (3.0, 3.5, 'shade', 1.15))   # bottom to top
_LIP = 1.2


def lampKey(light=None, facing: float = None) -> tuple[float, float, float]:
	"""(degrees the shadow falls, reach, strength) for the ceramic looks: the sun's lean while it is up, a fixed low
	lamp from the top left at night. In steps coarse enough that a picture is rebuilt only a few times a day."""
	if light is None:
		return LAMP_ANGLE, LAMP_REACH, 1.0
	from LevityDash.lib import light as lightlib
	if light.body in ('moon', 'none') or (light.body == 'sun' and light.altitude < 4.0):
		return LAMP_ANGLE, LAMP_REACH, 1.0
	angle, _, _ = shadowKey(light, facing)
	reach = max(0.7, min(MAX_CERAMIC_REACH, lightlib.reach(light)))
	strength = 1.0 if light.body == 'fixed' else 1.0 - 0.35 * lightlib.overcast()
	return angle, round(reach, 1), round(strength * 20) / 20


def currentLamp() -> tuple[float, float, float]:
	"""`lampKey` for the light and facing as they are now: one lamp for everything that casts a shadow."""
	from LevityDash.lib import light as lightlib, facing as facinglib
	light = lightlib.current()
	try:
		bearing = facinglib.resolveFacing(default=None) if light.body != 'fixed' else None
	except facinglib.FacingError:
		bearing = None
	return lampKey(light, bearing)


def ceramicMargin(style: Ceramic, unit: float) -> float:
	"""How far past the card the ceramic shadow can ever reach."""
	far, sigma, _ = _DARK[-1]
	return unit * style.lift * (far * MAX_CERAMIC_REACH + sigma * shadowstack.EXTENT)


def _direction(key: tuple) -> tuple[float, float]:
	angle = math.radians(key[0])
	return math.cos(angle), math.sin(angle)


def _cardPath(rect: QRectF, radius: float, corners: str) -> QPainterPath:
	path = QPainterPath()
	corner.addCard(path, rect, radius, corners)
	return path


def ceramicShadow(width: float, height: float, radius: float, style: Ceramic, shade: QColor, shine: QColor, unit: float,
                  scale: float = 1.0, corners: str = 'squircle', key: tuple = None, others: list = ()) -> tuple[QImage, QRectF]:
	"""The dark and light layers round a ceramic card whose top left is (0, 0), as one picture and where to draw it."""
	from LevityDash.lib.ui import shadows
	key = key or lampKey()
	dx, dy = _direction(key)
	reach, strength, u = key[1], key[2], unit * style.lift
	shape = _cardPath(QRectF(0, 0, width, height), radius, corners)
	parts = []
	for colour, table, way in ((shade, _DARK, 1), (shine, _LIGHT, -1)):
		if colour.alphaF() <= 0 or u <= 0:
			continue
		layers = tuple(shadowstack.Layer(way * dx * far * reach * u, way * dy * far * reach * u, sigma * u, share * colour.alphaF())
		               for far, sigma, share in table)
		parts.append(shadows.stackImage(shape, layers, scale, colour=colour, strength=strength))
	if not parts:
		image = QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(0)
		return image, QRectF(0, 0, 0, 0)
	bounds = parts[0][1]
	for _, box in parts[1:]:
		bounds = bounds.united(box)
	used = max(p[0].width() / p[1].width() for p in parts)
	out = QImage(max(1, math.ceil(bounds.width() * used)), max(1, math.ceil(bounds.height() * used)), QImage.Format.Format_ARGB32_Premultiplied)
	out.fill(0)
	painter = QPainter(out)
	painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
	painter.scale(used, used)
	painter.translate(-bounds.topLeft())
	for image, box in parts:
		painter.drawImage(box, image)
	painter.end()
	bounds = QRectF(bounds.left(), bounds.top(), out.width() / used, out.height() / used)
	seam = 1.0 / scale
	inside = _cardPath(QRectF(seam, seam, width - 2 * seam, height - 2 * seam), max(0.0, radius - seam), corners)
	for hole in (inside, *others):
		shadows.knockOut(out, bounds, hole)
	return out, bounds


def _faceImage(width: float, height: float, scale: float) -> tuple[QImage, float]:
	scale = min(scale, math.sqrt(4_000_000 / max(width * height, 1e-6)))
	image = QImage(max(1, math.ceil(width * scale)), max(1, math.ceil(height * scale)), QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(0)
	return image, scale


def ceramicFace(width: float, height: float, radius: float, style: Ceramic, lip: QColor, glaze: QColor, unit: float,
                scale: float = 1.0, corners: str = 'squircle', key: tuple = None) -> QImage:
	"""What goes over a ceramic card's fill: the glaze, fading from the far corner, and the bright lip on the far edge."""
	key = key or lampKey()
	dx, dy = _direction(key)
	image, scale = _faceImage(width, height, scale)
	shape = _cardPath(QRectF(0, 0, width, height), radius, corners)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.scale(scale, scale)
	if glaze.alpha():
		half = (width * abs(dx) + height * abs(dy)) / 2
		centre = QRectF(0, 0, width, height).center()
		grad = QLinearGradient(centre.x() + dx * half, centre.y() + dy * half, centre.x() - dx * half, centre.y() - dy * half)
		clear = QColor(glaze)
		clear.setAlpha(0)
		grad.setColorAt(0, glaze)
		grad.setColorAt(0.55, clear)
		painter.fillPath(shape, grad)
	if lip.alpha():
		shift = _LIP * unit * style.lift * key[1]
		rim = shape.subtracted(shape.translated(-dx * shift, -dy * shift))
		painter.fillPath(rim, lip)
	painter.end()
	return image


def sunkenFace(width: float, height: float, radius: float, style: Sunken, shade: QColor, shine: QColor, unit: float,
               scale: float = 1.0, corners: str = 'squircle', key: tuple = None) -> QImage:
	"""The inset shading of a well: CSS `inset` box shadows, as one picture to draw over the fill."""
	from LevityDash.lib.ui import shadows
	key = key or lampKey()
	dx, dy = _direction(key)
	reach, strength, u = key[1], key[2], unit * style.depth
	image, scale = _faceImage(width, height, scale)
	rect = QRectF(0, 0, width, height)
	shape = _cardPath(rect, radius, corners)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
	painter.scale(scale, scale)
	for far, sigma, which, share in _INSET:
		colour = shine if which == 'shine' else shade
		alpha = min(1.0, colour.alphaF() * share * strength)
		if alpha <= 0 or u <= 0:
			continue
		offset, blur = far * reach * u, sigma * u
		pad = abs(offset) + blur * shadowstack.EXTENT + 2 / scale
		small = min(scale, shadows.BLUR_PX / max(blur, 1e-6))
		grown = rect.adjusted(-2 * pad, -2 * pad, 2 * pad, 2 * pad)   # wide enough that the blur never sees the picture's own edge
		ring = QPainterPath()
		ring.setFillRule(Qt.FillRule.OddEvenFill)
		ring.addRect(grown)
		ring.addPath(shape.translated(dx * offset, dy * offset))
		layer = shadows._layerImage(ring, shadowstack.Layer(0, 0, blur, 1.0), grown, small, colour)
		painter.setOpacity(alpha)
		painter.drawImage(grown, layer)
	painter.end()
	shadows.clipTo(image, scale, shape)
	return image
