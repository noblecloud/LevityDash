"""Numbers built from branches: every stroke of the letters is a round log with real bark, sawn off at its ends.

1. The letters are thinned to their medial axis; its branches are the strokes. A stroke is split where it turns a corner, so a 7 is two logs, one
   lying over the other, and a ring is one branch bent round until its sawn end lies on its start. A dot is a slice of a log.
2. Every log is a cylinder with a height and a place on it (`s` along, `c` round the bark). It is cut by a slanted plane at a free end, which shows
   the pale wood with its year rings, heart and drying cracks.
3. The bark is worked out in those (s, c) coordinates, so it wraps round the log: `oak` has long plates between deep furrows, `birch` is
   white with dark dashes and scars, `bare` is peeled wood with its grain. Its relief also roughens the silhouette.
4. The heights of all logs make one relief, which gives the shadows of one log on another and the dark between them.

It is worked out at two or more times the size asked for and averaged down.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree

from . import over, smoothstep

#: Side twigs stick out past the letters; the shadow falls below.
REACH = (0.2, 0.2, 0.2, 0.22)

SETTINGS = {
	'build':  ('logs', None, None, "'logs': one round branch for each stroke; 'twigs': a bundle of thin sticks for each stroke"),
	'kind':   ('oak', None, None, "'oak': furrowed bark; 'birch': white bark with dark dashes; 'bare': peeled wood"),
	'bundle': (4, 2, 6, 'sticks laid along each stroke (`build: twigs`)'),
	'thick':  (1.0, 0.5, 1.2, 'how thick the wood is, a share of the stroke'),
	'bend':   (0.3, 0.0, 1.0, 'how crooked it grew'),
	'bark':   (0.7, 0.0, 1.5, 'how deep the bark is'),
	'knots':  (0.5, 0.0, 1.0, 'how many knots and pruned stubs there are'),
	'twigs':  (0.4, 0.0, 1.0, 'how many short side twigs grow out of it'),
	'buds':   (0.0, 0.0, 1.0, 'small green leaves on the twigs'),
	'tint':   (0.0, 0.0, 1.0, "how much the label's colour shows through the wood"),
	'warm':   (0.6, 0.0, 1.0, 'from grey, weathered wood (0) to warm brown (1)'),
	'cut':    (0.6, 0.0, 1.0, 'how far the sawn ends face you'),
}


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


# -- the surface ---------------------------------------------------------------------------------------------------------------------------

def _along(P, reach: float, shape):
	"""Where every sample within `reach` of the dense line `P` is on it: `(x0, y0, wb, hb, pick, s, e, far, side)`, for the flat indices `pick` of the
	box `wb` by `hb` at (x0, y0). `s` is the length along the line, `e` how far off it to the side `side`, `far` the distance to it (past an end too)."""
	x0, y0 = (int(max(np.floor(P[:, i].min() - reach), 0)) for i in (0, 1))
	x1, y1 = (int(min(np.ceil(P[:, i].max() + reach), shape[1 - i])) for i in (0, 1))
	if x1 - x0 < 1 or y1 - y0 < 1:
		return None
	hb, wb = y1 - y0, x1 - x0
	ix, iy = np.floor(P[:, 0]).astype(int) - x0, np.floor(P[:, 1]).astype(int) - y0
	on = (ix >= 0) & (ix < wb) & (iy >= 0) & (iy < hb)
	if not on.any():
		return None
	line = np.zeros((hb, wb), np.int32)
	line[iy[on], ix[on]] = np.flatnonzero(on) + 1
	near, (jy, jx) = nd.distance_transform_edt(line == 0, return_indices=True)
	pick = np.flatnonzero(near.ravel() < reach + 1)
	at = line[jy.ravel()[pick], jx.ravel()[pick]] - 1
	way = np.gradient(P, axis=0)
	way = np.stack([gaussian_filter1d(way[:, i], 2.0, mode='nearest') for i in (0, 1)], -1)
	way /= np.hypot(way[:, 0], way[:, 1])[:, None] + 1e-6
	length = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))))
	dx, dy = pick % wb + x0 + 0.5 - P[at, 0], pick // wb + y0 + 0.5 - P[at, 1]
	t = way[at]
	on_ = dx * t[:, 0] + dy * t[:, 1]
	e = dy * t[:, 0] - dx * t[:, 1]
	s = length[at] + on_
	past = np.maximum(np.maximum(-s, s - length[-1]), 0)
	far = np.hypot(e, past)
	keep = far < reach
	return x0, y0, wb, hb, pick[keep], np.clip(s, 0, length[-1])[keep].astype(np.float32), e[keep].astype(np.float32), far[keep].astype(np.float32), np.stack((-t[:, 1], t[:, 0]), -1)[keep].astype(np.float32)


def _noise_at(rng, s, c, along: float, across: float, octaves: int = 1) -> np.ndarray:
	"""Smooth noise, about -1..1, at the places (s, c), with lumps `along` by `across` samples."""
	total, weight, size = np.zeros(s.shape, np.float32), 0.0, 1.0
	for _ in range(octaves):
		grid = rng.standard_normal((61, 61)).astype(np.float32)
		at = np.stack((s * size / along + rng.uniform(0, 61), c * size / across + rng.uniform(0, 61)))
		total += nd.map_coordinates(grid, at, order=1, mode='grid-wrap') / size
		weight += 1 / size ** 2
		size *= 2.03
	return total * (1.25 / np.sqrt(weight))


def _plates(rng, s, c, along: float, across: float):
	"""Bark plates: long cells `along` by `across` samples. The distance to the crack between two plates (0 on it) and each plate's own number."""
	ws = s + 0.55 * along * _noise_at(rng, s, c, along * 1.3, across * 1.6) * 0.4
	wc = c + across * (0.42 * _noise_at(rng, s, c, along * 0.42, across * 2.2) + 0.12 * _noise_at(rng, s, c, along * 0.12, across * 0.6))
	a, b = ws / along, wc / across
	i0, i1, j0, j1 = int(a.min()) - 2, int(a.max()) + 3, int(b.min()) - 2, int(b.max()) + 3
	ii, jj = np.meshgrid(np.arange(i0, i1), np.arange(j0, j1), indexing='ij')
	jitter = rng.uniform(-0.35, 0.35, (64, 64, 2))   # by place, so that the two halves of a log have the same plates
	seeds = np.stack((ii + 0.5 * (jj % 2) + jitter[ii % 64, jj % 64, 0], jj + jitter[ii % 64, jj % 64, 1]), -1).reshape(-1, 2)
	near, which = cKDTree(seeds).query(np.stack((a, b), -1), k=2)
	apart = 2 * np.linalg.norm(seeds[which[:, 0]] - seeds[which[:, 1]], axis=-1)
	own = rng.random((64, 64))[ii % 64, jj % 64].ravel()
	return ((near[:, 1] ** 2 - near[:, 0] ** 2) / apart).astype(np.float32), own.astype(np.float32)[which[:, 0]]


