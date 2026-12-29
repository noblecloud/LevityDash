"""Draws a label's `text-effect` (`lib/ui/text_effect.py` parses it, `lib/light.py` is the sun).

Every look is a few child path items of the text item, built from its outline: no `paint()` in Python, no
`QGraphicsEffect`, nothing re-rendered per frame. A child inherits the text's transform, so it scales and turns with
the letters and every size here is a share of the text's height. Children that sit behind the text have a negative z
(`shadow`, `emboss`, `extrude`); the lit and dark edges of a `bevel` and the filled-in `goo` sit above it.

The shadow moves with the sun by moving its children, which costs nothing. The other lit looks (`emboss`, `bevel`,
`extrude`) are rebuilt when the light has turned a few degrees, at most once a minute, and only when they follow the
real light (`light: sun`); with a fixed light they are built once with the text.
"""
from __future__ import annotations

import math
import time
import weakref
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QTimer
from PySide6.QtGui import QBrush, QColor, QImage, QPainterPath, QPainterPathStroker, QPen, QPixmap, Qt
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem
from shiboken6 import isValid

from LevityDash.lib import facing as facinglib, light as lightlib, shadowstack
from LevityDash.lib.ui import goonative as _native
from LevityDash.lib.ui.goonative import edt as _edt
from LevityDash.lib.ui import readability, thermal as thermallib
from LevityDash.lib.ui.lava_ice import celsiusOf
from LevityDash.lib.ui.text_effect import TextEffect

__all__ = ['TextEffectLayer', 'refreshAll']

#: How often the real light is looked at again.
REFRESH_MS = 60_000
#: A rebuilt look waits until the light has turned this many degrees.
TURN_DEGREES = 4.0
#: Strokes a `readable` halo is made of (the core and the wider, fainter ones around it).
SHADOW_LAYERS = 9
#: How dark a `shadow` of strength 1 is, before the light's own strength. It goes with the square root of the strength,
#: because the blur thins a faint shadow out of sight long before a strong one: at 0.2 it still lifts a number off the sky.
SHADOW_DARK = 0.75
#: Copies a 3D extrusion is swept from.
EXTRUDE_STEPS = 6
#: Nested strips a soft bevel is made of.
BEVEL_STEPS = 6
#: Frames in the loop of a wobbling `goo`, and how often the picture is swapped (and a hovering one moved).
WOBBLE_FRAMES, WOBBLE_TICK_MS = 10, 40
_native.warm()   # compile the goo kernels (once) while the app starts
#: Pixels the picture of a `goo` may have.
MAX_GOO_PIXELS = 160_000
#: Pixels one frame of a goo change animation may have: it is seen only in motion, so it trades detail for time.
TRANSITION_PIXELS = int(__import__('os').environ.get('LEVITY_GOO_TRANSITION_PIXELS', '70000'))  # lower on a slow display: the tick's stall scales with it
#: How much of the light's colour falls on a goo's whole surface (its lit side and highlight take all of it).
LIGHT_TINT = 0.35
#: How much of the sky's ambient colour the shaded side and the cast shadow of a sun-lit goo take.
SKY_MIX = 0.25
#: A look is rebuilt when the light's colour has moved this far (0-1 per channel), or a shadow's softness this much.
TINT_STEP, SOFTEN_STEP = 0.04, 0.08
#: A shadow is made again once the sun has moved its far layer this many pixels.
SHADOW_STEP_PX = 1.0
#: A hovering goo moves once it has travelled this many device pixels.
HOVER_STEP_PX = 0.25

_layers: 'weakref.WeakSet[TextEffectLayer]' = weakref.WeakSet()
_wobblers: 'weakref.WeakSet[TextEffectLayer]' = weakref.WeakSet()
_wobbleTimer: Optional[QTimer] = None
_timer: Optional[QTimer] = None


#: The forecast keys that say how diffuse the light is (`lib/light.setSky`).
SKY_KEYS = {'direct': 'environment.light.irradiance.direct', 'diffuse': 'environment.light.irradiance.diffuse',
            'cover': 'environment.clouds.cover.cover'}
_skySources: Optional[dict] = None


def readSky() -> None:
	"""Tell `lib/light` what the forecast says about the cloud now, so shadows soften and fade under overcast."""
	global _skySources
	if _skySources is None:
		_skySources = {}
		try:
			from LevityDash.lib.valuesource import openValueSource
			for name, key in SKY_KEYS.items():
				_skySources[name] = openValueSource(key, f'text shadow {name}', 'shadows stay as clear-sky ones')
		except Exception:  # noqa: BLE001 - no data layer (a lab, a test): clear sky
			pass
	values = {}
	for name, source in _skySources.items():
		try:
			value = source.get() if source is not None else None
			values[name] = float(getattr(value, 'value', value)) if value is not None else None
		except Exception:  # noqa: BLE001 - a key with no value yet
			values[name] = None
	lightlib.setSky(**values)


def refreshAll() -> None:
	"""Look at the light again and update every effect that follows it."""
	readSky()
	for layer in list(_layers):
		try:
			layer.refresh()
		except RuntimeError:  # the item is already gone
			_layers.discard(layer)


READABLE_EVERY = 20.0   # seconds: the soonest a new sky picture makes the `readable` labels look again
_readableAt = 0.0
_readableTimer: Optional[QTimer] = None


def skyChanged() -> None:
	"""The sky has a new picture: look again at what the `readable` labels sit on, soon but not at every frame. Without
	this a label built at start-up, before the sky is drawn, waits for the minute timer to get its halo."""
	global _readableAt, _readableTimer
	if not any(l.effect is not None and l.effect.style == 'readable' for l in list(_layers)):
		return
	if _readableTimer is None:
		_readableTimer = QTimer()
		_readableTimer.setSingleShot(True)
		_readableTimer.timeout.connect(_refreshReadable)
	if not _readableTimer.isActive():
		_readableTimer.start(max(2000, int((_readableAt + READABLE_EVERY - time.monotonic()) * 1000)))   # after the glass cards have taken the picture


def _refreshReadable() -> None:
	global _readableAt
	_readableAt = time.monotonic()
	for layer in list(_layers):
		try:
			if layer.effect is not None and layer.effect.style == 'readable':
				layer.refresh()
		except RuntimeError:  # the item is already gone
			_layers.discard(layer)


def _ensureTimer() -> None:
	global _timer
	if _timer is None:
		_timer = QTimer()
		_timer.setInterval(REFRESH_MS)
		_timer.timeout.connect(refreshAll)
		_timer.start()


def _ensureWobbleTimer() -> None:
	global _wobbleTimer
	if _wobbleTimer is None:
		_wobbleTimer = QTimer()
		_wobbleTimer.setInterval(WOBBLE_TICK_MS)
		_wobbleTimer.timeout.connect(_tickWobblers)
		_wobbleTimer.start()


def _tickWobblers() -> None:
	now = time.monotonic()
	for layer in list(_wobblers):
		try:
			layer.tickWobble(now)
		except RuntimeError:  # the item is already gone
			_wobblers.discard(layer)


def _wobbleField(rows: int, cols: int, amount: float, frames: int, size: float):
	"""A function of the frame number giving a smooth noise field in about -amount..amount that loops: a few travelling
	waves (about `size` pixels from crest to crest) of different directions and sizes, each an whole number of cycles over the loop, so the last frame runs
	into the first."""
	import numpy as np
	rng = np.random.default_rng(7)
	y, x = np.mgrid[0:rows, 0:cols].astype(np.float32)
	waves = []
	for k in range(5):
		angle = rng.uniform(0, 2 * math.pi)
		wavelength = max(4.0, size * rng.uniform(0.6, 1.5))
		phase = rng.uniform(0, 2 * math.pi)
		waves.append((math.cos(angle) * 2 * math.pi / wavelength, math.sin(angle) * 2 * math.pi / wavelength, phase, 1 + k % 2 * (1 if k % 4 else -2) or 1))
	space = [kx * x + ky * y + ph for kx, ky, ph, _ in waves]
	def field(index: int):
		t = 2 * math.pi * index / frames
		total = np.zeros((rows, cols), np.float32)
		for wave, base in zip(waves, space):
			total += np.sin(base + wave[3] * t)
		return total * (amount / len(waves))
	return field


def _kernel(shape: str, radius: float):
	"""A normalised 1D smoothing kernel whose spread (standard deviation) is about `radius` pixels."""
	import numpy as np
	if shape == 'box':
		half = max(1, round(radius * 1.7))
		k = np.ones(2 * half + 1)
	elif shape == 'tent':
		half = max(1, round(radius * 2.4))
		k = half + 1 - np.abs(np.arange(-half, half + 1))
	elif shape == 'exponential':   # heavy tails: far letters still pull on each other, the way a real liquid does
		half = max(2, round(radius * 4.2))
		k = np.exp(-np.abs(np.arange(-half, half + 1)) / (radius * 0.7))
	else:
		half = max(2, round(radius * 3))
		k = np.exp(-0.5 * (np.arange(-half, half + 1) / radius) ** 2)
	return (k / k.sum()).astype(np.float32)


def _smooth2d(a, radius: float, shape: str = 'gaussian', aspect: float = 1.0):
	"""Blur `a` with the given kernel; `aspect` is the height over the width of the blur, so above 1 the picture is
	smeared downward (a drip) and below 1 sideways. `radius` is the width's spread in pixels."""
	convolve1d = lambda arr, k, axis, mode: _native.convolve(arr, k, axis, mode)   # noqa: E731
	out = convolve1d(a, _kernel(shape, radius), 1, 'constant')
	return convolve1d(out, _kernel(shape, max(0.5, radius * aspect)), 0, 'constant')


def _signed(mask):
	"""The signed distance to the edge of `mask` in pixels: negative inside, positive outside. The edge runs between
	pixel centres, so a pixel next to it is half a pixel away, not one."""
	import numpy as np
	return np.where(mask, 0.5 - _edt(mask), _edt(~mask) - 0.5)


def _gooField(letters, effect: TextEffect, px: float):
	"""The `field` model. Every connected part of the eroded letters gets a signed distance field d_i and the parts are
	joined with an exponential smooth minimum, -k·log(Σ exp(-d_i/k)): a sum of falloffs, so a part alone keeps its
	exact shape and two parts join only where their pulls add up (closer than about 1.4·`merge`). That field is
	rounded (`round` blurs the distance, so corners round off and necks fill), grown back by `erode` plus `spread`,
	and its outer band wobbles. Returns a function of the wobble field giving (blob, core) in 0..1."""
	import numpy as np
	from scipy.ndimage import find_objects, label
	solid = letters > 0.5
	inside = _edt(solid)
	erode = effect.erode * px
	core = solid & (inside > erode)
	parts, count = label(core, structure=np.ones((3, 3), bool))
	k = max(0.25, effect.gooMerge * px)
	if count:
		# A stable log-sum-exp: measured from the nearest part (`nearest`), whose own term is exactly 1, so the other
		# parts only ever pull the edge outward and a part alone keeps its exact shape. Each part's distance is
		# taken in its box plus `reach`, past which its pull is under exp(-12).
		nearest = _signed(core)
		reach = k * 12.0 + 2.0
		total = np.zeros(letters.shape, np.float64)
		H, W = letters.shape
		for index, where in enumerate(find_objects(parts), start=1):
			if where is None:
				continue
			y0, y1 = max(0, int(where[0].start - reach)), min(H, int(where[0].stop + reach))
			x0, x1 = max(0, int(where[1].start - reach)), min(W, int(where[1].stop + reach))
			d = _signed(parts[y0:y1, x0:x1] == index)
			total[y0:y1, x0:x1] += np.exp(-np.clip(d - nearest[y0:y1, x0:x1], 0.0, 40.0 * k) / k)
		sdf = nearest - k * np.log(np.maximum(total, 1.0))
	else:   # every stroke thinner than `erode`: keep the letters themselves
		sdf = _signed(solid)
	sdf = sdf.astype(np.float32)
	if (r := effect.gooRound * px) > 0.3:
		sdf = _native.gaussian(sdf, r)
	opened = np.clip(0.5 - (sdf - erode), 0.0, 1.0)     # the eroded core grown back: the letters, opened
	grow = erode + effect.gooReach * px
	outside = _edt(~solid)
	band = np.clip(outside / max(1.0, 0.5 * grow), 0.0, 1.0)  # the wobble moves the liquid, never the letters

	def shape(wob):
		blob = np.clip(0.5 - (sdf - grow - wob * band), 0.0, 1.0)
		return np.maximum(blob, opened), opened
	return shape


def _gooRamp(letters, effect: TextEffect, px: float):
	"""The `ramp` model (the first goo): a ramp out from the eroded core to `erode + spread`, moved by `cut`, `range`
	and shaped by `edge`, with the core laid over it. The caller blurs and cuts it with the same `cut`/`range`."""
	import numpy as np
	reach = max(1.0, effect.gooReach * px)
	fade = 1.0 + effect.edge * 4.0
	inside = _edt(letters > 0.5)
	coreMask = (letters > 0.5) & (inside > effect.erode * px)
	fromCore = _edt(~coreMask)
	span = effect.erode * px + reach
	core = np.clip((inside - effect.erode * px) + 0.5, 0.0, 1.0)

	def shape(wob):
		t = np.clip((span - (fromCore - wob)) / span, 0.0, 1.0)
		t = np.clip((t - effect.gooCut) / effect.gooRange, 0.0, 1.0)
		return np.maximum(np.power(t, fade), core), core
	return shape


def _colour(value, fallback: QColor) -> QColor:
	if value is None:
		return QColor(fallback)
	from LevityDash.lib.ui import Color
	return QColor(Color(value).QColor)


def _unit(dx: float, dy: float) -> tuple[float, float]:
	n = math.hypot(dx, dy) or 1.0
	return dx / n, dy / n


def _stackedCast(blurred, sx: int, sy: int):
	"""A goo's cast shadow from the blurred copies of its blob (one per layer of `lib/shadowstack.py`, not yet moved):
	each is moved by its share of (sx, sy) and laid over the others."""
	import numpy as np
	through = None
	for one, layer in zip(blurred, shadowstack.stack(sx, sy, 0.0)):
		one = _shift2d(one, round(layer.dx), round(layer.dy))
		one = 1.0 - one.astype(np.float32) * (layer.weight / 255 if one.dtype == np.uint8 else layer.weight)
		through = one if through is None else through * one
	return np.clip(1.0 - through, 0.0, 1.0)


def _castBlurs(blob, radius: float):
	"""The blurred copies of a blob `_stackedCast` takes; ``radius`` is the far layer's, in pixels."""
	import numpy as np
	from LevityDash.lib.ui.raised import _blur
	return np.stack([_blur(blob, max(1.0, layer.blur)) for layer in shadowstack.stack(0, 0, radius)])


