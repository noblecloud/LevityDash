"""The weather icon of a gooey clock (`text-effect: {style: goo, icon: true}`): the current condition as extra parts of the
text's own goo, left of its first letter and joined to it by a neck, so it is one liquid with the time: the same field,
light and shadow, and the same melt when the minute changes. Every part has its own colour, and the colours run into
each other along the neck (`paint`).

Every size is a share of the text's height. The icon sits level with the colon's middle and slides along until its
nearest point is `gap` from the letter, whatever shape that letter is, so it may well run off the screen's left edge."""
from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPainterPathStroker, QTransform

from LevityDash.lib.ui.text_effect import ICON_KINDS as KINDS

__all__ = ['KINDS', 'IconGoo', 'kindOf', 'join', 'paint']

SUN, CLOUD, DARK, RAIN, STAR, BOLT, SNOW, MIST = '#ffbf3f', '#e6ecf7', '#c2cee4', '#6fc3ff', '#cfd8ff', '#ffd84a', '#f4faff', '#d5dcea'

#: Path booleans flatten curves drawn at unit size, so the shapes are made this much larger and scaled down.
K = 1000.0

#: Words a source that names its conditions uses, first match wins (`thunderstorm`, `possibly-rainy-day`, `partly-cloudy-night`).
_WORDS = (('thunder', 'storm'), ('snow', 'snow'), ('sleet', 'snow'), ('hail', 'snow'), ('rain', 'rain'), ('drizzle', 'rain'), ('shower', 'rain'),
          ('fog', 'fog'), ('mist', 'fog'), ('haze', 'fog'), ('partly', 'partly'), ('cloud', 'cloud'), ('overcast', 'cloud'), ('clear', 'clear'), ('sun', 'clear'))


def kindOf(value, night: bool = False) -> Optional[str]:
	"""Which icon a condition is: a WMO weather code (a number) or a condition's name. None for no reading, or a code nobody knows."""
	if value is None or isinstance(value, bool):
		return None
	kind = None
	try:
		code = int(float(value))
	except (TypeError, ValueError, OverflowError):
		text = str(value).strip().lower()
		if text in KINDS:
			return text
		kind = next((k for word, k in _WORDS if word in text), None)
	else:
		if code in (0, 1):
			kind = 'clear'
		elif code == 2:
			kind = 'partly'
		elif code == 3:
			kind = 'cloud'
		elif code in (45, 48):
			kind = 'fog'
		elif 51 <= code <= 67 or 80 <= code <= 82:
			kind = 'rain'
		elif 71 <= code <= 77 or code in (85, 86):
			kind = 'snow'
		elif 95 <= code <= 99:
			kind = 'storm'
	return f'{kind}-night' if night and kind in ('clear', 'partly') else kind


# -- the shapes, in a box about 1 tall --

def _big(path: QPainterPath) -> QPainterPath:
	return QTransform().scale(K, K).map(path)


def _circle(x: float, y: float, r: float) -> QPainterPath:
	path = QPainterPath()
	path.addEllipse(QPointF(x * K, y * K), r * K, r * K)
	return path


def _stroke(path: QPainterPath, width: float) -> QPainterPath:
	stroker = QPainterPathStroker()
	stroker.setWidth(width * K)
	stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
	stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
	return stroker.createStroke(path)


def _pill(x1: float, y1: float, x2: float, y2: float, width: float) -> QPainterPath:
	path = QPainterPath(QPointF(x1 * K, y1 * K))
	path.lineTo(x2 * K, y2 * K)
	return _stroke(path, width)


def _union(*paths: QPainterPath) -> QPainterPath:
	out = QPainterPath()
	out.setFillRule(Qt.FillRule.WindingFill)
	for path in paths:
		out = out.united(path)
	return out


