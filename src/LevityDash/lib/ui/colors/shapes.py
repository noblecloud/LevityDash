"""Loud abstract shapes as the dashboard's ground: an airbrushed gradient, a tilted grid and a scatter of 90s geometry.

``background:`` takes it as a word or a mapping with ``shapes``::

	background: shapes                 # the first arrangement
	background:
	  shapes: 3                        # which arrangement: any whole number is another one, always the same for that number
	  palette: lagoon                  # sunset, lagoon, candy, jungle, or a list of 2 to 6 colours (default: goes with the number)
	  density: 1                       # how many shapes, 0 (only the gradient and the grid) to 2
	  blur: 0.02                       # as for an image: share of the shorter side
	  dim: 0.3                         # black laid over it, 0 to 1, so text stays readable
	  tint: $accent
	  tint-amount: 0.2

The picture is drawn once for the scene's size and kept, so a frame costs what an image does. It is lively enough to fight
with text: give readings a card (``border`` with ``glass: frost`` or a fill), or use ``dim``.
"""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient, QTransform

from LevityDash.lib.ui.colors import theme as _theme
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.colors.oklch import oklab_to_srgb, srgb_to_oklab
from LevityDash.lib.ui.colors.wallpaper import Wallpaper

__all__ = ('KEYS', 'PALETTES', 'Shapes', 'draw')

KEYS = frozenset({'shapes', 'palette', 'density', 'blur', 'dim', 'tint', 'tint-amount'})
SHAPES = 24
CONFETTI = 70
TAU = math.tau

#: Colours are (lightness, chroma, hue) in Oklch.
HUES = ((.70, .27, 350), (.66, .25, 20), (.78, .18, 60), (.92, .19, 103), (.88, .25, 135), (.87, .16, 190), (.76, .15, 230), (.55, .27, 268), (.60, .27, 300), (.72, .28, 328))
PALETTES = {
	'sunset': ((.55, .27, 268), (.62, .28, 318), (.70, .25, 5), (.80, .18, 65)),
	'lagoon': ((.86, .16, 190), (.62, .22, 262), (.62, .28, 310), (.72, .25, 350)),
	'candy':  ((.90, .19, 103), (.74, .21, 42), (.68, .27, 355), (.56, .27, 290)),
	'jungle': ((.85, .21, 155), (.80, .15, 205), (.58, .24, 268), (.68, .29, 330)),
}


def _oklch(L: float, C: float, h: float, alpha: float = 1.0) -> QColor:
	rgb = oklab_to_srgb((L, C * math.cos(math.radians(h)), C * math.sin(math.radians(h))))
	return QColor.fromRgbF(*(min(1.0, max(0.0, float(c))) for c in rgb), alpha)


def _shade(color: tuple, lighter: float = 0.0, alpha: float = 1.0) -> QColor:
	"""A colour moved in lightness; a highlight also loses some chroma, as a lit surface does."""
	L, C, h = color
	return _oklch(min(.99, max(.1, L + lighter)), C * .6 if lighter > .1 else C, h, alpha)


INK, CREAM = _oklch(.2, .09, 285), _oklch(.98, .02, 95)


class _Random:
	"""mulberry32: small, and the same numbers on every machine, so an arrangement's number always means the same picture."""

	def __init__(self, seed: int):
		self._state = seed * 2654435761 & 0xffffffff

	def __call__(self) -> float:
		s = self._state = self._state + 0x6D2B79F5 & 0xffffffff
		t = (s ^ s >> 15) * (1 | s) & 0xffffffff
		t = (t + ((t ^ t >> 7) * (61 | t) & 0xffffffff) & 0xffffffff) ^ t
		return (t ^ t >> 14) / 4294967296

	def between(self, a: float, b: float) -> float:
		return a + (b - a) * self()

	def pick(self, items):
		return items[int(self() * len(items))]


def _polygon(points) -> QPainterPath:
	path = QPainterPath()
	path.addPolygon(QPolygonF([QPointF(*p) for p in points]))
	path.closeSubpath()
	return path


def _circle(r: float, x: float = 0.0, y: float = 0.0) -> QPainterPath:
	path = QPainterPath()
	path.addEllipse(QPointF(x, y), r, r)
	return path


def _arc(path: QPainterPath, x: float, y: float, rx: float, ry: float, start: float, end: float) -> QPainterPath:
	"""An arc from ``start`` to ``end`` radians, clockwise, joined to where the path is (or starting it)."""
	box = QRectF(x - rx, y - ry, 2 * rx, 2 * ry)
	if path.elementCount() == 0:
		path.arcMoveTo(box, -math.degrees(start))
	path.arcTo(box, -math.degrees(start), -math.degrees(end - start))
	return path


