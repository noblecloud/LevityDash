"""Fireflies on a label or a shape: the moving half of the `fireflies` look (`lib/ui/textlooks/fireflies.py`).

The look is one still picture, made once per size and light: a row of glow sprites and the homes where fireflies may
sit. This module draws those sprites as a small `QGraphicsItem`, `FireflyField`, a child of the layer that owns the
picture (so it inherits the text's transform and, on a shape, the reveal clip). One shared `QTimer` ticks every field
on the board (the pattern of `texteffect._wobblers`). Every dot is its own tiny `QGraphicsPixmapItem` holding one sprite
cell; a tick moves that item, swaps its frame (the fairies' wings) and sets its opacity, so Qt repaints only the small
rectangle of each sprite that changed, and nothing is drawn in Python. The look picture is never asked for again by the
field: a new one arrives from `lookpicture._show` when the light or the size has really changed, and `show` lays a new
field over it.

The field's `boundingRect` is the picture's rectangle (the habitat), set once, and a wandering dot is clamped to it, so
the item never grows a huge bounding rectangle.

Speed and cost: one timer for all fields, at the fastest `fps` among them (12 by default, never above 20); no drawing at
all when no field is visible, in a scene, or on screen (a view is looking at it). The night fade comes from
`lib/light.py` once a minute (`_applyLight`); it changes the pixels' opacity without remaking the picture.
"""
from __future__ import annotations

import math
import random
import time
import weakref
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPixmapItem
from shiboken6 import isValid

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui.frontends.PySide import itemLifetime, qtLogger

__all__ = ['FireflyField', 'MAX_DOTS', 'show', 'drop', 'tick']

log = qtLogger.getChild('Fireflies')

#: Most dots on the board together; the rest are dropped with one warning.
MAX_DOTS = 120
#: Ticks a second when the dashboard does not say (`fps` 4 to 20; never above 20).
DEFAULT_FPS = 12.0
MAX_FPS = 20.0
MIN_FPS = 4.0
#: Seconds between looks at the light for the night fade (as a shadow refreshes).
LIGHT_EVERY = 60.0
#: Seconds between the positions a fairy's trail keeps.
TRAIL_EVERY = 0.6
#: A dot that has not moved this many device pixels (or changed its opacity this much) is left alone for a tick.
MOVE_STEP, ALPHA_STEP = 0.3, 0.06

_fields: 'weakref.WeakSet[FireflyField]' = weakref.WeakSet()
_timer: Optional[QTimer] = None
_warnedCap = False


def _smooth(low: float, high: float, x: float) -> float:
	t = 0.0 if x <= low else 1.0 if x >= high else (x - low) / (high - low)
	return t * t * (3 - 2 * t)


def _night(level: float) -> float:
	"""0 by day (level 1), 1 from civil twilight to deep night: the same curve the look's sprites use."""
	return 1.0 - _smooth(0.25, 0.90, level)


class _Dot:
	"""One firefly: where home is, how it wanders, when it blinks, and the sprite item that draws it."""

	__slots__ = ('home', 'ampx', 'ampy', 'w1', 'w2', 'w3', 'w4', 'p1', 'p2', 'p3', 'p4', 'period', 'phase', 'blink', 'bright',
	             'vary', 'frame', 'flutter', 'trail', 'trailAt', 'x', 'y', 'alpha', 'rect', 'item', 'trails')

	def __init__(self):
		self.trail = None
		self.trailAt = 0.0
		self.x = self.y = 0.0
		self.alpha = 0.0
		self.rect = QRectF()
		self.item = None
		self.trails = ()