def _mix(a, b, t):
	return a + (b - a) * np.clip(t, 0, 1)[..., None]


def _bark(kind: str, rng, s, c, R: float, fine: float, look: dict):
	"""The bark at (s, c): its height (0..1), its colour (linear) and how much it shines. `fine` is the smallest thing worth drawing, in samples."""
	warm = look['warm']
	tone = _noise_at(rng, s, c, 2.6 * R, 1.3 * R, 2)
	if kind == 'birch':
		across = max(0.30 * R, 2.5 * fine)
		ripple = _noise_at(rng, s, c, max(0.10 * R, fine), 1.6 * R, 2)
		dash = _noise_at(rng, s, c, max(0.085 * R, 1.3 * fine), across * 1.9) + 0.35 * _noise_at(rng, s, c, 0.9 * R, 0.8 * R)
		dash = smoothstep(1.10, 1.45, dash)
		scar = _noise_at(rng, s, c, 0.55 * R, 0.95 * R, 3)
		rough = smoothstep(1.35, 1.75, scar)
		height = 0.62 + 0.10 * ripple - 0.28 * dash + rough * (0.22 * _noise_at(rng, s, c, 0.09 * R, 0.09 * R, 2) - 0.15)
		colour = _mix(_linear('#bdb6a8'), _linear('#dcd6ca'), 0.5 + 0.4 * ripple + 0.3 * tone)
		colour = _mix(colour, _linear('#c99f78'), 0.5 * smoothstep(0.5, 1.6, _noise_at(rng, s, c, 0.5 * R, 2.2 * R)) * (0.4 + warm))
		colour = _mix(colour, _linear('#2b2421'), np.maximum(0.86 * dash, rough))
		return height, colour, 0.25 * (1 - dash) * (1 - rough)
	if kind == 'bare':
		wave = c + 0.30 * R * _noise_at(rng, s, c, 3.2 * R, 1.1 * R)
		grain = _noise_at(rng, s, wave, 9 * R, max(0.17 * R, 1.6 * fine), 2)
		fibre = _noise_at(rng, s, wave, 2.2 * R, max(0.05 * R, fine), 2)
		split = smoothstep(1.5, 2.1, _noise_at(rng, s, wave, 4.5 * R, max(0.10 * R, 1.4 * fine)))
		height = 0.62 + 0.10 * grain + 0.06 * fibre - 0.55 * split
		light = _mix(_linear('#b9b2a6'), _linear('#d9a566'), np.full(s.shape, warm, np.float32))
		dark = _mix(_linear('#7a736a'), _linear('#935a2a'), np.full(s.shape, warm, np.float32))
		colour = dark + (light - dark) * np.clip(0.62 + 0.30 * grain + 0.10 * fibre + 0.16 * tone, 0, 1.15)[:, None]
		return height, colour * (1 - 0.75 * split)[:, None], 0.35 * (1 - split)
	if kind == 'twig':
		ripple = _noise_at(rng, s, c, 0.5 * R, 1.2 * R, 2)
		fibre = _noise_at(rng, s, c, 4 * R, max(0.22 * R, fine), 2)
		speck = smoothstep(1.3, 1.6, _noise_at(rng, s, c, max(0.25 * R, fine), max(0.4 * R, fine)))
		body = _mix(_linear('#6e655a'), _linear('#7a4f30'), np.full(s.shape, warm, np.float32))
		return 0.55 + 0.25 * ripple + 0.10 * fibre, _mix(body * (1 + 0.22 * fibre + 0.18 * tone)[:, None], _linear('#c2a27e'), 0.5 * speck), np.full(s.shape, 0.12, np.float32)
	# oak: long plates between deep furrows, each plate layered and split a little along the grain
	across = max(0.40 * R, 3.2 * fine)
	edge, own = _plates(rng, s, c, across * 4.2, across)
	plate = smoothstep(0.0, 0.24, edge + 0.025 * np.clip(tone, -1, 1))
	small, _ = _plates(rng, s, c, across * 1.5, across * 0.52)
	plate = plate * (1 - 0.42 * smoothstep(0.11, 0.0, small))
	streak = _noise_at(rng, s, c, 1.5 * R, max(0.075 * R, fine), 2)
	flake = _noise_at(rng, s, c, max(0.34 * R, 1.5 * fine), max(0.13 * R, fine), 2)
	height = plate * (0.72 + 0.20 * (own - 0.5) + 0.09 * streak + 0.09 * flake) + 0.05
	deep = _mix(_linear('#1a1714'), _linear('#1d110a'), np.full(s.shape, warm, np.float32))
	body = _mix(_linear('#5d574f'), _linear('#6d472b'), np.full(s.shape, warm, np.float32))
	crest = _mix(_linear('#a9a297'), _linear('#b28a62'), np.full(s.shape, warm, np.float32))
	colour = _mix(body, crest, 0.30 + 0.26 * streak + 0.22 * flake + 0.5 * (own - 0.5) + 0.22 * tone)
	colour = deep + (colour - deep) * smoothstep(0.0, 0.62, plate)[:, None]
	return height, colour, 0.06 * plate


