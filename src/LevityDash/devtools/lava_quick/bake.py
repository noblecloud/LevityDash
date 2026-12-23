#!/usr/bin/env python
"""Works out everything about a lava number that only changes with the number: `python bake.py 98° [OUTDIR] [--ice]`.

The result is two opaque pictures for `shaders/lava.frag` (README.md has the layout) and where the drips hang. The digits are a signed field in a
box of 2.5 x 1.7 units, merged with a smooth minimum and swollen like a liquid (Poisson equation). The crust needs no volume: its plates are cut
at points on the visible surface, and the liquid's own radius of curvature says how far a layer of rock pushes the surface out.
"""
import json
import sys
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from scipy import ndimage as nd, sparse
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree

FIELD = 2.5, 1.7
R = 150                     # samples per unit for the shape; the pictures have twice that
FINE = 2 * R
OVER = 4                    # oversampling of the font outline
SIZE = 1.04                 # em, in units
WIDTH, HEIGHT = round(FIELD[0] * R), round(FIELD[1] * R)
FONT = Path(__file__).resolve().parents[2] / 'resources' / 'fonts' / 'Allo' / 'AlloVariable.ttf'
HOT = (('wght', 850), ('ROND', 100), ('opsz', 14))
COLD = (('wght', 700), ('ROND', 12), ('opsz', 14))
SLOPE = 40                  # the steepest the bumps can be, height per tile; the shader divides by it too
SMALL = '°'                 # these get no drip


def font(axes) -> QFont:
	families = QFontDatabase.applicationFontFamilies(_fontId())
	f = QFont(families[0])
	f.setPixelSize(round(SIZE * R * OVER))
	f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
	for axis, value in axes:
		f.setVariableAxis(QFont.Tag(axis), value)
	return f


@lru_cache(1)
def _fontId() -> int:
	return QFontDatabase.addApplicationFont(str(FONT))


