import logging
import mimetypes
import os
import platform
import webbrowser
from collections import namedtuple
from datetime import datetime, timedelta
from email.generator import Generator
from email.message import EmailMessage
from functools import cached_property, partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Dict, List, Mapping, Set, TYPE_CHECKING, Union
from zipfile import ZipFile

import PySide6
import sys
from PySide6 import QtGui
from PySide6.QtCore import (
	QByteArray, QEvent, QMimeData, QObject, QPointF, QRect, QRectF, QSize, Qt, QThread, QTimer, QUrl, Signal, Slot
)
from PySide6.QtGui import (
	QColor, QCursor, QDesktopServices, QDrag, QFont, QIcon, QImage, QPainter, QPainterPath, QPixmapCache, QScreen, QShowEvent,
	QSurfaceFormat, QTransform, QPixmap, QAction, QActionGroup
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

import shiboken6
from PySide6.QtWidgets import (
	QApplication, QGraphicsItem, QGraphicsRectItem, QGraphicsScene, QGridLayout, QWidget,
	QGraphicsView, QLabel, QMainWindow, QMenu, QMenuBar, QSplashScreen
)
from time import perf_counter, process_time, time

from LevityDash import LevityDashboard
from LevityDash.lib.config import userConfig
from LevityDash.lib.ui.locked import isLocked, setLocked
from LevityDash.lib.plugins import AnySource, Container
from LevityDash.lib.plugins.categories import CategoryAtom, CategoryItem
from LevityDash.lib.plugins.dispatcher import backend_mode, MultiSourceContainer
from LevityDash.lib.plugins.observation import TimeAwareValue
from LevityDash.lib.wire.messages import plugin_key_count
from LevityDash.lib.ui.colors import backdrop, theme
from LevityDash.lib.ui.fonts import monospaceFont, system_default_font
from LevityDash.lib.ui.frontends.PySide import qtLogger as guiLog
from LevityDash.lib.ui.frontends.PySide.Modules import SizeGroup
from LevityDash.lib.ui.frontends.PySide.Modules.ThemeMenu import ThemeMenu
from LevityDash.lib.ui.frontends.PySide.Modules.DensityMenu import DensityMenu
from LevityDash.lib.ui.frontends.PySide.utils import (
	applyThemeToPalette, colorPalette, RendererScene, ViewScale
)
from LevityDash.lib.ui.Geometry import (
	AbsoluteFloat, DimensionType, findScreen, getDPI, LocationFlag, parseSize,
	RelativeFloat, Size, size_px
)
from LevityDash.lib.utils import (
	BusyContext, clearCacheAttr, connectSignal, joinCase, threadPool, Worker, Pool
)
from unitcorn import Length, Time

ACTIVITY_EVENTS = {QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseMove, QEvent.GraphicsSceneMouseMove, QEvent.GraphicsSceneMouseRelease, QEvent.GraphicsSceneMousePress, QEvent.InputMethod,
                   QEvent.InputMethodQuery}

guiLog.info('Loading Qt GUI')

__pdoc__ = {
	'ViewScale': False
}


#: A window this close to filling the screen starts fullscreen on its own, so a
#: near-maximised window doesn't sit under a title bar for no reason.
FULLSCREEN_SIMILARITY_THRESHOLD = 0.95


def _launchScreen(launch) -> QScreen | None:
	"""The screen a workspace window (or `--screen-name`) names, or None when nothing names one.

	A saved name that is not attached opens on the fallback — `primary` unless the file names another — and the
	file keeps the saved name, so replugging the monitor restores the layout instead of the layout drifting to
	whatever was attached at the time.
	"""
	from . import workspace

	if launch is None or launch.screen is None:
		return None
	screens = QApplication.screens()
	names = [screen.name() for screen in screens]
	chosen = workspace.chooseScreen(launch.screen, names)
	if launch.screen.name not in names:
		guiLog.info(f'screen {launch.screen.name!r} is not attached; opening on {chosen!r}')
	if chosen == 'primary' or chosen is None:
		return QApplication.primaryScreen()
	for screen in screens:
		if screen.name() == chosen:
			return screen
	return QApplication.primaryScreen()


def availableRect(screen: QScreen) -> tuple[int, int, int, int]:
	"""A screen's available geometry as a plain tuple, which is what the Qt-free workspace code takes."""
	geometry = screen.availableGeometry()
	return geometry.x(), geometry.y(), geometry.width(), geometry.height()


def shouldStartFullscreen(fullscreen: bool, isExplicit: bool, forcedByArgv: bool, similarity: float) -> bool:
	"""Decide whether the main window opens fullscreen.

	`similarity` is how much of the screen the computed window covers, averaged
	over both axes.

	The size heuristic is a *default*, not an override: it only applies when the
	user has said nothing. Configured window sizes are clamped to the screen, so
	on a display smaller than the requested size both axes clamp to the screen
	bounds and similarity reaches ~1.0 - which used to force fullscreen even with
	`fullscreen = false` written in config.toml. That is the whole bug this guard
	exists to prevent, and it only showed up on the smaller of two machines.
	"""
	if forcedByArgv:
		return True
	if isExplicit:
		return fullscreen
	return fullscreen or similarity > FULLSCREEN_SIMILARITY_THRESHOLD

class FocusStack(list):

	def __init__(self, scene: QGraphicsScene):
		super().__init__([scene.base])

	def stepIn(self, item: QGraphicsItem):
		self.append(item)

	def stepOut(self):
		if len(self) > 2:
			self.pop()

	def getCurrent(self):
		return self[-1]

	def getPrevious(self):
		return self[-2]

	def focusAllowed(self, item: QGraphicsItem):
		parent = item.parentItem()
		if not parent in self[-2:]:
			return False
		return parent in self or any(i in self for i in parent.childItems())


# Section Scene
class LevityScene(RendererScene):
	#: A moving ground (``background: {by: ...}``) got a new reading. A signal, so a reading that arrives on a
	#: plugin thread repaints on the GUI thread.
	backdropReading = Signal(object)
	backdropHaze = Signal(object)
	backdropInput = Signal(str, object)
	preventCollisions = False
	editingMode = False
	frozen: bool
	focusStack: FocusStack
	view: QGraphicsView

	# Section .init
	def __init__(self, *args, **kwargs):
		self.__view = args[0]
		self.time = time()
		super(LevityScene, self).__init__(*args, **kwargs)
		if os.environ.get('LEVITY_SCENE_INDEX', '').lower() in ('none', 'noindex', '0'):
			# an experiment for the paint-time segfaults (lev, 15 on the normal board, 3 on Quick): Qt's BSP index is only as good as the
			# bounding rects the items report, and every item here is Python. With no index nothing can be stale; a query walks the items.
			self.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
		self.setSceneRect(QRectF(0, 0, self.__view.width(), self.__view.height()))
		from LevityDash.lib.ui.frontends.PySide.Modules import CentralPanel
		self.base = CentralPanel(self)
		self.staticGrid = False
		clearCacheAttr(self, 'geometry')
		self.setBackgroundBrush(Qt.transparent)
		self._backdropSpec = None
		self._backdropCache = None
		self._backdropValue = None
		self._backdropHaze = None
		self._backdropBinding = None
		self._hazeBinding = None
		self._sunsetBindings = []
		self._sunsetInputs = {}
		self.backdropInput.connect(self._setBackdropInput)
		self.backdropReading.connect(self._setBackdropReading)
		self.backdropHaze.connect(self._setBackdropHaze)
		theme.on_change(self._themeChanged, call_now=False)
		self.busyBlocker = QGraphicsRectItem(self.sceneRect())
		self.busyBlocker.setVisible(False)
		self.addItem(self.busyBlocker)

	@property
	def backdropSpec(self):
		"""The dashboard's ``background:`` as written (``None``: the theme's own ground)."""
		return self._backdropSpec

	@backdropSpec.setter
	def backdropSpec(self, value):
		self._unbindBackdrop()
		self._backdropSpec = value
		if (follow := backdrop.follows(value)) is not None:
			self._bindBackdrop(follow)
		if (haze := backdrop.hazeKey(value)) is not None:
			self._bindHaze(haze)
		for name, key in backdrop.sunsetKeys(value).items():
			self._bindSunset(name, key)
		self._starTimerFor(value)
		self.refreshBackdrop()

	def _starTimerFor(self, spec) -> None:
		"""The sky turns: redraw a ground that has stars every five minutes, so a dashboard nothing else repaints keeps up."""
		timer = getattr(self, '_starTimer', None)
		if timer is None:
			timer = self._starTimer = QTimer(self)
			timer.setInterval(300_000)
			timer.timeout.connect(self.refreshBackdropStars)
		timer.start() if backdrop.starLimit(spec) is not None else timer.stop()

	def _bindBackdrop(self, follow: str) -> None:
		"""Watch the key or expression a moving ground follows. Releases with the spec, so a reload lets go of it."""
		from LevityDash.lib.stateful import Binding
		from LevityDash.lib.valuesource import openValueSource
		if (source := openValueSource(follow, 'background by', 'the ground stays the theme\'s own')) is not None:
			self._backdropBinding = Binding(source, lambda reading: self.backdropReading.emit(reading))

	def _bindHaze(self, key: str) -> None:
		"""Watch the cloud cover a moving ground is hazed by."""
		from LevityDash.lib.stateful import Binding
		from LevityDash.lib.valuesource import openValueSource
		if (source := openValueSource(key, 'background haze', 'the sky is drawn clear')) is not None:
			self._hazeBinding = Binding(source, lambda reading: self.backdropHaze.emit(reading))

	def _bindSunset(self, name: str, key: str) -> None:
		"""Watch one input of the sunset mood (cloud layers, humidity, air quality); a key nothing publishes is left out."""
		from LevityDash.lib.stateful import Binding
		from LevityDash.lib.valuesource import openValueSource
		if (source := openValueSource(key, f'background sunset {name}', 'the sunset keeps its default colours')) is not None:
			self._sunsetBindings.append(Binding(source, lambda reading, name=name: self.backdropInput.emit(name, reading)))

	def _setBackdropInput(self, name: str, reading) -> None:
		try:
			value = float(getattr(reading, 'value', reading))
		except (TypeError, ValueError):
			return
		if self._sunsetInputs.get(name) != value:
			before = backdrop.sunsetMood(self._sunsetInputs)
			self._sunsetInputs[name] = value
			# The ground reads the mood, which is rounded: an input that moves it by less than that changes no pixel,
			# and a refresh repaints the whole dashboard (and every glass card's face).
			if backdrop.sunsetMood(self._sunsetInputs) != before:
				self.refreshBackdropSoon()

	def _unbindBackdrop(self) -> None:
		for binding in self._sunsetBindings:
			binding.unlink()
		self._sunsetBindings = []
		self._sunsetInputs = {}
		if self._backdropBinding is not None:
			self._backdropBinding.unlink()
			self._backdropBinding = None
		if self._hazeBinding is not None:
			self._hazeBinding.unlink()
			self._hazeBinding = None
		self._backdropValue = None
		self._backdropHaze = None

	def _setBackdropHaze(self, reading) -> None:
		try:
			value = float(getattr(reading, 'value', reading))
		except (TypeError, ValueError):
			return
		if value != self._backdropHaze:
			self._backdropHaze = value
			self.refreshBackdropSoon()

	def _setBackdropReading(self, reading) -> None:
		try:
			value = float(getattr(reading, 'value', reading))
		except (TypeError, ValueError):
			return
		# The sky moves a degree in about four minutes: repaint the whole ground on half degrees, not on every wobble.
		value = round(value * 2) / 2
		if value != self._backdropValue:
			self._backdropValue = value
			self.refreshBackdropSoon()

	@property
	def glassBorders(self):
		"""Borders drawn as glass (`border.glass`): they rebuild their face when the ground changes."""
		if getattr(self, '_glassBorders', None) is None:
			import weakref
			self._glassBorders = weakref.WeakSet()
		return self._glassBorders

	@property
	def groundVersion(self) -> int:
		return getattr(self, '_groundVersion', 0)

	def groundArray(self, scale: float = 1.0):
		"""What is behind a glass card as an H x W x 3 float array at `scale`. Kept until the ground, or the sky, changes.

		With the cloud sky layer (`[Sky] clouds`) that is the sky as drawn, clouds, stars and contrails included;
		otherwise the ground (colour, gradient and stars, without any item)."""
		import os
		import time
		import numpy as np
		_debug = os.environ.get('LEVITY_GLASS_DEBUG', '')
		_t0 = time.perf_counter()
		rect = self.sceneRect()
		size = (max(1, round(rect.width()*scale)), max(1, round(rect.height()*scale)))
		layer = getattr(self, 'skyLayer', None)
		sky = layer.snapshot(*size) if layer is not None and hasattr(layer, 'snapshot') else None
		key = (self.groundVersion, getattr(layer, 'frameId', 0) if sky is not None else None, scale, rect.getRect())
		cache = getattr(self, '_groundArray', None)
		if sky is not None:
			# Not rebuilt for every cloud frame: a frame is held until `skyChanged` moves the generation on.
			generation = self._skyGeneration
			key = (self.groundVersion, generation, scale, rect.getRect())
			if cache is None or cache[0] != key:
				_t1 = time.perf_counter()
				raw = np.frombuffer(sky.constBits(), np.uint8).reshape(sky.height(), sky.bytesPerLine()//4, 4)[:, :sky.width(), :3]
				_t2 = time.perf_counter()
				ground = raw.astype(np.float32)/255
				if _debug:
					print(f'[ground] {size[0]}x{size[1]} readback {(_t2 - _t0) * 1000:.0f} ms, float {(_t2 - _t0) * 1000:.0f}->{(time.perf_counter() - _t1) * 1000:.0f} ms, total {(time.perf_counter() - _t0) * 1000:.0f} ms', flush=True)
				if layer is not None and hasattr(layer, 'applyGrid'):
					layer.applyGrid(ground, scale)
				self._groundArray = cache = (key, ground)
			return cache[1]
		if cache is None or cache[0] != key:
			image = QImage(*size, QImage.Format_RGBA8888)
			image.fill(Qt.black)
			painter = QPainter(image)
			painter.scale(scale, scale)
			painter.translate(-rect.topLeft())
			self._paintingGround = True
			try:
				self.drawBackground(painter, rect)
			finally:
				self._paintingGround = False
			painter.end()
			raw = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine()//4, 4)[:, :image.width(), :3]
			self._groundArray = cache = (key, raw.astype(np.float32)/255)
		return cache[1]

	BLURRED_STEP = 4  # the stand-in face is read from a quarter-size copy: it is blurred anyway

	def blurredGround(self):
		"""(QImage, scale) of the ground behind glass, blurred at quarter size: what a moving glass card shows while
		its real face (lens, rim, at its new place) is being built. Cropping it is one `drawImage`, so a card can
		slide over the sky without dragging the old patch of sky along (Neal, 12-06)."""
		import numpy as np
		cache = getattr(self, '_groundArray', None)
		key = (self.groundVersion, self._skyGeneration, None if cache is None else cache[0])
		kept = getattr(self, '_blurredGround', None)
		if kept is not None and kept[0] == key:
			return kept[1], kept[2]
		if cache is None:
			self.groundArray(1.0)
			cache = self._groundArray
		ground = cache[1]
		scale = ground.shape[1] / max(1.0, self.sceneRect().width())
		from LevityDash.lib.ui.glass import boxBlur
		small = boxBlur(np.ascontiguousarray(ground[::self.BLURRED_STEP, ::self.BLURRED_STEP]), 4)
		h, w = small.shape[:2]
		pixels = np.empty((h, w, 4), np.uint8)
		pixels[..., :3] = np.clip(small * 255, 0, 255)
		pixels[..., 3] = 255
		image = QImage(pixels.data, w, h, w*4, QImage.Format_RGBA8888).copy()
		self._blurredGround = (key, image, scale / self.BLURRED_STEP)
		return image, scale / self.BLURRED_STEP

	_skyGeneration = 0

	def skyChanged(self):
		"""The cloud layer has a new picture. Glass cards look at it one at a time, a few hundred ms apart, so no frame pays for them all."""
		self._skyGeneration += 1
		self._groundArray = None
		try:
			from LevityDash.lib.ui.frontends.PySide import texteffect
			texteffect.skyChanged()   # `readable` labels look at the new sky
		except Exception:  # noqa: BLE001 - a label's halo is a nicety, never break the sky
			pass
		queue = [b for b in list(self.glassBorders)]
		queue.sort(key=lambda b: (b.mapToScene(0, 0).y(), b.mapToScene(0, 0).x()) if b.scene() is self else (0, 0))
		self._glassQueue = queue
		for border in queue:
			try:
				# A picture the card can carry through a band step, when the sky layer is drawing its face
				# (`Border.glassHeld`): built here, on a worker, rather than in the middle of a slide.
				border.carriedFace()
			except Exception:  # noqa: BLE001 - a face is a nicety, never break the sky
				pass
		self._glassStep()

	def _glassStep(self):
		queue = getattr(self, '_glassQueue', None)
		while queue:
			border = queue.pop(0)
			try:
				if border.scene() is not self or not border.isVisible():
					continue
				border._groundGen = self._skyGeneration
				border.update()
			except RuntimeError:
				continue
			from PySide6.QtCore import QTimer
			QTimer.singleShot(250, self._glassStep)
			return

	def refreshBackdropSoon(self):
		"""`refreshBackdrop` once, a second from the first ask: the sun, the haze and the sunset inputs arrive as separate
		readings, often together, and each refresh repaints the whole window and every glass card's face."""
		import time
		timer = getattr(self, '_backdropSoon', None)
		if timer is None:
			timer = self._backdropSoon = QTimer(self)
			timer.setSingleShot(True)
			timer.setInterval(1000)
			timer.timeout.connect(self._backdropSoonDue)
		if timer.isActive():
			return
		interval = 1000
		if not self.glassFollowsSky and len(self.glassBorders):
			# No cloud layer to time it (it moves the sky on every `glass-refresh`): each refresh remakes every glass
			# card's face, ~80% of a core on lev (12-09), and the sun moves the ground too little to see in minutes.
			# The first refresh after a quiet spell is still prompt; the ones after it wait out the rest of the period.
			period = self._glassPeriod()
			wait = getattr(self, '_backdropAt', 0.0) + period - time.monotonic()
			interval = max(1000, int(wait * 1000))
		timer.start(interval)

	def refreshBackdropStars(self):
		"""The stars changed (a fade, a twinkle step): repaint the ground. With glass cards and no cloud layer the cards'
		faces keep their ground until the next `glass-refresh`, since a star is too small to show through a pane and each
		remake costs every card a numpy pass (12-09)."""
		if not self.glassFollowsSky and len(self.glassBorders):
			self._backdropCache = None
			views = self.views()
			canvasLayers = [c for c in (getattr(v, 'canvasLayer', None) for v in views) if c is not None]
			if not canvasLayers:
				self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.BackgroundLayer)
			for view in views:
				view.viewport().update()
				layer = getattr(view, 'canvasLayer', None)
				if layer is not None:
					if getattr(self, 'skyLayer', None) is None:
						layer.redraw()
					else:
						layer.update()
			self.refreshBackdropSoon()
			return
		self.refreshBackdrop()

	def _backdropSoonDue(self):
		import time
		self._backdropAt = time.monotonic()
		self.refreshBackdrop()

	def _glassPeriod(self) -> float:
		"""Seconds between ground refreshes when glass cards have no cloud layer: `[Sky] glass-refresh` (300)."""
		try:
			from LevityDash.lib.config import userConfig
			return max(1.0, float(userConfig.get('Sky', 'glass-refresh', fallback=300)))
		except Exception:  # noqa: BLE001
			return 300.0

	def refreshBackdrop(self):
		self._groundVersion = self.groundVersion + 1
		self._groundArray = None
		for border in list(self.glassBorders):
			try:
				border.update()
			except RuntimeError:  # deleted while the dashboard reloads
				self.glassBorders.discard(border)
		self._backdropCache = None
		self._occluders = None
		# The Canvas renderer under a sky keeps no ground in its items' picture (the sky draws its own, told below). This
		# invalidation reached it as a change of the whole scene: every item repainted and every effect picture remade
		# (a graph's progressive blur ~130 ms, the map's clip ~300 ms) with each backdrop refresh. The canvas layer
		# without a sky draws the ground itself (from `scene.backdrop()` on a whole-scene repaint), so it needs no
		# scene-wide invalidation either: tell the layer to repaint whole, keeping cached item and effect pictures.
		views = self.views()
		canvasLayers = [c for c in (getattr(v, 'canvasLayer', None) for v in views) if c is not None]
		if not canvasLayers:
			self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.BackgroundLayer)
		for view in views:
			view.viewport().update()
			layer = getattr(view, 'canvasLayer', None)
			if layer is not None:  # the Canvas Painter renderer keeps the ground in its retained picture
				if getattr(self, 'skyLayer', None) is None:
					layer.redraw()
				else:  # the sky redraws its own ground (`CloudSky._groundImages`, keyed on `groundVersion`); the items' picture has none
					layer.update()

	def _themeChanged(self, active):
		self.refreshBackdrop()

	def backdrop(self):
		"""The resolved ground, kept until the spec, the theme or the scene size changes."""
		key = (id(theme.active()), self._backdropSpec is None or repr(self._backdropSpec), self.sceneRect().getRect(), self._backdropValue, self._backdropHaze, backdrop.sunsetMood(self._sunsetInputs))
		if self._backdropCache is None or self._backdropCache[0] != key:
			try:
				ground = backdrop.decode(self._backdropSpec, value=self._backdropValue, haze=self._backdropHaze, mood=backdrop.sunsetMood(self._sunsetInputs))
			except Exception as error:
				guiLog.error(f'background {self._backdropSpec!r}: {error}. Using the theme ground.')
				ground = backdrop.decode(None)
			self._backdropCache = (key, ground, ground.brush(self.sceneRect()))
		return self._backdropCache[2]

	#: The cloud sky layer under the view (`canvas/cloudsky.py`, `[Sky] clouds`), which draws the ground itself.
	skyLayer = None
	_paintingGround = False
	#: The dashboard says `sky: false` (a whole-screen map, a board whose items cover the ground): no clouds are asked for or drawn.
	skyOff = False

	def setSkyOff(self, off: bool) -> None:
		off = bool(off)
		if off == self.skyOff:
			return
		self.skyOff = off
		layer = self.skyLayer
		if layer is not None and hasattr(layer, 'skyOffChanged'):
			layer.skyOffChanged(off)
		self.invalidate(self.sceneRect(), self.SceneLayer.BackgroundLayer)

	@property
	def glassFollowsSky(self) -> bool:
		"""True when a cloud widget draws the sky and paces the glass faces; False without a layer, and with the widget-free
		sky (`canvas/skydriver.py`), whose picture reaches glass through `skyChanged` at `glass-refresh` like the plain ground."""
		layer = self.skyLayer
		return layer is not None and not getattr(layer, 'paintsBackground', False)

	#: `canvas/glassquick.py` (LEVITY_GLASS_QUICK=1): a Qt Quick window under the board draws the ground and the glass, so the board paints neither.
	quickGlass = None
	_quickCapture = False

	def drawBackground(self, painter, rect):
		if self.quickGlass is not None and not self._paintingGround and not self._quickCapture:
			return
		layer = self.skyLayer
		if layer is not None and not self._paintingGround:
			if not getattr(layer, 'paintsBackground', False):
				return  # the cloud sky layer underneath draws the ground, the clouds and the stars
			# The widget-free sky: its finished picture stands in for the ground, then the stars, then the contrails.
			if layer.paintSky(painter, rect):
				self._drawStars(painter, rect)
				layer.paintTrails(painter, rect)
				return
		painter.fillRect(rect, self.backdrop())
		self._drawStars(painter, rect)

	_nightDim = 0.0

	def setNightDim(self, amount: float):
		"""Take this share of the light off the whole dashboard (night mode, `lib/ui/nightmode.py`). 0 draws nothing."""
		amount = min(0.9, max(0.0, float(amount)))
		if abs(amount - self._nightDim) < 0.005:
			return
		self._nightDim = amount
		self.update()
		for view in self.views():
			layer = getattr(view, 'canvasLayer', None)
			if layer is not None:
				layer.invalidate()

	def drawForeground(self, painter, rect):
		super().drawForeground(painter, rect)
		if self._nightDim > 0:
			painter.fillRect(rect, QColor(0, 0, 0, round(255 * self._nightDim)))

	def _starOcclusion(self) -> QPainterPath:
		"""Everything on the scene that hides stars (`occludes-stars`, and a moon by default), in scene coordinates."""
		items = getattr(self, '_occluders', None)
		if items is None:
			items = self._occluders = [i for i in self.items() if getattr(i, 'blocksStars', None) and i.blocksStars()]
		path = QPainterPath()
		for item in items:
			try:
				path.addPath(item.starOcclusion())
			except RuntimeError:  # deleted while the dashboard reloads
				self._occluders = None
		return path

	def starPixmap(self, scale: float):
		"""The star layer's picture for the ground (`lib/ui/colors/starsky.py`), at `scale` device pixels per scene unit,
		or None when the ground has no `stars:` or it is too light to show them. It starts at the scene's top left."""
		if backdrop.starLimit(self._backdropSpec) is None:
			return None
		alpha = backdrop.skyAlpha(self._backdropValue, self._backdropHaze)
		if alpha < 0.01:
			return None
		from LevityDash.lib.ui.colors.starsky import StarLayer
		if getattr(self, '_starLayer', None) is None:
			self._starLayer = StarLayer(self.refreshBackdropStars)
		return self._starLayer.pixmap(self.sceneRect(), scale, self._backdropSpec, self._backdropValue, self._backdropHaze, self._starOcclusion())

	def _drawStars(self, painter, rect):
		"""The real sky over a ground that has `stars:` (`lib/skymap.py`), faded in with the dark and thinned by cloud.
		One blit of a pixmap that is rebuilt every few minutes."""
		scale = painter.worldTransform().m11() * (painter.device().devicePixelRatioF() if painter.device() else 1.0)
		scene = self.sceneRect()
		pixmap = self.starPixmap(scale)
		if pixmap is None:
			return
		if (openSky := getattr(self.skyLayer, 'openSky', None)) is not None:
			pixmap = self._starsBehindClouds(pixmap, openSky)
		painter.save()
		# Starlight is emitted light: it adds to the ground, it does not paint over it. SourceOver here is what turned a
		# faint halo into a grey smudge at dawn (a semi-transparent dark sheet over a bright ground). The layer's alpha is
		# coverage, and cloud thins the light inside the layer — the opacity is never used to fade the sky out.
		painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
		painter.drawPixmap(scene.topLeft(), pixmap)
		painter.restore()

	def _starsBehindClouds(self, pixmap, openSky):
		"""The star layer cut out by the clouds that are drawn (`openSky`, the side view's mask), kept until either changes."""
		key = (pixmap.cacheKey(), openSky.cacheKey())
		kept = getattr(self, '_maskedStars', None)
		if kept is None or kept[0] != key:
			masked = QPixmap(pixmap)
			p = QPainter(masked)
			p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
			p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
			p.drawImage(QRectF(0, 0, pixmap.width() / pixmap.devicePixelRatio(), pixmap.height() / pixmap.devicePixelRatio()), openSky)
			p.end()
			kept = self._maskedStars = (key, masked)
		return kept[1]

	def addBusyBlocker(self):
		self.busyBlocker.setZValue(100)
		self.busyBlocker.setVisible(False)
		self.busyBlocker.setBrush(Qt.white)
		self.busyBlocker.setOpacity(0.5)
		self.busyBlocker.setFlag(QGraphicsItem.ItemIsMovable, False)
		self.busyBlocker.setFlag(QGraphicsItem.ItemIsSelectable, False)
		self.busyBlocker.setFlag(QGraphicsItem.ItemIsFocusable, False)
		self.busyBlocker.setFlag(QGraphicsItem.ItemIsPanel)
		self.busyBlocker.setFlag(QGraphicsItem.ItemStopsFocusHandling)
		BusyContext.blocker = self.busyBlocker

	@property
	def view(self) -> 'LevitySceneView':
		return self.__view

	@property
	def viewScale(self) -> ViewScale:
		return ViewScale(self.view.transform().m11(), self.view.transform().m22())

	def stamp(self, *exclude, excludeChildren=True, excludeParent=False):
		e = list(exclude)
		path = QPainterPath()
		if excludeChildren:
			e += [i for j in [i.grandChildren() for i in exclude] for i in j]
		if excludeParent:
			e += [i.parent for i in exclude]
		e = [self.base, self.apiDrawer, *e]
		for child in self.panels:
			if child in e:
				continue
			path += child.sceneShape()
		return path

	def setHighlighted(self, value):
		pass

	def hasCursor(self):
		return True

	def childHasFocus(self):
		return self.base.hasFocus()

	@cached_property
	def panels(self):
		from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
		return [i for i in self.items() if isinstance(i, Panel)]

	@cached_property
	def geometry(self):
		from LevityDash.lib.ui.Geometry import StaticGeometry
		return StaticGeometry(surface=self, position=(0, 0), absolute=True, snapping=False, updateSurface=False)

	def rect(self):
		return self.sceneRect()

	@property
	def marginRect(self) -> QRectF | QRect:
		return self.sceneRect()

	def size(self):
		return self.sceneRect().size()

	@property
	def frozen(self):
		return False

	@property
	def containingRect(self):
		return self.gridRect()

	def zValue(self):
		return -1

	@property
	def clicked(self):
		return QApplication.instance().mouseButtons() == Qt.LeftButton