def _sawn(rng, q, way, R: float, fine: float, look: dict):
	"""The sawn wood at `q` radii from the heart, in the direction `way`: its colour and how deep a drying crack is there."""
	warm = np.full(q.shape, look['warm'], np.float32)
	wob = sum(rng.uniform(0.010, 0.028) * np.cos(m * way + rng.uniform(0, 6.3)) for m in (1, 2, 3, 5))
	r = q * (1 + wob)
	count = min(9.0, R / (2.6 * fine))
	ring = r * count + 0.35 * np.sin(r * 9 + rng.uniform(0, 6.3))
	saw = ring - np.floor(ring)
	late = smoothstep(0.45, 0.95, saw) * (1 - smoothstep(0.95, 1.0, saw))
	colour = _mix(_linear('#cbbfa9'), _linear('#e3bd86'), warm)
	colour = _mix(colour, _linear('#a8723f'), 0.55 * smoothstep(0.55, 0.15, r))
	colour = colour * (1 - 0.42 * late * min(1.0, count / 3))[:, None]
	crack = np.zeros(q.shape, np.float32)
	for _ in range(int(rng.integers(2, 5))):
		a, end = rng.uniform(0, 2 * np.pi), rng.uniform(0.45, 0.85)
		off = np.abs(np.angle(np.exp(1j * (way - a - 0.10 * np.sin(q * 7))))) * q * R
		crack = np.maximum(crack, smoothstep(max(0.025 * R, 0.7 * fine), 0.0, off) * smoothstep(end, end - 0.2, q) * smoothstep(0.02, 0.10, q))
	return colour * (1 - 0.72 * crack)[:, None], crack


