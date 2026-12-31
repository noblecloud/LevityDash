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
TALL = 0.75665               # height of the digits, in units (Allo at 1.04 units per em)
WIDTH, HEIGHT = round(FIELD[0] * R), round(FIELD[1] * R)
FONT = Path(__file__).resolve().parents[2] / 'resources' / 'fonts' / 'Allo' / 'AlloVariable.ttf'
HOT = (('wght', 900), ('ROND', 52), ('opsz', 14))
COLD = (('wght', 700), ('ROND', 12), ('opsz', 14))
SLOPE = 40                  # the steepest the bumps can be, height per tile; the shader divides by it too
SMALL = '°'                 # these get no drip


def font(axes, path=FONT) -> QFont:
	"""`path` is a font file, or the name of an installed family."""
	f = QFont(QFontDatabase.applicationFontFamilies(_fontId(str(path)))[0] if Path(path).is_file() else str(path))
	f.setPixelSize(1000)
	f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
	for axis, value in axes:
		if axis == 'wght':
			f.setWeight(QFont.Weight(round(value)))
		f.setVariableAxis(QFont.Tag(axis), value)
	four = QPainterPath()                                        # every font gets digits as tall as Allo's
	four.addText(QPointF(0, 0), f, '4')
	if four.isEmpty():                                           # a font of symbols or bitmaps: nothing to size by, and glyph() takes Allo instead
		return f
	f.setPixelSize(round(TALL * R * OVER * 1000 / four.boundingRect().height()))
	return f


@lru_cache(32)
def _fontId(path: str) -> int:
	return QFontDatabase.addApplicationFont(path)