def _drop(x: float, y: float, r: float, tail: float) -> QPainterPath:
	"""A round belly at (x, y) with a point `tail` above it."""
	path = QPainterPath(QPointF(x, y - tail))
	path.cubicTo(x + r * .35, y - tail * .55, x + r, y - r * .75, x + r, y)
	path.arcTo(QRectF(x - r, y - r, 2 * r, 2 * r), 0, -180)
	path.cubicTo(x - r, y - r * .75, x - r * .35, y - tail * .55, x, y - tail)
	return _big(path)


def _cloud(x: float, y: float, width: float) -> QPainterPath:
	"""Flat-bottomed, `width` wide, its top left at (x, y) and 0.62 of that tall."""
	height = .62 * width
	base = QPainterPath()
	base.addRoundedRect(QRectF(x, y + height - .36 * width, width, .36 * width), .18 * width, .18 * width)
	return _union(_big(base), _circle(x + .40 * width, y + .27 * width, .27 * width), _circle(x + .70 * width, y + .32 * width, .20 * width))


def _sun(cx: float, cy: float, r: float, rays, disc: float = .56, width: float = .25) -> QPainterPath:
	parts = [_circle(cx, cy, r * disc)]
	for i in rays:
		c, s = math.cos(math.radians(45 * i)), math.sin(math.radians(45 * i))
		parts.append(_pill(cx + r * .86 * c, cy + r * .86 * s, cx + r * .90 * c, cy + r * .90 * s, r * width))
	return _union(*parts)


def _star(cx: float, cy: float, r: float) -> QPainterPath:
	"""Four points with hollow sides."""
	path = QPainterPath(QPointF(cx, cy - r))
	c = .16 * r
	for i in range(4):
		a = math.pi / 2 * (i - 1)
		b = a + math.pi / 2
		path.quadTo(cx + c * (math.cos(a) + math.cos(b)), cy + c * (math.sin(a) + math.sin(b)), cx + r * math.cos(b), cy + r * math.sin(b))
	path.closeSubpath()
	path = _big(path)
	return _union(path, _stroke(path, .17 * r))


def _bolt(x: float, y: float) -> QPainterPath:
	points = [(.22, 0), (.0, .30), (.17, .30), (.09, .56), (.38, .20), (.20, .20), (.36, 0)]
	path = QPainterPath(QPointF(x + points[0][0], y + points[0][1]))
	for a, b in points[1:]:
		path.lineTo(x + a, y + b)
	path.closeSubpath()
	path = _big(path)
	return _union(path, _stroke(path, .045))


def _parts(kind: str) -> tuple[list, QPainterPath]:
	"""([(path, colour)] back to front, the piece of it the neck grows from)."""
	if kind == 'clear':   # no ray toward the letter: the neck is there
		return [(_sun(.5, .5, .5, (1, 2, 3, 4, 5, 6, 7)), SUN)], _circle(.5, .5, .28)
	if kind == 'clear-night':   # a star and not a crescent: the board has the real moon beside its clock
		return [(_union(_star(.56, .54, .46), _circle(.12, .16, .085)), STAR)], _circle(.56, .54, .2)
	if kind == 'partly':
		cloud = _cloud(.12, .37, 1.02)
		return [(_sun(.44, .43, .43, (4, 5, 6, 7), .54, .29), SUN), (cloud, CLOUD)], cloud
	if kind == 'partly-night':
		cloud = _cloud(.12, .37, 1.02)
		return [(_star(.34, .32, .34), STAR), (cloud, CLOUD)], cloud
	if kind == 'cloud':
		cloud = _cloud(0, .14, 1.16)
		return [(cloud, CLOUD)], cloud
	cloud = _cloud(0, 0, 1.12)
	if kind == 'fog':
		return [(cloud, DARK), (_union(_pill(.16, .84, .98, .84, .11), _pill(.34, 1.02, .84, 1.02, .11)), MIST)], cloud
	if kind == 'rain':
		return [(cloud, DARK), (_union(_drop(.28, .93, .075, .17), _drop(.56, .80, .08, .20), _drop(.84, .93, .075, .17)), RAIN)], cloud
	if kind == 'snow':
		return [(cloud, DARK), (_union(_circle(.27, .87, .08), _circle(.56, .97, .08), _circle(.85, .87, .08)), SNOW)], cloud
	if kind == 'storm':
		cloud = _cloud(0, 0, 1.10)
		return [(cloud, DARK), (_bolt(.36, .52), BOLT)], cloud
	raise ValueError(f'no goo icon is called {kind!r}: {", ".join(KINDS)}')