class _Pile:
	"""The relief being built: the height of what is on top, its normal, colour, shine and cover."""

	def __init__(self, shape, fine: float, look: dict):
		self.shape, self.fine, self.look = shape, fine, look
		self.z = np.full(shape, -1e6, np.float32)
		self.normal = np.zeros(shape + (3,), np.float32)
		self.colour = np.zeros(shape + (3,), np.float32)
		self.shine = np.zeros(shape, np.float32)
		self.pit = np.zeros(shape, np.float32)
		self.alpha = np.zeros(shape, np.float32)

	def log(self, P, radii, lift, rng, free=(False, False), seam=(False, False), slant=0.5, kind='oak', knots=(), start=0.0, relief=0.16, size=None):
		"""One log along `P` with `radii` and its axis `lift` high at every station. A `free` end is sawn off, a `seam` runs on
		in another call, any other end is round."""
		look, R = self.look, float(size or np.median(radii))
		deep = relief * R
		P, radii, lift = np.asarray(P, np.float32), np.asarray(radii, np.float32), np.asarray(lift, np.float32)
		res = _along(P, float(radii.max()) + deep + 1, self.shape)
		if res is None:
			return
		x0, y0, wb, hb, pick, s_, e_, far, side_ = res
		x1, y1 = x0 + wb, y0 + hb
		length = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))))
		r = np.interp(s_, length, radii).astype(np.float32)
		z0 = np.interp(s_, length, lift).astype(np.float32)
		u = np.clip(far / r, 0, 1) * np.where(e_ < 0, -1, 1)
		c = np.arcsin(np.clip(u, -1, 1)) * r
		height, colour, shine = _bark(kind, rng, s_ + start, c, R, self.fine, look)
		pit = np.zeros_like(s_)
		for sk, ck, size, hollow in knots:
			ks, kc = (s_ - sk) / (1.25 * size), (c - ck) / size
			q = np.sqrt(ks * ks + kc * kc)
			hit = q < 2.2
			if not hit.any():
				continue
			qh = q[hit]
			collar = np.exp(-((qh - 1.12) / 0.30) ** 2)
			inside = smoothstep(1.0, 0.86, qh)
			height[hit] = height[hit] * (1 - inside) + inside * (0.10 if hollow else 0.72) + collar * 0.55
			if hollow:
				colour[hit] = _mix(colour[hit], _linear('#150d08'), inside)
			else:
				wood, crack = _sawn(rng, np.clip(qh, 0, 1), np.arctan2(kc[hit], ks[hit]), size, self.fine, look)
				colour[hit] = _mix(colour[hit], wood * _linear('#b8a792'), inside)
			shine[hit] *= 1 - inside
		soft = np.zeros((hb, wb), np.float32)
		soft.ravel()[pick] = height - 0.55
		soft = nd.gaussian_filter(soft, max(0.09 * R, 0.8)).ravel()[pick]
		edge = (r + deep * soft) - far
		top = np.sqrt(np.clip(1 - u * u, 0, 1))
		z = top * r + deep * (height - 0.55) * (0.35 + 0.65 * top)
		bump = np.zeros((hb, wb), np.float32)
		bump.ravel()[pick] = height * deep
		gy, gx = np.gradient(nd.gaussian_filter(bump, 0.5))
		gx, gy = np.clip(gx.ravel()[pick], -1.6, 1.6), np.clip(gy.ravel()[pick], -1.6, 1.6)
		wx, wy = (pick % wb) + x0 + 0.5, (pick // wb) + y0 + 0.5
		# the way from the axis: across the stick, and round its end where that is round
		out = side_ * u[:, None]
		for end, free_, seam_, a, b in ((0, free[0], seam[0], P[0], P[1]), (-1, free[1], seam[1], P[-1], P[-2])):
			t = (a - b) / (np.hypot(*(a - b)) + 1e-6)
			ahead = (wx - a[0]) * t[0] + (wy - a[1]) * t[1]
			near = np.abs(s_ - length[end]) < 1.6 * R
			if seam_:
				edge = np.where(near & (ahead > 1.5), -1.0, edge)
				continue
			if not free_:
				beyond = near & (ahead > 0)
				d = np.stack((wx - a[0], wy - a[1]), -1)[beyond]
				out[beyond] = d / r[beyond, None]
				continue
			# the saw: a plane leaning toward the viewer
			side = (wx - a[0]) * -t[1] + (wy - a[1]) * t[0]
			lean = slant * rng.uniform(0.75, 1.2)
			re = float(radii[end])
			full = np.sqrt(np.clip(re * re - side * side, 0, None))
			plane = -re - ahead / lean
			sawn = near & (ahead > -2.2 * lean * re - 1) & (plane < np.where(ahead > 0, full, z))
			gone = sawn & (plane < -full)
			edge = np.where(near & (ahead > -1.2 * lean * re), np.minimum(np.where(ahead > 0, re + deep * soft - np.abs(side), edge), (plane + full) * lean), edge)
			face = sawn & ~gone
			if not face.any():
				continue
			q = np.sqrt(side[face] ** 2 + plane[face] ** 2) / re
			wood, crack = _sawn(rng, np.clip(q, 0, 1.1), np.arctan2(plane[face], side[face]), re, self.fine, look)
			rim = smoothstep(0.87, 0.92, q + 0.03 * (height[face] - 0.5))
			bark = {'birch': '#e6ddcd', 'bare': '#b98a55'}.get(kind, '#3c2617')
			colour[face] = _mix(wood, _linear(bark), rim * (0.4 if kind == 'bare' else 1.0))
			z[face], shine[face] = plane[face], 0.05
			pit[face] = 0.6 * crack
			n = np.array((t[0], t[1], lean), np.float32)
			out[face] = n[:2] / np.linalg.norm(n)
			gx[face] = gy[face] = 0.0
		nz = np.sqrt(np.clip(1 - (out ** 2).sum(-1), 0.0, 1))
		normal = np.stack((out[:, 0] - gx * (0.25 + 0.75 * nz), out[:, 1] - gy * (0.25 + 0.75 * nz), nz + 0.02), -1)
		normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
		self.put(x0, y0, x1, y1, pick, z + z0, normal, colour, shine, pit, np.clip(edge + 0.5, 0, 1))

	def put(self, x0, y0, x1, y1, pick, z, normal, colour, shine, pit, cover):
		"""Lay samples on the pile where they are higher than what is there."""
		wb = x1 - x0
		iy, ix = pick // wb + y0, pick % wb + x0
		self.alpha[iy, ix] = np.maximum(self.alpha[iy, ix], cover)
		on = (z > self.z[iy, ix]) & (cover > 0.5) | ((cover > 0.02) & (self.z[iy, ix] < -1e5))
		iy, ix = iy[on], ix[on]
		self.z[iy, ix] = z[on]
		self.normal[iy, ix], self.colour[iy, ix], self.shine[iy, ix], self.pit[iy, ix] = normal[on], colour[on], shine[on], pit[on]

	def slice(self, x: float, y: float, r: float, rng, kind: str):
		"""A slice of a log lying flat: rings with the bark round them (for a full stop or a colon)."""
		m = int(r * 1.25) + 3
		x0, y0, x1, y1 = max(int(x) - m, 0), max(int(y) - m, 0), min(int(x) + m, self.shape[1]), min(int(y) + m, self.shape[0])
		yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5
		dx, dy = (xx - x).ravel(), (yy - y).ravel()
		q, way = np.hypot(dx, dy) / r, np.arctan2(dy, dx)
		rough = 1 + 0.035 * np.sin(2 * way + rng.uniform(0, 6)) + 0.025 * np.sin(3 * way + rng.uniform(0, 6)) + 0.012 * np.sin(5 * way + rng.uniform(0, 6))
		q = q / rough
		ragged = 0.035 * _noise_at(rng, way * r, q * 0, 0.22 * r, 1.0, 2) * smoothstep(0.75, 0.95, q)
		wood, crack = _sawn(rng, q, way, r, self.fine, self.look)
		rim = smoothstep(0.84, 0.88, q + ragged)
		bark = {'birch': '#e6ddcd', 'bare': '#b98a55'}.get(kind, '#4a3020')
		colour = _mix(wood, _linear(bark), rim)
		round_ = smoothstep(0.84, 1.0, q) * 0.85
		normal = np.stack((np.cos(way) * round_, np.sin(way) * round_, np.sqrt(1 - round_ ** 2)), -1)
		self.put(x0, y0, x1, y1, np.arange(len(q)), 0.4 * r - 0.3 * r * round_, normal, colour, np.full(len(q), 0.05), 0.6 * crack, np.clip((1 - q + ragged) * r + 0.5, 0, 1))


# -- the strokes ---------------------------------------------------------------------------------------------------------------------------

def _tangent(pts, i: int, reach: int, way: int) -> np.ndarray:
	"""The unit direction of the line at `i`, looking `reach` stations `way` (-1 back, 1 on)."""
	j = int(np.clip(i + way * reach, 0, len(pts) - 1))
	d = pts[j] - pts[i]
	return d / (np.hypot(*d) + 1e-6)


def _join(lines, S: float):
	"""Where three or more strokes meet, let the two that run straight on be one stroke."""
	while True:
		best = None
		for i in range(len(lines)):
			for j in range(i + 1, len(lines)):
				if lines[i]['closed'] or lines[j]['closed']:
					continue
				for a in (0, 1):
					for b in (0, 1):
						if not (lines[i]['junctions'][a] and lines[j]['junctions'][b]):
							continue
						p, q = lines[i]['pts'], lines[j]['pts']
						if a == 0:
							p = p[::-1]
						if b == 1:
							q = q[::-1]
						if np.hypot(*(p[-1] - q[0])) > 0.9 * S:
							continue
						meeting = sum(line['junctions'][e] and np.hypot(*(line['pts'][-e] - p[-1])) < 0.9 * S for line in lines if not line['closed'] for e in (0, 1))
						reach = max(int(1.1 * S), 2)
						straight = float(-_tangent(p, len(p) - 1, reach, -1) @ _tangent(q, 0, reach, 1))
						if meeting == 2:
							straight += 2   # only a spur made it a junction
						if straight > 0.86 and (best is None or straight > best[0]):
							best = (straight, i, j, a, b, p, q)
		if best is None:
			return lines
		_, i, j, a, b, p, q = best
		joined = {'pts': np.vstack((p, q)), 'closed': False, 'junctions': (lines[i]['junctions'][1 - a], lines[j]['junctions'][1 - b])}
		lines = [line for k, line in enumerate(lines) if k not in (i, j)] + [joined]


def _corners(pts, S: float):
	"""The stations where the line turns a corner (not a bend)."""
	reach = max(int(0.9 * S), 2)
	if len(pts) < 2 * reach + 2:
		return []
	at = np.arange(reach, len(pts) - reach)
	a, b = pts[at] - pts[at - reach], pts[at + reach] - pts[at]
	turn = np.degrees(np.abs(np.arctan2(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0], (a * b).sum(-1))))
	found = []
	while len(turn) and turn.max() > 52:
		i = int(turn.argmax())
		found.append(int(at[i]))
		turn[max(i - 2 * reach, 0):i + 2 * reach] = 0
	return sorted(found)


