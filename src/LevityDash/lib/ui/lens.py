"""A clear glass lens set in a well (`sunken.lens`): what it bends and how it catches the lamp. Qt-free numpy.

`lensMap` works out, for a well of w x h pixels, where each pixel reads from (Snell through the bevel, from
`glass.edgeTable`) and a premultiplied layer of light to lay over it. `refract` applies both to a picture of the well.
A pane is flat in the middle, so what is under it stays where it is and stays sharp; only the bevel bends. A dome is a
watch crystal: a little magnification in the middle and more bending toward the rim.

A pane's light and bending depend only on the distance to the nearest edges, so the rows (and columns) of its middle are
all the same: `LensMap.sliced` makes the map of a shorter well from a taller one.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import numpy as np

__all__ = ['Lens', 'LensMap', 'lensMap', 'refract', 'decode', 'encode', 'SHAPES']

SHAPES = ('pane', 'dome')
#: Bevel width of a pane in board units, and of a dome as a share of its radius, when `depth` is 0.
PANE_DEPTH, DOME_DEPTH = 11.0, 0.34
#: How much of a picture's scale is kept where it is squeezed hardest: 1 none bent, 0 folded over.
STRETCH = 0.34
#: The most the middle of a dome magnifies at bend 1.
MAGNIFY = 0.065
#: Colour fringe of a dome against a pane: a crystal over a small dial would tint its ticks and needle.
DOME_FRINGE = 0.2
#: The shade of the dark lines when the caller has none (RGB, 0 to 1).
SHADE = (0.0, 0.0, 0.0)
_FIELDS = ('shape', 'depth', 'bend', 'dispersion', 'shine', 'inset')


@dataclass(frozen=True)
class Lens:
	shape: str = 'pane'        # 'pane' | 'dome'
	depth: float = 0.0         # bevel width: board units (pane), share of the radius (dome); 0 the shape's own
	bend: float = 1.0          # 0 to 1.5
	dispersion: float = 0.3    # colour fringe near the rim
	shine: float = 1.0         # the reflections
	inset: float = 2.0         # gap between the glass and the edge of the well, board units
	enabled: bool = None       # as written in a mapping: False is no glass, but the rest is kept for a save


def decode(value: Any) -> Lens | None:
	"""``true``/``pane``, ``dome``, or a mapping of ``shape depth bend dispersion shine inset`` (and ``enabled``, so a
	variable can switch a written lens off). ``false``/``off`` is no lens; a mapping with ``enabled: false`` is a lens
	that is off."""
	if value in (None, False, '', 'off', 'none', 'false'):
		return None
	if value is True:
		return Lens()
	if isinstance(value, str):
		value = {'shape': 'pane' if value.casefold() in ('true', 'on') else value}
	if not isinstance(value, dict):
		raise ValueError(f'lens is true, dome or a mapping, not {value!r}')
	for key in value:
		if key not in _FIELDS and key != 'enabled':
			raise ValueError(f'lens has no key {key!r} (one of {", ".join(("enabled", *_FIELDS))})')
	fields = {}
	for key, given in value.items():
		if key == 'enabled':
			given = given not in (None, False, 0, '', 'off', 'none', 'false')
		elif key == 'shape':
			given = str(given).casefold()
			if given not in SHAPES:
				raise ValueError(f'lens shape {given!r} is not one of {", ".join(SHAPES)}')
		else:
			given = float(given)
			if given < 0:
				raise ValueError(f'lens {key} cannot be negative')
			if key == 'bend' and given > 1.5:
				raise ValueError('lens bend is 0 to 1.5')
		fields[key] = given
	return Lens(**fields)


def encode(value: Lens):
	base = Lens(shape=value.shape)
	changed = {k: getattr(value, k) for k in _FIELDS[1:] if getattr(value, k) != getattr(base, k)}
	if value.enabled is not None:      # as it was written, so a `$lens` in the file survives a save
		return {'enabled': value.enabled, 'shape': value.shape, **changed}
	if not changed:
		return True if value.shape == 'pane' else value.shape
	return {**({'shape': value.shape} if value.shape != 'pane' else {}), **changed}


@lru_cache(maxsize=16)
def _pull(limit: float, gain: float) -> np.ndarray:
	"""Over the bevel, 0 rim to 1 flat: how far inward a pixel reads, in bevel widths. The Snell table, held back where
	it would squeeze the picture past `limit` (the steepest the pull may grow toward the flat), so nothing folds."""
	from LevityDash.lib.ui.glass import edgeTable
	table = np.asarray(edgeTable('soft'), np.float64) * gain
	step = limit / (len(table) - 1)
	out = table.copy()
	out[-1] = 0.0
	for i in range(len(out) - 2, -1, -1):
		out[i] = min(table[i], out[i + 1] + step)
	return out


def _gauss(x: np.ndarray, at: float, sigma: float) -> np.ndarray:
	return np.exp(-((x - at) / max(sigma, 1e-3)) ** 2)


@dataclass(eq=False)
class LensMap:
	dx: np.ndarray             # read pixel + (dx, dy); green and alpha
	dy: np.ndarray
	fx: np.ndarray             # red reads (dx + fx), blue (dx - fx)
	fy: np.ndarray
	gloss: np.ndarray          # H x W x 4 uint8, premultiplied RGBA
	mask: np.ndarray           # coverage of the glass, 0..1
	margin: int = 0            # rows and columns this far from every edge are all alike (a pane)
	params: tuple = None       # what built it, for `sliced`
	_taps: dict = field(default_factory=dict, repr=False)      # per byte order

	@property
	def width(self) -> int:
		return self.dx.shape[1]

	@property
	def height(self) -> int:
		return self.dx.shape[0]

	def sliced(self, h: int, w: int = None) -> 'LensMap':
		"""The map of a well `h` high (and `w` wide) with the same corner and bevel: rows dropped from the middle."""
		w = self.width if w is None else w
		if (w, h) == (self.width, self.height):
			return self
		H, W, m = self.height, self.width, self.margin
		radius, lens, unit, scale, light, squircle, look = self.params
		cuts = ((h != H, h, H), (w != W, w, W))
		if lens.shape != 'pane' or any(changed and (new > old or new < 2 * m + 2 or old < 2 * m + 2) for changed, new, old in cuts):
			return lensMap(w, h, radius, lens, unit, scale, light, squircle, *look)

		def cut(a: np.ndarray) -> np.ndarray:
			if h != H:
				a = np.concatenate((a[:h // 2], a[H - (h - h // 2):]), axis=0)
			if w != W:
				a = np.concatenate((a[:, :w // 2], a[:, W - (w - w // 2):]), axis=1)
			return a
		return LensMap(*(cut(a) for a in (self.dx, self.dy, self.fx, self.fy, self.gloss, self.mask)), margin=m, params=self.params)

	def warped(self, toMap: np.ndarray, w: int, h: int) -> 'LensMap':
		"""This map as seen through a projective transform: `toMap` (3 x 3, column vectors) takes a point of the new
		`w` x `h` picture to this map's pixels. For a turned board, where the well is not a rectangle on the screen."""
		toMap = np.asarray(toMap, np.float64)
		back = np.linalg.inv(toMap)

		def apply(m, x, y):
			d = m[2, 0] * x + m[2, 1] * y + m[2, 2]
			return (m[0, 0] * x + m[0, 1] * y + m[0, 2]) / d, (m[1, 0] * x + m[1, 1] * y + m[1, 2]) / d
		y, x = np.mgrid[0:h, 0:w].astype(np.float64) + 0.5
		u, v = apply(toMap, x, y)
		H, W = self.height, self.width
		inside = (u > -0.5) & (u < W + 0.5) & (v > -0.5) & (v < H + 0.5)
		u0 = np.clip(u - 0.5, 0, W - 1.001)
		v0 = np.clip(v - 0.5, 0, H - 1.001)
		i, j = u0.astype(np.int32), v0.astype(np.int32)
		a, b = (u0 - i).astype(np.float32), (v0 - j).astype(np.float32)

		def sample(p: np.ndarray) -> np.ndarray:
			p = p.astype(np.float32)
			if p.ndim == 3:
				return np.stack([sample(p[..., c]) for c in range(p.shape[2])], axis=-1)
			top = p[j, i] * (1 - a) + p[j, i + 1] * a
			return (top * (1 - b) + (p[j + 1, i] * (1 - a) + p[j + 1, i + 1] * a) * b) * inside
		mask = sample(self.mask)
		lit = mask > 0
		dx, dy, fx, fy = (sample(p) for p in (self.dx, self.dy, self.fx, self.fy))
		ex, ey = apply(back, u + dx, v + dy)
		gx, gy = apply(back, u + dx + fx, v + dy + fy)
		moved = (np.abs(dx) + np.abs(dy) > 1e-3) & lit
		ndx = np.where(moved, ex - x, 0).astype(np.float32)
		ndy = np.where(moved, ey - y, 0).astype(np.float32)
		gloss = np.clip(sample(self.gloss) + 0.5, 0, 255).astype(np.uint8)
		return LensMap(ndx, ndy, np.where(moved, gx - ex, 0).astype(np.float32), np.where(moved, gy - ey, 0).astype(np.float32), gloss, mask)

	def taps(self, bgr: bool = False) -> tuple:
		"""The pixels that move, and where each reads from: (green and alpha), (red and blue only), and the light's pixels."""
		if bgr not in self._taps:
			H, W = self.height, self.width
			dx, dy, fx, fy = (a.ravel() for a in (self.dx, self.dy, self.fx, self.fy))

			def reading(at: np.ndarray, ox: np.ndarray, oy: np.ndarray) -> tuple:
				x = np.clip(at % W + ox, 0, W - 1.001).astype(np.float32)
				y = np.clip(at // W + oy, 0, H - 1.001).astype(np.float32)
				i, j = x.astype(np.int32), y.astype(np.int32)
				a = ((x - i) * 256 + 0.5).astype(np.uint32)
				b = ((y - j) * 256 + 0.5).astype(np.uint32)
				w11 = (a * b + 128) >> 8
				w10, w01 = a - w11, b - w11
				return j * W + i, 256 - w10 - w01 - w11, w10, w01, w11
			moved = np.flatnonzero((np.abs(dx) > 0.05) | (np.abs(dy) > 0.05))
			main = (moved, reading(moved, dx[moved], dy[moved]))
			fringed = np.flatnonzero((np.abs(fx) > 0.3) | (np.abs(fy) > 0.3))
			red = reading(fringed, dx[fringed] + fx[fringed], dy[fringed] + fy[fringed])
			blue = reading(fringed, dx[fringed] - fx[fringed], dy[fringed] - fy[fringed])
			light = self.gloss.reshape(-1, 4)
			if bgr:
				light = light[:, (2, 1, 0, 3)]
			at = np.flatnonzero(light.any(axis=1))
			g = np.ascontiguousarray(light[at]).view(np.uint32).ravel()
			alpha = light[at, 3].astype(np.uint32)
			over = (at, g & 0x00ff00ff, (g >> 8) & 0x00ff00ff, 256 - alpha - (alpha >> 7))
			self._taps[bgr] = (main, (fringed, red, blue), over, self.width)
		return self._taps[bgr]


def lensMap(w: int, h: int, radius: float, lens: Lens, unit: float, scale: float, light: tuple, squircle: bool = False,
            shade: tuple = SHADE, dark: bool = False) -> LensMap:
	"""The map for a well of `w` x `h` pixels with corner `radius` pixels. `unit` is one board unit in scene units and
	`scale` the pixels per scene unit; `light` is `raised.currentLamp()` (only its angle is used). `shade` is the RGB (0 to 1)
	of the theme's shadows, which tints the dark lines; `dark` is a dark glaze under the glass. Kept: do not write to it."""
	return _lensMap(int(w), int(h), round(float(radius), 2), lens, round(float(unit), 5), round(float(scale), 5), tuple(light), bool(squircle),
	                tuple(round(float(c), 3) for c in shade), bool(dark))


@lru_cache(maxsize=24)
def _lensMap(w, h, radius, lens, unit, scale, light, squircle, shade, dark) -> LensMap:
	u = unit * scale                                   # pixels per board unit
	inset = lens.inset * u
	half = max(1.0, min(w, h) / 2 - inset)
	r = max(0.0, radius - inset)
	if squircle:
		r *= 1.25
	r = min(r, half)
	dome = lens.shape == 'dome'
	if dome:
		D = min(1.0, lens.depth or DOME_DEPTH) * half
	else:
		D = min((lens.depth or PANE_DEPTH) * u, half)
	D = max(D, 1.0)
	rn = min(max(r, D), half)                          # the normal turns over this radius, so a deep bevel has no crease

	# distance to the nearer edge each way, so that a middle row is the same in a well of any height
	x = np.arange(w, dtype=np.float32) + 0.5
	y = np.arange(h, dtype=np.float32) + 0.5
	ex = (np.minimum(x, w - x) - np.float32(inset))[None, :]
	ey = (np.minimum(y, h - y) - np.float32(inset))[:, None]
	sx = np.where(x < w / 2, -1.0, 1.0).astype(np.float32)[None, :]
	sy = np.where(y < h / 2, -1.0, 1.0).astype(np.float32)[:, None]
	ex, ey, sx, sy = (np.ascontiguousarray(np.broadcast_to(a, (h, w))) for a in (ex, ey, sx, sy))

	qx, qy = np.float32(r) - ex, np.float32(r) - ey
	s = np.float32(r) - np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) - np.minimum(np.maximum(qx, qy), 0)    # inside distance
	if squircle:
		s = np.float32(r) - np.sqrt(np.sqrt(np.maximum(qx, 0) ** 4 + np.maximum(qy, 0) ** 4)) - np.minimum(np.maximum(qx, qy), 0)
	mask = np.clip(s + 0.5, 0, 1).astype(np.float32)
	nx_, ny_ = np.float32(rn) - ex, np.float32(rn) - ey
	ox, oy = np.maximum(nx_, 0), np.maximum(ny_, 0)
	long = np.hypot(ox, oy)
	corner = long > 0
	nx = np.where(corner, ox / np.maximum(long, 1e-6), (nx_ >= ny_)) * sx
	ny = np.where(corner, oy / np.maximum(long, 1e-6), (nx_ < ny_)) * sy
	nx, ny = nx.astype(np.float32), ny.astype(np.float32)

	# -- where it reads from
	bend = min(max(lens.bend, 0.0), 1.5)
	m = 1.0 + MAGNIFY * min(bend, 1.2) if dome else 1.0
	across = np.clip(s / D, 0, 1)
	table = _pull(round(1.0 / m - STRETCH, 4), round(bend * (1.0 if dome else 1.3), 4))
	pull = (np.interp(across, np.linspace(0, 1, len(table)), table) * D).astype(np.float32)
	pull[mask <= 0] = 0
	bx, by = -nx * pull, -ny * pull
	dx, dy = bx.copy(), by.copy()
	if dome and m != 1.0:
		px = (x - w / 2)[None, :] * np.float32(1 / m - 1)
		py = (y - h / 2)[:, None] * np.float32(1 / m - 1)
		dx += np.where(mask > 0, px, 0).astype(np.float32)
		dy += np.where(mask > 0, py, 0).astype(np.float32)
	fringe = np.float32(0.13 * lens.dispersion * (DOME_FRINGE if dome else 1))
	fx, fy = bx * fringe, by * fringe

	# -- what the light does
	angle = math.radians(light[0])
	c = -(nx * math.cos(angle) + ny * math.sin(angle))          # 1 where the rim faces the lamp
	lamp, far = np.maximum(c, 0), np.maximum(-c, 0)
	shine = lens.shine
	weight = min(1.0, shine)
	layer = np.zeros((h, w, 3), np.float32)      # premultiplied
	alpha = np.zeros((h, w), np.float32)
	white, shadow = (1.0, 1.0, 1.0), shade

	def lay(a: np.ndarray, colour: tuple) -> None:
		a = np.clip(a * mask, 0, 1)[..., None]
		layer[...] = np.float32(colour) * a + layer * (1 - a)
		alpha[...] = a[..., 0] + alpha * (1 - a[..., 0])
	line = max(1.0, 1.0 * u)
	# the floor under the glass: light gathered just inside the far side
	lay(0.24 * shine * far ** 2 * _gauss(s, 0.55 * D, 0.3 * D), white)
	# a soft reflection on the lamp side
	if dome:
		R = half
		lay(0.12 * shine * lamp ** 3 * _gauss(s, 0.3 * R, 0.14 * R), white)
		# the crystal's own highlight: a short bright arc a little way in from the rim
		lay(0.14 * weight * lamp ** 6 * _gauss(s, 0.18 * R, max(1.0, 0.045 * R)), shadow)      # so it shows on a pale floor
		lay(0.95 * shine * lamp ** 10 * _gauss(s, 0.12 * R, max(1.0, 0.024 * R)), white)
		lay(0.30 * shine * far ** 14 * _gauss(s, 0.10 * R, max(1.0, 0.018 * R)), white)
	else:
		lay(0.10 * shine * lamp ** 2 * _gauss(s, 0.62 * D, 0.36 * D), white)
		# where the bevel meets the flat: a faint bright line
		lay(0.45 * shine * lamp ** 2 * _gauss(s, D, max(1.0, 0.9 * u)), white)
	# where the glass meets the well: a soft line in the theme's shade, a little heavier away from the lamp
	lay((0.07 + 0.08 * far) * weight * _gauss(s, 0.4 * line, 0.8 * line), shadow)
	# polished glass mirrors its darker surroundings just inside the glint: what makes a white line show on white
	lay(weight * (0.20 * lamp ** 2 + 0.09 * far ** 2 + 0.03) * _gauss(s, 3.9 * line, 1.5 * line), shadow)
	# the glint along the rim, and its weaker echo opposite
	glint = _gauss(s, 1.7 * line, max(0.8, 0.8 * line))
	lay(np.minimum(1.0, shine * (1.15 * lamp ** 2 + 0.6 * far ** 4 + 0.18)) * glint, white)
	streak = 0.0
	if not dome:
		# one soft reflection across the corner that faces the lamp
		ax = x[None, :] - inset if math.cos(angle) > 0 else w - inset - x[None, :]
		ay = y[:, None] - inset if math.sin(angle) > 0 else h - inset - y[:, None]
		d = np.broadcast_to(ax + ay, (h, w))
		at, broad = 2.6 * D, 0.34 * D
		streak = at + 2.6 * broad
		strength = shine * (0.10 if dark else 0.62)
		lay(strength * _gauss(d, at, broad) + 0.4 * strength * _gauss(d, at - 1.5 * broad, 0.25 * broad), white)

	gloss = np.empty((h, w, 4), np.uint8)
	gloss[..., :3] = np.clip(layer * 255 + 0.5, 0, 255).astype(np.uint8)
	gloss[..., 3] = np.clip(alpha * 255 + 0.5, 0, 255).astype(np.uint8)
	reach = max(D * 2.0, 1.7 * line + 5 * line, 0.56 * half if dome else 0.0)
	outer = s > reach
	if not dome:
		outer &= d > streak
	gloss[outer] = 0
	margin = int(math.ceil(max(reach, rn, r, streak) + inset)) + 2
	for a in (dx, dy, fx, fy, gloss, mask):
		a.setflags(write=False)
	return LensMap(dx, dy, fx, fy, gloss, mask, margin=margin, params=(radius, lens, unit, scale, light, squircle, (shade, dark)))


