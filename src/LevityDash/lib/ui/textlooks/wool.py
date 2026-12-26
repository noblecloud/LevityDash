"""Numbers knitted from chunky wool, for a warm room's temperature.

The picture is built as a small model and then lit:

1. A piece of stocking-stitch fabric is made as a height field: knit "V"s in straight columns and evenly spaced rows, each V two plied-yarn legs
   with a diagonal twist that overlap the stitches around them. The digit is cut out of it, as a number is cut from a jumper, so the
   letters keep the font's clean outline.
2. The cut edge is rounded over like a puffy appliqué, and the fabric is thinner and darker where it turns away.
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
REACH = (0.07, 0.07, 0.07, 0.12)

SETTINGS = {
	'chunk': (0.5, 0.0, 1.0, 'size of the stitches: fine (0), 8 across a stroke, to chunky (1), 4 across'),
	'fuzz': (0.5, 0.0, 1.0, 'how many stray fibres stand out of the wool'),
	'twist': (0.6, 0.0, 1.0, 'how much the plied yarn shows its twist'),
}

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


def _hash(a: np.ndarray) -> np.ndarray:
	x = np.sin(a * 12.9898) * 43758.5453
	return (x - np.floor(x)).astype(np.float32)


def _fabric(xs, ys, across: float, twist: float, rng):
	"""Stocking stitch at the pixels (ys, xs): (height in stitch widths, albedo factor, 1 where a leg is). Columns run straight up."""
	rowp = 0.80
	table = rng.random(48).astype(np.float32)
	table = np.append(table, table[0])
	X = xs / across
	Y = ys / across
	z = np.zeros(len(xs), np.float32)
	tone = np.ones(len(xs), np.float32)
	shade = np.zeros(len(xs), np.float32)
	seen = np.zeros(len(xs), np.float32)
	radius = 0.29
	for dj in (-1, 0, 1):
		for di in (-1, 0, 1):
			ci = np.round(X) + di
			rj = np.round(Y / rowp) + dj
			u, w = X - ci, Y - rj * rowp
			for side in (-1, 1):
				ax, ay, bx, by = side * 0.36, -0.66 * rowp, 0.0, 0.60 * rowp
				dx, dy = bx - ax, by - ay
				s = np.clip(((u - ax) * dx + (w - ay) * dy) / (dx * dx + dy * dy), 0, 1)
				ex, ey = u - (ax + s * dx), w - (ay + s * dy)
				dist = np.hypot(ex, ey)
				q = np.clip(dist / radius, 0, 1)
				phase = _hash(ci * 1.7 + rj * 3.1 + side * 5.3)
				along = s * np.hypot(dx, dy)
				ridge = np.sin(2 * np.pi * (along / 0.30 + side * ey / radius * 0.35) + phase * 6.28)
				h = radius * (1 - q * q) ** 0.45 * (0.82 + 0.18 * np.sin(np.pi * s))
				h = h * (1 + 0.12 * twist * ridge)
				coord = (ey / radius * 0.5 + 0.5) * 7 + along * 2.4 + phase * 47
				fib = np.interp(coord % 48.0, np.arange(49), table)
				h = h + radius * 0.06 * (fib - 0.5)
				top = h + 0.055 * dj + 0.012 * side * (1 if di else 0)
				colour = (0.72 + 0.56 * fib) * (0.34 + 0.66 * np.sqrt(1 - q * q) ** 0.8) * (1 + 0.12 * twist * ridge) * (0.82 + 0.28 * s)
				colour = colour * (1 + 0.16 * (phase - 0.5))
				win = (dist < radius) & (top > z)
				z = np.where(win, top, z)
				tone = np.where(win, colour, tone)
				seen = np.where(win, 1.0, seen)
	return z, tone, seen


def render(canvas, chunk=0.5, fuzz=0.5, twist=0.6):
	light = canvas.light
	k = max(2, int(np.ceil(110 / canvas.px)))
	px = canvas.px * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	d = nd.zoom(canvas.distance, k, order=1, grid_mode=True, mode='nearest').astype(np.float32)
	rng = canvas.rng(21)
	stroke = canvas.stroke

	# a small round part (a decimal point) is a pompom, not a piece of knitting
	poms = []
	labels, _ = nd.label(canvas.mask > 0.5)
	for lab, sl in enumerate(nd.find_objects(labels), 1):
		h_, w_ = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
		comp = labels[sl] == lab
		if max(h_, w_) < 0.30 * canvas.px and 0.6 < h_ / max(w_, 1) < 1.6 and comp.sum() > 0.6 * h_ * w_ and nd.binary_fill_holes(comp).sum() <= comp.sum() * 1.05:
			poms.append(((sl[0].start + sl[0].stop) / 2 * k, (sl[1].start + sl[1].stop) / 2 * k, 0.5 * min(h_, w_) * k * 1.08))
	region = d < 0.004
	if poms:
		yy_, xx_ = np.mgrid[0:height, 0:width].astype(np.float32)
		for cy, cx, radius in poms:
			region &= np.hypot(yy_ - cy, xx_ - cx) > radius * 1.25

	# --- the fabric, cut to the letters ---------------------------------------------------------------------------------------------------
	columns = 8.0 - 4.0 * chunk
	across = max(2 * stroke * px / columns, 3.0)
	ys, xs = np.nonzero(region)
	fz, ftone, fseen = _fabric(xs - width / 2.0, ys - height / 2.0, across, twist, rng)
	z_buf = np.zeros((height, width), np.float32)
	tone = np.ones((height, width), np.float32)
	shade = np.zeros((height, width), np.float32)
	z_tex = np.zeros((height, width), np.float32)
	z_tex[ys, xs] = fz
	tone[ys, xs] = ftone
	shade[ys, xs] = np.where(fseen > 0, 0.0, -0.75)
	# a puffy, rounded cut edge: the fabric swells over a band just inside the outline and thins to it
	inside = np.clip(-d / max(0.32 * stroke, 1e-4), 0, 1)
	dome = np.sqrt(1 - (1 - inside) ** 2)
	z_buf = across * (z_tex * 1.5 * (0.45 + 0.55 * inside) + 0.55 * dome)
	cover = np.clip(0.5 - d * px, 0, 1).astype(np.float32)
	cover[~region & (d < 0.004)] = 0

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

	# --- light --------------------------------------------------------------------------------------------------------------------------
	zs = nd.gaussian_filter(z_buf, 0.55 * k)
	gy, gx = np.gradient(zs)
	steep = 1.0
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
	wide = nd.gaussian_filter(z_buf, across * 0.9)
	occlusion = np.clip(1 - 2.8 * np.clip(wide - z_buf, 0, None) / (across * 0.22), 0.08, 1)
	fill = (0.42 + 0.38 * light.overcast) * (0.7 + 0.3 * normal[..., 2]) + 0.06 * night
	albedo = _linear(canvas.ink) * 0.82
	albedo = albedo[None, None, :] * tone[..., None] * np.exp(shade)[..., None]
	colour = albedo * (key * (strength * diffuse)[..., None] + sky * fill[..., None]) * occlusion[..., None]
	# fibres on the edges turned from the light catch the sky and glow a little
	rim = np.clip(1 - normal[..., 2], 0, 1) ** 2
	colour += albedo * (key * 0.25 + sky * 0.45) * (rim * (0.6 + 0.4 * light.level))[..., None]
	if night > 0:
		grey = colour @ np.array((0.3, 0.55, 0.15), np.float32)
		colour = colour + (grey[..., None] * np.array((0.8, 1.0, 1.3), np.float32) - colour) * 0.20 * night
		colour *= 1 + 0.55 * night

	picture = np.concatenate((colour * cover[..., None], cover[..., None]), -1).astype(np.float32)

	# --- stray fibres -------------------------------------------------------------------------------------------------------------------
	seeds_y, seeds_x, seeds_h, seeds_len = [], [], [], []
	grad_y, grad_x = np.gradient(nd.gaussian_filter(d, 0.01 * px))
	norm = np.hypot(grad_x, grad_y) + 1e-9
	rim_band = np.nonzero((cover > 0.5) & (d > -0.014))
	wanted = int(fuzz * len(rim_band[0]) / max(px * 0.012, 1.0))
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
