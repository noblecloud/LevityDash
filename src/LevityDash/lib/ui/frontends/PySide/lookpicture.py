"""The pictures of the text looks (`text-effect: cloud`, `lib/ui/textlooks`) on a label.

A look is one still picture of the letters, made by numpy from their outline. It takes tens to hundreds of
milliseconds, so it is only ever made on one worker thread, for every label in turn; a newer request for a label
replaces its waiting one. The plain letters show until the first picture lands, and after that the old picture stays
up until the new one is ready. While a picture is up the label paints nothing itself (`Text._lookInk`).

Finished pictures are kept (by bytes) and shared by every label, so a value that goes back costs nothing.
"""
from __future__ import annotations

import math
import os
import threading
import time
import weakref
from collections import OrderedDict
from types import SimpleNamespace
from typing import Optional

from PySide6.QtCore import QObject, QPointF, QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPainterPath, QPixmap, QTransform, Qt
from PySide6.QtWidgets import QGraphicsPixmapItem
from shiboken6 import isValid

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import textlooks
from LevityDash.lib.ui.frontends.PySide import itemLifetime, qtLogger

__all__ = ['request', 'drop', 'inkChanged', 'lightKey', 'busy', 'wait', 'MAX_LOOK_PIXELS']

log = qtLogger.getChild('Look')

#: Pixels a look may be made at; past this the picture is made smaller and scaled up.
MAX_LOOK_PIXELS = 700_000
#: Bytes of finished pictures kept for every label together.
CACHE_BYTES = 48 * 1024 * 1024
#: The light is rounded to these steps, so it only makes a new picture once it has visibly changed.
LIGHT_DEGREES, LIGHT_COLOUR = 4.0, 0.04
#: One seed for every label: the same text is then the same picture, and can be shared.
SEED = 1
#: Milliseconds between checks of a look's colon orbit: the pictures it shows are baked (`_orbitFrames`); a tick only
#: swaps the one for now, so the timer may run finer than the loop without costing anything.
ORBIT_TICK_MS = 50
#: Pictures a second for a look's colon bulge, and seconds for the top one and the bottom one to go round — the goo's
#: own rates, so the bulge moves about a pixel a frame. The top one scales with a shorter period.
ORBIT_TOP_S, ORBIT_TOP_FPS = 15, 10
ORBIT_BOTTOM_S, ORBIT_BOTTOM_FPS = 60, 3
#: How far around a dot (in dot radii) the bulge warps the dot's own cloud, and the band over which it samples it: the
#: bulge takes the dot's rim out, never a neighbouring glyph's cloud.
ORBIT_SOURCE_MAX, ORBIT_SOURCE_FADE = 1.25, 1.05
#: The radial band over which the bulge's pull rises from nothing to full (dot radii); the very middle of the dot stays put.
ORBIT_INNER_START, ORBIT_INNER_END = 0.55, 0.95

_lock = threading.Condition()
_cache: 'OrderedDict[tuple, QImage]' = OrderedDict()
_cacheSize = 0
_starting: dict = {}             # id(layer) -> weakref, waiting for the event loop to lay the text out
_queue: 'OrderedDict[int, SimpleNamespace]' = OrderedDict()   # id(layer) -> job, waiting for the worker
_running = 0
_done: list = []                 # (job, picture or None) for the GUI thread
_worker: Optional[threading.Thread] = None
_lander: Optional[QObject] = None
_failed: set = set()             # looks that have already been complained about
_gpuFailed: set = set()          # looks whose GPU renderer has already fallen back to the CPU


class _Lander(QObject):
	"""Lives on the GUI thread, so the worker's signals run `_land` and `_landFrames` there."""
	ready = Signal()
	frames = Signal()


def _gui() -> _Lander:
	global _lander
	if _lander is None or not isValid(_lander):
		_lander = _Lander()
		_lander.ready.connect(_land, Qt.ConnectionType.QueuedConnection)
		_lander.frames.connect(_landFrames, Qt.ConnectionType.QueuedConnection)
	return _lander


# -- the light --

def _step(value: float, step: float) -> float:
	return round(round(value / step) * step, 3)


def lightKey(layer) -> tuple:
	"""The light on this layer, rounded: `(azimuth, altitude, key, ambient, level, overcast)`, where the first two are
	of the vector toward the light in picture coordinates. A fixed light has neutral daylight and no sky."""
	x, y, z, _ = layer._gooLightVector(layer.effect)
	azimuth = _step(math.degrees(math.atan2(x, -y)), LIGHT_DEGREES) % 360
	altitude = _step(math.degrees(math.asin(max(-1.0, min(1.0, z)))), LIGHT_DEGREES)
	if not layer.effect.usesSun:
		return azimuth, altitude, None, None, None, None
	sky = lightlib.sky(lightlib.current())
	colour = lambda c: tuple(_step(v, LIGHT_COLOUR) for v in c)   # noqa: E731
	return azimuth, altitude, colour(sky.key), colour(sky.ambient), _step(sky.level, LIGHT_COLOUR), _step(lightlib.overcast(), LIGHT_COLOUR)


