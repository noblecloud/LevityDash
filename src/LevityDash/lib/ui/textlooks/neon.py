"""A real neon sign: glass tube bent into the letters, lit gas inside, its light falling on the wall behind.

How the picture is built:

1. The centre line. The letters are thinned to a one-sample skeleton at a fixed working size, the skeleton is turned into a graph, and the
   graph is tidied the way a glass bender would: the little forks into corners are cut off, the two forks a thick crossing leaves behind are
   made one, strokes run straight through a junction (a third one is bent to run into them), every run is smoothed into a bendable curve and carried on to the end of its stroke.
2. The tube. A round section along that line: white-hot down the middle, the gas colour towards the wall, a thin darker skin of glass with a
   little of the room's light caught on it. Open ends are blocked out with black paint. Small signs get fatter glass and lighter paint,
   so that they read across a room.
3. The wall. Each piece of the line is a small light source, so the light falls off as one over the distance and gathers inside counters and
   bends; it is windowed to nothing at `reach`. Under it, the tube's soft shadow, a little lower than the tube.
"""
from __future__ import annotations

import numpy as np

from . import lazyModule, over, smoothstep

nd = lazyModule('scipy.ndimage')


def fftconvolve(*args, **kwargs):
	from scipy.signal import fftconvolve as convolve
	return convolve(*args, **kwargs)

REACH = (0.45, 0.45, 0.45, 0.45)

SETTINGS = {
	'colour':  ('', '', '', "the gas, '#rrggbb'; empty takes the ink, or cyan for white ink"),
	'tube':    (0.042, 0.02, 0.4, 'radius of the tube, a share of the height (a ring or bar: of its weight, where 0.3 is a fat tube)'),
	'glow':    (0.55, 0.0, 1.0, 'strength of the light on the wall'),
	'reach':   (0.42, 0.1, 0.45, 'how far that light falls, a share of the height'),
	'flicker': (0.0, 0.0, 1.0, 'how unevenly the tube burns'),
	'ends':    (1.0, 0.0, 1.0, 'blacked-out electrode ends'),
	'outline': (0.0, 0.0, 1.0, 'for a shape that is not a line (a card, an area): 1 runs the tube round its edge, 0 along its middle'),
	'volume':  (0.0, 0.0, 1.0, 'light scattering in hazy air round the tube; 0 is off'),
}

#: The height in samples at which the centre line is found, whatever the size asked for, so that every size bends the same way.
WORK = 150.0


# ── centre line ──────────────────────────────────────────────────────────────

#: The eight neighbours, going round from north, as Zhang and Suen number them.
RING = ((-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1))


def _tables():
	"""Which of the 256 neighbourhoods each half of a thinning pass may remove."""
	first, second = np.zeros(256, bool), np.zeros(256, bool)
	for code in range(256):
		p = [(code >> i) & 1 for i in range(8)]
		if not (2 <= sum(p) <= 6 and sum((not p[i]) and p[(i + 1) % 8] for i in range(8)) == 1):
			continue
		n, e, s, w = p[0], p[2], p[4], p[6]
		first[code] = not (n and e and s) and not (e and s and w)
		second[code] = not (n and e and w) and not (n and s and w)
	return first, second


TABLES = _tables()


def _thin(shape: np.ndarray) -> np.ndarray:
	image = np.pad(shape, 1).astype(np.uint8)
	wide = image.shape[1]
	flat = image.ravel()
	offsets = [y * wide + x for y, x in RING]
	alive = np.flatnonzero(flat)
	changed = True
	while changed:
		changed = False
		for table in TABLES:
			code = np.zeros(len(alive), np.int32)
			for bit, offset in enumerate(offsets):
				code |= flat[alive + offset].astype(np.int32) << bit
			gone = table[code]
			if gone.any():
				flat[alive[gone]] = 0
				alive = alive[~gone]
				changed = True
	return image[1:-1, 1:-1].astype(bool)


