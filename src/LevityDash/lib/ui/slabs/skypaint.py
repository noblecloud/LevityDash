"""The generated cloud painting of the sky slab, from the sun's height and the cloud cover. Qt-free, numpy.

	sky = paintSky(979, 916, sun=-40, cover=100)     # H x W x 4 uint8, straight (not premultiplied) alpha

The alpha already holds everything: the picture melts into the glass towards the foot, where words are written.
`sun` is degrees above the horizon (None counts as day), `cover` is percent (None counts as clear).
`skyWeights`, `sunStrength` and `moonVeil` say how the disc of the sun and the moon should be drawn over it.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

import numpy as np

from .ground import gaussian, smooth, upscale

__all__ = ['paintSky', 'skyWeights', 'sunStrength', 'sunStops', 'moonVeil', 'PLACE', 'SUN_RADIUS', 'MOON_RADIUS']

#: Where the sun and the moon stand, as fractions of the picture's width and height.
PLACE = (.70, .27)
#: The reference picture's size in design units; other sizes keep its cloud scale.
REFERENCE = (489.5, 458.0)
#: The sun's glow and the moon's disc, in design units.
SUN_RADIUS, MOON_RADIUS = 130.0, 25.0

#: Sun heights at which each palette is whole; between two it is a straight blend of them.
NODES = ((-12.0, 'night'), (-6.0, 'blue'), (-1.0, 'dusk'), (1.0, 'dusk'), (6.0, 'gold'), (14.0, 'day'))

SKY = {
	'night': ((0, '#16303f'), (.35, '#1f4350'), (.7, '#2b5157'), (1, '#1a2f34')),
	'blue': ((0, '#172544'), (.3, '#2e4169'), (.5, '#57618a'), (.68, '#8d7590'), (1, '#b08a86')),
	'dusk': ((0, '#27365f'), (.26, '#6c5a88'), (.46, '#d97f66'), (.62, '#ffb56c'), (1, '#ffcf8a')),
	'gold': ((0, '#3b649c'), (.3, '#8096c2'), (.5, '#d8b0a6'), (.68, '#ffc689'), (1, '#ffdc9c')),
	'day': ((0, '#3f7fb8'), (.5, '#7fb0d3'), (1, '#cfe0e6')),
}
#: A full overcast: what the sky between and behind the cloud turns into. Night is already the reference's overcast.
GREY = {
	'night': None,
	'blue': ((0, '#2b3346'), (1, '#5a5e70')),
	'dusk': ((0, '#41445a'), (.5, '#77687a'), (1, '#a08a84')),
	'gold': ((0, '#6a788c'), (.55, '#a8a4a8'), (1, '#cbbba8')),
	'day': ((0, '#7f92a6'), (.5, '#a3b1be'), (1, '#c9d1d6')),
}
#: Cloud share painted at 0% and at 100% cover. The three reference pictures are night 100% (.62), dusk 0% (.24), day 0% (.12).
SHARE = {'night': (.10, .62), 'blue': (.20, .76), 'dusk': (.24, .82), 'gold': (.16, .82), 'day': (.12, .82)}


def skyWeights(sun: Optional[float]) -> dict:
	"""How much of each palette the sky takes at this sun height."""
	sun = 30.0 if sun is None else float(sun)
	if sun <= NODES[0][0]:
		return {'night': 1.0}
	for (a, left), (b, right) in zip(NODES, NODES[1:]):
		if sun <= b:
			if left == right:
				return {left: 1.0}
			t = (sun - a)/(b - a)
			return {name: w for name, w in ((left, 1 - t), (right, t)) if w > 1e-4}
	return {'day': 1.0}


def sunStrength(sun: Optional[float], cover: Optional[float]) -> float:
	"""0..1: how bright the sun's disc is. It comes in as the sun clears the horizon; heavy cloud hides it."""
	sun = 30.0 if sun is None else float(sun)
	return float(smooth(.5, 5.0, sun)*(1 - .97*smooth(.45, .92, (cover or 0)/100)))


def sunStops(sun: Optional[float]) -> list:
	"""The sun's glow from its centre out as (position, (r, g, b, a)): the reference's when high, warmer when low."""
	high = 1.0 if sun is None else float(smooth(3.0, 18.0, sun))
	out = []
	for at, warm, rgb, alpha in ((0, (255, 236, 205), (255, 252, 240), 1.0), (.13, (255, 214, 160), (255, 248, 226), .95),
			(.3, (255, 186, 120), (255, 246, 220), .35), (1, (255, 170, 100), (255, 246, 220), 0.0)):
		out.append((at, (*(round(a + (b - a)*high) for a, b in zip(warm, rgb)), alpha)))
	return out