def _lit(key: tuple) -> textlooks.Lit:
	azimuth, altitude, sun, ambient, level, overcast = key
	a, e = math.radians(azimuth), math.radians(altitude)
	toward = (math.cos(e) * math.sin(a), -math.cos(e) * math.cos(a), math.sin(e))
	if sun is None:
		return textlooks.Lit(toward=toward)
	return textlooks.Lit(toward=toward, key=sun, ambient=ambient, level=level, overcast=overcast)


# -- asking for a picture (GUI thread) --

def _shape(path: QPainterPath, scale: float) -> int:
	"""A hash of the outline wherever it sits, to the nearest `1 / scale`."""
	box = path.boundingRect()
	left, top = box.left(), box.top()
	points = []
	for i in range(path.elementCount()):
		e = path.elementAt(i)
		points.append((round((e.x - left) * scale), round((e.y - top) * scale), int(getattr(e.type, 'value', e.type))))
	return hash((tuple(points), int(getattr(path.fillRule(), 'value', 0))))


def request(layer) -> None:
	"""Have a picture of this layer's look made and put on its item. Cheap: the work starts from the event loop, when
	the text has its final transform, and runs on the worker."""
	item = layer.item
	outline = _shape(layer.silhouette(item.path()), 16.0)
	# A change animation moves the plain letters from the old text to the new one; a picture of the old text left
	# over them would hide all of it.
	if getattr(item, '_changePending', False) and layer.__dict__.get('_lookItem') is not None and outline != layer._lookShape:
		_unshow(layer)
	layer._lookOutline = outline
	layer._lookGeneration = layer.__dict__.get('_lookGeneration', 0) + 1
	layer._lookAsked = (lightKey(layer), layer._ink().rgba())
	with _lock:
		_queue.pop(id(layer), None)
	if not _starting:
		QTimer.singleShot(0, _start)
	_starting[id(layer)] = weakref.ref(layer)


def inkChanged(layer) -> None:
	"""The label's colour changed: a picture in the old one is made again."""
	asked = layer.__dict__.get('_lookAsked')
	if asked is not None and layer.effect is not None and layer.effect.isLook and layer._ink().rgba() != asked[1]:
		request(layer)


def drop(layer) -> None:
	"""This layer has no look any more: forget what was asked and give the letters back."""
	layer._lookGeneration = layer.__dict__.get('_lookGeneration', 0) + 1
	layer._lookAsked = None
	_starting.pop(id(layer), None)
	with _lock:
		_queue.pop(id(layer), None)
	_unshow(layer)


def _figureHeight(item, path: QPainterPath) -> float:
	"""The height of a figure in the label's font, so that a lone '-' or '.' is not drawn giant; the outline's own
	height for an icon, or when the font has no figure."""
	if (unit := getattr(item, 'effectUnit', None)):
		return unit   # a shape's own thickness (`shapeeffect.py`)
	if not getattr(item, 'isIcon', False):
		if (height := QFontMetricsF(item.font()).tightBoundingRect('4').height()) > 0:
			return height
	return path.boundingRect().height()


def _screenRatio(scene) -> float:
	"""Screen pixels per scene point: 2 on a Retina display. A render tool has no screen and names its scale in
	`LEVITY_RENDER_SCALE`. Without it a look is made at half size and its fine detail (stitches, blades) is lost."""
	try:
		asked = float(os.environ.get('LEVITY_RENDER_SCALE') or 0)
	except ValueError:
		asked = 0.0
	return asked if asked > 0 else scene.views()[0].viewport().devicePixelRatioF()


def _job(layer) -> Optional[SimpleNamespace]:
	item, effect = layer.item, layer.effect
	plain = layer.silhouette(item.path(), icon=False)   # the letters alone: the icon joins the first digit, not the colon
	path = layer.silhouette(item.path())
	icon = layer._iconOf(path) if effect.icon is not None else None
	rect = path.boundingRect()
	px = _figureHeight(item, path)
	if rect.isEmpty() or px <= 0:
		return None
	look = textlooks.load(effect.style)
	device = 1.0
	if (scene := item.scene()) is not None and scene.views():
		t = item.deviceTransform(scene.views()[0].viewportTransform())
		device = (math.hypot(t.m11(), t.m12()) or 1.0) * _screenRatio(scene)
	left, top, right, bottom = (r * px for r in look.REACH)
	box = rect.adjusted(-left, -top, right, bottom)
	scale = device
	for _ in range(2):   # the margin is in device pixels, so it depends on the scale the budget gives
		margin = 2.0 / scale
		padded = box.adjusted(-margin, -margin, margin, margin)
		scale = min(device, math.sqrt(MAX_LOOK_PIXELS / (padded.width() * padded.height())))
	w, h = max(2, int(padded.width() * scale)), max(2, int(padded.height() * scale))
	padded = QRectF(padded.left(), padded.top(), w / scale, h / scale)
	light, ink = layer._lookAsked[0], layer._ink()
	kind = icon.kind if icon is not None else None
	key = (effect.style, effect.look, _shape(path, scale * 2), w, h, round(px * scale * 2), ink.rgba(), light, SEED, kind)
	orbit = _orbitFor(effect, plain, px, look)
	parts = [(QPainterPath(p), colour) for p, colour in icon.parts] if icon is not None else None
	return SimpleNamespace(layer=weakref.ref(layer), id=id(layer), generation=layer._lookGeneration, key=key, look=look, name=effect.style,
	                       settings=dict(effect.look), path=QPainterPath(path), plain=QPainterPath(plain) if parts else None, box=padded, scale=scale,
	                       w=w, h=h, px=px * scale, ink=ink.getRgbF(), inkKey=ink.rgba(), light=light, outline=layer._lookOutline,
	                       orbit=orbit, parts=parts, kind=kind)


