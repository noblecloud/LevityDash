"""`type: slab-wall`: thick glass slabs lit by what is drawn on them, and `type: slab`, one slab of it.

```yaml
- type: slab-wall
  geometry: {x: 0, y: 0, width: 100%, height: 100%}
  view: flat          # flat (faces square to the screen, sides showing left and below) | angled (a camera to one side)
  depth: 56           # how thick the slabs are, in 900ths of the dashboard's height
  lean: [0.30, 0.27]  # flat view: how much of the left and of the lower side shows
  turn: 10            # angled view: degrees to the side
  quality: 1          # the glass's own resolution, 0.25 to 1; text is always sharp
  ground: auto        # the room behind: auto (follows the sun) | night | dusk | day
  items:
    - type: slab
      radius: 34      # corner radius, same unit as depth
      geometry: {x: 3%, y: 3%, width: 19%, height: 51%}
      items: [...]    # anything; instruments give light, everything else is painted over the glass
```

The glass, its shadows and all its light are one picture (`lib/ui/slabs`), made on a worker thread only when a lit mark,
a slab or the ground changed. Between those a repaint is one blit. The theme's `mode` chooses dark or pale glass.
"""
from __future__ import annotations

import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from math import ceil, floor
from typing import Optional
from weakref import WeakSet

import numpy as np
from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui import slabs
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import DESIGN_HEIGHT, Instrument, oneOf
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openValue
from LevityDash.lib.ui.slabs.ground import decodeRooms, paintGround

__all__ = ['SlabPanel', 'SlabWall']

log = LevityPluginLog.getChild('SlabWall')

SUN_KEY = 'astronomy.sun.elevation'
#: Wait this long after a change before drawing, so a batch of readings is one picture.
SETTLE_MS = 150


class SlabPanel(Panel, tag='slab'):
	"""One slab of a `slab-wall`: a plain container whose rectangle the wall turns into glass."""

	def __init__(self, *args, **kwargs):
		self._radius = 34.0
		self._smoke = 1.0
		super().__init__(*args, **kwargs)

	def _reglaze(self):
		parent = self.parentItem()
		while parent is not None and not getattr(parent, 'isSlabWall', False):
			parent = parent.parentItem()
		if parent is not None:
			parent.lightChanged()

	def setRect(self, *args, **kwargs):
		super().setRect(*args, **kwargs)
		self._reglaze()

	def itemChange(self, change, value):
		if change == QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged:
			self._reglaze()
		return super().itemChange(change, value)

	@StateProperty(key='radius', default=34.0, allowNone=False, after=_reglaze)
	def radius(self) -> float:
		"""Corner radius in 900ths of the dashboard's height; more than half the short side makes a pill or a circle."""
		return self._radius

	@radius.setter
	def radius(self, value: float):
		self._radius = max(0.0, float(value))

	@StateProperty(key='smoke', default=1.0, allowNone=False, after=_reglaze)
	def smoke(self) -> float:
		"""How much body the glass has, 1 as designed; 0 is almost clear."""
		return self._smoke

	@smoke.setter
	def smoke(self, value: float):
		self._smoke = min(4.0, max(0.0, float(value)))


class _Glass(QGraphicsItem):
	"""The finished picture, behind everything on the wall and never turned with it."""

	def __init__(self, wall: 'SlabWall'):
		super().__init__(wall)
		self.wall = wall
		self.picture: Optional[QPixmap] = None
		self.setZValue(-1000)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

	def boundingRect(self) -> QRectF:
		return QRectF(0, 0, self.wall.rect().width(), self.wall.rect().height())

	def paint(self, painter: QPainter, option, widget=None):
		if self.picture is None:
			return
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
		painter.drawPixmap(self.boundingRect(), self.picture, QRectF(self.picture.rect()))


class _Mail(QObject):
	"""Brings a finished picture to the GUI thread. The receiver is this object's own slot: an item is no QObject, and a
	signal connected to its method would run it on the worker."""
	done = Signal(object, object, object)

	def __init__(self, show):
		super().__init__()
		self._show = show
		self.done.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

	@Slot(object, object, object)
	def _deliver(self, picture, key, seconds):
		self._show(picture, key, seconds)


#: The walls there are, for `wait`.
_walls: WeakSet = WeakSet()


