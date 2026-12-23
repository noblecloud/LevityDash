"""Grows the window frost that `shaders/ice.frag` draws, once, into two committed pictures (textures/ice_edge.png and
textures/ice_corner.png). Run as a plain script after changing anything here; the same seed gives the same ice.

  python src/LevityDash/devtools/glass_quick/make_frost.py [--seed 11] [--out DIR]

Each frond is a stem that starts at the border and curls as it goes, with side branches at about 60 degrees that shorten toward
the tip and needles on the longer ones. All tips grow in step, and a tip stops when it runs into another branch, which is what
leaves the clear patches between. The edge strip is read by distance from a card edge and position along it (mirrored when an edge
is longer than the strip), the corner sheet by the distance from the two sides of a corner; so nothing is ever stretched.

Channels (no alpha: Qt would premultiply it): R when the ice gets here (0 first .. 1 last), G how thick it is, B which way the
crystal faces (for glints). R and B outside the ice hold the nearest ice's value, so smooth sampling never mixes in nothing.
"""
import argparse
import heapq
import math
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

HERE = Path(__file__).resolve().parent
EDGE_W, EDGE_H = 2048, 512   # texels: along the edge, in from it
CORNER = 1024
STEP = 1.6                   # texels a tip moves at a time
FULL = 470.0                 # the length a frond that starts at once has grown when the growth is over