class MenuBar(QMenuBar):

	def __init__(self, *args, **kwargs):
		super(MenuBar, self).__init__(*args, **kwargs)

	def showEvent(self, event: QShowEvent) -> None:
		super(MenuBar, self).showEvent(event)
		self.update()
		for menu in self.findChildren(QMenu):
			menu.adjustSize()

	def mouseMoveEvent(self, arg__1: PySide6.QtGui.QMouseEvent) -> None:
		super().mouseMoveEvent(arg__1)
		self.parent().mouseMoveEvent(arg__1)


# Section View
class LevitySceneView(QGraphicsView):
	resizeFinished = Signal()
	loadingFinished = Signal()
	__lastKey = (None, None)
	canvasMode = False
	gpuRenderer = None

	def __init__(self, *args, **kwargs):
		self.status = 'Initializing'
		LevityDashboard.view = self
		LevityDashboard.load_dashboard = self.load
		self.lastEventTime = perf_counter()
		super(LevitySceneView, self).__init__(*args, **kwargs)
		# OpenGL measured slower than raster on both Macs tried (an M2 Pro and the wall's Intel, 12-06), so the
		# default here is raster on macOS; elsewhere the setting, and its old default, are unchanged.
		opengl = userConfig.getOrSet('QtOptions', 'openGL', sys.platform != 'darwin', userConfig.getboolean)
		# 'canvas' draws the scene on the GPU with Qt Canvas Painter (a layer under this view, see
		# canvas/); this view then only handles input. Optional: falls back to QPainter with a warning.
		# 'skia' does the same with Skia on OpenGL (skia/), which has real blur and every blend mode.
		from LevityDash.lib.ui.frontends.PySide import canvas, skia as skiaTier
		renderer = os.environ.get('LEVITY_RENDERER') or userConfig.getOrSet('QtOptions', 'renderer', 'qpainter')
		self.gpuRenderer = 'skia' if skiaTier.wanted(renderer) else 'canvas' if canvas.wanted(renderer) else None
		self.canvasMode = self.gpuRenderer is not None
		if self.canvasMode:
			opengl = False
		# `[Sky] clouds`: a cloud sky layer under this view (canvas/cloudsky.py). The view must be a plain, translucent
		# QPainter viewport to show it, so no OpenGL viewport.
		# With the canvas renderer the sky joins the scene layer (one widget draws the whole frame); skia has no sky.
		self.cloudSky = self.gpuRenderer != 'skia' and canvas.cloudsWanted()
		# `[Sky] clouds` with `cloud-gpu`: no widget either, the sky is drawn into the scene's background (canvas/skydriver.py).
		self.skyDriver = self.gpuRenderer is None and canvas.skyDriverWanted()
		if self.cloudSky:
			opengl = False
		QApplication.instance().resizeFinished = self.resizeFinished

		antialiasing = userConfig.getOrSet('QtOptions', 'antialiasing', True, getter=userConfig.getboolean)
		if opengl:
			viewport = QOpenGLWidget(self)
			if antialiasing:
				antialiasingSamples = int(userConfig.getOrSet('QtOptions', 'antialiasingSamples', 8, getter=userConfig.getint))
				frmt = QSurfaceFormat()
				frmt.setRenderableType(QSurfaceFormat.OpenGL)
				frmt.setSamples(antialiasingSamples)
				viewport.setFormat(frmt)
			self.setViewport(viewport)
		else:
			self.setRenderHint(QPainter.Antialiasing, antialiasing)
			self.setRenderHint(QPainter.SmoothPixmapTransform, antialiasing)
			self.setRenderHint(QPainter.TextAntialiasing, antialiasing)
		self.viewport().setPalette(colorPalette)
		from LevityDash.lib.ui.frontends.PySide import frametiming
		self.frameLog = frametiming.install(self)
		from LevityDash.lib.ui.frontends.PySide import memwatch
		self.memWatch = memwatch.install(self)
		from LevityDash.lib.ui.frontends.PySide import memtrim
		self.memTrim = memtrim.install(self)
		from LevityDash.lib.ui.frontends.PySide import memlog
		self.memLog = memlog.install(self)
		from LevityDash.lib.ui.frontends.PySide import sampler
		self.sampler = sampler.install()
		from LevityDash.lib.ui.frontends.PySide import stalls
		self.stalls = stalls.install()
		self.maxTextureSize = userConfig.getOrSet('QtOptions', 'maxTextureSize', '20mb', getter=userConfig.configToFileSize)
		guiLog.debug(f'Max texture size set to {self.maxTextureSize / 1000:.0f}KB')
		self.pixmapCacheSize = int(userConfig.getOrSet('QtOptions', 'pixmapCacheSize', '200mb', getter=userConfig.configToFileSize) / 1024)
		QPixmapCache.setCacheLimit(self.pixmapCacheSize)
		guiLog.debug(f'Pixmap cache size set to {self.pixmapCacheSize}KB')

		self.noActivityTimer = QTimer(self)
		self.noActivityTimer.setSingleShot(True)
		self.noActivityTimer.timeout.connect(self.noActivity)
		self.noActivityTimer.setInterval(15000)
		w, h = self.window().size().toTuple()
		self.setGeometry(0, 0, w, h)
		self.graphicsScene = LevityScene(self)
		self.setScene(self.graphicsScene)
		LevityDashboard.scene = self.graphicsScene
		from LevityDash.lib.ui.frontends.PySide import dirtyprobe, pacing
		self.dirtyProbe = dirtyprobe.install(self)
		self.pacingProbe = pacing.install(self)
		self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
		self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
		self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
		theme.on_change(self._themeChanged)
		self.setStyleSheet('QGraphicsView { border: 0px; }')

		self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)

		# Re-fit all text after every settled resize. Size groups only react
		# to their parent panel's resized signal, so a window resize (which
		# scales the whole scene but doesn't emit per-panel resizes) would
		# otherwise never re-fit them - this matches the original design where
		# SizeGroup listened to the view's resizeFinished. _refitAllText is
		# idempotent, so running it on every resize (and on load) is safe.
		self.resizeFinished.connect(self._refitAllText)
		# First launch never fires a user resize; kick the debounce once so the
		# re-fit runs after the initial surface settles. (resizeDone is created
		# in postInit, so reach it lazily.)
		self.loadingFinished.connect(lambda: self.resizeDone.start())

	_REFIT_MAX_PASSES = 8

	def _refitAllText(self):
		"""Fit all text to a fixed point.

		Text layout is not one-shot: a value label's box depends on its unit's,
		a size group's font on its siblings', and each of those is cached at the
		moment it was last built. A single pass leaves whichever items were
		visited before their neighbours settled at an earlier answer, so the
		result depended on update order, and two renders of one dashboard differed.
		Each pass is a pure recompute from current state, so repeating until
		nothing moves lands on the same layout whatever the order. Idempotent -
		safe to run on every settled resize.
		"""
		self._relayoutContentSized()
		previous = self._textSnapshot()
		for _ in range(self._REFIT_MAX_PASSES):
			self._refitTextPass()
			snapshot = self._textSnapshot()
			if snapshot == previous:
				return
			previous = snapshot
		guiLog.warning(f'Text layout did not settle after {self._REFIT_MAX_PASSES} passes')

	def _relayoutContentSized(self):
		"""Lay out again every flex or grid stack that sizes an item by its text.

		At load the text has no font yet, so a `basis: auto` item or an `auto` track measured zero and nothing
		asked for a second layout. The format hint is known by the time the view settles.
		"""
		from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Stacks import Stack
		for item in self.graphicsScene.items():
			if isinstance(item, Stack) and item.cssContentSized:
				item.setGeometries()

	def _textSnapshot(self) -> tuple:
		"""Every text item's transform and outline, rounded: equal snapshots mean nothing moved."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.gauge import Gauge
		rows = []
		for item in self.graphicsScene.items():
			if isinstance(item, Gauge):
				pivot = item.needle.pos()
				rows.append((round(pivot.x(), 2), round(pivot.y(), 2)))
			elif isinstance(item, Text):
				t, r = item.transform(), item.path().boundingRect()
				rows.append((round(t.m11(), 4), round(t.m22(), 4), round(t.dx(), 2), round(t.dy(), 2), round(r.width(), 2), round(r.height(), 2)))
		return tuple(rows)

	def _refitTextPass(self):
		"""One pass: re-fit grouped text, then rebuild any ungrouped text items.

		Grouped text is re-fit by rebucket_and_update_all. Ungrouped text
		(titles, clock, standalone labels) builds its path lazily via
		updateTransform and isn't a group member, so it must be rebuilt
		explicitly.
		"""
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import DisplayLabel
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.gauge import Gauge
		from LevityDash.lib.ui.Geometry import DisplayPosition
		for item in self.graphicsScene.items():
			if isinstance(item, Gauge):
				# The needle, arc and fills take their pivot from `gauge.center`
				# when they last refreshed; a centre that moved since leaves them
				# where it used to be. Pull them to the current one first.
				item.refresh()
		SizeGroup.rebucket_and_update_all()
		for item in self.graphicsScene.items():
			if isinstance(item, Text) and getattr(item, '_sized', None) is None:
				item.updateTransform(updatePath=True, updateShared=False, reason='refit')
			elif isinstance(item, DisplayLabel):
				# FloatUnder value+unit pairs are positioned via a correction
				# that only fires from the boxes' own updateTransform (see
				# DisplayLabel._syncFloatUnderPair); those boxes listen for
				# their parent panel's resized signal, which - like SizeGroup
				# above - never fires on a whole-window resize. Force one
				# final resync per display so the pair is correct after every
				# settled resize, not just after a manual refresh ('r').
				try:
					if item.displayProperties.unitPosition is DisplayPosition.FloatUnder:
						item._syncFloatUnderPair(item.valueTextBox.textBox)
				except AttributeError:
					pass

	def deviceTransform(self) -> QTransform:
		devicePixelRatio = self.devicePixelRatioF()
		return QTransform.fromScale(devicePixelRatio, devicePixelRatio)

	def postInit(self):
		LevityDashboard.app.primaryScreenChanged.connect(self.handleScreenChange)
		self._logScreen()
		self.base = self.graphicsScene.base
		self.resizeDone = QTimer(interval=300, singleShot=True, timeout=self.resizeDoneEvent)
		self.installEventFilter(self)
		self.graphicsScene.installEventFilter(self)
		self.graphicsScene.setSceneRect(self.rect())
		self.base.geometry.updateSurface(self.rect())
		self.fitInView(self.base, Qt.AspectRatioMode.KeepAspectRatio)

	def eventFilter(self, obj, event):
		if event.type() in ACTIVITY_EVENTS:
			self.noActivityTimer.start()
			self.setCursor(Qt.ArrowCursor)
		if event.type() == QEvent.KeyPress:
			if event.key() == Qt.Key_R:
				pos = self.mapToScene(self.mapFromGlobal(QCursor.pos()))
				items = self.graphicsScene.items(pos)
				self.refresh(*items)
			shiftHeld = event.modifiers() & Qt.ShiftModifier
			if event.key() == Qt.Key_Down:
				if getattr(self.graphicsScene.focusItem(), 'movable', False):
					moveAmount = 1 if shiftHeld else 0.1
					self.graphicsScene.focusItem().moveBy(0, moveAmount)
			elif event.key() == Qt.Key_Up:
				if getattr(self.graphicsScene.focusItem(), 'movable', False):
					moveAmount = -1 if shiftHeld else -0.1
					self.graphicsScene.focusItem().moveBy(0, moveAmount)
			elif event.key() == Qt.Key_Left:
				if getattr(self.graphicsScene.focusItem(), 'movable', False):
					moveAmount = -1 if shiftHeld else -0.1
					self.graphicsScene.focusItem().moveBy(moveAmount, 0)
			elif event.key() == Qt.Key_Right:
				if getattr(self.graphicsScene.focusItem(), 'movable', False):
					moveAmount = 1 if shiftHeld else 0.1
					self.graphicsScene.focusItem().moveBy(moveAmount, 0)
			elif event.key() == Qt.Key_Escape:
				if self.graphicsScene.focusItem():
					self.graphicsScene.clearFocus()
					self.graphicsScene.clearSelection()
			self.__lastKey = event.key(), process_time()
		return super(LevitySceneView, self).eventFilter(obj, event)

	def refresh(self, *items):
		if not items:
			items = self.graphicsScene.items()
			for item in items:
				if getattr(item, '__tag__', ...) is not ... and hasattr(item, 'refresh'):
					item.refresh()
		else:
			for item in items:
				if hasattr(item, 'refresh'):
					item.refresh()

	def resizeDoneEvent(self):
		self.resetTransform()
		self.graphicsScene.invalidate(self.graphicsScene.sceneRect())
		self.graphicsScene.update()
		rect = self.viewport().rect()
		self.setSceneRect(rect)
		self.scene().setSceneRect(rect)
		self.graphicsScene.base.geometry.updateSurface()
		# emitted last so connected slots see post-updateSurface geometry
		self.resizeFinished.emit()

	def load(self):
		self.graphicsScene.base.loadDefault()
		from .Modules import LiveReload
		LiveReload.install(self.graphicsScene.base)

	@property
	def dpi(self):
		return getDPI(self.screen()) or 96

	def handleScreenChange(self, *_):
		"""This window's screen changed (or the primary did): re-fit the scene to the new geometry."""
		self._logScreen()
		self.resizeDone.start()

	def _logScreen(self):
		try:
			screen = self.screen()
			guiLog.info(f'window screen: {screen.name() or "unnamed"} {screen.geometry().width()}x{screen.geometry().height()} dpi={self.dpi:.0f}')
		except Exception:  # noqa: BLE001 - a log line must never stop a resize
			pass

	def _themeChanged(self, active):
		# The scene paints the ground (`LevityScene.drawBackground`), flat or gradient.
		# The viewport only: the window frame and the rest of the app keep the system palette.
		self.viewport().setPalette(applyThemeToPalette(colorPalette, active))

	frameLog = None
	#: A callable taking one paint's duration in seconds, or None: the widget-free cloud sky sets it to learn what a repaint costs.
	paintObserver = None

	def paintEvent(self, event):
		from . import itemLifetime
		if itemLifetime.quitting or self.canvasMode or self.scene() is None:
			return  # the canvas layer underneath draws the scene; the viewport stays transparent. No scene: the view was detached for quitting (`itemLifetime.detachView`), and Qt must not paint it
		# `QGraphicsView::paintEvent` reads address 4 in every normal-board crash dump (lev, 7 since 12-26): something it dereferences first is gone.
		# Refuse a paint that nests inside another, or one over a viewport or scene whose C++ object has been deleted, and say so.
		if self.__dict__.get('_paintingNow') or not all(shiboken6.isValid(o) for o in (self.viewport(), self.scene())):
			guiLog.warning(f'view paint skipped: nested {bool(self.__dict__.get("_paintingNow"))}, viewport valid {shiboken6.isValid(self.viewport())}')
			return
		self._paintingNow = True
		try:
			self._paintScene(event)
		finally:
			self._paintingNow = False

	def _paintScene(self, event):
		frameLog = self.frameLog
		observer = self.paintObserver
		if frameLog is None and observer is None:
			super().paintEvent(event)
			return
		started = perf_counter()
		super().paintEvent(event)
		duration = perf_counter() - started
		if frameLog is not None:
			viewport = self.viewport()
			area = event.region().boundingRect()
			frameLog.paint(started, duration, area.width() * area.height() / max(viewport.width() * viewport.height(), 1))
		if observer is not None:
			observer(duration)

	def resizeEvent(self, event):
		super(LevitySceneView, self).resizeEvent(event)
		try:
			self.fitInView(self.base, Qt.AspectRatioMode.KeepAspectRatio)
			self.resizeDone.start()
		except AttributeError:
			pass

	def noActivity(self):
		self.graphicsScene.clearSelection()
		self.graphicsScene.clearFocus()
		self.setCursor(Qt.BlankCursor)


