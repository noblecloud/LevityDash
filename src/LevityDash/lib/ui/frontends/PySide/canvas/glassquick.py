"""Live glass on Qt Quick, under the board (prototype, off by default: ``LEVITY_GLASS_QUICK=1``).

A frameless Qt Quick window (its own render thread, Metal on macOS) sits exactly under the main window and draws the ground
picture (what the CPU faces refract: the sky) and one `GlassEffect` per glass card. The board above it is transparent and no
longer paints the ground or the cards' faces. Cards tell this layer where they are the way they tell the cloud sky layer
(`drawsGlass`, `update`); it reads the rects off `scene._glassBorders`, so a card that slides or is dragged moves its lens each
frame instead of after it lands.

This is stage one: the lens is live but the card's own content is still drawn by the board, so it can trail the lens by a
frame or two (devtools/glass_quick_board.py measured that). Stage two draws the content into this scene as an image.
`LEVITY_GLASS_QUICK_DEBUG=1` logs, once, every item that overlaps a glass card from below: those end up above the glass.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QByteArray, QEvent, QModelIndex, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtQuick import QQuickImageProvider, QQuickView

from . import syncstats as _syncstats
from PySide6.QtWidgets import QGraphicsEffect, QGraphicsItem, QGraphicsPathItem

__all__ = ['QuickGlassLayer', 'enabled']

QML = Path(__file__).resolve().parents[5] / 'devtools' / 'glass_quick'


from .glassquick_mac import hideMenuBarAndDock  # noqa: E402


def rainQuality() -> int:
	"""0 resting beads only, 1 plus running drops, 2 (default) plus trails of two sizes and a second bead layer: `LEVITY_GLASS_RAIN_QUALITY`."""
	try:
		return max(0, min(2, int(os.environ.get('LEVITY_GLASS_RAIN_QUALITY', '2'))))
	except ValueError:
		return 2


def cardRain(glass) -> float:
	"""The rain on a card's pane, 0..1: `glass: {rain: auto | 0..1}` (`auto` follows the live rain rate)."""
	rain = getattr(glass, 'rain', None)
	if rain is None:
		return 0.0
	if rain == 'auto':
		from LevityDash.lib.ui.frontends.PySide.Modules.Panel import rainIntensity
		return float(rainIntensity())
	try:
		return max(0.0, min(1.0, float(rain)))
	except (TypeError, ValueError):
		return 0.0


def cardIce(glass) -> float:
	"""The frost on a card's pane, 0..1: `glass: {ice: auto | 0..1}` (`auto` is the dew/frost model's frozen share)."""
	return cardCoat(glass)[2]


def cardCoat(glass) -> tuple:
	"""What a card's pane carries, `(dew, dewFreeze, ice)` each 0..1, from `glass: {dew: auto | 0..1}` and
	`glass: {ice: auto | 0..1}` and the shared dew/frost model (`lib/ui/dewfrost.py`, `weatherfeed.dewNow`).

	`dew` is the beads (liquid, or frozen beads when `dewFreeze` is > 0: how much of them is ice), `ice` the frost the
	shader grows from the edges. Frozen dew is beads that froze, with a little frost creeping between them; hoar is
	frost only; meltwater from hoar shows as wet beads while the ice thins."""
	from LevityDash.lib.ui import weatherfeed
	iceSetting, dewSetting = getattr(glass, 'ice', None), getattr(glass, 'dew', None)
	ice = dew = freeze = 0.0
	if iceSetting not in (None, 'auto'):
		try:
			ice = max(0.0, min(1.0, float(iceSetting)))
		except (TypeError, ValueError):
			ice = 0.0
	if dewSetting not in (None, 'auto'):
		try:
			dew = max(0.0, min(1.0, float(dewSetting)))
		except (TypeError, ValueError):
			dew = 0.0
	if 'auto' not in (iceSetting, dewSetting):
		return dew, freeze, ice
	look = weatherfeed.dewNow()
	mostIce, mostDew = weatherfeed.AUTO_ICE_MOST, weatherfeed.AUTO_DEW_MOST
	if look.mode == 'frozen dew' and look.water > 0.0:
		fraction = max(0.0, min(1.0, look.ice / look.water))
		if iceSetting == 'auto':
			if dewSetting == 'auto':
				ice = max(ice, mostDew * look.ice * weatherfeed.FROZEN_DEW_FROST)
			else:
				# an `ice` card draws the frozen beads itself, with the frost creeping between them
				dew = max(dew, mostIce * look.water)
				freeze = max(freeze, fraction)
				ice = max(ice, mostIce * look.ice * weatherfeed.FROZEN_DEW_FROST)
		if dewSetting == 'auto':
			dew = max(dew, mostDew * look.water)
			freeze = max(freeze, fraction)
			ice = max(ice, mostDew * look.ice * weatherfeed.FROZEN_DEW_FROST)
	elif look.mode == 'hoar':
		if iceSetting == 'auto':
			ice = max(ice, mostIce * look.ice)
		if dewSetting == 'auto' and look.liquid > 0.0:
			dew = max(dew, mostDew * look.liquid)      # meltwater: the frost has started to turn wet
	elif look.mode == 'dew' and dewSetting == 'auto':
		dew = max(dew, mostDew * look.water)
	return dew, freeze, ice


