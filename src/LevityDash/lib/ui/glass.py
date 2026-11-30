"""Glass card faces: a frosted or "liquid" pane over the dashboard's ground.

Qt-free (numpy only). A card face is built from the ground behind it, once per card size, position and ground, and
then drawn as one image, so a frame costs a blit. Only the ground is behind a card: other cards and graphs are not
blurred into it. Every size is a share of the card's shorter side, so a face looks the same on any display.

``frost`` blurs the ground, tints it and adds a rim and a sheen. ``liquid`` adds a lens at the edge: the ground bends
inward, red, green and blue part a little, and a highlight runs along the rim, lit from the top left.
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
	tintAmount: float = 0.26                                  # 0 clear .. 1 solid tint
	blur: float = 0.045                                       # share of the short side (the blur radius)
	refraction: float = 0.20                                  # share of the short side the rim pushes the ground inward (liquid)
	shine: float = 1.0                                        # strength of the rim and sheen

	def key(self) -> tuple:
		return (self.style, self.tint, self.tintAmount, self.blur, self.refraction, self.shine)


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
	for key, name in (('tint-amount', 'tintAmount'), ('blur', 'blur'), ('refraction', 'refraction'), ('shine', 'shine')):
		if key in value:
			number = float(value[key])
			if number < 0:
				raise ValueError(f'glass {key} cannot be negative')
			fields[name] = number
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
	big = np.zeros((h + 2 * pad, w + 2 * pad, 3), np.float32)  # the ground around the card, edge-extended where the card nears the scene's edge
	sub = ground[y0:y1, x0:x1, :3]
	big[:] = np.pad(sub, ((y0 - (y - pad), (y + h + pad) - y1), (x0 - (x - pad), (x + w + pad) - x1), (0, 0)), mode='edge')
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
		band = max(1.0, .22 * short)
		depth = np.clip(inside, 0, band) / band
		gy, gx = np.gradient(sdf)
		length = np.hypot(gx, gy) + 1e-6
		nx, ny = gx / length, gy / length
		push = (1 - depth) ** 2.2 * glass.refraction * short
		ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
		lens = boxBlur(big, .012 * short)[oy:oy + h, ox:ox + w]
		out = np.empty((h, w, 3), np.float32)
		for channel, spread in enumerate((1.06, 1.0, 0.94)):
			sx = np.clip(xs - nx * push * spread, 0, w - 1).astype(np.int32)
			sy = np.clip(ys - ny * push * spread, 0, h - 1).astype(np.int32)
			out[..., channel] = lens[sy, sx, channel]
		soft = np.clip(depth * 1.6, 0, 1)[..., None] * .55
		out = out * (1 - soft) + blurred * soft
		out = out * (1 - amount * .55) + tint * (amount * .55)
		light = np.cos(np.arctan2(-ny, -nx) - math.radians(-135)) * .5 + .5
		out = out + (np.exp(-inside / (.012 * short)) * (.25 + .75 * light ** 3) * .55 * glass.shine)[..., None]
	return np.concatenate([np.clip(out, 0, 1), mask], axis=-1)
