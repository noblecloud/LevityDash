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
from typing import Optional

import numpy as np
from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui import slabs
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import DESIGN_HEIGHT, Instrument
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openValue
from LevityDash.lib.ui.slabs.ground import paintGround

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
		if getattr(parent, 'isSlabWall', False):
			parent.lightChanged()

	def setRect(self, *args, **kwargs):
		super().setRect(*args, **kwargs)
		self._reglaze()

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
	done = Signal(object, object, object)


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
		self._mail = _Mail()
		self._mail.done.connect(self._show)
		self._worker = ThreadPoolExecutor(1, thread_name_prefix='slab-wall')
		self._busy = False
		self._again = False
		self._shownKey = None
		self._groundKey = None
		self._groundImage = None
		self._settle = QTimer(singleShot=True, interval=SETTLE_MS)
		self._settle.timeout.connect(self._draw)
		super().__init__(*args, **kwargs)
		self._glass = _Glass(self)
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

	def lightChanged(self):
		"""Something lit, or a slab, moved: draw the glass again once things settle. Cheap to call often."""
		if self.__dict__.get('_glass') is not None and not self._settle.isActive():
			self._settle.start()

	def _sunMoved(self, value: float):
		step = round(value * 2) / 2
		if step != self._sun:
			self._sun = step
			self.lightChanged()

	def _slabItems(self) -> list[SlabPanel]:
		return [i for i in self.childItems() if isinstance(i, SlabPanel) and i.isVisible()]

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

	def _lightPicture(self, width: int, height: int, scale: float, items) -> QImage:
		"""Every lit mark, each clipped to its slab, on a clear ground."""
		image = QImage(width, height, QImage.Format.Format_RGBA8888_Premultiplied)
		image.fill(Qt.GlobalColor.transparent)
		painter = QPainter(image)
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			painter.scale(scale, scale)
			for item in items:
				painter.save()
				face = QPainterPath()
				radius = min(item.radius * self.unit, item.rect().width() / 2, item.rect().height() / 2)
				face.addRoundedRect(item.mapRectToParent(item.rect()), radius, radius)
				painter.setClipPath(face)
				for instrument in self._instruments(item):
					painter.save()
					painter.setTransform(instrument.itemTransform(self)[0], True)
					instrument.drawLight(painter)
					painter.restore()
				painter.restore()
		finally:
			painter.end()
		return image

	def _draw(self):
		if self._busy:
			self._again = True
			return
		width, height = self.rect().width(), self.rect().height()
		items = self._slabItems()
		if width < 8 or height < 8 or not items or self.scene() is None:
			return
		views = self.scene().views()
		scale = (views[0].devicePixelRatioF() if views else 1.0) * self._quality * self.pictureScale
		w, h = max(8, round(width * scale)), max(8, round(height * scale))
		light = self._lightPicture(w, h, scale, items)
		lit = np.frombuffer(light.constBits(), np.uint8).reshape(h, light.bytesPerLine())[:, :w * 4].reshape(h, w, 4).copy()
		glass = []
		for item in items:
			box = item.mapRectToParent(item.rect())
			radius = min(item.radius * self.unit, box.width() / 2, box.height() / 2)
			glass.append(slabs.Slab(*(v * scale for v in (box.x(), box.y(), box.width(), box.height(), radius)), item.smoke))
		day = theme.active().mode == 'light'
		sun = {'night': -30.0, 'dusk': 0.0, 'day': 30.0}.get(self._ground, self._sun)
		look = slabs.Look(unit=self.unit * scale, day=float(day), depth=self._depth, lean=(self._lean[0], -self._lean[1]), camera=self._camera())
		self._busy = True
		shown = self._shownKey
		groundKey = (w, h, day, sun)

		def work():
			started = time.perf_counter()
			key = hashlib.blake2b(lit, digest_size=16, key=hashlib.sha256(repr((glass, look, sun)).encode()).digest()).digest()
			if key == shown:
				self._post(None, key, 0.0)
				return
			try:
				if groundKey != self._groundKey:
					self._groundImage, self._groundKey = paintGround(w, h, sun, day), groundKey
				picture = slabs.render(self._groundImage, lit, glass, look)
			except Exception as error:  # noqa: BLE001 - the last picture stays up
				log.exception(f'slab wall: could not draw the glass: {error!r}')
				picture = None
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
		if picture is not None:
			h, w = picture.shape[:2]
			image = QImage(picture.data, w, h, w * 4, QImage.Format.Format_RGBA8888).convertToFormat(QImage.Format.Format_RGB32)
			self._glass.picture = QPixmap.fromImage(image)
			self._shownKey = key
			self._glass.update()
			log.debug(f'slab wall: {w}x{h} on the {slabs.backend()} in {seconds * 1000:.0f} ms')
		if self._again:
			self._again = False
			self.lightChanged()

	def delete(self):
		self._settle.stop()
		if self._sunFeed is not None:
			self._sunFeed.close()
		self._worker.shutdown(wait=False, cancel_futures=True)
		super().delete()

	# -- settings --

	@StateProperty(key='view', default='flat', allowNone=False, after=_place)
	def view(self) -> str:
		"""`flat`: faces square to the screen, sides showing at the left and below. `angled`: seen from one side."""
		return self._view

	@view.setter
	def view(self, value: str):
		self._view = value

	@view.decode
	def view(self, value) -> str:
		if value not in ('flat', 'angled'):
			raise ValueError(f'view is flat or angled, not {value!r}')
		return value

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
		self._ground = value

	@ground.decode
	def ground(self, value) -> str:
		if value not in ('auto', 'night', 'dusk', 'day'):
			raise ValueError(f'ground is auto, night, dusk or day, not {value!r}')
		return value