def _graph(skeleton: np.ndarray):
	"""The skeleton as `nodes` {id: point} and `edges` [[from, to, points]]; points are (y, x) arrays that include both nodes."""
	pixels = {tuple(p) for p in np.argwhere(skeleton)}

	def neighbours(p):
		for dy, dx in RING:
			q = (p[0] + dy, p[1] + dx)
			# a diagonal step that two straight ones already make is not a second way through
			if q in pixels and not (dy and dx and ((p[0] + dy, p[1]) in pixels or (p[0], p[1] + dx) in pixels)):
				yield q

	links = {p: list(neighbours(p)) for p in sorted(pixels)}
	nodes, owner = {}, {}
	for p in links:
		if len(links[p]) == 2 or p in owner:
			continue
		cluster, stack = [p], [p]
		owner[p] = len(nodes)
		while stack:
			for q in links[stack.pop()]:
				if len(links[p]) > 2 and len(links[q]) > 2 and q not in owner:
					owner[q] = owner[p]
					cluster.append(q)
					stack.append(q)
		nodes[owner[p]] = np.mean(cluster, axis=0)

	edges, seen = [], set()

	def walk(start, step):
		path, last, here = [start, step], start, step
		while here not in owner:
			seen.add(here)
			last, here = here, next(q for q in links[here] if q != last)
			path.append(here)
		return path

	done = set()
	for p, node in list(owner.items()):
		for q in links[p]:
			if owner.get(q) == node or (q, p) in done or q in seen:
				continue
			path = walk(p, q)
			done.add((p, q))
			done.add((path[-1], path[-2]))
			a, b = node, owner[path[-1]]
			edges.append([a, b, np.array([nodes[a], *path[1:-1], nodes[b]], float)])
	# rings that touch no node
	for p in links:
		if p in owner or p in seen:
			continue
		owner[p] = node = len(nodes)
		nodes[node] = np.array(p, float)
		path = walk(p, links[p][0])
		edges.append([node, node, np.array(path, float)])
	return nodes, edges


def _length(points: np.ndarray) -> float:
	return float(np.hypot(*np.diff(points, axis=0).T).sum())


def _degrees(edges):
	found = {}
	for a, b, _ in edges:
		found[a] = found.get(a, 0) + 1
		found[b] = found.get(b, 0) + 1
	return found


def _join(edges):
	"""Runs that meet at a node with nothing else on it become one run."""
	while True:
		degree = _degrees(edges)
		for node, count in degree.items():
			if count != 2:
				continue
			pair = [i for i, e in enumerate(edges) if node in e[:2]]
			if len(pair) != 2:
				continue
			(a, b, one), (c, d, two) = edges[pair[0]], edges[pair[1]]
			if b != node:
				a, b, one = b, a, one[::-1]
			if c != node:
				c, d, two = d, c, two[::-1]
			edges = [e for i, e in enumerate(edges) if i not in pair] + [[a, d, np.concatenate([one, two[1:]])]]
			break
		else:
			return edges


def _merge_forks(nodes, edges, half):
	"""A thick crossing thins to two forks with a short bridge between them: make it one."""
	while True:
		degree = _degrees(edges)
		for i, (a, b, points) in enumerate(edges):
			if a != b and degree[a] > 2 and degree[b] > 2 and _length(points) < 1.7 * half:
				new = max(nodes) + 1
				nodes[new] = (nodes[a] + nodes[b]) / 2
				edges.pop(i)
				for edge in edges:
					for end, at in ((0, 0), (1, -1)):
						if edge[end] in (a, b):
							edge[end] = new
							edge[2] = edge[2].copy()
							edge[2][at] = nodes[new]
				break
		else:
			return edges


def _cross_waists(nodes, edges, half):
	"""The waist of a heavy 8 thins to two forks with a bar between them. A bender would take the tube straight through, top left to bottom
	right and back, so where the four arms line up that way the bar is taken out and the two forks become one crossing."""
	reaches = {}
	while True:
		degree = _degrees(edges)
		for i, (a, b, points) in enumerate(edges):
			if a == b or degree[a] != 3 or degree[b] != 3 or _length(points) >= 6 * half:
				continue
			middle = (nodes[a] + nodes[b]) / 2
			arms = []
			for k, edge in enumerate(edges):
				for end, node in enumerate(edge[:2]):
					if k != i and node in (a, b):
						run = edge[2] if end == 0 else edge[2][::-1]
						away = _resample(run, 1.0)
						away = away[min(int(1.8 * half), len(away) - 1)] - middle
						arms.append((node, away / (np.linalg.norm(away) + 1e-9)))
			if len(arms) != 4:
				continue
			one, two = [u for n, u in arms if n == a], [u for n, u in arms if n == b]
			if len(one) != 2 or not any(one[0] @ two[j] < -0.7 and one[1] @ two[1 - j] < -0.7 for j in (0, 1)):
				continue
			new = max(nodes) + 1
			nodes[new] = middle
			reaches[new] = _length(points) / 2 + half
			edges = [e for k, e in enumerate(edges) if k != i]
			for edge in edges:
				for end, at in ((0, 0), (1, -1)):
					if edge[end] in (a, b):
						edge[end] = new
						edge[2] = edge[2].copy()
						edge[2][at] = middle
			break
		else:
			return edges, reaches