class FireflyField(QGraphicsItem):
	"""The moving fireflies of one looked label or shape: glow sprites drifting and blinking round their homes.

	Each dot is its own small `QGraphicsPixmapItem`, so a tick moves and fades dots (Qt then repaints only each sprite's
	own rectangle) and draws nothing in Python. The field itself draws nothing; its `boundingRect` is the habitat, the
	look's picture rect, set once and never changed.
	"""

	#: The look this field draws for: a layer keeps its field while that look is rebuilt, and drops it for another.
	lookName = 'fireflies'

	def __init__(self, parent, image: QPixmap, extras: dict, settings: dict, job, count: int):
		super().__init__(parent)
		self._settings = dict(settings)
		self._style = extras.get('style', 'firefly')
		self._scale = max(float(job.scale), 1e-6)
		self._unit = float(job.px) / self._scale
		self._cell = int(extras.get('cell', 0))
		self._frames = int(extras.get('frames', 0))
		#: The habitat: the look's picture rect, in the item's own coordinates, set once and never changed.
		self._rect = QRectF(0, 0, job.w / self._scale, job.h / self._scale)
		self._margin = 0.5 * max(self._cell, 1) * 1.15 / self._scale
		self._pixmaps = self._slice(image)
		self._fps = max(MIN_FPS, min(MAX_FPS, float(self._settings.get('fps', DEFAULT_FPS))))
		self._next = 0.0
		self._t0 = time.monotonic()
		self._fade = 1.0
		self._cloud = 0.0
		self._lightAt = 0.0
		self._fixed = getattr(job, 'light', None) is None or job.light[4] is None
		self._dots: list = []
		self.setPos(job.box.topLeft())
		self.setZValue(0.08)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setAcceptHoverEvents(False)
		self._dots = self._makeDots(extras, count)
		self._buildItems()
		self._point(time.monotonic())
		self._applyLight(force=True)

	# -- what it is made of --

	def _slice(self, image: QPixmap) -> list:
		cell, frames = self._cell, self._frames
		if cell <= 0 or frames <= 0 or image.isNull():
			return []
		return [image.copy(i * cell, 0, cell, cell) for i in range(frames)]

	def _makeDots(self, extras: dict, count: int) -> list:
		homes = extras.get('homes') or []
		if not homes or not self._pixmaps or count <= 0:
			return []
		rng = random.Random(0xF1EF)
		blink = max(0.0, min(1.0, float(self._settings.get('blink', 0.6))))
		speed = max(0.0, float(self._settings.get('speed', 0.5)))
		drift = max(0.0, float(self._settings.get('drift', 0.25))) * self._unit
		dots = []
		for index in range(min(count, len(homes))):
			hx, hy = homes[index]
			dot = _Dot()
			dot.home = QPointF(hx / self._scale, hy / self._scale)
			dot.ampx = drift * rng.uniform(0.45, 1.0) / 1.45
			dot.ampy = drift * rng.uniform(0.45, 1.0) / 1.45
			base = max(0.03, speed) * rng.uniform(0.12, 0.30)
			dot.w1 = base * rng.uniform(0.7, 1.1)
			dot.w2 = dot.w1 * rng.uniform(1.6, 2.4)
			dot.w3 = base * rng.uniform(0.7, 1.1)
			dot.w4 = dot.w3 * rng.uniform(1.6, 2.4)
			dot.p1, dot.p2, dot.p3, dot.p4 = (rng.uniform(0, math.tau) for _ in range(4))
			dot.period = rng.uniform(2.0, 7.0)
			dot.phase = rng.uniform(0, math.tau)
			dot.blink = blink * rng.uniform(0.7, 1.0)
			dot.bright = rng.uniform(0.62, 1.0)
			dot.frame = rng.randrange(self._frames) if self._frames else 0
			if self._style == 'fairy':
				dot.vary = rng.uniform(0.80, 1.12)
				dot.flutter = rng.uniform(2.2, 3.6)
				dot.trail = []
				dot.trailAt = self._t0 + TRAIL_EVERY
			else:
				dot.vary = 1.0
				dot.flutter = 0.0
				dot.trail = None
			dots.append(dot)
		return dots

	def _item(self, scale: float) -> QGraphicsPixmapItem:
		item = QGraphicsPixmapItem(self)
		item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
		item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		item.setAcceptHoverEvents(False)
		item.setScale(scale)
		item.setOpacity(0.0)
		item.setVisible(False)
		return item

	def _buildItems(self) -> None:
		for dot in self._dots:
			dot.item = self._item(dot.vary / self._scale)
			if self._style == 'fairy':
				dot.trails = tuple(self._item(dot.vary * (0.60 - 0.14 * k) / self._scale) for k in range(3))
			pixmap = self._pixmaps[dot.frame % len(self._pixmaps)]
			dot.item.setPixmap(pixmap)
			for trail_item in dot.trails:
				trail_item.setPixmap(pixmap)

	# -- the geometry --

	def boundingRect(self) -> QRectF:
		return self._rect

	def paint(self, painter, option, widget=None) -> None:
		pass   # each dot is its own pixmap item; the field draws nothing

	def _box(self, x: float, y: float) -> QRectF:
		r = self._margin
		return QRectF(x - r, y - r, 2 * r, 2 * r)

	def _at(self, dot: _Dot, t: float, active: bool = True):
		x = dot.home.x() + dot.ampx * (math.sin(dot.w1 * t + dot.p1) + 0.45 * math.sin(dot.w2 * t + dot.p2))
		y = dot.home.y() + dot.ampy * (math.cos(dot.w3 * t + dot.p3) + 0.45 * math.sin(dot.w4 * t + dot.p4))
		lo_x, hi_x = self._margin, self._rect.width() - self._margin
		lo_y, hi_y = self._margin, self._rect.height() - self._margin
		x = self._rect.width() * 0.5 if hi_x < lo_x else min(max(x, lo_x), hi_x)
		y = self._rect.height() * 0.5 if hi_y < lo_y else min(max(y, lo_y), hi_y)
		if not active:
			return x, y, 0.0, dot.frame
		b = 0.5 + 0.5 * math.sin(math.tau * t / dot.period + dot.phase)
		s = b * b * (3 - 2 * b)
		alpha = dot.bright * (1 - dot.blink * (1 - s))
		frame = dot.frame
		if self._style == 'fairy' and self._frames:
			frame = int(t * dot.flutter + dot.phase) % self._frames
		return x, y, alpha, frame

	def _place(self, dot: _Dot, x: float, y: float, alpha: float, frame: float) -> None:
		"""Put a dot's sprite (and a fairy's trail copies) where it is, at its opacity, in the atlas frame `frame`."""
		item = dot.item
		if item is None:
			return
		op = max(0.0, min(1.0, alpha))
		if frame != dot.frame:
			pixmap = self._pixmaps[frame % len(self._pixmaps)]
			item.setPixmap(pixmap)
			for trail_item in dot.trails:
				trail_item.setPixmap(pixmap)
		half = self._cell * dot.vary / self._scale / 2
		item.setPos(x - half, y - half)
		if abs(item.opacity() - op) > 0.004:
			item.setOpacity(op)
		show = op > 0.002
		if item.isVisible() != show:
			item.setVisible(show)
		if dot.trails:
			for k, trail_item in enumerate(dot.trails):
				if k >= len(dot.trail):
					if trail_item.isVisible():
						trail_item.setVisible(False)
					continue
				point = dot.trail[k]
				halfk = self._cell * dot.vary * (0.60 - 0.14 * k) / self._scale / 2
				trail_item.setPos(point.x() - halfk, point.y() - halfk)
				top = max(0.0, min(1.0, op * (0.32 - 0.10 * k)))
				if abs(trail_item.opacity() - top) > 0.004:
					trail_item.setOpacity(top)
				tshow = top > 0.002
				if trail_item.isVisible() != tshow:
					trail_item.setVisible(tshow)

	def _point(self, now: float) -> None:
		"""Lay every dot where it is at `now` (a fresh field has drawn nothing yet)."""
		t = now - self._t0
		for dot in self._dots:
			x, y, alpha, frame = self._at(dot, t)
			self._place(dot, x, y, alpha, frame)
			dot.x, dot.y, dot.alpha, dot.frame = x, y, alpha, frame
			dot.rect = self._box(x, y)

	def _footprint(self, dot: _Dot) -> QRectF:
		"""What this dot draws now: itself and, for a fairy, its trail copies (all inside its own box)."""
		rect = self._box(dot.x, dot.y)
		if dot.trail:
			for point in dot.trail:
				rect = rect.united(self._box(point.x(), point.y()))
		return rect

	# -- moving --

	def tick(self, now: float) -> None:
		"""Advance to `now`: move and blink the dots' sprite items, each one only its own small rectangle."""
		self._applyLight()
		t = now - self._t0
		active = int(round(len(self._dots) * (1 - 0.45 * self._cloud)))
		move_eps = MOVE_STEP / self._scale
		for index, dot in enumerate(self._dots):
			if index >= active:
				if dot.alpha > 0.002:
					dot.alpha = 0.0
					self._place(dot, dot.x, dot.y, 0.0, dot.frame)
				continue
			x, y, alpha, frame = self._at(dot, t)
			moved = abs(x - dot.x) > move_eps or abs(y - dot.y) > move_eps
			changed = moved or abs(alpha - dot.alpha) > ALPHA_STEP or frame != dot.frame
			if dot.trail is not None and now >= dot.trailAt:
				if not dot.trail or abs(dot.trail[0].x() - dot.x) + abs(dot.trail[0].y() - dot.y) > move_eps:
					dot.trail.insert(0, QPointF(dot.x, dot.y))
					del dot.trail[3:]
					changed = True
				dot.trailAt = now + TRAIL_EVERY
			if not changed:
				continue
			self._place(dot, x, y, alpha, frame)
			dot.x, dot.y, dot.alpha, dot.frame = x, y, alpha, frame
			dot.rect = self._footprint(dot)

	# -- the light --

	def _applyLight(self, force: bool = False) -> None:
		"""Fade with the sun (once a minute): `lib/light.py`, no picture remade, only each sprite's opacity set."""
		now = time.monotonic()
		if not force and now - self._lightAt < LIGHT_EVERY:
			return
		self._lightAt = now
		if self._fixed:
			level, cloud = 1.0, 0.0
		else:
			level = float(lightlib.sky(lightlib.current()).level)
			cloud = float(lightlib.overcast())
		night = max(0.0, float(self._settings.get('night', 1.0)))
		fade = max(0.0, min(1.0, night * (0.1 + 0.9 * _night(level)) * (1 - 0.35 * cloud)))
		changed_fade = abs(fade - self._fade) > 0.006
		changed_cloud = abs(cloud - self._cloud) > 0.03
		self._fade, self._cloud = fade, cloud
		if not self._dots or not (changed_fade or changed_cloud):
			return
		if changed_fade:
			# the field's own opacity fades every sprite at once; Qt repaints the habitat's rectangle only when this
			# really changes (minute steps), and the sprites' own opacity is their blink
			self.setOpacity(fade)
		if changed_cloud:
			active = int(round(len(self._dots) * (1 - 0.45 * self._cloud)))
			for index, dot in enumerate(self._dots):
				if index >= active and dot.alpha > 0.002:
					dot.alpha = 0.0
					self._place(dot, dot.x, dot.y, 0.0, dot.frame)

	def itemChange(self, change, value):
		if change in (QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged, QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged) and hasattr(self, '_rect'):
			_wake(self)
		return super().itemChange(change, value)


