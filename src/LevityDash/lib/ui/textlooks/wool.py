"""Numbers knitted from chunky wool, for a warm room's temperature.

The picture is built as a small model and then lit:

1. Rows of stitches are laid along the letters' strokes: each row is a contour of the signed distance, so the stitches run the way the
   stroke runs and a bend in a digit bends the knitting with it, instead of a flat wool texture cut into a number shape.
2. A stitch is a knit "V": two plied-yarn legs with a diagonal twist, stamped as a small height sprite turned to the local stroke direction
   (found from the smoothed gradient of the distance field) and kept in a depth buffer, over a dark mat of yarn so no gap shows the card.
3. The surface is lit from the stitches' normals, darkened between them, with a soft sheen on the fibres facing away from the light. Stray
   fibres stand out of the rim and across the stitches.

It is worked out at twice the size asked for and averaged down, which keeps the stitches' edges clean.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import over, smoothstep

#: Fibres stand a little past the letters; the shadow falls below.
REACH = (0.09, 0.09, 0.09, 0.13)

SETTINGS = {
	'chunk': (0.5, 0.0, 1.0, 'size of the stitches: fine (0) to chunky (1)'),
	'fuzz': (0.5, 0.0, 1.0, 'how many stray fibres stand out of the wool'),
	'twist': (0.6, 0.0, 1.0, 'how much the plied yarn shows its twist'),
}

_ANGLES = 32
_VARIANTS = 3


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


def _sprites(rng, length: float, width: float, twist: float):
	"""The stitch, turned to `_ANGLES` directions in `_VARIANTS` variants: (height, ply tone, coverage) each (angles, variants, S, S), and S.

	Local axes: u along the stroke (the V points to -u, its legs open towards +u), v across it."""
	leg = width * 0.36
	half = int(np.ceil((length * 0.5 + width * 0.5 + leg) * 1.0)) + 2
	size = 2 * half + 1
	yy, xx = np.mgrid[-half:half + 1, -half:half + 1].astype(np.float32)
	height = np.zeros((_ANGLES, _VARIANTS, size, size), np.float32)
	tone = np.zeros_like(height)
	cover = np.zeros_like(height)
	for a in range(_ANGLES):
		angle = a / _ANGLES * 2 * np.pi
		u = xx * np.cos(angle) + yy * np.sin(angle)
		v = -xx * np.sin(angle) + yy * np.cos(angle)
		for k in range(_VARIANTS):
			phase = rng.uniform(0, 2 * np.pi)
			lean = 1 + rng.normal(0, 0.06)
			z, t, c = np.zeros_like(u), np.zeros_like(u), np.zeros_like(u)
			for side in (-1, 1):
				ax, ay = -0.34 * length, 0.0
				bx, by = 0.30 * length, side * 0.24 * width * lean
				dx, dy = bx - ax, by - ay
				s = np.clip(((u - ax) * dx + (v - ay) * dy) / (dx * dx + dy * dy), 0, 1)
				ex, ey = u - (ax + s * dx), v - (ay + s * dy)
				dist = np.hypot(ex, ey)
				q = np.clip(dist / leg, 0, 1)
				# the leg tapers to its tip and is fullest in the middle
				bulge = 0.82 + 0.18 * np.sin(np.pi * np.clip(s, 0.02, 0.98))
				body = np.sqrt(1 - q * q) * bulge * leg * 1.25
				# the ply: diagonal ridges running along the leg, as plied yarn twists
				along = s * np.hypot(dx, dy)
				ridge = np.sin(2 * np.pi * (along / (1.15 * leg) + side * 0.45 * ey / leg) + phase + side)
				body = body * (1 + 0.16 * twist * ridge)
				mask = np.clip((leg - dist) + 0.5, 0, 1)
				better = body > z
				z = np.where(better, body, z)
				t = np.where(better, 0.5 + 0.5 * ridge, t)
				c = np.maximum(c, mask)
			height[a, k], tone[a, k], cover[a, k] = z, t, c
	return height, tone, cover, half


class _Spots:
	def __init__(self, widest: float):
		self.size, self.cells = max(widest, 1.0), {}

	def take(self, x: float, y: float, gap: float) -> bool:
		i, j = int(x // self.size), int(y // self.size)
		limit = gap * gap
		for bx, by in self.cells.get((i, j), ()):
			if (x - bx) ** 2 + (y - by) ** 2 <= limit:
				return False
		for dx in (-1, 0, 1):
			for dy in (-1, 0, 1):
				self.cells.setdefault((i + dx, j + dy), []).append((x, y))
		return True


def render(canvas, chunk=0.5, fuzz=0.5, twist=0.6):
	light = canvas.light
	k = max(2, int(np.ceil(110 / canvas.px)))
	px = canvas.px * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	d = nd.zoom(canvas.distance, k, order=1, grid_mode=True, mode='nearest').astype(np.float32)
	rng = canvas.rng(21)
	stroke = canvas.stroke

	# --- where the stitches go ----------------------------------------------------------------------------------------------------------
	# Rows across the stroke, at fixed depths from its edge (contours of the distance), so that they follow the stroke. Two to four rows.
	target = (0.072 + 0.06 * chunk) * (1 + 0.45 * (1 - smoothstep(40, 130, canvas.px)))
	rows = int(np.clip(round(2 * stroke / target), 2, 5))
	pitch = 2 * stroke / rows
	pitch_px = pitch * px
	depth = -d
	levels = [(r + 0.5) * pitch for r in range((rows + 1) // 2)]
	spots = _Spots(pitch_px * 1.6)
	along = pitch_px * 0.92
	points = []
	for level in levels:
		ys, xs = np.nonzero(np.abs(depth - level) < 0.55 / px)
		if len(ys) == 0:
			continue
		# raster order, not random: greedy picking in scan order packs the points evenly along the row, like stitches
		for i in np.lexsort((xs, ys)):
			if spots.take(xs[i], ys[i], along):
				points.append((ys[i], xs[i], level))
	# a few extra stitches where a thin or odd part left a gap
	gap = (depth > 0.15 * pitch) & ~(np.abs(depth[..., None] - np.array(levels)) < pitch * 0.6).any(-1)
	ys, xs = np.nonzero(gap)
	for i in rng.permutation(len(ys))[:int(len(ys) / max(along, 1) ** 2 * 3) + 1]:
		if spots.take(xs[i], ys[i], along * 0.9):
			points.append((ys[i], xs[i], depth[ys[i], xs[i]]))
	points = np.array(points, np.float32).reshape(-1, 3)
	n = len(points)
	iy, ix = points[:, 0].astype(int), points[:, 1].astype(int)

	# stroke direction: the smoothed structure tensor of the distance's gradient, whose weak axis is along the stroke
	smooth = nd.gaussian_filter(d, 0.012 * px)
	gy, gx = np.gradient(smooth)
	sigma = 0.035 * px
	jxx, jyy, jxy = (nd.gaussian_filter(a, sigma) for a in (gx * gx, gy * gy, gx * gy))
	normal_angle = 0.5 * np.arctan2(2 * jxy, jxx - jyy)
	tangent = normal_angle + np.pi / 2
	tx, ty = np.cos(tangent)[iy, ix], np.sin(tangent)[iy, ix]
	# the V points the same way on the whole number: down, or to the right where the stroke is level
	flip = (ty < -0.2) | ((np.abs(ty) <= 0.2) & (tx < 0))
	tx, ty = np.where(flip, -tx, tx), np.where(flip, -ty, ty)
	angle = np.arctan2(ty, tx) + rng.normal(0, 0.07, n)
	ai = np.round(angle / (2 * np.pi) * _ANGLES).astype(int) % _ANGLES
	variant = rng.integers(0, _VARIANTS, n)

	# --- the depth buffer ---------------------------------------------------------------------------------------------------------------
	length = pitch_px * 1.75
	across = pitch_px * 1.30
	sprite_h, sprite_t, sprite_c, half = _sprites(canvas.rng(22), length, across, twist)
	z_buf = np.zeros((height, width), np.float32)
	tone = np.full((height, width), 0.5, np.float32)
	cover = np.zeros((height, width), np.float32)
	shade = np.zeros((height, width), np.float32)        # each stitch a little its own value
	leg_dir = np.zeros((height, width), np.float32)
	# the mat underneath: dark, lumpy yarn right up to the edge, so no card shows between stitches
	lumps = nd.gaussian_filter(rng.standard_normal((height, width)).astype(np.float32), 0.012 * px)
	lumps /= lumps.std() + 1e-6
	body = smoothstep(0.004, -0.010, d)
	mat_z = body * (0.55 * across * 0.30 + lumps * across * 0.03)
	mat_cover = smoothstep(0.010, -0.006, d)
	z_buf[:] = np.where(mat_cover > 0, mat_z, 0)
	cover[:] = mat_cover
	shade[:] = -0.35 * mat_cover
	value = np.exp(rng.normal(0, 0.10, n))
	floor = rng.uniform(0.0, 0.25, n) * across
	for i in range(n):
		sh, st, sc = sprite_h[ai[i], variant[i]], sprite_t[ai[i], variant[i]], sprite_c[ai[i], variant[i]]
		y0, x0 = iy[i] - half, ix[i] - half
		ya, xa = max(y0, 0), max(x0, 0)
		yb, xb = min(y0 + sh.shape[0], height), min(x0 + sh.shape[1], width)
		if ya >= yb or xa >= xb:
			continue
		sh, st, sc = sh[ya - y0:yb - y0, xa - x0:xb - x0], st[ya - y0:yb - y0, xa - x0:xb - x0], sc[ya - y0:yb - y0, xa - x0:xb - x0]
		top = sh + floor[i] + across * 0.20
		win = (slice(ya, yb), slice(xa, xb))
		wins = (sc > 0.5) & (top > z_buf[win])
		z_buf[win] = np.where(wins, top, z_buf[win])
		tone[win] = np.where(wins, st, tone[win])
		shade[win] = np.where(wins, np.log(value[i]), shade[win])
		cover[win] = np.maximum(cover[win], sc)

	# --- light --------------------------------------------------------------------------------------------------------------------------
	zs = nd.gaussian_filter(z_buf, 0.55 * k)
	gy, gx = np.gradient(zs)
	steep = 1.15
	normal = _unit(np.stack((-gx * steep, -gy * steep, np.ones_like(gx)), -1)).astype(np.float32)
	toward = np.array(light.toward, np.float32)
	toward = toward / np.linalg.norm(toward)
	key = np.array(light.key, np.float32)
	sky = np.array(light.ambient, np.float32)
	night = 1 - light.level
	strength = 1.9 * (1 - 0.6 * light.overcast) * (1 - 0.30 * night)
	ndl = normal @ toward
	diffuse = np.clip((ndl + 0.30) / 1.30, 0, 1) ** 1.3
	# between stitches and in the mat it is dark; wide blur minus the surface is the occlusion
	wide = nd.gaussian_filter(z_buf, 0.030 * px)
	occlusion = np.clip(1 - 2.2 * np.clip(wide - z_buf, 0, None) / (across * 0.5) , 0.22, 1)
	fill = (0.42 + 0.38 * light.overcast) * (0.7 + 0.3 * normal[..., 2]) + 0.06 * night
	albedo = _linear(canvas.ink) * 0.92
	albedo = albedo[None, None, :] * (1 + 0.20 * twist * (tone - 0.5) * 2)[..., None] * np.exp(shade)[..., None]
	colour = albedo * (key * (strength * diffuse)[..., None] + sky * fill[..., None]) * occlusion[..., None]
	# fibres on the edges turned from the light catch the sky and glow a little
	rim = np.clip(1 - normal[..., 2], 0, 1) ** 2
	colour += albedo * sky * (rim * 0.35 * (0.6 + 0.4 * light.level))[..., None]
	if night > 0:
		grey = colour @ np.array((0.3, 0.55, 0.15), np.float32)
		colour = colour + (grey[..., None] * np.array((0.8, 1.0, 1.3), np.float32) - colour) * 0.20 * night
		colour *= 1 + 0.16 * night

	picture = np.concatenate((colour * cover[..., None], cover[..., None]), -1).astype(np.float32)

	# --- stray fibres -------------------------------------------------------------------------------------------------------------------
	count = int(fuzz * 0.00032 * cover.sum() / max(k, 1) * 2.4)
	if count > 0:
		inside = np.nonzero(cover > 0.6)
		pick = rng.integers(0, len(inside[0]), count)
		fy, fx = inside[0][pick].astype(np.float32), inside[1][pick].astype(np.float32)
		# most start near the rim; they lean out of it
		ex = nd.gaussian_filter(d, 0.01 * px)
		oy, ox = np.gradient(ex)
		out = _unit(np.stack((ox, oy), -1))
		rimmed = smoothstep(-0.05, -0.005, d[fy.astype(int), fx.astype(int)])
		heading = rng.uniform(0, 2 * np.pi, count)
		hx = np.cos(heading) * (1 - rimmed) + out[fy.astype(int), fx.astype(int), 0] * rimmed
		hy = np.sin(heading) * (1 - rimmed) + out[fy.astype(int), fx.astype(int), 1] * rimmed
		flen = rng.uniform(0.012, 0.045, count) * px * (0.55 + 0.9 * rimmed)
		bend = rng.normal(0, 1.1, count)
		steps = 7
		fibre = _linear(canvas.ink)
		lit = key * strength * 0.5 + sky * 0.55
		for s in range(steps):
			t0, t1 = s / steps, (s + 1) / steps
			a = np.arctan2(hy, hx) + bend * t0 * t0
			py_ = fy + np.sin(a) * flen * t0
			px_ = fx + np.cos(a) * flen * t0
			qy, qx = np.round(py_).astype(int), np.round(px_).astype(int)
			ok = (qy >= 0) & (qy < height) & (qx >= 0) & (qx < width)
			alpha = 0.55 * (1 - t0 * 0.6)
			shade_f = 0.75 + 0.5 * rng.random(count)
			layer = np.zeros((count, 4), np.float32)
			layer[:, :3] = (fibre * lit * 0.95)[None] * shade_f[:, None] * alpha
			layer[:, 3] = alpha
			for i in np.nonzero(ok)[0]:
				picture[qy[i], qx[i]] = layer[i] + picture[qy[i], qx[i]] * (1 - alpha)
		picture[..., :3] = np.minimum(picture[..., :3], picture[..., 3:])

	out = picture.reshape(canvas.shape[0], k, canvas.shape[1], k, 4).mean((1, 3))

	# the shadow on the card: soft below, tight where the wool touches
	pxs = canvas.px
	cov = out[..., 3]
	cast = nd.gaussian_filter(nd.shift(cov, (0.030 * pxs, 0.004 * pxs), order=1), 0.024 * pxs) * 0.55
	touch = nd.gaussian_filter(nd.shift(cov, (0.008 * pxs, 0), order=1), 0.008 * pxs) * 0.32
	shadow = np.zeros_like(out)
	shadow[..., 3] = 1 - (1 - cast) * (1 - touch)
	out = over(out, shadow)

	a = out[..., 3:]
	rgb = out[..., :3] / np.maximum(a, 1e-5)
	rgb = np.where(rgb > 0.6, 0.6 + 0.4 * np.tanh((rgb - 0.6) / 0.4), rgb)
	return np.concatenate((_srgb(rgb) * a, a), -1).astype(np.float32)
