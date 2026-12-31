"""Glass card faces: a frosted or "liquid" pane over the dashboard's ground.

Qt-free (numpy only). A card face is built from the ground behind it, once per card size, position and ground, and
then drawn as one image, so a frame costs a blit. Only the ground is behind a card: other cards and graphs are not
blurred into it. Every size is a share of the card's shorter side, so a face looks the same on any display.

``frost`` blurs the ground, tints it and adds a rim and a sheen. ``liquid`` is Apple's liquid glass: a clear middle and a
rounded bevel at the rim that bends the ground through it by Snell's law, red, green and blue a little apart, with a thin
lit rim and a reflection of what is just outside (see `_liquid`).
"""
from __future__ import annotations

import dataclasses
import functools
import threading
from collections import OrderedDict
import math
import os
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from LevityDash.lib import native

__all__ = ('Glass', 'decode', 'render', 'STYLES')

STYLES = ('frost', 'liquid')

#: What liquid glass starts from where its mapping says nothing.
#: How far the haze leans to the light's colour (the rest stays the plain grey Neal picked, 12-06).
HAZE_COLOR = 0.35
#: `look: apple`: Snell refraction through a thin bevel (a 12th of the short side), clear, with the corners continuous
#: (squircle, the border's default), as Apple's glass is cut. Anything the mapping also sets wins.
APPLE = {'depth': 0.12, 'bend': 1.0, 'dispersion': 0.5, 'tintAmount': 0.08, 'haze': 0.12, 'blur': 0.003, 'shine': 0.8}
LIQUID = {'tint': (1.0, 1.0, 1.0), 'tintAmount': 0.22, 'blur': 0.003, 'haze': 0.5}


@dataclass(frozen=True)
class Glass:
	style: str = 'frost'
	tint: tuple[float, float, float] = (0.04, 0.07, 0.13)   # what the pane is stained with
	tintAmount: float = 0.20                                  # 0 clear .. 1 solid tint
	blur: float = 0.045                                       # share of the short side (the blur radius)
	refraction: float = 0.20                                  # share of the short side the rim pushes the ground inward (liquid)
	shine: float = 1.0                                        # strength of the rim and sheen
	depth: float = 0.35                                       # liquid: width of the bevel that bends, share of the short side
	bend: float = 1.0                                         # liquid: how hard the rim pulls, 0 to 1 (1 the most it can without folding)
	dispersion: float = 0.6                                   # liquid: how much further red bends than blue
	middleDispersion: float = 1.0                             # liquid: the colour split across the flat middle (each colour magnified a little differently), 1 as it was, 0 none, 2 twice
	saturate: float = 1.5                                     # liquid: colour boost of what shows through, as Apple's glass does
	zoom: float = 1.06                                         # liquid: over 1 the whole pane magnifies a little, as a lens
	light: tuple[float, float] = (-0.672, -0.740)              # screen direction toward the light (y down); the rim facing it shines. Set from the sun by the card
	color: tuple[float, float, float] = (1.0, 1.0, 1.0)       # the sky's light (`light.sky`): the rim shines in it and the haze leans to it
	haze: float = 0.0                                         # liquid: milky haze, thickest at the rim and the top, fading to clear inside
	edge: Any = 'squircle'                                    # liquid: the bevel's cross-section (`decodeEdge`): a name, a superellipse exponent or a tuple of (x, h) points
	blurRim: float = 0.0                                      # GPU only: extra blur toward the rim (0 flat, as before; 1 about 5% of the short side more at the rim)
	blurFalloff: float = 0.15                                 # GPU only: how far in from the rim the extra blur and the fill rim reach, share of the short side
	fill: float = 0.35                                        # GPU only (liquid): the fill rim, softer and wider than the key rim, on the sides away from the light, in `color`; share of the key's strength (0 off)
	vibrancy: float = 0.0                                     # GPU only: 0..1 luma/chroma split of the backdrop: richer colour, the same brightness (0 off)
	edgeBleed: float = 0.0                                    # GPU only: 0..1 colour of the backdrop just outside the pane bleeds into the rim (0 off)
	even: float = 0.0                                         # 0..1 how evenly the rim is lit all round: 0 one-sided key light (clear sun), 1 the same everywhere (haze, cloud)
	rain: Any = field(default=None, compare=False)            # rain on the pane (`lib/ui/rainglass.py`): None, 'auto' (the live rain rate) or a fixed 0..1; not part of the face
	ice: Any = field(default=None, compare=False)             # window frost, Qt Quick glass only (`lib/ui/dewfrost.py`): None, 'auto' (the weather) or a fixed 0..1; not part of the face. (`frost` is a style.)
	dew: Any = field(default=None, compare=False)             # morning dew, Qt Quick glass only (`lib/ui/dewfrost.py`): None, 'auto' (the weather) or a fixed 0..1; not part of the face

	def key(self) -> tuple:
		return (self.style, self.tint, self.tintAmount, self.blur, self.refraction, self.shine, self.depth, self.bend, self.dispersion, self.saturate, self.zoom, self.haze, self.light, self.color, self.middleDispersion, self.edge, self.blurRim, self.blurFalloff, self.fill, self.vibrancy, self.edgeBleed, self.even)


SNELL_INDEX = 1.5   # glass
SNELL_BASE = 0.3    # the slab under the bevel, in bevel widths
SNELL_LUT = 257