def moonVeil(width: int, cover: Optional[float]) -> np.ndarray:
	"""What the cloud leaves of the moon, width x width, to multiply its sprite's alpha by: the page's three streaks."""
	c = min(1.0, max(0.0, (cover or 0)/100))
	at = (np.arange(width, dtype=np.float32) + 0.5)*50/width  # the sprite drawn in 50 x 50
	x, y = at[None, :], at[:, None]
	veil = np.ones((width, width), np.float32)
	cos, sin = np.cos(-.10), np.sin(-.10)
	for cx, cy, rx, k in ((18, 33, 34, .62), (34, 41, 30, .50), (8, 20, 22, .30)):
		u, v = (x - cx)*cos + (y - cy)*sin, -(x - cx)*sin + (y - cy)*cos
		streak = (((u/rx)**2 + (v/3.6)**2) < 1).astype(np.float32)
		veil *= 1 - k*c*gaussian(streak, 4.5*width/50)
	return veil*(1 - .25*float(smooth(.0, 1.0, c))*c)


def _hex(value: str) -> np.ndarray:
	return np.array([int(value[i:i + 2], 16) for i in (1, 3, 5)], np.float32)


def _gradient(stops, v: np.ndarray) -> np.ndarray:
	at = [p for p, _ in stops]
	rgb = np.stack([_hex(c) for _, c in stops])
	return np.stack([np.interp(v, at, rgb[:, i]) for i in range(3)], axis=-1).astype(np.float32)


# -- the page's noise, exactly: an integer hash on a lattice, smoothed --

def _hash(x: np.ndarray, y: np.ndarray) -> np.ndarray:
	h = x*np.uint32(374761393) + y*np.uint32(668265263)
	h = (h ^ (h >> np.uint32(13)))*np.uint32(1274126177)
	return (h ^ (h >> np.uint32(16))).astype(np.float32)/np.float32(4294967295)


def _noise(x: np.ndarray, y: np.ndarray) -> np.ndarray:
	i, j = np.floor(x), np.floor(y)
	u, v = x - i, y - j
	u *= u*(3 - 2*u)
	v *= v*(3 - 2*v)
	i, j = i.astype(np.int32).astype(np.uint32), j.astype(np.int32).astype(np.uint32)
	i1, j1 = i + np.uint32(1), j + np.uint32(1)
	a, b = _hash(i, j), _hash(i1, j)
	c, d = _hash(i, j1), _hash(i1, j1)
	top = a + (b - a)*u
	return top + (c + (d - c)*u - top)*v


def _fbm(x: np.ndarray, y: np.ndarray, octaves: int) -> np.ndarray:
	a, total, norm = .5, 0.0, 0.0
	for _ in range(octaves):
		total = total + a*_noise(x, y)
		norm += a
		a *= .52
		x, y = x*1.8 + y*.9 + np.float32(13.1), y*1.8 - x*.9 + np.float32(7.7)
	return total/np.float32(norm)


@lru_cache(maxsize=4)
def _clouds(w: int, h: int, stretch: float, seed: int, drift: float):
	"""The two cloud fields, which only the size changes: the cloud itself and the same a step towards the light."""
	u = (np.arange(w, dtype=np.float32)/w)[None, :]*np.float32(stretch)
	v = (np.arange(h, dtype=np.float32)/h)[:, None]
	pz = 1/(np.float32(1.15) - v*np.float32(.85))  # clouds flatten toward the horizon
	X = u*np.float32(3.1*.75)*pz + np.float32(4 + drift + seed*17.31)
	Y = np.broadcast_to(v*np.float32(4.6*.8)*pz + np.float32(seed*9.77), X.shape)
	wx = _fbm(X*np.float32(.8), Y*np.float32(.8), 3)*np.float32(1.5)
	ax, ay = X*np.float32(1.1) + wx, Y*np.float32(2.3) + wx*np.float32(.7)
	return _fbm(ax, ay, 6), _fbm(ax + np.float32(.10), ay - np.float32(.14), 5)