class PluginsMenu(QMenu):

	def __init__(self, parent):
		super(PluginsMenu, self).__init__(parent)
		self.setTitle('Plugins')
		# name -> (submenu, status_action, toggle_action, restart_action)
		self._plugin_actions: dict = {}
		self.buildItems()
		self.aboutToShow.connect(self.refresh_toggles)
		# The running flag can change after the menu opens (e.g. Govee's BLE
		# scanner connects asynchronously, or a start/stop command completes),
		# so refresh on a timer while the menu is visible - not just on show.
		self._refresh_timer = QTimer(self)
		self._refresh_timer.setInterval(500)
		self._refresh_timer.timeout.connect(self.refresh_toggles)
		self.aboutToShow.connect(self._refresh_timer.start)
		self.aboutToHide.connect(self._refresh_timer.stop)

	def _remote_connection(self):
		"""The mode=remote backend connection, or None. In live mode plugins
		run in this process and are toggled directly (the original behavior)."""
		if backend_mode() != 'remote':
			return None
		return getattr(LevityDashboard.dispatcher, 'remote', None)

	def _snapshot(self, plugin):
		"""The backend's reported state for this plugin in remote mode, else None."""
		connection = self._remote_connection()
		if connection is not None:
			return connection.plugins.get(plugin.name)
		return None

	def _is_running(self, plugin) -> bool:
		"""Effective running state. In remote mode the local plugin object is
		loaded but never started - the real state lives in the backend's
		plugin_status snapshot (connection.plugins[name].running)."""
		snap = self._snapshot(plugin)
		if snap is not None:
			return bool(snap.running)
		return bool(plugin.running)

	def _status_text(self, plugin) -> str:
		"""A non-action summary of the plugin's live/remote status shown at the
		top of its submenu - running/enabled, key count, last publish time."""
		snap = self._snapshot(plugin)
		if snap is not None:
			running = 'Running' if snap.running else 'Stopped'
			enabled = 'Enabled' if snap.enabled else 'Disabled'
			keys = f'{snap.keyCount} keys'
			parts = [running, enabled, keys]
			if snap.lastPublish is not None:
				parts.append(f'updated {snap.lastPublish.strftime("%H:%M")}')
			if snap.health in ('quiet', 'silent'):
				parts.append('overdue' if snap.health == 'quiet' else 'not publishing')
			return f'{plugin.name}: ' + ' · '.join(parts)
		# Live mode: read the local plugin directly. Use the same
		# keys()/containers/len() fallback chain plugin_status uses on the
		# wire side - a bare len(plugin) raises for any plugin with no
		# __len__ (e.g. Govee), which an over-broad except previously
		# reported as a flat '0 keys' for every such plugin, running or not.
		running = 'Running' if plugin.running else 'Stopped'
		enabled = 'Enabled' if getattr(plugin, 'enabled', True) else 'Disabled'
		keys = f'{plugin_key_count(plugin)} keys'
		parts = [running, enabled, keys]
		patrol = getattr(getattr(LevityDashboard, 'app', None), 'patrol', None)
		health = patrol.health().get(plugin.name) if patrol is not None else None
		if health in ('quiet', 'silent'):
			parts.append('overdue' if health == 'quiet' else 'not publishing')
		return f'{plugin.name}: ' + ' · '.join(parts)

	def _shown(self) -> list:
		"""The plugins that get a submenu with controls: the loaded ones, and in remote mode also the person's own that run
		in the backend and are not loaded here."""
		shown = list(LevityDashboard.plugins)
		if self._remote_connection() is not None:
			shown += [addon for addon in getattr(LevityDashboard.plugins, 'addOns', {}).values() if addon.enabled and addon.loads and addon not in shown]
		return shown

	def buildItems(self):
		for plugin in self._shown():
			sub = QMenu(plugin.name, self)

			# Non-action status header - the read-only "more info" line.
			status = QAction(self._status_text(plugin), sub)
			status.setEnabled(False)
			sub.addAction(status)

			toggle = QAction('Running', sub)
			toggle.setCheckable(True)
			toggle.setChecked(self._is_running(plugin))
			toggle.plugin = plugin
			toggle.togglePlugin = partial(self.togglePlugin, plugin)
			toggle.toggled.connect(toggle.togglePlugin)
			sub.addAction(toggle)

			restart = QAction('Restart', sub)
			restart.plugin = plugin
			restart.triggered.connect(partial(self.restartPlugin, plugin))
			sub.addAction(restart)

			self.addMenu(sub)
			self._plugin_actions[plugin.name] = (sub, status, toggle, restart)

		# Top-level bulk controls, separated from the per-plugin submenus.
		if LevityDashboard.plugins:
			self.addSeparator()
			start_all = QAction('Start all', self)
			start_all.triggered.connect(self.startAll)
			self.addAction(start_all)
			stop_all = QAction('Stop all', self)
			stop_all.triggered.connect(self.stopAll)
			self.addAction(stop_all)
			# Tracked so refresh_toggles can disable them when the remote
			# backend is unreachable (no point issuing bulk commands into
			# a dead connection). In live mode connection is None, so they
			# stay enabled and drive the local plugins directly.
			self._bulk_actions = (start_all, stop_all)
		self._buildAddOns()

	def _buildAddOns(self):
		"""What is in the person's plugins folder, on or off, with the reason when it is not used. Turning one on is the one
		place where its code gets to run, so it is a choice of its own and not part of *Start all*."""
		found = getattr(LevityDashboard.plugins, 'addOns', None)
		if not found:
			return
		menu = QMenu('My add-ons', self)
		for addon in found.values():
			sub = QMenu(addon.title, menu)
			lines = [addon.id if addon.manifest is None else ' '.join(i for i in (addon.id, addon.manifest.version, f'({addon.manifest.kind})') if i)]
			if addon.manifest is not None:
				lines += [addon.manifest.description, f'by {addon.manifest.author}' if addon.manifest.author else '']
			lines.append(addon.message)
			for line in filter(None, lines):
				info = QAction(line, sub)
				info.setEnabled(False)
				sub.addAction(info)
			switch = QAction('On' if not addon.hasCode else 'On (runs its code)', sub)
			switch.setCheckable(True)
			switch.setChecked(addon.enabled)
			switch.setEnabled(addon.enabled or addon.state == 'off')
			switch.toggled.connect(partial(self.switchAddOn, addon.id))
			sub.addAction(switch)
			menu.addMenu(sub)
		self.addSeparator()
		self.addMenu(menu)

	def switchAddOn(self, id_: str, enabled: bool):
		plugins = LevityDashboard.plugins
		try:
			plugins.enable(id_) if enabled else plugins.disable(id_)
		except Exception as e:  # noqa: BLE001 - a settings file that cannot be written must not take the menu with it
			guiLog.error(f'{id_} could not be turned {"on" if enabled else "off"}: {e}')
		# Not here: this runs inside an action the rebuild deletes.
		QTimer.singleShot(0, self.rebuild)

	def rebuild(self):
		self.clear()
		self._plugin_actions.clear()
		self.buildItems()

	@Slot()
	def refresh_toggles(self):
		connection = self._remote_connection()
		alive = connection is not None and connection.backendAlive
		for name, (sub, status, toggle, restart) in self._plugin_actions.items():
			plugin = toggle.plugin
			status.setText(self._status_text(plugin))
			toggle.setChecked(self._is_running(plugin))
			# No point issuing commands to a backend we can't reach.
			if connection is not None:
				toggle.setEnabled(alive)
				restart.setEnabled(alive)
		# Bulk controls follow the same reachability rule, but only in remote
		# mode - in live mode connection is None and they drive local plugins.
		if connection is not None:
			start_all, stop_all = self._bulk_actions
			start_all.setEnabled(alive)
			stop_all.setEnabled(alive)

	@staticmethod
	def _command_callback(name, command, response):
		if response is None:
			guiLog.warning(f'plugin command {command} for {name} got no response (backend unreachable?)')
		elif not response.get('ok', False):
			guiLog.warning(f'plugin command {command} for {name} failed: {response.get("error")}')
		# Re-sync the checkbox/header to the backend's reported state now that
		# the command has resolved - no need to wait for the next status beat
		# or for the menu to be reopened.

	def _each(self, enabled):
		"""Start (enabled=True) or stop (enabled=False) every plugin, routing
		through the wire in remote mode, local calls in live mode."""
		for name, (sub, status, toggle, restart) in self._plugin_actions.items():
			self.togglePlugin(toggle.plugin, enabled)

	@Slot()
	def startAll(self):
		self._each(True)

	@Slot()
	def stopAll(self):
		self._each(False)

	@Slot(bool)
	def togglePlugin(self, plugin, enabled):
		connection = self._remote_connection()
		if connection is not None:
			connection.send_plugin_command(
				plugin.name, 'start' if enabled else 'stop',
				partial(self._command_callback, plugin.name, 'start' if enabled else 'stop'),
			)
			return
		if enabled and not plugin.running:
			plugin.start()
		elif not enabled and plugin.running:
			plugin.stop()

	@Slot()
	def restartPlugin(self, plugin):
		connection = self._remote_connection()
		if connection is not None:
			connection.send_plugin_command(plugin.name, 'restart', partial(self._command_callback, plugin.name, 'restart'))
			return
		plugin.stop()
		plugin.start()


