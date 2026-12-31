"""Numbers made of wood: logs, sticks, a slab of bark or cut lumber, in one of several kinds of tree.

1. The letters are thinned to their medial axis; its branches are the strokes. A stroke is split where it turns a corner, so a 7 is two branches,
   one grown out of the other, and a ring is one branch bent round past its own start.
2. Everything is seen from one place, a little to the left and from below, so of every log only the end that faces there shows its sawn wood.
3. A log is not a tube: it is grown (`_grow`). It runs nearly straight from one node to the next, turns a little there and is thinner after it, has the
   stumps of side branches, ridges that wind round it, and ends that are sawn or broken. Where one leaves another they melt together (`_Pile.grown`).
   The bark is a relief on it in its own (s, c) coordinates (`s` along, `c` round it), deep enough to shade itself, and each kind of tree has its own:
   `_oak`, `_pine`, `_birch`, `_cherry`, `_drift`.
4. `sticks` bends one thin stick along each stroke, as a neon tube is (`_stick`), `bundle` lays many crooked ones along it, across each other (`_sticks`). `lumber` nails it together from planks (`_planks`). `bark` lays torn, curled
   pieces of bark along the strokes (`_peel`). `cut` saws the letter out of glued boards. Planks and boards have the grain, knots and end grain of a real tree (`_Boards`).
5. All of it is one relief with one light: shadows of one piece on another, and the dark between and under them.

It is worked out at two or more times the size asked for and averaged down.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree

from . import over, smoothstep

#: Side twigs stick out past the letters; the shadow falls below.
REACH = (0.3, 0.3, 0.3, 0.3)

SETTINGS = {
	'build':  ('logs', None, None, "'logs': one hefty branch for each stroke; 'sticks': one thin stick for each stroke; 'bundle': many of them; 'bark': pieces of bark, torn and curled; 'lumber': nailed together from planks; 'cut': one piece sawn out of glued boards"),
	'kind':   ('oak', None, None, "the tree: 'oak', 'walnut', 'pine', 'birch', 'cherry' or 'drift' (grey driftwood)"),
	'twigs':  (-1.0, -1.0, 1.0, 'how many side twigs grow out of it; -1 is some on logs, none on the others (sticks have their own)'),
	'leaves': (0.0, 0.0, 1.0, "how many leaves the twigs have, in the tree's own shape"),
	'thick':  (1.0, 0.5, 1.2, 'how thick logs, sticks and planks are'),
	'bend':   (0.4, 0.0, 1.0, 'how crooked it grew; 0 follows the letters'),
	'bark':   (0.7, 0.0, 1.5, 'how deep the bark is, or how strong the grain of lumber'),
	'knots':  (0.5, 0.0, 1.0, 'how many knots there are'),
	'tint':   (0.0, 0.0, 1.0, "how much the label's colour shows through the wood"),
}

#: The values of the settings that are words.
CHOICES = {'build': ('logs', 'sticks', 'bundle', 'bark', 'lumber', 'cut'), 'kind': ('oak', 'walnut', 'pine', 'birch', 'cherry', 'drift')}

#: The way the pieces' near side leans on the screen: we look from the left and from below.
VIEW = np.array((-0.55, 0.835), np.float32)

#: For each tree: its bark, how deep that is, the colour of its bark's rim at a sawn end, of the wood (pale, dark, heart), and its leaf.
TREES = {
	'oak':    ('oak', 1.0, '#4a3626', ('#d9b98c', '#a47a4c', '#94653a'), 'lobed'),
	'walnut': ('walnut', 1.0, '#362a22', ('#8a6446', '#54382a', '#432c20'), 'plain'),
	'pine':   ('pine', 0.85, '#7a4a30', ('#ecca8f', '#c08646', '#c68a4c'), 'needles'),
	'birch':  ('birch', 0.35, '#e2d9c8', ('#ead3ac', '#c9a878', '#c49a68'), 'plain'),
	'cherry': ('cherry', 0.40, '#4a2a24', ('#d29a6c', '#a2603c', '#8c4a30'), 'plain'),
	'drift':  ('drift', 0.60, '#8f887c', ('#b0a898', '#7d7569', '#6d645a'), 'plain'),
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


# -- the surface --------------------------------------------------------------------------------------------------------------------------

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


def _steps(x, soft: float = 0.12):
	"""Terraces: flat steps with short slopes between them, which is what flaking layers look like."""
	low = np.floor(x)
	return low + smoothstep(0.5 - soft, 0.5 + soft, x - low)


def _oak(rng, s, c, R: float, fine: float, dark: bool = False, long: float = 0.0):
	"""Long ridges that run up the stem, part and join again between deep furrows, cracked across here and there. Height 0..1, colour (linear), shine."""
	across = max((0.30 if dark else 0.36) * R, 4.0 * fine)
	jag = 0.050 * across * _noise_at(rng, s, c, 0.35 * across, 0.30 * across, 2)
	edge, own = _plates(rng, s + 2 * jag, c + jag, across * (long or (5.0 if dark else 6.5)), across)
	wide = 0.045 + 0.035 * _noise_at(rng, s, c, 2.4 * R, 0.9 * R)
	plate = smoothstep(0.0, 1.0, (edge - np.clip(wide, 0.01, 0.11)) / 0.24)
	broken, part = _plates(rng, s + jag, c, across * 1.6, across * 1.1)
	split = smoothstep(0.050, 0.0, broken) * smoothstep(-0.2, 0.9, _noise_at(rng, s, c, 1.6 * R, 0.8 * R))
	flake = _steps(1.2 * _noise_at(rng, s, c, max(1.1 * across, 2 * fine), max(0.30 * across, fine), 2) + 0.8 * part)
	fibre = _noise_at(rng, s, c, 1.3 * R, max(0.045 * R, fine), 2)
	grit = _noise_at(rng, s, c, max(0.05 * R, fine), max(0.05 * R, fine))
	height = plate * (0.72 + 0.16 * (own - 0.5) + 0.050 * flake - 0.20 * split + 0.050 * fibre + 0.02 * grit) + 0.03 * grit * (1 - plate) + 0.04
	floor, body, crest = (_linear(x) for x in (('#33251b', '#54463c', '#7f7165') if dark else ('#4a3423', '#75604a', '#a18c72')))
	colour = _mix(body, crest, 0.40 + 0.24 * fibre + 0.07 * flake + 0.40 * (own - 0.5) + 0.08 * grit)
	colour = floor + (colour - floor) * smoothstep(0.0, 0.8, plate)[:, None]
	lichen = smoothstep(1.1, 1.8, _noise_at(rng, s, c, 0.9 * R, 0.8 * R, 3)) * plate
	return height, _mix(colour, _linear('#8b927e' if dark else '#9aa184'), 0.42 * lichen), 0.03 * plate


def _pine(rng, s, c, R: float, fine: float):
	"""Broad scales like a jigsaw, orange where a flake has just come off, grey where it is old."""
	across = max(0.62 * R, 4.5 * fine)
	jag = 0.11 * across * _noise_at(rng, s, c, 0.40 * across, 0.40 * across, 3)
	edge, own = _plates(rng, s + 1.3 * jag, c + jag, across * 1.9, across)
	plate = smoothstep(0.02, 0.17, edge)
	layer = _steps(1.9 * _noise_at(rng, s, c, 0.75 * across, 0.55 * across, 3) + 2.0 * own, 0.09)
	grit = _noise_at(rng, s, c, max(0.07 * R, fine), max(0.05 * R, fine), 2)
	height = plate * (0.62 + 0.095 * layer + 0.03 * grit) + 0.04
	fresh = 0.5 + 0.5 * np.sin(2.4 * layer + 5 * own)
	colour = _mix(_linear('#80705f'), _linear('#a8704b'), 0.05 + 0.75 * fresh)
	colour = colour * (1 + 0.13 * grit)[:, None]
	return height, _linear('#3f241a') + (colour - _linear('#3f241a')) * smoothstep(0.0, 0.8, plate)[:, None], 0.03 * plate


def _birch(rng, s, c, R: float, fine: float):
	"""White paper with dark dashes across, curling off here and there, and black rough bark where it has burst lengthwise."""
	ripple = _noise_at(rng, s, c, max(0.05 * R, fine), 1.1 * R, 2)
	curl = _noise_at(rng, s, c, 1.1 * R, 1.6 * R, 3)
	peel = smoothstep(0.95, 1.02, curl)
	lip = np.exp(-((curl - 0.96) / 0.035) ** 2)
	dash = _noise_at(rng, s, c, max(0.045 * R, 1.2 * fine), max(0.36 * R, 4 * fine)) + 0.45 * _noise_at(rng, s, c, 0.9 * R, 0.8 * R)
	dash = smoothstep(1.25, 1.55, dash)
	burst = _noise_at(rng, s, c + 0.10 * R * _noise_at(rng, s, c, 0.3 * R, 0.3 * R), 1.3 * R, 0.34 * R, 3) + 0.5 * _noise_at(rng, s, c, 2.6 * R, 1.6 * R)
	burst = smoothstep(1.25, 1.60, burst)
	grit = _noise_at(rng, s, c, 0.13 * R, 0.07 * R, 2)
	height = 0.55 + 0.022 * ripple - 0.10 * peel + 0.13 * lip - 0.14 * dash + burst * (0.55 * grit - 0.20)
	stain = _noise_at(rng, s, c, 1.7 * R, 0.8 * R, 3)
	colour = _mix(_linear('#aaa397'), _linear('#cbc5b8'), 0.62 + 0.10 * ripple + 0.30 * stain)
	colour = _mix(colour, _linear('#bd9474'), 0.50 * peel)
	colour = _mix(colour, _linear('#837a70'), 0.55 * smoothstep(0.7, 1.7, -stain))
	return height, _mix(colour, _linear('#2b2421') * (1 + 0.45 * grit)[:, None], np.maximum(0.80 * dash, burst)), 0.14 * (1 - dash) * (1 - burst)


def _cherry(rng, s, c, R: float, fine: float):
	"""Dark red-brown skin with a satin shine and short pale bands across, split lengthwise where the branch grew too fast for it."""
	ripple = _noise_at(rng, s, c, 0.10 * R, 1.0 * R, 2)
	band = _noise_at(rng, s, c, max(0.045 * R, 1.2 * fine), max(0.24 * R, 4 * fine)) + 0.4 * _noise_at(rng, s, c, 0.8 * R, 0.7 * R)
	band = smoothstep(1.10, 1.45, band)
	tear = _noise_at(rng, s, c + 0.08 * R * _noise_at(rng, s, c, 0.35 * R, 0.3 * R), 1.5 * R, 0.20 * R, 2) + 0.4 * _noise_at(rng, s, c, 2.0 * R, 1.2 * R)
	split, lip = smoothstep(1.05, 1.45, tear), np.exp(-((tear - 0.95) / 0.16) ** 2)
	stain = _noise_at(rng, s, c, 1.9 * R, 0.8 * R, 3)
	grit = _noise_at(rng, s, c, max(0.10 * R, fine), max(0.05 * R, fine), 2)
	height = 0.52 + 0.022 * ripple + 0.22 * band + 0.20 * lip - 0.45 * split + 0.05 * grit * (0.4 + split)
	colour = _mix(_linear('#40261f'), _linear('#74483b'), 0.45 + 0.12 * ripple + 0.30 * stain)
	colour = _mix(colour, _linear('#8d7f74'), 0.35 * smoothstep(0.8, 1.7, stain) + 0.35 * lip)
	colour = _mix(colour, _linear('#a08370'), 0.62 * band)
	return height, _mix(colour, _linear('#2a1914'), 0.85 * split) * (1 + 0.10 * grit)[:, None], 0.45 * (1 - band) * (1 - split) * (1 - 0.6 * lip)


def _drift(rng, s, c, R: float, fine: float):
	"""Peeled wood, silvered by the sea: the grain stands up in ridges, with long open splits."""
	wave = c + 0.34 * R * _noise_at(rng, s, c, 2.6 * R, 1.0 * R)
	grain = _noise_at(rng, s, wave, 8 * R, max(0.085 * R, 1.4 * fine), 2)
	fibre = _noise_at(rng, s, wave, 1.8 * R, max(0.030 * R, fine), 2)
	split = smoothstep(1.35, 1.75, _noise_at(rng, s, wave, 3.6 * R, max(0.060 * R, 1.3 * fine)) + 0.25 * _noise_at(rng, s, c, 1.6 * R, 1.6 * R))
	height = 0.62 + 0.17 * grain + 0.09 * fibre - 0.60 * split
	colour = _mix(_linear('#6d675f'), _linear('#a39c91'), 0.50 + 0.26 * grain + 0.24 * fibre)
	colour = _mix(colour, _linear('#8d7860'), 0.40 * smoothstep(0.2, 1.4, _noise_at(rng, s, c, 1.8 * R, 0.9 * R)))
	return height, colour * (1 - 0.70 * split)[:, None], 0.05 * (1 - split)


def _bark(kind: str, rng, s, c, R: float, fine: float):
	name = TREES[kind][0]
	if name == 'walnut':
		return _oak(rng, s, c, R, fine, dark=True)
	return {'oak': _oak, 'pine': _pine, 'birch': _birch, 'cherry': _cherry, 'drift': _drift}[name](rng, s, c, R, fine)


def _twig(kind: str, rng, s, c, R: float, fine: float):
	"""The bark of a stick: smooth and a little wrinkled, split lengthwise, with specks, and off in places so that the pale wood shows."""
	if kind == 'drift':
		return _drift(rng, s, c, R, fine)
	fibre = _noise_at(rng, s, c, 5 * R, max(0.20 * R, fine), 2)
	wrinkle = _noise_at(rng, s, c, max(0.22 * R, fine), 1.6 * R, 2)
	speck = smoothstep(1.35, 1.7, _noise_at(rng, s, c, max(0.18 * R, fine), max(0.26 * R, fine)))
	split = smoothstep(1.0, 1.5, _noise_at(rng, s, c, 3.5 * R, max(0.17 * R, 1.2 * fine), 2) + 0.3 * _noise_at(rng, s, c, 5 * R, 2 * R))
	bare = _noise_at(rng, s, c, 4.5 * R, 1.0 * R, 3)
	lip = np.exp(-((bare - 1.12) / 0.10) ** 2)
	bare = smoothstep(1.15, 1.25, bare)
	low, high = {'walnut': ('#40332b', '#786655'), 'pine': ('#6a4630', '#a87450')}.get(kind, ('#54402f', '#97795a'))
	colour = _mix(_linear(low), _linear(high), 0.45 + 0.20 * fibre + 0.03 * wrinkle + 0.32 * _noise_at(rng, s, c, 3 * R, 1.5 * R, 2))
	colour = _mix(colour, _linear('#c2ac8e'), 0.40 * speck)
	colour = _mix(colour, _linear('#231811'), 0.75 * split)
	pale, dark, _ = (_linear(x) for x in TREES[kind][3])
	colour = _mix(colour, _mix(pale, dark, 0.45 + 0.35 * fibre) * 0.85, bare)
	return 0.55 + 0.16 * fibre + 0.04 * wrinkle + 0.16 * speck - 0.7 * split + 0.35 * lip - 0.40 * bare, colour, 0.09 * (1 - split)


def _sawn(rng, q, way, R: float, fine: float, kind: str):
	"""The sawn wood at `q` radii from the heart, in the direction `way`: its colour and how deep a drying crack is there."""
	pale, dark, heart = (_linear(c) for c in TREES[kind][3])
	wob = sum(rng.uniform(0.012, 0.034) * np.cos(m * way + rng.uniform(0, 6.3)) for m in (1, 2, 3, 5))
	r = q * (1 + wob)
	count = min(8.0, R / (2.8 * fine))
	ring = r * count + 0.35 * np.sin(r * 9 + rng.uniform(0, 6.3))
	saw = ring - np.floor(ring)
	late = smoothstep(0.35, 0.95, saw) * (1 - smoothstep(0.95, 1.0, saw))
	colour = _mix(pale, heart, 0.75 * smoothstep(0.75, 0.30, r + 0.05 * np.cos(3 * way)))
	colour = _mix(colour, dark, 0.60 * late * min(1.0, count / 3))
	ray = _noise_at(rng, way * 14, r * 2, 1.0, 3.0)
	colour = colour * (1 + 0.06 * ray + 0.05 * np.sin((q * np.cos(way) * 5 + q * np.sin(way) * 11) * 6))[:, None]     # rays, and the marks of the saw
	crack = np.zeros(q.shape, np.float32)
	for _ in range(int(rng.integers(2, 5))):
		a, end = rng.uniform(0, 2 * np.pi), rng.uniform(0.40, 0.95)
		off = np.abs(np.angle(np.exp(1j * (way - a - 0.12 * np.sin(q * 6 + a))))) * q * R
		crack = np.maximum(crack, smoothstep(max(0.030 * R, 0.7 * fine), 0.0, off) * smoothstep(end, end - 0.3, q) * smoothstep(0.0, 0.12, q))
	return colour * (1 - 0.72 * crack)[:, None], crack


def _shaded(relief, there, toward, near: float):
	"""How a relief (heights in samples, on the picture) shades itself: open sky 0..1, and what the light reaches 0..1."""
	weight = [nd.gaussian_filter(there.astype(np.float32), s) + 1e-3 for s in (near, 3 * near)]
	open_ = np.ones_like(relief)
	for w, s, much in zip(weight, (near, 3 * near), (0.75, 0.60)):
		open_ *= 1 - much * np.clip((nd.gaussian_filter(relief * there, s) / w - relief) / (0.95 * s + 0.3), 0, 1)
	flat = float(np.hypot(toward[0], toward[1]))
	lit = np.ones_like(relief)
	if flat > 0.05:
		way, climb = toward[:2] / flat, 0.75 * toward[2] / flat
		for d in (1.0, 2.0, 3.5, 5.5, 8.0, 12.0):
			d = d * max(near / 2.5, 0.5)
			higher = nd.shift(relief, (-way[1] * d, -way[0] * d), order=1, mode='nearest') - relief - climb * d
			lit = np.minimum(lit, 1 - smoothstep(0.0, 0.45 + 0.12 * d, higher))
	return open_, lit


def _occlusion(z, S: float):
	"""How much of the sky each place of the relief `z` sees, 0..1: in twelve directions, how high what stands around it reaches. Near things count most."""
	h, w = z.shape
	seen = np.zeros_like(z)
	turns = [(np.cos(a), np.sin(a)) for a in np.arange(12) * np.pi / 6 + 0.13]
	steps = [d for d in S * np.array((0.07, 0.16, 0.32, 0.58, 0.95, 1.50)) if d >= 0.9] or [1.0]
	for cx, cy in turns:
		high = np.zeros_like(z)
		done = set()
		for d in steps:
			dx, dy = int(round(cx * d)), int(round(cy * d))
			if (dx, dy) in done or (dx, dy) == (0, 0) or abs(dx) >= w or abs(dy) >= h:
				continue
			done.add((dx, dy))
			here = slice(max(-dy, 0), h - max(dy, 0)), slice(max(-dx, 0), w - max(dx, 0))
			away = slice(max(dy, 0), h - max(-dy, 0)), slice(max(dx, 0), w - max(-dx, 0))
			far = float(np.hypot(dx, dy))
			slope = (z[away] - z[here]) * ((1 - 0.45 * d / (1.5 * S)) / far)
			np.maximum(high[here], slope, out=high[here])
		seen += 1 / (1 + high * high)                       # 1 - sin^2 of the horizon: the light of an even sky on a level place
	return seen / len(turns)


class _Pile:
	"""The relief being built: the height of what is on top, its normal, colour, shine, how open it is to the sky and to the light, and its cover."""

	def __init__(self, shape, fine: float, toward):
		self.shape, self.fine, self.toward = shape, fine, toward
		self.z = np.full(shape, -1e6, np.float32)
		self.normal = np.zeros(shape + (3,), np.float32)
		self.colour = np.zeros(shape + (3,), np.float32)
		self.shine = np.zeros(shape, np.float32)
		self.open = np.ones(shape, np.float32)
		self.lit = np.ones(shape, np.float32)
		self.alpha = np.zeros(shape, np.float32)
		self.top = 0.0          # leaves lie on everything, each on the last

	def log(self, P, radii, lift, rng, free=(False, False), seam=(False, False), kind='oak', skin=None, knots=(), start=0.0, relief=0.16, size=None, lumps=1.0, open_ends=0.55, tone=1.0):
		"""One piece along `P` with `radii` and its axis `lift` high at every station. A `free` end is sawn off, a `seam` runs on in another call, any
		other end is round. `skin` is the function for its bark, `relief` how deep that is, a share of the radius."""
		R = float(size or np.median(radii))
		deep = relief * R
		P, radii, lift = np.asarray(P, np.float32), np.asarray(radii, np.float32), np.asarray(lift, np.float32)
		res = _along(P, float(radii.max()) * (1 + 0.30 * lumps) + deep + 1, self.shape)
		if res is None:
			return
		x0, y0, wb, hb, pick, s_, e_, far, side_ = res
		length = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))))
		r = np.interp(s_, length, radii).astype(np.float32)
		z0 = np.interp(s_, length, lift).astype(np.float32)
		u = np.clip(far / (r * (1 + 0.07 * lumps)), 0, 1) * np.where(e_ < 0, -1, 1)       # there is bark to see past the mean outline, where it bulges
		c = np.arcsin(np.clip(u, -1, 1)) * r
		at = s_ + start
		# it is not a tube: swellings, flutes and burls
		swell = lumps * (0.075 * _noise_at(rng, at, c, 2.3 * R, 1.3 * R) + 0.045 * _noise_at(rng, at, c, 7 * R, 0.62 * R) + 0.030 * _noise_at(rng, at, c, 0.8 * R, 0.7 * R))
		height, colour, shine = (skin or _bark)(kind, rng, at, c, R, self.fine)
		colour = colour * tone
		for sk, ck, wide, stub in knots:
			ks, kc = (s_ - sk) / (1.2 * wide), (c - ck) / wide
			q = np.sqrt(ks * ks + kc * kc)
			hit = q < 4
			if not hit.any():
				continue
			qh = q[hit]
			swell[hit] += (0.55 * wide / R) * np.exp(-(qh / 1.7) ** 2)                  # the stem bulges round it
			inside = smoothstep(1.0, 0.80, qh + 0.10 * (height[hit] - 0.5))
			collar = np.exp(-((qh - 1.15) / 0.30) ** 2) + 0.45 * np.exp(-((qh - 1.75) / 0.22) ** 2)
			height[hit] = height[hit] * (1 - inside) + inside * (0.95 if stub else 0.15 + 0.25 * qh) + 0.45 * collar
			wood, _ = _sawn(rng, np.clip(qh, 0, 1), np.arctan2(kc[hit], ks[hit]), wide, self.fine, kind)
			colour[hit] = _mix(colour[hit], wood * _linear('#a89a88' if stub else '#5a4738'), inside)
			shine[hit] *= 1 - inside
		for end, free_ in ((0, free[0]), (-1, free[1])):
			if free_:
				swell *= 1 - 0.75 * smoothstep(1.4 * R, 0.2 * R, np.abs(s_ - length[end]))   # the saw's cut is round
		raise_ = r * swell + deep * (height - 0.55)
		sheet = np.zeros((hb, wb), np.float32)
		sheet.ravel()[pick] = raise_
		there = np.zeros((hb, wb), bool)
		there.ravel()[pick] = True
		rough = nd.gaussian_filter(sheet, max(0.05 * R, 0.7)).ravel()[pick]
		rough = np.minimum(rough, 0.085 * lumps * r)
		edge = r + rough - far
		top = np.sqrt(np.clip(1 - u * u, 0, 1))
		z = top * (r + raise_)
		gy, gx = np.gradient(nd.gaussian_filter(sheet, 0.6))
		gx, gy = np.clip(gx.ravel()[pick], -2.2, 2.2), np.clip(gy.ravel()[pick], -2.2, 2.2)
		open_, lit = (a.ravel()[pick] for a in _shaded(sheet, there, self.toward, max(0.075 * R, 0.8)))
		wx, wy = (pick % wb) + x0 + 0.5, (pick // wb) + y0 + 0.5
		out = side_ * u[:, None]        # the way from the axis: across the stick, and round its end where that is round
		for end, free_, seam_, a, b in ((0, free[0], seam[0], P[0], P[1]), (-1, free[1], seam[1], P[-1], P[-2])):
			t = (a - b) / (np.hypot(*(a - b)) + 1e-6)
			ahead = (wx - a[0]) * t[0] + (wy - a[1]) * t[1]
			near = np.abs(s_ - length[end]) < 1.6 * R
			if seam_:
				edge = np.where(near & (ahead > 1.5), -1.0, edge)
				continue
			if not free_:
				beyond = near & (ahead > 0)
				out[beyond] = np.stack((wx - a[0], wy - a[1]), -1)[beyond] / r[beyond, None]
				continue
			side = (wx - a[0]) * -t[1] + (wy - a[1]) * t[0]
			faces = float(t @ VIEW)
			lean = max(open_ends * abs(faces), 0.06) * rng.uniform(0.9, 1.1)
			re = float(radii[end])
			full = np.sqrt(np.clip(re * re - side * side, 0, None))
			if faces <= 0.04:      # it is sawn off facing away: we only see where the bark stops
				edge = np.where(near & (ahead > -1.2 * re), np.minimum(np.where(ahead > 0, re + rough - np.abs(side), edge), lean * (full - 0.6 * re) + 0.25 * rough - ahead), edge)
				continue
			plane = -0.6 * re - ahead / lean
			sawn = near & (ahead > -2.2 * lean * re - 1) & (plane < np.where(ahead > 0, full, z))
			edge = np.where(near & (ahead > -1.6 * lean * re), np.minimum(np.where(ahead > 0, re + rough - np.abs(side), edge), (plane + full) * lean), edge)
			face = sawn & (plane >= -full)
			if not face.any():
				continue
			q, way = np.sqrt(side[face] ** 2 + plane[face] ** 2) / re, np.arctan2(plane[face], side[face])
			wood, crack = _sawn(rng, np.clip(q, 0, 1.1), way, re, self.fine, kind)
			rim = smoothstep(0.85, 0.89, q + 0.02 * np.sin(9 * way + 2) + 0.015 * np.sin(23 * way))
			bark = _linear(TREES[kind][2])
			colour[face] = _mix(wood, bark * (0.75 + 0.5 * smoothstep(0.90, 1.0, q))[:, None], rim * (0.25 if kind == 'drift' else 1.0))
			z[face], shine[face] = plane[face], 0.03
			open_[face] = (1 - 0.6 * crack) * (1 - 0.35 * np.exp(-((q - 0.86) / 0.03) ** 2))
			lit[face] = 1
			n = np.array((t[0], t[1], max(lean, 0.45)), np.float32)
			out[face] = n[:2] / np.linalg.norm(n)
			gx[face] = gy[face] = 0.0
		# a plate past the outline with nothing under it would float
		sheet[:] = 0
		sheet.ravel()[pick] = edge > 0
		parts, count = nd.label(sheet)
		if count > 1:
			edge = np.where(parts.ravel()[pick] == 1 + int(np.argmax(np.bincount(parts.ravel())[1:])), edge, -1.0)
		nz = np.sqrt(np.clip(1 - (out ** 2).sum(-1), 0.0, 1))
		steep = 0.30 + 0.70 * nz
		normal = np.stack((out[:, 0] - gx * steep, out[:, 1] - gy * steep, nz + 0.02), -1)
		normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
		self.put(x0, y0, wb, pick, z + z0, normal, colour, shine, open_, lit, np.clip(edge + 0.5, 0, 1))

	def grown(self, limbs, kind: str, relief: float):
		"""Limbs that grew out of one another. Each is the round field `r^2 - d^2` round its line, and where two meet the fields melt together, so a fork has
		the web and the swelling of a real one and the bark runs on through it. `r` changes along the limb and round it."""
		h, w = self.shape
		total = np.full(h * w, -1e6, np.float32)
		best = np.full(h * w, -1e6, np.float32)
		raised, colour, shine = np.zeros(h * w, np.float32), np.zeros((h * w, 3), np.float32), np.zeros(h * w, np.float32)
		faces = []
		for number, limb in enumerate(limbs):
			got = self._limb(limb, kind, relief)
			if got is None:
				continue
			at, field, up, own, shiny, face, apart = got
			small = float(limb['r'].min())
			k = 0.95 * small * small
			before = total[at]
			t = np.clip(0.5 + 0.5 * (field - best[at]) / (0.16 * small * small), 0, 1)
			web = apart * np.maximum(k - np.abs(field - before), 0) / k
			raised[at] += (up - raised[at]) * t
			colour[at] += (own - colour[at]) * t[:, None]
			shine[at] += (shiny - shine[at]) * t
			if limb.get('from') is not None:                                   # where two barks push against each other they fold up into a dark ridge
				fold = np.exp(-((field - best[at]) / (0.20 * small * small)) ** 2) * (before > 0.1 * small * small)
				raised[at] += 0.10 * small * fold
				colour[at] *= (1 - 0.35 * fold)[:, None]
			total[at] = np.maximum(before, field) + 0.25 * k * web * web
			best[at] = np.maximum(best[at], field)
			if face is not None:
				faces.append((at, field, face))
		field = total.reshape(h, w)
		ok = field > -5e5
		if not ok.any():
			return
		field = np.where(ok, field, -float(max(limb['r'].max() for limb in limbs)) ** 2)
		gap = max(int(0.16 * float(np.median(limbs[0]['r']))), 1) * 2 + 1                # what shows between a plate that sticks out and the stem is the stem, not the sky
		field = nd.gaussian_filter(nd.grey_closing(field, (gap, gap)), 0.6)
		gy, gx = np.gradient(field)
		size = np.hypot(gx, gy)
		cover = np.clip(field / np.maximum(size, 0.5) + 0.5, 0, 1) * ok
		parts, count = nd.label(cover > 0.6)
		if count > 1:                                                               # a flake with nothing under it would float
			big = np.bincount(parts.ravel())
			big[0] = 0
			cover *= nd.maximum_filter(np.isin(parts, np.flatnonzero(big > 0.02 * big.max())), 3)
		sheet = raised.reshape(h, w)
		there = cover > 0.02
		R = float(np.median(limbs[0]['r']))
		open_, lit = _shaded(sheet * there, there, self.toward, max(0.075 * R, 0.8))
		pick = np.flatnonzero(there.ravel())
		high = np.sqrt(np.maximum(field.ravel()[pick], 0))
		out = np.stack((-0.5 * gx.ravel()[pick], -0.5 * gy.ravel()[pick], high), -1)
		out /= np.linalg.norm(out, axis=-1, keepdims=True) + 1e-6
		by, bx = np.gradient(nd.gaussian_filter(sheet, 0.6))
		steep = 0.30 + 0.70 * out[:, 2]
		normal = np.stack((out[:, 0] - np.clip(bx.ravel()[pick], -2.2, 2.2) * steep, out[:, 1] - np.clip(by.ravel()[pick], -2.2, 2.2) * steep, out[:, 2] + 0.02), -1)
		normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
		z = high + sheet.ravel()[pick] * out[:, 2]
		whole = np.zeros(h * w, np.int32)
		whole[pick] = np.arange(len(pick))
		open_, lit = open_.ravel()[pick], lit.ravel()[pick]
		colour, shine = colour[pick], shine[pick]
		for at, own, (hit, plane, wood, n, dark) in faces:                          # the sawn ends, where nothing grows over them
			seen = there.ravel()[at[hit]] & (best[at[hit]] <= own[hit] + 1e-3)
			to = whole[at[hit]][seen]
			z[to], colour[to], normal[to], shine[to], open_[to], lit[to] = plane[seen], wood[seen], n, 0.03, dark[seen], 1.0
		self.put(0, 0, w, pick, z, normal, colour, shine, open_, lit, cover.ravel()[pick])

	def lay(self, limbs, kind: str, relief: float, lift: float):
		"""One grown piece, worked out in its own box and laid `lift` high on the pile."""
		reach = 2 * max(float(limb['r'].max()) for limb in limbs) + 3
		line = np.concatenate([limb['P'] for limb in limbs])
		x0, y0 = (max(int(line[:, i].min() - reach), 0) for i in (0, 1))
		x1, y1 = (min(int(line[:, i].max() + reach) + 1, self.shape[1 - i]) for i in (0, 1))
		if x1 - x0 < 3 or y1 - y0 < 3:
			return
		own = _Pile((y1 - y0, x1 - x0), self.fine, self.toward)
		own.grown([{**limb, 'P': limb['P'] - np.array((x0, y0), np.float32)} for limb in limbs], kind, relief)
		pick = np.flatnonzero(own.alpha > 0.02)
		flat = lambda a: a.reshape(-1, *a.shape[2:])[pick]
		self.put(x0, y0, x1 - x0, pick, flat(own.z) + lift, *(flat(a) for a in (own.normal, own.colour, own.shine, own.open, own.lit, own.alpha)))

	def _limb(self, limb, kind: str, relief: float):
		"""One limb of `grown`: the samples it has a say in, its field there, how high its bark stands, its colour and shine, and its sawn end."""
		P, radii = np.asarray(limb['P'], np.float32), np.asarray(limb['r'], np.float32)
		R, fine = float(limb['size']), self.fine
		deep = relief * R
		res = _along(P, float(radii.max()) * 1.9 + deep + 1, self.shape)
		if res is None:
			return None
		x0, y0, wb, hb, pick, s_, e_, far, _ = res
		length = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))))
		r = np.interp(s_, length, radii).astype(np.float32)
		wx, wy = (pick % wb) + x0 + 0.5, (pick // wb) + y0 + 0.5
		ends = []
		for end, a, b in ((0, P[0], P[min(3, len(P) - 1)]), (-1, P[-1], P[-min(4, len(P))])):
			t = (a - b) / (np.hypot(*(a - b)) + 1e-6)
			ends.append((end, t, (wx - a[0]) * t[0] + (wy - a[1]) * t[1], (wx - a[0]) * -t[1] + (wy - a[1]) * t[0], np.abs(s_ - length[end]) < 2.2 * R))
		off = far.copy()
		for (end, t, ahead, side, near), way in zip(ends, limb['ends']):
			if way != 'round':
				off = np.where(near & (ahead > 0), np.abs(side), off)
		rng = np.random.default_rng(limb['seed'])
		at, over_ = s_ + limb['start'], off
		for (end, t, ahead, side, near), way in zip(ends, limb['ends']):       # the bark runs straight on over a round end
			if way == 'round':
				beyond = near & (ahead > 0)
				at, over_ = np.where(beyond, at + (ahead if end else -ahead), at), np.where(beyond, np.abs(side), over_)
		u = np.clip(over_ / (1.06 * r), 0, 1) * np.where(e_ < 0, -1, 1)
		c = np.arcsin(np.clip(u, -0.999, 0.999)) * R          # round the limb in units of its mean size: fewer furrows would fit where it is thin, but they run through
		# muscle: ridges that wind slowly round it, swellings, burls
		wind = c + 0.32 * at
		muscle = 0.085 * _noise_at(rng, at, wind, 5.5 * R, 0.85 * R) + 0.060 * _noise_at(rng, at, c, 2.2 * R, 1.3 * R) + 0.028 * _noise_at(rng, at, c, 0.8 * R, 0.7 * R)
		muscle *= {'birch': 1.35, 'cherry': 1.45, 'drift': 1.5}.get(kind, 1.0)
		muscle *= limb.get('lumps', 1.0)
		tone = 1 + 0.13 * _noise_at(rng, at, c, 3.2 * R, 1.4 * R)
		height, colour, shine = (limb.get('skin') or _bark)(kind, rng, at, c, R, fine)
		colour = colour * (limb.get('tone', 1.0) * np.clip(tone, 0.6, 1.4))[:, None]
		for sk, ck, wide, stub, seed in limb.get('knots', ()):
			ks, kc = (s_ - sk) / (1.2 * wide), (c - ck) / wide
			q = np.sqrt(ks * ks + kc * kc)
			hit = q < 4
			if not hit.any():
				continue
			qh = q[hit]
			muscle[hit] += (0.50 * wide / R) * np.exp(-(qh / 1.7) ** 2)
			inside = smoothstep(1.0, 0.80, qh + 0.10 * (height[hit] - 0.5))
			collar = np.exp(-((qh - 1.15) / 0.30) ** 2) + 0.45 * np.exp(-((qh - 1.75) / 0.22) ** 2)
			height[hit] = height[hit] * (1 - inside) + inside * (0.95 if stub else 0.15 + 0.25 * qh) + 0.45 * collar
			wood, _ = _sawn(np.random.default_rng(seed), np.clip(qh, 0, 1), np.arctan2(kc[hit], ks[hit]), wide, fine, kind)
			colour[hit] = _mix(colour[hit], wood * _linear('#a89a88' if stub else '#5a4738'), inside)
			shine[hit] *= 1 - inside
		up = deep * (height - 0.55)
		sheet = np.zeros((hb, wb), np.float32)
		sheet.ravel()[pick] = up
		rough = nd.gaussian_filter(sheet, max(0.05 * R, 0.7)).ravel()[pick]
		pale, dark_, heart = (_linear(v) for v in TREES[kind][3])
		apart = np.ones_like(r)      # 0 where it runs on in its other half, which is no fork
		shrink, limit = np.ones_like(r), np.full(r.shape, 1e6, np.float32)
		face = None
		ends_rng = np.random.default_rng((limb['seed'][-1] if isinstance(limb['seed'], tuple) else limb['seed'], 5))
		for (end, t, ahead, side, near), way in zip(ends, limb['ends']):
			re = float(radii[end])
			if way == 'round':
				continue
			if way == 'seam':
				limit = np.where(near & (ahead > 0.8), -9.0, limit)
				apart[near & (np.abs(ahead) < 4)] = 0
				continue
			calm = 1 - 0.75 * smoothstep(1.4 * R, 0.2 * R, np.abs(s_ - length[end]))
			faces = float(t @ VIEW)
			if way == 'broken' or faces <= 0.04:
				# it broke off: the bark stops at one jagged line, the splinters of the wood go on to another
				teeth = _noise_at(ends_rng, side, np.zeros_like(side), 0.60 * re, 1.0) + 0.38 * _noise_at(ends_rng, side, np.zeros_like(side), max(0.19 * re, 2 * fine), 1.0)
				tear = _noise_at(ends_rng, side, np.zeros_like(side), 0.60 * re, 1.0) + 0.3 * _noise_at(ends_rng, side, np.zeros_like(side), max(0.16 * re, 1.5 * fine), 1.0)
				stop, peel = re * (-0.12 + 0.24 * np.clip(teeth, -1.4, 1.6)), re * (-0.46 + 0.20 * tear)
				stop = np.maximum(stop, peel + 0.06 * re)
				bare = near * smoothstep(0.0, 1.2 * fine, ahead - peel)
				fibre = _noise_at(ends_rng, ahead, side, 1.2 * re, max(0.055 * re, fine), 2)
				wood = _mix(pale, dark_, 0.42 + 0.34 * fibre)
				colour = _mix(colour, wood * (0.55 + 0.30 * smoothstep(0.0, 0.7 * re, ahead - peel))[:, None], bare)
				up = up * (1 - bare) + bare * 0.09 * re * fibre
				rough = rough * (1 - bare)
				shine = shine * (1 - bare)
				shrink = shrink * (1 - 0.15 * bare)
				limit = np.where(near, np.minimum(limit, 0.55 * (stop - ahead)), limit)
				continue
			muscle, rough = muscle * calm, rough * calm
			lean = max(0.55 * abs(faces), 0.06) * ends_rng.uniform(0.9, 1.1)
			full = np.sqrt(np.clip(re * re - side * side, 0, None))
			plane = -0.6 * re - ahead / lean
			bulk = np.where(ahead > 0, full, np.sqrt(np.clip((r * (1 + muscle)) ** 2 - off ** 2, 0, None)))
			sawn = near & (ahead > -2.2 * lean * re - 1) & (plane < bulk)
			limit = np.where(near & (ahead > -1.6 * lean * re), np.minimum(limit, (plane + full) * lean), limit)
			hit = np.flatnonzero(sawn & (plane >= -full))
			if not len(hit):
				continue
			q, turn = np.sqrt(side[hit] ** 2 + plane[hit] ** 2) / re, np.arctan2(plane[hit], side[hit])
			wood, crack = _sawn(ends_rng, np.clip(q, 0, 1.1), turn, re, fine, kind)
			rim = smoothstep(0.85, 0.89, q + 0.02 * np.sin(9 * turn + 2) + 0.015 * np.sin(23 * turn))
			wood = _mix(wood, _linear(TREES[kind][2]) * (0.75 + 0.5 * smoothstep(0.90, 1.0, q))[:, None], rim * (0.25 if kind == 'drift' else 1.0))
			n = np.array((t[0], t[1], max(lean, 0.45)), np.float32)
			face = (hit, plane[hit], wood, n / np.linalg.norm(n), (1 - 0.6 * crack) * (1 - 0.35 * np.exp(-((q - 0.86) / 0.03) ** 2)))
			if way != 'round':
				r = np.where(near & (ahead > 0), re, r)
		thick = np.maximum(r * shrink * (1 + np.clip(muscle, -0.28, 0.34)) + np.clip(rough, -0.10 * r, 0.10 * r), 0.3 * r)
		field = thick ** 2 - off ** 2
		field = np.minimum(field, 2 * r * limit)
		return (pick // wb + y0) * self.shape[1] + pick % wb + x0, field.astype(np.float32), up.astype(np.float32), colour.astype(np.float32), shine.astype(np.float32), face, apart

	def put(self, x0, y0, wb, pick, z, normal, colour, shine, open_, lit, cover):
		"""Lay samples on the pile where they are higher than what is there."""
		iy, ix = pick // wb + y0, pick % wb + x0
		self.alpha[iy, ix] = np.maximum(self.alpha[iy, ix], cover)
		on = (z > self.z[iy, ix]) & (cover > 0.5) | ((cover > 0.02) & (self.z[iy, ix] < -1e5))
		iy, ix = iy[on], ix[on]
		for kept, new in ((self.z, z), (self.normal, normal), (self.colour, colour), (self.shine, shine), (self.open, open_), (self.lit, lit)):
			kept[iy, ix] = new[on]

	def slice(self, x: float, y: float, R: float, rng, kind: str):
		"""A dot: a short piece of a log standing on its end, its bark showing below and to the left."""
		way = VIEW * 0.42 * R
		m = int(1.8 * R) + 3
		x0, y0, x1, y1 = max(int(x) - m, 0), max(int(y) - m, 0), min(int(x) + m + 1, self.shape[1]), min(int(y) + m + 1, self.shape[0])
		if x0 >= x1 or y0 >= y1:
			return
		yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5
		dx, dy = (xx - x + 0.5 * way[0]).ravel(), (yy - y + 0.5 * way[1]).ravel()
		wob = [(m_, rng.uniform(0.01, 0.03), rng.uniform(0, 6.3)) for m_ in (2, 3, 5)]
		edge = lambda a: R * (1 + sum(h * np.cos(m_ * a + p) for m_, h, p in wob))
		back = np.full(dx.shape, 9.0, np.float32)
		for t in np.linspace(1, 0, max(int(0.42 * R), 4)):
			ax, ay = dx - way[0] * t, dy - way[1] * t
			back[np.hypot(ax, ay) < edge(np.arctan2(ay, ax))] = t
		side = np.flatnonzero((back < 2) & (back > 0))
		ax, ay = dx[side] - way[0] * back[side], dy[side] - way[1] * back[side]
		turn = np.arctan2(ay, ax)
		height, colour, shine = _bark(kind, rng, back[side] * R, turn * R, R, self.fine)
		n = np.stack((np.cos(turn), np.sin(turn), 0.15 + 0.5 * (height - 0.6)), -1)
		self.put(x0, y0, x1 - x0, side, 0.6 * R * (1 - back[side]), n / np.linalg.norm(n, axis=-1, keepdims=True), colour * (0.45 + 0.75 * height)[:, None], shine,
			np.clip(height + 0.3, 0.3, 1), np.ones(len(side)), np.ones(len(side)))
		turn = np.arctan2(dy, dx)
		far = np.hypot(dx, dy)
		q = far / edge(turn)
		cover = np.clip((1 - q) * R + 0.5, 0, 1)
		wood, crack = _sawn(rng, np.clip(q, 0, 1.1), turn, R, self.fine, kind)
		rim = smoothstep(0.86, 0.90, q + 0.02 * np.sin(9 * turn + 2) + 0.006 * np.sin(23 * turn)) * (0.25 if kind == 'drift' else 1)
		n = np.stack((0.25 * rim * np.cos(turn), 0.25 * rim * np.sin(turn), np.ones_like(q)), -1)
		self.put(x0, y0, x1 - x0, np.arange(len(q)), np.full(len(q), 0.6 * R, np.float32), n / np.linalg.norm(n, axis=-1, keepdims=True), _mix(wood, _linear(TREES[kind][2]), rim),
			np.full(len(q), 0.03), 1 - 0.5 * crack, np.ones(len(q)), cover)

	def leaf(self, x: float, y: float, way: float, size: float, shape: str, rng):
		"""A leaf from its stalk at (x, y), folded along its midrib; `needles` is one tuft."""
		if shape == 'needles':
			for a in np.linspace(-0.75, 0.75, 9) + rng.uniform(-0.12, 0.12, 9):
				self._blade(x, y, way + a, size * rng.uniform(0.8, 1.15), 0.035, 'needles', rng)
			return
		self._blade(x, y, way, size * (1.15 if shape == 'lobed' else 1.0), 0.33 if shape == 'lobed' else 0.27, shape, rng)

	def _blade(self, x: float, y: float, way: float, size: float, wide: float, shape: str, rng):
		m = int(size * 1.15) + 2
		x0, y0, x1, y1 = max(int(x) - m, 0), max(int(y) - m, 0), min(int(x) + m + 1, self.shape[1]), min(int(y) + m + 1, self.shape[0])
		if x0 >= x1 or y0 >= y1:
			return
		yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5
		dx, dy = (xx - x).ravel(), (yy - y).ravel()
		a, b = (dx * np.cos(way) + dy * np.sin(way)) / size, (dy * np.cos(way) - dx * np.sin(way)) / size
		b = b - 0.10 * a * a * (1 if rng.random() < 0.5 else -1)
		t = np.clip((a - 0.12) / 0.88, 0, 1)
		half = wide * np.sqrt(np.clip(np.sin(np.pi * t ** (1.15 if shape == 'lobed' else 0.72)), 0, 1))
		if shape == 'lobed':
			half = half * (0.76 + 0.24 * np.sin(2 * np.pi * (3.3 * (t - 0.55 * np.abs(b)) - 0.18)))
		half = np.maximum(half, 0.6 * self.fine / size) if shape == 'needles' else np.where(a < 0.14, 0.022, half)
		cover = np.clip((half - np.abs(b)) * size + 0.5, 0, 1) * (a > 0) * (a < 1)
		fold = np.where(b > 0, 0.42, -0.42) * (1 - 0.8 * np.exp(-np.abs(b) * size / max(0.02 * size, 0.6))) + 0.13 * np.sin(34 * (t - 0.8 * np.abs(b)))
		n = np.stack((-np.sin(way) * fold, np.cos(way) * fold, np.ones_like(a)), -1)
		vein = np.exp(-(b * size / max(0.022 * size, 0.6)) ** 2)
		low, high = ('#2f5a34', '#6d9a55') if shape == 'needles' else ('#2f5a1e', '#74a03c')
		colour = _mix(_linear(low), _linear(high), 0.30 + 0.35 * t + 0.35 * vein + rng.uniform(-0.2, 0.2))
		self.top += 0.02 * size
		self.put(x0, y0, x1 - x0, np.arange(len(a)), np.full(len(a), self.top, np.float32), n / np.linalg.norm(n, axis=-1, keepdims=True), colour,
			np.full(len(a), 0.12), np.ones(len(a)), np.ones(len(a)), cover)


def _cut_out(pile, distance, depth: float, front, wall, rounded: float = 0.09):
	"""A letter cut out of something `depth` samples thick, its front at height 0. `distance` is to the outline (inside < 0). `front(pick)` gives the relief
	(samples), colour and shine of the front at flat indices, `wall(pick, back, side)` the same for the cut sides, `back` 0..1 of the way back."""
	h, w = pile.shape
	inside = distance < 0.5
	gy, gx = np.gradient(nd.gaussian_filter(distance, 1.5))
	pick = np.flatnonzero(inside)
	relief, colour, shine = front(pick)
	sheet = np.zeros(pile.shape, np.float32)
	sheet.ravel()[pick] = relief
	py, px_ = np.gradient(nd.gaussian_filter(sheet, 0.6))
	open_, lit = _shaded(sheet, inside, pile.toward, max(1.2, 0.035 * depth))
	turn = 0.9 * smoothstep(-rounded * depth, 0.0, distance).ravel()[pick]             # a small rounded edge
	nx, ny = gx.ravel()[pick] * turn - np.clip(px_.ravel()[pick], -2, 2), gy.ravel()[pick] * turn - np.clip(py.ravel()[pick], -2, 2)
	normal = np.stack((nx, ny, np.ones_like(nx)), -1)
	normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
	# the sides we see hang down and to the left of the front
	way, steps = VIEW * 0.42 * depth, max(int(0.42 * depth), 4)
	back = np.full(pile.shape, 9.0, np.float32)
	for t in np.linspace(1, 0, steps + 1):
		there = nd.shift(distance, (way[1] * t, way[0] * t), order=1, mode='nearest') < 0
		back[there] = t
	side = np.flatnonzero((back < 2) & ~inside)
	if len(side):
		b = back.ravel()[side]
		yy, xx = side // w - way[1] * b, side % w - way[0] * b
		ox, oy = (nd.map_coordinates(g, (yy, xx), order=1, mode='nearest') for g in (gx, gy))
		n = np.stack((ox, oy, np.full(len(side), 0.12, np.float32)), -1)
		n /= np.linalg.norm(n, axis=-1, keepdims=True)
		_, scolour, sshine = wall(side, b, (yy, xx))
		pile.put(0, 0, w, side, -b * depth, n, scolour, sshine, 1 - 0.35 * b, np.ones(len(side)), np.ones(len(side)))
	pile.put(0, 0, w, pick, relief, normal, colour, shine, open_.ravel()[pick], lit.ravel()[pick], np.clip(0.5 - distance.ravel()[pick], 0, 1))
	if len(side):      # the front's soft edge lies on the side behind it
		pile.alpha.ravel()[pick] = np.maximum(pile.alpha.ravel()[pick], np.where(back.ravel()[pick] < 2, np.where(nd.binary_dilation(back < 2, iterations=1).ravel()[pick], pile.alpha.ravel()[pick], 0), 0))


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
			tip = pts[-1] if br['junctions'][0] else pts[0]
			if length < 0.45 * S or _sample(inside, float(tip[0]), float(tip[1])) < 0.7 * S:
				continue   # a spur into a corner narrows to nothing; the short arm and foot of a 4 do not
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


# -- planed wood ---------------------------------------------------------------------------------------------------------------------------

class _Boards:
	"""Solid wood that a letter is cut from: boards side by side with the grain running up. Every place in it, on the front or in a cut side, is looked
	up in the tree the board came from: how old the tree was when it grew there (`age`), which gives rings, arches, knots and end grain alike."""

	def __init__(self, rng, width: float, height: float, unit: float, fine: float, kind: str, knots: float):
		self.fine, self.kind, self.wide = fine, kind, 0.46 * unit
		self.shift = rng.uniform(0, self.wide)
		self.rings = {'pine': 0.040, 'oak': 0.026, 'walnut': 0.030, 'cherry': 0.024, 'birch': 0.030}.get(kind, 0.026) * unit
		self.rings = max(self.rings, 3.2 * fine)
		self.boards = []
		for i in range(int((width + self.shift) / self.wide) + 2):
			seed, board = int(rng.integers(1 << 30)), {}
			board['heart'] = (rng.uniform(-0.25, 0.25) * self.wide, rng.uniform(0.25, 0.9) * self.wide)
			board['lean'] = rng.choice((-1, 1)) * rng.uniform(0.10, 0.22)
			board['shade'], board['seed'], board['mid'] = rng.normal(0, 0.09), seed, rng.uniform(0.2, 0.8) * height
			board['knots'] = [(rng.uniform(-0.34, 0.34) * self.wide, y + rng.uniform(-0.2, 0.2) * unit, unit * rng.uniform(0.026, 0.055) * (1.15 if kind == 'pine' else 1), rng.random() < 0.35)
				for y in np.arange(rng.uniform(0, 0.8) * unit, height, 0.80 * unit) if rng.random() < 1.3 * knots]
			self.boards.append(board)

	def at(self, x, y, deep, light=None):
		"""The wood at (x, y), `deep` samples behind the front: colour, how high the grain stands (0..1), and how far to the seam between two boards."""
		x, y = np.asarray(x, np.float32), np.asarray(y, np.float32)
		deep = np.broadcast_to(np.asarray(deep, np.float32), x.shape)
		colour, grain, seam = np.zeros(x.shape + (3,), np.float32), np.zeros(x.shape, np.float32), np.zeros(x.shape, np.float32)
		number = np.floor((x + self.shift) / self.wide).astype(int)
		for i in np.unique(number):
			on = number == i
			board = self.boards[int(np.clip(i, 0, len(self.boards) - 1))]
			across = x[on] + self.shift - (i + 0.5) * self.wide
			colour[on], grain[on] = self._board(board, across, y[on], deep[on], light)
			seam[on] = 0.5 * self.wide - np.abs(across)
		return colour, grain, seam

	def _board(self, board, x, y, deep, light):
		rng, unit, fine = np.random.default_rng(board['seed']), self.wide / 0.46, self.fine
		early, late, heart = (0.52 * _linear(c) for c in TREES[self.kind][3])       # a flat front takes all the sun
		# the tree's own crookedness: everything is looked up at the place it had before it bent
		bow = 0.040 * unit * _noise_at(rng, y, x, 0.85 * unit, 0.9 * unit) + 0.006 * unit * _noise_at(rng, y, x, 0.26 * unit, 0.20 * unit)
		hx, hd = board['heart']
		dx, dz = x - hx - bow, deep + hd + board['lean'] * (y - board['mid']) + 0.030 * unit * _noise_at(rng, y, x, 0.5 * unit, 0.5 * unit)
		radius = np.hypot(dx, dz)
		way = np.arctan2(dx, dz)
		radius = radius * (1 + 0.05 * np.sin(2 * way + 1.0) + 0.03 * np.sin(5 * way + 0.0008 * y))
		years = stem = radius / self.rings
		dark = np.zeros(x.shape, np.float32)
		rim = np.zeros(x.shape, np.float32)
		slope = np.zeros(x.shape, np.float32)
		for kx, ky, wide, dead in board['knots']:
			# a branch is a second tree that grew at right angles, slower; the two ages melt into each other (after Larsson et al. 2022)
			ax, ay = x - kx + 0.25 * deep, (y - ky + 0.35 * deep) / 1.18
			q = np.hypot(ax, ay)
			turn = np.arctan2(ay, ax)
			q = q * (1 + 0.08 * np.sin(2 * turn + ky) + 0.05 * np.sin(3 * turn + 2 * ky)) + 0.05 * wide * _noise_at(rng, ax, ay, 0.5 * wide, 0.5 * wide, 2)
			near = float(np.hypot(kx - hx, hd + board['lean'] * (ky - board['mid']))) / self.rings
			branch = q / wide * max(near, 1.0)
			a, b = np.maximum(stem / max(near, 1.0), 1e-3), np.maximum(branch / max(near, 1.0), 1e-3)
			d = a - b
			k = 1.75 * d / (0.3 + np.abs(d)) + 3.25
			joined = np.exp(-np.log(np.exp(-np.clip(k * np.log(a), -40, 40)) + np.exp(-np.clip(k * np.log(b), -40, 40))) / k)
			pull = (joined - np.minimum(a, b)) * max(near, 1.0)
			years = np.minimum(years, branch) + pull
			dark = np.maximum(dark, 0.75 * smoothstep(1.20, 0.85, q / wide) + 0.45 * smoothstep(0.7, 0.0, q / wide) + 0.35 * np.exp(-(q / wide / 1.7) ** 2))
			rim = np.maximum(rim, np.exp(-((q / wide - 1.0) / (0.10 if dead else 0.16)) ** 2) * (1.0 if dead else 0.35))
			slope += 0.9 * (ax / wide) * (ay / wide) * np.exp(-(q / wide / 1.8) ** 2)
		grown = years + 0.55 * _noise_at(rng, years, np.zeros_like(years), 2.6, 1.0) + 0.06 * _noise_at(rng, y, x, 0.30 * unit, 2.0 * fine)
		saw = grown - np.floor(grown)
		dense = smoothstep(0.30, 0.86, saw) * (1 - smoothstep(0.94, 1.0, saw))
		year = np.floor(grown).astype(int)
		strong = rng.uniform(0.45, 1.0, 512)[year % 512]
		dense = dense * strong * (1 - 0.55 * np.clip(dark, 0, 1))
		contrast = {'pine': 0.92, 'oak': 0.95, 'walnut': 0.85, 'cherry': 0.60, 'birch': 0.42}.get(self.kind, 0.7)
		fibre = _noise_at(rng, y, x + bow, 0.30 * unit, max(0.0045 * unit, fine), 2)
		broad = _noise_at(rng, y, x + bow, 0.9 * unit, 0.06 * unit, 2)
		# one dye, more or less of it: light^density keeps the hue of real wood
		much = contrast * dense + 0.14 * fibre + 0.12 * broad + board['shade'] + 0.18
		inner = smoothstep(9.0, 4.0, stem) * (0.8 if self.kind in ('cherry', 'walnut') else 0.35)
		colour = early * (late / early) ** np.clip(much, -0.4, 1.5)[:, None]
		colour = _mix(colour, colour * heart / late * 0.9 + 0.1 * heart, inner)
		grain = 0.35 + 0.55 * dense + 0.10 * fibre
		if self.kind in ('oak', 'walnut'):       # open pores, short fine dashes, in oak in the wood of spring
			pore = _noise_at(rng, y, x + bow, 0.030 * unit, max(0.0016 * unit, 0.55 * fine))
			pore = smoothstep(0.75, 1.5, pore + (0.9 * np.exp(-((saw - 0.10) / 0.16) ** 2) - 0.35 if self.kind == 'oak' else -0.05))
			colour, grain = colour * (1 - 0.30 * pore)[:, None], grain - 0.35 * pore
		if self.kind == 'oak':                   # and rays: pale flecks
			fleck = smoothstep(1.25, 1.7, _noise_at(rng, y, x, 0.040 * unit, 0.012 * unit))
			colour = _mix(colour, early * 1.12, 0.40 * fleck)
		if self.kind == 'drift':
			crack = smoothstep(1.35, 1.8, _noise_at(rng, y, x + bow, 0.55 * unit, 0.010 * unit) + 0.3 * _noise_at(rng, y, x, 0.3 * unit, 0.2 * unit))
			colour, grain = colour * (1 - 0.75 * crack)[:, None], grain - 1.2 * crack
		colour = colour * np.exp(-np.minimum(dark, 1.2)[:, None] * np.array((0.55, 0.95, 1.30), np.float32) * (0.75 if self.kind != 'walnut' else 0.5))
		colour = colour * (1 - 0.62 * np.clip(rim, 0, 1))[:, None]
		if light is not None:                    # the sheen that moves over planed wood: bright where the fibres lie square to the light
			figure = 0.30 * _noise_at(rng, y, x, 0.055 * unit, 0.30 * unit) * (1.0 if self.kind in ('cherry', 'birch') else 0.45)
			tilt = slope + figure
			sheen = np.exp(-((tilt + 0.25 * light) / 0.42) ** 2)
			colour = colour * (0.86 + 0.30 * sheen)[:, None]
		return colour, grain


def _lumber(canvas, pile, distance, px: float, S: float, kind: str, bark: float, knots: float):
	"""The letter sawn out of glued boards and planed, with a small rounded edge."""
	h, w = pile.shape
	depth = 0.20 * px
	rng = canvas.rng(62)
	wood = _Boards(canvas.rng(60), w, h, px, pile.fine, kind, knots)

	def front(pick):
		colour, grain, seam = wood.at(pick % w, pick // w, 0.0, light=float(pile.toward[1]))
		x, y = (pick % w).astype(np.float32), (pick // w).astype(np.float32)
		gap = np.exp(-(seam / max(0.0026 * px, 0.7 * pile.fine)) ** 2)
		eased = np.exp(-seam / (0.011 * px))                                          # the boards' edges are taken off a little
		deep = 0.010 * px * bark * (1.8 if kind == 'drift' else 0.85)
		planed = 0.0016 * px * _noise_at(rng, y, x, 0.10 * px, 0.16 * px) + 0.0045 * px * _noise_at(rng, y, x, 0.45 * px, 0.22 * px)      # no plane leaves it dead flat
		dent = smoothstep(1.75, 2.3, _noise_at(rng, y, x, 0.045 * px, 0.035 * px))
		worn = 1 + 0.07 * _noise_at(rng, y, x, 0.5 * px, 0.3 * px, 2)
		return (deep * (grain - 0.6) + planed - 0.006 * px * gap - 0.005 * px * eased - 0.006 * px * dent, colour * ((1 - 0.55 * gap) * (1 - 0.12 * dent) * worn)[:, None],
			np.full(len(pick), 0.02 if kind == 'drift' else 0.09, np.float32))

	def wall(pick, back, where):
		colour, grain, _ = wood.at(where[1], where[0], back * depth)
		return grain, colour * 1.45, np.full(len(pick), 0.03, np.float32)

	_cut_out(pile, distance, depth, front, wall, 0.17)


def _straights(line, loop: bool, slack: float):
	"""The stations that cut a line into pieces, each within `slack` of straight."""
	def split(a, b):
		if b - a < 3:
			return []
		way = line[b] - line[a]
		way = way / (np.hypot(*way) + 1e-6)
		off = np.abs((line[a:b + 1] - line[a]) @ np.array((-way[1], way[0])))
		i = a + int(off.argmax())
		return [] if off.max() < slack else [*split(a, i), i, *split(i, b)]
	last = len(line) - 1
	if not loop:
		return [0, *split(0, last), last]
	half = int(np.hypot(*(line - line[0]).T).argmax())
	return [0, *split(0, half), half, *split(half, last), last]


def _planks(canvas, pile, strokes, dots, inside, px: float, S: float, kind: str, bark: float, knots: float, thick: float, peeled: bool = False):
	"""The letters knocked together from planks: one for each straight stroke, a few short ones round a bend, lapped over each other and nailed."""
	rng = canvas.rng(70)
	boards = []        # (from, to, half its width)
	for stroke in strokes:
		line = stroke['pts']
		wide = nd.map_coordinates(inside, line[:, ::-1].T - 0.5, order=1, mode='nearest')
		R = float(np.clip(np.median(wide), 0.6 * S, 1.3 * S)) * 0.94 * thick
		if stroke['loop']:
			line = np.roll(line, -int(line[:, 1].argmin()), 0)
			line = np.vstack((line, line[:1]))
		at = _straights(line, stroke['loop'], 0.40 * R)
		if not stroke['loop']:      # no stub of a plank at an end
			while len(at) > 2 and at[1] - at[0] < 2.2 * R:
				del at[1]
			while len(at) > 2 and at[-1] - at[-2] < 2.2 * R:
				del at[-2]
		ways = [(line[b] - line[a]) / (np.hypot(*(line[b] - line[a])) + 1e-6) for a, b in zip(at, at[1:])]
		over_ = lambda i, j: 0.16 * R + R * np.tan(0.5 * min(np.arccos(np.clip(ways[i] @ ways[j], -1, 1)), 1.7))       # so far on that the outer corner closes
		for i, (a, b) in enumerate(zip(at, at[1:])):
			before = over_(i - 1, i) if i or stroke['loop'] else (0.0 if stroke['free'][0] else 0.5 * R)
			after = over_(i, (i + 1) % len(ways)) if i < len(ways) - 1 or stroke['loop'] else (0.0 if stroke['free'][1] else 0.5 * R)
			A, B = line[a] - ways[i] * before, line[b] + ways[i] * after
			many = max(int(round(np.hypot(*(B - A)) / (4.2 * R))), 1) if peeled else 1            # no piece of bark comes off that long
			cuts = np.clip((np.arange(many + 1) + rng.uniform(-0.2, 0.2, many + 1) * (np.arange(many + 1) % many > 0)) / many, 0, 1) if many > 1 else (0, 1)
			for u, v in zip(cuts, cuts[1:]):
				boards.append((A + (B - A) * u - ways[i] * (0.35 * R if u > 0 else 0), A + (B - A) * v + ways[i] * (0.35 * R if v < 1 else 0), R))
	for x, y in dots:
		R = float(np.clip(_sample(inside, float(x), float(y)), 0.6 * S, 2 * S)) * 0.94 * thick
		boards.append((np.array((x - R, y)), np.array((x + R, y)), R))
	order = rng.permutation(len(boards))
	laid = []
	for number in order:
		A, B, R = boards[number]
		spots = A + (B - A) * np.linspace(0, 1, 24)[:, None]
		taken = {level for other, level, wide in laid if cKDTree(other).query(spots)[0].min() < 0.8 * (R + wide)}
		level = next(i for i in range(len(boards) + 1) if i not in taken)
		laid.append((spots, level, R))
		(_peel if peeled else _plank)(pile, A, B, R * rng.uniform(0.93, 1.05), level, np.random.default_rng((canvas.seed, 71, int(number))), px, kind, bark, knots)


def _plank(pile, A, B, R: float, level: int, rng, px: float, kind: str, bark: float, knots: float):
	"""One rough-sawn plank from A to B, `R` to each side of the line between."""
	fine, thick = pile.fine, 0.46 * R
	lean = np.radians(rng.normal(0, 1.1))
	middle, half = 0.5 * (A + B), 0.5 * float(np.hypot(*(B - A)))
	t = (B - A) / (2 * half + 1e-6)
	t = np.array((t[0] * np.cos(lean) - t[1] * np.sin(lean), t[1] * np.cos(lean) + t[0] * np.sin(lean)), np.float32)
	if t[1] < 0 or (t[1] == 0 and t[0] < 0):
		t = -t
	side = np.array((-t[1], t[0]), np.float32)
	half += rng.uniform(-0.03, 0.07) * R
	reach = np.abs(t) * half + np.abs(side) * R + thick + 4
	x0, y0 = (max(int(middle[i] - reach[i]), 0) for i in (0, 1))
	x1, y1 = (min(int(middle[i] + reach[i]) + 2, pile.shape[1 - i]) for i in (0, 1))
	if x1 - x0 < 3 or y1 - y0 < 3:
		return
	yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5
	h, w = yy.shape
	along = (xx - middle[0]) * t[0] + (yy - middle[1]) * t[1]
	across = (xx - middle[0]) * side[0] + (yy - middle[1]) * side[1]
	wear = lambda size, much: much * R * _noise_at(rng, along.ravel(), np.sign(across).ravel() * 9 * R, size * R, 3 * R, 2).reshape(h, w)
	ends = 0.022 * R * _noise_at(rng, across.ravel(), np.sign(along).ravel() * 9 * R, 0.13 * R, 3 * R, 2).reshape(h, w)
	skew = across * np.tan(np.where(along > 0, rng.normal(0, 0.05), rng.normal(0, 0.05)))          # nobody saws quite square
	du, dv = np.abs(along + skew) - half + ends, np.abs(across) - R + wear(0.9, 0.018) + wear(0.16, 0.007)
	corner = 0.07 * R
	distance = np.hypot(np.maximum(du + corner, 0), np.maximum(dv + corner, 0)) + np.minimum(np.maximum(du, dv) + corner, 0) - corner
	own = _Pile((h, w), fine, pile.toward)
	wood = _Boards(rng, 1.0, 2 * half + R, px, fine, kind, 0.8 * knots)
	tree = wood.boards[0]
	tree['shade'] = rng.normal(0, 0.16)
	nails = [(e * (half - rng.uniform(0.34, 0.46) * R), v * R * rng.uniform(0.42, 0.56)) for e in (-1, 1) for v in (-1, 1)]
	size = max(0.085 * R, 1.3 * fine)
	light = float(pile.toward @ np.array((*side, 0.0), np.float32))
	splits = [(e, rng.uniform(-0.7, 0.7) * R, rng.uniform(0.5, 1.7) * R) for e in (-1, 1) for _ in range(int(rng.integers(0, 3)))]

	def front(pick):
		u, v = along.ravel()[pick], across.ravel()[pick]
		colour, grain = wood._board(tree, v, u + half, np.zeros_like(u), light)
		cup = 0.045 * R * (v / R) ** 2 + 0.030 * R * _noise_at(rng, u, v, 2.6 * R, 1.6 * R)               # it has warped a little as it dried
		saw = 0.0022 * R * np.sin((u + 0.10 * R * (v / R) ** 2) * 2 * np.pi / max(0.085 * R, 3 * fine)) * smoothstep(-0.5, 0.8, _noise_at(rng, u, v, 1.6 * R, 1.2 * R))
		relief = 0.055 * R * bark * (1.6 if kind == 'drift' else 1.0) * (grain - 0.6) + cup + saw
		dirt = smoothstep(-0.20 * R, 0.0, distance.ravel()[pick]) * (0.5 + 0.5 * np.clip(_noise_at(rng, u, v, 0.8 * R, 0.4 * R, 2), -1, 1))
		colour = colour * (1 - 0.30 * dirt)[:, None]
		for e, at, long in splits:
			from_end = half - e * u
			gap = np.abs(v - at - 0.05 * R * _noise_at(rng, u, np.zeros_like(u), 0.5 * R, 1.0)) / max(0.020 * R, 0.8 * fine)
			gap = np.exp(-gap ** 2) * smoothstep(long, 0.35 * long, from_end)
			relief, colour = relief - 0.12 * R * gap, colour * (1 - 0.75 * gap)[:, None]
		for nu, nv in nails:
			q = np.hypot(u - nu, v - nv) / size
			rust = np.exp(-(((u - nu) / 3.4) ** 2 + (v - nv) ** 2) / (1.25 * size) ** 2)
			colour = _mix(colour, colour * np.array((0.42, 0.30, 0.24), np.float32), 0.75 * rust)
			head = smoothstep(1.08, 0.92, q)
			relief = relief - 0.35 * size * np.exp(-((q - 1.15) / 0.28) ** 2) + head * 0.30 * size * np.sqrt(np.clip(1.15 - q * q, 0, 1))
			colour = _mix(colour, _linear('#5d5b5a') * (1 + 0.25 * grain - 0.15)[:, None], head)
		shine = np.full(len(pick), 0.02, np.float32)
		for nu, nv in nails:
			shine[np.hypot(u - nu, v - nv) < size] = 0.5
		return relief, colour, shine

	def wall(pick, back, where):
		x, y = where[1] + x0 + 0.5, where[0] + y0 + 0.5
		u, v = (x - middle[0]) * t[0] + (y - middle[1]) * t[1], (x - middle[0]) * side[0] + (y - middle[1]) * side[1]
		colour, grain = wood._board(tree, v, u + half, back * thick, None)
		rough = _noise_at(rng, u + v, back * thick, 0.05 * R, 0.10 * R)
		return grain, colour * (1.25 + 0.12 * rough)[:, None], np.full(len(pick), 0.02, np.float32)

	_cut_out(own, distance, thick, front, wall, 0.16)
	pick = np.flatnonzero(own.alpha > 0.02)
	flat = lambda a: a.reshape(-1, *a.shape[2:])[pick]
	pile.put(x0, y0, w, pick, flat(own.z) + (level - 0.6) * thick, *(flat(a) for a in (own.normal, own.colour, own.shine, own.open, own.lit, own.alpha)))


def _peel(pile, A, B, R: float, level: int, rng, px: float, kind: str, bark: float, knots: float):
	"""One piece of bark that has come off a trunk: arched as the trunk was, torn all round, thin, its edges curling up so that the inside shows."""
	fine, thick, arch = pile.fine, 0.24 * R, 0.85 * R
	R = R * 1.06
	lean = np.radians(rng.normal(0, 3.0))
	middle, half = 0.5 * (A + B), 0.5 * float(np.hypot(*(B - A))) + rng.uniform(0.0, 0.14) * R
	t = (B - A) / (np.hypot(*(B - A)) + 1e-6)
	t = np.array((t[0] * np.cos(lean) - t[1] * np.sin(lean), t[1] * np.cos(lean) + t[0] * np.sin(lean)), np.float32)
	side = np.array((-t[1], t[0]), np.float32)
	reach = np.abs(t) * half + np.abs(side) * R + 0.3 * R + thick + 4
	x0, y0 = (max(int(middle[i] - reach[i]), 0) for i in (0, 1))
	x1, y1 = (min(int(middle[i] + reach[i]) + 2, pile.shape[1 - i]) for i in (0, 1))
	if x1 - x0 < 3 or y1 - y0 < 3:
		return
	yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5
	h, w = yy.shape
	along = (xx - middle[0]) * t[0] + (yy - middle[1]) * t[1]
	across = (xx - middle[0]) * side[0] + (yy - middle[1]) * side[1]
	u_, v_ = along.ravel(), across.ravel()
	noise = lambda a, b, long, wide, octaves=1: _noise_at(rng, a, b, max(long, fine), max(wide, fine), octaves).reshape(h, w)
	# it tears along its fibres: long shallow bites out of the sides, deep teeth at the ends
	flank = R * (0.085 * noise(u_, np.sign(v_) * 9 * R, 1.1 * R, 3 * R, 2) + 0.030 * noise(u_, np.sign(v_) * 9 * R, 0.16 * R, 3 * R, 2))
	teeth = R * (0.13 * noise(v_, np.sign(u_) * 9 * R, 0.42 * R, 3 * R, 2) + 0.07 * noise(v_, np.sign(u_) * 9 * R, 0.10 * R, 3 * R, 2))
	du, dv = np.abs(along) - half + teeth, np.abs(across) - R * (1 - 0.10 * smoothstep(0.4 * half, half, np.abs(along))) + flank
	corner = 0.30 * R
	distance = np.hypot(np.maximum(du + corner, 0), np.maximum(dv + corner, 0)) + np.minimum(np.maximum(du, dv) + corner, 0) - corner
	own = _Pile((h, w), fine, pile.toward)
	outer, inner = [_linear(c) for c in {'birch': ('#c98f5e', '#8a5836'), 'cherry': ('#a4553a', '#5a2c22'), 'drift': ('#a0968a', '#6a6259'), 'pine': ('#b06a42', '#5e3422')}.get(kind, ('#9a6c4a', '#523828'))]
	curl = [rng.uniform(0.2, 1.0) for _ in range(4)]            # how much each side and each end has curled up
	tone, twist, deep = rng.uniform(0.82, 1.14), rng.uniform(-0.10, 0.10), 0.34 * TREES[kind][1] * bark / 0.7

	def front(pick):
		u, v, d = u_[pick], v_[pick], -distance.ravel()[pick]
		height, colour, shine = _bark(kind, rng, u + 40 * R, 1.1 * v, R, fine)
		lift = np.where(np.abs(v) / R > np.abs(u) / half, np.where(v > 0, curl[0], curl[1]), np.where(u > 0, curl[2], curl[3]))
		lift = lift * (0.6 + 0.5 * _noise_at(rng, u, v, 0.9 * R, 0.9 * R))
		lip = np.exp(-d / (0.10 * R)) * np.clip(lift, 0, 1.2)
		relief = arch * np.sqrt(np.clip(1 - (0.86 * v / R) ** 2, 0, 1)) + twist * u * v / R + 0.07 * R * _noise_at(rng, u, v, 1.7 * R, 0.8 * R, 2) + deep * R * (height - 0.6) * smoothstep(0.0, 0.12 * R, d) + 0.24 * R * lip
		torn = smoothstep((0.03 + 0.09 * np.clip(lift, 0, 1)) * R, 0.0, d - 0.020 * R * _noise_at(rng, u, v, 0.25 * R, 0.10 * R, 2))
		fibre = _noise_at(rng, u, v, 0.7 * R, 0.04 * R, 2)
		colour = _mix(colour * tone, _mix(inner, outer, 0.55 + 0.30 * fibre), torn)
		return relief, colour, shine * (1 - torn)

	def wall(pick, back, where):
		x, y = where[1] + x0 + 0.5, where[0] + y0 + 0.5
		along_ = (x - middle[0]) * (t[0] + side[0]) + (y - middle[1]) * (t[1] + side[1])
		layer = _noise_at(rng, back * thick, along_, 0.05 * R, 1.2 * R, 2)
		return layer, _mix(inner, outer, 0.35 + 0.35 * layer - 0.25 * back), np.zeros(len(pick), np.float32)

	_cut_out(own, distance, thick, front, wall, 0.05)
	pick = np.flatnonzero(own.alpha > 0.02)
	flat = lambda a: a.reshape(-1, *a.shape[2:])[pick]
	pile.put(x0, y0, w, pick, flat(own.z) + (level - 0.9) * 0.42 * R, *(flat(a) for a in (own.normal, own.colour, own.shine, own.open, own.lit, own.alpha)))


def _slab(canvas, pile, distance, px: float, S: float, kind: str, bark: float):
	"""The letter broken out of the bark of a thick old trunk."""
	h, w = pile.shape
	depth, scale = 0.19 * px, {'drift': 0.085, 'oak': 0.215, 'walnut': 0.20, 'pine': 0.150}.get(kind, 0.15) * px
	rng = canvas.rng(61)
	yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
	sheet = np.zeros(pile.shape, np.float32)
	near = np.flatnonzero(distance < 0.6 * S)
	up, over_ = yy.ravel()[near], xx.ravel()[near]
	flow = over_ + 0.34 * scale * _noise_at(rng, up, over_, 3.2 * scale, 2.4 * scale) + 0.16 * up       # the furrows lean and wander
	height, colour, shine = _oak(rng, up, flow, scale, pile.fine, kind == 'walnut', 3.6) if kind in ('oak', 'walnut') else _bark(kind, rng, up, flow, scale, pile.fine)
	bulge = 0.10 * _noise_at(rng, up, flow, 2.6 * scale, 0.9 * scale, 2)
	colour = colour * np.clip(1 + 0.16 * _noise_at(rng, up, flow, 2.0 * scale, 1.1 * scale, 2), 0.6, 1.4)[:, None]
	deep = TREES[kind][1] * bark / 0.7
	sheet.ravel()[near] = height
	# it breaks along its furrows and between its flakes, so the outline is not smooth
	ragged = distance + 0.10 * S * (0.62 - nd.gaussian_filter(sheet, 0.012 * px)) * min(deep, 1.3) + 0.018 * S * nd.gaussian_filter(rng.standard_normal(pile.shape), 0.010 * px) * 0.035 * px
	table = np.zeros(h * w, np.int64)
	table[near] = np.arange(len(near))
	inner = [_linear(c) for c in {'birch': ('#c98f5e', '#8a5836'), 'cherry': ('#a4553a', '#5a2c22'), 'drift': ('#a0968a', '#6a6259')}.get(kind, ('#8a6246', '#4c3628'))]

	def front(pick):
		at = table[pick]
		return 0.42 * scale * deep * (height[at] - 0.6) + scale * bulge[at], colour[at], shine[at]

	def wall(pick, back, where):
		layer = _noise_at(rng, back * depth + 0.03 * px * _noise_at(rng, where[0], where[1], 0.10 * px, 0.10 * px), where[1] + where[0], max(0.012 * px, pile.fine), 0.22 * px, 2)
		fibre = _noise_at(rng, back * depth, where[1] + 0.6 * where[0], 0.05 * px, max(0.004 * px, pile.fine), 2)
		return layer, _mix(inner[1], inner[0], 0.40 + 0.24 * layer + 0.25 * back + 0.30 * fibre), np.zeros(len(pick), np.float32)

	_cut_out(pile, ragged, depth, front, wall)


# -- laying it out -------------------------------------------------------------------------------------------------------------------------

def _crook(pts, rng, amount: float, S: float):
	"""The line, crooked as a branch is: long bows and a few sharper turns, nearly still at its ends."""
	n = len(pts)
	if n < 4 or amount <= 0:
		return pts
	t = np.arange(n) / S
	way = np.gradient(pts, axis=0)
	way /= np.hypot(way[:, 0], way[:, 1])[:, None] + 1e-6
	off = sum(rng.uniform(0.4, 1) * np.sin(t * rng.uniform(0.6, 1.5) * w + rng.uniform(0, 6.3)) / w for w in (1.0, 2.3))
	spots = np.arange(-1, t[-1] + 2, 1.3) + rng.uniform(-0.4, 0.4)
	off = off + 0.55 * gaussian_filter1d(np.interp(t, spots, rng.uniform(-1, 1, len(spots))), 0.12 * S, mode='nearest')
	off = off * amount * S * np.clip(np.minimum(np.arange(n), n - 1 - np.arange(n)) / (1.5 * S), 0.25, 1)
	return pts + np.stack((-way[:, 1], way[:, 0]), -1) * off[:, None]


def _knots(rng, how_many: float, length: float, R: float, S: float, plain: bool):
	made = []
	for _ in range(int(rng.poisson(how_many * length / (5.2 * S)))):
		knot = (rng.uniform(1.8 * R, max(length - 1.8 * R, 1.9 * R)), rng.uniform(-0.75, 0.75) * R, R * rng.uniform(0.20, 0.36), not plain and rng.random() < 0.3)
		if all(abs(knot[0] - other[0]) > 1.7 * R for other in made):
			made.append(knot)
	return made


def _grow(P, w, rng, S: float, bend: float, loop: bool, still):
	"""A stroke as a tree would grow it, from its thick end: nearly straight from one node to the next, turning a little at each and thinner after it.
	Returns the line, its radii and the nodes, `(station, side)`, where `side` is the outside of the turn and where a side branch goes. A `still` end stays."""
	n, much = len(P), bend / 0.4
	spots = [0.0]
	while spots[-1] < n - 1:
		spots.append(spots[-1] + rng.uniform(1.9, 3.3) * S)
	spots = np.asarray(spots) * (n - 1) / spots[-1] if len(spots) > 2 else np.array((0.0, n - 1.0))
	way = np.stack([gaussian_filter1d(np.gradient(P[:, i]), 0.5 * S, mode='nearest') for i in (0, 1)], -1)
	way /= np.hypot(way[:, 0], way[:, 1])[:, None] + 1e-6
	at = spots.astype(int)
	hand = rng.choice((-1, 1))
	off = np.array([hand * (-1) ** i * rng.uniform(0.10, 0.30) for i in range(len(at))]) * S * much
	for e, still_ in zip((0, -1), still):
		off[e] *= 0.0 if still_ else 0.5
	joints = P[at] + np.stack((-way[at, 1], way[at, 0]), -1) * off[:, None]
	s = np.arange(n)
	straight = np.stack([np.interp(s, spots, joints[:, i]) for i in (0, 1)], -1)
	curved = P + np.stack((-way[:, 1], way[:, 0]), -1) * np.interp(s, spots, off)[:, None]
	line = curved + (straight - curved) * min(0.75 * much, 1.0) * (0.45 if loop else 1.0)
	line = np.stack([gaussian_filter1d(line[:, i], 0.26 * S, mode='nearest') for i in (0, 1)], -1)
	taper = np.interp(s / max(n - 1, 1), (0, 1), (1.24, 0.90))
	nodes = []
	for i in range(1, len(at) - 1):
		a, b = joints[i] - joints[i - 1], joints[i + 1] - joints[i]
		nodes.append((int(at[i]), -float(np.sign(a[0] * b[1] - a[1] * b[0])) or 1.0))
		taper = taper * (1 - 0.055 * smoothstep(-0.3 * S, 0.5 * S, s - at[i])) * (1 + 0.10 * np.exp(-((s - at[i]) / (0.55 * S)) ** 2))
	line = _resample(line.astype(np.float32), 1.0)
	taper = np.maximum(taper, 0.80)
	scale = (len(line) - 1) / max(n - 1, 1)
	r = np.interp(np.arange(len(line)) / scale, s, w * taper).astype(np.float32)
	return line, r, [(int(i * scale), side) for i, side in nodes]


def _limbs(canvas, stroke, number: int, wide, inside, S: float, kind: str, bend: float, knots: float, stubs: float, outside):
	"""The limbs one stroke is made of: the branch itself, in two halves when it is long, and the stumps of the side branches it had."""
	rng = canvas.rng(100 + number)
	P, w = stroke['pts'], wide
	R0 = float(np.median(wide))
	free = stroke['free']
	if stroke['loop']:      # one branch bent round: it starts under its own end, which runs on outward past it
		n = len(P)
		order = (np.arange(n) + int(rng.uniform(0.02, 0.16) * n) + int(np.argmin(P[:, 1]))) % n
		P, w = P[order], wide[order]
		middle = P.mean(0)
		way = P[-1] - P[-max(int(0.5 * S), 2)]
		way = way / (np.hypot(*way) + 1e-6)
		out = P[-1] - middle
		out /= np.hypot(*out) + 1e-6
		m = np.arange(1, int(1.5 * R0) + 1)[:, None]
		P = np.vstack((P, P[-1] + way * m + out * 0.28 * m))
		w = np.concatenate((w, np.full(len(m), w[-1])))
		P = P.astype(np.float32)
		free = (False, True)
	elif free[0] == free[1]:
		if P[0, 1] < P[-1, 1]:       # it is thicker where it grew from, which is usually the lower end
			P, w, free = P[::-1], w[::-1], free[::-1]
	elif free[0]:                    # or where it left another
		P, w, free = P[::-1], w[::-1], free[::-1]
	P, r, nodes = _grow(np.asarray(P, np.float32), np.asarray(w, np.float32), rng, S, bend, stroke['loop'], [not f for f in free])
	arc = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))))
	marks = [(*m, int(rng.integers(1 << 30))) for m in _knots(rng, knots, float(arc[-1]), R0, S, kind in ('birch', 'cherry'))]
	seed = (canvas.seed, number, int(rng.integers(1 << 30)))
	length = len(P)
	limbs = []
	for a, b in [(0, length)] if length < 6 * S and not stroke['loop'] else [(0, length // 2), (length // 2 - 1, length)]:
		ends = ['seam' if a > 0 else 'sawn' if free[0] else 'round', 'seam' if b < length else ('sawn' if free[1] else 'round')]
		limbs.append({'P': P[a:b], 'r': r[a:b], 'size': R0, 'start': float(arc[a]), 'seed': seed, 'ends': ends,
			'knots': [(m[0] - arc[a], *m[1:]) for m in marks if arc[a] - R0 < m[0] < arc[b - 1] + R0]})
	for i, side in nodes:
		if rng.random() > stubs or min(i, length - 1 - i) < 0.9 * R0:
			continue
		t = _tangent(P, i, max(int(R0), 1), 1)
		for hand in (side, -side):
			lean = np.radians(rng.uniform(38, 62))
			way = t * np.cos(lean) + hand * np.array((-t[1], t[0])) * np.sin(lean)
			long = r[i] * rng.uniform(1.6, 2.3)
			tip = P[i] + way * long
			if all(_sample(inside, *(P[i] + way * (long + more * S))) <= -0.05 * S for more in (0.0, 0.7, 1.4, 2.1)) and all(_sample(inside, *(tip + lean_ * np.array((-way[1], way[0])))) < -0.1 * S for lean_ in (-1.1 * r[i], 1.1 * r[i])) and _sample(outside, *(0.25 * tip)) > 0.5:
				many = max(int(long), 8)
				bow = np.array((-way[1], way[0])) * np.linspace(0, 1, many)[:, None] ** 2 * long * rng.uniform(-0.10, 0.10)
				thin = r[i] * rng.uniform(0.44, 0.64)
				limbs.append({'P': P[i] + (tip - P[i]) * np.linspace(0, 1, many)[:, None] + bow, 'r': np.linspace(1.12, 0.86, many) * thin, 'size': max(0.75 * thin + 0.25 * R0, 1.0), 'start': 0.0,
					'seed': (canvas.seed, number, 7, i), 'ends': ['round', 'broken' if rng.random() < 0.3 else 'sawn'], 'from': number})
				break
	return limbs, P, r, R0


def _graft(limbs):
	"""An end inside another limb has grown out of it, so it stops there. At a corner, where both run on past it, the steeper one stops."""
	steep = lambda limb, e: abs(float(_tangent(limb['P'], 0 if e == 0 else len(limb['P']) - 1, 8, 1 if e == 0 else -1)[1]))
	stops = []
	for number, limb in enumerate(limbs):
		for e in (0, 1):
			P = limb['P']
			if limb['ends'][e] not in ('sawn', 'broken') or limb.get('from') is not None or len(P) < 8:
				continue
			R, tip = float(limb['r'][-e]), P[-e]
			for before, other in enumerate(limbs):
				if other['seed'] == limb['seed'] or other.get('from') is not None:
					continue
				away = float(np.hypot(*(other['P'] - tip).T).min())
				corner = [k for k in (0, 1) if other['ends'][k] == 'sawn' and np.hypot(*(other['P'][-k] - tip)) < 3.0 * R]
				if (away < 1.9 * R and (steep(limb, e), number) > (steep(other, corner[0]), before)) if corner else away < 0.75 * R:
					stops.append((limb, e, other['P']))
					break
	for limb, e, line in stops:
		P, r = limb['P'], limb['r']
		part = min(int(3.2 * float(r[-e])), len(P) - 4)
		at = int(cKDTree(line).query(P[:part] if e == 0 else P[-part:])[0].argmin())
		if e == 0:
			limb['start'] += float(at)
			limb['knots'] = [(m[0] - at, *m[1:]) for m in limb.get('knots', ()) if m[0] > at]
			limb['P'], limb['r'] = P[at:], r[at:]
		else:
			cut = len(P) - part + at + 1
			limb['P'], limb['r'] = P[:cut], r[:cut]
		limb['ends'][e] = 'round'


def _meet(strokes, S: float):
	"""Run each stroke that ends at another one on across it: a log is thick enough to reach, a stick is not."""
	met = []
	for stroke in strokes:
		pts = np.asarray(stroke['pts'], np.float32)
		others = [other['pts'] for other in strokes if other is not stroke]
		for e in (0, 1):
			if stroke['loop'] or stroke['free'][e] or not others:
				continue
			tip = pts[-e]
			near = np.vstack(others)
			near = near[np.hypot(*(near - tip).T).argmin()]
			gap = float(np.hypot(*(near - tip)))
			if not 1.5 < gap < 2 * S:
				continue
			way = (near - tip) / gap
			more = tip + way * np.arange(1, int(gap + 0.35 * S) + 1)[:, None]
			pts = np.vstack((pts, more) if e else (more[::-1], pts))
		met.append({**stroke, 'pts': pts.astype(np.float32)})
	return met


def _stick(canvas, pile, stroke, number: int, wide, inside, S: float, kind: str, bend: float, bark: float, tiny: float):
	"""One thin stick bent along a stroke, over the sticks that lie there already, with a few side twigs."""
	R0 = float(np.median(wide))
	thin = max(0.30 + 0.22 * tiny, 1.6 * pile.fine / R0)
	skin = _bark if kind in ('birch', 'cherry') else _twig
	limbs, P, r, R = _limbs(canvas, stroke, number, wide * thin, inside, 0.85 * S, kind, 0.7 * bend, 0.0, 0.0, None)
	rng = canvas.rng(400 + number)
	for limb in limbs:
		limb.update(skin=skin, lumps=0.8, ends=['broken' if end == 'round' else end for end in limb['ends']])
	count = int(rng.poisson(len(P) / (4.2 * S))) if tiny < 0.5 else 0
	for number_ in range(count):
		at = int((number_ + rng.uniform(0.2, 0.8)) / count * (len(P) - 1))
		if min(at, len(P) - 1 - at) < 3 * R:
			continue
		t, hand = _tangent(P, at, max(int(2 * R), 1), 1), rng.choice((-1, 1))
		for hand in (hand, -hand):
			lean = np.radians(rng.uniform(28, 48))
			way = t * np.cos(lean) + hand * np.array((-t[1], t[0])) * np.sin(lean)
			long = R * rng.choice((2.4, 4.5, 7.5), p=(0.35, 0.40, 0.25)) * rng.uniform(0.85, 1.15)
			tip = P[at] + way * long
			if np.hypot(*(P - tip).T).min() < 0.62 * long * np.sin(lean) or _sample(inside, *(P[at] + way * (long + 0.8 * S))) > 0.4 * S:
				continue       # it would grow into another part of the letter
			many, slim = max(int(long), 6), R * rng.uniform(0.40, 0.58)
			line = P[at] + way * long * np.linspace(0, 1, many)[:, None]
			line = _crook(line.astype(np.float32), rng, 0.12, 4 * R).astype(np.float32)
			limbs.append({'P': line, 'r': np.linspace(1.2, 0.62, many) * slim, 'size': slim, 'start': 0.0, 'skin': skin, 'lumps': 0.7, 'seed': (canvas.seed, number, 9, at),
				'ends': ['round', 'broken' if rng.random() < 0.6 else 'sawn'], 'from': number})
			break
	pile.lay(limbs, kind, 0.20 * bark / 0.7, 1.5 * R * number)
	return P, r, np.full(len(P), 1.5 * R * number, np.float32), R


def _sticks(canvas, pile, stroke, number, wide, laid, S, kind, bend, thick, tiny):
	"""Thin straight sticks laid along a stroke, over each other, as many as cover it."""
	rng = canvas.rng(100 + number)
	line, loop = stroke['pts'], stroke['loop']
	R0 = float(np.median(wide)) / thick
	r = max((0.135 + 0.12 * tiny) * R0 * thick, 1.3 * pile.fine)
	total = len(line)
	rows = min(max(int(round(1.40 * R0 / r)), 3), 7)
	pieces = []
	for row in range(rows):
		off = (row / (rows - 1) * 2 - 1) * (R0 - 0.85 * r)
		at = -rng.uniform(0.0, 1.5) * S
		while at < total - 0.25 * S:
			a = int(max(at, 0)) if not loop else int(at)
			# as long as the stroke is straight enough
			for long in np.arange(4.2, 0.7, -0.35) * S * rng.uniform(0.85, 1.05):
				b = int(min(a + long, total - 1)) if not loop else int(a + long)
				ids = np.arange(a, b + 1) % total
				chord = line[ids[-1]] - line[ids[0]]
				size = np.hypot(*chord) + 1e-6
				sag = np.abs((line[ids] - line[ids[0]]) @ np.array((-chord[1], chord[0])) / size).max() if len(ids) > 2 else 0
				if sag < 0.30 * R0:
					break
			pieces.append((ids[0], ids[-1], len(ids), off, rng.random()))
			at = a + max(len(ids), 0.5 * S) * rng.uniform(0.72, 0.98)
			if not loop and b >= total - 1:
				break
	rng.shuffle(pieces)
	base = 0.0
	if laid:
		for below, high, wide_ in laid:
			near = cKDTree(below).query(line[::max(int(0.3 * S), 1)])[0].min()
			base = max(base, float(np.max(high)) + 1.6 * r if near < 1.2 * R0 else 0.0)
	for i, a, b, count, off, luck in ((i, *p) for i, p in enumerate(pieces)):
		a, b = int(a), int(b)
		A, B = line[a], line[b]
		t = (B - A) / (np.hypot(*(B - A)) + 1e-6)
		side = np.array((-t[1], t[0]))
		mid = line[(a + count // 2) % total]
		sag = float((mid - 0.5 * (A + B)) @ side)
		out = [0.0, 0.0]
		for e, end in ((0, a == 0 and not loop), (1, b >= total - 1 and not loop)):
			out[e] = rng.uniform(-0.15, 0.45) * r * 2.0 + (0.18 * S * rng.random() if not end else 0.0)
		A, B = A + side * (off + 0.55 * sag) - t * out[0], B + side * (off + 0.55 * sag) + t * out[1]
		cross = float(np.clip(rng.normal(0, 0.30 + 0.35 * bend), -0.8, 0.8)) * R0 * (1 - tiny)             # they lie across each other, not in rows
		A, B = A + side * cross, B - side * cross
		if tiny < 0.5:
			A, B = A - t * rng.uniform(0, 0.55) * R0, B + t * rng.uniform(0, 0.55) * R0
		if luck < 0.5:
			A, B = B, A
		n = max(int(np.hypot(*(B - A))), 6)
		own = r * rng.choice((0.62, 0.85, 1.0, 1.25), p=(0.2, 0.3, 0.3, 0.2)) * rng.uniform(0.92, 1.08)
		P, w, nodes = _grow((A + (B - A) * np.linspace(0, 1, n)[:, None]).astype(np.float32), np.full(n, own, np.float32), rng, 3.4 * own, 0.9 * bend, False, (False, False))
		tone, skin = rng.uniform(0.52, 1.25), _bark if kind in ('birch', 'cherry') else _twig
		limbs = [{'P': P, 'r': w, 'size': own, 'start': 0.0, 'seed': (canvas.seed, number, i), 'skin': skin, 'tone': tone, 'lumps': 0.5, 'ends': ['sawn', 'broken' if rng.random() < 0.4 else 'sawn']}]
		for at, hand in nodes:      # what is left of its side twigs
			if tiny > 0.5 or rng.random() > 0.40 or min(at, len(P) - 1 - at) < 1.5 * own:
				continue
			t = _tangent(P, at, max(int(2 * own), 1), 1)
			lean = np.radians(rng.uniform(30, 55))
			way = t * np.cos(lean) + hand * np.array((-t[1], t[0])) * np.sin(lean)
			long = own * rng.choice((2.2, 4.0, 7.0), p=(0.5, 0.3, 0.2))
			many, thin = max(int(long), 5), own * rng.uniform(0.40, 0.60)
			limbs.append({'P': (P[at] + way * long * np.linspace(0, 1, many)[:, None]).astype(np.float32), 'r': np.linspace(1.15, 0.8, many) * thin, 'size': thin, 'start': 0.0, 'skin': skin,
				'tone': tone, 'seed': (canvas.seed, number, i, at), 'ends': ['round', 'broken' if rng.random() < 0.5 else 'sawn'], 'from': i})
		high = base + (1 - (off / R0) ** 2) * 0.35 * R0 + (i / max(len(pieces) - 1, 1)) * 4.5 * r
		pile.lay(limbs, kind, 0.16, high)
	return line, wide, np.full(total, base + 0.3 * R0, np.float32), R0


def render(canvas, build='logs', kind='oak', twigs=-1.0, leaves=0.0, thick=1.0, bend=0.4, bark=0.7, knots=0.5, tint=0.0):
	k = max(2, min(5, int(np.ceil(170 / canvas.px))))
	px = float(canvas.px) * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	inside = (-nd.zoom(canvas.distance, k, order=1, grid_mode=True, mode='nearest') * px).astype(np.float32)
	S = max(float(canvas.stroke) * px, 2.0)
	build, kind = str(build).strip().lower(), str(kind).strip().lower()
	build, kind = build if build in CHOICES['build'] else 'logs', kind if kind in TREES else 'oak'
	bark, thick, bend, leaves = float(bark), float(np.clip(thick, 0.3, 1.5)), float(bend), float(np.clip(leaves, 0, 1))
	tiny = 1.0 - smoothstep(34, 80, canvas.px)
	knots = float(knots) if tiny < 0.7 else 0.0
	twigs = float(twigs)
	if twigs < 0:
		twigs = max(0.22 * (1 - tiny) if build == 'logs' else 0.0, 0.7 * leaves)
	toward = np.array(canvas.light.toward, np.float32)
	pile = _Pile((height, width), float(k), toward / (np.linalg.norm(toward) + 1e-9))
	pile.top = 1.15 * S
	strokes, dots = _strokes(canvas, inside, S, k) if build in ('logs', 'sticks', 'bundle', 'lumber', 'bark') or twigs > 0 else ([], [])
	# a stroke that ends on another goes under it, so it is laid first, and the lower of two strokes lies on the upper one
	strokes.sort(key=lambda stroke: (-3 if stroke['loop'] else -sum(not free for free in stroke['free']), float(stroke['pts'][:, 1].mean())))
	laid, sides = [], []      # what lies there, and where a side twig can grow
	if build == 'lumber' and not (strokes or dots):       # nothing to lay planks along
		build = 'cut'
	if build == 'lumber':
		_planks(canvas, pile, strokes, dots, inside, px, S, kind, bark, knots, thick)
	elif build == 'bark' and (strokes or dots):
		_planks(canvas, pile, strokes, dots, inside, px, S, kind, bark, knots, thick, peeled=True)
	elif build == 'cut':
		_lumber(canvas, pile, -inside, px, S, kind, bark, knots)
	elif build == 'bark':
		_slab(canvas, pile, -inside, px, S, kind, bark)
	if build == 'sticks':
		strokes = _meet(strokes, S)
	limbs, outside = [], _outside(inside).astype(np.float32)
	for number, stroke in enumerate(strokes):
		wide = nd.map_coordinates(inside, stroke['pts'][:, ::-1].T - 0.5, order=1, mode='nearest')
		R0 = float(np.clip(np.median(wide), 0.5 * S, 1.35 * S)) * thick * 0.95
		wide = gaussian_filter1d(np.clip(wide * thick * 0.95, 0.86 * R0, 1.10 * R0), max(0.8 * S, 1), mode='nearest')
		if build == 'logs':
			more, P, w, R = _limbs(canvas, stroke, number, wide, inside, S, kind, bend, knots, 0.45 * (1 - tiny), outside)
			limbs += more
			lift = np.zeros(len(P), np.float32)
		elif build == 'sticks':
			P, w, lift, R = _stick(canvas, pile, stroke, number, wide, inside, S, kind, bend, bark, tiny)
		elif build == 'bundle':
			P, w, lift, R = _sticks(canvas, pile, stroke, number, wide, laid, S, kind, bend, thick, tiny)
		else:
			P, w, lift, R = stroke['pts'], wide, np.full(len(wide), -0.55 * S, np.float32), R0
		sides.append((P, w, lift))
		laid.append((P, lift, R))
	_graft(limbs)
	if limbs:
		pile.grown(limbs, kind, 0.30 * TREES[kind][1] * bark / 0.7)
	if build in ('logs', 'sticks', 'bundle'):
		for number, (x, y) in enumerate(dots):
			pile.slice(float(x), float(y), float(np.clip(_sample(inside, float(x), float(y)), 0.6 * S, 2 * S)) * thick, canvas.rng(300 + number), kind)
	if build == 'sticks' and twigs > 0 and sides:        # they are much thinner than the letter, so twigs have the room round them, not round it
		bare = np.ones(inside[::4, ::4].shape, bool)
		at = np.clip((np.vstack([P for P, _, _ in sides]) / 4).astype(int), 0, np.array(bare.shape[::-1]) - 1)
		bare[at[:, 1], at[:, 0]] = False
		away = nd.distance_transform_edt(bare).astype(np.float32) * 4
		inside = np.median(np.concatenate([w for _, w, _ in sides])) - nd.zoom(away, 4, order=1, grid_mode=True, mode='nearest')[:inside.shape[0], :inside.shape[1]]
		twigs *= 2.2
	_side_twigs(canvas, pile, sides, inside, S, px, twigs * (1 - 0.5 * tiny), leaves, kind)
	return _finish(canvas, pile, k, S, float(tint), build not in ('lumber', 'cut'))


def _outside(inside):
	"""What is not in a letter or in the hole of one, at a quarter of the size."""
	holes, _ = nd.label(inside[::4, ::4] < 0)
	return np.isin(holes, np.setdiff1d(np.unique(np.concatenate((holes[0], holes[-1], holes[:, 0], holes[:, -1]))), 0))


def _side_twigs(canvas, pile, sides, inside, S: float, px: float, twigs: float, leaves: float, kind: str):
	rng = canvas.rng(16)
	if twigs <= 0:
		return
	limit = 0.165 * px
	shape = TREES[kind][4]
	# leaves would fill the holes of an 8, so few grow there
	enclosed = ~_outside(inside) & (inside[::4, ::4] < 0)
	for P, w, lift in sides:
		R = float(np.median(w))
		wanted = int(rng.poisson(twigs * len(P) / (1.5 * S) * min(1.0, R / (0.6 * S))))
		for number in range(wanted * 4):          # spread along it, four tries for each
			if number % 4 and grown:
				continue
			grown = False
			i = int((number // 4 + rng.uniform(0.1, 0.9)) / wanted * (len(P) - 1))
			if min(i, len(P) - 1 - i) < 1.2 * R:
				continue
			t = _tangent(P, i, max(int(R), 1), 1) * rng.choice((-1, 1))
			side = np.array((-t[1], t[0])) * rng.choice((-1, 1))
			lean = np.radians(rng.uniform(38, 62))
			way = t * np.cos(lean) + side * np.sin(lean)
			long = limit * rng.uniform(0.45, 1.0)
			root, tip = P[i] + side * w[i] * 0.55, P[i] + side * w[i] * 0.9 + way * long
			# it needs room: open card at its tip and beyond
			if any(_sample(inside, *(P[i] + side * w[i] + way * long * f)) > -0.03 * S for f in (0.5, 0.8, 1.15, 1.4)) or not (0 < tip[0] < pile.shape[1] and 0 < tip[1] < pile.shape[0]):
				continue
			if nd.map_coordinates(inside, np.array([[tip[1]], [tip[0]]]), order=1, mode='nearest')[0] > -0.4 * long:
				continue
			grown = True
			r = max(0.092 * S, 1.0 * pile.fine)
			many = max(int(long), 9)
			u = np.linspace(0, 1, many)[:, None]
			bow = np.array((-way[1], way[0])) * long * rng.uniform(-0.14, 0.14)
			line = root + (tip - root) * u + bow * 4 * u * (1 - u)
			line = _crook(line, rng, 0.12, 0.6 * S)
			z = lift[i] + 0.25 * R + np.linspace(0, 0.3 * R, many)
			# a little collar where it leaves the branch
			thin = r * np.linspace(1.15, 0.72, many) * (1 + 0.55 * np.exp(-np.maximum(np.arange(many) - 0.45 * w[i], 0) / (0.35 * R)))
			pile.log(line, thin, z, np.random.default_rng((canvas.seed, 17, i)), free=(False, True), kind=kind, skin=_twig, relief=0.10, size=r, lumps=0.7)
			forks = [(line, way, long)]
			if rng.random() < 0.65:
				turn = np.radians(rng.choice((-1, 1)) * rng.uniform(32, 50))
				off = np.array((way[0] * np.cos(turn) - way[1] * np.sin(turn), way[1] * np.cos(turn) + way[0] * np.sin(turn)))
				fork = line[many // 2]
				end = fork + off * long * rng.uniform(0.25, 0.42)
				if _sample(inside, *end) <= 0 and _sample(inside, *(end + off * r * 2)) <= 0:
					small = fork + (end - fork) * u
					pile.log(small, r * np.linspace(0.8, 0.6, many), np.full(many, z[many // 2]), np.random.default_rng((canvas.seed, 18, i)), free=(False, True), kind=kind, skin=_twig,
						relief=0.08, size=0.6 * r, lumps=0.6)
					forks.append((small, off, 0.5 * long))
			for path, out, reach in forks:
				angle = np.arctan2(out[1], out[0])
				hand = rng.choice((-1, 1))
				for share in (0.45, 0.68, 0.86, 1.0):
					at = path[min(int(share * (len(path) - 1)), len(path) - 1)]
					few = 0.3 if enclosed[min(max(int(at[1]) // 4, 0), enclosed.shape[0] - 1), min(max(int(at[0]) // 4, 0), enclosed.shape[1] - 1)] else 1.0
					if rng.random() < few * leaves * (1.5 if share > 0.6 else 1.0):
						hand = -hand
						turn = hand * rng.uniform(0.45, 1.0) if share < 1 else rng.uniform(-0.25, 0.25)
						pile.leaf(float(at[0]), float(at[1]), angle + turn, limit * rng.uniform(0.44, 0.68), shape, rng)


def _finish(canvas, pile, k: int, S: float, tint: float, round_: bool = False):
	"""Light the pile, average it down and lay its shadow on the card."""
	light, toward = canvas.light, pile.toward
	if round_:       # the light falls more from the side, so that what is round turns from it into its own shadow
		toward = toward * np.array((1.35, 1.35, 0.62), np.float32)
		toward /= np.linalg.norm(toward) + 1e-9
	flat = float(np.hypot(toward[0], toward[1]))
	key, sky = np.array(light.key, np.float32), np.array(light.ambient, np.float32)
	night, overcast = 1.0 - float(light.level), float(light.overcast)
	height, width = pile.shape
	covered = pile.alpha > 0.02
	z = np.where(covered, np.maximum(pile.z, -3 * S), -1.1 * S).astype(np.float32)

	# the shadow of one piece on another, marched toward the light at the picture's own size
	small = z.reshape(height // k, k, width // k, k).mean((1, 3))
	shade = np.zeros_like(small)
	if flat > 0.05:
		way, climb = toward[:2] / flat, toward[2] / flat
		for d in np.linspace(0.12, 3.0, 13) * S / k:
			over_ = nd.shift(small, (-way[1] * d, -way[0] * d), order=1, mode='nearest') - small - climb * d * k
			shade = np.maximum(shade, smoothstep(0.0, (0.05 + 0.16 * d * k / S) * S, over_) * (1 - 0.12 * d * k / S))
	shade = np.repeat(np.repeat(nd.gaussian_filter(shade, 0.7), k, 0), k, 1)
	# the dark between and under things, and on the card round them
	ao = _occlusion(small / k, S / k)
	contact = 1 - ao
	ao = nd.zoom(ao, k, order=1, grid_mode=True, mode='nearest')
	open_ = pile.open * ao

	pick = np.nonzero(covered)
	n, albedo = pile.normal[pick], pile.colour[pick]
	if tint > 0:
		ink = _linear(canvas.ink)
		albedo = albedo * ((1 - tint) + tint * ink / max(float(ink.max()), 0.15))
	ndl = n @ toward
	sun = (1 - 0.90 * shade[pick]) * (0.12 + 0.88 * pile.lit[pick])
	lit = np.clip((ndl + 0.06) / 1.06, 0, 1) * sun
	strength = 2.75 * (1 - 0.62 * overcast) * (1 - 0.42 * night)
	up = 0.5 - 0.5 * n[:, 1]
	seen = open_[pick][:, None]
	seen = np.maximum(seen, ((seen * (2.04 * albedo - 0.33) + (0.64 - 4.80 * albedo)) * seen + (2.76 * albedo + 0.69)) * seen)      # in a bright hollow light bounces on (Jimenez et al. 2016)
	seen = seen ** 1.7
	fill = (0.44 + 0.66 * overcast + 0.20 * night) * (0.36 + 0.44 * up + 0.30 * n[:, 2])
	bounce = 0.13 * (1 - up) * open_[pick] * (1 - 0.5 * night)
	if round_:
		away = smoothstep(0.45, 1.0, 1 - n[:, 2])                           # the sides see less of the sky, and the card, which is dark
		lit = lit * (1.22 - 0.20 * away)
		fill = fill * (0.80 - 0.42 * away * (1 - 0.55 * up))
		bounce = bounce * (1 + 0.8 * away)
		# the big round shape under the bark, which its ridges would hide: a bright side, a dark one
		there = small > -S
		soft = max(0.11 * S / k, 0.6)
		big = nd.gaussian_filter(np.where(there, small, 0), soft) / np.maximum(nd.gaussian_filter(there.astype(np.float32), soft), 1e-3)
		dy, dx = np.gradient(big / k)
		turn = (toward[2] - dx * toward[0] - dy * toward[1]) / np.sqrt(1 + dx * dx + dy * dy) / max(float(toward[2]), 0.2)
		turn = nd.zoom(np.where(there, turn, 1).astype(np.float32), k, order=1, grid_mode=True, mode='nearest')[pick]
		turn = smoothstep(-1.0, 2.1, turn)
		lit, fill = lit * (0.12 + 1.45 * turn), fill * (0.30 + 0.95 * turn)
	colour = albedo * (key * (strength * lit * (0.30 + 0.70 * open_[pick]))[:, None] + sky * fill[:, None] * seen + np.array((1.0, 0.8, 0.6), np.float32) * bounce[:, None])
	half = toward + np.array((0, 0, 1), np.float32)
	half /= np.linalg.norm(half)
	colour += (key * strength * 0.30 + sky * 0.05) * (pile.shine[pick] * np.clip(n @ half, 0, 1) ** 22 * sun)[:, None]
	colour += sky * (0.045 * (1 - np.clip(n[:, 2], 0, 1)) ** 3 * (0.35 + up) * open_[pick] * (1 + 0.8 * night))[:, None]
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
	shadow[..., 3] = 1 - (1 - cast) * (1 - touch) * (1 - 0.75 * nd.gaussian_filter(contact, 0.006 * px) * smoothstep(0.0, 0.5, nd.gaussian_filter(cover, 0.05 * px)))
	out = over(out, shadow)
	a = out[..., 3:]
	rgb = out[..., :3] / np.maximum(a, 1e-5)
	rgb = np.where(rgb > 0.6, 0.6 + 0.4 * np.tanh((rgb - 0.6) / 0.4), rgb)
	return np.concatenate((_srgb(rgb) * a, a), -1).astype(np.float32)