@lru_cache(64)
def glyph(char: str, axes=HOT, path=FONT) -> tuple:
	"""Signed distance to one character's outline (inside < 0), in units, with its margin and its advance."""
	f = font(axes, path)
	margin = round(0.32 * R)
	advance = QFontMetricsF(f).horizontalAdvance(char)
	w, h = (int(advance / OVER) + 2 * margin) * OVER, HEIGHT * OVER
	image = QImage(w, h, QImage.Format.Format_Grayscale8)
	image.fill(0)
	drawn = QPainterPath()
	drawn.addText(QPointF(margin * OVER, h * 0.5 + 0.30 * R * OVER), f, char)
	if drawn.isEmpty() and path != FONT:                         # the font has no such character
		return glyph(char, axes, FONT)
	drawn.setFillRule(Qt.FillRule.WindingFill)
	painter = QPainter(image)
	painter.fillPath(drawn, Qt.GlobalColor.white)
	painter.end()
	ink = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w] > 127
	distance = (nd.distance_transform_edt(~ink) - nd.distance_transform_edt(ink)).astype(np.float32) / (R * OVER)
	return distance.reshape(h // OVER, OVER, w // OVER, OVER).mean((1, 3)), margin, advance / OVER


def outline(text: str, cold=False, axes=None, path=FONT, melted=1.0) -> tuple[np.ndarray, list]:
	"""The merged digits as one signed field, and each digit's (x, y) where a drip hangs."""
	gap = (0.012 if cold else 0.004) * R
	glyphs = [glyph(c, axes or (COLD if cold else HOT), path) for c in text]
	x = WIDTH / 2 - (sum(g[2] for g in glyphs) + gap * (len(text) - 1)) / 2 + 0.02 * R
	parts = []
	for distance, margin, advance in glyphs:
		left = x - margin
		whole = int(np.floor(left))
		moved = nd.shift(distance, (0, left - whole), order=1, mode='nearest')
		field = np.full((HEIGHT, WIDTH), 0.32, np.float32)
		a, b = max(whole, 0), min(whole + moved.shape[1], WIDTH)
		if b > a:
			field[:, a:b] = moved[:, a - whole:b - whole]
		parts.append(field)
		x += advance + gap
	shown = [bool((p < 0).any()) for p in parts]                 # a wide font can push a character right out of the box
	if not any(shown):
		raise ValueError(f'{text!r} has nothing to draw')
	lowest = max(np.nonzero((p < 0).any(1))[0].max() for p, there in zip(parts, shown) if there) / R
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
		return (merged + melted * (0.0065 * _noise(rng, y, x, 0.16) + 0.0015 * _noise(rng, y, x, 0.05))).astype(np.float32), hang
	for i, (char, part) in enumerate(zip(text, parts)):
		inside = part < 0
		if char in SMALL or not (part < -0.03).any() or np.ptp(np.nonzero(inside.any(1))[0]) < 0.4 * R:  # nor does a minus sign
			continue
		edge = np.where(inside.any(0), HEIGHT - 1 - np.argmax(inside[::-1], 0), 0)
		columns = np.nonzero((part < -0.03).any(0))[0] / R
		low = np.nonzero(edge >= edge.max() - 1)[0].mean() / R
		at = np.clip(low + (0.06, -0.12)[i % 2] * np.ptp(columns), columns.min() + 0.07, columns.max() - 0.07)
		below = np.nonzero(merged[:, int(np.clip(at * R, 0, WIDTH - 1))] < 0)[0]
		if below.size:
			hang.append((round(float(at), 4), round(float(below.max() / R), 4)))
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
	if seen.any():                                                             # hairlines have no room for crust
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


def boil(size=256, frames=32, border=8, across=7, seed=17) -> QImage:
	"""The skin boiling like the sun's: cells well up, spread, push their neighbours aside and sink again. `frames` tiles, 8 across, that repeat in both
	directions and in time; slope x and y (/ SLOPE * 0.5 + 0.5) and height. The same for every number. Written to `baked/boil.png`."""
	rng = np.random.default_rng(seed)
	y, x = (np.mgrid[0:size, 0:size] / size).astype(np.float32)
	soft = lambda s: nd.gaussian_filter(rng.standard_normal((size, size)), s, mode='wrap').astype(np.float32)
	unit = lambda a: (a - a.mean()) / a.std()
	wrap = lambda a: a - np.round(a)
	warp = [(unit(soft(size / 16)) * 0.013, unit(soft(size / 16)) * 0.013) for _ in range(2)]
	grain = unit(soft(size / 42) + 0.45 * soft(size / 85) * 2)
	# Two scattered sets that take turns, so where one cell sinks another is on its way up.
	places = np.stack(np.mgrid[0:across, 0:across], -1).reshape(-1, 2)
	cells = 2 * len(places)
	home = np.concatenate([places + shift + rng.uniform(-0.36, 0.36, places.shape) for shift in (0, 0.5)]) / across
	first = rng.random(len(places))
	born = np.concatenate([first, first + 0.5 + rng.uniform(-0.12, 0.12, len(places))]) % 1
	peak, lasts, away = rng.uniform(0.8, 1.2, cells), rng.uniform(0.62, 0.92, cells), rng.random((cells, 2))
	tall = []
	for frame in range(frames):
		turn = frame / frames * 2 * np.pi
		wy, wx = (np.cos(turn) * warp[0][k] + np.sin(turn) * warp[1][k] for k in (0, 1))
		total, inner = np.zeros((size, size), np.float32), np.zeros((size, size), np.float32)
		for (cy, cx), start, top, last, (oy, ox) in zip(home, born, peak, lasts, away):
			age = ((frame / frames - start) % 1) / last
			if age >= 1:
				continue
			swell = np.sin(np.pi * age ** 0.62) ** 1.2                                       # up quickly, down slowly
			dy, dx = wrap(y + wy - cy), wrap(x + wx - cx)
			weight = np.exp(7.5 * (top * swell - (dy * dy + dx * dx) * 52 * (1.15 - 0.45 * age))) * swell
			spread = 0.55 + 1.1 * age                                                        # what is on top of it is carried outwards
			total += weight
			inner += weight * nd.map_coordinates(grain, ((dy / spread + oy) * size, (dx / spread + ox) * size), order=1, mode='grid-wrap')
		tall.append(np.log(total + 0.06) / 7.5 + 0.050 * inner / (total + 0.06))
	tall = np.stack(tall)
	tall = nd.gaussian_filter(tall, (0.6, 1.7, 1.7), mode='wrap')
	tall = np.tanh((tall - tall.mean()) / tall.std() * 0.62)
	gy, gx = ((np.roll(tall, -1, axis) - np.roll(tall, 1, axis)) * size / 2 for axis in (1, 2))
	data = (np.clip(np.stack([gx / SLOPE * 0.5 + 0.5, gy / SLOPE * 0.5 + 0.5, tall * 0.5 + 0.5], -1), 0, 1) * 255 + 0.5).astype(np.uint8)
	data = np.pad(data, ((0, 0), (border, border), (border, border), (0, 0)), mode='wrap')
	side = size + 2 * border
	sheet = data.reshape(frames // 8, 8, side, side, 3).swapaxes(1, 2).reshape(frames // 8 * side, 8 * side, 3).copy()
	return QImage(sheet.data, sheet.shape[1], sheet.shape[0], sheet.shape[1] * 3, QImage.Format.Format_RGB888).copy()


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


def lines(size=1024, border=8, seed=21) -> QImage:
	"""The frost plumes, on a repeating tile. Written to `baked/lines.png`."""
	data = np.pad((np.clip(_plumes(size, seed), 0, 1) * 255 + 0.5).astype(np.uint8), border, mode='wrap').copy()
	return QImage(data.data, data.shape[1], data.shape[0], data.shape[1], QImage.Format.Format_Grayscale8).copy()


def _pnoise(rng, sigma, size=512, aniso=(1.0, 1.0), wrap=True) -> np.ndarray:
	"""Unit smooth noise, periodic on the tile when `wrap`."""
	a = rng.standard_normal((size, size)).astype(np.float32)
	a = nd.gaussian_filter(a, (sigma * aniso[0], sigma * aniso[1]), mode='wrap' if wrap else 'reflect')
	return (a - a.mean()) / max(a.std(), 1e-6)


def _worley(rng, size, count, radius=(0.02, 0.055)) -> tuple[np.ndarray, np.ndarray]:
	"""(nearest distance in tile units, radius of that nearest cell) for `count` wrapped sites, plus a per-site radius."""
	sites = rng.random((count, 2))
	far = rng.uniform(radius[0], radius[1], count)
	y, x = np.mgrid[0:size, 0:size].astype(np.float32) / size
	tiled = np.concatenate([sites + (i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)])
	pooled = np.tile(np.arange(count), 9)
	d, k = cKDTree(tiled).query(np.stack([y.ravel(), x.ravel()], -1), k=1)
	k = pooled[k]
	return d.reshape(size, size), far[k].reshape(size, size)


def _cells(rng, size, count):
	"""Periodic Voronoi cells: (distance to the nearest site, distance across the nearest cell edge, site id)."""
	sites = rng.random((count, 2))
	y, x = np.mgrid[0:size, 0:size].astype(np.float32) / size
	tiled = np.concatenate([sites + (i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)])
	pooled = np.tile(np.arange(count), 9)
	d, k = cKDTree(tiled).query(np.stack([y.ravel(), x.ravel()], -1), k=2)
	return d[:, 0].reshape(size, size), (d[:, 1] - d[:, 0]).reshape(size, size), pooled[k[:, 0]].reshape(size, size)


def stone(size=512, border=8, seed=11) -> QImage:
	"""The basalt tile, 512 px, seamless: R height (strata, fractured facets, vesicle pits, grain), G flecks, B porosity."""
	rng = np.random.default_rng(seed)
	strata = 0.50 * _pnoise(rng, 46, size, (1.9, 0.80)) + 0.30 * _pnoise(rng, 19, size, (1.3, 0.9)) + 0.20 * _pnoise(rng, 7, size)
	_, edge, cell = _cells(rng, size, 26)
	facets = rng.uniform(-1.0, 1.0, 26)[cell].astype(np.float32) * np.clip(edge / 0.030, 0, 1)   # flat blocks, blended at their joins
	seams = np.exp(-(edge / 0.011) ** 2)                                                       # the joins themselves: thin dark lines
	d, r = _worley(rng, size, 14, (0.020, 0.058))
	pit = np.clip(1.0 - (d / np.maximum(r, 1e-4)) ** 2, 0, 1) ** 1.15
	grain = 0.45 * _pnoise(rng, 1.4, size) + 0.35 * _pnoise(rng, 2.8, size) + 0.20 * _pnoise(rng, 5.5, size)
	height = 0.53 + 0.15 * strata + 0.12 * facets - 0.10 * seams - 0.50 * pit * (0.55 + 0.45 * _pnoise(rng, 28, size)) + 0.032 * grain
	height = np.clip(height, 0, 1).astype(np.float32)
	fleck_noise = _pnoise(rng, 1.1, size) + 0.5 * _pnoise(rng, 2.6, size)
	threshold = np.quantile(fleck_noise, 0.99)
	flecks = np.clip((fleck_noise - threshold) / max(fleck_noise.max() - threshold, 1e-4), 0, 1)
	low = np.clip((0.55 - height) / 0.40, 0, 1)
	porosity = np.clip(0.62 * pit + 0.42 * low + 0.10 * _pnoise(rng, 7, size), 0, 1)
	data = np.stack([height, 0.5 + 0.5 * flecks, porosity], -1)
	data = np.pad((np.clip(data, 0, 1) * 255 + 0.5).astype(np.uint8), ((border, border), (border, border), (0, 0)), mode='wrap').copy()
	return QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888).copy()


def beads(size=512, border=8, seed=13) -> QImage:
	"""Droplet centres on a seamless 512 px tile: R hemisphere height, G threshold 0..1, B frost order 0..1."""
	rng = np.random.default_rng(seed)
	R = np.zeros((size, size), np.float32)
	G = np.ones((size, size), np.float32)
	B = np.zeros((size, size), np.float32)
	accepted = []                                          # (x, y, r)
	for radius, tries in ((30.0, 70), (15.0, 420), (7.0, 1900)):
		for _ in range(tries):
			x, y = rng.uniform(0, size, 2)
			ok = True
			for ax, ay, ar in accepted:
				dx = abs(x - ax); dx = min(dx, size - dx)
				dy = abs(y - ay); dy = min(dy, size - dy)
				if dx * dx + dy * dy < (radius + ar + 2.0) ** 2:
					ok = False
					break
			if ok:
				accepted.append((x, y, radius))
	rng2 = np.random.default_rng(seed + 1)
	for x, y, radius in accepted:
		reach = int(np.ceil(radius))
		ys = np.arange(int(y) - reach, int(y) + reach + 1)
		xs = np.arange(int(x) - reach, int(x) + reach + 1)
		gy, gx = np.meshgrid(ys, xs, indexing='ij')
		dy = (gy + 0.5 - y) / radius
		dx = (gx + 0.5 - x) / radius
		inside = dx * dx + dy * dy < 1.0
		if not inside.any():
			continue
		h = np.sqrt(np.clip(1.0 - (dx * dx + dy * dy), 0, 1)).astype(np.float32)
		wy, wx = gy % size, gx % size
		better = h > R[wy, wx]
		R[wy[better], wx[better]] = h[better]
		threshold = rng2.random()
		B[wy[inside], wx[inside]] = rng2.random()
		G[wy[inside], wx[inside]] = threshold
	data = np.stack([R, G, B], -1)
	data = np.pad((np.clip(data, 0, 1) * 255 + 0.5).astype(np.uint8), ((border, border), (border, border), (0, 0)), mode='wrap').copy()
	return QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888).copy()