class InsertMenu(QMenu):
	existing = Dict[CategoryItem, QMenu | QAction]
	source = LevityDashboard.dispatcher
	items: Set[CategoryItem]
	logger = guiLog.getChild('InsertMenu')
	logger.setLevel(logging.INFO)

	rebuild_worker: Worker = None

	class SubInsertMenu(QMenu):

		if TYPE_CHECKING:
			def actions(self) -> List['InsertItemAction']: ...

		def __init__(self, *args, **kwargs):
			super(InsertMenu.SubInsertMenu, self).__init__(*args, **kwargs)
			InsertMenu.logger.debug(f'Created sub menu {self.title()}')
			self.aboutToShow.connect(self.refresh_items)

		def refresh_items(self):
			guiLog.debug(f'Refreshing items for {self.title()}')
			for action in self.actions():
				try:
					action.issue_refresh()
				except AttributeError:
					pass

	def __init__(self, parent):
		super(InsertMenu, self).__init__(parent)
		self.noItems = self.addAction('No items')
		self.existing = {}
		self.setTitle('Items')
		self.items = set(LevityDashboard.dispatcher.keys())
		self.pending: Set[CategoryItem] = set(self.items)   # built when the menu is opened: one menu and a few actions a key were ~390 menus and 1,400 actions at start-up
		self.aboutToShow.connect(self.issue_rebuild)
		connectSignal(LevityDashboard.dispatcher.new_keys_signal, self.ingest)

	def ingest(self, added_keys):
		delta = set(added_keys) - self.items
		if delta:
			self.items.update(delta)
			self.pending.update(delta)

	def buildPending(self):
		if not self.pending:
			return
		delta, self.pending = self.pending, set()
		map_ = CategoryItem.keysToDict(sorted(delta, key=str), extendedKeys=True)
		self.buildLevel(map_)

	def clearSubMenu(self, menu):
		try:
			menu.hovered_item.refresh_text()
		except AttributeError:
			pass

	def handleMenuHovered(self, action):
		try:
			self.hovered_item.refresh_text()
		except AttributeError:
			pass

		try:
			action.hoverAction()
		except AttributeError:
			pass

		self.hovered_item = action

	def issue_rebuild(self):
		self.buildPending()
		has_items = len(self.items) > 0
		self.noItems.setVisible(not has_items)

	@property
	def is_rebuilding(self) -> bool:
		return self.rebuild_worker is not None and self.rebuild_worker.status is Worker.Status.Running

	def buildLevel(self, level: Dict[CategoryAtom, CategoryItem], menu: QMenu = None):
		self.moveToThread(QApplication.instance().thread())
		InsertMenu.logger.debug(f'{self.title()} building levels')
		menu = menu or self
		if isinstance(level, dict):
			if isinstance(menu, InsertItemAction):
				name = menu.key
				parent: InsertMenu.SubInsertMenu = menu.parent()
				parent.removeAction(menu)
				title = joinCase(name.name, itemFilter=str.title)
				menu = InsertMenu.SubInsertMenu(title, parent)
			last_action = next((i for i in reversed(menu.actions()) if isinstance(i, QMenu)), None)
			for name, subLevel in sorted(level.items(), key=lambda x: str(x[0].name)):
				InsertMenu.logger.debug(f'Building sub level {name}')
				if isinstance(subLevel, dict):
					if (subMenu := self.existing.get(name, None)) is None:
						title = joinCase(name.name, itemFilter=str.title)
						self.existing[name] = subMenu = self.SubInsertMenu(title, menu)
						last_action = menu.insertMenu(last_action, subMenu)
						subMenu.setToolTipsVisible(True)
						subMenu.hovered.connect(self.handleMenuHovered)
					self.buildLevel(subLevel, subMenu)
				elif subLevel not in self.existing:
					self.existing[subLevel] = action = InsertItemAction(menu, key=subLevel)
					menu.addAction(action)

		else:
			if (action := self.existing.get(level, None)) is None:
				self.existing[level] = action = InsertItemAction(menu, key=level)
				menu.addAction(action)
		menu.adjustSize()
		InsertMenu.logger.debug(f'{self.title()} finished building levels')

	def refresh(self):
		self.buildItems()