def wait(app, timeout: float = 30.0) -> bool:
	"""Run the event loop until every wall shows its newest picture. For the render devtools."""
	end = time.monotonic() + timeout
	while any(wall.pending for wall in _walls):
		if time.monotonic() > end:
			return False
		app.processEvents()
		time.sleep(0.005)
	return True


class SlabWall(Panel, tag='slab-wall'):
	"""The wall. The settings are listed in the module docstring."""
	isSlabWall = True

	def __init__(self, *args, **kwargs):
		self._view = 'flat'
		self._depth = 56.0
		self._lean = (0.30, 0.27)
		self._turn = 10.0
		self._quality = 1.0
		self._ground = 'auto'
		self._sun: Optional[float] = None
		self._sunFeed = None
		self._glass = None
		self._mail = _Mail(self._show)
		self._worker = ThreadPoolExecutor(1, thread_name_prefix='slab-wall')
		self._busy = False
		self._again = False
		self._shownKey = None
		#: Each slab's lit marks as last painted; a slab that is missing is painted for the next picture.
		self._lights: dict[SlabPanel, tuple[QImage, int, int]] = {}
		self._lightScale = 0.0
		self._masks: dict[tuple, QImage] = {}
		#: Instruments whose ink waits for the next picture, so a minute costs one repaint and not two.
		self._inkDue: WeakSet = WeakSet()
		self._nextTurn = QTimer(singleShot=True, interval=0)
		self._nextTurn.timeout.connect(self._nextLight)
		self._groundKey = None
		self._groundImage = None
		self._settle = QTimer(singleShot=True, interval=SETTLE_MS)
		self._settle.timeout.connect(self._draw)
		super().__init__(*args, **kwargs)
		self._glass = _Glass(self)
		_walls.add(self)
		try:
			self._sunFeed = openValue(SUN_KEY, self._sunMoved)
		except Exception as error:  # noqa: BLE001 - no Astronomy plugin: the ground stays with the theme
			log.warning(f'slab wall: {SUN_KEY} {error!r}')
		self._place()

	# -- geometry --

	@property
	def unit(self) -> float:
		return self.rect().height() / DESIGN_HEIGHT

	def setRect(self, *args, **kwargs):
		super().setRect(*args, **kwargs)
		if self.__dict__.get('_glass') is not None:
			self._place()

	def _camera(self) -> Optional[slabs.Camera]:
		if self._view != 'angled' or self.unit <= 0:
			return None
		return slabs.Camera.frame(self.rect().width() / self.unit, DESIGN_HEIGHT, yaw=self._turn, pitch=self._turn / 2)

	def _place(self):
		"""Turn what stands on the wall with the camera. The glass picture is already turned, so it takes the inverse."""
		if self._glass is None or self.rect().height() < 2:
			return
		camera, unit = self._camera(), self.unit
		turn = QTransform()
		if camera is not None:
			m = np.diag([unit, unit, 1.0]) @ camera.matrix() @ np.diag([1 / unit, 1 / unit, 1.0])
			m = (m / m[2, 2]).T
			turn = QTransform(*(float(v) for v in m.ravel()))
		self.setTransform(turn)
		back, ok = turn.inverted()
		self._glass.prepareGeometryChange()
		self._glass.setTransform(back if ok else QTransform())
		self.lightChanged()

	# -- when to draw --

	def lightChanged(self, item=None):
		"""Something lit, or a slab, moved: draw the glass again once things settle. Cheap to call often.
		`item` is the instrument that changed; without one every slab's light is painted again."""
		slab = item
		while slab is not None and not isinstance(slab, SlabPanel):
			slab = slab.parentItem()
		if slab is None:
			self._lights.clear()
		else:
			self._lights.pop(slab, None)
		if self.__dict__.get('_glass') is not None and not self._settle.isActive():
			self._settle.start()

	def inkChanged(self, item: Instrument):
		"""An instrument's unlit marks are out of date. They are painted when the glass for the same change is ready."""
		self._inkDue.add(item)

	def _paintInk(self):
		due, self._inkDue = list(self._inkDue), WeakSet()
		for item in due:
			item.update()

	@property
	def pending(self) -> bool:
		"""True while a newer picture is on its way."""
		return self._busy or self._again or self._settle.isActive()

	def _sunMoved(self, value: float):
		step = round(value * 2) / 2
		if step != self._sun:
			self._sun = step
			self.lightChanged()

	def _slabItems(self) -> list[SlabPanel]:
		"""The slabs showing now, those inside a `switch` or another container included."""
		def under(item):
			for child in item.childItems():
				if not child.isVisible():
					continue
				if isinstance(child, SlabPanel):
					yield child
				elif isinstance(child, Panel) and not isinstance(child, Instrument):
					yield from under(child)
		return list(under(self))

	def _instruments(self, item) -> list[Instrument]:
		out = []
		for child in sorted(item.childItems(), key=lambda c: c.zValue()):
			if not child.isVisible():
				continue
			if isinstance(child, Instrument):
				out.append(child)
			else:
				out += self._instruments(child)
		return out

	def _light(self, item: SlabPanel, scale: float) -> tuple[QImage, int, int]:
		"""One slab's lit marks, clipped to its face, and where in the wall's picture they go."""
		box = item.mapRectToItem(self, item.rect())
		x, y = floor(box.left() * scale), floor(box.top() * scale)
		image = QImage(max(1, ceil(box.right() * scale) - x), max(1, ceil(box.bottom() * scale) - y), QImage.Format.Format_RGBA8888_Premultiplied)
		image.fill(Qt.GlobalColor.transparent)
		painter = QPainter(image)
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			painter.translate(-x, -y)
			painter.scale(scale, scale)
			for instrument in self._instruments(item):
				painter.save()
				painter.setTransform(instrument.itemTransform(self)[0], True)
				instrument.drawLight(painter)
				painter.restore()
			# cut to the face afterwards: a round clip makes every stroke several times dearer
			painter.resetTransform()
			painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
			radius = min(item.radius * self.unit, box.width() / 2, box.height() / 2)
			painter.drawImage(0, 0, self._mask(image.width(), image.height(), box.translated(-x / scale, -y / scale), radius, scale))
		finally:
			painter.end()
		return image, x, y

	def _mask(self, width: int, height: int, box: QRectF, radius: float, scale: float) -> QImage:
		"""The slab's face as a stencil. Kept: a slab rarely changes its shape."""
		key = width, height, box.getRect(), radius, scale
		if key not in self._masks:
			if len(self._masks) > 64:
				self._masks.clear()
			mask = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
			mask.fill(Qt.GlobalColor.transparent)
			painter = QPainter(mask)
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			painter.scale(scale, scale)
			face = QPainterPath()
			face.addRoundedRect(box, radius, radius)
			painter.fillPath(face, Qt.GlobalColor.white)
			painter.end()
			self._masks[key] = mask
		return self._masks[key]

	def _draw(self):
		"""Start a picture. The marks are painted here on the GUI thread, one slab per turn of the event loop so that a
		minute that moves them all is never one long stall; the rest happens on the worker."""
		if self._busy:
			self._again = True
			return
		width, height = self.rect().width(), self.rect().height()
		if width < 8 or height < 8 or not self._slabItems() or self.scene() is None:
			self._paintInk()
			return
		views = self.scene().views()
		scale = (views[0].devicePixelRatioF() if views else 1.0) * self._quality * self.pictureScale
		if scale != self._lightScale:
			self._lights.clear()
			self._lightScale = scale
		self._busy = True
		self._nextLight()

	def _nextLight(self):
		items = self._slabItems()
		stale = next((i for i in items if i not in self._lights), None)
		if stale is not None:
			self._lights[stale] = self._light(stale, self._lightScale)
			self._nextTurn.start()
			return
		for gone in [i for i in self._lights if i not in items]:
			del self._lights[gone]
		self._submit(items)

	@staticmethod
	def _rooms():
		"""The active theme's `slabs:`, as (rooms, glass colour). A bad one is named in the log and the design's own is used."""
		try:
			return decodeRooms(theme.active().section('slabs'))
		except (TypeError, ValueError) as error:
			log.error(f'slab wall: theme {theme.active().name!r}: {error}')
			return {}, None

	def _submit(self, items):
		scale = self._lightScale
		w, h = max(8, round(self.rect().width() * scale)), max(8, round(self.rect().height() * scale))
		lights = [self._lights[i] for i in items]
		glass = []
		for item in items:
			box = item.mapRectToItem(self, item.rect())
			radius = min(item.radius * self.unit, box.width() / 2, box.height() / 2)
			glass.append(slabs.Slab(*(v * scale for v in (box.x(), box.y(), box.width(), box.height(), radius)), item.smoke))
		day = theme.active().mode == 'light'
		sun = {'night': -30.0, 'dusk': 0.0, 'day': 30.0}.get(self._ground, self._sun)
		rooms, body = self._rooms()
		look = slabs.Look(glass=body, unit=self.unit * scale, day=float(day), depth=self._depth, lean=(self._lean[0], -self._lean[1]), camera=self._camera())
		shown = self._shownKey
		groundKey = (w, h, day, sun, tuple(sorted(rooms.items())))

		def work():
			started = time.perf_counter()
			picture = key = None
			try:
				lit = np.zeros((h, w, 4), np.uint8)
				sheet = QImage(lit.data, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied)
				painter = QPainter(sheet)
				for image, x, y in lights:
					painter.drawImage(x, y, image)
				painter.end()
				key = hashlib.blake2b(lit, digest_size=16, key=hashlib.sha256(repr((glass, look, groundKey)).encode()).digest()).digest()
				if key != shown:
					if groundKey != self._groundKey:
						self._groundImage, self._groundKey = paintGround(w, h, sun, day, rooms), groundKey
					picture = slabs.render(self._groundImage, lit, glass, look)
			except Exception as error:  # noqa: BLE001 - the last picture stays up
				log.exception(f'slab wall: could not draw the glass: {error!r}')
			self._post(picture, key, time.perf_counter() - started)

		self._worker.submit(work)

	def _post(self, *result):
		"""From the worker: hand a picture to the GUI thread."""
		try:
			self._mail.done.emit(*result)
		except RuntimeError:
			pass  # the wall was deleted while this was drawn

	#: Extra scale for a render taken larger than the screen (the render devtools set it from their `--scale`).
	pictureScale = float(os.environ.get('LEVITY_RENDER_SCALE') or 1)

	def _show(self, picture, key, seconds):
		self._busy = False
		self._paintInk()
		if picture is not None:
			h, w = picture.shape[:2]
			image = QImage(picture.data, w, h, w * 4, QImage.Format.Format_RGBA8888).convertToFormat(QImage.Format.Format_RGB32)
			self._glass.picture = QPixmap.fromImage(image)
			self._shownKey = key
			self._glass.update()
			log.debug(f'slab wall: {w}x{h} on the {slabs.backend()} in {seconds * 1000:.0f} ms')
		if self._again:
			self._again = False
			self._settle.start()

	def delete(self):
		_walls.discard(self)
		self._settle.stop()
		self._nextTurn.stop()
		if self._sunFeed is not None:
			self._sunFeed.close()
		self._mail.done.disconnect()
		self._worker.shutdown(wait=False, cancel_futures=True)
		super().delete()

	# -- settings --

	@StateProperty(key='view', default='flat', allowNone=False, after=_place)
	def view(self) -> str:
		"""`flat`: faces square to the screen, sides showing at the left and below. `angled`: seen from one side."""
		return self._view

	@view.setter
	def view(self, value: str):
		self._view = oneOf('view', value, ('flat', 'angled'))

	@StateProperty(key='depth', default=56.0, allowNone=False, after=lightChanged)
	def depth(self) -> float:
		return self._depth

	@depth.setter
	def depth(self, value: float):
		self._depth = min(200.0, max(0.0, float(value)))

	@StateProperty(key='lean', default=(0.30, 0.27), allowNone=False, after=lightChanged)
	def lean(self) -> tuple:
		return self._lean

	@lean.setter
	def lean(self, value):
		x, y = value
		self._lean = (float(x), float(y))

	@lean.encode
	def lean(value) -> list:
		return [float(v) for v in value]

	@StateProperty(key='turn', default=10.0, allowNone=False, after=_place)
	def turn(self) -> float:
		return self._turn

	@turn.setter
	def turn(self, value: float):
		self._turn = min(35.0, max(-35.0, float(value)))

	@StateProperty(key='quality', default=1.0, allowNone=False, after=lightChanged)
	def quality(self) -> float:
		return self._quality

	@quality.setter
	def quality(self, value: float):
		self._quality = min(1.0, max(0.25, float(value)))

	@StateProperty(key='ground', default='auto', allowNone=False, after=lightChanged)
	def ground(self) -> str:
		return self._ground

	@ground.setter
	def ground(self, value: str):
		self._ground = oneOf('ground', value, ('auto', 'night', 'dusk', 'day'))