def stoneseams(field, h2, seed=3) -> QImage:
	"""Per-number stone plates: upper R signed seam distance / 0.06 + 0.5, G seam width / 0.06, B plate id hash;
	lower R plate thickness / 0.06, G ice reach (0 at edges and seams .. 1 in the middle), B 0.5."""
	rng = np.random.default_rng(seed)
	fine = _up(field)
	y, x = (np.mgrid[0:fine.shape[0], 0:fine.shape[1]].astype(np.float32) / FINE + 0.5 / FINE)
	inside = fine < 0
	dist_outline = np.maximum(-fine, 0)
	# Plates, fewer and larger than the lava's crust: the same site/warp idea as crust(), scale 0.30.
	sites = rng.uniform((0, 0, -0.1), (FIELD[1] + 0.1, FIELD[0], 0.45), (max(int(FIELD[0] * FIELD[1] * 0.66 / 0.30 ** 3), 12), 3))
	warp = np.stack([0.030 * _noise(rng, y, x, 0.16) + 0.010 * _noise(rng, y, x, 0.05) for _ in range(3)], -1)
	d, k = cKDTree(sites).query(np.stack([y, x, np.zeros_like(y)], -1) + warp, k=3)
	gap = (d[..., 1] - d[..., 0]) * 0.5
	junction = d[..., 2] - d[..., 1]
	plate_id = k[..., 0]
	hashes = rng.random(len(sites)).astype(np.float32)
	width = np.clip(0.0035 + 0.0020 * _noise(rng, y, x, 0.07) + 0.009 * np.exp(-junction / 0.040), 0.0015, 0.017)
	thick = 0.036 * (1 + rng.uniform(-0.16, 0.14, len(sites))[plate_id] + 0.10 * _noise(rng, y, x, 0.03))
	wall = np.sqrt(1 - (1 - np.clip(dist_outline / 0.016, 0, 1)) ** 2)
	thick *= wall * np.clip(1.0 - (1.0 - gap / 0.012) * 0.5, 0.35, 1.0)
	reach = np.clip(np.minimum(dist_outline, gap) / 0.095, 0, 1)
	upper = (np.clip(gap / 0.06 + 0.5, 0, 1), np.clip(width / 0.06, 0, 1), hashes[plate_id])
	lower = (np.clip(thick / 0.06, 0, 1), reach, np.full_like(gap, 0.5))
	# Outside the digit the seams fade to plain plate so the outline stays clean.
	upper = tuple(np.where(inside, a, b) for a, b in zip(upper, (0.99, 0.0, 0.5)))
	lower = (np.where(inside, lower[0], 0.0), np.where(inside, lower[1], 0.0), np.full_like(gap, 0.5))
	return _picture(upper, lower)


