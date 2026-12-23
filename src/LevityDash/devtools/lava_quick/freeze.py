#!/usr/bin/env python
"""Everything about an ice number that only changes with the number: `freeze(text)` gives the pictures `Ice.qml` reads, by name.

Chips are bitten out of the outline first, so the walls, the light and the lens all follow them. Cracks, fur and roots are grown from that outline.
"""
import time
import zlib

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from scipy import ndimage as nd

from bake import FIELD, FONT, HEIGHT, R, WIDTH, _picture, _up, bake, outline, swell

SCALE = 4 * R               # samples per unit of the drawn pictures


def _rim(field) -> tuple:
	"""Samples just inside the outline (y, x), which way is out there (x, y), and the outline's length in units."""
	gy, gx = np.gradient(nd.gaussian_filter(field, 1.5))
	rim = np.argwhere((field < -0.003) & (field > -0.012))
	out = np.stack([gx[rim[:, 0], rim[:, 1]], gy[rim[:, 0], rim[:, 1]]], -1)
	return rim, out / np.maximum(np.hypot(*out.T), 1e-6)[:, None], len(rim) / R / (0.009 * R)


def _polygon(rng, r, low, high) -> tuple:
	"""An uneven convex polygon as the directions and distances of its sides."""
	n = rng.integers(6, 9)
	a = (np.arange(n) + rng.uniform(-0.3, 0.3, n)) * 2 * np.pi / n
	return np.stack([np.cos(a), np.sin(a)], -1), r * rng.uniform(low, high, n)


def _inside(polygon, at, x, y):
	"""Signed distance to a convex polygon round `at` (inside < 0; near enough outside)."""
	sides, far = polygon
	return np.max([(x - at[0]) * s[0] + (y - at[1]) * s[1] - f for s, f in zip(sides, far)], 0)


def chip(field, amount=1.0, seed=3, size=1.0) -> tuple[np.ndarray, list]:
	"""The outline with chips bitten out, mostly at its corners, and the broken faces they leave: (where, polygon, out, size)."""
	rng = np.random.default_rng(seed)
	rim, out, around = _rim(field)
	corner = np.maximum(nd.laplace(nd.gaussian_filter(field, 5.0))[rim[:, 0], rim[:, 1]] * R, 0)
	weight = corner / max(corner.max(), 1e-6) + 0.06
	y, x = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32) / R + 0.5 / R
	field, chips = field.copy(), []
	for _ in range(round(around * 0.36 * amount)):
		k = rng.choice(len(rim), p=weight / weight.sum())
		at, r = (rim[k][::-1] + 0.5) / R, rng.uniform(0.022, 0.056) * size
		weight = weight * (np.hypot(*(rim[:, ::-1] / R - at).T) > 0.30) + 1e-9
		field = np.maximum(field, -_inside(_polygon(rng, r, 0.55, 0.8), at + out[k] * r * 0.45, x, y))
		chips.append((at, _polygon(rng, r, 0.7, 1.15), out[k], r))
	return field.astype(np.float32), chips