def _linear(x0, y0, x1, y1, *stops) -> QLinearGradient:
	gradient = QLinearGradient(x0, y0, x1, y1)
	for at, color in stops:
		gradient.setColorAt(at, color)
	return gradient


class _Kit:
	"""The shapes. Each draws round 0,0 at radius ``r`` in up to three colours, with a hard shadow to the lower right."""

	NAMES = ('sphere', 'cone', 'cylinder', 'cube', 'torus', 'squiggle', 'zigzag', 'spring', 'burst', 'halftone', 'stripes', 'checker', 'arch', 'quarter', 'triangles', 'plus', 'blob', 'bolt')
	#: Shapes with an up: how far they may lean, as a share of 0.35 radians.
	UPRIGHT = {'cone': 1, 'cylinder': 1, 'cube': 1, 'sphere': 1, 'arch': .5, 'bolt': .5}

	def __init__(self, painter: QPainter):
		self.p = painter

	def shifted(self, distance: float, paint) -> None:
		"""Run ``paint`` moved right and down on the page by ``distance``, whichever way the shape is turned."""
		p = self.p
		p.save()
		t = p.worldTransform()
		d = distance * math.hypot(t.m11(), t.m12())
		p.setWorldTransform(t * QTransform.fromTranslate(d, d))
		paint()
		p.restore()

	def shadow(self, path: QPainterPath, distance: float) -> None:
		self.shifted(distance, lambda: self.p.fillPath(path, INK))

	def line(self, points, width: float, color, cap=Qt.PenCapStyle.FlatCap, join=Qt.PenJoinStyle.MiterJoin) -> None:
		path = QPainterPath(QPointF(*points[0]))
		for point in points[1:]:
			path.lineTo(*point)
		self.p.strokePath(path, QPen(color, width, Qt.PenStyle.SolidLine, cap, join))

	def stroke(self, path: QPainterPath, width: float, brush) -> None:
		self.p.strokePath(path, QPen(brush, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin))

	def clipped(self, path: QPainterPath, paint) -> None:
		self.p.save()
		self.p.setClipPath(path, Qt.ClipOperation.IntersectClip)
		paint()
		self.p.restore()

	@staticmethod
	def wave(r: float, turns: float, height: float) -> list:
		return [((t / 120 - .5) * 2.6 * r, math.sin(t / 120 * TAU * turns) * height * r) for t in range(121)]

	def tube(self, points, width: float, color) -> None:
		"""A line as a lit pipe: narrower and lighter strokes on top of each other."""
		cap, join = Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
		self.shifted(width * .35, lambda: self.line(points, width, INK, cap, join))
		for i in range(9):
			q = i / 8
			self.line([(u - q * width * .12, v - q * width * .12) for u, v in points], width * (1 - q * .82), _shade(color, -.14 + q * .32), cap, join)

	def sphere(self, r, a, b, c):
		self.shadow(_circle(r), r * .12)
		gradient = QRadialGradient(QPointF(0, 0), r * 1.05, QPointF(-r * .35, -r * .4), r * .05)
		for at, color in ((0, CREAM), (.18, _shade(a, .12)), (.6, _shade(a)), (1, _shade(b, -.12))):
			gradient.setColorAt(at, color)
		self.p.fillPath(_circle(r), gradient)

	def cone(self, r, a, b, c):
		path = QPainterPath(QPointF(0, -r * 1.2))
		path.lineTo(r * .8, r * .7)
		_arc(path, 0, r * .7, r * .8, r * .24, 0, math.pi).closeSubpath()
		self.shadow(path, r * .12)
		self.p.fillPath(path, _linear(-r * .8, 0, r * .8, 0, (0, _shade(a, .02)), (.32, _shade(a, .2)), (.6, _shade(a)), (1, _shade(b, -.12))))

	def cylinder(self, r, a, b, c):
		path = _arc(QPainterPath(), 0, -r * .8, r * .5, r * .18, math.pi, TAU)
		path.lineTo(r * .5, r * .8)
		_arc(path, 0, r * .8, r * .5, r * .18, 0, math.pi).closeSubpath()
		self.shadow(path, r * .12)
		self.p.fillPath(path, _linear(-r * .5, 0, r * .5, 0, (0, _shade(a)), (.3, _shade(a, .2)), (1, _shade(b, -.1))))

		def bands():
			for i in range(-2, 4):
				self.stroke(_arc(QPainterPath(), 0, i * r * .42, r * .5, r * .18, 0, math.pi), r * .16, INK)
		self.clipped(path, bands)
		top = QPainterPath()
		top.addEllipse(QPointF(0, -r * .8), r * .5, r * .18)
		self.p.fillPath(top, _shade(a, .16))

	def cube(self, r, a, b, c):
		q = r * .95
		w = q * .87
		self.shadow(_polygon([(0, -q), (w, -q * .5), (w, q * .5), (0, q), (-w, q * .5), (-w, -q * .5)]), r * .12)
		self.p.fillPath(_polygon([(0, -q), (w, -q * .5), (0, 0), (-w, -q * .5)]), _shade(a, .1))
		self.p.fillPath(_polygon([(-w, -q * .5), (0, 0), (0, q), (-w, q * .5)]), _shade(b))
		side = _polygon([(w, -q * .5), (0, 0), (0, q), (w, q * .5)])
		self.p.fillPath(side, CREAM)

		def stripes():
			for i in range(-3, 6):
				self.line([(0, i * r * .3 + r * .1), (q, i * r * .3 - q * .46)], r * .13, INK)
		self.clipped(side, stripes)

	def torus(self, r, a, b, c):
		self.shifted(r * .12, lambda: self.stroke(_circle(r * .75), r * .42, INK))
		for i in range(10):
			q = i / 9
			lit = _linear(-r, -r, r, r, (0, _shade(a, -.12 + q * .3)), (1, _shade(b, -.12 + q * .3)))
			self.stroke(_circle(r * .75, -q * r * .045, -q * r * .045), r * .42 * (1 - q * .85), lit)

	def squiggle(self, r, a, b, c):
		self.tube(self.wave(r, 3, .28), r * .26, a)

	def zigzag(self, r, a, b, c):
		points = [((i / 7 - .5) * 2.6 * r, (-1 if i % 2 else 1) * .26 * r) for i in range(8)]
		for i in range(24, 0, -1):  # close enough together to read as one solid side
			self.shifted(i * r * .0075, lambda: self.line(points, r * .2, INK))
		self.line(points, r * .2, _shade(a))

	def spring(self, r, a, b, c):
		points = []
		for i in range(261):
			t, q = i / 260, i / 260 * TAU * 6
			points.append(((t - .5) * 2.1 * r + math.cos(q) * r * .2, math.sin(q) * r * .42))
		self.tube(points, r * .11, a)

	def burst(self, r, a, b, c):
		star = _polygon([(math.cos(i / 24 * TAU) * r * (.6 if i % 2 else 1), math.sin(i / 24 * TAU) * r * (.6 if i % 2 else 1)) for i in range(24)])
		self.shadow(star, r * .1)
		self.p.fillPath(star, _shade(a))
		self.p.fillPath(_circle(r * .4), _shade(b))
		self.p.fillPath(_circle(r * .16), INK)

	def halftone(self, r, a, b, c):
		step = r * .2

		def dots():
			for i in range(-6, 7):
				for j in range(-6, 7):
					u, v = (i + (j & 1) * .5) * step, j * step * .87
					if (size := step * .56 * (v / r + 1) / 2) > 0:
						self.p.fillPath(_circle(size, u, v), _shade(a))
		self.clipped(_circle(r), dots)

	def stripes(self, r, a, b, c):
		self.shadow(_circle(r), r * .12)
		self.p.fillPath(_circle(r), _shade(a))
		self.clipped(_circle(r), lambda: [self.p.fillRect(QRectF(i * r * .3, -r, r * .14, 2 * r), INK) for i in range(-5, 6)])

	def checker(self, r, a, b, c):
		size = 2 * r / 6

		def bent(u, v):
			return u + math.sin(v / r * 2.4) * r * .16, v + math.sin(u / r * 2.4) * r * .16
		for i in range(6):
			for j in range(6):
				u, v = -r + i * size, -r + j * size
				self.p.fillPath(_polygon([bent(u, v), bent(u + size, v), bent(u + size, v + size), bent(u, v + size)]), INK if (i + j) % 2 else CREAM)

	def arch(self, r, a, b, c):
		def half(radius):
			path = _arc(QPainterPath(), 0, r * .4, radius, radius, math.pi, TAU)
			path.closeSubpath()
			return path
		self.shadow(half(r), r * .1)
		for i, color in enumerate((_shade(a), CREAM, _shade(b), INK, _shade(c))):
			self.p.fillPath(half(r * (1 - i * .19)), color)

	def quarter(self, r, a, b, c):
		for i, color in enumerate((a, b, c, None)):
			self.p.save()
			self.p.rotate(i * 90)
			if color is None:
				for u in range(3):
					for v in range(3):
						self.p.fillPath(_circle(r * .09, r * (.18 + u * .3), r * (.18 + v * .3)), INK)
			else:
				centre, start = (0, 0) if i % 2 else (r * .95, math.pi)
				path = QPainterPath(QPointF(centre, centre))
				_arc(path, centre, centre, r * .95, r * .95, start, start + TAU / 4).closeSubpath()
				self.p.fillPath(path, _shade(color))
			self.p.restore()

	def triangles(self, r, a, b, c):
		path = _polygon([(0, -r), (r * .9, r * .62), (-r * .9, r * .62)])
		self.p.fillPath(path, _linear(0, -r, 0, r * .6, (0, _shade(a)), (1, _shade(b))))
		self.p.save()
		self.p.translate(r * .17, r * .14)
		self.stroke(path, r * .06, INK)
		self.p.restore()

	def plus(self, r, a, b, c):
		w = r * .3
		path = _polygon([(-w, -r), (w, -r), (w, -w), (r, -w), (r, w), (w, w), (w, r), (-w, r), (-w, w), (-r, w), (-r, -w), (-w, -w)])
		for i in range(32, 0, -1):
			self.shadow(path, i * r * .0077)
		self.p.fillPath(path, _shade(a))

	def blob(self, r, a, b, c):
		points = []
		for i in range(90):
			q = i / 90 * TAU
			s = r * (.82 + .15 * math.sin(q * 3 + 1) + .1 * math.cos(q * 2))
			points.append((math.cos(q) * s, math.sin(q) * s))
		path = _polygon(points)
		self.shadow(path, r * .1)
		self.p.fillPath(path, _shade(a))

		def dashes():
			for i in range(26):
				u, v, q = ((i * .5698) % 1 - .5) * 2 * r, ((i * .7549 + .1) % 1 - .5) * 2 * r, i * 2.4
				self.line([(u, v), (u + math.cos(q) * r * .16, v + math.sin(q) * r * .16)], r * .07, INK, Qt.PenCapStyle.RoundCap)
		self.clipped(path, dashes)

	def bolt(self, r, a, b, c):
		path = _polygon([(x * r, y * r) for x, y in ((.15, -1), (-.55, .12), (-.08, .12), (-.3, 1), (.55, -.22), (.05, -.22), (.45, -1))])
		self.shadow(path, r * .14)
		self.p.fillPath(path, _shade(a))