def stonepictures(text: str, celsius: float = 20.0, times: dict = None, axes=None, path=FONT, seed=None) -> dict:
	"""Every picture the stone look reads for one number: its own hewn basalt silhouette and seams, and the ice
	pictures of the same number (so the ice skin is the ice look, with the same weather)."""
	from freeze import chip, freeze, weather
	import zlib
	times = {} if times is None else times
	seed = zlib.crc32(text.encode()) if seed is None else seed
	bake_args, _ = weather(celsius)
	ice = freeze(text, axes=axes, path=path, times=times, **bake_args)
	field, _ = outline(text, False, axes, path, 1.0)
	field, _broken = chip(field, 0.6, seed, 0.4)
	h2 = _up(swell(field), 3)
	shape, glow, _ = bake(text, times, False, field, axes, path)
	start = time.perf_counter()
	seams = stoneseams(field, h2)
	times['seams'] = round((time.perf_counter() - start) * 1000)
	return {
		'shape': shape, 'light': glow, 'stoneseams': seams,
		'iceshape': ice['shape'], 'icelight': ice['light'], 'veins': ice['veins'], 'lens': ice['lens'], 'breaks': ice['breaks'],
	}


def _up(a, order=1):
	return nd.zoom(a, 2, order=order, mode='nearest', grid_mode=True)