def _blankPixmap():
	"""A 1x1 pixmap with nothing in it. `QPixmap(1, 1)` is not empty, it is whatever the memory held: as a nodule's
	stand-in it showed up as one stray coloured pixel on the clock's first digit, a new colour each run."""
	from PySide6.QtGui import QPixmap
	blank = QPixmap(1, 1)
	blank.fill(Qt.GlobalColor.transparent)
	return blank


def _shift2d(a, sx: int, sy: int):
	"""`a` moved by (sx, sy) with zero fill: the raster twin of `path.translated`."""
	return shadowstack.shift(a, sx, sy)


#: `LEVITY_ASYNC_GOO=0` builds a still goo on the GUI thread again.
import os as _os
ASYNC_GOO = _os.environ.get('LEVITY_ASYNC_GOO', '1') != '0'
#: `LEVITY_GOO_LUT=0` lights every pixel of a change animation's frames again, instead of from the normal map.
LUT_SHADING = _os.environ.get('LEVITY_GOO_LUT', '1') != '0'
#: `LEVITY_CHANGE_LOG=1`: one warning line per timed step of a change (rebuild, transition setup, landing, the clock's tick).
CHANGE_LOG = _os.environ.get('LEVITY_CHANGE_LOG', '0') not in ('', '0')


#: A clock colon's nodules (`orbit` on a goo): pictures a second, and seconds for the top one and the bottom one to go round.
ORBIT_TOP_S, ORBIT_TOP_FPS = 15, 10   # the top nodule moves ~12 px a second: 10 a second is about a pixel a frame
ORBIT_BOTTOM_S, ORBIT_BOTTOM_FPS = 60, 3   # the bottom one a quarter of that
ORBIT_PIXELS = 60000   # a window is made at most this big, whatever the screen: it is soft, and 2x screens would be 4x the work
#: A look's weather icon (`gooicon.join`) swells a sun's main shape by this share of the text height: a solid look has no
#: goo field to join its rays to its disc, so they meet in the outline instead of floating apart.
LOOK_ICON_FUSE = 0.06


def _colonDots(path: QPainterPath, h: float):
	"""The two dots of a colon in a text's outline, as (top, bottom) rects, or None. A dot is a small contour (not a
	counter: nothing around it holds it) and the two are the same size, one above the other."""
	rects = [polygon.boundingRect() for polygon in path.toSubpathPolygons()]
	small = [r for i, r in enumerate(rects)
	         if r.width() <= 0.3 * h and r.height() <= 0.3 * h and r.width() > 0 and not any(j != i and o.contains(r) for j, o in enumerate(rects))]
	best = None
	for i, a in enumerate(small):
		for b in small[i + 1:]:
			top, bottom = (a, b) if a.center().y() < b.center().y() else (b, a)
			if abs(top.center().x() - bottom.center().x()) > 0.1 * top.width() or abs(top.width() - bottom.width()) > 0.15 * top.width():
				continue
			gap = bottom.center().y() - top.center().y()
			if 0.15 * h <= gap <= 0.8 * h and (best is None or gap < best[2]):
				best = (top, bottom, gap)
	return None if best is None else best[:2]


import threading as _threading
_ORBIT_WORKER = _threading.Lock()
_ORBIT_BORN = time.monotonic()
#: Seconds after the app starts before a colon window is baked: the start-up has the CPU first.
ORBIT_ATLAS_MAX = float(_os.environ.get('LEVITY_ORBIT_ATLAS_MAX', '60'))   # the longest wait between two uploads
ORBIT_ATLAS_EVERY = float(_os.environ.get('LEVITY_ORBIT_ATLAS_EVERY', '3'))   # seconds between uploads of a nodule's frames while they are still being lit
ORBIT_LIGHT_STEP = float(_os.environ.get('LEVITY_ORBIT_LIGHT_STEP', '0.1'))   # the light that re-lights every nodule picture moves in steps this big (was 0.03: a relight every couple of minutes at low sun)
ORBIT_DUTY = float(_os.environ.get('LEVITY_ORBIT_DUTY', '0.25'))   # the lighting thread rests so that it is busy at most this share of the time
ORBIT_SIGNATURE_REACH = float(_os.environ.get('LEVITY_ORBIT_SIGNATURE_REACH', '0.8'))   # share of a window's half size inside which a changed outline makes the set again (the ones digit's edge is in the rest, and changed every minute)
ORBIT_BAKE_DUTY = float(_os.environ.get('LEVITY_ORBIT_BAKE_DUTY', '0.4'))   # the first bake is busy at most this share of the time (it was back to back: a core for ~10 minutes on lev)
_ORBIT_LOG = bool(_os.environ.get('LEVITY_ORBIT_LOG'))


def _orbitLog(text: str) -> None:
	import sys
	print(f'[orbit {time.monotonic():.1f}] {text}', file=sys.stderr, flush=True)


def _why(old, new) -> str:
	if old is None:
		return 'first'
	names = ('light vector', 'tint', 'ink', 'sky/soften')
	return ', '.join(f'{n} {a} -> {b}' for n, a, b in zip(names, old, new) if a != b) or 'equal?'


def _steps(value, step: float = 0.05):
	"""A key made of floats, rounded to `step`: the sky's ambient colour moves a little at every reading, and a key that follows it exactly
	made the orbit's lighting thread start over on all ~330 pictures again and again (lev run 33b: 21-47% CPU at idle with the bake on)."""
	if isinstance(value, (tuple, list)):
		return tuple(_steps(v, step) for v in value)
	if isinstance(value, float):
		return round(value / step) * step
	return value


def _sticky(prev, value, step: float):
	"""`_steps` with a dead band: the old rounded value is kept until the new one is clearly (0.75 of a step) away from it, so a reading that
	sits on a rounding boundary does not flip the key back and forth (lev run 36: the height key flipped 74/75 six times in 28 minutes)."""
	if isinstance(value, (tuple, list)):
		prev = prev if isinstance(prev, tuple) and len(prev) == len(value) else (None,) * len(value)
		return tuple(_sticky(p, v, step) for p, v in zip(prev, value))
	if isinstance(value, float):
		if isinstance(prev, float) and abs(value - prev) < 0.75 * step:
			return prev
		return round(value / step) * step
	return value


ORBIT_RELIGHT_GAP = float(_os.environ.get('LEVITY_ORBIT_RELIGHT_GAP', '60'))   # seconds: the light that re-lights every nodule picture changes at most this often
ORBIT_FREEZE = bool(_os.environ.get('LEVITY_ORBIT_FREEZE'))   # bench: the sets are made and shown, but the nodules stand still (frame 0)
ORBIT_LIGHT_LOCK = bool(_os.environ.get('LEVITY_ORBIT_LIGHT_LOCK'))   # bench: the first light is the only one, so a finished set is never lit again
ORBIT_SETS: list = []   # every set made (bench: `orbitState`)
ORBIT_STATS = {'blits': 0}   # pictures put on screen by the blit tick


def orbitState() -> dict:
	"""For the bench: how far the orbit sets are (frames made, lit with the wanted light) and how many nodule pictures were shown."""
	live = [m for m in ORBIT_SETS if m is not None and not m.stop.is_set()]
	ORBIT_SETS[:] = live
	made = sum(m.status()['made'] for m in live)
	frames = sum(m.frames for m in live)
	lit = all(m.want is not None and m.lit == m.want[0] for m in live)
	return {'sets': len(live), 'made': made, 'frames': frames, 'ready': bool(live) and made == frames and lit, 'blits': ORBIT_STATS['blits']}


ORBIT_START_AFTER = float(_os.environ.get('LEVITY_ORBIT_START_AFTER', '45'))


def _backgroundThread() -> None:
	"""Ask the system to run this thread behind the GUI thread (macOS QoS background, a nice value elsewhere)."""
	try:
		import ctypes
		import sys
		if sys.platform == 'darwin':
			ctypes.CDLL('/usr/lib/libSystem.B.dylib').pthread_set_qos_class_self_np(0x09, 0)
		elif hasattr(_os, 'setpriority'):
			import threading
			_os.setpriority(_os.PRIO_PROCESS, threading.get_native_id(), 10)
	except Exception:  # noqa: BLE001
		pass


def orbitStatus(layer) -> list:
	"""How far a goo layer's colon windows are baked: [{'frames', 'made', 'ready'}, ...] (top, bottom), for health checks."""
	made = layer.__dict__.get('_orbitBake')
	return [] if made is None else [p.status() for p in made.patches if p is not None]


class _Signature(list):
	"""The points of `_orbitSignature`, and how far from the dot they were taken (`reach`)."""
	reach: float = 0.0


def _sameSignature(a, b, tolerance: float = 1.0) -> bool:
	"""Whether two `_orbitSignature`s are the same outline near a dot (to a pixel or so: the colon moves with the digits). The points
	are matched by place, not by their number in the path: a digit of another width or shape elsewhere in the string moves the numbering
	of everything after it. A point that has no partner but lies at the very edge of the reach is not a difference: the colon moves a
	pixel or two with the digits and an outline crosses that edge back and forth (lev run 35: a 150 and a 180 frame set made again at
	most minutes, though nothing inside the window had changed)."""
	edge = max(getattr(a, 'reach', 0.0), getattr(b, 'reach', 0.0))
	slack = 3.0 * tolerance if edge else -1.0
	free = [(u, v) for _, u, v in b]
	for _, x, y in a:
		for n, (u, v) in enumerate(free):
			if abs(x - u) <= tolerance and abs(y - v) <= tolerance:
				del free[n]
				break
		else:
			if max(abs(x), abs(y)) < edge - slack:
				return False
	return all(max(abs(u), abs(v)) >= edge - slack for u, v in free)


def _orbitLetters(mask, content, nodule=None):
	"""The window's letters with the nodule: the content's mask, and the nodule's disk laid over it. The disk goes
	into the mask and not into the outline, because an outline's fill rule is its own: a joined icon comes back
	odd-even filled, where an ellipse overlapping a stroke would be a hole, not a bump."""
	import numpy as np
	letters = mask(content)
	if nodule is not None:
		letters = np.maximum(letters, mask(nodule))
	return letters


def _orbitDelta(body, base):
	"""What a nodule adds to the picture of the still: premultiplied RGBA that, laid over `base` with source-over, gives
	`body`. Where body is no more than base there is nothing (alpha 0); where it covers more (the nodule's ink, the
	bridge it throws, its shadow) the alpha is the share of what was uncovered; and where base and body are solid and
	the shading has moved (the light on a dot as a nodule runs into it) the colour is replaced."""
	import numpy as np
	a0, a = base[..., 3], body[..., 3]
	grow = np.where(a - a0 > 0.004, np.clip((a - a0) / np.maximum(1.0 - a0, 1e-3), 0.0, 1.0), 0.0)
	moved = np.abs(body[..., :3] - base[..., :3]).max(axis=-1)
	# A moved shade is a colour change on ink still there; where the frame has no ink under a solid base
	# (the field reflowed, or an odd-even overlap cut a hole) there is nothing to lay over the still.
	solid = np.clip((a0 - 0.95) * 20.0, 0.0, 1.0) * np.clip((a - 0.95) * 20.0, 0.0, 1.0)
	ax = np.maximum(grow, np.clip(moved * 10.0, 0.0, 1.0) * solid)
	out = np.empty_like(body)
	out[..., :3] = np.minimum(np.clip(body[..., :3] - base[..., :3] * (1.0 - ax)[..., None], 0.0, None), ax[..., None])
	out[..., 3] = ax
	return out


def timed(name, label=None):
	"""A decorator that logs how long the GUI thread spent in `name` when `LEVITY_CHANGE_LOG` is set."""
	def wrap(function):
		if not CHANGE_LOG:
			return function
		import functools
		from LevityDash.lib.ui.frontends.PySide import qtLogger

		@functools.wraps(function)
		def run(*args, **kwargs):
			t = time.perf_counter()
			try:
				return function(*args, **kwargs)
			finally:
				try:
					which = f' [{label(args[0])}]' if label is not None and args else ''
				except Exception:  # noqa: BLE001
					which = ''
				line = f'changelog {name}{which} {(time.perf_counter() - t) * 1000:.0f} ms'
				qtLogger.getChild('Change').warning(line)
				print(line, flush=True)
		return run
	return wrap
_landed: list = []
_lander = None


def _landerOnGui():
	"""A QObject that lives on the GUI thread, so a worker's signal runs `_land` there (a `QTimer.singleShot` from a plain
	Python thread has no event loop to fire on)."""
	global _lander
	if _lander is None or not isValid(_lander):
		from PySide6.QtCore import QObject, Signal

		class Lander(QObject):
			ready = Signal()

		_lander = Lander()
		_lander.ready.connect(lambda: _land())
	return _lander


@timed('goo-land')
def _land() -> None:
	"""GUI thread: put the goo pictures the workers finished in place (a stale one, from a rebuilt layer, is dropped)."""
	while _landed:
		ref, generation, ctx, path, h, made = _landed.pop(0)
		layer = ref()
		if layer is None or not isValid(layer.item) or getattr(layer, '_asyncGeneration', 0) != generation or layer.effect is None:
			continue
		try:
			if made is None:
				layer._build_goo(path, h, None)
				layer._disposeStale()
				continue
			if isinstance(made, QImage):   # the GPU's picture (googpu), made on the worker
				shown = layer._gooItem(ctx, QPixmap.fromImage(made), layer.item)
			else:
				shown = layer._gooItem(ctx, layer._gooPixmap(ctx, made[0]), layer.item)
			layer.children.append(shown)
			layer._disposeStale()
			layer._hover = None
			layer._wobble = None
		except RuntimeError:
			pass


