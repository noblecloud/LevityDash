"""A goopy ferrofluid clock face: every digit is a string of liquid balls, no fonts. Qt-free (numpy and scipy).

The port of the plateau mockup's `ferro-goo.js`, the same maths:

1. balls sit along each digit's centreline (fatter at the loose ends and the bottom, thin in between);
2. an exponential smooth union of the balls gives the outline, so necks stretch and merge by themselves;
3. the thickness is solved as a liquid film (Poisson, lap u = -4 inside, 0 at the edge), so wide parts swell;
4. it is shaded as a mirror: a softbox, a strip light, the ceramic dish reflected in the flanks, a thin film at the edge
   and a contact shadow.

A minute change moves the balls, digit -> pool -> next digit (`balls`), and `change` makes its frames.

Everything works in *view units*: the mockup's box is 408 wide and 136 high; the canvas has `PAD` units more on every side for the shadow, and a picture is `scale` pixels
per unit. Each glyph is rendered on its own tile (the digits are far enough apart that one does not touch another) and the
tiles are composited, so only what moves is drawn again. Pictures are premultiplied RGBA, float32 0..1 while composing and
BGRA bytes (Qt's `Format_ARGB32_Premultiplied`) from `toBytes`. The dish itself is not drawn: the board draws it, the fluid
only reflects its colour.
"""
from __future__ import annotations

import math
import re
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, Optional, Union

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.linalg import splu

__all__ = ['Style', 'Renderer', 'Layer', 'layout', 'balls', 'canvasWidth', 'toBytes', 'VW', 'VH', 'FLUIDS']

#: The box an item fits to its rectangle, and the room round it for the contact shadow, which would otherwise be cut.
BOX_W, BOX_H, PAD = 408.0, 136.0, 40.0
VW, VH = BOX_W + 2 * PAD, BOX_H + 2 * PAD
#: Solver grid points per view unit (the mockup's 510 x 170 grid).
G = 1.25
CW, R, GAP, COL, N, K = 55.0, 10.2, 33.0, 17.0, 72, 2.6
TOP = (VH - 100) / 2
#: A digit's pool sits here, relative to its slot.
POOL_AT = (27.5, 59.0)

FLUIDS = ('black', 'white', 'orange')

PATHS = {
	'0': 'M30 0C52 0 60 22 60 50C60 78 52 100 30 100C8 100 0 78 0 50C0 22 8 0 30 0Z',
	'1': 'M12 21C22 17 30 10 36 1L36 100',
	'2': 'M3 25C4 8 16 0 30 0C46 0 57 10 57 27C57 48 32 66 5 99L59 99',
	'3': 'M4 13C11 4 19 0 30 0C45 0 54 9 54 23C54 38 44 47 27 47C46 47 59 57 59 73C59 90 46 100 29 100C17 100 7 96 1 85',
	'4': 'M21 0C17 22 9 43 1 66L64 66M46 37L46 100',
	'5': 'M54 0L12 0L7 45C14 38 22 35 31 35C48 35 59 48 59 67C59 87 46 100 28 100C16 100 6 95 0 85',
	'6': 'M47 0C22 18 1 42 1 69C1 88 13 100 30 100C47 100 59 88 59 69C59 51 47 40 31 40C18 40 6 50 2 62',
	'7': 'M2 0L58 0C44 28 28 62 23 100',
	'8': 'M30 47C14 47 6 37 6 24C6 9 15 0 30 0C45 0 54 9 54 24C54 37 46 47 30 47C12 47 1 58 1 73C1 90 13 100 30 100C47 100 59 90 59 73C59 58 48 47 30 47',
	'9': 'M13 100C38 82 59 58 59 31C59 12 47 0 30 0C13 0 1 12 1 31C1 49 13 60 29 60C42 60 54 50 58 38',
}

Colour = tuple[float, float, float]


@dataclass(frozen=True)
class Style:
	"""How a picture looks. `fluid` is a name of `FLUIDS` or an sRGB colour (0..1) for an enamel of that colour; `ground`
	is the sRGB colour (0..1) of the dish the fluid lies in; `azimuth` is where the light is on the screen, in degrees,
	y down (225 is top left); `shadow` is (dx, dy, length) for the contact shadow."""
	fluid: Union[str, Colour] = 'black'
	ground: Colour = (224 / 255, 228 / 255, 235 / 255)
	azimuth: float = 225.0
	shadow: tuple[float, float, float] = (0.5, 0.7, 1.0)