def _tidy(nodes, edges, depth, half):
	edges = _merge_forks(nodes, _join(edges), half)
	# forks into corners: a branch that barely gets out of the stroke it grows from is not a stroke
	while True:
		degree = _degrees(edges)
		spurs = []
		for i, (a, b, points) in enumerate(edges):
			for leaf, root in ((a, b), (b, a)):
				if degree[leaf] == 1 and degree[root] > 2:
					# how far it gets past the junction's own width, counting the stroke still round its tip:
					# a fork into a corner ends near the outline, a real stroke ends in the middle of one
					tip = points[0] if np.allclose(points[0], nodes[leaf]) else points[-1]
					score = (_length(points) + depth(tip) - depth(nodes[root])) / half
					# the short arms of a true crossing (a 4) are shorter than any corner fork is allowed to be
					if score < (0.75 if degree[root] == 3 else 0.3):
						spurs.append((score, i, root))
		if not spurs:
			return _merge_forks(nodes, edges, half)
		score, first, root = min(spurs)
		# a square end thins to two forks: take both at once, or the one left behind curls the tube into its corner
		twins = [i for _, i, r in sorted(spurs) if r == root and i != first][: 1 if degree[root] == 3 else 0]
		edges = _join([e for i, e in enumerate(edges) if i != first and i not in twins])


def _resample(points: np.ndarray, step: float) -> np.ndarray:
	along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))])
	if along[-1] <= 0:
		return points[:1].repeat(2, axis=0)
	at = np.linspace(0, along[-1], max(int(np.ceil(along[-1] / step)) + 1, 2))
	return np.stack([np.interp(at, along, points[:, 0]), np.interp(at, along, points[:, 1])], axis=1)


def _trim(points, much):
	"""`points` with the first `much` of its length taken off, but never more than 45 %."""
	much = min(much, 0.45 * _length(points))
	along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))])
	start = [np.interp(much, along, points[:, 0]), np.interp(much, along, points[:, 1])]
	return np.concatenate([[start], points[along > much]])


def _heading(points, over_length):
	"""The unit direction in which `points` leaves its first point."""
	along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))])
	reach = min(over_length, along[-1])
	far = np.array([np.interp(reach, along, points[:, 0]), np.interp(reach, along, points[:, 1])])
	step = far - points[0]
	return step / (np.linalg.norm(step) + 1e-9)


def _bend(p, out_p, q, out_q):
	"""A smooth bend from p to q, where `out_p` and `out_q` point away from the gap at either side."""
	size = np.linalg.norm(q - p)
	t = np.linspace(0, 1, max(int(size) + 2, 4))[:, None]
	m0, m1 = -out_p * size, out_q * size
	return (2 * t**3 - 3 * t**2 + 1) * p + (t**3 - 2 * t**2 + t) * m0 + (-2 * t**3 + 3 * t**2) * q + (t**3 - t**2) * m1


