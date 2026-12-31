"""Numbers grown out of cushion moss (Leucobryum, sheet moss), for a terrarium's humidity and temperature.

The picture is built as a small model and then lit:

1. A padded cushion is raised over the letters as a height field: a rounded body with many lumpy pillows on it.
2. Thousands of shoots are planted on it. Each is a tuft of fine pointed leaves around a growth axis that follows the cushion's surface normal,
   so shoots on top are seen as little stars, and the edge is made of short star-shaped rosettes, clumped into small cushions. The tufts are drawn once as
   small sprites (with depth, distance from the tip and side of the midrib) and stamped with a depth buffer.
3. The visible surface is lit from the normals, shadowed by the pillows and darkened in the crevices, with the yellow-green light that comes
   through thin leaves. Dew, sporophytes (spore stalks), tiny glowing mushrooms and the shadow on the ground are added last.

It is worked out at two or more times the size asked for and averaged down, which is what keeps the leaf points clean.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import over, smoothstep, noise

#: Spore stalks and mushrooms stand above the letters; the shadow falls below.
REACH = (0.12, 0.23, 0.12, 0.14)

SETTINGS = {
	'wet':    (0.7, 0.0, 1.0, 'dry, pale and curled (0) to lush with beads of dew (1)'),
	'fuzz':   (0.5, 0.0, 1.0, 'length of the shoots'),
	'spores': (0.6, 0.0, 1.0, 'how many spore stalks stand on the top edges, up to 12'),
	'glow':   (0.0, 0.0, 1.0, 'tiny bioluminescent mushrooms and their light'),
}

_GOLDEN = 2.399963


def _linear(colour) -> np.ndarray:
	if isinstance(colour, str):
		colour = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
	c = np.asarray(colour, np.float32)
	return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def _srgb(c: np.ndarray) -> np.ndarray:
	c = np.clip(c, 0, 1)
	return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def _unit(v: np.ndarray) -> np.ndarray:
	return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-9)


def _half(a: np.ndarray) -> np.ndarray:
	"""Every second sample each way, as the mean of its four."""
	h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
	return (a[0:h:2, 0:w:2] + a[1:h:2, 0:w:2] + a[0:h:2, 1:w:2] + a[1:h:2, 1:w:2]) * 0.25


def _double(a: np.ndarray) -> np.ndarray:
	"""Twice the size each way, bilinear; several times quicker than `nd.zoom`."""
	for axis in (0, 1):
		b = a.swapaxes(0, axis)
		out = np.empty((b.shape[0] * 2,) + b.shape[1:], np.float32)
		out[0::2] = out[1::2] = b * 0.75
		out[0] += b[0] * 0.25
		out[2::2] += b[:-1] * 0.25
		out[1:-1:2] += b[1:] * 0.25
		out[-1] += b[-1] * 0.25
		a = out.swapaxes(0, axis)
	return a


def _full(a: np.ndarray, shape) -> np.ndarray:
	"""A half-size field back at `shape`."""
	out = _double(a)
	return np.pad(out, ((0, shape[0] - out.shape[0]), (0, shape[1] - out.shape[1])), mode='edge')


def _blur(a: np.ndarray, sigma: float) -> np.ndarray:
	"""Gaussian blur, done at half size (or a quarter) when it is wide enough not to tell."""
	if sigma < 3 or min(a.shape) < 8:
		return nd.gaussian_filter(a, sigma, truncate=3)
	return _full(_blur(_half(a), sigma / 2), a.shape)


def _noise(shape, size: float, rng, octaves: int = 1) -> np.ndarray:
	"""Smooth noise, made at half size."""
	return _full(noise((shape[0] // 2, shape[1] // 2), size / 2, rng, octaves).astype(np.float32), shape)


# -- sprites -------------------------------------------------------------------------------------------------------------------------------

def _tuft(rng, tilt: float, azimuth: float, length: float, width: float, curl: float, star: bool = False):
	"""One shoot seen from the front, as lists of its covered samples: offset from its foot, depth, tip-ness, side of the midrib and lean."""
	axis = np.array((np.sin(tilt) * np.cos(azimuth), np.sin(tilt) * np.sin(azimuth), np.cos(tilt)), np.float32)
	first = _unit(np.cross(axis, (0.0, 0.0, 1.0) if abs(axis[2]) < 0.9 else (1.0, 0.0, 0.0)))
	second = np.cross(axis, first)
	# a `star` is the low open rosette that edges a cushion: short leaves spread flat round its heart
	count, young = (int(rng.integers(6, 9)), 2) if star else (int(rng.integers(7, 10)), 3)
	leaves = count + young
	steps = 3
	# the last few are the young upright leaves at the heart of the shoot
	heart = np.arange(leaves) >= count
	angle = rng.uniform(0, 6.3) + np.arange(leaves) * _GOLDEN + rng.uniform(-0.25, 0.25, leaves)
	spread = np.where(heart, rng.uniform(0.2, 0.6, leaves), rng.uniform(1.15, 1.6, leaves) if star else rng.uniform(0.85, 1.4, leaves))
	out = first * np.cos(angle)[:, None] + second * np.sin(angle)[:, None]
	direction = axis * np.cos(spread)[:, None] + out * np.sin(spread)[:, None]
	long = length * np.where(heart, rng.uniform(0.45, 0.7, leaves), rng.uniform(0.6, 1.2, leaves) if star else rng.uniform(0.75, 1.15, leaves))
	u = (np.arange(1, steps + 1) / steps)[None, :, None]
	# leaves bend up toward the light; dry ones twist and curl over
	bend = direction[:, None] + axis * (0.3 if star else 0.6) * u + np.array((0.0, -0.18, 0.0)) * u
	if curl > 0:
		bend = bend + np.cross(axis, out)[:, None] * curl * 2.4 * u * u
	points = np.cumsum(np.concatenate((np.broadcast_to(axis * length * 0.12, (leaves, 1, 3)), _unit(bend) * (long / steps)[:, None, None]), 1), 1)
	along = np.arange(steps + 1) / steps
	widths = np.maximum(width * np.sin(np.pi * (0.27 + 0.73 * along)) ** 0.8, 0.45)
	tips = np.where(heart[:, None], along * 0.8 + 0.2, along) * (0.85 if star else 1.0)

	reach = int(np.ceil(length * 1.4 + width)) + 1
	yy, xx = np.mgrid[-reach:reach + 1, -reach:reach + 1].astype(np.float32)
	xx, yy = xx.ravel()[:, None], yy.ravel()[:, None]
	a, b = points[:, :-1].reshape(-1, 3).astype(np.float32), points[:, 1:].reshape(-1, 3).astype(np.float32)
	dx, dy = b[:, 0] - a[:, 0], b[:, 1] - a[:, 1]
	ax_, ay_ = xx - a[:, 0], yy - a[:, 1]
	v = np.clip((ax_ * dx + ay_ * dy) / (dx * dx + dy * dy + 1e-9), 0, 1)
	ex, ey = ax_ - v * dx, ay_ - v * dy
	w0, w1 = np.tile(widths[:-1], leaves).astype(np.float32), np.tile(widths[1:], leaves).astype(np.float32)
	gap = np.sqrt(ex * ex + ey * ey) / (w0 + (w1 - w0) * v)
	z = np.where(gap <= 1, a[:, 2] + (b[:, 2] - a[:, 2]) * v - 0.3 * gap, -1e9)
	front = z.argmax(1)
	at = np.arange(len(front))
	keep = z[at, front] > -1e8
	at, front = at[keep], front[keep]
	v, gap, ex, ey = v[at, front], gap[at, front], ex[at, front], ey[at, front]
	t0, t1 = tips[:, :-1].ravel()[front], tips[:, 1:].ravel()[front]
	side = np.sign(ex * -dy[front] + ey * dx[front]) * gap
	leaf = front // steps
	return (yy.ravel()[at].astype(np.int32), xx.ravel()[at].astype(np.int32), z[keep, :][np.arange(len(at)), front], (t0 + (t1 - t0) * v).astype(np.float32),
		side.astype(np.float32), direction[leaf, 0].astype(np.float32), direction[leaf, 1].astype(np.float32))


def _sprites(rng, length, width, curl):
	"""Tufts for a grid of leans (0 = straight at the viewer) and headings, a few variants and sizes each: first the upright shoots of the
	cushion, then the same grid again as the short star rosettes of its edge."""
	tilts, turns, kinds = (0.0, 0.45, 0.9, 1.35), 10, 2
	made = []
	for star in (False, True):
		for tilt in tilts:
			for a in range(turns):
				for k in range(kinds):
					size = (0.65, 1.05)[k] if star else (0.87, 1.13)[k]
					azimuth = (a + 0.5 * k) * 2 * np.pi / turns
					made.append(_tuft(rng, tilt, azimuth, length * size, width * (0.9 + 0.1 * size), curl * rng.uniform(0.5, 1.2), star))
	sizes = np.array([len(m[0]) for m in made])
	starts = np.concatenate(([0], np.cumsum(sizes)[:-1]))
	flat = [np.concatenate([m[i] for m in made]) for i in range(7)]
	return flat, starts, sizes, len(tilts), turns, kinds


# -- cushion -------------------------------------------------------------------------------------------------------------------------------

def _scatter(mask: np.ndarray, spacing: float, rng):
	"""Points on a jittered grid where `mask` is true."""
	h, w = mask.shape
	rows, cols = int(h / (spacing * 0.866)) + 1, int(w / spacing) + 1
	y = (np.arange(rows)[:, None] + 0.5) * spacing * 0.866 + rng.uniform(-0.42, 0.42, (rows, cols)) * spacing
	x = (np.arange(cols)[None] + 0.25 + 0.5 * (np.arange(rows)[:, None] % 2)) * spacing + rng.uniform(-0.42, 0.42, (rows, cols)) * spacing
	y, x = y.ravel(), x.ravel()
	ok = (y >= 0) & (x >= 0) & (y < h - 1) & (x < w - 1)
	y, x = y[ok], x[ok]
	ok = mask[y.astype(int), x.astype(int)]
	return y[ok], x[ok]


def _cushion(d: np.ndarray, px: float, stroke: float, rng) -> np.ndarray:
	"""Height of the moss above the card, in samples: a rounded body over the letters with lumpy pillows grown on it."""
	radius = np.clip(stroke, 0.035, 0.10)
	inner = np.clip((-d + 0.008) / radius, 0, 1)
	body = radius * px * np.sqrt(np.clip(1 - (1 - inner) ** 2, 0, 1))
	pillows = np.zeros_like(body)
	size = np.clip(stroke * 0.95, 0.05, 0.085) * px
	ys, xs = _scatter(d < -0.3 * radius, size * 1.2, rng)
	for y, x in zip(ys, xs):
		r = size * rng.uniform(0.7, 1.3)
		ry, rx, c, s = r * rng.uniform(0.8, 1.15), r * rng.uniform(0.85, 1.25), *(f(a) for a in [rng.uniform(-0.8, 0.8)] for f in (np.cos, np.sin))
		reach = int(max(rx, ry)) + 2
		y0, x0 = max(int(y) - reach, 0), max(int(x) - reach, 0)
		window = pillows[y0:int(y) + reach, x0:int(x) + reach]
		yy, xx = np.mgrid[y0:y0 + window.shape[0], x0:x0 + window.shape[1]].astype(np.float32)
		yy, xx = yy - y, xx - x
		q = ((xx * c + yy * s) / rx) ** 2 + ((yy * c - xx * s) / ry) ** 2
		np.maximum(window, r * rng.uniform(0.45, 1.15) * np.sqrt(np.clip(1 - q, 0, None)), out=window)
	pillows *= smoothstep(0.0, 0.5, inner)
	return (body * 0.45 + _blur(pillows, 0.004 * px) * 1.12).astype(np.float32)


# -- small things --------------------------------------------------------------------------------------------------------------------------

def _window(shape, y, x, reach):
	y0, x0 = max(int(y - reach), 0), max(int(x - reach), 0)
	y1, x1 = min(int(y + reach) + 2, shape[0]), min(int(x + reach) + 2, shape[1])
	yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
	return (slice(y0, y1), slice(x0, x1)), yy - y, xx - x


def _paint(picture, where, colour, alpha):
	alpha = alpha[..., None]
	layer = np.concatenate((np.broadcast_to(colour, alpha.shape[:2] + (3,)) * alpha, alpha), -1)
	picture[where] = over(layer, picture[where])


def _line(picture, points, widths, colour, lit, away):
	"""A thin round stem: `lit` added on the side that faces the light."""
	for (a, b, wa, wb) in zip(points[:-1], points[1:], widths[:-1], widths[1:]):
		mid = (a + b) / 2
		where, yy, xx = _window(picture.shape, mid[1], mid[0], np.hypot(*(b - a)) / 2 + max(wa, wb) + 2)
		xx, yy = xx + mid[0] - a[0], yy + mid[1] - a[1]
		dx, dy = b - a
		u = np.clip((xx * dx + yy * dy) / (dx * dx + dy * dy + 1e-9), 0, 1)
		ex, ey = xx - u * dx, yy - u * dy
		width = wa + (wb - wa) * u
		dist = np.hypot(ex, ey)
		facing = np.clip((ex * away[0] + ey * away[1]) / width, 0, 1)
		_paint(picture, where, colour + lit * facing[..., None], np.clip(width - dist + 0.5, 0, 1))


def _spread_out(ys, xs, scores, count, apart, rng):
	"""`count` of the candidate points, the better ones first, none closer than `apart`."""
	chosen = []
	for i in np.argsort(-(scores + rng.uniform(0, 1.0, len(ys)))):
		if len(chosen) >= count:
			break
		if all((ys[i] - ys[j]) ** 2 + (xs[i] - xs[j]) ** 2 > apart * apart for j in chosen):
			chosen.append(i)
	return chosen


def samples(px: float) -> int:
	"""How many samples each way a pixel is worked out at."""
	return max(2, int(np.ceil(160 / px)))


def enlarge(distance: np.ndarray, k: int) -> np.ndarray:
	if k in (2, 4):
		return _double(distance) if k == 2 else _double(_double(distance))
	return nd.zoom(distance, k, order=1, grid_mode=True, mode='nearest').astype(np.float32)


def render(canvas, wet=0.7, fuzz=0.5, spores=0.6, glow=0.0, age=None, ground=None):
	"""`age` and `ground` are for a look the moss grows on (`dirt.py`): how far each sample has grown, 0 bare to 1 full, and the height of what
	is under it. The picture then comes back in linear light and without its shadow, to be laid over that look. A shoot has the same place and
	shape at every age and only gets longer, so growing moves nothing."""
	light = canvas.light
	# Work large and average down. Small text also gets coarser shoots, so that they stay a texture instead of turning into flat grey.
	k = samples(canvas.px)
	px = canvas.px * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	d = enlarge(canvas.distance, k)
	small = 1 - smoothstep(45, 170, canvas.px)
	coarse = 1 + 0.9 * small
	rng = canvas.rng(11)
	stroke = canvas.stroke
	cushion = _cushion(d, px, stroke, canvas.rng(12))

	# --- planting ---------------------------------------------------------------------------------------------------------------------
	length = px * (0.022 + 0.018 * fuzz) * coarse * (0.9 + 0.1 * wet)
	leaf = max(px * 0.0050 * coarse * (0.85 + 0.15 * wet), 0.8)
	(oy, ox, oz, ot, os_, olx, oly), starts, sizes, tilts, turns, kinds = _sprites(canvas.rng(13), length, leaf, (1 - wet) ** 1.3 * 0.75)
	spacing = px * 0.021 * coarse
	edge = -min(length / px * 0.45, stroke * 0.5)
	# the pillows also swell past the letter and pull in between, so the outline is not a drawn line
	lumps = _noise((height, width), 0.07 * px, canvas.rng(18))
	grown = d - np.clip(lumps, -1.6, 1.6).astype(np.float32) * 0.0045
	# and small round cushions along it
	grown -= np.clip(_noise((height, width), 0.036 * px, canvas.rng(19)), -1.5, 1.5).astype(np.float32) * 0.0055
	y1, x1 = _scatter(grown < edge, spacing, rng)
	# a second, sparser planting of little star rosettes along the rim, some further out than others, makes a soft bumpy edge
	y2, x2 = _scatter((grown < edge + 0.012) & (grown > edge - 0.010), spacing * 1.12, rng)
	ys, xs = np.concatenate((y1, y2)), np.concatenate((x1, x2))
	n = len(ys)
	iy, ix = ys.astype(int), xs.astype(int)

	soft = _blur(cushion, 0.010 * px)
	gy, gx = np.gradient(soft)
	normal = _unit(np.stack((-gx, -gy, np.ones_like(gx)), -1)).astype(np.float32)
	axis = normal[iy, ix].copy()
	# rim shoots lean out over the card
	ey, ex = np.gradient(_blur(d, 0.012 * px))
	outward_field = _unit(np.stack((ex, ey), -1))
	outward = outward_field[iy, ix]
	rim = smoothstep(edge - 0.035, edge, grown[iy, ix])[:, None]
	star = (np.arange(n) >= len(y1)) | (rng.random(n) < rim[:, 0] * 0.9)
	axis[:, :2] += outward * rim * np.where(star, 1.15, 0.6)[:, None]
	axis += rng.normal(0, 0.30, (n, 3))
	axis[:, 1] -= 0.12
	axis[:, 2] = np.abs(axis[:, 2]) + 0.05
	axis = _unit(axis)
	tilt = np.arccos(np.clip(axis[:, 2], -1, 1))
	ti = np.clip(np.round(tilt / 0.45), 0, tilts - 1).astype(int)
	ai = np.round(np.arctan2(axis[:, 1], axis[:, 0]) / (2 * np.pi) * turns).astype(int) % turns
	which = (star * tilts * turns + ti * turns + ai) * kinds + rng.integers(0, kinds, n)
	if age is not None:
		cushion = ground + (cushion - ground) * age
	foot = cushion[iy, ix] + rng.uniform(-0.6, 0.5, n) * length

	# --- the depth buffer -------------------------------------------------------------------------------------------------------------
	count = sizes[which]
	owner = np.repeat(np.arange(n), count)
	sample = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count) + np.repeat(starts[which], count)
	if age is None:
		row, col, rise = iy[owner] + oy[sample], ix[owner] + ox[sample], oz[sample]
	else:
		tall = (age[iy, ix] ** 0.7)[owner]  # a young shoot is the same shoot, smaller
		row, col = iy[owner] + np.rint(oy[sample] * tall).astype(np.int32), ix[owner] + np.rint(ox[sample] * tall).astype(np.int32)
		rise = oz[sample] * tall
	inside = (row >= 0) & (row < height) & (col >= 0) & (col < width)
	if age is not None:
		inside &= tall > 0.12
	owner, sample, cell = owner[inside], sample[inside], (row * width + col)[inside]
	z = (foot[owner] + rise[inside]).astype(np.float32)
	order = np.argsort(z)
	top = np.full(height * width, -1, np.int64)
	top[cell[order]] = order  # the last write, the highest, stays
	top = top.reshape(height, width)

	# a mat of shaded leaves underneath, so that no card shows between shoots
	mat = smoothstep(edge + 0.006, edge - 0.012, grown)
	if age is not None:
		mat = mat * smoothstep(0.45, 0.8, age)
	seen = top >= 0
	hit = top[seen]
	who, what = owner[hit], sample[hit]
	depth = np.where(mat > 0, cushion - length * 0.25, 0).astype(np.float32)
	depth[seen] = z[hit]

	# Only the samples with moss on them are lit: the picture is mostly empty.
	alpha = np.maximum(seen.astype(np.float32), mat)
	covered = np.flatnonzero(alpha > 0)
	shoot = seen.ravel()[covered]  # which of them lie on a shoot, the rest on the mat

	def at(field):
		return field.reshape((height * width,) + field.shape[2:]).take(covered, 0)

	def of_shoots(values, rest):
		out = np.full((len(covered),) + values.shape[1:], rest, np.float32)
		out[shoot] = values
		return out

	tip = of_shoots(ot[what], 0.25)
	side = of_shoots(os_[what], 0.0)

	# --- light ------------------------------------------------------------------------------------------------------------------------
	toward = np.array(light.toward, np.float32)
	toward = toward / np.linalg.norm(toward)
	normal_at = at(normal)
	n_px = normal_at.copy()
	lean = axis[who].astype(np.float32)
	lay = np.stack((olx[what], oly[what], np.zeros(len(what), np.float32)), -1)
	n_px[shoot] = _unit(normal_at[shoot] * 1.25 + lean * 0.35 + lay * (0.2 + 0.6 * ot[what])[:, None]).astype(np.float32)
	ndl = n_px @ toward

	# the pillows shade one another
	low_cushion = _half(cushion)
	shade = np.zeros_like(low_cushion)
	flat = np.hypot(toward[0], toward[1])
	if flat > 0.05:
		for step in (0.018, 0.035, 0.06, 0.095):
			far = step * px
			moved = nd.shift(low_cushion, (-toward[1] / flat * far / 2, -toward[0] / flat * far / 2), order=1, mode='constant')
			np.maximum(shade, smoothstep(0, 0.035 * px, moved - low_cushion - far * toward[2] / flat), out=shade)
		shade = _blur(shade, 0.004 * px)
	shade = at(_full(shade, (height, width)))

	# crevices: how far a point lies under its surroundings, between shoots and between pillows
	fine = at(_blur(depth, 0.011 * px))
	d_at, cushion_at = at(d), at(cushion)
	between = np.clip(1 - np.clip(fine - at(depth), 0, None) / (length * 0.95), 0, 1)
	hollow = np.clip(1 + (cushion_at - at(_blur(cushion, 0.032 * px))) / (0.018 * px), 0.15, 1.18)
	hollow = 1 - (1 - hollow) * smoothstep(0.004, 0.035, -d_at)
	occlusion = (0.16 + 0.84 * between ** 1.6) * (0.22 + 0.78 * hollow)
	# the outermost rosettes stand in the open: softer, with less black between their leaves
	fringe = smoothstep(-0.05, -0.004, d_at)
	occlusion += (0.55 - occlusion) * 0.35 * fringe * (occlusion < 0.55)

	# --- colour -----------------------------------------------------------------------------------------------------------------------
	deep = _linear('#0c2e11') * wet + _linear('#332712') * (1 - wet)
	body = _linear('#2a6b1b') * wet + _linear('#86692f') * (1 - wet)
	young = _linear('#aedb52') * wet + _linear('#d8c286') * (1 - wet)
	t = np.clip(tip, 0, 1)[:, None]
	albedo = np.where(t < 0.55, deep + (body - deep) * smoothstep(0.0, 0.6, t), body + (young - body) * smoothstep(0.6, 1.0, t)).astype(np.float32)
	# patches of older, bluer and fresher, yellower growth; and each shoot a little its own
	patch = at(_noise((height, width), 0.16 * px, canvas.rng(14), 2))[:, None]
	albedo *= 1 + np.clip(patch, -2, 2) * np.array((0.17, 0.05, -0.10), np.float32)
	value = np.exp(rng.normal(0, 0.16, n))
	warm = rng.normal(0, 0.09, n)
	albedo *= of_shoots(np.stack((value * (1 + warm), value, value * (1 - warm)), -1)[who], 1.0)
	# midrib and the two halves of the blade catch the light differently
	albedo *= (1 + 0.16 * side - 0.10 * (np.abs(side) < 0.25))[:, None]
	ink = _linear(canvas.ink)
	albedo *= 0.45 + 0.55 * ink

	key = np.array(light.key, np.float32)
	sky = np.array(light.ambient, np.float32)
	night = 1 - light.level
	strength = 2.3 * (1 - 0.65 * light.overcast) * (1 - 0.30 * night)
	diffuse = np.clip((ndl + 0.25) / 1.25, 0, 1) ** 1.5 * (1 - 0.7 * shade)
	fill = (0.34 + 0.38 * light.overcast) * (0.75 + 0.45 * np.clip(-n_px[:, 1] * 0.7 + n_px[:, 2] * 0.5, 0, 1)) + 0.08 * night
	colour = albedo * (key * (strength * diffuse)[:, None] + sky * fill[:, None]) * occlusion[:, None]

	# light coming through thin leaves: at the young tips, most along the rim turned from the light and when the light is low
	through = _linear('#a2df30') * wet + _linear('#c9a53c') * (1 - wet)
	away = np.clip(0.55 - (normal_at[:, :2] @ toward[:2]) * 0.8, 0, 1)
	low = 1 - toward[2]
	amount = t[:, 0] ** 2 * (0.05 + fringe * away * (0.14 + 0.55 * low)) * (1 - 0.6 * light.overcast) * (1 - 0.5 * night)
	colour += through * key * (amount * between)[:, None]
	# a thin waxy sheen on wet tips, broad enough not to look like plastic
	half = _unit(toward + np.array((0, 0, 1), np.float32))
	colour += key * (np.clip(n_px @ half, 0, 1) ** 18 * t[:, 0] * between * 0.10 * wet * (1 - light.overcast))[:, None]

	if night > 0:
		# moonlight: dim and a little cool but still moss green, lifted enough to read across a dark room
		grey = colour @ np.array((0.25, 0.65, 0.1), np.float32)
		cool = grey[:, None] * np.array((0.48, 1.20, 0.82), np.float32)
		colour = colour + (cool - colour) * 0.22 * night
		colour *= 1 + 0.12 * night - 0.62 * night * glow
	colour *= 1 + 0.55 * small
	colour[~shoot] *= 0.85

	cover_at = alpha.ravel()[covered]
	picture = np.zeros((height * width, 4), np.float32)
	picture[covered, :3] = colour * cover_at[:, None]
	picture[covered, 3] = cover_at
	picture = picture.reshape(height, width, 4)

	# the light on screen is up and to one side; `away` points at it, for the small round things
	side_light = np.array(toward[:2]) / max(flat, 1e-3)
	daylight = (key * strength * 0.55 + sky * (0.5 + 0.2 * night)).astype(np.float32)

	# --- dew --------------------------------------------------------------------------------------------------------------------------
	dew = smoothstep(0.45, 0.85, wet) * (1 - small)
	if dew > 0:
		drop_rng = canvas.rng(15)
		yy_, xx_ = _scatter((d < -0.016) & (seen if age is None else True), px * 0.115, drop_rng)
		for y, x in zip(yy_, xx_):
			if drop_rng.random() > 0.6 * dew:
				continue
			r = px * drop_rng.uniform(0.011, 0.019)
			if age is not None and not (seen[int(y), int(x)] and age[int(y), int(x)] > 0.9):
				continue
			# the small shade a bead throws on the leaves under it
			where, yy, xx = _window(picture.shape, y, x, r * 1.9)
			drop = np.hypot((xx + side_light[0] * r * 0.35) / r, (yy - r * 0.42) / r)
			picture[where][..., :3] *= 1 - 0.55 * smoothstep(1.45, 0.75, drop)[..., None]
			u, v = xx / r, yy / r
			q = u * u + v * v
			cover = np.clip((1 - np.sqrt(q)) * r + 0.5, 0, 1)
			under = picture[where][..., :3]
			# a bead is a lens: the green under it gathered and magnified, a dark line round its foot, the light brought to a crescent inside
			# the edge opposite the sun, the sky caught faintly round the rest and one glint
			inside = cover > 0.5
			gathered = under[inside].mean(0) if inside.any() else np.zeros(3, np.float32)
			lean = -(u * side_light[0] * 0.5 - v * 0.9)
			caustic = smoothstep(0.1, 0.9, lean) * np.exp(-((q - 0.45) / 0.28) ** 2)
			edge_dark = smoothstep(0.5, 1.0, q) * np.clip(0.55 + 0.65 * v, 0.2, 1)
			water = (gathered * 0.65 + under * 0.35) * 1.15 + daylight * _linear('#9fcf70') * 0.05
			lens = water * (1 - 0.85 * edge_dark)[..., None] + daylight * _linear('#c8f29a') * (0.3 * caustic)[..., None]
			lens = lens + sky * (0.14 * smoothstep(0.45, 0.9, q) * np.clip(-v, 0, 1) * (0.4 + 0.6 * light.level))[..., None]
			glint = np.exp(-(((u - side_light[0] * 0.4) ** 2 + (v - side_light[1] * 0.4) ** 2) / 0.06))
			lens = lens + daylight * (glint * 1.5)[..., None]
			_paint(picture, where, lens, cover)

	# --- spore stalks -----------------------------------------------------------------------------------------------------------------
	wanted = int(round(spores * 12))
	fade = smoothstep(30, 90, canvas.px)
	if wanted and fade > 0:
		spore_rng = canvas.rng(16)
		up = outward_field[..., 1] < -0.75
		yy_, xx_ = _scatter((d > -0.035) & (d < -0.016) & up, px * 0.02, spore_rng)
		# only edges with open sky above them, not the floor of a counter
		sky_above = np.array([(d[:max(int(y - 0.06 * px), 1), int(x)] > 0).all() for y, x in zip(yy_, xx_)], bool)
		yy_, xx_ = yy_[sky_above], xx_[sky_above]
		for i in _spread_out(yy_, xx_, np.zeros(len(yy_)), wanted, px * 0.10, spore_rng):
			start = np.array((xx_[i], yy_[i]))
			ripe = 1.0
			if age is not None:
				spore_rng = np.random.default_rng((canvas.seed, 16, int(i)))  # its own, so that a neighbour coming up changes nothing
				ripe = float(smoothstep(0.75, 1.0, age[int(yy_[i]), int(xx_[i])]))
				if ripe < 0.15:
					continue
			long = px * spore_rng.uniform(0.085, 0.165) * ripe
			lean_ = spore_rng.uniform(-0.45, 0.45)
			bend = spore_rng.uniform(-0.4, 0.4)
			points = [start]
			for j in range(1, 9):
				a = lean_ + bend * (j / 8) ** 2 * 1.6
				points.append(points[-1] + np.array((np.sin(a), -np.cos(a))) * long / 8)
			thick = max(px * 0.0030, 0.6)
			red = _linear('#96342a') * daylight * 0.8
			_line(picture, points, np.linspace(thick * 1.25, thick * 0.85, 9), red, daylight * 0.14, side_light)
			# the capsule, a little nodding, with its pointed lid
			a = lean_ + bend * 1.6 + spore_rng.uniform(0.2, 0.9) * (1 if bend > 0 else -1)
			along = np.array((np.sin(a), -np.cos(a)))
			ry, rx = px * spore_rng.uniform(0.014, 0.019), px * 0.0068
			centre = points[-1] + along * ry * 0.85
			where, yy, xx = _window(picture.shape, centre[1], centre[0], ry * 2)
			u = (xx * -along[1] + yy * along[0]) / rx
			v = (xx * along[0] + yy * along[1]) / ry
			q = np.sqrt(u * u + v * v)
			nz = np.sqrt(np.clip(1 - q * q, 0, 1))
			nx, ny = -u * along[1] + v * along[0], u * along[0] + v * along[1]
			facing = np.clip((nx * toward[0] + ny * toward[1] + nz * toward[2] + 0.3) / 1.3, 0, 1)
			brown = _linear('#a95a28') * wet + _linear('#9a6a3a') * (1 - wet)
			shell = brown * (key * (facing * strength * 0.8)[..., None] + sky * 0.45)
			_paint(picture, where, shell, np.clip((1 - q) * rx + 0.5, 0, 1) * fade)
			_line(picture, [centre + along * ry * 0.85, centre + along * ry * 1.55], [thick * 1.1, thick * 0.4], red * 0.8, daylight * 0.1, side_light)

	# --- mushrooms --------------------------------------------------------------------------------------------------------------------
	if glow > 0:
		picture = _mushrooms(canvas, picture, d, outward_field[..., 1], px, seen, glow, daylight, night)

	# --- average down to the size asked for, in linear light ---------------------------------------------------------------------------
	out = picture.reshape(canvas.shape[0], k, canvas.shape[1], k, 4).mean((1, 3))
	if age is not None:
		return out

	return finish(out, canvas.px, side_light)


def finish(out: np.ndarray, px: float, side_light) -> np.ndarray:
	"""The shadow on the card under a premultiplied linear picture, and the way back to sRGB."""
	# a soft one below and a tight one where it touches
	cover = out[..., 3]
	cast = _blur(nd.shift(cover, (0.028 * px, -side_light[0] * 0.012 * px), order=1), 0.022 * px) * 0.5
	touch = nd.gaussian_filter(nd.shift(cover, (0.008 * px, 0), order=1), 0.007 * px) * 0.3
	shadow = np.zeros_like(out)
	shadow[..., 3] = 1 - (1 - cast) * (1 - touch)
	out = over(out, shadow)

	a = out[..., 3:]
	rgb = out[..., :3] / np.maximum(a, 1e-5)
	# roll the highlights off softly instead of clipping them to flat yellow
	rgb = np.where(rgb > 0.6, 0.6 + 0.4 * np.tanh((rgb - 0.6) / 0.4), rgb)
	return np.concatenate((_srgb(rgb) * a, a), -1).astype(np.float32)


def _mushrooms(canvas, picture, d, lean_y, px, seen, glow, daylight, night):
	"""Mycena-like: pale bell caps on hair-thin curved stems, their own green light, and that light on the moss around them."""
	rng = canvas.rng(17)
	wanted = int(round(4 + 4 * glow))
	ys, xs = _scatter((d > -0.045) & (d < -0.018) & (lean_y < -0.6) & seen, px * 0.03, rng)
	# Never inside a counter: a cap there fills the hole and the figure stops reading.
	regions, _ = nd.label(d > 0)
	rim = np.unique(np.concatenate((regions[0], regions[-1], regions[:, 0], regions[:, -1])))
	counters = (regions > 0) & ~np.isin(regions, rim)
	free = np.array([not counters[max(int(y - 0.17 * px), 0):int(y) + 1, max(int(x - 0.08 * px), 0):int(x + 0.08 * px) + 1].any() for y, x in zip(ys, xs)], bool)
	ys, xs = ys[free], xs[free]
	clear = np.array([(d[max(int(y - 0.14 * px), 0):max(int(y - 0.04 * px), 1), int(x)] > 0).mean() for y, x in zip(ys, xs)])
	chosen = _spread_out(ys, xs, clear * 1.2, wanted, px * 0.21, rng)
	green = _linear('#5dffb0')
	power = glow * (0.45 + 0.55 * night)
	lamps = np.zeros(d.shape, np.float32)
	caps = []
	for index, i in enumerate(chosen):
		# most have a smaller sibling at the foot
		family = [(0.0, 1.0)] + ([(rng.choice((-1, 1)) * rng.uniform(0.025, 0.04), rng.uniform(0.5, 0.7))] if index % 3 != 2 else [])
		for offset, scale in family:
			start = np.array((xs[i] + offset * px * 0.5, ys[i]))
			long = px * rng.uniform(0.07, 0.12) * scale
			lean = rng.uniform(-0.35, 0.35) + offset * 12
			points = [start]
			for j in range(1, 8):
				a = lean * (1 - 0.7 * j / 7)
				points.append(points[-1] + np.array((np.sin(a), -np.cos(a))) * long / 7)
			radius = px * rng.uniform(0.030, 0.045) * scale
			caps.append((points, radius, lean * 0.35 + rng.uniform(-0.15, 0.15)))
	for points, radius, tilt in caps:
		x, y = points[-1]
		h, w = d.shape
		lamps[min(max(int(y + radius * 0.3), 0), h - 1), min(max(int(x), 0), w - 1)] += radius * radius
	# the light they throw: wide and soft on the moss, a faint haze in the damp air
	wide = _blur(lamps, 0.062 * px) * (2 * np.pi * (0.062 * px) ** 2) / (0.033 * px) ** 2
	near = 1 - np.exp(-wide * 1.3)
	alpha = picture[..., 3].copy()
	moss = picture[..., :3]
	moss += green * (near * power)[..., None] * (moss * 3.0 + alpha[..., None] * 0.028)
	haze = np.clip((near - 0.08) * power * 0.15, 0, 1) * (1 - alpha)
	picture[..., :3] += green * haze[..., None]
	picture[..., 3] += haze
	for points, radius, tilt in caps:
		stem = _linear('#cfe8cf') * daylight * 0.35 + green * power * 0.35
		thick = max(radius * 0.085, 0.7)
		_line(picture, points, np.linspace(thick * 1.35, thick * 0.85, len(points)), stem, green * power * 0.1, np.array((0.0, -1.0)))
		x, y = points[-1]
		where, yy, xx = _window(picture.shape, y, x, radius * 1.8)
		c, s = np.cos(tilt), np.sin(tilt)
		u, v = (xx * c + yy * s) / radius, (yy * c - xx * s) / radius
		# the bell: a dome above, a shallow scalloped lower edge with the gills seen under it
		rise = np.clip(0.15 - v, 0, None) / 1.18
		dome = np.sqrt((u * (1 + 0.5 * np.clip(rise, 0, 1) ** 2)) ** 2 + rise ** 2)
		under = np.sqrt(u * u + ((v - 0.15) / 0.34) ** 2)
		upper = np.clip((1 - dome) * radius + 0.5, 0, 1) * np.clip((0.15 - v) * radius + 0.5, 0, 1)
		gills = np.clip((1 - under) * radius * 0.34 + 0.5, 0, 1)
		ribs = 0.5 + 0.5 * np.cos(np.arctan2(u, v + 1.05) * 30)
		# gills glow most; the cap is thin flesh lit from inside, ribbed toward its margin
		lower = green * (power * (0.55 + 0.75 * ribs))[..., None] + daylight * 0.05
		_paint(picture, where, lower, gills)
		nz = np.sqrt(np.clip(1 - dome ** 2, 0, 1))
		lines = 1 - 0.36 * ribs * smoothstep(0.25, 0.95, dome)
		flesh = _linear('#d8ead2') * daylight * (0.18 + 0.34 * np.clip(0.3 - v * 0.6 - u * 0.2 + nz * 0.5, 0, 1))[..., None]
		inner = green * (power * (0.08 + 0.55 * smoothstep(0.1, 1.0, dome) + 0.25 * smoothstep(-0.3, 0.15, v)))[..., None]
		_paint(picture, where, (flesh + inner) * lines[..., None], upper)
	return picture


def render_gpu(canvas, wet=0.7, fuzz=0.5, spores=0.6, glow=0.0) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`mossgpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import mossgpu
	return mossgpu.render_gpu(canvas, wet=wet, fuzz=fuzz, spores=spores, glow=glow)
