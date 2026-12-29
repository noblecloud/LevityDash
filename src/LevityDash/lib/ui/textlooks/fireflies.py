"""Fireflies (or fairies) hovering round the letters: the still half of the `fireflies` look.

This look is an overlay (`overlay = True`): it never replaces the letters or the look under it. What moves is drawn
by a small item (`frontends/PySide/fireflies.py`, `FireflyField`) from the picture this module makes once per size and
light, so moving a firefly never remakes a picture.

The picture holds what does not move:
  - a row of **sprites** at its top left: a soft warm disc with a bright core and a faint halo, in four sizes (or, for
    `style: fairy`, three wing frames of the same glow), premultiplied, each about `size` of the text's height across;
  - the **habitat**: the letters' outline and a margin round it (`-0.02 < canvas.distance < HABITAT`), more likely on
    the side away from the light. `extras['homes']` lists the home points in picture pixels, spread out, on a seed
    that stays the same for the same label.
`render` returns `(rgba, extras)`: the picture, and `extras = {'homes', 'cell', 'frames', 'style', 'count'}`.
"""
from __future__ import annotations

import math

import numpy as np

from . import over, smoothstep

#: An overlay draws over the letters and whatever look is under it; it does not replace them.
overlay = True

#: How far the picture reaches past the letters: a home lies within `HABITAT` of the outline, a firefly wanders up
#: to `drift` (0.25 by default) from there and a sprite is half a cell, so a default one stays inside this.
REACH = (0.45, 0.45, 0.45, 0.45)

#: The band around the outline homes are taken from, as a share of the text's height.
HABITAT = 0.10
#: Most dots one item gets (`count` per square text-height is capped here).
MAX_DOTS = 40
#: Home points a picture offers: the board cap is 120, one item's 40, so every dot can have its own.
HOMES = 48
#: A sprite cell is this many `size` across.
SPAN = 2.0
#: The four firefly sprites, as shares of the cell.
VARIANTS = (0.66, 0.80, 0.92, 1.0)
#: The three wing frames of a fairy, as the tilt of its wings from straight up (radians).
WINGS = (-0.20, 0.42, 0.95)
#: The bright middle of every sprite.
CORE = (1.0, 0.97, 0.80)

SETTINGS = {
	'style': ('firefly', 'firefly', 'fairy', 'firefly, or fairy: the same glow with two fluttering wings and a sparkle trail'),
	'count': (6.0, 0.0, 20.0, 'fireflies per square text height, capped at 40 per item'),
	'size': (0.05, 0.02, 0.15, 'the glow across, a share of the text height'),
	'color': ('', '', '', "a warm tint, '#rrggbb'; empty follows the light: amber at dusk, yellow-green at night"),
	'blink': (0.6, 0.0, 1.0, 'how deep the blink goes; 0 is steady'),
	'speed': (0.5, 0.0, 2.0, 'how fast they drift'),
	'drift': (0.25, 0.0, 0.4, 'how far from home they wander, a share of the text height'),
	'fps': (12.0, 4.0, 20.0, 'frames a second; the field never runs above 20'),
	'glow': (0.7, 0.0, 2.0, 'how bright the glow is'),
	'night': (1.0, 0.0, 2.0, 'how much stronger at night than by day; by day they are about a tenth of this'),
}


def _rgb(text: str) -> np.ndarray:
	text = str(text).strip().lstrip('#')
	if len(text) == 3:
		text = ''.join(c * 2 for c in text)
	try:
		if len(text) != 6:
			raise ValueError
		return np.array([int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4)], np.float32)
	except ValueError as error:
		raise ValueError(f'fireflies color must be a colour like #ffcc66, not {text!r}') from error


def _night(level: float) -> float:
	"""How much the fireflies come out: 0 by day (level 1), 1 from civil twilight to deep night."""
	return float(1 - smoothstep(0.25, 0.90, level))


def _warm(light, ink, color) -> np.ndarray:
	"""The body colour: amber with the sun low, yellow-green as the light dies, pale by day; the ink tints it a little."""
	if color:
		base = _rgb(color)
	else:
		night = _night(light.level)
		base = np.array((1.0, 0.74, 0.34), np.float32) * (1 - night) + np.array((0.80, 1.0, 0.42), np.float32) * night
		key = np.asarray(light.key, np.float32)
		key = key / max(float(key.max()), 1e-6)
		base = base * (0.72 + 0.28 * key)
	return np.clip(base * 0.86 + np.asarray(ink, np.float32) * 0.14, 0, 1).astype(np.float32)


def _brightness(light, glow: float) -> float:
	"""Sprite strength from the light (nearly nothing by day) and `glow` (0.7 is full strength)."""
	level = (0.25 + 0.75 * _night(light.level)) * (1 - 0.45 * float(light.overcast))
	return max(0.0, min(1.4, glow / 0.7)) * max(0.0, level)


def _coords(cell: int):
	"""The cell as x and y from -1 at its edge to 1 at the other, y downward, and the radius from its middle."""
	half = max(cell / 2.0, 1.0)
	yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
	dx = (xx + 0.5 - cell / 2.0) / half
	dy = (yy + 0.5 - cell / 2.0) / half
	return dx, dy


def _glow(cell: int, variant: float):
	"""A faint wide halo, a soft body and a bright core: coverage, and how much of it is core."""
	dx, dy = _coords(cell)
	r = np.hypot(dx, dy) / max(variant, 0.2)
	halo = np.exp(-(r / 0.60) ** 2) * 0.26
	body = np.exp(-(r / 0.27) ** 2) * 0.78
	core = np.exp(-(r / 0.085) ** 2) * 1.0
	edge = 1 - smoothstep(0.80, 1.0, r)
	alpha = np.clip(halo + body + core, 0, 1.2) * edge
	share = core / (halo + body + core + 1e-6)
	return alpha.astype(np.float32), share.astype(np.float32)


