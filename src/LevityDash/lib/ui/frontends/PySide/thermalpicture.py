"""Temperature values as lava and ice (`lava-ice`, `lib/ui/lava_ice.py`) on the ordinary board.

The Quick board draws them itself (`canvas/quickthermal.py`). Everywhere else each number is a picture over the label:
`devtools/lava_quick/bakery.py` bakes the shapes of a number in a process of its own, a worker thread draws the look with
wgpu (`thermalgpu.py`), and the GUI thread only puts the finished picture up. Until the first one is there, and in the mild
range, the label looks as it always does; after that the number before stays up until the new one is ready.

Ice is drawn once and again when the sky behind it has changed (looked at every `GROUND_S` seconds). Lava moves: `FPS`
pictures a second, `FPS_DRIP` while a drop falls (`LEVITY_LAVA_FPS=8` or `8,16`), none while nobody can see it. Needs the `wgpu`
package; without it the label keeps its own look. ``LEVITY_LAVA_ICE=0`` turns it off.
"""
from __future__ import annotations

import math
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, QRectF, QStandardPaths, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsPixmapItem
from shiboken6 import isValid

from LevityDash.lib.ui.frontends.PySide import itemLifetime, qtLogger, thermalgpu
from LevityDash.lib.ui.lava_ice import celsiusOf, read, Reading

__all__ = ['busy', 'changed', 'enabled', 'place', 'stop', 'wait']

log = qtLogger.getChild('LavaIce')

FIELD_W, FIELD_H = thermalgpu.FIELD_W, thermalgpu.FIELD_H
TALL, BASELINE = 0.75665, 1.15   # how tall the baked digits are and where they stand in the field (`bake.py`)
SPARE = 1.04          # how much wider than the label the digits may get when it has no box
SMALLEST = 34         # view pixels: smaller digits keep the label's own look, because lava or ice that small can't be read
LANTERN = 0.55        # how much light ice gives off itself with a black sky behind it
GROUND_S = 10.0       # how often the sky behind a number is looked at
FADE_MS = 400
MAX_WIDTH = 1400      # pixels of a picture; a bigger label scales it up


def _rates() -> tuple:
	try:
		rates = [min(60.0, max(0.5, float(v))) for v in os.environ.get('LEVITY_LAVA_FPS', '12,20').split(',')]
	except ValueError:
		rates = [12.0, 20.0]
	return rates[0], rates[-1]


FPS, FPS_DRIP = _rates()


def enabled() -> bool:
	return os.environ.get('LEVITY_LAVA_ICE', '1').lower() not in ('0', 'false', 'no', 'off')


def place(ink: QRectF, across, align: float = 0.5, room: float = math.inf) -> QRectF:
	"""Where the baked field goes so that its digits stand where the label's do: on the same line and as tall, or a little smaller where the
	heavy lava digits would run out of the label's box. ``ink`` is the label's outline, ``across`` where the baked digits begin and end in the
	field, ``align`` which part of the width stays put (0 the left end, 1 the right), ``room`` the width of that box."""
	left, right = across
	unit = min(ink.height() / TALL, (room if math.isfinite(room) else ink.width() * SPARE) / (right - left))
	x = ink.left() + ink.width() * align - (left + (right - left) * align) * unit
	return QRectF(x, ink.bottom() - BASELINE * unit, FIELD_W * unit, FIELD_H * unit)


class _Value:
	"""One label with a lava or ice number."""

	def __init__(self, item):
		self.item, self.slot = item, str(id(item))
		self.reading: Optional[Reading] = None   # what it should show
		self.made: Optional[dict] = None         # what the bakery made for it
		self.ground: Optional[SimpleNamespace] = None
		self.shown: Optional[QGraphicsPixmapItem] = None
		self.leaving: Optional[QGraphicsPixmapItem] = None
		self.shownFolder, self.asked = None, None
		self.held = False
		self.opacity = 1.0                       # the text's own, given back afterwards
		self.fade: Optional[QVariantAnimation] = None


