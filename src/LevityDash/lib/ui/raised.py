"""Raised card faces: shadow, top-lit gradient, inner top line and a hairline edge (opt-in, `border.raised`).

The look cards had before macOS Big Sur: light comes from above, so the top of a card is a little lighter, a bright line
runs just inside the top edge, a dark hairline outlines it and a soft shadow sits below. Every size is a share of the
card's shorter side, so it looks the same on any display. The shadow (three soft layers, thrown by the sun) is one cached image; the rest is a few strokes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from LevityDash.lib import shadowstack
from LevityDash.lib.ui import corners as corner
from LevityDash.lib.ui import lens as lenses
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen

__all__ = ('Raised', 'Ceramic', 'Sunken', 'decode', 'encode', 'decodeSunken', 'encodeSunken', 'shadowImage', 'paintFace', 'PRESETS', 'shadowKey', 'shadowMargin',
           'lampKey', 'currentLamp', 'ceramicShadow', 'ceramicFace', 'sunkenFace', 'ceramicMargin', 'ceramicSide', 'plateau',
           'WELL_DEPTH')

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
	thickness: float = 48.0     # how thick a tile of lift 1 is, in board units; only seen in the angled view (`view: angled`)
	edge: str = 'flared'        # angled view: `flared`, a hard top edge and a side that sweeps out into the board; `curved`, the face rolls over too; `crisp`, a flat plate with a cut side
	coat: float = 1.0           # the see-through glaze over a light `flared` tile: 0 none, 1 a milky coat with the body's edge showing through
	spelled: bool = field(default=False, compare=False)    # `edge` was written: saved even at its default, so a `$edge` survives


@dataclass(frozen=True)
class Sunken:
	"""A well pressed into a face: dark along the lit side, bright along the far one."""
	shade: str = '#2c36502b'
	shine: str = '#fffffff2'
	depth: float = 1.0
	edge: str = 'flared'        # angled view: `flared`, a hard rim and a wall that sweeps into the floor; `curved`, the rim rolls in too; `crisp`, it is cut straight down
	lens: lenses.Lens | None = None   # a glass lens lying in the well (`lib/ui/lens.py`)
	spelled: bool = field(default=False, compare=False)    # as on `Ceramic`


_CERAMIC = ('shade', 'shine', 'lip', 'glaze', 'lift', 'thickness', 'edge', 'coat')
_SUNKEN = ('shade', 'shine', 'depth', 'edge', 'lens')
EDGES = ('flared', 'curved', 'crisp')

PRESETS = {
	'ceramic': Ceramic(),
	'soft': Raised(shadow=0.45),
	'classic': Raised(shadow=0.40, gradient=0.35, highlight=0.55, edge=0.45),
	'rim': Raised(highlight=0.55, edge=0.45),
}


def _colourOrNumber(where: str, key: str, value: Any, *numbers: str):
	if key in numbers:
		if float(value) < 0:
			raise ValueError(f'{where} {key} cannot be negative')
		return float(value)
	if key == 'edge':
		if str(value).casefold() not in EDGES:
			raise ValueError(f'{where} edge {value!r} is not one of {", ".join(EDGES)}')
		return str(value).casefold()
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
		return Ceramic(**{k: _colourOrNumber('raised', k, v, 'lift', 'thickness', 'coat') for k, v in rest.items()}, spelled='edge' in rest)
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
		if value == preset and not getattr(value, 'spelled', False):
			return name
	if isinstance(value, Ceramic):
		base = Ceramic()
		return {'style': 'ceramic', **{k: getattr(value, k) for k in _CERAMIC if getattr(value, k) != getattr(base, k) or (k == 'edge' and value.spelled)}}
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
	return Sunken(**{k: lenses.decode(v) if k == 'lens' else _colourOrNumber('sunken', k, v, 'depth') for k, v in value.items()}, spelled='edge' in value)


def encodeSunken(value: Sunken):
	base = Sunken()
	changed = {k: getattr(value, k) for k in _SUNKEN if getattr(value, k) != getattr(base, k) or (k == 'edge' and value.spelled)}
	if value.lens is not None:
		changed['lens'] = lenses.encode(value.lens)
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
	if style.edge == 'flared' and style.coat and lip.alphaF() > 0.5:      # a light glaze only: the same coat `plateau` gives a tile
		h, w = image.height(), image.width()
		y, x = np.mgrid[0:h, 0:w].astype(np.float32)
		r, squircle = _rounded(radius, width, height, corners)
		d, nx, ny = _sdf(x + 0.5, y + 0.5, width * scale / 2, height * scale / 2, width * scale / 2, height * scale / 2, r * scale, squircle)
		rgb, cover = np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32)      # premultiplied while it is built
		for colour, amount in _coat(np.minimum(d, 0), nx, ny, _COAT * unit * style.lift * scale, key, lip, False, style.coat):
			amount = np.clip(amount, 0, 1)
			rgb = rgb * (1 - amount[..., None]) + colour * amount[..., None]
			cover = cover * (1 - amount) + amount
		tint = rgb / np.maximum(cover, 1e-6)[..., None]
		cover = np.clip(cover + (np.random.default_rng(1).random((h, w), np.float32) - 0.5) * 0.12 * (cover > 0.02), 0, 1)      # half a level each way, against steps
		milk = _premultiplied(tint, cover)
		painter.save()
		painter.setClipPath(shape)
		painter.drawImage(QRectF(0, 0, w / scale, h / scale), milk)
		painter.restore()
	if lip.alpha():
		shift = _LIP * unit * style.lift * key[1]
		rim = shape.subtracted(shape.translated(-dx * shift, -dy * shift))
		painter.fillPath(rim, lip)
	painter.end()
	return image


def sunkenFace(width: float, height: float, radius: float, style: Sunken, shade: QColor, shine: QColor, unit: float,
               scale: float = 1.0, corners: str = 'squircle', key: tuple = None, floor: tuple = None, fill: QColor = None) -> QImage:
	"""The inset shading of a well: CSS `inset` box shadows, as one picture to draw over the fill. In the angled view
	`floor` is where the floor is seen from the opening, `(x, y)`, and `fill` the floor's colour: the wall between them."""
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
	if floor is not None and fill is not None:
		painter.setOpacity(1.0)
		if style.edge == 'crisp':
			wall = _wellWall(width, height, radius, floor, fill, shade, shine, scale, corners, key)
		else:
			wall = _wellBowl(width, height, radius, floor, fill, shade, shine, scale, corners, key, style.edge)
		if wall is not None:
			painter.drawImage(QRectF(0, 0, wall.width() / scale, wall.height() / scale), wall)
	painter.end()
	shadows.clipTo(image, scale, shape)
	return image


