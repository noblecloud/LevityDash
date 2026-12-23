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

from PySide6.QtCore import QByteArray, QEvent, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QImage, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen, QRegion, QWheelEvent
from PySide6.QtQuick import QQuickImageProvider, QQuickView
from PySide6.QtWidgets import QApplication, QGraphicsEffect, QGraphicsItem, QGraphicsPathItem

from .glassquick import QuickGlassLayer, _Capture, _Rows

__all__ = ['QuickBoard', 'enabled']

TILE = 384   # logical px
TILE_ROLES = ('id', 'tx', 'ty', 'tw', 'th', 'source')
_STYLE = ('depth', 'dispersion', 'haze', 'tint', 'tintAmount', 'blur', 'zoom', 'shine', 'even', 'lx', 'ly', 'color', 'cr')
TEXT_ROLES = ('id', 'cx', 'cy', 'cw', 'ch', 'alpha', 'm11', 'm12', 'm21', 'm22', 'dx', 'dy', 'color', 'svg')
_NO_CONTENTS = QGraphicsItem.GraphicsItemFlag.ItemHasNoContents
_CLIPS = QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape


def nativeText() -> bool:
	"""`LEVITY_QUICK_BOARD_TEXT=1` draws the board's plain text as GPU vector outlines (Shape) instead of in the tile and face
	pictures. Off by default: unvalidated on a real GPU (in the llvmpipe container thin strokes come out about half as strong,
	and the curve renderer drops some counters; `LEVITY_QUICK_BOARD_SHAPE=curve` picks it, geometry is the default)."""
	return os.environ.get('LEVITY_QUICK_BOARD_TEXT', '0').lower() not in ('', '0', 'false', 'no')


