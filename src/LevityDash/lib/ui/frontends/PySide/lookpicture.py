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
#: Milliseconds between two moves of a look's colon nodules: 20 a second is smooth at a dot's pace and costs two `setPos`.
ORBIT_TICK_MS = 50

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


class _Lander(QObject):
	"""Lives on the GUI thread, so the worker's signal runs `_land` there."""
	ready = Signal()


def _gui() -> _Lander:
	global _lander
	if _lander is None or not isValid(_lander):
		_lander = _Lander()
		_lander.ready.connect(_land, Qt.ConnectionType.QueuedConnection)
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
	path = layer.silhouette(item.path())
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
	key = (effect.style, effect.look, _shape(path, scale * 2), w, h, round(px * scale * 2), ink.rgba(), light, SEED)
	orbit = _orbitFor(effect, path, px, look)
	return SimpleNamespace(layer=weakref.ref(layer), id=id(layer), generation=layer._lookGeneration, key=key, look=look, name=effect.style,
	                       settings=dict(effect.look), path=QPainterPath(path), box=padded, scale=scale, w=w, h=h, px=px * scale,
	                       ink=ink.getRgbF(), inkKey=ink.rgba(), light=light, outline=layer._lookOutline, orbit=orbit, nub=None)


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


def _render(job):
	import numpy as np
	image = QImage(job.w, job.h, QImage.Format.Format_Alpha8)
	image.fill(0)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.scale(job.scale, job.scale)
	painter.translate(-job.box.left(), -job.box.top())
	painter.fillPath(job.path, QColor(255, 255, 255))
	painter.end()
	mask = np.frombuffer(image.constBits(), np.uint8).reshape(job.h, image.bytesPerLine())[:, :job.w].astype(np.float32) / 255
	canvas = textlooks.Canvas(mask, float(job.px), tuple(job.ink[:3]), _lit(job.light), SEED)
	defaults = {name: setting[0] for name, setting in job.look.SETTINGS.items()}
	out = job.look.render(canvas, **{**defaults, **job.settings})
	extras = None
	if isinstance(out, tuple):   # an overlay look: the picture and what its moving part needs (`textlooks.fireflies`)
		out, extras = out
	if out.shape != (job.h, job.w, 4):
		raise ValueError(f'{job.name} drew {out.shape} for a {(job.h, job.w, 4)} canvas')
	data = (np.clip(np.nan_to_num(out) * job.ink[3], 0, 1) * 255 + 0.5).astype(np.uint8)
	picture = QImage(data.tobytes(), job.w, job.h, job.w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
	return (picture, extras) if extras is not None else picture


def _nub(job) -> SimpleNamespace:
	"""The look's own puff around a disk `orbit.nodule` across: the nodule of a clock's colon, drawn once by the same
	look, light, ink and settings as the letters (`job.px` keeps its billows the letters' size). Returns the picture and
	the point in it the nodule circles about. Cached by what it is made from, not by the digits around the colon."""
	import numpy as np
	orbit = job.orbit
	radius = max(orbit.nodule * job.scale, 0.25)
	left, top, right, bottom = (share * job.px for share in job.look.REACH)
	w = max(2, int(math.ceil(2 * radius + left + right + 4)))
	h = max(2, int(math.ceil(2 * radius + top + bottom + 4)))
	cx, cy = left + 2 + radius, top + 2 + radius
	key = ('nub', job.name, tuple(sorted(job.settings.items())), round(job.px, 2), round(radius, 2), job.inkKey, job.light, SEED)
	if (cached := _cached(key)) is not None:
		return SimpleNamespace(image=cached, cx=cx, cy=cy)
	image = QImage(w, h, QImage.Format.Format_Alpha8)
	image.fill(0)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	disc = QPainterPath()
	disc.addEllipse(QPointF(cx, cy), radius, radius)
	painter.fillPath(disc, QColor(255, 255, 255))
	painter.end()
	mask = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w].astype(np.float32) / 255
	canvas = textlooks.Canvas(mask, float(job.px), tuple(job.ink[:3]), _lit(job.light), SEED)
	defaults = {name: setting[0] for name, setting in job.look.SETTINGS.items()}
	out = job.look.render(canvas, **{**defaults, **job.settings})
	if out.shape != (h, w, 4):
		raise ValueError(f'{job.name} drew {out.shape} for a {(h, w, 4)} nub canvas')
	data = (np.clip(np.nan_to_num(out) * job.ink[3], 0, 1) * 255 + 0.5).astype(np.uint8)
	picture = QImage(data.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
	_keep(key, picture)
	return SimpleNamespace(image=picture, cx=cx, cy=cy)


def _complain(name: str) -> None:
	if name not in _failed:
		_failed.add(name)
		log.exception(f'the {name} text effect failed; the letters are drawn plain')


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
		if picture is not None and job.orbit is not None:
			try:
				job.nub = _nub(job)
			except Exception:  # noqa: BLE001 - the letters show; the colon keeps its still dots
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
	_showOrbit(layer, job, shown)


def _showOrbit(layer, job, shown) -> None:
	"""The nodules of a clock's colon on a look: one small puff of the look circles the top dot, one the bottom, over
	the still picture (`shown`). They are children of the picture in its own pixels, so they carry its place, scale and
	transform, and only their positions change as the timer turns: no picture is made per frame."""
	orbit, nub = job.orbit, job.nub
	periods = (orbit.top, orbit.bottom) if orbit is not None else ()
	active = [(i, period) for i, period in enumerate(periods) if period]
	if nub is None or not active:
		_dropOrbit(layer)
		return
	state = layer.__dict__.get('_lookOrbit')
	if state is None or state.parent is not shown or len(state.items) != len(active):
		_dropOrbit(layer)
		state = layer.__dict__['_lookOrbit'] = SimpleNamespace(parent=shown, layer=weakref.ref(layer), items=[], timer=QTimer())
		for _ in active:
			item = QGraphicsPixmapItem(shown)
			item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
			item.setZValue(0.01)
			item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
			state.items.append(item)
		state.tick = lambda now=None, state=state: _orbitTick(state, now)
		state.timer.setInterval(ORBIT_TICK_MS)
		state.timer.timeout.connect(state.tick)
	pixmap = QPixmap.fromImage(nub.image)
	for item in state.items:
		item.setPixmap(pixmap)
	state.nub = nub
	state.reach = orbit.reach * job.scale
	state.dots = [((x - job.box.left()) * job.scale, (y - job.box.top()) * job.scale) for x, y in orbit.dots]
	state.pairs = [(item, state.dots[i], period) for item, (i, period) in zip(state.items, active)]
	state.tick()
	if not state.timer.isActive():
		state.timer.start()


def _orbitTick(state, now: Optional[float] = None) -> None:
	layer = state.layer()
	if layer is None or not isValid(state.parent) or not all(isValid(item) for item, _, _ in state.pairs):
		state.timer.stop()
		return
	now = time.time() if now is None else now
	for item, (x, y), period in state.pairs:
		angle = 2 * math.pi * ((now % period) / period)   # clockwise from 12 o'clock, as the goo's orbit
		item.setPos(x + state.reach * math.sin(angle) - state.nub.cx, y - state.reach * math.cos(angle) - state.nub.cy)


def _dropOrbit(layer) -> None:
	state = layer.__dict__.pop('_lookOrbit', None)
	if state is None:
		return
	state.timer.stop()
	for item in state.items:
		if isValid(item):
			itemLifetime.dispose(item)
	state.items = []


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
	"""True while any label is still waiting for its picture."""
	with _lock:
		return bool(_starting or _queue or _running or _done)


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