def _picture(upper, lower) -> QImage:
	data = np.concatenate([np.stack(upper, -1), np.stack(lower, -1)])
	data = np.ascontiguousarray((np.clip(data, 0, 1) * 255 + 0.5).astype(np.uint8))
	return QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888).copy()


def bake(text: str, times: dict = None, cold=False, field=None, axes=None, path=FONT, rounded=0.0) -> tuple[QImage, QImage, list]:
	"""The `shape` and `light` pictures for `text`, and where its drips hang. `field` is the outline when it is already known."""
	times = {} if times is None else times
	start = time.perf_counter()

	def lap(name):
		nonlocal start
		times[name], start = round((time.perf_counter() - start) * 1000), time.perf_counter()

	field, hang = outline(text, cold, axes, path) if field is None else (field, [])
	lap('outline')
	h2 = _up(swell(field), 3)
	if cold:  # a flatter slab with rounded shoulders, wider ones the rounder it is
		steep = 3.6 / (1 + 0.9 * rounded)
		h2 = np.where(h2 > 0, 0.015 * (1 - np.exp(-np.maximum(h2, 0) * steep / 0.015)), h2 * steep)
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


def rays(shape: QImage, seed=9) -> QImage:
	"""Streamers that stand off the outline, for `Lava.rays`. Above two sets of broad ones and how far from the outline / 0.5, below two sets of fine ones and
	how long they are, 0..1. `shape` is the first picture of `bake`."""
	rng = np.random.default_rng(seed)
	high, wide = shape.height() // 2, shape.width()
	raw = np.frombuffer(shape.constBits(), np.uint8).reshape(shape.height(), shape.bytesPerLine())[:high, :wide * 3].reshape(high, wide, 3)
	inside = raw[::2, ::2, 1] < 127
	near = sum(nd.gaussian_filter(inside.astype(np.float32), s * R) * w for s, w in ((0.03, 1.0), (0.09, 0.8), (0.25, 0.6)))
	gy, gx = np.gradient(np.log(near + 1e-5))
	size = np.hypot(gy, gx) + 1e-6
	gy, gx = gy / size, gx / size
	y, x = np.mgrid[0:inside.shape[0], 0:inside.shape[1]].astype(np.float32)
	run, going, step = np.zeros_like(y), ~inside, 1.5
	for _ in range(60):                                             # walk home along the slope of the glow, to where the streamer stands
		sample = lambda a: nd.map_coordinates(a, (y, x), order=1, mode='nearest')
		dy, dx = sample(gy), sample(gx)
		y, x, run = y + dy * step * going, x + dx * step * going, run + step * going
		going &= nd.map_coordinates(inside.astype(np.float32), (y, x), order=1) < 0.5
	open_, _ = nd.label(~inside)
	open_ = open_ == open_[0, 0]                                      # none in the holes of the digits: there they look like scratches
	def streaks(size):
		foot = 0.80 * _noise(rng, y / R, x / R, size) + 0.45 * _noise(rng, y / R, x / R, size * 0.45)
		return _up(nd.gaussian_filter((np.clip(0.36 + 0.24 * foot, 0, 1) * open_).astype(np.float32), 0.8))
	reach = np.clip(0.5 + 0.25 * _noise(rng, y / R, x / R, 0.12), 0, 1)
	made = np.concatenate([np.stack([streaks(size), streaks(size), _up(nd.gaussian_filter(other.astype(np.float32), 1.0))], -1) for size, other in ((0.060, run / R / 0.5), (0.024, reach))])
	out = (np.clip(made, 0, 1) * 255 + 0.5).astype(np.uint8).copy()
	return QImage(out.data, out.shape[1], out.shape[0], out.shape[1] * 3, QImage.Format.Format_RGB888).copy()