class InsertItemAction(QAction):
	container: Union['MultiSourceContainer', 'Container']
	last_refresh: datetime = datetime.fromtimestamp(0)
	refresh_worker: Worker | None = None

	container_actions: Dict[Container, 'InsertItemAction']

	def __init__(self, parent, key, container: 'Container' = None):
		super(InsertItemAction, self).__init__(parent, 'loading...')
		self.key = key
		self.container = container or LevityDashboard.dispatcher.getContainer(key)
		try:
			self.name = self.container.title
		except ValueError:

			async def update():
				self.name = self.container.title

			self.container.getPreferredSourceContainer(self, AnySource, update)

		self.setToolTip(f'Copy key \'{str(key)}\' to clipboard')
		self.setStatusTip(self.toolTip())
		self.triggered.connect(self.toClipboard)
		if isinstance(self.container, Mapping):
			self.container_actions = {}
			self.sub_menu = QMenu(self.parent())
			copy_action = self.sub_menu.addAction('Copy key to clipboard').triggered.connect(self.toClipboard)
			self.setMenu(self.sub_menu)
			self.container_section = self.sub_menu.addSection('Sources')
			self.no_sources = self.sub_menu.addAction('No active sources')
			self.no_sources.setEnabled(False)
			self.sub_menu.aboutToShow.connect(self.refresh_items)

	def toClipboard(self):
		clip = QApplication.clipboard()
		clip.setText(str(self.key))

	def hoverAction(self):
		self.setText(str(self.key))

	def refresh_items(self):
		try:
			name = self.container.title
		except Exception:
			name = ''
		InsertMenu.logger.debug(f'Refreshing items for {name}')

		if isinstance(self.container, Mapping):
			self.no_sources.setVisible(len(self.container_actions) == 0)

		for container, action in self.container_actions.items():
			try:
				action.issue_refresh()
			except AttributeError:
				pass

	@property
	def sub_containers(self) -> None | List['Container']:
		if isinstance(self.container, Mapping):
			return [i for i in self.container.values() if getattr(i.source, 'running', True)]
		return None

	@property
	def since_last_refresh(self) -> timedelta:
		return datetime.now() - self.last_refresh

	@cached_property
	def refresh_worker(self) -> Worker:
		return Worker.create_worker(
			self.__prepare,
			on_finish=self.__complete_refresh,
			on_result=self.refresh_text,
			immortal=True,
		)

	def issue_refresh(self):
		if self.is_updating:
			InsertMenu.logger.verbose(f'Not refreshing {self.key} as it is already updating', verbosity=4)
			return
		if self.since_last_refresh <= timedelta(seconds=30):
			InsertMenu.logger.verbose(f'Not refreshing {self.key} since last refresh was {self.since_last_refresh}', verbosity=4)
			return
		threadPool.start(self.refresh_worker)
		InsertMenu.logger.verbose(f'Issued refresh for {self.key}', verbosity=4)

	@property
	def is_updating(self) -> bool:
		return self.refresh_worker is not None and self.refresh_worker.status is Worker.Status.Running

	def __complete_refresh(self):
		InsertMenu.logger.verbose(f'Completed refresh for {self.key}', verbosity=4)
		self.setVisible(True)
		self.last_refresh = datetime.now()
		self.refresh_worker = None

	def __refresh_error(self, e):
		InsertMenu.logger.error(f'Error refreshing {self.key}: {e}')
		self.setVisible(True)
		self.setText(f'Error: {e}')
		self.refresh_worker = None

	def __prepare(self):
		clearCacheAttr(self, 'value_str')
		return self.value_str

	def refresh_text(self, value_str: str = None):
		value_str = value_str or self.value_str
		InsertMenu.logger.debug(f'Refreshing {self.key}')
		self.last_refresh = datetime.now()
		if (containers := self.sub_containers) is not None:
			self.container: 'MultiSourceContainer'
			text = f'{self.name}: {value_str}'
			if len(containers) == 0:
				self.sub_menu.setVisible(False)
			menu = self.sub_menu
			menu.setTitle(text)
			for container in self.container.values():
				if container not in self.container_actions:
					self.moveToThread(QThread.currentThread())
					self.container_actions[container] = action = InsertItemAction(menu, self.key, container=container)
					InsertMenu.logger.verbose(f'adding action {container.source.name}: {self.key}', verbosity=4)
					menu.insertAction(self.no_sources, action)
		else:
			self.setEnabled(running := self.container.source.running)

			text = f'{self.container.source.name}: {value_str}'
			is_realtime = self.container.isRealtime
			if not running or not is_realtime:
				text += ' ['
				if not is_realtime:
					text += 'from forecast '
				text += f'{Time.Second(self.value.timestamp):ago}]'

			self.setText(text)
			InsertMenu.logger.debug(f'Set text for {self.key} to {text}')
			InsertMenu.logger.verbose(f'Refreshed {self.key}', verbosity=4)

	@cached_property
	def value_str(self) -> str:
		value = self.value
		return str(value)

	@property
	def value(self) -> TimeAwareValue:
		if not self.container.isRealtime:
			return self.container.nowFromTimeseries
		return self.container.realtime

	def insert(self):
		text = f'key: {self.key}'
		if not isinstance(self.container, Mapping):
			text += f'\nsource: {self.container.source.name}'
		info = QMimeData()
		info.setText(str(self.key))
		info.setData('text/plain', QByteArray(str(self.key).encode('utf-8')))
		drag = QDrag(self.parent())
		drag.setMimeData(info)
		drag.exec_(Qt.CopyAction)