def _orbitFor(effect, path: QPainterPath, px: float, look):
	"""The colon's orbit on a look: the dots' centres (in the text's coordinates), a nodule's radius, how far from the dot
	it circles and the two periods — the goo's own numbers. None without `orbit`, without a colon, or on a look that cannot
	draw a nodule of its own (`ORBIT` in its module)."""
	if effect.orbit <= 0 or not getattr(look, 'ORBIT', False):
		return None
	from LevityDash.lib.ui.frontends.PySide.texteffect import _colonDots
	dots = _colonDots(path, px)
	if dots is None:
		return None
	radius = dots[0].width() / 2
	nodule = max(0.5, effect.orbit * radius)
	reach = radius + 0.25 * nodule if effect.orbitRadius is None else max(0.0, effect.orbitRadius) * radius
	return SimpleNamespace(dots=[(dot.center().x(), dot.center().y()) for dot in dots], radius=radius, nodule=nodule, reach=reach,
	                       top=effect.orbitTop, bottom=effect.orbitBottom)


def _start() -> None:
	global _worker
	waiting = list(_starting.values())
	_starting.clear()
	moving = []
	for ref in waiting:
		layer = ref()
		if layer is None or not isValid(layer.item) or layer.effect is None or not layer.effect.isLook:
			continue
		# a roll takes the digits it moves out of the outline: none are left when every digit changed, or only some
		if _moving(layer.item):
			moving.append(ref)
			continue
		try:
			job = _job(layer)
		except Exception:  # noqa: BLE001 - a label must never fail to draw for want of a look
			_complain(layer.effect.style)
			_unshow(layer)
			continue
		if job is None:
			_unshow(layer)
			continue
		if (picture := _cached(job.key)) is not None:
			_done.append((job, picture))
			continue
		with _lock:
			_queue[job.id] = job
			_lock.notify()
		if _worker is None:
			_gui()
			_worker = threading.Thread(target=_work, name='text-looks', daemon=True)
			_worker.start()
	if moving:
		# straight into `_starting`, whose timer is this one: a request made meanwhile replaces the entry
		_starting.update((id(layer), ref) for ref in moving if (layer := ref()) is not None)
		QTimer.singleShot(50, _start)
	if _done:
		_land()


# -- making it (worker thread) --

def _cached(key: tuple) -> Optional[QImage]:
	with _lock:
		picture = _cache.get(key)
		if picture is not None:
			_cache.move_to_end(key)
		return picture


def _keep(key: tuple, picture) -> None:
	global _cacheSize
	image = picture[0] if isinstance(picture, tuple) else picture
	with _lock:
		if key not in _cache:
			_cache[key] = picture
			_cacheSize += image.sizeInBytes()
		while _cacheSize > CACHE_BYTES and len(_cache) > 1:
			old = _cache.popitem(last=False)[1]
			_cacheSize -= (old[0] if isinstance(old, tuple) else old).sizeInBytes()


def _raster(path: QPainterPath, job) -> 'np.ndarray':
	"""`path`'s coverage in the job's picture pixels, 0-1."""
	import numpy as np
	image = QImage(job.w, job.h, QImage.Format.Format_Alpha8)
	image.fill(0)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.scale(job.scale, job.scale)
	painter.translate(-job.box.left(), -job.box.top())
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(QColor(255, 255, 255))
	painter.drawPath(path)
	painter.end()
	return np.frombuffer(image.constBits(), np.uint8).reshape(job.h, image.bytesPerLine())[:, :job.w].astype(np.float32) / 255


def _linear(c):
	import numpy as np
	c = np.asarray(c, np.float32)
	return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _srgb(c):
	import numpy as np
	c = np.clip(c, 0, 1)
	return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


