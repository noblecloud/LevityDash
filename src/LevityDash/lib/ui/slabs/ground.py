"""The room behind the slab wall: a soft gradient with blurred curtains of colour, painted from the sun's height. Qt-free.

	ground = paintGround(1440, 900, sun=-30, day=False)     # H x W x 3 uint8 sRGB

`sun` is degrees above the horizon (None: night on a dark theme, day on a light one). `day` is True on a light theme,
which moves between the day palette and a warm pale one; a dark theme moves between dusk and night.

A theme can bring rooms of its own (`slabs: {night: ..., dusk: ..., day: ..., pale: ..., glass: '#1b1f20'}`, see
`decodeRooms`): four colours from top to bottom, the lights in the room and the shape they take.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

import numpy as np

__all__ = ['Room', 'decodeRooms', 'paintGround', 'gaussian', 'upscale', 'smooth']

#: Design units the picture is high; widths follow the aspect.
HEIGHT = 900.0
#: Design units per working pixel. Everything here is blurred by 46 units, so a quarter is plenty.
STEP = 4.0

STOPS = {
	'night': ('#0b161c', '#182c34', '#1c333a', '#0d181d'),
	'dusk': ('#12182c', '#2a2942', '#4b3a4c', '#6d4f4e'),
	'day': ('#86a8c2', '#b3c6cf', '#cfd5d3', '#e8ddd0'),
	# only the light theme uses this: its evening and night stay pale enough for dark ink
	'pale': ('#97a0b8', '#c4bcc6', '#e3c9bd', '#efd9c4'),
}


def smooth(a: float, b: float, x):
	t = np.clip((x - a)/(b - a), 0.0, 1.0)
	return t*t*(3 - 2*t)


def gaussian(image: np.ndarray, sigma: float) -> np.ndarray:
	"""Separable blur of the first two axes, everything outside taken as zero (as a canvas filter does)."""
	if sigma <= 0:
		return image
	reach = int(sigma*3) + 1
	kernel = np.exp(-0.5*(np.arange(-reach, reach + 1)/sigma)**2).astype(np.float32)
	kernel /= kernel.sum()
	for axis in (0, 1):
		n = image.shape[axis]
		size = n + 2*reach
		spectrum = np.fft.rfft(image, size, axis=axis)
		shape = [1]*image.ndim
		shape[axis] = -1
		spectrum *= np.fft.rfft(kernel, size).reshape(shape)
		image = np.fft.irfft(spectrum, size, axis=axis).take(range(reach, reach + n), axis=axis).astype(np.float32)
	return image


def upscale(image: np.ndarray, width: int, height: int) -> np.ndarray:
	"""Bilinear resize of an H x W x C float array, pixel centres lined up."""
	h, w = image.shape[:2]
	if (w, h) == (width, height):
		return image
	def axis(n, m):
		at = np.clip((np.arange(m, dtype=np.float32) + 0.5)*n/m - 0.5, 0, n - 1)
		lo = np.minimum(at.astype(int), max(n - 2, 0))
		return lo, np.minimum(lo + 1, n - 1), (at - lo).astype(np.float32)
	y0, y1, fy = axis(h, height)
	x0, x1, fx = axis(w, width)
	rows = image[y0]*(1 - fy)[:, None, None] + image[y1]*fy[:, None, None]
	return rows[:, x0]*(1 - fx)[None, :, None] + rows[:, x1]*fx[None, :, None]


def _hex(value: str) -> np.ndarray:
	return np.array([int(value[i:i + 2], 16) for i in (1, 3, 5)], np.float32)


#: How a room's lights are laid out.
SHAPES = ('curtains', 'orbs', 'horizon', 'beams', 'ridges', 'folds')


@dataclass(frozen=True)
class Room:
	"""A background: `stops` from top to bottom, `lights` the colours that lie over it in `shape`, `strength` how much."""
	stops: tuple[str, ...]
	lights: tuple[str, ...] = ('#ffffff',)
	shape: str = 'curtains'
	strength: float = 1.0


def _colour(value) -> str:
	if not isinstance(value, str) or len(value) != 7 or value[0] != '#':
		raise ValueError(f'{value!r} is not a #rrggbb colour')
	int(value[1:], 16)
	return value.lower()


def decodeRooms(section: Optional[dict]) -> tuple[dict, Optional[tuple]]:
	"""A theme's `slabs:` mapping as ({room name: Room}, glass colour as sRGB 0..1 or None). ValueError names a bad entry."""
	rooms, glass = {}, None
	for name, spec in (section or {}).items():
		if name == 'glass':
			glass = tuple(float(v)/255 for v in _hex(_colour(spec)))
			continue
		if name not in STOPS:
			raise ValueError(f'slabs: {name!r} is not one of glass, {", ".join(STOPS)}')
		unknown = set(spec) - {'stops', 'lights', 'shape', 'strength'}
		if unknown:
			raise ValueError(f'slabs: {name}: unknown {", ".join(sorted(unknown))}; use stops, lights, shape, strength')
		stops = tuple(_colour(c) for c in spec['stops']) if spec.get('stops') else ()
		if len(stops) < 2:
			raise ValueError(f'slabs: {name}: stops needs two colours or more')
		shape = spec.get('shape', 'curtains')
		if shape not in SHAPES:
			raise ValueError(f'slabs: {name}: shape {shape!r} is not one of {", ".join(SHAPES)}')
		rooms[name] = Room(stops, tuple(_colour(c) for c in spec.get('lights') or ('#ffffff',)), shape, float(spec.get('strength', 1.0)))
	return rooms, glass