class _Values(QObject):
	drawn = Signal(object, object)   # job, picture or None; from the worker

	def __init__(self):
		super().__init__()
		self.values: dict = {}       # id(item) -> _Value
		self.bakery = None
		self.lock, self.jobs, self.running = threading.Condition(), {}, 0
		self.landing = 0
		self.worker: Optional[threading.Thread] = None
		self.broken = not thermalgpu.available()
		if self.broken:
			log.warning('lava-ice needs the wgpu package (pip install "wgpu==0.25.0"); temperatures keep their own look')
		elif not (thermalgpu.LAVA_QUICK / 'bakery.py').is_file():
			self.broken = True
			log.warning(f'lava-ice needs {thermalgpu.LAVA_QUICK}, which this install does not have; temperatures keep their own look')
		self.drawn.connect(self._land, Qt.ConnectionType.QueuedConnection)
		self.frames = QTimer(self)
		self.frames.setTimerType(Qt.TimerType.PreciseTimer)
		self.frames.timeout.connect(self._frame)
		self.looks = QTimer(self, interval=int(GROUND_S * 1000))
		self.looks.timeout.connect(self._look)
		QCoreApplication.instance().aboutToQuit.connect(self.close)

	# -- what a label asks for (GUI thread) --

	def changed(self, item) -> None:
		value = self.values.get(id(item))
		reading = None if self.broken else self._reading(item)
		if value is None:
			if reading is None:
				return
			value = self.values[id(item)] = _Value(item)
		if reading is None:
			self._drop(value)
			return
		if reading != value.reading:
			value.reading = reading
			self._bakery().want(value.slot, reading.number, reading.unit, reading.look, sign=reading.sign)
		elif value.made is not None:   # the same number in another place or size
			self._draw(value, fresh=True)
		if not self.looks.isActive():
			self.looks.start()

	def _reading(self, item) -> Optional[Reading]:
		if item._lavaIce is None or (scene := item.scene()) is None or getattr(scene, 'quickBoard', None) is not None or os.environ.get('LEVITY_QUICK_BOARD') == '1' or not enabled():
			return None
		ink, view = item.path().boundingRect(), next(iter(scene.views()), None)
		if ink.isEmpty() or item.mapRectToScene(ink).height() * (view.transform().m22() if view is not None else 1.0) < SMALLEST:
			return None
		return read(item.text, celsiusOf(item.value), item._lavaIce)

	def _bakery(self):
		if self.bakery is None:
			if str(thermalgpu.LAVA_QUICK) not in sys.path:
				sys.path.append(str(thermalgpu.LAVA_QUICK))
			from bakery import Bakery
			cache = os.environ.get('LEVITY_THERMAL_CACHE') or QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
			self.bakery = Bakery(Path(cache) / 'thermal-numbers', self)
			self.bakery.ready.connect(self._ready)
			self.bakery.failed.connect(self._failed)
		return self.bakery

	def _find(self, slot: str) -> Optional[_Value]:
		return next((v for v in self.values.values() if v.slot == slot), None)

	def _ready(self, slot: str, made: dict) -> None:
		value = self._find(slot)
		if value is None or not self._is(value, made):
			return
		value.made = made
		self._draw(value, fresh=True)

	def _failed(self, slot: str, reason: str) -> None:
		log.warning(f'a lava or ice number could not be made: {reason}')
		if (value := self._find(slot)) is not None:
			self._drop(value)

	def _drop(self, value: _Value) -> None:
		"""Back to the label's own look."""
		self.values.pop(id(value.item), None)
		if self.bakery is not None:
			self.bakery.forget(value.slot)
		with self.lock:
			self.jobs[value.slot] = None     # the worker lets go of its textures
			self.lock.notify()
		if value.fade is not None:
			value.fade.stop()
		for picture in (value.shown, value.leaving):
			if picture is not None and isValid(picture):
				itemLifetime.dispose(picture)
		if isValid(value.item) and value.shown is not None:
			value.item._lavaIceUp = False
			value.item.setOpacity(value.opacity)
		if not self.values:
			self.frames.stop()
			self.looks.stop()

	# -- asking for a picture (GUI thread) --

	def _visible(self, value: _Value) -> bool:
		item = value.item
		holder, scene = item.parentItem(), item.scene()
		if scene is None or holder is None or not item.isVisible() or holder.effectiveOpacity() < 0.002:
			return False
		if not scene.sceneRect().intersects(item.sceneBoundingRect()):
			return False
		return not any(view.window().isMinimized() for view in scene.views())

	def _draw(self, value: _Value, fresh: bool = False) -> None:
		"""Have the number drawn. `fresh`: it, its place or what is behind it may be another one."""
		item, made = value.item, value.made
		if made is None or not self._is(value, made) or not isValid(item) or item.parentItem() is None or item.scene() is None:
			return
		if fresh and _moving(item):   # in a change animation the outline is a piece of the number, and the text's opacity is not its own
			if not value.held:
				value.held = True
				QTimer.singleShot(60, self, lambda: self._held(value))
			return
		if fresh or value.ground is None:
			if not self._place(value, made):
				return
		if made['look'] == 'lava':
			self._pace()
		job = SimpleNamespace(slot=value.slot, look=made['look'], folder=made['folder'], hang=made['hang'], props=made['props'], clock=_clock(), at=value.ground)
		with self.lock:
			self.jobs[value.slot] = job
			self.lock.notify()
		if self.worker is None:
			self.worker = threading.Thread(target=self._work, name='lava-ice', daemon=True)
			self.worker.start()

	def _held(self, value: _Value) -> None:
		value.held = False
		if self.values.get(id(value.item)) is value:
			self._draw(value, fresh=True)

	@staticmethod
	def _is(value: _Value, made: dict) -> bool:
		"""Whether `made` is the number the label shows now."""
		return value.reading is not None and (made['look'], made['text']) == (value.reading.look, f'{value.reading.number}{value.reading.sign}')

	def _place(self, value: _Value, made: dict) -> bool:
		"""Where the number stands, in the coordinates of the label, and a picture of the sky behind it."""
		item, scene = value.item, value.item.scene()
		holder = item.parentItem()
		ink = item.path().boundingRect()
		flags = item.align.asQtAlignment
		align = 0.0 if flags & Qt.AlignmentFlag.AlignLeft else 1.0 if flags & Qt.AlignmentFlag.AlignRight else 0.5
		room = item.mapRectFromScene(holder.sceneBoundingRect()).width() or math.inf
		box = item.mapRectToParent(place(ink, made['ink'], align, room))
		where = holder.mapRectToScene(box)
		if where.width() <= 0:
			return False
		from LevityDash.lib.ui.frontends.PySide.lookpicture import _screenRatio
		device = (scene.views()[0].transform().m11() * _screenRatio(scene)) if scene.views() else 1.0
		scale = min(device, MAX_WIDTH / where.width())
		w, h = max(8, round(where.width() * scale)), max(8, round(where.height() * scale))
		image = QImage(w, h, QImage.Format.Format_RGBA8888)
		image.fill(Qt.GlobalColor.black)
		painter = QPainter(image)
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.scale(w / where.width(), h / where.height())
		painter.translate(-where.topLeft())
		before = scene._paintingGround
		if scene.skyLayer is not None and not getattr(scene.skyLayer, 'paintsBackground', False):
			scene._paintingGround = True   # a sky in a widget of its own draws nothing here: the plain ground stands in for it
		try:
			scene.drawBackground(painter, where)   # the sky as the board shows it, clouds and stars too
		finally:
			scene._paintingGround = before
			painter.end()
		pixels = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w * 4].reshape(h, w, 4).copy()
		old = value.ground
		if old is not None and old.pixels.shape == pixels.shape and old.box == box and np.array_equal(old.pixels, pixels):
			return True
		bright = float(pixels[::8, ::8, :3].mean()) / 255
		inner = LANTERN * max(0.0, min(1.0, (0.40 - bright) / 0.32))
		value.ground = SimpleNamespace(pixels=pixels, box=box, inner=inner, version=time.monotonic_ns())
		return True

	def _look(self) -> None:
		"""Every few seconds: labels that went, and the sky behind the ones that stay."""
		for value in list(self.values.values()):
			if not isValid(value.item) or value.item.scene() is None:
				self._drop(value)
				continue
			if value.made is None or not self._visible(value) or not self._is(value, value.made) or _moving(value.item):
				continue   # with a new value the outline is already the next number's
			old = value.ground
			if self._place(value, value.made) and value.ground is not old and value.made['look'] == 'ice':
				self._draw(value)
		self._pace()

	def _lava(self) -> list:
		return [v for v in self.values.values() if v.made is not None and v.made['look'] == 'lava' and isValid(v.item) and self._visible(v)]

	def _pace(self) -> None:
		if not self._lava():
			self.frames.stop()
			return
		drips = self._drips()
		rate = round(1000 / (FPS_DRIP if drips else FPS))
		if not self.frames.isActive() or self.frames.interval() != rate:
			self.frames.start(rate)

	_settings = None

	def _drips(self) -> bool:
		if _Values._settings is None:
			_Values._settings = thermalgpu.defaults((thermalgpu.LAVA_QUICK / 'Lava.qml').read_text(encoding='utf-8'))
		return thermalgpu.lively(_clock(), _Values._settings)

	def _frame(self) -> None:
		with self.lock:
			if self.running or self.landing:   # still at the one before: skip this one
				return
		for value in self._lava():
			self._draw(value)
		self._pace()

	# -- drawing (worker thread) --

	def _work(self) -> None:
		renderer = None
		while True:
			with self.lock:
				while not self.jobs:
					self.lock.wait()
				slot = next(iter(self.jobs))
				job = self.jobs.pop(slot)
				if job is False:
					return
				self.running += 1
				self.landing += job is not None
			picture = None
			try:
				if job is None:
					if renderer is not None:
						renderer.forget(slot)
					continue
				if renderer is None:
					began = time.perf_counter()
					renderer = thermalgpu.Renderer()
					log.info(f'lava and ice on {renderer.description}, {(time.perf_counter() - began) * 1000:.0f} ms to start')
				at = job.at
				picture = renderer.draw(slot, job.look, job.folder, at.pixels, at.version, job.clock, job.hang, job.props, at.inner)
			except Exception:  # noqa: BLE001 - the label keeps its own look
				if not self.broken:
					self.broken = True
					log.exception('lava and ice could not be drawn; temperatures keep their own look')
			finally:
				with self.lock:
					self.running -= 1
				if job is not None:
					try:
						self.drawn.emit(job, picture)
					except RuntimeError:   # the app is going away
						return

	# -- putting it up (GUI thread) --

	def _land(self, job, picture) -> None:
		with self.lock:
			self.landing -= 1
		value = self._find(job.slot)
		if value is None or not isValid(value.item) or value.item.parentItem() is None:
			return
		if picture is None:
			self._drop(value)
			return
		if value.made is None or value.made['folder'] != job.folder:
			return
		if value.shown is None and _moving(value.item):
			QTimer.singleShot(60, self, lambda: self._held(value))
			return
		h, w = picture.shape[:2]
		pixmap = QPixmap.fromImage(QImage(picture.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied))
		if value.shown is None or value.shownFolder != job.folder:
			self._raise(value, job)
		shown, box = value.shown, job.at.box
		shown.setPixmap(pixmap)
		if (box, w) != value.asked:
			value.asked = box, w
			shown.setPos(box.topLeft())
			shown.setScale(box.width() / w)

	def _raise(self, value: _Value, job) -> None:
		"""A new number: it fades in over the one before, or over the label's own."""
		item = value.item
		if value.fade is not None:
			value.fade.stop()
		if value.leaving is not None and isValid(value.leaving):
			itemLifetime.dispose(value.leaving)
		first, value.leaving = value.shown is None, value.shown
		shown = value.shown = QGraphicsPixmapItem(item.parentItem())
		shown.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
		shown.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		shown.setZValue(item.zValue() + 0.05)
		value.shownFolder, value.asked = job.folder, None
		if first:
			value.opacity = item.opacity()
			item._lavaIceUp = True
		fade = value.fade = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=FADE_MS)

		def step(share):
			if isValid(shown):
				shown.setOpacity(share)
			if first and isValid(item):
				item.setOpacity(value.opacity * (1 - share))
			elif value.leaving is not None and isValid(value.leaving):
				value.leaving.setOpacity(1 - share)

		def done():
			step(1.0)
			if value.leaving is not None and isValid(value.leaving):
				itemLifetime.dispose(value.leaving)
			value.leaving = None
			if value.fade is fade:
				value.fade = None
			fade.deleteLater()
		fade.valueChanged.connect(step)
		fade.finished.connect(done)
		step(0.0)
		fade.start()

	def close(self) -> None:
		self.frames.stop()
		self.looks.stop()
		bakery, self.bakery = self.bakery, None
		if bakery is not None:
			bakery.stop()
		with self.lock:
			self.jobs = {'': False}
			self.lock.notify()