class TextEffectLayer:
	"""The children one text item has for its effect. Owned by the item; rebuilt when the outline changes."""

	def __init__(self, item):
		self.item = item
		self.effect: Optional[TextEffect] = None
		self.children: list[QGraphicsPathItem] = []
		self.stack: tuple = ()
		self._wobble = None
		self._hover = None
		self._built: Optional[tuple] = None  # (light azimuth, altitude) a sun-following look was built for
		self._base: Optional[TextEffect] = None   # the effect as written; `effect` is this with the thermal look laid over it
		self._baseStack: tuple = ()
		self._stackDerived = False
		self._iconFeed = None                     # (key, feed) the goo's `icon` follows
		self._iconMade: list = []                 # the newest few `gooicon.IconGoo`: outlines with their icon, and whose colours are where
		self._iconShown: Optional[str] = None     # the kind the picture up now was built with
		self._thermal = None                      # the `thermal.Resolved` in force (None: no thermal key, or a comfortable temperature)

	# -- what the light is --

	def _light(self, effect: Optional[TextEffect] = None) -> lightlib.Light:
		effect = effect or self.effect   # (never swap `self.effect` for another: goo worker threads read it while the GUI thread does)
		fixed = lightlib.parse(effect.light) if effect.light is not None else None
		if fixed is not None:
			return fixed
		if effect.style != 'shadow':
			return lightlib.surface(lightlib.current())   # a lit shape follows the sun too, but never goes flat
		return lightlib.current()

	def _tint(self, effect: Optional[TextEffect] = None) -> tuple[float, float, float]:
		"""The colour of the light on this effect: the sky's (`lib/light.tint`) when it follows the sun, else white."""
		effect = effect or self.effect
		if effect is None or not effect.usesSun:
			return (1.0, 1.0, 1.0)
		return lightlib.tint(lightlib.current())

	def _lookKey(self, light: lightlib.Light) -> tuple:
		"""What a built look depends on: the light's direction, its colour and how soft a shadow is."""
		follows = self.effect is not None and self.effect.usesSun
		sky = (round(lightlib.overcast(), 2), lightlib.sky(lightlib.current()).ambient) if follows else (0.0, (1.0, 1.0, 1.0))
		return (light.azimuth, light.altitude, self._tint(), lightlib.soften(light), *sky)

	def _lean(self, light: lightlib.Light) -> tuple[float, float]:
		"""Which way a shadow falls in the text's own coordinates (y down), with its reach as a share of the longest."""
		bearing = None
		if light.body != 'fixed':
			try:
				bearing = facinglib.resolveFacing(default=None)
			except facinglib.FacingError:
				bearing = None
		dx, dy = lightlib.lean(light, bearing)
		# the text may be rotated (a dial label): turn the shadow back so it stays a shadow on the screen
		if _threading.current_thread() is _threading.main_thread():
			angle = math.radians(self.item.rotation() + (self.item.parentItem().rotation() if self.item.parentItem() else 0))
			self._leanAngle = angle
		else:
			angle = getattr(self, '_leanAngle', 0.0)   # a goo worker: the item is the GUI thread's (a paint may be walking it), so use what it last read
		if angle:
			c, s = math.cos(-angle), math.sin(-angle)
			dx, dy = dx * c - dy * s, dx * s + dy * c
		return dx, dy

	# -- building --

	def set(self, effect: Optional[TextEffect]) -> None:
		if effect is None or self.effect is None or effect.icon != self.effect.icon:
			self._iconMade = []   # kept by weather and text only: another size or gap is another outline
		self._base = effect
		self._baseStack = tuple(self.stack)
		self.effect = effect
		self._followIcon()
		self.rebuild()

	# -- the weather icon (`icon`, gooicon.py) --

	def _followIcon(self) -> None:
		"""Listen to the key this goo's `icon` follows, and let go of the one before."""
		icon = self._base.icon if self._base is not None else None
		key = icon.key if icon is not None and icon.kind is None else None
		if self._iconFeed is not None:
			if self._iconFeed[0] == key:
				return
			self._iconFeed[1].close()
			self._iconFeed = None
		if key is None:
			return
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openCurrent
		ref = weakref.ref(self)

		def changed(_value=None):
			if (layer := ref()) is not None:
				layer._iconChanged()

		self._iconFeed = (key, openCurrent(key, changed))

	def _iconChanged(self) -> None:
		"""The weather (or day into night) changed: build the goo again if that is another icon, on a worker, with the old one up until then."""
		if not isValid(self.item):
			if self._iconFeed is not None:
				self._iconFeed[1].close()
				self._iconFeed = None
			return
		if self.effect is None or self.iconKind() == self._iconShown or self.item.path().isEmpty():
			return
		self._iconLater = True
		try:
			self.rebuild()
		finally:
			self._iconLater = False

	def iconKind(self) -> Optional[str]:
		"""The icon this effect shows now, or None: no `icon`, or no reading yet."""
		icon = self.effect.icon if self.effect is not None else None
		if icon is None:
			return None
		if icon.kind is not None:
			return icon.kind
		if self._iconFeed is None:
			return None
		from LevityDash.lib.ui.frontends.PySide import gooicon
		light = lightlib.current()
		night = light.sun < -0.8 if light.sun is not None else light.body in ('moon', 'none')
		return gooicon.kindOf(self._iconFeed[1].get(), night)

	def _withIcon(self, path: QPainterPath) -> QPainterPath:
		"""`path`, a silhouette, with the weather joined to it."""
		kind = self.iconKind()
		if kind is None or path.isEmpty():
			return path
		made = next((m for m in self._iconMade if m.kind == kind and m.text == path), None)
		if made is None:
			from LevityDash.lib.ui.frontends.PySide import gooicon
			icon = self.effect.icon
			dots = _colonDots(path, path.boundingRect().height())
			middle = (dots[0].top() + dots[1].bottom()) / 2 if dots is not None else None
			# a look is solid, not a goo field: its icon's parts are swelled a little so a sun's rays meet its disc
			made = gooicon.join(kind, QPainterPath(path), icon.size, icon.gap, icon.neck, middle, fuse=LOOK_ICON_FUSE if self.effect.isLook else 0.0)
			if made is None:
				return path
			self._iconMade = [*self._iconMade[-3:], made]
		return made.path

	def _iconOf(self, path: Optional[QPainterPath]):
		return next((m for m in self._iconMade if m.path == path), None) if path is not None and self._iconMade else None

	def _iconPaint(self, ctx, new, old=None):
		"""What gives a picture its colours when it holds an icon: `paint(t)`, the ink of every pixel, `t` of the way from `old`'s to
		`new`'s through a change. None without an icon. The colours are worked out on first use, on whatever thread that is."""
		if new is None and old is None:
			return None
		import threading
		from LevityDash.lib.ui.frontends.PySide import gooicon
		lock, kept, ink = threading.Lock(), {}, QColor(ctx.ink)

		def one(which, made):
			with lock:
				if which not in kept:
					kept[which] = gooicon.paint(ctx, made, ink)
				return kept[which]

		def flat():
			return (ink.redF(), ink.greenF(), ink.blueF())

		def paint(t: float = 1.0):
			import numpy as np
			if old is None and t >= 1.0 or old is new:
				return one('new', new)
			t = t * t * (3 - 2 * t)
			a = one('old', old) if old is not None else np.array(flat(), np.float32)
			b = one('new', new) if new is not None else np.array(flat(), np.float32)
			return (a + (b - a) * np.float32(t)).astype(np.float32)

		return paint

	def _thermalTemperature(self, setting) -> Optional[float]:
		"""The temperature (°C) this goo's `thermal` key asks for: the number written in it, or, when it follows the
		label (`temperature: value`, the default), the reading the item shows, converted from whatever unit it has.
		None when there is no reading yet (a placeholder, text): the effect is then left as written."""
		if not setting.follow:
			return setting.temperature
		value = getattr(self.item, 'value', None)
		if value is None or isinstance(value, (bool, str)):
			return None
		try:
			known = celsiusOf(value)   # a unitcorn temperature, wrapped in an observation or not, knows its Celsius; a plain number is taken as °C
			value = value if known is None else known
			celsius = float(value)
		except (TypeError, ValueError, ArithmeticError):
			return None
		return celsius if celsius == celsius and -90.0 <= celsius <= 70.0 else None

	def _thermalAxesSet(self, axes) -> bool:
		"""Give the item the font axes (`ROND`, `wght`) this temperature asks for, or None for the label's own. The outline every
		effect is built from changes with it, so the item lays its text out again (which sets this effect again, now with
		nothing left to change). True when it did, and this build is stale."""
		item = self.item
		if getattr(item, '_thermalAxes', None) == axes or not isValid(item) or not hasattr(item, '_thermalAxes'):
			return False
		item._thermalAxes = axes
		item.updateTransform(reason='thermal-axes')
		return True

	def _thermalApply(self) -> bool:
		"""Lay the thermal look over the effect as written: `self.effect` (and the goo in `self.stack`) become the goo for
		this temperature, and `self._thermal` what the overlay needs. No `thermal` key, or a comfortable temperature:
		the effect is the one written, untouched. True when the roundness changed the outline and the item laid
		itself out again (that pass built the effect): nothing is left to build here."""
		base = self._base
		self._thermal = None
		if self._stackDerived:   # last time the goo in the stack was the derived one: put back the one as written
			self.stack = self._baseStack
			self._stackDerived = False
		setting = getattr(base, 'thermal', None) if base is not None else None
		self.effect = base
		if setting is None or base.style != 'goo':
			return self._thermalAxesSet(None)
		ownAxes = getattr(self.item, '_axisSettings', lambda own=False: {})(own=True)
		temperature = self._thermalTemperature(setting)
		if temperature is None:
			return self._thermalAxesSet(None)
		resolved = thermallib.resolve(setting.spec, temperature, ink=self._inkHex(), base=thermallib.baseOf(base),
		                              rond=ownAxes.get('ROND'), wght=ownAxes.get('wght', getattr(self.item, '_ownWeight', lambda: None)()))
		if resolved.neutral:
			return self._thermalAxesSet(None)
		if self._thermalAxesSet(resolved.axes):
			return True
		derived = thermallib.apply(base, resolved, still=bool(getattr(self.item, '_thermalStill', False)))
		self.effect = derived
		self._thermal = resolved
		self.stack = tuple(derived if e is base else e for e in self._baseStack)
		self._stackDerived = True
		return False

	def _thermalInk(self) -> QColor:
		"""The ink of this goo: the label's, or the thermal gradient's colour for this temperature."""
		ink = self._ink()
		if self._thermal is not None and (hexed := self._thermal.overrides.get('ink')):
			recoloured = QColor(hexed)
			recoloured.setAlphaF(ink.alphaF())
			return recoloured
		return ink

	def _inkHex(self) -> str:
		ink = self._ink()
		return thermallib.rgbToHex((ink.redF(), ink.greenF(), ink.blueF()))

	def clear(self, keep: bool = False) -> None:
		"""Drop the children. With `keep` they stay on screen (as `_stale`) until the picture being made on a worker lands."""
		if '_lookGeneration' in self.__dict__:
			from LevityDash.lib.ui.frontends.PySide import lookpicture
			lookpicture.drop(self)
		self._asyncGeneration = getattr(self, '_asyncGeneration', 0) + 1  # a picture still being made for the old look is dropped
		if keep:
			self.__dict__.setdefault('_stale', []).extend(self.children)
		else:
			self._disposeAll(self.children)
			self._disposeStale()
		self.children = []
		self._built = None
		if (orbit := self.__dict__.pop('_orbit', None)) is not None:
			orbit.timer.stop()
			orbit.drop()

	def stopOrbit(self) -> None:
		"""Stop the workers baking this layer's colon windows and let go of what they made."""
		made = self.__dict__.pop('_orbitBake', None)
		if made is not None:
			for p in made.patches:
				if p is not None:
					p.stop.set()
					p.baked = [None] * len(p.baked)
					p.images.clear()
					p.pixmaps.clear()

	@staticmethod
	def _disposeAll(children) -> None:
		from LevityDash.lib.ui.frontends.PySide import itemLifetime
		for child in children:
			if isValid(child):
				itemLifetime.dispose(child)

	def _disposeStale(self) -> None:
		stale = self.__dict__.pop('_stale', None)
		if stale:
			self._disposeAll(stale)

	def _child(self, path: QPainterPath, brush: QBrush, pen: QPen = None, z: float = -1.0, pos: QPointF = None, opacity: float = 1.0) -> QGraphicsPathItem:
		child = QGraphicsPathItem(path, self.item)
		child.setBrush(brush)
		child.setPen(pen if pen is not None else QPen(Qt.PenStyle.NoPen))
		child.setZValue(z)
		if z < 0:
			child.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, True)
		child.setOpacity(opacity)
		child.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		child.setAcceptHoverEvents(False)
		# A look is built once and then sits still, but every repaint of the card it is on stroked and filled its
		# glyph outlines again (a 9-layer shadow and a 6-strip bevel at device resolution is most of a frame on the
		# wall display). A cached copy is blitted instead; a rebuild makes a new item, so a changed look is never stale.
		from LevityDash.lib.ui.frontends.PySide.utils import cacheItem
		cacheItem(child)
		if pos is not None:
			child.setPos(pos)
		self.children.append(child)
		return child

	def _ink(self) -> QColor:
		item = self.item
		ink = getattr(item, '_effectInk', None)
		if ink is not None:
			return QColor(ink)  # a goo item paints nothing itself; it stored the colour for this picture
		brush = item.brush()
		if brush.style() != Qt.BrushStyle.NoBrush:
			return brush.color()
		return item.pen().color()

	@timed('effect-rebuild')
	def rebuild(self) -> None:
		if self._base is not None:
			if self._thermalApply():
				return
		elif getattr(self.item, '_thermalAxes', None) is not None and self._thermalAxesSet(None):
			return
		effect, item = self.effect, self.item
		if effect is not None and effect.isLook and isValid(item) and not item.path().isEmpty():
			self._rebuildLook()
			return
		# A still goo is made on a worker when a change animation covers it, or the host asks (the lab, so a slider
		# never freezes the window); the old picture stays up until the new one lands.
		lazy = (effect is not None and effect.style == 'goo' and not effect.wobble and effect.hover <= 0 and ASYNC_GOO
		        and (getattr(item, '_changePending', False) or getattr(item, '_effectAsync', False) or self.__dict__.get('_iconLater', False)) and bool(self.children)
		        and not self._gpuGooHere())   # the OpenGL path makes it in a few ms on this thread; wgpu's still goes to a worker
		self.clear(keep=lazy)
		_layers.discard(self)
		_wobblers.discard(self)
		self._wobble = None
		self._hover = None
		if effect is None or effect.style != 'goo' or effect.orbit <= 0 or effect.wobble or effect.hover > 0 or not isValid(item):
			self.stopOrbit()   # a window baked for a colon that is no longer drawn is ~100 MB and two threads for nothing
		if effect is None or not isValid(item) or item.path().isEmpty():
			self._disposeStale()
			return
		path = self.silhouette(item.path())
		h = self._unit(path)
		self._iconShown = self.iconKind()
		if h <= 0:
			self._disposeStale()
			return
		light = self._stackLight()
		if effect.usesSun or (effect.style == 'goo' and any(e.usesSun for e in self.stack)):
			_layers.add(self)
			_ensureTimer()
		goo = next((e for e in self.stack if e.style == 'goo'), None)
		if goo is not None and effect is not goo and effect.style in ('bevel', 'shadow'):
			self._disposeStale()
			return  # the goo draws these two itself, from its own blob
		dots = None
		if effect.style == 'goo' and effect.orbit > 0 and not effect.wobble and effect.hover <= 0:
			made = self._iconOf(path)   # raindrops are not the colon's dots
			dots = _colonDots(path if made is None else made.text, h)   # the nodules are drawn over the still, which keeps the dots
		if effect.style == 'goo' and not effect.wobble and effect.hover <= 0 and (getattr(item, '_changePending', False) or getattr(item, '_effectAsync', False) or self.__dict__.get('_iconLater', False)) and ASYNC_GOO and not self._gpuGooHere():
			self._build_goo_async(path, h, light)
		elif self._thermal is not None and self._thermal.solid is not None:
			self._buildThermalSolid(path, h)   # cut ice: its own picture, not the bevel's strips
		else:
			getattr(self, f'_build_{effect.style}')(path, h, light)
		if dots is not None:
			self._build_orbit(path, dots, h)
		self._built = self._lookKey(light)

	def _rebuildLook(self) -> None:
		"""A look (`lib/ui/textlooks`) is a picture made on a worker (`lookpicture.py`): the one already up stays until
		the new one lands, so only what another style left behind is cleared here."""
		from LevityDash.lib.ui.frontends.PySide import lookpicture
		picture = self.__dict__.get('_lookItem')
		field = self.__dict__.get('_lookField')
		if field is not None and (self.effect is None or self.effect.style != getattr(field, 'lookName', self.effect.style)):
			from LevityDash.lib.ui.frontends.PySide import fireflies
			fireflies.drop(self)   # another look: the old fireflies do not stay over it while its picture is made
		lookpicture.orbitChanged(self)   # another effect: a Quick sprite orbit does not stay over the old picture
		self._asyncGeneration = getattr(self, '_asyncGeneration', 0) + 1
		self._disposeAll([c for c in self.children if c is not picture])
		self._disposeStale()
		self.children = [] if picture is None else [picture]
		self._built = self._wobble = self._hover = None
		self._iconShown = self.iconKind()
		_wobblers.discard(self)
		self.stopOrbit()
		if (orbit := self.__dict__.pop('_orbit', None)) is not None:
			orbit.timer.stop()
			orbit.drop()
		if self.effect.usesSun:
			_layers.add(self)
			_ensureTimer()
		else:
			_layers.discard(self)
		lookpicture.request(self)

	def _buildThermalSolid(self, path: QPainterPath, h: float) -> None:
		"""A goo that has gone cold is cut ice: the letters as one picture (`thermal_overlay.ice`): the ice gradient across
		each glyph, a crisp chamfer with a lit facet and a dark one, and a light frost on the flat face. Drawn at twice
		the device resolution and averaged down, so the facet edges are sharp."""
		import numpy as np
		from PySide6.QtGui import QImage, QPainter, QPixmap
		from PySide6.QtWidgets import QGraphicsPixmapItem
		from LevityDash.lib.ui import thermal_overlay
		ink = self._thermalInk()
		rect = path.boundingRect()
		pad = 0.04 * h
		box = rect.adjusted(-pad, -pad, pad, pad)
		scale = 1.0
		if (scene := self.item.scene()) is not None and scene.views():
			t = self.item.deviceTransform(scene.views()[0].viewportTransform())
			scale = math.hypot(t.m11(), t.m12()) or 1.0
		ss = 2
		scale = min(scale, math.sqrt(MAX_GOO_PIXELS / max(box.width() * box.height(), 1e-6)))
		w, hh = max(2, math.ceil(box.width() * scale)), max(2, math.ceil(box.height() * scale))
		W, H = w * ss, hh * ss
		image = QImage(W, H, QImage.Format.Format_Alpha8)
		image.fill(0)
		painter = QPainter(image)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		painter.scale(scale * ss, scale * ss)
		painter.translate(-box.left(), -box.top())
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QColor(255, 255, 255))
		painter.drawPath(path)
		painter.end()
		blob = np.frombuffer(image.constBits(), np.uint8).reshape(H, image.bytesPerLine())[:, :W].astype(np.float32) / 255
		out = thermal_overlay.ice(blob, h * scale * ss, self._thermal.overlay, self._thermal.solid)
		out = out.reshape(hh, ss, w, ss, 4).mean(axis=(1, 3))   # premultiplied, so a plain average is the right downsample
		rgba = (np.clip(out, 0, 1) * ink.alphaF() * 255 + .5).astype(np.uint8)
		picture = QImage(rgba.data, w, hh, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
		shown = QGraphicsPixmapItem(QPixmap.fromImage(picture), self.item)
		shown.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
		shown.setPos(box.topLeft())
		shown.setScale(1.0 / scale)
		shown.setZValue(0.2)
		shown.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.children.append(shown)

	def _unit(self, path: QPainterPath) -> float:
		"""The size every share is of: a text's height; a shape (`shapeeffect.py`) names its own, its thickness."""
		return getattr(self.item, 'effectUnit', None) or path.boundingRect().height()

	def silhouette(self, path: QPainterPath, icon: bool = True) -> QPainterPath:
		"""The outline the reader sees. `corner` fattens the glyphs with a wide pen at paint time, so `path()` is the
		lightened skeleton: an effect built from it sits inside the painted letters (a goo that blooms inward, the text
		showing around it). Stroke the path by that pen first, so every effect follows the real silhouette.
		`icon` False leaves the weather icon out: the colon's dots are found on the letters alone."""
		if (width := getattr(self.item, '_cornerWidth', 0.0)) > 0:
			stroker = QPainterPathStroker()
			stroker.setWidth(width)
			stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
			stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
			path = path.united(stroker.createStroke(path))
		return self._withIcon(path) if icon and self.effect is not None and self.effect.icon is not None else path

	def _shadowBlur(self, light: lightlib.Light, h: float) -> float:
		"""The far layer's blur radius for this light, in the text's units."""
		return self.effect.softness * h * lightlib.soften(light) * shadowstack.SPREAD

	def _build_shadow(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		"""The three layers of `lib/shadowstack.py`, baked into one picture (`lib/ui/shadows.py`) behind the letters. The
		light's own strength is the item's opacity, so a fading light costs nothing."""
		from PySide6.QtGui import QPixmap
		from PySide6.QtWidgets import QGraphicsPixmapItem
		from LevityDash.lib.ui import shadows
		if path.isEmpty() or h <= 0:
			return
		effect, scale = self.effect, self._viewScale()
		offset = self._offset(light, h)
		layers = shadowstack.stack(offset.x(), offset.y(), self._shadowBlur(light, h))
		image, box = shadows.stackImage(path, layers, scale, _colour(effect.color, QColor(0, 0, 0)), min(1.0, SHADOW_DARK * math.sqrt(max(0.0, effect.strength))))
		child = QGraphicsPixmapItem(QPixmap.fromImage(image), self.item)
		child.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
		child.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, True)
		child.setZValue(-1.0)
		child.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		child.setAcceptHoverEvents(False)
		child.setPos(box.topLeft())
		child.setScale(box.width() / image.width())
		child.setOpacity(lightlib.shadowStrength(light))
		self.children.append(child)
		self._shadowAt = (offset, scale)

	_shadowAt: tuple = (QPointF(0, 0), 1.0)   # the far layer's offset the shadow was built for, and device pixels per unit

	def _viewScale(self) -> float:
		"""Device pixels per unit of the text's own coordinates."""
		if (scene := self.item.scene()) is not None and scene.views():
			t = self.item.deviceTransform(scene.views()[0].viewportTransform())
			return math.hypot(t.m11(), t.m12()) or 1.0
		return 1.0

	_halo: tuple = ('light', 0.0, 0.0)   # (tone, ink mix, halo) the `readable` look was built for

	def _backdrop(self):
		"""`readability.Levels` of the sky behind this label, from the scene's quarter-size ground (cheap and already
		blurred); `None` when there is no scene or no ground to read."""
		item = self.item
		scene = item.scene() if isValid(item) else None
		if scene is None or not hasattr(scene, 'blurredGround'):
			return None
		try:
			image, scale = scene.blurredGround()
			rect = item.mapRectToScene(item.boundingRect()).translated(-scene.sceneRect().topLeft())
			x0, y0 = max(0, int(rect.left() * scale)), max(0, int(rect.top() * scale))
			x1, y1 = min(image.width(), int(rect.right() * scale) + 1), min(image.height(), int(rect.bottom() * scale) + 1)
			if x1 <= x0 or y1 <= y0:
				return None
			import numpy as np
			picture = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
			return readability.measure(picture[y0:y1, x0:x1, :3])
		except Exception:  # noqa: BLE001 - a label must never fail to draw for want of a sky
			return None

	def _readableWants(self) -> tuple:
		ink = self._ink()
		return readability.adapt(readability.inkLuma(ink.redF(), ink.greenF(), ink.blueF()), self._backdrop())

	def _build_readable(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		"""The ink moved toward white or black over the letters (an overlay of the same glyphs at `mix` opacity: no
		recolouring of the item), and a halo only where that is not enough."""
		effect = self.effect
		tone, mix, strength = self._halo = self._readableWants()
		if strength > 0:
			colour = _colour(effect.color, QColor(0, 0, 0) if tone == 'light' else QColor(255, 255, 255))
			soft = effect.depth * h
			each = 0.5 * effect.strength * strength / SHADOW_LAYERS * 1.6
			for k in range(SHADOW_LAYERS):
				layer = QColor(colour)
				layer.setAlphaF(min(1.0, each))
				pen = None
				if k:
					pen = QPen(layer, 2 * soft * k / (SHADOW_LAYERS - 1))
					pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
				self._child(path, QBrush(layer), pen, -1.0)
		if mix > 0:
			self._child(path, QBrush(QColor(255, 255, 255) if tone == 'light' else QColor(0, 0, 0)), None, 0.5, None, min(1.0, mix * effect.strength))

	def _offset(self, light: lightlib.Light, h: float, effect: Optional[TextEffect] = None) -> QPointF:
		"""Where a shadow's far layer lies: away from the light, longer as the sun gets lower (`lib/light.reach`)."""
		effect = effect or self.effect
		dx, dy = _unit(*self._lean(light))
		reach = effect.depth * h * lightlib.reach(light)
		if effect.style == 'shadow':
			reach *= shadowstack.REACH
		return QPointF(dx * reach, dy * reach)

	def _toward(self, light: lightlib.Light, h: float) -> QPointF:
		"""A step of the effect's depth toward the light, on the screen."""
		dx, dy = _unit(*self._lean(light))
		d = self.effect.depth * h
		return QPointF(-dx * d, -dy * d)

	def _build_emboss(self, path: QPainterPath, h: float, light: lightlib.Light, pressed: bool = False) -> None:
		effect = self.effect
		toward = self._toward(light, h)
		if pressed:
			toward = QPointF(-toward.x(), -toward.y())
		bright = QColor.fromRgbF(*self._tint())
		bright.setAlphaF(0.55 * effect.strength)
		dark = _colour(effect.color, QColor(0, 0, 0))
		dark.setAlphaF(min(1.0, 0.5 * effect.strength))
		self._child(path, QBrush(bright), z=-1.0, pos=toward, opacity=light.strength or 1.0)
		self._child(path, QBrush(dark), z=-1.0, pos=QPointF(-toward.x(), -toward.y()), opacity=light.strength or 1.0)

	def _build_deboss(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		self._build_emboss(path, h, light, pressed=True)

	def _build_bevel(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		"""A bevel of nested steps: each step is the strip of the face within `k/BEVEL_STEPS` of the edge toward (lit)
		or away from (shade) the light, so the strips pile up toward the edge and the light fades smoothly inward."""
		effect = self.effect
		toward = self._toward(light, h)
		bright = QColor.fromRgbF(*self._tint())
		bright.setAlphaF(min(1.0, 0.9 * effect.strength / BEVEL_STEPS * 1.6))
		dark = _colour(effect.color, QColor(0, 0, 0))
		dark.setAlphaF(min(1.0, 0.7 * effect.strength / BEVEL_STEPS * 1.6))
		feather = effect.spread * h
		for k in range(1, BEVEL_STEPS + 1):
			f = k / BEVEL_STEPS
			lit = path.subtracted(path.translated(-toward.x() * f, -toward.y() * f))
			shade = path.subtracted(path.translated(toward.x() * f, toward.y() * f))
			litPen = shadePen = None
			if feather > 0.5:
				# A soft outline of each strip spreads the shading: larger and softer, same place.
				soft = QColor(bright)
				soft.setAlphaF(bright.alphaF() * 0.5)
				litPen = QPen(soft, feather, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
				softDark = QColor(dark)
				softDark.setAlphaF(dark.alphaF() * 0.5)
				shadePen = QPen(softDark, feather, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
			self._child(lit, QBrush(bright), pen=litPen, z=0.1, opacity=light.strength or 1.0)
			self._child(shade, QBrush(dark), pen=shadePen, z=0.1, opacity=light.strength or 1.0)

	def _build_extrude(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		effect = self.effect
		away = self._toward(light, h)
		away = QPointF(-away.x(), -away.y())
		swept = QPainterPath(path)
		for k in range(1, EXTRUDE_STEPS + 1):
			swept = swept.united(path.translated(away.x() * k / EXTRUDE_STEPS, away.y() * k / EXTRUDE_STEPS))
		side = _colour(effect.color, self._ink().darker(220))
		side.setAlphaF(side.alphaF() * effect.strength)
		self._child(swept, QBrush(side), z=-1.0)

	def _build_goo(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		"""Gooey letters, drawn as one picture (the docs have the whole recipe: `docs/config/dashboard/text-effects.md`).

		The shape (`model`): `field` gives every part of the letters a pull that falls off with distance and sums them,
		so parts join where they are close and keep their own shape where they are not (metaballs); `ramp` is the
		older single ramp out from the nearest letter. Either way an optional finish `blur` and its own threshold
		follow, the eroded core is laid back so nothing thins away, and the picture is built `supersample` times
		finer and scaled down. A `bevel` and a `shadow` in the same list are drawn into this picture from the blob:
		lit as a rounded surface (`shading: surface`) or as the flat bevel's strips, and a shadow of the whole blob."""
		import numpy as np
		from PySide6.QtGui import QImage, QPainter, QPixmap
		from PySide6.QtWidgets import QGraphicsPixmapItem
		from LevityDash.lib.ui.raised import _blur

		effect = self.effect
		ctx = self._gooContext(path, h)
		if self._gpuGoo():   # the whole picture made by the GPU (googpu.py), when this look is one it can make
			from LevityDash.lib.ui.frontends.PySide import googpu
			pixmap = googpu.render(self, ctx, path)
			if pixmap is not None:
				self._hover = None
				self._wobble = None
				self.children.append(self._gooItem(ctx, pixmap, self.item))
				return
		letters = ctx.mask(path)
		shape = _gooField(letters, effect, ctx.px) if effect.model == 'field' else _gooRamp(letters, effect, ctx.px)
		frames = max(2, effect.wobbleFrames) if effect.wobble and effect.wobbleSpeed else 1
		loopSpeed = effect.gooWobbleSpeed
		field = _wobbleField(ctx.H, ctx.W, effect.gooWobble * ctx.px, frames, effect.wobbleSize * ctx.px) if effect.wobble else None
		hover = effect.hover > 0
		pixmaps, ground = [], None
		for index in range(frames):
			blob, core = shape(0.0 if field is None else field(index))
			blob = self._gooFinish(ctx, blob, core)
			if hover:   # the shadow stays on the ground as its own picture (from the still frame) and the blob bobs over it
				body, cast = self._gooPicture(ctx, blob, split=True)
				ground = cast if ground is None else ground
				pixmaps.append(body)
			else:
				pixmaps.append(self._gooPicture(ctx, blob))
		self._hover = None
		if hover:
			under = self._gooItem(ctx, ground, self.item)
			under.setZValue(-0.5)
			under.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, True)
			self.children.append(under)
		shown = self._gooItem(ctx, pixmaps[0], self.item)
		self.children.append(shown)
		if hover:
			self._hover = [shown, under, ctx.box.topLeft(), effect.hover * h, effect.hoverPeriod, ctx.scale, None]
			self._placeHover(time.monotonic())
		self._wobble = (shown, pixmaps, loopSpeed) if len(pixmaps) > 1 else None
		if self._wobble is not None or hover:
			_wobblers.add(self)
			_ensureWobbleTimer()

	def _gpuGoo(self) -> bool:
		"""Whether this layer's goo is made on the GPU (googpu.py: on for this process, a context, a look it can make)."""
		from LevityDash.lib.ui.frontends.PySide import googpu
		if self.effect is None or self.effect.style != 'goo' or not googpu.enabled() or (self._thermal is not None and self._thermal.overlay):
			return False   # a frosted goo is drawn on the CPU (thermal_overlay.py); hot wax is the plain goo with other numbers
		bevel = self._gooParts(self.effect)[0]
		return googpu.eligible(self.effect, bevel) and googpu.usable()

	def _gpuGooHere(self) -> bool:
		"""The GPU makes this goo on the GUI thread (the OpenGL engine only works there); the wgpu one is given to a worker."""
		from LevityDash.lib.ui.frontends.PySide import googpu
		return self._gpuGoo() and googpu.backend() == 'gl'

	def _build_goo_async(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		"""`_build_goo` for a still goo while a change animation is about to cover it: the item is hidden for the length
		of the change, so the picture is made on a worker and put in place when it lands. Made on the GUI thread it
		was ~0.5 s of the minute tick on the 2014 wall display (the clock froze, then the melt began)."""
		import threading
		effect = self.effect
		lander = _landerOnGui()
		ctx = self._gooContext(path, h)
		self._asyncGeneration = generation = getattr(self, '_asyncGeneration', 0) + 1

		gpu = self._gpuGoo()

		def work():
			try:
				made = None
				if gpu:   # the wgpu engine makes the whole picture on this worker (googpu.py); None: this look is the CPU's
					from LevityDash.lib.ui.frontends.PySide import googpu
					made = googpu.renderImage(self, ctx, path)
				if made is None:
					letters = ctx.mask(path)
					shape = _gooField(letters, effect, ctx.px) if effect.model == 'field' else _gooRamp(letters, effect, ctx.px)
					blob, core = shape(0.0)
					blob = self._gooFinish(ctx, blob, core)
					made = self._gooArrays(ctx, blob, False)
			except Exception:  # noqa: BLE001 - the picture is then made on the GUI thread
				made = None
			_landed.append((weakref.ref(self), generation, ctx, path, h, made))
			lander.ready.emit()

		threading.Thread(target=work, name='goo-still', daemon=True).start()

	def _gooContext(self, path: QPainterPath, h: float, extra: Optional[QPainterPath] = None, supersample: Optional[int] = None,
	                maxPixels: int = None):
		"""Where the goo picture sits and how fine it is: the text's box padded for the liquid and the shadow (and
		`extra`, another outline it must also hold, for a change animation), the device scale, and a `mask(path)`
		that draws an outline into it. `supersample` overrides the effect's own."""
		from types import SimpleNamespace
		import numpy as np
		from PySide6.QtGui import QImage, QPainter

		effect = self.effect
		item = self.item
		bevel, shadow = self._gooParts(effect)
		rect = path.boundingRect()
		if extra is not None:
			rect = rect.united(extra.boundingRect())
		offset = QPointF(0, 0)
		reach = 0.0
		soft = 0.0
		if shadow is not None:
			shadowLight = self._lightFor(shadow)
			offset = self._offset(shadowLight, h, shadow)
			soft = shadow.softness * lightlib.soften(shadowLight) * shadowstack.SPREAD
			reach = max(abs(offset.x()), abs(offset.y())) + soft * h * shadowstack.EXTENT
		grow = effect.gooReach + (effect.gooMerge + effect.gooRound + effect.erode if effect.model == 'field' else 0.0) + effect.blur
		thermal = self._thermal if (self._thermal is not None and self._thermal.overlay and extra is None and maxPixels is None) else None
		pad = max(grow * h * 2.0 + effect.wobble * h, reach, 0.12 * h)
		box = rect.adjusted(-pad, -pad, pad, pad)
		scale = 1.0
		if (scene := item.scene()) is not None and scene.views():
			t = item.deviceTransform(scene.views()[0].viewportTransform())
			scale = math.hypot(t.m11(), t.m12()) or 1.0
		pixels = maxPixels or MAX_GOO_PIXELS
		made, was = self._iconOf(path), self._iconOf(extra)
		if made is not None:   # the icon brings its own pixels, so the letters stay as fine as without it
			pixels *= max(1.0, rect.width() / max(made.text.boundingRect().width(), 1e-6))
		scale = min(scale, math.sqrt(pixels / max(box.width() * box.height(), 1e-6)))
		ss = max(1, int(effect.supersample if supersample is None else supersample))
		w, hh = max(2, math.ceil(box.width() * scale)), max(2, math.ceil(box.height() * scale))
		W, H = w * ss, hh * ss

		def mask(outline: QPainterPath):
			image = QImage(W, H, QImage.Format.Format_Alpha8)
			image.fill(0)
			painter = QPainter(image)
			painter.setRenderHint(QPainter.RenderHint.Antialiasing)
			painter.scale(scale * ss, scale * ss)
			painter.translate(-box.left(), -box.top())
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(QColor(255, 255, 255))
			painter.drawPath(outline)
			painter.end()
			return np.frombuffer(image.constBits(), np.uint8).reshape(H, image.bytesPerLine())[:, :W].astype(np.float32) / 255

		ctx = SimpleNamespace(effect=effect, bevel=bevel, shadow=shadow, offset=offset, box=box, scale=scale, ss=ss,
		                       w=w, hh=hh, W=W, H=H, px=h * scale * ss, h=h, mask=mask, ink=self._thermalInk(), soft=soft,
		                       tint=(thermal.overlay.get('lightTint') if thermal is not None else None) or self._gooTint(effect), thermal=thermal)
		ctx.paint = self._iconPaint(ctx, made, was if extra is not None else None) if made is not None or was is not None else None
		return ctx

	def _gooFinish(self, ctx, blob, core):
		"""The finish over the assembled shape: blur it, then cut it. The blur runs nearby shapes together; the cut
		decides where the fused edge lands; the eroded core is laid back so the picture can never thin away."""
		import numpy as np
		effect, px = ctx.effect, ctx.px
		if effect.model == 'field':
			if effect.blur > 0:
				softened = _smooth2d(blob, max(1.0, effect.blur * px), effect.blurShape, effect.blurAspect)
				low = effect.finishCut - effect.finishRange / 2
				blob = np.maximum(np.clip((softened - low) / effect.finishRange, 0.0, 1.0), core)
		else:
			softened = _smooth2d(blob, max(1.0, effect.gooBlur * px), effect.blurShape, effect.blurAspect)
			blob = np.maximum(np.clip((softened - effect.gooCut) / effect.gooRange, 0.0, 1.0), core)
		if effect.smooth > 0 and effect.smooth * px > 0.5:
			blob = np.maximum(_smooth2d(blob, effect.smooth * px, 'gaussian', 1.0), core)  # a last softening of the edge
		return blob

	def _gooPicture(self, ctx, blob, split: bool = False):
		"""One finished picture of a goo blob: its ink lit as a surface (or the bevel's strips), the shadow cast under
		it, the opacity, then averaged back down from the supersampled size."""
		body, ground = self._gooArrays(ctx, blob, split)
		body = self._gooPixmap(ctx, body)
		return (body, self._gooPixmap(ctx, ground)) if split else body

	def _gooArrays(self, ctx, blob, split: bool = False, t: float = 1.0):
		"""The numpy half of `_gooPicture`: (body, ground or None) as float RGBA arrays. Touches no Qt object that
		is not already read, so a change animation can make its frames on a worker thread. `blob` is the finished
		shape, or a `_gooBake` of it, lit from its normal map. `t` is how far a change has come (an icon's colours move with it)."""
		import numpy as np
		effect, bevel, shadow, ink, px = ctx.effect, ctx.bevel, ctx.shadow, ctx.ink, ctx.px
		if not isinstance(blob, np.ndarray):
			return self._gooLit(ctx, blob, split, t)
		H, W = blob.shape
		rgb = None
		if ctx.thermal is not None:   # the colour gradient across each glyph (thermal_overlay.base)
			from LevityDash.lib.ui import thermal_overlay
			rgb = thermal_overlay.base(blob, px, ctx.thermal.overlay)
		if rgb is None and ctx.paint is not None:
			rgb = ctx.paint(t).copy()
		if rgb is None:
			rgb = np.empty((H, W, 3), np.float32)
			rgb[:] = (ink.redF(), ink.greenF(), ink.blueF())
		if bevel is not None and effect.shading == 'surface' or effect.gloss > 0 or effect.rim > 0 or effect.core is not None:
			rgb = self._gooSurface(rgb, blob, effect, bevel, px, ctx.tint)
		elif bevel is not None:
			rgb = self._gooStrips(rgb, blob, bevel, px)
		if ctx.thermal is not None and ctx.thermal.overlay:   # the frosted sheen (thermal_overlay.py)
			from LevityDash.lib.ui import thermal_overlay
			rgb = thermal_overlay.paint(rgb, blob, px, ctx.thermal.overlay)
		cast = None
		if shadow is not None:
			sx, sy = round(ctx.offset.x() * ctx.scale * ctx.ss), round(ctx.offset.y() * ctx.scale * ctx.ss)
			cast = _stackedCast(_castBlurs(blob, ctx.soft * px), sx, sy)
		body, ground = self._gooCompose(ctx, rgb, blob, cast, split)
		return body, ground

	def _gooCompose(self, ctx, rgb, blob, cast, split: bool, table=None, index=None):
		"""Lit colour, blob and the shadow's strength (`cast`, None for no shadow) as premultiplied float RGBA:
		(body, ground or None). The colour is `rgb`, or `table` rows picked by `index` (a baked frame)."""
		import numpy as np
		effect, shadow, ink = ctx.effect, ctx.shadow, ctx.ink
		castScale, sc = 0.0, (0.0, 0.0, 0.0)
		if shadow is not None and cast is not None:
			castScale, sc = self._gooCast(shadow)
		else:
			cast = None
		# `strength` is the blob's opacity: below 1 it lets the dashboard background through, as one picture.
		alpha = max(0.0, min(1.0, effect.strength)) * ink.alphaF()
		if _native.available():
			return _native.compose(blob, cast, rgb, table, index, castScale, sc, alpha, split)
		if rgb is None:
			rgb = table[index]
		H, W = blob.shape
		out = np.zeros((H, W, 4), np.float32)
		if cast is not None:
			cast = cast * castScale
			out[..., 0], out[..., 1], out[..., 2] = sc[0] * cast, sc[1] * cast, sc[2] * cast
			out[..., 3] = cast
		ground = None
		if split:   # the shadow as a picture of its own, so the blob can hover over it
			ground = out
			out = np.zeros((H, W, 4), np.float32)
		inv = 1.0 - blob
		out[..., :3] = rgb * blob[..., None] + out[..., :3] * inv[..., None]
		out[..., 3] = blob + out[..., 3] * inv
		if alpha != 1.0:
			out *= alpha
		return out, ground

	#: The normals' table is this many cells on a side. Specular power tops out near 300, a lobe about 0.06 wide.
	LUT = 128

	def _gooBake(self, ctx, blob):
		"""The light-independent half of a goo frame, so it can be made ahead and lit when it is shown: the blob, its
		normal map as one index into a table of normals (`LUT` squared) per pixel, and the shadow's blur (the
		light only shifts it). None when this goo's shading is not a function of the normal alone (a core, the
		bevel's strips, a flat ink): `_gooArrays` then lights the plain blob as before."""
		import numpy as np
		from types import SimpleNamespace
		effect, bevel, shadow, px = ctx.effect, ctx.bevel, ctx.shadow, ctx.px
		surface = bevel is not None and effect.shading == 'surface' or effect.gloss > 0 or effect.rim > 0 or effect.core is not None
		if ctx.thermal is not None or not surface or (effect.core is not None and effect.coreAmount > 0) or not LUT_SHADING:
			return None
		dome = max(1.5, (effect.dome if effect.dome is not None else 1.7 * (bevel.depth if bevel is not None else 0.04)) * px)
		inside = _edt(blob > 0.5) + (blob - 0.5).clip(-0.5, 0.5)
		n = self.LUT
		if _native.available():
			index = _native.normalIndex(self._gooHeight(inside, effect, bevel, px, dome), n)
		else:
			nx, ny, nz = self._gooNormals(inside, effect, bevel, px, dome)
			ix = np.rint((np.clip(nx, -1, 1) * 0.5 + 0.5) * (n - 1)).astype(np.uint16)
			iy = np.rint((np.clip(ny, -1, 1) * 0.5 + 0.5) * (n - 1)).astype(np.uint16)
			index = iy * n + ix
		# one blur per layer of the stack, not yet shifted: the sun moves them, the blur does not
		cast = _castBlurs(blob, ctx.soft * px) if shadow is not None else None
		return SimpleNamespace(blob=blob, index=index, cast=cast)

	def _gooLitTable(self, ctx):
		"""What the surface looks like for every normal, in the light of now: the shading of `_gooSurface` on an
		n-by-n grid of (nx, ny), flattened to rows of RGB. Made again when the light has moved."""
		import numpy as np
		effect, bevel = ctx.effect, ctx.bevel
		look = self._gooLook(effect, bevel, ctx.tint)
		key = (tuple(round(v, 3) for v in (*look.vector, look.amount, look.dark, look.gloss, look.rim, *look.tone)), tuple(round(v, 3) for v in ctx.tint), ctx.ink.rgba())
		cached = getattr(ctx, 'litTable', None)
		if cached is not None and cached[0] == key:
			return cached[1]
		n = self.LUT
		axis = np.linspace(-1.0, 1.0, n, dtype=np.float32)
		gx, gy = np.meshgrid(axis, axis)   # table[iy, ix]
		gz = np.sqrt(np.clip(1.0 - gx * gx - gy * gy, 0.0, 1.0))
		ink = ctx.ink
		rgb = np.empty((n, n, 3), np.float32)
		rgb[:] = (ink.redF(), ink.greenF(), ink.blueF())
		table = self._gooShade(rgb, gx, gy, gz, effect, bevel, ctx.tint).reshape(n * n, 3)
		ctx.litTable = (key, table)
		return table

	def _gooLitInks(self, ctx):
		"""The lit table for black ink and for white. The light mixes into an ink by the same share whatever its colour, so any
		ink's lit colour lies between the two, which is how a picture with a colour per pixel is lit from tables."""
		from copy import copy
		inks = getattr(ctx, 'litInks', None)
		if inks is None:
			inks = []
			for colour in (QColor(0, 0, 0), QColor(255, 255, 255)):
				one = copy(ctx)
				one.ink, one.litTable = colour, None
				inks.append(one)
			ctx.litInks = inks
		return self._gooLitTable(inks[0]), self._gooLitTable(inks[1])

	def _gooLit(self, ctx, baked, split: bool, t: float = 1.0):
		"""A frame from its `_gooBake`: one lookup per pixel in the lit table, the shadow shifted to where the light
		throws it now, then composed. A few ms where lighting the whole picture was tens."""
		import numpy as np
		paint = ctx.paint(t) if ctx.paint is not None else None
		table = self._gooLitTable(ctx) if paint is None else None
		cast = None
		if baked.cast is not None:
			offset = self._offset(self._lightFor(ctx.shadow), ctx.h, ctx.shadow)   # where the sun throws it now
			sx, sy = round(offset.x() * ctx.scale * ctx.ss), round(offset.y() * ctx.scale * ctx.ss)
			cast = _stackedCast(baked.cast, sx, sy)
		blob = baked.blob
		if blob.dtype == np.uint8:   # kept in 8 bits (`_bake_orbit`)
			blob = blob.astype(np.float32) / 255
		if paint is not None:
			black, white = (lit[baked.index] for lit in self._gooLitInks(ctx))
			return self._gooCompose(ctx, black + (white - black) * paint, blob, cast, split)
		return self._gooCompose(ctx, None, blob, cast, split, table=table, index=baked.index)

	@staticmethod
	def _gooPixmap(ctx, out):
		import numpy as np
		from PySide6.QtGui import QImage, QPixmap
		if _native.available():
			rgba = _native.pixmap(out, ctx.ss)
		else:
			if ctx.ss > 1:   # premultiplied, so a plain average is the right downsample
				out = out.reshape(ctx.hh, ctx.ss, ctx.w, ctx.ss, 4).mean(axis=(1, 3))
			rgba = (np.clip(out, 0, 1) * 255 + .5).astype(np.uint8)
		picture = QImage(rgba.data, ctx.w, ctx.hh, ctx.w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
		return QPixmap.fromImage(picture)

	@staticmethod
	def _gooItem(ctx, pixmap, parent):
		from PySide6.QtWidgets import QGraphicsPixmapItem
		shown = QGraphicsPixmapItem(pixmap, parent)
		shown.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
		shown.setPos(ctx.box.topLeft())
		shown.setScale(1.0 / ctx.scale)
		shown.setZValue(0.05)
		shown.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		return shown

	def gooTransition(self, old: QPainterPath, new: QPainterPath, frames: int, blur: float, morph: str = 'goo'):
		"""The pictures of a liquid change animation for this goo: both outlines are made into this goo's own shape, a
		`lib/ui/liquidmorph.Morph` (`goo`, `blob`, `morph`, `drip`, `fill`, `boil`) gives the shape at each moment,
		and every frame is finished and lit exactly as the goo is, so the change melts milk into milk. Returns
		(picture, context), where `picture(i)` makes frame i (0 to frames - 1), or None if this layer is not a goo.
		A frame costs a few tens of milliseconds, at supersample 1 and `TRANSITION_PIXELS`, since it is seen only in
		motion; `picture.arrays` makes one off the GUI thread."""
		from LevityDash.lib.ui.liquidmorph import Morph
		effect = self.effect
		if effect is None or effect.style != 'goo' or new.isEmpty():
			return None
		h = max(new.boundingRect().height(), old.boundingRect().height(), 1e-6)
		ctx = self._gooContext(new, h, extra=old, supersample=1, maxPixels=TRANSITION_PIXELS)

		gpu = self._gpuGoo()   # the wgpu engine makes the shapes and the lit frames on the workers (googpu.py)

		def shaped(path):
			letters = ctx.mask(path)
			if gpu:
				from LevityDash.lib.ui.frontends.PySide import googpu
				blob = googpu.blobArray(self, ctx, letters)
				if blob is not None:
					return blob
			shape = _gooField(letters, effect, ctx.px) if effect.model == 'field' else _gooRamp(letters, effect, ctx.px)
			blob, core = shape(0.0)
			return self._gooFinish(ctx, blob, core)

		import threading
		made: list = []
		lock = threading.Lock()

		def getShapes():
			# The distance fields of both outlines are the slow part: made on first use, wherever that is (a worker
			# making the frames ahead of the tick, or the tick).
			with lock:
				if not made:
					made.append(Morph(morph, shaped(old), shaped(new), ctx.px, blur))
				return made[0]

		split = effect.hover > 0
		baked: dict = {}

		def bake(i: int):
			"""Frame i's light-independent half (`_gooBake`), kept: made ahead of the tick, it leaves only the lighting
			for the moment the frame is shown. The blob itself when this goo cannot be lit from normals."""
			frame = baked.get(i)
			if frame is None:
				blob = getShapes().shape(i / (frames - 1))
				frame = baked[i] = blob if gpu else (self._gooBake(ctx, blob) or blob)
			return frame

		def arrays(i: int):
			"""Frame i as arrays (`_gooArrays`), for a worker thread; `picture.pixmaps(arrays)` finishes it on the GUI thread."""
			import numpy as np
			frame = bake(i)
			if gpu and not split and isinstance(frame, np.ndarray):
				from LevityDash.lib.ui.frontends.PySide import googpu
				image = googpu.lightImage(self, ctx, frame)
				if image is not None:
					return image, None   # lit and composed on the GPU: a QImage, which `pixmaps` turns into a pixmap
			return self._gooArrays(ctx, frame, split=split, t=i / (frames - 1))

		def picture(i: int):
			body, ground = arrays(i)
			if isinstance(body, QImage):
				return QPixmap.fromImage(body)
			body = self._gooPixmap(ctx, body)
			return (body, self._gooPixmap(ctx, ground)) if split else body

		def pixmaps(made):
			body, ground = made
			if isinstance(body, QImage):
				return QPixmap.fromImage(body)
			body = self._gooPixmap(ctx, body)
			return (body, self._gooPixmap(ctx, ground)) if ground is not None else body

		picture.bake = bake
		picture.frames = frames
		picture.arrays, picture.pixmaps = arrays, pixmaps
		return picture, ctx

	def _build_orbit(self, path: QPainterPath, dots, h: float) -> None:
		"""The nodules of a clock's colon: one circles the top dot every `ORBIT_TOP_S` seconds, one the bottom dot every
		`ORBIT_BOTTOM_S`. Each is a real part of the goo's field, together with the digits around it, so it smears into
		a dot, and into a digit when it passes close (the field decides, as everywhere else in the goo).
		Nothing here replaces the still picture. For each dot a small window of the same field is made twice, once as
		it is (`base`) and once for each moment of the loop, as normal maps (`_gooBake`); what is shown is only what the
		nodule adds, `_orbitDelta(lit moment, lit base)`, laid over the still, so where the nodule is far the picture is
		the still's own and the colour, light and shadow are the digits' by construction (they are one pipeline).
		The loop is periodic and a window depends only on the glyph edges inside it (the digit left of the colon, the
		tens of minutes at its right), so it is made once and kept while those stay (ten minutes, an hour), on a worker,
		and a minute's tick moves nothing but the place it is shown at. Lit by the light of now, a few ms a frame."""
		from types import SimpleNamespace
		effect, item = self.effect, self.item
		radius = dots[0].width() / 2
		nodule = max(0.5, effect.orbit * radius)
		reach = radius + 0.25 * nodule if effect.orbitRadius is None else max(0.0, effect.orbitRadius) * radius   # centre to centre: the nodule overlaps its dot, so it reads as a bump on it
		grow = effect.gooReach + (effect.gooMerge + effect.gooRound + effect.erode if effect.model == 'field' else 0.0) + effect.blur
		span = reach + nodule + max(2.0 * grow * h, 0.06 * h)   # how far from a dot's centre a nodule can change anything
		logh = math.log(max(h, 1e-6)) / 0.06
		previous = self.__dict__.get('_orbitBake')
		if previous is not None and abs(logh - previous.logh) < 1.5:   # a dead band: a height near a rounding boundary does not flip the sets
			logh = previous.logh
		key = (round(radius, 1), round(logh), effect.orbit, effect.orbitTop, effect.orbitBottom, effect.orbitRadius)
		made = self.__dict__.get('_orbitBake')
		if made is None or made.key != key or made.effect != effect or made.stack != tuple(self.stack):
			if _ORBIT_LOG:
				_orbitLog('orbit sets dropped: ' + ('first' if made is None else ', '.join(n for n, c in (('key', made.key != key), ('effect', made.effect != effect), ('stack', made.stack != tuple(self.stack))) if c) + (f' key {made.key} -> {key}' if made.key != key else '')) + f' text {getattr(self.item, "text", None)!r}')
			if made is not None:
				for p in made.patches:
					if p is not None:
						p.stop.set()
			made = self._orbitBake = SimpleNamespace(logh=logh, key=key, effect=effect, stack=tuple(self.stack), patches=[None, None])
		looks = [(period, max(1, min(30, round(fps * base / period))) if period else 0)
		         for period, (base, fps) in zip((effect.orbitTop, effect.orbitBottom), ((ORBIT_TOP_S, ORBIT_TOP_FPS), (ORBIT_BOTTOM_S, ORBIT_BOTTOM_FPS)))]   # the same pixels a frame at any speed
		shown = []
		board = getattr(item.scene(), 'quickBoard', None)
		sprite = board is not None and getattr(board, 'sprites', False)   # the nodules are Quick's own looping pictures (`QuickBoard.setSprite`): no scene item paints or is captured
		holder = self._orbitHolder(sprite)   # on the Quick board the nodules are a card of their own, so a nodule frame does not capture the whole clock again
		for i, dot in enumerate(dots):
			if not looks[i][0]:   # a period of 0 leaves the dot alone
				if made.patches[i] is not None:
					made.patches[i].stop.set()
					made.patches[i] = None
				continue
			centre = dot.center()
			sig = self._orbitSignature(path, centre, span)
			old = made.patches[i]
			if old is None or not _sameSignature(old.sig, sig):
				if _ORBIT_LOG:
					_orbitLog(f'dot {i} set made again: ' + ('none yet' if old is None else f'outline near the dot changed: {len(old.sig)} -> {len(sig)} points, first differences {[(a, b) for a, b in zip(old.sig, sig) if a != b][:2]}') + f' text {getattr(self.item, "text", None)!r}')
				if old is not None:
					old.stop.set()
				old = made.patches[i] = self._bake_orbit(path, centre, sig, span, radius, nodule, reach, h, *looks[i])
			item_ = self._gooItem(old.ctx, _blankPixmap(), holder if holder is not None else item)
			item_.setPos(old.ctx.box.topLeft() + (centre - old.centre))
			item_.setZValue(0.06)
			if holder is None:
				self.children.append(item_)
			shown.append((old, item_))
		if not shown:
			return
		if holder is not None:
			area = QRectF()
			for p, s_ in shown:   # the holder's own rectangle holds every window: the board paints (and skips) by what an item reports
				area = area.united(QRectF(s_.pos(), p.ctx.box.size()))
			holder.setRect(area)
			self.children.append(holder)
			follow = self._orbitFollow(holder, sprite)
		else:
			follow = None
		bevel = self._gooParts(effect)[0]
		state = {}
		held = [0.0, None, 0.0, None]   # when read, what was read, when the key last changed, the key

		def tick():
			"""A blit: the picture for now from what the lighting thread has made (`_bake_orbit`); nothing is computed here."""
			if not all(isValid(s) for _, s in shown):
				if sprite:
					drop()
				return
			if follow is not None:
				follow()
			now = time.time()
			light = None
			for p, s in shown:
				if p.base is None:   # the first pictures are still being made, off the GUI thread
					continue
				if light is None:   # what the lighting thread works toward: the light, ink and tint of now (read twice a second: the tick runs 60 times a second)
					if held[1] is not None and (now - held[0] < 0.5 or ORBIT_LIGHT_LOCK):
						light, ink, tint = held[1]
					else:
						ink, tint = self._ink(), self._gooTint(effect)
						vector = self._gooLightVector(bevel if bevel is not None else effect)
						before = held[1][0] if held[1] is not None else None
						light = (_sticky(before[0] if before else None, tuple(float(v) for v in vector), ORBIT_LIGHT_STEP), _sticky(before[1] if before else None, tuple(float(v) for v in tint), 0.1), ink.rgba(), _sticky(before[3] if before else None, self._lookKey(self._lightFor(bevel if bevel is not None else effect))[4:], 0.05))
						if before is not None and light != before and now - held[2] < ORBIT_RELIGHT_GAP:   # lit again at most once in a while
							light, ink, tint = held[1]
						elif light != before:
							held[2] = now
						held[0], held[1] = now, (light, ink, tint)
				p.want = (light, ink, tint)
				if sprite:
					self._orbitSprite(board, p, s, holder, now)
					continue
				k = 0 if ORBIT_FREEZE else int(now * p.fps) % p.frames
				fresh = p.images.pop(k, None)
				if fresh is not None:
					p.pixmaps[k] = (QPixmap.fromImage(fresh[0]) if fresh[0] is not None else _blankPixmap(), fresh[1], fresh[2])
				if k not in p.pixmaps:   # not made yet: the nearest one made, either side (the coarse pass comes first)
					k = next((j % p.frames for d in range(1, p.frames // 2 + 1) for j in (k - d, k + d) if (j % p.frames) in p.pixmaps), None)
					if k is None:
						continue
				shot = p.pixmaps[k]
				if state.get(id(s)) is shot:
					continue
				state[id(s)] = shot
				ORBIT_STATS['blits'] += 1
				s.setPixmap(shot[0])
				s.setOffset(shot[1], shot[2])
				if holder is not None:   # the holder is as big as the pictures now shown, so the board captures a few hundred pixels, not the two windows
					area = QRectF()
					for _, s_ in shown:
						area = area.united(s_.mapRectToParent(s_.boundingRect()))
					if area != holder.rect():
						holder.setRect(area)

		def drop():
			if sprite:
				for p, _ in shown:
					board.dropSprite(p.sprite.key) if getattr(p, 'sprite', None) is not None else None

		timer = QTimer()   # the layer is not a QObject: the timer is held, not parented
		timer.setInterval(max(10, 1000 // (2 * max(p.fps for p, _ in shown))))   # twice a frame of the fastest
		timer.timeout.connect(tick)
		if follow is not None:
			follow()
		self._orbit = SimpleNamespace(timer=timer, shown=shown[0][1], tick=tick, drop=drop)
		tick()
		timer.start()

	def _orbitSprite(self, board, p, s, holder, now: float) -> None:
		"""One nodule on the Quick board: its lit frames go into one atlas (`QuickBoard.setSprite`), uploaded when they change (at most every few
		seconds while the set is still being lit), and Quick shows the frame of the moment itself. Only the place and the opacity are sent as the text moves."""
		from types import SimpleNamespace
		sp = getattr(p, 'sprite', None)
		if sp is None:
			sp = p.sprite = SimpleNamespace(key=f'orbit-{id(p)}', frames={}, dirty=False, last=0.0, cell=None, cols=1, rows=1, size=(1, 1), offsets=[], uploads=0)
		for k in list(p.images):
			fresh = p.images.pop(k, None)
			if fresh is not None and fresh[0] is not None:
				sp.frames[k] = fresh
				sp.dirty = True
		atlas = None
		if sp.dirty and sp.frames and (sp.cell is None or now - sp.last >= min(ORBIT_ATLAS_MAX, ORBIT_ATLAS_EVERY * 1.6 ** sp.uploads)):
			built = self._orbitAtlas(sp.frames, p.frames)
			if built is not None:
				atlas, sp.cols, sp.rows, sp.cell, sp.size, sp.offsets = built
				sp.dirty, sp.last = False, now
				sp.uploads += 1   # each upload makes a whole new texture (4 to 10 MB): ask for the next one later each time
		if sp.cell is None:
			return
		view = board.view
		rect = QRectF(view.mapFromScene(s.mapRectToScene(sp.cell)).boundingRect())
		k = rect.width() / max(1e-6, sp.cell.width())   # view pixels to an item unit (the atlas is in item units)
		scaled = getattr(sp, 'scaled', None)
		if scaled is None or scaled[0] != k or scaled[1] is not sp.offsets:   # 2 x 330 numbers: only when the scale or the atlas changes, not at every tick
			scaled = sp.scaled = (k, sp.offsets, [round(v * k, 2) for v in sp.offsets])
		board.setSprite(sp.key, atlas, sp.cols, sp.rows, p.frames, p.fps, rect, holder.effectiveOpacity() if holder is not None else 1.0, self.item.isVisible(),
			cell=(sp.size[0] * k, sp.size[1] * k), offsets=scaled[2])

	@staticmethod
	def _orbitAtlas(frames: dict, count: int):
		"""(atlas QImage, columns, rows, union rectangle of every frame in the nodule item's coordinates, (cell width, cell height), the
		position of each frame's cell inside the union as a flat list x0, y0, x1, y1, ...): the frames in a grid of cells as big as the biggest frame
		(a frame not lit yet shows the nearest one that is), each with one transparent pixel round it so the scaled picture does not bleed."""
		import math
		from PySide6.QtGui import QPainter
		x0 = min(f[1] for f in frames.values())
		y0 = min(f[2] for f in frames.values())
		x1 = max(f[1] + f[0].width() for f in frames.values())
		y1 = max(f[2] + f[0].height() for f in frames.values())
		cw = max(f[0].width() for f in frames.values()) + 2
		ch = max(f[0].height() for f in frames.values()) + 2
		cols = max(1, math.ceil(math.sqrt(count)))
		rows = max(1, math.ceil(count / cols))
		atlas = QImage(cols * cw, rows * ch, QImage.Format.Format_ARGB32_Premultiplied)
		atlas.fill(Qt.GlobalColor.transparent)
		painter = QPainter(atlas)
		offsets = []
		for k in range(count):
			got = frames.get(k)
			if got is None:
				near = next((j % count for d in range(1, count // 2 + 1) for j in (k - d, k + d) if (j % count) in frames), None)
				got = frames.get(near)
			if got is None:
				offsets += [0.0, 0.0]
				continue
			image, x, y = got
			painter.drawImage(QPointF((k % cols) * cw + 1, (k // cols) * ch + 1), image)
			offsets += [x - 1 - (x0 - 1), y - 1 - (y0 - 1)]
		painter.end()
		return atlas, cols, rows, QRectF(x0 - 1, y0 - 1, x1 - x0 + 2, y1 - y0 + 2), (cw, ch), offsets

	def _orbitHolder(self, sprite: bool = False):
		"""A bare item beside the text (same parent), where the nodules live when the Quick board is on: the board captures it as its own
		small card, so a nodule frame is one small picture and the clock's digits are not captured again (lev run 36: ~0.75 clock captures
		a nodule frame). None on the other boards, where the nodules stay children of the text."""
		from PySide6.QtWidgets import QGraphicsRectItem
		item = self.item
		parent = item.parentItem()
		if parent is None or not (_os.environ.get('LEVITY_QUICK_BOARD') or getattr(item.scene(), 'quickBoard', None) is not None):
			return None
		holder = QGraphicsRectItem(QRectF(0, 0, 1, 1), parent)
		holder.setPen(Qt.PenStyle.NoPen)
		holder.setBrush(Qt.BrushStyle.NoBrush)
		holder.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		if sprite:
			holder.setVisible(False)   # it only gives the nodule items a place to stand: never painted, never captured
		else:
			Text._orbitHolders.add(holder)
		return holder

	def _orbitFollow(self, holder, sprite: bool = False):
		"""A function that makes `holder` stand where the text stands (place, transform, opacity, stacking) and returns whether it changed."""
		item = self.item
		last = [None]

		def follow():
			try:
				now = (item.pos(), item.transform(), item.scale(), item.rotation(), item.transformOriginPoint(), item.opacity(), item.isVisible(), item.zValue())
			except RuntimeError:
				return
			if now == last[0]:
				return
			last[0] = now
			pos, transform, scale, rotation, origin, opacity, visible, z = now
			holder.setTransformOriginPoint(origin)
			holder.setPos(pos)
			holder.setTransform(transform)
			holder.setScale(scale)
			holder.setRotation(rotation)
			holder.setOpacity(opacity)
			holder.setVisible(False if sprite else visible)
			holder.setZValue(z + 0.001)
		return follow

	@staticmethod
	def _orbitImage(delta):
		"""(QImage, x, y): the part of a nodule's `_orbitDelta` that is not empty, and where it starts in the window.
		A QImage, so a worker can make it; the GUI thread turns it into a pixmap when it is shown."""
		import numpy as np
		rows, columns = np.flatnonzero(delta[..., 3].max(axis=1) > 0.002), np.flatnonzero(delta[..., 3].max(axis=0) > 0.002)
		if not len(rows) or not len(columns):
			return None, 0.0, 0.0
		y0, y1, x0, x1 = rows[0], rows[-1] + 1, columns[0], columns[-1] + 1
		rgba = (np.clip(np.ascontiguousarray(delta[y0:y1, x0:x1]), 0, 1) * 255 + .5).astype(np.uint8)
		image = QImage(rgba.data, x1 - x0, y1 - y0, (x1 - x0) * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
		return image, float(x0), float(y0)

	@staticmethod
	def _orbitSignature(path: QPainterPath, centre: QPointF, span: float):
		"""The points of the outline near a dot, relative to it: what a window made there depends on."""
		reach = ORBIT_SIGNATURE_REACH * span   # the part of the window where a neighbour's outline changes what the nodule draws; a digit's far edge only fogs it a little
		points = _Signature()
		points.reach = reach
		for i in range(path.elementCount()):
			e = path.elementAt(i)
			dx, dy = e.x - centre.x(), e.y - centre.y()
			if abs(dx) <= reach and abs(dy) <= reach:
				points.append((i, dx, dy))
		return points

	def _bake_orbit(self, path: QPainterPath, centre: QPointF, sig, span: float, radius: float, nodule: float, reach: float,
	                h: float, period: float, fps: int):
		"""Start making a dot's window: the field as it is (`base`, now) and at each moment of the loop, on a worker."""
		import threading
		import numpy as np
		from types import SimpleNamespace
		effect = self.effect
		extent = QPainterPath()
		extent.addRect(QRectF(centre.x() - span, centre.y() - span, 2 * span, 2 * span))
		ctx = self._gooContext(extent, h, supersample=1, maxPixels=ORBIT_PIXELS)   # a small window, made once, and soft: a share of device resolution is plenty
		frames = int(period * fps)
		content = QPainterPath(path)
		made = SimpleNamespace(ctx=ctx, base=None, baked=[None] * frames, frames=frames, fps=fps, sig=sig, centre=QPointF(centre),
		                       stop=threading.Event(), want=None, images={}, pixmaps={}, done=0, lit=None)
		ORBIT_SETS[:] = [m for m in ORBIT_SETS if m is not None and not m.stop.is_set()]   # only the bench pruned it before: every set ever made (its goo context, frames, pictures) stayed referenced
		ORBIT_SETS.append(made)

		def pack(baked):
			if isinstance(baked, np.ndarray):
				return baked
			baked.blob = np.rint(baked.blob * 255).astype(np.uint8)   # 8 bits are plenty for a shape, a minute's frames add up
			if baked.cast is not None:
				baked.cast = np.rint(baked.cast * 255).astype(np.uint8)
			return baked

		def make(k):
			blob = None
			if k is not None:
				angle = 2 * math.pi * ((k / fps) % period) / period   # clockwise from 12 o'clock
				blob = QPainterPath()
				blob.addEllipse(QPointF(centre.x() + reach * math.sin(angle), centre.y() - reach * math.cos(angle)), nodule, nodule)
			letters = _orbitLetters(ctx.mask, content, blob)
			shape = _gooField(letters, effect, ctx.px) if effect.model == 'field' else _gooRamp(letters, effect, ctx.px)
			blob, core = shape(0.0)
			blob = self._gooFinish(ctx, blob, core)
			return pack(self._gooBake(ctx, blob) or blob)

		made.status = lambda: {'frames': frames, 'made': sum(f is not None for f in made.baked), 'ready': made.base is not None}

		def work():
			_backgroundThread()
			try:
				with _ORBIT_WORKER:   # one window at a time: the GUI thread and the rest of the board come first
					while time.monotonic() - _ORBIT_BORN < ORBIT_START_AFTER and not made.stop.is_set():
						time.sleep(1.0)
					if made.stop.is_set() or not isValid(self.item):
						made.stop.set()
						return
					base = make(None)
					made.baked[0] = make(0)
					made.base = base
					# coarse to fine: every 8th picture, then every 4th, 2nd, the rest, so the nodule moves from the start
					order, seen = [], set()
					for stride in (8, 4, 2, 1):
						order += [k for k in range(0, frames, stride) if k not in seen]
						seen.update(order)
					for k in order:
						if made.stop.is_set() or not isValid(self.item):
							made.stop.set()
							return
						if made.baked[k] is None:
							began = time.perf_counter()
							made.baked[k] = make(k)
							made.done += 1
							if _ORBIT_LOG and made.done in (1, frames // 2, frames - 1):
								_orbitLog(f'bake {made.done}/{frames} frames, {(time.perf_counter() - began) * 1000:.0f} ms the last')
							time.sleep(max(0.05, (time.perf_counter() - began) * (1 - ORBIT_BAKE_DUTY) / ORBIT_BAKE_DUTY))   # a frame at a time, and rests: it shares the GIL with the GUI thread
			except Exception:  # noqa: BLE001 - the nodule then holds at the last picture made
				import traceback
				traceback.print_exc()

		def lighter():
			"""Lights the baked pictures for the light of now, nearest in the loop first, and cuts each to what the nodule
			changes. Runs on its own, so a light that has moved costs the GUI thread nothing."""
			from copy import copy
			_backgroundThread()
			done, snap, snapLight = {}, None, None
			try:
				while not made.stop.is_set():
					if not isValid(self.item):   # the item is gone (a reload, a deleted dashboard): nobody will show these
						made.stop.set()
						break
					want = made.want
					if want is None or made.base is None:
						time.sleep(0.5)
						continue
					light, ink, tint = want
					if snapLight != light and _ORBIT_LOG:
						_orbitLog(f'relight start: {_why(snapLight, light)}; frames with an old light {sum(1 for v in done.values() if v != light)}')
					if snapLight != light:
						snap = copy(ctx)
						snap.ink, snap.tint, snap.litTable = ink, tint, None
						base = self._gooArrays(snap, made.base, False)[0]
						snapLight = light
					worked = False
					start = int(time.time() * fps) % frames
					for i in range(frames):
						k = (start + i) % frames
						if made.stop.is_set() or made.want[0] != light:
							break
						if made.baked[k] is None or done.get(k) == light:
							continue
						began = time.perf_counter()
						made.images[k] = self._orbitImage(_orbitDelta(self._gooArrays(snap, made.baked[k], False)[0], base))
						done[k] = light
						worked = True
						time.sleep(max(0.01, (time.perf_counter() - began) * (1 - ORBIT_DUTY) / max(0.05, ORBIT_DUTY)))   # it shares the GIL with the GUI thread
					if not worked:
						if done and snapLight == light and all(v == light for v in done.values()) and len(done) == sum(b is not None for b in made.baked):
							made.lit = light
						if _ORBIT_LOG and done and snapLight == light and not getattr(made, 'logged', None) == light:
							made.logged = light
							_orbitLog(f'relight done: {len(done)} frames')
						time.sleep(0.4)
			except Exception:  # noqa: BLE001
				import traceback
				traceback.print_exc()

		threading.Thread(target=work, name='goo-orbit', daemon=True).start()
		threading.Thread(target=lighter, name='goo-orbit-light', daemon=True).start()
		return made

	def prebakeTransition(self, old: QPainterPath, new: QPainterPath, frames: int, blur: float, morph: str):
		"""Make the geometry of a change from `old` to `new` on a worker, ahead of the change: the shapes and normal
		maps of every frame (`gooTransition`'s `bake`), none of it lit. Returns what `_Goo.begin` takes when the change
		comes and the outlines are what was expected (`valuechange._Goo._takeMelt`), or None if this is not a goo."""
		import threading
		from types import SimpleNamespace
		old, new = self.silhouette(old), self.silhouette(new)
		built = self.gooTransition(old, new, frames, blur, morph)
		if built is None:
			return None
		picture, ctx = built
		melt = SimpleNamespace(layer=self, effect=self.effect, built=built, morph=morph, frames=frames, stop=threading.Event(), icon=self.iconKind(),
		                       old=old.boundingRect(), new=new.boundingRect(), ink=QColor(ctx.ink), failed=False, made=time.monotonic())

		def work():
			try:
				for i in range(frames):
					if melt.stop.is_set():
						return
					picture.bake(i)
			except Exception:  # noqa: BLE001 - the change then makes its frames when it comes, as before
				melt.failed = True

		threading.Thread(target=work, name='goo-bake', daemon=True).start()
		return melt

	def hoverLift(self) -> float:
		"""How far the hovering blob is lifted now, in the text's units (0 when it does not hover)."""
		if self._hover is None or not isValid(self._hover[0]):
			return 0.0
		return self._hover[2].y() - self._hover[0].pos().y()

	def _gooLightVector(self, effect: TextEffect):
		"""The unit vector toward the light, in picture coordinates (x right, y down, z out of the screen)."""
		light = self._lightFor(effect)
		dx, dy = _unit(*self._lean(light))
		alt = math.radians(max(5.0, min(85.0, light.altitude if light.body == 'fixed' else max(light.altitude, 20.0))))
		return -dx * math.cos(alt), -dy * math.cos(alt), math.sin(alt), (light.strength or 1.0)

	def _gooParts(self, goo: TextEffect) -> tuple[Optional[TextEffect], Optional[TextEffect]]:
		"""The (bevel, shadow) a goo is lit and shadowed by: the stacked entries when the dashboard wrote them (they
		win), else ones made from the goo's own `tone`/`shade` and `cast` keys. Without those a goo has no bevel or shadow."""
		bevel = next((e for e in self.stack if e.style == 'bevel'), None)
		shadow = next((e for e in self.stack if e.style == 'shadow'), None)
		if goo is None or goo.style != 'goo':
			return bevel, shadow
		if bevel is None and (goo.tone is not None or goo.shade is not None):
			bevel = TextEffect('bevel', strength=1.0 if goo.shade is None else goo.shade, light=goo.light,
			                   color=goo.tone if goo.tone is not None else self._gooTone(self._ink()))
		if shadow is None and goo.cast > 0:
			shadow = TextEffect('shadow', depth=goo.cast, softness=goo.castSoftness, color=goo.castColor, strength=goo.castStrength, light=goo.light)
		return bevel, shadow

	@staticmethod
	def _gooTone(ink: QColor) -> str:
		"""The shaded side of a goo with no `tone`: the ink, darker and a little less saturated."""
		h, s, v, _ = ink.getHsvF()
		return QColor.fromHsvF(max(h, 0.0), s * 0.8, v * 0.6).name()

	def _gooCast(self, shadow: TextEffect) -> tuple[float, tuple[float, float, float]]:
		"""(opacity, colour) of a goo's cast shadow: its strength for the light's, and a little of the sky's ambient
		colour in the colour when the shadow follows the sun. Shared by the CPU and the GPU."""
		scale = min(1.0, 0.8 * shadow.strength * lightlib.shadowStrength(self._lightFor(shadow)))
		c = _colour(shadow.color, QColor(0, 0, 0))
		rgb = (c.redF(), c.greenF(), c.blueF())
		if shadow.usesSun:
			amb = lightlib.sky(lightlib.current()).ambient
			rgb = tuple(x * (1.0 - SKY_MIX + SKY_MIX * a) + SKY_MIX * 0.12 * a for x, a in zip(rgb, amb))
		return scale, rgb

	def _gooLook(self, effect: TextEffect, bevel: Optional[TextEffect], tint=(1.0, 1.0, 1.0)):
		"""The numbers every goo shader takes (numpy, the compiled kernel, the GPU), from the light and the sky: the
		light's direction and strength, the diffuse amounts, gloss, rim and the shaded side's colour. Under an
		overcast sky (when the light follows the sun) the gloss fades and the shaded side lifts, as diffuse light
		has no highlight; the shaded tone takes a little of the sky's ambient colour; the rim follows the light."""
		from types import SimpleNamespace
		source = bevel if bevel is not None else effect
		lx, ly, lz, strength = self._gooLightVector(source)
		follows = source.usesSun
		cloud = lightlib.overcast() if follows else 0.0
		amount = (bevel.strength if bevel is not None else 1.0) * strength
		ambient = min(1.0, effect.ambient + 0.5 * cloud)
		tone = _colour(bevel.color if bevel is not None else None, QColor(120, 130, 160))
		rgb = (tone.redF(), tone.greenF(), tone.blueF())
		if follows:
			rgb = tuple(x * (1.0 - SKY_MIX + SKY_MIX * a) for x, a in zip(rgb, lightlib.sky(lightlib.current()).ambient))
		return SimpleNamespace(vector=(lx, ly, lz), strength=strength, amount=amount, dark=amount * (1.0 - ambient),
		                       gloss=effect.gloss * strength * (1.0 - 0.75 * cloud), rim=effect.rim * (0.5 + 0.5 * strength * (1.0 - 0.5 * cloud)),
		                       tone=rgb)

	def _gooTint(self, goo: TextEffect) -> tuple[float, float, float]:
		"""The light's colour on a goo: the sky's when its surface light (the bevel's, or its own) follows the sun."""
		bevel = self._gooParts(goo)[0]
		return self._tint(bevel or goo)

	def _gooSurface(self, rgb, blob, effect: TextEffect, bevel: Optional[TextEffect], px: float, tint=(1.0, 1.0, 1.0)):
		"""Light the blob as a rounded surface: a height field that rises over `dome` from the edge on a quarter
		circle, its normals lit by the bevel's light (or the goo's own): diffuse shading (the bevel's `strength`, its
		`color` the shaded tone), a specular highlight (`gloss`, `shine`) and light at the rim (`rim`)."""
		import numpy as np
		dome = (effect.dome if effect.dome is not None else 1.7 * (bevel.depth if bevel is not None else 0.04)) * px
		dome = max(1.5, dome)
		inside = _edt(blob > 0.5) + (blob - 0.5).clip(-0.5, 0.5)   # sub-pixel from the soft edge
		if effect.core is not None and effect.coreAmount > 0:
			rgb = self._gooCore(rgb, inside, effect, px)
		if _native.available():
			z = self._gooHeight(inside, effect, bevel, px, dome)
			return _native.shade(z, rgb, *self._gooShadeParams(effect, bevel, tint))
		nx, ny, nz = self._gooNormals(inside, effect, bevel, px, dome)
		return self._gooShade(rgb, nx, ny, nz, effect, bevel, tint)

	@staticmethod
	def _gooHeight(inside, effect: TextEffect, bevel: Optional[TextEffect], px: float, dome: float):
		"""The dome's height field from each pixel's depth into the blob, softened (the first half of `_gooNormals`)."""
		import numpy as np
		if _native.available():
			z = _native.dome(inside, dome, effect.relief)
		else:
			u = np.clip(inside / dome, 0.0, 1.0)
			z = effect.relief * dome * np.sqrt(np.clip(1.0 - (1.0 - u) ** 2, 0.0, 1.0))
		soft = 0.18 * dome + (bevel.spread * px if bevel is not None else 0.0)
		if soft > 0.3:
			z = _native.gaussian(z, soft)   # takes the crease off the middle of each stroke
		return z

	def _gooShadeParams(self, effect: TextEffect, bevel: Optional[TextEffect], tint=(1.0, 1.0, 1.0)):
		"""What the compiled `shade` takes, from the same numbers `_gooShade` uses: (params, tone, light)."""
		look = self._gooLook(effect, bevel, tint)
		params = (*look.vector, look.amount, look.dark, look.gloss, effect.shine, look.rim, LIGHT_TINT)
		return params, look.tone, tuple(tint)

	@staticmethod
	def _gooNormals(inside, effect: TextEffect, bevel: Optional[TextEffect], px: float, dome: float):
		"""The dome's unit normals (nx, ny, nz) from each pixel's depth into the blob. No light in it: this is the
		normal map, the half of the shading that never changes with the sun."""
		import numpy as np
		z = TextEffectLayer._gooHeight(inside, effect, bevel, px, dome)
		gy, gx = np.gradient(z)
		norm = np.sqrt(gx * gx + gy * gy + 1.0)
		return -gx / norm, -gy / norm, 1.0 / norm

	def _gooShade(self, rgb, nx, ny, nz, effect: TextEffect, bevel: Optional[TextEffect], tint=(1.0, 1.0, 1.0)):
		"""Light a surface of unit normals: the part of `_gooSurface` that follows the light, one result per normal
		(so it can run on a small table of normals instead of every pixel; see `_gooLitTable`)."""
		import numpy as np
		look = self._gooLook(effect, bevel, tint)
		lx, ly, lz = look.vector
		lambert = nx * lx + ny * ly + nz * lz
		shade = (lambert - lz)          # 0 on the flat top, above it toward the light, below it away
		lit = np.clip(shade / max(1e-3, 1.0 - lz), 0.0, 1.0) * look.amount
		dark = np.clip(-shade / (lz + 0.35), 0.0, 1.0) * look.dark
		toneRGB = np.array(look.tone, np.float32)
		light = np.array(tint, np.float32)
		rgb = rgb * (1.0 - LIGHT_TINT + LIGHT_TINT * light)   # the sky's colour falls on the whole surface, a little
		out = rgb + (light - rgb) * (0.6 * lit)[..., None]
		out = out + (toneRGB - out) * (0.85 * dark)[..., None]
		if look.gloss > 0:
			hx, hy, hz = lx, ly, lz + 1.0
			hn = math.sqrt(hx * hx + hy * hy + hz * hz)
			ndoth = np.clip((nx * hx + ny * hy + nz * hz) / hn, 0.0, 1.0)
			power = 4.0 + 300.0 * effect.shine ** 2
			spec = look.gloss * ndoth ** power * (0.5 + 0.5 * effect.shine)
			out = out + (light - out) * np.clip(spec, 0.0, 1.0)[..., None]
		if look.rim > 0:
			fresnel = (1.0 - nz) ** 3
			out = out + (light - out) * np.clip(look.rim * fresnel, 0.0, 1.0)[..., None]
		return np.clip(out, 0.0, 1.0).astype(np.float32)

	@staticmethod
	def _gooCore(rgb, inside, effect: TextEffect, px: float):
		"""A lava lamp's glow: the ink turns toward `core` with depth into the blob, so the middle of each stroke, the
		part facing you, is the core colour and the edges keep the ink. Smoothed, so a thick join glows more than a
		thin stroke, as light through a deeper body of liquid would."""
		import numpy as np
		reach = max(1.0, effect.coreDepth * px)
		t = np.clip(inside / reach, 0.0, 1.0)
		t = _native.gaussian(t, 0.35 * reach)
		t = t * t * (3.0 - 2.0 * t) * effect.coreAmount
		core = _colour(effect.core, QColor(255, 230, 160))
		coreRGB = np.array([core.redF(), core.greenF(), core.blueF()], np.float32)
		return rgb + (coreRGB - rgb) * t[..., None]

	def _gooStrips(self, rgb, blob, bevel: TextEffect, px: float):
		"""The flat bevel's nested strips, taken from the goo blob's own mask (`shading: strips`)."""
		import numpy as np
		from LevityDash.lib.ui.raised import _blur
		H, W = blob.shape
		bl = self._lightFor(bevel)
		dx, dy = _unit(*self._lean(bl))
		face = np.zeros((H, W), np.float32)
		dark = np.zeros((H, W), np.float32)
		step = max(0.75, bevel.depth * px)
		for k in range(1, BEVEL_STEPS + 1):
			f = step * k / BEVEL_STEPS
			face += np.clip(blob - _shift2d(blob, int(round(-dx * f)), int(round(-dy * f))), 0, 1)
			dark += np.clip(blob - _shift2d(blob, int(round(dx * f)), int(round(dy * f))), 0, 1)
		if (spread := bevel.spread * px) > 0.5:
			face = _blur(face, spread)
			dark = _blur(dark, spread)
		share = bevel.strength * (bl.strength or 1.0) / BEVEL_STEPS
		face = (face * share * 0.9)[..., None]
		dark = (dark * share * 0.7)[..., None]
		tone = _colour(bevel.color, QColor(120, 130, 160))
		lit_rgb = rgb + (1.0 - rgb) * face * blob[..., None]
		return np.clip(lit_rgb + (np.array([tone.redF(), tone.greenF(), tone.blueF()], np.float32) - rgb) * dark * blob[..., None], 0, 1)

	def tickWobble(self, now: float) -> None:
		wobble = self._wobble
		if wobble is not None and isValid(wobble[0]):
			shown, pixmaps, speed = wobble
			index = int(now * speed * len(pixmaps)) % len(pixmaps)
			if shown.pixmap().cacheKey() != pixmaps[index].cacheKey():
				shown.setPixmap(pixmaps[index])
		if self._hover is not None:
			self._placeHover(now)

	def _placeHover(self, now: float) -> None:
		"""Lift the blob over its shadow: it rides between 0.6 and 1 of `float` above the ground on a slow sine, and
		the shadow under it fades a little as it rises, as a real one would soften."""
		shown, under, rest, height, period, scale, last = self._hover
		if not isValid(shown):
			self._hover = None
			return
		lift = 0.8 + 0.2 * math.sin(2 * math.pi * now / period)
		y = rest.y() - height * lift
		# Move only when the blob has travelled a quarter of a device pixel: the bob is slow and a couple of pixels
		# tall, so most ticks would repaint the same picture (on the display that cost a quarter of a core).
		if last is not None and abs(y - last) * scale < HOVER_STEP_PX:
			return
		self._hover[6] = y
		shown.setPos(rest.x(), y)
		if isValid(under):
			under.setOpacity(1.15 - 0.45 * lift)

	def _stackLight(self) -> lightlib.Light:
		"""The light this layer follows: a `goo` follows the light of the shadow or bevel it draws."""
		if self.effect.style == 'goo':
			bevel, shadow = self._gooParts(self.effect)
			other = shadow or bevel
			if other is not None:
				return self._lightFor(other)
		return self._light()

	def _lightFor(self, effect: TextEffect) -> lightlib.Light:
		return self._light(effect)

	# -- following the light --

	def refresh(self) -> None:
		"""The light has moved (a minute went by): a shadow shifts its children, any other look is rebuilt once the
		light has turned enough to see."""
		effect, item = self.effect, self.item
		if effect is None or not isValid(item):
			return
		if effect.icon is not None and self.iconKind() != self._iconShown:   # day turned into night
			self._iconChanged()
			return
		if effect.isLook:
			from LevityDash.lib.ui.frontends.PySide import lookpicture
			asked = self.__dict__.get('_lookAsked')
			if asked is None or lookpicture.lightKey(self) != asked[0]:
				self.rebuild()
			return
		light = self._stackLight()
		key, built = self._lookKey(light), self._built
		if built is None:
			self.rebuild()
			return
		if effect.style == 'readable':
			if self._readableWants() != self._halo:   # the sky behind the label changed enough to see
				self.rebuild()
			return
		softer = abs(key[3] - built[3]) >= SOFTEN_STEP
		if effect.style == 'shadow' and not softer:
			h = self._unit(item.path())
			offset, (was, scale) = self._offset(light, h), self._shadowAt
			if math.hypot(offset.x() - was.x(), offset.y() - was.y()) * scale >= SHADOW_STEP_PX:
				self.rebuild()   # far enough to see: a big number every few minutes, a caption hardly ever
				return
			for child in self.children:
				if isValid(child):
					child.setOpacity(lightlib.shadowStrength(light))
			return
		turned = math.hypot(key[0] - built[0], key[1] - built[1]) >= TURN_DEGREES
		recoloured = max(abs(x - y) for x, y in zip(key[2], built[2])) >= TINT_STEP
		cloudier = abs(key[4] - built[4]) >= 0.05 or max(abs(x - y) for x, y in zip(key[5], built[5])) >= TINT_STEP   # overcast or the sky's ambient colour
		if turned or recoloured or softer or cloudier:
			self.rebuild()