def enabled() -> bool:
	return os.environ.get('LEVITY_GLASS_QUICK', '').lower() not in ('', '0', 'false', 'no')


class _Ground(QQuickImageProvider):
	def __init__(self):
		super().__init__(QQuickImageProvider.ImageType.Image)
		self.image = QImage(2, 2, QImage.Format.Format_RGB32)
		self.image.fill(Qt.GlobalColor.black)

	def requestImage(self, id, size, requested):
		return self.image


class _Rows(QAbstractListModel):
	"""Rows of dicts for a QML Repeater. Updated in place: a plain JS array handed to a Repeater rebuilds every delegate
	(and the lens' ShaderEffectSource with it) each time it is set, which at one set per frame of a slide is what made the
	first lev trial cost 30 to 37% CPU against 12%."""

	def __init__(self, names):
		super().__init__()
		self.names = list(names)
		self.rows: list = []

	def roleNames(self):
		return {Qt.ItemDataRole.UserRole + i: QByteArray(n.encode()) for i, n in enumerate(self.names)}

	def rowCount(self, parent=QModelIndex()):
		return 0 if parent.isValid() else len(self.rows)

	def data(self, index, role=Qt.ItemDataRole.DisplayRole):
		if not index.isValid() or not (Qt.ItemDataRole.UserRole <= role < Qt.ItemDataRole.UserRole + len(self.names)):
			return None
		return self.rows[index.row()].get(self.names[role - Qt.ItemDataRole.UserRole])

	def update(self, rows: list) -> None:
		if len(rows) != len(self.rows) or [r.get('id') for r in rows] != [r.get('id') for r in self.rows]:
			self.beginResetModel()
			self.rows = rows
			self.endResetModel()
			return
		changed = [i for i, (a, b) in enumerate(zip(self.rows, rows)) if a != b]
		self.rows = rows
		for i in changed:
			self.dataChanged.emit(self.index(i), self.index(i))


#: a band's card cut with an alpha ramp where it slides behind the pinned block or off the band's end (`QuickBoard.cutFields`): mq on, mv
#: vertical, mp0..mp3 the stops of the ramp as shares of the row's clip rect
CUT_ROLES = ('mq', 'mv', 'mp0', 'mp1', 'mp2', 'mp3')
CARD_ROLES = ('id', 'cx', 'cy', 'cw', 'ch', 'cr', 'copacity', 'depth', 'dispersion', 'haze', 'tint', 'tintAmount', 'blur', 'zoom', 'shine', 'even', 'lx', 'ly', 'color', 'rain', 'rainScale', 'rainQuality', 'rainSeed', 'ice', 'iceScale', 'iceSeed', 'dew', 'dewFreeze', 'dewSun', 'dewScale', 'dewSeed', 'clipx', 'clipy', 'clipw', 'cliph', 'sdx', 'sdy', 'sdur', 'sser', *CUT_ROLES)
FACE_ROLES = ('id', 'fx', 'fy', 'fw', 'fh', 'fopacity', 'source', 'clipx', 'clipy', 'clipw', 'cliph', 'sdx', 'sdy', 'sdur', 'sser', *CUT_ROLES)


class _Faces(QQuickImageProvider):
	"""The cards' content (or a band's): one picture each, `image://faces/<id>/<revision>`."""

	def __init__(self):
		super().__init__(QQuickImageProvider.ImageType.Image)
		self.images: dict = {}

	def requestImage(self, id, size, requested):
		return self.images.get(id.split('/')[0]) or QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)


_OVERSIZE_WARNED: set = set()