# -- the one timer for every field --


def _runs(field: FireflyField) -> bool:
	"""True when the field is visible, in a scene, and (if the scene has views) on screen in one of them."""
	try:
		if not isValid(field) or not field.isVisible() or field.scene() is None:
			return False
		views = field.scene().views()
		if views:
			rect = field.sceneBoundingRect()
			for view in views:
				try:
					if view.mapFromScene(rect).boundingRect().intersects(view.viewport().rect()):
						return True
				except RuntimeError:
					continue
			return False
		return True
	except RuntimeError:
		return False


def _live(field: FireflyField) -> bool:
	"""A field that still exists and is in a scene (one removed from the board is not counted or ticked)."""
	try:
		return isValid(field) and field.scene() is not None
	except RuntimeError:
		return False


def _retune() -> None:
	"""Run the timer at the fastest `fps` asked for by a field (never above 20)."""
	if _timer is None:
		return
	fastest = 0.0
	for field in list(_fields):
		if _live(field):
			fastest = max(fastest, field._fps)
	if fastest <= 0:
		return
	ms = max(50, int(math.ceil(1000.0 / min(MAX_FPS, fastest))))
	if _timer.interval() != ms:
		_timer.setInterval(ms)


def _ensureTimer() -> None:
	global _timer
	if _timer is None:
		_timer = QTimer()
		_timer.timeout.connect(tick)
	_retune()
	if not _timer.isActive():
		_timer.start()


