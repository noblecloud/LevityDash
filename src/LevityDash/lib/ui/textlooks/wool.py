"""Numbers knitted from chunky wool, for a warm room's temperature.

The picture is built as a small model and then lit:

1. Rows of stitches are laid along the letters' strokes: each row is a contour of the signed distance, so the stitches run the way the
   stroke runs and a bend in a digit bends the knitting with it, instead of a flat wool texture cut into a number shape.
2. A stitch is a knit "V": two plied-yarn legs with a diagonal twist, stamped as a small height sprite turned to the local stroke direction
   (found from the smoothed gradient of the distance field) and kept in a depth buffer, over a dark mat of yarn so no gap shows the card.
3. The surface is matte: lit from the stitches' normals, with fine fibres streaked along each strand, dark gaps between stitches and a soft
   velvet sheen where the surface turns from the light. Stray fibres stand out of the rim and across the stitches, and a small round part
   (a decimal point) becomes a pompom.

It is worked out at twice the size asked for and averaged down, which keeps the stitches' edges clean.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import over, smoothstep

#: Fibres stand a little past the letters; the shadow falls below.
REACH = (0.13, 0.13, 0.13, 0.16)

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
	leg = width * 0.31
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
			lean = 1 + rng.normal(0, 0.025)
			streaks = [rng.random(40).astype(np.float32) for _ in (0, 1)]
			z, t, c = np.zeros_like(u), np.ones_like(u), np.zeros_like(u)
			for side in (-1, 1):
				ax, ay = -0.34 * length, 0.0
				bx, by = 0.30 * length, side * 0.44 * width * lean
				dx, dy = bx - ax, by - ay
				s = np.clip(((u - ax) * dx + (v - ay) * dy) / (dx * dx + dy * dy), 0, 1)
				ex, ey = u - (ax + s * dx), v - (ay + s * dy)
				dist = np.hypot(ex, ey)
				q = np.clip(dist / leg, 0, 1)
				# the leg tapers to its tip and is fullest in the middle
				bulge = 0.82 + 0.18 * np.sin(np.pi * np.clip(s, 0.02, 0.98))
				body = (1 - q * q) ** 0.38 * bulge * leg * 1.15
				# the ply: diagonal ridges running along the leg, as plied yarn twists
				along = s * np.hypot(dx, dy)
				ridge = np.sin(2 * np.pi * (along / (1.15 * leg) + side * 0.45 * ey / leg) + phase + side)
				# fine fibres: streaks along the strand at every few pixels across it, drifting slowly along it
				coord = np.clip(ey / leg * 0.5 + 0.5, 0, 1) * 9 + along / (3.0 * leg) + side * 3
				tab = streaks[(side + 1) // 2]
				fib = np.interp(coord % 39.0, np.arange(40), np.append(tab[:39], tab[0]))
				grain = rng.random(u.shape).astype(np.float32)
				fib = 0.85 * fib + 0.15 * grain
				body = body * (1 + 0.10 * twist * ridge) + leg * 0.07 * (fib - 0.5)
				# a strand is darker where it turns away at its edge and where it tucks under the next one
				colour = (0.70 + 0.60 * fib) * (0.30 + 0.70 * np.sqrt(1 - q * q) ** 0.8) * (1 + 0.14 * twist * ridge) * (0.80 + 0.30 * s)
				mask = np.clip((leg - dist) + 0.5, 0, 1)
				better = body > z
				z = np.where(better, body, z)
				t = np.where(better, colour, t)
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
	# a small round part (a decimal point) is a pompom, not a ring of stitches
	poms = []
	labels, _ = nd.label(canvas.mask > 0.5)
	for lab, sl in enumerate(nd.find_objects(labels), 1):
		h_, w_ = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
		comp = labels[sl] == lab
		if max(h_, w_) < 0.30 * canvas.px and 0.6 < h_ / max(w_, 1) < 1.6 and comp.sum() > 0.6 * h_ * w_ and nd.binary_fill_holes(comp).sum() <= comp.sum() * 1.05:
			poms.append(((sl[0].start + sl[0].stop) / 2 * k, (sl[1].start + sl[1].stop) / 2 * k, 0.5 * min(h_, w_) * k * 1.08))
	if poms:
		yy_, xx_ = np.mgrid[0:height, 0:width].astype(np.float32)
		for cy, cx, radius in poms:
			depth = np.where(np.hypot(yy_ - cy, xx_ - cx) < radius * 1.25, -1.0, depth)
	levels = [(r + 0.5) * pitch for r in range((rows + 1) // 2)]
	spots = _Spots(pitch_px * 1.6)
	along = pitch_px * 1.0
	points = []
	for level in levels:
		ys, xs = np.nonzero(np.abs(depth - level) < 0.55 / px)
		if len(ys) == 0:
			continue
		# raster order, not random: greedy picking in scan order packs the points evenly along the row, like stitches
		for i in np.lexsort((xs, ys)):
			if spots.take(xs[i], ys[i], along):
				points.append((ys[i], xs[i], level))
	# then every place the rows left bare (stroke ends, corners, thin parts) gets one, packed a little tighter
	step = max(1, int(along / 5))
	ys, xs = np.nonzero(depth[::step, ::step] > 0.12 * pitch)
	ys, xs = ys * step, xs * step
	for i in np.lexsort((xs, ys)):
		if spots.take(xs[i], ys[i], along * 0.82):
			points.append((ys[i], xs[i], depth[ys[i], xs[i]]))
	points = np.array(points, np.float32).reshape(-1, 3)
	# even the spacing out: neighbours push each other apart, and each point is pulled back onto its own row
	if len(points) > 2:
		from scipy.spatial import cKDTree
		gy_, gx_ = np.gradient(nd.gaussian_filter(depth, 0.01 * px))
		pos = points[:, :2].copy()
		for _ in range(10):
			tree = cKDTree(pos)
			pairs = tree.query_pairs(along * 1.5, output_type='ndarray')
			if len(pairs):
				delta = pos[pairs[:, 0]] - pos[pairs[:, 1]]
				dist = np.maximum(np.hypot(delta[:, 0], delta[:, 1]), 1e-3)
				push = (np.maximum(along - dist, 0) / dist * 0.35)[:, None] * delta
				np.add.at(pos, pairs[:, 0], push)
				np.add.at(pos, pairs[:, 1], -push)
			yi = np.clip(pos[:, 0].astype(int), 0, height - 1)
			xi = np.clip(pos[:, 1].astype(int), 0, width - 1)
			err = depth[yi, xi] - points[:, 2]
			step_ = np.stack((gy_[yi, xi], gx_[yi, xi]), -1)
			step_ /= np.maximum(np.hypot(step_[:, 0], step_[:, 1]), 1e-6)[:, None]
			pos -= step_ * np.clip(err, -pitch_px, pitch_px)[:, None] * 0.6
		points[:, 0] = np.clip(pos[:, 0], 0, height - 1)
		points[:, 1] = np.clip(pos[:, 1], 0, width - 1)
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
	angle = np.arctan2(ty, tx) + rng.normal(0, 0.025, n)
	ai = np.round(angle / (2 * np.pi) * _ANGLES).astype(int) % _ANGLES
	variant = rng.integers(0, _VARIANTS, n)

	# --- the depth buffer ---------------------------------------------------------------------------------------------------------------
	length = pitch_px * 1.50
	across = pitch_px * 1.18
	sprite_h, sprite_t, sprite_c, half = _sprites(canvas.rng(22), length, across, twist)
	z_buf = np.zeros((height, width), np.float32)
	tone = np.ones((height, width), np.float32)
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
	shade[:] = -0.45 * mat_cover
	value = np.exp(rng.normal(0, 0.10, n))
	floor = rng.uniform(0.0, 0.12, n) * across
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

	# --- pompoms -------------------------------------------------------------------------------------------------------------------------
	for cy, cx, radius in poms:
		r0, r1, c0, c1 = max(int(cy - radius * 1.6), 0), min(int(cy + radius * 1.6), height), max(int(cx - radius * 1.6), 0), min(int(cx + radius * 1.6), width)
		yy_, xx_ = np.mgrid[r0:r1, c0:c1].astype(np.float32)
		rr = np.hypot(yy_ - cy, xx_ - cx) / radius
		theta = np.arctan2(yy_ - cy, xx_ - cx)
		table = rng.random(90).astype(np.float32)
		streak = np.interp((theta / (2 * np.pi) % 1) * 90, np.arange(91), np.append(table, table[0]))
		fib = 0.65 * streak + 0.35 * rng.random(rr.shape).astype(np.float32)
		cov = np.clip((1 - rr + 0.10 * (fib - 0.5)) * radius / 2.2 + 0.5, 0, 1)
		dome = np.sqrt(np.clip(1 - rr * rr, 0, 1))
		top = dome * radius * 0.85 + radius * 0.10 * (fib - 0.5) + across * 0.2
		win = (slice(r0, r1), slice(c0, c1))
		wins = (cov > 0.3) & (top > z_buf[win])
		z_buf[win] = np.where(wins, top, z_buf[win])
		tone[win] = np.where(wins, (0.62 + 0.75 * fib) * (0.55 + 0.45 * dome), tone[win])
		shade[win] = np.where(wins, 0.0, shade[win])
		cover[win] = np.maximum(cover[win], cov)

	# the edge is the yarn rolling over, not a cut: height falls off round the outline, and the outline itself is lumpy like the stitches
	lump_d = d + lumps * 0.0045
	roll = np.sqrt(np.clip((0.014 - lump_d) / 0.040, 0, 1)).astype(np.float32)
	edge = np.clip((0.011 - lump_d) * px * 0.35, 0, 1).astype(np.float32)
	cover = cover * edge
	z_buf = z_buf * roll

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
	strength = 1.35 * (1 - 0.6 * light.overcast) * (1 - 0.30 * night)
	ndl = normal @ toward
	diffuse = np.clip((ndl + 0.55) / 1.55, 0, 1)
	# between stitches and in the mat it is dark; wide blur minus the surface is the occlusion
	wide = nd.gaussian_filter(z_buf, 0.030 * px)
	occlusion = np.clip(1 - 3.4 * np.clip(wide - z_buf, 0, None) / (across * 0.5), 0.10, 1)
	deep = np.clip(1 - 1.8 * np.clip(0.55 * across - z_buf, 0, None) / across, 0.35, 1)
	occlusion = occlusion * deep
	fill = (0.42 + 0.38 * light.overcast) * (0.7 + 0.3 * normal[..., 2]) + 0.06 * night
	albedo = _linear(canvas.ink) * 0.92
	albedo = albedo[None, None, :] * tone[..., None] * np.exp(shade)[..., None]
	colour = albedo * (key * (strength * diffuse)[..., None] + sky * fill[..., None]) * occlusion[..., None]
	# fibres on the edges turned from the light catch the sky and glow a little
	rim = np.clip(1 - normal[..., 2], 0, 1) ** 2
	colour += albedo * (key * 0.25 + sky * 0.45) * (rim * (0.6 + 0.4 * light.level))[..., None]
	if night > 0:
		grey = colour @ np.array((0.3, 0.55, 0.15), np.float32)
		colour = colour + (grey[..., None] * np.array((0.8, 1.0, 1.3), np.float32) - colour) * 0.20 * night
		colour *= 1 + 0.16 * night

	picture = np.concatenate((colour * cover[..., None], cover[..., None]), -1).astype(np.float32)

	# --- stray fibres -------------------------------------------------------------------------------------------------------------------
	seeds_y, seeds_x, seeds_h, seeds_len = [], [], [], []
	grad_y, grad_x = np.gradient(nd.gaussian_filter(d, 0.01 * px))
	norm = np.hypot(grad_x, grad_y) + 1e-9
	rim_band = np.nonzero((cover > 0.5) & (d > -0.014))
	wanted = int(fuzz * len(rim_band[0]) / max(px * 0.0045, 1.0))
	if wanted > 0 and len(rim_band[0]):
		pick = rng.integers(0, len(rim_band[0]), wanted)
		py0, px0 = rim_band[0][pick], rim_band[1][pick]
		seeds_y.append(py0.astype(np.float32)); seeds_x.append(px0.astype(np.float32))
		seeds_h.append(np.arctan2(grad_y[py0, px0] / norm[py0, px0], grad_x[py0, px0] / norm[py0, px0]) + rng.normal(0, 0.7, wanted))
		seeds_len.append(rng.uniform(0.02, 0.075, wanted) * px)
	surface = np.nonzero(cover > 0.8)
	wanted = int(fuzz * len(surface[0]) / max((px * 0.012) ** 2, 1.0))
	if wanted > 0 and len(surface[0]):
		pick = rng.integers(0, len(surface[0]), wanted)
		seeds_y.append(surface[0][pick].astype(np.float32)); seeds_x.append(surface[1][pick].astype(np.float32))
		seeds_h.append(rng.uniform(0, 2 * np.pi, wanted))
		seeds_len.append(rng.uniform(0.012, 0.035, wanted) * px)
	for cy, cx, radius in poms:
		wanted = int(fuzz * 160) + 20
		seeds_y.append((cy + np.sin(h_ := rng.uniform(0, 2 * np.pi, wanted)) * radius * rng.uniform(0.6, 1.0, wanted)).astype(np.float32))
		seeds_x.append((cx + np.cos(h_) * radius * rng.uniform(0.6, 1.0, wanted)).astype(np.float32))
		seeds_h.append(h_ + rng.normal(0, 0.35, wanted))
		seeds_len.append(rng.uniform(0.02, 0.07, wanted) * px)
	if seeds_y:
		fy, fx = np.concatenate(seeds_y), np.concatenate(seeds_x)
		head, flen = np.concatenate(seeds_h), np.concatenate(seeds_len)
		count = len(fy)
		curl = rng.normal(0, 0.55, count)
		steps = 8
		fibre = _linear(canvas.ink) * (key * strength * 0.40 + sky * 0.62) * 1.15
		py_, px_ = fy.copy(), fx.copy()
		for st in range(steps):
			head = head + curl * 0.32
			py_ = py_ + np.sin(head) * flen / steps
			px_ = px_ + np.cos(head) * flen / steps
			qy, qx = np.round(py_).astype(int), np.round(px_).astype(int)
			ok = (qy >= 0) & (qy < height) & (qx >= 0) & (qx < width)
			alpha = 0.50 * (1 - st / steps * 0.75)
			bright = (0.7 + 0.6 * rng.random(count)).astype(np.float32)[ok, None]
			layer = np.concatenate((fibre[None] * bright * alpha, np.full((ok.sum(), 1), alpha, np.float32)), -1)
			picture[qy[ok], qx[ok]] = layer + picture[qy[ok], qx[ok]] * (1 - alpha)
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


def render_gpu(canvas, chunk=0.5, fuzz=0.5, twist=0.6) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`woolgpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import woolgpu
	return woolgpu.render_gpu(canvas, chunk=chunk, fuzz=fuzz, twist=twist)