#: How far past a joined icon's outline its colour follows the cloud's heaped vapour, in text heights.
ICON_REACH = 0.17
#: How softly two parts' colours run into each other, in text heights.
ICON_BLEND = 0.025


def _tint(out, job):
	"""The look's picture with its joined weather icon in its parts' own colours (`gooicon.parts`): the digits and the
	rest of the cloud stay the label's ink, the icon takes each part's colour, lit and shaded by the look's own picture.
	Works on either renderer's output because both are the same premultiplied RGBA."""
	parts = getattr(job, 'parts', None)
	if not parts:
		return out
	import numpy as np
	from scipy import ndimage as nd
	alpha = out[..., 3]
	rgb = out[..., :3] / np.maximum(alpha[..., None], 1e-6)
	ink = np.asarray(job.ink[:3], np.float32)
	ink_l = _linear(ink)
	original_l = _linear(np.clip(rgb, 0, 1))
	if ink_l.min() > 0.05:   # recover the look's shading from its ink: what the renderer multiplied by the ink
		shade = np.clip(original_l / ink_l, 0, 2.0)
	else:                    # an ink too dark to divide by: keep the picture's luminance only
		lum = np.array((0.2126, 0.7152, 0.0722), np.float32)
		shade = (original_l @ lum / max(float(ink_l @ lum), 1e-3))[..., None]

	# each part's distance from its outline: a soft minimum of them lets neighbouring colours run into each other,
	# and a part in front covers the ones behind it (the sun hides behind the cloud)
	blend = max(ICON_BLEND * job.px, 0.7)
	masks = [_raster(path, job) for path, _ in parts]
	distances = [nd.distance_transform_edt(m < 0.5).astype(np.float32) for m in masks]
	nearest = np.minimum.reduce(distances)
	weights, front = [None] * len(parts), np.zeros((job.h, job.w), np.float32)
	for i in range(len(parts) - 1, -1, -1):
		weights[i] = np.exp(-np.clip(distances[i] / blend, 0, 50)) * (1 - front)
		front = np.maximum(front, masks[i])
	weights = np.stack(weights)
	field = weights.sum(axis=0) + 1e-8
	target = np.zeros_like(rgb)
	for w_part, (_, colour) in zip(weights, parts):
		target += (w_part / field)[..., None] * _linear(np.asarray(QColor(colour).getRgbF()[:3], np.float32))

	# the icon's share fades out over the vapour heaped on it, and never crosses onto the letters' own cloud
	keep = np.clip(1 - nearest / max(ICON_REACH * job.px, 1.0), 0, 1)
	keep *= keep * (3 - 2 * keep)
	if getattr(job, 'plain', None) is not None:
		letters = nd.distance_transform_edt(_raster(job.plain, job) < 0.5).astype(np.float32)
		bias = np.clip((letters - nearest) / max(0.02 * job.px, 0.5), -1, 1)
		keep *= 0.5 + 0.5 * bias * (1.5 - 0.5 * bias * bias)
	# mix the colours in linear light, as the renderer does
	colour = ink_l + (target - ink_l) * keep[..., None]
	tinted = _srgb(shade * colour)
	rgb_out = tinted * alpha[..., None]
	result = out.copy()
	# where the icon has no weight at all, keep the renderer's own pixels exactly
	changed = (keep > 1e-4)[..., None]
	result[..., :3] = np.where(changed, rgb_out, out[..., :3])
	return result