def paintSky(width: int, height: int, sun: Optional[float], cover: Optional[float], seed: int = 0, drift: float = 0.0, *,
		scale: float = 2.0, moonlight: float = 1.0, pale: bool = False) -> np.ndarray:
	"""The painting, `height` x `width` x 4 uint8, straight alpha.

	`scale` is picture pixels per design unit; `moonlight` 0..1 is how much the moon lights the night sky around its
	place; `pale` is a light theme, where the foot keeps a little more of the picture.
	"""
	width, height = max(1, int(width)), max(1, int(height))
	c = min(1.0, max(0.0, (cover or 0)/100))
	weights = skyWeights(sun)
	# the clouds have no finer detail than a design unit or two: work at that size
	shrink = min(1.0, 1.0/max(scale, 1e-6))
	w, h = max(8, round(width*shrink)), max(8, round(height*shrink))
	aspect = width/height
	n, n2 = _clouds(w, h, round(aspect/(REFERENCE[0]/REFERENCE[1]), 3), int(seed), float(drift))
	u = (np.arange(w, dtype=np.float32)/w)[None, :]
	v = (np.arange(h, dtype=np.float32)/h)[:, None]
	mx, my = PLACE
	md = np.hypot((u - mx)*aspect, v - my).astype(np.float32)
	# the halo needs cloud to form on: on a clear night it is faint (the reference, fully overcast, has it whole)
	halo = np.float32(.3 + .7*c)
	gl = np.exp(-md*md/np.float32(.045))*moonlight*halo
	gl2 = np.exp(-md/np.float32(.34))*(.25 + .75*moonlight)*(.55 + .45*c)
	share = sum(k*(SHARE[name][0] + (SHARE[name][1] - SHARE[name][0])*c) for name, k in weights.items())
	body = np.clip((n - (1 - share)*.86)/.20, 0, 1)
	edge = np.clip((n - n2)*5 + .45, 0, 1)
	heavy = float(smooth(.5, 1.0, c))
	picture = 0.0
	for name, weight in weights.items():
		base = _gradient(SKY[name], v[:, 0])[:, None, :]
		if GREY[name] is not None and heavy > 0:
			base = base + (_gradient(GREY[name], v[:, 0])[:, None, :] - base)*(.9*heavy)
		strength, light = .75, edge
		if name == 'night':
			low, high = np.array([92, 124, 134], np.float32), np.array([226, 238, 236], np.float32)
			lit = low + (high - low)*gl2[..., None]
			shade = np.array([13, 26, 33], np.float32)
			base = base + np.array([215, 228, 222], np.float32)*(gl*.62 + gl2*.20)[..., None]
			strength, light = .93, np.clip(edge*(.75 + .7*gl), 0, 1)
		elif name == 'dusk':
			lit = np.stack(np.broadcast_arrays(np.float32(255), 150 + 46*v, 118 + 22*v), axis=-1).astype(np.float32)
			shade = np.array([92, 62, 96], np.float32)
		elif name == 'blue':
			lit, shade, strength = np.array([168, 138, 168], np.float32), np.array([42, 44, 76], np.float32), .80
		elif name == 'gold':
			lit, shade = np.array([255, 224, 186], np.float32), np.array([134, 126, 158], np.float32)
		else:
			lit, shade = np.array([255, 255, 255], np.float32), np.array([176, 200, 216], np.float32)
		if name != 'night' and heavy > 0:
			# a lid of cloud is grey with a slow texture, not white heaps on blue
			dim = {'day': (222, 227, 232, 142, 156, 172), 'gold': (222, 206, 192, 126, 120, 138),
				'dusk': (182, 148, 146, 76, 66, 90), 'blue': (120, 120, 145, 40, 46, 68)}[name]
			lit = lit + (np.array(dim[:3], np.float32) - lit)*heavy
			shade = shade + (np.array(dim[3:], np.float32) - shade)*heavy
			strength = strength + .1*heavy
		cloud = shade + (lit - shade)*light[..., None]
		picture = picture + (base + (cloud - base)*(body*strength)[..., None])*np.float32(weight)
	picture = np.broadcast_to(picture, (h, w, 3)).astype(np.float32)
	# brush grain, in design units so it keeps its size
	gx = (np.arange(w, dtype=np.float32)*np.float32(width/w/scale))[None, :]
	gy = (np.arange(h, dtype=np.float32)*np.float32(height/h/scale))[:, None]
	gx, gy = np.broadcast_to(gx, (h, w)), np.broadcast_to(gy, (h, w))
	stroke = _noise(gx*np.float32(.012) + _noise(gx*np.float32(.04), gy*np.float32(.04))*2, gy*np.float32(.35)) - .5
	night = weights.get('night', 0.0)
	picture = picture*(1 + stroke*(.025 + .045*night))[..., None]
	rgb = upscale(np.clip(picture, 0, 255).astype(np.float32), width, height)
	down = np.arange(height, dtype=np.float32)/height
	fade = np.interp(down, (0, .42, .72, .9), (1, .96, .30 if pale else .22, 0))*(.90 - .08*night)
	dither = np.random.default_rng(11).random((height, width), np.float32) - .5
	alpha = np.clip(fade[:, None]*255 + dither + .5, 0, 255)
	alpha = np.where(fade[:, None] <= 0, 0, alpha)
	rgb = np.clip(rgb + dither[..., None] + .5, 0, 255)
	return np.dstack([rgb, alpha]).astype(np.uint8)