_CONNECTION_STATE_COLORS = {
	'connecting':   '#e0a030',
	'connected':    '#30c060',
	'disconnected': '#d04040',
}


class BackendConnectionIndicator(QLabel):
	"""Small always-visible dot showing the mode=remote backend connection
	state (RemoteConnection.connectionStateChanged, lib/wire/remote.py) -
	green=connected, yellow=connecting/reconnecting, red=disconnected.

	Parented directly to the main window rather than the QStatusBar (hidden
	by default, and toggled for an unrelated reason - log verbosity) or the
	graphics scene (wouldn't survive a dashboard reload). Repositions via an
	event filter on the window instead of overriding its resizeEvent, since
	LevityMainWindow already conditionally defines one (non-Darwin platforms
	only, further down this class body) - adding a second unconditional
	override here would silently shadow or be shadowed by that one depending
	on definition order.

	Alongside `BackendConnectionStatusBarLabel` below - that one only shows
	when the status bar itself is visible (hidden by default), so this one
	exists specifically to always be visible regardless of that toggle.
	"""

	def __init__(self, parent: QMainWindow, connection: 'RemoteConnection'):
		super().__init__(parent)
		self.setFixedSize(14, 14)
		# Seed from the connection's already-known state rather than
		# hardcoding 'connecting': the wire thread starts connecting the
		# moment RemoteConnection is constructed (well before this widget
		# exists), so it may already be connected by now - relying solely on
		# the next *future* Signal emission would leave the indicator stuck
		# on a stale guess until the next state change, if any.
		self._applyState(connection.state)
		connection.connectionStateChanged.connect(self._applyState)
		parent.installEventFilter(self)
		self._reposition()
		self.show()
		self.raise_()

	def eventFilter(self, watched, event):
		if watched is self.parent() and event.type() == QEvent.Type.Resize:
			self._reposition()
		return super().eventFilter(watched, event)

	def _reposition(self):
		margin = 10
		parentRect = self.parent().rect()
		self.move(parentRect.width() - self.width() - margin, margin)
		self.raise_()

	def _applyState(self, state: str):
		color = _CONNECTION_STATE_COLORS.get(state, '#808080')
		self.setStyleSheet(f'background-color: {color}; border-radius: 7px;')
		self.setToolTip(f'Backend: {state}')


class BackendConnectionStatusBarLabel(QLabel):
	"""Text companion to `BackendConnectionIndicator`, added to the QStatusBar
	as a permanent widget (`addPermanentWidget` - otherwise unused anywhere in
	this codebase) so the connection state also reads out in words whenever
	the user has the status bar shown."""

	def __init__(self, parent: QMainWindow, connection: 'RemoteConnection'):
		super().__init__(parent)
		self._applyState(connection.state)
		connection.connectionStateChanged.connect(self._applyState)

	def _applyState(self, state: str):
		color = _CONNECTION_STATE_COLORS.get(state, '#808080')
		self.setText(f'Backend: {state}')
		self.setStyleSheet(f'color: {color};')


def _quickGlassWanted() -> bool:
	return os.environ.get('LEVITY_GLASS_QUICK', '').lower() not in ('', '0', 'false', 'no')


