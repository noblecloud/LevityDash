"""The whole board in one Qt Quick window (prototype, off by default: ``LEVITY_QUICK_BOARD=1``).

Builds on `glassquick.QuickGlassLayer`: the same Quick scene (ground picture, one `GlassEffect` per glass card, the cards' and
bands' content as pictures), but now the Qt Quick window is *the* window and the QGraphicsView is hidden, kept alive only because it
owns the layout, the data and the items. What the board paints beyond the captured cards is a grid of retained tiles
(`quickboard.qml`): `scene.changed` says which scene rects changed, only the tiles under them are painted again, and a tile whose
pixels came out the same is not uploaded again. A card that merely moves repaints nothing, and its lens, its content and the
tiles around it share one frame, so nothing trails.

Input goes the other way: the Quick window's mouse, wheel and key events are re-sent to the hidden view's viewport, which turns
them into scene events as always.

`LEVITY_QUICK_BOARD_DEBUG=1` prints, once a second, how many tiles were painted/uploaded and what the painting cost.
"""
from __future__ import annotations

import math
import os
import time

from PySide6.QtCore import QByteArray, QEvent, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent, QPainter, QWheelEvent
from PySide6.QtQuick import QQuickImageProvider, QQuickView
from PySide6.QtWidgets import QApplication, QGraphicsEffect

from .glassquick import QuickGlassLayer, _Capture, _Rows

__all__ = ['QuickBoard', 'enabled']

TILE = 384   # logical px
TILE_ROLES = ('id', 'tx', 'ty', 'tw', 'th', 'source')


def enabled() -> bool:
	return os.environ.get('LEVITY_QUICK_BOARD', '').lower() not in ('', '0', 'false', 'no')


class _Tiles(QQuickImageProvider):
	def __init__(self):
		super().__init__(QQuickImageProvider.ImageType.Image)
		self.images: dict = {}

	def requestImage(self, id, size, requested):
		return self.images.get(id.split('/')[0]) or QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)


class _FaceCapture(_Capture):
	"""Like `_Capture`, but the picture is taken during one of the board's own tile passes, and only when the card's content
	changed (Qt's `sourceChanged`), not on every pass."""

	def __init__(self, layer, target, name):
		super().__init__(layer, target, name)
		self.dirty = True

	def sourceChanged(self, flags):
		self.dirty = True

	def draw(self, painter):
		try:
			layer = self.layer
			if not layer.rendering:
				return   # a grab at another scale or anything but our tile pass: the Quick picture stands in for the card
			if not self.dirty and self.name in layer._faces:
				return
			from PySide6.QtCore import QPoint
			offset = QPoint()
			pixmap = self.sourcePixmap(Qt.CoordinateSystem.DeviceCoordinates, offset, QGraphicsEffect.PixmapPadMode.NoPad)
			if pixmap.isNull():
				return
			ratio = max(1.0, layer.view.devicePixelRatioF())
			origin = layer.tileOrigin
			shifted = QPoint(offset.x() + round(origin.x() * ratio), offset.y() + round(origin.y() * ratio))
			layer.captured(self, pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied), shifted)
			self.dirty = False
		except RuntimeError:
			pass


class _HostView(QQuickView):
	"""The visible window: draws the Quick scene and hands every input event to the hidden board view."""

	host: 'QuickBoard' = None

	def _viewport(self):
		return self.host.view.viewport() if self.host is not None else None

	def _mouse(self, event, kind):
		vp = self._viewport()
		if vp is None:
			return
		ev = QMouseEvent(kind, event.position(), event.globalPosition(), event.button(), event.buttons(), event.modifiers())
		QApplication.sendEvent(vp, ev)
		event.accept()

	def mousePressEvent(self, e): self._mouse(e, QEvent.Type.MouseButtonPress)
	def mouseReleaseEvent(self, e): self._mouse(e, QEvent.Type.MouseButtonRelease)
	def mouseMoveEvent(self, e): self._mouse(e, QEvent.Type.MouseMove)
	def mouseDoubleClickEvent(self, e): self._mouse(e, QEvent.Type.MouseButtonDblClick)

	def wheelEvent(self, e):
		vp = self._viewport()
		if vp is None:
			return
		QApplication.sendEvent(vp, QWheelEvent(e.position(), e.globalPosition(), e.pixelDelta(), e.angleDelta(), e.buttons(), e.modifiers(), e.phase(), e.inverted(), e.source()))
		e.accept()

	def _key(self, e, kind):
		if self.host is None:
			return
		target = QApplication.focusWidget() or self.host.view
		QApplication.sendEvent(target, QKeyEvent(kind, e.key(), e.modifiers(), e.text(), e.isAutoRepeat(), e.count()))
		e.accept()

	def keyPressEvent(self, e): self._key(e, QEvent.Type.KeyPress)
	def keyReleaseEvent(self, e): self._key(e, QEvent.Type.KeyRelease)

	def resizeEvent(self, e):
		super().resizeEvent(e)
		if self.host is not None:
			self.host.hostResized(e.size())

	def closeEvent(self, e):
		if self.host is not None:
			self.host.window.close()
		super().closeEvent(e)


