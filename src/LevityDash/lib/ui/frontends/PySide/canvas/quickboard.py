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

import faulthandler
import math
import itertools
import logging
import os
import sys
import time
import traceback

import shiboken6
from PySide6.QtCore import QByteArray, QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QImage, QPixmap, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen, QRegion, QWheelEvent
from PySide6.QtQuick import QQuickImageProvider, QQuickView
from PySide6.QtWidgets import QApplication, QGraphicsEffect, QGraphicsItem, QGraphicsPathItem, QStyleOptionGraphicsItem

from .glassquick import CUT_ROLES, QuickGlassLayer, _Capture, _Rows, captureTooBig, clippedCapture
from .quickthermal import ThermalValues

__all__ = ['QuickBoard', 'enabled']

TILE = 384   # logical px
SPRITE_ROLES = ('id', 'sx', 'sy', 'sw', 'sh', 'sopacity', 'source', 'cols', 'rows', 'frames', 'fps', 'shown', 'cellw', 'cellh', 'offs')
LAYER_ROLES = ('id', 'lx', 'ly', 'lw', 'lh', 'lopacity', 'source', 'clipx', 'clipy', 'clipw', 'cliph', 'spin', 'pivx', 'pivy', *CUT_ROLES)
TILE_ROLES = ('id', 'tx', 'ty', 'tw', 'th', 'source')
_STYLE = ('depth', 'dispersion', 'haze', 'tint', 'tintAmount', 'blur', 'zoom', 'shine', 'even', 'lx', 'ly', 'color', 'cr')
TEXT_ROLES = ('id', 'cx', 'cy', 'cw', 'ch', 'alpha', 'm11', 'm12', 'm21', 'm22', 'dx', 'dy', 'color', 'svg')
# `scene.items` by bounding box: by shape, the default, it tests the star field's outlines (15000 points each) for 10 ms and more a call
_BY_BOX = Qt.ItemSelectionMode.IntersectsItemBoundingRect
_NO_CONTENTS = QGraphicsItem.GraphicsItemFlag.ItemHasNoContents
SLICE_MS = float(os.environ.get('LEVITY_QUICK_SLICE_MS', '25'))   # the most one sync call spends painting tile blocks before it leaves the rest to the next (0 = never)
_CLIPS = QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape


def _paintsNothing(item) -> bool:
	"""An item that is not shown (or fully clear) draws nothing: a hover area over a card is not an overlay that reaches the tiles, so a
	change under it need not repaint them (lev: every nodule frame did, ~1.5 tiles)."""
	try:
		return not QGraphicsItem.isVisible(item) or QGraphicsItem.opacity(item) <= 0.0   # (some items have a Python `opacity` of their own)
	except (RuntimeError, TypeError):
		return True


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


_SKIP_BARE = os.environ.get('LEVITY_QUICK_SKIP_BARE', '1').lower() not in ('0', 'false', 'no')   #: a repaint of a container that paints nothing itself, with nothing about it changed, is not a change
_BARE_HEAL = float(os.environ.get('LEVITY_QUICK_BARE_HEAL', '60'))   #: seconds; once in that long such a rect is repainted anyway, so a wrong guess shows for at most this long
_BARE_RESCAN = float(os.environ.get('LEVITY_QUICK_BARE_RESCAN', '60'))   #: seconds; the scan is a walk of every item, and `_isBare` checks each signature, so it only finds newly added cards
_SKIP_COVERED = os.environ.get('LEVITY_QUICK_SKIP_COVERED', '1').lower() not in ('0', 'false', 'no')
#: A Quick window that is not on screen (another Space, covered, minimised) stops working: no sync, no tile or layer pass, and the map's
#: loop holds its steps. `LEVITY_QUICK_PAUSE_HIDDEN=0` keeps it drawing always. It pauses only after the window has been exposed once and
#: has not been for `LEVITY_QUICK_PAUSE_AFTER` seconds (default 5), and resumes (one full sync) as soon as it is exposed again.
_PAUSE_HIDDEN = os.environ.get('LEVITY_QUICK_PAUSE_HIDDEN', '1').lower() not in ('0', 'false', 'no')
_PAUSE_AFTER = float(os.environ.get('LEVITY_QUICK_PAUSE_AFTER') or 5)
#: The layer's 100 ms safety-net timer (`glassquick.py`) calls `sync` ten times a second whatever happened; a sync that finds nothing to do still costs
#: the layers' rows, the card signature and the model update (lev: 12 syncs a second, 14 ms each in the map window). With this on the timer
#: skips the sync when nothing is dirty and no card or spin changed, but never for longer than `LEVITY_QUICK_TICK_MAX` seconds (default 0.25).
#: `LEVITY_QUICK_TICK_SKIP=0` restores the plain timer.
_TICK_SKIP = os.environ.get('LEVITY_QUICK_TICK_SKIP', '1').lower() not in ('0', 'false', 'no')
_TICK_MAX = float(os.environ.get('LEVITY_QUICK_TICK_MAX') or 0.25)
_WHY = bool(os.environ.get('LEVITY_QUICK_WHY'))


from . import syncstats as _stats_log   # noqa: E402


class _Log:
	"""A log that reaches the disk as the run goes (``LEVITY_QUICK_BOARD_LOG=/path/file.log``): one line per event, flushed and
	synced, so a run that hangs or is killed still says how far it got. Off (every call a no-op) without the variable."""
	path = os.environ.get('LEVITY_QUICK_BOARD_LOG', '')
	_file = None
	_t0 = time.monotonic()
	_budget: dict = {}

	@classmethod
	def on(cls) -> bool:
		return bool(cls.path)

	@classmethod
	def write(cls, text: str) -> None:
		if not cls.path:
			return
		try:
			if cls._file is None:
				cls._file = open(cls.path, 'w', buffering=1)
			cls._file.write(f'{time.monotonic() - cls._t0:8.2f} {text}\n')
			cls._file.flush()
			os.fsync(cls._file.fileno())
		except OSError:
			pass

	@classmethod
	def limited(cls, key: str, text: str, limit: int = 60) -> None:
		"""Writes the first ``limit`` lines of a kind, then every 100th, so a busy event cannot fill the disk."""
		n = cls._budget[key] = cls._budget.get(key, 0) + 1
		if n <= limit or n % 100 == 0:
			cls.write(f'{text() if callable(text) else text} (#{n})')   # (a callable is made only for a line that is written: `stats` walks a thumbnail)

	@classmethod
	def stack(cls, label: str) -> None:
		cls.write(f'{label}\n{traceback.format_exc()}')

	@classmethod
	def stats(cls, image: QImage) -> str:
		"""Size, share of non-transparent pixels and mean colour of a picture, from a 24 px thumbnail (cheap, and the point is only
		to tell an empty tile from a drawn one)."""
		try:
			if image.isNull():
				return 'null'
			small = image.scaled(24, 24, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation).convertToFormat(QImage.Format.Format_ARGB32)
			n, a, r, g, b = 0, 0, 0, 0, 0
			for y in range(24):
				for x in range(24):
					c = small.pixelColor(x, y)
					n += 1
					a += c.alpha() > 8
					r += c.red(); g += c.green(); b += c.blue()
			return f'{image.width()}x{image.height()} dpr{image.devicePixelRatio():g} alpha {a / n:.2f} rgb {r // n},{g // n},{b // n}'
		except Exception as error:  # noqa: BLE001
			return f'stats failed {error!r}'


def enabled() -> bool:
	return os.environ.get('LEVITY_QUICK_BOARD', '').lower() not in ('', '0', 'false', 'no')


class _Tiles(QQuickImageProvider):
	def __init__(self):
		super().__init__(QQuickImageProvider.ImageType.Image)
		self.images: dict = {}

	def requestImage(self, id, size, requested):
		image = self.images.get(id.split('/')[0])
		if _Log.on():
			_Log.limited('tile-request', f'tile request {id}: ' + ('missing, a 1x1 stands in' if image is None else f'{image.width()}x{image.height()}'), 300)
		return image or QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)


class _FaceCapture(_Capture):
	"""Like `_Capture`, but the picture is taken during one of the board's own tile passes, and only when the card's content
	changed (Qt's `sourceChanged`), not on every pass."""

	def __init__(self, layer, target, name):
		super().__init__(layer, target, name)
		self.dirty = True
		self._last = None
		self._where = None
		self._size = None
		self._when = 0.0

	def label(self) -> str:
		"""Which card this is, for the report: the first text or class names inside it."""
		try:
			t = self.target
			try:
				from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
				if t in Text._orbitHolders:
					return 'orbit nodules'   # the clock colon's circling nodules: one new picture at every blit
			except ImportError:
				pass
			names = []
			stack = list(t.childItems())
			while stack and len(names) < 3:
				i = stack.pop(0)
				n = type(i).__name__
				k = getattr(i, 'key', None) or getattr(i, 'text', None)
				if n in ('Polar', 'WeatherMap', 'MiniGraph', 'Gauge', 'Realtime', 'Text') and str(k):
					names.append(f'{n}:{str(k)[:18]}')
				stack.extend(i.childItems())
			return ','.join(names) or type(t).__name__
		except RuntimeError:
			return '?'

	def sourceChanged(self, flags):
		self.dirty = True
		if _Log.on():
			_Log.limited('source-flags-' + str(flags), f'source changed {self.name} flags {flags}', 3)
		if os.environ.get('LEVITY_QUICK_BOARD_RECTS'):
			print('[quick-board] source changed', self.name, flags, flush=True)

	def sliding(self) -> bool:
		"""True while `draw` would put the capture off (the card moved in the last 0.25 s): painting the card then captures nothing."""
		try:
			return (self._where is not None and self.target.sceneBoundingRect().topLeft() != self._where
					and self.target.sceneBoundingRect().size() == self._size and time.monotonic() - self._when < 0.25 and self.name in self.layer._faces)
		except RuntimeError:
			return False

	def draw(self, painter):
		try:
			layer = self.layer
			if not layer.rendering:
				if layer.__dict__.get('shotDrawing'):
					self.drawSource(painter)   # a screenshot of the items (`sceneImage`): the card is drawn as it is, there is no Quick picture in this image
				return   # a grab at another scale or anything but our tile pass: the Quick picture stands in for the card
			if not self.dirty and self.name in layer._faces:
				return
			from PySide6.QtCore import QPoint
			# a card that is sliding: Qt invalidates its picture at every step (a device-coordinate picture depends on the place),
			# but the content is the same, and Quick moves the picture it has. Capture again at most a few times a second then.
			where = self.target.sceneBoundingRect().topLeft()
			now = time.monotonic()
			size = self.target.sceneBoundingRect().size()   # another size is not a slide: the old picture would stand at a wrong place
			if self._where is not None and where != self._where and size == self._size and now - self._when < 0.25 and self.name in layer._faces:
				QTimer.singleShot(300, layer.update)
				return
			offset = QPoint()
			t0 = time.perf_counter()
			clipped = None
			if captureTooBig(self):   # one item with silly bounds: the card is pictured from its own rectangle, not Qt's bounds
				clipped = clippedCapture(self)
				if clipped is None:
					return
				pixmap = QPixmap.fromImage(clipped[0])
			else:
				pixmap = self.sourcePixmap(Qt.CoordinateSystem.DeviceCoordinates, offset, QGraphicsEffect.PixmapPadMode.NoPad)
			layer.totals['ms_face_pixmap'] = layer.totals.get('ms_face_pixmap', 0.0) + (time.perf_counter() - t0) * 1000
			if pixmap.isNull():
				return
			ratio = max(1.0, layer.view.devicePixelRatioF())
			origin = layer.tileOrigin
			shifted = QPoint(offset.x() + round(origin.x() * ratio), offset.y() + round(origin.y() * ratio))
			# where the picture sits is a matter of geometry, not of which block happened to be painted when: its top left is the
			# source's own corner (item coordinates), mapped to the view. The block origin plus Qt's device offset gave each card a
			# different wrong place on lev (faces 100-200 px off, so the cut to the card's rect left nothing).
			try:
				corner = clipped[1] if clipped is not None else layer.view.mapFromScene(self.target.mapToScene(self.sourceBoundingRect(Qt.CoordinateSystem.LogicalCoordinates).topLeft()))
				exact = QPoint(math.floor(corner.x() * ratio + 1e-6), math.floor(corner.y() * ratio + 1e-6))
				if abs(exact.x() - shifted.x()) > 2 or abs(exact.y() - shifted.y()) > 2:
					_Log.limited('face-origin', f'face {self.name}: block+offset {shifted.x()},{shifted.y()} but the source corner is at {exact.x()},{exact.y()} (origin {origin.x():.0f},{origin.y():.0f}, offset {offset.x()},{offset.y()})', 60)
					layer.totals['face_origin_fixed'] = layer.totals.get('face_origin_fixed', 0) + 1
				shifted = exact
			except RuntimeError:
				pass
			image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
			self.dirty = False
			self._where, self._size, self._when = where, size, now
			layer.settleSoon(self)
			if self._last is not None and self._last.size() == image.size() and self._last == image and self.name in layer._faces:
				if _stats_log.ON:
					_stats_log.note('face-same-pixels', self.label(), image.width() * image.height())
				layer.faceDone(self)
				return   # drawn again with the same pixels: no new revision, no upload
			self._last = image
			if _Log.on():
				_Log.limited('face', lambda: f'face {self.name} {_Log.stats(image)} at {shifted.x()},{shifted.y()}', 120)
			if _stats_log.ON:
				_stats_log.note('face-new-pixels', self.label(), image.width() * image.height())
			layer.totals['faces_captured'] += 1
			per = layer.__dict__.setdefault('perCard', {})
			label = self.label()
			per[label] = per.get(label, 0) + 1
			layer.totals['face_bytes'] += image.sizeInBytes()
			bytesBy = layer.__dict__.setdefault('perCardBytes', {})
			bytesBy[label] = bytesBy.get(label, 0) + image.sizeInBytes()
			t0 = time.perf_counter()
			layer.captured(self, image, shifted)
			layer.faceDone(self)
			spent = (time.perf_counter() - t0) * 1000
			layer.totals['ms_face_hand_over'] = layer.totals.get('ms_face_hand_over', 0.0) + spent
			msBy = layer.__dict__.setdefault('perCardMs', {})
			msBy[label] = round(msBy.get(label, 0.0) + spent, 1)
		except RuntimeError:
			pass
		except Exception:  # noqa: BLE001
			_Log.stack(f'face capture {self.name} raised')
			raise