class LevityMainWindow(QMainWindow):

	def __init__(self, *args, **kwargs):
		super(LevityMainWindow, self).__init__(*args, **kwargs)

		self.__init_ui__()
		self.view = LevitySceneView(self)
		if os.environ.get('LEVITY_PAINT_GUARD'):
			from LevityDash.devtools import paint_guard
			paint_guard.install(self.view)   # names what changes the scene inside a paint: see its docstring
		self.view.postInit()
		self.buildMenu()

		self.setCentralWidget(self._wrapForCanvas(self.view))
		self._startQuickGlass()
		self._startQuickBoard()
		self._initConnectionIndicator()
		self.show()
		if self.quickBoard is not None:
			try:
				self.quickBoard.bind()   # the Quick window takes over; this window stays alive, hidden
				if getattr(self, '_quickFullscreenPending', False) and not self.quickBoard.fellBack:
					self.quickBoard.enterFullscreen()
			except Exception as error:  # noqa: BLE001 - a trial must never leave the display dark
				guiLog.error(f'quick board failed to start, the board keeps its own window: {error!r}')
				self.quickBoard.fallBack(f'bind raised {error!r}')
		# The app-wide signal only fires when the *primary* screen changes; a window moved to another
		# monitor needs its own, or its geometry and DPI stay those of the screen it started on.
		if (handle := self.windowHandle()) is not None:
			handle.screenChanged.connect(self.view.handleScreenChange)
			# A window moved to another monitor is the one thing that may rewrite a workspace's screen name.
			handle.screenChanged.connect(self._noteScreenMoved)

		if platform.system() != 'Darwin':
			self.updateMenuBar('show')

	def _wrapForCanvas(self, view):
		"""In canvas or skia mode stack the GPU layer under the (transparent, input-only) view; with `[Sky] clouds`
		the cloud sky layer goes under it instead (the view still draws the items); otherwise the view itself."""
		if not view.canvasMode:
			if getattr(view, 'cloudSky', False):
				return self._wrapForClouds(view)
			if getattr(view, 'skyDriver', False):
				self._startSkyDriver(view)  # no widget at all: the sky is the scene's background (canvas/skydriver.py)
			return view
		if view.gpuRenderer == 'skia':
			from LevityDash.lib.ui.frontends.PySide.skia.layer import SkiaSceneLayer as Layer
		else:
			from LevityDash.lib.ui.frontends.PySide.canvas.layer import CanvasSceneLayer as Layer
		holder = QWidget(self)
		grid = QGridLayout(holder)
		grid.setContentsMargins(0, 0, 0, 0)
		if view.gpuRenderer == 'canvas' and getattr(view, 'cloudSky', False):
			# One QCanvasPainterWidget draws the whole frame: the sky (ground, clouds, stars, contrails), liquid glass
			# faces, then the items. The scene finds the sky as `scene.skyLayer` (`CloudSky.bind`).
			from LevityDash.lib.ui.frontends.PySide.canvas.cloudsky import CloudSky
			self.canvasLayer = Layer(view, holder, sky=CloudSky(view, holder))
			self.skyLayer = self.canvasLayer.sky
		else:
			self.canvasLayer = Layer(view, holder)
		view.canvasLayer = self.canvasLayer
		view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
		view.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
		view.viewport().setAutoFillBackground(False)
		view.setBackgroundBrush(Qt.BrushStyle.NoBrush)
		grid.addWidget(self.canvasLayer, 0, 0)
		grid.addWidget(view, 0, 0)
		# The view paints nothing in this mode (`LevitySceneView.paintEvent` returns); its viewport updates only
		# schedule paint events that come to nothing, yet each makes QWidgetRepaintManager repaint/composite the
		# transparent widget and flush the window backing store a second time per frame (~3 ms/frame GUI CPU
		# measured steady on the home board).  Input still arrives through the view; scene changes still reach the
		# layer through `scene.changed`.
		view.setUpdatesEnabled(False)
		view.viewport().setUpdatesEnabled(False)
		self.canvasLayer.bind()
		return holder

	def _startSkyDriver(self, view):
		from LevityDash.lib.ui.frontends.PySide.canvas.skydriver import CloudSkyDriver
		self.skyDriver = CloudSkyDriver(view, self)
		self.skyDriver.bind()

	quickBoard = None

	def _startQuickBoard(self):
		"""`LEVITY_QUICK_BOARD=1`: the whole board in one Qt Quick window (canvas/quickboard.py). Off by default."""
		if os.environ.get('LEVITY_QUICK_BOARD', '').lower() in ('', '0', 'false', 'no'):
			return   # checked before the import: Qt Quick is not loaded for a board that does not use it
		from LevityDash.lib.ui.frontends.PySide.canvas import quickboard
		if not quickboard.enabled():
			return
		try:
			self.quickBoard = self.quickGlass = quickboard.QuickBoard(self, self.view)
		except Exception as error:  # noqa: BLE001 - a prototype: never take the board down
			guiLog.error(f'quick board failed, the board keeps its own window: {error!r}')
			self.quickBoard = self.quickGlass = None
			self.view.scene().quickGlass = None

	def _startQuickGlass(self):
		"""`LEVITY_GLASS_QUICK=1`: glass on a Qt Quick window under this one (canvas/glassquick.py). Off by default."""
		if not _quickGlassWanted():
			return  # checked here, so a board without it never loads Qt Quick
		from LevityDash.lib.ui.frontends.PySide.canvas import glassquick
		try:
			self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
			self.view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
			self.view.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
			self.view.viewport().setAutoFillBackground(False)
			self.view.setBackgroundBrush(Qt.BrushStyle.NoBrush)
			self.quickGlass = glassquick.QuickGlassLayer(self, self.view)
			self.quickGlass.bind()
		except Exception as error:  # noqa: BLE001 - a prototype: never take the board down
			guiLog.error(f'glass quick failed, the board keeps its own glass: {error!r}')
			self.quickGlass = None
			self.view.scene().quickGlass = None

	def _wrapForClouds(self, view):
		from LevityDash.lib.ui.frontends.PySide.canvas.cloudsky import CloudSkyLayer
		holder = QWidget(self)
		grid = QGridLayout(holder)
		grid.setContentsMargins(0, 0, 0, 0)
		self.skyLayer = CloudSkyLayer(view, holder)
		# Cards look for the sky on the scene (`bind` sets it), not the window: without this they cannot tell that the
		# GPU already draws their face, and each one paints its own CPU face on top of the glass.
		view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
		view.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
		view.viewport().setAutoFillBackground(False)
		view.setBackgroundBrush(Qt.BrushStyle.NoBrush)
		grid.addWidget(self.skyLayer, 0, 0)
		grid.addWidget(view, 0, 0)
		self.skyLayer.bind()
		return holder

	def workspaceRecord(self) -> dict:
		"""This window's screen, geometry and mode in the shape a workspace file stores them.

		Read on quit, and by the `workspace` control command. The saved screen name is kept while the window has
		not been moved: a monitor that was not attached at launch is still the one the layout asks for, and the
		fallback it opened on is not written in its place.
		"""
		from . import workspace

		screen = self.screen() or QApplication.primaryScreen()
		if screen is None:
			return {}
		geometry = workspace.Geometry.fractions(
			(self.x(), self.y(), self.width(), self.height()),
			availableRect(screen),
		)
		plan = workspace.launch()
		name = screen.name()
		if plan is not None and plan.screen is not None and not getattr(self, '_screenMoved', False):
			name = plan.screen.name
		return {'screen': name, 'geometry': geometry, 'mode': self.workspaceMode()}

	def workspaceMode(self) -> str:
		"""`kiosk`, `fullscreen` or `windowed`, as this window is now."""
		if getattr(self, '_workspaceKiosk', False):
			return 'kiosk'
		return 'fullscreen' if (self.isFullScreen() or (self.quickBoard is not None and self.quickBoard.isFullScreen())) else 'windowed'

	def _noteScreenMoved(self, *args) -> None:
		"""The window went to another monitor: only now may the workspace file's screen name change."""
		self._screenMoved = True

	def _initConnectionIndicator(self):
		# Only meaningful in mode=remote - mode=live has no backend
		# connection concept at all.
		if backend_mode() != 'remote':
			return
		connection = getattr(LevityDashboard.dispatcher, 'remote', None)
		if connection is None:
			return
		self.connectionIndicator = BackendConnectionIndicator(self, connection)
		self.connectionStatusBarLabel = BackendConnectionStatusBarLabel(self, connection)
		self.statusBar().addPermanentWidget(self.connectionStatusBarLabel)

	def updateOnlineState(self, online):
		guiLog.info(f'Online state changed to {online}')

	def __init_ui__(self):
		envFullscreen = os.getenv('LEVITY_FULLSCREEN', None)
		# Ask before getOrSet, which writes the key when it is missing - after
		# that first run every config has it and "explicit" would always be true.
		fullscreenIsExplicit = envFullscreen is not None or userConfig.has_option('Display', 'fullscreen')
		configFullscreen = userConfig.getOrSet('Display', 'fullscreen', False, getter=userConfig.getboolean)
		if envFullscreen is None:
			fullscreen = configFullscreen
		else:
			try:
				fullscreen = bool(int(envFullscreen))
			except ValueError:
				fullscreen = False

		from . import workspace

		g = self.geometry()
		# A workspace window (or `--screen-name`) is on the monitor its file names; everything else is on the
		# configured `[Display] display`, as before.
		launch = workspace.launch()
		screen: QScreen = _launchScreen(launch) or findScreen()
		guiLog.debug(f'Using screen {screen!r}')
		screenGeometry = screen.geometry()
		width = parseSize(userConfig.getOrSet('Display', 'width', '80%'), 0.8, dimension=DimensionType.width)
		height = parseSize(userConfig.getOrSet('Display', 'height', '80%'), 0.8)

		dpi = getDPI(screen)
		sizeX = screenGeometry.width()
		sizeY = screenGeometry.height()
		physicalSizeX = Length.Inch(sizeX / dpi)
		physicalSizeY = Length.Inch(sizeY / dpi)
		guiLog.debug(f'Screen size: {sizeX}px x {sizeY}px ({physicalSizeX:.3} x {physicalSizeY:.3}) {dpi=:g}')

		match width:
			case AbsoluteFloat() as w:
				width = min(w, screenGeometry.width())
			case RelativeFloat() as w:
				width = min(w * screen.availableSize().width(), screen.availableSize().width())
			case Length() as w:
				w = float(w.inch)
				width = min(w * dpi, screenGeometry.size().width())
			case _:
				width = screen.availableSize().width() * 0.8

		match height:
			case Size.Height(h, absolute=True):
				height = min(h, screenGeometry.height())
			case Size.Height(h, relative=True):
				height = min(h * screen.availableSize().height(), screen.availableSize().height())
			case Length() as h:
				h = float(h.inch)
				height = min(h * dpi, screenGeometry.size().height())
			case _:
				height = screen.availableSize().height() * 0.8

		g.setSize(QSize(round(width), round(height)))
		g.moveCenter(screen.availableGeometry().center())
		# The file's geometry wins over the size above, which is only the default it replaces.
		if launch is not None and launch.geometry is not None:
			g = QRect(*launch.geometry.pixels(availableRect(screen)))
		self.setGeometry(g)

		similarity = (g.width() / screen.availableSize().width() + g.height() / screen.availableSize().height()) / 2

		if launch is not None and launch.mode == 'kiosk':
			# Kiosk: no frame, and the screen's *geometry* rather than its available area, so nothing of the
			# desktop shows. There is no window title and no menu; the way out is closing the process.
			self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
			self.setGeometry(screen.geometry())
			self._workspaceKiosk = True
			guiLog.debug('Starting kiosk')
		elif launch is not None and launch.mode is not None:
			# The file says how the window opens, so the "this looks nearly fullscreen" heuristic is not a vote.
			if launch.mode == 'fullscreen':
				guiLog.debug('Starting fullscreen (a workspace file says so)')
				self._enterFullscreen()
			else:
				guiLog.debug(f'Starting windowed (a workspace file places it: {g.x()},{g.y()} {g.width()}x{g.height()})')
		elif shouldStartFullscreen(
			fullscreen=fullscreen,
			isExplicit=fullscreenIsExplicit,
			forcedByArgv='--fullscreen' in sys.argv,
			similarity=similarity,
		):
			guiLog.debug(f'Starting fullscreen ({fullscreen=}, {fullscreenIsExplicit=}, {similarity=:.3f})')
			self._enterFullscreen()
		else:
			guiLog.debug(f'Starting windowed ({fullscreen=}, {fullscreenIsExplicit=}, {similarity=:.3f})')

		style = '''
							QMainWindow {
								background-color: #000000;
							}
							QMenuBar {
								background-color: #2e2e2e;
								padding: 5px;
								color: #fafafa;
							}
							QMenuBar::item {
								padding: 3px 10px;
								margin: 5px;
								background-color: #2e2e2e;
								color: #fafafa;
							}
							QMenuBar::item:selected {
								background-color: #6e6e6e;
								color: #fafafa;
								border-radius: 2.5px;
							}
							QMenuBar::item:disabled {
								background-color: #2e2e2e;
								color: #aaaaaa;
							}
							QMenu {
								background-color: #2e2e2e;
								color: #fafafa;
								padding: 2.5px;
								border: 1px solid #5e5e5e;
								border-radius: 5px;
							}
							QMenu::item {
								padding: 2.5px 5px;
								margin: 1px;
								background-color: #2e2e2e;
								color: #fafafa;
							}
							QMenu::item:selected {
								background-color: #6e6e6e;
								color: #fafafa;
								border-radius: 2.5px;
							}
							QMenu::item:disabled {
								background-color: #2e2e2e;
								color: #aaaaaa;
							}
							QToolTip {
								background-color: #2e2e2e;
								color: #fafafa;
								padding: 2.5px;
								border-width: 1px;
								border-color: #5e5e5e;
								border-style: solid;
								border-radius: 10px;
								font-size: 18px;
								background-clip: border-radius;
							}''' + f'''
							QStatusBar {{
								font-family: {monospaceFont.family()};
								background: #2e2e2e;
								color: #ffffff;
								border: 1px solid #5e5e5e;
								border-radius: 5px;
							}}
							'''
		if platform.system() == 'Darwin':
			style += '''
							QMenu::item::unchecked {
								padding-left: -0.8em;
								margin-left: 0px;
							}
							QMenu::item::checked {
								padding-left: 0px;
								margin-left: 0px;
							}'''
		LevityDashboard.app.setStyleSheet(style)

		statusBarVisible = userConfig.getOrSet('QtOptions', 'status-bar', False, userConfig.getboolean)
		statusBarFont = QFont(system_default_font)
		statusBarFont.setStyleHint(QFont.Monospace)
		status_bar = self.statusBar()
		status_bar.setFont(statusBarFont)
		status_bar.setVisible(statusBarVisible)
		LevityDashboard.status_bar = status_bar

		self.setWindowTitle('LevityDash')

	def buildMenu(self):

		if platform.system() != 'Darwin':
			from LevityDash.lib.ui.frontends.PySide.Modules.Handles.Various import HoverArea
			self.menuBarHoverArea = HoverArea(
				self.view.graphicsScene.base,
				size=10,
				rect=QRect(0, 0, self.width(), 50),
				enterAction=self.showMenuBar,
				exitAction=self.hideMenuBar,
				alignment=LocationFlag.Bottom,
				position=LocationFlag.TopLeft,
				ignoredEdges=LocationFlag.Top,
				delay=userConfig.getOrSet('MenuBar', 'delay', 0.3, userConfig.getfloat)
			)
			self.menuBarHoverArea.setZValue(1000)
			self.menuBarHoverArea.setEnabled(True)
			self.bar = MenuBar(self)
			self.setMenuBar(self.bar)
		else:
			self.bar = self.menuBar()

		menubar = self.bar
		fileMenu = menubar.addMenu('&File')

		if platform.system() == 'Darwin':
			macOSConfig = QAction('&config', self)
			macOSConfig.setStatusTip('Open the config folder')
			macOSConfig.triggered.connect(self.openConfigFolder)
			fileMenu.addAction(macOSConfig)

		save = QAction('&Save', self)
		save.setShortcut('Ctrl+S')
		save.setStatusTip('Save the current dashboard')
		save.triggered.connect(self.view.graphicsScene.base.save)

		saveAs = QAction('&Save As', self)
		saveAs.setShortcut('Ctrl+Shift+S')
		saveAs.setStatusTip('Save the current dashboard as a new file')
		saveAs.triggered.connect(self.view.graphicsScene.base.saveAs)

		setAsDefault = QAction('Set Default', self)
		setAsDefault.setStatusTip('Set the current dashboard as the default dashboard')
		setAsDefault.triggered.connect(self.view.graphicsScene.base.setDefault)

		load = QAction('&Open', self)
		load.setShortcut('Ctrl+L')
		load.setStatusTip('Load a dashboard')
		load.triggered.connect(self.view.graphicsScene.base.load)

		reload = QAction('Reload', self)
		reload.setShortcut('Ctrl+R')
		reload.setStatusTip('Reload the current dashboard')
		reload.triggered.connect(self.view.graphicsScene.base.reload)

		force_reload = QAction('Force Reload', self)
		force_reload.setShortcut('Ctrl+Shift+R')
		force_reload.setStatusTip('Force reload the current dashboard')

		def force_reload_func():
			self.view.graphicsScene.base.clear()
			self.view.graphicsScene.base.reload()

		force_reload.triggered.connect(force_reload_func)

		lock = QAction('Locked (display only)', self)
		lock.setShortcut('Ctrl+Alt+L')
		lock.setCheckable(True)
		lock.setChecked(isLocked())
		lock.setStatusTip('Lock the dashboard: no editing handles, dragging or menus. Rebuilds the dashboard')

		def toggle_lock(checked: bool):
			# Locked state is baked into items when they are built, so the dashboard is rebuilt.
			setLocked(checked)
			self.view.graphicsScene.base.clear()
			self.view.graphicsScene.base.reload()

		lock.triggered.connect(toggle_lock)
		self.addAction(lock)

		refresh = QAction('Refresh', self)
		refresh.setShortcut('Alt+R')
		refresh.setStatusTip('Refresh the current dashboard')
		refresh.triggered.connect(self.view.refresh)

		printState = QAction('Print State', self)
		printState.setShortcut('Ctrl+P')
		printState.setStatusTip('Print the current state of the dashboard')
		printState.triggered.connect(self.view.graphicsScene.base.contextMenu.printState)

		statusBarVisible = userConfig.getOrSet('QtOptions', 'status-bar', False, userConfig.getboolean)
		showStatusBar = QAction('Show Status Bar', self)
		showStatusBar.setShortcut('Ctrl+Shift+B')
		showStatusBar.setStatusTip('Show the status bar')
		showStatusBar.setCheckable(True)
		showStatusBar.setChecked(statusBarVisible)

		def toggle_status_bar(*args):
			self.statusBar().setVisible(showStatusBar.isChecked())

		showStatusBar.triggered.connect(toggle_status_bar)

		fullscreen = QAction('&Fullscreen', self)
		fullscreen.setShortcut('Ctrl+F')
		fullscreen.setStatusTip('Toggle fullscreen')
		fullscreen.triggered.connect(self.toggleFullScreen)

		from LevityDash.lib.ui.frontends.PySide.Modules.Menus import DashboardTemplates

		fileConfigAction = QAction('Open Config Folder', self)
		fileConfigAction.setStatusTip('Open the config folder')
		fileConfigAction.setShortcut('Alt+C')
		fileConfigAction.triggered.connect(self.openConfigFolder)

		clear = QAction('Clear', self)
		clear.setStatusTip('Clear the current dashboard')
		clear.setShortcut('Ctrl+Alt+C')
		clear.triggered.connect(self.view.graphicsScene.base.clear)

		quitAct = QAction('Quit', self)
		quitAct.setStatusTip('Quit the application')
		quitAct.setShortcut('Ctrl+Q')
		quitAct.triggered.connect(QApplication.instance().quit)

		fileMenu.addAction(save)
		fileMenu.addAction(saveAs)
		fileMenu.addAction(load)
		fileMenu.addMenu(DashboardTemplates(self))
		fileMenu.addSeparator()
		fileMenu.addAction(fullscreen)
		fileMenu.addAction(fileConfigAction)
		fileMenu.addAction(quitAct)

		dashboardMenu = menubar.addMenu("Dashboard")
		dashboardMenu.addAction(setAsDefault)
		dashboardMenu.addAction(reload)
		dashboardMenu.addAction(force_reload)
		dashboardMenu.addAction(lock)
		dashboardMenu.addAction(refresh)
		dashboardMenu.addAction(clear)
		dashboardMenu.addAction(printState)
		dashboardMenu.addAction(showStatusBar)
		dashboardMenu.addMenu(ThemeMenu(self, self.view.graphicsScene.base))
		dashboardMenu.addMenu(DensityMenu(self, self.view.graphicsScene.base))

		clearCacheAction = QAction('Clear Pixmap Cache', self)
		clearCacheAction.setStatusTip('Clear the cache')
		clearCacheAction.triggered.connect(QPixmapCache.clear)
		dashboardMenu.addAction(clearCacheAction)

		refresh_all_sizegroups = QAction('Refresh All SizeGroups', self)
		refresh_all_sizegroups.triggered.connect(SizeGroup.rebucket_and_update_all)
		dashboardMenu.addAction(refresh_all_sizegroups)

		plugins = PluginsMenu(self)
		self.bar.addMenu(plugins)

		insertMenu = InsertMenu(self)
		self.bar.addMenu(insertMenu)

		logsMenu = menubar.addMenu('&Logs')

		openLogAction = QAction('Open Log', self)
		openLogAction.setStatusTip('Open the current log file')
		openLogAction.triggered.connect(self.openLogFile)
		logsMenu.addAction(openLogAction)

		fileLogAction = QAction('Open Log Folder', self)
		fileLogAction.setStatusTip('Open the log folder')
		fileLogAction.setShortcut('Alt+L')
		fileLogAction.triggered.connect(self.openLogFolder)
		logsMenu.addAction(fileLogAction)

		submitLogsMenu = QMenu('Submit Logs', self)
		submitLogsMenu.setStatusTip('Submit the logs to the developer')
		showLogBundle = QAction('Create Zip Bundle', self)
		showLogBundle.setStatusTip('Create a zipfile containing the logs')
		showLogBundle.triggered.connect(lambda: self.submitLogs('openFolder'))
		submitLogsMenu.addAction(showLogBundle)

		submitLogs = QAction('Email logs', self)
		submitLogs.setStatusTip('Create an email containing the logs to send to the developer')
		submitLogs.triggered.connect(lambda: self.submitLogs('email'))
		submitLogsMenu.addAction(submitLogs)
		logsMenu.addMenu(submitLogsMenu)

		logsMenu.addSeparator()
		logsMenu.addMenu(self._levelMenu('Log Level', 'log', 'Detail written to the log file and the console'))
		logsMenu.addMenu(self._levelMenu('Status Bar Level', 'status-bar', 'Detail shown in the status bar'))

		raiseException = QAction('Test Raise Exception', self)
		raiseException.setStatusTip('Test raising an exception for log capture')
		raiseException.triggered.connect(lambda: exec('raise Exception("Raised Test Exception")'))
		logsMenu.addAction(raiseException)

	def _levelMenu(self, title: str, target: str, tip: str) -> QMenu:
		"""A radio list of log levels. Takes effect at once, lasts until restart."""
		from LevityDash.lib.log import _LevityLogger
		menu = QMenu(title, self)
		menu.setStatusTip(tip)
		group = QActionGroup(menu)
		group.setExclusive(True)
		for name, level in _LevityLogger.RUNTIME_LEVELS:
			action = QAction(name, menu)
			action.setCheckable(True)
			action.setActionGroup(group)
			action.triggered.connect(lambda _=False, level=level: _LevityLogger.setRuntimeLevel(target, level))
			menu.addAction(action)

		def showCurrent():
			# The configured level may sit between two names; check the nearest one at or above it.
			current = _LevityLogger.runtimeLevel(target)
			nearest = min(_LevityLogger.RUNTIME_LEVELS, key=lambda item: (item[1] < current, abs(item[1] - current)))
			for action in menu.actions():
				action.setChecked(action.text() == nearest[0])

		menu.aboutToShow.connect(showCurrent)
		showCurrent()
		return menu

	def _enterFullscreen(self) -> None:
		"""`showFullScreen`, except with the Qt Quick glass layer (`LEVITY_GLASS_QUICK=1`): macOS puts a native full-screen window in
		a Space of its own, and the Quick window under it cannot follow it there (lev showed only the wallpaper). The window
		covers the screen as kiosk mode does instead, in the Space it is in."""
		if self.quickBoard is not None:
			self.quickBoard.enterFullscreen()
			return
		if os.environ.get('LEVITY_QUICK_BOARD', '').lower() not in ('', '0', 'false', 'no'):
			self._quickFullscreenPending = True   # the Quick board does not exist yet: it goes full screen itself once it is bound
			return
		if _quickGlassWanted():
			from LevityDash.lib.ui.frontends.PySide.canvas import glassquick
			screen = self.screen() or QApplication.primaryScreen()
			self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
			self.setGeometry(screen.geometry())
			self._quickFullscreen = True
			glassquick.hideMenuBarAndDock()
			return
		self.showFullScreen()

	def toggleFullScreen(self):
		if self.quickBoard is not None:
			self.quickBoard.toggleFullScreen()
			return
		if getattr(self, '_quickFullscreen', False):
			return  # covering the screen, not native full screen: there is nothing to toggle back from
		if self.isFullScreen():
			self.showNormal()
		else:
			self.showFullScreen()

	def openConfigFolder(self):
		QDesktopServices.openUrl(QUrl.fromLocalFile(Path(LevityDashboard.paths.config).as_posix()))

	def openLogFile(self):
		guiLog.openLog()

	def openLogFolder(self):
		from LevityDash import __dirs__
		QDesktopServices.openUrl(QUrl.fromLocalFile(Path(__dirs__.log).as_posix()))

	def submitLogs(self, sendType=None):
		if sendType is None:
			sendType = 'openFolder'
		from LevityDash import __dirs__
		logDir = Path(__dirs__.log)

		def writeFiles(zipFile, path, relativeTo: Path = None):
			if relativeTo is None:
				relativeTo = path
			for file in path.iterdir():
				if file.is_dir():
					writeFiles(zipFile, file, relativeTo)
				else:
					zipFile.write(file, file.relative_to(relativeTo))

		tempDir = Path(__dirs__.user_cache_dir)
		tempDir.mkdir(exist_ok=True, parents=True)

		email = EmailMessage()
		email['Subject'] = 'Levity Dashboard Logs'
		email['To'] = 'logs@levitydash.app'

		zipFilePath = tempDir.joinpath('logs.zip')
		if zipFilePath.exists():
			zipFilePath.unlink()
		with ZipFile(zipFilePath, 'x') as zip:
			writeFiles(zip, logDir)

		if sendType == 'openFolder':
			webbrowser.open(zipFilePath.parent.as_uri())
			return

		_ctype, encoding = mimetypes.guess_type(zipFilePath.as_posix())
		if _ctype is None or encoding is not None:
			_ctype = 'application/octet-stream'
		maintype, subtype = _ctype.split('/', 1)

		with open(zipFilePath, 'rb') as zipFile:
			email.add_attachment(zipFile.read(), maintype=maintype, subtype=subtype, filename='logs.zip')

		with NamedTemporaryFile(mode='w', suffix='.eml') as f:
			gen = Generator(f)
			gen.flatten(email)
			webbrowser.open(Path(f.name).as_uri())

	if platform.system() != 'Darwin':

		@property
		def menu_bar_height(self) -> int | float:
			return self.bar.sizeHint().height()

		def showMenuBar(self):
			height = self.menu_bar_height
			self.bar.setFixedHeight(height)
			self.menuBarHoverArea.setPos(0, height)

		def hideMenuBar(self):
			self.bar.setFixedHeight(0)
			self.menuBarHoverArea.setPos(0, 0)

		def changeEvent(self, event: QEvent):
			super().changeEvent(event)
			self.updateMenuBar()

		def resizeEvent(self, event:PySide6.QtGui.QResizeEvent) -> None:
			self.menuBarHoverArea.size.setWidth(event.size().width())
			self.bar.setFixedWidth(event.size().width())
			super().resizeEvent(event)

		@property
		def menu_bar_state(self) -> str:
			isFullScreen = self.isFullScreen()
			accessor, default = ('fullscreen', 'hide') if isFullScreen else ('normal', 'show')
			return userConfig.get('MenuBar', accessor, fallback=default)

		def updateMenuBar(self, state=None):
			if (hba := getattr(self, 'menuBarHoverArea', None)) is None:
				return
			hba.size.setWidth(self.width())
			menubar = self.bar
			self.bar.setFixedHeight(self.menu_bar_height)
			if (state or self.menu_bar_state) == 'show':
				self.showMenuBar()
				menubar.setParent(self.view)
				self.setMenuWidget(menubar)
				hba.setEnabled(False)
			else:
				self.setMenuWidget(menubar)
				menubar.setParent(self.view)
				self.hideMenuBar()
				hba.setEnabled(True)