def snellProfile(n: int = SNELL_LUT, index: float = SNELL_INDEX, base: float = SNELL_BASE, edge: Any = 'squircle') -> np.ndarray:
	"""How far a ray that goes straight down through the bevel lands from where it went in, in bevel widths, at `n`
	steps from the rim (0) to the flat (1).

	The bevel's height is a convex squircle by default, h(x) = (1 - (1 - x)^4)^(1/4) (the surface Apple's glass is drawn with, and
	kube.io's), as high as it is wide; `edge` picks another cross-section (`decodeEdge`). The ray meets the surface at angle a = atan(h'(x)) to the normal, enters glass of
	`index` and bends to b = asin(sin a / index); it then runs through the glass under that point, `base + h(x)` thick,
	and leaves `tan(a - b)` of that to the side, toward the middle. It is steepest at the rim and nil on the flat,
	with no fitted curve: the refraction follows from the shape and the index."""
	edge = decodeEdge(edge)
	x = np.linspace(0.0, 1.0, n)
	u = 1.0 - x
	if edge == 'squircle':
		with np.errstate(divide='ignore', invalid='ignore'):
			slope = u**3 * (1.0 - u**4) ** -.75
		height = (1.0 - u**4) ** .25
	else:
		height, slope = _edgeShape(edge, x)
	a = np.arctan(np.nan_to_num(slope, posinf=1e9))
	b = np.arcsin(np.sin(a) / index)
	return (np.tan(a - b) * (base + height)).astype(np.float64)


#: Named bevel cross-sections: a superellipse exponent, or one of the curves below. x runs 0 at the rim to 1 at the flat, h is the height.
EDGES: dict[str, Any] = {
	'squircle': 4.0,   # the default: steep at the rim, then an even roll onto the flat
	'soft': 3.0,       # a gentler squircle
	'circle': 2.0,     # a quarter circle
	'chamfer': 'chamfer',   # a straight ramp, then flat: `CHAMFER_WIDTH` of the bevel at `CHAMFER_ANGLE` degrees (a mapping sets both)
	'ogee': 'ogee',    # an S: lies flat at the rim, steepens, flattens again (smoothstep)
	'lip': ((0.0, 0.0), (0.12, 0.45), (0.4, 0.62), (1.0, 1.0)),   # a quick step at the rim, then a long shallow ramp
}
EDGE_GRID = 4097
EDGE_MAX_HEIGHT = 10.0   # an edge's `height`, in bevel widths
CHAMFER_WIDTH = 0.35   # the share of the bevel the ramp covers; the rest is flat
CHAMFER_ANGLE = 45.0   # degrees from the flat


def _chamfer(value: Any) -> Any:
	"""A chamfer's decoded form: the name ``'chamfer'`` for the defaults, else ``('chamfer', width, angle)``. `value` is a
	mapping ``{shape: chamfer, width, angle}`` or an already decoded/listed ``('chamfer', width, angle)``."""
	if isinstance(value, dict):
		unknown = set(value) - {'shape', 'width', 'angle', 'height'}
		if unknown:
			raise ValueError(f'glass chamfer takes shape, width, angle and height, not {", ".join(sorted(map(str, unknown)))}')
		if 'angle' in value and 'height' in value:
			raise ValueError('glass chamfer takes an angle or a height, not both (height = width * tan(angle))')
		width, angle = value.get('width', CHAMFER_WIDTH), value.get('angle', CHAMFER_ANGLE)
		if 'height' in value:
			height = value['height']
			if isinstance(height, (bool, str)) or not isinstance(height, (int, float)) or not math.isfinite(height) or height <= 0:
				raise ValueError(f'glass chamfer height must be a number above 0, not {height!r}')
			if isinstance(width, (bool, str)) or not isinstance(width, (int, float)) or not math.isfinite(width) or width <= 0:
				raise ValueError(f'glass chamfer width must be above 0 and at most 1 (the share of the bevel), not {width!r}')
			angle = math.degrees(math.atan2(height, width))
	else:
		if len(value) != 3:
			raise ValueError(f'glass chamfer is (chamfer, width, angle), not {value!r}')
		width, angle = value[1], value[2]
	for label, number in (('width', width), ('angle', angle)):
		if isinstance(number, (bool, str)) or not isinstance(number, (int, float)) or not math.isfinite(number):
			raise ValueError(f'glass chamfer {label} must be a number, not {number!r}')
	width, angle = float(width), float(angle)
	if not 0.0 < width <= 1.0:
		raise ValueError(f'glass chamfer width must be above 0 and at most 1 (the share of the bevel), not {width!r}')
	if not 0.0 < angle < 90.0:
		raise ValueError(f'glass chamfer angle must be between 0 and 90 degrees, not {angle!r}')
	return 'chamfer' if (width, angle) == (CHAMFER_WIDTH, CHAMFER_ANGLE) else ('chamfer', width, angle)


def _number(value: Any, label: str, low: float, high: float, lowOpen: bool = True) -> float:
	if isinstance(value, (bool, str)) or not isinstance(value, (int, float)) or not math.isfinite(value):
		raise ValueError(f'glass edge {label} must be a number, not {value!r}')
	if value > high or (value <= low if lowOpen else value < low):
		raise ValueError(f'glass edge {label} must be above {low:g} and at most {high:g}, not {value!r}')
	return float(value)


def _shaped(base: Any, width: Any, height: Any) -> Any:
	"""A base shape (a decoded name, exponent or points) compressed into the first `width` of the bevel and scaled to `height`:
	the base itself at width 1, height 1, else ``('shaped', base, width, height)``."""
	width, height = _number(width, 'width', 0.0, 1.0), _number(height, 'height', 0.0, EDGE_MAX_HEIGHT)
	return base if (width, height) == (1.0, 1.0) else ('shaped', base, width, height)


def _decodeMapping(value: dict) -> Any:
	shape = value.get('shape')
	name = shape.strip().casefold() if isinstance(shape, str) else None
	if name == 'chamfer':
		if 'points' in value:
			raise ValueError('glass edge points go with shape: custom, not chamfer')
		return _chamfer(value)
	unknown = set(value) - {'shape', 'width', 'height', 'points'}
	if unknown:
		raise ValueError(f'glass edge takes shape, width, height and points (angle is for chamfer), not {", ".join(sorted(map(str, unknown)))}')
	if 'points' in value or name == 'custom':
		if shape is not None and name != 'custom':
			raise ValueError(f'glass edge points go with shape: custom, not {shape!r}')
		if 'points' not in value or not isinstance(value['points'], (list, tuple)):
			raise ValueError('glass edge shape custom needs points: [[x, h], ...]')
		base = _decodeBase(value['points'])
	elif shape is None:
		raise ValueError(f'glass edge mapping needs a shape (a name, an exponent, chamfer or custom with points), not {value!r}')
	elif isinstance(shape, (list, tuple, dict)):
		raise ValueError(f'glass edge shape must be a name or an exponent, not {shape!r}')
	else:
		base = _decodeBase(shape)
	return _shaped(base, value.get('width', 1.0), value.get('height', 1.0))


