"""Numbers drawn by moving air, like a long exposure of silk threads or smoke in a wind tunnel.

How the picture is built:

- The letter is first a round tube (a height field from `canvas.distance`), lit by `canvas.light`, so it has volume before it has threads.
- A soft darker translucent base fills the tube, so the number stays solid between the threads and on bright grounds.
- Body threads are streamlines seeded inside the letters. They follow an orientation field (not a direction, so an upright stem is combed
  along itself just as a bar is): mostly the stroke's own tangent, leaning to the wind, stirred by divergence-free curl noise. All lines are
  stepped together with RK2. Each is shaded where it lies on the tube, with the silk sheen of a fibre (Kajiya-Kay).
- They go down in three layers (deep, middle, glints), so there are dark threads between bright ones.
- Wisps leave the downwind side of the silhouette only, so the upwind edge stays crisp and counters stay open: they peel off along the stroke,
  turn into the wind and thin out to nothing.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import over, smoothstep, noise

#: Equal left and right, because the wind may blow either way.
REACH = (0.6, 0.3, 0.6, 0.3)

SETTINGS = {
	'speed': (0.45, 0.0, 1.0, 'how hard it blows: 0 calm and tidy, 1 a gale with long streamers'),
	'angle': (0.0, -180.0, 180.0, 'where the wind blows to on screen, degrees anticlockwise from rightward'),
	'density': (0.5, 0.0, 1.0, 'how many threads'),
	'fine': (0.5, 0.0, 1.0, 'how fine the threads are: 0 thick yarn, 1 hair'),
	'curl': (0.35, 0.0, 1.0, 'how turbulent the air is'),
	'body': (0.6, 0.0, 1.0, 'how solid the letter is beneath the threads'),
}


def _linear(c):
	c = np.asarray(c, np.float32)
	return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _srgb(c):
	c = np.clip(c, 0, 1)
	return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def _noise(canvas, size: float, salt: int, octaves: int = 1, gain: float = 0.5) -> np.ndarray:
	"""`canvas.noise`, worked out on a quarter-size grid and spread out: these fields are smooth and it is several times quicker."""
	h, w = canvas.shape
	coarse = noise((h // 4 + 2, w // 4 + 2), max(size * canvas.px / 4, 1.0), canvas.rng(salt), octaves, gain)
	y, x = np.arange(h, dtype=np.float32) / 4, np.arange(w, dtype=np.float32) / 4
	iy, ix = y.astype(np.int32), x.astype(np.int32)
	fy, fx = (y - iy)[:, None], x - ix
	rows = coarse[iy] * (1 - fy) + coarse[iy + 1] * fy
	return np.ascontiguousarray(rows[:, ix] * (1 - fx) + rows[:, ix + 1] * fx)


def _at(field: np.ndarray, p: np.ndarray) -> np.ndarray:
	"""Bilinear value of a field at points (N, 2) given as (x, y); much quicker than map_coordinates for this many small calls."""
	h, w = field.shape[:2]
	x = np.clip(p[..., 0], 0, w - 1.001)
	y = np.clip(p[..., 1], 0, h - 1.001)
	ix, iy = x.astype(np.int32), y.astype(np.int32)
	fx, fy = x - ix, y - iy
	if field.ndim == 3:
		fx, fy = fx[..., None], fy[..., None]
	i = iy * w + ix
	flat = field.reshape(h * w, *field.shape[2:])
	a = flat.take(i, 0) * (1 - fx) + flat.take(i + 1, 0) * fx
	b = flat.take(i + w, 0) * (1 - fx) + flat.take(i + w + 1, 0) * fx
	return a * (1 - fy) + b * fy


def _unit(v: np.ndarray) -> np.ndarray:
	return v / (np.sqrt((v * v).sum(-1, keepdims=True)) + 1e-9)


def _open_downwind(dist: np.ndarray, wind: np.ndarray, px: float) -> np.ndarray:
	"""1 where the air just downwind is the open air round the number: not a counter, which must stay clear."""
	h, w = dist.shape
	regions, _ = nd.label(dist > 0)
	edge = np.unique(np.concatenate((regions[0], regions[-1], regions[:, 0], regions[:, -1])))
	outside = np.isin(regions, edge[edge > 0]).astype(np.float32)
	yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
	open_air = np.ones((h, w), np.float32)
	for far in (0.02, 0.045):
		moved = np.stack((xx + wind[0] * far * px, yy + wind[1] * far * px), -1)
		# Either still in the letter or out in the open.
		open_air *= np.where(_at(dist, moved) > 0.004, _at(outside, moved), 1)
	return open_air


def _even(p: np.ndarray, amount: np.ndarray, shape, cell: float) -> np.ndarray:
	"""Thin the threads out where they crowd: where the letter turns sharply they all run into one point and pile up into a bright knot."""
	high, wide = int(shape[0] / cell) + 2, int(shape[1] / cell) + 2
	at = p / cell
	index = np.clip((at[:, 1] + 0.5).astype(np.int64), 0, high - 1) * wide + np.clip((at[:, 0] + 0.5).astype(np.int64), 0, wide - 1)
	crowd = nd.gaussian_filter(np.bincount(index, amount, high * wide).reshape(high, wide).astype(np.float32), 0.7)
	full = crowd[crowd > crowd.max() * 0.05]
	if not full.size:
		return amount
	share = np.minimum(1.0, 1.2 * np.percentile(full, 65) / (crowd + 1e-6)).astype(np.float32)
	return amount * _at(share, at)


def _corners(canvas, dist: np.ndarray, wind: np.ndarray, radius: float) -> np.ndarray:
	"""Weight, 0-1, around corners that point into the wind. They are found from the tight angle inside them: open air (not a counter) with
	letter on more than half of its surroundings, and most of that letter upwind."""
	regions, _ = nd.label(dist > 0)
	edge = np.unique(np.concatenate((regions[0], regions[-1], regions[:, 0], regions[:, -1])))
	wrapped = nd.gaussian_filter(canvas.mask, radius)
	ys, xs = np.nonzero((wrapped > 0.52) & (dist > 0.004) & np.isin(regions, edge[edge > 0]))
	notch = np.stack((xs, ys), -1).astype(np.float32)
	# the way from the inside of the angle out to its tip is the way to where there is most letter
	dy, dx = np.gradient(wrapped)
	to_tip = _unit(np.stack((dx[ys, xs], dy[ys, xs]), -1))
	keep = to_tip @ wind < -0.45
	notch, to_tip = notch[keep], to_tip[keep]
	found = np.zeros(dist.shape, np.float32)
	if len(notch):
		at = np.round(notch + to_tip * (radius * 2.6)).astype(np.int64)
		found[np.clip(at[:, 1], 0, dist.shape[0] - 1), np.clip(at[:, 0], 0, dist.shape[1] - 1)] = 1
		found = nd.gaussian_filter(found, radius)
		found = smoothstep(0.0, 0.06, found)
	return found


def _trace(seeds: np.ndarray, first: np.ndarray, steps: int, step: float, heading) -> np.ndarray:
	"""Every line at once with RK2 (midpoint). `heading(p, last, i)` gives unit directions; `last` settles which way along an orientation."""
	path = np.empty((steps + 1, len(seeds), 2), np.float32)
	path[0], last = seeds, first
	for i in range(steps):
		middle = path[i] + heading(path[i], last, i) * (step / 2)
		last = heading(middle, last, i)
		path[i + 1] = path[i] + last * step
	return path


class _Layer:
	"""Threads piled up: how much of each sample they cover, and their mean colour there."""

	def __init__(self, shape):
		self.shape, self.sum = shape, np.zeros((shape[0] * shape[1], 4))

	def add(self, p: np.ndarray, weight: np.ndarray, colour: np.ndarray):
		h, w = self.shape
		keep = (weight > 1e-4) & (p[:, 0] >= 0) & (p[:, 0] < w - 1) & (p[:, 1] >= 0) & (p[:, 1] < h - 1)
		p, weight, colour = p[keep], weight[keep], colour[keep]
		ix, iy = p[:, 0].astype(np.int64), p[:, 1].astype(np.int64)
		fx, fy = p[:, 0] - ix, p[:, 1] - iy
		base = iy * w + ix
		index = np.concatenate((base, base + 1, base + w, base + w + 1))
		share = np.concatenate(((1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy)) * np.tile(weight, 4)
		self.sum[:, 3] += np.bincount(index, share, h * w)
		for c in range(3):
			self.sum[:, c] += np.bincount(index, share * np.tile(colour[:, c], 4), h * w)

	def picture(self, sigma: float) -> np.ndarray:
		acc = self.sum.reshape(*self.shape, 4).astype(np.float32)
		if sigma > 0.2:
			# Blurring only where there is anything saves a good part of the time.
			rows, columns = np.nonzero(acc[..., 3].any(1))[0], np.nonzero(acc[..., 3].any(0))[0]
			if len(rows):
				pad = int(3 * sigma) + 2
				part = slice(max(rows[0] - pad, 0), rows[-1] + pad + 1), slice(max(columns[0] - pad, 0), columns[-1] + pad + 1)
				acc[part] = nd.gaussian_filter(acc[part], (sigma, sigma, 0), truncate=2.5)
		density = acc[..., 3:]
		alpha = 1 - np.exp(-1.6 * density)
		return np.concatenate((acc[..., :3] / (density + 1e-6) * alpha, alpha), -1)


def render(canvas, speed=0.45, angle=0.0, density=0.5, fine=0.5, curl=0.35, body=0.6):
	h, w = canvas.shape
	px = float(canvas.px)
	rng = canvas.rng(11)
	light = canvas.light
	# Laid out in rows once: the distance transform hands it over in columns, and `_at` would copy it on every call.
	dist = np.ascontiguousarray(canvas.distance)
	inside = canvas.mask > 0.5
	if not inside.any():
		return np.zeros((h, w, 4), np.float32)
	small = 1 - float(smoothstep(45, 170, px))  # 1 where single threads can no longer be seen
	stroke = float(np.clip(canvas.stroke, 0.035, 0.16))
	radius = max(stroke * px, 1.5)

	turn = np.radians(angle)
	wind = np.array((np.cos(turn), -np.sin(turn)), np.float32)

	# The tube: a rounded height over each stroke, and its normals.
	depth = np.clip(-dist / (stroke * 1.05), 0, 1)
	height = nd.gaussian_filter(np.sqrt(depth * (2 - depth)), max(radius * 0.16, 0.7))
	hy, hx = np.gradient(height)
	slope = np.stack((hx, hy), -1).astype(np.float32) * radius
	normal = _unit(np.dstack((-slope, np.ones((h, w), np.float32))))
	toward = _unit(np.array(light.toward, np.float32))
	facing = normal @ toward
	half = _unit(toward + np.array((0, 0, 1), np.float32))

	# Air: divergence-free eddies from a stream function, and the mean wind.
	eddy_size = 0.42
	psi = _noise(canvas, eddy_size, 3, 2, 0.35)
	py, px_ = np.gradient(psi)
	eddy = np.stack((py, -px_), -1).astype(np.float32) * (eddy_size * px * 0.33)
	stir = curl * (0.35 + 0.65 * speed)
	air = _unit(wind + eddy * (stir * 0.95)).astype(np.float32)

	# Which way the strokes run, as a doubled angle so that opposite directions agree and the medial line has no seam.
	soft = nd.gaussian_filter(dist, max(radius * 0.18, 0.8))
	gy, gx = np.gradient(soft)
	spread = max(radius * 0.55, 1.0)
	jxx, jyy, jxy = (nd.gaussian_filter(f, spread) for f in (gx * gx, gy * gy, gx * gy))
	strength = np.hypot(jxx - jyy, 2 * jxy) + 1e-12
	along = np.stack(((jyy - jxx) / strength, -2 * jxy / strength), -1)
	sure = np.clip(strength / (jxx + jyy + 1e-12), 0, 1)[..., None]
	# A sharp turn on the upwind side (the foot of a 2) would fan every strand into one bright point, so there the strokes' directions are
	# averaged over a wider patch and the strands sweep round the corner together.
	turning = _corners(canvas, dist, wind, radius)
	if turning.any():
		wxx, wyy, wxy = (nd.gaussian_filter(f, spread * 2) for f in (gx * gx, gy * gy, gx * gy))
		broad = np.hypot(wxx - wyy, 2 * wxy) + 1e-12
		along += (np.stack(((wyy - wxx) / broad, -2 * wxy / broad), -1) - along) * turning[..., None]
		along /= np.sqrt((along * along).sum(-1, keepdims=True)) + 1e-9
		sure += (np.clip(broad / (wxx + wyy + 1e-12), 0, 1)[..., None] - sure) * turning[..., None]
	wx, wy = float(wind[0]), float(wind[1])
	lean = np.array((wx * wx - wy * wy, 2 * wx * wy), np.float32)
	near = smoothstep(0.09, 0.0, dist)[..., None]
	hold = near * sure * (0.96 - 0.12 * speed - 0.2 * speed ** 3)
	mixed = along * hold + lean * (1 - hold)
	# A slow twist of the orientation, so strands cross a little like real silk and are not contour lines.
	twist = (_noise(canvas, 0.3, 5) * (0.09 + 0.3 * stir)).astype(np.float32)
	regions, _ = nd.label(dist > -0.004)
	rim = np.unique(np.concatenate((regions[0], regions[-1], regions[:, 0], regions[:, -1])))
	counters = (dist > 0) & ~np.isin(regions, rim[rim > 0])
	# Round a counter the strands run true: a twist there curls one into a stray hook standing in the hole.
	clear_of_counter = np.ones((h, w), np.float32)
	if counters.any():
		clear_of_counter = smoothstep(stroke * 0.8, stroke * 2.4, nd.distance_transform_edt(~counters) / px).astype(np.float32)
	mixed += (along - mixed) * (1 - clear_of_counter[..., None])
	phi = 0.5 * np.arctan2(mixed[..., 1], mixed[..., 0]) + twist * clear_of_counter
	course = np.stack((np.cos(phi), np.sin(phi)), -1).astype(np.float32)

	def combed(p, last, i):
		d = _at(course, p)
		d = np.where((d * last).sum(-1, keepdims=True) < 0, -d, d)
		return _unit(d)

	# Colour. The ink sets the threads; the key tints the lit side and the sky the shaded one.
	ink = _linear(canvas.ink[:3])
	key = np.asarray(light.key, np.float32)
	sky = np.asarray(light.ambient, np.float32)
	bright = 0.82 + 0.18 * light.level
	sunny = key / key.max()
	lit_tint = sunny * 0.8 + 0.2
	shade_tint = sky * np.array((0.72, 0.86, 1.0), np.float32)

	def shade(p, tangent, base):
		"""Colour of a thread of own colour `base` at points `p` running along `tangent`."""
		diffuse = np.clip((_at(facing, p) + 0.35) / 1.35, 0, 1)[..., None]
		climb = (_at(slope, p) * tangent).sum(-1)
		t3 = _unit(np.concatenate((tangent, climb[..., None]), -1))
		silk = (np.clip(1 - (t3 @ half) ** 2, 0, 1) ** 9)[..., None]
		tone = shade_tint * 0.42 * (1 - diffuse) + lit_tint * (0.13 + 0.9 * diffuse ** 1.4)
		sheen = silk * diffuse ** 2 * (1 - 0.6 * light.overcast)
		return (base * tone + sunny * (ink * 0.6 + 0.4) * sheen * 0.3) * bright

	def tints(n, level_low, level_high):
		"""Cool white, with a little cyan and lavender."""
		palette = np.array(((1.0, 1.0, 1.0), (0.62, 0.93, 1.0), (0.83, 0.75, 1.0), (0.9, 0.97, 1.0)), np.float32)
		pick = palette[rng.choice(4, n, p=(0.42, 0.24, 0.2, 0.14))]
		return ink * pick * rng.uniform(level_low, level_high, (n, 1)).astype(np.float32)

	wx, wy = float(wind[0]), float(wind[1])

	# The solid beneath: darker, translucent, round.
	diffuse = np.clip((facing + 0.35) / 1.35, 0, 1)[..., None]
	deep = ink * np.array((0.10, 0.18, 0.34), np.float32)
	pale = ink * np.array((0.42, 0.57, 0.80), np.float32)
	under_colour = (deep * shade_tint + (pale * lit_tint - deep * shade_tint) * diffuse ** 1.6) * bright
	# Small text has no threads to see, so the body itself must be the light thing.
	under_colour += (ink * (0.86 + 0.3 * diffuse) * bright - under_colour) * (0.9 * small)
	# Its downwind side dissolves into the threads, while the upwind side keeps a crisp edge.
	gx_, gy_ = np.gradient(nd.gaussian_filter(dist, max(px * 0.01, 0.8)))[::-1]
	lee = np.clip((gx_ * wx + gy_ * wy) / (np.hypot(gx_, gy_) + 1e-9), 0, 1)
	# The rim of a counter is never frayed: the dissolving edge leaves a stray hooked strand standing in the hole.
	lee = lee * clear_of_counter
	fray = lee * smoothstep(-stroke * 0.8, 0.0, dist) * (0.35 + 0.45 * speed) * (1 - small)
	cover = (canvas.mask * (1 - fray))[..., None] * min(body * (1.15 + 0.3 * small), 0.97)
	out = np.concatenate((under_colour * cover, cover), -1).astype(np.float32)

	# A thin shadow of the same body, so white holds on a pale sky.
	offset = max(px * 0.012, 0.6)
	shadow = nd.shift(canvas.mask, (offset, offset * 0.5), order=1)
	shadow = nd.gaussian_filter(shadow, max(px * 0.025, 0.8)) * (0.34 * (0.4 + 0.6 * body) * (1 - 0.4 * small))
	dark = _linear((0.05, 0.09, 0.18))
	out = over(out, np.concatenate((dark * shadow[..., None], shadow[..., None]), -1).astype(np.float32))

	# Body threads.
	outside = (~nd.binary_dilation(counters, iterations=2)).astype(np.float32)
	away = np.zeros((h, w), np.float32) + np.clip((gx_ * wx + gy_ * wy) / (np.hypot(gx_, gy_) + 1e-9), 0, 1)
	lee_wide = nd.gaussian_filter(away * _open_downwind(dist, wind, px), max(px * 0.012, 0.8)).astype(np.float32)
	wide = max(px * 0.0021 * (1.6 - 1.2 * fine), 0.42)  # gaussian sigma of a middling thread
	ys, xs = np.nonzero(inside)
	area = len(ys) / (px * px)  # in heights squared
	count = int(np.clip(area * px / wide * (0.35 + 1.3 * density) * 2.4, 60, 9000))
	step = max(px * 0.011, 0.9)
	sub = int(np.ceil(step / 1.1))
	ds = step / sub
	# Glints are few and long; deep threads many and thick.
	# Threads that start near each other share a tone, so they gather into skeins rather than an even hatch.
	skeins = _noise(canvas, 0.07, 31)
	for share, level, sigma, reach, power in (
		(0.75, (0.06, 0.40), wide * 1.8, 0.45, 0.8),
		(0.65, (0.45, 1.2), wide * 0.85, 0.45, 0.8),
		(0.14, (1.15, 1.65), wide * 0.5, 0.50, 1.1),
	):
		n = max(int(count * share), 8)
		pick = rng.integers(0, len(ys), n)
		seeds = (np.stack((xs[pick], ys[pick]), -1) + rng.random((n, 2)) - 0.5).astype(np.float32)
		first = _at(course, seeds)
		first = np.where((first @ wind)[:, None] < 0, -first, first)
		steps = max(int(reach * px / step / 2), 3)
		ahead = _trace(seeds, first, steps, step, combed)
		behind = _trace(seeds, -first, steps, step, combed)
		line = np.concatenate((behind[:0:-1], ahead))  # (length, n, 2), upwind end first
		t = np.arange(sub, dtype=np.float32)[:, None, None, None] / sub
		fine_line = (line[:-1] * (1 - t) + line[1:] * t).transpose(1, 0, 2, 3).reshape(-1, n, 2)
		tangent = _unit(line[1:] - line[:-1])
		s = np.linspace(0, 1, len(fine_line), dtype=np.float32)[:, None]
		# Each thread has its own length within the traced one, with soft ends.
		start = rng.uniform(0.0, 0.3, n).astype(np.float32)
		stop = rng.uniform(0.7, 1.0, n).astype(np.float32)
		ends = smoothstep(start, start + 0.2, s) * smoothstep(stop, stop - 0.25, s)
		p = fine_line.reshape(-1, 2)
		# A crisp edge upwind; downwind each thread may run on a little way of its own.
		stray = rng.exponential(0.008 + 0.05 * speed, n).astype(np.float32) * (1 - small) + 1e-4
		leeward = _at(lee_wide, p)
		beyond = np.broadcast_to(stray, (len(fine_line), n)).reshape(-1) * leeward
		d = _at(dist, p)
		outdoors = np.exp(-np.maximum(d, 0) / (beyond * 0.7 + 1e-5)) * smoothstep(0.0, 0.6, leeward)
		edge = np.where(d > 0.004, outdoors * _at(outside, p), np.maximum(smoothstep(0.004, -0.009, d), outdoors * 0.9 * _at(outside, p)))
		amount = ends.reshape(-1) * edge * power * ds * 2.5066 * np.hypot(sigma, 0.4)
		own = tints(n, *level) * np.clip(1 + 0.28 * _at(skeins, seeds), 0.45, 1.5)[:, None].astype(np.float32)
		if level[1] < 0.6:
			own = own * np.array((0.62, 0.85, 1.3), np.float32)
		if level[0] > 1:
			# Glints would pile into white knots where the strokes turn sharply.
			amount *= 0.25 + 0.75 * _at(sure[..., 0], p) ** 2
		amount = _even(p, amount, (h, w), max(radius * 0.3, 2.0))
		layer = _Layer((h, w))
		# Shaded once per step of the line: the tube changes slowly beside that.
		own = np.broadcast_to(own, (len(line) - 1, n, 3)).reshape(-1, 3)
		lit = shade(((line[1:] + line[:-1]) / 2).reshape(-1, 2), tangent.reshape(-1, 2), own)
		layer.add(p, amount, np.repeat(lit.reshape(len(line) - 1, n, 3), sub, 0).reshape(-1, 3))
		piled = layer.picture(sigma)
		piled *= (1 - 0.75 * small)
		out = over(piled, out)

	out = over(_wisps(canvas, rng, wind, air, along, shade, tints, speed, density, wide, step, stroke) * (1 - 0.85 * small), out)

	# Nothing may reach the edge of the picture, whichever way it blows.
	yy, xx = np.mgrid[0:h, 0:w]
	margin = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy)).astype(np.float32)
	out *= smoothstep(1.0, max(0.13 * px, 2.0), margin)[..., None]
	alpha = np.clip(out[..., 3:], 0, 1)
	# Lifted as a whole, more in the dark, so the strands keep their contrast; the brightest ones ease into white instead of clipping.
	colour = out[..., :3] / (alpha + 1e-6) * (1.34 - 0.16 * light.level)
	colour = _srgb(np.where(colour > 0.7, 0.7 + 0.3 * np.tanh((colour - 0.7) / 0.3), colour))
	return np.concatenate((colour * alpha, alpha), -1).astype(np.float32)


def _wisps(canvas, rng, wind, air, along, shade, tints, speed, density, wide, step, stroke):
	"""Threads carried off the downwind side of the silhouette."""
	h, w = canvas.shape
	px = float(canvas.px)
	dist = np.ascontiguousarray(canvas.distance)
	gy, gx = np.gradient(nd.gaussian_filter(dist, max(px * 0.008, 0.8)))
	out_normal = _unit(np.stack((gx, gy), -1))
	ys, xs = np.nonzero((dist < 0) & (dist > -0.035))
	points = np.stack((xs, ys), -1).astype(np.float32)
	exposed = out_normal[ys, xs] @ wind
	clear = (exposed > 0.2) & (_open_downwind(dist, wind, px)[ys, xs] > 0)
	# Nor from where another stroke stands close downwind: the wisps would only smear across it.
	for far in (0.09, 0.14, 0.2):
		clear &= _at(dist, points + wind * (far * px)) > 0.004
	points, exposed = points[clear], exposed[clear]
	if not len(points):
		return np.zeros((h, w, 4), np.float32)
	# Gusts: some stretches of the edge let go much more than others.
	gust = np.exp(0.7 * _at(_noise(canvas, 0.13, 21), points)) * exposed ** 0.7
	gust /= gust.sum()
	span = len(points) / (px * px * 0.035)  # length of edge, in heights
	length = 0.13 + 0.6 * speed + 0.45 * speed ** 3
	# There is less room above and below than to the sides (see REACH), so a wind blowing up or down has shorter streamers.
	length = min(length, 0.8 / (abs(float(wind[0])) + 1e-6), 0.42 / (abs(float(wind[1])) + 1e-6))
	step = max(step * 1.2, length * px / 80)
	sub = int(np.ceil(step / 1.1))
	ds = step / sub
	out = np.zeros((h, w, 4), np.float32)
	for share, level, sigma, stretch, power in (
		(0.35, (0.55, 0.85), wide * 3.2, 0.45, 0.13),
		(1.0, (0.6, 1.0), wide * 1.0, 0.72, 0.36),
		(0.4, (1.0, 1.4), wide * 0.7, 1.0, 0.85),
		# A few leaders that carry on far past the rest.
		(0.1, (1.1, 1.4), wide * 0.6, 1.5, 0.8),
	):
		n = int(np.clip(span * share * px / wide * 0.09 * (0.2 + speed) * (0.4 + 1.2 * density), 4, 1500))
		# Silk lets go in locks, not hair by hair: a few places on the edge, several threads from each, waving together.
		locks = max(n // 6, 3)
		roots = rng.choice(len(points), locks, p=gust)
		mine = rng.integers(0, locks, n)
		seeds = points[roots][mine] + rng.normal(0, px * 0.011, (n, 2)).astype(np.float32)
		steps = max(int(length * stretch * px / step), 4)
		tangent = _at(along, seeds)
		angle = 0.5 * np.arctan2(tangent[:, 1], tangent[:, 0])
		tangent = np.stack((np.cos(angle), np.sin(angle)), -1)
		tangent = np.where((tangent @ wind)[:, None] < 0, -tangent, tangent)
		peel = _unit(tangent * 0.55 + wind).astype(np.float32)
		wave = (rng.uniform(0, 2 * np.pi, locks)[mine] + rng.normal(0, 0.35, n)).astype(np.float32)

		def blown(p, last, i):
			into = smoothstep(0.0, 0.4, (i + 1) / steps)
			d = peel * (1 - into) + _at(air, p) * into
			# A slight flutter that grows towards the tail.
			side = np.stack((-d[:, 1], d[:, 0]), -1)
			return _unit(d + side * (np.sin(wave + i * step / px * 17) * (0.2 * speed * i / steps))[:, None])

		line = _trace(seeds, peel, steps, step, blown)
		t = np.arange(sub, dtype=np.float32)[:, None, None, None] / sub
		points_along = (line[:-1] * (1 - t) + line[1:] * t).transpose(1, 0, 2, 3).reshape(-1, n, 2)
		direction = np.repeat(_unit(line[1:] - line[:-1]), sub, 0)
		s = np.linspace(0, 1, len(points_along), dtype=np.float32)[:, None]
		stop = (rng.uniform(0.35, 1.0, locks)[mine] * rng.uniform(0.65, 1.0, n)).astype(np.float32)
		fade = smoothstep(0.0, 0.06, s) * np.clip(1 - s / stop, 0, 1) ** 1.6
		p = points_along.reshape(-1, 2)
		# A wisp that has got clear of its own stroke dies before it reaches another, or it would tie the figures together.
		d = _at(dist, points_along)
		free = np.maximum.accumulate(d, 0) > 0.03
		fade = fade * np.minimum.accumulate(np.where(free, smoothstep(0.004, 0.05, d), 1), 0)
		amount = fade.reshape(-1) * power * ds * 2.5066 * np.hypot(sigma, 0.4)
		base = np.broadcast_to(tints(n, *level), (len(points_along), n, 3)).reshape(-1, 3)
		# Off the tube the light no longer models them, so they are lit as if flat to the sky.
		colour = shade(seeds[None].repeat(len(points_along), 0).reshape(-1, 2), direction.reshape(-1, 2), base)
		colour = colour * 0.35 + base * 0.7
		layer = _Layer((h, w))
		layer.add(p, amount, colour)
		out = over(layer.picture(sigma), out)
	return out


def render_gpu(canvas, speed=0.45, angle=0.0, density=0.5, fine=0.5, curl=0.35, body=0.6) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`windgpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import windgpu
	return windgpu.render_gpu(canvas, speed=speed, angle=angle, density=density, fine=fine, curl=curl, body=body)
