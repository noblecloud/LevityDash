"""Glass card faces: a frosted or "liquid" pane over the dashboard's ground.

Qt-free (numpy only). A card face is built from the ground behind it, once per card size, position and ground, and
then drawn as one image, so a frame costs a blit. Only the ground is behind a card: other cards and graphs are not
blurred into it. Every size is a share of the card's shorter side, so a face looks the same on any display.

``frost`` blurs the ground, tints it and adds a rim and a sheen. ``liquid`` is Apple's liquid glass: a clear middle and a
rounded bevel at the rim that bends the ground through it by Snell's law, red, green and blue a little apart, with a thin
lit rim and a reflection of what is just outside (see `_liquid`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

__all__ = ('Glass', 'decode', 'render', 'STYLES')

STYLES = ('frost', 'liquid')


@dataclass(frozen=True)
class Glass:
	style: str = 'frost'
	tint: tuple[float, float, float] = (0.04, 0.07, 0.13)   # what the pane is stained with
	tintAmount: float = 0.20                                  # 0 clear .. 1 solid tint
	blur: float = 0.045                                       # share of the short side (the blur radius)
	refraction: float = 0.20                                  # share of the short side the rim pushes the ground inward (liquid)
	shine: float = 1.0                                        # strength of the rim and sheen
	depth: float = 0.16                                       # liquid: width of the bevel that bends, share of the short side
	bend: float = 0.8                                         # liquid: how far the very rim reaches inward, times the bevel width
	dispersion: float = 0.5                                   # liquid: how much further red bends than blue
	saturate: float = 1.5                                     # liquid: colour boost of what shows through, as Apple's glass does
	zoom: float = 1.0                                         # liquid: under 1 the middle shows a little more than it covers

	def key(self) -> tuple:
		return (self.style, self.tint, self.tintAmount, self.blur, self.refraction, self.shine, self.depth, self.bend, self.dispersion, self.saturate, self.zoom)


def decode(value: Any) -> Glass | None:
	"""``frost``, ``liquid``, or a mapping with ``style`` and any of ``tint``, ``tint-amount``, ``blur``, ``refraction``, ``shine``. ``None``/``false``/``off`` is no glass."""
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
	fields = {}
	if 'tint' in value:
		fields['tint'] = _rgb(value['tint'])
	for key, name in (('tint-amount', 'tintAmount'), ('blur', 'blur'), ('refraction', 'refraction'), ('shine', 'shine'),
			('depth', 'depth'), ('bend', 'bend'), ('dispersion', 'dispersion'), ('saturate', 'saturate'), ('zoom', 'zoom')):
		if key in value:
			number = float(value[key])
			if number < 0:
				raise ValueError(f'glass {key} cannot be negative')
			fields[name] = number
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
	"""Three passes of a separable box blur (close to a Gaussian), edges clamped."""
	r = max(1, int(radius))
	for axis in (0, 1):
		for _ in range(3):
			pad = [(0, 0)] * a.ndim
			pad[axis] = (r + 1, r)
			total = np.cumsum(np.pad(a, pad, mode='edge'), axis=axis, dtype=np.float64)
			n = a.shape[axis]
			a = ((np.take(total, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis) - np.take(total, np.arange(0, n), axis=axis)) / (2 * r + 1)).astype(np.float32)
	return a


def roundedRectDistance(w: int, h: int, radius: float, squircle: bool = False) -> np.ndarray:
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


def render(ground: np.ndarray, x: int, y: int, w: int, h: int, radius: float, glass: Glass, squircle: bool = False) -> np.ndarray:
	"""The face of a ``w`` by ``h`` card whose top left is at ``x, y`` on ``ground`` (H x W x 3 floats, 0..1). Returns H x W x 4 straight RGBA."""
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
	blurred = boxBlur(big, glass.blur * short)[oy:oy + h, ox:ox + w]
	inside = np.clip(-sdf, 0, 1e9)
	amount = glass.tintAmount

	if glass.style == 'frost':
		out = blurred * (1 - amount) + tint * amount
		out = 1.12 * (out - .5) + .53
		rim = np.exp(-inside / (.008 * short))
		top = np.linspace(1, 0, h, dtype=np.float32)[:, None]
		out = out + (rim * (.18 + .30 * top) * glass.shine)[..., None]
	else:
		out = _liquid(big, pad, w, h, rad, sdf, glass, short, squircle)
	return np.concatenate([np.clip(out, 0, 1), mask], axis=-1).astype(np.float32)


def _bilinear(image: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
	"""`image` read at fractional points, edges clamped."""
	H, W = image.shape[:2]
	xs = np.clip(xs, 0, W - 1.001)
	ys = np.clip(ys, 0, H - 1.001)
	x0, y0 = xs.astype(np.int32), ys.astype(np.int32)
	fx, fy = (xs - x0)[..., None], (ys - y0)[..., None]
	top = image[y0, x0] * (1 - fx) + image[y0, x0 + 1] * fx
	bottom = image[y0 + 1, x0] * (1 - fx) + image[y0 + 1, x0 + 1] * fx
	return top * (1 - fy) + bottom * fy


#: Where the key light comes from (upper left) and its weaker echo (lower right), as unit vectors on screen.
KEY = np.array((-0.7071, -0.7071), np.float32)


def _profile(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
	"""The bevel's height (0 at the rim, 1 where it meets the flat) and its slope, a convex squircle (after liquid-dom, MIT)."""
	u = 1 - np.clip(x, 0, 1)
	inside = np.maximum(1 - u**4, 1e-4)
	return np.sqrt(inside), 2 * u**3 / np.sqrt(inside)


