"""Rain on a pane of glass: drops land, grow and merge, then run down, swallowing what they touch and leaving beads.

Qt-free (numpy), so the GPU version can drive the same simulation later. Technique after MetalForge's Rain Glass demo
(metalforge.xyz/rainglass; no licence given, so technique only, no code): each drop is a small lens that shows what
is behind it upside down. Sizes are in pixels of the pane; a pane is simulated once per card and stepped on a timer.

`intensity` runs 0 (dry) to 1 (a downpour); `fromRate` turns a rain rate in mm/h into it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

#: Drops on one pane at most; past it new drops replace the smallest.
MAX_DROPS = 110

#: Rain under this rate (mm/h) is not rain here: the pane stays dry (a drizzle in a forecast hour is not worth the CPU).
MIN_RATE = 0.5


def fromRate(mmPerHour: float) -> float:
	"""0 for none, about 0.35 for light rain (1 mm/h), 1 from a heavy shower (8 mm/h) up."""
	if not mmPerHour or mmPerHour < MIN_RATE:
		return 0.0
	return float(min(1.0, 0.25 + 0.75 * math.log1p(mmPerHour) / math.log1p(8.0)))


@dataclass
class Pane:
	width: float
	height: float
	seed: int = 0
	#: x, y (centre), r (radius), v (downward speed, px/s; 0 for a drop that holds on)
	drops: np.ndarray = field(default_factory=lambda: np.zeros((0, 4), np.float32))

	def __post_init__(self):
		self.rng = np.random.default_rng(self.seed)
		self.scale = min(self.width, self.height) / 200.0  # sizes below are for a card 200 px on its short side
		self._carry = 0.0
		self.trails = []
		#: moves on whenever a resting drop lands, grows past a pixel, merges or leaves; a card redraws its resting picture then
		self.restVersion = 0
		self._restSig = None

	@property
	def slide(self) -> float:
		"""A drop this big lets go and runs."""
		return 4.2 * self.scale

	def step(self, dt: float, intensity: float) -> None:
		"""Advance `dt` seconds of rain at `intensity`."""
		dt = float(min(dt, 0.25))
		d = self.drops
		# Land: a steady count per second over the pane, more of them and bigger in heavy rain.
		area = self.width * self.height / (300.0 * 200.0)
		self._carry += dt * area * (1 + 8 * intensity) * (intensity > 0)
		count = int(self._carry)
		self._carry -= count
		if count:
			# Mostly fine spray, a few fat drops: a power law, wider in heavy rain.
			r = (.7 + (1.6 + 3.0 * intensity) * self.rng.power(.35, count) ** 1.0 * self.rng.uniform(.3, 1.0, count)) * self.scale
			new = np.stack([self.rng.uniform(0, self.width, count), self.rng.uniform(0, self.height, count), r, np.zeros(count)], 1).astype(np.float32)
			d = np.concatenate([d, new]) if len(d) else new
		if not len(d):
			self.drops = d
			return
		# Run: a drop over the size lets go and speeds up with its size; it shrinks as it leaves a wet trail.
		big = d[:, 2] >= self.slide
		d[big, 3] = np.minimum(40 * self.scale + (d[big, 2] - self.slide) * 30, 220 * self.scale)
		d[~big, 3] *= 0.6
		# A wet pane in rain: resting drops gather a little more water and so, now and then, one lets go.
		d[~big, 2] += dt * .2 * intensity * self.scale * self.rng.uniform(0, 1, int((~big).sum()))
		moving = d[:, 3] > 1
		jitter = self.rng.normal(0, .35 * self.scale, int(moving.sum()))
		d[moving, 0] += jitter * dt * 30
		self.trails = [(tx, ty0, ty1, tw, age + dt) for tx, ty0, ty1, tw, age in self.trails if age + dt < 3.0]
		for i in np.flatnonzero(moving):
			self.trails.append((float(d[i, 0]), float(d[i, 1] - d[i, 2]), float(d[i, 1] + d[i, 3] * dt), float(d[i, 2] * .8), 0.0))
		d[moving, 1] += d[moving, 3] * dt
		d[moving, 2] *= (1 - .02 * dt)
		beads = []
		for i in np.flatnonzero(moving):
			if self.rng.random() < dt * 3:  # a bead left behind on the trail
				beads.append((d[i, 0] + self.rng.normal(0, .4), d[i, 1] - d[i, 2] * 1.4, max(.5, d[i, 2] * self.rng.uniform(.18, .32)), 0))
		if beads:
			d = np.concatenate([d, np.asarray(beads, np.float32)])
		# Slowly evaporate the smallest so a dry pane clears.
		if intensity <= 0:
			d[:, 2] -= dt * .15 * self.scale
		d = d[(d[:, 2] > .35) & (d[:, 1] - d[:, 2] < self.height)]
		d = self._merge(d)
		if len(d) > MAX_DROPS:
			d = d[np.argsort(-d[:, 2])[:MAX_DROPS]]
		self.drops = d
		rest = d[d[:, 3] <= 1]
		sig = (len(rest), int(np.sum(rest[:, 2]) * 2))
		if sig != self._restSig:
			self._restSig = sig
			self.restVersion += 1

	def _merge(self, d: np.ndarray) -> np.ndarray:
		"""Two drops that touch become one with both volumes, at the bigger one's place; a runner swallows what it hits."""
		if len(d) < 2:
			return d
		order = np.argsort(-d[:, 2])
		d = d[order]
		alive = np.ones(len(d), bool)
		x, y, r = d[:, 0], d[:, 1], d[:, 2]
		for i in range(len(d)):
			if not alive[i]:
				continue
			dx = x[i + 1:] - x[i]
			dy = y[i + 1:] - y[i]
			touch = alive[i + 1:] & (dx * dx + dy * dy < (r[i] + r[i + 1:]) ** 2 * .7)
			if touch.any():
				hit = np.flatnonzero(touch) + i + 1
				d[i, 2] = float(np.cbrt(r[i] ** 3 + np.sum(r[hit] ** 3)))
				alive[hit] = False
		return d[alive]

	def warm(self, seconds: float, intensity: float, dt: float = 0.1) -> None:
		"""Run the rain for a while at once, so a pane that starts wet is not empty for a minute."""
		for _ in range(int(seconds / dt)):
			self.step(dt, intensity)