def draw(painter: QPainter, W: float, H: float, seed: int = 0, palette=None, density: float = 1.0) -> None:
	"""Paint arrangement ``seed`` over ``W`` by ``H``. Every length follows the size, so it is one picture at any resolution."""
	rnd = _Random(seed)
	ground = tuple(palette) if palette else tuple(PALETTES.values())[seed % len(PALETTES)]
	longest, U = max(W, H), math.sqrt(W * H) / 10
	kit = _Kit(painter)
	page = QRectF(0, 0, W, H)

	# an airbrushed gradient: one across the page, soft pools of its own colours over it
	angle = rnd.between(.3, 1.2)
	dx, dy = math.cos(angle) * longest * .7, math.sin(angle) * longest * .7
	painter.fillRect(page, _linear(W / 2 - dx, H / 2 - dy, W / 2 + dx, H / 2 + dy, *((i / (len(ground) - 1), _shade(c)) for i, c in enumerate(ground))))
	for i in range(5):
		x, y, r = rnd.between(0, W), rnd.between(0, H), rnd.between(.35, .65) * longest
		color = ground[(i + 2) % len(ground)]
		pool = QRadialGradient(x, y, r)
		pool.setColorAt(0, _shade(color, .04, .85))
		pool.setColorAt(.5, _shade(color, .02, .35))
		pool.setColorAt(1, _shade(color, 0, 0))
		painter.fillRect(page, pool)

	# one tilted grid running away from you
	painter.save()
	painter.translate(W * rnd.between(.2, .8), H * rnd.between(.55, .85))
	painter.rotate(math.degrees(rnd.between(-.5, .5)))
	pale, width = _oklch(.97, .05, 200, .75), max(1.0, U * .025)
	for i in range(-6, 7):
		kit.line([(i * U * .3, -U * 1.6), (i * U, U * 2)], width, pale)
	for j in range(9):
		y = -U * 1.6 + (j / 8) ** 1.7 * U * 3.6
		half = 6 * U * (.3 + .7 * (y + U * 1.6) / (3.6 * U))
		kit.line([(-half, y), (half, y)], width, pale)
	painter.restore()

	# the shapes: big ones first, each in the emptiest of many places tried, every kind once before any comes again
	names = list(kit.NAMES)
	for i in range(len(names) - 1, 0, -1):
		j = int(rnd() * (i + 1))
		names[i], names[j] = names[j], names[i]
	hue, placed = int(rnd() * 10), []
	for i in range(round(SHAPES * density)):
		name = names[i % len(names)]
		r = U * (rnd.between(1.15, 1.5) if i < 5 else rnd.between(.7, .95) if i < 13 else rnd.between(.36, .55))
		best, room = None, -1e9
		for _ in range(60):
			x, y = rnd.between(0, W), rnd.between(0, H)
			gap = min([U * 1.2, *(math.hypot(x - a, y - b) - s - r for a, b, s in placed)])
			if gap > room:
				best, room = (x, y, r), gap
		if room < -r * .45:
			continue
		placed.append(best)
		hue += 3
		a, b, c = HUES[hue % 10], HUES[(hue + (1 if rnd() < .5 else 9)) % 10], HUES[(hue + 5) % 10]
		lean = kit.UPRIGHT.get(name)
		painter.save()
		painter.translate(best[0], best[1])
		painter.rotate(math.degrees(lean * rnd.between(-.35, .35) if lean else rnd.between(-math.pi, math.pi)))
		getattr(kit, name)(r, a, b, c)
		painter.restore()

	# confetti in the gaps
	for _ in range(round(CONFETTI * density)):
		x, y = rnd.between(0, W), rnd.between(0, H)
		if any(math.hypot(x - a, y - b) < s * 1.1 for a, b, s in placed):
			continue
		s = U * rnd.between(.07, .14)
		painter.save()
		painter.translate(x, y)
		painter.rotate(math.degrees(rnd.between(0, TAU)))
		color = INK if rnd() < .3 else CREAM if rnd() < .3 else _shade(rnd.pick(HUES), .05)
		match int(rnd() * 5):
			case 0:
				painter.fillPath(_circle(s * .6), color)
			case 1:
				painter.fillRect(QRectF(-s, -s * .3, s * 2, s * .6), color)
			case 2:
				painter.fillPath(_polygon([(0, -s), (s, s * .7), (-s, s * .7)]), color)
			case 3:
				kit.stroke(_circle(s * .75), s * .35, color)
			case _:
				kit.line(kit.wave(s * 1.3, 1.5, .4), s * .4, color, Qt.PenCapStyle.RoundCap)
		painter.restore()