def _reach_out(point, way, inside, S: float, margin: float, most: float) -> float:
	"""How far `point` can go along `way` before it is `margin` from the outline."""
	d, step = 0.0, max(0.05 * S, 0.5)
	while d < most and _sample(inside, float(point[0] + way[0] * (d + step)), float(point[1] + way[1] * (d + step))) > margin:
		d += step
	return d


def _strokes(canvas, inside, S: float, k: float):
	"""The letters as strokes: `[{'pts', 'r', 'free', 'loop'}]`, in samples, and the dots."""
	scale = min(1.0, 190.0 / canvas.px)
	reduced = nd.zoom(canvas.mask, scale, order=1, grid_mode=True, mode='nearest').astype(np.float32) if scale < 0.999 else canvas.mask
	factor = k / scale
	lines, dots = [], []
	for br in _branches(_thin(reduced > 0.5)):
		pix = np.asarray(br['pixels'], np.float32)
		pts = (pix[:, ::-1] + 0.5) * factor
		length = float(np.hypot(*np.diff(pts, axis=0).T).sum()) if len(pts) > 1 else 0.0
		if not br['closed'] and br['junctions'][0] != br['junctions'][1] and length < 1.05 * S:
			continue   # a spur into a corner, not a stroke
		if not br['closed'] and not any(br['junctions']) and length < 0.9 * S:
			dots.append(pts.mean(0))
			continue
		if length < 2 * factor:
			continue
		lines.append({'pts': _resample(pts, 1.0), 'closed': br['closed'], 'junctions': br['junctions']})
	# the short bridge in the waist of an 8 is where its two rings touch, not a stroke
	lines = [line for line in lines if not (all(line['junctions']) and not line['closed'] and len(line['pts']) < 2.4 * S)]
	rings = [all(line['junctions']) and not line['closed'] and len(line['pts']) > 5 * S and np.hypot(*(line['pts'][0] - line['pts'][-1])) < 2.4 * S for line in lines]
	for line, ring in zip(lines, rings):
		others = [np.hypot(*(other['pts'][e] - line['pts'][0])) < 1.6 * S for other, ring_ in zip(lines, rings) if not ring_ and not other['closed'] for e in (0, -1)]
		if ring and not any(others):
			gap = line['pts'][0] - line['pts'][-1]
			line['pts'] = np.vstack((line['pts'], line['pts'][-1] + gap * np.linspace(0, 1, max(int(np.hypot(*gap)), 2))[1:-1, None]))
			line['closed'] = True
	lines = _join(lines, S)
	strokes = []
	for line in lines:
		pts = line['pts']
		sigma = max(0.30 * S, factor)
		if line['closed']:
			pts = np.stack([gaussian_filter1d(pts[:, i], sigma, mode='wrap') for i in (0, 1)], -1)
			strokes.append({'pts': pts, 'loop': True, 'free': (False, True)})
			continue
		if np.hypot(*(pts[0] - pts[-1])) < 0.8 * S and len(pts) > 5 * S:
			line['junctions'] = (True, True)
		cuts = [0, *_corners(np.stack([gaussian_filter1d(pts[:, i], 0.15 * S, mode='nearest') for i in (0, 1)], -1), S), len(pts) - 1]
		for a, b in zip(cuts, cuts[1:]):
			part = pts[a:b + 1]
			free = [a > 0 or not line['junctions'][0], b < len(pts) - 1 or not line['junctions'][1]]
			# the medial line curls near a corner or an end: run straight on from a little before it
			back = int(0.75 * S)
			lo = back if free[0] and len(part) > 3.2 * back else 0
			hi = len(part) - back if free[1] and len(part) > 3.2 * back else len(part)
			part = part[lo:hi]
			if len(part) < 3:
				continue
			part = np.stack([gaussian_filter1d(part[:, i], min(sigma, len(part) / 5), mode='nearest') for i in (0, 1)], -1)
			reach = max(int(min(1.0 * S, len(part) - 1)), 1)
			for end in (0, 1):
				if not free[end]:
					continue
				at = 0 if end == 0 else len(part) - 1
				way = -_tangent(part, at, reach, 1 if end == 0 else -1)
				far = _reach_out(part[at], way, inside, S, 0.10 * S, 2.6 * S)
				more = part[at] + way * np.arange(1, max(int(far), 1) + 1)[:, None]
				part = np.vstack((more[::-1], part)) if end == 0 else np.vstack((part, more))
			strokes.append({'pts': part.astype(np.float32), 'loop': False, 'free': tuple(free)})
	return strokes, dots


