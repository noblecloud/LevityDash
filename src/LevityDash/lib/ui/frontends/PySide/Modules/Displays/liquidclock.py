"""`type: liquid-clock`: the time in goopy ferrofluid digits that melt into the next minute.

```yaml
- type: liquid-clock
  geometry: {x: 0, y: 0, width: 100%, height: 100%}
  fluid: black        # black (near mirror) | white (porcelain) | orange (enamel) | a colour or $token (enamel)
  ground: '#e0e4eb'   # the dish the fluid reflects; unset follows the theme's mode. The card draws the dish itself
  format: '%-I:%M'    # digits and `:` only, no seconds
  change: true        # the liquid moves into the next minute; false switches at once
  duration: 2.4       # seconds the change takes
  light: sun          # sun (where the sun is, in coarse steps; a lamp at night) | screen degrees (225 is top left)
```

The pictures are made by `lib/ui/ferrofluid.py` on a low-priority worker thread. The next change is made during the minute
before and played as one blit per tick; if it is not ready in time the digits cross-fade instead. Nothing runs between
minutes.
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import radians, cos, sin
from typing import Optional, Union
from weakref import WeakSet

import numpy as np
from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui import ferrofluid, raised
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.utils.shared import now as localNow

__all__ = ['LiquidClock']

log = LevityPluginLog.getChild('LiquidClock')

#: Seconds after a tick that the next change is made.
BAKE_AFTER = float(os.environ.get('LEVITY_CLOCK_BAKE_AFTER', '3'))
#: Frames a second of a change.
FPS = 30
#: Bytes a baked change may hold; a bigger clock gets fewer frames.
BUDGET = 96 * 1024 * 1024
#: Largest scale, pixels per view unit (the canvas is 408 units wide): above it the picture is stretched.
MAX_SCALE = 4.0
DISH_DAY, DISH_NIGHT = '#e0e4eb', '#14171e'
#: How far the light may turn (where it is on the screen, degrees: 270 straight above).
LIGHT_LEAST, LIGHT_MOST = 215.0, 325.0

_clocks: WeakSet = WeakSet()


def _cancelAll() -> None:
	"""Stop the pictures being made, so quitting does not wait for a bake."""
	for clock in list(_clocks):
		clock._stillJob += 1
		clock._bakeJob += 1


_quitHooked = False


def wait(app, timeout: float = 60.0) -> bool:
	"""Run the event loop until every liquid clock shows its current picture. For the render devtools."""
	end = time.monotonic() + timeout
	while any(clock.pending for clock in _clocks):
		if time.monotonic() > end:
			return False
		app.processEvents()
		time.sleep(0.005)
	return True


def _lowPriority() -> None:
	"""The worker gives way to the rest of the app. Best effort: a system without it just runs at normal priority."""
	try:
		if sys.platform == 'darwin':
			import ctypes
			ctypes.CDLL(None).pthread_set_qos_class_self_np(0x11, 0)  # QOS_CLASS_UTILITY
		elif sys.platform.startswith('linux'):
			os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
	except (OSError, AttributeError) as error:
		log.debug(f'liquid clock: worker stays at normal priority: {error!r}')


def _image(pixels: np.ndarray) -> QImage:
	"""BGRA premultiplied bytes as a QImage of its own."""
	h, w = pixels.shape[:2]
	return QImage(pixels.data, w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


@dataclass(frozen=True)
class Look:
	"""Everything that decides a picture besides the time."""
	scale: float
	style: ferrofluid.Style


@dataclass
class Baked:
	look: Look
	a: str
	b: str
	x0: int
	frames: list


class _Mail(QObject):
	"""Brings a worker's result to the GUI thread (an item is no QObject, so it cannot receive a queued signal)."""
	done = Signal(object, object)

	def __init__(self):
		super().__init__()
		self.done.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

	@Slot(object, object)
	def _deliver(self, show, result):
		show(*result)