class ClockSignals(QObject):
	second = Signal(int)
	minute = Signal(int)
	hour = Signal(int)
	sync = Signal()

	syncInterval = timedelta(minutes=5)

	_instance: 'ClockSignals'

	def __new__(cls):
		if not hasattr(cls, '_instance'):
			cls._instance = super().__new__(cls, LevityDashboard.app)
		return cls._instance

	def __init__(self):
		super().__init__(LevityDashboard.app)
		self.init_timers()

	def init_timers(self):
		self._secondTimer = QTimer(self)
		self._secondTimer.setTimerType(Qt.PreciseTimer)
		self._secondTimer.setInterval(1000)
		self._secondTimer.timeout.connect(self._emitSecond)

		self._minuteTimer = QTimer(self)
		self._minuteTimer.setInterval(60000)
		self._minuteTimer.timeout.connect(self._emitMinute)
		self._hourTimer = QTimer(self)
		self._hourTimer.setInterval(3600000)
		self._hourTimer.timeout.connect(self._emitHour)

		self._syncTimers()

		# Ensures that the timers are synced to the current time every six hours
		self._syncTimer = QTimer(self)
		self._syncTimer.timeout.connect(self._syncTimers)
		self._syncTimer.setInterval(1000 * 60 * 5)
		self._syncTimer.setTimerType(Qt.VeryCoarseTimer)
		self._syncTimer.setSingleShot(False)
		self._syncTimer.start()

	def _startSeconds(self):
		self._emitSecond()
		self._secondTimer.setSingleShot(False)
		self._secondTimer.start()
		guiLog.verbose('Second timer started', verbosity=4)

	def _startMinutes(self):
		self._emitMinute()
		self._minuteTimer.setSingleShot(False)
		self._minuteTimer.start()
		guiLog.verbose('Minute timer started', verbosity=4)

	def _startHours(self):
		self._emitHour()
		self._hourTimer.setSingleShot(False)
		self._hourTimer.start()
		guiLog.verbose('Hour timer started', verbosity=4)

	@Slot()
	def _emitSecond(self):
		# now = datetime.now()
		# diff = now.replace(second=now.second + 1, microsecond=0) - now
		self.second.emit(datetime.now().second)

	@Slot()
	def _emitMinute(self):
		minute = datetime.now().minute
		guiLog.verbose(f'Minute timer emitted with value {minute}', verbosity=5)
		self.minute.emit(minute)

	@Slot()
	def _emitHour(self):
		hour = datetime.now().hour
		guiLog.verbose(f'Hour timer emitted with value {hour}', verbosity=5)
		self.hour.emit(hour)

	@Slot()
	def _syncTimers(self):
		"""Synchronizes the timers to the current time."""
		guiLog.verbose(f'Syncing timers', verbosity=2)

		self.sync.emit()

		self._secondTimer.stop()
		self._minuteTimer.stop()
		self._hourTimer.stop()

		now = datetime.now()

		# Offset the timers by 500ms to ensure that refresh actions happen after the time change
		# otherwise, the time will be announced
		timerOffset = 500

		timeToNextSecond = round((now.replace(second=now.second, microsecond=0) + timedelta(seconds=1) - now).total_seconds() * 1000)
		self._secondTimer.singleShot(timeToNextSecond + timerOffset, self._startSeconds)

		timeToNextMinute = round((now.replace(minute=now.minute, second=0, microsecond=0) + timedelta(minutes=1) - now).total_seconds() * 1000)
		guiLog.verbose(f'Time to next minute: {timeToNextMinute / 1000} seconds', verbosity=5)
		self._minuteTimer.singleShot(timeToNextMinute + timerOffset, self._startMinutes)

		timeToNextHour = round((now.replace(hour=now.hour, minute=0, second=0, microsecond=0) + timedelta(hours=1) - now).total_seconds() * 1000)
		guiLog.verbose(f'Time to next hour: {timeToNextHour / 1000} seconds', verbosity=5)
		self._hourTimer.singleShot(timeToNextHour + timerOffset, self._startHours)


LevityDashboard.clock = ClockSignals()


class LoadingSplash(QSplashScreen):
	def __init__(self, parent=None):
		super().__init__(parent)
		self.setPixmap(QPixmap(str((LevityDashboard.paths.resources / 'ui-elements' / 'icon512.png').absolute())))
		# self.setWindowFlags(Qt.SplashScreen | Qt.FramelessWindowHint)
		# self.setAttribute(Qt.WA_TranslucentBackground)
		# self.setMask(self.pixmap().mask())
		self.show()

	# 	self.__initTimers()
	#
	# def __initTimers(self):
	# 	self.__hideTimer = QTimer()
	# 	self.__hideTimer.setSingleShot(True)
	# 	self.__hideTimer.timeout.connect(self.hide)
	#
	# 	self.__showTimer = QTimer()
	# 	self.__showTimer.setSingleShot(True)
	# 	self.__showTimer.timeout.connect(self.show)
	#
	# def show(self):
	# 	super().show()
	# 	self.__hideTimer.start(3000)
	#
	# def hide(self):
	# 	super().hide()
	# 	self.__showTimer.start(1000)

# LevityDashboard.splash = LoadingSplash()