def _leaf(pile, x: float, y: float, way: float, size: float, rng):
	"""A small young leaf, folded along its midrib."""
	m = int(size * 1.2) + 2
	x0, y0, x1, y1 = max(int(x) - m, 0), max(int(y) - m, 0), min(int(x) + m + 1, pile.shape[1]), min(int(y) + m + 1, pile.shape[0])
	if x0 >= x1 or y0 >= y1:
		return
	yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5
	dx, dy = (xx - x).ravel(), (yy - y).ravel()
	a, b = (dx * np.cos(way) + dy * np.sin(way)) / size, (dy * np.cos(way) - dx * np.sin(way)) / size
	half = 0.36 * np.sqrt(np.clip(np.sin(np.pi * np.clip(a, 0, 1) ** 0.8), 0, 1)) * (1 - 0.25 * a)
	cover = np.clip((half - np.abs(b)) * size + 0.5, 0, 1) * (a > 0) * (a < 1)
	fold = np.where(b > 0, 0.42, -0.42)
	n = np.stack((-np.sin(way) * fold, np.cos(way) * fold, np.ones_like(a)), -1)
	vein = np.exp(-(b * size / max(0.05 * size, 0.7)) ** 2)
	colour = _mix(_linear('#4d8a2a'), _linear('#9fce57'), 0.35 + 0.4 * a + 0.3 * vein + rng.uniform(-0.15, 0.15))
	pile.put(x0, y0, x1, y1, np.arange(len(a)), np.full(len(a), pile.top + size * 0.2, np.float32), n / np.linalg.norm(n, axis=-1, keepdims=True), colour,
		np.full(len(a), 0.2), np.zeros(len(a)), cover)


def _crook(pts, rng, amount: float, S: float):
	"""The line, a little crooked, still at its ends."""
	n = len(pts)
	if n < 4 or amount <= 0:
		return pts
	t = np.arange(n) / S
	way = np.gradient(pts, axis=0)
	way /= np.hypot(way[:, 0], way[:, 1])[:, None] + 1e-6
	off = sum(rng.uniform(0.4, 1) * np.sin(t * rng.uniform(0.5, 1.5) * w + rng.uniform(0, 6.3)) / w for w in (1.0, 2.3))
	off = off * amount * S * np.clip(np.minimum(np.arange(n), n - 1 - np.arange(n)) / (1.5 * S), 0.25, 1)
	return pts + np.stack((-way[:, 1], way[:, 0]), -1) * off[:, None]