def _runs(nodes, edges, depth, half, reaches):
	"""The graph as separate tubes: (points, closed, open_start, open_end, joins_at_start, joins_at_end)."""
	degree = _degrees(edges)
	edges = [[a, b, _resample(p, 1.0)] for a, b, p in edges]
	partner, bends, spokes = {}, {}, {}
	for node, count in degree.items():
		if count < 3:
			continue
		at = nodes[node]
		# the thinned line wanders inside the junction itself, so look at where each stroke is just outside it
		cut = max(1.15 * max(depth(at), half), reaches.get(node, 0.0))
		sides = []
		for i, edge in enumerate(edges):
			for side in (0, 1):
				if edge[side] != node:
					continue
				points = edge[2] if side == 0 else edge[2][::-1]
				points = _trim(points, cut)
				edge[2] = points if side == 0 else points[::-1]
				sides.append(((i, side), points[0], _heading(points, 1.6 * half)))
		free = list(range(len(sides)))
		pairs = sorted((float(sides[m][2] @ sides[n][2]), m, n) for m in range(len(sides)) for n in range(m + 1, len(sides)))
		middle = at
		for dot, m, n in pairs:
			if dot < -0.45 and m in free and n in free:
				free.remove(m)
				free.remove(n)
				(one, p, u), (two, q, v) = sides[m], sides[n]
				bend = _bend(p, u, q, v)
				partner[one], partner[two] = two, one
				bends[one], bends[two] = bend, bend[::-1]
				if middle is at:
					middle = bend[len(bend) // 2]
		for m in free:
			one, p, u = sides[m]
			# A third tube does not butt in at an angle: it is bent to run into whichever through tube it can reach with the gentler turn,
			# which is what keeps the waist of an 8 or the bowl of a 6 from looking pinched.
			turns = [(float(-u @ v), q, v) for side, q, v in sides if side in partner]
			best = max(turns, key=lambda t: t[0], default=None)
			if best and best[0] > -0.15:
				spokes[one] = _bend(p, u, best[1], best[2])[1:]
			else:
				spokes[one] = np.array([middle])

	used, runs = set(), []

	def follow(i, side):
		"""Every edge from end `side` of edge `i`, through the paired junctions."""
		parts = []
		while True:
			used.add(i)
			points = edges[i][2] if side == 0 else edges[i][2][::-1]
			parts.append(points)
			far = (i, 1 - side)
			if far not in partner:
				return parts, far, False
			parts.append(bends[far][1:-1])
			i, side = partner[far]
			if i in used:
				return parts, far, True

	starts = [(i, s) for i in range(len(edges)) for s in (0, 1) if (i, s) not in partner]
	starts += [(i, 0) for i in range(len(edges))]
	for i, side in starts:
		if i in used:
			continue
		parts, far, looped = follow(i, side)
		points = np.concatenate(parts)
		a, b = edges[i][side], edges[far[0]][far[1]]
		closed = looped or (a == b and degree[a] == 2)
		first, last = not closed and degree[a] == 1, not closed and degree[b] == 1
		join0 = join1 = False
		if not closed and (i, side) in spokes:
			points, join0 = np.concatenate([spokes[(i, side)][::-1], points]), True
		if not closed and far in spokes:
			points, join1 = np.concatenate([points, spokes[far]]), True
		runs.append([points, closed, first, last, join0, join1])
	return runs


def _smooth(points, closed, sigma):
	points = _resample(points, 1.0)
	if closed:
		return nd.gaussian_filter1d(points, sigma, axis=0, mode='wrap')
	pad = min(int(3 * sigma) + 1, len(points) - 1)
	# mirrored through the end points, so a straight end stays straight and stays put
	longer = np.concatenate([2 * points[0] - points[pad:0:-1], points, 2 * points[-1] - points[-2:-pad - 2:-1]])
	return nd.gaussian_filter1d(longer, sigma, axis=0, mode='nearest')[pad:pad + len(points)]


def _extend(points, depth, radius, half):
	"""Carry the first point on to where the tube still sits inside the stroke, keeping the bend it already had."""
	# the very tip of a thinned line wanders, so drop a little of it first
	points = _trim(points, 0.7 * half)
	span = min(1.4 * half, 0.5 * _length(points))
	near = _heading(points, span)
	further = _heading(_trim(points, span), span) if _length(points) > 1.5 * span else near
	# how much it turns per sample, on the way out to the end; a little less than measured, and never a hook
	turn = np.arctan2(near[0] * further[1] - near[1] * further[0], near @ further) / max(span, 1.0)
	turn = float(np.sign(turn) * min(max(abs(turn) * half - 0.12, 0.0), 0.3) / half)
	angle = np.arctan2(-near[0], -near[1])
	added, at = [], points[0]
	for _ in range(int(3.5 * half)):
		angle += turn
		at = at + (np.sin(angle), np.cos(angle))
		if depth(at) < 1.05 * radius:
			break
		added.append(at)
	return np.concatenate([added[::-1], points]) if added else points


def _centre_lines(mask, px, radius):
	"""The tubes as [(points (y, x) in canvas samples, closed, open_start, open_end)]."""
	scale = WORK / px
	work = nd.zoom(mask, scale, order=1, grid_mode=True, mode='grid-constant') > 0.5
	if not work.any():
		return []
	work = nd.binary_closing(np.pad(work, 2))[2:-2, 2:-2] | work
	inside = nd.distance_transform_edt(np.pad(work, 1))[1:-1, 1:-1]
	ridge = work & (inside >= nd.maximum_filter(inside, 3) - 1e-6)
	half = max(float(np.median(inside[ridge])), 2.0)
	high, wide = work.shape

	def depth(p):
		y, x = int(round(float(p[0]))), int(round(float(p[1])))
		return float(inside[y, x]) if 0 <= y < high and 0 <= x < wide else 0.0

	nodes, edges = _graph(_thin(work))
	edges = _tidy(nodes, edges, depth, half)
	edges, reaches = _cross_waists(nodes, edges, half)
	runs = _runs(nodes, edges, depth, half, reaches) if edges else []
	r = radius * scale
	for run in runs:
		points, closed, first, last = run[:4]
		points = _smooth(points, closed, 0.55 * half)
		if first:
			points = _extend(points, depth, r, half)
		if last:
			points = _extend(points[::-1], depth, r, half)[::-1]
		if first or last:
			# no crook where the carried-on end takes over
			points = _smooth(points, False, 0.45 * half)
		run[0] = points
	# a tube that butts against another must still touch it after both were smoothed
	for index, run in enumerate(runs):
		for at, joins in ((0, run[4]), (-1, run[5])):
			if not joins:
				continue
			others = np.concatenate([o[0] for k, o in enumerate(runs) if k != index] or [run[0][[at]]])
			gap = others - run[0][at]
			nearest = gap[np.argmin((gap**2).sum(1))]
			if np.hypot(*nearest) < 2 * half:
				fade = np.clip(1 - np.arange(len(run[0])) / (2 * half), 0, 1)[:, None]
				run[0] = run[0] + nearest * (fade if at == 0 else fade[::-1])

	lines = [((run[0] + 0.5) / scale - 0.5, run[1], run[2], run[3]) for run in runs]
	# a dot has no stroke to bend along: give it a stub of tube
	labels, count = nd.label(work, np.ones((3, 3)))
	covered = {labels[min(max(int(round(y)), 0), high - 1), min(max(int(round(x)), 0), wide - 1)] for run in runs for y, x in run[0]}
	for index, box in enumerate(nd.find_objects(labels), 1):
		if index in covered:
			continue
		centre = (np.array([(s.start + s.stop - 1) / 2 for s in box]) + 0.5) / scale - 0.5
		lines.append((np.array([centre, centre + (0.01, 0.01)]), False, False, False))
	return lines


# ── glow, shared with the retro segment materials (`lib/ui/retro/materials`) ──

def bloom(alpha, reach_px, strength=1.0, soften=0.30):
	"""A soft halo around a coverage mask `alpha`, fading out over `reach_px` pixels.

	The exponential falloff and the window to nothing at the reach are the halo round a neon tube in
	`render`, without the tube: a segment material has flat bars rather than a glass line, so it
	blooms from its coverage exactly as the tube lights the wall.
	"""
	alpha = np.asarray(alpha, np.float32)
	if strength <= 0 or reach_px <= 0 or not alpha.any():
		return np.zeros(alpha.shape, np.float32)
	solid = alpha > 0.35
	if not solid.any():
		solid = alpha > 0
	out = np.maximum(nd.distance_transform_edt(~solid).astype(np.float32) - 0.5, 0.0)
	far = max(float(reach_px), 1.0)
	halo = np.exp(-out / max(float(soften) * far, 0.5)) * np.clip(1.0 - out / far, 0.0, 1.0) ** 2
	halo = nd.gaussian_filter(halo, max(0.5, far * 0.035))
	return np.clip(halo * float(strength), 0.0, 1.0).astype(np.float32)


# ── picture ──────────────────────────────────────────────────────────────────

def _linear(c):
	c = np.asarray(c, np.float32)
	return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _srgb(c):
	c = np.clip(c, 0, 1)
	return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4, dtype=np.float32) - 0.055).astype(np.float32)


