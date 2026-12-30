"""Numbers built from sticks and branches: barked twigs laid along every stroke of the letters.

The picture is built as a small pile of sticks and then lit:

1. The letters are thinned to their medial axis; its branches are the strokes. Short spurs at rounded corners are dropped.
2. Each stroke carries a bundle of sticks: tapered capsules lying along the ridge, each shifted sideways by its own share of the
   stroke, bowed a little, and staggered at the ends so the tips are cut at different lengths. They are drawn back to front and
   clipped just inside the outline by a tenth of the stroke, so the number keeps its shape. Under them a dark barked bed fills the
   crevices and the corners the bundle leaves, so no hole shows the card. In the `twigs` build the sticks are thinner and looser
   with dark gaps between them (the bed only keeps the middle of each stroke).
3. The bark is grain made of a few anisotropic waves in each stick's own frame (long along it, ~8:1), two octaves, plus thin
   furrows where a second grain crosses zero. Knots bend the grain round them and darken a pair of rings.
4. Each stick is a cylinder across its width: the normal comes from the distance across it, lit by the sky the canvas was given,
   with a rim on the shaded side. A soft contact shadow of each stick falls on the ones already drawn under it.
5. At every free end a pale cut disc with growth rings is laid over the tip. A few short side twigs branch from the outer edge,
   and small buds can sit on their tips.

It is worked out a little larger for small text and averaged down, which keeps the sticks' edges clean.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd
from scipy.ndimage import gaussian_filter1d

from . import over, smoothstep

#: Side twigs stick out past the letters; the shadow falls below.
REACH = (0.16, 0.14, 0.16, 0.17)

SETTINGS = {
	'build':  ('solid', None, None, "'solid': barked branches filling each stroke; 'twigs': loose sticks with gaps between them"),
	'bundle': (3, 1, 6, 'sticks laid along each stroke'),
	'thick':  (0.8, 0.3, 1.0, 'stick width as a share of the stroke'),
	'bend':   (0.25, 0.0, 1.0, 'how far each stick bows off the ridge'),
	'bark':   (0.7, 0.0, 1.5, 'strength of the bark grain and furrows'),
	'knots':  (0.5, 0.0, 1.0, 'how many knots sit in the sticks'),
	'twigs':  (0.4, 0.0, 1.0, 'how many short side twigs branch off the outer edge'),
	'buds':   (0.0, 0.0, 1.0, 'small green buds on the twig tips'),
	'tint':   (0.25, 0.0, 1.0, "how much the label's colour shows through the wood"),
	'warm':   (0.5, 0.0, 1.0, 'from grey driftwood (0) to warm brown (1)'),
	'cut':    (0.6, 0.0, 1.0, 'how visible the pale cut ends are'),
}

_GREY = ('#26221d', '#6c6356', '#b0a390')
_WARM = ('#2a180b', '#7c5030', '#c6945b')
_BUD = '#84b544'


def _linear(colour) -> np.ndarray:
	if isinstance(colour, str):
		colour = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
	c = np.asarray(colour, np.float32)
	return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def _srgb(c: np.ndarray) -> np.ndarray:
	c = np.clip(c, 0, 1)
	return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def _sample(field: np.ndarray, x: float, y: float) -> float:
	"""Bilinear value of `field` at (x, y); 0 outside."""
	h, w = field.shape[:2]
	if x < 0 or y < 0 or x > w - 1.001 or y > h - 1.001:
		return 0.0
	ix, iy = int(x), int(y)
	fx, fy = x - ix, y - iy
	a, b = field[iy, ix], field[iy, ix + 1]
	c, d = field[iy + 1, ix], field[iy + 1, ix + 1]
	return float((a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy)


# -- the skeleton --------------------------------------------------------------------------------------------------------------------------

def _thin(mask: np.ndarray) -> np.ndarray:
	"""Zhang-Suen thinning of a boolean mask down to a one-pixel skeleton."""
	img = mask.astype(np.uint8)
	ys, xs = np.nonzero(img)
	if not len(ys):
		return np.zeros(mask.shape, bool)
	ya, yb = max(int(ys.min()) - 2, 0), min(int(ys.max()) + 3, mask.shape[0])
	xa, xb = max(int(xs.min()) - 2, 0), min(int(xs.max()) + 3, mask.shape[1])
	work = np.pad(img[ya:yb, xa:xb], 1)
	for _ in range(400):
		changed = False
		for step in (0, 1):
			p2, p3, p4 = work[:-2, 1:-1], work[:-2, 2:], work[1:-1, 2:]
			p5, p6, p7 = work[2:, 2:], work[2:, 1:-1], work[2:, :-2]
			p8, p9 = work[1:-1, :-2], work[:-2, :-2]
			around = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
			flips = np.zeros(around.shape, np.uint8)
			ring = (p2, p3, p4, p5, p6, p7, p8, p9, p2)
			for a, b in zip(ring[:-1], ring[1:]):
				flips += (a == 0) & (b == 1)
			if step == 0:
				keep = (p2 * p4 * p6 == 0) & (p4 * p6 * p8 == 0)
			else:
				keep = (p2 * p4 * p8 == 0) & (p2 * p6 * p8 == 0)
			inner = work[1:-1, 1:-1]
			remove = (inner == 1) & (around >= 2) & (around <= 6) & (flips == 1) & keep
			if remove.any():
				inner[remove] = 0
				changed = True
		if not changed:
			break
	out = np.zeros(mask.shape, bool)
	out[ya:yb, xa:xb] = work[1:-1, 1:-1] > 0
	return out


def _walk(cset, seed, near):
	order, seen = [seed], {seed}
	while True:
		options = [q for q in near(order[-1]) if q not in seen]
		if not options:
			return order
		order.append(options[0])
		seen.add(options[0])


def _branches(sk: np.ndarray):
	"""The skeleton's branches: pixel lists (row, col) in order, closed loops flagged, and whether each end meets a junction."""
	ys, xs = np.nonzero(sk)
	pixels = set(zip(ys.tolist(), xs.tolist()))
	if not pixels:
		return []
	offs = [(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]

	def linked(p, q):
		"""q is a neighbour of p, but a diagonal shortcut past a pixel that is there already is not a link: a staircase is one path."""
		if q not in pixels:
			return False
		dy, dx = q[0] - p[0], q[1] - p[1]
		if dy and dx and ((p[0] + dy, p[1]) in pixels or (p[0], p[1] + dx) in pixels):
			return False
		return True

	def near(p):
		return [q for q in ((p[0] + dy, p[1] + dx) for dy, dx in offs) if linked(p, q)]

	deg = {p: len(near(p)) for p in pixels}
	left = set(pixels)
	branches = []
	while left:
		start = left.pop()
		comp = {start}
		stack = [start]
		while stack:
			p = stack.pop()
			for q in near(p):
				if q not in comp:
					comp.add(q)
					stack.append(q)
		left -= comp
		nodes = {p for p in comp if deg[p] != 2}
		if not nodes:
			branches.append({'pixels': _walk(comp, start, lambda p: [q for q in near(p) if q in comp]), 'closed': True, 'junctions': (False, False)})
			continue
		chain_px = comp - nodes
		seen = set()
		chains = []
		for p in chain_px:
			if p in seen:
				continue
			part = {p}
			stack = [p]
			while stack:
				u = stack.pop()
				for q in near(u):
					if q in chain_px and q not in part:
						part.add(q)
						stack.append(q)
			seen |= part
			chains.append(part)
		for part in chains:
			ends = [p for p in part if len([q for q in near(p) if q in part]) <= 1]
			order = _walk(part, min(ends or list(part)), lambda p: [q for q in near(p) if q in part])
			head = [q for q in near(order[0]) if q in nodes and deg[q] >= 3]
			tail = [q for q in near(order[-1]) if q in nodes and deg[q] >= 3]
			if head:
				order = [min(head)] + order
			if tail:
				order = order + [min(tail)]
			branches.append({'pixels': order, 'closed': False, 'junctions': (bool(head), bool(tail))})
		if not chains:
			order = _walk(comp, min(nodes), lambda p: [q for q in near(p) if q in comp])
			branches.append({'pixels': order, 'closed': False, 'junctions': (False, False)})
	return branches


def _resample(pts: np.ndarray, step: float) -> np.ndarray:
	"""An (N, 2) polyline resampled at uniform arc-length spacing `step`."""
	d = np.hypot(*np.diff(pts, axis=0).T)
	s = np.concatenate(([0.0], np.cumsum(d)))
	if s[-1] < 1e-6:
		return pts[:1].copy()
	n = max(int(np.ceil(s[-1] / step)) + 1, 2)
	t = np.linspace(0, s[-1], n)
	return np.stack((np.interp(t, s, pts[:, 0]), np.interp(t, s, pts[:, 1])), -1).astype(np.float32)


def _extend(point, direction, limit, inside, S, step):
	"""Points walked from `point` along a unit `direction` while still inside the letters, at most `limit` samples; far to near."""
	walked = []
	d = step
	while d <= limit:
		x, y = point[0] + direction[0] * d, point[1] + direction[1] * d
		if _sample(inside, x, y) < 0.13 * S:
			break
		walked.append((x, y))
		d += step
	return np.array(walked[::-1], np.float32) if walked else None


# -- the surface ---------------------------------------------------------------------------------------------------------------------------

def _waves(rng, R: float, across: float, count: int, octaves: int = 1, stretch: float = 8.0, rise: float = 0.6):
	"""Random plane waves, mostly varying across the grain and stretched along it; `across` is the across wavelength in sticks' radii."""
	f0 = 1.0 / (across * R)
	fes, fss, phs, amps = [], [], [], []
	for o in range(octaves):
		for _ in range(count):
			f = f0 * (2.1 ** o) * rng.uniform(0.65, 1.35)
			fes.append(f)
			fss.append(f / stretch * rng.uniform(rise, 1.5))
			phs.append(rng.uniform(0, 2 * np.pi))
			amps.append((0.55 ** o) * rng.uniform(0.65, 1.0))
	fes, fss, phs, amps = (np.asarray(v, np.float32) for v in (fes, fss, phs, amps))
	return fes, fss, phs, amps / np.sqrt((amps * amps).sum() / 2 + 1e-6)


def _eval(waves, across: np.ndarray, along: np.ndarray) -> np.ndarray:
	fes, fss, phs, amps = waves
	total = np.zeros_like(across)
	for f_e, f_s, ph, a in zip(fes, fss, phs, amps):
		total += a * np.sin(2 * np.pi * (f_e * across + f_s * along) + ph)
	return total


def _ramp(t: np.ndarray, dark: np.ndarray, mid: np.ndarray, light: np.ndarray) -> np.ndarray:
	t = np.clip(t, 0, 1)
	low = t < 0.5
	out = np.empty(t.shape + (3,), np.float32)
	out[low] = dark + (mid - dark) * (t[low] * 2)[:, None]
	out[~low] = mid + (light - mid) * ((t[~low] - 0.5) * 2)[:, None]
	return out


def _raster(P, radii, shape):
	"""Capsules along the polyline `P` (N, 2), `radii` at its stations, over their bounding box only: `(x0, y0, x1, y1, cover, u, e, s, sx, sy)`.

	`cover` is positive inside a capsule (samples); `u` the signed position across the stick (-1..1), `e` and `s` the lateral and
	along-stick samples in its local frame, `(sx, sy)` the unit side vector at the pixel's nearest segment."""
	reach = float(radii.max()) + 2.0
	x0 = int(max(np.floor(P[:, 0].min() - reach), 0))
	x1 = int(min(np.ceil(P[:, 0].max() + reach), shape[1]))
	y0 = int(max(np.floor(P[:, 1].min() - reach), 0))
	y1 = int(min(np.ceil(P[:, 1].max() + reach), shape[0]))
	if x1 - x0 < 1 or y1 - y0 < 1:
		return None
	hb, wb = y1 - y0, x1 - x0
	cover = np.full((hb, wb), -1e9, np.float32)
	u = np.zeros((hb, wb), np.float32)
	e = np.zeros((hb, wb), np.float32)
	s = np.zeros((hb, wb), np.float32)
	sx = np.zeros((hb, wb), np.float32)
	sy = np.zeros((hb, wb), np.float32)
	seg = P[1:] - P[:-1]
	seg_len = np.hypot(seg[:, 0], seg[:, 1])
	s0 = np.concatenate(([0.0], np.cumsum(seg_len)))
	for i in range(len(seg)):
		dx, dy = float(seg[i, 0]), float(seg[i, 1])
		ln = max(float(seg_len[i]), 1e-6)
		ax, ay = float(P[i, 0]) - x0, float(P[i, 1]) - y0
		ra, rb = float(radii[i]), float(radii[i + 1])
		rm = max(ra, rb) + 2.0
		ix0 = int(max(np.floor(min(ax, ax + dx) - rm), 0))
		ix1 = int(min(np.ceil(max(ax, ax + dx) + rm) + 1, wb))
		iy0 = int(max(np.floor(min(ay, ay + dy) - rm), 0))
		iy1 = int(min(np.ceil(max(ay, ay + dy) + rm) + 1, hb))
		if ix0 >= ix1 or iy0 >= iy1:
			continue
		px = np.arange(ix0, ix1, dtype=np.float32)[None, :] + (0.5 - ax)
		py = np.arange(iy0, iy1, dtype=np.float32)[:, None] + (0.5 - ay)
		t = np.clip((px * dx + py * dy) / (ln * ln), 0, 1)
		ex = px - t * dx
		ey = py - t * dy
		dist = np.sqrt(ex * ex + ey * ey)
		r = ra + (rb - ra) * t
		sub = cover[iy0:iy1, ix0:ix1]
		cov = r - dist
		better = cov > sub
		if not better.any():
			continue
		sub[better] = cov[better]
		nx_, ny_ = -dy / ln, dx / ln
		lat = ex * nx_ + ey * ny_
		u[iy0:iy1, ix0:ix1][better] = (lat / r)[better]
		e[iy0:iy1, ix0:ix1][better] = lat[better]
		s[iy0:iy1, ix0:ix1][better] = (s0[i] + t * ln)[better]
		sx[iy0:iy1, ix0:ix1][better] = nx_
		sy[iy0:iy1, ix0:ix1][better] = ny_
	return x0, y0, x1, y1, cover, u, e, s, sx, sy


def _paint_stick(picture, spec, outline, params):
	"""Composite one stick over `picture` (linear, premultiplied), with the grain, knots, cut ends and its contact shadow."""
	shape = picture.shape[:2]
	res = _raster(spec['P'], spec['radii'], shape)
	if res is None:
		return
	x0, y0, x1, y1, cover, u, e, s, sx, sy = res
	hb, wb = y1 - y0, x1 - x0
	cov = np.clip(cover + 0.5, 0, 1).astype(np.float32)
	alpha = cov if outline is None else cov * outline[y0:y1, x0:x1]
	if float(alpha.max()) <= 1e-4:
		return
	prev = picture[y0:y1, x0:x1]
	R = spec['R']
	shx, shy = params['shadow_dir'] * (0.58 * R)
	sh = nd.shift(alpha, (shy, shx), order=1, mode='constant', cval=0.0)
	sh = nd.gaussian_filter(sh, max(0.36 * R, 0.8))
	if float(sh.max()) > 1e-3:
		prev[..., :3] *= (1.0 - 0.27 * (1.0 - 0.6 * params['soft']) * np.clip(sh, 0, 1))[..., None]
	sel = np.flatnonzero(cover.ravel() > -1.0)
	uc = np.clip(u.ravel()[sel], -1.0, 1.0)
	ec = e.ravel()[sel]
	sc = s.ravel()[sel]
	sxc = sx.ravel()[sel]
	syc = sy.ravel()[sel]
	# the grain bends round each knot, and a dark pair of rings marks it
	ew = ec
	ring = np.zeros_like(ec)
	for s0k, e0k, ra, rb, strength in spec['knots']:
		uu = (ec - e0k) / ra
		vv = (sc - s0k) / rb
		q = np.sqrt(uu * uu + vv * vv)
		blend = smoothstep(2.2, 1.0, q)
		ew = ew + blend * ((e0k + ra * q) - ec)
		ring += strength * (np.exp(-((q - 1.0) / 0.17) ** 2) + 0.55 * np.exp(-((q - 1.7) / 0.15) ** 2))
	bark = params['bark'] * (1.0 - 0.55 * params['soft'])
	n1 = _eval(spec['grain'], ew, sc)
	fur = _eval(spec['furrow'], ew, sc)
	ridge = np.exp(-(fur / 0.62) ** 2)
	t = 0.47 + spec['tone'] + 0.10 * (spec['rank'] - 0.5) + bark * 0.29 * n1 - 0.11 * np.clip(ring, 0, 2)
	albedo = _ramp(t, *params['palette']) * params['tintf']
	albedo *= (1.0 - 0.38 * bark * ridge)[:, None]
	albedo *= (0.86 + 0.16 * spec['rank']) * spec['value'] * (1.0 + 0.16 * params['soft'])
	# a stick is a cylinder across its width
	nz = np.sqrt(np.clip(1 - uc * uc, 0, 1))
	nx, ny = sxc * uc, syc * uc
	toward, key, sky = params['toward'], params['key'], params['sky']
	night, overcast = params['night'], params['overcast']
	ndl = nx * toward[0] + ny * toward[1] + nz * toward[2]
	diffuse = np.clip((ndl + 0.35) / 1.35, 0, 1) ** 1.25
	fill = (0.42 + 0.28 * overcast) * (0.72 + 0.36 * np.clip(-ny * 0.65 + nz * 0.55, 0, 1)) + 0.07 * night
	bounce = (0.26 + 0.12 * overcast) * (0.55 + 0.45 * nz)
	colour = albedo * (key * (params['strength'] * diffuse)[:, None] + sky * fill[:, None] + bounce[:, None])
	rim = (1 - nz) ** 2
	colour += (key * 0.14 + sky * 0.10) * (rim * (0.35 + 0.65 * params['level'] * (1 - 0.45 * overcast)))[:, None]
	# pale cut ends with growth rings
	cut = params['cut'] * (1.0 - 0.35 * params['soft'])
	if cut > 0 and any(spec['free']):
		wx = (sel % wb) + x0 + 0.5
		wy = (sel // wb) + y0 + 0.5
		ends = (spec['P'][0], float(spec['radii'][0]), 0.0), (spec['P'][-1], float(spec['radii'][-1]), 1.3)
		for (end, r_end, phase), free in zip(ends, spec['free']):
			if not free or r_end < 0.85:
				continue
			dd = np.hypot(wx - end[0], wy - end[1])
			m = np.clip(smoothstep(r_end + 0.7, max(r_end - 0.7, 0.2), dd) * min(1.0, cut * 1.7), 0, 1)
			qn = dd / r_end
			rings = np.cos(qn * 2 * np.pi * 2.4 + phase)
			eg = params['palette'][2][None, :] * ((0.74 + 0.28 * rings) * (0.92 + 0.08 * (1 - qn)))[:, None]
			eg *= (1 - 0.32 * smoothstep(0.80, 1.0, qn))[:, None]
			end_col = eg * (key * (0.86 * params['strength'] * 0.52) + sky * 0.42)
			colour = colour * (1 - m[:, None]) + end_col * m[:, None]
	if night > 0:
		grey = colour @ np.array((0.25, 0.65, 0.1), np.float32)
		cool = grey[:, None] * np.array((0.48, 1.20, 0.82), np.float32)
		colour = colour + (cool - colour) * (0.22 * night)
		colour *= 1 + 0.12 * night
	a = alpha.ravel()[sel]
	layer = np.zeros((hb, wb, 4), np.float32)
	flat = layer.reshape(hb * wb, 4)
	flat[sel, :3] = colour * a[:, None]
	flat[sel, 3] = a
	picture[y0:y1, x0:x1] = layer + prev * (1 - layer[..., 3:])


def _bud(picture, x, y, r, params):
	"""A small green sphere, lit like the sticks."""
	shape = picture.shape[:2]
	x0, x1 = max(int(x - r - 2), 0), min(int(x + r + 3), shape[1])
	y0, y1 = max(int(y - r - 2), 0), min(int(y + r + 3), shape[0])
	if x0 >= x1 or y0 >= y1 or r < 0.4:
		return
	xx = np.arange(x0, x1, dtype=np.float32)[None, :] + (0.5 - x)
	yy = np.arange(y0, y1, dtype=np.float32)[:, None] + (0.5 - y)
	rr = np.sqrt(xx * xx + yy * yy)
	cov = np.clip((r - rr) + 0.5, 0, 1)
	nz = np.sqrt(np.clip(1 - (rr / r) ** 2, 0, 1))
	nx, ny = xx / r, yy / r
	toward, key, sky = params['toward'], params['key'], params['sky']
	night, overcast = params['night'], params['overcast']
	ndl = nx * toward[0] + ny * toward[1] + nz * toward[2]
	diffuse = np.clip((ndl + 0.3) / 1.3, 0, 1) ** 1.3
	fill = (0.40 + 0.30 * overcast) * (0.70 + 0.35 * np.clip(-ny * 0.6 + nz * 0.5, 0, 1)) + 0.08 * night
	col = _linear(_BUD) * (key * (params['strength'] * diffuse)[..., None] + sky * fill[..., None])
	col += (key * 0.25 + sky * 0.3) * (np.clip(ndl, 0, 1) ** 8 * 0.5)[..., None]
	if night > 0:
		grey = col @ np.array((0.25, 0.65, 0.1), np.float32)
		col = col + (grey[..., None] * np.array((0.48, 1.20, 0.82), np.float32) - col) * 0.22 * night
		col *= 1 + 0.12 * night
	prev = picture[y0:y1, x0:x1]
	picture[y0:y1, x0:x1] = np.concatenate((col * cov[..., None], cov[..., None]), -1) + prev * (1 - cov[..., None])


def render(canvas, build='solid', bundle=3, thick=0.8, bend=0.25, bark=0.7, knots=0.5, twigs=0.4, buds=0.0, tint=0.25, warm=0.5, cut=0.6):
	light = canvas.light
	k = max(1, min(4, int(np.ceil(160 / canvas.px))))
	px = float(canvas.px) * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	d = canvas.distance if k == 1 else nd.zoom(canvas.distance, k, order=1, grid_mode=True, mode='nearest').astype(np.float32)
	inside = (-d * px).astype(np.float32)
	S = max(float(canvas.stroke) * px, 1.5)
	twigs_style = str(build).strip().lower() == 'twigs'
	small = 1.0 - smoothstep(45, 170, canvas.px)
	tiny = 1.0 - smoothstep(40, 85, canvas.px)
	detail = 1.0 + 1.2 * small
	n = int(np.clip(round(bundle), 1, 6))
	if twigs_style:
		n = max(2, n)
		R = min(0.95 * S, thick * 1.30 * S / n * 0.55)
	else:
		R = min(0.95 * S, thick * 1.30 * S / n)
	R = max(R, 0.8)

	# light and colour
	toward = np.array(light.toward, np.float32)
	toward = toward / (np.linalg.norm(toward) + 1e-9)
	toward = tuple(float(v) for v in toward)
	key_l = np.array(light.key, np.float32)
	sky = np.array(light.ambient, np.float32)
	night = 1.0 - float(light.level)
	overcast = float(light.overcast)
	flat = float(np.hypot(toward[0], toward[1]))
	shadow_dir = np.array((-toward[0] / flat, -toward[1] / flat), np.float32) if flat > 0.05 else np.array((0.0, 1.0), np.float32)
	grey = tuple(_linear(c) for c in _GREY)
	warmc = tuple(_linear(c) for c in _WARM)
	warmth = float(np.clip(warm, 0, 1))
	palette = tuple(g + (w - g) * warmth for g, w in zip(grey, warmc))
	ink = _linear(canvas.ink)
	if ink.max() < 0.02:
		ink = np.zeros(3, np.float32)
	tintf = ((1.0 - tint) + tint * ink / max(float(ink.max()), 0.15)).astype(np.float32)
	params = dict(toward=toward, key=key_l, sky=sky, night=night, overcast=overcast,
		strength=1.8 * (1 - 0.55 * overcast) * (1 - 0.30 * night), level=float(light.level), palette=palette, tintf=tintf,
		bark=float(np.clip(bark, 0, 1.5)), cut=float(np.clip(cut, 0, 1)), shadow_dir=shadow_dir, soft=float(tiny))

	# --- the pile under the sticks: dark barked wood filling the crevices and the corners the bundle leaves, so no hole shows the card ---
	mat_cov = smoothstep(0.72 * S, 0.92 * S, inside) if twigs_style else smoothstep(0.08 * S, 0.26 * S, inside)
	soft_inside = nd.gaussian_filter(inside, max(0.12 * S, 1.0))
	gy, gx = np.gradient(soft_inside)
	gn = np.hypot(gx, gy) + 1e-9
	tx_, ty_ = (-gy / gn).astype(np.float32), (gx / gn).astype(np.float32)
	mat = np.zeros((height, width, 4), np.float32)
	sel = np.flatnonzero(mat_cov > 1e-4)
	if len(sel):
		yy_ = (sel // width).astype(np.float32) + 0.5
		xx_ = (sel % width).astype(np.float32) + 0.5
		along = xx_ * tx_.ravel()[sel] + yy_ * ty_.ravel()[sel]
		across = -xx_ * ty_.ravel()[sel] + yy_ * tx_.ravel()[sel]
		waves = _waves(canvas.rng(20), R, 0.52 * detail, 4, octaves=2), _waves(canvas.rng(21), R, 0.95 * detail, 3, octaves=1, stretch=10.0, rise=0.25)
		n1 = _eval(waves[0], across, along)
		ridge = np.exp(-(_eval(waves[1], across, along) / 0.62) ** 2)
		mat_rgb = _ramp(0.40 + 0.26 * n1, *palette) * (1.0 - 0.34 * params['bark'] * ridge)[:, None]
		mat_rgb *= key_l * 0.40 + sky * 0.52
		mat_flat = mat.reshape(height * width, 4)
		a = mat_cov.ravel()[sel]
		mat_flat[sel, :3] = mat_rgb * a[:, None]
		mat_flat[sel, 3] = a
	picture = mat
	outline = smoothstep(0.02 * S, 0.09 * S, inside)

	# --- skeleton and its branches ---------------------------------------------------------------------------------------------------
	scale = min(1.0, 190.0 / canvas.px)
	reduced = nd.zoom(canvas.mask, scale, order=1, grid_mode=True, mode='nearest').astype(np.float32) if scale < 0.999 else canvas.mask
	factor = k / scale
	branches = _branches(_thin(reduced > 0.5))
	S_sk = S / factor
	prepared = []
	for br in branches:
		pix = np.asarray(br['pixels'], np.float32)
		length = float(np.hypot(*np.diff(pix, axis=0).T).sum()) if len(pix) > 1 else 0.0
		if not br['closed'] and br['junctions'][0] != br['junctions'][1] and length < 0.75 * S_sk:
			continue   # a spur at a rounded corner, not a stroke
		pts = pix[:, ::-1] + 0.5
		if len(pts) == 1:
			prepared.append({'pts': (pts * factor).astype(np.float32), 'closed': False, 'junctions': (False, False), 'dot': True})
			continue
		res = _resample((pts * factor).astype(np.float32), 1.0)
		sigma = max(0.10 * S, 0.6 * factor, 1.0)
		if br['closed']:
			res = np.stack((gaussian_filter1d(res[:, 0], sigma, mode='wrap'), gaussian_filter1d(res[:, 1], sigma, mode='wrap')), -1).astype(np.float32)
			if float(np.hypot(*(res[0] - res[-1]))) > 1.5:
				res = np.vstack((res, res[:1]))
		else:
			res = np.stack((gaussian_filter1d(res[:, 0], sigma, mode='nearest'), gaussian_filter1d(res[:, 1], sigma, mode='nearest')), -1).astype(np.float32)
		prepared.append({'pts': res, 'closed': br['closed'], 'junctions': br['junctions'], 'dot': False})

	# --- the sticks ------------------------------------------------------------------------------------------------------------------
	rng = canvas.rng(13)
	order_rng = canvas.rng(14)
	span = max(S * 0.90 - R, 0.0)
	if n > 1:
		offsets = np.clip(np.linspace(-1.0, 1.0, n) + rng.uniform(-0.42, 0.42, n) * (2.0 / (n - 1)), -1, 1) * span
	else:
		offsets = np.zeros(1)
	sticks = []
	for br in prepared:
		spine = br['pts']
		closed = br['closed']
		for i in range(n):
			off = float(offsets[i])
			core = spine
			if br['dot']:
				ang = (i + 0.5) * np.pi / n + rng.uniform(-0.4, 0.4)
				dv = np.array((np.cos(ang), np.sin(ang)), np.float32)
				core = np.stack((spine[0], spine[0] + dv * 1.5))
			if closed:
				free = (False, False)
			else:
				t0 = core[1] - core[0]
				t1 = core[-1] - core[-2]
				t0 = t0 / (float(np.hypot(*t0)) + 1e-9)
				t1 = t1 / (float(np.hypot(*t1)) + 1e-9)
				step = max(0.14 * S, 1.0)
				lim0 = rng.uniform(0.25, 0.75) * S if br['junctions'][0] else rng.uniform(0.45, 0.98) * S
				lim1 = rng.uniform(0.25, 0.75) * S if br['junctions'][1] else rng.uniform(0.45, 0.98) * S
				e0 = _extend(core[0], -t0, lim0, inside, S, step)
				e1 = _extend(core[-1], t1, lim1, inside, S, step)
				if e0 is not None:
					core = np.vstack((e0, core))
				if e1 is not None:
					core = np.vstack((core, e1))
				free = (not br['junctions'][0], not br['junctions'][1])
			dd = np.diff(core, axis=0)
			seg = np.hypot(dd[:, 0], dd[:, 1])
			arc = np.concatenate(([0.0], np.cumsum(seg)))
			L = float(arc[-1]) if len(arc) > 1 else 0.0
			if L < 1.0:
				continue
			tt = arc / L
			tx = np.gradient(core[:, 0])
			ty = np.gradient(core[:, 1])
			tn = np.hypot(tx, ty) + 1e-9
			nx_, ny_ = -ty / tn, tx / tn
			f1, f2 = rng.uniform(0.25, 0.60), rng.uniform(1.4, 2.2)
			p1, p2 = rng.uniform(0, 2 * np.pi), rng.uniform(0, 2 * np.pi)
			amp = bend * (0.70 if twigs_style else 0.32) * S
			prof = np.sin(np.clip(tt, 0, 1) * np.pi) ** 0.75
			bow = amp * prof * (0.70 * np.sin(np.pi * (1.0 + f1) * tt + p1) + 0.30 * np.sin(np.pi * (1.2 + f2) * tt + p2))
			lat = off + bow
			P = np.stack((core[:, 0] + nx_ * lat, core[:, 1] + ny_ * lat), -1).astype(np.float32)
			spacing = max(0.9 * R, 2.0, L / 90.0)
			M = max(2, int(np.ceil(L / spacing)) + 1)
			ki = np.unique(np.round(np.linspace(0, len(P) - 1, M)).astype(int))
			radii = np.maximum(R * rng.uniform(0.84, 1.16) * (0.6 + 0.4 * np.sin(np.clip(tt[ki], 0, 1) * np.pi) ** 0.55), 0.5).astype(np.float32)
			if len(radii) > 3:
				radii *= (1.0 + 0.06 * np.clip(gaussian_filter1d(rng.standard_normal(len(radii)), 1.0), -2, 2)).astype(np.float32)
			knot_list = []
			kn = float(np.clip(knots, 0, 1)) * (1.0 - 0.9 * tiny)
			if kn > 0.08 and R > 1.0 and L > 3.5 * R:
				count = 1 if rng.random() < min(1.0, 0.15 + 0.5 * kn) else 0
				if L > 12 * R and rng.random() < 0.25 * kn:
					count += 1
				for _ in range(count):
					ra = R * rng.uniform(0.45, 0.70)
					knot_list.append((rng.uniform(0.22, 0.78) * L, rng.uniform(-0.30, 0.30) * R, ra, ra * rng.uniform(1.25, 1.75), kn * rng.uniform(0.7, 1.0)))
			sticks.append(dict(P=P[ki], radii=radii, R=R, length=L, knots=knot_list,
				grain=_waves(rng, R, 0.52 * detail, 4, octaves=2), furrow=_waves(rng, R, 0.95 * detail, 3, octaves=1, stretch=10.0, rise=0.25),
				tone=rng.normal(0.0, 0.07), value=float(np.exp(rng.normal(0.0, 0.09))), depth=float(order_rng.random()),
				free=free))
	sticks.sort(key=lambda spec: spec['depth'])
	for rank, spec in enumerate(sticks):
		spec['rank'] = rank / max(len(sticks) - 1, 1)

	# --- side twigs ------------------------------------------------------------------------------------------------------------------
	twig_specs = []
	twig_rng = canvas.rng(16)
	if twigs > 0 and sticks:
		ox, oy = (-gx / gn).astype(np.float32), (-gy / gn).astype(np.float32)
		labels = None
		if inside.shape[0] * inside.shape[1] > 0:
			regions, _ = nd.label(d > 0)
			edge = np.unique(np.concatenate((regions[0], regions[-1], regions[:, 0], regions[:, -1])))
			labels = np.where(np.isin(regions, edge[edge > 0]), 1, 0).astype(np.uint8)
		limit = min(1.10 * S, 0.075 * px)
		for sp in sticks:
			P = sp['P']
			if len(P) < 2:
				continue
			seg = np.diff(P, axis=0)
			mid = len(seg) // 2
			dx, dy = float(seg[mid, 0]), float(seg[mid, 1])
			ln = max(float(np.hypot(dx, dy)), 1e-6)
			side = (-dy / ln, dx / ln)
			out_mid = (_sample(ox, P[mid, 0], P[mid, 1]), _sample(oy, P[mid, 0], P[mid, 1]))
			if side[0] * out_mid[0] + side[1] * out_mid[1] < 0.25:
				continue
			lam = twigs * (1.0 - 0.5 * tiny) * sp['length'] / (2.8 * S)
			count = int(lam) + (1 if twig_rng.random() < lam - int(lam) else 0)
			for _ in range(min(count, 2 if tiny > 0.5 else 3)):
				at = twig_rng.uniform(0.12, 0.86) * (len(P) - 1)
				i = min(int(at), len(P) - 2)
				f = at - i
				base = P[i] * (1 - f) + P[i + 1] * f
				rad = float(sp['radii'][i]) * (1 - f) + float(sp['radii'][i + 1]) * f
				dx, dy = float(seg[i, 0]), float(seg[i, 1])
				ln = max(float(np.hypot(dx, dy)), 1e-6)
				tx, ty = dx / ln, dy / ln
				sx_, sy_ = -ty, tx
				out_x, out_y = _sample(ox, base[0], base[1]), _sample(oy, base[0], base[1])
				sign = 1.0 if sx_ * out_x + sy_ * out_y >= 0 else -1.0
				oxs, oys = sx_ * sign, sy_ * sign
				start = base + np.array((oxs, oys), np.float32) * rad * 0.75
				reach = 0.0
				while reach < 1.2 * S and _sample(inside, float(start[0]), float(start[1])) > 0.24 * S:
					start = start + np.array((oxs, oys), np.float32) * max(0.06 * S, 1.0)
					reach += max(0.06 * S, 1.0)
				a = np.radians(twig_rng.uniform(30.0, 50.0))
				cands = np.array(((tx * np.cos(a) - ty * np.sin(a), ty * np.cos(a) + tx * np.sin(a)),
					(tx * np.cos(a) + ty * np.sin(a), ty * np.cos(a) - tx * np.sin(a))), np.float32)
				dir_ = cands[int(np.argmax(cands @ np.array((out_x, out_y), np.float32)))]
				dir_ = dir_ / (float(np.hypot(*dir_)) + 1e-9)
				length = limit * twig_rng.uniform(0.45, 1.0)
				tip = start + dir_ * length
				if _sample(inside, float(tip[0]), float(tip[1])) > 0.2 * S:
					continue
				if labels is not None:
					far = start + dir_ * (length + 0.6 * R)
					fx_, fy_ = int(np.clip(far[0], 0, width - 1)), int(np.clip(far[1], 0, height - 1))
					if not labels[fy_, fx_]:
						continue
				r_t = max(0.46 * R, 0.8)
				curve = twig_rng.normal(0, 0.10) * length
				midp = start + dir_ * (length * 0.55) + np.array((-dir_[1], dir_[0]), np.float32) * curve
				Pd = np.array((start, midp, tip), np.float32)
				radii = np.array((r_t, r_t * 0.90, max(r_t * 0.60, 0.6)), np.float32)
				twig_specs.append(dict(P=Pd, radii=radii, R=r_t, length=length, knots=[],
					grain=_waves(twig_rng, r_t, 0.8 * detail, 3, octaves=1), furrow=_waves(twig_rng, r_t, 1.1 * detail, 2, octaves=1, stretch=9.0, rise=0.25),
					tone=twig_rng.normal(0.02, 0.06), value=float(np.exp(twig_rng.normal(0.02, 0.08))), depth=float(twig_rng.random()),
					free=(False, True), tip=tip, dir=dir_))
		twig_specs.sort(key=lambda spec: spec['depth'])
		for rank, spec in enumerate(twig_specs):
			spec['rank'] = 0.55 + 0.45 * rank / max(len(twig_specs) - 1, 1)

	# --- paint: sticks, then the twigs over them -------------------------------------------------------------------------------------
	for spec in sticks:
		_paint_stick(picture, spec, outline, params)
	for spec in twig_specs:
		_paint_stick(picture, spec, None, params)

	# --- buds ------------------------------------------------------------------------------------------------------------------------
	if buds > 0:
		bud_rng = canvas.rng(17)
		for spec in twig_specs:
			if bud_rng.random() < min(0.95, 0.9 * buds):
				r_b = max(0.70 * spec['R'] * 1.2, 1.4)
				_bud(picture, float(spec['tip'][0]), float(spec['tip'][1]), r_b, params)
		for spec in sticks:
			if not any(spec['free']) or bud_rng.random() < 1 - min(1.0, 0.35 * buds):
				continue
			end = spec['P'][-1] if spec['free'][1] else spec['P'][0]
			r_b = max(0.42 * spec['R'], 1.3)
			_bud(picture, float(end[0]), float(end[1]), r_b, params)

	# --- average down and cast the shadow on the card -------------------------------------------------------------------------------
	out = picture.reshape(canvas.shape[0], k, canvas.shape[1], k, 4).mean((1, 3))
	px0 = float(canvas.px)
	cover = out[..., 3]
	cast = nd.gaussian_filter(nd.shift(cover, (0.030 * px0, shadow_dir[0] * 0.014 * px0), order=1), 0.017 * px0) * 0.30
	touch = nd.gaussian_filter(nd.shift(cover, (0.006 * px0, 0), order=1), 0.006 * px0) * 0.15
	shadow = np.zeros_like(out)
	shadow[..., 3] = 1 - (1 - cast) * (1 - touch)
	out = over(out, shadow)
	a = out[..., 3:]
	rgb = out[..., :3] / np.maximum(a, 1e-5)
	rgb = np.where(rgb > 0.6, 0.6 + 0.4 * np.tanh((rgb - 0.6) / 0.4), rgb)
	return np.concatenate((_srgb(rgb) * a, a), -1).astype(np.float32)


def render_gpu(canvas, build='solid', bundle=3, thick=0.8, bend=0.25, bark=0.7, knots=0.5, twigs=0.4, buds=0.0, tint=0.25, warm=0.5, cut=0.6) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`woodgpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import woodgpu
	return woodgpu.render_gpu(canvas, build=build, bundle=bundle, thick=thick, bend=bend, bark=bark, knots=knots, twigs=twigs, buds=buds, tint=tint, warm=warm, cut=cut)