_made: dict = {}


def parts(kind: str) -> tuple[list, QPainterPath]:
	if kind not in _made:
		_made[kind] = _parts(kind)
	return _made[kind]


# -- beside the text --

class IconGoo:
	"""A text's outline with its icon: `path` is the whole of it, `text` the letters alone, `parts` the icon's (path, colour)."""
	__slots__ = ('kind', 'path', 'text', 'parts')

	def __init__(self, kind, path, text, parts):
		self.kind, self.path, self.text, self.parts = kind, path, text, parts


def _outline(path: QPainterPath, step: float):
	"""Points along a path's outline, no further apart than `step`."""
	import numpy as np
	out = []
	for polygon in path.toSubpathPolygons():
		points = np.array([(p.x(), p.y()) for p in polygon])
		for a, b in zip(points, points[1:]):
			n = max(1, int(np.hypot(*(b - a)) / step))
			out.append(a + (b - a) * (np.arange(n) / n)[:, None])
	return np.concatenate(out) if out else np.empty((0, 2))


def join(kind: str, text: QPainterPath, size: float, gap: float, neck: float, middle: Optional[float] = None, fuse: float = 0.0) -> Optional[IconGoo]:
	"""`text`'s outline with the icon `kind` at its left, about `size` tall, `gap` away and joined by a neck `neck` thick (shares of
	the text's height). `middle` is the height it is centred on (the colon's; the text's own when None). `fuse` swells a sun's
	disc and rays by that share of the text's height before the union, so a solid material (a look, not the goo's field)
	closes the gaps between them instead of drawing them as loose puffs; the icons whose gaps are their meaning are left alone."""
	import numpy as np
	rect = text.boundingRect()
	D = rect.height()
	if D <= 0:
		return None
	pieces, host = parts(kind)
	step = D / 150
	whole = _union(*(path for path, _ in pieces))
	stroker = None
	if fuse > 0 and kind in ('clear', 'partly'):   # a sun's rays should meet their disc; other icons' drops, bars, flakes and bolt are their gaps
		# the pieces are in the unit box (scaled by K); this width maps to `fuse * D` in the text's own units
		stroker = QPainterPathStroker()
		stroker.setWidth(fuse * K / size)
		stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
		stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
		whole = _union(whole, stroker.createStroke(pieces[0][0]))
	scale = size * D / K
	middle = rect.center().y() if middle is None else middle
	place = QTransform()
	place.translate(0, middle - scale * whole.boundingRect().center().y())
	place.scale(scale, scale)

	letters = _outline(text, step)
	letters = letters[letters[:, 0] < rect.left() + .75 * D]   # the first letter, or as much of it as could be nearest
	mine = _outline(place.map(whole), 3 * step)
	x = rect.left() - mine[:, 0].max() - gap * D - step   # clear of the text, then up to it

	def near(points, dx):
		return np.hypot(letters[:, 0][:, None] - (points[:, 0] + dx)[None], letters[:, 1][:, None] - points[:, 1][None])

	for _ in range(200):   # each stride is at most the room left, so it cannot jump into the letter
		room = near(mine, x).min() - gap * D
		if room <= .01 * D:
			break
		x += max(.006 * D, .6 * room)
	place = place * QTransform.fromTranslate(x, 0)
	shownParts = [(place.map(path), colour) for path, colour in pieces]
	if stroker is not None:   # the icon's own shapes plus the first one's swelling (stroke alone would be a hollow ring)
		fused = _union(*(path for path, _ in shownParts), place.map(stroker.createStroke(pieces[0][0])))
	else:
		fused = _union(*(path for path, _ in shownParts))
	shown = shownParts

	# the neck: an hourglass between the nearest points of the letter and the piece it grows from
	base = _outline(place.map(host), 2 * step)
	distance = near(base, 0)
	i, j = np.unravel_index(distance.argmin(), distance.shape)
	a, b = base[j], letters[i]
	u = (b - a) / max(1e-6, float(np.hypot(*(b - a))))
	n = np.array([-u[1], u[0]])
	a, b, mid = a - u * .07 * D, b + u * .07 * D, (a + b) / 2
	wide = .17 * D
	thin = 2 * (neck * D / 2) - wide * .75
	bridge = QPainterPath(QPointF(*(a + n * wide)))
	bridge.quadTo(QPointF(*(mid + n * thin)), QPointF(*(b + n * wide * .8)))
	bridge.lineTo(QPointF(*(b - n * wide * .8)))
	bridge.quadTo(QPointF(*(mid - n * thin)), QPointF(*(a - n * wide)))
	bridge.closeSubpath()
	return IconGoo(kind, _union(text, bridge, fused), text, shown)