class LiquidClock(Panel, tag='liquid-clock'):
	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._format = '%-I:%M'
		self._fluid = 'black'
		self._groundSetting: Optional[str] = None
		self._light: Union[str, float] = 'sun'
		self._change = True
		self._duration = 2.4
		self._image: Optional[QImage] = None
		self._look: Optional[Look] = None
		self._shown: Optional[str] = None
		self._wanted: Optional[tuple] = None  # (look, text) of the still being made
		self._stillJob = 0
		self._bakeJob = 0
		self._baked: Optional[Baked] = None
		self._baking = False
		self._play: Optional[tuple] = None  # (start, kind, payload)
		self._frameAt = -1
		self._paintError = None
		self._renderer = None  # the worker's own
		self._mail = _Mail()
		self._worker = ThreadPoolExecutor(1, thread_name_prefix='liquid-clock', initializer=_lowPriority)
		self._tick = QTimer(singleShot=True)
		self._tick.setTimerType(Qt.TimerType.PreciseTimer)  # a coarse one may fire before the minute turns
		self._tick.timeout.connect(self._ticked)
		self._bakeTimer = QTimer(singleShot=True)
		self._bakeTimer.timeout.connect(self.bakeNext)
		self._restyleTimer = QTimer(singleShot=True, interval=60)
		self._restyleTimer.timeout.connect(self.refresh)
		self._frames = QTimer(interval=1000 // FPS)
		self._frames.setTimerType(Qt.TimerType.PreciseTimer)
		self._frames.timeout.connect(self._frame)
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		_clocks.add(self)
		global _quitHooked
		if not _quitHooked and (app := QApplication.instance()) is not None:
			app.aboutToQuit.connect(_cancelAll)
			_quitHooked = True
		self._waitForMinute()
		self._restyleTimer.start()

	# -- time and look --

	def textAt(self, moment: datetime) -> str:
		return re.sub(r'[^0-9:]', '', moment.strftime(self._format))

	def _waitForMinute(self) -> None:
		self._tick.start(int((60 - time.time() % 60) * 1000) + 40)

	def _canvasSize(self) -> tuple[float, float, float, float]:
		"""Where the canvas lies: (x, y, width, height). The mockup's box (408 x 136 units) is fitted into the item and
		centred; the canvas reaches past it on every side, so the contact shadow is not cut."""
		rect = self.rect()
		k = min(rect.width() / ferrofluid.BOX_W, rect.height() / ferrofluid.BOX_H)
		w, h = ferrofluid.VW * k, ferrofluid.VH * k
		return rect.center().x() - w / 2, rect.center().y() - h / 2, w, h

	def _scale(self) -> float:
		views = self.scene().views() if self.scene() is not None else []
		ratio = views[0].devicePixelRatioF() if views else 1.0
		ratio *= float(os.environ.get('LEVITY_RENDER_SCALE') or 1)
		return round(min(MAX_SCALE, self._canvasSize()[2] / ferrofluid.VW * ratio), 3)

	@staticmethod
	def _colour(value: str) -> tuple[float, float, float]:
		from LevityDash.lib.ui.colors import Color
		if value.startswith('$'):
			colour = QColor(Color.role(value[1:]).QColor)
		else:
			colour = QColor(value)
		if not colour.isValid():
			raise ValueError(f'not a colour: {value!r}')
		return tuple(round(v, 4) for v in colour.getRgbF()[:3])

	def _lighting(self) -> tuple[float, tuple]:
		"""(azimuth on the screen, (shadow dx, dy, length)). `sun` is the lamp the ceramic cards use (`raised.currentLamp`),
		so the digits and the cards cast to the same side; in 10 degree steps and kept above the horizontal, where the
		mirror-black liquid still looks clean."""
		if self._light != 'sun':
			a = radians(self._light)
			return self._light, (round(-cos(a), 3), round(-sin(a), 3), 1.0)
		angle, reach, _ = raised.currentLamp()
		azimuth = 10 * round(min(LIGHT_MOST, max(LIGHT_LEAST, (angle + 180) % 360)) / 10)
		a = radians(azimuth)
		return float(azimuth), (round(-cos(a), 3), round(-sin(a), 3), round(min(1.25, max(.75, reach)) * 4) / 4)

	def _fluidName(self) -> str:
		# `$liquid` is a theme's choice; a theme without one leaves it unresolved: black by day, white at night
		if self._fluid == '$liquid':
			return 'black' if theme.active().mode == 'light' else 'white'
		return self._fluid

	def _style(self) -> ferrofluid.Style:
		name = self._fluidName()
		fluid = name if name in ferrofluid.FLUIDS else self._colour(name)
		ground = self._groundSetting or (DISH_DAY if theme.active().mode == 'light' else DISH_NIGHT)
		azimuth, shadow = self._lighting()
		return ferrofluid.Style(fluid, self._colour(ground), azimuth, shadow)

	def _currentLook(self) -> Optional[Look]:
		if self.rect().width() < 8 or self.rect().height() < 4 or self.scene() is None:
			return None
		return Look(self._scale(), self._style())

	@property
	def pending(self) -> bool:
		"""True while the picture is not the one that should show (a change being played or baked does not count)."""
		return self._restyleTimer.isActive() or self._wanted is not None

	# -- worker --

	def _rendererFor(self, look: Look, width: float) -> ferrofluid.Renderer:
		"""On the worker."""
		r = self._renderer
		if r is None or (r.scale, r.style, r.width) != (look.scale, look.style, width):
			r = self._renderer = ferrofluid.Renderer(look.scale, look.style, width)
		return r

	def _post(self, show, result) -> None:
		try:
			self._mail.done.emit(show, result)
		except RuntimeError:
			pass  # deleted while the picture was made

	def _requestStill(self, look: Look, text: str, fade: bool = False) -> None:
		"""Make the still of `text`; a baked change that no longer fits is dropped."""
		self._stillJob += 1
		self._cancelBake()
		job, self._wanted = self._stillJob, (look, text)

		def work():
			image = None
			try:
				renderer = self._rendererFor(look, ferrofluid.canvasWidth(text))
				picture = renderer.still(text, lambda: job != self._stillJob)
				if picture is not None:
					image = _image(ferrofluid.toBytes(picture))
			except Exception as error:  # noqa: BLE001 - the last picture stays up
				log.exception(f'liquid clock: could not draw {text!r}: {error!r}')
			self._post(self._gotStill, (job, look, text, image, fade))

		self._worker.submit(work)

	def _gotStill(self, job, look, text, image, fade) -> None:
		if job != self._stillJob:
			return
		self._wanted = None
		if image is None:
			return
		old = self._image
		self._look, self._shown = look, text
		if fade and old is not None and old.size() == image.size():
			self._start('fade', (old, image))
		else:
			self._stop()
			self._image = image
			self.update()
			self._bakeSoon()

	def _cancelBake(self) -> None:
		self._bakeJob += 1
		self._baked, self._baking = None, False
		self._bakeTimer.stop()

	def _bakeSoon(self) -> None:
		if self._change and self._baked is None and not self._baking:
			self._bakeTimer.start(int(BAKE_AFTER * 1000))

	def bakeNext(self) -> None:
		"""Make the change into the next minute's time, ahead of it."""
		if not self._change or self._shown is None or self._play is not None or self._wanted is not None or not self.isVisible():
			return
		look = self._currentLook()
		if look is None:
			return
		now = localNow()
		a, b = self._shown, self.textAt(now + timedelta(seconds=60.5 - now.second - now.microsecond / 1e6))
		if a == b or not a or not b:
			return
		self._bakeJob += 1
		job, self._baking = self._bakeJob, True
		# a light that has stepped on since the picture was made: redraw the current time first, so only what moves changes
		restyle = look != self._look
		frames = max(2, round(self._duration * FPS))

		def work():
			baked, still = None, None
			cancelled = lambda: job != self._bakeJob
			try:
				renderer = self._rendererFor(look, ferrofluid.canvasWidth(a, b))
				if restyle:
					picture = renderer.still(a, cancelled)
					if picture is not None:
						still = _image(ferrofluid.toBytes(picture))
				x0, x1 = renderer.strip(a, b)
				n = max(2, min(frames, BUDGET // max(1, (x1 - x0) * renderer.pixels[1] * 4)))
				made = renderer.change(a, b, n, cancelled)
				if made is not None:
					baked = Baked(look, a, b, made[0], [_image(f) for f in made[1]])
			except Exception as error:  # noqa: BLE001 - the minute cross-fades instead
				log.exception(f'liquid clock: could not bake {a!r} to {b!r}: {error!r}')
			self._post(self._gotBake, (job, look, still, baked))

		self._worker.submit(work)

	def _gotBake(self, job, look, still, baked) -> None:
		if job != self._bakeJob:
			return
		self._baking = False
		if still is not None and self._play is None:
			self._image, self._look = still, look
			self.update()
		self._baked = baked

	# -- changing --

	def refresh(self) -> None:
		"""Show the time now, whatever changed (size, settings, theme, light)."""
		look = self._currentLook()
		if look is None:
			return
		text = self.textAt(localNow())
		if self._wanted == (look, text) or (self._image is not None and (self._look, self._shown) == (look, text)):
			return
		self._requestStill(look, text)

	def _ticked(self) -> None:
		self._waitForMinute()
		look = self._currentLook()
		if look is None or self._image is None:
			self.refresh()
			return
		text = self.textAt(localNow())
		if text == self._shown:
			if look != self._look:
				self._requestStill(look, text)
			else:
				self._bakeSoon()
			return
		baked = self._baked
		# the light may have stepped since the bake: the baked look is taken as it is
		if baked is not None and (baked.a, baked.b) == (self._shown, text) and baked.look.scale == look.scale and baked.look == self._look \
				and (baked.look.style.fluid, baked.look.style.ground) == (look.style.fluid, look.style.ground):
			self._baked = None
			self._shown = text
			self._start('frames', baked)
		else:
			self._requestStill(look, text, fade=self._change)

	def _start(self, kind: str, payload) -> None:
		self._play = (time.monotonic(), kind, payload)
		self._frameAt = -1
		if kind == 'fade':
			self._image = QImage(payload[0])
		self._frames.start()
		self._frame()

	def _stop(self) -> None:
		self._frames.stop()
		self._play = None

	def _frame(self) -> None:
		if self._play is None:
			return
		start, kind, payload = self._play
		t = min(1.0, (time.monotonic() - start) / max(.05, self._duration))
		if kind == 'frames':
			n = len(payload.frames)
			index = min(n - 1, int(t * n))
			if index != self._frameAt:
				self._frameAt = index
				frame = payload.frames[index]
				painter = QPainter(self._image)
				painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
				painter.drawImage(payload.x0, 0, frame)
				painter.end()
				self._updateColumns(payload.x0, frame.width())
		else:
			old, new = payload
			self._image.fill(Qt.GlobalColor.transparent)
			painter = QPainter(self._image)
			painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
			painter.setOpacity(1 - t)
			painter.drawImage(0, 0, old)
			painter.setOpacity(t)
			painter.drawImage(0, 0, new)
			painter.end()
			self.update()
		if t >= 1:
			if kind == 'fade':
				self._image = payload[1]
			self._stop()
			self._bakeSoon()

	def _updateColumns(self, x0: int, width: int) -> None:
		x, y, w, h = self._canvasSize()
		k = w / max(1, self._image.width())
		self.update(QRectF(x + x0 * k - 1, y - 1, width * k + 2, h + 2))

	# -- painting and lifetime --

	def paint(self, painter: QPainter, option, widget=None):
		try:
			# first paint, or painted at a new size (a render at a larger scale): make the picture for it
			if self._play is None and self._wanted is None and not self._restyleTimer.isActive() \
					and (self._image is None or self._scale() != self._look.scale):
				self._restyleTimer.start()
			if self._image is None:
				return
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
			x, y, w, h = self._canvasSize()
			painter.drawImage(QRectF(x, y, w, h), self._image)
			painter.restore()
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if self._paintError != repr(error):
				self._paintError = repr(error)
				log.exception(f'liquid clock failed to paint: {error!r}')

	def setRect(self, *args, **kwargs):
		super().setRect(*args, **kwargs)
		if '_restyleTimer' in self.__dict__:
			self._restyleTimer.start()

	def itemChange(self, change, value):
		if change == QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged and value and '_restyleTimer' in self.__dict__:
			self._restyleTimer.start()
		return super().itemChange(change, value)

	def boundingRect(self) -> QRectF:
		rect = super().boundingRect()
		if '_restyleTimer' not in self.__dict__ or self.rect().isEmpty():
			return rect
		return rect.united(QRectF(*self._canvasSize()))

	@property
	def isEmpty(self) -> bool:
		return False

	def delete(self):
		_clocks.discard(self)
		for timer in (self._tick, self._bakeTimer, self._restyleTimer, self._frames):
			timer.stop()
		self._stillJob += 1
		self._bakeJob += 1
		self._wanted, self._baked, self._play = None, None, None
		self._mail.done.disconnect()
		self._worker.shutdown(wait=False, cancel_futures=True)
		return super().delete()

	# -- settings --

	def _restyle(self):
		if '_restyleTimer' in self.__dict__:
			self._cancelBake()
			self._stop()
			self._restyleTimer.start()

	@StateProperty(key='format', default='%-I:%M', allowNone=False, after=_restyle)
	def format(self) -> str:
		"""A `strftime` format of digits and `:` (other characters are left out). No seconds."""
		return self._format

	@format.setter
	def format(self, value: str):
		value = str(value)
		if re.search(r'%-?[SfT]|%[cX]', value):
			raise ValueError(f'a liquid clock changes by the minute; {value!r} has seconds')
		self._format = value

	@StateProperty(key='fluid', default='black', allowNone=False, after=_restyle)
	def fluid(self) -> str:
		"""`black`, `white`, `orange`, or a colour or `$token` for an enamel of that colour."""
		return self._fluid

	@fluid.setter
	def fluid(self, value: str):
		value = str(value)
		if value not in ferrofluid.FLUIDS and value != '$liquid':
			self._colour(value)
		self._fluid = value

	@StateProperty(key='ground', default=None, after=_restyle)
	def ground(self) -> Optional[str]:
		"""The colour of the dish the liquid reflects; the theme's mode picks the mockup's day or night dish when unset."""
		return self._groundSetting

	@ground.setter
	def ground(self, value: Optional[str]):
		if value is not None:
			value = str(value)
			self._colour(value)
		self._groundSetting = value

	@StateProperty(key='light', default='sun', allowNone=False, after=_restyle)
	def light(self) -> Union[str, float]:
		"""`sun`, or where the light is on the screen in degrees (225 is top left, 270 straight above)."""
		return self._light

	@light.setter
	def light(self, value: Union[str, float]):
		self._light = 'sun' if value == 'sun' else float(value) % 360

	@StateProperty(key='change', default=True, allowNone=False, after=_restyle)
	def change(self) -> bool:
		"""Whether the liquid moves into the next time; off, the time just switches."""
		return self._change

	@change.setter
	def change(self, value: bool):
		self._change = bool(value)

	@StateProperty(key='duration', default=2.4, allowNone=False, after=_restyle)
	def duration(self) -> float:
		return self._duration

	@duration.setter
	def duration(self, value: float):
		self._duration = min(8.0, max(.5, float(value)))