def _gas(colour: str, ink) -> np.ndarray:
	text = str(colour).strip().lstrip('#')
	if len(text) in (3, 6):
		text = text if len(text) == 6 else ''.join(c * 2 for c in text)
		rgb = [int(text[i:i + 2], 16) / 255 for i in (0, 2, 4)]
	elif min(ink) > 0.85:
		rgb = [0x19 / 255, 0xe3 / 255, 1.0]
	else:
		rgb = ink[:3]
	linear = _linear(rgb)
	return linear / max(float(linear.max()), 1e-3)


def _nearest(shape, lines, spacing, pad):
	"""For every sample near a tube: distance to the centre line, the direction from it, and how far along from an open end."""
	best = np.full(shape, 1e6, np.float32)
	dy, dx, end = np.zeros(shape, np.float32), np.zeros(shape, np.float32), np.full(shape, 1e6, np.float32)
	for points, closed, first, last in lines:
		points = _resample(points, spacing)
		along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))])
		for i in range(len(points) - 1):
			a, b = points[i], points[i + 1]
			y0, x0 = (max(int(min(a[k], b[k]) - pad), 0) for k in (0, 1))
			y1, x1 = (min(int(max(a[k], b[k]) + pad) + 2, shape[k]) for k in (0, 1))
			if y1 <= y0 or x1 <= x0:
				continue
			step = b - a
			py = np.arange(y0, y1, dtype=np.float32)[:, None] - np.float32(a[0])
			px = np.arange(x0, x1, dtype=np.float32)[None] - np.float32(a[1])
			sy, sx = np.float32(step[0]), np.float32(step[1])
			t = np.clip((py * sy + px * sx) / max(float(sy * sy + sx * sx), 1e-6), 0, 1)
			oy, ox = py - t * sy, px - t * sx
			d = np.sqrt(oy * oy + ox * ox)
			box = (slice(y0, y1), slice(x0, x1))
			closer = d < best[box]
			s = along[i] + t * (along[i + 1] - along[i])
			from_end = np.full(d.shape, 1e6, np.float32)
			if first:
				from_end = np.minimum(from_end, s)
			if last:
				from_end = np.minimum(from_end, along[-1] - s)
			for target, value in ((best, d), (dy, oy), (dx, ox), (end, from_end)):
				np.copyto(target[box], value, where=closer)
	return best, dy, dx, end