def _render(job):
	import numpy as np
	mask = _raster(job.path, job)
	canvas = textlooks.Canvas(mask, float(job.px), tuple(job.ink[:3]), _lit(job.light), SEED)
	chosen = {**{name: setting[0] for name, setting in job.look.SETTINGS.items()}, **job.settings}
	out = None
	renderer = getattr(job.look, 'render_gpu', None)
	if renderer is not None:
		from LevityDash.lib.ui.textlooks import gpu as lookgpu
		if lookgpu.available():
			try:
				out = renderer(canvas, **chosen)
			except Exception:   # noqa: BLE001 - a GPU failure falls back to the CPU picture
				_gpuFallback(job.name)
				out = None
	if out is None:
		out = job.look.render(canvas, **chosen)
	extras = None
	if isinstance(out, tuple):   # an overlay look: the picture and what its moving part needs (`textlooks.fireflies`)
		out, extras = out
	if out.shape != (job.h, job.w, 4):
		raise ValueError(f'{job.name} drew {out.shape} for a {(job.h, job.w, 4)} canvas')
	out = _tint(np.clip(np.nan_to_num(out), 0, 1), job)
	data = (np.clip(out * job.ink[3], 0, 1) * 255 + 0.5).astype(np.uint8)
	picture = QImage(data.tobytes(), job.w, job.h, job.w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
	return (picture, extras) if extras is not None else picture


def _warpOrbit(base, theta: float, cx: float, cy: float, radius: float, nodule: float, reach: float):
	"""What the orbiting bulge adds to `base` (premultiplied RGBA float, the look's own picture) with the nodule at
	`theta`: a bulge of the dot itself, the dot's own cloud pulled outward by the nodule's own protrusion profile (the
	circle of the nodule around the dot's rim), so the rim's texture and light move out with it and there is no seam.
	Only the dot's cloud within `ORBIT_SOURCE_MAX` dot radii is sampled, so no neighbouring glyph is stretched.
	Returns the premultiplied delta picture (what to lay over `base`) and its top-left in the base's pixels, or None."""
	import numpy as np
	from scipy import ndimage as nd
	R, rn, D = radius, nodule, max(reach, 1e-3)
	half = math.asin(min(1.0, rn / D)) + 0.03
	r0 = ORBIT_INNER_START * R
	r1 = ORBIT_SOURCE_MAX * R + max(0.0, D + rn - R)
	pts = [(cx + rr * math.cos(a), cy + rr * math.sin(a)) for a in (theta - half, theta, theta + half) for rr in (r0, r1)]
	xs = [p[0] for p in pts]
	ys = [p[1] for p in pts]
	x0, x1 = max(0, int(math.floor(min(xs))) - 2), min(base.shape[1], int(math.ceil(max(xs))) + 2)
	y0, y1 = max(0, int(math.floor(min(ys))) - 2), min(base.shape[0], int(math.ceil(max(ys))) + 2)
	if x1 <= x0 or y1 <= y0:
		return None, (0, 0)
	yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
	dx, dy = xx - cx, yy - cy
	r = np.hypot(dx, dy)
	phi = np.arctan2(dy, dx)
	u = (phi - theta + math.pi) % (2 * math.pi) - math.pi
	su, cu = np.sin(u), np.cos(u)
	under = rn * rn - (D * su) ** 2
	prof = np.where(under >= 0, np.maximum(D * cu + np.sqrt(np.maximum(under, 0.0)) - R, 0.0), 0.0)   # where the nodule's circle is past the dot's rim
	q = np.clip((r - ORBIT_INNER_START * R) / (ORBIT_INNER_END - ORBIT_INNER_START) / R, 0, 1)
	pull = prof * q * q * (3 - 2 * q)
	r_src = r - pull
	fade = np.clip((ORBIT_SOURCE_MAX * R - r_src) / ((ORBIT_SOURCE_MAX - ORBIT_SOURCE_FADE) * R), 0, 1)
	fade = fade * fade * (3 - 2 * fade)
	sx = cx + r_src * np.cos(phi)
	sy = cy + r_src * np.sin(phi)
	valid = (fade > 0) & (pull > 0) & (sx >= 0) & (sx < base.shape[1] - 1) & (sy >= 0) & (sy < base.shape[0] - 1)
	warped = np.zeros((y1 - y0, x1 - x0, 4), np.float32)
	if valid.any():
		for ch in range(4):
			warped[..., ch] = nd.map_coordinates(base[..., ch], [sy, sx], order=1, mode='nearest', prefilter=False)
		warped *= (fade * valid)[..., None]
	delta = np.zeros_like(warped)
	baseBox = base[y0:y1, x0:x1]
	ba, wa = baseBox[..., 3], warped[..., 3]
	denom = np.maximum(1.0 - ba, 1e-4)
	da = np.where(wa > ba + 1e-4, np.clip((wa - ba) / denom, 0, 1), 0.0)
	# where the dot is solid the bulge only moves its colour (the rim's texture and light shifted outward)
	solid = (ba >= 0.999) & (wa >= 0.999) & (np.abs(warped[..., :3] - baseBox[..., :3]).max(axis=-1) > 1e-3)
	da = np.where(solid, 1.0, da)
	delta[..., :3] = np.clip(warped[..., :3] - baseBox[..., :3] * (1 - da[..., None]), 0, da[..., None])
	delta[..., 3] = da
	if not da.any():
		return None, (x0, y0)
	return delta, (x0, y0)


def _orbitFrames(picture: QImage, job, stop: threading.Event):
	"""The baked loop of a look's colon bulge: for each dot, (`fps`, [(image, x, y), ...]) in the picture's own pixels,
	or None where the dot has no period. Made off the GUI thread from the picture that just landed; `stop` ends it early."""
	import numpy as np
	orbit = job.orbit
	image = picture.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
	w, h = image.width(), image.height()
	data = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w * 4]
	base = data.reshape(h, w, 4).astype(np.float32) / 255
	dots = [((x - job.box.left()) * job.scale, (y - job.box.top()) * job.scale) for x, y in orbit.dots]
	radius, nodule, reach = orbit.radius * job.scale, orbit.nodule * job.scale, orbit.reach * job.scale
	loops = []
	for i, period in enumerate((orbit.top, orbit.bottom)):
		if not period:
			loops.append(None)
			continue
		base_s, base_fps = (ORBIT_TOP_S, ORBIT_TOP_FPS) if i == 0 else (ORBIT_BOTTOM_S, ORBIT_BOTTOM_FPS)
		fps = max(1, min(30, round(base_fps * base_s / period)))
		count = max(2, int(round(fps * period)))
		frames = []
		for k in range(count):
			if stop.is_set():
				return loops
			theta = 2 * math.pi * k / count - math.pi / 2   # clockwise from 12 o'clock, as the goo's orbit
			delta, (x0, y0) = _warpOrbit(base, theta, dots[i][0], dots[i][1], radius, nodule, reach)
			if delta is None:
				frames.append(None)
				continue
			rgba = (np.clip(delta, 0, 1) * 255 + 0.5).astype(np.uint8)
			frames.append((QImage(rgba.tobytes(), delta.shape[1], delta.shape[0], delta.shape[1] * 4,
			                      QImage.Format.Format_RGBA8888_Premultiplied).copy(), x0, y0))
		loops.append((fps, frames))
	return loops


