"""Grows the window frost that `shaders/ice.frag` draws, once, into three committed pictures: textures/ice_edge.png and
textures/ice_corner.png (the feathery plumes that grow in from the card's edges and corners) and textures/ice_grain.png (a
tileable sheet of fine crystal grain, mottling and bright facets that gives the matte cover its dense texture and sparkle). Run
as a plain script after changing anything here; the same seed gives the same ice.

  python src/LevityDash/devtools/glass_quick/make_frost.py [--seed 11] [--out DIR]

Window frost is a film of overlapping plumes, not a drawing of twigs. A plume is a curling spine with barbs swept forward from it,
packed so close that they fill the plume and show as fine uneven streaks; side plumes leave the spine and are built the same way.
Every plume claims the glass it reaches first, so where two meet there is a boundary and nothing is drawn twice. The edge strip is
read by distance from a card edge and position along it (mirrored when an edge is longer than the strip), the corner sheet by the
distance from the two sides of a corner; so nothing is ever stretched.

Channels of the edge/corner pictures (no alpha: Qt would premultiply it): R when the ice gets here (0 first .. 1 last), G how
thick it is, B which way the crystal faces (for glints). R and B outside the ice hold the nearest ice's value, so smooth sampling
never mixes in nothing.

The grain sheet tiles in both directions (`mode='wrap'`): R is the fine granular crystal, G coarser mottling, B the bright crystal
facets that catch the light.
"""
import argparse
import math
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
EDGE_W, EDGE_H = 2048, 512   # texels: along the edge, in from it
CORNER = 1024
GRAIN = 512                  # texels square, tileable
STEP = 2.0                   # texels between two points of a spine
FULL = 470.0                 # the length a spine that starts at once has grown when the growth is over


def ramp(rng, n: int, wide: float) -> np.ndarray:
	"""`n` values of smooth noise, 0..1, uneven over about `wide` values."""
	a = ndimage.gaussian_filter1d(rng.random(n + 64), wide)[32:-32]
	return np.clip((a - a.mean()) / (a.std() + 1e-9) * 0.27 + 0.5, 0, 1)