def _gradient(stops, h: int, w: int) -> np.ndarray:
	v = (np.arange(h, dtype=np.float32) + 0.5)/h
	colours = np.stack([_hex(c) for c in stops])
	base = np.stack([np.interp(v, np.linspace(0, 1, len(stops)), colours[:, i]) for i in range(3)], axis=-1).astype(np.float32)
	return np.repeat(base[:, None, :], w, axis=1)


@lru_cache(maxsize=16)
def _themeRoom(room: Room, w: int, h: int) -> np.ndarray:
	"""A theme's room at working size, as floats 0..255. Lengths are in picture heights."""
	picture = _gradient(room.stops, h, w)
	y, x = np.meshgrid((np.arange(h, dtype=np.float32) + 0.5)/h, (np.arange(w, dtype=np.float32) + 0.5)/h, indexing='ij')
	wide = w/h
	lights = [_hex(c) for c in room.lights]
	rng = np.random.default_rng(11)

	def lay(mask, light):
		nonlocal picture
		mask = np.clip(mask*room.strength, 0, 1)[..., None]
		picture = picture*(1 - mask) + light*mask

	if room.shape == 'curtains':
		for i in range(26):
			cx, cw, cy, ch = rng.random()*wide, .03 + rng.random()*.13, rng.random()*.7, .25 + rng.random()*.5
			mask = np.exp(-((x - cx)/cw)**2 - (np.abs(y - cy)/ch)**4)
			lay(mask*(.10 + .22*rng.random()), lights[i % len(lights)])
	elif room.shape == 'orbs':
		places = [(.12, .16, .62), (.86, .10, .55), (.56, .60, .60), (.06, .94, .55), (.94, .88, .62), (.36, .30, .35)]
		for i, (cx, cy, r) in enumerate(places):
			d = np.hypot(x - cx*wide, y - cy)/r
			lay(np.exp(-(d*1.45)**2)*.72, lights[i % len(lights)])
	elif room.shape == 'horizon':
		# the edge of a very large disc, lit from behind
		r = 2.1
		over = np.hypot(x - wide*.56, y - (.62 + r)) - r        # above the edge is negative y, positive here
		for i, light in enumerate(lights):
			reach = .36/(1.9**i)
			lay(np.where(over > 0, np.exp(-over/reach), np.exp(over/.10))*(.55 + .12*i)*np.exp(-((x/wide - .56)/.62)**2), light)
	elif room.shape == 'beams':
		angle = np.arctan2(y + .28, x + .18)
		far = np.hypot(x + .18, y + .28)
		for i, (at, spread, amount) in enumerate(((.34, .055, .55), (.52, .10, .46), (.72, .045, .50), (.93, .11, .40), (1.18, .06, .42))):
			lay(np.exp(-((angle - at)/spread)**2)*amount*np.exp(-far/2.1), lights[i % len(lights)])
	elif room.shape == 'ridges':
		for i in range(5):
			phase, tall = rng.random(4)*6.28, .10 - .008*i
			top = .30 + .15*i + tall*(np.sin(x*2.1 + phase[0]) + .55*np.sin(x*4.7 + phase[1]) + .25*np.sin(x*9.3 + phase[2]))*.7
			mist = np.exp(-np.maximum(y - top, 0)/.20)           # each ridge is clearest at its crest and sinks into mist
			lay(smooth(-.006, .012, y - top)*(.30 + .55*mist), lights[min(i, len(lights) - 1)])
	else:  # folds: hanging cloth, a slow wave of light across it
		warp = x + .05*np.sin(y*2.6 + 1) + .03*np.sin(x*3.1)
		wave = .5 + .5*np.sin(warp*15 + 1.2*np.sin(warp*4.3))
		lay(wave**2.2*(.62 - .25*y), lights[0])
		if len(lights) > 1:
			lay((1 - wave)**3*.45*y, lights[1])
	return picture


