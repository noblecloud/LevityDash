"""Numbers carved from packed snow, with new snow drifted on them, for snow depth and snowfall.

One mass of snow, not letters with something laid on top:
  1. each nearly level stretch of top edge gathers a dune, deeper the wider the stretch (a broad bar collects much, a small round hardly
     any), added to the outline itself and ending below in a rounded ridge;
  2. one height field is made from that joined outline: a broad front with wide shoulders, soft swells and dents, and a hollow or two scooped
     out of each figure by the wind;
  3. the field is lit at a grazing angle: the sun's colour on what faces it, the blue of the sky on what does not, soft shadows, fine grain
     only along the terminator, and a little light showing through thin edges on the far side;
  4. last, a few small glinting crystals, some crumbs at the foot and a soft blue shadow.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import noise, over, smoothstep

REACH = (0.08, 0.17, 0.09, 0.14)

SETTINGS = {
	'cap': (0.5, 0.0, 1.0, 'thickness of the drifted snow on the top edges'),
	'grain': (0.5, 0.0, 1.0, 'fine grain where the light grazes'),
	'sparkle': (0.5, 0.0, 1.0, 'how many single crystals glint'),
	'soft': (0.6, 0.0, 1.0, 'how wide the rounded shoulders are'),
	'blue': (0.6, 0.0, 1.0, 'how blue the shadows are'),
	'crumbs': (0.25, 0.0, 1.0, 'loose snow fallen along the base'),
}


def _linear(c):
	c = np.asarray(c, np.float32)
	return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def _srgb(c):
	c = np.clip(c, 0, 1)
	return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055).astype(np.float32)


def _blur(a, sigma):
	return nd.gaussian_filter(a, sigma, mode='constant') if np.max(sigma) > 0.05 else a


def _inside_distance(shape_mask):
	"""Distance in samples from each covered sample to the outline, sub-sample at the edge."""
	d = nd.distance_transform_edt(shape_mask > 0.5) - 0.5
	return np.clip(d + (shape_mask - 0.5) * (d < 1), 0, None).astype(np.float32)


def _drift(mask, px, most, wobble, broken):
	"""Snow settled on the upward edges. Returns the joined outline, and how much extra depth lies where (samples)."""
	load = np.zeros_like(mask)
	if most <= 0:
		return mask, load
	h, w = mask.shape
	solid = mask > 0.5
	gy, gx = np.gradient(_blur(mask, max(0.025 * px, 1.0)))
	up = np.clip(gy / (np.hypot(gx, gy) + 1e-6), 0, 1)
	top = solid & ~np.vstack([np.zeros((1, w), bool), solid[:-1]])

	# Inside a wide closed counter snow settles level, like water in a bowl. A small one (a degree sign) keeps its round floor.
	holes, _ = nd.label(~solid)
	outside = np.unique(np.concatenate([holes[0], holes[-1], holes[:, 0], holes[:, -1]]))
	holes[np.isin(holes, outside)] = 0
	union = mask.copy()
	for index, box in enumerate(nd.find_objects(holes), 1):
		if box is None:
			continue
		tall, wide = box[0].stop - box[0].start, box[1].stop - box[1].start
		level = box[0].stop - min(0.8 * most, 0.14 * tall) * float(smoothstep(0.16, 0.34, wide / px))
		pool = holes[box] == index
		rows = np.arange(box[0].start, box[0].stop, dtype=np.float32)[:, None]
		union[box] = np.maximum(union[box], pool * np.clip(rows + 1 - level, 0, 1))

	# Each nearly level stretch of top edge carries one dune. What it can hold grows with how wide it is: a broad bar collects a deep
	# drift, the crown of a small round hardly any, so a round shape never grows a point.
	flat = top & (up > 0.92)
	for y, x in np.argwhere(flat):
		if holes[max(y - 1, 0), x]:
			flat[y, x] = False
	runs, _ = nd.label(flat, np.ones((3, 3)))
	for index, box in enumerate(nd.find_objects(runs), 1):
		wide = box[1].stop - box[1].start
		if wide < 0.05 * px:
			continue
		# Small runs get at most about 0.02 of the height.
		peak = 0.02 * px * float(smoothstep(0.05, 0.2, wide / px)) + max(most - 0.02 * px, 0) * float(smoothstep(0.22, 0.52, wide / px))
		if most < 0.02 * px:
			peak = min(peak, most)
		ys, xs = np.nonzero(runs[box] == index)
		ys, xs = ys + box[0].start, xs + box[1].start
		# A little past the ends, so the dune dies away over the corners.
		spread = 0.025 * px
		first_x, last_x = max(int(xs.min() - spread), 0), min(int(xs.max() + spread) + 1, w - 1)
		# The ridge follows a smoothed line, not the steps of the edge, or the columns would show as stripes.
		level_y = np.full(xs.max() - xs.min() + 1, np.inf)
		np.minimum.at(level_y, xs - xs.min(), ys)
		level_y = np.interp(np.arange(level_y.size), np.flatnonzero(np.isfinite(level_y)), level_y[np.isfinite(level_y)])
		level_y = nd.gaussian_filter1d(level_y, max(0.035 * px, 1.0), mode='nearest')
		for x in range(first_x, last_x + 1):
			here_y = int(round(level_y[int(np.clip(x, xs.min(), xs.max())) - xs.min()]))
			smooth_y = level_y[int(np.clip(x, xs.min(), xs.max())) - xs.min()]
			lo = max(here_y - int(0.05 * px), 0)
			column = np.flatnonzero(solid[lo:min(here_y + int(0.07 * px), h), x])
			if not column.size:
				continue
			y = lo + column[0]
			u = 2 * (x - first_x) / max(last_x - first_x, 1) - 1
			# Broad and smooth, its crest a little to the lee of the middle.
			dune = max(1 - u * u, 0) ** 0.8 * (1 + 0.18 * u)
			t = peak * dune * min(max(1 + 0.1 * wobble[here_y, x], 0.85), 1.15)
			above = np.flatnonzero(solid[max(y - int(6 * most) - 1, 0):y, x])
			if above.size:  # a counter must stay open
				clear = y - (max(y - int(6 * most) - 1, 0) + above[-1])
				t = min(t, 0.24 * clear)
			if t < 0.5:
				continue
			new_top = y - t
			first = max(int(new_top), 0)
			union[first:y, x] = np.maximum(union[first:y, x], np.clip(np.arange(first, y) + 1 - new_top, 0, 1))
			# The drift lies proud of the face and ends below in a rounded ridge, which throws a soft shadow.
			depth = t + peak * 0.45 * dune ** 0.5
			lee = smooth_y + depth * (0.5 + 0.3 * min(max(broken[here_y, x], -1.0), 1.0))
			last = min(int(lee + depth) + 2, h)
			rows = np.arange(first, last, dtype=np.float32)
			here = t * (1 + 0.45 * np.exp(-((rows - lee + 0.25 * depth) / (0.3 * depth + 1)) ** 2)) * (1 - smoothstep(lee - 0.15 * depth, lee + 0.5 * depth, rows))
			load[first:last, x] = np.maximum(load[first:last, x], here)

	# The narrowest crooks (the foot of a 2) fill right in: close them up, but only where the fill has a floor under it.
	reach = max(0.55 * most, 1.0)
	closed = nd.distance_transform_edt(nd.distance_transform_edt(~solid) <= reach) > reach
	floor = np.zeros_like(solid)
	for step in range(1, int(reach) + 2):
		floor[:-step] |= solid[step:]
	union = np.maximum(union, closed & floor & ~solid).astype(np.float32)

	# Smooth union: settled snow rounds off every step between the drift and what it lies on.
	joined = smoothstep(0.38, 0.62, _blur(union, max(0.02 * px, 0.7))).astype(np.float32)
	near = smoothstep(0.0, 0.2, _blur(union - mask, max(0.02 * px, 0.7)))
	cover = np.maximum(mask, joined * near + union * (1 - near))
	load = _blur(load, (max(0.009 * px, 0.7), max(0.045 * px, 0.7)))
	return smoothstep(0.1, 0.9, cover).astype(np.float32), load.astype(np.float32)


def _packed(cover, load, stroke, soft, px):
	"""The one height field: a broad front, gently crowned, turning down through wide shoulders."""
	# Evened a little: the stair steps of a sampled outline would otherwise run inwards as fine streaks.
	d = _blur(_inside_distance(cover), max(0.012 * px, 0.6))
	shoulder = max(stroke * (0.55 + 0.75 * soft), 1.0)
	t = np.clip(d / shoulder, 0, 1)
	# The slope stays finite at the outline: an upright rim would shade every edge alike, like a drawn line.
	edge = t * (2 - t)
	crown = np.clip(d / (stroke * 1.3), 0, 1)
	height = shoulder * 0.56 * edge + stroke * 0.16 * crown * (2 - crown) + load * 0.55 * (0.3 + 0.7 * edge)
	return (_blur(height, max(0.09 * shoulder, 0.8)) * cover).astype(np.float32)


def _scoops(canvas, cover, stroke):
	"""One or two hollows that the wind has scooped out of each figure: long, shallow, with a crisper rim on one side."""
	px = canvas.px
	out = np.zeros_like(cover)
	parts, count = nd.label(cover > 0.5)
	deep = _inside_distance(cover)
	rng = canvas.rng(13)
	yy, xx = np.indices(cover.shape, np.float32)
	for index in range(1, count + 1):
		spots = np.argwhere((parts == index) & (deep > 0.55 * stroke))
		if len(spots) < 0.004 * px * px:
			continue
		tall = np.ptp(spots[:, 0])
		if tall < 0.45 * px:  # a degree sign or a percent's ring stays plain
			continue
		low, high = spots[:, 0].min(), spots[:, 0].max()
		for band in ((0.2, 0.45), (0.58, 0.85)):
			pick = spots[(spots[:, 0] >= low + band[0] * tall) & (spots[:, 0] <= low + band[1] * tall)]
			if not len(pick):
				continue
			y, x = pick[rng.integers(len(pick))]
			turn = rng.uniform(-0.6, -0.2)
			u = (xx - x) * np.cos(turn) + (yy - y) * np.sin(turn)
			v = -(xx - x) * np.sin(turn) + (yy - y) * np.cos(turn)
			wide = stroke * rng.uniform(1.0, 1.25)
			long = np.clip(1 - (u / (stroke * 1.45)) ** 2, 0, 1) ** 1.3
			# A crisp lip on the upper side, where the wind broke the crust, and a long easy slope out below.
			across = smoothstep(-0.6 * wide, -0.15 * wide, v) * (1 - smoothstep(-0.1 * wide, 1.3 * wide, v))
			np.minimum(out, -across * long * stroke * rng.uniform(0.2, 0.27), out=out)
	return _blur(out, 0.006 * px)


def _normals(height):
	gy, gx = np.gradient(height)
	n = np.stack([-gx, -gy, np.ones_like(gx)], -1)
	return n / np.linalg.norm(n, axis=-1, keepdims=True)


def _cast(height, toward, px):
	"""How much of the sun reaches each sample: walk towards it over the height field and see what stands in the way."""
	lx, ly, lz = toward
	flat = np.hypot(lx, ly)
	if flat < 1e-3:
		return np.ones_like(height)
	half = 2 if px > 140 else 1
	small = height[::half, ::half] / half
	dx, dy, rise = lx / flat, ly / flat, max(lz, 0.25) / flat
	yy, xx = np.indices(small.shape, np.float32)
	worst = np.zeros_like(small)
	far = 0.2 * px / half
	for s in np.geomspace(1.0, max(far, 2.0), 18):
		there = nd.map_coordinates(small, [yy + dy * s, xx + dx * s], order=1, mode='constant')
		np.maximum(worst, (there - small - rise * s) / (0.8 + 0.16 * s), out=worst)
	lit = 1 - smoothstep(0.0, 1.0, worst)
	lit = _blur(lit, 0.008 * px / half)
	if half > 1:
		lit = nd.zoom(lit, (height.shape[0] / small.shape[0], height.shape[1] / small.shape[1]), order=1, mode='nearest')
	return lit.astype(np.float32)


def _crumbs(canvas, cover, amount):
	"""Height and coverage of small lumps lying just under the foot of the letters."""
	px, mask = canvas.px, canvas.mask
	height, alpha = np.zeros_like(mask), np.zeros_like(mask)
	columns = np.flatnonzero((mask > 0.5).any(0))
	if amount <= 0 or px < 60 or not columns.size:
		return height, alpha
	rows = np.flatnonzero((mask > 0.5).any(1))
	base = rows[-1]
	# Only letters that stand on the base line drop crumbs there (a degree sign does not).
	foot = columns[(mask[max(base - int(0.12 * px), 0):base + 1][:, columns] > 0.5).any(0)]
	rng = canvas.rng(11)
	for _ in range(int(round(amount * len(foot) / px * 34))):
		x = foot[rng.integers(len(foot))] + rng.normal(0, 0.012 * px)
		r = max(px * 0.0035 * np.exp(rng.uniform(0, 1.2) ** 1.5), 0.8)
		y = base + px * 0.008 + abs(rng.normal(0, 0.011 * px))
		x0, x1, y0, y1 = int(x - 2 * r - 1), int(x + 2 * r + 2), int(y - 2 * r - 1), int(y + 2 * r + 2)
		if x0 < 0 or y0 < 0 or x1 > mask.shape[1] or y1 > mask.shape[0]:
			continue
		gy, gx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
		turn = rng.uniform(0, 6.3)
		q = np.hypot((gx - x) / 1.25, (gy - y) / 0.9) / r
		q *= 1 + 0.1 * np.sin(3 * np.arctan2(gy - y, gx - x) + turn)
		a = np.clip((1 - q) * r + 0.5, 0, 1)
		alpha[y0:y1, x0:x1] = np.maximum(alpha[y0:y1, x0:x1], a)
		height[y0:y1, x0:x1] = np.maximum(height[y0:y1, x0:x1], r * 0.7 * np.sqrt(np.clip(1 - q * q, 0, 1)))
	clear = cover < 0.05
	return height * clear, alpha * clear


def render(canvas, cap=0.5, grain=0.5, sparkle=0.5, soft=0.6, blue=0.6, crumbs=0.25):
	px, light = float(canvas.px), canvas.light
	mask = canvas.mask.astype(np.float32)
	fine = float(smoothstep(45, 140, px))  # detail that would only be dirt on a small number

	stroke = max(canvas.stroke * px, 1.5)
	# A thin weight is packed a little fatter: a wire of snow is all shaded edge and reads grey.
	fatten = max(0.062 * px - stroke, 0.0) * 0.6
	if fatten > 0.3:
		away = nd.distance_transform_edt(mask <= 0.5) - 0.5
		mask = np.maximum(mask, np.clip(fatten - away + 0.5, 0, 1)).astype(np.float32)
		mask = smoothstep(0.2, 0.8, _blur(mask, 0.8)).astype(np.float32)
		stroke += fatten
	# Thin weights cannot carry a deep drift, and it would close their counters.
	most = cap * min(0.16, 1.45 * stroke / px) * px
	cover, load = _drift(mask, px, most, canvas.noise(0.13, 1), canvas.noise(0.22, 8))
	# The body is shaped from the smooth outline: distances to a ragged one would streak the whole front.
	height = _packed(cover, load, stroke, soft, px)
	# Carved and wind-packed, not machined: the outline itself wavers very slightly and crumbles a little.
	rough = (canvas.noise(0.08, 2) * 0.0016 + canvas.noise(0.016, 12) * 0.0019 + canvas.noise(0.007, 15) * 0.0009) * px * fine
	yy, xx = np.indices(mask.shape, np.float32)
	if rough.any():
		cover = nd.map_coordinates(cover, [yy + rough, xx + np.roll(rough, int(0.21 * px), 1)], order=1, mode='constant')
	inner = smoothstep(0, stroke * 0.8, _inside_distance(cover))
	# The front is never machined flat: broad soft dents and swells, and the wind's hollows.
	height += (canvas.noise(0.24, 3) * 0.011 + canvas.noise(0.1, 4) * 0.0024 * fine) * px * inner
	height += _scoops(canvas, cover, stroke) * inner * (0.4 + 0.6 * fine)

	crumb_height, crumb_alpha = _crumbs(canvas, cover, crumbs)
	height = height + crumb_height
	alpha = np.maximum(np.clip(cover, 0, 1), crumb_alpha)

	# A low sun from the side: it grazes the front, so every swell has a light side and a dim one.
	toward = np.array(light.toward, np.float32) * np.array([1.25, 1.0, 0.62], np.float32)
	toward[2] = max(toward[2], 0.3)
	toward /= np.linalg.norm(toward)

	normal = _normals(height)
	facing = normal @ toward
	span = float(toward[2]) + 0.42
	if grain > 0 and fine > 0:
		# Grains are tiny tilted faces. They vanish in full light and show only where the sun skims, near the terminator.
		skim = np.exp(-((facing - 0.14) / 0.27) ** 2)
		size = max(0.0027 * px, 0.8)
		facing = facing + noise(mask.shape, size, canvas.rng(5), 2, 0.7) * 0.13 * grain * fine * skim
	sun = smoothstep(-0.28, span, facing)
	sun *= 0.35 + 0.65 * _cast(height, toward, px)
	# A slow fall of light over the whole label, from the sunny side to the far one.
	sun *= 0.95 + 0.05 * np.clip(canvas.noise(0.45, 14), -1, 1)

	# Light goes a little way into snow before it comes back out, red furthest: the edge of a shadow is soft and glows blue-white.
	def spread(value, sigma):
		return _blur(value * alpha, sigma) / (_blur(alpha, sigma) + 1e-5)

	sun = np.stack([sun * 0.55 + spread(sun, max(s * px, 0.4)) * 0.45 for s in (0.022, 0.016, 0.01)], -1)
	# Small numbers are mostly light, or they go dull beside plain white ones.
	sun = 1 - (1 - sun) * (0.45 + 0.55 * fine)

	warmth = float(smoothstep(0.2, 0.65, 1 - light.key[2] / max(light.key[0], 1e-3)))
	overcast, level = light.overcast, light.level
	night = float(1 - smoothstep(0.0, 0.7, level))
	key = np.array(light.key, np.float32)
	lit = (key / key.max()) ** 0.4 * 0.97
	ambient = np.array(light.ambient, np.float32)
	ambient = ambient / ambient.max()
	# The shadow is the sky's colour: a clear cool blue by day, a quiet blue-grey violet under a low sun.
	shade = ambient * (np.array([0.52, 0.605, 0.72], np.float32) * (1 - warmth) + np.array([0.41, 0.385, 0.53], np.float32) * warmth)
	grey = np.full(3, float(shade @ np.array([0.21, 0.72, 0.07], np.float32)), np.float32)
	shade = np.clip(grey + (shade - grey) * (blue / 0.6), 0, 1)
	lit = lit + (np.array([0.86, 0.89, 0.94], np.float32) - lit) * overcast
	shade = shade + (np.array([0.39, 0.47, 0.62], np.float32) - shade) * overcast * 0.75
	lit = lit * (1 - night * np.array([0.34, 0.27, 0.14], np.float32))
	shade = shade * (1 - night * np.array([0.68, 0.62, 0.48], np.float32))

	linear = shade + (lit - shade) * sun * (1 - 0.25 * overcast)
	linear += overcast * 0.3 * (lit - linear) * np.clip(-normal[..., 1] + 0.3, 0, 1)[..., None]
	# Hollows and the foot of the drift's ridge see less of the sky.
	crease = np.clip((_blur(height, 0.035 * px) - height) / (0.028 * px), 0, 1) * inner
	linear *= 1 - (crease * 0.4)[..., None] * np.array([1.0, 0.8, 0.45], np.float32)
	under = np.clip(normal[..., 1], 0, 1)
	# Snow below and around throws a little light back up into the lowest faces.
	linear += (under * 0.04 * (0.25 + 0.75 * level))[..., None] * np.array([0.6, 0.75, 1.0], np.float32)

	# The thin edge turned from the sun lets some light through from behind, and glows.
	soft_cover = _blur(cover, max(0.03 * px, 1.0))
	gy, gx = np.gradient(soft_cover)
	length = np.hypot(gx, gy) + 1e-6
	flat = np.hypot(toward[0], toward[1]) + 1e-6
	away = np.clip((gx * toward[0] + gy * toward[1]) / (length * flat), 0, 1)  # the outline faces away where cover rises towards the sun
	thin = np.exp(-_blur(_inside_distance(cover), max(0.01 * px, 0.6)) / max(0.016 * px, 1.0))
	glow = (away * thin * 0.5 * fine * (1 - 0.6 * overcast))[..., None]
	linear += (shade + (lit - shade) * 0.8 - linear) * glow

	linear = np.clip(linear, 0, 1) * _linear(canvas.ink)
	colour = _srgb(linear)

	if sparkle > 0 and fine > 0:
		_sparkle(canvas, colour, sun[..., 1], cover, sparkle * fine * (1 - 0.75 * overcast))

	snow = np.dstack([colour * alpha[..., None], alpha]).astype(np.float32)
	return over(snow, _ground(canvas, cover, crumb_alpha, toward, level))


def _sparkle(canvas, colour, sun, cover, amount):
	"""Single crystals that happen to face the sun: small round points, most faint and a few bright."""
	px = canvas.px
	rng = canvas.rng(7)
	spots = np.argwhere((_inside_distance(cover) > 0.018 * px) & (sun > 0.15) & (sun < 0.8))
	if not len(spots):
		return
	count = int(round(amount * len(spots) / (px * px) * 150)) + 1
	reach = max(int(0.014 * px), 2)
	gy, gx = np.mgrid[-reach:reach + 1, -reach:reach + 1].astype(np.float32)
	for y, x in spots[rng.choice(len(spots), min(count, len(spots)), replace=False)]:
		if not (reach <= y < colour.shape[0] - reach and reach <= x < colour.shape[1] - reach):
			continue
		bright = rng.uniform(0, 1) ** 2
		width = max(px * (0.0014 + 0.002 * bright), 0.6)
		q = gx * gx + gy * gy
		patch = colour[y - reach:y + reach + 1, x - reach:x + reach + 1]
		# A crystal reads by its contrast, so the snow just round it is held a shade lower.
		patch *= 1 - 0.05 * bright * np.exp(-q / (2 * (width * 2.6) ** 2))[..., None]
		patch += (1 - patch) * (np.exp(-q / (2 * width * width)) * (0.45 + 0.55 * bright))[..., None]


def _ground(canvas, cover, crumbs, toward, level):
	"""The soft blue shadow: a wide faint one behind the letters and a gentle pooling under their feet, with no line anywhere."""
	px = canvas.px
	solid = np.maximum(cover, crumbs)
	away = nd.shift(solid, (0.035 * px, -float(toward[0]) * 0.04 * px), order=1, mode='constant')
	wide = _blur(away, 0.028 * px)
	foot = np.zeros_like(solid)
	rows = np.flatnonzero((canvas.mask > 0.5).any(1))
	if rows.size:
		base = rows[-1]
		band = canvas.mask[base - max(int(0.07 * px), 1):base + 1].max(0)
		line = np.zeros_like(solid)
		line[base] = band
		sigma = (max(0.024 * px, 0.8), max(0.035 * px, 0.8))
		foot = np.clip(_blur(line, sigma) * sigma[0] * 2.5, 0, 1)
	alpha = 1 - (1 - wide * 0.30) * (1 - foot * 0.24)
	# Fade to nothing before the edge of the picture.
	edge = max(0.025 * px, 2)
	for axis, size in enumerate(solid.shape):
		ramp = smoothstep(0, edge, np.minimum(np.arange(size), size - 1 - np.arange(size)))
		alpha *= ramp[:, None] if axis == 0 else ramp[None]
	colour = _srgb(np.array([0.015, 0.06, 0.2], np.float32) * (0.3 + 0.7 * level))
	return np.dstack([np.broadcast_to(colour, (*solid.shape, 3)) * alpha[..., None], alpha]).astype(np.float32)


def render_gpu(canvas, cap=0.5, grain=0.5, sparkle=0.5, soft=0.6, blue=0.6, crumbs=0.25) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`snowgpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import snowgpu
	return snowgpu.render_gpu(canvas, cap=cap, grain=grain, sparkle=sparkle, soft=soft, blue=blue, crumbs=crumbs)