# -- its colours --

def _linear(colour) -> tuple:
	return tuple(c ** 2.2 for c in QColor(colour).getRgbF()[:3])


def _enlarge(a, q: int, size: int):
	"""`a` with `q` rows for each of its own, the first `size` of them, straight lines between the rows' centres."""
	import numpy as np
	at = np.clip((np.arange(size) + .5) / q - .5, 0, a.shape[0] - 1)
	low = np.minimum(at.astype(int), max(a.shape[0] - 2, 0))
	high = np.minimum(low + 1, a.shape[0] - 1)
	part = (at - low).astype(np.float32)[:, None, None]
	return a[low] * (1 - part) + a[high] * part


def paint(ctx, made: IconGoo, ink: QColor):
	"""The ink of every pixel of a goo picture (`ctx`, texteffect `_gooContext`) as float RGB: each part's own colour, run into
	its neighbour's over a few hundredths of the text's height, mixed in linear light. Colour varies slowly, so it is made at a
	quarter of the size. Touches no Qt item: a worker may make it."""
	import numpy as np
	from scipy.ndimage import gaussian_filter
	px = ctx.px
	q = 4 if px >= 80 else 2 if px >= 40 else 1
	H, W = -(-ctx.H // q), -(-ctx.W // q)

	def small(path):
		mask = ctx.mask(path)
		mask = np.pad(mask, ((0, H * q - ctx.H), (0, W * q - ctx.W)))
		return mask.reshape(H, q, W, q).mean(axis=(1, 3))

	layers = [(small(made.text), _linear(ink))] + [(small(path), _linear(colour)) for path, colour in made.parts]
	total = np.zeros((H, W, 3), np.float32)
	weight = np.full((H, W), 1e-7, np.float32)
	total += np.array(layers[0][1], np.float32) * 1e-7   # far from every part: the ink
	for i, (mask, colour) in enumerate(layers):
		if i:   # a part covers the ones behind it; the letters and the icon only meet
			for later, _ in layers[i + 1:]:
				mask = mask * (1 - later)
		w = gaussian_filter(mask, .022 * px / q) + .02 * gaussian_filter(mask, .09 * px / q)
		total += w[..., None] * np.array(colour, np.float32)
		weight += w
	rgb = (total / weight[..., None]) ** (1 / 2.2)
	if q > 1:
		rgb = _enlarge(_enlarge(rgb, q, ctx.H).transpose(1, 0, 2), q, ctx.W).transpose(1, 0, 2)
	return np.ascontiguousarray(np.clip(rgb, 0, 1), np.float32)