def decodeEdge(value: Any) -> Any:
	"""A hashable edge: a name from `EDGES` (``squircle``, ``soft``, ``circle``, ``chamfer``, ``ogee``, ``lip``), a mapping
	``{shape: chamfer, width: 0.35, angle: 45}`` (the chamfer's ramp: `width` is the share of the bevel it covers, 0 to 1, the
	rest is flat at the ramp's top; `angle` its slope in degrees, above 0 and under 90; decoded as ``('chamfer', width, angle)``,
	or just ``'chamfer'`` at the defaults), a superellipse
	exponent n >= 1 (h = (1 - (1 - x)^n)^(1/n); 4 is the squircle, 2 a circle, 1 a ramp) or a list of ``[x, h]`` points from
	the rim to the flat, 0 to 1 each, joined by a monotone cubic through (0, 0) and (1, 1). Every edge also takes
	``{shape: <name | exponent | custom>, points: [[x, h], ...], width: 0..1, height: >0}``: the shape is squeezed into the first
	`width` of the bevel (the rest is flat) and made `height` bevel widths tall; width 1, height 1 is the plain shape (decoded as
	it is). A chamfer takes `angle` instead of `height` (height = width * tan(angle)). Raises ValueError otherwise."""
	if isinstance(value, str):
		name = value.strip().casefold()
		if name not in EDGES:
			raise ValueError(f'glass edge {value!r} is not one of {", ".join(EDGES)}, an exponent from 1 up or a list of [x, h] points')
		return name
	if isinstance(value, dict):
		return _decodeMapping(value)
	if isinstance(value, (list, tuple)) and value and isinstance(value[0], str):
		if value[0].strip().casefold() == 'chamfer':
			return _chamfer(value)
		if value[0].strip().casefold() == 'shaped' and len(value) == 4:
			return _shaped(_decodeBase(value[1]), value[2], value[3])
		raise ValueError(f'glass edge {value!r} is not one of {", ".join(EDGES)}, an exponent from 1 up or a list of [x, h] points')
	if isinstance(value, bool) or value is None:
		raise ValueError(f'glass edge {value!r} is not one of {", ".join(EDGES)}, an exponent from 1 up or a list of [x, h] points')
	if isinstance(value, (int, float)):
		number = float(value)
		if not math.isfinite(number) or number < 1.0:
			raise ValueError(f'glass edge exponent must be a number from 1 up, not {value!r}')
		return 'squircle' if number == 4.0 else number
	if isinstance(value, (list, tuple)):
		points = []
		for point in value:
			if not isinstance(point, (list, tuple)) or len(point) != 2 or any(isinstance(c, (bool, str)) for c in point):
				raise ValueError(f'glass edge points are [x, h] pairs, not {point!r}')
			x, h = float(point[0]), float(point[1])
			if not (0.0 <= x <= 1.0 and 0.0 <= h <= 1.0):
				raise ValueError(f'glass edge point {point!r} must have x and h between 0 and 1')
			points.append((x, h))
		if len(points) < 1:
			raise ValueError('glass edge needs at least one [x, h] point')
		points.sort()
		xs = [p[0] for p in points]
		if len(set(xs)) != len(xs):
			raise ValueError('glass edge points must have different x')
		if any(b[1] < a[1] for a, b in zip(points, points[1:])):
			raise ValueError('glass edge heights must not fall from the rim to the flat')
		points = [p for p in points if 0.0 < p[0] < 1.0]
		return ((0.0, 0.0), *points, (1.0, 1.0))
	raise ValueError(f'glass edge {value!r} is not one of {", ".join(EDGES)}, an exponent from 1 up or a list of [x, h] points')


def _decodeBase(value: Any) -> Any:
	if isinstance(value, dict) or (isinstance(value, (list, tuple)) and value and isinstance(value[0], str)):
		raise ValueError(f'glass edge shape must be a name, an exponent or points, not {value!r}')
	return decodeEdge(value)