def _moving(item) -> bool:
	animator = item._changeAnimator
	return item._pendingChange is not None or (animator is not None and animator.running)


def _clock() -> float:
	return time.monotonic() % (thermalgpu.PERIOD * 11.1)   # whole rounds of the hour, the drips and the hot air


_values: Optional[_Values] = None


def changed(item) -> None:
	"""The label's text, value, size or place changed (`Text.updateTransform`)."""
	global _values
	if _values is None or not isValid(_values):
		if QCoreApplication.instance() is None:
			return
		_values = _Values()
	_values.changed(item)


def stop() -> None:
	"""Every number back to its label's own look (tests)."""
	if _values is not None and isValid(_values):
		for value in list(_values.values.values()):
			_values._drop(value)


# -- waiting (tests and render tools) --

def busy() -> bool:
	"""True while any label still waits for its number. Lava that is up and moving is not waiting."""
	if _values is None or not isValid(_values):
		return False
	return any(v.shown is None or not _values._is(v, v.made) or v.fade is not None or v.shownFolder != (v.made or {}).get('folder') for v in _values.values.values())


def wait(app, timeout: float = 60.0) -> bool:
	end = time.monotonic() + timeout
	while busy():
		if time.monotonic() > end:
			return False
		app.processEvents()
		time.sleep(0.005)
	return True