_framesLock = threading.Condition()
_framesDone: list = []   # (weakref, state token, loops) from `_orbitFrames` for the GUI thread
_framesRunning = 0


def _bakeFrames(ref, token, job, picture: QImage, stop: threading.Event) -> None:
	global _framesRunning
	from LevityDash.lib.ui.frontends.PySide.texteffect import _backgroundThread
	_backgroundThread()
	loops = None
	try:
		try:
			loops = _orbitFrames(picture, job, stop)
		except Exception:  # noqa: BLE001 - the letters show; the colon keeps its still dots
			_complain(job.name)
		if not stop.is_set():
			with _framesLock:
				_framesDone.append((ref, token, loops))
			lander = _lander
			if lander is not None and isValid(lander):
				lander.frames.emit()
	finally:
		with _framesLock:
			_framesRunning -= 1


def _complain(name: str) -> None:
	if name not in _failed:
		_failed.add(name)
		log.exception(f'the {name} text effect failed; the letters are drawn plain')


def _gpuFallback(name: str) -> None:
	"""One log line the first time a look's GPU renderer fails; its picture is made on the CPU instead."""
	if name not in _gpuFailed:
		_gpuFailed.add(name)
		log.exception(f'the {name} look failed on the GPU; drawing it on the CPU')


def _work() -> None:
	global _running
	from LevityDash.lib.ui.frontends.PySide.texteffect import _backgroundThread
	_backgroundThread()
	while True:
		with _lock:
			while not _queue:
				_lock.wait()
			_, job = _queue.popitem(last=False)
			_running += 1
		picture = None
		try:
			if (picture := _cached(job.key)) is None:   # another label with the same text may have just made it
				picture = _render(job)
				_keep(job.key, picture)
		except Exception:  # noqa: BLE001 - the label keeps its plain letters
			_complain(job.name)
		with _lock:
			_done.append((job, picture))
			_running -= 1
		_lander.ready.emit()


# -- putting it up (GUI thread) --

def _moving(item) -> bool:
	animator = getattr(item, '_changeAnimator', None)
	return getattr(item, '_pendingChange', None) is not None or (animator is not None and animator.running)


def _land() -> None:
	with _lock:
		ready = _done[:]
		_done.clear()
	held = []
	for job, picture in ready:
		layer = job.layer()
		if layer is None or not isValid(layer.item) or layer.__dict__.get('_lookGeneration') != job.generation:
			continue
		if _moving(layer.item):   # the letters are being animated: the picture would cover it, so it waits
			held.append((job, picture))
			continue
		try:
			if picture is None:
				_unshow(layer)
			else:
				_show(layer, job, picture)
		except RuntimeError:  # the item is going away
			pass
	if held:
		with _lock:
			_done.extend(held)
		QTimer.singleShot(50, _land)


def _show(layer, job, picture) -> None:
	item = layer.item
	extras = None
	if isinstance(picture, tuple):
		picture, extras = picture
	if layer.effect is not None and layer.effect.isOverlay:
		# An overlay (the fireflies) draws over the letters and never replaces them: no picture item, no ink hidden.
		_unshow(layer)
		from LevityDash.lib.ui.frontends.PySide import fireflies
		fireflies.show(layer, picture, extras, job)
		return
	shown = layer.__dict__.get('_lookItem')
	if shown is None or not isValid(shown):
		shown = QGraphicsPixmapItem(item)
		shown.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
		shown.setZValue(0.05)
		shown.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		layer._lookItem = shown
		layer.children.append(shown)
	shown.setPixmap(QPixmap.fromImage(picture))
	shown.setTransform(QTransform())   # (a shape's stale picture is stretched to its new outline meanwhile, `shapeeffect.ShapeEffect.fit`)
	shown.setPos(job.box.topLeft())
	shown.setScale(1.0 / job.scale)
	layer._lookMadeFor = (job.path.boundingRect(), job.box.topLeft())
	layer._lookShape = job.outline
	_ink(item, layer, True)
	_showOrbit(layer, job, shown, picture)


