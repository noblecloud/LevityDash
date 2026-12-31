"""Numbers heaped out of garden soil, which moss can grow over (`grow`), from bare dirt to the `moss` look.

1. The same padded cushion the moss has is raised over the letters, and crumbs are heaped on it from big to small: every crumb is a small rough
   polyhedron, drawn once as a sprite (height and normal) and stamped with a depth buffer. Each finer lot lies on what is already there.
2. Pebbles lie among the crumbs and thin roots come out of the soil.
3. The surface is lit with the crumbs' own faces, shadowed by the bigger clods and darkened between them. Wet soil is darker and catches the sky.
4. `grow` hands the finished ground to `moss.render`, with an age for every place. Moss starts in patches and spreads from them, and each shoot
   keeps its place at every age, so a rising `grow` is the same plants getting bigger. At 1 it is the `moss` look with some crumbs at its foot.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import moss, over, smoothstep
from .moss import _blur, _full, _half, _line, _linear, _noise, _scatter, _unit

__all__ = ['REACH', 'SETTINGS', 'render']

REACH = moss.REACH

SETTINGS = {
	'grow':   (0.0, 0.0, 1.0, 'how far moss has grown over it, from bare soil (0) to fully covered, as the `moss` look (1)'),
	'wet':    (0.5, 0.0, 1.0, 'dry, pale dust (0) to dark wet soil (1); also how lush the moss is'),
	'clods':  (0.5, 0.0, 1.0, 'fine, sifted soil (0) to coarse lumps (1)'),
	'stones': (0.4, 0.0, 1.0, 'how many small pebbles lie in it'),
	'roots':  (0.3, 0.0, 1.0, 'how many thin roots come out of it'),
	'fuzz':   (0.5, 0.0, 1.0, 'length of the moss shoots'),
	'spores': (0.6, 0.0, 1.0, 'how many spore stalks the grown moss has'),
}

#: How much of `grow` one place takes from bare to full; the patches arrive over the rest.
RIPEN = 0.35
_KINDS = 14


def _crumbs(rng, radius: float, smooth: float):
	"""`_KINDS` crumbs of about `radius` samples: a rough polyhedron each, `smooth` of the way to a rounded pebble. Flat arrays of their samples
	(offset, height and normal), and where each crumb starts and how many it has."""
	made = []
	for _ in range(_KINDS):
		r = radius * rng.uniform(0.75, 1.3)
		turn, long = rng.uniform(0, np.pi), rng.uniform(1.0, 1.35)
		reach = int(np.ceil(r * long * 1.35)) + 1
		yy, xx = np.mgrid[-reach:reach + 1, -reach:reach + 1].astype(np.float32)
		x, y = (xx * np.cos(turn) + yy * np.sin(turn)) / (r * long), (yy * np.cos(turn) - xx * np.sin(turn)) / (r / long)
		# the faces: planes at about the same distance all round, the lowest one is what shows
		n = 13
		up = np.concatenate((rng.uniform(0.55, 1.0, 5), rng.uniform(0.08, 0.5, n - 5)))
		way = rng.uniform(0, 2 * np.pi, n)
		flat = np.sqrt(1 - up * up)
		faces = np.stack((flat * np.cos(way), flat * np.sin(way), up), -1)
		away = rng.uniform(0.72, 1.0, n)
		heights = (away - x[..., None] * faces[:, 0] - y[..., None] * faces[:, 1]) / faces[:, 2]
		which = heights.argmin(-1)
		rough = np.take_along_axis(heights, which[..., None], -1)[..., 0]
		q = x * x + y * y
		ball = np.sqrt(np.clip(1 - q, 0, None))
		height = np.where(q < 1.8, rough * (1 - smooth) + np.where(q < 1, ball, -1) * smooth, -1)
		on = height > 0.02
		normal = faces[which] * (1 - smooth) + np.stack((x, y, np.maximum(ball, 0.15)), -1) * (smooth * 1.6 + 0.25)
		normal = np.stack((normal[..., 0] * np.cos(turn) - normal[..., 1] * np.sin(turn), normal[..., 0] * np.sin(turn) + normal[..., 1] * np.cos(turn), normal[..., 2]), -1)
		made.append((yy[on].astype(np.int32), xx[on].astype(np.int32), (np.minimum(height[on], 1.15) * r * 0.85).astype(np.float32), _unit(normal[on]).astype(np.float32)))
	sizes = np.array([len(m[0]) for m in made])
	return [np.concatenate([m[i] for m in made]) for i in range(4)], np.concatenate(([0], np.cumsum(sizes)[:-1])), sizes


def _heap(surface, normal, owner, ys, xs, feet, crumbs, first: int, rng):
	"""Lay crumbs at the points on `surface`, in place; `owner` gets the number of the crumb that shows, from `first`."""
	(oy, ox, oz, on), starts, sizes = crumbs
	kind = rng.integers(0, _KINDS, len(ys))
	count = sizes[kind]
	who = np.repeat(np.arange(len(ys)), count)
	what = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count) + np.repeat(starts[kind], count)
	h, w = surface.shape
	row, col = ys.astype(int)[who] + oy[what], xs.astype(int)[who] + ox[what]
	z = (feet[who] + oz[what]).astype(np.float32)
	ok = (row >= 0) & (row < h) & (col >= 0) & (col < w)
	cell, who, what, z = (row * w + col)[ok], who[ok], what[ok], z[ok]
	ok = z > surface.ravel()[cell]
	cell, who, what, z = cell[ok], who[ok], what[ok], z[ok]
	order = np.argsort(z)
	top = np.full(h * w, -1, np.int64)
	top[cell[order]] = order
	hit = np.flatnonzero(top >= 0)
	top = top[hit]
	hit = np.unravel_index(hit, surface.shape)  # not through `ravel`, which copies an array that is not in C order
	surface[hit], normal[hit], owner[hit] = z[top], on[what[top]], first + who[top]
	return first + len(ys)


def _ages(d, cushion, px: float, grow: float, canvas) -> np.ndarray:
	"""How grown each place is at this `grow`. Moss comes in patches, sooner on what faces up and in the hollows, and spreads from there."""
	field = 0.75 * _noise(d.shape, 0.24 * px, canvas.rng(31), 2) + 0.18 * _noise(d.shape, 0.03 * px, canvas.rng(32))
	up = -np.gradient(_blur(d, 0.02 * px), axis=0) * px
	field = field + 0.55 * np.clip(up, -1, 1)
	inside = d < 0.03
	ranks = np.sort(field[inside][::7])
	early = np.interp(field, ranks, np.linspace(0, 1, len(ranks))) if len(ranks) > 1 else np.ones_like(d)
	return np.clip((grow - (1 - early) * (1 - RIPEN)) / RIPEN, 0, 1).astype(np.float32)


def render(canvas, grow=0.0, wet=0.5, clods=0.5, stones=0.4, roots=0.3, fuzz=0.5, spores=0.6):
	lush = 0.35 + 0.65 * wet
	light = canvas.light
	k = moss.samples(canvas.px)
	px = canvas.px * k
	shape = height, width = canvas.shape[0] * k, canvas.shape[1] * k
	d = moss.enlarge(canvas.distance, k)
	small = 1 - smoothstep(45, 170, canvas.px)
	coarse = 1 + 0.7 * small
	stroke = canvas.stroke
	cushion = moss._cushion(d, px, stroke, canvas.rng(12))

	# --- the heap ---------------------------------------------------------------------------------------------------------------------
	lumps = _noise(shape, 0.05 * px, canvas.rng(33), 2)
	outline = d - np.clip(lumps, -1.8, 1.8) * 0.006
	# a bank of earth, not the moss's pillows: rounded at the sides, uneven on top
	bank = np.clip(stroke, 0.035, 0.10)
	mound = bank * 0.62 * px * np.sqrt(np.clip(1 - (1 - np.clip((0.004 - outline) / bank, 0, 1)) ** 2, 0, 1)) + cushion * 0.12
	surface = np.where(outline < 0, mound + np.clip(lumps, -2, 2) * 0.006 * px, -1e6).astype(np.float32)
	gy, gx = np.gradient(_blur(mound, 0.010 * px))
	normal = _unit(np.stack((-gx, -gy, np.ones_like(gx)), -1)).astype(np.float32)
	body = normal.copy()
	owner = np.full(shape, -1, np.int64)
	rng = canvas.rng(34)
	# radius, spacing in radii, how rounded, how deep it sits, share of the points used
	lots = ((0.030 + 0.034 * clods, 1.9, 0.10, 0.42, 0.30 + 0.45 * clods),
		(0.016 + 0.014 * clods, 1.55, 0.10, 0.25, 0.80),
		(0.0095 * coarse, 1.6, 0.05, 0.15, 0.62),
		(0.0050 * coarse, 2.0, 0.0, 0.05, 0.40))
	number, loose = 0, canvas.rng(39)
	under = -_unit(np.stack(np.gradient(_blur(d, 0.012 * px)), -1))[..., 0]
	for i, (radius, apart, smooth, sunk, share) in enumerate(lots):
		r = min(radius, stroke * 0.55) * px
		ys, xs = _scatter(outline < (-r / px * (0.35 if i < 2 else 0.0)), max(r * apart, 1.5), rng)
		keep = rng.random(len(ys)) < share
		ys, xs = ys[keep], xs[keep]
		feet = surface[ys.astype(int), xs.astype(int)]
		ys, xs, feet = ys[feet > -1e5], xs[feet > -1e5], feet[feet > -1e5] - r * sunk
		number = _heap(surface, normal, owner, ys, xs, feet, _crumbs(rng, r, smooth), number, rng)
		if i in (1, 2, 3):
			# some have rolled off: most lie close under the letters
			ys, xs = _scatter((d > 0.004) & (d < 0.075), max(r * 2.6, 2), loose)
			fallen = np.exp(-d[ys.astype(int), xs.astype(int)] / 0.020) * (0.10 + 0.55 * np.clip(-under[ys.astype(int), xs.astype(int)], 0, 1))
			keep = loose.random(len(ys)) < fallen * (0.35, 0.8, 1.0)[i - 1]
			ys, xs = ys[keep], xs[keep]
			number = _heap(surface, normal, owner, ys, xs, np.zeros(len(ys)), _crumbs(loose, r * 0.8, smooth), number, loose)
	soil = number
	if stones > 0:
		stone_rng = canvas.rng(35)
		for radius, apart, share in ((0.026, 0.20, 0.8), (0.013, 0.10, 0.6)):
			r = min(radius, stroke * 0.5) * px
			ys, xs = _scatter(outline < -r / px * 0.8, px * apart, stone_rng)
			keep = stone_rng.random(len(ys)) < stones * share
			ys, xs = ys[keep], xs[keep]
			if len(ys):
				feet = _blur(np.maximum(surface, 0), 0.01 * px)[ys.astype(int), xs.astype(int)] - r * 0.15
				number = _heap(surface, normal, owner, ys, xs, feet, _crumbs(stone_rng, r, 0.6), number, stone_rng)
	seen = surface > -1e5
	floor = np.where(seen, surface, 0).astype(np.float32)

	# --- light ------------------------------------------------------------------------------------------------------------------------
	toward = np.array(light.toward, np.float32)
	toward = toward / np.linalg.norm(toward)
	flat = float(np.hypot(toward[0], toward[1]))
	side_light = toward[:2] / max(flat, 1e-3)
	at = np.flatnonzero(seen)

	def pick(field):
		return field.reshape((height * width,) + field.shape[2:])[at]

	n = _unit(pick(normal) + pick(body) * 0.45)
	ndl = np.clip(n @ toward, 0, 1)
	# clods and crumbs throw shadows on what lies beside them
	low = _half(floor)
	shade = np.zeros_like(low)
	if flat > 0.05:
		for step in (0.004, 0.008, 0.014, 0.024, 0.04, 0.065):
			far = step * px
			moved = nd.shift(low, (-toward[1] / flat * far / 2, -toward[0] / flat * far / 2), order=1, mode='constant')
			np.maximum(shade, smoothstep(0, (0.003 + 0.25 * step) * px, moved - low - far * toward[2] / flat), out=shade)
	shade = pick(_full(shade, shape))
	mask = seen.astype(np.float32)
	pits = np.ones(len(at), np.float32)
	for size, depth, most in ((0.0045, 0.0050, 0.45), (0.012, 0.012, 0.55), (0.034, 0.030, 0.45)):
		around = _blur(floor, size * px) / np.maximum(_blur(mask, size * px), 0.05)
		pits *= 1 - most * np.clip((pick(around) - pick(floor)) / (depth * px), 0, 1)

	# --- colour -----------------------------------------------------------------------------------------------------------------------
	hue = canvas.rng(36)
	who = pick(owner)
	value = np.exp(hue.normal(0, 0.30, number + 1))
	warm = hue.normal(0, 0.07, number + 1)
	humus, loam, dust = _linear('#1f130c'), _linear('#4b321f'), _linear('#94755a')
	blend = np.clip(0.42 + 0.20 * pick(_noise(shape, 0.13 * px, canvas.rng(37), 2)) + hue.normal(0, 0.20, number + 1)[who], 0, 1)[:, None]
	dark = humus + (loam - humus) * blend
	pale = loam * 0.8 + (dust - loam * 0.8) * blend
	albedo = pale + (dark - pale) * smoothstep(0.05, 0.75, wet)
	# a few crumbs are something else: a grain of sand, a fleck of rotten bark
	odd = hue.random(number + 1)[who][:, None]
	albedo = np.where(odd > 0.985, _linear('#94795a') * (1 - 0.35 * wet), np.where(odd < 0.03, _linear('#6e3c1f'), albedo))
	pebble = who >= soil
	if pebble.any():
		tone = hue.random(number + 1)[who[pebble]][:, None]
		albedo[pebble] = (_linear('#57524c') + (_linear('#9a8a74') - _linear('#57524c')) * tone) * (1 - 0.30 * wet)
	albedo = albedo * np.stack((value * (1 + warm), value, value * (1 - warm)), -1)[who] * (0.6 + 0.4 * _linear(canvas.ink))

	key, sky = np.array(light.key, np.float32), np.array(light.ambient, np.float32)
	night = 1 - light.level
	strength = 3.1 * (1 - 0.65 * light.overcast) * (1 - 0.35 * night)
	fill = (0.42 + 0.40 * light.overcast + 0.22 * night) * (0.75 + 0.45 * np.clip(-n[:, 1] * 0.7 + n[:, 2] * 0.5, 0, 1))
	colour = albedo * (key * (strength * ndl * (1 - 0.85 * shade))[:, None] + sky * fill[:, None]) * (0.12 + 0.88 * pits)[:, None]
	half = _unit(toward + np.array((0, 0, 1), np.float32))
	film = np.where(pebble, 0.35 + 0.65 * wet, smoothstep(0.45, 1.0, wet))
	colour += (key * (1 - 0.6 * light.overcast) * (1 - shade)[:, None] + sky * 0.25) * (np.clip(n @ half, 0, 1) ** 26 * 0.20 * film * pits)[:, None]
	colour *= 1 + 0.45 * small

	picture = np.zeros((height * width, 4), np.float32)
	picture[at, :3], picture[at, 3] = colour, 1
	picture = picture.reshape(height, width, 4)
	daylight = (key * strength * 0.5 + sky * 0.5).astype(np.float32)
	if roots > 0:
		_roots(canvas, picture, d, px, roots * (1 - small), daylight, side_light)

	# --- what grows on it -------------------------------------------------------------------------------------------------------------
	soil_out = picture.reshape(canvas.shape[0], k, canvas.shape[1], k, 4).mean((1, 3))
	if grow > 0:
		plants = moss.render(canvas, wet=lush, fuzz=fuzz, spores=spores, age=_ages(d, cushion, px, grow, canvas), ground=floor)
		# they stand in their own shade
		around = np.clip(nd.gaussian_filter(nd.shift(plants[..., 3], (0.006 * canvas.px, 0), order=1), 0.010 * canvas.px) * 0.75, 0, 1)
		soil_out[..., :3] *= (1 - around)[..., None]
		soil_out = over(plants, soil_out)
	return moss.finish(soil_out, canvas.px, side_light)


def _roots(canvas, picture, d, px: float, amount: float, daylight, side_light) -> None:
	"""Thin pale roots that come out of the soil, wander and go in again."""
	rng = canvas.rng(38)
	ys, xs = _scatter(d < -0.03, px * 0.15, rng)
	for y, x in zip(ys, xs):
		skip = rng.random() > amount * 0.8
		steps = int(rng.integers(9, 18))
		heading, bends = rng.uniform(0, 2 * np.pi), np.cumsum(rng.normal(0, 0.28, steps))
		long, thick = px * rng.uniform(0.007, 0.012), max(px * rng.uniform(0.0016, 0.0030), 0.55)
		tone = rng.uniform(0.7, 1.1)
		if skip:
			continue
		points = np.cumsum(np.concatenate(([[x, y]], np.stack((np.cos(heading + bends), np.sin(heading + bends)), -1) * long)), 0)
		taper = thick * np.sin(np.pi * np.linspace(0.12, 0.95, steps + 1)) ** 0.6
		inside = d[np.clip(points[:, 1].astype(int), 0, d.shape[0] - 1), np.clip(points[:, 0].astype(int), 0, d.shape[1] - 1)] < 0.012
		stop = len(points) if inside.all() else max(int(np.argmin(inside)), 0)
		if stop < 5:
			continue
		points, taper = points[:stop], taper[:stop]
		_line(picture, points + (0.4 * thick, 1.3 * thick), taper * 1.3, np.zeros(3, np.float32), np.zeros(3, np.float32), side_light)
		_line(picture, points, taper, _linear('#a98d69') * daylight * 0.42 * tone, daylight * 0.12, side_light)
