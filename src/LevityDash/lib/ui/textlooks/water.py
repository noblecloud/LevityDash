"""Numbers made of clear water beaded on a window, as if rain had run together into digits.

The shape comes first. The outline is softened (surface tension allows no sharp corner) and made slightly uneven, then a swell is solved
from it (Poisson: a film pinned at the outline and pushed up evenly), whose square root is a round bead: steep at the rim, and pressed
flatter in the middle. Small separate drops and one or two that have run down are round caps of the same kind.

Water has hardly a colour of its own, so what is drawn is what it does to light. The middle is nearly clear, holding only a faint upside
down picture of the world: dark ground at the top and towards the light, bright sky low down and away from it. Everything else happens in the
outer third of the dome: a thin dark line where the rim facing the light bends the view away, a sharp concentrated crescent of light just
inside the opposite rim, a hairline of bright surface all the way round, and a few small window-shaped glints at the bends and ends. Behind,
on the glass, lies a faint shadow with the focused light falling in it.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd
from scipy import sparse
from scipy.sparse.linalg import spsolve

from . import over, smoothstep, noise

REACH = (0.17, 0.14, 0.17, 0.25)

SETTINGS = {
	'droplets': (0.5, 0.0, 1.0, 'how many separate drops lie around the letters'),
	'body': (0.5, 0.0, 1.0, 'how much the middle of the water shows'),
	'gloss': (0.7, 0.0, 1.0, 'strength of the glints and the bright rim'),
	'caustic': (0.7, 0.0, 1.0, 'strength of the crescent gathered on the far side and the light thrown into the shadow'),
	'tint': ('#62a9ea', None, None, 'colour of the water'),
	'wobble': (0.4, 0.0, 1.0, 'how uneven the outline is'),
}


def _linear(colour):
	c = np.asarray(colour, np.float32)
	return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _srgb(c):
	c = np.clip(c, 0, 1)
	return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


def _signed(inside_cover):
	"""Distance in samples to the half-covered line, positive inside."""
	inside = inside_cover > 0.5
	d = nd.distance_transform_edt(inside) - nd.distance_transform_edt(~inside)
	return np.where(np.abs(d) <= 1.0, inside_cover - 0.5, d - 0.5 * np.sign(d)).astype(np.float32)


def _swell(inside):
	"""u with -laplacian(u) = 4 inside and 0 outside: its root is a round cross-section as wide as the stroke."""
	count = int(inside.sum())
	u = np.zeros(inside.shape, np.float32)
	if not count:
		return u
	index = np.full(inside.shape, -1)
	index[inside] = np.arange(count)
	rows, cols = [np.arange(count)], [np.arange(count)]
	values = [np.full(count, 4.0)]
	padded = np.pad(index, 1, constant_values=-1)
	for dy, dx in ((0, 1), (2, 1), (1, 0), (1, 2)):
		near = padded[dy:dy + inside.shape[0], dx:dx + inside.shape[1]][inside]
		has = near >= 0
		rows.append(np.arange(count)[has])
		cols.append(near[has])
		values.append(np.full(int(has.sum()), -1.0))
	matrix = sparse.csc_matrix((np.concatenate(values), (np.concatenate(rows), np.concatenate(cols))), shape=(count, count))
	u[inside] = spsolve(matrix, np.full(count, 2.0))
	return u


def _place_drops(canvas, sdf, amount):
	"""Where the loose drops lie: (x, y, radius x, radius y, egg) in samples. Water pulls itself together, so none touches another or a letter,
	and none sits in a counter or a letter's hollow, where it would change what the figure says."""
	px = canvas.px
	h, w = canvas.shape
	inside = sdf > 0
	rng = canvas.rng(11)
	# closing the outline finds the hollows (inside 2, 3, 5) as well as the true holes
	reach = 0.09 * px
	grown = nd.distance_transform_edt(~inside) <= reach
	hollow = nd.binary_fill_holes(grown) & (nd.distance_transform_edt(np.pad(grown, int(reach) + 2))[int(reach) + 2:-int(reach) - 2, int(reach) + 2:-int(reach) - 2] > reach)
	hollow |= nd.binary_fill_holes(inside)
	drops = []
	half = max(canvas.stroke * px, 1.0)
	# below this a drop is only dust on the screen
	least = max(0.0125 * px, 2.3)

	def free(x, y, r, gap):
		if not (r * 1.8 + 3 < x < w - r * 1.8 - 3 and r * 1.8 + 3 < y < h - r * 1.8 - 3):
			return False
		if hollow[int(y), int(x)] or -sdf[int(y), int(x)] < r + max(gap, 0.022 * px):
			return False
		return all((x - a) ** 2 + (y - b) ** 2 > (r + max(c, d) + gap) ** 2 for a, b, c, d, _ in drops)

	# on a small label drops are only grit round the figures
	amount *= float(smoothstep(45, 100, px))
	if not inside.any() or amount <= 0:
		return drops
	ys, xs = np.nonzero(inside)
	top, foot = ys.min(), ys.max()

	def a_point(x, y, r):
		"""A fair-sized drop by the foot of a figure reads as a decimal point."""
		if r < 0.0125 * px or not foot - 0.26 * px < y < foot + 0.05 * px:
			return False
		row = inside[max(int(y - 0.08 * px), 0):int(y + 0.08 * px) + 1, max(int(x - 0.3 * px), 0):int(x + 0.3 * px) + 1]
		return bool(row.any())

	# the ones that ran down: under the foot of a figure, pear shaped, with a bead left on the way
	columns = np.unique(xs[ys > foot - 0.04 * px])
	chosen = []
	for x in rng.permutation(columns):
		if len(chosen) >= 1 + int(amount > 0.35 and w > 1.2 * px):
			break
		if any(abs(x - other) < 0.55 * px for other in chosen):
			continue
		r = px * (0.032 if not chosen else 0.024)
		y = ys[xs == x].max() + px * (0.135 if not chosen else 0.095)
		if y + r * 2.5 < h and free(x, y, r * 1.3, 0.012 * px):
			chosen.append(x)
			drops.append((float(x), float(y), r * 0.92, r * 1.3, 0.22))
			bead, by = max(r * 0.34, least * 0.8), y - 0.066 * px
			if free(x, by, bead, 0.008 * px):
				drops.append((float(x), float(by), bead, bead * 1.15, 0.0))

	def add(x, y, r):
		if r < least or not free(x, y, r, max(0.018 * px, 2.0) + 0.25 * r) or a_point(x, y, r):
			return False
		squash = rng.uniform(0.86, 1.18)
		drops.append((float(x), float(y), r / squash ** 0.5, r * squash ** 0.5, rng.uniform(-0.08, 0.14)))
		return True

	# rain lands in patches: a few knots of drops, each with a fat one and smaller ones crowding it, and very few strays
	def somewhere(near, far):
		for _ in range(300):
			x, y = rng.uniform(0, w - 1), rng.uniform(0, h - 1)
			if near < -sdf[int(y), int(x)] / px < far and not hollow[int(y), int(x)]:
				return x, y
		return None

	span = max(w / (1.6 * px), 0.6)
	knots = []
	for knot in range(int(round(amount * 14 * span))):
		# the first few knots hold the fat drops, about half a stroke across
		fat = half * (rng.uniform(0.44, 0.56) if knot < 4 else rng.uniform(0.22, 0.36))
		for _ in range(12):
			spot = somewhere(0.07, 0.19)
			if spot is None or any((spot[0] - x) ** 2 + (spot[1] - y) ** 2 < (0.34 * px) ** 2 for x, y in knots):
				continue
			if add(*spot, max(fat, least)):
				break
		else:
			continue
		knots.append(spot)
		fat = drops[-1][3]
		for _ in range(int(rng.integers(1, 7))):
			turn, far = rng.uniform(0, 2 * np.pi), fat + px * (0.028 + 0.07 * rng.random() ** 1.5)
			x, y = spot[0] + far * np.cos(turn), spot[1] + far * np.sin(turn)
			if 0 <= x < w - 1 and 0 <= y < h - 1:
				add(x, y, px * (0.0125 + 0.013 * rng.random() ** 2))
	for _ in range(int(round(amount * 9 * span))):
		spot = somewhere(0.04, 0.2)
		if spot is not None:
			add(*spot, px * rng.uniform(0.013, 0.022))
	return drops