def _wall(shape, lines, burn, px, reach, spread=0.055):
	"""Light on the wall from the whole line: each bit of tube a small source, so one tube falls off as one over the distance."""
	step = max(px / 80.0, 1.0)
	small = (int(shape[0] / step) + 2, int(shape[1] / step) + 2)
	source = np.zeros(small, np.float32)
	for points, *_ in lines:
		points = _resample(points, step * 0.6)
		# a stretch that burns low lights the wall less; taken at the source, so the light on the wall stays smooth
		share = _length(points) / len(points) / step * nd.map_coordinates(burn, points.T, order=1, mode='nearest')
		at = points / step
		base = np.floor(at).astype(int)
		f = at - base
		for oy in (0, 1):
			for ox in (0, 1):
				weight = (f[:, 0] if oy else 1 - f[:, 0]) * (f[:, 1] if ox else 1 - f[:, 1]) * share
				y, x = np.clip(base[:, 0] + oy, 0, small[0] - 1), np.clip(base[:, 1] + ox, 0, small[1] - 1)
				np.add.at(source, (y, x), weight.astype(np.float32))
	far = reach * px / step
	stand = max(spread * px / step, 1.0)
	r = np.arange(-int(far) - 1, int(far) + 2, dtype=np.float32)
	rho = np.hypot(r[:, None], r[None])
	kernel = stand / (rho**2 + stand**2) / np.pi * np.clip(1 - (rho / far) ** 2, 0, 1) ** 2
	light = np.maximum(fftconvolve(source, kernel, mode='same'), 0).astype(np.float32)
	# the transform leaves a trace of noise everywhere; the light has to end
	light = np.maximum(light - 0.002, 0)
	y = np.arange(shape[0], dtype=np.float32) / step
	x = np.arange(shape[1], dtype=np.float32) / step
	return nd.map_coordinates(light, np.meshgrid(y, x, indexing='ij'), order=1, mode='nearest')