def captureTooBig(effect) -> bool:
	"""True when picturing `effect`'s source would take far more than the window can show (the source's device-pixel bounds, as Qt
	will allocate them: the item and, unless it clips them, its children). One item with silly bounds (an effect's "show everything"
	clip 20,000 units wide made a 1.6 billion pixel face on lev and took the board down at 8.7 GB) then costs only its own look:
	it is pictured clipped (`clippedCapture`), and one warning names it and its bounds. Room is left for shadows and glows: three window sizes and
	1024 px more on each side, and a quarter of the pixels a window of that size would be."""
	try:
		view = effect.layer.view
		ratio = max(1.0, view.devicePixelRatioF())
		# (Qt gives the device-pixel bounds only inside `draw`, so: the logical ones through the view's own transform)
		local = effect.sourceBoundingRect(Qt.CoordinateSystem.LogicalCoordinates)
		box = view.mapFromScene(effect.target.mapToScene(local)).boundingRect()
		box = QRectF(0, 0, box.width() * ratio, box.height() * ratio)
		vw, vh = view.viewport().width() * ratio, view.viewport().height() * ratio
		if box.width() <= 3 * vw + 1024 and box.height() <= 3 * vh + 1024 and box.width() * box.height() <= 9 * vw * vh + 1_000_000:
			return False
		name = getattr(effect, 'name', '?')
		if name not in _OVERSIZE_WARNED:
			_OVERSIZE_WARNED.add(name)
			target = effect.target
			import logging
			logging.getLogger(__name__).warning(
				'Quick board: %s (%s) would be pictured at %dx%d device pixels (window %dx%d); it is pictured from its own rectangle and 128 px around it. Bounds %s, children %s.',
				name, type(target).__name__, box.width(), box.height(), vw, vh, target.boundingRect().getRect(), target.childrenBoundingRect().getRect())
		return True
	except RuntimeError:
		return False


def clippedCapture(effect):
	"""The picture a card gets when `captureTooBig`: the card's own rectangle and 128 px around it, taken from `drawSource`, so whatever is
	silly about one item's bounds is cut off and the rest of the card shows. Returns (image, corner) with `corner` the image's top left in
	view pixels, or None. Only inside `draw`. `drawSource` draws in view pixels whatever the painter's transform (a translate on our painter
	is ignored), so the image runs from the view's origin to the far corner of the region, at most the window and 512 px more, and the
	region is cut out of it."""
	try:
		view = effect.layer.view
		ratio = max(1.0, view.devicePixelRatioF())
		vp = view.viewport().rect()
		own = view.mapFromScene(effect.target.mapToScene(effect.target.boundingRect())).boundingRect().adjusted(-128, -128, 128, 128)
		region = own.intersected(QRect(0, 0, vp.width() + 512, vp.height() + 512))
		if region.isEmpty():
			return None
		image = QImage(max(1, round((region.right() + 1) * ratio)), max(1, round((region.bottom() + 1) * ratio)), QImage.Format.Format_ARGB32_Premultiplied)
		image.setDevicePixelRatio(ratio)   # as the viewport's own device: drawing in view pixels lands on ratio x as many image pixels
		image.fill(0)
		painter = QPainter(image)
		try:
			effect.drawSource(painter)
		finally:
			painter.end()
		cut = image.copy(round(region.x() * ratio), round(region.y() * ratio), round(region.width() * ratio), round(region.height() * ratio))
		cut.setDevicePixelRatio(1.0)
		return cut, region.topLeft()
	except RuntimeError:
		return None


class _Capture(QGraphicsEffect):
	"""Stage two: sits on a glass card (or the band holding it) and, instead of drawing it on the board, hands its picture
	to the Quick layer. Qt caches the source picture until the item's content changes, so a card that only moves is not
	painted again; one that animates is, every frame, which is what a rolling odometer costs today as well."""

	def __init__(self, layer, target, name):
		super().__init__()
		self.layer, self.target, self.name = layer, target, name

	def draw(self, painter):
		try:
			viewport = self.layer.view.viewport()
			if painter.device() is not viewport:
				return  # a grab or a render at another scale: the Quick layer's own picture stands in for the card
			if captureTooBig(self):
				got = clippedCapture(self)
				if got is not None:
					ratio = max(1.0, self.layer.view.devicePixelRatioF())
					self.layer.captured(self, got[0], QPoint(round(got[1].x() * ratio), round(got[1].y() * ratio)))
				return
			offset = QPoint()
			pixmap = self.sourcePixmap(Qt.CoordinateSystem.DeviceCoordinates, offset, QGraphicsEffect.PixmapPadMode.NoPad)
			if pixmap.isNull():
				return
			self.layer.captured(self, pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied), offset)
		except RuntimeError:
			pass


