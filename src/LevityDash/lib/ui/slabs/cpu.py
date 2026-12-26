"""The slab wall in numpy, for machines with no GPU: the same picture as `gpu.py`, step for step. Qt-free.

The picture is drawn in horizontal bands on a few threads. In a band each slab's distance, shadow and side wall are
worked out only near that slab, and the glass of the faces only on the pixels a face covers, so memory stays at a few
full-size float32 layers and the time goes with what is on screen.

    render(ground, light, [Slab(48, 28, 260, 458, 34)], Look())   # H x W x 4 uint8, opaque

Settings are all in `Slab` and `Look` (see the package). At most 32 slabs.
"""
from __future__ import annotations

import math
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Sequence

import numpy as np
from scipy.ndimage import correlate1d

from .gpu import BLURS, MAXSLABS, blurPlan, eye, glassBody

__all__ = ['render']

_BAND = 64
F = np.float32
_Y = np.array([0.2126, 0.7152, 0.0722], F)


def _lin(c):
	return np.where(c >= F(0.04045), np.maximum((c + F(0.055)) / F(1.055), 0) ** F(2.4), c / F(12.92))


def _enc(c):
	c = np.maximum(c, 0)
	return np.where(c >= F(0.0031308), F(1.055) * c ** F(1 / 2.4) - F(0.055), F(12.92) * c)


_LINEAR = _lin(np.arange(256, dtype=F) / F(255))


def _mix(a, b, t):
	return a + (b - a) * t


def _smooth(a, b, x):
	t = np.clip((x - a) / (b - a), 0, 1)
	return t * t * (3 - 2 * t)


def _col(a):
	"""A per-pixel number, ready to multiply three channels."""
	return a[:, None]


def _sample(tex: np.ndarray, x, y) -> np.ndarray:
	"""Bilinear, clamped to the edge; texel i's centre is at i + 0.5. Returns N x channels float32."""
	h, w, c = tex.shape
	x = np.clip(x - F(0.5), 0, w - 1).astype(F, copy=False)
	y = np.clip(y - F(0.5), 0, h - 1).astype(F, copy=False)
	x0, y0 = x.astype(np.int32), y.astype(np.int32)
	fx, fy = _col(x - x0.astype(F)), _col(y - y0.astype(F))
	right = (x0 < w - 1).astype(np.int32)
	under = np.where(y0 < h - 1, w, 0).astype(np.int32)
	i = y0 * w + x0
	flat = tex.reshape(-1, c)
	a, b = flat.take(i, 0).astype(F, copy=False), flat.take(i + right, 0).astype(F, copy=False)
	d, e = flat.take(i + under, 0).astype(F, copy=False), flat.take(i + under + right, 0).astype(F, copy=False)
	top = a + (b - a) * fx
	return top + (d + (e - d) * fx - top) * fy


def _resize(tex: np.ndarray, width: int, height: int) -> np.ndarray:
	"""`tex` read at the pixel centres of a width x height picture, as a linear sampler would."""
	h, w = tex.shape[:2]
	if (w, h) == (width, height):
		return tex
	for axis, n, m in ((0, h, height), (1, w, width)):
		if n == m:
			continue
		at = np.clip((np.arange(m, dtype=F) + F(0.5)) * F(n / m) - F(0.5), 0, n - 1)
		low = at.astype(np.intp)
		t = (at - low).astype(F)
		t = t[:, None, None] if axis == 0 else t[None, :, None]
		a = tex.take(low, axis)
		b = tex.take(np.minimum(low + 1, n - 1), axis)
		b -= a
		b *= t
		a += b
		tex = a
	return tex