class Sheet:
	def __init__(self, w: int, h: int, seed: int):
		self.w, self.h = w, h
		self.rng = np.random.default_rng(seed)
		self.thick = np.zeros((h, w), np.float32)
		self.arrive = np.ones((h, w), np.float32)
		self.face = np.zeros((h, w), np.float32)
		self.owner = np.zeros((h // 3 + 2, w // 3 + 2), np.int32)   # which branch holds each 3x3 cell
		self.tips: list = []
		self.count = 0

	def tip(self, x, y, heading, length, radius, value, curl, start, level, root, big):
		self.count += 1
		heapq.heappush(self.tips, (start, self.count, dict(x=x, y=y, a=heading, L=length, s=0.0, r=radius, v=value, curl=curl, level=level,
		                                                   id=self.count, big=big, root=root or self.count, side=1 if self.rng.random() < .5 else -1,
		                                                   next=self.rng.uniform(6, 16), wander=0.0, face=float(self.rng.random()))))

	def stamp(self, x0, y0, x1, y1, r, value, when, face):
		lo_x, hi_x = int(min(x0, x1) - r - 1), int(max(x0, x1) + r + 2)
		lo_y, hi_y = int(min(y0, y1) - r - 1), int(max(y0, y1) + r + 2)
		lo_x, lo_y, hi_x, hi_y = max(lo_x, 0), max(lo_y, 0), min(hi_x, self.w), min(hi_y, self.h)
		if hi_x <= lo_x or hi_y <= lo_y:
			return
		dx, dy = x1 - x0, y1 - y0
		px = np.arange(lo_x, hi_x, dtype=np.float32)[None, :] + 0.5 - x0
		py = np.arange(lo_y, hi_y, dtype=np.float32)[:, None] + 0.5 - y0
		t = np.clip((px * dx + py * dy) / (dx * dx + dy * dy + 1e-6), 0, 1)
		cover = np.clip(r + 0.6 - np.sqrt((px - t * dx) ** 2 + (py - t * dy) ** 2), 0, 1) * value
		sl = (slice(lo_y, hi_y), slice(lo_x, hi_x))
		more = cover > self.thick[sl]
		self.thick[sl][more] = cover[more]
		self.face[sl][more] = face
		on = cover > 0.05
		self.arrive[sl][on] = np.minimum(self.arrive[sl][on], when)

	def blocked(self, b, x, y) -> bool:
		if b['s'] < (26 if b['level'] == 0 else 8):   # it has to get away from the crowd it starts in
			return False
		who = self.owner[int(y // 3), int(x // 3)]
		return who != 0 and who != b['root']   # its own branches never stop it: they all run side by side

	def grow(self):
		rng = self.rng
		while self.tips:
			when, _, b = heapq.heappop(self.tips)
			if when > 1.0 or b['s'] >= b['L']:
				continue
			f = b['s'] / b['L']
			b['wander'] = 0.86 * b['wander'] + rng.normal(0, 0.0035)
			b['a'] += (b['curl'] * (0.35 + 1.9 * f * f) + b['wander']) * STEP
			x, y = b['x'] + math.cos(b['a']) * STEP, b['y'] + math.sin(b['a']) * STEP
			if not (0 <= x < self.w and 0 <= y < self.h) or self.blocked(b, x, y):
				continue
			taper = (1.0 - f) ** 0.7
			self.stamp(b['x'], b['y'], x, y, 0.15 + b['r'] * taper, b['v'] * (0.45 + 0.55 * taper), when, b['face'])
			if b['level'] < 2 and b['big'] and b['s'] > 18:   # needles and fur stop nobody
				self.owner[int(y // 3), int(x // 3)] = b['root']
			b['x'], b['y'], b['s'] = x, y, b['s'] + STEP
			after = when + STEP / FULL
			if b['level'] < 2 and b['s'] >= b['next'] and b['L'] - b['s'] > 10:
				self.branch(b, after)
			heapq.heappush(self.tips, (after, b['id'], b))

	def branch(self, b, when):
		rng = self.rng
		stem = b['level'] == 0
		rest = 1.0 - b['s'] / b['L']
		b['next'] = b['s'] + (rng.uniform(7.5, 11.0) if stem else rng.uniform(9.0, 13.0))
		for side in ((1, -1) if stem else (b['side'],)):
			if stem:
				length = 0.40 * b['L'] * rest ** 0.8 * min(1.0, 0.35 + b['s'] / (0.22 * b['L'])) * rng.uniform(0.55, 1.1)
				length *= 1.0 if side == b['side'] else 0.6   # a feather is fuller on the outside of its curl
			else:
				if b['L'] < 34:
					return
				length = 0.30 * b['L'] * rest ** 0.6 * rng.uniform(0.6, 1.0)
			if length < 5:
				continue
			angle = b['a'] + side * math.radians(rng.uniform(47, 64))
			curl = -side * rng.uniform(0.002, 0.013) + b['curl'] * 0.6   # they bend on toward the tip
			self.tip(b['x'], b['y'], angle, length, b['r'] * (0.50 if stem else 0.66), b['v'] * (0.80 if stem else 0.72), curl, when,
			         b['level'] + 1, b['root'], b['big'])

	def frond(self, x, y, heading, length, start, curl=None):
		rng = self.rng
		if curl is None:
			curl = rng.choice([-1, 1]) * rng.uniform(0.0012, 0.0048)
		self.tip(x, y, heading, length, 0.9 + length / 170.0, min(1.0, 0.68 + length / 800.0), curl, start, 0, 0, length > 60)

	def finish(self, rim: np.ndarray) -> np.ndarray:
		"""`rim` is each texel's distance from the border: the thick granular rime sits there."""
		rng = self.rng
		# a thin clear membrane fills in between close branches
		body = ndimage.gaussian_filter(self.thick, 4.0)
		wide = ndimage.gaussian_filter(self.thick, 11.0)
		thick = np.clip(self.thick + 0.55 * body + 0.45 * wide, 0, 1)
		# rime: fine grain along the border, gone a few dozen texels in, thinner in some stretches than in others
		grain = ndimage.gaussian_filter(rng.random((self.h, self.w)).astype(np.float32), 1.1)
		grain = np.clip((grain - grain.mean()) / grain.std() * 0.33 + 0.5, 0, 1)
		patch = ndimage.gaussian_filter(rng.random((self.h, self.w)).astype(np.float32), 24, mode='reflect')
		patch = np.clip((patch - patch.mean()) / patch.std() * 0.5 + 0.55, 0, 1)
		rime = np.exp(-rim / (7.0 + 34.0 * patch)) * (0.30 + 0.70 * grain ** 1.5) * (0.35 + 0.65 * patch)
		rime_at = np.clip(0.02 + rim / 150.0 + (1.0 - patch) * 0.22, 0, 1)
		arrive = np.where((rime > 0.06) & (rime_at < self.arrive), rime_at, self.arrive).astype(np.float32)
		known = (self.thick > 0.05) | (rime > 0.06)   # the membrane round a branch takes that branch's arrival
		thick = np.maximum(thick, rime.astype(np.float32))
		near = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
		arrive, face = arrive[tuple(near)], self.face[tuple(near)]
		face = np.where(self.thick > 0.05, face, grain)
		out = np.stack([arrive, thick, face], -1)
		out[..., 0] = np.round(out[..., 0] * 127) / 127          # steps too fine to see, a much smaller file
		out[..., 1] = np.where(thick < 0.012, 0, out[..., 1])
		out[..., 1] = np.round(out[..., 1] * 63) / 63
		out[..., 2] = np.round(out[..., 2] * 15) / 15
		return (out * 255 + 0.5).astype(np.uint8)


def edge(seed: int) -> np.ndarray:
	s = Sheet(EDGE_W, EDGE_H, seed)
	rng = s.rng
	down = math.pi / 2
	x = rng.uniform(0, 80)
	while x < EDGE_W:   # the big feathers, leaning every which way
		s.frond(x, 0.5, down + rng.uniform(-1.0, 1.0), rng.uniform(190, 430), rng.uniform(0.0, 0.34))
		x += rng.uniform(100, 230)
	x = rng.uniform(0, 40)
	while x < EDGE_W:
		s.frond(x, 0.5, down + rng.uniform(-1.25, 1.25), rng.uniform(70, 170), rng.uniform(0.04, 0.5))
		x += rng.uniform(45, 110)
	x = 0.0
	while x < EDGE_W:   # fur at the rim
		s.frond(x, 0.5, down + rng.uniform(-1.3, 1.3), rng.uniform(16, 52), rng.uniform(0.0, 0.55), curl=rng.normal(0, 0.012))
		x += rng.uniform(9, 26)
	s.grow()
	rim = np.broadcast_to(np.arange(EDGE_H, dtype=np.float32)[:, None], (EDGE_H, EDGE_W))
	return s.finish(rim)


def corner(seed: int) -> np.ndarray:
	s = Sheet(CORNER, CORNER, seed)
	rng = s.rng
	for i, a in enumerate((0.20, 0.55, 0.83, 1.12, 1.40)):   # a fan out of the corner itself
		heading = a + rng.uniform(-0.09, 0.09)
		from_ = rng.uniform(4.0, 40.0)   # not all from one point, which would pile up into a white wedge
		s.frond(1.0 + from_ * math.cos(heading), 1.0 + from_ * math.sin(heading), heading, rng.uniform(330, 520) if i % 2 == 0 else rng.uniform(220, 340), rng.uniform(0.0, 0.14),
		        curl=(1 if heading < math.pi / 4 else -1) * rng.uniform(0.0004, 0.0038) * rng.choice([1, 1, -1]))
	for along_x in (True, False):   # a few shorter ones beside the fan; the edge strips have the rest
		at = rng.uniform(60, 120)
		while at < 440:
			heading = (math.pi / 2 if along_x else 0.0) + rng.uniform(-0.8, 0.8)
			s.frond(at if along_x else 0.5, 0.5 if along_x else at, heading, rng.uniform(60, 220) * (1.0 - at / 900), rng.uniform(0.06, 0.45))
			at += rng.uniform(80, 170)
	s.grow()
	y, x = np.mgrid[0:CORNER, 0:CORNER].astype(np.float32)
	out = s.finish(np.full(x.shape, 1e4, np.float32))   # no rime: it would draw a line where the sheet starts, inside the corner
	# fade out before the sheet ends: the edge strips carry on from there
	away = np.maximum(x, y)
	out[..., 1] = (out[..., 1] * np.clip((820 - away) / 220, 0, 1)).astype(np.uint8)
	return out


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--seed', type=int, default=11)
	p.add_argument('--out', default=str(HERE / 'textures'))
	args = p.parse_args()
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	for name, make, seed in (('ice_edge', edge, args.seed), ('ice_corner', corner, args.seed + 1)):
		path = out / f'{name}.png'
		Image.fromarray(make(seed), 'RGB').save(path, optimize=True)
		print(path, path.stat().st_size // 1024, 'KB')
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