class QuickGlassLayer(QObject):
	"""Set as ``scene.skyLayer``-style glass layer by `LevityMainWindow._wrapForQuick`; see the module docstring."""

	paintsBackground = False
	qmlFile = 'layer.qml'
	captureClass = None   # set after _Capture is defined; the board layer swaps in its own

	def __init__(self, window, view):
		super().__init__(window)
		self.window = window
		self.view = view
		self._cards: list = []
		self._lastKey = None
		self._skyKey = None
		self._debugged = False
		self.ground = _Ground()
		self.facesProvider = _Faces()
		self.cardRows, self.faceRows = _Rows(CARD_ROLES), _Rows(FACE_ROLES)
		self._effects: dict = {}   # target item -> _Capture
		self._faces: dict = {}     # name -> [revision, rel x, rel y, w, h, target]
		self.quick = self.makeQuickView()
		self.quick.setFlags(self.quickFlags())
		self.quick.engine().addImageProvider('ground', self.ground)
		self.quick.engine().addImageProvider('faces', self.facesProvider)
		self.quick.engine().addImportPath(str(QML))
		self.quick.rootContext().setContextProperty('cardRows', self.cardRows)
		self.quick.rootContext().setContextProperty('faceRows', self.faceRows)
		if self.quick.rootContext().contextProperty('tileRows') is None:
			self.tileRows = _Rows(('id', 'tx', 'ty', 'tw', 'th', 'source'))
			self.quick.rootContext().setContextProperty('tileRows', self.tileRows)
			self.textRows = _Rows(('id', 'cx', 'cy', 'cw', 'ch', 'alpha', 'm11', 'm12', 'm21', 'm22', 'dx', 'dy', 'color', 'svg'))
			self.quick.rootContext().setContextProperty('textRows', self.textRows)
		if self.quick.rootContext().contextProperty('layerRows') is None:
			self.layerRows = _Rows(('id', 'lx', 'ly', 'lw', 'lh', 'lopacity', 'source', 'clipx', 'clipy', 'clipw', 'cliph'))
			self.quick.rootContext().setContextProperty('layerRows', self.layerRows)
			self.quick.rootContext().setContextProperty('thermalRows', _Rows(('id',)))
		self.quick.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
		self.quick.setSource(QUrl.fromLocalFile(str(QML / self.qmlFile)))
		self.root = self.quick.rootObject()
		if self.root is None:
			raise RuntimeError('glass quick: layer.qml failed to load')
		self.placeGround()
		self.startPrecipitation()
		self.timer = QTimer(self)
		self.timer.setTimerType(Qt.TimerType.PreciseTimer)
		self.timer.timeout.connect(self.sync)
		self.timer.start(100)   # a safety net: cards say when they move (`update`), this catches what they do not
		self._pending = False
		window.installEventFilter(self)

	def makeQuickView(self):
		return QQuickView()

	@staticmethod
	def quickFlags():
		return Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus

	# -- the layer protocol cards use (`Border.glassHeld`, `drawsGlass`, `update`) --

	def bind(self) -> None:
		scene = self.view.scene()
		scene.quickGlass = self
		self.place()
		self.quick.show()
		self.place()
		self.window.raise_()

	def drawsGlass(self, glass) -> bool:
		return glass is not None and getattr(glass, 'style', None) == 'liquid'

	def update(self, *args) -> None:
		if _syncstats.ON:
			import sys
			f1, f2 = sys._getframe(1), sys._getframe(2)
			_syncstats.note('sync-asked-by', f'{f1.f_code.co_name}<{f2.f_code.co_name}:{f2.f_lineno}' + ('' if not self._pending else ' (already pending)'))
		if not self._pending:   # one sync per event-loop turn however many cards moved
			self._pending = True
			QTimer.singleShot(0, self._syncNow)

	def _syncNow(self) -> None:
		self._pending = False
		self.sync()

	def skyOffChanged(self, off: bool) -> None:
		self._skyKey = None

	# -- window --

	def place(self) -> None:
		"""Cover the view exactly, in global coordinates."""
		rect = self.view.viewport().rect()
		top = self.view.viewport().mapToGlobal(rect.topLeft())
		self.quick.setGeometry(top.x(), top.y(), rect.width(), rect.height())

	def eventFilter(self, obj, event):
		try:
			return self._filter(event)
		except RuntimeError:  # the Quick window is gone (shutdown)
			return False

	def _filter(self, event):
		kind = event.type()
		if kind in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.WindowStateChange):
			QTimer.singleShot(0, self.place)
		elif kind == QEvent.Type.Hide:
			self.quick.hide()
		if kind == QEvent.Type.Show:
			self.quick.show()
			QTimer.singleShot(0, self.window.raise_)
		return False

	# -- ground picture --

	def sceneRectInView(self) -> QRectF:
		scene = self.view.scene()
		return QRectF(self.view.mapFromScene(scene.sceneRect()).boundingRect())

	def startPrecipitation(self) -> None:
		"""Rain and snow behind the cards (`[Sky] precipitation`): the weather is looked at every few seconds, the fall itself is the GPU's."""
		from LevityDash.lib.ui import weatherfeed
		self.root.setProperty('keepPanes', os.environ.get('LEVITY_GLASS_KEEP', '').lower() not in ('', '0', 'false', 'no'))
		self._precipitation = weatherfeed.setting()
		self._precipitationTimer = None
		if not self._precipitation:
			return
		self.root.setProperty('precipQuality', weatherfeed.quality())
		self._precipitationTimer = QTimer(self)
		self._precipitationTimer.setInterval(5000)
		self._precipitationTimer.timeout.connect(self.syncPrecipitation)
		self._precipitationTimer.start()
		self.syncPrecipitation()

	def syncPrecipitation(self) -> None:
		from LevityDash.lib import light
		from LevityDash.lib.ui import weatherfeed
		try:
			now = weatherfeed.precipitationNow(self._precipitation)
		except Exception:  # noqa: BLE001 - in a timer it would only reach stderr; what falls stays as it is
			if not getattr(self, '_precipitationFailed', False):
				self._precipitationFailed = True
				from LevityDash.lib.log import LevityLogger
				LevityLogger.getChild('weatherFeed').warning('the falling rain and snow could not be brought up to date', exc_info=True)
			return
		for name, value in (('precipAmount', now.amount), ('precipSnow', now.snow), ('precipWind', now.wind), ('precipDry', now.dry), ('precipHeft', now.heft)):
			# what falls keeps its kind and slant while it stops
			if now.amount > 0 or name == 'precipAmount':
				self.root.setProperty(name, value)
		if now.amount > 0:
			sky = light.sky()
			# whatever falls comes out of a cloud, so most of its light is the cloud's grey even while the sun is low and orange
			self.root.setProperty('skyLight', QColor.fromRgbF(*(0.25 * (a + b) / 2 + 0.75 * c for a, b, c in zip(sky.key, sky.ambient, light.OVERCAST_KEY))))
			self.root.setProperty('skyNight', 1.0 - sky.level)

	def placeGround(self) -> None:
		"""The ground picture is of the scene; the view may show it letterboxed or offset, and the cards are placed in view
		pixels, so the picture has to sit where the scene is, not be stretched over the whole viewport."""
		r = self.sceneRectInView()
		for name, value in (('skyX', r.x()), ('skyY', r.y()), ('skyW', r.width()), ('skyH', r.height())):
			self.root.setProperty(name, value)

	def syncGround(self) -> None:
		scene = self.view.scene()
		scale = max(1.0, self.view.devicePixelRatioF())
		key = (getattr(scene, 'groundVersion', 0), getattr(scene, '_skyGeneration', 0), scale, scene.sceneRect().getRect(), int(time.monotonic() // 5))  # also every 5 s: stars and trails move
		if key == self._skyKey:
			return
		self._skyKey = key
		started = time.perf_counter()
		rect = scene.sceneRect()
		image = QImage(max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale)), QImage.Format.Format_RGB32)
		image.fill(Qt.GlobalColor.black)
		painter = QPainter(image)
		painter.scale(scale, scale)
		painter.translate(-rect.topLeft())
		scene._quickCapture = True
		try:
			scene.drawBackground(painter, rect)  # what the board would have painted: sky, clouds, stars, trails
		finally:
			scene._quickCapture = False
			painter.end()
		self.ground.image = image
		w, h = image.width(), image.height()
		self.root.setProperty('skyRev', int(self.root.property('skyRev')) + 1)
		self.placeGround()
		if os.environ.get('LEVITY_GLASS_QUICK_DEBUG'):
			print(f'[glass-quick] ground {w}x{h} {(time.perf_counter() - started) * 1000:.0f} ms', flush=True)

	# -- card content (stage two) --

	@staticmethod
	def _target(border):
		"""What is captured for a glass card: the band holding it (a band moves as one unit), else the card itself."""
		panel = border.parentItem()
		item = panel
		while item is not None:
			if type(item).__name__ == 'Band':
				return item
			item = item.parentItem()
		return panel

	def extraTargets(self) -> list:
		return []

	def slideCard(self, border) -> bool:
		"""Whether ``border``'s card is on its way in or out in a step the board moves itself (its row is wanted though it is out of sight now)."""
		return False

	def adopt(self, cards) -> None:
		wanted = {}
		for card in cards:
			target = self._target(card['_border'])
			if target is not None:
				wanted[id(target)] = target
		for target in self.extraTargets():
			wanted[id(target)] = target
		for key, target in wanted.items():
			if key not in self._effects:
				effect = (self.captureClass or _Capture)(self, target, f't{key}')
				self._effects[key] = effect
				target.setGraphicsEffect(effect)
				target.update()
		for key in [k for k in self._effects if k not in wanted]:
			effect = self._effects.pop(key)
			self._faces.pop(effect.name, None)
			try:
				effect.target.setGraphicsEffect(None)
			except RuntimeError:
				pass

	def _anchor(self, target):
		"""The view point a capture is placed from: a card's top left. A text's outline changes with its value and during a change animation, before
		the next capture is taken, so a text is held by its place in its parent and the old picture stays where it was."""
		if isinstance(target, QGraphicsPathItem):
			parent = target.parentItem()
			return self.view.mapFromScene(target.pos() if parent is None else parent.mapToScene(target.pos()))
		return self.view.mapFromScene(target.mapToScene(target.boundingRect().topLeft()))

	def captured(self, effect, image, offset) -> None:
		ratio = max(1.0, self.view.devicePixelRatioF())
		image.setDevicePixelRatio(ratio)
		anchor = self._anchor(effect.target)
		self.facesProvider.images[effect.name] = image
		if os.environ.get('LEVITY_FACE_DUMP'):
			image.save(f"{os.environ['LEVITY_FACE_DUMP']}/{effect.name}.png")
		old = self._faces.get(effect.name)
		self._faces[effect.name] = [(old[0] + 1) if old else 1, offset.x() / ratio - anchor.x(), offset.y() / ratio - anchor.y(), image.width() / ratio, image.height() / ratio, effect.target]
		self._lastKey = None   # push the new revision
		self.update()

	def faceDone(self, effect) -> None:
		"""A capture of ``effect``'s target was taken (the Quick board ends a slide's stand-in pictures here)."""

	def clipOf(self, item, rect: QRectF) -> QRectF:
		"""``rect`` (view coordinates) cut by every ancestor of ``item`` that clips its children: a card half out of its band shows
		only the part the band shows, the lens and the content alike."""
		clip = QRectF(rect)
		parent = item.parentItem() if item is not None else None
		while parent is not None:
			if parent.flags() & QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape:
				clip = clip.intersected(QRectF(self.view.mapFromScene(parent.mapToScene(parent.boundingRect())).boundingRect()))
			parent = parent.parentItem()
		return clip

	def cutFields(self, item, clip: QRectF, rect: QRectF, travel=(0.0, 0.0)) -> dict:
		"""The alpha ramp of a band's card (`Band.cutWindow`): where it slides behind the pinned block or off the band's end it is cut
		in the scene's own pixels, the card's picture fading over a tenth of a card. As on the current board a card has a ramp only while it
		crosses a cut: `rect` is the card in view pixels and `travel` how far it moves, so a card at rest inside the band has none."""
		none = {'mq': False}
		cuts = self.__dict__.get('_bandCuts')
		if not cuts or item is None:
			return none
		child, cur = None, item
		while cur is not None and cur not in cuts:
			child, cur = cur, cur.parentItem()
		if cur is None or child is None or child in getattr(cur, 'pinned', ()):
			return none
		vertical, lo, hi, ramp = cuts[cur]
		view = self.view
		axis = (lambda pt: pt.y()) if vertical else (lambda pt: pt.x())
		pos = lambda v: axis(view.mapFromScene(QPointF(0.0, v) if vertical else QPointF(v, 0.0)))
		a, b, r = pos(lo), pos(hi), pos(lo + ramp) - pos(lo)
		origin, size = (clip.top(), clip.height()) if vertical else (clip.left(), clip.width())
		c0, c1 = (rect.top(), rect.bottom()) if vertical else (rect.left(), rect.right())
		d = travel[1] if vertical else travel[0]
		if size <= 0.5 or (min(c0, c0 + d) >= a - 0.5 and max(c1, c1 + d) <= b + 0.5):
			return none
		stops = [min(1.0, max(0.0, (v - origin) / size)) for v in (a, a + r, b - r, b)]
		for i in range(1, 4):
			stops[i] = max(stops[i], stops[i - 1])
		return {'mq': True, 'mv': vertical, 'mp0': stops[0], 'mp1': stops[1], 'mp2': stops[2], 'mp3': stops[3]}

	def setBandCut(self, band, window) -> None:
		"""`window` is (vertical, lo, hi, ramp) in scene pixels along the band, or None."""
		cuts = self.__dict__.setdefault('_bandCuts', {})
		if window is None:
			cuts.pop(band, None)
		elif cuts.get(band) != window:
			cuts[band] = window
			self.update()

	def faceList(self) -> list:
		out = []
		for effect in self._effects.values():
			rec = self._faces.get(effect.name)
			if rec is None:
				continue
			try:
				anchor = self._anchor(effect.target)
				box = QRectF(anchor.x() + rec[1], anchor.y() + rec[2], rec[3], rec[4])
				own = QRectF(self.view.mapFromScene(effect.target.mapToScene(effect.target.boundingRect())).boundingRect())
				opacity = effect.target.effectiveOpacity() if effect.target.isVisible() else 0.0   # a card hidden behind the pinned block (Band parks it) keeps its last picture otherwise
				if effect.target in self.extraTargets():
					own = box   # a goo text's pictures reach past its own rect
					opacity = 1.0 if getattr(effect.target, '_gooInk', False) else opacity   # the text itself is faded out while its goo pictures (which ignore that) are the letters
				clip = self.clipOf(effect.target, box.intersected(own))   # the card's own rect: a mini graph's strip is 3x wider than its card
				out.append({'id': effect.name, 'fx': box.x(), 'fy': box.y(), 'fw': rec[3], 'fh': rec[4], 'fopacity': opacity, 'source': f'image://faces/{effect.name}/{rec[0]}',
					'clipx': clip.x(), 'clipy': clip.y(), 'clipw': max(0.0, clip.width()), 'cliph': max(0.0, clip.height()), **self.cutFields(effect.target, clip, own)})
			except RuntimeError:
				continue
		return out

	# -- cards --

	def cards(self) -> list:
		scene = self.view.scene()
		out = []
		for border in list(getattr(scene, '_glassBorders', ()) or ()):
			try:
				glass = border.glassFace() if hasattr(border, 'glassFace') else getattr(border, '_glass', None)
				if border.scene() is not scene or not border.isVisible() or not self.drawsGlass(glass) or not border._glassed():
					continue
				local = border.path().boundingRect()
				rect = self.view.mapFromScene(border.mapToScene(local)).boundingRect()
				clip = QRectF(rect)
				parent = border.parentItem()
				while parent is not None:
					if parent.flags() & QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape:
						clip = clip.intersected(QRectF(self.view.mapFromScene(parent.mapToScene(parent.boundingRect())).boundingRect()))
					parent = parent.parentItem()
				if (clip.width() < 1 or clip.height() < 1) and not self.slideCard(border):
					continue
				scale = self.view.transform().m11() * border.sceneTransform().m11()
				r, g, b = (max(0.0, min(1.0, c)) for c in glass.tint)
				cr, cg, cb = (max(0.0, min(1.0, c)) for c in glass.color)
				size = round(max(0.6, min(2.0, min(rect.width(), rect.height()) / 200.0)), 2)
				dew, dewFreeze, ice = cardCoat(glass)
				dewSun = 0.0
				if dew > 0.0 or ice > 0.0:
					from LevityDash.lib.ui import weatherfeed
					cond = weatherfeed.dewNow().condition
					dewSun = round(max(0.0, min(1.0, cond.sun)), 2) if cond is not None else 0.0
				out.append({
					'id': id(border), 'cx': rect.x(), 'cy': rect.y(), 'cw': rect.width(), 'ch': rect.height(), 'cr': border.radius_px(local) * scale,
					'copacity': border.effectiveOpacity(),
					'depth': glass.depth, 'dispersion': glass.dispersion, 'haze': glass.haze,
					'tint': '#%02x%02x%02x' % (round(r * 255), round(g * 255), round(b * 255)), 'tintAmount': glass.tintAmount,
					'blur': glass.blur, 'zoom': glass.zoom, 'shine': glass.shine, 'even': glass.even, 'lx': glass.light[0], 'ly': glass.light[1],
					'color': '#%02x%02x%02x' % (round(cr * 255), round(cg * 255), round(cb * 255)),
					'rain': round(cardRain(glass), 2), 'rainScale': size,
					'rainQuality': rainQuality(), 'rainSeed': float(id(border) % 97),
					'ice': round(ice, 2), 'iceScale': size, 'iceSeed': float(id(border) % 97),
					'dew': round(dew, 2), 'dewFreeze': round(dewFreeze, 2), 'dewSun': dewSun, 'dewScale': size, 'dewSeed': float(id(border) % 97),
					'clipx': clip.x(), 'clipy': clip.y(), 'clipw': clip.width(), 'cliph': clip.height(),
					'_border': border, 'z': border.zValue(),
				})
			except RuntimeError:
				continue
		out.sort(key=lambda c: c['id'])   # a stable order, so the Repeater keeps its delegates while cards move
		return out

	def sync(self) -> None:
		try:
			self.placeGround()
			self.syncGround()
			cards = self.cards()
		except RuntimeError:  # the scene is going away
			return
		self.adopt(cards)
		faces = self.faceList()
		key = (tuple(tuple(round(v, 1) if isinstance(v, float) else v for k, v in c.items() if k != '_border') for c in cards),
		       tuple(tuple(round(v, 1) if isinstance(v, float) else v for v in f.values()) for f in faces))
		if key != self._lastKey:
			self._lastKey = key
			self.cardRows.update([{k: v for k, v in c.items() if k != '_border'} for c in cards])
			self.faceRows.update(faces)
		if cards and not self._debugged and os.environ.get('LEVITY_GLASS_QUICK_DEBUG'):
			self._debugged = True
			self.logOverlaps(cards)

	def logOverlaps(self, cards) -> None:
		"""Items that overlap a glass card and are painted below it: with this layer they show above the glass."""
		scene = self.view.scene()
		for card in cards:
			border = card['_border']
			area = border.sceneBoundingRect()
			for item in scene.items(area):
				if item is border or border.isAncestorOf(item) or item.isAncestorOf(border):
					continue
				if item.zValue() < border.zValue() or (item.zValue() == border.zValue() and scene.items(area).index(item) > scene.items(area).index(border)):
					name = type(item).__name__
					if name in ('QGraphicsPathItem', 'QGraphicsRectItem') and not item.isVisible():
						continue
					print(f'[glass-quick] below a glass card: {name} {getattr(item, "key", "")!s:.40} z={item.zValue()} (card z={border.zValue()})', flush=True)

	def grabScene(self) -> QImage:
		"""The part of this layer that is the scene (what a screenshot of the scene shows), at the layer's own scale."""
		image = self.quick.grabWindow()
		ratio = image.width() / max(1, self.quick.width())
		r = self.sceneRectInView()
		return image.copy(round(r.x() * ratio), round(r.y() * ratio), round(r.width() * ratio), round(r.height() * ratio))

	def grabAsync(self, done, timeout_ms: int = 4000, factor: float = 1.0) -> None:
		"""The window's picture without ever waiting for the render thread: ``QQuickItemGrabResult`` renders it there and tells us when
		it is ready (``QQuickWindow.grabWindow`` blocks the GUI thread until then, and on the threaded loop that can wedge the board).
		``done(image, error)`` is called once, from the GUI thread: with the picture, or with an error text after ``timeout_ms``.

		One grab at a time: a request that comes while one is on its way waits for it and gets the same picture (a 2880x1800 grab is
		20 MB, and a request every half second used to pile them up: 7 GB). ``factor`` (at most 1) shrinks the picture on the render
		thread, so a small screenshot is not read back whole; a waiting request gets the picture of the grab already running."""
		waiting = self.__dict__.setdefault('_grabWaiting', [])
		waiting.append(done)
		if self.__dict__.get('_grabActive'):
			return
		self._grabActive = True
		from PySide6.QtCore import QSize
		state = {'over': False, 'result': None}

		def finish(image, error):
			if state['over']:
				return
			state['over'] = True
			result, state['result'] = state['result'], None
			if result is not None:
				try:
					result.ready.disconnect()
				except (RuntimeError, TypeError):
					pass
			self._grabActive = False
			callbacks, self._grabWaiting = list(self._grabWaiting), []
			if image is not None:
				image = image.copy()   # ours alone: the result's own picture goes with the result
			for callback in callbacks:
				callback(image, error)
		root = self.quick.rootObject()
		if root is None or not self.quick.isExposed():
			finish(None, 'the Quick window is not showing')
			return
		ratio = self.quick.devicePixelRatio() * max(0.05, min(1.0, factor))
		result = root.grabToImage(QSize(max(1, int(root.width() * ratio)), max(1, int(root.height() * ratio))))
		if result is None:
			finish(None, 'the Quick window refused the grab')
			return
		state['result'] = result
		result.ready.connect(lambda: finish(result.image(), None))   # (the connection is cut in `finish`: it holds `result`)
		QTimer.singleShot(timeout_ms, lambda: finish(None, f'the Quick window gave no picture in {timeout_ms} ms'))

	def grab(self) -> QImage:
		"""This layer's picture, for screenshots (the board's own grab does not include it)."""
		return self.quick.grabWindow()

	def close(self) -> None:
		self.timer.stop()
		if self._precipitationTimer is not None:
			self._precipitationTimer.stop()
		for effect in list(self._effects.values()):
			try:
				effect.target.setGraphicsEffect(None)
			except RuntimeError:
				pass
		self._effects.clear()
		self.quick.close()