def _linear(c) -> np.ndarray:
	c = np.asarray(c, np.float32)
	return np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4).astype(np.float32)


def _srgb(c: np.ndarray) -> np.ndarray:
	return np.where(c >= .0031308, 1.055 * np.maximum(c, 1e-5) ** (1 / 2.4) - .055, c * 12.92).astype(np.float32)


# -- the centrelines and their balls ------------------------------------------------------------------------------

def _flatten(path: str, steps: int = 256) -> np.ndarray:
	"""The SVG path (absolute M, C, L and Z) as points, each segment's length kept (a move adds none)."""
	tokens = re.findall(r'[MCLZ]|-?\d+(?:\.\d+)?', path)
	points, lengths = [], []
	at = start = np.zeros(2)
	i, command = 0, None
	t = np.linspace(0, 1, steps + 1)[1:, None]

	def add(pts):
		nonlocal at
		for p in pts:
			lengths.append(lengths[-1] + float(np.hypot(*(p - at))))
			points.append(p)
			at = p

	def take(n):
		nonlocal i
		out = np.array([float(v) for v in tokens[i:i + n]])
		i += n
		return out

	while i < len(tokens):
		if tokens[i].isalpha():
			command = tokens[i]
			i += 1
		if command == 'M':
			at = start = take(2)
			points.append(at)
			lengths.append(lengths[-1] if lengths else 0.0)
		elif command == 'L':
			end = take(2)
			add(at + (end - at) * t)
		elif command == 'C':
			c = take(6).reshape(3, 2)
			a = at.copy()
			add((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * c[0] + 3 * (1 - t) * t ** 2 * c[1] + t ** 3 * c[2])
		elif command == 'Z':
			add(at + (start - at) * t)
			command = None
	return np.column_stack([np.array(points), np.array(lengths)])


@lru_cache(maxsize=None)
def _digit(c: str) -> np.ndarray:
	"""The N balls of a digit, as rows (x, y, r)."""
	path = _flatten(PATHS[c])
	s_len = path[:, 2]
	L, closed, seed = float(s_len[-1]), PATHS[c].endswith('Z'), int(c) * 1.7
	i = np.arange(N)
	s = i / N if closed else i / (N - 1)
	x = np.interp(s * L, s_len, path[:, 0])
	y = np.interp(s * L, s_len, path[:, 1])
	end = 0 if closed else np.exp(-(np.minimum(s, 1 - s) * L / 13) ** 2)  # liquid beads up at a loose end
	w = 1 + .20 * end + .13 * (y / 100 - .5) + .085 * np.sin(s * L / 21 + seed) + .05 * np.sin(s * L / 9.5 + seed * 2.3)
	r = R * w - K * math.log(max(1, 2 * R * .55 / (L / N))) * .55
	out = np.column_stack([x * .915, y, r])
	out.flags.writeable = False
	return out


def _makePool() -> np.ndarray:
	out = []
	for k, (r, n) in enumerate(((0, 1), (7, 6), (14, 12), (20.5, 20), (26.5, 33))):
		for i in range(n):
			t = (i + k * .37) / n * 2 * math.pi
			out.append((POOL_AT[0] + r * math.cos(t), POOL_AT[1] + r * .97 * math.sin(t), 8.6))
	return np.array(out)


POOL = _makePool()


@lru_cache(maxsize=None)
def _match(a: str, b: str) -> tuple:
	"""Which ball goes where: 2-opt on the squared distance, so the streams do not cross. A digit, or 'p' for the pool."""
	A = POOL if a == 'p' else _digit(a)
	B = POOL if b == 'p' else _digit(b)
	d = ((A[:, None, :2] - B[None, :, :2]) ** 2).sum(-1).tolist()
	m = list(range(N))
	changed, passes = True, 0
	while changed and passes < 60:
		changed, passes = False, passes + 1
		for i in range(N):
			for j in range(i + 1, N):
				if d[i][m[i]] + d[j][m[j]] > d[i][m[j]] + d[j][m[i]] + 1e-6:
					m[i], m[j] = m[j], m[i]
					changed = True
	return tuple(m)


def _clamp(x):
	return np.clip(x, 0.0, 1.0)


def _ease(x):
	x = _clamp(x)
	return x * x * x * (x * (6 * x - 15) + 10)


def _settle(x):
	"""Arrives, overshoots a hair, settles."""
	x = _clamp(x)
	return 1 - (1 - x) ** 3.4 * (np.cos(x * 6.4) * .94 + .06)


def balls(a: Optional[str], b: Optional[str], f: float) -> np.ndarray:
	"""The balls of a digit slot `f` of the way (0..1) from digit `a` to `b`, as rows (x, y, r, weight) relative to the
	slot. `a` or `b` None is a slot that is not there before or after: the balls grow out of, or vanish into, the pool."""
	if f >= 1 or a == b:
		return _full(_digit(b)) if b is not None else np.zeros((0, 4))
	if f <= 0:
		return _full(_digit(a)) if a is not None else np.zeros((0, 4))
	grown = 1.0  # how much of a digit's liquid is there: 0 none, 1 all
	m1 = np.array(_match(a, 'p')) if a is not None else np.arange(N)
	P = POOL[m1]
	A = _digit(a) if a is not None else P
	if b is None:
		T = P
		grown = float(1 - _ease((f - .45) / .4))
	elif a is None:
		T = _digit(b)[list(_match('p', b))]
		grown = float(_ease((f - .12) / .3))  # once the others have made room
	else:
		T = _digit(b)[np.array(_match('p', b))[m1]]
	far = np.hypot(A[:, 0] - POOL_AT[0], A[:, 1] - 58) / 62
	far2 = np.hypot(T[:, 0] - POOL_AT[0], T[:, 1] - 58) / 62
	u = _ease((f - .02 - .13 * (1 - far)) / .30)
	v = _settle((f - .33 - .20 * far2) / .47)
	q = A[:, :3] + (P[:, :3] - A[:, :3]) * u[:, None]
	sag = math.sin(math.pi * float(_clamp((f - .05) / .5))) * 3.5
	cv = _clamp(v)
	x = q[:, 0] + (T[:, 0] - q[:, 0]) * v
	y = q[:, 1] + (T[:, 1] - q[:, 1]) * v + sag * (1 - cv)
	r = q[:, 2] + (T[:, 2] - q[:, 2]) * cv
	if grown < 1:
		# the pool grows or shrinks as one drop: all N balls at one point, weighted 1/N, is a ball of no size at all
		x = POOL_AT[0] + (x - POOL_AT[0]) * grown
		y = POOL_AT[1] + (y - POOL_AT[1]) * grown
		r = r * grown
	weight = N ** (grown - 1) if grown > 0 else 0.0
	return np.column_stack([x, y, r, np.full(N, weight)])


def _full(balls3: np.ndarray) -> np.ndarray:
	return np.column_stack([balls3, np.ones(len(balls3))])


_COLON = np.array([(COL / 2, 29.0, 10.6, 1.0), (COL / 2, 75.0, 11.6, 1.0)])


def _width(c: str) -> float:
	return COL if c == ':' else CW


def layout(text: str, width: float = VW) -> list[float]:
	"""Where each character's slot starts, centred in a canvas `width` units wide."""
	total = sum(_width(c) for c in text) + GAP * (len(text) - 1)
	x = (width - total) / 2
	out = []
	for c in text:
		out.append(x)
		x += _width(c) + GAP
	return out


def canvasWidth(*texts: str) -> float:
	"""The canvas the texts need: the mockup's 408 units, or wider for a long one."""
	need = max(sum(_width(c) for c in t) + GAP * (len(t) - 1) for t in texts if t) + 30 + 2 * PAD
	return max(VW, need)


# -- one glyph's field and its shading ----------------------------------------------------------------------------

def _splat(field: np.ndarray, gx0: int, balls4: np.ndarray) -> None:
	"""Add the balls' exponentials to `field` (grid rows by columns, column 0 at grid x `gx0`)."""
	gh, gw = field.shape
	k = K * G
	for bx, by, br, weight in balls4.tolist():
		if weight <= 1e-4:
			continue
		cx, cy, rr = bx * G - .5 - gx0, by * G - .5, br * G
		ext = rr + 12 * k
		x0, x1 = max(0, math.ceil(cx - ext)), min(gw - 1, math.floor(cx + ext))
		y0, y1 = max(0, math.ceil(cy - ext)), min(gh - 1, math.floor(cy + ext))
		if x1 < x0 or y1 < y0:
			continue
		dx = np.arange(x0, x1 + 1, dtype=np.float32) - np.float32(cx)
		dy = np.arange(y0, y1 + 1, dtype=np.float32) - np.float32(cy)
		d = np.sqrt(dx[None, :] ** 2 + dy[:, None] ** 2)
		field[y0:y1 + 1, x0:x1 + 1] += np.float32(weight) * np.exp((np.float32(rr) - d) / np.float32(k))


def _solve(field: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
	"""(u, phi) on the grid, in view units: the film thickness and the signed distance-like field of the outline."""
	gh, gw = field.shape
	phi = np.where(field > 1e-20, K * G * np.log(np.maximum(field, 1e-20)), -60 * G).astype(np.float32)
	inside = phi > 0
	inside[0, :] = inside[-1, :] = False
	inside[:, 0] = inside[:, -1] = False
	u = np.zeros_like(phi)
	n = int(inside.sum())
	flat = np.flatnonzero(inside.ravel())
	if n:
		index = np.full(gh * gw, -1, np.int64)
		index[flat] = np.arange(n)
		values = phi.ravel()
		own = values[flat]
		diagonal = np.zeros(n)
		rows, cols = [], []
		# a Shortley-Weller boundary: where the edge falls between two points, the near one is weighted by how near
		for step in (1, -1, gw, -gw):
			other = values[flat + step]
			out = other <= 0
			theta = np.maximum(.08, own / np.where(out, own - other, 1))
			diagonal += np.where(out, 1 / theta, 1)
			neighbour = index[flat + step]
			here = np.flatnonzero((neighbour >= 0) & ~out)
			rows.append(here)
			cols.append(neighbour[here])
		data = np.concatenate([np.full(sum(len(r) for r in rows), -1.0), diagonal])
		rows.append(np.arange(n))
		cols.append(np.arange(n))
		matrix = sparse.csc_matrix((data, (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
		# SuperLU brings its own kernels: no BLAS thread pool to fight over the machine's cores
		u.ravel()[flat] = splu(matrix, permc_spec='MMD_AT_PLUS_A', options={'SymmetricMode': True}).solve(np.full(n, 4.0))
	# continue u through zero a few cells outside, for clean interpolation at the edge
	ratio = np.where(inside, np.maximum(0, u) / np.maximum(phi, .35), 0).astype(np.float32)
	have = inside.copy()
	ring = np.ones((3, 3), np.float32)
	ring[1, 1] = 0
	near = phi >= -7
	near[0, :] = near[-1, :] = False
	near[:, 0] = near[:, -1] = False
	for _ in range(4):
		count = ndimage.convolve(have.astype(np.float32), ring, mode='constant')
		total = ndimage.convolve(np.where(have, ratio, 0), ring, mode='constant')
		add = ~have & near & (count > 0)
		ratio[add] = total[add] / count[add]
		have |= add
	outside = np.where(have, phi * ratio, -60.0 * G * G)
	tex_u = np.where(phi > 0, u, outside) / (G * G)
	return tex_u.astype(np.float32), (phi / G).astype(np.float32)


def _spline(f: np.ndarray) -> np.ndarray:
	f2, f3 = f * f, f * f * f
	return np.stack([(1 - 3 * f + 3 * f2 - f3) / 6, (4 - 6 * f2 + 3 * f3) / 6, (1 + 3 * f + 3 * f2 - 3 * f3) / 6, f3 / 6])


def _taps(units: np.ndarray, size: int, origin: int, cubic: bool) -> tuple:
	"""The grid points and weights that sample a grid axis of `size` points (the first at grid index `origin`) at `units`
	(view units): two taps for bilinear, four for the cubic B-spline."""
	st = units * G - .5 - origin
	i = np.floor(st).astype(np.int64)
	f = st - i
	if cubic:
		weights = _spline(f).astype(np.float32)
		return tuple((np.clip(i + n - 1, 0, size - 1), weights[n]) for n in range(4))
	return (np.clip(i, 0, size - 1), (1 - f).astype(np.float32)), (np.clip(i + 1, 0, size - 1), f.astype(np.float32))


def _grid(data: np.ndarray, rows: tuple, cols: tuple) -> np.ndarray:
	"""`data` sampled on the grid of `rows` by `cols` taps."""
	mid = sum(np.take(data, i, axis=0) * w[:, None] for i, w in rows)
	return sum(np.take(mid, i, axis=1) * w for i, w in cols)


def _minus(a: tuple, b: tuple, scale: float) -> tuple:
	"""Taps for the difference of two samplings, times `scale`."""
	return tuple((i, w * scale) for i, w in a) + tuple((i, -w * scale) for i, w in b)


def _smoothstep(a: float, b: float, x):
	t = np.clip((x - a) / (b - a), 0, 1)
	return t * t * (3 - 2 * t)


def _logistic(x: np.ndarray) -> np.ndarray:
	return 1.0 / (1.0 + np.exp(np.clip(-x, -60, 60)))


def _box(kx, ky, hx: float, hy: float, r: float, e: float):
	dx, dy = np.abs(kx) - hx + r, np.abs(ky) - hy + r
	d = np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) + np.minimum(np.maximum(dx, dy), 0) - r
	return 1 - _smoothstep(-e, e, d)


@dataclass
class Layer:
	"""A glyph's picture: premultiplied RGBA floats whose left column is canvas pixel `x`."""
	x: int
	pixels: np.ndarray

	@property
	def stop(self) -> int:
		return self.x + self.pixels.shape[1]


def over(canvas: np.ndarray, layer: Layer, offset: int = 0) -> None:
	"""Composite `layer` onto `canvas`, whose column 0 is canvas pixel `offset`."""
	x0, x1 = max(layer.x, offset), min(layer.stop, offset + canvas.shape[1])
	if x1 <= x0:
		return
	src = layer.pixels[:, x0 - layer.x:x1 - layer.x]
	dst = canvas[:, x0 - offset:x1 - offset]
	dst *= 1 - src[:, :, 3:4]
	dst += src


def toBytes(picture: np.ndarray) -> np.ndarray:
	"""Premultiplied RGBA floats as BGRA bytes, the order of Qt's `Format_ARGB32_Premultiplied` on a little-endian machine."""
	return np.ascontiguousarray((np.clip(picture[:, :, (2, 1, 0, 3)], 0, 1) * 255 + .5).astype(np.uint8))


class Renderer:
	"""Pictures of a clock at `scale` pixels per view unit in one `style`, on a canvas `width` units wide."""

	#: How far either side of a glyph's middle its picture reaches, in view units (the shape and its shadow).
	DIGIT_REACH, COLON_REACH = 96.0, 72.0

	def __init__(self, scale: float, style: Style, width: float = VW, cache: int = 8):
		self.scale, self.style, self.width = float(scale), style, float(width)
		self.pixels = (max(1, round(self.width * scale)), max(1, round(VH * scale)))  # (w, h)
		self._cache: OrderedDict = OrderedDict()
		self._cacheSize = cache
		ground = np.asarray(style.ground, np.float32)
		self.dish = _linear(ground)
		self.night = 1.0 if float(self.dish @ (.2126, .7152, .0722)) < .18 else 0.0

	# -- shading --

	def render(self, balls4: np.ndarray, centre: float, reach: float) -> Layer:
		"""The picture of balls (x, y, r, weight) in canvas units, on the columns within `reach` of `centre`."""
		s, pw = self.scale, self.pixels[0]
		x0 = max(0, math.floor((centre - reach) * s))
		x1 = min(pw, math.ceil((centre + reach) * s))
		h = self.pixels[1]
		if x1 <= x0:
			return Layer(0, np.zeros((h, 0, 4), np.float32))
		gw, gh = round(self.width * G), round(VH * G)
		gx0 = max(0, math.floor((centre - reach) * G) - 3)
		gx1 = min(gw, math.ceil((centre + reach) * G) + 3)
		field = np.zeros((gh, gx1 - gx0), np.float32)
		_splat(field, gx0, balls4)
		u, phi = _solve(field)

		px = (np.arange(x0, x1) + .5) / s
		py = (np.arange(h) + .5) / s
		tw = gx1 - gx0

		def sample(data, dx=0.0, dy=0.0, clamp=True, cubic=False):
			ax, ay = px + dx, py + dy
			if clamp:
				ax, ay = np.clip(ax, 1, self.width - 1), np.clip(ay, 1, VH - 1)
			return _grid(data, _taps(ay, gh, 0, cubic), _taps(ax, tw, gx0, cubic))

		def soft(dx, dy, blur):
			return _logistic(sample(phi, dx, dy) / blur)

		e = .45
		wx, wy = _taps(px, tw, gx0, True), _taps(py, gh, 0, True)
		cu = _grid(u, wy, wx)
		cg = _grid(phi, wy, wx)
		gradx = _grid(u, wy, _minus(_taps(px + e, tw, gx0, True), _taps(px - e, tw, gx0, True), 1 / (2 * e)))
		grady = _grid(u, _minus(_taps(py + e, gh, 0, True), _taps(py - e, gh, 0, True), 1 / (2 * e)), wx)

		style, night = self.style, self.night
		unit = np.float32(math.sqrt(2) / s * .72)
		m = _smoothstep(-.5, .5, cg / unit)

		sx, sy, sk = style.shadow
		norm = math.hypot(sx, sy) or 1.0
		sx, sy = sx / norm, sy / norm
		a = sum(weight * soft(-sx * off * sk, -sy * off * sk, blur) for off, blur, weight in ((1.6, 1.1, .34), (5.0, 2.6, .24), (12.0, 5.5, .20)))
		a = np.minimum(a * (1.25 if night else 1.0), .9)
		gz = soft(sx * 1.5, sy * 1.5, 3.2) * (.05 if night else .08)

		fluid = style.fluid
		if fluid == 'black':
			tint, mode = np.array((.01, .01, .01), np.float32), 0
		elif fluid == 'white':
			tint, mode = np.array((.8, .84, .92), np.float32), 1
		else:
			albedo = np.array((1., .135, .012), np.float32) if fluid == 'orange' else _linear(fluid)
			tint, mode = (np.array((1., .14, .015), np.float32) if fluid == 'orange' else albedo), 2
		if mode == 0:
			gz = gz * .6
		shadowColour = np.array((0., 0., 0.) if night else (.018, .024, .05), np.float32)
		share = (gz / (a + gz + 1e-4))[:, :, None]
		un = _srgb(shadowColour + (tint - shadowColour) * share)
		ua = np.clip(a + gz * (1 - a), 0, 1)
		edgex = np.minimum(px, self.width - px)
		edgey = np.minimum(py, VH - py)
		ua = ua * _smoothstep(0, 7, np.minimum(edgex[None, :], edgey[:, None]))  # no cut-off shadow at the canvas edge

		out = np.zeros((h, x1 - x0, 4), np.float32)
		rest = (ua * (1 - m)).astype(np.float32)
		out[:, :, :3] = un * rest[:, :, None]
		out[:, :, 3] = rest

		iy, ix = np.nonzero(m > 0)
		if len(iy):
			col = self._liquid(mode, tint, sample, phi, gx0, gh,
				px[ix].astype(np.float32), py[iy].astype(np.float32), cu[iy, ix], gradx[iy, ix], grady[iy, ix], sx, sy, sk)
			cover = m[iy, ix].astype(np.float32)
			out[iy, ix, :3] += col * cover[:, None]
			out[iy, ix, 3] += cover
		return Layer(x0, out)

	def _liquid(self, mode, tint, sample, phi, gx0, gh, px, py, cu, gx, gy, sx, sy, sk) -> np.ndarray:
		"""The colour (sRGB) of the liquid at the pixels inside it."""
		style, night = self.style, self.night
		s, a0 = .86, 9.0
		U = np.maximum(cu, 0)
		q = np.sqrt(U + a0)
		h = s * (q - math.sqrt(a0))
		n = np.stack([-s * gx, -s * gy, 2 * q], -1).astype(np.float32)
		n /= np.linalg.norm(n, axis=-1, keepdims=True)
		nz = n[:, 2]
		r = np.stack([2 * nz * n[:, 0], 2 * nz * n[:, 1], 2 * nz * nz - 1], -1)
		fr = np.clip(1 - nz, 0, 1) ** 5
		env = self._room(px, py, h, r, phi, gx0, gh, sx, sy, sk)
		az = math.radians(style.azimuth)
		rz = r[:, 2]
		if mode == 0:
			F = .05 + .95 * fr
			# flanks see their own dark dish edge: no grey outline
			env = env * np.where(rz < .02, .10, .10 + .90 * _smoothstep(.02, .34, rz))[:, None]
			thin = np.exp(-h * .8)  # a real film goes rust brown where it thins out
			col = np.array((.0008, .0009, .0013), np.float32) + env * (F * 1.5)[:, None] \
				+ np.array((.030, .010, .003), np.float32) * (thin * (.5 if night else 1.0))[:, None]
		else:
			albedo = np.array((.83, .84, .86), np.float32) if mode == 1 else \
				np.array((1., .135, .012), np.float32) if style.fluid == 'orange' else tint
			L = np.array((math.cos(az), math.sin(az), .95), np.float32)
			L /= np.linalg.norm(L)
			df = np.clip((n @ L + .35) / 1.35, 0, 1)
			ao = .45 + .55 * _smoothstep(0, 9, h)
			lit = albedo * (((.34 if night else .42) * ao) + df * df * (1.25 if night else .95))[:, None]
			lit = lit + albedo * albedo * (.10 * _smoothstep(0, 14, h))[:, None]  # light carried inside the liquid
			F = (.045 + .955 * fr)[:, None]
			col = lit * (1 - F) + env * F * (1.0 if mode == 1 else .9)
		x = col * (1 + col * .12) / (1 + col * .62)
		return _srgb(np.clip(x, 0, 1).astype(np.float32))

	def _room(self, px, py, h, r, phi, gx0, gh, sx, sy, sk) -> np.ndarray:
		"""What a ray leaving the liquid sees."""
		style, night = self.style, self.night
		az = math.radians(style.azimuth)
		lx, ly = math.cos(az), math.sin(az)
		dish = self.dish
		out = np.empty((len(px), 3), np.float32)
		rz = r[:, 2]
		low = rz < .02
		tw = phi.shape[1]

		def bilinear(qx, qy, blur):
			fx = np.clip(qx, 1, self.width - 1) * G - .5 - gx0
			fy = np.clip(qy, 1, VH - 1) * G - .5
			ix = np.clip(np.floor(fx).astype(np.int64), 0, tw - 2)
			iy = np.clip(np.floor(fy).astype(np.int64), 0, gh - 2)
			tx, ty = np.clip(fx - ix, 0, 1), np.clip(fy - iy, 0, 1)
			top = phi[iy, ix] * (1 - tx) + phi[iy, ix + 1] * tx
			bottom = phi[iy + 1, ix] * (1 - tx) + phi[iy + 1, ix + 1] * tx
			return _logistic((top * (1 - ty) + bottom * ty) / blur)

		if low.any():
			# the flank looks down at the dish, or into the next blob
			t = np.minimum(h[low] / np.maximum(.05, -rz[low]), 60)
			qx, qy = px[low] + r[low, 0] * t, py[low] + r[low, 1] * t
			inner, near = bilinear(qx, qy, 2.2), bilinear(qx, qy, 9.0)
			shade = sum(w * bilinear(qx - sx * off * sk, qy - sy * off * sk, blur) for off, blur, w in ((1.6, 1.1, .34), (5.0, 2.6, .24), (12.0, 5.5, .20)))
			shade = shade * (1.25 if night else 1.0)
			out[low] = dish * ((1 - shade) * (1 - inner * .95) * (1 - .75 * near) * .9)[:, None]
		high = ~low
		if high.any():
			d, ray, hh = r[high], rz[high], h[high]
			wall = dish * (.9 if night else .42)
			ceiling = np.array((.012, .014, .02) if night else (.075, .08, .095), np.float32)
			c = wall + (ceiling - wall) * _smoothstep(0, .42, ray)[:, None]
			qx = (px[high] - self.width * .5) * .55 + d[:, 0] / ray * (260 - hh)
			qy = (py[high] - VH * .5) * .55 + d[:, 1] / ray * (260 - hh)
			kx, ky = qx * -ly + qy * lx, qx * lx + qy * ly
			key = _box(kx, ky - 205, 200, 125, 60, 13)
			keyColour = np.array((13., 13.4, 14.2) if night else (19., 19.2, 19.6), np.float32)
			c = c + key[:, None] * keyColour * (.10 + 1.05 * _smoothstep(70, 320, ky) ** 1.3)[:, None]
			strip = _box(kx - 60, ky + 345, 300, 62, 50, 46)
			c = c + strip[:, None] * np.array((1.1, 1.25, 1.7) if night else (1.1, 1.2, 1.5), np.float32)
			out[high] = c
		return out

	# -- glyphs, stills and changes --

	def glyph(self, char: str, x: float) -> Layer:
		"""A still glyph whose slot starts at canvas unit `x` (kept, for the next picture)."""
		key = (char, round(x, 3))
		if (layer := self._cache.get(key)) is not None:
			self._cache.move_to_end(key)
			return layer
		layer = self.render(*self._still(char, x))
		self._cache[key] = layer
		while len(self._cache) > self._cacheSize:
			self._cache.popitem(last=False)
		return layer

	def _still(self, char: str, x: float) -> tuple[np.ndarray, float, float]:
		if char == ':':
			return _COLON + (x, TOP, 0, 0), x + COL / 2, self.COLON_REACH
		return _full(_digit(char)) + (x, TOP, 0, 0), x + 27.5, self.DIGIT_REACH

	def still(self, text: str, cancelled: Callable[[], bool] = lambda: False) -> Optional[np.ndarray]:
		"""The whole canvas showing `text`, or None if `cancelled` said stop."""
		w, h = self.pixels
		canvas = np.zeros((h, w, 4), np.float32)
		for char, x in zip(text, layout(text, self.width)):
			if cancelled():
				return None
			over(canvas, self.glyph(char, x))
		return canvas

	@staticmethod
	def _pairs(a: str, b: str, width: float) -> list[tuple]:
		"""(from char, from x, to char, to x) for each slot, matched from the right (minutes with minutes)."""
		xa, xb = layout(a, width), layout(b, width)
		out = []
		for i in range(1, max(len(a), len(b)) + 1):
			old = (a[-i], xa[-i]) if i <= len(a) else (None, None)
			new = (b[-i], xb[-i]) if i <= len(b) else (None, None)
			oc, ox = old
			nc, nx = new
			out.append((oc, ox if ox is not None else nx, nc, nx if nx is not None else ox))
		return out

	@staticmethod
	def _moving(pairs: list) -> list:
		return [p for p in pairs if p[0] != p[2] or abs(p[1] - p[3]) > 1e-9]

	def strip(self, a: str, b: str) -> tuple[int, int]:
		"""The pixel columns [x0, x1) a change from `a` to `b` draws in."""
		s, pw = self.scale, self.pixels[0]
		x0, x1 = pw, 0
		for oc, ox, nc, nx in self._moving(self._pairs(a, b, self.width)):
			colon = ':' in (oc, nc)
			reach = self.COLON_REACH if colon else self.DIGIT_REACH
			mid = COL / 2 if colon else 27.5
			x0 = min(x0, max(0, math.floor((min(ox, nx) + mid - reach) * s)))
			x1 = max(x1, min(pw, math.ceil((max(ox, nx) + mid + reach) * s)))
		return (x0, x1) if x1 > x0 else (0, 0)

	def change(self, a: str, b: str, frames: int, cancelled: Callable[[], bool] = lambda: False):
		"""The pictures of the change from `a` to `b`: `(x, list of byte pictures)`, each a strip of the canvas starting at
		pixel column `x` that covers everything that moves (outside it the canvas is the same before and after). The last is
		exactly the still of `b`. None if cancelled."""
		pairs = self._pairs(a, b, self.width)
		moving = self._moving(pairs)
		if not moving:
			return 0, []
		h = self.pixels[1]
		x0, x1 = self.strip(a, b)
		base = np.zeros((h, x1 - x0, 4), np.float32)
		for oc, ox, nc, nx in pairs:
			if (oc, ox, nc, nx) not in moving:
				if cancelled():
					return None
				over(base, self.glyph(oc, ox), x0)
		out = []
		for i in range(1, frames):
			f = i / frames
			canvas = base.copy()
			# make room before a new digit grows; close up after an old one has gone
			start, span = (0.0, .4) if len(b) > len(a) else (.45, .55) if len(b) < len(a) else (0.0, .7)
			shift = float(_ease((f - start) / span))
			for oc, ox, nc, nx in moving:
				if cancelled():
					return None
				x = ox + (nx - ox) * shift
				if ':' in (oc, nc):
					over(canvas, self.render(_COLON + (x, TOP, 0, 0), x + COL / 2, self.COLON_REACH), x0)
				else:
					b4 = balls(oc, nc, f)
					over(canvas, self.render(b4 + (x, TOP, 0, 0), x + 27.5, self.DIGIT_REACH), x0)
			out.append(toBytes(canvas))
		final = self.still(b, cancelled)
		if final is None:
			return None
		out.append(toBytes(final[:, x0:x1]))
		return x0, out
