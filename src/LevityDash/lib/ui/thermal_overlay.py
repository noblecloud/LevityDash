"""The pictures of the thermal goo (``lib/ui/thermal.py``): a crust of cooled lava, frost, ice crystals, an ember glow.
Numpy only, no Qt, so a test can run it and a lab can call it.

The goo draws its blob and lights it as a surface (``texteffect._gooArrays``); this module paints over that, from the
blob's own alpha and the distance to its edge:

- ``crust``: domain-warped value noise thresholded into plates of dark skin (more of it near the edge, where lava cools
  first), with bright cracks along the plate borders that show the hot core underneath;
- ``frost``: rime that grows inward from the edge (noise-edged, white-blue, a little sparkle) and a thin layer that
  grows outward;
- ``crystals``: dendritic spikes with side branches that grow outward from the edge, seeded so the same blob and seed
  always give the same crystals (stable between frames and between runs);
- ``halo`` and ``bloom``: an ember glow past the edge, and the hot cracks spilling light, blurred in linear light.

``paint(rgb, blob, px, overlay, phase)`` returns the recoloured body and a ``post(body)`` that adds what lies outside
the letters (premultiplied RGBA float), so the caller composes the blob in between. `phase` (0 to 1) loops: the crust
slides and churns once round and ends where it began, so the wobble loop of the goo can carry it.

GPU: the shader that fits is a second pass in ``googpu.py`` after its compose step: ``paint`` is one fragment function of
(blob alpha, distance in, distance out, uv) with the same value-noise lattice as a texture. Not built: v1 runs here, on
the CPU, and the goo is routed to the CPU path when a ``thermal`` is active (``googpu.eligible``). The cost is a few
noise evaluations over the picture (about 15 ms each at 640 000 pixels), paid once per rebuild, never per frame of a still goo.
"""
from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Callable, Optional

import numpy as np

from LevityDash.lib.ui import goonative as _native
from LevityDash.lib.ui.thermal import toLinear, toSrgb

__all__ = ['paint', 'vnoise', 'fbm']

_lattices: dict = {}
_grids: dict = {}
_LATTICE = 256
_CACHE_MAX = 16


def _lattice(seed: int, octave: int) -> np.ndarray:
	"""A fixed random lattice for (seed, octave), made once and kept."""
	key = (int(seed), int(octave))
	found = _lattices.get(key)
	if found is None:
		if len(_lattices) > 4 * _CACHE_MAX:
			_lattices.clear()
		found = np.random.default_rng(1000003 * (key[0] + 1) + 7919 * key[1] + 13).random((_LATTICE, _LATTICE), dtype=np.float32)
		_lattices[key] = found
	return found


def _grid(H: int, W: int):
	"""The pixel coordinates (x, y) of an H by W picture, kept per size."""
	found = _grids.get((H, W))
	if found is None:
		if len(_grids) > _CACHE_MAX:
			_grids.clear()
		found = (np.broadcast_to(np.arange(W, dtype=np.float32)[None, :], (H, W)), np.broadcast_to(np.arange(H, dtype=np.float32)[:, None], (H, W)))
		_grids[(H, W)] = found
	return found


def vnoise(x, y, seed: int = 0, octave: int = 0) -> np.ndarray:
	"""Smooth value noise in 0..1 at lattice coordinates (x, y), tiling every 256 cells."""
	lat = _lattice(seed, octave)
	x0, y0 = np.floor(x), np.floor(y)
	fx, fy = (x - x0).astype(np.float32), (y - y0).astype(np.float32)
	fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
	ix, iy = x0.astype(np.int32) & 255, y0.astype(np.int32) & 255
	jx, jy = (ix + 1) & 255, (iy + 1) & 255
	flat = lat.ravel()
	a, b, c, d = flat[(iy << 8) | ix], flat[(iy << 8) | jx], flat[(jy << 8) | ix], flat[(jy << 8) | jx]
	return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy


def fbm(x, y, seed: int = 0, octaves: int = 3) -> np.ndarray:
	"""Fractal value noise in about 0..1 (each octave twice as fine and half as strong)."""
	total, amp, norm = 0.0, 1.0, 0.0
	for octave in range(octaves):
		total = total + amp * vnoise(x * (2 ** octave) + 17.3 * octave, y * (2 ** octave) - 9.1 * octave, seed, octave)
		norm += amp
		amp *= 0.5
	return total / norm


def _smooth(a, b, x):
	t = np.clip((x - a) / (b - a), 0.0, 1.0)
	return t * t * (3.0 - 2.0 * t)


def _blur(a, sigma: float):
	"""A gaussian blur. A wide one (a glow) is made on a shrunk copy and scaled back up: it is smooth anyway."""
	a = np.ascontiguousarray(a, np.float32)
	sigma = max(0.3, float(sigma))
	d = int(sigma // 4)
	if d >= 2:
		H, W = a.shape
		h, w = H // d, W // d
		small = a[:h * d, :w * d].reshape(h, d, w, d).mean(axis=(1, 3))
		small = _native.gaussian(np.ascontiguousarray(small, np.float32), sigma / d)
		return _upsample(small, H, W)
	return _native.gaussian(a, sigma)


def _bloom(emit: np.ndarray, sigma: float, gain: float) -> np.ndarray:
	"""Light spilling from the hot cracks: blurred in linear light (the blur and the encode on a shrunk copy), back as encoded sRGB."""
	H, W, _ = emit.shape
	d = max(1, int(sigma // 4))
	h, w = H // d, W // d
	small = emit[:h * d, :w * d].reshape(h, d, w, d, 3).mean(axis=(1, 3)) if d > 1 else emit
	lin = toLinear(small).astype(np.float32)
	spill = np.stack([_native.gaussian(np.ascontiguousarray(lin[..., c]), max(0.3, sigma / d)) for c in range(3)], axis=-1) * gain
	enc = toSrgb(np.clip(spill, 0.0, 1.0)).astype(np.float32)
	if d == 1:
		return enc
	return np.stack([_upsample(np.ascontiguousarray(enc[..., c]), H, W) for c in range(3)], axis=-1)


def _upsample(small: np.ndarray, H: int, W: int) -> np.ndarray:
	"""A smooth field made on a coarse grid, as an (H, W) picture (bilinear)."""
	from scipy.ndimage import zoom
	h, w = small.shape
	return zoom(small, (H / h, W / w), order=1, mode='nearest', grid_mode=True).astype(np.float32)[:H, :W]


def _coarse(H: int, W: int, make, down: int = 2):
	"""`make(X, Y)` on every `down`-th pixel's coordinates, scaled back up to (H, W): for the smooth noise fields."""
	X, Y = _grid(H, W)
	small = make(X[::down, ::down], Y[::down, ::down])
	return _upsample(np.asarray(small, np.float32), H, W)


def _fields(blob: np.ndarray, px: float) -> SimpleNamespace:
	"""Distance in (to the edge, for pixels in the letters) and out, in pixels."""
	inside = blob > 0.5
	din = _native.edt(inside) + (blob - 0.5).clip(-0.5, 0.5)
	dout = _native.edt(~inside) if not inside.all() else np.zeros_like(din)
	return SimpleNamespace(din=np.maximum(din, 0.0).astype(np.float32), dout=dout.astype(np.float32), inside=inside)


# -- the crust --

def _crust(rgb, blob, f, px, p, seed: int, phase: float):
	H, W = blob.shape
	s = max(2.0, p['scale'] * px)
	turn = 2 * math.pi * phase
	ang = math.radians(p['flowDirection'])
	slide = p['flowAmount'] * math.sin(turn)
	ox, oy = math.cos(ang) * slide, -math.sin(ang) * slide
	churn = 0.35
	def field(Xc, Yc):
		cx, cy = Xc / s, Yc / s
		wx = fbm(cx * 0.7 + ox + churn * math.cos(turn), cy * 0.7 + oy + 3.1, seed + 1, 2) - 0.5
		wy = fbm(cx * 0.7 + ox + 5.3, cy * 0.7 + oy + churn * math.sin(turn), seed + 2, 2) - 0.5
		return fbm(cx + ox + 3.2 * wx, cy + oy + 3.2 * wy, seed, 3)

	n = _coarse(H, W, field, 2)
	n = n + 0.14 * (1.0 - _smooth(0.0, 0.1 * px, f.din))   # the edge cools first: more skin there
	sample = (n[::4, ::4])[f.inside[::4, ::4]]
	if sample.size < 16:
		return rgb, None
	thr = float(np.quantile(sample, 1.0 - min(0.97, max(0.02, p['coverage']))))
	plate = _smooth(thr - 0.004, thr + 0.014, n)
	gy, gx = np.gradient(n)
	dpx = (n - thr) / np.maximum(np.hypot(gx, gy), 1e-4)     # distance to the plate's border, in pixels
	crack = np.exp(-((dpx / max(1.2, 0.01 * px)) ** 2)) * (np.abs(n - thr) < 0.08)
	skin = np.array(p['skin'], np.float32)
	tone = (0.65 + 0.7 * _smooth(thr, thr + 0.22, n))[..., None]    # plates are darker toward their cracks
	skinRGB = np.clip(skin * tone, 0, 1)
	k = (plate * p['contrast'] * p['strength'])[..., None]
	out = rgb + (skinRGB - rgb) * k
	crackRGB = np.array(p['crack'], np.float32)
	glow = np.clip(crack * p['cracks'] * p['strength'], 0.0, 1.0)
	out = out + (crackRGB - out) * glow[..., None]
	emit = (crackRGB * (glow * (0.4 + 0.6 * (1.0 - plate)) * blob)[..., None]).astype(np.float32)
	return out.astype(np.float32), emit


# -- the frost --

def _frostCol(p, grain):
	tint = np.array(p['tint'], np.float32)
	white = tint + (1.0 - tint) * 0.55
	col = tint + (white - tint) * p['whiteness']
	return np.clip(col * (0.9 + 0.2 * grain)[..., None], 0, 1)


def _frost(rgb, blob, f, px, p, seed: int):
	H, W = blob.shape
	X, Y = _grid(H, W)
	s = max(1.5, p['scale'] * px)
	grain = _coarse(H, W, lambda Xc, Yc: fbm(Xc / s, Yc / s, seed + 11, 3), 2)
	patchNoise = _coarse(H, W, lambda Xc, Yc: fbm(Xc / (s * 4.0), Yc / (s * 4.0), seed + 12, 2), 4)
	width = max(1.0, p['width'] * px)
	ragged = f.din + 0.6 * width * (grain - 0.5)
	rime = 1.0 - _smooth(0.0, width, ragged)
	cover = float(np.clip(p['coverage'], 0.0, 1.0))
	patch = _smooth((1.0 - cover) - 0.3, (1.0 - cover) + 0.05, patchNoise)
	alpha = np.clip(rime * patch * p['strength'], 0.0, 1.0)
	col = _frostCol(p, grain)
	out = rgb + (col - rgb) * (alpha * p['whiteness'])[..., None]
	fracture = _coarse(H, W, lambda Xc, Yc: fbm(Xc / (s * 9.0), Yc / (s * 9.0), seed + 14, 3), 4)
	lines = np.exp(-(((fracture - 0.5) / 0.018) ** 2)) * 0.45 * p['strength'] * _smooth(0.0, 0.5 * width, f.din)   # fractures in the ice
	out = out + (np.array([0.93, 0.97, 1.0], np.float32) - out) * lines[..., None]
	spark = vnoise(X / 1.7, Y / 1.7, seed + 13, 1)
	hits = np.clip((spark - 0.9) / 0.1, 0.0, 1.0) * rime * p['sparkle']
	out = out + (1.0 - out) * hits[..., None] * 0.9
	return np.clip(out, 0, 1).astype(np.float32), grain, patch


# -- the crystals --

def _crystals(blob, f, px, p, seed: int):
	"""Dendritic spikes growing out of the edge: a float mask in 0..1 and one of the bright tips."""
	H, W = blob.shape
	count = int(p['count'])
	rng = np.random.default_rng(104729 * (seed + 1) + 3)
	sdf = (f.din - f.dout).astype(np.float32)
	smooth = _blur(sdf, max(1.0, 0.012 * px))
	gy, gx = np.gradient(smooth)
	band = max(1.5, 0.012 * px)
	cand = rng.random((count * 400, 2))
	cx, cy = (cand[:, 0] * (W - 1)).astype(np.int32), (cand[:, 1] * (H - 1)).astype(np.int32)
	ok = np.nonzero(np.abs(smooth[cy, cx]) < band)[0][:count]
	segments: list = []
	tips: list = []
	branching = p['branching']
	pairs = int(round(branching * 4)) if branching > 0.1 else 0

	def grow(x, y, angle, length, level):
		x1, y1 = x + math.cos(angle) * length, y + math.sin(angle) * length
		segments.append((x, y, x1, y1, 1.0 / (1 + level)))
		if level >= 2 or length < 2.0:
			tips.append((x1, y1))
			return
		m = pairs if level == 0 else (max(0, pairs - 2) if branching > 0.55 else 0)
		for k in range(m):
			t = 0.28 + 0.6 * (k + 0.5) / max(m, 1)
			bx, by = x + (x1 - x) * t, y + (y1 - y) * t
			for side in (-1, 1):
				a = angle + side * math.radians(rng.uniform(42, 66))
				grow(bx, by, a, length * (0.62 - 0.3 * t) * rng.uniform(0.8, 1.15), level + 1)
		tips.append((x1, y1))

	for i in ok:
		x, y = float(cx[i]), float(cy[i])
		nx, ny = -float(gx[cy[i], cx[i]]), -float(gy[cy[i], cx[i]])
		norm = math.hypot(nx, ny)
		if norm < 1e-6:
			continue
		angle = math.atan2(ny, nx) + math.radians(rng.uniform(-28, 28))
		grow(x, y, angle, p['length'] * px * rng.uniform(0.45, 1.0), 0)
	mask = np.zeros((H, W), np.float32)
	tipMask = np.zeros((H, W), np.float32)
	if segments:
		seg = np.array(segments, np.float32)
		lengths = np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1])
		steps = np.maximum(2, (lengths / 0.6).astype(np.int32) + 1)
		owner = np.repeat(np.arange(len(seg)), steps)
		within = np.arange(owner.size) - np.repeat(np.cumsum(steps) - steps, steps)
		t = within / np.maximum(steps[owner] - 1, 1)
		xs = seg[owner, 0] + (seg[owner, 2] - seg[owner, 0]) * t
		ys = seg[owner, 1] + (seg[owner, 3] - seg[owner, 1]) * t
		ix, iy = np.clip(np.rint(xs).astype(np.int32), 0, W - 1), np.clip(np.rint(ys).astype(np.int32), 0, H - 1)
		np.maximum.at(mask, (iy, ix), (seg[owner, 4] * (1.0 - 0.35 * t)).astype(np.float32))
		sigma = 0.45 + 0.002 * px
		mask = np.clip(_blur(mask, sigma) * (3.0 + 2.0 * sigma), 0.0, 1.0)
	if tips:
		tp = np.array(tips, np.float32)
		ix, iy = np.clip(np.rint(tp[:, 0]).astype(np.int32), 0, W - 1), np.clip(np.rint(tp[:, 1]).astype(np.int32), 0, H - 1)
		tipMask[iy, ix] = 1.0
		tipMask = np.clip(_blur(tipMask, 0.6 + 0.002 * px) * (3.0 + 0.01 * px), 0.0, 1.0)
	return mask, tipMask


# -- the pieces over the whole picture --

def paint(rgb: np.ndarray, blob: np.ndarray, px: float, overlay: dict, phase: float = 0.0) -> tuple[np.ndarray, Optional[Callable]]:
	"""Paint the inside of the blob: the crust and the frost over `rgb` (H, W, 3, encoded sRGB, the lit goo). Returns the
	new colour and `post(body)` (or None) to add everything outside the letters to the composed premultiplied RGBA body.
	`px` is the text's height in picture pixels; `phase` 0..1 loops."""
	if not overlay:
		return rgb, None
	seed = int(overlay.get('seed', 0))
	f = _fields(blob, px)
	emit: Optional[np.ndarray] = None
	if overlay.get('crust'):
		rgb, emit = _crust(rgb, blob, f, px, overlay['crust'], seed, phase)
	grain = patch = None
	if overlay.get('frost'):
		rgb, grain, patch = _frost(rgb, blob, f, px, overlay['frost'], seed)
	crystals = overlay.get('crystals')
	if not (overlay.get('halo') or overlay.get('bloom') or overlay.get('frost') or (crystals and crystals['count'] > 0)) and emit is None:
		return rgb, None
	cache: dict = {}

	def post(body: np.ndarray) -> np.ndarray:
		return _outside(body, blob, f, px, overlay, emit, grain, patch, seed, cache)

	return rgb, post


def _under(body, rgb, alpha):
	"""Lay a premultiplied layer (`rgb` already times `alpha`) beneath the body."""
	room = 1.0 - body[..., 3:4]
	body[..., :3] += rgb * room
	body[..., 3:4] += alpha[..., None] * room
	return body


def _outside(body, blob, f, px, overlay, emit, grain, patch, seed, cache):
	body = body.copy()
	H, W = blob.shape
	frost, crystals, halo, bloom = overlay.get('frost'), overlay.get('crystals'), overlay.get('halo'), overlay.get('bloom')
	if halo:
		sigma = max(1.0, halo['radius'] * px * 0.5)
		g = np.clip(_blur(blob, sigma) * 1.6, 0.0, 1.0) ** 1.4 * halo['strength']
		g = np.clip(g, 0.0, 1.0) * (1.0 - blob)
		col = np.array(halo['color'], np.float32)
		body = _under(body, col * g[..., None], g)
	if bloom and emit is not None:
		light = _bloom(emit, max(1.0, bloom['radius'] * px), bloom['strength'] * 2.2)
		a = body[..., 3:4]
		body[..., :3] = np.minimum(body[..., :3] + light * a * 0.8, np.maximum(a, 0))
		reach = np.clip(light.max(axis=-1), 0.0, 1.0)
		_under(body, light * reach[..., None], reach)
	if frost and frost['thickness'] > 0 and grain is not None:
		thick = max(0.8, frost['thickness'] * px)
		ring = 1.0 - _smooth(0.0, thick * (0.45 + 1.1 * grain), f.dout)
		ring = ring * (f.dout > 0) * patch * frost['strength']
		col = _frostCol(frost, grain)
		_under(body, col * ring[..., None], ring)
	if crystals and crystals['count'] > 0:
		mask, tips = _crystals(blob, f, px, crystals, seed)
		mask = mask * crystals['strength']
		col = _frostCol({'tint': crystals['tint'], 'whiteness': 0.9}, np.full_like(mask, 0.6))
		_under(body, col * mask[..., None], mask)
		sparkle = tips * crystals['sparkle'] * crystals['strength']
		if sparkle.max() > 0:
			_under(body, np.repeat(sparkle[..., None], 3, axis=-1), sparkle)
	np.clip(body, 0.0, 1.0, out=body)
	return body