def _orbitBoard(layer):
	"""The Quick board when it draws the colon bulge as a sprite of its own (`QuickBoard.setSprite`); None otherwise."""
	try:
		scene = layer.item.scene()
	except RuntimeError:
		return None
	board = getattr(scene, 'quickBoard', None) if scene is not None else None
	return board if board is not None and getattr(board, 'sprites', False) else None


def _showOrbit(layer, job, shown, picture: QImage) -> None:
	"""The orbiting bulge of a clock's colon on a look: a baked loop of the look's own picture with the dot's cloud bent
	outward (`_orbitFrames`), each frame a delta laid over the still picture (`shown`) in its own pixels. The timer only
	swaps the frame for now: nothing is rendered or warped as it turns. On the Quick board the loop is one atlas per dot
	played by Quick (`QuickBoard.setSprite`), so no scene item paints or is captured."""
	orbit = job.orbit
	periods = (orbit.top, orbit.bottom) if orbit is not None else ()
	active = [(i, period) for i, period in enumerate(periods) if period]
	if orbit is None or not active:
		_dropOrbit(layer)
		return
	_dropOrbit(layer)
	board = _orbitBoard(layer)
	token = object()
	stop = threading.Event()
	state = layer.__dict__['_lookOrbit'] = SimpleNamespace(parent=shown, layer=weakref.ref(layer), token=token, stop=stop, items=[], frames=None,
	                                                        timer=QTimer(), shownPixmaps={}, board=board, atlases=None, keys={}, effect=layer.effect,
	                                                        name=job.name)
	if board is None:
		for _ in active:
			item = QGraphicsPixmapItem(shown)
			item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
			item.setZValue(0.01)
			item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
			item.setVisible(False)
			state.items.append(item)
	state.pairs = [(item, i) for item, (i, period) in zip(state.items, active)]
	state.tick = lambda now=None, state=state: _orbitTick(state, now)
	state.timer.setInterval(ORBIT_TICK_MS)
	state.timer.timeout.connect(state.tick)
	state.timer.start()
	global _framesRunning
	with _framesLock:
		_framesRunning += 1
	threading.Thread(target=_bakeFrames, args=(weakref.ref(layer), token, job, picture, stop), name='text-look-orbit', daemon=True).start()


def _landFrames() -> None:
	with _framesLock:
		ready = _framesDone[:]
		_framesDone.clear()
	for ref, token, loops in ready:
		layer = ref()
		if layer is None or not isValid(layer.item):
			continue
		state = layer.__dict__.get('_lookOrbit')
		if state is None or state.token is not token:
			continue
		if loops is None:
			_dropOrbit(layer)
			continue
		state.frames = loops
		if state.board is not None:
			try:
				state.atlases = [_orbitAtlas(loop) if loop else None for loop in loops]
			except Exception:  # noqa: BLE001 - the letters show; the colon keeps its still dots
				_complain(state.name)
				_dropOrbit(layer)
				continue
		state.tick()


