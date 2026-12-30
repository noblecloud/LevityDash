"""Numbers made of fair-weather cumulus: a soft volume of vapour heaped along each stroke, lit through.

How the picture is built:

1.	A round tube along each stroke, pulled in from the outline, and a few large balls heaped on it: stroke-sized ones along the middle and
	half that size over it and along the rim, sizes mixed so that a stroke is never a string of equal beads.
2.	They are joined by a smooth union into one field of distance in three dimensions, so the creases between billows are soft valleys.
3.	Density rises from nothing to full over a visible width: narrow and grainy on the sunlit side, wide and ragged on the lee and below.
4.	The sun is carried through the volume, so each billow shades its neighbour softly, and light that scatters many times keeps the shade
	luminous. The whole number is also shaded as one mass: white along the tops, a smooth blue-grey underneath.
5.	A few soft wisps trail off downwind. Gaps between glyphs and the holes in them are kept clear.

The volume is worked out at about 150 samples to the text's height and scaled up: vapour holds nothing finer that would be missed.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage as nd

from . import noise as smooth_noise
from . import over, smoothstep

__all__ = ['CAST', 'ICON', 'ORBIT', 'REACH', 'SETTINGS', 'render', 'render_gpu']

REACH = (0.20, 0.20, 0.20, 0.20)

#: A clock's colon may carry the orbiting nodules: each is a bulge of the dot's own cloud (`orbit`, `orbit-radius` on the look).
ORBIT = True

#: A clock may carry the weather icon joined to its first digit (`icon`, gooicon.py), rendered as part of the cloud.
ICON = True

#: The cloud may throw a soft cast shadow of its own picture (`cast`, `cast-softness`, `cast-color`, `cast-strength`).
CAST = True

SETTINGS = {
	'puff': (0.7, 0.0, 1.5, 'how far the billows swell past the letters (above 1: very puffy)'),
	'detail': (0.6, 0.0, 1.0, 'how much fine lumps break up the big ones'),
	'wisps': (0.5, 0.0, 1.0, 'ragged tufts around the rim'),
	'softness': (0.5, 0.0, 1.0, 'how soft the rim is'),
	'shade': (0.55, 0.0, 1.0, 'how dark the undersides are'),
	'storm': (0.0, 0.0, 1.0, 'from fair-weather white to a dark thundercloud base'),
}

class _Spots:
	"""Points kept apart from each other, filed by where they are so that only the neighbours are asked."""

	def __init__(self, widest: float):
		self.size, self.cells = max(widest, 1.0), {}

	def take(self, x: int, y: int, gap: float) -> bool:
		"""Keeps (x, y) if every point kept so far is at least `gap` away (`gap` at most `widest`), and says whether it did."""
		i, j = int(x // self.size), int(y // self.size)
		limit = gap * gap
		for bx, by in self.cells.get((i, j), ()):
			if (x - bx) * (x - bx) + (y - by) * (y - by) <= limit:
				return False
		# told to all nine cells around, so that a question is one look
		for dx in (-1, 0, 1):
			for dy in (-1, 0, 1):
				self.cells.setdefault((i + dx, j + dy), []).append((x, y))
		return True


class _Draws:
	"""The rng's next doubles, drawn in batches: the same stream as calling `rng.uniform`/`rng.random` one at a time
	(tests check it), ten times quicker for the loops below. `finish` hands back to `rng` after exactly the doubles used."""

	def __init__(self, rng, chunk: int = 8192):
		self.rng, self.chunk = rng, chunk
		self.clone = np.random.Generator(type(rng.bit_generator)())
		self.clone.bit_generator.state = rng.bit_generator.state
		self.pool = self.clone.random(chunk).tolist()
		self.at, self.used = 0, 0

	def raw(self) -> float:
		if self.at >= self.chunk:
			self.pool = self.clone.random(self.chunk).tolist()
			self.at = 0
		v = self.pool[self.at]
		self.at += 1
		self.used += 1
		return v

	def uniform(self, low: float, high: float) -> float:
		return math.fma(self.raw(), high - low, low)   # numpy's uniform is a fused multiply-add

	def finish(self) -> None:
		if self.used:
			self.rng.random(self.used)
		self.used = 0


def _balls(signed: np.ndarray, px: float, stroke: float, local: np.ndarray, puff: float, rng) -> list:
	"""Where the billows go: (x, y, z, radius) in picture pixels, z towards the viewer."""
	depth = np.maximum(-signed, 0)
	balls = []
	# above the default the billows get bigger and fewer, mixed in size, and swell further past the letters
	grow = 1 + 0.75 * max(puff - 0.7, 0)

	# stroke-sized billows along the middle
	ridge = (depth > 0) & (depth >= nd.maximum_filter(depth, 3) - 1e-3)
	ys, xs = np.nonzero(ridge)
	taken = _Spots(float(local.max()) * 1.85)
	if len(ys):
		order = rng.permutation(len(ys))
		ys, xs = ys[order], xs[order]
		draw = _Draws(rng)
		# plain numbers: this loop asks about thousands of places
		for y, x, here, deep in zip(ys.tolist(), xs.tolist(), local[ys, xs].tolist(), depth[ys, xs].tolist()):
			if deep < here * 0.6:
				continue
			r = here * draw.uniform(0.8, 1.4) * grow
			r = min(r, deep + here * 0.34 * puff * draw.uniform(-0.5, 1.0))
			if not taken.take(x, y, here * draw.uniform(1.15, 1.85)):
				continue
			balls.append((x + here * draw.uniform(-0.15, 0.15), y + here * draw.uniform(-0.15, 0.1), here * draw.uniform(-0.3, 0.55), r))
		draw.finish()

	# half that size, riding high on the tube and making the outline
	ys, xs = np.nonzero(depth > 0)
	taken = _Spots(float(local.max()) * 1.4)
	if len(ys):
		order = rng.permutation(len(ys))
		ys, xs = ys[order], xs[order]
		draw = _Draws(rng)
		# plain numbers: this loop asks about thousands of places
		for y, x, here, deep in zip(ys.tolist(), xs.tolist(), local[ys, xs].tolist(), depth[ys, xs].tolist()):
			r = here * draw.uniform(0.42, 0.78) * (grow if draw.raw() < 0.55 else 1.0)
			r = min(r, deep + r * puff * draw.uniform(-0.3, 0.65))
			if r < here * 0.36 or not taken.take(x, y, (here * draw.uniform(0.95, 1.4))):
				continue
			# rim balls sit near the middle plane, inner ones stand proud of the tube
			inward = min(deep / (here + 1e-6), 1.0)
			balls.append((x, y, here * (0.75 * inward) * draw.uniform(0.5, 1.1) - r * 0.25, r))
		draw.finish()
	return balls


def _union(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
	"""Smooth union of two distance fields: the crease between them is filled over about `k`."""
	h = np.maximum(k - np.abs(a - b), 0)
	return np.minimum(a, b) - h * h * (0.25 / k)


def _noise3(shape: tuple, cell: float, rng) -> np.ndarray:
	"""Smooth noise in a volume, blobs about `cell` samples wide, about -1 to 1."""
	grid = rng.random(tuple(int(n / cell) + 4 for n in shape)).astype(np.float32) * 2 - 1
	coords = [np.arange(n, dtype=np.float32) / cell + 1 for n in shape]
	# separable linear interpolation with eased weights: far quicker than a spline and as smooth as vapour needs
	for axis, at in enumerate(coords):
		low = at.astype(np.intp)
		t = at - low
		t = (t * t * (3 - 2 * t)).reshape([-1 if i == axis else 1 for i in range(3)])
		a = np.take(grid, low, axis=axis)
		a *= 1 - t
		a += np.take(grid, low + 1, axis=axis) * t
		grid = a
	return grid * 1.7


def _carry(rho: np.ndarray, toward: tuple) -> np.ndarray:
	"""Optical depth from every sample to the edge of the volume towards `toward` (x, y, z), swept a slice at a time along its main axis.
	`rho` is (z, y, x) optical depth per sample."""
	step = (toward[2], toward[1], toward[0])
	main = int(np.argmax(np.abs(step)))
	lead = abs(step[main])
	others = [i for i in range(3) if i != main]
	vol = np.ascontiguousarray(rho.transpose(main, *others))  # sideways light: slices side by side in memory are far quicker
	if step[main] > 0:
		vol = vol[::-1]
	out = np.empty_like(vol)
	carried = np.zeros_like(vol[0])
	shifts = [step[i] / lead for i in others]
	for n in range(vol.shape[0]):
		for axis, s in enumerate(shifts):
			t = abs(s)
			if t < 1e-3:
				continue
			moved = carried * (1 - t)
			here = [slice(None)] * 2
			there = [slice(None)] * 2
			here[axis], there[axis] = (slice(None, -1), slice(1, None)) if s > 0 else (slice(1, None), slice(None, -1))
			moved[tuple(here)] += carried[tuple(there)] * t
			carried = moved
		out[n] = carried + vol[n] * (0.5 / lead)
		carried = carried + vol[n] * (1 / lead)
	if step[main] > 0:
		out = out[::-1]
	return out.transpose(*np.argsort((main, *others)))


def _allowed(signed: np.ndarray, px: float) -> np.ndarray:
	"""How far past the outline (pixels) cloud may reach at each place, so that holes and gaps between glyphs stay open."""
	allowed = np.full(signed.shape, 1e9, np.float32)
	solid = signed < 0
	holes, count = nd.label(nd.binary_fill_holes(solid) & ~solid)
	if count:
		for index, radius in enumerate(nd.maximum(signed, holes, np.arange(1, count + 1)), 1):
			allowed[holes == index] = radius * 0.14
	glyphs, count = nd.label(solid)
	if 1 < count <= 24:
		first = np.full(signed.shape, 1e9, np.float32)
		second = first.copy()
		for index in range(1, count + 1):
			far = nd.distance_transform_edt(glyphs != index).astype(np.float32)
			second = np.minimum(second, np.maximum(first, far))
			first = np.minimum(first, far)
		# half the gap between the two nearest glyphs, less a channel of air down the middle
		half = (first + second) / 2
		channel = np.maximum(0.017 * px, 1.4)
		np.minimum(allowed, np.maximum(half - channel, half * 0.25), out=allowed)
	return allowed


def _linear(c):
	c = np.asarray(c, np.float32)
	return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _srgb(c):
	c = np.clip(c, 0, 1)
	return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


def render(canvas, puff=0.7, detail=0.6, wisps=0.5, softness=0.5, shade=0.55, storm=0.0) -> np.ndarray:
	px, light = float(canvas.px), canvas.light
	height, width = canvas.shape
	# Lumps need room to show: they calm down on tiny text, where only the letter matters.
	big_text = float(smoothstep(22, 120, px))
	rng = canvas.rng(7)

	# ---- the shape, on a coarser grid ----
	f = max(round(px / 140), 1)
	small = ((height + f - 1) // f, (width + f - 1) // f)
	signed = (canvas.distance * px).astype(np.float32)
	stroke = float(np.clip(canvas.stroke, 0.035, 0.13)) * px
	depth = np.maximum(-signed, 0)
	# the half-width of the stroke around each pixel: thin parts (the degree sign) get small lumps, or their holes would close
	local = nd.maximum_filter(depth, max(int(stroke * 2.2), 3))
	local = np.minimum(nd.gaussian_filter(local, stroke * 0.4), stroke * 1.25)
	balls = _balls(signed, px, stroke, local, puff, rng)

	def shrink(a):
		return nd.zoom(a, (small[0] / height, small[1] / width), order=1, mode='nearest', grid_mode=True, prefilter=False)

	def grow(a):
		return nd.zoom(a, (height / small[0], width / small[1]), order=1, mode='nearest', grid_mode=True, prefilter=False)

	u = px / f  # the text's height in coarse samples
	s_signed = shrink(signed) / f
	s_local = shrink(local) / f
	reach = max([(abs(z) + r) for _, _, z, r in balls], default=stroke) / f
	half = int(reach + 0.035 * u) + 3
	zs = np.arange(-half, half + 1, dtype=np.float32)
	shape = (len(zs),) + small

	# the tube under the billows, pulled in from the outline so that the balls and not the tube make the edge
	pull = s_local * (0.07 + 0.1 * puff) * big_text
	inner = -s_signed - pull
	radius = np.maximum(s_local - pull, 0.7)
	side = np.maximum(radius - inner, 0)
	field = np.sqrt(side[None] ** 2 + (zs[:, None, None] / 0.85) ** 2) - radius[None]
	field = field.astype(np.float32)

	k = max(float(np.clip(canvas.stroke, 0.035, 0.13)) * u * 0.3, 0.8)
	for x, y, z, r in balls:
		x, y, z, r = (x + 0.5) / f - 0.5, (y + 0.5) / f - 0.5, z / f, r / f
		box = r + k + 0.045 * u + 1
		y0, y1 = max(int(y - box), 0), min(int(y + box) + 2, small[0])
		x0, x1 = max(int(x - box), 0), min(int(x + box) + 2, small[1])
		z0, z1 = max(int(z - box) + half, 0), min(int(z + box) + half + 2, len(zs))
		if y0 >= y1 or x0 >= x1 or z0 >= z1:
			continue
		dy = np.arange(y0, y1, dtype=np.float32) - np.float32(y)
		dx = np.arange(x0, x1, dtype=np.float32) - np.float32(x)
		dz = zs[z0:z1] - np.float32(z)
		d = np.sqrt(dz[:, None, None] ** 2 + dy[None, :, None] ** 2 + dx[None, None] ** 2) - np.float32(r)
		window = field[z0:z1, y0:y1, x0:x1]
		window[...] = _union(window, d, k)

	# which way the outline faces: the rim is soft and ragged downwind and underneath, tighter where the sun strikes
	smooth_signed = nd.gaussian_filter(s_signed, max(stroke / f * 0.6, 1.0))
	gy, gx = np.gradient(smooth_signed)
	length = np.sqrt(gx * gx + gy * gy) + 0.25
	gx, gy = gx / length, gy / length
	loose = smoothstep(-0.2, 0.95, 0.75 * gx + 0.65 * gy).astype(np.float32)
	patches = smooth_noise(small, max(0.16 * u, 1.0), canvas.rng(21))
	loose = np.clip(loose * (0.8 + 0.35 * patches) + 0.12 * patches, 0, 1).astype(np.float32)

	# turbulence: a gentle swell everywhere, a finer grain that shows at the rim
	grand = float(smoothstep(60, 220, px))
	swell = _noise3(shape, max(0.062 * u, 1.5), canvas.rng(31))
	field += swell * ((0.008 + 0.006 * loose[None]) * u * big_text)
	del swell
	mid = _noise3(shape, max(0.03 * u, 1.3), canvas.rng(32))
	field += mid * ((0.0035 + 0.007 * loose[None]) * u * grand * (0.4 + detail))
	del mid
	grain = _noise3(shape, max(0.014 * u, 1.2), canvas.rng(33))
	field += grain * ((0.002 + 0.004 * loose[None]) * u * grand * (0.4 + detail))
	del grain

	# ---- density: it fades in over a width, never a skin ----
	soft = np.maximum(u * (0.002 + 0.02 * softness) * (1 + 2.6 * loose), 0.6)[None].astype(np.float32)
	soft *= 0.4 + 0.6 * big_text
	rho = np.clip(0.5 - field / (2 * soft), 0, 1)
	rho *= rho * (3 - 2 * rho)
	del field

	# ---- light through the volume ----
	lx, ly, lz = light.toward
	lz *= 0.55  # more from the side than the screen's light, or every lump is lit flat from the front
	norm = float(np.sqrt(lx * lx + ly * ly + lz * lz)) or 1.0
	lx, ly, lz = lx / norm, ly / norm, lz / norm
	sun_tau = _carry(rho / np.float32(0.032 * u), (lx, ly, lz))
	sky_tau = _carry(rho / np.float32(0.11 * u), (0.0, -0.94, 0.34))
	# light scattered many times reaches much deeper than the straight beam
	sun = 0.62 * np.exp(-sun_tau) + 0.38 * np.exp(-0.22 * sun_tau)
	openness = np.exp(-sky_tau)
	del sun_tau, sky_tau

	# seen from the front (large z first)
	step = np.float32(1 / max(0.014 * u, 0.6))
	tau = rho * step
	before = np.cumsum(tau[::-1], axis=0)[::-1] - tau
	seen = np.exp(-before) * (1 - np.exp(-tau))
	del tau, before
	alpha = seen.sum(0)
	weight = alpha + 1e-5
	sun = (seen * sun).sum(0) / weight
	openness = (seen * openness).sum(0) / weight
	front = (seen * zs[:, None, None]).sum(0) / weight
	del seen, rho

	def inside_blur(a, s):
		"""Blurred using only the cloud's own samples, so that the rim takes its values from the cloud beside it."""
		return nd.gaussian_filter(a * alpha, s) / (nd.gaussian_filter(alpha, s) + 1e-4)

	# the roundness of the billows as they are seen, on top of what the volume already shades
	surface = inside_blur(front, max(0.012 * u, 0.7))
	fy, fx = np.gradient(surface)
	fy, fx = fy * 1.9, fx * 1.9
	# the soft valley where two billows meet sees less of everything
	valley = np.clip((inside_blur(front, 0.035 * u) - surface) / (0.024 * u), 0, 1)
	n_len = np.sqrt(fx * fx + fy * fy + 1)
	facing = (-fx * lx - fy * ly + lz) / n_len
	# and the whole stroke under them, so light and shade also fall in large shapes
	broad = nd.gaussian_filter(np.sqrt(np.clip(-s_signed * (2 * s_local + 2 - -s_signed), 0, None)), max(0.02 * u, 1.0))
	by, bx = np.gradient(broad)
	b_len = np.sqrt(bx * bx + by * by + 1)
	whole = (-bx * lx - by * ly + lz) / b_len
	lambert = 0.72 * smoothstep(-0.35, 1.0, facing) + 0.28 * smoothstep(-0.5, 0.9, whole)

	lit = (smoothstep(0.02, 0.95, sun) * (0.18 + 0.82 * lambert) + 0.1 * lambert) * (1 - 0.5 * valley)
	lit = inside_blur(lit, max(0.004 * u, 0.5))
	# scattering blurs the shading, most of all in the shade: nothing gets a pebble's hard terminator
	spread = inside_blur(lit, max(0.022 * u, 1.0))
	mix = np.clip(0.08 + 0.52 * (1 - spread), 0, 0.62)
	lit = lit * (1 - mix) + spread * mix

	# a low sun grazes every billow and would stripe the strokes: let it pool more broadly
	low_sun = max(float(np.clip((0.6 + ly) * 2.2, 0, 1)), 0.5 * float(1 - np.clip(light.level / 0.8, 0, 1)))
	if low_sun > 0:
		pooled = inside_blur(lit, max(0.045 * u, 1.0))
		sunny = smoothstep(-0.55, 0.85, whole)
		lit = lit + (0.55 * pooled + 0.45 * (0.25 + 0.6 * sunny) - lit) * 0.6 * low_sun

	# ---- scale up, and crumble the rim a little at full size ----
	yy = np.arange(height, dtype=np.float32)[:, None]
	xx = np.arange(width, dtype=np.float32)[None]

	def noise(size, salt, octaves=1):
		halfway = ((height + 1) // 2, (width + 1) // 2)
		a = smooth_noise(halfway, max(size * px / 2, 1.0), canvas.rng(salt), octaves, 0.6)
		return nd.zoom(a, (height / halfway[0], width / halfway[1]), order=1, mode='nearest', grid_mode=True, prefilter=False)

	tug = px * 0.0042 * big_text * (0.5 + detail)
	y = yy + noise(0.03, 14, 3) * tug
	x = xx + noise(0.03, 15, 3) * tug
	# crumbs: the sunlit rim breaks into small clumps
	lit_side = 1 - grow(smoothstep(0.1, 0.8, loose))
	crumb = px * 0.0036 * grand * detail * lit_side
	y = y + noise(0.014, 18, 2) * crumb
	x = x + noise(0.014, 19, 2) * crumb
	coords = ((y + 0.5) / f - 0.5, (x + 0.5) / f - 0.5)

	def lift(a, order=1):
		return nd.map_coordinates(a, coords, order=order, mode='nearest', prefilter=False)

	def lift_full(a, at):
		return nd.map_coordinates(a, np.broadcast_arrays(*at), order=1, mode='nearest', prefilter=False)

	covered = np.clip(alpha * 1.6, 0, 1)
	lit = lift(nd.gaussian_filter(lit * covered, 0.6) / (nd.gaussian_filter(covered, 0.6) + 1e-4))
	openness = lift(inside_blur(openness, max(0.014 * u, 0.6)))
	alpha = np.clip(lift(alpha), 0, 1)

	# the rim at full size: grainy and firm where the sun strikes it, left soft downwind and underneath
	leeward = smoothstep(0.1, 0.8, lift(loose))
	firm = smoothstep(0.08, 0.86, alpha)
	alpha = alpha + (firm - alpha) * min(1.2 * (1 - softness), 1.0) * (1 - leeward) * big_text
	grit = noise(0.016, 26, 3) * (grand * detail)
	edge = 4 * alpha * (1 - alpha)
	alpha = np.clip(alpha + grit * edge * (0.22 + 0.2 * (1 - leeward)), 0, 1)
	lit = np.clip(lit + grit * 0.035 * smoothstep(0.45, 0.9, lit) * (0.3 + edge), 0, 1)

	allowed = _allowed(signed, px)

	# ---- wisps: thin vapour drawn out from the lee side and underneath, fibrous and torn, never a shape of its own ----
	if wisps > 0 and big_text > 0.3:
		# the cloud itself smeared downwind, then torn by stretched, tugged noise
		drift = alpha
		for share, keep in ((0.022, 0.85), (0.046, 0.65), (0.075, 0.45)):
			step = share * px * (0.5 + wisps)
			drift = np.maximum(drift, nd.shift(alpha, (step * 0.12, step), order=1, mode='constant') * keep)
		drift = nd.gaussian_filter(drift, 0.012 * px)
		halfway = ((height + 1) // 2, (width + 1) // 2)
		fibres = smooth_noise(halfway, max(0.022 * px / 2, 1.0), canvas.rng(25), 3, 0.65, (3.2, 1.0))
		fibres = nd.zoom(fibres, (height / halfway[0], width / halfway[1]), order=1, mode='nearest', grid_mode=True, prefilter=False)
		fibres = lift_full(fibres, (yy + noise(0.07, 27, 2) * px * 0.018, xx + noise(0.07, 28, 2) * px * 0.012))
		where = smoothstep(0.0, 1.4, noise(0.19, 29) + 0.35)
		streak = smoothstep(-0.5, 1.6, fibres) * where * drift * min(wisps * 2, 1.0)
		# they take the light of the cloud they come from
		near = nd.gaussian_filter(shrink(lit * alpha), 0.03 * u) / (nd.gaussian_filter(shrink(alpha), 0.03 * u) + 1e-5)
		near = grow(near)
		share = (streak * (1 - alpha)) / (alpha + streak * (1 - alpha) + 1e-5)
		lit = lit * (1 - share) + np.clip(near + 0.08, 0, 1) * share
		openness = openness * (1 - share) + 0.7 * share
		alpha = alpha + streak * (1 - alpha)

	alpha = alpha * (smoothstep(px * 0.012, -px * 0.008, signed - allowed) if px > 60 else smoothstep(1.0, -0.5, signed - allowed))

	# tiny text: gentle shading only, and the letter itself solid and crisp
	lit = lit * big_text + (0.55 + 0.45 * lit) * (1 - big_text)
	if big_text < 1:
		alpha = np.maximum(alpha, canvas.mask * (1 - big_text))
	alpha = np.maximum(alpha, smoothstep(0.0, -max(stroke / px * 0.35, 1.2 / px), canvas.distance)).astype(np.float32)

	# ---- the number as one mass: white along the tops, shade gathering below ----
	ys = np.nonzero(canvas.mask.max(axis=1) > 0.5)[0]
	top, bottom = (ys[0], ys[-1]) if len(ys) else (0, height - 1)
	rows = yy + noise(0.25, 23) * 0.06 * px
	down = np.clip((rows - top) / max(bottom - top, 1), 0, 1)
	low = smoothstep(0.12, 1.0, down) * big_text
	lit = lit * (1 - (0.25 + 0.75 * shade) * 0.68 * low) + 0.10 * (1 - smoothstep(0.0, 0.5, down)) * lit
	lit = np.clip(lit, 0, 1)

	# ---- colour, in linear light ----
	night = float(1 - np.clip(light.level / 0.8, 0, 1))
	grey = float(np.clip(light.overcast, 0, 1))
	key = np.asarray(light.key, np.float32)
	sky = np.asarray(light.ambient, np.float32)
	white = np.ones(3, np.float32)
	warm = float(np.clip((key[0] - key[2] - 0.2) / 0.5, 0, 1))

	sunlit = white + (key - white) * (0.12 + 0.72 * warm)
	sunlit = sunlit * (1 - warm) + _linear((1.0, 0.845, 0.69)) * warm
	sunlit = sunlit * (1 - grey) + _linear((0.955, 0.965, 0.98)) * grey
	shadow = sky * 0.48 + white * 0.025
	shadow = shadow * (1 - warm) + _linear((0.52, 0.50, 0.69)) * warm
	shadow = shadow * (1 - grey) + _linear((0.64, 0.68, 0.75)) * grey
	deep = shadow * np.array((0.68, 0.70, 0.76), np.float32)  # hollows and the very base
	if night > 0:
		sunlit = sunlit * (1 - night) + _linear((0.74, 0.82, 0.96)) * night
		shadow = shadow * (1 - night) + _linear((0.27, 0.34, 0.50)) * night
		deep = deep * (1 - night) + _linear((0.17, 0.22, 0.36)) * night

	tone = np.clip(lit * 1.08, 0, 1)
	tone = tone * tone * (3 - 2 * tone) * 0.55 + tone * 0.45
	tone = tone ** (1.05 - 0.12 * warm - 0.35 * grey)
	base = np.clip(shade * 1.5 * (0.6 * low + 0.55 * (1 - openness)) * (1 - tone), 0, 1)
	colour = shadow + (deep - shadow) * base[..., None]
	colour = colour + (sunlit - colour) * tone[..., None]
	# the sky's light on whatever looks up at it
	colour = colour + (sky * 0.6 + white * 0.4 - colour) * (0.16 * openness * (1 - tone) * (1 - 0.7 * warm) * (1 - night))[..., None]

	if storm > 0:
		slate = np.array((0.36, 0.42, 0.54), np.float32)
		colour = colour * (1 - storm * (1 - slate * (1.45 - 1.05 * low[..., None])).clip(0, 1))

	colour = np.clip(colour, 0, 1) * _linear(canvas.ink)

	cloud = np.empty(canvas.shape + (4,), np.float32)
	cloud[..., :3] = _srgb(colour) * alpha[..., None]
	cloud[..., 3] = alpha

	# a faint soft shade behind, so that white cloud still stands off a pale ground
	blur = nd.gaussian_filter(alpha, 0.03 * px)
	drop = nd.shift(blur, (0.018 * px, 0), order=1)
	under = np.zeros_like(cloud)
	under[..., 3] = drop * (0.22 + 0.2 * (1 - big_text))
	under[..., :3] = np.array((0.04, 0.08, 0.17), np.float32) * under[..., 3:]
	# and nothing at all at the very edge of the picture
	margin = max(int(0.03 * px), 2)
	fade_y = np.clip(np.minimum(np.arange(height), height - 1 - np.arange(height)) / margin, 0, 1).astype(np.float32)
	fade_x = np.clip(np.minimum(np.arange(width), width - 1 - np.arange(width)) / margin, 0, 1).astype(np.float32)
	return (over(cloud, under) * (fade_y[:, None] * fade_x[None])[..., None]).astype(np.float32)


def render_gpu(canvas, puff=0.7, detail=0.6, wisps=0.5, softness=0.5, shade=0.55, storm=0.0) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`cloudgpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import cloudgpu
	return cloudgpu.render_gpu(canvas, puff=puff, detail=detail, wisps=wisps, softness=softness, shade=shade, storm=storm)