class _ContextMenuFilter(QObject):
	"""A right click (or Ctrl-click on a Mac) reaches the Quick window as a ContextMenu event, which a QWindow turns into nothing: the
	view's own handler (the item menus) gets it instead, at the viewport's global position like the mouse events. A filter, not an
	`event()` override: that one hung the start-up."""

	def __init__(self, host):
		super().__init__()
		self.host = host

	def eventFilter(self, watched, e):
		if e.type() == QEvent.Type.ContextMenu and self.host.view is not None:
			from PySide6.QtGui import QContextMenuEvent
			vp = self.host.view.viewport()
			pos = e.pos()
			QApplication.sendEvent(vp, QContextMenuEvent(e.reason(), pos, vp.mapToGlobal(pos), e.modifiers()))
			return True
		return False


class _HostView(QQuickView):
	"""The visible window: draws the Quick scene and hands every input event to the hidden board view."""

	host: 'QuickBoard' = None

	def _viewport(self):
		return self.host.view.viewport() if self.host is not None else None

	def _mouse(self, event, kind):
		vp = self._viewport()
		if vp is None:
			return
		# The viewport's own global position, not the Quick window's: the scene finds items that ignore transformations (the edit-mode
		# handles) through the screen position, so a press at the handle's place fell through to the item under it.
		ev = QMouseEvent(kind, event.position(), QPointF(vp.mapToGlobal(event.position().toPoint())), event.button(), event.buttons(), event.modifiers())
		QApplication.sendEvent(vp, ev)
		event.accept()

	def _tipLater(self, pos, still: bool) -> None:
		"""Tooltips: Qt makes them from real hovers over a widget, and the hidden view never gets one, so after the pointer rests 600 ms
		the item under it that has a tooltip shows it."""
		from PySide6.QtWidgets import QToolTip
		timer = self.__dict__.get('_tipTimer')
		if timer is None:
			timer = self._tipTimer = QTimer()
			timer.setSingleShot(True)
			timer.timeout.connect(self._tipShow)
		self._tipPos = pos
		timer.stop()
		if not still:
			QToolTip.hideText()
			return
		timer.start(600)

	def _tipShow(self) -> None:
		from PySide6.QtWidgets import QToolTip
		vp = self._viewport()
		if vp is None or self.host is None:
			return
		try:
			view = self.host.view
			for item in view.scene().items(view.mapToScene(self._tipPos.toPoint())):
				tip = item.toolTip()
				if tip:
					QToolTip.showText(self.mapToGlobal(self._tipPos.toPoint()), tip)
					return
			QToolTip.hideText()
		except RuntimeError:
			pass

	def mousePressEvent(self, e):
		self._tipLater(e.position(), False)
		self._mouse(e, QEvent.Type.MouseButtonPress)

	def mouseReleaseEvent(self, e): self._mouse(e, QEvent.Type.MouseButtonRelease)

	def mouseMoveEvent(self, e):
		self._tipLater(e.position(), not e.buttons())
		self._mouse(e, QEvent.Type.MouseMove)
	def mouseDoubleClickEvent(self, e): self._mouse(e, QEvent.Type.MouseButtonDblClick)

	def wheelEvent(self, e):
		vp = self._viewport()
		if vp is None:
			return
		self._tipLater(e.position(), False)
		QApplication.sendEvent(vp, QWheelEvent(e.position(), QPointF(vp.mapToGlobal(e.position().toPoint())), e.pixelDelta(), e.angleDelta(), e.buttons(), e.modifiers(), e.phase(), e.inverted(), e.source()))
		e.accept()

	def _shortcut(self, e) -> bool:
		"""The menus live on the hidden window, so its shortcuts never see a key pressed here: run the action whose shortcut matches.
		(A native macOS menu bar takes its key equivalents first and the key never arrives, so nothing runs twice.)"""
		from PySide6.QtGui import QAction, QKeySequence
		if e.key() in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta) or not (e.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
			return False
		try:
			combo = QKeySequence(e.keyCombination())
			for action in self.host.window.findChildren(QAction):
				if action.isEnabled() and not action.menu() and any(combo == seq for seq in action.shortcuts()):
					action.trigger()
					return True
		except Exception:  # noqa: BLE001
			_Log.stack('shortcut')
		return False

	def _key(self, e, kind):
		if self.host is None:
			return
		if kind == QEvent.Type.KeyPress and not e.isAutoRepeat() and self._shortcut(e):
			e.accept()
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


def _samePixels(a: QImage, ax: int, ay: int, b: QImage, bx: int, by: int, w: int, h: int) -> bool:
	"""Whether the ``w`` x ``h`` pieces of two ARGB32 images at (ax, ay) and (bx, by) hold the same pixels, read in place (two `QImage.copy` calls
	made a picture of each piece first; seen at 5% of a core on lev, the biggest named cost of the main thread at rest)."""
	try:
		import numpy
		if a.format() != b.format() or a.depth() != 32:
			raise ValueError
		ra = numpy.frombuffer(a.constBits(), dtype=numpy.uint32, count=a.sizeInBytes() // 4).reshape(a.height(), a.bytesPerLine() // 4)[ay:ay + h, ax:ax + w]
		rb = numpy.frombuffer(b.constBits(), dtype=numpy.uint32, count=b.sizeInBytes() // 4).reshape(b.height(), b.bytesPerLine() // 4)[by:by + h, bx:bx + w]
		return ra.shape == rb.shape and bool(numpy.array_equal(ra, rb))
	except Exception:   # noqa: BLE001 - any odd format or buffer: the plain comparison
		return a.copy(ax, ay, w, h) == b.copy(bx, by, w, h)


class QuickBoard(QuickGlassLayer):
	isHost = True
	captureClass = _FaceCapture

	def __init__(self, window, view):
		self.rendering = False
		self.tileOrigin = QPointF()
		self._dirtyTiles: set = set()
		self._dirtyRects: list = []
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
		self._layers: dict = {}     # id -> {item, dirty, rev}: displays that animate on their own, shown as pictures
		self._layerSerial = itertools.count()
		self._layerScan = 0.0
		self._bare = []          #: [(item, scene box, signature)] big containers that paint nothing of their own, made by scanLayers
		self._bareHealed = time.monotonic()
		self.sgErrors: list = []
		super().__init__(window, view)
		self.quick.host = self
		self.quick.sceneGraphInitialized.connect(self._sgReady)
		self.quick.sceneGraphError.connect(lambda err, msg: self.sgErrors.append(f'{err}: {msg}'))
		self.quick.sceneGraphError.connect(lambda err, msg: QTimer.singleShot(0, lambda: self.fallBack(f'scene graph error {err}: {msg}')))
		self.quick.frameSwapped.connect(self._frameSwapped)
		self.root.setProperty('opaque', True)
		self.root.setProperty('spinFps', float(os.environ.get('LEVITY_QUICK_SPIN_FPS') or 0))   # 0: every frame; N: a turning layer (the radar's sweep) in N steps a second
		self.root.setProperty('monoOffsetMs', (time.time() - time.monotonic()) * 1000.0)   # `time.monotonic()` in Date.now() terms: the sweep's phase
		self.root.setProperty('thermalFps', max(1.0, float(os.environ.get('LEVITY_THERMAL_FPS') or 30)))
		self.root.thermalShown.connect(self.thermal.shown)
		self.root.setProperty('curveText', os.environ.get('LEVITY_QUICK_BOARD_SHAPE', 'geometry') == 'curve')
		view.scene().changed.connect(self.sceneChanged)
		if _TICK_SKIP:
			try:
				self.timer.timeout.disconnect(self.sync)
			except (RuntimeError, TypeError):
				pass
			else:
				self.timer.timeout.connect(self._tick)
		self._frames = 0
		self._startLog()
		# the QMainWindow must stay hidden (it only owns layout and items): a lev capture showed it on screen, painted without
		# sky or cards, so keep checking, log or not
		self._guardTimer = QTimer(self)
		self._guardTimer.setInterval(250)
		self._guardTimer.timeout.connect(self._guard)
		self._guardTimer.start()

	def _startLog(self) -> None:
		"""Everything a run that never finishes should leave on disk: the platform, the graphics API actually used, scene graph
		errors, Qt's own warnings, what each tile looked like when it was cut, whether Quick could load it, and a heartbeat."""
		if not _Log.on():
			return
		import platform
		from PySide6 import __version__ as pyside
		from PySide6.QtCore import QtMsgType, qInstallMessageHandler
		_Log.write(f'start python {sys.version.split()[0]} pyside {pyside} {platform.platform()} api-env {os.environ.get("QSG_RHI_BACKEND", "(unset)")}')
		screen = self.quick.screen()
		_Log.write(f'screen {screen.name() if screen else None} dpr {self.view.devicePixelRatioF():g} view {self.view.viewport().width()}x{self.view.viewport().height()} window {self.quick.width()}x{self.quick.height()}')
		kinds = {QtMsgType.QtDebugMsg: 'debug', QtMsgType.QtInfoMsg: 'info', QtMsgType.QtWarningMsg: 'WARN', QtMsgType.QtCriticalMsg: 'CRIT', QtMsgType.QtFatalMsg: 'FATAL'}
		previous = qInstallMessageHandler(None)

		def handler(kind, context, message):
			_Log.limited('qt-' + kinds.get(kind, '?'), f'qt {kinds.get(kind, "?")}: {message}', 200)
			if previous is not None:
				previous(kind, context, message)
		qInstallMessageHandler(handler)
		self._traceUpdates()
		self._sampleStacks()
		self.quick.sceneGraphError.connect(lambda err, msg: _Log.write(f'SCENE GRAPH ERROR {err}: {msg}'))
		self.quick.statusChanged.connect(lambda status: _Log.write(f'quick view status {status}'))
		try:
			self.root.imageStatus.connect(lambda name, status: _Log.limited('image-status', f'image {name} status {status} (0 null, 1 ready, 2 loading, 3 error)', 400))
		except Exception as error:  # noqa: BLE001
			_Log.write(f'image status signal unavailable: {error!r}')
		self.quick.sceneGraphInitialized.connect(lambda: _Log.write('scene graph initialized'))
		self.quick.sceneGraphInvalidated.connect(lambda: _Log.write('scene graph INVALIDATED'))
		if os.environ.get('LEVITY_QUICK_BOARD_DUMP'):
			# faulthandler reads other threads' frames while they run: on lev (run 33b) the 30 s dump itself crashed the process (SIGSEGV in
			# _PyObject_IsFreed) while the main thread freed wrappers. It repeated every 30 s whether or not anything hung, so it is opt-in now.
			faulthandler.dump_traceback_later(max(5.0, float(os.environ['LEVITY_QUICK_BOARD_DUMP'])), repeat=True, file=_Log._file or open(_Log.path, 'a'))
		self._beat = QTimer(self)
		self._beat.setInterval(2000)
		self._beat.timeout.connect(self._heartbeat)
		self._beat.start()
		self._lastBeat = time.monotonic()
		self._windows()
		_Log.write('log started')

	def _traceUpdates(self) -> None:
		"""Who asks the whole scene to repaint? The log says a full-scene change comes every second or two, and a full repaint is
		0.7-1 s at Retina size. Python callers of `scene.update()` with no rect (or a big one) are counted by call site."""
		scene = self.view.scene()
		original = scene.update
		self._updateCallers: dict = {}

		def traced(*args):
			try:
				big = not args or (len(args) == 1 and isinstance(args[0], QRectF) and args[0].width() * args[0].height() > 0.4 * scene.sceneRect().width() * scene.sceneRect().height())
				if big:
					frames = traceback.extract_stack(limit=6)[:-1]
					key = ' < '.join(f'{os.path.basename(f.filename)}:{f.lineno} {f.name}' for f in reversed(frames))
					self._updateCallers[key] = self._updateCallers.get(key, 0) + 1
			except Exception:  # noqa: BLE001
				pass
			return original(*args)
		scene.update = traced

	def _sampleStacks(self) -> None:
		"""Where does the GUI thread spend its time? A thread looks at its stack every 25 ms and the log gets the top places every
		10 s (``LEVITY_QUICK_BOARD_LOG`` only)."""
		import threading
		import collections
		main = threading.main_thread().ident
		counts = collections.Counter()
		leaf = collections.Counter()
		state = {'n': 0, 'last': time.monotonic()}

		def run():
			while True:
				time.sleep(0.025)
				frame = sys._current_frames().get(main)
				if frame is None:
					continue
				stack = []
				f = frame
				while f is not None and len(stack) < 40:
					stack.append(f'{os.path.basename(f.f_code.co_filename)}:{f.f_code.co_name}')
					f = f.f_back
				state['n'] += 1
				leaf[stack[0]] += 1
				for name in set(stack[:25]):
					counts[name] += 1
				now = time.monotonic()
				if now - state['last'] >= 10:
					top = ' | '.join(f'{c * 100 // max(1, state["n"])}% {n}' for n, c in counts.most_common(14))
					low = ' | '.join(f'{c * 100 // max(1, state["n"])}% {n}' for n, c in leaf.most_common(8))
					_Log.write(f'GUI stack, {state["n"]} samples. inclusive: {top}\n          leaf: {low}')
					counts.clear(); leaf.clear(); state.update(n=0, last=now)
		threading.Thread(target=run, daemon=True, name='quick-board-sampler').start()

	def _repaintAll(self) -> None:
		_Log.write(f'settle repaint: {len(self._tiles)} tiles held, viewport {self.view.viewport().width()}x{self.view.viewport().height()}')
		self._allDirty = True
		self.update()

	def _guard(self) -> None:
		if self.window.isVisible():
			_Log.limited('guard-hide', 'guard: the board window was visible, hidden again')
			self.window.hide()
		if _PAUSE_HIDDEN:
			self._watchExposure()

	paused = False
	_hiddenSince = None
	_everExposed = False

	def _watchExposure(self) -> None:
		"""Pause when the Quick window has been off screen for a while, resume the moment it is back. The signal is `QWindow.isExposed()`:
		on macOS Qt turns it off when the window is fully occluded or on another Space (NSWindowOcclusionState). Anything unclear (never
		exposed yet, not visible, no answer) keeps the board drawing."""
		try:
			quick = self.quick
			exposed = bool(quick.isExposed())
			visible = bool(quick.isVisible())
		except RuntimeError:
			return
		now = time.monotonic()
		if exposed:
			self._everExposed = True
			self._hiddenSince = None
			if self.paused:
				self.resume()
			return
		if not (self._everExposed and visible) or self.paused or self.fellBack:
			return
		if self._hiddenSince is None:
			self._hiddenSince = now
		elif now - self._hiddenSince >= _PAUSE_AFTER and not self.__dict__.get('_shotActive'):
			self.pause()

	def pause(self) -> None:
		if self.paused:
			return
		self.paused = True
		self.totals['pauses'] = self.totals.get('pauses', 0) + 1
		for entry in self._layers.values():
			entry['item']._quickPaused = True   # the map's loop holds its steps
		logging.getLogger('LevityDash').warning(f'quick board paused: its window is not on screen (pause {self.totals["pauses"]})')
		_Log.write('paused')
		if _stats_log.ON:
			_stats_log.note('pause', 'paused')

	def resume(self) -> None:
		if not self.paused:
			return
		self.paused = False
		self._allDirty = True   # the tiles hold the last picture until this sync repaints them: one full sync, now
		for effect in list(self._effects.values()):
			effect.dirty = True
		for entry in self._layers.values():
			entry['dirty'] = True
			try:
				entry['item']._quickPaused = False
			except RuntimeError:
				pass
		self._sigLast = None
		logging.getLogger('LevityDash').warning('quick board resumed: its window is on screen again')
		_Log.write('resumed')
		if _stats_log.ON:
			_stats_log.note('pause', 'resumed')
		self.sync()
		self.update()

	def _shareMenuBar(self) -> None:
		"""macOS: the native menu bar belongs to the board's own window, which is hidden, so with the Quick window in front the
		application would show no menus. A menu bar without a parent is Qt's default one, shown whenever the active window has none:
		it gets the same actions (shared, not copied). Not seen on a Mac yet; `LEVITY_QUICK_BOARD_MENU=0` leaves it out."""
		import platform
		if platform.system() != 'Darwin' or os.environ.get('LEVITY_QUICK_BOARD_MENU', '1').lower() in ('0', 'false', 'no'):
			return
		try:
			from PySide6.QtWidgets import QMenuBar
			bar = QMenuBar()
			for action in self.window.menuBar().actions():
				bar.addAction(action)
			self._defaultMenuBar = bar
		except Exception:  # noqa: BLE001 - menus are not worth the board
			_Log.stack('shared menu bar')

	def _followActive(self) -> None:
		scene = self.view.scene()
		if scene is not None and not self.fellBack:
			active = self.quick.isActive()
			if scene.isActive() != active:
				QApplication.sendEvent(scene, QEvent(QEvent.Type.WindowActivate if active else QEvent.Type.WindowDeactivate))

	def quiesce(self) -> None:
		"""Stop everything that draws or syncs, hide the window: a one-shot process ends without a paint reaching a half-torn board."""
		for name in ('_guardTimer', '_healTimer', '_verifyTimer', '_beat', '_prepTimer', '_watchdog'):
			timer = self.__dict__.get(name)
			if timer is not None:
				timer.stop()
		try:
			self.view.scene().changed.disconnect(self.sceneChanged)
		except (RuntimeError, TypeError, AttributeError):
			pass
		try:
			self.quick.hide()
		except RuntimeError:
			pass

	FIRST_FRAME_S = float(os.environ.get('LEVITY_QUICK_BOARD_FIRST_FRAME_S', '30'))
	fellBack = False

	def fallBack(self, reason: str) -> bool:
		"""Give the screen back to the board's own window: the Quick window could not start (an exception in `bind`, a scene graph error,
		no frame within `FIRST_FRAME_S`). A trial of the Quick board must never leave the display dark, so this is the one way out: the
		Quick window closes without closing the application, the board window shows again, the items go back to painting themselves."""
		if self.fellBack:
			return False
		self.fellBack = True
		_Log.write(f'FALL BACK: {reason}')
		import logging
		logging.getLogger('LevityDash').error(f'quick board stopped, the board keeps its own window: {reason}')
		window = self.window
		wasFull = self.isFullScreen()
		for name in ('_guardTimer', '_healTimer', '_verifyTimer', '_beat', '_prepTimer', '_watchdog'):
			timer = self.__dict__.get(name)
			if timer is not None:
				timer.stop()
		try:
			window.removeEventFilter(self)
		except RuntimeError:
			pass
		self.quick.host = None   # its closeEvent would close the application
		try:
			self.view.scene().changed.disconnect(self.sceneChanged)
		except (RuntimeError, TypeError):
			pass
		try:
			self.close()
		except Exception:  # noqa: BLE001
			_Log.stack('fall back: close')
		scene = self.view.scene()
		scene.quickGlass = None
		scene.quickBoard = None
		if getattr(window, 'quickBoard', None) is self:
			window.quickBoard = window.quickGlass = None
		window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
		window.showFullScreen() if wasFull else window.show()
		if not self._noFront():
			window.raise_()
			window.activateWindow()
		scene.update()
		self.view.viewport().update()
		return True

	def _noFrame(self) -> None:
		if self._frames == 0 and not self.fellBack:
			self._logWindows('no frame on screen')
			self.fallBack(f'no frame drawn while exposed in {self.FIRST_FRAME_S:g} s')

	def _nudge(self) -> None:
		"""A few seconds in with nothing on screen: show, raise and activate the Quick window once more, and say what the windows look like."""
		if self._frames == 0 and not self.fellBack:
			self._logWindows('nothing on screen yet, showing the Quick window again')
			self.quick.show()
			if not self._noFront():
				self.quick.raise_()
				self.quick.requestActivate()

	def _logWindows(self, why: str) -> None:
		import logging
		try:
			from PySide6.QtGui import QGuiApplication
			rows = ' ; '.join(f'{type(w).__name__} {w.width()}x{w.height()}+{w.x()}+{w.y()} visible {w.isVisible()} exposed {w.isExposed()} vis {w.visibility().name}' for w in QGuiApplication.allWindows())
			logging.getLogger('LevityDash').warning(f'quick board: {why}: main window visible {self.window.isVisible()}, quick visible {self.quick.isVisible()} exposed {self.quick.isExposed()} active {self.quick.isActive()} | {rows}')
		except Exception:  # noqa: BLE001
			pass

	def _frameSwapped(self) -> None:
		if not self.quick.isExposed():
			return   # drawn, but not on a screen (a window macOS never ordered in, or one behind another Space): that is not a frame anyone sees
		self._frames += 1
		if self._frames == 1:
			import logging
			logging.getLogger('LevityDash').warning(f'quick board: first frame on screen {time.monotonic() - self._boundAt:.1f} s after the window was shown')
		if self._frames <= 5:
			_Log.write(f'frame swapped #{self._frames}')

	def _windows(self) -> None:
		"""Which windows exist and which are on screen: a capture of lev showed the board's own window, not the Quick one."""
		try:
			from PySide6.QtGui import QGuiApplication
			rows = [f'{type(w).__name__}({w.title()!r}) visible {w.isVisible()} exposed {w.isExposed()} {w.width()}x{w.height()}+{w.x()}+{w.y()} opacity {w.opacity():g}' for w in QGuiApplication.allWindows()]
			_Log.write(f'windows: main visible {self.window.isVisible()} | quick visible {self.quick.isVisible()} exposed {self.quick.isExposed()} vis {self.quick.visibility()} | ' + ' ; '.join(rows))
		except Exception:  # noqa: BLE001
			_Log.stack('windows failed')

	def _heartbeat(self) -> None:
		if self.window.isVisible():
			_Log.write('main window is visible: hiding it')
			self.window.hide()
		self._windows()
		if self._updateCallers:
			top = sorted(self._updateCallers.items(), key=lambda kv: -kv[1])[:4]
			_Log.write('whole-scene update() callers: ' + ' || '.join(f'{n}x {k}' for k, n in top))
			self._updateCallers.clear()
		now = time.monotonic()
		late = (now - self._lastBeat - 2.0) * 1000
		self._lastBeat = now
		try:
			d = self.describe()
			d.pop('totals', None)
			_Log.write(f'beat late {late:.0f} ms frames {self._frames} totals {self.totals} {d} dirty {len(self._dirtyTiles)} allDirty {self._allDirty}')
		except Exception:  # noqa: BLE001
			_Log.stack('heartbeat failed')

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
		self.layerRows = _Rows(LAYER_ROLES)
		self.layerProvider = _Tiles()
		view.engine().addImageProvider('layers', self.layerProvider)
		view.rootContext().setContextProperty('layerRows', self.layerRows)
		self.spriteRows = _Rows(SPRITE_ROLES)
		view.rootContext().setContextProperty('spriteRows', self.spriteRows)
		self.thermal = ThermalValues(self)
		view.rootContext().setContextProperty('thermalRows', self.thermal.rows)
		return view

	@staticmethod
	def quickFlags():
		return Qt.WindowType.Window

	def place(self) -> None:
		pass   # the Quick window is the window; it is the main window that follows it

	def _filter(self, event):
		kind = event.type()
		if _Log.on() and kind in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowActivate, QEvent.Type.Resize):
			_Log.limited('main-window-event', f'main window event {kind.name} visible {self.window.isVisible()} {self.window.width()}x{self.window.height()} title {self.window.windowTitle()!r}', 80)
		if kind in (QEvent.Type.Show, QEvent.Type.Resize, QEvent.Type.Move):
			# the board's window is where the Quick window goes: a saved geometry restored after bind(), a harness that resizes it
			QTimer.singleShot(0, self._follow)
		if kind == QEvent.Type.Show:
			QTimer.singleShot(0, self.window.hide)   # anything that shows the board's own window again (a harness, a reopen) must not
		return False

	def _follow(self) -> None:
		if self.isFullScreen() or self.quick.visibility() == QQuickView.Visibility.Hidden:
			return
		geometry = self.window.geometry()
		if geometry.size().isEmpty() or geometry == self.quick.geometry() or geometry.size() == getattr(self, '_hostSize', None):
			return   # (the window is a little taller than the Quick one by its chrome: that is hostResized's own doing)
		_Log.limited('follow', f'quick window follows the board window: {self.quick.geometry().getRect()} -> {geometry.getRect()}')
		placed = self._onScreen(geometry)
		self.quick.setGeometry(placed)
		if placed.size() != geometry.size():
			# the screen is smaller than the board window: the board is laid out for the size that fits, not the one it asked for
			# (lev: a view 873 high under a Quick window 762 high, the lower cards off the bottom)
			_Log.limited('clamp', f'board window {geometry.width()}x{geometry.height()} does not fit the screen: resized to {placed.width()}x{placed.height()}')
			self.window.resize(placed.size())

	def _onScreen(self, geometry: QRect) -> QRect:
		"""The board window's saved place can put the Quick window's right or bottom edge off the screen (lev: 1440 wide at x=247)."""
		screen = self.quick.screen()
		if screen is None:
			return geometry
		avail = screen.availableGeometry()
		w, h = min(geometry.width(), avail.width()), min(geometry.height(), avail.height())
		x = min(max(geometry.x(), avail.x()), avail.right() + 1 - w)
		y = min(max(geometry.y(), avail.y()), avail.bottom() + 1 - h)
		return QRect(x, y, w, h)

	@staticmethod
	def _noFront() -> bool:
		"""`LEVITY_NO_FRONT=1` (a test run beside the live board): no window is raised, activated or given focus."""
		return os.environ.get('LEVITY_NO_FRONT', '').lower() not in ('', '0', 'false', 'no')

	def bind(self) -> None:
		scene = self.view.scene()
		scene.quickGlass = self
		scene.quickBoard = self
		self.quick.setGeometry(self._onScreen(self.window.geometry()))
		if self._noFront():
			self.quick.setFlags(self.quick.flags() | Qt.WindowType.WindowStaysOnBottomHint | Qt.WindowType.WindowDoesNotAcceptFocus)
		# The board's own window is hidden and is never the active window, so its scene would stay inactive: items would get no focus
		# (edit-mode handles show on focus, keys reach the focused item). The scene follows the Quick window instead.
		self._contextFilter = _ContextMenuFilter(self)
		self.quick.installEventFilter(self._contextFilter)
		self.quick.activeChanged.connect(self._followActive)
		self.quick.show()
		self._boundAt = time.monotonic()
		if not self._noFront():
			self.quick.raise_()
			self.quick.requestActivate()   # the board's own window is hidden, so nothing else makes this app the active one
		QTimer.singleShot(8000, self._nudge)
		self._followActive()
		# never a native window: if anything shows it (macOS kept one on screen over the Quick window in a lev run, hidden as far as
		# Qt knew), it is laid out and painted off screen
		self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
		self.window.hide()
		self.hostResized(self.quick.size())
		self._shareMenuBar()
		if self.FIRST_FRAME_S > 0:
			self._watchdog = QTimer(self)
			self._watchdog.setSingleShot(True)
			self._watchdog.timeout.connect(self._noFrame)
			self._watchdog.start(int(self.FIRST_FRAME_S * 1000))
		every = os.environ.get('LEVITY_QUICK_BOARD_VERIFY')
		if every:
			# a self-check for a display: every N seconds the retained tiles are compared with one fresh paint and the cells that
			# differ are logged (the interior only), then everything is painted again. A cell that is wrong before the repaint was
			# stale (a change the board never saw); one that is wrong after it is drawn wrong by the item itself.
			self._verifyTimer = QTimer(self)
			self._verifyTimer.timeout.connect(self._selfCheck)
			self._verifyTimer.start(max(5, int(float(every))) * 1000)
		elif os.environ.get('LEVITY_QUICK_BOARD_HEAL', '90') != '0':
			# the board's safety net: the tiles are compared with one fresh paint every 90 s, and the places that differ are painted again. A tile
			# that ever kept something old (a change animation's leftover, a change Qt never reported) then lasts a minute at most, not until the
			# next restart. Costs one scene render (about a tenth of a second on lev) per period; LEVITY_QUICK_BOARD_HEAL=<seconds>, 0 = off.
			self._healTimer = QTimer(self)
			self._healTimer.timeout.connect(self._heal)
			self._healTimer.start(max(10, int(float(os.environ.get('LEVITY_QUICK_BOARD_HEAL', '90')))) * 1000)

	def _heal(self) -> None:
		if self.slideMoving() or self._allDirty or self._dirtyTiles:
			return   # not while something is on its way: the comparison would see the work in flight
		try:
			bad = [b for b in self.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
		except Exception as e:   # noqa: BLE001
			_Log.write(f'heal failed: {type(e).__name__} {e}')
			return
		if not bad:
			return
		for x, y, w, h, _worst in bad:
			self._markView(QRect(x, y, w, h).adjusted(-2, -2, 2, 2))
		self.totals['healed'] = self.totals.get('healed', 0) + len(bad)
		_Log.write(f'heal: {len(bad)} cells painted again {bad[:12]}')
		self.update()

	def _selfCheck(self) -> None:
		try:
			bad = [b for b in self.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
			_Log.write(f'self-check: {len(bad)} cells stale {bad[:24]}')
			if bad:
				_Log.write(f'self-check: the items at those cells: {self._namesAt(bad)}')
			self._allDirty = True
			for effect in list(self._effects.values()):
				effect.dirty = True
			self.update()
		except Exception as e:   # noqa: BLE001
			_Log.write(f'self-check failed: {type(e).__name__} {e}')

	def _namesAt(self, cells) -> list:
		"""The topmost items under each stale cell (device pixels from `verify`), as `Type:key/text`, with the cards that hold them,
		so a log line says which item left its old picture behind."""
		ratio = max(1.0, self.view.devicePixelRatioF())
		scene = self.view.scene()
		seen, out = set(), []
		for x, y, w, h, _worst in cells[:60]:
			rect = self.view.mapToScene(QRect(round(x / ratio), round(y / ratio), max(1, round(w / ratio)), max(1, round(h / ratio)))).boundingRect()
			names = []
			for item in scene.items(rect)[:4]:
				label = type(item).__name__
				extra = str(getattr(item, 'key', '') or getattr(item, 'name', '') or '')[:24]
				try:
					text = item.__dict__.get('_tickText') or ''
				except Exception:   # noqa: BLE001
					text = ''
				owner = ''
				parent = item.parentItem()
				while parent is not None and not owner:
					if id(parent) in {id(e.target) for e in self._effects.values()}:
						owner = '>' + type(parent).__name__
					parent = parent.parentItem()
				names.append(f'{label}:{extra or text}{owner}')
			key = tuple(names)
			if key not in seen:
				seen.add(key)
				out.append(f'({x},{y}) {names}')
			if len(out) >= 10:
				break
		return out

	def isFullScreen(self) -> bool:
		return self.quick.visibility() == QQuickView.Visibility.FullScreen or getattr(self, '_covering', False)

	def enterFullscreen(self) -> None:
		"""Covers the screen with a frameless window on macOS (a native full-screen window takes a Space of its own, which hung on lev);
		``LEVITY_QUICK_BOARD_COVER=0`` asks for native full screen, ``=1`` for the cover anywhere."""
		cover = os.environ.get('LEVITY_QUICK_BOARD_COVER', '').lower()
		if cover not in ('0', 'false', 'no') and (cover or sys.platform == 'darwin'):
			from .glassquick_mac import hideMenuBarAndDock
			screen = self.quick.screen()
			self.quick.setFlags(self.quick.flags() | Qt.WindowType.FramelessWindowHint)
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

	def _layoutNow(self) -> None:
		"""A hidden window is not laid out when it is resized (Qt delivers the resize when it is next shown): the view then keeps its old size
		under a bigger Quick window and the dashboard is drawn short (the conformance run: scene 720 high under a 790 window). It is shown
		for a moment instead, off screen (`WA_DontShowOnScreen`), which lays it out; `_filter` hides it again on the next turn."""
		if not self.window.isVisible():
			self.window.show()

	def hostResized(self, size) -> None:
		self.window.resize(size)
		self._layoutNow()
		vp = self.view.viewport().size()
		if vp != size:   # menu bar, frame: grow the hidden window until the viewport matches the visible one
			self.window.resize(size.width() + size.width() - vp.width(), size.height() + size.height() - vp.height())
			self._layoutNow()
		self._hostSize = self.window.size()
		self._allDirty = True
		self.placeGround()
		self.update()
		# the hidden window is laid out after this returns, and the dashboard reflows after that (the band, the cards' content):
		# look again that the view is the Quick window's size, and paint everything once more when the layout has settled
		for delay in (250, 1500, 4000):
			QTimer.singleShot(delay, self._fit)

	def _fit(self) -> None:
		try:
			size = self.quick.size()
			vp = self.view.viewport().size()
			if size.isEmpty() or self.isFullScreen():
				pass
			elif vp.width() != size.width() or vp.height() != size.height():
				_Log.limited('fit', f'view {vp.width()}x{vp.height()} is not the Quick window {size.width()}x{size.height()}: window resized again')
				self.window.resize(self.window.width() + size.width() - vp.width(), self.window.height() + size.height() - vp.height())
				self._layoutNow()
				self._hostSize = self.window.size()
			self._allDirty = True
			for effect in list(self._effects.values()):
				effect.dirty = True
			self.update()
		except RuntimeError:
			pass

	# -- tiles --

	@staticmethod
	def _bareSignature(item):
		"""What would make a repaint of a container that paints nothing real: it shown or hidden, faded, moved or scaled, given an effect,
		a fill or a line, selected, or its children changed in number."""
		pen, brush = item.pen() if hasattr(item, 'pen') else None, item.brush() if hasattr(item, 'brush') else None
		t = item.sceneTransform()
		return (item.isVisible(), round(item.effectiveOpacity(), 3), (t.m11(), t.m12(), t.m21(), t.m22(), round(t.dx(), 2), round(t.dy(), 2)),
		        len(item.childItems()), item.graphicsEffect() is None, item.isSelected(),
		        None if brush is None else (brush.style(), brush.color().alpha()), None if pen is None else (pen.style(), pen.widthF(), pen.color().alpha()),
		        item.flags() & QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, getattr(item, '_shapeEffect', None) is None)

	def _scanBare(self, scene, kinds=None) -> None:
		"""Find the items that cover most of the window and paint nothing themselves: the item alone (no children) is drawn into a small
		picture and must come out fully clear. Their repaint rects (Qt raises one about once a second on lev, 52 a minute, 68 of 127 million
		dirty pixels, and no Python caller asked for it) are skipped while their signature is unchanged (`_isBare`)."""
		found = []
		cache = self.__dict__.setdefault('_bareCache', {})
		now = time.monotonic()
		keep = max(_BARE_HEAL, 1.0)
		seen = set()
		try:
			if kinds is None:   # only a plain card is drawn alone: other items may paint into devices of their own
				from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
				kinds = (Panel,)
			rect = scene.sceneRect()
			area = rect.width() * rect.height()
			for item in scene.items():
				if not isinstance(item, kinds):   # the type test first: on 10k items a getattr each cost as much as the walk itself
					continue
				if getattr(item, 'quickLayer', False) or not item.isVisible():
					continue
				box = item.sceneBoundingRect()
				if not 0.6 * area <= box.width() * box.height() <= 2 * area or not hasattr(item, 'paint'):
					continue
				if getattr(item, '_glassed', None) and item._glassed():
					continue
				key = id(item)
				seen.add(key)
				try:
					signature = self._bareSignature(item)
				except RuntimeError:
					continue
				kept = cache.get(key)
				if kept is not None and kept[0] is item and kept[1] == box and kept[2] == signature and now - kept[4] < keep:
					if kept[3]:
						found.append((item, box, signature))
					continue
				empty = getattr(item, '_canvasPaintEmpty', None)
				try:
					if empty is not None and empty():
						# A plain card whose own pen and brush paint nothing: `Panel.paint` returns before drawing. No probe image needed.
						bare = True
					else:
						scale = 1 / 8
						image = QImage(max(int(box.width() * scale), 1) + 2, max(int(box.height() * scale), 1) + 2, QImage.Format.Format_ARGB32_Premultiplied)
						image.fill(0)
						painter = QPainter(image)
						painter.setRenderHint(QPainter.RenderHint.Antialiasing)   # a hair-thin line at 1/8 size must still leave a trace
						painter.scale(scale, scale)
						painter.translate(-item.boundingRect().x(), -item.boundingRect().y())
						option = QStyleOptionGraphicsItem()
						option.rect = item.boundingRect().toRect()
						option.exposedRect = item.boundingRect()
						try:
							item.paint(painter, option, None)
						finally:
							painter.end()
						bare = not any(bytes(image.constBits()))
				except Exception:
					bare = False
				cache[key] = (item, box, signature, bare, now)
				if bare:
					found.append((item, box, signature))
		except Exception:
			found = []
		for key in [k for k in cache if k not in seen]:
			cache.pop(key, None)
		self._bare = found
		if _stats_log.ON:
			for item, box, _ in found:
				_stats_log.note('bare-found', f'{type(item).__name__}:{getattr(item, "name", None)} {round(box.width())}x{round(box.height())}')

	def _isBare(self, rect) -> bool:
		"""True when `rect` is the whole area of a bare container (see `_scanBare`) and nothing about that container changed since the scan.
		Anything else, and one rect in `LEVITY_QUICK_BARE_HEAL` seconds, goes the normal way."""
		if not self._bare:
			return False
		for item, box, signature in self._bare:
			try:
				if abs(rect.x() - box.x()) > 2 or abs(rect.y() - box.y()) > 2 or abs(rect.width() - box.width()) > 4 or abs(rect.height() - box.height()) > 4:
					continue
				if self._bareSignature(item) != signature:
					return False
			except RuntimeError:
				continue
			now = time.monotonic()
			if now - self._bareHealed > _BARE_HEAL:
				self._bareHealed = now
				return False
			return True
		return False

	def _coveredByLayer(self, rect) -> bool:
		"""True when `rect` lies inside the picture of a Quick layer that is fully opaque (`entry['covers']`, measured when the picture was
		made: every pixel's alpha is 255) and that layer is the topmost visible item there: the tiles under it are never seen, so a change
		reported there needs no repaint (the layer's own pictures are made by `renderLayers`). Only items that say `quickMayCover` are
		measured (the weather map). `LEVITY_QUICK_SKIP_COVERED=0` turns it off."""
		for entry in self._layers.values():
			covers = entry.get('covers')
			if covers is None:
				continue
			item = entry['item']
			try:
				if not item.isVisible() or item.effectiveOpacity() < 0.999 or not covers.contains(rect):
					continue
				for top in self.view.scene().items(rect):
					if top.isVisible() and top.opacity() > 0:
						if top is item:
							return True
						break
			except (RuntimeError, TypeError):
				continue
		return False

	@staticmethod
	def _opaqueArea(item, local, image):
		"""The layer's scene rectangle when its picture is fully opaque, else None (a corner or a hole shows what is behind)."""
		try:
			import numpy as np
			fmt = image.format()
			if fmt not in (QImage.Format.Format_ARGB32_Premultiplied, QImage.Format.Format_ARGB32, QImage.Format.Format_RGB32):
				return None
			if fmt != QImage.Format.Format_RGB32:
				w, h = image.width(), image.height()
				raw = np.frombuffer(image.constBits(), dtype=np.uint8, count=image.bytesPerLine() * h).reshape(h, image.bytesPerLine())
				if int(raw[:, 3:w * 4:4].min()) != 255:
					return None
			return item.mapToScene(local).boundingRect()
		except (RuntimeError, ValueError, TypeError):
			return None

	def _coverChanged(self, entry, now) -> None:
		"""A layer's picture was made again: when it no longer hides the ground (a base tile went missing) after rects under it were
		skipped, its whole area is marked and painted by the next sync, once."""
		before = entry.get('covers')
		entry['covers'] = now
		if before is not None and now is None:
			try:
				item = entry['item']
				self._markView(self.view.mapFromScene(item.sceneBoundingRect()).boundingRect().adjusted(-2, -2, 2, 2))
				self.update()
			except RuntimeError:
				pass

	def _namesFor(self, rect) -> str:
		"""The visible items under a changed rectangle, by class and key, for the sync log (`LEVITY_QUICK_SYNC_LOG`)."""
		try:
			names = []
			items = self.view.scene().items(rect)
			# the item that raised the rect has bounds that match it: name those first (`=`), then the top two
			for i in items:
				b = i.sceneBoundingRect()
				if abs(b.x() - rect.x()) < 3 and abs(b.y() - rect.y()) < 3 and abs(b.width() - rect.width()) < 6 and abs(b.height() - rect.height()) < 6:
					label = '=' + type(i).__name__ + ':' + str(getattr(i, 'key', '') or getattr(i, 'name', ''))[:28]
					if b.width() * b.height() > 200_000:   # a big one: say where it sits in the tree (class chain upward, and z), so it can be found
						chain, up = [], i.parentItem()
						while up is not None and len(chain) < 4:
							chain.append(type(up).__name__)
							up = up.parentItem()
						effect = i.graphicsEffect()
						label += f'[z{i.zValue():g} in {"<".join(chain)} {round(b.width())}x{round(b.height())}' + (f' effect {type(effect).__name__}' if effect is not None else '') + ']'
					names.append(label)
					if len(names) == 1:
						break
			for i in items:
				if i.isVisible():
					names.append(type(i).__name__ + ':' + str(getattr(i, 'key', '') or getattr(i, 'name', ''))[:28])
					if len(names) == 3:
						break
			return ' | '.join(names) or 'nothing'
		except Exception:   # noqa: BLE001 - a log helper never breaks a sync
			return '?'

	def sceneChanged(self, rects) -> None:
		if self.paused:
			self._allDirty = True   # everything is painted again on resume; no per-rect work meanwhile
			return
		if _stats_log.ON:
			_stats_log.note('scene-changed', f'{min(len(rects), 9)} rects' + (' (slide)' if self.slideMoving() else ''))
		self.thermal.touched(rects)
		if self.slideMoving():   # kept, and handled once when the step has landed (`endSlide`)
			kept = self.__dict__.setdefault('_deferredRects', [])
			kept.extend(QRectF(r) for r in rects)
			if len(kept) > 4000:
				whole = QRectF()
				for r in kept:
					whole = whole.united(r)
				self._deferredRects = [whole]
			self.totals['changes_deferred'] = self.totals.get('changes_deferred', 0) + len(rects)
			return
		_Log.limited('scene-changed', f'scene changed: {len(rects)} rects, first {[round(v) for v in rects[0].getRect()] if rects else None}', 40)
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
		self._dropPictures(rects)
		kept = []
		t_in = time.perf_counter()
		targets = {id(e.target) for e in self._effects.values()}
		foreign = self._foreign(targets) if targets else []
		region = self._boxRegion
		nodules = self._noduleBoxes()
		for rect in rects:
			if nodules and any(box.contains(rect) for box in nodules):   # the colon's nodules: their own card; the shadows and hover areas that overlap it do not change
				self.totals['changes_in_faces'] = self.totals.get('changes_in_faces', 0) + 1
				self._recheckSoon()
				continue
			if targets and region.contains(self.view.mapFromScene(rect).boundingRect()) and not any(rect.intersects(r) for r in foreign):
				self.totals['changes_in_faces'] = self.totals.get('changes_in_faces', 0) + 1
				if _WHY:
					self._why(rect)
				self._recheckSoon()
				continue
			if os.environ.get('LEVITY_QUICK_BOARD_RECTS'):
				targets = {id(e.target) for e in self._effects.values()}
				inbox = self._boxRegion.contains(self.view.mapFromScene(rect).boundingRect())
				hits = [i for i in self._foreign(targets) if rect.intersects(i)] if inbox else []
				print('[quick-board] tile-why nodules', [[round(v) for v in b.getRect()] for b in nodules], 'rect', [round(v) for v in rect.getRect()], 'inbox', inbox, 'foreign', len(hits), [self.__dict__.get('_foreignNames', {}).get(tuple(h.getRect()), '?') + str([round(v) for v in h.getRect()]) for h in hits[:6]], [type(i).__name__ for i in self.view.scene().items(rect)[:2]], flush=True)
				print('[quick-board] tile-dirty', [round(v) for v in rect.getRect()], [type(i).__name__ + ':' + str(getattr(i, 'key', '') or getattr(i, 'name', ''))[:24] + str([round(v) for v in i.sceneBoundingRect().getRect()]) for i in self.view.scene().items(rect)[:12] if i.isVisible()], flush=True)
			if _SKIP_BARE and self._isBare(rect):
				self.totals['dirty_bare'] = self.totals.get('dirty_bare', 0) + 1
				if _stats_log.ON:
					_stats_log.note('dirty-rect-skipped-bare', f'{round(rect.width())}x{round(rect.height())}', rect.width() * rect.height())
				continue
			if _SKIP_COVERED and self._coveredByLayer(rect):
				self.totals['dirty_under_layer'] = self.totals.get('dirty_under_layer', 0) + 1
				if _stats_log.ON:
					_stats_log.note('dirty-rect-skipped-under-layer', self._namesFor(rect))
				continue
			area = self.view.mapFromScene(rect).boundingRect().adjusted(-2, -2, 2, 2)
			if _stats_log.ON:
				_stats_log.note('dirty-rect', self._namesFor(rect), area.width() * area.height())
			self._markView(area)
			kept.append(rect)
		self.totals['ms_changes'] = self.totals.get('ms_changes', 0.0) + (time.perf_counter() - t_in) * 1000
		self._reap()
		if not self.__dict__.get('_reapPending'):   # (a removal reports nothing, so look again once the changes have stopped)
			self._reapPending = True
			QTimer.singleShot(350, self._reapLater)
		if kept:
			t0 = time.perf_counter()
			for rect in self._merged(kept):   # one `items()` per cluster of changes: every call runs the Python `boundingRect` of each candidate
				self._markMoved(rect)
			self.totals['ms_moved'] = self.totals.get('ms_moved', 0.0) + (time.perf_counter() - t0) * 1000
		self.update()

	@staticmethod
	def _merged(rects) -> list:
		out = []
		for r in rects:
			r = QRectF(r)
			again = True
			while again:
				again = False
				for o in out:
					if r.adjusted(-6, -6, 6, 6).intersects(o):
						r = r.united(o)
						out.remove(o)
						again = True
						break
			out.append(r)
		return out

	# Qt learns where an item was last painted only when a real view paints it; the board paints with `scene.render`, so a moved,
	# resized or re-effected item reports its NEW place as changed and its old picture stays in the tiles (a "pm" cut to a sliver,
	# "6a6a", a doubled edge). The board keeps where it painted each item and marks that old place too.
	@staticmethod
	def _painted(item) -> QRectF:
		box = item.sceneBoundingRect()
		effect = item.graphicsEffect()
		if effect is not None:
			try:
				box = box.united(item.mapRectToScene(effect.boundingRectFor(item.boundingRect())))
			except RuntimeError:
				pass
		return box

	def extraTargets(self) -> list:
		"""Goo texts (the melting clock): captured whole like a card, so a tile never holds part of a melt."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		scene, goo = self.view.scene(), []
		for item in sorted(Text._gooTexts, key=id):
			try:
				if item._gooInk and item.scene() is scene:
					goo.append(item)
			except RuntimeError:   # deleted
				Text._gooTexts.discard(item)
		holders = []
		for holder in list(Text._orbitHolders):
			try:
				if holder.scene() is scene and holder.childItems():
					holders.append(holder)
			except RuntimeError:
				Text._orbitHolders.discard(holder)
		return goo + sorted(holders, key=id) + [i for i in self.thermal.targets() if not i._gooInk]

	def _remember(self, block: QRect) -> None:
		t0 = time.perf_counter()
		bounds = self.__dict__.setdefault('_bounds', {})
		if len(bounds) > 60000:
			bounds.clear()
		for item in self.view.scene().items(self.view.mapToScene(block).boundingRect(), _BY_BOX):
			try:
				held = self.__dict__.setdefault('_boundItems', {})
				if held.get(id(item)) is item or item.flags() & _NO_CONTENTS:
					continue   # known already (`_markMoved` keeps a moved item's place up to date), or paints nothing itself (a container): what it holds is remembered on its own
				# (the item is held: while it is, no other object can take its `id`, which a short-lived overlay's picture otherwise did, and
				# then inherited the dead one's place as "where it was painted"; `_reap` lets go of it when it leaves the scene)
				bounds[id(item)] = self._painted(item)
				held[id(item)] = item
			except RuntimeError:
				continue
		self.totals['ms_remember'] = self.totals.get('ms_remember', 0.0) + (time.perf_counter() - t0) * 1000

	def _reapLater(self) -> None:
		self._reapPending = False
		self._reapAt = 0.0
		self._reap()

	def _reap(self) -> None:
		"""Items the board painted that have left the scene (a value change's outgoing picture, a hidden overlay deleted): Qt reports no change
		for a removed item, since it only knows where a real view painted it, so the place it was painted at is painted again here. At most every 0.2 s."""
		now = time.monotonic()
		if now - self.__dict__.get('_reapAt', 0.0) < 0.2:
			return
		self._reapAt = now
		held = self.__dict__.get('_boundItems')
		bounds = self.__dict__.get('_bounds')
		if not held or bounds is None:
			return
		scene = self.view.scene()
		gone = []
		for key, item in held.items():
			try:
				if not shiboken6.isValid(item) or item.scene() is not scene:
					gone.append(key)
			except RuntimeError:
				gone.append(key)
		if not gone:
			return
		for key in gone:
			held.pop(key, None)
			old = bounds.pop(key, None)
			if old is not None and len(gone) <= 200:
				self._markView(self.view.mapFromScene(old).boundingRect().adjusted(-2, -2, 2, 2))
		if len(gone) > 200:
			self._allDirty = True
		self.totals['reaped'] = self.totals.get('reaped', 0) + len(gone)
		self.update()

	def _markMoved(self, rect) -> None:
		bounds = self.__dict__.get('_bounds')
		if not bounds or os.environ.get('LEVITY_QUICK_BOARD_NOTRACK'):
			return
		# Walk the items held in `_boundItems` rather than `scene.items(rect)`: the scene's own index crashed the process in `items()` at start-up
		# (a segfault, in some runs, while the board settled), and everything `_markMoved` can act on is held here anyway.
		scene = self.view.scene()
		for item in list(self.__dict__.get('_boundItems', {}).values()):
			old = bounds.get(id(item))
			if old is None or not old.intersects(rect):   # (None: also every item that paints nothing, which `_remember` leaves out.) Where it was painted comes first: it is a stored rectangle, and `sceneBoundingRect()` runs the item's Python `boundingRect`, which for every held item on every change was 50 ms stalls on lev. A moved item's old place is among the reported changes too.
				continue
			try:
				if not shiboken6.isValid(item) or item.scene() is not scene or not item.sceneBoundingRect().intersects(rect):
					continue
				now = self._painted(item)
				if old != now:
					bounds[id(item)] = now   # it is painted there next
					self._markView(self.view.mapFromScene(old).boundingRect().adjusted(-2, -2, 2, 2))
					self.totals['moved_marks'] = self.totals.get('moved_marks', 0) + 1
			except RuntimeError:
				continue

	def _why(self, rect) -> None:
		"""``LEVITY_QUICK_WHY=1``: which item a change inside a captured card came from (the smallest item whose box holds the rect), counted by
		type, key or text and size; the bench prints the top of `whyCounts`. Names what makes a card be captured again and again."""
		from collections import Counter
		counts = self.__dict__.setdefault('whyCounts', Counter())
		best = None
		for item in self.view.scene().items(rect):
			try:
				box = item.sceneBoundingRect()
				if not item.isVisible() or not box.contains(rect.adjusted(1, 1, -1, -1)):
					continue
				if best is None or box.width() * box.height() < best[0]:
					best = (box.width() * box.height(), item)
			except RuntimeError:
				continue
		if best is None:
			counts[('?', '', tuple(round(v) for v in rect.getRect()))] += 1
			return
		item = best[1]
		name = str(getattr(item, 'key', '') or getattr(item, 'name', '') or getattr(item, 'text', '') or '')[:30]
		chain, up = [], item
		while up is not None and len(chain) < 3:
			chain.append(type(up).__name__)
			up = up.parentItem()
		counts[('/'.join(chain), name, tuple(round(v) for v in item.sceneBoundingRect().getRect()))] += 1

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

	def _noduleBoxes(self) -> list:
		"""Scene rects (a little padded) where a change is a nodule frame: the holders the colon's nodules live in and, while a nodule picture
		has just been put on screen (within 0.15 s), the clock's text box too, which Qt reports whole for it. The clock's digits are a card
		of their own, so what the tiles hold there (shadows, hover areas) does not change with a nodule."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		from LevityDash.lib.ui.frontends.PySide import texteffect
		now, blits = time.monotonic(), texteffect.ORBIT_STATS['blits']
		seen = self.__dict__.setdefault('_noduleBlits', [blits, 0.0])
		if blits != seen[0]:
			seen[0], seen[1] = blits, now
		recent = now - seen[1] < 0.15
		boxes, scene = [], self.view.scene()
		for holder in list(Text._orbitHolders):
			try:
				if holder.scene() is scene and holder.childItems() and holder.isVisible():
					boxes.append(holder.mapRectToScene(holder.childrenBoundingRect()).united(holder.sceneBoundingRect()).adjusted(-3, -3, 3, 3))
					if recent and holder.parentItem() is not None:
						boxes.append(holder.parentItem().sceneBoundingRect().adjusted(-3, -3, 3, 3))
			except RuntimeError:
				Text._orbitHolders.discard(holder)
		return boxes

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
		for effect in self._effects.values():   # what holds the cards (the band, the whole panel) is not over them: it draws nothing of its own there
			parent = effect.target.parentItem()
			while parent is not None:
				seen.add(id(parent))
				parent = parent.parentItem()
		for effect in self._effects.values():
			try:
				box = effect.target.sceneBoundingRect()
				for item in scene.items(box, _BY_BOX):
					if id(item) in seen or item.flags() & _NO_CONTENTS or _paintsNothing(item):
						continue
					parent = item
					while parent is not None and id(parent) not in targets:
						parent = parent.parentItem()
					if parent is not None:
						seen.add(id(item))
					elif item.shape().intersects(item.mapRectFromScene(box)):
						seen.add(id(item))
						found.append(item.sceneBoundingRect())
						if os.environ.get('LEVITY_QUICK_BOARD_RECTS'):
							self.__dict__.setdefault('_foreignNames', {})[tuple(found[-1].getRect())] = f'{type(item).__name__} z={item.zValue():g} parent={type(item.parentItem()).__name__}'
			except RuntimeError:
				continue
		# What sits over a card can change inside the second this list is kept: an overlay (a melting clock's picture) that appeared in it was
		# taken for part of the card, so its frames were skipped and never reached the tiles, and one that left it was too. When the list
		# is made again, the places that came or went are painted.
		before = {tuple(r.getRect()) for r in (cached[1] if cached is not None else [])}
		after = {tuple(r.getRect()) for r in found}
		self._foreignCache = (now, found)
		for rect in before ^ after:
			self._markView(self.view.mapFromScene(QRectF(*rect)).boundingRect().adjusted(-2, -2, 2, 2))
			self._foreignMarked = True
		return found

	def settleSoon(self, effect) -> None:
		"""A card that has just been captured again: once it has been quiet for 1.5 s, the tiles under it are painted once more. Whatever
		the board judged to lie inside the card while it changed (an overlay that came or went, a change left out because the list of
		overlays was a second old) then cannot stay in the tiles wrong: lev showed 27 cells of the clock's melt wrong for over 20 s."""
		timers = self.__dict__.setdefault('_settleTimers', {})
		timer = timers.get(effect.name)
		if timer is None:
			timer = timers[effect.name] = QTimer(self)
			timer.setSingleShot(True)
			timer.timeout.connect(lambda e=effect: self._settle(e))
		timer.start(1500)

	def _settle(self, effect) -> None:
		try:
			box = self._painted(effect.target)
		except RuntimeError:
			return
		self._markView(self.view.mapFromScene(box).boundingRect().adjusted(-4, -4, 4, 4))
		self.totals['settle_repaints'] = self.totals.get('settle_repaints', 0) + 1
		self.update()

	def _recheckSoon(self) -> None:
		"""A change was left out because it lay inside a card: look again once the overlay list has expired, in case it was not."""
		if self.__dict__.get('_recheckPending'):
			return
		self._recheckPending = True
		QTimer.singleShot(1100, self._recheck)

	def _recheck(self) -> None:
		self._recheckPending = False
		targets = {id(e.target) for e in self._effects.values()}
		if not targets:
			return
		self._foreignMarked = False
		self._foreign(targets)
		if self._foreignMarked:
			self.update()

	def _markView(self, area: QRect) -> None:
		vp = self.view.viewport().rect()
		clipped = area.intersected(vp)
		if clipped.isEmpty():
			# a change outside the viewport (or a viewport with no size yet, as the hidden window can have while the dashboard
			# builds): dropping it silently left tiles empty until something else repainted them
			_Log.limited('mark-dropped', f'tile mark dropped: area {area.getRect()} viewport {vp.getRect()}', 40)
			if vp.width() < 2 or vp.height() < 2:
				self._allDirty = True
			return
		area = clipped
		self._dirtyRects.append(QRect(area))
		for ty in range(area.top() // TILE, area.bottom() // TILE + 1):
			for tx in range(area.left() // TILE, area.right() // TILE + 1):
				self._dirtyTiles.add((tx, ty))

	def renderTiles(self) -> None:
		vp = self.view.viewport().rect()
		if vp.isEmpty():
			return
		if vp.size() != getattr(self, '_seenViewport', None):
			# the hidden window is laid out after hostResized has run (and again by the dashboard's own reflow): whatever was painted
			# for the old size sits at old places, so tiles and faces are made again from nothing
			if getattr(self, '_seenViewport', None) is not None:
				_Log.limited('viewport', f'viewport {self._seenViewport.width()}x{self._seenViewport.height()} -> {vp.width()}x{vp.height()}: everything repainted')
				self._tiles.clear()
				self._dirtyRects = []
				for effect in list(self._effects.values()):
					effect.dirty = True
			self._seenViewport = vp.size()
			self._allDirty = True
		everything = self._allDirty
		if self._allDirty:
			self._allDirty = False
			self._dirtyTiles = {(tx, ty) for ty in range(math.ceil(vp.height() / TILE)) for tx in range(math.ceil(vp.width() / TILE))}
			stale = [k for k in self._tiles if k[0] * TILE >= vp.width() or k[1] * TILE >= vp.height()]
			for k in stale:
				del self._tiles[k]
		if not self._dirtyTiles and not any(getattr(e, 'dirty', False) for e in self._effects.values()):
			return
		scene = self.view.scene()
		ratio = max(1.0, self.view.devicePixelRatioF())
		started = time.perf_counter()
		self._dirtyTiles = set()
		rects, self._dirtyRects = self._dirtyRects, []
		if everything:
			rects = [QRect(vp)]
		changed = False
		self.rendering = True
		try:
			# paint what changed, not whole tiles: an item is painted once per merged block of dirty rectangles (a clock digit is a
			# 60 px block, not a 384 px tile with the graph under it), and the block is copied into the tiles it overlaps
			blocks = self._merge(rects, vp)
			budget = self.__dict__.get('_sliceBudget')   # ms: set by `sync` (the timer's call), not by a direct `_sync` (a test or a bench wants it all now)
			for index, block in enumerate(blocks):
				if budget and index and not everything and (time.perf_counter() - started) * 1000 > budget:
					# a value change used to be one 150-200 ms call on the GUI thread (texts, graphs and a clock at once): what is left is
					# painted by the next call, a frame later, so no single call holds the thread for long
					for rest in blocks[index:]:
						self._dirtyRects.append(QRect(rest))
						for ty in range(rest.top() // TILE, rest.bottom() // TILE + 1):
							for tx in range(rest.left() // TILE, rest.right() // TILE + 1):
								self._dirtyTiles.add((tx, ty))
					self.totals['tile_slices'] = self.totals.get('tile_slices', 0) + 1
					self.update()
					break
				image = QImage(math.ceil(block.width() * ratio), math.ceil(block.height() * ratio), QImage.Format.Format_ARGB32_Premultiplied)
				image.setDevicePixelRatio(ratio)
				image.fill(Qt.GlobalColor.transparent)
				painter = QPainter(image)
				painter.setRenderHints(self.view.renderHints())
				self.tileOrigin = QPointF(block.topLeft())
				t0 = time.perf_counter()
				try:
					scene.render(painter, QRectF(0, 0, block.width(), block.height()), self.view.mapToScene(block).boundingRect(), Qt.AspectRatioMode.IgnoreAspectRatio)
				finally:
					painter.end()
				spent = (time.perf_counter() - t0) * 1000
				self._remember(block)
				if _stats_log.ON:
					_stats_log.note('block-render-ms', f'{block.width()}x{block.height()}', spent)
				self.totals['ms_scene_render'] = self.totals.get('ms_scene_render', 0.0) + spent
				if spent > 150 and _Log.on():
					_Log.limited('slow-block', f'slow block {spent:.0f} ms {block.getRect()} at dpr {ratio:g}', 40)
				if _Log.on():
					_Log.limited('cluster', lambda: f'block {block.getRect()} {_Log.stats(image)}', 150)
				self._stats['painted'] += 1
				self.totals['tiles_painted'] += 1
				image.setDevicePixelRatio(1.0)
				for ty in range(block.top() // TILE, block.bottom() // TILE + 1):
					for tx in range(block.left() // TILE, block.right() // TILE + 1):
						rect = QRect(tx * TILE, ty * TILE, min(TILE, vp.width() - tx * TILE), min(TILE, vp.height() - ty * TILE))
						part = rect.intersected(block)
						if part.isEmpty():
							continue
						old = self._tiles.get((tx, ty))
						size = (math.ceil(rect.width() * ratio), math.ceil(rect.height() * ratio))
						dx, dy = round((part.x() - rect.x()) * ratio), round((part.y() - rect.y()) * ratio)
						sx, sy = round((part.x() - block.x()) * ratio), round((part.y() - block.y()) * ratio)
						w, h = min(math.ceil(part.width() * ratio), size[0] - dx, image.width() - sx), min(math.ceil(part.height() * ratio), size[1] - dy, image.height() - sy)
						if w <= 0 or h <= 0:
							continue
						if old is not None and old[1].width() == size[0] and old[1].height() == size[1]:
							if _samePixels(old[1], dx, dy, image, sx, sy, w, h):
								if _stats_log.ON:
									_stats_log.note('tile-same-pixels', f'{tx}_{ty}', w * h)
								continue   # painted again with the same pixels: nothing to upload
							piece = old[1]   # QPainter detaches it when Qt still holds the picture it handed Quick, so no whole-tile copy here
						else:
							piece = QImage(size[0], size[1], QImage.Format.Format_ARGB32_Premultiplied)
							piece.fill(Qt.GlobalColor.transparent)
							old = None
						piece.setDevicePixelRatio(1.0)
						tile = QPainter(piece)
						tile.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
						tile.drawImage(QPoint(dx, dy), image, QRect(sx, sy, w, h))
						tile.end()
						piece.setDevicePixelRatio(ratio)
						if _Log.on():
							_Log.limited('tile', lambda: f'tile {tx}_{ty} rev {(old[0] + 1) if old else 1} part {w}x{h} {_Log.stats(piece)}', 200)
						if _stats_log.ON:
							_stats_log.note('tile-uploaded', f'{tx}_{ty}', w * h)
						self._stats['uploaded'] += 1
						self.totals['tiles_uploaded'] += 1
						self.totals['tile_bytes'] += piece.sizeInBytes()
						self.tileProvider.images[f'{tx}_{ty}'] = piece
						self._tiles[(tx, ty)] = [(old[0] + 1) if old else 1, piece, rect]
						changed = True
			self._captureStale(scene, ratio)
		finally:
			self.rendering = False
		self._stats['ms'] += (time.perf_counter() - started) * 1000
		self.totals['paint_ms'] += (time.perf_counter() - started) * 1000
		if changed:
			_Log.limited('rows', f'tileRows updated: {len(self._tiles)} tiles', 100)
			self.tileRows.update([
				{'id': f'{k[0]}_{k[1]}', 'tx': v[2].x(), 'ty': v[2].y(), 'tw': v[2].width(), 'th': v[2].height(), 'source': f'image://tiles/{k[0]}_{k[1]}/{v[0]}'}
				for k, v in sorted(self._tiles.items())
			])
		self._report()

	# -- live layers: displays that change on their own (the radar loop) --

	def _traceBigUpdates(self, scene) -> None:
		"""Diagnostic (only with the sync log): say who calls `update()` on an item that covers most of the window. A call
		made from Python is named by its three nearest callers; a repaint that Qt asks for itself (visibility, opacity,
		effects, geometry) never shows up here, which is an answer too."""
		try:
			area = scene.sceneRect().width() * scene.sceneRect().height()
			for item in scene.items():
				if getattr(item, '_quickBigTrace', False) or getattr(item, 'quickLayer', False):
					continue
				box = item.sceneBoundingRect()
				if box.width() * box.height() < 0.6 * area:
					continue
				item._quickBigTrace = True
				original = item.update

				def traced(*args, _original=original, _item=item):
					try:
						frames = traceback.extract_stack(limit=5)[:-1]
						where = ' < '.join(f'{os.path.basename(f.filename)}:{f.lineno}:{f.name}' for f in reversed(frames[-3:]))
						_stats_log.note('big-update-caller', f'{type(_item).__name__}:{getattr(_item, "name", None)} {where}')
					except Exception:
						pass
					return _original(*args)
				item.update = traced
				_stats_log.note('big-update-caller', f'(watching {type(item).__name__}:{getattr(item, "name", None)})')
		except Exception:
			pass

	def scanLayers(self) -> None:
		"""Adopt the items that say `quickLayer`: they stop painting into tiles and faces, are painted alone into a picture when they
		ask for an update, and Quick moves that picture with the card. Their own `update()` is what marks a change, so a card
		that merely slides never repaints them (and the card's face is not invalidated by every frame of the loop)."""
		now = time.monotonic()
		if now - self._layerScan < 3.0:
			return
		self._layerScan = now
		scene = self.view.scene()
		live = {}
		if _stats_log.ON:
			self._traceBigUpdates(scene)
		if _SKIP_BARE and now - getattr(self, '_bareScanned', 0.0) >= _BARE_RESCAN:
			self._bareScanned = now
			self._scanBare(scene)
		for item in scene.items():
			if not getattr(item, 'quickLayer', False):
				continue
			live[id(item)] = item
			if id(item) in self._layers:
				continue
			entry = {'item': item, 'dirty': True, 'rev': 0, 'size': None, 'order': len(self._layers) + next(self._layerSerial)}
			self._layers[id(item)] = entry
			item._quickSkip = True
			original = item.update

			def mark(*args, _entry=entry, _item=item, _board=self):
				_entry['dirty'] = True
				try:
					_board.update()
				except RuntimeError:
					pass
			item.update = mark
			item._quickUpdate = original
			self._markView(self.view.mapFromScene(item.sceneBoundingRect()).boundingRect().adjusted(-2, -2, 2, 2))
			_Log.write(f'layer adopted: {type(item).__name__} {item.sceneBoundingRect().getRect()}')
		for key in [k for k in self._layers if k not in live]:
			entry = self._layers.pop(key)
			self.layerProvider.images.pop(str(key), None)
			_Log.write('layer dropped')

	@staticmethod
	def _stackKey(entry) -> tuple:
		"""Where a layer stands in the scene's stacking: the `z` of the item and of each ancestor, outermost first; items of one
		`z` keep the reverse of adoption order (the scan finds the front one first)."""
		chain = []
		item = entry['item']
		while item is not None:
			chain.append(item.zValue())
			item = item.parentItem()
		return tuple(reversed(chain)), -entry['order']

	def renderLayers(self, ratio: float) -> None:
		from LevityDash.lib.ui.frontends.PySide.snapshot import renderSubtree
		rows = []
		for key, entry in sorted(self._layers.items(), key=lambda kv: self._stackKey(kv[1])):   # back to front, so a layer that is a child (map pins) lands over its parent (the map)
			item = entry['item']
			try:
				spin = getattr(item, 'quickSpin', None) if self.spins else None
				spin = spin() if spin is not None else None
				if bool(spin) != bool(item._spinning if hasattr(item, '_spinning') else False):
					item._spinning = bool(spin)   # drawn still from now on (or turning again by itself)
					_Log.write(f'layer spin {"on" if spin else "off"}: {type(item).__name__}:{getattr(item, "part", "")} {item.sceneBoundingRect().getRect()}')
					entry['dirty'] = True
				if entry['dirty']:
					entry['dirty'] = False
					item._quickDrawing = True
					t_r = time.perf_counter()
					try:
						got = renderSubtree(item, ratio)
					finally:
						item._quickDrawing = False
					if _stats_log.ON:
						_stats_log.note('layer-render-ms', type(item).__name__ + ':' + str(getattr(item, 'part', '')), (time.perf_counter() - t_r) * 1000)
					if got is not None:
						pixmap, local = got
						entry['local'] = local
						entry['rev'] += 1
						picture = pixmap.toImage()
						self.layerProvider.images[str(key)] = picture
						if _SKIP_COVERED and getattr(item, 'quickMayCover', False):
							self._coverChanged(entry, self._opaqueArea(item, local, picture))
						self.totals['layer_renders'] = self.totals.get('layer_renders', 0) + 1
						kind = f'layer:{type(item).__name__}'
						self.totals[kind] = self.totals.get(kind, 0) + 1
					else:
						entry['dirty'] = False
				local = entry.get('local')
				if local is None or not item.isVisible():
					continue
				box = QRectF(self.view.mapFromScene(item.mapToScene(local)).boundingRect())
				clip = self.clipOf(item, box)
				pivot = (0.0, 0.0)
				if spin:   # where the turning picture's pivot is inside it, in view pixels
					centre = self.view.mapFromScene(item.mapToScene(spin[1]))
					pivot = (centre.x() - box.x(), centre.y() - box.y())
				rows.append({'id': str(key), 'lx': box.x(), 'ly': box.y(), 'lw': box.width(), 'lh': box.height(), 'lopacity': item.effectiveOpacity(),
					'source': f'image://layers/{key}/{entry["rev"]}', 'clipx': clip.x(), 'clipy': clip.y(), 'clipw': max(0.0, clip.width()), 'cliph': max(0.0, clip.height()),
					'spin': spin[0] if spin else 0.0, 'pivx': pivot[0], 'pivy': pivot[1], **self.cutFields(item, clip, box)})
			except RuntimeError:
				continue
		if _stats_log.ON:
			t_u = time.perf_counter()
			self.layerRows.update(rows)
			_stats_log.note('step-ms', 'layerRows.update', (time.perf_counter() - t_u) * 1000)
			return
		self.layerRows.update(rows)

	spins = os.environ.get('LEVITY_QUICK_SPIN', '1').lower() not in ('0', 'false', 'no')   # turning layers (the radar's sweep) are turned by Quick

	sprites = os.environ.get('LEVITY_QUICK_SPRITES', '1').lower() not in ('0', 'false', 'no')

	def setSprite(self, key: str, atlas, cols: int, rows: int, frames: int, fps: float, rect, opacity: float, shown: bool, cell=(1.0, 1.0), offsets=()) -> None:
		"""A looping picture drawn by Quick alone (the clock colon's nodules): ``atlas`` holds ``frames`` cells of ``rect``'s size in a
		``cols`` x ``rows`` grid (of ``cell`` size in view pixels, placed at ``offsets`` inside ``rect``) and is uploaded when given (None keeps the last one); Quick shows cell ``floor(now * fps) mod frames`` by itself."""
		serials = self.__dict__.setdefault('_spriteSerials', {})
		held = self.__dict__.setdefault('_sprites', {})
		if atlas is not None:
			serials[key] = serials.get(key, 0) + 1
			if os.environ.get('LEVITY_SPRITE_LOG'):
				import resource, logging; logging.getLogger('LevityDash').warning(f'sprite {key}: atlas {atlas.width()}x{atlas.height()} {atlas.sizeInBytes() // 1024} KB, {frames} frames, upload {serials[key]}, rss {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB')
			self.facesProvider.images[f'sprite-{key}'] = atlas
			self.totals['sprite_uploads'] = self.totals.get('sprite_uploads', 0) + 1
			self.totals['sprite_bytes'] = self.totals.get('sprite_bytes', 0) + atlas.sizeInBytes()
		if key not in serials:
			return
		row = {'id': key, 'sx': rect.x(), 'sy': rect.y(), 'sw': rect.width(), 'sh': rect.height(), 'sopacity': opacity,
			'source': f'image://faces/sprite-{key}/{serials[key]}', 'cols': cols, 'rows': rows, 'frames': frames, 'fps': float(fps), 'shown': bool(shown), 'cellw': float(cell[0]), 'cellh': float(cell[1]), 'offs': list(offsets)}
		if held.get(key) != row:
			held[key] = row
			self.spriteRows.update([dict(r) for r in held.values()])

	def dropSprite(self, key: str) -> None:
		held = self.__dict__.get('_sprites', {})
		if held.pop(key, None) is not None:
			self.spriteRows.update([dict(r) for r in held.values()])
		self.__dict__.get('_spriteSerials', {}).pop(key, None)
		self.facesProvider.images.pop(f'sprite-{key}', None)

	def sceneImage(self, scale: float) -> QImage:
		"""The dashboard's items alone (no sky, no glass pass) at the scene's size times ``scale``: one ``scene.render`` on the GUI thread
		into an image, with the board's own paint hooks told to draw the captured cards as they are (`shotDrawing`). It never reaches the render thread, so
		a screenshot taken this way costs the drawing nothing. The same picture the QPainter board's ``mode=scene`` gives."""
		from LevityDash.lib.ui.colors import theme
		scene = self.view.scene()
		rect = scene.sceneRect()
		image = QImage((rect.size() * scale).toSize(), QImage.Format.Format_RGB32)
		image.fill(theme.color('background').QColor)
		painter = QPainter(image)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		self.shotDrawing = True
		try:
			scene.render(painter, QRectF(image.rect()), rect)
		finally:
			painter.end()
			self.shotDrawing = False
		return image

	def sceneImageAsync(self, scale: float, done, strips: int = 8) -> None:
		"""`sceneImage` in horizontal strips, one per event-loop turn, so that no single call holds the GUI thread for the whole picture (one
		call took 190 ms on lev, each strip a few tens). The strips are drawn a few frames apart, which a screenshot does not mind. ``done(image)``
		is called on the GUI thread with the finished picture; one picture at a time is made, and a request made meanwhile gets that one."""
		waiting = self.__dict__.setdefault('_shotWaiting', [])
		waiting.append(done)
		if self.__dict__.get('_shotActive'):
			return
		from LevityDash.lib.ui.colors import theme
		scene = self.view.scene()
		rect = scene.sceneRect()
		image = QImage((rect.size() * scale).toSize(), QImage.Format.Format_RGB32)
		image.fill(theme.color('background').QColor)
		self._shotActive = True
		state = {'n': 0}

		def finish(result):
			self._shotActive = False
			callbacks, self._shotWaiting = list(self._shotWaiting), []
			for callback in callbacks:
				callback(result)

		def step():
			try:
				n = state['n']
				top, bottom = image.height() * n // strips, image.height() * (n + 1) // strips
				if bottom > top:
					painter = QPainter(image)
					painter.setRenderHint(QPainter.RenderHint.Antialiasing)
					self.shotDrawing = True
					layers = [e['item'] for e in self._layers.values()]
					for item in layers:
						item._quickDrawing = True   # a picture of the items: the layers (the map) paint themselves too, they have no tiles here
					try:
						# only this strip is exposed, so the items outside it are not painted at all (a clip would still paint them)
						height = rect.height() * (bottom - top) / image.height()
						scene.render(painter, QRectF(0, top, image.width(), bottom - top), QRectF(rect.x(), rect.y() + rect.height() * top / image.height(), rect.width(), height), Qt.AspectRatioMode.IgnoreAspectRatio)
					finally:
						painter.end()
						self.shotDrawing = False
						for item in layers:
							item._quickDrawing = False
				state['n'] += 1
			except RuntimeError:
				finish(None)
				return
			if state['n'] >= strips:
				finish(image)
			else:
				QTimer.singleShot(0, step)
		step()

	def verify(self) -> list:
		"""Compare what the retained tiles hold with one fresh paint of the whole view: the places where they differ by more than a
		little, as (x, y, w, h, worst difference). A tile that was painted block by block and came out wrong shows up here."""
		vp = self.view.viewport().rect()
		ratio = max(1.0, self.view.devicePixelRatioF())
		scene = self.view.scene()
		fresh = QImage(math.ceil(vp.width() * ratio), math.ceil(vp.height() * ratio), QImage.Format.Format_ARGB32_Premultiplied)
		fresh.setDevicePixelRatio(ratio)
		fresh.fill(Qt.GlobalColor.transparent)
		painter = QPainter(fresh)
		painter.setRenderHints(self.view.renderHints())
		self.rendering = True
		self.tileOrigin = QPointF(0, 0)
		try:
			scene.render(painter, QRectF(0, 0, vp.width(), vp.height()), self.view.mapToScene(vp).boundingRect(), Qt.AspectRatioMode.IgnoreAspectRatio)
		finally:
			painter.end()
			self.rendering = False
		fresh.setDevicePixelRatio(1.0)
		held = QImage(fresh.size(), QImage.Format.Format_ARGB32_Premultiplied)
		held.fill(Qt.GlobalColor.transparent)
		painter = QPainter(held)
		for (tx, ty), (_rev, piece, rect) in self._tiles.items():
			copy = piece.copy()
			copy.setDevicePixelRatio(1.0)
			painter.drawImage(QPoint(round(rect.x() * ratio), round(rect.y() * ratio)), copy)
		painter.end()
		if os.environ.get('LEVITY_VERIFY_DUMP'):
			fresh.save(os.environ['LEVITY_VERIFY_DUMP'] + '-fresh.png')
			held.save(os.environ['LEVITY_VERIFY_DUMP'] + '-held.png')
		bad = []
		step = 32
		for y in range(0, fresh.height(), step):
			for x in range(0, fresh.width(), step):
				a = fresh.copy(x, y, min(step, fresh.width() - x), min(step, fresh.height() - y))
				b = held.copy(x, y, min(step, held.width() - x), min(step, held.height() - y))
				if a != b:
					worst = 0
					for j in range(0, a.height(), 4):
						for i in range(0, a.width(), 4):
							ca, cb = a.pixelColor(i, j), b.pixelColor(i, j)
							worst = max(worst, abs(ca.red() - cb.red()), abs(ca.green() - cb.green()), abs(ca.blue() - cb.blue()), abs(ca.alpha() - cb.alpha()))
					if worst > 24:
						bad.append((round(x / ratio), round(y / ratio), round(step / ratio), round(step / ratio), worst))
		return bad

	@staticmethod
	def _merge(rects, vp: QRect) -> list:
		"""Blocks that cover ``rects``: rectangles that touch (within 6 px) are joined until none do; more than ten blocks, or blocks
		together over half the view, become one."""
		blocks = [QRect(r) for r in rects if not r.isEmpty()]
		changed = True
		while changed and len(blocks) > 1:
			changed = False
			out = []
			for r in blocks:
				for i, o in enumerate(out):
					if o.adjusted(-6, -6, 6, 6).intersects(r):
						out[i] = o.united(r)
						changed = True
						break
				else:
					out.append(r)
			blocks = out
		if len(blocks) > 10 or sum(b.width() * b.height() for b in blocks) > 0.5 * vp.width() * vp.height():
			united = QRect()
			for b in blocks:
				united = united.united(b)
			blocks = [united] if not united.isEmpty() else []
		return [b.intersected(vp) for b in blocks if not b.intersected(vp).isEmpty()]

	def _captureStale(self, scene, ratio: float) -> None:
		"""A card whose content changed but that lies in no dirty tile (its changes are ignored by the tiles, since the tiles do not
		hold it) is painted alone into a scratch picture, so its effect takes the new face. Nothing else is repainted."""
		for effect in list(self._effects.values()):
			if not getattr(effect, 'dirty', False):
				continue
			if getattr(effect, 'sliding', None) and effect.sliding():
				QTimer.singleShot(300, self.update)
				continue   # the capture would be put off anyway: painting the card now only costs
			try:
				target = effect.target
				block = self.view.mapFromScene(target.mapToScene(target.boundingRect())).boundingRect().adjusted(-1, -1, 1, 1)
				if block.isEmpty() or block.width() > 4000 or block.height() > 4000:
					effect.dirty = False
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
				self.totals['face_passes'] = self.totals.get('face_passes', 0) + 1
				effect.dirty = False   # (a card that draws nothing this way, e.g. hidden, should not be asked again)
			except RuntimeError:
				continue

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
						self._slideRow(row, row['_border'])
					return rows
				row = dict(known[2])
				local = border.path().boundingRect()
				rect = self.view.mapFromScene(border.mapToScene(local)).boundingRect()
				clip = self.clipOf(border, QRectF(rect))
				row.update(cx=rect.x(), cy=rect.y(), cw=rect.width(), ch=rect.height(), copacity=border.effectiveOpacity(), z=border.zValue(),
					clipx=clip.x(), clipy=clip.y(), clipw=max(0.0, clip.width()), cliph=max(0.0, clip.height()), **self.cutFields(border, clip, QRectF(rect)))
				self._slideRow(row, border)
				out.append(row)
			except RuntimeError:
				continue
		out.sort(key=lambda c: c['id'])
		return out

	def slideCard(self, border) -> bool:
		slide = self._slide
		return slide is not None and not slide['hold'] and id(border.parentItem()) in slide['cards']

	def _slideRow(self, row, border) -> None:
		slide = self._slide
		panel = border.parentItem()
		mine = slide['cards'].get(id(panel)) if slide is not None else None
		if mine is None:
			row.update(sdx=0.0, sdy=0.0, sdur=0, sser=slide['serial'] if slide is not None and slide['hold'] else 0)
			return
		dx, dy, clip, shx, shy = mine
		row.update(sdx=dx, sdy=dy, sdur=0 if slide['hold'] else slide['duration'], sser=slide['serial'])
		if not slide['hold']:
			row.update(cx=row['cx'] + shx, cy=row['cy'] + shy, copacity=1.0, clipx=clip.x(), clipy=clip.y(), clipw=max(0.0, clip.width()), cliph=max(0.0, clip.height()), **self.cutFields(border, clip, QRectF(row['cx'] + shx, row['cy'] + shy, row['cw'], row['ch']), (dx, dy)))

	def _sgReady(self) -> None:
		try:
			self.api = self.quick.rendererInterface().graphicsApi().name
		except Exception as error:  # noqa: BLE001
			self.api = f'unknown ({error!r})'
		print(f'[quick-board] graphics api: {self.api}', flush=True)
		_Log.write(f'graphics api: {self.api}')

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
			'scene_graph_errors': list(self.sgErrors), 'totals': dict(self.totals), 'captures_by_card': dict(self.__dict__.get('perCard', {})), 'capture_bytes_by_card': dict(self.__dict__.get('perCardBytes', {})), 'hand_over_ms_by_card': dict(self.__dict__.get('perCardMs', {})),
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

	# -- a band step handled in Quick --

	slides = os.environ.get('LEVITY_QUICK_SLIDE', '1').lower() not in ('0', 'false', 'no')

	def beginSlide(self, band, plan, duration_ms: int) -> bool:
		t0 = time.perf_counter()
		try:
			return self._beginSlide(band, plan, duration_ms)
		finally:
			self.totals['ms_begin_slide'] = self.totals.get('ms_begin_slide', 0.0) + (time.perf_counter() - t0) * 1000

	def _beginSlide(self, band, plan, duration_ms: int) -> bool:
		"""A band step moves its cards by pictures: ``plan`` is (card, QPixmap of it, its rect in its own coordinates, scene distance
		along the band) for each card on show at either end. The scene does not move until the step lands (`endSlide`), so Python does
		nothing per frame: Quick's own animation moves the lens and the picture of each card (layer.qml `prog`)."""
		if self._slide is not None and self._slide.get('hold'):
			self._dropSlide()   # the last step landed and its pictures wait for the cards to be captured again: this step's pictures replace them (refusing sent the step down the old, dear path)
		if not self.slides or self._slide is not None or not plan:
			return False
		self._slideT0 = time.monotonic()
		serial = self.__dict__.get('_slideSerial', 0) + 1
		self._slideSerial = serial
		viewRect = QRectF(self.view.viewport().rect())
		rows, cards = [], {}
		try:
			for index, (card, pixmap, rect, delta, shift) in enumerate(plan):
				origin = card.mapToScene(rect.topLeft()) + QPointF(*shift)   # where it starts from: a card that wraps comes in from the far end
				top = self.view.mapFromScene(origin)
				here = self.view.mapFromScene(card.mapToScene(rect.topLeft()))
				box = self.view.mapFromScene(card.mapToScene(rect)).boundingRect()
				b = self.view.mapFromScene(origin + QPointF(*delta))
				dx, dy = float(b.x() - top.x()), float(b.y() - top.y())
				name = f's{serial}_{index}'
				image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
				self.facesProvider.images[name] = image
				clip = self.clipOf(card, QRectF(viewRect))
				rows.append({'id': name, 'fx': float(top.x()), 'fy': float(top.y()), 'fw': float(box.width()), 'fh': float(box.height()), 'fopacity': 1.0,   # a card out of sight now is at opacity 0 until it lands; its picture is not
					'source': f'image://faces/{name}/{serial}', 'clipx': clip.x(), 'clipy': clip.y(), 'clipw': max(0.0, clip.width()), 'cliph': max(0.0, clip.height()),
					**self.cutFields(card, clip, QRectF(top.x(), top.y(), box.width(), box.height()), (dx, dy)), 'sdx': dx, 'sdy': dy, 'sdur': int(duration_ms), 'sser': serial})
				cards[id(card)] = (dx, dy, clip, float(top.x() - here.x()), float(top.y() - here.y()))
				if os.environ.get('LEVITY_QUICK_SLIDE_DEBUG'):
					image.save(f"/tmp/slide-img-{index}.png")
					print(f'[slide] card {type(card).__name__} at {top.x()},{top.y()} {box.width()}x{box.height()} moves {dx:.0f},{dy:.0f} clip {clip.getRect()} opacity {card.effectiveOpacity()} visible {card.isVisible()} image {image.width()}x{image.height()}', flush=True)
		except RuntimeError:
			return False
		effects = {e.name: e for e in self._effects.values() if any(e.target is c[0] or c[0].isAncestorOf(e.target) for c in plan)}
		self._slide = {'t0': time.monotonic(), 'moving': False, 'band': band, 'effects': effects, 'serial': serial, 'duration': int(duration_ms), 'rows': rows, 'cards': cards, 'order': [c[0] for c in plan], 'hold': False, 'names': [r['id'] for r in rows]}
		self.totals['slides'] = self.totals.get('slides', 0) + 1
		self._lastKey = None
		self._sigLast = None
		self.sync()
		self._slide['moving'] = True   # from here the pictures move by themselves
		return True

	def endSlide(self, band) -> None:
		"""The step landed (the scene moved to its end places): the pictures stay, at their end places, until the band's own picture of
		the new layout lands; the lens rows jump to their end places at the same moment their offsets go to zero."""
		slide = self._slide
		if slide is None or slide['band'] is not band:
			return
		serial = slide['serial'] + 1
		self._slideSerial = max(self.__dict__.get('_slideSerial', 0), serial)
		serial = self._slideSerial
		for row, plan in zip(slide['rows'], slide['order']):
			row.update(fx=row['fx'] + row['sdx'], fy=row['fy'] + row['sdy'], sdx=0.0, sdy=0.0, sdur=0, sser=serial)
			try:
				row['fopacity'] = plan.effectiveOpacity() if plan.effectiveOpacity() > 0 else row['fopacity']   # a card that left is out of sight, hold what was
			except RuntimeError:
				pass
		slide['cards'] = {k: (0.0, 0.0, v[2], 0.0, 0.0) for k, v in slide['cards'].items()}
		slide['serial'] = serial
		slide['hold'] = True
		slide['moving'] = False
		slide['wait'] = {name: e.__dict__.get('captures', 0) for name, e in slide['effects'].items()}
		for e in slide['effects'].values():
			e.dirty = True   # the cards are at their end places: look at each again
		if not slide['wait']:
			self._dropSlide()
		else:
			QTimer.singleShot(3000, lambda slide=slide: self._dropSlide(slide))   # a picture that never comes must not leave the stand-ins up (this step's: a later step is not its to drop)
		self._lastKey = None
		self._sigLast = None
		late, self._deferredRects = self.__dict__.get('_deferredRects', []), []
		if late:
			self.sceneChanged(late)   # what changed while the pictures moved
		self.update()

	def faceDone(self, effect) -> None:
		"""A card's picture was taken again (the same pixels or not): the step's stand-in for it can go once every card has one."""
		effect.captures = effect.__dict__.get('captures', 0) + 1
		slide = self._slide
		if slide is not None and slide.get('hold') and effect.name in slide.get('wait', {}) and effect.captures > slide['wait'][effect.name]:
			slide['wait'].pop(effect.name, None)
			if not slide['wait']:
				QTimer.singleShot(60, lambda slide=slide: self._dropSlide(slide))   # the Quick scene draws the pictures first (this step's: a timer left over from it killed the NEXT step's pictures 30-170 ms in, so the cards did not slide and jumped when the step landed)

	def cardPicture(self, card, scale):
		"""A picture of ``card`` painted now, wherever it is (a card half out of its band, or off screen, has no whole picture on the
		board). Its capture effects are off for the moment, which `renderSubtree` needs. A picture made while the board was idle
		(`prepare`) is used when nothing under the card has changed since (`sceneChanged` drops it then)."""
		cache = self.__dict__.setdefault('_pics', {})
		hit = cache.get(id(card))
		if hit is not None and hit[0] is card and hit[1] == scale:
			self.totals['pic_hits'] = self.totals.get('pic_hits', 0) + 1
			return hit[2]
		t0 = time.perf_counter()
		drawn = self._drawCard(card, scale)
		self.totals['pic_made'] = self.totals.get('pic_made', 0) + 1
		self.totals['ms_pictures'] = self.totals.get('ms_pictures', 0.0) + (time.perf_counter() - t0) * 1000
		if drawn is not None:
			cache[id(card)] = [card, scale, drawn, 1]   # 1: the change report of our own drawing (the effects are switched off and on) comes next and says nothing
		return drawn

	def _drawCard(self, card, scale):
		from LevityDash.lib.ui.frontends.PySide.snapshot import renderSubtree
		effects = [e for e in self._effects.values() if e.target is card or card.isAncestorOf(e.target)]
		state = [(e, e.dirty) for e in effects]
		for e in effects:
			e.setEnabled(False)
		try:
			return renderSubtree(card, scale, skip=[e.target for e in effects if self.thermal.hides(e.target)])   # those numbers are Quick's
		finally:
			for e, dirty in state:
				e.setEnabled(True)
				e.dirty = dirty

	def watchBand(self, band) -> None:
		"""A band that steps by pictures asks to be prepared ahead: twice a second each one makes the next step's pictures, in the
		last seconds before it (`Band.prepareSlide`)."""
		import weakref
		bands = self.__dict__.setdefault('_bands', weakref.WeakSet())
		if band in bands:
			return
		bands.add(band)
		if self.__dict__.get('_prepTimer') is None:
			self._prepTimer = QTimer(self)
			self._prepTimer.setInterval(250)
			self._prepTimer.timeout.connect(lambda: [b.prepareSlide() for b in list(self._bands)])
			self._prepTimer.start()

	def prepare(self, cards, scale) -> int:
		"""Makes (or refreshes) the pictures of the cards a band's next step will move, while the board is idle, one per call so no
		call costs more than one card. Returns how many are still missing."""
		cache = self.__dict__.setdefault('_pics', {})
		missing = [c for c in cards if (cache.get(id(c)) or (None, None))[0] is not c or cache[id(c)][1] != scale]
		if missing and self._slide is None:
			self.cardPicture(missing[0], scale)
			return len(missing) - 1
		return len(missing)

	def _dropPictures(self, rects) -> None:
		"""A change under a card's place makes its prepared picture stale (a move of the card counts: it is made again before the step)."""
		cache = self.__dict__.get('_pics')
		if not cache:
			return
		for key, (card, _scale, _drawn, own) in list(cache.items()):
			if own:
				cache[key][3] = 0
				continue
			try:
				box = card.sceneBoundingRect()
				hit = next((r for r in rects if box.intersects(r)), None)
				if hit is not None:
					del cache[key]
					if os.environ.get('LEVITY_QUICK_PIC_DEBUG'):
						print('[pic] dropped', type(card).__name__, [round(v) for v in hit.getRect()], [type(i).__name__ for i in self.view.scene().items(hit)[:3]], flush=True)
			except RuntimeError:
				del cache[key]

	def _dropSlide(self, only=None) -> None:
		if only is not None and self._slide is not only:
			return   # a timer of an earlier step: that step is gone already
		slide, self._slide = self._slide, None
		if slide is None:
			return
		if os.environ.get('LEVITY_QUICK_SLIDE_DEBUG'):
			import traceback
			print(f'[slide] dropped serial {slide["serial"]} after {(time.monotonic() - slide["t0"]) * 1000:.0f} ms hold {slide.get("hold")} moving {slide.get("moving")} by', ' < '.join(f'{f.name}:{f.lineno}' for f in reversed(traceback.extract_stack()[-5:-1])), flush=True)
		for name in slide['names']:
			self.facesProvider.images.pop(name, None)
		self._lastKey = None
		self._sigLast = None
		late, self._deferredRects = self.__dict__.get('_deferredRects', []), []
		if late:
			self.sceneChanged(late)
		self.update()

	_slide = None

	def faceList(self) -> list:
		out = super().faceList()
		slide = self._slide
		boxed = list(out)
		if slide is not None:
			# the band's own picture (the old layout) is not drawn while the step's pictures are
			out = [f for f in out if f['id'] not in slide['effects']]
			out = out + [dict(r) for r in slide['rows']]
			boxed = boxed + [dict(r, fx=r['fx'] + r['sdx'], fy=r['fy'] + r['sdy']) for r in slide['rows']] + [dict(r) for r in slide['rows']]
		now = [QRect(round(f['fx']), round(f['fy']), round(f['fw']), round(f['fh'])).adjusted(-3, -3, 3, 3) for f in boxed]
		old = getattr(self, '_prevBoxes', [])
		self._prevBoxes = now
		self._boxes = now + old
		region = QRegion()
		for box in self._boxes:
			region = region.united(QRegion(box))
		self._boxRegion = region
		hidden = {e.name for e in self._effects.values() if self.thermal.hides(e.target)}
		return [f for f in out if f['id'] not in hidden]   # lava and ice stand there instead

	_tickKey = None
	_lastSyncAt = 0.0

	def _quiet(self) -> bool:
		"""True when a sync now would find nothing to do: no tile, face or layer is marked, no slide runs, the cards and the turning layers
		stand as at the last sync, and it was less than `_TICK_MAX` ago."""
		now = time.monotonic()
		if now - self._lastSyncAt >= _TICK_MAX or self._lastKey is None:
			return False
		if self._allDirty or self._dirtyTiles or self._dirtyRects or self._slide is not None or self.__dict__.get('_pending'):
			return False
		if any(getattr(e, 'dirty', False) for e in self._effects.values()) or any(e['dirty'] for e in self._layers.values()):
			return False
		try:
			spins = tuple(bool(getattr(e['item'], 'quickSpin', lambda: None)()) for e in self._layers.values()) if self.spins else ()
			key = (self._cardSignature(), spins)
		except Exception:   # noqa: BLE001 - when in doubt, sync
			return False
		if key != self._tickKey:
			self._tickKey = key
			return False
		return True

	def _tick(self) -> None:
		"""The safety-net timer: a sync, unless `_quiet` says there is nothing to find."""
		if not self.paused and self._quiet():
			self.totals['ticks_skipped'] = self.totals.get('ticks_skipped', 0) + 1
			if _stats_log.ON:
				_stats_log.note('tick', 'skipped')
			return
		if _stats_log.ON:
			_stats_log.note('tick', 'synced')
		self.sync()

	def sync(self) -> None:
		self._lastSyncAt = time.monotonic()
		if self.paused:
			self.totals['paused_syncs'] = self.totals.get('paused_syncs', 0) + 1
			return
		started = time.perf_counter()
		if _stats_log.ON:
			f = sys._getframe(1)
			_stats_log.note('sync-called-from', f'{f.f_code.co_name}:{f.f_lineno}')
		self._sliceBudget = SLICE_MS
		try:
			self._sync()
		finally:
			self._sliceBudget = None
			if _stats_log.ON:
				_stats_log.note('sync-ms', 'all', (time.perf_counter() - started) * 1000)
			self.totals['sync_calls'] += 1
			self.totals['sync_ms'] += (time.perf_counter() - started) * 1000

	def _sync(self) -> None:
		from .. import itemLifetime
		if itemLifetime.quitting:
			return
		if self.slideMoving():
			self.totals['sync_deferred'] = self.totals.get('sync_deferred', 0) + 1
			return
		try:
			if nativeText():
				self.syncText()
			if _stats_log.ON:
				t = time.perf_counter()
				self.scanLayers()
				t1 = time.perf_counter()
				self.renderTiles()
				t2 = time.perf_counter()
				self.renderLayers(max(1.0, self.view.devicePixelRatioF()))
				t3 = time.perf_counter()
				_stats_log.note('step-ms', 'scanLayers', (t1 - t) * 1000)
				_stats_log.note('step-ms', 'renderTiles', (t2 - t1) * 1000)
				_stats_log.note('step-ms', 'renderLayers', (t3 - t2) * 1000)
			else:
				self.scanLayers()
				self.renderTiles()
				self.renderLayers(max(1.0, self.view.devicePixelRatioF()))
		except RuntimeError:
			_Log.stack('sync: RuntimeError (the tile pass is skipped)')
			return
		except Exception:  # noqa: BLE001
			_Log.stack('sync: tile pass raised')
			raise
		try:
			# the cards and faces are worked out again only when a card moved or changed, or once a second (glass settings, the
			# light): at idle most syncs are an animation inside a card, which changes neither
			now = time.monotonic()
			t4 = time.perf_counter()
			sig = self._cardSignature()
			if _stats_log.ON:
				_stats_log.note('step-ms', 'cardSignature', (time.perf_counter() - t4) * 1000)
			moved = self._lastKey is None or sig != self.__dict__.get('_sigLast') or now - self.__dict__.get('_sigAt', 0.0) > 1.0
			t5 = time.perf_counter()
			self.thermal.sync(moved)   # first: a number that goes hands over to the label's own picture in the same pass
			if _stats_log.ON:
				_stats_log.note('step-ms', 'thermal.sync', (time.perf_counter() - t5) * 1000)
			if moved or self._lastKey is None:
				self._sigLast, self._sigAt = sig, now
				t6 = time.perf_counter()
				super().sync()
				if _stats_log.ON:
					_stats_log.note('step-ms', 'cards+faces (base sync)', (time.perf_counter() - t6) * 1000)
			else:
				self.totals['sync_skipped'] = self.totals.get('sync_skipped', 0) + 1
		except Exception:  # noqa: BLE001
			_Log.stack('sync: base layer raised')
			raise
		_Log.limited('sync', f'sync ok: cards {len(self.cardRows.rows)} faces {len(self._faces)}', 20)

	def slideMoving(self) -> bool:
		"""True while a band step's pictures are on their way: nothing under them needs the tiles or the cards' pictures to be made
		again until they land (a card that changed mid-slide shows it after landing), and doing it then costs the slide its frames."""
		slide = self._slide
		if slide is None or slide['hold'] or not slide.get('moving'):
			return False
		return time.monotonic() - slide['t0'] < slide['duration'] / 1000 + 1.0   # a step that never lands must not freeze the board

	def _cardSignature(self):
		scene = self.view.scene()
		try:
			parts = [self.view.viewport().size().width(), self.view.viewport().size().height(), id(self.view.scene())]
			for effect in self._effects.values():
				r = effect.target.sceneBoundingRect()
				parts.append((round(r.x(), 1), round(r.y(), 1), round(r.width(), 1), round(r.height(), 1), effect.target.isVisible(), round(effect.target.effectiveOpacity(), 2)))
			for border in getattr(scene, '_glassBorders', ()) or ():
				r = border.sceneBoundingRect()
				parts.append((round(r.x(), 1), round(r.y(), 1), border.isVisible()))
			return tuple(parts)
		except RuntimeError:
			return None

	# -- screenshots --

	def grabScene(self) -> QImage:
		return super().grabScene()

	def close(self) -> None:
		_Log.write('close')
		self.thermal.close()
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