class QuickBoard(QuickGlassLayer):
	qmlFile = 'quickboard.qml'
	captureClass = _FaceCapture

	def __init__(self, window, view):
		self.rendering = False
		self.tileOrigin = QPointF()
		self._dirtyTiles: set = set()
		self._allDirty = True
		self._tiles: dict = {}      # (tx, ty) -> [revision, QImage]
		self._stats = {'painted': 0, 'uploaded': 0, 'ms': 0.0, 'since': time.monotonic()}
		super().__init__(window, view)
		self.quick.host = self
		view.scene().changed.connect(self.sceneChanged)

	# -- window --

	def makeQuickView(self):
		self.tileRows = _Rows(TILE_ROLES)
		self.tileProvider = _Tiles()
		view = _HostView()
		view.engine().addImageProvider('tiles', self.tileProvider)
		view.rootContext().setContextProperty('tileRows', self.tileRows)
		return view

	@staticmethod
	def quickFlags():
		return Qt.WindowType.Window

	def place(self) -> None:
		pass   # the Quick window is the window; it is the main window that follows it

	def _filter(self, event):
		return False

	def bind(self) -> None:
		scene = self.view.scene()
		scene.quickGlass = self
		scene.quickBoard = self
		self.quick.resize(self.window.size())
		self.quick.show()
		self.window.hide()
		self.hostResized(self.quick.size())

	def hostResized(self, size) -> None:
		self.window.resize(size)
		vp = self.view.viewport().size()
		if vp != size:   # menu bar, frame: grow the hidden window until the viewport matches the visible one
			self.window.resize(size.width() + size.width() - vp.width(), size.height() + size.height() - vp.height())
		self._allDirty = True
		self.placeGround()
		self.update()

	# -- tiles --

	def sceneChanged(self, rects) -> None:
		if not self._tiles and not self._allDirty:
			self._allDirty = True
		for rect in rects:
			area = self.view.mapFromScene(rect).boundingRect().adjusted(-2, -2, 2, 2)
			self._markView(area)
		self.update()

	def _markView(self, area: QRect) -> None:
		vp = self.view.viewport().rect()
		area = area.intersected(vp)
		if area.isEmpty():
			return
		for ty in range(area.top() // TILE, area.bottom() // TILE + 1):
			for tx in range(area.left() // TILE, area.right() // TILE + 1):
				self._dirtyTiles.add((tx, ty))

	def renderTiles(self) -> None:
		vp = self.view.viewport().rect()
		if vp.isEmpty():
			return
		if self._allDirty:
			self._allDirty = False
			self._dirtyTiles = {(tx, ty) for ty in range(math.ceil(vp.height() / TILE)) for tx in range(math.ceil(vp.width() / TILE))}
			stale = [k for k in self._tiles if k[0] * TILE >= vp.width() or k[1] * TILE >= vp.height()]
			for k in stale:
				del self._tiles[k]
		if not self._dirtyTiles:
			return
		scene = self.view.scene()
		ratio = max(1.0, self.view.devicePixelRatioF())
		started = time.perf_counter()
		dirty, self._dirtyTiles = sorted(self._dirtyTiles), set()
		changed = False
		self.rendering = True
		try:
			for tx, ty in dirty:
				rect = QRect(tx * TILE, ty * TILE, min(TILE, vp.width() - tx * TILE), min(TILE, vp.height() - ty * TILE))
				if rect.isEmpty():
					continue
				image = QImage(math.ceil(rect.width() * ratio), math.ceil(rect.height() * ratio), QImage.Format.Format_ARGB32_Premultiplied)
				image.setDevicePixelRatio(ratio)
				image.fill(Qt.GlobalColor.transparent)
				painter = QPainter(image)
				painter.setRenderHints(self.view.renderHints())
				self.tileOrigin = QPointF(rect.topLeft())
				try:
					scene.render(painter, QRectF(0, 0, rect.width(), rect.height()), self.view.mapToScene(rect).boundingRect(), Qt.AspectRatioMode.IgnoreAspectRatio)
				finally:
					painter.end()
				self._stats['painted'] += 1
				old = self._tiles.get((tx, ty))
				if old is not None and old[1].size() == image.size() and old[1] == image:
					continue
				self._stats['uploaded'] += 1
				name = f'{tx}_{ty}'
				self.tileProvider.images[name] = image
				self._tiles[(tx, ty)] = [(old[0] + 1) if old else 1, image, rect]
				changed = True
		finally:
			self.rendering = False
		self._stats['ms'] += (time.perf_counter() - started) * 1000
		if changed:
			self.tileRows.update([
				{'id': f'{k[0]}_{k[1]}', 'tx': v[2].x(), 'ty': v[2].y(), 'tw': v[2].width(), 'th': v[2].height(), 'source': f'image://tiles/{k[0]}_{k[1]}/{v[0]}'}
				for k, v in sorted(self._tiles.items())
			])
		self._report()

	def _report(self) -> None:
		if not os.environ.get('LEVITY_QUICK_BOARD_DEBUG'):
			return
		now = time.monotonic()
		if now - self._stats['since'] >= 1.0:
			s = self._stats
			print(f"[quick-board] tiles painted {s['painted']} uploaded {s['uploaded']} in {s['ms']:.0f} ms over {now - s['since']:.1f} s", flush=True)
			s.update(painted=0, uploaded=0, ms=0.0, since=now)

	def sync(self) -> None:
		try:
			self.renderTiles()
		except RuntimeError:
			return
		super().sync()

	# -- screenshots --

	def grabScene(self) -> QImage:
		return super().grabScene()

	def close(self) -> None:
		try:
			self.view.scene().changed.disconnect(self.sceneChanged)
		except (RuntimeError, TypeError):
			pass
		super().close()
