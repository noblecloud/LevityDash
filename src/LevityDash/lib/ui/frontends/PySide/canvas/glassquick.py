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

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QImage, QPainter
from PySide6.QtQuick import QQuickImageProvider, QQuickView
from PySide6.QtWidgets import QGraphicsEffect, QGraphicsItem

__all__ = ['QuickGlassLayer', 'enabled']

QML = Path(__file__).resolve().parents[5] / 'devtools' / 'glass_quick'


def enabled() -> bool:
	return os.environ.get('LEVITY_GLASS_QUICK', '').lower() not in ('', '0', 'false', 'no')


class _Ground(QQuickImageProvider):
	def __init__(self):
		super().__init__(QQuickImageProvider.ImageType.Image)
		self.image = QImage(2, 2, QImage.Format.Format_RGB32)
		self.image.fill(Qt.GlobalColor.black)

	def requestImage(self, id, size, requested):
		return self.image


class _Faces(QQuickImageProvider):
	"""The cards' content (or a band's): one picture each, `image://faces/<id>/<revision>`."""

	def __init__(self):
		super().__init__(QQuickImageProvider.ImageType.Image)
		self.images: dict = {}

	def requestImage(self, id, size, requested):
		return self.images.get(id.split('/')[0]) or QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)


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
		self._effects: dict = {}   # target item -> _Capture
		self._faces: dict = {}     # name -> [revision, rel x, rel y, w, h, target]
		self.quick = QQuickView()
		self.quick.setFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
		self.quick.engine().addImageProvider('ground', self.ground)
		self.quick.engine().addImageProvider('faces', self.facesProvider)
		self.quick.engine().addImportPath(str(QML))
		self.quick.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
		self.quick.setSource(QUrl.fromLocalFile(str(QML / 'layer.qml')))
		self.root = self.quick.rootObject()
		if self.root is None:
			raise RuntimeError('glass quick: layer.qml failed to load')
		self.timer = QTimer(self)
		self.timer.setTimerType(Qt.TimerType.PreciseTimer)
		self.timer.timeout.connect(self.sync)
		self.timer.start(16)
		window.installEventFilter(self)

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
		QTimer.singleShot(0, self.sync)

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

	def adopt(self, cards) -> None:
		wanted = {}
		for card in cards:
			target = self._target(card['_border'])
			if target is not None:
				wanted[id(target)] = target
		for key, target in wanted.items():
			if key not in self._effects:
				effect = _Capture(self, target, f't{key}')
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

	def captured(self, effect, image, offset) -> None:
		ratio = max(1.0, self.view.devicePixelRatioF())
		image.setDevicePixelRatio(ratio)
		anchor = self.view.mapFromScene(effect.target.mapToScene(effect.target.boundingRect().topLeft()))
		self.facesProvider.images[effect.name] = image
		old = self._faces.get(effect.name)
		self._faces[effect.name] = [(old[0] + 1) if old else 1, offset.x() / ratio - anchor.x(), offset.y() / ratio - anchor.y(), image.width() / ratio, image.height() / ratio, effect.target]
		self._lastKey = None   # push the new revision

	def faceList(self) -> list:
		out = []
		for effect in self._effects.values():
			rec = self._faces.get(effect.name)
			if rec is None:
				continue
			try:
				anchor = self.view.mapFromScene(effect.target.mapToScene(effect.target.boundingRect().topLeft()))
				out.append({'id': effect.name, 'rev': rec[0], 'x': anchor.x() + rec[1], 'y': anchor.y() + rec[2], 'w': rec[3], 'h': rec[4], 'opacity': effect.target.effectiveOpacity()})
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
				if clip.width() < 1 or clip.height() < 1:
					continue
				scale = self.view.transform().m11() * border.sceneTransform().m11()
				r, g, b = (max(0.0, min(1.0, c)) for c in glass.tint)
				cr, cg, cb = (max(0.0, min(1.0, c)) for c in glass.color)
				out.append({
					'x': rect.x(), 'y': rect.y(), 'w': rect.width(), 'h': rect.height(), 'r': border.radius_px(local) * scale,
					'opacity': border.effectiveOpacity(),
					'depth': glass.depth, 'dispersion': glass.dispersion, 'haze': glass.haze,
					'tint': '#%02x%02x%02x' % (round(r * 255), round(g * 255), round(b * 255)), 'tintAmount': glass.tintAmount,
					'blur': glass.blur, 'zoom': glass.zoom, 'shine': glass.shine, 'even': glass.even, 'lx': glass.light[0], 'ly': glass.light[1],
					'color': '#%02x%02x%02x' % (round(cr * 255), round(cg * 255), round(cb * 255)),
					'_border': border, 'z': border.zValue(),
				})
			except RuntimeError:
				continue
		out.sort(key=lambda c: (c['y'], c['x']))
		return out

	def sync(self) -> None:
		try:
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
			self.root.setProperty('cards', [{k: v for k, v in c.items() if k != '_border'} for c in cards])
			self.root.setProperty('faces', faces)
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

	def grab(self) -> QImage:
		"""This layer's picture, for screenshots (the board's own grab does not include it)."""
		return self.quick.grabWindow()

	def close(self) -> None:
		self.timer.stop()
		for effect in list(self._effects.values()):
			try:
				effect.target.setGraphicsEffect(None)
			except RuntimeError:
				pass
		self._effects.clear()
		self.quick.close()