# -- the angled view: the sides of tiles and the walls of wells ----------------------------------------------------

#: How deep a well of `depth` 1 is seen to be, in board units.
WELL_DEPTH = 18.0


def _sdf(x: np.ndarray, y: np.ndarray, cx, cy, hw, hh, r, squircle: bool) -> tuple:
	"""Signed distance to a rounded rectangle (negative inside) and its outward normal, at the points x, y."""
	px, py = x - cx, y - cy
	qx, qy = np.abs(px) - (hw - r), np.abs(py) - (hh - r)
	ox, oy = np.maximum(qx, 0), np.maximum(qy, 0)
	if squircle:
		long = np.sqrt(np.sqrt(ox**4 + oy**4))
		gx, gy = ox**3, oy**3
	else:
		long = np.hypot(ox, oy)
		gx, gy = ox, oy
	distance = long + np.minimum(np.maximum(qx, qy), 0) - r
	straight = long <= 0
	gx = np.where(straight, (qx >= qy).astype(np.float32), gx)
	gy = np.where(straight, (qx < qy).astype(np.float32), gy)
	norm = np.hypot(gx, gy) + 1e-9
	return distance, np.copysign(gx / norm, px), np.copysign(gy / norm, py)


def _rounded(radius: float, width: float, height: float, corners: str) -> tuple[float, bool]:
	squircle = corners != 'round'
	return min(radius * (1.25 if squircle else 1.0), width / 2, height / 2), squircle


def _smooth(a: float, b: float, x: np.ndarray) -> np.ndarray:
	t = np.clip((x - a) / (b - a), 0, 1)
	return t * t * (3 - 2 * t)