def breaks(field, chips, amount=1.0, seed=5) -> QImage:
	"""Where the ice is broken: R the sharp edges of cracks and chips, G the crack faces that slant into the block, B the faces of the chips (0 none)."""
	rng = np.random.default_rng(seed)
	w, h = round(FIELD[0] * SCALE), round(FIELD[1] * SCALE)
	rim, out, around = _rim(field)
	images = [QImage(w, h, QImage.Format.Format_Grayscale8) for _ in range(2)]
	painters = []
	for image in images:
		image.fill(0)
		painters.append(QPainter(image))
		painters[-1].setRenderHint(QPainter.RenderHint.Antialiasing)
	edges, faces = painters
	faces.setCompositionMode(QPainter.CompositionMode.CompositionMode_Lighten)

	def solid(p):
		cx, cy = int(p[0] * R), int(p[1] * R)
		return 0 <= cx < WIDTH and 0 <= cy < HEIGHT and field[cy, cx] < 0

	def split(at, heading, most, wide, slant):
		"""Straight runs with sudden turns, right across the stroke unless it runs out first."""
		points = [np.asarray(at, float)]
		while most > 0 and (len(points) < 3 or solid(points[-1])):
			run, a = rng.uniform(0.018, 0.070), heading + rng.normal(0, 0.48)
			points.append(points[-1] + np.array([np.cos(a), np.sin(a)]) * run)
			most -= run
		deep = [p + slant * rng.uniform(0.55, 1.25) for p in points]
		for a, b, c, d in zip(points, points[1:], deep[1:], deep):
			a, b, c, d = (QPointF(*(p * SCALE)) for p in (a, b, c, d))
			shade = rng.uniform(0.30, 0.95)                      # every facet catches the light differently
			fade = QLinearGradient((a + b) / 2, (c + d) / 2)
			fade.setColorAt(0, QColor.fromRgbF(1, 1, 1, shade))
			fade.setColorAt(1, QColor.fromRgbF(1, 1, 1, shade * 0.25))
			faces.setPen(Qt.PenStyle.NoPen)
			faces.setBrush(fade)
			faces.drawPolygon(QPolygonF([a, b, c, d]))
			edges.setPen(QPen(QColor.fromRgbF(1, 1, 1, 0.35), 1.2))
			edges.drawLine(c, d)
		for k, (a, b) in enumerate(zip(points, points[1:])):
			edges.setPen(QPen(QColor.fromRgbF(1, 1, 1, 0.95), wide * SCALE * rng.uniform(0.6, 1.2), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
			edges.drawLine(QPointF(*(a * SCALE)), QPointF(*(b * SCALE)))
		return points

	weight = np.ones(len(rim))
	for _ in range(round(around * 0.24 * amount)):
		k = rng.choice(len(rim), p=weight / weight.sum())
		at = (rim[k][::-1] + 0.5) / R
		weight = weight * (np.hypot(*(rim[:, ::-1] / R - at).T) > 0.30) + 1e-9
		heading = np.arctan2(*-out[k][::-1]) + rng.normal(0, 0.45)
		across = heading + rng.choice([-1, 1]) * np.pi / 2 + rng.normal(0, 0.3)
		slant = np.array([np.cos(across), np.sin(across)]) * rng.uniform(0.045, 0.10)
		main = split(at, heading, rng.uniform(0.22, 0.60), 0.0042, slant)
		if len(main) > 3 and rng.random() < 0.35:                # a branch, thinner
			split(main[rng.integers(1, len(main) - 1)], heading + rng.choice([-1, 1]) * rng.uniform(0.6, 1.1), rng.uniform(0.08, 0.25), 0.0026, slant * 0.6)
	for painter in painters:
		painter.end()
	red, green = (np.frombuffer(i.constBits(), np.uint8).reshape(h, i.bytesPerLine())[:, :w].astype(np.float32) / 255 for i in images)
	blue = np.zeros((h, w), np.float32)
	for at, polygon, away, r in chips:
		x0, x1, y0, y1 = (int(np.clip(v * SCALE, 0, m)) for v, m in ((at[0] - r * 1.6, w), (at[0] + r * 1.6, w), (at[1] - r * 1.6, h), (at[1] + r * 1.6, h)))
		y, x = (np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5) / SCALE
		d = _inside(polygon, at, x, y)
		blow = at + away * r * 0.5                               # it was struck here: shallow rings run out from it, like in broken glass
		ring = np.hypot(x - blow[0], y - blow[1]) / r
		shade = 0.55 + 0.09 * np.sin(ring * 9 + rng.uniform(0, 6)) + 0.45 * (ring - 0.9) + rng.uniform(-0.15, 0.15)
		in_ = np.clip(0.5 - d * SCALE, 0, 1)
		blue[y0:y1, x0:x1] = np.maximum(blue[y0:y1, x0:x1], in_ * np.clip(shade, 0.12, 1))
		red[y0:y1, x0:x1] = np.maximum(red[y0:y1, x0:x1] * (1 - in_), np.clip(1.4 - np.abs(d) * SCALE, 0, 1) * 0.9)
		green[y0:y1, x0:x1] *= 1 - in_
	data = np.ascontiguousarray((np.clip(np.stack([red, green, blue], -1), 0, 1) * 255 + 0.5).astype(np.uint8))
	return QImage(data.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()


def veins(field, seed=7, wander=1.0, many=1.0) -> QImage:
	"""What grows into clear ice from its edges: R a dense fur of short fibres, G a few long roots that branch, B the haze round both.

	Every strand is a walk that starts on the outline, heads inwards and drifts; it stops where the digit does.
	"""
	rng = np.random.default_rng(seed)
	scale = 4 * R
	w, h = round(FIELD[0] * scale), round(FIELD[1] * scale)
	gy, gx = np.gradient(nd.gaussian_filter(field, 1.5))
	rim = np.argwhere((field < -0.003) & (field > -0.012))
	around = len(rim) / R / (0.009 * R)                          # length of the outline, in units

	def walk(start, angle, length, steps, sharp):
		"""Many strands at once: points (strand, step, xy) in units and how many of each strand's points are inside."""
		sway, bent = np.zeros((len(start), steps)), np.zeros(len(start))
		for k in range(steps):                                   # it sways about its heading and comes back to it, so it wanders without curling up
			bent = bent * 0.80 + rng.normal(0, 1, len(start)) * sharp * wander
			sway[:, k] = bent
		a = angle[:, None] + sway + rng.normal(0, sharp * wander * 0.12, len(start))[:, None] * np.arange(steps)
		points = start[:, None] + np.cumsum(np.stack([np.cos(a), np.sin(a)], -1) * (length / steps)[:, None, None], 1)
		cell = np.clip((points * R).astype(int), 0, (WIDTH - 1, HEIGHT - 1))
		inside = np.where((field[cell[..., 1], cell[..., 0]] > -0.002).any(1), (field[cell[..., 1], cell[..., 0]] > -0.002).argmax(1), steps)
		return np.concatenate([start[:, None], points], 1), a, inside

	def from_rim(count, spread):
		at = rim[rng.integers(0, len(rim), count)]
		inward = np.arctan2(-gy[at[:, 0], at[:, 1]], -gx[at[:, 0], at[:, 1]])
		return (at[:, ::-1] + 0.5) / R, inward + rng.normal(0, spread, count)

	def draw(layers, blur=0.0):
		image = QImage(w, h, QImage.Format.Format_Grayscale8)
		image.fill(0)
		painter = QPainter(image)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		for points, inside, wide, shade in layers:
			steps = points.shape[1] - 1
			for part in range(3):                                # thinner and fainter towards the tip
				path = QPainterPath()
				lo, hi = part * steps // 3, (part + 1) * steps // 3
				for strand, last in zip(points * scale, inside):
					if last > lo:
						path.moveTo(*strand[lo])
						for p in strand[lo + 1:min(hi, last) + 1]:
							path.lineTo(*p)
				pen = QPen(QColor.fromRgbF(1, 1, 1, shade * (1.0, 0.72, 0.42)[part]), max(wide * scale * (1.0, 0.72, 0.45)[part], 0.9))
				pen.setCapStyle(Qt.PenCapStyle.RoundCap)
				pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
				painter.setPen(pen)
				painter.drawPath(path)
		painter.end()
		return np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w].astype(np.float32) / 255

	fur = []
	for each, low, high, wide, shade in ((420, 0.015, 0.050, 0.0022, 0.42), (150, 0.04, 0.10, 0.0020, 0.50)):
		start, angle = from_rim(int(around * each), 0.38)
		points, _, inside = walk(start, angle, rng.uniform(low, high, len(start)), 10, 0.22)
		fur.append((points, inside, wide, shade))
	roots = []
	start, angle = from_rim(max(int(around * 0.7 * many), 1), 0.35)
	reach = rng.uniform(0.14, 0.42, len(start))
	for wide, shade, each in ((0.0040, 0.85, 3), (0.0027, 0.66, 2), (0.0018, 0.50, 0)):
		steps = 30
		points, a, inside = walk(start, angle, reach, steps, 0.30)
		roots.append((points, inside, wide, shade))
		if each:                                                 # side roots leave at a wide angle, shorter the further out they start
			strand = np.repeat(np.arange(len(start)), each)
			at = (rng.uniform(0.12, 0.85, len(strand)) * steps).astype(int)
			keep = at < inside[strand]
			strand, at = strand[keep], at[keep]
			start = points[strand, at + 1]
			angle = a[strand, at] + rng.choice([-1, 1], len(strand)) * rng.uniform(0.45, 1.0, len(strand))
			reach = reach[strand] * (1 - at / steps) * rng.uniform(0.45, 0.9, len(strand)) + 0.02
	fur, roots = draw(fur), draw(roots)
	small = nd.gaussian_filter((np.maximum(fur * 0.6, roots))[::4, ::4], 2.4)
	haze = nd.zoom(small, 4, order=1, mode='nearest', grid_mode=True)[:h, :w]
	data = np.ascontiguousarray((np.clip(np.stack([fur, roots, haze * 2], -1), 0, 1) * 255 + 0.5).astype(np.uint8))
	return QImage(data.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()


def lens(field, swollen, water=None) -> QImage:
	"""How clear ice bends what is behind it: above, which way its bulging front leans; below, which way its sides face, without their small wobbles. The third channel above is the distance to hanging water / 0.16 + 0.5, below how deep inside the outline / 0.2."""
	gy, gx = np.gradient(nd.gaussian_filter(np.maximum(swollen, 0), 2.0), 1 / R)
	most = np.percentile(np.hypot(gx, gy)[field < -0.01], 95)
	sy, sx = np.gradient(nd.gaussian_filter(field, 4.0), 1 / R)
	size = np.maximum(np.hypot(sx, sy), 1e-3)
	half = lambda a: _up(a * 0.5 + 0.5)
	none = np.zeros_like(_up(field))
	wet = none + 1 if water is None else _up(np.clip(water / 0.16 + 0.5, 0, 1).astype(np.float32))
	return _picture((half(-gx / most * 0.8), half(-gy / most * 0.8), wet), (half(sx / size), half(sy / size), _up(np.clip(nd.gaussian_filter(-field, 3.0) / 0.2, 0, 1).astype(np.float32))))


def sag(field, amount, seed=3) -> tuple[np.ndarray, np.ndarray]:
	"""The outline half melted, lower strokes fat, and the signed distance to the water that hangs in drops from its lowest edges."""
	rng = np.random.default_rng(seed)
	inside = field < 0
	rows = np.nonzero(inside.any(1))[0] / R
	y, x = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32) / R
	down = np.clip((y - rows.min()) / np.ptp(rows), 0, 1) ** 2
	field = (field - 0.013 * amount * down + 0.006 * amount * (1 - down)).astype(np.float32)
	water = np.full_like(field, 0.08)
	labels, count = nd.label(field < 0)
	for part in range(1, count + 1):
		shape = labels == part
		columns = np.nonzero(shape.any(0))[0]
		if np.ptp(columns) < 0.12 * R:
			continue
		edge = np.where(shape.any(0), HEIGHT - 1 - np.argmax(shape[::-1], 0), 0)
		low = columns[edge[columns] >= edge.max() - 0.02 * R]
		spots = [rng.uniform(0.25, 0.75)] if np.ptp(low) < 0.2 * R else [rng.uniform(0.12, 0.38), rng.uniform(0.62, 0.90)]
		for k, spot in enumerate(spots):
			at, r = np.quantile(low, spot) / R, 0.029 * amount * rng.uniform(0.75, 1.1) * (0.7 if k else 1)
			top, long = edge[int(at * R)] / R, r * rng.uniform(0.7, 1.7)
			along = np.clip((y - top) / long, 0, 1)              # a drop: narrow where it clings, a round belly below
			wide = r * (0.62 + 0.38 * along * along * (3 - 2 * along))
			water = np.minimum(water, np.hypot(x - at, y - top - along * long) - wide)
	return field, nd.gaussian_filter(water, 0.7)


def weather(celsius: float) -> tuple[dict, dict]:
	"""How ice looks at a temperature: arguments for `freeze` and properties for `Ice.qml`. Sharp, dry and broken when it is bitter, round and wet as it thaws."""
	ease = lambda a, b: (lambda t: t * t * (3 - 2 * t))(float(np.clip((celsius - a) / (b - a), 0, 1)))
	thaw, bitter = ease(-9, 1), 1 - ease(-24, -8)
	return (
		{'rounded': 1.4 * thaw, 'melted': 1 - 0.4 * thaw, 'thaw': max(0.0, thaw - 0.35) / 0.65, 'chips': (1 + 0.6 * bitter) * max(0.0, 1 - 1.4 * thaw), 'cracks': (1 + 0.5 * bitter) * (1 - 0.92 * thaw), 'roots': 1 - 0.6 * thaw},
		{'powder': 0.48 * (1 - thaw) + 0.16 * bitter, 'rim': 0.5 + 0.12 * bitter - 0.28 * thaw, 'wet': thaw, 'bevel': 0.036 + 0.010 * thaw - 0.008 * bitter},
	)


def freeze(text: str, axes=None, path=FONT, melted=1.0, rounded=0.0, thaw=0.0, chips=1.0, chipSize=0.4, cracks=1.0, roots=1.0, wander=1.0, seed=None, times: dict = None) -> dict:
	"""The pictures for `text` by name: shape, light, veins, lens, breaks. `melted` is how lumpy the outline is, `rounded` how soft the corners of the outline are (the front edge is `bevel` in Ice.qml), `thaw` how far it has started to melt, `chips`, `cracks` and `roots` how many there are
	(1 is the look), `chipSize` how big the chips are, `wander` how much the roots sway. The same text always breaks the same way, unless `seed` says otherwise."""
	times = {} if times is None else times
	seed = zlib.crc32(text.encode()) if seed is None else seed

	def timed(name, do, *args):
		start = time.perf_counter()
		result = do(*args)
		times[name] = round((time.perf_counter() - start) * 1000)
		return result

	field, _ = timed('outline', outline, text, True, axes, path, melted)
	if rounded > 0:
		field = nd.gaussian_filter(field, 0.021 * R * rounded)        # blurring the distance to the outline rounds its corners and leaves straight edges where they are
	water = None
	if thaw > 0:
		field, water = timed('thaw', sag, field, thaw, seed)
	field, broken = timed('chips', chip, field, chips, seed, chipSize)
	shape, light, _ = bake(text, {}, True, field, rounded=rounded)
	return {
		'shape': shape, 'light': light,
		'veins': timed('veins', veins, field, seed, wander, roots),
		'lens': timed('lens', lens, field, swell(field), water),
		'breaks': timed('breaks', breaks, field, broken, cracks, seed),
	}