def render(canvas, build='logs', kind='oak', bundle=4, thick=1.0, bend=0.3, bark=0.7, knots=0.5, twigs=0.4, buds=0.0, tint=0.0, warm=0.6, cut=0.6):
	k = max(2, min(5, int(np.ceil(170 / canvas.px))))
	px = float(canvas.px) * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	inside = (-nd.zoom(canvas.distance, k, order=1, grid_mode=True, mode='nearest') * px).astype(np.float32)
	S = max(float(canvas.stroke) * px, 2.0)
	kind = str(kind).strip().lower()
	bundled = str(build).strip().lower() == 'twigs'
	tiny = 1.0 - smoothstep(34, 80, canvas.px)
	look = {'warm': float(np.clip(warm, 0, 1))}
	pile = _Pile((height, width), float(k), look)
	relief = 0.24 * float(bark) * (0.35 if kind != 'oak' else 1.0)
	slant = 0.12 + 0.75 * float(cut)
	pile.top = 2.2 * S
	strokes, dots = _strokes(canvas, inside, S, k)

	# --- the logs --------------------------------------------------------------------------------------------------------------------------
	# a stroke that ends on another goes under it, so it is laid first
	# and the lower of two strokes lies on the upper one
	strokes.sort(key=lambda stroke: (-3 if stroke['loop'] else -sum(not free for free in stroke['free']), float(stroke['pts'][:, 1].mean())))
	laid = []
	sides = []   # where a side twig can grow
	for number, stroke in enumerate(strokes):
		rng = canvas.rng(100 + number)
		line = stroke['pts']
		wide = nd.map_coordinates(inside, line[:, ::-1].T - 0.5, order=1, mode='nearest')
		R0 = float(np.clip(np.median(wide), 0.5 * S, 1.35 * S)) * float(thick) * 0.97
		wide = gaussian_filter1d(np.clip(wide * float(thick) * 0.97, 0.86 * R0, 1.10 * R0), max(0.8 * S, 1), mode='nearest')
		n = int(np.clip(round(bundle), 2, 6)) if bundled else 1
		for i in range(n):
			if stroke['loop']:
				# one branch bent round, its end lying on its start
				shift = int(rng.uniform(0.02, 0.16) * len(line)) + (int(np.argmin(line[:, 1])) if not bundled else int(rng.integers(len(line))))
				order = (np.arange(int(len(line) + 1.0 * R0)) + shift) % len(line)
				P, w = line[order], wide[order]
			else:
				P, w = line, wide
			if bundled:
				R = R0 / n * 1.45
				way = np.gradient(P, axis=0)
				way /= np.hypot(way[:, 0], way[:, 1])[:, None] + 1e-6
				P = P + np.stack((-way[:, 1], way[:, 0]), -1) * ((i / (n - 1) * 2 - 1) * (R0 - 0.8 * R) + rng.uniform(-0.2, 0.2) * R)
				w = np.full(len(P), R * rng.uniform(0.85, 1.15))
				if not stroke['loop'] and len(P) > 4 * S:
					trim = [int(rng.uniform(0, 0.55) * S) if f else 0 for f in stroke['free']]
					P, w = P[trim[0]:len(P) - trim[1]], w[trim[0]:len(w) - trim[1]]
			R = float(np.median(w))
			P = _crook(P, rng, float(bend) * (0.16 if not bundled else 0.30), S if not bundled else 1.6 * R0)
			along = np.arange(len(P)) / R
			w = w * (1 + 0.045 * np.sin(along * rng.uniform(0.5, 0.8) + rng.uniform(0, 6)) + 0.03 * np.sin(along * rng.uniform(1.2, 1.9) + rng.uniform(0, 6)))
			lift = np.full(len(P), rng.uniform(-0.6, 0.9) * R if bundled else 0.0, np.float32)
			from_start = np.arange(len(P)) / R0
			from_end = from_start[::-1]
			for below, high, thick_ in laid:
				near, which = cKDTree(below).query(P)
				lift = np.maximum(lift, (high[which] + 0.8 * (thick_ + R0)) * smoothstep(3.0, 0.9, near / R0))
			free = stroke['free']
			for joined, away in zip(free, (from_start, from_end)):
				if not joined:   # it ends in the stroke it meets
					lift = lift * smoothstep(0.6, 2.6, away) - 0.8 * R * smoothstep(1.8, 0.3, away)
			if stroke['loop']:
				lift += 1.5 * R * smoothstep(3.2, 0.9, from_end)
				free = (False, True)
			length = len(P)
			marks = []
			if tiny < 0.7 and knots > 0:
				for _ in range(int(rng.poisson(0.95 * knots * length / (6.5 * S) * (0.5 if bundled else 1)))):
					marks.append((rng.uniform(1.6 * R, max(length - 1.6 * R, 1.7 * R)), rng.uniform(-0.6, 0.6) * R, R * rng.uniform(0.20, 0.36), kind != 'birch' and rng.random() < 0.12))
			# a long stroke may meet itself, so it is laid in two halves
			halves = [(0, length)] if length < 6 * S else [(0, length // 2), (length // 2 - 1, length)]
			seed = int(rng.integers(1 << 30))
			arc = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))))
			for a, b in halves:
				at = slice(a, b)
				ends = (free[0] and a == 0, free[1] and b == length)
				# the same stream for both halves, so the bark runs on over the seam
				pile.log(P[at], w[at], lift[at], np.random.default_rng((canvas.seed, seed)), free=ends, seam=(a > 0, b < length), slant=slant, kind=kind,
					knots=[(m[0] - arc[a], *m[1:]) for m in marks if arc[a] - R < m[0] < arc[b - 1] + R], start=float(arc[a]), relief=relief, size=R)
			sides.append((P, w, lift))
		laid.append((P, lift, R0))
	for number, (x, y) in enumerate(dots):
		pile.slice(float(x), float(y), float(np.clip(_sample(inside, float(x), float(y)), 0.6 * S, 2 * S)) * float(thick), canvas.rng(300 + number), kind)

	# --- side twigs ----------------------------------------------------------------------------------------------------------------------
	_side_twigs(canvas, pile, sides, inside, S, px, float(twigs) * (1 - 0.5 * tiny), float(buds), kind)
	return _finish(canvas, pile, k, S, float(bark), float(tint))