def _wake(field: FireflyField) -> None:
	"""A field became visible or entered a scene: start the timer again if it had stopped."""
	if _timer is not None and _runs(field) and not _timer.isActive():
		_retune()
		_timer.start()


def _stopIfIdle() -> None:
	if _timer is None:
		return
	if not any(_live(field) for field in list(_fields)):
		_timer.stop()


def tick(now: Optional[float] = None) -> None:
	"""One tick of the shared timer: every field that is visible and on screen advances if its own `fps` is due."""
	now = time.monotonic() if now is None else now
	active = False
	for field in list(_fields):
		if not isValid(field):
			_fields.discard(field)
			continue
		if not _runs(field):
			continue
		active = True
		if now + 1e-6 < field._next:
			continue
		field._next = now + 1.0 / field._fps
		try:
			field.tick(now)
		except RuntimeError:   # the item is already gone
			_fields.discard(field)
	if not active and _timer is not None:
		_timer.stop()


# -- hooked from lookpicture._show and _unshow --


def _totalDots() -> int:
	return sum(len(field._dots) for field in list(_fields) if _live(field))


def show(layer, picture, extras: dict, job) -> None:
	"""A picture of the `fireflies` look has landed on `layer`: lay a `FireflyField` over the letters for it."""
	global _warnedCap
	drop(layer)
	extras = extras or {}
	count = int(extras.get('count', 0))
	if count <= 0 or not extras.get('homes'):
		return
	settings = {name: setting[0] for name, setting in job.look.SETTINGS.items()}
	settings.update(job.settings)
	room = MAX_DOTS - _totalDots()
	if count > room:
		if not _warnedCap:
			_warnedCap = True
			log.warning(f'fireflies are capped at {MAX_DOTS} dots on the board; {count - max(room, 0)} dropped')
		count = max(room, 0)
		if count <= 0:
			return
	field = FireflyField(layer.item, QPixmap.fromImage(picture), extras, settings, job, count)
	layer.__dict__['_lookField'] = field
	_fields.add(field)
	_ensureTimer()


def drop(layer) -> None:
	"""This layer has no fireflies any more (another look, no look, or a new picture is about to arrive)."""
	field = layer.__dict__.pop('_lookField', None)
	if field is None:
		return
	_fields.discard(field)
	if isValid(field):
		itemLifetime.dispose(field)
	_stopIfIdle()