def main() -> None:
	from PySide6.QtGui import QGuiApplication
	app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
	cold = '--ice' in sys.argv
	stone_ = '--stone' in sys.argv
	sys.argv = [a for a in sys.argv if a not in ('--ice', '--stone')]
	text = sys.argv[1]
	if text == '--tiles':
		boil().save(str(Path(__file__).resolve().parent / 'baked' / 'boil.png'), 'PNG', 20)
		lines().save(str(Path(__file__).resolve().parent / 'baked' / 'lines.png'))
		frost().save(str(Path(__file__).resolve().parent / 'baked' / 'frost.png'))
		stone().save(str(Path(__file__).resolve().parent / 'baked' / 'stone.png'))
		beads().save(str(Path(__file__).resolve().parent / 'baked' / 'beads.png'))
		return
	out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent / 'baked'
	out.mkdir(parents=True, exist_ok=True)
	times = {}
	if cold:
		from freeze import freeze
		for name, picture in freeze(text, times=times).items():
			picture.save(str(out / f'{name}.png'))
		print(text, sum(times.values()), 'ms', times)
		return
	if stone_:
		f = float(sys.argv[3]) if len(sys.argv) > 3 else 62.0
		for name, picture in stonepictures(text, (f - 32) / 1.8, times=times).items():
			picture.save(str(out / f'{name}.png'))
		print(text, f'{f:g}F', sum(times.values()), 'ms', times)
		return
	shape, glow, hang = bake(text, times)
	shape.save(str(out / 'shape.png'))
	glow.save(str(out / 'light.png'))
	rays(shape).save(str(out / 'rays.png'))
	(out / 'drips.json').write_text(json.dumps(hang))
	print(text, sum(times.values()), 'ms', times, hang)


if __name__ == '__main__':
	main()