@lru_cache(32)
def glyph(char: str, axes=HOT) -> tuple:
	"""Signed distance to one character's outline (inside < 0), in units, with its margin and its advance."""
	f = font(axes)
	margin = round(0.32 * R)
	advance = QFontMetricsF(f).horizontalAdvance(char)
	w, h = (int(advance / OVER) + 2 * margin) * OVER, HEIGHT * OVER
	image = QImage(w, h, QImage.Format.Format_Grayscale8)
	image.fill(0)
	path = QPainterPath()
	path.addText(QPointF(margin * OVER, h * 0.5 + 0.30 * R * OVER), f, char)
	path.setFillRule(Qt.FillRule.WindingFill)
	painter = QPainter(image)
	painter.fillPath(path, Qt.GlobalColor.white)
	painter.end()
	ink = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w] > 127
	distance = (nd.distance_transform_edt(~ink) - nd.distance_transform_edt(ink)).astype(np.float32) / (R * OVER)
	return distance.reshape(h // OVER, OVER, w // OVER, OVER).mean((1, 3)), margin, advance / OVER


def outline(text: str, cold=False) -> tuple[np.ndarray, list]:
	"""The merged digits as one signed field, and each digit's (x, y) where a drip hangs."""
	gap = (0.012 if cold else 0.004) * R
	glyphs = [glyph(c, COLD if cold else HOT) for c in text]
	x = WIDTH / 2 - (sum(g[2] for g in glyphs) + gap * (len(text) - 1)) / 2 + 0.02 * R
	parts = []
	for distance, margin, advance in glyphs:
		left = x - margin
		whole = int(np.floor(left))
		moved = nd.shift(distance, (0, left - whole), order=1, mode='nearest')
		field = np.full((HEIGHT, WIDTH), 0.32, np.float32)
		a, b = max(whole, 0), min(whole + moved.shape[1], WIDTH)
		field[:, a:b] = moved[:, a - whole:b - whole]
		parts.append(field)
		x += advance + gap
	lowest = max(np.nonzero((p < 0).any(1))[0].max() for p in parts) / R
	down = np.clip((np.arange(HEIGHT, dtype=np.float32)[:, None] / R - (lowest - 0.75)) / 0.75, 0, 1) ** 1.5
	for i, char in enumerate(text):
		if cold:
			parts[i] = nd.gaussian_filter(parts[i], 0.7)
		elif char not in SMALL:  # weight sinks: lower strokes are fatter
			parts[i] = nd.gaussian_filter(parts[i], 1 + 0.014 * R) - 0.002 - 0.018 * down
	k = 0.008 if cold else 0.0212
	merged = -k * np.log(sum(np.exp(-np.clip(p, -2, 2) / k) for p in parts))
	merged = nd.gaussian_filter(merged, 0.7 if cold else 1.2)
	hang = []
	if cold:  # the outline has melted a little and frozen again
		y, x = np.mgrid[0:HEIGHT, 0:WIDTH] / R
		rng = np.random.default_rng(4)
		return (merged + 0.0065 * _noise(rng, y, x, 0.16) + 0.0015 * _noise(rng, y, x, 0.05)).astype(np.float32), hang
	for i, (char, part) in enumerate(zip(text, parts)):
		inside = part < 0
		if char in SMALL or np.ptp(np.nonzero(inside.any(1))[0]) < 0.4 * R:  # nor does a minus sign
			continue
		edge = np.where(inside.any(0), HEIGHT - 1 - np.argmax(inside[::-1], 0), 0)
		columns = np.nonzero((part < -0.03).any(0))[0] / R
		low = np.nonzero(edge >= edge.max() - 1)[0].mean() / R
		at = np.clip(low + (0.06, -0.12)[i % 2] * np.ptp(columns), columns.min() + 0.07, columns.max() - 0.07)
		hang.append((round(float(at), 4), round(float(np.nonzero(merged[:, int(at * R)] < 0)[0].max() / R), 4)))
	return merged, hang


def swell(field: np.ndarray) -> np.ndarray:
	"""Height squared of the liquid over the outline: surface tension as a Poisson equation. Negative outside."""
	inside = field < 0
	inside[[0, -1]] = inside[:, [0, -1]] = False
	n = int(inside.sum())
	index = np.full(inside.shape, -1)
	index[inside] = np.arange(n)
	i, j = np.nonzero(inside)
	rows, columns = [np.arange(n)], [np.arange(n)]
	for di, dj in (1, 0), (-1, 0), (0, 1), (0, -1):
		q = index[i + di, j + dj]
		rows.append(np.nonzero(q >= 0)[0])
		columns.append(q[q >= 0])
	values = np.concatenate([np.full(n, 4.0), np.full(sum(map(len, rows[1:])), -1.0)])
	matrix = sparse.csc_matrix((values, (np.concatenate(rows), np.concatenate(columns))), (n, n))
	height = -0.09 * nd.distance_transform_edt(~inside) / R
	height[inside] = spsolve(matrix, np.full(n, 1 / R ** 2), permc_spec='MMD_AT_PLUS_A')
	return nd.gaussian_filter(1.25 * 1.6 * height, 1.41).astype(np.float32)


def _noise(rng, y, x, size: float) -> np.ndarray:
	"""Smooth noise of about unit strength at the points y, x; `size` in units."""
	step = size / 5
	grid = nd.gaussian_filter(rng.standard_normal([int(side / step) + 14 for side in (FIELD[1] + 0.4, FIELD[0])]).astype(np.float32), 2.5)
	return nd.map_coordinates(grid / grid.std(), (y / step + 2.5, x / step + 2.5), order=1, mode='nearest')


def crust(field, h2, amount=0.16, thick=0.036, scale=0.17, seed=3) -> tuple:
	"""Plates of cooled rock on part of the surface: cover, thickness, normal x and y. All at the fine size."""
	rng = np.random.default_rng(seed)
	gy, gx = np.gradient(h2 * 0.5, 1 / FINE)
	inside = h2 > 0
	reach = field < thick * 1.4
	away, (ni, nj) = nd.distance_transform_edt(~inside, return_indices=True)
	radius = np.sqrt(np.maximum(h2, 0) + gx ** 2 + gy ** 2)[ni, nj]           # of the round surface under each point
	under = np.where(inside, h2, -away / FINE * (2 * radius + away / FINE))    # carried on past the outline as the same circle
	h = np.sqrt(np.maximum(h2, 0))[ni, nj]
	i, j = np.nonzero(reach)
	z = h[i, j]
	y, x = ni[i, j] / FINE + 0.5 * (0.15 - z), nj[i, j] / FINE               # steep sides are longer than they look
	facing = np.clip(z / 0.12, 0, 1)
	body = nd.maximum_filter(h2[::2, ::2], round(0.05 * R))[ni[i, j] // 2, nj[i, j] // 2]
	big = _noise(rng, y, x, 0.20) + 0.10 * _noise(rng, y, x, 0.045) + 0.02 * _noise(rng, y, x, 0.018) - 0.55 * facing - 3 * np.clip(1 - body / 0.0085, 0, 1)
	seen = inside[i, j] & (facing > 0.2)
	on = np.zeros(h2.shape, bool)
	on[i, j] = big > np.quantile(big[seen], 1 - amount)
	on = nd.gaussian_filter(on.astype(np.float32), 2.5) > 0.5
	on &= reach
	labels, _ = nd.label(on)
	area = np.bincount(labels.ravel())
	on &= area[labels] > 0.006 * FINE ** 2                                     # no crumbs
	keep = on[i, j]
	i, j, y, x, z = i[keep], j[keep], y[keep], x[keep], z[keep]
	warp = np.stack([_noise(rng, y, x, 0.06) * 0.016 + _noise(rng, y, x, 0.02) * 0.004 for _ in range(3)], -1)
	sites = rng.uniform((0, 0, -0.1), (FIELD[1] + 0.1, FIELD[0], 0.45), (int(FIELD[0] * FIELD[1] * 0.66 / scale ** 3), 3))
	d, k = cKDTree(sites).query(np.stack([y, x, z], -1) + warp, k=2)
	gap = (d[:, 1] - d[:, 0]) * 0.5
	plate = np.clip((gap - 0.0025) / (0.0095 + 0.003 * np.clip(_noise(rng, y, x, 0.08), -1, 2)), 0, 1)     # 0 in the cracks
	lift = rng.uniform(-0.16, 0.14, len(sites))[k[:, 0]] * plate - (1 - plate ** 0.7) * 0.92 + 0.10 * _noise(rng, y, x, 0.03)
	side = nd.distance_transform_edt(on)[i, j] / FINE
	wall = np.sqrt(1 - (1 - np.clip(side / 0.016, 0, 1)) ** 2)                 # rounded, broken edge
	layer = np.zeros(h2.shape, np.float32)
	layer[i, j] = np.maximum(thick * (1 + lift) * wall, 0)
	layer = nd.gaussian_filter(layer, 0.9)
	top = under + layer * (2 * radius + layer)
	cover = np.clip(nd.gaussian_filter((on & (top > 0)).astype(np.float32), 0.9) * 2 - 0.5, 0, 1)
	gy, gx = np.gradient(top * 0.5, 1 / FINE)
	height = np.sqrt(np.maximum(top, 4e-4))
	rough = rng.standard_normal(h2.shape).astype(np.float32)
	a, b = nd.gaussian_filter(rough, 2.2), nd.gaussian_filter(rough[::-1], 1.1)
	ry, rx = np.gradient(0.0012 * a / a.std() + 0.0005 * b / b.std(), 1 / FINE)
	gx, gy = gx / height + rx, gy / height + ry
	n = np.sqrt(gx ** 2 + gy ** 2 + 1)
	return cover, layer, -gx / n, gy / n


def _blur(a, sigma):
	"""A wide blur, done small."""
	step = max(1, int(sigma / 5))
	if step == 1:
		return nd.gaussian_filter(a, sigma)
	h, w = (-(-s // step) * step for s in a.shape)
	small = np.pad(a, ((0, h - a.shape[0]), (0, w - a.shape[1]))).reshape(h // step, step, w // step, step).mean((1, 3))
	pad = int(3 * sigma / step)
	small = nd.gaussian_filter(np.pad(small, pad), sigma / step)[pad:-pad, pad:-pad]
	at = [(np.arange(s) + 0.5) / step - 0.5 for s in a.shape]
	return nd.map_coordinates(small, np.meshgrid(*at, indexing='ij'), order=1, mode='nearest')


def light(field, cover) -> tuple:
	"""What the liquid spills round it: wide, near, the column of hot air above it, and the light reaching the crust."""
	hot = np.clip(0.5 - field * R, 0, 1) * (1 - 0.95 * cover)
	reach = 2.653 * R
	wide = sum(w * _blur(hot, s * reach) for s, w in ((0.030, 0.030), (0.080, 0.020), (0.20, 0.012))) / 0.062
	near = sum(w * _blur(hot, s * reach) for s, w in ((0.003, 0.070), (0.010, 0.045))) / 0.115
	source, row, air = np.clip(0.5 - field / 0.05, 0, 1), np.zeros(field.shape[1]), np.zeros_like(field)
	for y in range(len(field) - 1, -1, -1):
		row = np.maximum(nd.gaussian_filter1d(row, 1.0) * 0.985, source[y])
		air[y] = row
	ease = lambda size: np.clip(np.minimum(np.arange(size) + 0.5, size - np.arange(size) - 0.5) / (0.22 * R), 0, 1) ** 2
	fade = np.sqrt(np.outer(ease(field.shape[0]), ease(field.shape[1])))       # to nothing at the edge of the box, or the box shows
	return wide * fade, near, nd.gaussian_filter(air, 5) * fade, nd.gaussian_filter(hot, R * 0.035)


def bumps(size=512, border=8, seed=11) -> QImage:
	"""A repeating skin of rounded lumps, the same for every number: slope x and y, height. Written to `baked/bumps.png`."""
	rng = np.random.default_rng(seed)
	y, x = np.mgrid[0:size, 0:size] / size
	soft = lambda s: nd.gaussian_filter(rng.standard_normal((size, size)), s, mode='wrap')
	unit = lambda a: (a - a.mean()) / a.std()

	def lumps(n, warp):
		points = (np.stack(np.mgrid[0:n, 0:n], -1).reshape(-1, 2) + rng.random((n * n, 2)) * 0.9) / n
		points = np.concatenate([points + (i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)])
		at = np.stack([y + warp * unit(soft(size / 18)), x + warp * unit(soft(size / 18))], -1).reshape(-1, 2)
		d, _ = cKDTree(points).query(at, k=4)
		near = -np.log(np.exp(-(d * n) ** 2 * 6).sum(1)) / 6                 # a soft nearest distance: round tops, soft valleys
		return unit(-near.reshape(size, size))

	height = lumps(7, 0.018) + 0.24 * lumps(15, 0.008)
	height = np.tanh(unit(nd.gaussian_filter(height, 3.0, mode='wrap')) * 0.55)
	gy, gx = ((np.roll(height, -1, axis) - np.roll(height, 1, axis)) * size / 2 for axis in (0, 1))
	data = np.stack([gx / SLOPE * 0.5 + 0.5, gy / SLOPE * 0.5 + 0.5, height * 0.5 + 0.5], -1)
	data = np.pad((np.clip(data, 0, 1) * 255 + 0.5).astype(np.uint8), ((border, border), (border, border), (0, 0)), mode='wrap').copy()
	return QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888).copy()


def frost(size=512, border=8, seed=5) -> QImage:
	"""A repeating skin of frost: feathered crystals, fine grain and a few cracks. Written to `baked/frost.png`."""
	rng = np.random.default_rng(seed)
	y, x = np.mgrid[0:size, 0:size].astype(np.float32)
	soft = lambda s: nd.gaussian_filter(rng.standard_normal((size, size)), s, mode='wrap')
	unit = lambda a: (a - a.mean()) / a.std()

	def ridges(stretch, across, turn):
		"""Needles: noise drawn out along directions that wander slowly."""
		noise, angle = rng.standard_normal((size, size)), unit(soft(size / 14)) * 0.9 + turn
		total = np.zeros((size, size))
		for step in np.linspace(-1, 1, 15):
			total += nd.map_coordinates(noise, (y + np.sin(angle) * step * stretch, x + np.cos(angle) * step * stretch), order=1, mode='grid-wrap') * (1 - 0.7 * abs(step))
		return unit(nd.gaussian_filter(total, across, mode='wrap'))

	needles = np.maximum(ridges(9, 1.3, 0.4), ridges(9, 1.3, 1.9))
	clouds = unit(sum(unit(soft(sigma)) * weight for sigma, weight in ((40, 1.0), (18, 0.50), (8, 0.34), (3.5, 0.24), (1.6, 0.16))))
	feathers = unit(clouds + 0.20 * unit(needles))
	points = rng.random((9, 2)) * size
	points = np.concatenate([points + (i * size, j * size) for i in (-1, 0, 1) for j in (-1, 0, 1)])
	at = np.stack([y + 13 * unit(soft(26)) + 4 * unit(soft(7)), x + 13 * unit(soft(26)) + 4 * unit(soft(7))], -1).reshape(-1, 2)
	d, _ = cKDTree(points).query(at, k=2)
	crack = np.exp(-((d[:, 1] - d[:, 0]).reshape(size, size) / 2.6) ** 2) * np.clip(unit(soft(34)) * 0.8 + 0.25, 0, 1)
	data = np.stack([feathers * 0.16 + 0.5, unit(needles + 0.6 * unit(soft(0.8))) * 0.16 + 0.5, crack], -1)
	data = np.pad((np.clip(data, 0, 1) * 255 + 0.5).astype(np.uint8), ((border, border), (border, border), (0, 0)), mode='wrap').copy()
	return QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888).copy()


def _plumes(size, seed):
	"""How thick the frost is on a repeating tile: the same plumes that grow on the frosted glass cards."""
	sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'glass_quick'))
	from make_frost import Sheet

	half = size // 2
	grown = Sheet(size * 2, size * 2, seed)
	rng = grown.rng
	n = 5
	for k in range(n * n):
		at = half + (np.array([k % n, k // n]) + rng.random(2)) * size / n
		length = rng.uniform(190, 430)
		grown.plume(at[0], at[1], rng.uniform(0, 2 * np.pi), length, length * rng.uniform(0.24, 0.36), rng.uniform(0, 0.4))
	# What grew over a side comes back in at the other one; where two meet, the first to arrive stays.
	fold = lambda a: np.roll(a, (-half, -half), (0, 1)).reshape(2, size, 2, size).transpose(0, 2, 1, 3).reshape(4, size, size)
	first = fold(grown.arrive).argmin(0)[None]
	return np.take_along_axis(fold(grown.thick), first, 0)[0]


def _cracks(size, seed):
	"""Straight runs with sudden small turns, splitting now and then, on a repeating tile."""
	rng = np.random.default_rng(seed)
	strokes = []

	def crack(at, angle, length, level=0):
		points = [at]
		while length > 0:
			run = rng.uniform(0.012, 0.055)
			heading = angle + rng.normal(0, 0.42)
			points.append(points[-1] + np.array([np.cos(heading), np.sin(heading)]) * run)
			length -= run
			if level < 2 and rng.random() < 0.28:
				crack(points[-1], heading + rng.choice([-1, 1]) * rng.uniform(0.5, 1.1), length * rng.uniform(0.25, 0.6), level + 1)
		strokes.append((points, (0.0030, 0.0020, 0.0014)[level], (1.0, 0.8, 0.6)[level]))

	for i in range(3):
		for j in range(2):
			crack(np.array([i / 3, j / 2]) + rng.random(2) / 3, rng.uniform(0, 2 * np.pi), rng.uniform(0.25, 0.55))
	image = QImage(size, size, QImage.Format.Format_Grayscale8)
	image.fill(0)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	for points, wide, shade in strokes:
		points = np.asarray(points) * size
		pen = QPen(QColor.fromRgbF(1, 1, 1, shade))
		pen.setCapStyle(Qt.PenCapStyle.RoundCap)
		for k, (a, b) in enumerate(zip(points, points[1:])):
			pen.setWidthF(max(wide * size * (1 - 0.75 * k / len(points)), 0.7))    # thinner towards the tip
			painter.setPen(pen)
			for dx in (-size, 0, size):
				for dy in (-size, 0, size):
					painter.drawLine(QPointF(a[0] + dx, a[1] + dy), QPointF(b[0] + dx, b[1] + dy))
	painter.end()
	return np.frombuffer(image.constBits(), np.uint8).reshape(size, image.bytesPerLine())[:, :size].astype(np.float32) / 255


def lines(size=1024, border=8, seed=21) -> QImage:
	"""What is drawn on and in the ice, on a repeating tile: frost plumes, cracks, and the broken walls behind the cracks. Written to `baked/lines.png`."""
	cracks = _cracks(size, seed)
	# A crack goes back into the block (up and to the right on the screen), fainter the deeper it is.
	walls, steps = np.zeros_like(cracks), 56
	for k in range(steps):
		walls = np.maximum(walls, nd.shift(cracks, (-0.877 * k, 0.48 * k), order=1, mode='grid-wrap') * (1 - k / steps))
	walls = nd.gaussian_filter(walls, 1.0, mode='wrap')
	data = np.stack([_plumes(size, seed), cracks, walls], -1)
	data = np.pad((np.clip(data, 0, 1) * 255 + 0.5).astype(np.uint8), ((border, border), (border, border), (0, 0)), mode='wrap').copy()
	return QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888).copy()


def veins(field, seed=7) -> QImage:
	"""What grows into clear ice from its edges: R a dense fur of short fibres, G a few long roots that branch, B the haze round both.

	Every strand is a walk that starts on the outline, heads inwards and drifts; it stops where the digit does.
	"""
	rng = np.random.default_rng(seed)
	scale = 4 * R
	w, h = round(FIELD[0] * scale), round(FIELD[1] * scale)
	gy, gx = np.gradient(nd.gaussian_filter(field, 1.5))
	rim = np.argwhere((field < -0.003) & (field > -0.012))
	around = len(rim) / R / (0.009 * R)                          # length of the outline, in units

	def walk(start, angle, length, steps, wander):
		"""Many strands at once: points (strand, step, xy) in units and how many of each strand's points are inside."""
		turn = rng.normal(0, wander, len(start))[:, None] + rng.normal(0, wander * 0.8, (len(start), steps))
		a = angle[:, None] + np.cumsum(turn, 1)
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
		points, _, inside = walk(start, angle, rng.uniform(low, high, len(start)), 9, 0.13)
		fur.append((points, inside, wide, shade))
	roots = []
	start, angle = from_rim(max(int(around * 4.6), 4), 0.35)
	reach = rng.uniform(0.14, 0.42, len(start))
	for wide, shade, each in ((0.0044, 0.90, 5), (0.0029, 0.72, 3), (0.0019, 0.55, 0)):
		steps = 18
		points, a, inside = walk(start, angle, reach, steps, 0.075)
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


def lens(field, swollen) -> QImage:
	"""How clear ice bends what is behind it: above, which way its bulging front leans; below, which way its sides face, without their small wobbles."""
	gy, gx = np.gradient(nd.gaussian_filter(np.maximum(swollen, 0), 2.0), 1 / R)
	most = np.percentile(np.hypot(gx, gy)[field < -0.01], 95)
	sy, sx = np.gradient(nd.gaussian_filter(field, 4.0), 1 / R)
	size = np.maximum(np.hypot(sx, sy), 1e-3)
	half = lambda a: _up(a * 0.5 + 0.5)
	none = np.zeros_like(_up(field))
	return _picture((half(-gx / most * 0.8), half(-gy / most * 0.8), none), (half(sx / size), half(sy / size), none))


def _up(a, order=1):
	return nd.zoom(a, 2, order=order, mode='nearest', grid_mode=True)


def _picture(upper, lower) -> QImage:
	data = np.concatenate([np.stack(upper, -1), np.stack(lower, -1)])
	data = np.ascontiguousarray((np.clip(data, 0, 1) * 255 + 0.5).astype(np.uint8))
	return QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888).copy()


def bake(text: str, times: dict = None, cold=False) -> tuple[QImage, QImage, list]:
	"""The `shape` and `light` pictures for `text`, and where its drips hang."""
	times = {} if times is None else times
	start = time.perf_counter()

	def lap(name):
		nonlocal start
		times[name], start = round((time.perf_counter() - start) * 1000), time.perf_counter()

	field, hang = outline(text, cold)
	lap('outline')
	h2 = _up(swell(field), 3)
	if cold:  # a flatter slab with rounded shoulders
		h2 = np.where(h2 > 0, 0.015 * (1 - np.exp(-np.maximum(h2, 0) * 3.6 / 0.015)), h2 * 3.6)
	fine = _up(field)
	gy, gx = np.gradient(h2 * 0.5, 1 / FINE)
	n = np.sqrt(gx ** 2 + gy ** 2 + np.maximum(h2, 1e-5))
	lap('swell')
	cover, layer, cx, cy = crust(fine, h2) if not cold else (np.zeros_like(fine),) * 4
	lap('crust')
	wide, near, air, inner = (_up(c) for c in light(field, cover[::2, ::2]))
	lap('light')
	half = lambda a: a * 0.5 + 0.5
	shape = _picture((np.sqrt(np.maximum(h2, 0)) / 0.22, fine / 0.16 + 0.5, half(-gx / n)), (half(gy / n), cover, layer / 0.06))
	glow = _picture((half(cx), half(cy), wide), (near, air, inner))
	lap('pictures')
	return shape, glow, hang


def main() -> None:
	from PySide6.QtGui import QGuiApplication
	app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
	cold = '--ice' in sys.argv
	sys.argv = [a for a in sys.argv if a != '--ice']
	text = sys.argv[1]
	if text == '--tiles':
		bumps().save(str(Path(__file__).resolve().parent / 'baked' / 'bumps.png'))
		lines().save(str(Path(__file__).resolve().parent / 'baked' / 'lines.png'))
		frost().save(str(Path(__file__).resolve().parent / 'baked' / 'frost.png'))
		return
	out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent / 'baked'
	out.mkdir(parents=True, exist_ok=True)
	times = {}
	shape, glow, hang = bake(text, times, cold)
	shape.save(str(out / 'shape.png'))
	glow.save(str(out / 'light.png'))
	if cold:
		start = time.perf_counter()
		field = outline(text, cold)[0]
		veins(field).save(str(out / 'veins.png'))
		lens(field, swell(field)).save(str(out / 'lens.png'))
		times['veins'] = round((time.perf_counter() - start) * 1000)
	(out / 'drips.json').write_text(json.dumps(hang))
	print(text, sum(times.values()), 'ms', times, hang)


if __name__ == '__main__':
	main()