def _bendOf(x: np.ndarray, ior: float, base: float) -> np.ndarray:
	"""How far in a ray straight down lands after passing through the bevel at `x` (0 rim .. 1 flat), in bevel widths:
	Snell's law over the profile's slope, times how much glass is under it."""
	height, slope = _profile(x)
	incident = np.arctan(slope)
	refracted = np.arcsin(np.clip(np.sin(incident) / max(ior, 1.0001), -1, 1))
	return np.tan(incident - refracted) * (base + height)


def _liquid(big, pad, w, h, rad, sdf, glass: Glass, short, squircle):
	"""Liquid glass, as Apple's is built (after Glisse, github.com/0kzh/glisse, and liquid-dom,
	github.com/AndrewPrifer/liquid-dom, both MIT; the technique, not their code).

	A bevel `depth` wide runs round the rim, its height a convex squircle. A ray straight down through it is bent by
	Snell's law (index 1.5) and lands further in, most at the very rim, so the rim shows the ground from inside the
	card, squeezed; the flat middle shows the ground where it is, only softened a little. Red, green and blue each
	have their own index (`dispersion`), so the bent part fringes. What shows through is saturated, then lightly
	tinted. At the rim the glass also reflects what is just outside it where that is brighter than what it refracts,
	and catches a key light from the upper left and its echo from the lower right in a thin band."""
	depth = max(2.0, glass.depth * short)
	soft = boxBlur(big, max(1.0, glass.blur * short * .5))
	ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
	fx, fy = xs + .5 - w / 2, ys + .5 - h / 2
	# The way in from the rim, turned smoothly round each corner (one at least as round as the bevel is wide), so
	# the bend has no crease where two sides meet.
	turn = min(max(rad, depth), min(w, h) / 2)
	qx, qy = np.abs(fx) - w / 2 + turn, np.abs(fy) - h / 2 + turn
	corner = (qx > 0) & (qy > 0)
	e = 4.0 if squircle else 2.0
	cqx, cqy = np.maximum(qx, 1e-4), np.maximum(qy, 1e-4)
	most = np.maximum(cqx, cqy)
	tx, ty = (cqx / most) ** (e - 1), (cqy / most) ** (e - 1)
	length = np.hypot(tx, ty)
	ox = np.where(corner, np.sign(fx) * tx / length, np.where(qx > qy, np.sign(fx), 0)).astype(np.float32)
	oy = np.where(corner, np.sign(fy) * ty / length, np.where(qx > qy, 0, np.sign(fy))).astype(np.float32)
	x = np.clip(-sdf / depth, 0, 1)
	zoom = max(.25, glass.zoom)
	cx, cy = pad + w / 2 + fx / zoom - .5, pad + h / 2 + fy / zoom - .5
	ior, spread = 1.5, .06 * glass.dispersion
	norm = float(_bendOf(np.array([.004]), ior, .35)[0])
	channels = []
	for channel, index in enumerate((ior + spread, ior, ior - spread)):
		pull = _bendOf(x, index, .35) / norm * glass.bend * depth
		channels.append(_bilinear(soft[..., channel:channel + 1], cx - ox * pull, cy - oy * pull)[..., 0])
	out = np.stack(channels, axis=-1)
	grey = (out @ np.array((.2126, .7152, .0722), np.float32))[..., None]
	out = np.clip(grey + (out - grey) * glass.saturate, 0, 1)
	amount = glass.tintAmount
	out = out * (1 - amount) + np.array(glass.tint, np.float32) * amount
	if glass.shine > 0:
		band = max(1.5, .012 * short)                               # the lit rim's width
		inward = np.clip(-sdf, 0, None)
		rim = np.clip(1 - (inward - band) / 1.0, 0, 1) * np.clip(.5 - sdf, 0, 1)
		# A reflection of the ground just outside the rim, shown where it is bright and what is refracted is dark.
		reflected = _bilinear(soft, pad + xs + ox * .04 * short, pad + ys + oy * .04 * short)
		luma = np.array((.2126, .7152, .0722), np.float32)
		presence = np.clip((reflected @ luma - .2) / .65, 0, 1)
		accept = 1 - np.clip((out @ luma - .35) / .5, 0, 1)
		facing = ox * KEY[0] + oy * KEY[1]
		progress = np.clip(inward / band, 0, 1)
		strength = np.clip(np.maximum(facing, 0) ** 2 * (.9 - .5 * progress**2) + np.maximum(-facing, 0) ** 2 * (.45 - .3 * progress**2), 0, 1) * rim * glass.shine
		edge = (strength * presence * accept)[..., None]
		out = out * (1 - edge) + reflected * edge
		out = out + (strength * .6)[..., None]
		# A faint sheen inside the whole bevel, brightest facing the light: the glass has thickness.
		sheen = (1 - x) ** 2 * np.maximum(facing, 0) * .10 * glass.shine
		out = out + sheen[..., None]
	return out