def pathToSvg(path: QPainterPath) -> str:
	"""A QPainterPath as an SVG path string (lines and cubic curves; every sub-path closed, as a fill does)."""
	out, i, n, open_ = [], 0, path.elementCount(), False
	while i < n:
		e = path.elementAt(i)
		if e.isMoveTo():
			if open_:
				out.append('Z')
			out.append(f'M{e.x:.3f},{e.y:.3f}')
			open_ = True
		elif e.isLineTo():
			out.append(f'L{e.x:.3f},{e.y:.3f}')
		else:   # a cubic: this element and the two data elements after it
			c1, c2 = path.elementAt(i + 1), path.elementAt(i + 2)
			out.append(f'C{e.x:.3f},{e.y:.3f} {c1.x:.3f},{c1.y:.3f} {c2.x:.3f},{c2.y:.3f}')
			i += 2
		i += 1
	if open_:
		out.append('Z')
	return ''.join(out)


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
		self._last = None

	def sourceChanged(self, flags):
		self.dirty = True
		if os.environ.get('LEVITY_QUICK_BOARD_RECTS'):
			print('[quick-board] source changed', self.name, flags, flush=True)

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
			image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
			self.dirty = False
			if self._last is not None and self._last.size() == image.size() and self._last == image and self.name in layer._faces:
				return   # drawn again with the same pixels: no new revision, no upload
			self._last = image
			layer.totals['faces_captured'] += 1
			layer.totals['face_bytes'] += image.sizeInBytes()
			layer.captured(self, image, shifted)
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
	isHost = True
	captureClass = _FaceCapture

	def __init__(self, window, view):
		self.rendering = False
		self.tileOrigin = QPointF()
		self._dirtyTiles: set = set()
		self._allDirty = True
		self._tiles: dict = {}      # (tx, ty) -> [revision, QImage]
		self._boxRegion = QRegion()
		self._boxes: list = []     # view rects of the captured cards, now and at the last sync
		self._text: dict = {}       # item -> [signature, svg]
		self._textScan = 0.0
		self._textDirty: set = set()
		self._stats = {'painted': 0, 'uploaded': 0, 'ms': 0.0, 'since': time.monotonic()}
		self.totals = {'tiles_painted': 0, 'tiles_uploaded': 0, 'tile_bytes': 0, 'faces_captured': 0, 'face_bytes': 0, 'paint_ms': 0.0, 'sync_calls': 0, 'sync_ms': 0.0}
		self.api = None
		self.sgErrors: list = []
		super().__init__(window, view)
		self.quick.host = self
		self.quick.sceneGraphInitialized.connect(self._sgReady)
		self.quick.sceneGraphError.connect(lambda err, msg: self.sgErrors.append(f'{err}: {msg}'))
		self.root.setProperty('opaque', True)
		self.root.setProperty('curveText', os.environ.get('LEVITY_QUICK_BOARD_SHAPE', 'geometry') == 'curve')
		view.scene().changed.connect(self.sceneChanged)

	@staticmethod
	def _target(border):
		"""What is captured for a glass card: the card alone (the glass layer captures the whole band, so one animating card
		repainted all of them). `LEVITY_QUICK_BOARD_FACE=band` brings the band back."""
		if os.environ.get('LEVITY_QUICK_BOARD_FACE', '') == 'band':
			return QuickGlassLayer._target(border)
		return border.parentItem()

	# -- window --

	def makeQuickView(self):
		self.tileRows = _Rows(TILE_ROLES)
		self.tileProvider = _Tiles()
		view = _HostView()
		view.engine().addImageProvider('tiles', self.tileProvider)
		view.rootContext().setContextProperty('tileRows', self.tileRows)
		self.textRows = _Rows(TEXT_ROLES)
		view.rootContext().setContextProperty('textRows', self.textRows)
		return view

	@staticmethod
	def quickFlags():
		return Qt.WindowType.Window

	def place(self) -> None:
		pass   # the Quick window is the window; it is the main window that follows it

	def _filter(self, event):
		if event.type() == QEvent.Type.Show:
			QTimer.singleShot(0, self.window.hide)   # anything that shows the board's own window again (a harness, a reopen) must not
		return False

	def bind(self) -> None:
		scene = self.view.scene()
		scene.quickGlass = self
		scene.quickBoard = self
		self.quick.setGeometry(self.window.geometry())
		self.quick.show()
		self.window.hide()
		self.hostResized(self.quick.size())

	def isFullScreen(self) -> bool:
		return self.quick.visibility() == QQuickView.Visibility.FullScreen or getattr(self, '_covering', False)

	def enterFullscreen(self) -> None:
		"""Native full screen by default; ``LEVITY_QUICK_BOARD_COVER=1`` covers the screen with a frameless window instead."""
		if os.environ.get('LEVITY_QUICK_BOARD_COVER', '').lower() not in ('', '0', 'false', 'no'):
			from .glassquick_mac import hideMenuBarAndDock
			screen = self.quick.screen()
			self.quick.setFlags(Qt.WindowType.FramelessWindowHint)
			self.quick.setGeometry(screen.geometry())
			self.quick.show()
			self._covering = True
			hideMenuBarAndDock()
		else:
			self.quick.showFullScreen()

	def toggleFullScreen(self) -> None:
		if getattr(self, '_covering', False):
			return
		if self.isFullScreen():
			self.quick.showNormal()
		else:
			self.quick.showFullScreen()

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
		if os.environ.get('LEVITY_QUICK_BOARD_RECTS'):
			for r in rects:
				print('[quick-board] changed', [round(v) for v in r.getRect()], [type(i).__name__ + ':' + str(getattr(i, 'key', '') or getattr(i, 'name', ''))[:30] for i in self.view.scene().items(r)[:4]], flush=True)
		if self._text:
			for item in self._text:
				try:
					box = item.sceneBoundingRect()
				except RuntimeError:
					continue
				if any(box.intersects(r) for r in rects):
					self._textDirty.add(item)
		for rect in rects:
			if self._insideFaces(rect):
				self.totals['changes_in_faces'] = self.totals.get('changes_in_faces', 0) + 1
				continue
			if os.environ.get('LEVITY_QUICK_BOARD_RECTS'):
				print('[quick-board] tile-dirty', [round(v) for v in rect.getRect()], [type(i).__name__ + ':' + str(getattr(i, 'key', '') or getattr(i, 'name', ''))[:24] for i in self.view.scene().items(rect)[:3]], flush=True)
			area = self.view.mapFromScene(rect).boundingRect().adjusted(-2, -2, 2, 2)
			self._markView(area)
		self.update()

	def _insideFaces(self, rect) -> bool:
		"""True when everything that changed in ``rect`` belongs to a captured card: a card that slides, or whose content animates,
		changes only its own picture, which the tiles do not contain, so repainting the tiles under it would paint the same pixels.
		A card's old place counts too (it is in the box of the last sync)."""
		targets = {id(e.target) for e in self._effects.values()}
		if not targets:
			return False
		view = self.view.mapFromScene(rect).boundingRect()
		if not self._boxRegion.contains(view):
			return False
		return not any(rect.intersects(r) for r in self._foreign(targets))

	def _foreign(self, targets) -> list:
		"""Scene rects of the items that paint into the tiles but sit over a captured card (a snapshot, a hover area, an
		overlay), refreshed once a second: `scene.items()` runs the Python `boundingRect` of every candidate, far too dear to
		ask at every change."""
		now = time.monotonic()
		cached = self.__dict__.get('_foreignCache')
		if cached is not None and now - cached[0] < 1.0:
			return cached[1]
		scene = self.view.scene()
		found, seen = [], set()
		for effect in self._effects.values():
			try:
				box = effect.target.sceneBoundingRect()
				for item in scene.items(box):
					if id(item) in seen or item.flags() & _NO_CONTENTS:
						continue
					seen.add(id(item))
					parent = item
					while parent is not None and id(parent) not in targets:
						parent = parent.parentItem()
					if parent is None:
						found.append(item.sceneBoundingRect())
			except RuntimeError:
				continue
		self._foreignCache = (now, found)
		return found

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
			for cluster in self._clusters(dirty):
				# one paint per cluster of neighbouring dirty tiles, then cut into tiles: an item as costly as the graph is
				# painted once for the cluster, not once per tile it touches
				x0, y0 = min(t[0] for t in cluster), min(t[1] for t in cluster)
				x1, y1 = max(t[0] for t in cluster), max(t[1] for t in cluster)
				block = QRect(x0 * TILE, y0 * TILE, min((x1 + 1) * TILE, vp.width()) - x0 * TILE, min((y1 + 1) * TILE, vp.height()) - y0 * TILE)
				if block.isEmpty():
					continue
				image = QImage(math.ceil(block.width() * ratio), math.ceil(block.height() * ratio), QImage.Format.Format_ARGB32_Premultiplied)
				image.setDevicePixelRatio(ratio)
				image.fill(Qt.GlobalColor.transparent)
				painter = QPainter(image)
				painter.setRenderHints(self.view.renderHints())
				self.tileOrigin = QPointF(block.topLeft())
				try:
					scene.render(painter, QRectF(0, 0, block.width(), block.height()), self.view.mapToScene(block).boundingRect(), Qt.AspectRatioMode.IgnoreAspectRatio)
				finally:
					painter.end()
				self._stats['painted'] += len(cluster)
				self.totals['tiles_painted'] += len(cluster)
				for tx, ty in cluster:
					rect = QRect(tx * TILE, ty * TILE, min(TILE, vp.width() - tx * TILE), min(TILE, vp.height() - ty * TILE))
					if rect.isEmpty():
						continue
					piece = image.copy(round((rect.x() - block.x()) * ratio), round((rect.y() - block.y()) * ratio), math.ceil(rect.width() * ratio), math.ceil(rect.height() * ratio))
					piece.setDevicePixelRatio(ratio)
					old = self._tiles.get((tx, ty))
					if old is not None and old[1].size() == piece.size() and old[1] == piece:
						continue
					self._stats['uploaded'] += 1
					self.totals['tiles_uploaded'] += 1
					self.totals['tile_bytes'] += piece.sizeInBytes()
					self.tileProvider.images[f'{tx}_{ty}'] = piece
					self._tiles[(tx, ty)] = [(old[0] + 1) if old else 1, piece, rect]
					changed = True
		finally:
			self.rendering = False
		self._stats['ms'] += (time.perf_counter() - started) * 1000
		self.totals['paint_ms'] += (time.perf_counter() - started) * 1000
		if changed:
			self.tileRows.update([
				{'id': f'{k[0]}_{k[1]}', 'tx': v[2].x(), 'ty': v[2].y(), 'tw': v[2].width(), 'th': v[2].height(), 'source': f'image://tiles/{k[0]}_{k[1]}/{v[0]}'}
				for k, v in sorted(self._tiles.items())
			])
		self._report()

	@staticmethod
	def _clusters(tiles):
		"""Groups of dirty tiles that touch (also diagonally)."""
		left, out = set(tiles), []
		while left:
			stack, group = [left.pop()], []
			while stack:
				t = stack.pop()
				group.append(t)
				for dx in (-1, 0, 1):
					for dy in (-1, 0, 1):
						n = (t[0] + dx, t[1] + dy)
						if n in left:
							left.discard(n)
							stack.append(n)
			out.append(group)
		return out

	def _report(self) -> None:
		if not os.environ.get('LEVITY_QUICK_BOARD_DEBUG'):
			return
		now = time.monotonic()
		if now - self._stats['since'] >= 1.0:
			s = self._stats
			print(f"[quick-board] tiles painted {s['painted']} uploaded {s['uploaded']} in {s['ms']:.0f} ms over {now - s['since']:.1f} s", flush=True)
			s.update(painted=0, uploaded=0, ms=0.0, since=now)

	def cards(self) -> list:
		"""The base layer's card rows, with the glass settings of each card (a dozen `glassFace()` reads, the sky's light, the
		haze) taken twice a second, not at every sync: only the place and the opacity move with a slide."""
		scene = self.view.scene()
		now = time.monotonic()
		cache = self.__dict__.setdefault('_cardStyle', {})
		out = []
		for border in list(getattr(scene, '_glassBorders', ()) or ()):
			try:
				if border.scene() is not scene or not border.isVisible():
					continue
				known = cache.get(id(border))
				if known is None or now - known[0] > 0.5:
					rows = QuickGlassLayer.cards(self)   # one full pass refreshes every card's style
					cache.clear()
					for row in rows:
						cache[row['id']] = (now, {k: v for k, v in row.items() if k in _STYLE}, row)
					return rows
				row = dict(known[2])
				local = border.path().boundingRect()
				rect = self.view.mapFromScene(border.mapToScene(local)).boundingRect()
				row.update(cx=rect.x(), cy=rect.y(), cw=rect.width(), ch=rect.height(), copacity=border.effectiveOpacity(), z=border.zValue())
				out.append(row)
			except RuntimeError:
				continue
		out.sort(key=lambda c: c['id'])
		return out

	def _sgReady(self) -> None:
		try:
			self.api = self.quick.rendererInterface().graphicsApi().name
		except Exception as error:  # noqa: BLE001
			self.api = f'unknown ({error!r})'
		print(f'[quick-board] graphics api: {self.api}', flush=True)

	def describe(self) -> dict:
		"""What the window holds right now: for the bench's report and a lev run that has to explain itself."""
		tiles = [v[1] for v in self._tiles.values()]
		faces = [self.facesProvider.images.get(n) for n in list(self.facesProvider.images)]
		return {
			'graphics_api': self.api, 'window': [self.quick.width(), self.quick.height()], 'dpr': self.quick.devicePixelRatio(),
			'tiles': len(tiles), 'tile_px': sorted({(t.width(), t.height()) for t in tiles})[:6], 'tile_mb': round(sum(t.sizeInBytes() for t in tiles) / 1e6, 1),
			'faces': len([f for f in faces if f is not None]), 'face_px': [(f.width(), f.height()) for f in faces if f is not None][:8],
			'face_mb': round(sum(f.sizeInBytes() for f in faces if f is not None) / 1e6, 1),
			'ground_px': [self.ground.image.width(), self.ground.image.height()], 'cards': len(self.cardRows.rows), 'text_rows': len(self.textRows.rows),
			'scene_graph_errors': list(self.sgErrors), 'totals': dict(self.totals),
		}

	# -- text as vector outlines --

	def scanText(self) -> None:
		"""Adopt every plain `Text` item: solid fill, no outline, no effect of its own. The board then no longer paints it
		(`ItemHasNoContents`: layout and everything else go on as before); Quick draws its outline instead."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		scene = self.view.scene()
		found = {}
		for item in scene.items():
			if not isinstance(item, Text):
				continue
			try:
				if self._plain(item):
					found[item] = True
			except RuntimeError:
				continue
		for item in [i for i in self._text if i not in found]:
			self._text.pop(item, None)
			try:
				item.setFlag(_NO_CONTENTS, False)
				item.update()
			except RuntimeError:
				pass
		for item in found:
			if item not in self._text:
				self._text[item] = [None, '']
				item.setFlag(_NO_CONTENTS, True)

	def _plain(self, item) -> bool:
		if type(item).paint is not QGraphicsPathItem.paint:
			return False   # paints something of its own (a watermark with sliver shading, ...): the board keeps drawing it
		if item.path().isEmpty() or item.pen().style() != Qt.PenStyle.NoPen or item.brush().style() != Qt.BrushStyle.SolidPattern:
			return False
		parent = item
		while parent is not None:
			effect = parent.graphicsEffect()
			if effect is not None and effect.isEnabled() and not isinstance(effect, _Capture):
				return False
			parent = parent.parentItem()
		return True

	def textList(self) -> list:
		rows = []
		vt = self.view.viewportTransform()
		vp = QRectF(self.view.viewport().rect())
		for item, rec in list(self._text.items()):
			try:
				if not item.isVisible() or not item.scene():
					continue
				alpha = item.effectiveOpacity()
				if alpha <= 0.002:
					continue
				path = item.path()
				sig = (path.elementCount(), path.boundingRect().getRect())
				if rec[0] != sig or item in self._textDirty:
					rec[0], rec[1] = sig, pathToSvg(path)
					self._textDirty.discard(item)
				t = item.sceneTransform() * vt
				clip = vp
				parent = item.parentItem()
				while parent is not None:
					if parent.flags() & _CLIPS:
						clip = clip.intersected(vt.map(parent.sceneTransform().map(parent.boundingRect())).boundingRect())
					parent = parent.parentItem()
				if clip.isEmpty():
					continue
				c = item.brush().color()
				rows.append({
					'id': id(item), 'cx': clip.x(), 'cy': clip.y(), 'cw': clip.width(), 'ch': clip.height(), 'alpha': alpha * c.alphaF(),
					'm11': t.m11(), 'm12': t.m12(), 'm21': t.m21(), 'm22': t.m22(), 'dx': t.dx(), 'dy': t.dy(),
					'color': '#%02x%02x%02x' % (c.red(), c.green(), c.blue()), 'svg': rec[1],
				})
			except RuntimeError:
				self._text.pop(item, None)
		return rows

	def syncText(self) -> None:
		now = time.monotonic()
		if now - self._textScan > 3.0:
			self._textScan = now
			self.scanText()
		self.textRows.update(self.textList())

	def faceList(self) -> list:
		out = super().faceList()
		now = [QRect(round(f['fx']), round(f['fy']), round(f['fw']), round(f['fh'])).adjusted(-3, -3, 3, 3) for f in out]
		old = getattr(self, '_prevBoxes', [])
		self._prevBoxes = now
		self._boxes = now + old
		region = QRegion()
		for box in self._boxes:
			region = region.united(QRegion(box))
		self._boxRegion = region
		return out

	def sync(self) -> None:
		started = time.perf_counter()
		try:
			self._sync()
		finally:
			self.totals['sync_calls'] += 1
			self.totals['sync_ms'] += (time.perf_counter() - started) * 1000

	def _sync(self) -> None:
		try:
			if nativeText():
				self.syncText()
			self.renderTiles()
		except RuntimeError:
			return
		super().sync()

	# -- screenshots --

	def grabScene(self) -> QImage:
		return super().grabScene()

	def close(self) -> None:
		for item in list(self._text):
			try:
				item.setFlag(_NO_CONTENTS, False)
			except RuntimeError:
				pass
		self._text.clear()
		try:
			self.view.scene().changed.disconnect(self.sceneChanged)
		except (RuntimeError, TypeError):
			pass
		super().close()