class Sheet:
	def __init__(self, w: int, h: int, seed: int):
		self.w, self.h = w, h
		self.rng = np.random.default_rng(seed)
		self.thick = np.zeros((h, w), np.float32)
		self.arrive = np.full((h, w), 9.0, np.float32)
		self.face = np.zeros((h, w), np.float32)

	def plume(self, x, y, heading, length, width, start, curl=None, level=0):
		"""`width` is how far the longest barbs reach to a side."""
		rng = self.rng
		if curl is None:
			curl = rng.choice([-1, 1]) * rng.uniform(0.0010, 0.0052)
		n = max(6, int(length / STEP))
		f = np.arange(n) / n
		wander = ndimage.gaussian_filter1d(rng.normal(0, 1, n), min(9, n / 4)) * 0.012
		a = heading + np.cumsum((curl * (0.35 + 1.9 * f * f) + wander) * STEP)
		px, py = x + np.cumsum(np.cos(a)) * STEP, y + np.cumsum(np.sin(a)) * STEP
		lo_x, hi_x = int(max(0, px.min() - width)), int(min(self.w, px.max() + width + 2))
		lo_y, hi_y = int(max(0, py.min() - width)), int(min(self.h, py.max() + width + 2))
		if hi_x - lo_x < 2 or hi_y - lo_y < 2:
			return
		gy, gx = np.mgrid[lo_y:hi_y, lo_x:hi_x].astype(np.float32) + 0.5
		d, i = cKDTree(np.stack([px, py], -1)).query(np.stack([gx.ravel(), gy.ravel()], -1), distance_upper_bound=width + 1)
		d, i = d.reshape(gx.shape), i.reshape(gx.shape)
		near = i < n
		i = np.where(near, i, 0)
		ex, ey, ca, sa = gx - px[i], gy - py[i], np.cos(a[i]), np.sin(a[i])
		s = i * STEP + ex * ca + ey * sa
		across = ex * -sa + ey * ca
		t, side = np.abs(across), (across > 0).astype(int)
		# the barb through this texel left the spine at s0 and sweeps forward, more so toward its end
		cot = rng.uniform(0.95, 1.35)
		s0 = s - cot * t * (1.0 + 0.45 * t / width)
		k = np.clip(s0, 0, length - 1e-3)
		m = int(length) + 2
		uneven = np.stack([ramp(rng, m, 2.2) * 0.6 + ramp(rng, m, 7.0) * 0.4 for _ in (0, 1)])   # how long each barb got
		streak = np.stack([ramp(rng, m * 2, 1.5) * 0.5 + ramp(rng, m * 2, 4.0) * 0.5 for _ in (0, 1)])
		frac = k / length
		shape = np.minimum(1.0, 0.25 + frac * 4.5) * (1.0 - frac) ** 0.75
		full = np.array([1.0, rng.uniform(0.55, 0.9)])
		if curl > 0:
			full = full[::-1]            # fuller on the outside of its curl
		reach = width * shape * full[side] * (0.35 + 0.85 * uneven[side, k.astype(int)])
		inside = near & (s0 > -1.5) & (s < length) & (t < reach + 0.8)
		when = start + (np.maximum(s0, 0) + 2.1 * t) / FULL
		out = t / np.maximum(reach, 1e-3)
		line = streak[side, (k * 2).astype(int)]
		line = np.clip((line - 0.28) * 1.7, 0, 1)
		fade = np.clip(1.0 - out, 0, 1) ** 0.6
		thin = 1.0 - 0.55 * frac
		thick = fade * thin * (0.26 + 0.70 * line * line)
		spine = np.exp(-(t / (0.7 + length / 420.0 * (1 - frac))) ** 2) * (1 - frac) ** 0.5
		thick = np.maximum(thick, spine * (0.34 + 0.38 * min(1.0, length / 300.0)))
		sl = (slice(lo_y, hi_y), slice(lo_x, hi_x))
		first = inside & (when < self.arrive[sl])
		self.arrive[sl][first] = when[first]
		self.thick[sl][first] = thick[first]
		self.face[sl][first] = (rng.random() + 0.22 * line[first] + 0.5 * side[first]) % 1.0
		if level < 2 and length > 60:
			at = rng.uniform(0.10, 0.2) * length
			hand = rng.choice([1, -1])
			while at < 0.85 * length:
				j = int(at / STEP)
				rest = 1.0 - at / length
				self.plume(px[j], py[j], a[j] + hand * math.radians(rng.uniform(30, 52)), length * rng.uniform(0.28, 0.62) * rest ** 0.7,
				           width * rng.uniform(0.35, 0.62) * rest ** 0.4, start + at / FULL, curl=-hand * rng.uniform(0.0, 0.008), level=level + 1)
				at += length * rng.uniform(0.07, 0.19)
				hand = -hand if rng.random() < 0.75 else hand

	def finish(self, rim: np.ndarray) -> np.ndarray:
		"""`rim` is each texel's distance from the border: the thick granular rime sits there."""
		rng = self.rng
		iced = self.arrive < 5
		# the film between the streaks
		film = ndimage.gaussian_filter(self.thick, 5.0) * ndimage.gaussian_filter(iced.astype(np.float32), 1.5)
		thick = np.clip(self.thick + 0.45 * film, 0, 1)
		# rime: fine grain along the border, gone a few dozen texels in, thinner in some stretches than in others
		grain = ndimage.gaussian_filter(rng.random((self.h, self.w)).astype(np.float32), 1.1)
		grain = np.clip((grain - grain.mean()) / grain.std() * 0.33 + 0.5, 0, 1)
		patch = ndimage.gaussian_filter(rng.random((self.h, self.w)).astype(np.float32), 24, mode='reflect')
		patch = np.clip((patch - patch.mean()) / patch.std() * 0.5 + 0.55, 0, 1)
		rime = np.exp(-rim / (7.0 + 34.0 * patch)) * (0.30 + 0.70 * grain ** 1.5) * (0.35 + 0.65 * patch)
		rime = np.clip(rime - 0.07, 0, 1) / 0.93
		rime_at = np.clip(0.02 + rim / 150.0 + (1.0 - patch) * 0.22, 0, 1)
		arrive = np.where((rime > 0.0) & (rime_at < self.arrive), rime_at, self.arrive).astype(np.float32)
		known = iced | (rime > 0.0)
		thick = np.maximum(thick * (0.82 + 0.36 * (grain - 0.5)), rime.astype(np.float32))
		near = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
		arrive, face = np.clip(arrive[tuple(near)], 0, 1), self.face[tuple(near)]
		out = np.stack([arrive, thick, np.where(iced, face, grain)], -1)
		out[..., 0] = np.round(out[..., 0] * 127) / 127          # steps too fine to see, a much smaller file
		out[..., 1] = np.where(thick < 0.012, 0, out[..., 1])
		out[..., 1] = np.round(out[..., 1] * 63) / 63
		out[..., 2] = np.round(out[..., 2] * 7) / 7
		return (np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8)