def _side_twigs(canvas, pile, sides, inside, S: float, px: float, twigs: float, buds: float, kind: str):
	rng = canvas.rng(16)
	if twigs <= 0:
		return
	limit = 0.125 * px
	for P, w, lift in sides:
		R = float(np.median(w))
		wanted = rng.poisson(twigs * len(P) / (3.4 * S) * min(1.0, R / (0.6 * S)))
		for _ in range(int(wanted)):
			i = int(rng.uniform(0.15, 0.85) * (len(P) - 1))
			t = _tangent(P, i, max(int(R), 1), 1) * rng.choice((-1, 1))
			side = np.array((-t[1], t[0])) * rng.choice((-1, 1))
			lean = np.radians(rng.uniform(38, 62))
			way = t * np.cos(lean) + side * np.sin(lean)
			long = limit * rng.uniform(0.55, 1.0)
			root = P[i] + side * w[i] * 0.55
			tip = P[i] + side * w[i] * 0.9 + way * long
			# it needs room: open card at its tip and beyond
			if any(_sample(inside, *(P[i] + side * w[i] + way * long * f)) > -0.03 * S for f in (0.5, 0.8, 1.15, 1.4)) or not (0 < tip[0] < pile.shape[1] and 0 < tip[1] < pile.shape[0]):
				continue
			nearest = nd.map_coordinates(inside, np.array([[tip[1]], [tip[0]]]), order=1, mode='nearest')[0]
			if nearest > -0.4 * long:
				continue
			r = max(0.17 * S, 1.1 * pile.fine)
			many = max(int(long), 9)
			u = np.linspace(0, 1, many)[:, None]
			bow = np.array((-way[1], way[0])) * long * rng.uniform(-0.14, 0.14)
			line = root + (tip - root) * u + bow * 4 * u * (1 - u)
			z = lift[i] + 0.25 * R + np.linspace(0, 0.3 * R, many)
			thin = r * np.linspace(1.35, 0.62, many)
			skin = 'bare' if kind == 'bare' else 'twig'
			pile.log(line, thin, z, np.random.default_rng((canvas.seed, 17, i)), free=(False, True), slant=0.45, kind=skin, relief=0.10)
			forks = [(line[-1], way)]
			if rng.random() < 0.65:
				turn = np.radians(rng.choice((-1, 1)) * rng.uniform(32, 50))
				off = np.array((way[0] * np.cos(turn) - way[1] * np.sin(turn), way[1] * np.cos(turn) + way[0] * np.sin(turn)))
				fork = line[many // 2]
				end = fork + off * long * rng.uniform(0.25, 0.42)
				if _sample(inside, *end) <= 0 and _sample(inside, *(end + off * r * 2)) <= 0:
					pile.log(fork + (end - fork) * u, r * np.linspace(0.7, 0.45, many), np.full(many, z[many // 2]), np.random.default_rng((canvas.seed, 18, i)),
						free=(False, True), slant=0.45, kind=skin, relief=0.08)
					forks.append((end, off))
			for at, out in forks:
				if rng.random() < min(1.0, 1.2 * buds):
					angle = np.arctan2(out[1], out[0])
					for a in (rng.uniform(-0.9, -0.4), rng.uniform(0.4, 0.9)):
						_leaf(pile, float(at[0]), float(at[1]), angle + a, limit * rng.uniform(0.38, 0.55), rng)


def _finish(canvas, pile, k: int, S: float, bark: float, tint: float):
	"""Light the pile, average it down and lay its shadow on the card."""
	light = canvas.light
	toward = np.array(light.toward, np.float32)
	toward /= np.linalg.norm(toward) + 1e-9
	flat = float(np.hypot(toward[0], toward[1]))
	key, sky = np.array(light.key, np.float32), np.array(light.ambient, np.float32)
	night, overcast = 1.0 - float(light.level), float(light.overcast)
	height, width = pile.shape
	covered = pile.alpha > 0.02
	floor = -1.1 * S
	z = np.where(covered, pile.z, floor).astype(np.float32)

	# the shadow of one log on another, marched toward the light at the picture's own size
	small = z.reshape(height // k, k, width // k, k).mean((1, 3))
	shade = np.zeros_like(small)
	if flat > 0.05:
		way, climb = toward[:2] / flat, toward[2] / flat
		for d in np.linspace(0.12, 3.0, 13) * S / k:
			over_ = nd.shift(small, (-way[1] * d, -way[0] * d), order=1, mode='nearest') - small - climb * d * k
			shade = np.maximum(shade, smoothstep(0.0, (0.05 + 0.16 * d * k / S) * S, over_) * (1 - 0.12 * d * k / S))
	shade = np.repeat(np.repeat(nd.gaussian_filter(shade, 0.7), k, 0), k, 1)
	# the dark between and under things: how much higher the surroundings are, near and wider
	near = max(0.07 * S, 0.6)
	cover = nd.gaussian_filter(covered.astype(np.float32), near) + 1e-3
	open_ = 1 - 0.85 * np.clip((nd.gaussian_filter(np.where(covered, z, 0), near) / cover - z) / (1.6 * near + 0.02 * S), 0, 1)
	coarse = covered.reshape(height // k, k, width // k, k).mean((1, 3), dtype=np.float32)
	around = nd.gaussian_filter(np.where(covered, z, 0).reshape(height // k, k, width // k, k).mean((1, 3)), 0.45 * S / k) / (nd.gaussian_filter(coarse, 0.45 * S / k) + 1e-3)
	around = np.repeat(np.repeat(around, k, 0), k, 1)
	open_ *= 1 - 0.55 * np.clip((around - z) / (0.74 * S), 0, 1)
	open_ *= 1 - pile.pit

	pick = np.nonzero(covered)
	n, albedo = pile.normal[pick], pile.colour[pick]
	if tint > 0:
		ink = _linear(canvas.ink)
		albedo = albedo * ((1 - tint) + tint * ink / max(float(ink.max()), 0.15))
	ndl = n @ toward
	lit = np.clip((ndl + 0.10) / 1.10, 0, 1) * (1 - 0.88 * shade[pick])
	strength = 2.35 * (1 - 0.62 * overcast) * (1 - 0.42 * night)
	up = 0.5 - 0.5 * n[:, 1]
	fill = (0.46 + 0.50 * overcast + 0.14 * night) * (0.42 + 0.42 * up + 0.30 * n[:, 2]) * open_[pick]
	bounce = 0.16 * (1 - up) * open_[pick] * (1 - 0.5 * night)
	colour = albedo * (key * (strength * lit * (0.45 + 0.55 * open_[pick]))[:, None] + sky * fill[:, None] + np.array((1.0, 0.8, 0.6), np.float32) * bounce[:, None])
	half = toward + np.array((0, 0, 1), np.float32)
	half /= np.linalg.norm(half)
	colour += (key * strength * 0.30 + sky * 0.05) * (pile.shine[pick] * np.clip(n @ half, 0, 1) ** 22 * (1 - shade[pick]))[:, None]
	rim = (1 - np.clip(n[:, 2], 0, 1)) ** 3
	colour += sky * (0.055 * rim * (0.35 + up) * open_[pick] * (1 + 0.8 * night))[:, None]
	a = pile.alpha[pick]
	picture = np.zeros(pile.shape + (4,), np.float32)
	picture[pick] = np.concatenate((colour * a[:, None], a[:, None]), -1)

	out = picture.reshape(height // k, k, width // k, k, 4).mean((1, 3))
	px = float(canvas.px)
	cover = out[..., 3]
	side = -toward[0] / flat if flat > 0.05 else 0.0
	cast = nd.gaussian_filter(nd.shift(cover, (0.034 * px, side * 0.018 * px), order=1), 0.020 * px) * 0.36
	touch = nd.gaussian_filter(nd.shift(cover, (0.008 * px, 0), order=1), 0.007 * px) * 0.20
	shadow = np.zeros_like(out)
	shadow[..., 3] = 1 - (1 - cast) * (1 - touch)
	out = over(out, shadow)
	a = out[..., 3:]
	rgb = out[..., :3] / np.maximum(a, 1e-5)
	rgb = np.where(rgb > 0.6, 0.6 + 0.4 * np.tanh((rgb - 0.6) / 0.4), rgb)
	return np.concatenate((_srgb(rgb) * a, a), -1).astype(np.float32)