def _number(spec: dict, name: str, default: float, low: float, high: float) -> float:
	try:
		return min(high, max(low, float(spec.get(name, default))))
	except (TypeError, ValueError):
		raise _theme.ThemeError(f'background shapes: {name} is a number from {low:g} to {high:g}, not {spec[name]!r}') from None


class Shapes(Wallpaper):
	"""A decoded ``background: {shapes: …}``: a picture that is drawn instead of read, then blurred, tinted and dimmed as one."""

	def __init__(self, spec: dict, active: _theme.Theme):
		if unknown := set(map(str, spec)) - KEYS:
			raise _theme.ThemeError(f'background shapes: unknown keys {sorted(unknown)}; expected {", ".join(sorted(KEYS))}')
		seed = spec['shapes']
		if seed is None or seed is True:
			seed = 0
		if not isinstance(seed, int) or seed < 0:
			raise _theme.ThemeError(f'background shapes: the arrangement is a whole number from 0, not {seed!r}')
		self.seed = seed
		self.palette = self._decodePalette(spec.get('palette'), active)
		self.density = _number(spec, 'density', 1.0, 0.0, 2.0)
		self._decodeFinish(spec, active)
		self.fallback = active.color('background').QColor
		self._made = None

	@staticmethod
	def _decodePalette(value: Any, active: _theme.Theme):
		if value is None:
			return None
		if isinstance(value, str) and value.lower() in PALETTES:
			return PALETTES[value.lower()]
		if not isinstance(value, (list, tuple)) or not 2 <= len(value) <= 6:
			raise _theme.ThemeError(f'background shapes: palette is one of {", ".join(PALETTES)}, or a list of 2 to 6 colours, not {value!r}')
		out = []
		for item in value:
			color = Color.decode(active.resolve(item)).QColor
			L, a, b = srgb_to_oklab((color.redF(), color.greenF(), color.blueF()))
			out.append((L, math.hypot(a, b), math.degrees(math.atan2(b, a))))
		return tuple(out)

	def key(self) -> tuple:
		return ('shapes', self.seed, self.palette, self.density, *self._finishKey())

	def _available(self) -> bool:
		return True

	def _paint(self, out: QImage, size: QSize) -> None:
		painter = QPainter(out)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		draw(painter, size.width(), size.height(), self.seed, self.palette, self.density)
		painter.end()