def _curtains(palette: str, width: float):
	"""The page's 34 soft rectangles: (x, y, w, h, rgb, alpha) in design units, from the same seeded generator."""
	seed = 5

	def R():
		nonlocal seed
		seed = (seed*16807)%2147483647
		return seed/2147483647

	for _ in range(34):
		x, w, b, h = R()*width, 30 + R()*120, R()*HEIGHT*.7, 200 + R()*500
		if palette == 'night':
			if R() < .8:
				rgb, alpha = (70 + R()*40, 130 + R()*40, 145 + R()*30), .05 + R()*.17
			else:
				rgb, alpha = (0, 0, 0), .35
		elif palette == 'dusk':
			rgb, alpha = (230 + R()*25, 140 + R()*50, 130 + R()*50), .04 + R()*.10
		else:
			rgb, alpha = (255, 255, 255), .10 + R()*.25
		yield x, b - h/2, w, h, rgb, alpha


@lru_cache(maxsize=16)
def _room(palette: str, w: int, h: int) -> np.ndarray:
	"""One palette at working size, without the vignette, as floats 0..255."""
	width = HEIGHT*w/h
	base = _gradient(STOPS[palette], h, w)
	layer = np.zeros((h, w, 4), np.float32)  # premultiplied
	step = HEIGHT/h
	xs, ys = np.arange(w)*step, np.arange(h)*step
	for x, y, cw, ch, rgb, alpha in _curtains('day' if palette == 'pale' else palette, width):
		# coverage of each working pixel, so thin edges do not snap to the grid
		cx = np.clip((np.minimum(xs + step, x + cw) - np.maximum(xs, x))/step, 0, 1).astype(np.float32)
		cy = np.clip((np.minimum(ys + step, y + ch) - np.maximum(ys, y))/step, 0, 1).astype(np.float32)
		a = (cy[:, None]*cx[None, :]*alpha)[..., None]
		layer = layer*(1 - a) + a*np.array([*rgb, 1.0], np.float32)
	layer = gaussian(layer, 46.0/step)
	return base*(1 - layer[..., 3:]) + layer[..., :3]


def _weights(sun: Optional[float], day: bool) -> dict:
	if sun is None:
		return {'day' if day else 'night': 1.0}
	high = float(smooth(2.0, 10.0, sun))
	if day:
		return {'day': high, 'pale': 1 - high}
	low = float(1 - smooth(-9.0, -1.0, sun))
	return {'night': low, 'dusk': 1 - low}


def _own(name: str, rooms: dict) -> Optional[Room]:
	"""The theme's room for `name`; a theme that gives one of a pair (night and dusk, day and pale) uses it for both."""
	other = {'night': 'dusk', 'dusk': 'night', 'day': 'pale', 'pale': 'day'}[name]
	return rooms.get(name) or rooms.get(other)


def paintGround(width: int, height: int, sun: Optional[float], day: bool, rooms: Optional[dict] = None) -> np.ndarray:
	"""The room behind the wall, `height` x `width` x 3 uint8. `rooms` are a theme's own (`decodeRooms`)."""
	width, height = max(1, int(width)), max(1, int(height))
	h = max(8, round(HEIGHT/STEP))
	w = max(8, min(1600, round(h*width/height)))
	def room(name):
		own = _own(name, rooms or {})
		return _room(name, w, h) if own is None else _themeRoom(own, w, h)

	picture = sum(room(name)*weight for name, weight in _weights(sun, day).items() if weight > 1e-4)
	if not day:
		W = HEIGHT*w/h
		x = (np.arange(w, dtype=np.float32) + 0.5)*W/w
		y = (np.arange(h, dtype=np.float32) + 0.5)*HEIGHT/h
		d = np.hypot(x[None, :] - W/2, y[:, None] - HEIGHT*.48)
		shade = .62*np.clip((d - HEIGHT*.35)/(HEIGHT*.70), 0, 1)
		picture = picture*(1 - shade)[..., None]
	picture = upscale(picture.astype(np.float32), width, height)
	# a little noise, the same every time, so the long gradients do not band
	noise = np.random.default_rng(7).random((height, width, 1), np.float32) - 0.5
	return np.clip(picture + noise + 0.5, 0, 255).astype(np.uint8)