def _wings(cell: int, tilt: float) -> np.ndarray:
	"""Two translucent wings, rooted either side of the body and tilted `tilt` radians from straight up."""
	dx, dy = _coords(cell)
	total = np.zeros((cell, cell), np.float32)
	for side in (-1.0, 1.0):
		ox, oy = side * 0.16, -0.12
		px, py = dx - ox, dy - oy
		dirx, diry = side * math.sin(tilt), -math.cos(tilt)
		nx, ny = math.cos(tilt), side * math.sin(tilt)
		along = px * dirx + py * diry
		across = px * nx + py * ny
		u = (along - 0.30) / 0.42
		v = across / 0.16
		q = np.sqrt(u * u + v * v)
		wing = np.clip(1 - q, 0, 1) ** 1.1 * np.clip(along * 6, 0, 1)
		total = np.maximum(total, wing)
	return total


def _sprite(cell: int, body: np.ndarray, bright: float, variant: float = 1.0, tilt=None) -> np.ndarray:
	"""One premultiplied sprite cell."""
	alpha, share = _glow(cell, variant)
	core = np.asarray(CORE, np.float32)
	colour = body[None, None, :] * (1 - share[..., None]) + core * share[..., None]
	a = np.clip(alpha * bright, 0, 1.0)
	rgba = np.zeros((cell, cell, 4), np.float32)
	rgba[..., :3] = colour * a[..., None]
	rgba[..., 3] = a
	if tilt is not None:
		w = np.clip(_wings(cell, tilt) * bright * 0.55, 0, 1.0)
		wing = np.dstack([np.asarray((0.86, 0.93, 1.0), np.float32)[None, None, :] * w[..., None], w])
		rgba = over(wing, rgba)   # wings behind the glow
	return rgba


def _homes(canvas, cell: int, px: float) -> list:
	"""Home points in picture pixels: the band round the outline, away from the light favoured, spread out."""
	d = canvas.distance
	h, w = d.shape
	band = (d > -0.02) & (d < HABITAT)
	if not band.any():
		return []
	half = int(math.ceil(max(cell / 2.0, 1.0))) + 1
	if h > 2 * half + 2:
		band[:half, :] = False
		band[h - half:, :] = False
	if w > 2 * half + 2:
		band[:, :half] = False
		band[:, w - half:] = False
	ys, xs = np.nonzero(band)
	if not len(ys):
		return []
	rng = canvas.rng(3)
	if len(ys) > 2400:
		pick = rng.choice(len(ys), 2400, replace=False)
		ys, xs = ys[pick], xs[pick]
	gy, gx = np.gradient(d)
	lx, ly = float(canvas.light.toward[0]), float(canvas.light.toward[1])
	norm = np.hypot(gx[ys, xs], gy[ys, xs]) + 1e-6
	lee = np.clip(-(gx[ys, xs] * lx + gy[ys, xs] * ly) / norm, 0, 1)
	weight = 0.35 + 0.65 * lee
	weight = weight / weight.sum()
	order = rng.choice(len(ys), size=min(len(ys), 900), replace=False, p=weight)
	sep = max(0.04 * px, 1.5)
	picked = []
	for index in order:
		x, y = int(xs[index]), int(ys[index])
		if any((x - qx) ** 2 + (y - qy) ** 2 < sep * sep for qx, qy in picked):
			continue
		picked.append((x, y))
		if len(picked) >= HOMES:
			break
	if len(picked) < min(8, len(ys)):
		taken = set(picked)
		for index in order:
			xy = (int(xs[index]), int(ys[index]))
			if xy not in taken:
				taken.add(xy)
				picked.append(xy)
				if len(picked) >= min(HOMES, len(ys)):
					break
	return picked


def render(canvas, style='firefly', count=6.0, size=0.05, color='', blink=0.6, speed=0.5, drift=0.25, fps=12.0, glow=0.7, night=1.0):
	"""The sprite atlas (a row of cells at the picture's top left) and the homes, lit by `canvas.light`."""
	style = str(style).strip().lower()
	if style not in ('firefly', 'fairy'):
		raise ValueError(f'fireflies style is firefly or fairy, not {style!r}')
	px = float(canvas.px)
	mask = canvas.mask.astype(np.float32)
	h, w = mask.shape
	light = canvas.light
	body = _warm(light, canvas.ink, color)
	bright = _brightness(light, float(glow))
	frames = len(VARIANTS) if style == 'firefly' else len(WINGS)
	cell = int(round(px * float(size) * SPAN))
	cell = max(3, min(cell, h, max(1, w // frames)))
	out = np.zeros((h, w, 4), np.float32)
	if style == 'firefly':
		for index, variant in enumerate(VARIANTS[:frames]):
			out[:cell, index * cell:(index + 1) * cell] = _sprite(cell, body, bright, variant=variant)
	else:
		for index, tilt in enumerate(WINGS[:frames]):
			out[:cell, index * cell:(index + 1) * cell] = _sprite(cell, body, bright, variant=0.92, tilt=tilt)

	solid = mask > 0.5
	rows = np.flatnonzero(solid.any(1))
	cols = np.flatnonzero(solid.any(0))
	if len(rows) and len(cols):
		area = ((cols[-1] - cols[0] + 1) / px) * ((rows[-1] - rows[0] + 1) / px)
	else:
		area = 0.0
	homes = _homes(canvas, cell, px)
	dots = max(0, min(MAX_DOTS, int(round(float(count) * area))))
	if not homes:
		dots = 0
	extras = {'homes': homes, 'cell': cell, 'frames': frames, 'style': style, 'count': dots}
	return out, extras