def render(canvas, colour='', tube=0.042, glow=0.55, reach=0.42, flicker=0.0, ends=1.0, outline=0.0, volume=0.0):
	px, shape, light = canvas.px, canvas.shape, canvas.light
	radius = max(float(tube) * px, min(0.058 * px, 2.3))
	reach = min(float(reach), 0.45)
	# the line is bent for the plain tube, so that every size has the same letterforms
	mask = canvas.mask
	if outline >= 0.5:
		# the tube round the edge: the centre line of a thin ring just inside it
		inside = mask > 0.5
		ring = inside & ~nd.binary_erosion(inside, iterations=max(int(np.ceil(radius * 3.2)), 2))
		mask = ring.astype(np.float32)
	lines = _centre_lines(mask, px, radius)
	# small signs get fatter glass to read across a room: 1.35 times at 110 px, 1.7 times at 40 px
	radius *= float(np.interp(px, (40, 110, 180), (1.7, 1.35, 1.0)))
	small = float(smoothstep(180, 60, px))
	if not lines:
		return np.zeros((*shape, 4), np.float32)
	gas = _gas(colour, canvas.ink)
	white = np.ones(3, np.float32)
	level = float(light.level)

	d, oy, ox, end = _nearest(shape, lines, max(radius / 3, 1.5), radius * 2 + 3)
	u = np.clip(d / radius, 0, 1)
	cover = np.clip(radius - d + 0.5, 0, 1)

	# how hard each stretch burns: always a little uneven, much more with flicker
	wander = canvas.noise(0.3, salt=3)
	burn = 1 + 0.045 * np.clip(wander, -2, 2)
	if flicker > 0:
		burn = burn - float(flicker) * 0.75 * smoothstep(-0.2, 1.4, canvas.noise(0.22, salt=4, octaves=2))
	burn = np.clip(burn, 0.12, 1.1).astype(np.float32)

	# ── the tube ──
	# across the section: glass wall, the coloured gas, the white-hot middle
	deep = gas**1.15 * 0.55
	body = gas * 0.93 + white * 0.015
	hot = gas * 0.25 + white * 0.75
	inner = smoothstep(0.93, 0.5, u)[..., None]
	core = np.exp(-(u / 0.36) ** 2.2)[..., None]
	colour_lin = deep + (body - deep) * inner
	colour_lin = colour_lin + (hot - colour_lin) * core * np.clip(burn, 0, 1)[..., None] ** 2
	colour_lin = colour_lin * (0.12 + 0.88 * burn)[..., None]

	# the skin of the glass, a shade darker than the gas it holds
	skin = smoothstep(0.78, 0.97, u) * smoothstep(3.0, 9.0, radius)
	colour_lin = colour_lin * (1 - 0.45 * skin)[..., None]

	# the room caught on the glass: a thin line on the side towards the light, a fainter one of sky opposite
	length = np.maximum(d, 1e-3)
	nx, ny, nz = ox / length * u, oy / length * u, np.sqrt(1 - u * u)
	tx, ty, tz = light.toward
	half = np.array([tx, ty, tz + 1], np.float32)
	half /= np.linalg.norm(half)
	shine = np.clip(nx * half[0] + ny * half[1] + nz * half[2], 0, 1) ** 60
	sky = np.clip(-nx * half[0] - ny * half[1] + nz * half[2], 0, 1) ** 24 * smoothstep(0.55, 0.85, u)
	fine = float(smoothstep(2.0, 6.0, radius))
	key, ambient = np.asarray(light.key, np.float32), np.asarray(light.ambient, np.float32)
	soft = 1 - 0.55 * float(light.overcast)
	room = fine * (0.2 + 0.8 * level)
	colour_lin = colour_lin + key * (shine * room * 0.5 * soft)[..., None] + ambient * (sky * room * 0.12)[..., None]

	# and the long glint every photograph of a tube has, a hair inside the wall on the lit side
	side = np.clip((ox * tx + oy * ty) / length / max(float(np.hypot(tx, ty)), 1e-3), 0, 1)
	glint = np.exp(-((u - 0.68) / 0.085) ** 2) * side**2 * fine * (0.16 + 0.34 * level) * soft
	colour_lin = colour_lin + (white * 0.6 + key * 0.4 - colour_lin) * glint[..., None]

	# blocked-out ends: black paint over the last of the glass
	if ends > 0:
		paint = smoothstep(0.7, -0.7, end - radius * (1.15 - 0.75 * small)) * float(ends) * float(smoothstep(1.6, 3.5, radius)) * (1 - 0.7 * float(smoothstep(110, 40, px)))
		black = 0.006 + ambient * ((0.015 + 0.02 * level) * nz + 0.09 * level * sky)[..., None] + key * (shine * room * 0.25)[..., None]
		# a ring of glow escaping where the paint begins
		lip = np.exp(-((end - radius * (1.4 - 0.75 * small)) / (radius * 0.28)) ** 2) * float(ends) * fine
		colour_lin = colour_lin + (hot - colour_lin) * (lip * 0.25)[..., None]
		colour_lin = colour_lin + (black - colour_lin) * paint[..., None]
		lit = 1 - paint
	else:
		lit = 1.0

	tube_layer = np.empty((*shape, 4), np.float32)
	tube_layer[..., :3] = _srgb(colour_lin) * cover[..., None]
	tube_layer[..., 3] = cover

	# ── the wall ──
	wall = _wall(shape, lines, burn, px, reach)
	# daylight drowns most of it
	strength = float(glow) * (0.62 - 0.34 * level)
	# the light close round the glass, on top of what reaches the wall
	out_from = np.maximum(d - radius, 0)
	halo = np.exp(-out_from / (radius * 0.55)) * burn * float(glow) * (0.34 - 0.18 * level) * np.clip(d < radius * 2 + 2, 0, 1)
	halo = halo * smoothstep(radius * 2 + 2, radius * 1.4, d)
	amount = wall * strength + halo
	alpha = np.clip(_srgb(amount * 0.62), 0, 0.85)
	# strong light on a wall washes a touch towards white, faint light keeps the pure hue
	tint = _srgb(gas + (white - gas) * (0.08 * smoothstep(0.15, 0.7, amount))[..., None])
	glow_layer = np.empty((*shape, 4), np.float32)
	glow_layer[..., :3] = tint * alpha[..., None]
	glow_layer[..., 3] = alpha

	# ── the air: a wide soft body of light, uneven as haze is; the kernel ends it inside the canvas ──
	if volume > 0:
		air = _wall(shape, lines, burn, px, 0.45, spread=0.14)
		haze = np.clip(0.9 + 0.17 * canvas.noise(0.3, salt=9, octaves=3), 0.4, 1.3)
		thick = np.clip(air / max(float(np.percentile(air, 99)), 1e-6), 0, 1) ** 0.8 * haze * float(volume)
		density = np.clip(thick * (0.95 - 0.3 * level), 0, 0.8).astype(np.float32)
		air_layer = np.empty((*shape, 4), np.float32)
		air_layer[..., :3] = _srgb(gas + (white - gas) * 0.08) * density[..., None]
		air_layer[..., 3] = density
		glow_layer = over(glow_layer, air_layer)

	# ── the tube's shadow, thrown down and a little away from the light ──
	drop = (radius * 1.15, -float(tx) * radius * 0.5)
	solid = np.clip(radius * 1.05 - d + 0.5, 0, 1)
	shadow = nd.gaussian_filter(nd.shift(solid, drop, order=1), radius * 0.55)
	shadow_layer = np.zeros((*shape, 4), np.float32)
	shadow_layer[..., 3] = shadow * (0.22 + 0.3 * level * (1 - 0.35 * float(light.overcast)))

	out = over(tube_layer, over(glow_layer, shadow_layer))
	return np.clip(out, 0, 1).astype(np.float32)


def render_gpu(canvas, colour='', tube=0.042, glow=0.55, reach=0.42, flicker=0.0, ends=1.0, outline=0.0, volume=0.0) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`neongpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import neongpu
	return neongpu.render_gpu(canvas, colour=colour, tube=tube, glow=glow, reach=reach, flicker=flicker, ends=ends, outline=outline, volume=volume)