def paint(pane: Pane, behind: np.ndarray, scale: float = 1.0, part: str = 'all') -> np.ndarray:
	"""The drops as an H x W x 4 premultiplied RGBA uint8 picture over a card, `behind` being what is behind the card
	(H x W x 3 floats, sharp; the pane's pixels times `scale`). A drop is a lens: it shows a patch of what is behind it,
	about four times its size, upside down and squeezed into the drop, darker at its lower edge and with a small
	highlight near the top (the light comes from above).

	`part` is `rest` (drops holding on), `moving` (runners and their trails) or `all`. Resting drops change only when
	one lands or merges, so a card keeps that picture and redraws only the few runners on each tick."""
	h, w = behind.shape[:2]
	out = np.zeros((h, w, 4), np.float32)
	# Trails: where a drop ran, the pane is wiped clear for a few seconds, a sharp strip of what is behind.
	for tx, ty0, ty1, tw, age in (getattr(pane, 'trails', ()) if part != 'rest' else ()):
		x0, x1 = int(max(0, (tx - tw) * scale)), int(min(w, (tx + tw) * scale + 1))
		y0, y1 = int(max(0, ty0 * scale)), int(min(h, ty1 * scale + 1))
		if x1 <= x0 or y1 <= y0:
			continue
		xx = (np.arange(x0, x1, dtype=np.float32) - tx * scale) / max(.5, tw * scale)
		a = (np.clip(1 - xx * xx, 0, 1) ** .5 * .2 * max(0.0, 1 - age / 3.0))[None, :, None]
		patch = out[y0:y1, x0:x1]
		patch[..., :3] = patch[..., :3] * (1 - a) + behind[y0:y1, x0:x1] * a
		patch[..., 3:] = patch[..., 3:] * (1 - a) + a
	drops = pane.drops if part == 'all' else pane.drops[(pane.drops[:, 3] > 1) == (part == 'moving')]
	for x, y, r, _ in drops:
		x, y, r = x * scale, y * scale, max(.6, r * scale)
		x0, x1 = int(max(0, x - r - 1)), int(min(w, x + r + 2))
		y0, y1 = int(max(0, y - r * 1.1 - 1)), int(min(h, y + r * 1.1 + 2))
		if x1 <= x0 or y1 <= y0:
			continue
		yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
		u = (xx - x) / r
		v = (yy - y) / (r * 1.1)  # a little taller than wide, as a drop on a wall sags
		d = u * u + v * v
		inside = np.clip((1.0 - d) * r * .9, 0, 1)  # anti-aliased edge, about a pixel wide
		if not inside.any():
			continue
		# The lens: flip both ways about the centre and reach out four radii.
		sx = np.clip(x - u * r * 4.0, 0, w - 1).astype(np.int32)
		sy = np.clip(y - v * r * 4.0, 0, h - 1).astype(np.int32)
		col = behind[sy, sx]
		edge = np.clip(d, 0, 1) ** 4
		col = col * (1 - .5 * edge[..., None] * np.clip(v + .5, 0, 1)[..., None])  # a thin dark rim, mostly below
		col = col + .03  # a drop is a touch brighter than the frosted pane around it
		spec = np.exp(-((u + .3) ** 2 + (v + .45) ** 2) / .012) * .55 * min(1.0, r / 3)  # a small highlight, only on drops big enough to hold one
		col = np.clip(col + spec[..., None], 0, 1)
		a = inside[..., None]
		patch = out[y0:y1, x0:x1]
		patch[..., :3] = patch[..., :3] * (1 - a) + col * a
		patch[..., 3:] = patch[..., 3:] * (1 - a) + a
	return (np.clip(out, 0, 1) * 255).astype(np.uint8)