def edge(seed: int) -> np.ndarray:
	s = Sheet(EDGE_W, EDGE_H, seed)
	rng = s.rng
	down = math.pi / 2
	x = rng.uniform(0, 80)
	while x < EDGE_W:   # the big plumes, leaning every which way
		length = rng.uniform(190, 440)
		s.plume(x, -2.0, down + rng.uniform(-0.95, 0.95), length, length * rng.uniform(0.26, 0.40), rng.uniform(0.0, 0.30))
		x += rng.uniform(90, 230)
	x = rng.uniform(0, 40)
	while x < EDGE_W:
		length = rng.uniform(60, 170)
		s.plume(x, -2.0, down + rng.uniform(-1.2, 1.2), length, length * rng.uniform(0.22, 0.4), rng.uniform(0.05, 0.4))
		x += rng.uniform(35, 90)
	rim = np.broadcast_to(np.arange(EDGE_H, dtype=np.float32)[:, None], (EDGE_H, EDGE_W))
	return s.finish(rim)


def corner(seed: int) -> np.ndarray:
	s = Sheet(CORNER, CORNER, seed)
	rng = s.rng
	for i, a in enumerate((0.12, 0.42, 0.68, 1.02, 1.40)):   # a fan out of the corner itself
		length = rng.uniform(400, 600) if i % 2 else rng.uniform(250, 400)
		s.plume(0.0, 0.0, a + rng.uniform(-0.08, 0.08), length, length * rng.uniform(0.22, 0.32), rng.uniform(0.0, 0.10), curl=(1 if i % 2 else -1) * rng.uniform(0.0022, 0.0050))
	y, x = np.mgrid[0:CORNER, 0:CORNER].astype(np.float32)
	out = s.finish(np.full(x.shape, 1e4, np.float32))   # no rime: it would draw a line where the sheet starts, inside the corner
	away = np.maximum(x, y)   # fade out before the sheet ends: the edge strips carry on from there
	out[..., 1] = (out[..., 1] * np.clip((900 - away) / 220, 0, 1)).astype(np.uint8)
	return out


def grain(seed: int) -> np.ndarray:
	"""A tileable sheet of frost detail: fine granular crystal, coarser mottling and sharp bright facets."""
	rng = np.random.default_rng(seed)

	def noise(sigma):
		a = ndimage.gaussian_filter(rng.random((GRAIN, GRAIN)).astype(np.float32), sigma, mode='wrap')
		a -= a.mean()
		return a / (a.std() + 1e-9)

	fine = np.clip(0.5 + 0.32 * (0.6 * noise(0.65) + 0.4 * noise(1.7)), 0, 1)
	mid = np.clip(0.5 + 0.30 * (0.55 * noise(5.5) + 0.45 * noise(16.0)), 0, 1)
	facet = np.clip((0.5 + 0.27 * noise(1.0) + 0.18 * noise(2.7) - 0.54) * 4.0, 0, 1) ** 1.6
	out = np.stack([fine, mid, facet], -1)
	return (np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8)


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--seed', type=int, default=11)
	p.add_argument('--out', default=str(HERE / 'textures'))
	args = p.parse_args()
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	for name, make, seed in (('ice_edge', edge, args.seed), ('ice_corner', corner, args.seed + 1), ('ice_grain', grain, args.seed + 2)):
		path = out / f'{name}.png'
		Image.fromarray(make(seed), 'RGB').save(path, optimize=True)
		print(path, path.stat().st_size // 1024, 'KB')
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