def refract(rgba: np.ndarray, lensMap: LensMap, bgr: bool = False) -> np.ndarray:
	"""`rgba` (H x W x 4 uint8, premultiplied) seen through the glass, the light laid over it. `bgr` for Qt's byte order."""
	if rgba.shape[:2] != lensMap.dx.shape:
		raise ValueError(f'the picture is {rgba.shape[1]}x{rgba.shape[0]}, the map {lensMap.width}x{lensMap.height}')
	(moved, main), (fringed, red, blue), (at, gloLo, gloHi, keep), W = lensMap.taps(bgr)
	source = np.ascontiguousarray(rgba)
	out = source.copy()
	src = source.view(np.uint32).reshape(-1)
	dst = out.view(np.uint32).reshape(-1)

	if moved.size:
		i, w00, w10, w01, w11 = main
		a, b, c, d = src.take(i), src.take(i + 1), src.take(i + W), src.take(i + W + 1)
		lo = (a & 0x00ff00ff) * w00 + (b & 0x00ff00ff) * w10 + (c & 0x00ff00ff) * w01 + (d & 0x00ff00ff) * w11 + 0x00800080
		hi = ((a >> 8) & 0x00ff00ff) * w00 + ((b >> 8) & 0x00ff00ff) * w10 + ((c >> 8) & 0x00ff00ff) * w01 + ((d >> 8) & 0x00ff00ff) * w11 + 0x00800080
		dst[moved] = ((lo >> 8) & 0x00ff00ff) | (hi & 0xff00ff00)
	if fringed.size:
		bytes_, outBytes = source.reshape(-1), out.reshape(-1)
		for (i, w00, w10, w01, w11), channel in ((red, 2 if bgr else 0), (blue, 0 if bgr else 2)):
			i4 = i * 4 + channel
			value = (bytes_.take(i4) * w00 + bytes_.take(i4 + 4) * w10 + bytes_.take(i4 + W * 4) * w01 + bytes_.take(i4 + W * 4 + 4) * w11 + 128) >> 8
			at4 = fringed * 4
			# premultiplied: a colour cannot exceed its alpha
			outBytes[at4 + channel] = np.minimum(value, outBytes.take(at4 + 3))
	if at.size:
		v = dst.take(at)
		lo = ((((v & 0x00ff00ff) * keep) >> 8) & 0x00ff00ff) + gloLo
		hi = ((((v >> 8) & 0x00ff00ff) * keep) >> 8) & 0x00ff00ff
		dst[at] = lo | ((hi + gloHi) << 8)
	return out