def _rgb(colour: QColor) -> np.ndarray:
	return np.array((colour.redF(), colour.greenF(), colour.blueF()), np.float32)


def _premultiplied(rgb: np.ndarray, alpha: np.ndarray) -> QImage:
	h, w = alpha.shape
	out = np.zeros((h, w, 4), np.uint8)
	out[..., :3] = np.clip(rgb * alpha[..., None] * 255 + 0.5, 0, 255).astype(np.uint8)[..., ::-1]
	out[..., 3] = np.clip(alpha * 255 + 0.5, 0, 255).astype(np.uint8)
	return QImage(out.data, w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


def _sideColour(k: np.ndarray, nx: np.ndarray, ny: np.ndarray, face: QColor, shade: QColor, lip: QColor, key: tuple) -> np.ndarray:
	"""The glazed edge: `k` 0 at the face to 1 at the board, lit by the lamp the shadows fall away from."""
	dx, dy = _direction(key)
	lit = np.clip(-(nx * dx + ny * dy), -1, 1) * 0.5 + 0.5
	base, dark, light = _rgb(face), _rgb(shade), _rgb(lip)
	night = face.lightnessF() < 0.5     # a dark glaze would sink into the dark ground: less darker, more caught light
	strength = min(1.4, shade.alphaF() / 0.17)
	amount = (0.04 + 0.2 * (1 - lit) if night else 0.14 + 0.24 * (1 - lit)) + 0.08 * _smooth(0.55, 1.0, k)
	turned = _smooth(0.02, 0.3, k)          # the face turns into the side over a soft round
	rgb = base + (dark - base) * (amount * strength * turned)[..., None]
	if night:
		rgb = rgb + (light - rgb) * (lip.alphaF() * (0.55 + 1.0 * lit) * turned * (1 - 0.55 * k))[..., None]
	# the thin line of light caught where the glaze turns, and a faint one bounced up at the foot
	full = min(1.0, lip.alphaF() * (2.4 if night else 1.0))
	line = np.exp(-((k - 0.17) / 0.075)**2) * (0.35 + 0.65 * lit) * 0.95 * full
	foot = np.exp(-((k - 0.9) / 0.07)**2) * 0.18 * full * (1 - lit)
	return rgb + (light - rgb) * (line + foot)[..., None]


def ceramicSide(width: float, height: float, radius: float, back: tuple, face: QColor, shade: QColor, lip: QColor,
                scale: float = 1.0, corners: str = 'squircle', key: tuple = None) -> tuple[QImage, QRectF]:
	"""The side of a tile: its outline swept from the face (0, 0, width, height) back to `back` (x, y, width, height), as
	one picture and where to draw it. The face itself is left to the fill; a little is painted under its edge."""
	key = key or lampKey()
	bx, by, bw, bh = back
	left, top = min(0.0, bx) - 2 / scale, min(0.0, by) - 2 / scale
	right, bottom = max(width, bx + bw) + 2 / scale, max(height, by + bh) + 2 / scale
	scale = min(scale, math.sqrt(4_000_000 / max((right - left) * (bottom - top), 1e-6)))
	w, h = max(1, math.ceil((right - left) * scale)), max(1, math.ceil((bottom - top) * scale))
	r, squircle = _rounded(radius, width, height, corners)
	faceBox = np.array(((width / 2 - left), (height / 2 - top), width / 2, height / 2), np.float32) * scale
	backBox = np.array(((bx + bw / 2 - left), (by + bh / 2 - top), bw / 2, bh / 2), np.float32) * scale
	r *= scale
	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	x, y = x + 0.5, y + 0.5
	# only the band outside (and just inside) the face is worked out
	d0 = _sdf(x, y, *faceBox, r, squircle)[0]
	band = d0 > -max(4.0, 0.15 * r)
	x, y, d0 = x[band], y[band], d0[band]
	steps = int(min(48, max(6, math.hypot(*(backBox - faceBox)[:2]) * 0.8 + 2)))
	nearest, k = d0.copy(), np.zeros_like(d0)
	entered = d0 <= 0.0
	before = d0
	for i in range(1, steps + 1):
		t = i / steps
		d = _sdf(x, y, *(faceBox + (backBox - faceBox) * t), r, squircle)[0]
		into = ~entered & (d <= 0)
		k[into] = (i - 1 + before[into] / (before[into] - d[into])) / steps
		entered |= into
		closer = ~entered & (d < nearest)
		k[closer] = t
		nearest = np.minimum(nearest, d)
		before = d
	_, nx, ny = _sdf(x, y, *(faceBox[:, None] + (backBox - faceBox)[:, None] * k), r, squircle)
	alpha = np.zeros((h, w), np.float32)
	alpha[band] = np.clip(0.5 - nearest, 0, 1)
	rgb = np.zeros((h, w, 3), np.float32)
	rgb[band] = _sideColour(k, nx, ny, face, shade, lip, key)
	return _premultiplied(rgb, alpha), QRectF(left, top, w / scale, h / scale)


def _wellWall(width: float, height: float, radius: float, floor: tuple, fill: QColor, shade: QColor, shine: QColor,
              scale: float, corners: str, key: tuple) -> 'QImage | None':
	"""The inner wall of a well in the angled view: the part of the opening the floor, seen `floor` away, does not cover."""
	fx, fy = floor
	if not (fx or fy):
		return None
	w, h = max(1, math.ceil(width * scale)), max(1, math.ceil(height * scale))
	r, squircle = _rounded(radius, width, height, corners)
	r *= scale
	cx, cy, hw, hh = (v * scale for v in (width / 2, height / 2, width / 2, height / 2))
	fx, fy = fx * scale, fy * scale
	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	x, y = x + 0.5, y + 0.5
	seen = _sdf(x, y, cx + fx, cy + fy, hw, hh, r, squircle)[0]
	band = seen > -1.0
	alpha = np.zeros((h, w), np.float32)
	alpha[band] = np.clip(seen[band] + 0.5, 0, 1)
	x, y = x[band], y[band]
	# how far down the wall: 0 at the rim, 1 where it meets the floor
	rim = -_sdf(x, y, cx, cy, hw, hh, r, squircle)[0]
	gap = np.maximum(seen[band], 0)
	k = np.clip(rim / np.maximum(rim + gap, 1e-6), 0, 1)
	_, nx, ny = _sdf(x, y, cx + fx * k, cy + fy * k, hw, hh, r, squircle)
	dx, dy = _direction(key)
	lit = np.clip(nx * dx + ny * dy, -1, 1) * 0.5 + 0.5      # the wall faces inward: the far side from the lamp is lit
	base, dark, light = _rgb(fill), _rgb(shade), _rgb(shine)
	strength = min(1.4, shade.alphaF() / 0.17)
	amount = (0.08 + 0.2 * (1 - lit) + 0.06 * k) * strength
	rgb = base + (dark - base) * amount[:, None]
	line = (np.exp(-((k - 0.1) / 0.1)**2) * lit * 0.6 * shine.alphaF())[:, None]
	full = np.zeros((h, w, 3), np.float32)
	full[band] = rgb + (light - rgb) * line
	return _premultiplied(full, alpha)


# The curved edge (`edge: curved`): the board swells up into the tile, with no line anywhere. The surface is followed from
# the face down through level after level of its outline, each a little wider and a little further back; a pixel shows the
# first level it falls inside of, and is lit by how that point leans.
# The flared edge (`edge: flared`) is followed the same way: the face stays flat up to a hard edge, and only the foot curves.

#: Where the shoulder ends and the foot begins, as shares of the way down the profile.
_SHOULDER, _FOOT = 0.55, 0.62
#: How far in from the outline the face starts to roll over, and how far out the foot runs, in board units at lift 1.
_ROLL, _FLARE = 17.0, 5.0
#: How high the lamp stands, for the shading of a curved edge.
_LAMP_HEIGHT = math.radians(50)
#: The flared edge: how far out the foot sweeps, and how steep the side is right under the hard edge.
_SWEEP, _STEEP = 17.0, math.radians(68)
#: How far in from its edge a flared tile's face glows, in board units.
_BODY, _THROUGH, _COOL, _COAT = (196, 202, 222), (255, 214, 190), (214, 226, 250), 12.0


def _flared(t):
	"""`_profile` for the flared edge: no roll, a side that starts steep under the edge and eases out flat into the board."""
	t = np.asarray(t, np.float32)
	down = t * (math.pi / 2)
	return np.full_like(t, -1.0), 1 - np.cos(down), np.sin(down), (1 - t) * _STEEP


def _profile(t):
	"""A point `t` (0 the face, 1 the board) down the curved edge: (roll, flare, depth, lean). `roll` is -1 where the face
	starts to bend and 0 at the outline, `flare` 0 to 1 past it, `depth` 0 to 1, `lean` the normal's angle
	from straight up. The foot keeps the wall's: it fades out there, and light caught on the way would be a bright fringe."""
	t = np.asarray(t, np.float32)
	over = np.clip(t / _SHOULDER, 0, 1) * (math.pi / 2)
	out = np.clip((t - _FOOT) / (1 - _FOOT), 0, 1) * (math.pi / 2)
	wall = np.clip((t - _SHOULDER) / (_FOOT - _SHOULDER), 0, 1)
	return np.sin(over) - 1, 1 - np.cos(out), 0.62 * (1 - np.cos(over)) + 0.1 * wall + 0.28 * np.sin(out), (over / (math.pi / 2))**1.45 * (math.pi / 2)


def _lean(nx: np.ndarray, ny: np.ndarray, lean: np.ndarray, key: tuple) -> np.ndarray:
	"""How much more (or less) light a point leaning `lean` toward (nx, ny) gets than the flat face; the face is 0."""
	dx, dy = _direction(key)
	toward = -(nx * dx + ny * dy)
	return np.sin(lean) * toward * math.cos(_LAMP_HEIGHT) + (np.cos(lean) - 1) * math.sin(_LAMP_HEIGHT)


def _firstLevel(x, y, box, step, grow, r, squircle: bool, levels: int, inside: bool) -> tuple:
	"""Follow the levels `box(t)`, `grow(t)` wider, and find where each pixel first falls inside (or outside) one: `t` there,
	and how far the nearest level is where none is met."""
	def at(t):
		d = _sdf(x, y, *box(t), max(r, 0.0), squircle)[0] - grow(t)
		return d if inside else -d
	before = at(0.0)
	nearest, found = before.copy(), before <= 0
	t = np.zeros_like(before)
	for i in range(1, levels + 1):
		d = at(i * step)
		into = ~found & (d <= 0)
		t[into] = (i - 1 + before[into] / np.maximum(before[into] - d[into], 1e-6)) * step
		found |= into
		closer = ~found & (d < nearest)
		t[closer] = i * step
		nearest = np.minimum(nearest, d)
		before = d
	return t, nearest


def _coat(inside: np.ndarray, nx: np.ndarray, ny: np.ndarray, deep: float, key: tuple, lip: QColor, night: bool, strength: float = 1.0) -> list:
	"""A see-through glaze over the body, as (colour, alpha) layers bottom to top. `inside` is minus the way in from the
	edge and `deep` how deep the glaze lies there, both in pixels. The body's own rounded edge shows through it, and light
	that went in on the lit side comes out warm on the far one."""
	dx, dy = _direction(key)
	way = np.clip(-inside / deep, 0, 8)
	turn = nx * dx + ny * dy
	away, toward = np.clip(0.5 + 0.5 * turn, 0, 1), np.clip(0.5 - 0.5 * turn, 0, 1)
	k = min(strength, 1.5) * (0.14 if night else 1.0)
	thin = np.clip(1 - way, 0, 1)
	return [
		(_rgb(QColor(*_BODY)), (0.0 if night else 0.3 * k) * np.exp(-((way - 1.15) / np.where(way < 1.15, 0.45, 1.5)) ** 2) * (0.25 + 0.75 * away)),
		(_rgb(lip), k * lip.alphaF() * 0.75 * np.exp(-way / 2.2) * (1 - 0.65 * np.exp(-((way - 1.15) / 0.7) ** 2))),
		(_rgb(QColor(*_THROUGH)), k * 0.5 * thin ** 1.2 * away ** 2),
		(_rgb(QColor(*_COOL)), k * 0.45 * thin ** 1.3 * toward ** 2),
		(_rgb(lip), k * lip.alphaF() * 0.7 * np.exp(-((way - 0.4) / 0.18) ** 2) * toward ** 2),
	]


def plateau(width: float, height: float, radius: float, back: tuple, face: QColor, shade: QColor, lip: QColor, glaze: QColor,
            unit: float, scale: float = 1.0, corners: str = 'squircle', key: tuple = None, edge: str = 'curved', coat: float = 1.0) -> tuple[QImage, QRectF]:
	"""A whole ceramic tile with a curved or flared edge in the angled view, face and side in one picture, and where to draw it."""
	key = key or lampKey()
	dx, dy = _direction(key)
	bx, by, bw, bh = back
	r, squircle = _rounded(radius, width, height, corners)
	flared = edge == 'flared'
	profile = _flared if flared else _profile
	roll, flare = min(_ROLL * unit, 0.8 * r, 0.3 * min(width, height)), _FLARE * unit
	if flared:
		roll, flare = 0.0, _SWEEP * unit
	left, top = min(0.0, bx) - flare - 2 / scale, min(0.0, by) - flare - 2 / scale
	right, bottom = max(width, bx + bw) + flare + 2 / scale, max(height, by + bh) + flare + 2 / scale
	scale = min(scale, math.sqrt(4_000_000 / max((right - left) * (bottom - top), 1e-6)))
	w, h = max(1, math.ceil((right - left) * scale)), max(1, math.ceil((bottom - top) * scale))
	front = np.array((width / 2 - left, height / 2 - top, width / 2, height / 2), np.float32) * scale
	behind = np.array((bx + bw / 2 - left, by + bh / 2 - top, bw / 2, bh / 2), np.float32) * scale
	r, roll, flare = r * scale, roll * scale, flare * scale
	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	x, y = x + 0.5, y + 0.5
	# the face, glaze and all
	base = np.broadcast_to(_rgb(face), (h, w, 3)).copy()
	if glaze.alpha():
		half = (front[2] * abs(dx) + front[3] * abs(dy))
		along = (((x - front[0]) * dx + (y - front[1]) * dy) / half * -0.5 + 0.5)
		amount = np.clip(1 - along / 0.55, 0, 1) * glaze.alphaF()
		base += (_rgb(glaze) - base) * amount[..., None]
	alpha = np.ones((h, w), np.float32)
	inside = _sdf(x, y, *front, r, squircle)[0]
	if flared and coat:
		_, fx, fy = _sdf(x, y, *front, r, squircle)
		for colour, amount in _coat(np.minimum(inside, 0), fx, fy, _COAT * unit * scale, key, lip, face.lightnessF() < 0.5, coat):
			base += (colour - base) * np.clip(amount, 0, 1)[..., None]
		base += (np.random.default_rng(1).random((h, w, 1), np.float32) - 0.5) / 255      # so the slow glow shows no steps
	band = inside > -roll - 1.5
	x, y = x[band], y[band]
	box = lambda t: front + (behind - front) * float(profile(t)[2])
	grow = lambda t: float(profile(t)[0]) * roll + float(profile(t)[1]) * flare
	levels = int(min(56, max(12, (math.hypot(*(behind - front)[:2]) + (flare if flared else roll)) * 0.9)))
	t, nearest = _firstLevel(x, y, box, 1 / levels, grow, r, squircle, levels, True)
	_, out, depth, lean = profile(t)
	_, nx, ny = _sdf(x, y, *(front[:, None] + (behind - front)[:, None] * depth), r, squircle)
	light = _lean(nx, ny, lean, key)
	if flared:
		light *= np.clip(_sdf(x, y, *front, r, squircle)[0] + 0.5, 0, 1)      # flat up to the edge, which is antialiased here
	night = face.lightnessF() < 0.5
	strength = min(1.4, shade.alphaF() / 0.17) * key[2]
	foot = out if flared else np.clip((t - _FOOT) / (1 - _FOOT), 0, 1)
	away = np.clip(0.5 + 0.8 * (nx * dx + ny * dy), 0, 1)      # the side turned from the lamp sinks into its own shadow; the lit one does not
	dark = (0.17 if not night else 0.3) * np.clip(-light, 0, None) * (0.5 + 0.5 * away) + (0.1 if not night else 0.2) * _smooth(0.3, 1.0, depth) * away
	if flared:      # the sweep shades itself: darkest right under the edge, nothing left of it where it meets the board
		dark = (0.36 if not night else 0.55) * np.clip(-light, 0, None) * (0.7 + 0.3 * away)
	shine = np.clip(light, 0, None) / (1 - math.sin(_LAMP_HEIGHT))
	colour = base[band]
	colour += (_rgb(shade) - colour) * np.clip(dark * strength, 0, 1)[:, None]
	colour += (_rgb(lip) - colour) * np.clip(shine * lip.alphaF() * (0.7 if night else 0.9), 0, 1)[:, None]
	base[band] = colour
	alpha[band] = np.clip(0.5 - nearest, 0, 1) * (1 - _smooth(0.0, 0.85, foot))
	return _premultiplied(base, alpha), QRectF(left, top, w / scale, h / scale)


def _wellBowl(width: float, height: float, radius: float, floor: tuple, fill: QColor, shade: QColor, shine: QColor,
              scale: float, corners: str, key: tuple, edge: str = 'curved') -> 'QImage | None':
	"""The inside of a well with a curved or flared edge in the angled view: the rim rolls in and the wall bends out into the floor."""
	fx, fy = floor
	if not (fx or fy):
		return None
	w, h = max(1, math.ceil(width * scale)), max(1, math.ceil(height * scale))
	r, squircle = _rounded(radius, width, height, corners)
	r *= scale
	front = np.array((width / 2, height / 2, width / 2, height / 2), np.float32) * scale
	shift = np.array((fx * scale, fy * scale, 0, 0), np.float32)
	bend = min(1.6 * math.hypot(*shift[:2]), 0.7 * r)
	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	x, y = x + 0.5, y + 0.5
	band = _sdf(x, y, *(front + shift), r, squircle)[0] > -(2.7 if edge == 'flared' else 1.6) * bend - 1.5
	x, y = x[band], y[band]
	# the tile's profile upside down: outlines get narrower on the way down
	flared = edge == 'flared'
	profile = _flared if flared else _profile
	sweep = min(2.6 * bend, 0.3 * min(width, height) * scale) if flared else bend
	box = lambda t: front + shift * float(profile(t)[2])
	grow = lambda t: -(float(profile(t)[0]) + 1) * 0.35 * bend - float(profile(t)[1]) * sweep
	levels = int(min(40, max(10, 2.4 * bend)))
	t, _ = _firstLevel(x, y, box, 1 / levels, grow, r, squircle, levels, False)
	_, out, depth, lean = profile(t)
	_, nx, ny = _sdf(x, y, *(front[:, None] + shift[:, None] * depth), r, squircle)
	light = _lean(-nx, -ny, lean, key)
	strength = min(1.4, shade.alphaF() / 0.17) * key[2]
	dark = np.clip((0.34 if flared else 0.16) * np.clip(-light, 0, None) * strength, 0, 1)
	bright = np.clip(np.clip(light, 0, None) / (1 - math.sin(_LAMP_HEIGHT)) * shine.alphaF() * (0.8 if flared else 0.5), 0, 1)
	bend = 1 - _smooth(0.0, 1.0, out if flared else np.clip((t - _FOOT) / (1 - _FOOT), 0, 1))     # out into the floor
	dark, bright = dark * bend, bright * bend
	# as a layer over the fill and its inset shading: darker by `dark`, then lighter by `bright`
	alpha = np.zeros((h, w), np.float32)
	rgb = np.zeros((h, w, 3), np.float32)
	cover = 1 - (1 - dark) * (1 - bright)
	alpha[band] = cover
	rgb[band] = (_rgb(shade) * (dark * (1 - bright))[:, None] + _rgb(shine) * bright[:, None]) / np.maximum(cover, 1e-6)[:, None]
	return _premultiplied(rgb, alpha)