def render(canvas, droplets=0.5, body=0.5, gloss=0.7, caustic=0.7, tint='#62a9ea', wobble=0.4):
	px = float(canvas.px)
	height, width = canvas.shape
	light = canvas.light
	fine = float(smoothstep(35, 130, px))
	lx, ly, _ = light.toward
	flat = max(float(np.hypot(lx, ly)), 1e-3)
	ax, ay = lx / flat, ly / flat  # towards the light, in the plane of the glass

	# --- the outline, pulled round by surface tension and a little uneven ---
	soft = max(min(0.22 * canvas.stroke, 0.016) * px, 0.5)
	sdf = _signed(np.clip((nd.gaussian_filter(canvas.mask, soft) - 0.5) * max(soft * 2.2, 1) + 0.5, 0, 1))
	uneven = wobble * px * fine * (0.017 * canvas.noise(0.22, 3) + 0.006 * canvas.noise(0.085, 4))
	sdf = sdf + uneven * np.clip(1 - np.abs(sdf) / (0.12 * px), 0, 1)
	sdf = nd.gaussian_filter(sdf, max(0.004 * px, 0.45))
	half = max(canvas.stroke * px, 1.0)

	# --- the swell, solved small and scaled up ---
	scale = min(1.0, 140.0 / px)
	small = nd.zoom(sdf, scale, order=1) if scale < 1 else sdf
	u = _swell(small > 0) / (scale * scale)
	if scale < 1:
		u = nd.map_coordinates(u, np.broadcast_arrays(np.linspace(0, u.shape[0] - 1, height)[:, None], np.linspace(0, u.shape[1] - 1, width)[None]), order=1)
	cap = 0.72 * half
	bead = np.sqrt(np.maximum(np.minimum(u, np.maximum(sdf, 0) * 2.4 * half), 0))
	bead = cap * np.tanh(bead / cap)
	bead = nd.gaussian_filter(bead, max(0.007 * px, 0.6))
	gy, gx = np.gradient(bead)

	# Fields every bead shares, so one piece of shading serves letters and drops: `depth` samples in from the rim, the local half-width
	# `radius`, and the slope (sx, sy) pointing outward and downhill.
	# the swell is never quite even: a fuller pool here, a thinner neck there
	gy, gx = np.gradient(bead * (1 + 0.07 * fine * canvas.noise(0.3, 5)))
	depth = sdf.copy()
	radius = np.full(canvas.shape, half, np.float32)
	sx, sy = -gx, -gy

	cover = np.clip(sdf + 0.5, 0, 1)
	figure_rows = np.nonzero((cover > 0.5).any(1))[0]
	top, foot = (figure_rows[0], figure_rows[-1]) if len(figure_rows) else (0, height - 1)
	# how high up the picture a place is, for the upside down world seen inside: 0 at the top of the figures, 1 at their foot
	v = np.broadcast_to(np.clip((np.arange(height, dtype=np.float32) - top) / max(foot - top, 1), 0, 1)[:, None], canvas.shape).copy()

	# shadow on the glass and the light focused into it, for the letters
	drop = 0.038 * px
	shadow = nd.gaussian_filter(nd.shift(cover, (-ay * drop, -ax * drop), order=1), max(0.022 * px, 0.7))
	thrown = np.clip((nd.shift(sdf, (-ay * half * 0.95, -ax * half * 0.95), order=1) - half * 0.42) / max(half * 0.5, 1), 0, 1)
	thrown = nd.gaussian_filter(thrown, max(0.014 * px, 0.6)) * np.clip(0.6 + 0.45 * canvas.noise(0.28, 15), 0.1, 1)

	# --- loose drops, each stamped in its own window ---
	sparks = np.zeros(canvas.shape, np.float32)
	loose = np.zeros(canvas.shape, bool)
	shapes = canvas.rng(19)
	for cx, cy, rx, ry, egg in _place_drops(canvas, sdf, droplets):
		r = (rx + ry) / 2
		pad = int(r * 2.6) + 3
		y0, y1 = max(int(cy) - pad, 0), min(int(cy) + pad + 1, height)
		x0, x1 = max(int(cx) - pad, 0), min(int(cx) + pad + 1, width)
		window = (slice(y0, y1), slice(x0, x1))
		yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
		dx, dy = xx - cx, yy - cy
		# narrower above than below for one that has run
		wide = rx * (1 + egg * np.clip(dy / ry, -1, 1))
		angle = np.arctan2(dy, dx)
		p2, p3 = shapes.uniform(0, 2 * np.pi, 2)
		ripple = 1 + (0.04 + wobble * 0.08) * np.sin(2 * angle + p2) + wobble * 0.08 * np.sin(3 * angle + p3)
		rho = np.hypot(dx / wide, dy / ry) / ripple
		d = (1 - rho) * r
		mine = d > np.maximum(depth[window], -1.5)
		depth[window] = np.where(mine, d, depth[window])
		radius[window] = np.where(mine, r, radius[window])
		length = np.hypot(dx / wide ** 2, dy / ry ** 2) + 1e-6
		lean_out = np.minimum(rho, 1) * 2
		sx[window] = np.where(mine, lean_out * dx / wide ** 2 / length, sx[window])
		sy[window] = np.where(mine, lean_out * dy / ry ** 2 / length, sy[window])
		v[window] = np.where(mine, np.clip(0.5 + 0.6 * dy / ry, 0, 1), v[window])
		loose[window] |= mine

		def disc(ox_, oy_, size, blur):
			return np.clip((size - np.hypot(dx - ox_, dy - oy_)) / blur + 0.5, 0, 1)

		# one crisp point of sky on the shoulder that faces the light
		sparks[window] = np.maximum(sparks[window], disc(ax * r * 0.42, ay * r * 0.42, max(r * 0.19, 0.75), 1.0))
		shadow[window] = np.maximum(shadow[window], disc(-ax * r * 0.4, -ay * r * 0.4, r, max(r * 0.55, 1.2)))
		thrown[window] = np.maximum(thrown[window], 0.8 * disc(-ax * r * 0.95, -ay * r * 0.95, r * 0.45, max(r * 0.5, 1.2)))

	# --- where each part of the rim looks ---
	alpha_edge = np.clip(depth + 0.5, 0, 1)
	depth = np.maximum(depth, 0)
	t = np.clip(depth / radius, 0, 1)  # 0 at the rim, 1 along the middle
	slope = np.hypot(sx, sy)
	ox, oy = sx / (slope + 1e-5), sy / (slope + 1e-5)
	toward = ox * ax + oy * ay  # 1 on the rim that looks at the light, -1 opposite

	# --- window glints: short, curved along the shoulder, only where the outline turns (bends and ends) ---
	turns = -nd.laplace(nd.gaussian_filter(sdf, max(half * 0.55, 1.0))) * half
	score = turns + 0.015 * canvas.noise(0.2, 21)
	ys, xs = np.nonzero((np.abs(t - 0.36) < 0.07) & (toward > 0.82) & (cover > 0.9) & ~loose)
	taken = []
	pick = canvas.rng(23)
	for i in np.argsort(-score[ys, xs]):
		y, x = int(ys[i]), int(xs[i])
		if any((x - a) ** 2 + (y - b) ** 2 < (0.46 * px) ** 2 for a, b in taken):
			continue
		if score[y, x] < 0.045 or len(taken) >= int(round(2.2 * max(width / px, 1))):
			break
		taken.append((x, y))
		long = half * pick.uniform(0.5, 1.0)
		way = pick.choice((-1.0, 1.0))
		pad = int(long * 1.8) + 3
		window = (slice(max(y - pad, 0), min(y + pad + 1, height)), slice(max(x - pad, 0), min(x + pad + 1, width)))
		yy, xx = np.mgrid[window[0], window[1]].astype(np.float32)
		dx, dy = xx - x, yy - y
		along = (dy * ox[y, x] - dx * oy[y, x]) * way
		across = depth[window] - depth[y, x]
		near = np.hypot(dx, dy) < long * 2
		# a stroke of light, fat at one end and drawn out at the other
		u_ = along / long
		thick = max(half * 0.23, 1.5) * np.sqrt(np.clip(1 - (2 * u_ - 0.1) ** 2 * 0.8, 0, 1)) * (1 - 0.45 * np.clip(u_ * 2, -0.5, 1))
		pane = np.clip(thick / 2 - np.abs(across) + 0.5, 0, 1) * np.clip((0.55 - np.abs(u_)) * long + 0.5, 0, 1)
		# and its small companion, a little further round
		dot = np.clip(max(half * 0.085, 0.8) - np.hypot(along - long * 0.86, across) + 0.5, 0, 1)
		sparks[window] = np.maximum(sparks[window], np.maximum(pane, dot) * near * (toward[window] > 0.1) * ~loose[window])
	sparks *= alpha_edge

	# --- colour ---
	water = _linear([int(tint.lstrip('#')[i:i + 2], 16) / 255 for i in (0, 2, 4)])
	ink = _linear(canvas.ink)
	key = np.asarray(light.key, np.float32)
	sky = np.asarray(light.ambient, np.float32)
	day = 0.86 + 0.14 * light.level

	white = (0.88 + 0.12 * key) * ink  # as white as the screen goes
	warm = (0.45 + 0.55 * key) * ink * (0.6 + 0.4 * water)
	bright = (0.45 * sky + 0.55) * (0.7 + 0.3 * water) * ink * day
	dark = water * np.float32((0.022, 0.035, 0.06)) * (0.4 + 0.6 * sky)

	def layer(colour, amount):
		a = np.clip(amount, 0, 1).astype(np.float32)[..., None]
		colour = np.broadcast_to(colour, canvas.shape + (3,))
		return np.concatenate([_srgb(colour).astype(np.float32) * a, a], -1)

	small_print = 1 - fine

	# the clear middle: the world upside down in a lens, dark above and towards the light, bright below and away from it
	lean = nd.gaussian_filter(toward * (1 - t) * alpha_edge, max(half * 0.45, 0.7))
	seen = np.clip(0.5 + 0.6 * (v - 0.5) - 1.1 * lean, 0, 1)
	seen = np.where(loose, np.clip(0.5 + 0.9 * (v - 0.5) - 0.5 * toward * (1 - t), 0, 1), seen)
	seen = smoothstep(0, 1, seen)[..., None]
	film = (0.02 + 0.52 * body * body) * (1 + 0.25 * light.overcast) + 0.04 * (1 - light.level) + 0.3 * small_print + 0.19 * (1 - float(smoothstep(80, 260, px)))
	colour = dark * (1 - seen) + bright * seen
	strength = film * (0.8 + 0.55 * np.abs(seen[..., 0] - 0.45))
	out = layer(colour, alpha_edge * strength)

	# the dark refraction line under the rim that faces the light, and a faint one the rest of the way round
	lit_side = smoothstep(-0.15, 0.8, toward)
	inner = radius * (0.10 + 0.22 * lit_side)
	line = np.clip((inner - depth) / np.maximum(radius * 0.09, 1.0) + 0.5, 0, 1)
	out = over(layer(dark, alpha_edge * line * (0.22 + 0.66 * lit_side) * (0.55 + 0.45 * fine)), out)
	# its shoulder, fading inwards
	shoulder = np.exp(-(depth / (radius * 0.45)) ** 2)
	out = over(layer(dark, alpha_edge * shoulder * lit_side * 0.28), out)

	# the caustic: light gathered into a crescent inside the far rim, thick in its middle and drawn to points
	# a small label needs more body than a large one to be read across a room
	modest = 1 - float(smoothstep(80, 260, px))
	away = smoothstep(-0.38, 0.85, -toward)
	swell = np.clip(0.82 + 0.36 * canvas.noise(0.3, 17) + 1.6 * np.clip(turns, 0, 0.2), 0.3, 1.3)
	swell = np.where(loose, 1.15, swell)
	outer = np.maximum(radius * 0.085, 0.8)
	reach = outer + radius * (0.34 + 0.2 * modest) * away * swell
	rise = np.clip(depth - outer + 0.5, 0, 1)
	core = rise * np.clip(1 - (depth - outer) / np.maximum(reach - outer, 1), 0, 1) ** 0.7
	spread = rise * np.exp(-((depth - outer) / np.maximum(radius * 0.42, 1.5)) ** 2)
	power = (0.45 + 0.55 * min(caustic / 0.7, 1.3)) * (1 - 0.12 * light.overcast)
	out = over(layer(bright, alpha_edge * spread * away * 0.42 * power), out)
	hot = np.clip(core * smoothstep(0.02, 0.6, away) * 1.5 * swell, 0, 1)
	out = over(layer(warm + (white - warm) * smoothstep(0.55, 1.0, hot * swell)[..., None], alpha_edge * hot * power), out)

	# the hairline of surface seen at a slant, all the way round; it carries the figure on a dark ground
	thick = max(0.0095 * px, 1.1 + 0.25 * modest)
	hair = np.clip(thick - depth + 0.5, 0, 1)
	shine = 0.52 + 0.42 * smoothstep(0.0, 0.95, -toward) + 0.14 * smoothstep(0.55, 1.0, toward) + 0.3 * modest
	shine = shine * np.clip(1 + 0.22 * canvas.noise(0.24, 25), 0.6, 1.25)
	shine = np.where(loose, 0.25 + 0.6 * smoothstep(-0.3, 0.9, -toward), shine)
	out = over(layer(bright * 0.5 + white * 0.5, alpha_edge * hair * shine * (0.35 + 0.65 * min(gloss / 0.7, 1.25))), out)
	# and the soft glow of the surface turning away just within it
	fresnel = np.exp(-(depth / np.maximum(radius * 0.3, 1.0)) ** 2) * (1 - 0.7 * lit_side)
	out = over(layer(bright, alpha_edge * fresnel * (0.11 + 0.10 * (1 - light.level) + 0.18 * modest)), out)

	out = over(layer(white, sparks * min(gloss / 0.6, 1.0) * (1 - 0.15 * light.overcast)), out)

	# --- what falls on the glass behind ---
	outside = 1 - alpha_edge
	behind = layer(dark * 0.5, outside * shadow * (0.34 - 0.08 * light.overcast + 0.06 * (1 - light.level)))
	behind = over(layer(warm, outside * thrown * np.clip(shadow * 1.6, 0, 1) * caustic * 0.55 * (1 - 0.45 * light.overcast)), behind)
	out = over(out, behind)

	# nothing may reach the picture's own edge
	ramp = max(0.02 * px, 2.0)
	fade_y = np.clip(np.minimum(np.arange(height), np.arange(height)[::-1]) / ramp, 0, 1)
	fade_x = np.clip(np.minimum(np.arange(width), np.arange(width)[::-1]) / ramp, 0, 1)
	return (out * (fade_y[:, None] * fade_x[None])[..., None]).astype(np.float32)


def render_gpu(canvas, droplets=0.5, body=0.5, gloss=0.7, caustic=0.7, tint='#62a9ea', wobble=0.4) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`watergpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import watergpu
	return watergpu.render_gpu(canvas, droplets=droplets, body=body, gloss=gloss, caustic=caustic, tint=tint, wobble=wobble)