def _orbitAtlas(loop):
	"""One loop's frames in a grid of cells as big as the biggest frame (the same shape `texteffect._orbitAtlas` makes for the
	goo's nodules): (atlas, cols, rows, union rectangle in picture pixels, (cell width, cell height), flat offsets x0, y0, ...)."""
	from PySide6.QtGui import QPainter
	fps, frames = loop
	count = len(frames)
	got = {k: frame for k, frame in enumerate(frames) if frame is not None}
	if not got:
		return None
	x0 = min(f[1] for f in got.values())
	y0 = min(f[2] for f in got.values())
	x1 = max(f[1] + f[0].width() for f in got.values())
	y1 = max(f[2] + f[0].height() for f in got.values())
	cw = max(f[0].width() for f in got.values()) + 2
	ch = max(f[0].height() for f in got.values()) + 2
	cols = max(1, math.ceil(math.sqrt(count)))
	rows = max(1, math.ceil(count / cols))
	atlas = QImage(cols * cw, rows * ch, QImage.Format.Format_ARGB32_Premultiplied)
	atlas.fill(Qt.GlobalColor.transparent)
	painter = QPainter(atlas)
	offsets = []
	for k in range(count):
		frame = got.get(k)
		if frame is None:
			near = next((j % count for d in range(1, count // 2 + 1) for j in (k - d, k + d) if (j % count) in got), None)
			frame = got.get(near)
		if frame is None:
			offsets += [0.0, 0.0]
			continue
		image, x, y = frame
		painter.drawImage(QPointF((k % cols) * cw + 1, (k // cols) * ch + 1), image)
		offsets += [x - x0, y - y0]
	painter.end()
	return SimpleNamespace(fps=fps, frames=count, atlas=atlas, cols=cols, rows=rows, cell=QRectF(x0 - 1, y0 - 1, x1 - x0 + 2, y1 - y0 + 2),
	                       size=(cw, ch), offsets=offsets, scaled=None)


def _orbitTickSprites(state, layer, now: Optional[float] = None) -> None:
	"""Keep each Quick sprite over the still picture: the atlas is uploaded once; the tick only sends where the picture is
	now and its opacity (Quick plays the frames itself)."""
	board, shown = state.board, state.parent
	if board is None or not isValid(shown) or not state.atlases:
		return
	try:
		visible = shown.isVisible() and layer.item.isVisible()
		opacity = shown.effectiveOpacity()
	except RuntimeError:
		return
	view = getattr(board, 'view', None)
	if view is None:
		return
	for i, atlas in enumerate(state.atlases):
		if atlas is None:
			continue
		rect = QRectF(view.mapFromScene(shown.mapRectToScene(atlas.cell)).boundingRect())
		if rect.width() <= 0 or rect.height() <= 0:
			continue
		k = rect.width() / max(1e-6, atlas.cell.width())
		if atlas.scaled is None or atlas.scaled[0] != k:
			atlas.scaled = (k, atlas.offsets, [round(v * k, 2) for v in atlas.offsets])
		key = state.keys.get(i)
		upload = False
		if key is None:
			key = state.keys[i] = f'look-orbit-{id(state)}-{i}'
			upload = True
		board.setSprite(key, atlas.atlas if upload else None, atlas.cols, atlas.rows, atlas.frames, atlas.fps, rect, opacity, visible,
		                cell=(atlas.size[0] * k, atlas.size[1] * k), offsets=atlas.scaled[2])


def _orbitTick(state, now: Optional[float] = None) -> None:
	layer = state.layer()
	if layer is None or not isValid(state.parent) or not all(isValid(item) for item, _ in state.pairs):
		state.timer.stop()
		return
	if state.frames is None:
		return
	if state.board is not None:
		_orbitTickSprites(state, layer, now)
		return
	now = time.time() if now is None else now
	for item, i in state.pairs:
		loop = state.frames[i]
		if not loop or not loop[1]:
			continue
		fps, frames = loop
		k = int(now * fps) % len(frames)
		frame = frames[k]
		if frame is None:
			item.setVisible(False)
			continue
		picture, x, y = frame
		if isinstance(picture, QImage):
			picture = QPixmap.fromImage(picture)
			frames[k] = (picture, x, y)
		if state.shownPixmaps.get(id(item)) is not picture:
			state.shownPixmaps[id(item)] = picture
			item.setPixmap(picture)
			item.setPos(x, y)
			item.setVisible(True)


def _dropOrbit(layer) -> None:
	state = layer.__dict__.pop('_lookOrbit', None)
	if state is None:
		return
	state.stop.set()
	state.timer.stop()
	board = getattr(state, 'board', None)
	if board is not None:
		for key in list(getattr(state, 'keys', {}).values()):
			try:
				board.dropSprite(key)
			except RuntimeError:
				pass
	state.keys = {}
	for item in state.items:
		if isValid(item):
			itemLifetime.dispose(item)
	state.items = []
	state.frames = None
	state.atlases = None


def orbitChanged(layer) -> None:
	"""The layer's look was rebuilt for another effect: a Quick sprite orbit from the old look is dropped at once."""
	state = layer.__dict__.get('_lookOrbit')
	if state is not None and getattr(state, 'board', None) is not None and getattr(state, 'effect', None) != layer.effect:
		_dropOrbit(layer)


def _unshow(layer) -> None:
	if '_lookField' in layer.__dict__:
		from LevityDash.lib.ui.frontends.PySide import fireflies
		fireflies.drop(layer)
	_dropOrbit(layer)
	shown = layer.__dict__.pop('_lookItem', None)
	if shown is None:
		return
	if shown in layer.children:
		layer.children.remove(shown)
	if isValid(shown):
		itemLifetime.dispose(shown)
	_ink(layer.item, layer, False)


def _ink(item, layer, covered: bool) -> None:
	"""Stop the label painting its own letters while any of its layers has a picture up, and start again after."""
	if not isValid(item):
		return
	layers = item.__dict__.setdefault('_lookCovering', weakref.WeakSet())
	(layers.add if covered else layers.discard)(layer)
	if bool(layers) != item._lookInk:
		item._lookInk = bool(layers)
		item._applyInk()


# -- waiting (tests and render tools) --

def busy() -> bool:
	"""True while any label is still waiting for its picture, or its colon loop is being baked."""
	with _lock:
		waiting = bool(_starting or _queue or _running or _done)
	with _framesLock:
		return waiting or bool(_framesRunning or _framesDone)


def wait(app, timeout: float = 30.0) -> bool:
	"""Run the event loop until every picture asked for is up; False if `timeout` passed first."""
	end = time.monotonic() + timeout
	while busy():
		if time.monotonic() > end:
			return False
		app.processEvents()
		time.sleep(0.005)
	app.processEvents()
	return True