def _blurs(picture: np.ndarray, sigmas: Sequence[float]) -> list[np.ndarray]:
	"""The sRGB picture (H x W x 3 or 4 uint8) in linear light, blurred at each sigma (pixels), each at its own reduced size."""
	height, width = picture.shape[:2]
	mips = [_LINEAR.take(picture[..., :3])]
	out = []
	for sigma in sigmas:
		level, w, h, s = blurPlan(width, height, sigma)
		while len(mips) <= level and min(mips[-1].shape[:2]) > 1:
			last = mips[-1]
			mips.append(_resize(last, max(1, last.shape[1] // 2), max(1, last.shape[0] // 2)))
		x = np.arange(-24, 25, dtype=np.float64)
		kernel = np.exp(-x * x / (2 * s * s))
		kernel /= kernel.sum()
		blurred = _resize(mips[min(level, len(mips) - 1)], w, h)
		blurred = correlate1d(blurred, kernel, axis=1, mode='nearest')
		out.append(correlate1d(blurred, kernel, axis=0, mode='nearest'))
	return out


def _hash(ix, iy):
	x = (ix + 65536).astype(np.uint32)
	y = (iy + 65536).astype(np.uint32)
	for v in (x, y):
		v *= np.uint32(1664525)
		v += np.uint32(1013904223)
	for _ in range(2):
		x += y * np.uint32(1664525)
		y += x * np.uint32(1664525)
		x ^= x >> np.uint32(16)
		y ^= y >> np.uint32(16)
	x ^= y
	return x.astype(F) / F(4294967295.0)


def _noise(x, y):
	ix, iy = np.floor(x), np.floor(y)
	fx, fy = x - ix, y - iy
	fx = fx * fx * (3 - 2 * fx)
	fy = fy * fy * (3 - 2 * fy)
	ix, iy = ix.astype(np.int32), iy.astype(np.int32)
	a = _mix(_hash(ix, iy), _hash(ix + 1, iy), fx)
	return _mix(a, _mix(_hash(ix, iy + 1), _hash(ix + 1, iy + 1), fx), fy)


def _sd(box, x, y):
	"""Signed distance to the rounded rectangle(s) `box` = (centre x, centre y, half w, half h, radius)."""
	cx, cy, hw, hh, r = box
	qx = np.abs(x - cx) - hw + r
	qy = np.abs(y - cy) - hh + r
	mx, my = np.maximum(qx, 0), np.maximum(qy, 0)
	return np.sqrt(mx * mx + my * my) + np.minimum(np.maximum(qx, qy), 0) - r


class _Wall:
	def __init__(self, ground, light, slabs, look):
		self.height, self.width = ground.shape[:2]
		self.unit, self.day, self.depth = F(look.unit), F(look.day), F(look.depth)
		self.ground, self.light, self.look = ground, light, look
		self.gH = _blurs(ground, [BLURS[0] * look.unit])[0]
		self.e1, self.e2, self.e3 = _blurs(light, [s * look.unit for s in BLURS[1:]])
		self.boxes = np.array([(s.x + s.w / 2, s.y + s.h / 2, s.w / 2, s.h / 2, s.r) for s in slabs], F).reshape(-1, 5)
		self.rects = np.array([(s.x, s.y, s.w, s.h, s.smoke) for s in slabs], F).reshape(-1, 5)
		self.out = np.empty((self.height, self.width, 4), np.uint8)
		self.flat, self.lean, self.centre, self.focal, *vectors = eye(look)
		self.position, self.forward, self.right, self.down = (np.array(v, F) for v in vectors)
		self.screen = [self._onScreen(look, box) for box in self.boxes]

	def _onScreen(self, look, box):
		"""Picture pixels (x0, y0, x1, y1) outside of which this slab neither shows nor shades anything."""
		cx, cy, hw, hh, _ = (float(v) for v in box)
		unit, D = float(look.unit), float(look.depth) * float(look.unit)
		if self.flat:
			slide = math.hypot(*self.lean)
		else:
			corners = [self._ray(x, y) for x in (0, self.width) for y in (0, self.height)]
			slide = max(float(np.hypot(vx, vy)) for vx, vy in corners)
		reach = slide * (1.3 * D + 46 * unit) + 64 * unit + 3
		x0, x1, y0, y1 = cx - hw - reach, cx + hw + reach, cy - hh - reach, cy + hh + reach
		if not self.flat:
			m = look.camera.matrix()
			points = []
			for x in (x0, x1):
				for y in (y0, y1):
					u, v, w = m @ (x / unit, y / unit, 1.0)
					points.append((u / w * unit, v / w * unit))
			x0, x1 = min(p[0] for p in points) - 2, max(p[0] for p in points) + 2
			y0, y1 = min(p[1] for p in points) - 2, max(p[1] for p in points) + 2
		return (max(0, int(x0)), max(0, int(y0)), min(self.width, int(x1) + 2), min(self.height, int(y1) + 2))

	def _ray(self, x, y):
		d = [self.right[k] * (x - F(self.centre[0])) + self.down[k] * (y - F(self.centre[1])) + self.forward[k] * F(self.focal) for k in range(3)]
		return d[0] / d[2], d[1] / d[2]

	def _tex(self, tex, x, y):
		return _sample(tex, x * F(tex.shape[1] / self.width), y * F(tex.shape[0] / self.height))

	def band(self, y0: int):
		y1 = min(self.height, y0 + _BAND)
		h, width = y1 - y0, self.width
		n = h * width
		uS, D = self.unit, self.depth * self.unit
		gx = np.tile(np.arange(width, dtype=F) + F(0.5), h)
		gy = np.repeat(np.arange(y0, y1, dtype=F) + F(0.5), width)
		if self.flat:
			px, py = gx, gy
			vx, vy = F(self.lean[0]), F(self.lean[1])
			aa = F(1)
		else:
			vx, vy = self._ray(gx, gy)
			C = self.position
			px, py = C[0] - vx * C[2], C[1] - vy * C[2]
			dz = self.right[2] * (gx - F(self.centre[0])) + self.down[2] * (gy - F(self.centre[1])) + self.forward[2] * F(self.focal)
			aa = F(0)
			for axis in (self.right, self.down):
				dx = -C[2] * (axis[0] - vx * axis[2]) / dz
				dy = -C[2] * (axis[1] - vy * axis[2]) / dz
				aa = aa + F(0.5) * np.sqrt(dx * dx + dy * dy)

		def at(v, i):
			return v if np.ndim(v) == 0 else v[i]

		near = []
		for i, (sx0, sy0, sx1, sy1) in enumerate(self.screen):
			top, bottom = max(sy0, y0), min(sy1, y1)
			if top >= bottom or sx0 >= sx1:
				continue
			near.append((i, (np.arange(top - y0, bottom - y0)[:, None] * width + np.arange(sx0, sx1)[None, :]).ravel()))

		fd = np.full(n, 1e6, F)
		face = np.zeros(n, np.int8)
		for i, index in near:
			box = self.boxes[i]
			qx = np.abs(px[index] - box[0]) - box[2]
			qy = np.abs(py[index] - box[1]) - box[3]
			index = index[np.maximum(qx, qy) <= at(aa, index)]
			d = _sd(box, px[index], py[index])
			closer = d < fd[index]
			fd[index[closer]] = d[closer]
			face[index[closer]] = i
		cov = np.clip(F(0.5) - fd / aa, 0, 1)

		col = np.zeros((n, 3), F)
		behind = np.flatnonzero(cov < 1)
		if behind.size:
			self._behind(col, behind, near, px, py, vx, vy, aa, at)
		on = np.flatnonzero(cov > 0)
		if on.size:
			body = self._face(face[on], fd[on], px[on], py[on], at(vx, on) * D, at(vy, on) * D)
			col[on] += (body - col[on]) * _col(cov[on])

		grain = (_hash((px + F(91)).astype(np.int32), (py + F(91)).astype(np.int32)) - F(0.5)) / F(200)
		rgb = np.clip(_enc(np.clip(col, 0, 1)) + _col(grain), 0, 1)
		out = self.out[y0:y1].reshape(n, 4)
		out[:, :3] = rgb * F(255) + F(0.5)
		out[:, 3] = 255

	def _behind(self, col, behind, near, px, py, vx, vy, aa, at):
		"""Ground, shadows and side walls, for the pixels not wholly on a face."""
		uS, D, day = self.unit, self.depth * self.unit, self.day
		n = col.shape[0]
		shade = np.zeros(n, F)
		wk = np.full(n, 2, F)
		wc = np.zeros(n, F)
		wall = np.full(n, -1, np.int8)
		open_ = np.zeros(n, bool)
		open_[behind] = True
		for i, index in near:
			box = self.boxes[i]
			index = index[open_[index]]
			x, y, wx, wy = px[index], py[index], at(vx, index), at(vy, index)
			oax, oay = wx * D * F(1.05), wy * D * F(1.05) - uS
			obx, oby = wx * D * F(1.3) - uS, wy * D * F(1.3) - 7 * uS
			ocx, ocy = wx * (D + 46 * uS) - 4 * uS, wy * (D + 46 * uS) - 18 * uS
			reach = np.maximum(np.maximum(np.hypot(oax, oay) + 3 * uS, np.hypot(obx, oby) + 12 * uS), np.hypot(ocx, ocy) + 44 * uS) + 1
			outside = np.maximum(np.abs(x - box[0]) - box[2], np.abs(y - box[1]) - box[3])
			close = np.flatnonzero(outside <= reach)
			if not close.size:
				continue
			index, x, y = index[close], x[close], y[close]
			oax, oay, obx, oby, ocx, ocy = (at(v, close) for v in (oax, oay, obx, oby, ocx, ocy))
			sh = ((1 - _smooth(-uS, 3 * uS, _sd(box, x + oax, y + oay))) * F(0.26)
			      + (1 - _smooth(-6 * uS, 12 * uS, _sd(box, x + obx, y + oby))) * F(0.26)
			      + (1 - _smooth(-26 * uS, 44 * uS, _sd(box, x + ocx, y + ocy))) * F(0.28))
			shade[index] = np.maximum(shade[index], sh)

			# the side wall: how far down this pixel's line first enters the slab
			dx, dy, a = at(vx, index) * D, at(vy, index) * D, at(aa, index)
			d0 = _sd(box, x, y)
			side = np.flatnonzero((d0 <= np.sqrt(dx * dx + dy * dy) + 2 * a) & (d0 >= -a))
			if not side.size:
				continue
			index, x, y = index[side], x[side], y[side]
			dx, dy, a = at(dx, side), at(dy, side), at(a, side)
			lo, hi = np.zeros(side.size, F), np.ones(side.size, F)
			for _ in range(14):
				m1, m2 = _mix(lo, hi, F(0.38)), _mix(lo, hi, F(0.62))
				nearer = _sd(box, x + dx * m1, y + dy * m1) < _sd(box, x + dx * m2, y + dy * m2)
				hi = np.where(nearer, m2, hi)
				lo = np.where(nearer, lo, m1)
			tm = (lo + hi) * F(0.5)
			c = np.clip(F(0.5) - _sd(box, x + dx * tm, y + dy * tm) / a, 0, 1)
			hit = np.flatnonzero(c > 0)
			index, x, y, c, tm = index[hit], x[hit], y[hit], c[hit], tm[hit]
			dx, dy = at(dx, hit), at(dy, hit)
			lo, hi = np.zeros(hit.size, F), tm
			for _ in range(12):
				m = (lo + hi) * F(0.5)
				inside = _sd(box, x + dx * m, y + dy * m) < 0
				hi = np.where(inside, m, hi)
				lo = np.where(inside, lo, m)
			first = np.flatnonzero(hi < wk[index])
			index = index[first]
			wk[index], wall[index], wc[index] = hi[first], i, c[first]

		x, y, wx, wy = px[behind], py[behind], at(vx, behind), at(vy, behind)
		bx, by = x + wx * (D + 46 * uS), y + wy * (D + 46 * uS)
		ground = _lin(self._tex(self.ground, bx, by)[:, :3] / F(255))
		spill = self._tex(self.e1, bx, by) * F(0.30) + self._tex(self.e2, bx, by) * F(0.60) + self._tex(self.e3, bx, by) * F(0.8)
		col[behind] = ground * _col(1 - shade[behind] * _mix(F(1.05), F(0.46), day)) + spill * _mix(F(1), F(0.30), day)

		walls = np.flatnonzero(wall >= 0)
		if walls.size:
			g = self._side(wall[walls], wk[walls], px[walls], py[walls], at(vx, walls) * D, at(vy, walls) * D)
			col[walls] += (g - col[walls]) * _col(wc[walls])

	def _side(self, which, t, px, py, dx, dy):
		uS, uT, day = self.unit, self.depth, self.day
		box = self.boxes[which].T
		qx, qy = px + dx * t, py + dy * t
		nx = _sd(box, qx + 1, qy) - _sd(box, qx - 1, qy) + F(1e-5)
		ny = _sd(box, qx, qy + 1) - _sd(box, qx, qy - 1) + F(1e-5)
		length = np.sqrt(nx * nx + ny * ny)
		nx, ny = nx / length, ny / length
		ix, iy = qx - nx * 10 * uS, qy - ny * 10 * uS
		l1, l2 = self._tex(self.e1, ix, iy), self._tex(self.e2, ix, iy)
		l3, h = self._tex(self.e3, qx, qy), self._tex(self.gH, qx, qy)
		fall = _mix(F(1.35), F(0.24), _smooth(F(0), F(0.9), np.maximum(t, 0) ** F(0.70)))
		arc = qx * ny - qy * nx
		kl = np.clip(F(0.5) + F(0.5) * (nx * F(-1) + ny * F(0.30)) / F(math.hypot(1, 0.30)), 0, 1)
		streak = _noise(arc / (F(1.2) * uS), np.full_like(arc, 3)) * F(0.55) + _noise(arc / (5 * uS), np.full_like(arc, 9)) * F(0.45)
		vec = lambda *v: np.array(v, F)
		g = _mix(vec(0.013, 0.018, 0.019) + h * F(1.5), vec(0.50, 0.55, 0.57) * vec(*glassBody(self.look)) / vec(0.66, 0.70, 0.71) + h * F(0.12), day) * _col(_mix(fall, _mix(F(1.12), F(0.74), t), day) * _mix(F(0.45), F(1.25), kl))
		g += (l1 * F(1.6) + l2 * F(2.8) + l3 * F(2.2)) * _col(fall * _mix(F(1), F(0.22), day) * _mix(F(0.65), F(1.1), kl))
		g *= _col(_mix(F(0.965) + F(0.07) * streak, F(0.985) + F(0.03) * streak, day))
		# rounded front arris above, thin line of light at the back edge below
		g += (_mix(vec(0.10, 0.118, 0.122) + h * F(1.7), vec(0.40, 0.40, 0.40), day) + (l1 + l2 * F(2.2) + l3) * (F(1.1) * (1 - day))) \
			* _col(np.exp(-(t * uT / F(2.4)) ** 2) * _mix(F(0.35), F(1.1), kl))
		g += (_mix(vec(0.022, 0.027, 0.028) + h * F(0.8), vec(0.16, 0.16, 0.16), day) + (l2 + l3) * (F(0.5) * (1 - day))) \
			* _col(np.exp(-(((1 - t) * uT - F(0.8)) / F(0.8)) ** 2))
		return g

	def _face(self, which, fd, px, py, dx, dy):
		"""The glass of a face, in linear light."""
		uS, day = self.unit, self.day
		box = self.boxes[which].T
		rx, ry, rw, rh, smoked = self.rects[which].T
		inner = np.maximum(-fd, 0) / uS
		sml = np.minimum(rw, rh) / uS
		u, v = (px - rx) / rw, (py - ry) / rh
		cell = F(1.7)
		g2x = (_noise((px + F(0.5)) / cell, py / cell) - _noise((px - F(0.5)) / cell, py / cell)) * cell
		g2y = (_noise(px / cell, (py + F(0.5)) / cell) - _noise(px / cell, (py - F(0.5)) / cell)) * cell
		hgt = _noise(px / cell + F(3.7), py / cell + F(3.7)) * 2 - 1
		ox, oy = g2x * F(4.5) * uS, g2y * F(4.5) * uS
		l1 = self._tex(self.e1, px + ox, py + oy)
		l2 = self._tex(self.e2, px + ox * F(1.6), py + oy * F(1.6))
		l3 = self._tex(self.e3, px, py)
		h = self._tex(self.gH, px + ox, py + oy)
		e4 = self._tex(self.light, px, py) / F(255)
		vec = lambda *c: np.array(c, F)
		deep = 1 - np.exp(-inner / (sml * F(0.18)))
		smoke = vec(*glassBody(self.look)) * _col(smoked)
		clearness = _mix(_mix(F(0.90), F(0.52), deep), _mix(F(0.30), F(0.18), deep), day) * _mix(F(1.12), F(0.82), v)
		body = smoke + h * _col(clearness)
		glow = l1 * F(0.40) + l2 * F(0.62) + l3 * F(0.80)
		if day < 0.5:
			body += glow
		else:
			a = np.clip(glow @ _Y * F(2.2), 0, F(0.6))
			hue = glow / _col(np.maximum(glow.max(1), F(1e-4)))
			body = _mix(body, body * _mix(F(1), hue, F(0.7)), _col(a))
		lum = body @ _Y
		crest = _smooth(F(-0.1), F(0.8), hgt)
		body += _mix(F(1), body / _col(np.maximum(lum, F(1e-4))) * F(0.6), F(0.6)) * _col(crest * (F(0.0006) + lum * F(0.14)) * _mix(F(1), F(0.10), day))
		# through the top of the face you see the far wall: a soft band as deep as the glass
		th = _sd(box, px + dx * F(0.62), py + dy * F(0.62)) / uS
		seen = _smooth(F(-5), F(3), th)
		el = l1 * F(0.9) + l2 * F(1.8) + l3 * F(1.5)
		amb = _mix(vec(0.030, 0.037, 0.039) + h * F(0.9), vec(0.9, 0.9, 0.9), day)
		night = 1 - day
		body += (amb * _mix(F(0.42), F(0.055), day) + el * (F(0.40) * night)) * _col(seen)
		body += (amb * _mix(F(0.38), F(0.07), day) + el * (F(0.5) * night)) * _col(np.exp(-((th + 1) / F(2.4)) ** 2) * (inner >= 1.5))
		ea = e4[:, 3:]
		em = _lin(e4[:, :3])
		if day < 0.5:
			body = body * (1 - ea * F(0.75)) + em * F(0.90)
		else:
			body = _mix(body, _lin(e4[:, :3] / np.maximum(ea, F(1e-3))), ea)
		body += _col(crest) * em * _mix(F(0.06), F(0.02), day)
		# soft arris all round, brightest where it turns to the light above and where it meets the side below
		up = _mix(F(1), F(0.55), _smooth(F(0), F(0.9), v * F(0.6) + u * F(0.4)))
		# the room's light lies across the face, seen at a glance because we stand to one side
		sheen = np.exp(-((u + v * F(0.30) - F(0.20)) / F(0.34)) ** 2)
		body += amb * _col(sheen * _mix(F(0.30), F(0.05), day)) * (1 - ea * F(0.7))
		body += (amb * F(0.55) * _col(up) + el * (F(0.8) * night)) * _col(np.exp(-inner / (sml * F(0.02) + F(2.2))) * _mix(F(0.8), F(0.25), day))
		body += (amb * F(1.7) * _col(up) + el * (F(1.6) * night)) * _col(np.exp(-((inner - F(0.8)) / F(0.8)) ** 2) * _mix(F(1), F(0.35), day))
		return _lin(np.clip(_enc(body), 0, 1))


def render(ground: np.ndarray, light: np.ndarray, slabs: Sequence, look) -> np.ndarray:
	"""The wall as H x W x 4 uint8 RGBA (opaque)."""
	if len(slabs) > MAXSLABS:
		raise ValueError(f'{len(slabs)} slabs; the wall holds at most {MAXSLABS}')
	if light.shape[:2] != ground.shape[:2]:
		raise ValueError(f'ground is {ground.shape}, light is {light.shape}')
	wall = _Wall(np.ascontiguousarray(ground), np.ascontiguousarray(light), slabs, look)
	with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
		list(pool.map(wall.band, range(0, wall.height, _BAND)))
	return wall.out