def pchip(xs, ys, x) -> np.ndarray:
	"""Monotone piecewise cubic Hermite interpolation (Fritsch-Carlson, as scipy's PchipInterpolator) of the points (xs, ys) at x."""
	xs = np.asarray(xs, np.float64)
	ys = np.asarray(ys, np.float64)
	x = np.asarray(x, np.float64)
	h = np.diff(xs)
	delta = np.diff(ys) / h
	d = np.zeros_like(ys)
	if len(xs) == 2:
		d[:] = delta[0]
	else:
		for i in range(1, len(xs) - 1):
			if delta[i - 1] * delta[i] > 0:
				w1 = 2 * h[i] + h[i - 1]
				w2 = h[i] + 2 * h[i - 1]
				d[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])
		for end, (h0, h1, d0, d1) in ((0, (h[0], h[1], delta[0], delta[1])), (-1, (h[-1], h[-2], delta[-1], delta[-2]))):
			v = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
			if np.sign(v) != np.sign(d0):
				v = 0.0
			elif np.sign(d0) != np.sign(d1) and abs(v) > 3 * abs(d0):
				v = 3 * d0
			d[end] = v
	i = np.clip(np.searchsorted(xs, x, side='right') - 1, 0, len(xs) - 2)
	t = (x - xs[i]) / h[i]
	t2, t3 = t * t, t * t * t
	return ((2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * h[i] * d[i] + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * h[i] * d[i + 1])


def _edgeShape(edge: Any, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
	"""The bevel's height and slope at `x` for a decoded, non-default edge. Exponents are exact; curves are worked on a fine grid."""
	edge = EDGES.get(edge, edge) if isinstance(edge, str) else edge
	if isinstance(edge, tuple) and edge and edge[0] == 'shaped':
		_, base, width, height = edge
		inside = x < width
		t = np.where(inside, x / width, 1.0)
		h, slope = _edgeShape(base, t)
		return h * height, np.where(inside, slope * (height / width), 0.0)
	if isinstance(edge, float):
		u = 1.0 - x
		with np.errstate(divide='ignore', invalid='ignore'):
			slope = u ** (edge - 1.0) * (1.0 - u ** edge) ** (1.0 / edge - 1.0)
		return (1.0 - u ** edge) ** (1.0 / edge), slope
	if edge == 'chamfer' or (edge and edge[0] == 'chamfer'):
		# a ramp of `angle` over the first `width` of the bevel, flat after it. Heights are in bevel widths like x, so the slope is
		# tan(angle) and the top is width * tan(angle): under 1 for a shallow or short ramp, over it for a steep long one. The
		# slab under it stays `SNELL_BASE`, so a taller ramp is a thicker glass.
		width, angle = (CHAMFER_WIDTH, CHAMFER_ANGLE) if edge == 'chamfer' else edge[1:]
		rise = math.tan(math.radians(angle))
		return np.minimum(x, width) * rise, np.where(x < width, rise, 0.0)
	grid = np.linspace(0.0, 1.0, EDGE_GRID)
	if edge == 'ogee':
		fine = grid * grid * (3.0 - 2.0 * grid)
	else:
		fine = pchip([p[0] for p in edge], [p[1] for p in edge], grid)
	return np.interp(x, grid, fine), np.interp(x, grid, np.gradient(fine, grid))


def edgeHeight(edge: Any, x) -> np.ndarray:
	"""The bevel's height at `x` (0 rim .. 1 flat, in bevel widths) for any edge `decodeEdge` takes: what the Snell table is made from."""
	return _edgeShape(decodeEdge(edge), np.asarray(x, np.float64))[0]


@functools.lru_cache(maxsize=64)
def _edgeTable(edge: Any) -> np.ndarray:
	table = snellProfile(edge=edge)
	table.flags.writeable = False
	return table


def edgeTable(edge: Any = 'squircle') -> np.ndarray:
	"""The `SNELL_LUT` landing offsets for an edge (cached per edge; read only)."""
	return _edgeTable(decodeEdge(edge))


_SNELL = snellProfile()


def decode(value: Any) -> Glass | None:
	"""``frost``, ``liquid``, or a mapping with ``style`` and any of ``tint``, ``tint-amount``, ``blur``, ``refraction``, ``shine``. ``None``/``false``/``off`` is no glass.

	``blur-rim``, ``blur-falloff``, ``fill``, ``vibrancy`` and ``edge-bleed`` are read by the GPU tier only (`devtools/glass_gpu.py`);
	the CPU face ignores them, so it is unchanged."""
	if value in (None, False, 0, '', 'off', 'none', 'false'):
		return None
	if value is True:
		return Glass()
	if isinstance(value, str):
		value = {'style': value}
	if not isinstance(value, dict):
		raise ValueError(f'glass is frost, liquid or a mapping, not {value!r}')
	style = str(value.get('style', 'frost')).casefold()
	if style not in STYLES:
		raise ValueError(f'glass style {style!r} is not one of {", ".join(STYLES)}')
	# Liquid starts from Glisse's "clear" glass on a dark page (measured 12-05): barely frosted, washed with white (12% in its shader and 12% more from its CSS background).
	fields = dict(LIQUID) if style == 'liquid' else {}
	if style == 'liquid' and str(value.get('look', '')).casefold() == 'apple':
		fields.update(APPLE)
	if 'tint' in value:
		fields['tint'] = _rgb(value['tint'])
	for key, name in (('tint-amount', 'tintAmount'), ('blur', 'blur'), ('refraction', 'refraction'), ('shine', 'shine'),
			('depth', 'depth'), ('bend', 'bend'), ('dispersion', 'dispersion'), ('middle-dispersion', 'middleDispersion'), ('saturate', 'saturate'), ('zoom', 'zoom'), ('haze', 'haze'),
			('blur-rim', 'blurRim'), ('blur-falloff', 'blurFalloff'), ('fill', 'fill'), ('vibrancy', 'vibrancy'), ('edge-bleed', 'edgeBleed')):
		if key in value:
			number = float(value[key])
			if number < 0:
				raise ValueError(f'glass {key} cannot be negative')
			fields[name] = number
	if 'edge' in value:
		fields['edge'] = decodeEdge(value['edge'])
	if value.get('rain') not in (None, False, 'off', 'none'):
		rain = value['rain']
		if rain is True or str(rain).casefold() == 'auto':
			fields['rain'] = 'auto'
		else:
			number = float(rain)
			if not 0 <= number <= 1:
				raise ValueError('glass rain is auto or a number from 0 to 1')
			fields['rain'] = number
	if value.get('ice') not in (None, False, 'off', 'none'):
		ice = value['ice']
		if ice is True or str(ice).casefold() == 'auto':
			fields['ice'] = 'auto'
		else:
			number = float(ice)
			if not 0 <= number <= 1:
				raise ValueError('glass ice is auto or a number from 0 to 1')
			fields['ice'] = number
	if value.get('dew') not in (None, False, 'off', 'none'):
		dew = value['dew']
		if dew is True or str(dew).casefold() == 'auto':
			fields['dew'] = 'auto'
		else:
			number = float(dew)
			if not 0 <= number <= 1:
				raise ValueError('glass dew is auto or a number from 0 to 1')
			fields['dew'] = number
	if style == 'liquid' and 'refraction' in fields and 'bend' not in fields:
		# The old knob, how far in the rim reached as a share of the short side, as the bevel's own bend.
		fields['bend'] = fields['refraction'] / fields.get('depth', Glass.depth)
	return Glass(style=style, **fields)


def _rgb(value) -> tuple[float, float, float]:
	if isinstance(value, str):
		text = value.lstrip('#')
		if len(text) in (3, 4):
			text = ''.join(c * 2 for c in text)
		return tuple(int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))
	r, g, b = (float(x) for x in list(value)[:3])
	return (r, g, b) if max(r, g, b) <= 1 else (r / 255, g / 255, b / 255)


def boxBlur(a: np.ndarray, radius: float) -> np.ndarray:
	"""Three passes of a separable box blur (close to a Gaussian), edges clamped.

	`scipy.ndimage.uniform_filter1d` is the same running mean in C (3x faster than the cumulative sum this used to be,
	and the result is bit for bit the same float32)."""
	from scipy.ndimage import uniform_filter1d
	r = max(1, int(radius))
	if a.dtype == np.float32 and a.ndim in (2, 3):
		fast = native.boxBlur(a, r)  # the same running mean in C (None without the kernels)
		if fast is not None:
			return fast
	a = np.asarray(a, dtype=np.float32)
	for axis in (0, 1):
		for _ in range(3):
			a = uniform_filter1d(a, 2 * r + 1, axis=axis, mode='nearest')
	return a


_SDF: dict = {}


def roundedRectDistance(w: int, h: int, radius: float, squircle: bool = False) -> np.ndarray:
	"""Signed distance to a rounded rectangle (kept per shape, read-only: it depends on nothing else); see `_roundedRectDistance`."""
	key = (w, h, round(float(radius), 3), bool(squircle))
	hit = _SDF.get(key)
	if hit is None:
		hit = _roundedRectDistance(w, h, radius, squircle)
		hit.setflags(write=False)
		if len(_SDF) > 48:
			_SDF.clear()
		_SDF[key] = hit
	return hit


def _roundedRectDistance(w: int, h: int, radius: float, squircle: bool = False) -> np.ndarray:
	"""Signed distance to a rounded rectangle, negative inside. `squircle` swaps the circle at each corner for a flatter curve (about the shape of `corners.py`)."""
	if squircle:
		radius = min(radius*1.25, min(w, h)/2)
	ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
	xs += .5
	ys += .5
	qx = np.abs(xs - w / 2) - (w / 2 - radius)
	qy = np.abs(ys - h / 2) - (h / 2 - radius)
	ox, oy = np.maximum(qx, 0), np.maximum(qy, 0)
	outer = np.power(ox**4 + oy**4, .25) if squircle else np.hypot(ox, oy)
	return outer + np.minimum(np.maximum(qx, qy), 0) - radius


def _renderLocal(ground: np.ndarray, x: int, y: int, w: int, h: int, radius: float, glass: Glass, squircle: bool = False,
                 collect: Optional[dict] = None) -> np.ndarray:
	"""The face of a ``w`` by ``h`` card whose top left is at ``x, y`` on ``ground`` (H x W x 3 floats, 0..1). Returns H x W x 4 straight RGBA."""
	# This is the copy LevityDash carried before the standalone package; kept as the fallback when `borosilicate` is not
	# installed (or cannot represent a glass exactly, see `render`).
	short = min(w, h)
	rad = min(radius, short / 2)
	GH, GW = ground.shape[:2]
	tint = np.array(glass.tint, np.float32)
	sdf = roundedRectDistance(w, h, rad, squircle)
	mask = np.clip(.5 - sdf, 0, 1)[..., None]

	pad = int(.25 * short)
	x0, y0 = max(0, x - pad), max(0, y - pad)
	x1, y1 = min(GW, x + w + pad), min(GH, y + h + pad)
	big = np.zeros((h + 2 * pad, w + 2 * pad, 3), np.float32)  # the ground around the card, mirrored where the card nears the scene's edge
	sub = ground[y0:y1, x0:x1, :3]
	big[:] = np.pad(sub, ((y0 - (y - pad), (y + h + pad) - y1), (x0 - (x - pad), (x + w + pad) - x1), (0, 0)), mode='symmetric')
	oy = ox = pad
	inside = np.clip(-sdf, 0, 1e9)
	amount = glass.tintAmount

	if collect is not None:
		collect.update(ground=ground, big=big, sdf=sdf, mask=mask)

	if glass.style == 'frost':
		blurred = boxBlur(big, glass.blur * short)[oy:oy + h, ox:ox + w]  # liquid blurs its own way, so only frost pays for this
		out = blurred * (1 - amount) + tint * amount
		out = 1.12 * (out - .5) + .53
		rim = np.exp(-inside / (.008 * short))
		top = np.linspace(1, 0, h, dtype=np.float32)[:, None]
		out = out + (rim * (.18 + .30 * top) * glass.shine)[..., None]
	else:
		out = _liquid(big, pad, w, h, rad, sdf, glass, short, squircle, collect)
	return np.concatenate([np.clip(out, 0, 1), mask], axis=-1).astype(np.float32)


def _taps(shape, xs: np.ndarray, ys: np.ndarray):
	"""Where a picture of `shape` (H, W) is read at fractional points, edges clamped: the four neighbours' flat indices'
	first corner, the row stride and the two fractions. Worked out once for every plane read at the same points."""
	H, W = shape
	xs = np.clip(xs, 0, W - 1.001)
	ys = np.clip(ys, 0, H - 1.001)
	x0, y0 = xs.astype(np.int32), ys.astype(np.int32)
	return y0 * W + x0, W, xs - x0, ys - y0


def _gather(plane: np.ndarray, taps) -> np.ndarray:
	"""A contiguous H x W plane read at `_taps`, bilinear. (A flat `take` is several times quicker than fancy indexing
	a 3-D picture four times, and the arithmetic is the same.)"""
	i, stride, fx, fy = taps
	flat = plane.reshape(-1)
	top = flat.take(i) * (1 - fx) + flat.take(i + 1) * fx
	bottom = flat.take(i + stride) * (1 - fx) + flat.take(i + stride + 1) * fx
	return top * (1 - fy) + bottom * fy


#: Where the key light comes from (upper left) and its weaker echo (lower right), as unit vectors on screen.
KEY = np.array((-0.7071, -0.7071), np.float32)


_GEOMETRY: 'OrderedDict' = OrderedDict()   # shape key -> the arrays that depend on the card's shape only, least recently used first
_RIM: 'OrderedDict' = OrderedDict()        # (shape key, light, haze) -> the rim light, the one array that does
_GEOMETRY_LOCK = threading.RLock()         # faces are built on a worker thread and on the GUI thread's own paints
GEOMETRY_MAX_BYTES = 640 << 20             # shapes of every glass card of a 2x board (a 1200x800 card is ~100 MB there); least recently used go first
RIM_MAX_BYTES = 192 << 20                  # the sun moves, so a card makes a new rim light every few minutes: only the newest few are worth keeping
GEOMETRY_STATS = {'hits': 0, 'misses': 0, 'rim_hits': 0, 'rim_misses': 0}


def _bytes(entry) -> int:
	return sum(a.nbytes for a in entry if isinstance(a, np.ndarray))


def _remember(cache: 'OrderedDict', key, value, limit: int) -> None:
	"""Keep `value` as the newest of `cache`; drop the least recently used until the arrays fit `limit` (the newest always stays)."""
	cache[key] = value
	cache.move_to_end(key)
	total = sum(_bytes(e) if isinstance(e, tuple) else e.nbytes for e in cache.values())
	while len(cache) > 1 and total > limit:
		old = cache.popitem(last=False)[1]
		total -= _bytes(old) if isinstance(old, tuple) else old.nbytes


def _geometry(w, h, rad, squircle, depth, short, sdf, light=(-0.672, -0.740), even=0.0):
	"""Everything about a liquid face that depends only on the card's shape, not on the picture behind it: built once
	per (size, radius, corners, bevel) and kept, so a face rebuilt for a new sky only pays for the sampling. Only the
	rim light also depends on the sun's direction and the haze: it is kept apart, one array a light, so a moving sun
	does not copy the whole shape (the key held both until 12-27 and a 2x board filled gigabytes)."""
	lx, ly = light
	norm = math.hypot(lx, ly) or 1.0
	lx, ly = lx / norm, ly / norm
	shape = (w, h, round(rad, 2), squircle, round(depth, 2))
	with _GEOMETRY_LOCK:
		hit = _GEOMETRY.get(shape)
		if hit is not None:
			_GEOMETRY.move_to_end(shape)
			GEOMETRY_STATS['hits'] += 1
	if hit is None:
		GEOMETRY_STATS['misses'] += 1
		hit = _buildShape(w, h, rad, depth, sdf, shape)
		with _GEOMETRY_LOCK:
			_remember(_GEOMETRY, shape, hit, GEOMETRY_MAX_BYTES)
	fx1, fy1, turn, x, ox, oy, into, hairline, band, nx, ny = hit
	rimKey = (shape, round(lx, 2), round(ly, 2), round(even, 2))
	with _GEOMETRY_LOCK:
		rim = _RIM.get(rimKey)
		if rim is not None:
			_RIM.move_to_end(rimKey)
			GEOMETRY_STATS['rim_hits'] += 1
	if rim is None:
		GEOMETRY_STATS['rim_misses'] += 1
		# Specular light: a bright line hugging the rim, fading inward over a few pixels, brightest where the rim faces the
		# light (`light`, toward the sun on the screen; upper left by default) with a weaker echo opposite, as macOS lights
		# its glass.
		towards = nx * lx + ny * ly
		facing = np.maximum(towards, 0) ** 2 * .9 + np.maximum(-towards, 0) ** 2 * .35 + .12
		if even > 0:   # haze and cloud: no one side outshines the rest, the same total of light spread round the rim
			facing = facing * (1 - even) + .4 * even
		rim = (band * facing).astype(np.float32)
		rim.setflags(write=False)
		with _GEOMETRY_LOCK:
			_remember(_RIM, rimKey, rim, RIM_MAX_BYTES)
	fx = np.broadcast_to(fx1[None, :], (h, w))   # a view: these two are only a ramp each
	fy = np.broadcast_to(fy1[:, None], (h, w))
	return fx, fy, None, None, turn, x, ox, oy, into, rim, hairline


def _buildShape(w, h, rad, depth, sdf, shape):
	fx1 = (np.arange(w, dtype=np.float32) + .5 - w / 2)
	fy1 = (np.arange(h, dtype=np.float32) + .5 - h / 2)
	fx, fy = fx1[None, :], fy1[:, None]
	# The way in from the rim is the gradient of the smoothed bevel height: it turns smoothly through every corner,
	# where joining one side's normal to the corner's left a hard diagonal seam that the bend then folded like a crease.
	turn = min(max(rad, depth), min(w, h) / 2)
	qx, qy = np.abs(fx) - w / 2 + turn, np.abs(fy) - h / 2 + turn
	x = boxBlur(np.clip(-sdf / depth, 0, 1).astype(np.float32), max(1.5, depth * .22))  # the kink in the height map, smoothed
	gy, gx = np.gradient(-x)
	length = np.maximum(np.hypot(gx, gy), 1e-6)
	ox = (gx / length).astype(np.float32)
	oy = (gy / length).astype(np.float32)
	# A corner bends hardest; `into` is how far into a corner a pixel is.
	t = np.clip(np.minimum(qx, qy) / (.5 * turn), 0, 1)
	into = (t * t * (3 - 2 * t)).astype(np.float32)
	rx, ry = np.abs(fx) - w / 2 + rad, np.abs(fy) - h / 2 + rad
	inCorner = (rx > 0) & (ry > 0)
	rl = np.maximum(np.hypot(rx, ry), 1e-4)
	nx = np.where(inCorner, np.sign(fx) * rx / rl, np.where(rx > ry, np.sign(fx), 0)).astype(np.float32)
	ny = np.where(inCorner, np.sign(fy) * ry / rl, np.where(rx > ry, 0, np.sign(fy))).astype(np.float32)
	short = min(w, h)
	band = np.exp(np.minimum(sdf, 0) / max(1.5, .014 * short)).astype(np.float32)
	hairline = (np.clip(1 + sdf / 1.25, 0, 1) * (.08 + .13 * oy**2)).astype(np.float32)
	hit = (fx1, fy1, turn, x, ox, oy, into, hairline, band, nx, ny)
	for a in hit:
		if isinstance(a, np.ndarray):
			a.setflags(write=False)
	return hit


def _liquid(big, pad, w, h, rad, sdf, glass: Glass, short, squircle, collect: Optional[dict] = None):
	"""Liquid glass, as Apple's is built (after Glisse, github.com/0kzh/glisse, and liquid-dom,
	github.com/AndrewPrifer/liquid-dom, both MIT; the technique, not their code).

	A bevel `depth` wide runs round the rim, its height a convex squircle. A ray straight down through it is bent by
	Snell's law (index 1.5) and lands further in, most at the very rim, so the rim shows the ground from inside the
	card, squeezed; the flat middle shows the ground where it is, only softened a little. Red, green and blue each
	have their own index (`dispersion`), so the bent part fringes. What shows through is saturated, then lightly
	tinted. At the rim the glass also reflects what is just outside it where that is brighter than what it refracts,
	and catches a key light from the upper left and its echo from the lower right in a thin band."""
	depth = max(2.0, glass.depth * short)
	# The bevel reads a field whose corner radius is at least its own width. Inset contours of a rounded rectangle
	# lose their arc once the inset passes the corner radius, and every contour deeper than that is a sharp
	# rectangle: that corner is the diagonal crease the bend used to fold. With the radius kept at the bevel width
	# every contour stays an arc, and the slight blur removes the C0 kink where an arc meets a side.
	fx, fy, qx, qy, turn, x, ox, oy, into, rimLight, hairline = _geometry(w, h, rad, squircle, depth, short, sdf, glass.light, glass.even)
	soft = boxBlur(big, max(1.0, glass.blur * short * .5))
	zoom = max(.25, glass.zoom)
	if collect is None:
		fast = _liquidNative(big, soft, pad, w, h, sdf, glass, short, depth, zoom, (fx, fy, x, ox, oy, into, rimLight, hairline))
		if fast is not None:
			return fast
	# How far in the ground is drawn: a ray straight down through the squircle bevel, bent by Snell's law
	# (`snellProfile`), scaled by `bend`. The corners need no boost: the profile already bends them from both sides.
	pull = min(glass.bend, 1.0) * depth * np.interp(x, np.linspace(0, 1, SNELL_LUT), edgeTable(glass.edge)).astype(np.float32)
	channels = []
	# The bevel is the clear part of the pane and the flat middle is the frosted part: the magnified ground inside the
	# bevel is read from the sharp picture, and the frost fades in as the surface flattens out. Sampling the blurred
	# picture everywhere made a wide bevel look milky instead of like a lens.
	frost = x
	uvs = []
	for channel, k in enumerate((1.0, 0.0, -1.0)):
		# Each colour has its own magnification, so the flat middle fringes too, not only where the rim pulls.
		zk = zoom * (1.0 + .03 * glass.middleDispersion * glass.dispersion * k * (1.0 - into))
		cx, cy = pad + w / 2 + fx / zk - .5, pad + h / 2 + fy / zk - .5
		reach = pull * (1 + .08 * glass.dispersion * k * (1 - into))
		sx, sy = cx - ox * reach, cy - oy * reach
		uvs.append((sx / max(1, big.shape[1] - 1), sy / max(1, big.shape[0] - 1)))
		taps = _taps(big.shape[:2], sx, sy)  # the sharp and the blurred picture are read at the same points
		sharp = _gather(np.ascontiguousarray(big[..., channel]), taps)
		fuzzy = _gather(np.ascontiguousarray(soft[..., channel]), taps)
		channels.append(sharp * (1 - frost) + fuzzy * frost)
	out = np.stack(channels, axis=-1)
	if collect is not None:
		collect.update(bevel=x, pull=pull, red=channels[0], green=channels[1], blue=channels[2],
		               uv_red=np.stack([uvs[0][0], uvs[0][1], np.zeros_like(uvs[0][0])], -1),
		               uv_green=np.stack([uvs[1][0], uvs[1][1], np.zeros_like(uvs[1][0])], -1),
		               uv_blue=np.stack([uvs[2][0], uvs[2][1], np.zeros_like(uvs[2][0])], -1))
	grey = (out @ np.array((.2126, .7152, .0722), np.float32))[..., None]
	out = np.clip(grey + (out - grey) * glass.saturate, 0, 1)
	# Not one flat stain (Neal: "it just looks so uniform"): the bevel stays clearest so what it bends shows, the
	# colour is densest just inside it and thins only a little toward the middle, so the card keeps its own colour (Neal, 12-07), and the pane is lit a
	# little from the light's side and falls off away from it.
	inner = np.exp(np.minimum(sdf, 0) / (.18 * short))
	amount = glass.tintAmount * ((1 - x) * 0.85 + x * (0.85 + 0.15 * inner))
	out = out * (1 - amount[..., None]) + np.array(glass.tint, np.float32) * amount[..., None]
	lx, ly = glass.light
	norm = math.hypot(lx, ly) or 1.0
	side = (fx * lx + fy * ly) / (norm * .5 * math.hypot(w, h))  # -1 away from the light .. 1 toward it
	out = np.clip(out * (1 + .10 * side[..., None]) + .04 * np.maximum(side, 0)[..., None], 0, 1)
	if glass.haze > 0:
		# A milky haze over the flat middle and toward the top; the bevel keeps clear, so what it magnifies is not
		# washed out at the very place the eye is drawn to.
		top = np.clip(.5 - fy / h, 0, 1)
		# Light: the middle is frosted (blur) rather than whitened. A third of the old wash laid white over the whole
		# middle and read as a fuzzy white square (Neal, 12-06); now a faint veil, a little more toward the top.
		# Smoky (Neal, 12-06): "gray, just haze": an even grey veil, not white and no pattern.
		mist = (glass.haze * (.16 * x * x + .10 * top * x))[..., None]
		veil = .62 * (1 + (np.array(glass.color, np.float32) - 1) * HAZE_COLOR)
		out = out * (1 - mist) + veil * mist
	if glass.shine > 0:
		# Specular light (a bright line hugging the rim, brightest where it faces an upper-left key light) and a
		# hairline edge with a faint light along the top and bottom: both are geometry only, see `_geometry`.
		color = np.array(glass.color, np.float32)
		lit = np.clip(rimLight * glass.shine, 0, 1)[..., None]
		out = out * (1 - lit) + color * lit
		lit = (hairline * glass.shine)[..., None]
		out = out * (1 - lit) + color * lit
	if collect is not None:
		collect['face'] = out
	return out


_THREADS = max(1, min(4, (os.cpu_count() or 1)))
_POOL = None


def _pool():
	global _POOL
	if _POOL is None:
		from concurrent.futures import ThreadPoolExecutor
		_POOL = ThreadPoolExecutor(_THREADS, thread_name_prefix='glass')
	return _POOL


def _liquidNative(big, soft, pad, w, h, sdf, glass: Glass, short, depth, zoom, geometry):
	"""The rest of `_liquid` as one Rust call (`rust/liquidglass`) or C pass (`lib/native/kernels.c`, same formulas), or None without either."""
	rust = native.rust()
	library = None if rust is not None else native.lib()
	if rust is None and library is None:
		return None
	import ctypes
	f32 = ctypes.POINTER(ctypes.c_float)
	fx, fy, x, ox, oy, into, rimLight, hairline = geometry
	keep = [np.ascontiguousarray(a, dtype=np.float32) for a in (big, soft, fx, fy, x, ox, oy, into, sdf, rimLight, hairline)]
	params = np.array([depth, glass.bend, glass.dispersion, zoom, glass.saturate, glass.tintAmount, glass.haze, glass.shine, short,
	                   *glass.tint, *glass.color, *glass.light, HAZE_COLOR,
	                   float(SNELL_LUT), glass.middleDispersion, *edgeTable(glass.edge)], dtype=np.float64)
	if rust is not None:
		# One call: rayon spreads the rows over every core and the GIL is released for the whole of it.
		return rust.liquid_face(keep[0], keep[1], pad, *keep[2:], params)
	out = np.empty((h, w, 3), np.float32)
	ptr = lambda a: a.ctypes.data_as(f32)
	bigPix, softPix = keep[0], keep[1]
	args = (w, h, pad, bigPix.shape[1], bigPix.shape[0], ptr(bigPix), ptr(softPix), *[ptr(a) for a in keep[2:]],
	        params.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), ptr(out))
	# Row bands on several threads: the call drops the GIL, and every pixel is independent of the others.
	bands = max(1, min(_THREADS, h // 48))
	if bands == 1:
		library.glass_liquid(*args, ctypes.c_long(0), ctypes.c_long(h))
	else:
		edges = [h * k // bands for k in range(bands + 1)]
		list(_pool().map(lambda k: library.glass_liquid(*args, ctypes.c_long(edges[k]), ctypes.c_long(edges[k + 1])), range(bands)))
	return out

native.warm()  # compile the C kernels on a background thread now, so the first face does not wait for it


#: The standalone package (`pip install borosilicate`, the optional `glass` extra) carries the CPU face renderer now.
#: When it is installed `model.render` builds the faces; `Glass`, `decode` and the tables stay here so LevityDash's
#: `rain`, `ice`, `even` and `look: apple` keep working. Without the package (or a field its model lacks) the copy above
#: paints, so LevityDash works either way.
_PACKAGE = False        # False = not tried yet, None = unavailable, else `borosilicate.model`
_PACKAGE_LOCK = threading.Lock()


def _packageEnabled() -> bool:
	return os.environ.get('LEVITY_GLASS_PACKAGE', '1').lower() not in ('0', 'false', 'off', 'no')


def _packageModel():
	global _PACKAGE
	if _PACKAGE is False:
		with _PACKAGE_LOCK:
			if _PACKAGE is False:
				try:
					if not _packageEnabled():
						_PACKAGE = None
					else:
						from borosilicate import model as packageModel
						_PACKAGE = packageModel
				except Exception:  # noqa: BLE001 - an optional package must never stop a face
					_PACKAGE = None
	return _PACKAGE


def backend() -> str:
	"""Which code builds the CPU face: ``'borosilicate'`` when the package is installed, else ``'local'``."""
	return 'borosilicate' if _packageModel() is not None else 'local'


def _renderPackage(ground: np.ndarray, x: int, y: int, w: int, h: int, radius: float, glass: Glass,
                   squircle: bool = False, collect: Optional[dict] = None) -> Optional[np.ndarray]:
	"""The face through the installed `borosilicate` package, or None when its model cannot reproduce this glass."""
	model = _packageModel()
	if model is None:
		return None
	# Older package models have no `even` (rim evenness under haze and cloud) and always treat a radius of half the short
	# side as a circle, ignoring `squircle`; those faces stay on the local copy so the dashboard keeps its exact look.
	if not hasattr(model.Glass, 'even') and glass.even != 0:
		return None
	if squircle and radius >= min(w, h) / 2:
		return None
	names = {f.name for f in dataclasses.fields(model.Glass)}
	values = {name: getattr(glass, name) for name in names if hasattr(glass, name)}
	try:
		pane = model.Glass(**values)
	except TypeError:  # a package model field LevityDash does not have yet
		return None
	return model.render(ground, x, y, w, h, radius, pane, squircle, collect)


def render(ground: np.ndarray, x: int, y: int, w: int, h: int, radius: float, glass: Glass, squircle: bool = False,
           collect: Optional[dict] = None) -> np.ndarray:
	"""The face of a ``w`` by ``h`` card whose top left is at ``x, y`` on ``ground`` (H x W x 3 floats, 0..1). Returns H x W x 4 straight RGBA."""
	face = _renderPackage(ground, x, y, w, h, radius, glass, squircle, collect)
	if face is not None:
		return face
	return _renderLocal(ground, x, y, w, h, radius, glass, squircle, collect)
