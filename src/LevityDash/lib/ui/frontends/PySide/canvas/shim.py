"""Qt Canvas Painter (GPU) backend for the dashboard scene.

`CanvasPainterShim` quacks like the `QPainter` every item's `paint()` receives and forwards the
calls to a `QCanvasPainter` (`PySide6.QtCanvasPainter`, Qt 6.11+). `paintScene` walks a scene in
stacking order and calls each item's own `paint()` with the shim, so display code needs no rewrite.

Everything the shim cannot do exactly is counted in `Report` (`lossy`: approximated, `missing`:
a `QPainter` method the shim lacks).

Import this module only after `available()` (see `__init__`): it needs `PySide6.QtCanvasPainter`.
"""
import logging
import os
import time
from collections import Counter
from contextlib import contextmanager
from math import degrees, radians

from shiboken6 import getCppPointer
from PySide6.QtCanvasPainter import (
	QCanvasBoxShadow, QCanvasConicalGradient, QCanvasImagePattern, QCanvasLinearGradient, QCanvasPainter, QCanvasPath, QCanvasRadialGradient,
)
from PySide6.QtCore import QLineF, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
	QBrush, QColor, QFont, QPainterPathStroker, QFontMetricsF, QGradient, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform,
)
from PySide6.QtWidgets import (
	QAbstractGraphicsShapeItem, QGraphicsDropShadowEffect, QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsPolygonItem,
	QGraphicsRectItem, QGraphicsSimpleTextItem, QStyleOptionGraphicsItem,
)

log = logging.getLogger(__name__)

from .effects import EffectCache, clipsToCurve, isRectPath
from .emissive import emissive

__all__ = ['CanvasPainterShim', 'Report', 'paintScene']

_CAP = {
	Qt.PenCapStyle.FlatCap: QCanvasPainter.LineCap.Butt,
	Qt.PenCapStyle.SquareCap: QCanvasPainter.LineCap.Square,
	Qt.PenCapStyle.RoundCap: QCanvasPainter.LineCap.Round,
}
_JOIN = {
	Qt.PenJoinStyle.MiterJoin: QCanvasPainter.LineJoin.Miter,
	Qt.PenJoinStyle.BevelJoin: QCanvasPainter.LineJoin.Bevel,
	Qt.PenJoinStyle.RoundJoin: QCanvasPainter.LineJoin.Round,
	Qt.PenJoinStyle.SvgMiterJoin: QCanvasPainter.LineJoin.Miter,
}
_COMPOSE = {
	QPainter.CompositionMode.CompositionMode_SourceOver: QCanvasPainter.CompositeOperation.SourceOver,
	QPainter.CompositionMode.CompositionMode_SourceAtop: QCanvasPainter.CompositeOperation.SourceAtop,
	QPainter.CompositionMode.CompositionMode_DestinationOut: QCanvasPainter.CompositeOperation.DestinationOut,
}

#: Canvas Painter's gradients hold 16 colour stops; `setColorAt` past that is refused, and the shader then reads past
#: its table as horizontal streaks (a ground with 33 stops painted the lower half of the home board in stripes).
MAX_STOPS = 16


_UNSET = object()

_reduced = {}

#: `QCanvasPainter.setFillRule` is Qt 6.12; before it the shim's own hole handling is all there is.
_HAS_FILL_RULE = hasattr(QCanvasPainter, 'setFillRule')
#: Whether `QCanvasPath.addPath(QPainterPath)` works: it is a 6.12 signature (6.11 takes a QCanvasPath or an int and raised
#: a TypeError for every stroked path, so no bar was drawn). Decided by the first call; false means the Python loop converts.
_native = None


def _nativeAddPath(canvasPath, path) -> bool:
	"""Add `path` to `canvasPath` natively; False (nothing added) where this Qt cannot."""
	global _native
	if _native is False:
		return False
	try:
		canvasPath.addPath(path)
	except TypeError:
		_native = False
		return False
	_native = True
	return True


def reduceStops(stops, limit: int = MAX_STOPS):
	"""`reduceStops`, kept by the stops' own values: the same gradient comes back every frame, and the choice below
	is quadratic (it was 45% of a full repaint of `home.levity`)."""
	stops = list(stops)
	if len(stops) <= limit:
		return sorted(stops, key=lambda s: s[0])
	key = (limit, tuple((p, c.rgba()) for p, c in stops))
	found = _reduced.get(key)
	if found is None:
		if len(_reduced) > 256:
			_reduced.clear()
		found = _reduced[key] = _reduceStops(stops, limit)
	return list(found)


def _reduceStops(stops, limit: int = MAX_STOPS):
	"""`limit` of `stops` ((position, QColor) pairs) that best keep the ramp: both ends, then repeatedly the stop the
	straight-line ramp through the kept ones is furthest from (in RGBA)."""
	stops = sorted(stops, key=lambda s: s[0])
	if len(stops) <= limit:
		return list(stops)
	colours = [tuple(c.getRgbF()) for _, c in stops]
	keep = {0, len(stops) - 1}

	def error(i):
		lo = max(k for k in keep if k <= i)
		hi = min(k for k in keep if k >= i)
		if lo == hi:
			return 0.0
		t = (stops[i][0] - stops[lo][0]) / ((stops[hi][0] - stops[lo][0]) or 1.0)
		return max(abs(colours[i][c] - (colours[lo][c] + (colours[hi][c] - colours[lo][c]) * t)) for c in range(4))

	while len(keep) < limit:
		keep.add(max((i for i in range(len(stops)) if i not in keep), key=error))
	return [stops[i] for i in sorted(keep)]


class Report:
	"""What the shim could not do exactly, and how often."""

	def __init__(self):
		self.lossy = Counter()
		self.missing = Counter()
		self.calls = Counter()
		self.pathElements = 0
		self.pathsConverted = 0
		self.imagesUploaded = 0
		self.convertSeconds = 0.0
		self.pathCacheHits = 0
		#: `LEVITY_CANVAS_TIMERS=1`: seconds per phase/item class (`walk`, `paint:Bar`, ...).
		self.timers = {}

	def clear(self):
		self.__init__()


class ImageCache:
	"""Canvas images by the source picture's `cacheKey`, kept across frames by the layer.

	A frame used to build a new shim, and with it an empty table: every picture an item drew (a pixmap, an effect's
	image) was converted and uploaded again each frame, and the ones from earlier frames were never freed. Here an
	image stays while something keeps drawing it, and goes `KEEP` sweeps after the last draw.
	"""

	#: Sweeps (one per `paintScene` call) an image may go undrawn before it is freed: a partial repaint draws only what is in its region.
	KEEP = 240

	def __init__(self):
		self.images = {}
		self.seen = {}
		self.sweeps = 0

	def sweep(self, canvas):
		self.sweeps += 1
		if self.sweeps % 20:  # scanning every `seen` image each record cost ~0.08 ms/frame; stale images can wait 20 records
			return
		limit = self.sweeps - self.KEEP
		for key in [k for k, at in self.seen.items() if at < limit]:
			canvas.removeImage(self.images.pop(key))
			del self.seen[key]

	def clear(self):
		self.images.clear()
		self.seen.clear()


class _ItemPicture:
	__slots__ = ('image', 'origin', 'state', 'item', 'stale', 'builds', 'builtFrame')

	def __init__(self, item, image, origin, state, builds=0, builtFrame=0):
		self.item = item
		self.image = image
		self.origin = origin
		self.state = state
		self.stale = False
		self.builds = builds
		self.builtFrame = builtFrame


class ItemPictureCache:
	"""Cached QPainter pictures for items with a `cacheMode` (`cacheItem`: bars, polar plots, text, gauges).

	Such an item states that it calls `update()` whenever its look changes: QPainter's DeviceCoordinateCache then
	blits its pixmap on a repaint caused by anything else. The canvas walk bypassed that cache and ran every item's
	Python `paint()` every record; this paints the item once into an image, blits that while the item keeps still, and
	drops it when the item calls `update()` (a wrapper installed on the instance) or its geometry/transform moves.
	An item that updates every frame is left to the direct path after a few builds.
	"""

	MAX_ENTRIES = 256
	#: Device pixels of one cached item picture.
	MAX_PIXELS = 4_000_000
	#: Rebuilds in a row before an item is painted directly for this many records.
	FAST_UPDATES = 3
	SKIP_FRAMES = 120

	def __init__(self):
		self._entries = {}
		self._skipUntil = {}
		self._frame = 0
		self.built = 0
		self.hits = 0
		self.seconds = 0.0

	def clear(self):
		self._entries.clear()
		self._skipUntil.clear()

	def begin(self):
		self._frame += 1

	def _state(self, item, base):
		return (
			item.boundingRect(), item.sceneTransform(), round(item.effectiveOpacity(), 3), item.isVisible(),
			round(base.m11(), 3), round(base.m12(), 3), round(base.m21(), 3), round(base.m22(), 3), round(base.dx(), 2), round(base.dy(), 2),
		)

	def _hook(self, item, key):
		if getattr(item, '_levityCanvasCacheHooked', False):
			return
		try:
			original = item.update

			def update(*args, **kwargs):
				entry = self._entries.get(key)
				if entry is not None:
					entry.stale = True
				return original(*args, **kwargs)

			item.update = update
			item._levityCanvasCacheHooked = True
		except Exception:  # noqa: BLE001 - a C++-only item cannot be hooked; its state still invalidates it
			pass

	def picture(self, item, base: QTransform):
		"""The cached picture of `item`, built now if needed, or None to paint it directly."""
		key = getCppPointer(item)[0]
		if self._frame < self._skipUntil.get(key, 0):
			return None
		entry = self._entries.get(key)
		try:
			state = self._state(item, base)
		except RuntimeError:
			self._entries.pop(key, None)
			return None
		if entry is not None and entry.item is item and not entry.stale and entry.state == state:
			self.hits += 1
			return entry
		t0 = time.perf_counter()
		source = entry if entry is not None and entry.item is item else None
		image, origin = self._build(item, base)
		self.seconds += time.perf_counter() - t0
		if image is None:
			self._entries.pop(key, None)
			return None
		builds = (source.builds + 1) if source is not None and source.builtFrame >= self._frame - 1 else 1
		if builds > self.FAST_UPDATES:
			self._entries.pop(key, None)
			self._skipUntil[key] = self._frame + self.SKIP_FRAMES
			return None
		entry = _ItemPicture(item, image, origin, state, builds, self._frame)
		if len(self._entries) >= self.MAX_ENTRIES:
			self._entries.clear()
		self._entries[key] = entry
		self._hook(item, key)
		self.built += 1
		return entry

	@staticmethod
	def _build(item, base: QTransform):
		rect = item.boundingRect()
		if rect.isEmpty():
			return None, None
		toDevice = item.sceneTransform() * base
		box = toDevice.mapRect(rect).toAlignedRect()
		if box.isEmpty() or box.width() * box.height() > ItemPictureCache.MAX_PIXELS:
			return None, None
		image = QImage(box.size(), QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(Qt.GlobalColor.transparent)
		p = QPainter(image)
		p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		p.setTransform(toDevice * QTransform.fromTranslate(-box.x(), -box.y()))
		option = QStyleOptionGraphicsItem()
		option.rect = rect.toRect()
		option.exposedRect = rect
		try:
			item.paint(p, option, None)
		except Exception:  # noqa: BLE001 - fall back to the direct shim paint
			p.end()
			return None, None
		p.end()
		return image, box.topLeft()


class _Device:
	def __init__(self, ratio: float = 1.0):
		self._ratio = ratio

	def devicePixelRatio(self):
		return self._ratio

	devicePixelRatioF = devicePixelRatio

	def width(self):
		return 0

	height = width


class CanvasPainterShim:
	"""The subset of `QPainter` that LevityDash's `paint()` methods use, on a `QCanvasPainter`."""

	def __init__(self, canvas: QCanvasPainter, report: Report = None, ratio: float = 1.0):
		self.canvas = canvas
		self.report = report or Report()
		self._device = _Device(ratio)
		self._ratioTransform = QTransform.fromScale(ratio, ratio)
		self._ratioInverse = QTransform.fromScale(1.0 / ratio if ratio else 1.0, 1.0 / ratio if ratio else 1.0)
		self._pen = QPen(Qt.PenStyle.NoPen)
		self._brush = QBrush(Qt.BrushStyle.NoBrush)
		#: Bounds of the shape being filled, for a gradient in `ObjectBoundingMode` (its points are shares of them).
		self._bounds = None
		self._font = QFont()
		self._opacity = 1.0
		self._mode = QPainter.CompositionMode.CompositionMode_SourceOver
		self._stack = []
		#: Device-space clip rectangle (or None) currently in force.
		self._clip = None
		#: What the canvas currently has clipped: `_applyClip` skips the five C++ calls when it is unchanged.
		self._appliedClip = _UNSET
		#: Canvas fill/stroke style the canvas holds (reset whenever the canvas restores its state).
		self._fillStyle = _UNSET
		self._strokeStyle = _UNSET
		self._strokeWidth = None
		self._strokeCap = None
		self._strokeJoin = None
		self._strokeMiter = None
		self._view = None
		self._viewBase = None
		self._world = QTransform()
		#: What the canvas already carried (the view's scale) when the walk began; `setTransform` goes on top of it.
		self.base = QTransform()
		#: Pictures the walk keeps between frames, like `cache` (the converted star layer). Set by the layer.
		self.ground = {}
		#: Optional dict: converted paths by a cheap fingerprint (experimental; a hit assumes equal fingerprint means equal path).
		self.cache = None
		#: Converted pictures (`ImageCache`); the layer passes its own so they outlive the frame.
		self.imageCache = ImageCache()
		#: Pictures of items with a `cacheMode` (`ItemPictureCache`); the layer passes its own so they outlive the frame.
		self.itemCache = ItemPictureCache()
		#: Effect pictures (`effects.EffectCache`) kept between frames; set by the layer.
		self.effects = EffectCache()
		#: Items (C++ pointers) found to call `setClipPath` with a shape that is not a rectangle: drawn as CPU pictures.
		self.clipItems = set()
		#: Scene rectangles the walk wants repainted once it is over (an item that just moved to the picture route).
		self.redraw = []
		#: The item whose `paint` is running.
		self._item = None

	# Section: state

	def save(self):
		# `_world` is never mutated in place (every transform replaces it), so a reference is enough.
		self._stack.append((self._pen, self._brush, self._font, self._opacity, self._mode, self._world, self._clip))
		self.canvas.save()

	def restore(self):
		if self._stack:
			self._pen, self._brush, self._font, self._opacity, self._mode, self._world, self._clip = self._stack.pop()
		self.canvas.restore()
		self._fillStyle = _UNSET
		self._strokeStyle = _UNSET
		self._applyClip()  # the canvas keeps the clip across restore(); put back the one this level had
		self.canvas.setGlobalAlpha(self._opacity)
		self.canvas.setGlobalCompositeOperation(_COMPOSE.get(self._mode, QCanvasPainter.CompositeOperation.SourceOver))

	def begin(self, *_):
		return True

	def end(self):
		return True

	def isActive(self):
		return True

	def device(self):
		return self._device

	def setPen(self, pen):
		if type(pen) is QPen:
			self._pen = pen
			return
		if isinstance(pen, QColor):
			pen = QPen(pen)
		elif isinstance(pen, Qt.PenStyle):
			pen = QPen(pen)
		elif isinstance(pen, (Qt.GlobalColor, int)):
			pen = QPen(QColor(pen))
		self._pen = pen

	def pen(self):
		return self._pen

	def setBrush(self, brush):
		if type(brush) is QBrush:
			self._brush = brush
			return
		if isinstance(brush, (QColor,)):
			brush = QBrush(brush)
		elif isinstance(brush, Qt.BrushStyle):
			brush = QBrush(brush)
		elif isinstance(brush, Qt.GlobalColor):
			brush = QBrush(QColor(brush))
		elif isinstance(brush, QGradient):
			brush = QBrush(brush)
		self._brush = brush

	def brush(self):
		return self._brush

	def setFont(self, font):
		self._font = font
		self.canvas.setFont(font)

	def font(self):
		return self._font

	def fontMetrics(self):
		return QFontMetricsF(self._font)

	def setOpacity(self, value):
		self._opacity = float(value)
		self.canvas.setGlobalAlpha(self._opacity)

	def opacity(self):
		return self._opacity

	def setCompositionMode(self, mode):
		self._mode = mode
		if mode not in _COMPOSE:
			self.report.lossy[f'compositionMode {mode.name}'] += 1
		self.canvas.setGlobalCompositeOperation(_COMPOSE.get(mode, QCanvasPainter.CompositeOperation.SourceOver))

	def compositionMode(self):
		return self._mode

	def setRenderHint(self, *_):
		pass

	def setRenderHints(self, *_):
		pass

	def renderHints(self):
		return QPainter.RenderHint.Antialiasing

	def setBackground(self, *_):
		pass

	def setBackgroundMode(self, *_):
		pass

	def setLayoutDirection(self, *_):
		pass

	# Section: transforms

	@property
	def viewTransform(self) -> QTransform:
		"""What the view applies to the scene: `base` without the device pixel ratio."""
		if self._view is None or self._viewBase != self.base:
			self._viewBase = self.base
			self._view = self.base * self._ratioInverse
		return self._view

	def setTransform(self, transform, combine=False):
		"""Like `QPainter.setWorldTransform`: `transform` maps to logical (view) pixels; the device pixel ratio is the shim's."""
		transform = QTransform(transform)
		self._world = (transform * self.transform() if combine else transform) * self._ratioTransform
		self.canvas.setTransform(self._world)

	setWorldTransform = setTransform

	def setItemTransform(self, sceneTransform):
		"""The walk's one call per item: the item's scene transform on the view's `base` (no ratio round trip)."""
		world = sceneTransform * self.base
		self._world = world
		self.canvas.setTransform(world)

	def transform(self):
		"""The world transform as QPainter reports it: the view's, without the device pixel ratio (callers multiply by `device().devicePixelRatioF()` themselves)."""
		return self._world * self._ratioInverse

	worldTransform = transform

	def resetTransform(self):
		self._world = self._ratioTransform
		self.canvas.setTransform(self._world)

	def translate(self, *args):
		if len(args) == 1:
			dx, dy = args[0].x(), args[0].y()
		else:
			dx, dy = args
		self._world = QTransform().translate(dx, dy) * self._world
		self.canvas.translate(dx, dy)

	def scale(self, sx, sy):
		self._world = QTransform().scale(sx, sy) * self._world
		self.canvas.scale(sx, sy)

	def rotate(self, degrees_):
		from math import radians
		self._world = QTransform().rotate(degrees_) * self._world
		self.canvas.rotate(radians(degrees_))

	def _applyClip(self):
		"""Canvas Painter's clip is a device-space rectangle that `restore()` does not undo, so the shim owns it."""
		clip = self._clip
		applied = self._appliedClip
		if applied is clip or (applied is not _UNSET and applied is not None and clip is not None and applied == clip):
			self._appliedClip = clip
			return
		c = self.canvas
		c.resetClipping()
		if clip is not None:
			t = c.getTransform()
			c.resetTransform()
			# An empty clip rectangle means "no clip" to Canvas Painter, but it means "draw nothing" to Qt: a plot on a
			# page that is scrolled out of its clip showed up as a smear. Clip to a speck outside the canvas instead.
			c.setClipRect(clip if not clip.isEmpty() else QRectF(-1e6, -1e6, 1, 1))
			c.setTransform(t)
		self._appliedClip = clip

	def _clipTo(self, rect: QRectF, op=Qt.ClipOperation.ReplaceClip):
		mapped = self._world.mapRect(QRectF(rect))
		if op == Qt.ClipOperation.IntersectClip and self._clip is not None:
			mapped = mapped.intersected(self._clip)
		self._clip = mapped
		self._applyClip()

	def setClipPath(self, path, op=Qt.ClipOperation.ReplaceClip):
		item = self._item
		if item is not None and not isRectPath(path):
			# Canvas Painter clips to rectangles. The item is painted with a real QPainter into a picture from the next
			# frame on (`_pictureRoot`), where this clip is exact; this frame keeps the bounds, and the item's place is redrawn.
			key = getCppPointer(item)[0]
			if key not in self.clipItems:
				self.clipItems.add(key)
				self.redraw.append(item.sceneBoundingRect())
				self.report.lossy['setClipPath: item moved to the CPU picture route'] += 1
		self.report.lossy['setClipPath -> clip to bounding rect'] += 1
		self._clipTo(path.boundingRect(), op)

	def setClipRect(self, *args, op=Qt.ClipOperation.ReplaceClip, **_):
		if len(args) > 1 and isinstance(args[-1], Qt.ClipOperation):
			*args, op = args
		self._clipTo(args[0] if len(args) == 1 else QRectF(*args), op)

	def setClipping(self, on):
		if not on:
			self._clip = None
			self._applyClip()

	# Section: paint sources

	def _paintBrush(self, brush: QBrush):
		"""A `QCanvasPainter` fill/stroke style for a `QBrush`, or None when nothing is drawn."""
		style = brush.style()
		if style == Qt.BrushStyle.NoBrush:
			return None
		if style == Qt.BrushStyle.SolidPattern:
			return brush.color()
		if style in (Qt.BrushStyle.LinearGradientPattern, Qt.BrushStyle.RadialGradientPattern, Qt.BrushStyle.ConicalGradientPattern):
			g = brush.gradient()
			# `ObjectBoundingMode` points are shares of the shape's bounds (a text fill-gradient is one); read as pixels
			# the whole ramp lands on the first pixel and the shape shows a hard split.
			box = self._bounds if g.coordinateMode() == QGradient.CoordinateMode.ObjectBoundingMode and self._bounds is not None else None
			if box is not None:
				def at(p):
					return QPointF(box.x() + p.x() * box.width(), box.y() + p.y() * box.height())
			else:
				def at(p):
					return p
			if style == Qt.BrushStyle.LinearGradientPattern:
				cg = QCanvasLinearGradient(at(g.start()), at(g.finalStop()))
			elif style == Qt.BrushStyle.RadialGradientPattern:
				center, radius = g.center(), g.radius()
				cg = QCanvasRadialGradient(at(center), 0.0, radius * (max(box.width(), box.height()) if box is not None else 1.0))
				if g.focalPoint() != center:
					self.report.lossy['radial gradient focal point ignored'] += 1
			else:
				# Qt's runs counter-clockwise from `angle` in degrees; Canvas Painter's runs clockwise from `startAngle` in radians.
				cg = QCanvasConicalGradient(at(g.center()), -radians(g.angle()))
			stops = g.stops()
			if len(stops) > MAX_STOPS:
				self.report.lossy[f'gradient with {len(stops)} stops cut to {MAX_STOPS}'] += 1
				stops = reduceStops(stops, MAX_STOPS)
			reverse = style == Qt.BrushStyle.ConicalGradientPattern
			for stop in stops:
				cg.setColorAt(1.0 - stop[0] if reverse else stop[0], stop[1])
			return cg
		if style == Qt.BrushStyle.TexturePattern:
			image = brush.textureImage()
			ci = self._canvasImage(image)
			if ci is not None:
				# The picture sits where the brush transform puts its pixel grid (the wallpaper's is a translation and a
				# shrink by the device ratio), so the pattern is the mapped image rectangle.
				ratio = image.devicePixelRatio() or 1.0
				box = brush.transform().mapRect(QRectF(0, 0, image.width() / ratio, image.height() / ratio))
				return QCanvasImagePattern(ci, box.x(), box.y(), box.width(), box.height())
		self.report.lossy[f'brush style {style.name} (texture or pattern) drawn solid'] += 1
		return brush.color()

	def _applyStroke(self, dashed=False):
		pen = self._pen
		style = pen.style()
		if style == Qt.PenStyle.NoPen:
			return False
		stroke = self._paintBrush(pen.brush())
		if stroke is None:
			return False
		width = pen.widthF()
		if width <= 0:
			width = 1.0
		cap = _CAP.get(pen.capStyle(), QCanvasPainter.LineCap.Butt)
		join = _JOIN.get(pen.joinStyle(), QCanvasPainter.LineJoin.Miter)
		miter = pen.miterLimit()
		same = stroke is self._strokeStyle
		if not same and type(stroke) is QColor and type(self._strokeStyle) is QColor:
			same = stroke == self._strokeStyle
		if not (same and width == self._strokeWidth and cap is self._strokeCap and join is self._strokeJoin and miter == self._strokeMiter):
			c = self.canvas
			c.setStrokeStyle(stroke)
			c.setLineWidth(width)
			c.setLineCap(cap)
			c.setLineJoin(join)
			c.setMiterLimit(miter)
			self._strokeStyle, self._strokeWidth, self._strokeCap, self._strokeJoin, self._strokeMiter = stroke, width, cap, join, miter
		if not dashed and style not in (Qt.PenStyle.SolidLine, Qt.PenStyle.NoPen):
			self.report.lossy[f'pen style {style.name} on a shape drawn solid'] += 1
		return True

	def _applyFill(self, brush=None):
		fill = self._paintBrush(brush if brush is not None else self._brush)
		if fill is None:
			return False
		self._useFill(fill)
		return True

	def _useFill(self, fill):
		same = fill is self._fillStyle
		if not same and type(fill) is QColor and type(self._fillStyle) is QColor:
			same = fill == self._fillStyle
		if not same:
			self.canvas.setFillStyle(fill)
			self._fillStyle = fill

	# Section: paths

	def _toCanvasPath(self, path: QPainterPath, holes: bool = True) -> QCanvasPath:
		"""A `QCanvasPath` with the same outline.

		Qt fills with the non-zero winding rule, so a hole (the inside of a 0 or an 8, a ring) is just
		a contour wound the other way. Canvas Painter instead forces every sub-path to one winding unless
		it is marked as a hole, so the sub-paths are sorted into solid and hole by the sign of their area
		against the largest one.
		"""
		t0 = time.perf_counter()
		key = None
		if self.cache is not None:
			b = path.boundingRect()
			key = (path.elementCount(), b.x(), b.y(), b.width(), b.height(), path.fillRule(), holes)
			for other, hit in self.cache.get(key, ()):
				if other == path:  # exact, and done in C++
					self.report.pathCacheHits += 1
					self.report.convertSeconds += time.perf_counter() - t0
					return hit
		c = QCanvasPath()
		n = path.elementCount()
		self.report.pathsConverted += 1
		self.report.pathElements += n
		if not holes and _nativeAddPath(c, path):
			# A stroke has no winding, so the native conversion (about 100x the Python loop below) is exact.
			# It does not keep holes, which is why a fill cannot use it.
			self.report.convertSeconds += time.perf_counter() - t0
			if key is not None:
				if len(self.cache) > 4000:
					self.cache.clear()
				self.cache.setdefault(key, []).append((QPainterPath(path), c))
			return c
		def scan(path):
			elements = [path.elementAt(i) for i in range(path.elementCount())]
			contours = []  # [first element index, signed area]
			for i, e in enumerate(elements):
				if e.isMoveTo():
					contours.append([i, 0.0, e.x, e.y, e.x, e.y])  # start index, area, first x/y, previous x/y
				else:
					cur = contours[-1]
					cur[1] += cur[4] * e.y - e.x * cur[5]
					cur[4], cur[5] = e.x, e.y
			for cur in contours:  # close each contour for the area
				cur[1] += cur[4] * cur[3] - cur[2] * cur[5]
			return elements, contours
		elements, contours = scan(path)
		solidSign = 1.0
		if len(contours) > 1:
			biggest = max(contours, key=lambda k: abs(k[1]))
			solidSign = 1.0 if biggest[1] >= 0 else -1.0
		starts = {k[0]: (k[1] * solidSign) < 0 for k in contours}
		if any(starts.values()):
			# Qt's non-zero rule fills a contour wound the other way too unless something else encloses it: the back
			# cloud of an outlined weather glyph is such a piece, drawn opposite to the front one and standing clear of it.
			# Only an enclosed contour of the opposite winding is a hole.
			polygons = path.toSubpathPolygons(QTransform())
			if len(polygons) == len(contours):
				for index, k in enumerate(contours):
					if starts[k[0]]:
						pts = polygons[index]
						if len(pts) < 2:
							continue
						probe = QPointF((pts[0].x() + pts[1].x()) / 2, (pts[0].y() + pts[1].y()) / 2)
						inside = any(
							j != index and (contours[j][1] * solidSign) > 0 and polygons[j].containsPoint(probe, Qt.FillRule.WindingFill)
							for j in range(len(contours))
						)
						if not inside:
							starts[k[0]] = False
							self.report.lossy['opposite-wound contour outside every solid kept solid'] += 1
		i = 0
		while i < n:
			e = elements[i]
			if e.isMoveTo():
				if len(contours) > 1:
					c.beginHoleSubPath() if starts[i] else c.beginSolidSubPath()
				c.moveTo(e.x, e.y)
				i += 1
			elif e.isLineTo():
				c.lineTo(e.x, e.y)
				i += 1
			else:  # CurveToElement is followed by two CurveToDataElements
				a = elements[i + 1]
				b = elements[i + 2]
				c.bezierCurveTo(e.x, e.y, a.x, a.y, b.x, b.y)
				i += 3
		self.report.convertSeconds += time.perf_counter() - t0
		if key is not None:
			if len(self.cache) > 4000:
				self.cache.clear()
			self.cache.setdefault(key, []).append((QPainterPath(path), c))
		return c

	def _drawCanvasPath(self, cpath: QCanvasPath, fill: bool, stroke: bool, brush=None, evenOdd=False, bounds=None, dashed=False):
		c = self.canvas
		self._bounds = bounds
		self.report.calls['paths drawn'] += 1
		c.beginPath()
		c.addPath(cpath)
		if fill and self._applyFill(brush):
			if _HAS_FILL_RULE:
				c.setFillRule(QCanvasPainter.FillRule.EvenOdd if evenOdd else QCanvasPainter.FillRule.NonZero)
			c.fill()
		if stroke and self._applyStroke(dashed):
			c.stroke()

	def _dashed(self) -> bool:
		return self._pen.style() not in (Qt.PenStyle.SolidLine, Qt.PenStyle.NoPen) and self._pen.brush().style() != Qt.BrushStyle.NoBrush

	def _dashPath(self, path: QPainterPath) -> QPainterPath:
		"""The dashes of `path` under the current pen, as open sub-paths to stroke with the pen's width and caps.

		Canvas Painter has no line dash. Filling the dashes' outline (`QPainterPathStroker`) was tried first and drew
		hairline dashes too bright: a fill of a 0.8 px wide shape gets the renderer's whole one pixel anti-alias fringe,
		while a stroke thinner than a pixel is faded by its width. Stroking the dash segments keeps that rule.
		"""
		pen = self._pen
		key = None
		if self.cache is not None:  # the same path comes back every frame
			b = path.boundingRect()
			key = ('dash2', path.elementCount(), b.x(), b.y(), b.width(), b.height(), pen.widthF(), int(pen.style().value), tuple(pen.dashPattern()), pen.dashOffset())
			for other, hit in self.cache.get(key, ()):
				if other == path:
					return hit
		# QPainter counts the dash pattern in pen widths, but a pen thinner than a pixel dashes as if it were one pixel wide
		# (a 0.46 px grid line with [3, 3] shows 3 px on, 3 px off).
		unit = max(pen.widthF(), 1.0)
		pattern = [max(0.0, v) * unit for v in pen.dashPattern()] or [unit]
		if len(pattern) % 2:
			pattern += pattern
		total = sum(pattern)
		out = QPainterPath()
		if total > 1e-6:
			for polygon in path.toSubpathPolygons(QTransform()):
				pts = [(p.x(), p.y()) for p in polygon]
				if len(pts) < 2:
					continue
				# Where in the pattern the contour starts.
				phase = (pen.dashOffset() * unit) % total
				i = 0
				while phase >= pattern[i] and phase > 0:
					phase -= pattern[i]
					i = (i + 1) % len(pattern)
				left = pattern[i] - phase  # what is left of the current dash or gap
				on = i % 2 == 0
				current = None
				for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
					length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
					if length <= 0:
						continue
					ux, uy = (x1 - x0) / length, (y1 - y0) / length
					at = 0.0
					while at < length:
						step = min(left, length - at)
						if on:
							if current is None:
								current = QPainterPath(QPointF(x0 + ux * at, y0 + uy * at))
							end = max(step, 1e-3) if step <= 0 else step
							current.lineTo(x0 + ux * (at + end), y0 + uy * (at + end))
						at += step
						left -= step
						if left <= 1e-9:
							if on and current is not None:
								out.addPath(current)
								current = None
							i = (i + 1) % len(pattern)
							on = not on
							left = pattern[i]
							if left <= 1e-9 and on:  # a zero-length dash (a dot): a speck for the cap to grow
								current = QPainterPath(QPointF(x0 + ux * at, y0 + uy * at))
								current.lineTo(x0 + ux * at + ux * 1e-3, y0 + uy * at + uy * 1e-3)
								out.addPath(current)
								current = None
								i = (i + 1) % len(pattern)
								on = False
								left = pattern[i]
					# a dash that continues over the corner stays one sub-path (`current` is kept)
				if on and current is not None:
					out.addPath(current)
		if key is not None:
			self.cache.setdefault(key, []).append((QPainterPath(path), out))
		return out

	def _strokeDashes(self, path: QPainterPath):
		self._drawCanvasPath(self._toCanvasPath(self._dashPath(path), holes=True), False, True, bounds=path.boundingRect(), dashed=True)

	def drawPath(self, path):
		if self._dashed():
			self._drawCanvasPath(self._toCanvasPath(path), True, False, evenOdd=path.fillRule() == Qt.FillRule.OddEvenFill)
			self._strokeDashes(path)
			self.report.lossy['dashed stroke drawn as stroked dashes'] += 1
			return
		unfilled = self._brush.style() == Qt.BrushStyle.NoBrush  # nothing to wind, so the native conversion is exact
		self._drawCanvasPath(self._toCanvasPath(path, holes=not unfilled), True, True, evenOdd=path.fillRule() == Qt.FillRule.OddEvenFill, bounds=path.boundingRect())

	def fillPath(self, path, brush):
		if not isinstance(brush, QBrush):
			brush = QBrush(brush)
		self._drawCanvasPath(self._toCanvasPath(path), True, False, brush, path.fillRule() == Qt.FillRule.OddEvenFill, bounds=path.boundingRect())

	def strokePath(self, path, pen):
		old = self._pen
		self._pen = pen if isinstance(pen, QPen) else QPen(pen)
		if self._dashed():
			self._strokeDashes(path)
			self.report.lossy['dashed stroke drawn as stroked dashes'] += 1
		else:
			self._drawCanvasPath(self._toCanvasPath(path, holes=False), False, True, bounds=path.boundingRect())
		self._pen = old

	def _shape(self, build, qpath=None):
		if qpath is not None and self._dashed():
			path = QPainterPath()
			qpath(path)
			return self.drawPath(path)
		c = self.canvas
		self._bounds = None
		c.beginPath()
		build(c)
		if self._applyFill():
			c.fill()
		if self._applyStroke():
			c.stroke()

	def drawRect(self, *args):
		r = args[0] if len(args) == 1 else QRectF(*args)
		r = QRectF(r)
		if self._dashed():
			path = QPainterPath()
			path.addRect(r)
			return self.drawPath(path)
		c = self.canvas
		self._bounds = None
		c.beginPath()
		c.rect(r)
		if self._applyFill():
			c.fill()
		if self._applyStroke():
			c.stroke()

	def drawRoundedRect(self, rect, rx, ry=None, mode=None):
		if not isinstance(rect, (QRectF,)):
			rect = QRectF(rect)
		if self._dashed():
			path = QPainterPath()
			path.addRoundedRect(rect, rx, rx if ry is None else ry)
			return self.drawPath(path)
		c = self.canvas
		self._bounds = None
		c.beginPath()
		c.roundRect(rect, rx)
		if self._applyFill():
			c.fill()
		if self._applyStroke():
			c.stroke()

	def drawEllipse(self, *args):
		if len(args) == 1:
			r = QRectF(args[0])
		elif len(args) == 2:  # center, rx / ry as numbers
			ctr, rx = args
			r = QRectF(ctr.x() - rx, ctr.y() - rx, 2 * rx, 2 * rx)
		elif len(args) == 3:
			ctr, rx, ry = args
			r = QRectF(ctr.x() - rx, ctr.y() - ry, 2 * rx, 2 * ry)
		else:
			r = QRectF(*args)
		if self._dashed():
			path = QPainterPath()
			path.addEllipse(r)
			return self.drawPath(path)
		c = self.canvas
		self._bounds = None
		c.beginPath()
		c.ellipse(r)
		if self._applyFill():
			c.fill()
		if self._applyStroke():
			c.stroke()

	@staticmethod
	def _arcArgs(args):
		"""(rect, start, span) in degrees from `(rect, a, b)` or `(x, y, w, h, a, b)`, the angles in 1/16 degrees as QPainter takes them."""
		if len(args) == 3:
			rect, a, b = args
		else:
			rect, (a, b) = QRectF(*args[:4]), args[4:]
		return QRectF(rect), a / 16, b / 16

	def drawPie(self, *args):
		"""A wedge from the centre of the ellipse in `rect` (angles in 1/16 degree, counter-clockwise from 3 o'clock)."""
		rect, start, span = self._arcArgs(args)
		path = QPainterPath()
		path.moveTo(rect.center())
		path.arcTo(rect, start, span)
		path.closeSubpath()
		self.drawPath(path)

	def drawChord(self, *args):
		"""An arc closed by a straight line between its ends."""
		rect, start, span = self._arcArgs(args)
		path = QPainterPath()
		path.arcMoveTo(rect, start)
		path.arcTo(rect, start, span)
		path.closeSubpath()
		self.drawPath(path)

	def drawArc(self, *args):
		"""An arc, stroked only."""
		rect, start, span = self._arcArgs(args)
		path = QPainterPath()
		path.arcMoveTo(rect, start)
		path.arcTo(rect, start, span)
		self.strokePath(path, self._pen)

	def drawPoint(self, *args):
		pt = args[0] if len(args) == 1 else QPointF(*args)
		self.drawPoints([pt])

	def drawPoints(self, points):
		pts = list(points.toList() if isinstance(points, QPolygonF) else points)
		w = max(self._pen.widthF(), 1.0)
		path = QPainterPath()
		for p in pts:
			if self._pen.capStyle() == Qt.PenCapStyle.RoundCap:
				path.addEllipse(QPointF(p), w / 2, w / 2)
			else:
				path.addRect(QRectF(p.x() - w / 2, p.y() - w / 2, w, w))
		old = self._brush
		self._brush = QBrush(self._pen.color())
		oldPen, self._pen = self._pen, QPen(Qt.PenStyle.NoPen)
		self.drawPath(path)
		self._brush, self._pen = old, oldPen

	def drawLines(self, lines, *_):
		for ln in lines:
			self.drawLine(ln)

	def drawConvexPolygon(self, poly, *_):
		self.drawPolygon(poly)

	def drawRects(self, rects):
		for r in rects:
			self.drawRect(QRectF(r))

	def drawLine(self, *args):
		if len(args) == 1:
			ln = args[0]
			p1, p2 = ln.p1(), ln.p2()
		elif len(args) == 2:
			p1, p2 = args
		else:
			p1, p2 = QPointF(args[0], args[1]), QPointF(args[2], args[3])

		if self._dashed():
			path = QPainterPath(QPointF(p1))
			path.lineTo(QPointF(p2))
			return self.drawPath(path)

		c = self.canvas
		c.beginPath()
		c.moveTo(p1)
		c.lineTo(p2)
		if self._applyStroke():
			c.stroke()

	def drawPolygon(self, poly, *_):
		pts = list(poly) if not isinstance(poly, QPolygonF) else poly.toList()

		def build(c):
			c.moveTo(QPointF(pts[0]))
			for p in pts[1:]:
				c.lineTo(QPointF(p))
			c.closePath()

		def qbuild(q):
			q.addPolygon(QPolygonF([QPointF(p) for p in pts]))
			q.closeSubpath()
		self._shape(build, qbuild)

	def drawPolyline(self, poly):
		pts = list(poly) if not isinstance(poly, QPolygonF) else poly.toList()
		if self._dashed():
			path = QPainterPath(QPointF(pts[0]))
			for p in pts[1:]:
				path.lineTo(QPointF(p))
			return self.drawPath(path)
		c = self.canvas
		c.beginPath()
		c.moveTo(QPointF(pts[0]))
		for p in pts[1:]:
			c.lineTo(QPointF(p))
		if self._applyStroke():
			c.stroke()

	def fillRect(self, *args):
		*geometry, brush = args if len(args) in (2, 5) else (*args, None)
		rect = geometry[0] if len(geometry) == 1 else QRectF(*geometry)
		if isinstance(brush, (QColor, Qt.GlobalColor)):
			brush = QBrush(QColor(brush))
		elif brush is not None and not isinstance(brush, QBrush):
			brush = QBrush(brush)
		c = self.canvas
		self._bounds = QRectF(rect)
		if self._applyFill(brush):
			c.fillRect(QRectF(rect))

	def eraseRect(self, *args):
		self.report.lossy['eraseRect ignored'] += 1

	# Section: text

	def drawText(self, *args):
		c = self.canvas
		self._bounds = QRectF(args[0]) if len(args) >= 3 and isinstance(args[0], (QRectF, QRect)) else None
		self.report.calls['text drawn'] += 1
		self._useFill(self._pen.color())
		c.setFont(self._font)
		if len(args) == 2 and isinstance(args[0], (QPointF,)):
			c.setTextAlign(QCanvasPainter.TextAlign.Left)
			c.setTextBaseline(QCanvasPainter.TextBaseline.Alphabetic)
			c.fillText(args[1], args[0])
		elif len(args) == 3 and isinstance(args[0], (int, float)):
			c.setTextAlign(QCanvasPainter.TextAlign.Left)
			c.setTextBaseline(QCanvasPainter.TextBaseline.Alphabetic)
			c.fillText(args[2], float(args[0]), float(args[1]))
		elif len(args) >= 3:  # rect, flags, text
			rect, flags, text = QRectF(args[0]), args[1], args[2]
			flags = int(getattr(flags, 'value', flags))
			A = Qt.AlignmentFlag
			if flags & A.AlignRight.value:
				c.setTextAlign(QCanvasPainter.TextAlign.Right)
				x = rect.right()
			elif flags & A.AlignHCenter.value:
				c.setTextAlign(QCanvasPainter.TextAlign.Center)
				x = rect.center().x()
			else:
				c.setTextAlign(QCanvasPainter.TextAlign.Left)
				x = rect.left()
			c.setTextBaseline(QCanvasPainter.TextBaseline.Middle)
			c.fillText(text, x, rect.center().y())
		else:
			self.report.missing['drawText' + repr(tuple(type(a).__name__ for a in args))] += 1

	# Section: images

	def _canvasImage(self, image):
		# The key is the picture's own, before any conversion: `QPixmap.toImage()` makes a new image with a new key each call.
		key = image.cacheKey()
		cache = self.imageCache
		ci = cache.images.get(key)
		if ci is None:
			if isinstance(image, QPixmap):
				image = image.toImage()
			if image.isNull():
				return None
			ci = cache.images[key] = self.canvas.addImage(image)
			self.report.imagesUploaded += 1
		cache.seen[key] = cache.sweeps
		return ci

	def _drawImageLike(self, args, name):
		"""QPainter's whole `drawImage`/`drawPixmap` overload set: the picture sits among the other arguments.

		Before it: a point, a rectangle, `x, y` or `x, y, w, h`. After it: nothing, a source rectangle or `sx, sy[, sw, sh]`.
		A point target draws at the picture's logical size (its pixels over its device pixel ratio). Source rectangles are
		in the picture's pixels, as in Qt.
		"""
		at = next((i for i, a in enumerate(args) if isinstance(a, (QImage, QPixmap))), None)
		if at is None:
			self.report.missing[f'{name}{tuple(type(a).__name__ for a in args)}'] += 1
			return
		before, image, after = args[:at], args[at], args[at + 1:]
		ratio = image.devicePixelRatio() or 1.0
		source = None
		if len(after) == 1:
			source = QRectF(after[0])
		elif after:
			sx, sy = after[0], after[1]
			sw = after[2] if len(after) > 2 else -1
			sh = after[3] if len(after) > 3 else -1
			sw = image.width() - sx if sw <= 0 else sw
			sh = image.height() - sy if sh <= 0 else sh
			source = QRectF(sx, sy, sw, sh)
		if len(before) == 1 and not hasattr(before[0], 'width'):
			p = QPointF(before[0])
			target = QRectF(p.x(), p.y(), 0, 0)
		elif len(before) == 1:
			target = QRectF(before[0])
		elif len(before) == 2:
			target = QRectF(before[0], before[1], 0, 0)
		elif len(before) == 4:
			target = QRectF(*before)
		else:
			self.report.missing[f'{name}{tuple(type(a).__name__ for a in args)}'] += 1
			return
		if target.width() <= 0 and target.height() <= 0 and len(before) != 4 and not (len(before) == 1 and hasattr(before[0], 'width')):
			size = source.size() if source is not None else QRectF(0, 0, image.width(), image.height()).size()
			target = QRectF(target.topLeft(), size / ratio)
		ci = self._canvasImage(image)
		if ci is None or target.isEmpty():
			return
		if source is not None:
			self.canvas.drawImage(ci, source, target)
		else:
			self.canvas.drawImage(ci, target)

	def drawImage(self, *args):
		self._drawImageLike(args, 'drawImage')

	def drawPixmap(self, *args):
		self._drawImageLike(args, 'drawPixmap')

	def dropUnseenImages(self):
		self.imageCache.sweep(self.canvas)

	#: A GPU painter that blurs a glow in one pass (`glowPath`) says so with this; the shim has no such pass yet, so
	#: `ui/glow.paintGlow` draws its stacked strokes instead.
	blurGlow = False

	#: A fill is given the renderer's whole one pixel anti-alias fringe however thin it is, so a sliver narrower than a
	#: pixel (a crescent's horn) shows as a full pixel hairline instead of fading out. A display that draws such a
	#: shape checks this and tapers it with opacity (`Moon.MoonFront.paint`).
	thinFillFringe = True

	def __getattr__(self, name):
		# Only reached for a name the shim does not define. A real `QPainter` method it lacks is counted (once per name in
		# the log) and does nothing. Anything else is an attribute probe (`getattr(painter, 'blurGlow', False)`): raise, so the
		# default applies instead of a truthy no-op.
		if name.startswith('_') or not hasattr(QPainter, name):
			raise AttributeError(name)
		if name not in self.report.missing:
			log.warning(f'Canvas shim: QPainter.{name} is not implemented and is ignored')
		self.report.missing[name] += 1
		return lambda *a, **k: None


# Section: the scene walk

_NATIVE_PAINTERS = (
	QGraphicsPathItem, QGraphicsRectItem, QGraphicsEllipseItem, QGraphicsLineItem, QGraphicsPolygonItem,
	QGraphicsSimpleTextItem, QGraphicsPixmapItem,
)


_PYTHON_PAINT = {}


def _pythonPaint(item) -> bool:
	"""True when some Python class in the item's MRO defines `paint` itself."""
	cls = type(item)
	found = _PYTHON_PAINT.get(cls)
	if found is None:
		found = False
		for base in cls.__mro__:
			if 'paint' in base.__dict__:
				found = not base.__module__.startswith('PySide6')
				break
		_PYTHON_PAINT[cls] = found
	return found


def _attr(item, name):
	"""The item's real Qt pen or brush: what `QGraphicsRectItem.paint` would use, not a Python property of the same name."""
	if name in ('pen', 'brush') and isinstance(item, QAbstractGraphicsShapeItem):
		return getattr(QAbstractGraphicsShapeItem, name)(item)
	value = getattr(item, name)
	return value() if callable(value) else value


def _nativePaint(item, shim: CanvasPainterShim):
	"""Draw a stock Qt item (path, rect, text, ...) that has no Python `paint`."""
	if isinstance(item, QGraphicsPathItem):
		pen, brush = _attr(item, "pen"), _attr(item, "brush")
		if pen.style() == Qt.PenStyle.NoPen and brush.style() == Qt.BrushStyle.NoBrush:
			return
		shim.setPen(pen)
		shim.setBrush(brush)
		shim.drawPath(item.path())
	elif isinstance(item, QGraphicsRectItem):
		pen, brush = _attr(item, "pen"), _attr(item, "brush")
		if pen.style() == Qt.PenStyle.NoPen and brush.style() == Qt.BrushStyle.NoBrush:
			return
		shim.setPen(pen)
		shim.setBrush(brush)
		shim.drawRect(item.rect())
	elif isinstance(item, QGraphicsEllipseItem):
		pen, brush = _attr(item, "pen"), _attr(item, "brush")
		if pen.style() == Qt.PenStyle.NoPen and brush.style() == Qt.BrushStyle.NoBrush:
			return
		shim.setPen(pen)
		shim.setBrush(brush)
		shim.drawEllipse(item.rect())
	elif isinstance(item, QGraphicsLineItem):
		pen = _attr(item, "pen")
		if pen.style() == Qt.PenStyle.NoPen:
			return
		shim.setPen(pen)
		shim.drawLine(item.line())
	elif isinstance(item, QGraphicsPolygonItem):
		pen, brush = _attr(item, "pen"), _attr(item, "brush")
		if pen.style() == Qt.PenStyle.NoPen and brush.style() == Qt.BrushStyle.NoBrush:
			return
		shim.setPen(pen)
		shim.setBrush(brush)
		shim.drawPolygon(item.polygon())
	elif isinstance(item, QGraphicsSimpleTextItem):
		shim.setFont(item.font())
		shim.setPen(QPen(_attr(item, "brush").color()))
		shim.drawText(QPointF(0, QFontMetricsF(item.font()).ascent()), item.text())
	elif isinstance(item, QGraphicsPixmapItem):
		shim.drawPixmap(item.offset(), item.pixmap())


@contextmanager
def nativePaintRedirected():
	"""Make `super().paint(...)` on a stock Qt item class work when the painter is a shim.

	LevityDash's items often subclass `QGraphicsPathItem`/`QGraphicsRectItem` and call the C++
	`paint` through `super()`, which only accepts a real `QPainter`. For the length of the block
	those base methods are replaced by Python ones that draw the item through the shim and hand
	a real `QPainter` on to the original, so normal rendering is unaffected.
	"""
	saved = {}

	def make(cls, original):
		def paint(self, painter, option=None, widget=None):
			if isinstance(painter, CanvasPainterShim):
				_nativePaint(self, painter)
			else:
				original(self, painter, option, widget)
		return paint

	for cls in _NATIVE_PAINTERS:
		saved[cls] = cls.paint
		cls.paint = make(cls, cls.paint)
	try:
		yield
	finally:
		for cls, original in saved.items():
			cls.paint = original


def paintScene(scene, shim: CanvasPainterShim, background: QColor = None, rect: QRectF = None, region: QRectF = None):
	"""Draw every visible item of `scene` through `shim`, in stacking order.

	`region` (scene coordinates) limits the walk to the items that touch it and clips everything to it, which is how
	the retained layer repaints only what changed.
	"""
	shim.itemCache.begin()
	with nativePaintRedirected():
		return _paintScene(scene, shim, background, rect, region)


_CLIPS_CHILDREN = QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape
_CLIPS_SELF = QGraphicsItem.GraphicsItemFlag.ItemClipsToShape
_CLIPS_ANY_VALUE = (_CLIPS_CHILDREN | _CLIPS_SELF).value


def _clipRect(item, cache: dict):
	"""The scene rectangle `item` is clipped to by itself and its ancestors, or None. Rectangles only: a
	clipping shape is reduced to its bounds (Canvas Painter has no clip path)."""
	key = getCppPointer(item)[0]  # id() would be reused: parentItem() hands back short-lived wrappers
	if key in cache:
		return cache[key]
	parent = item.parentItem()
	rect = _clipRect(parent, cache) if parent is not None else None
	if parent is not None and parent.flags() & _CLIPS_CHILDREN:
		mine = parent.mapRectToScene(parent.shape().boundingRect())
		rect = mine if rect is None else rect.intersected(mine)
	cache[key] = rect
	return rect


def _effectBehind(item, effect, shim: CanvasPainterShim):
	"""A drop shadow becomes a GPU box shadow behind the item; any other `QGraphicsEffect` is skipped.

	The shadow follows the item's bounding rectangle (a capsule when the item is a path, so the moon's glow
	is round), not its exact silhouette.
	"""
	if not isinstance(effect, QGraphicsDropShadowEffect):
		shim.report.lossy[f'{type(effect).__name__} skipped'] += 1
		return
	rect = item.shape().boundingRect() if isinstance(item, QAbstractGraphicsShapeItem) else item.boundingRect()
	if rect.isEmpty():
		return
	offset = effect.offset()
	box = QCanvasBoxShadow()
	box.setRect(rect.translated(offset))
	box.setBlur(max(1.0, effect.blurRadius()))
	box.setRadius(min(rect.width(), rect.height()) / 2 if isinstance(item, QGraphicsPathItem) else 0.0)
	box.setColor(effect.color())
	shim.canvas.drawBoxShadow(box)
	shim.report.lossy['drop shadow drawn as a box shadow'] += 1


def _effectRoot(item, shim: CanvasPainterShim, cache: dict):
	"""The outermost item at or above `item` that the shim draws as a picture (an effect, or a clip to a curved shape), or None."""
	key = getCppPointer(item)[0]
	if key in cache:
		return cache[key]
	parent = item.parentItem()
	root = _effectRoot(parent, shim, cache) if parent is not None else None
	if root is None:
		effect = item.graphicsEffect()
		if effect is not None and effect.isEnabled() and shim.effects.supports(effect) and shim.effects.picture(item, effect, shim.base) is not None:
			root = item
		elif (key in shim.clipItems or clipsToCurve(item)) and shim.effects.clipPicture(item, shim.base) is not None:
			root = item
	cache[key] = root
	return root


def _paintStars(scene, shim: CanvasPainterShim, rect: QRectF):
	"""The star layer over the ground (`LevityScene._drawStars`, which adds it with Plus; Canvas has no Plus, so the
	picture gets an alpha from its brightest channel, `emissive`). The converted picture is kept in `shim.ground`."""
	pixmap = getattr(scene, 'starPixmap', lambda scale: None)(shim.base.m11())
	cache = shim.ground
	held = cache.get('stars')
	if pixmap is None or pixmap.isNull():
		if held is not None:
			shim.canvas.removeImage(held[1])
			del cache['stars']
		return
	key = pixmap.cacheKey()
	if held is None or held[0] != key:
		if held is not None:
			shim.canvas.removeImage(held[1])
		held = cache['stars'] = (key, shim.canvas.addImage(emissive(pixmap.toImage())))
	canvas = shim.canvas
	canvas.save()
	canvas.setGlobalAlpha(1.0)
	canvas.setGlobalCompositeOperation(QCanvasPainter.CompositeOperation.SourceOver)
	shim.report.lossy['stars added with SourceOver (no Plus)'] += 1
	canvas.drawImage(held[1], QRectF(rect.topLeft(), pixmap.deviceIndependentSize()))
	canvas.restore()


def _paintNightDim(scene, shim: CanvasPainterShim, area: QRectF, areaDevice):
	"""`LevityScene.drawForeground`: a black sheet over everything while night mode dims the dashboard."""
	amount = getattr(scene, '_nightDim', 0.0)
	if amount <= 0:
		return
	canvas = shim.canvas
	canvas.save()
	canvas.setGlobalAlpha(1.0)
	canvas.setGlobalCompositeOperation(QCanvasPainter.CompositeOperation.SourceOver)
	shim._clip = areaDevice
	shim._applyClip()
	canvas.setTransform(shim.base)
	canvas.setFillStyle(QColor(0, 0, 0, round(255 * amount)))
	canvas.fillRect(QRectF(area))
	canvas.restore()


_TIMERS = bool(os.environ.get('LEVITY_CANVAS_TIMERS'))
_ITEM_CACHE = os.environ.get('LEVITY_CANVAS_ITEM_CACHE', '1').strip().lower() not in ('0', 'false', 'no', 'off')


def _paintScene(scene, shim: CanvasPainterShim, background: QColor = None, rect: QRectF = None, region: QRectF = None):
	canvas = shim.canvas
	clock = time.thread_time if _TIMERS else None
	timers = {} if _TIMERS else None

	def tick(key, started):
		timers[key] = timers.get(key, 0.0) + clock() - started
		return clock()

	rect = rect or scene.sceneRect()
	shim.base = canvas.getTransform()
	# Whole device pixels, the rectangle the layer cleared: a fractional edge left a one pixel line of the old picture's gap.
	regionDevice = QRectF(shim.base.mapRect(region).toAlignedRect()) if region is not None else None
	t_query = clock() if _TIMERS else 0
	if region is not None:
		items = scene.items(region, Qt.ItemSelectionMode.IntersectsItemBoundingRect, Qt.SortOrder.AscendingOrder)
	else:
		items = scene.items(Qt.SortOrder.AscendingOrder)
	t_bg = tick('query', t_query) if _TIMERS else 0
	if background is not None:
		shim._clip = regionDevice
		shim._applyClip()
		shim.fillRect(shim.base.inverted()[0].mapRect(regionDevice) if region is not None else rect, QBrush(background))
		_paintStars(scene, shim, rect)
	if _TIMERS:
		t_bg = tick('background', t_bg)
	option = QStyleOptionGraphicsItem()
	painted = 0
	clips = {}
	roots = {}
	done = set()
	for item in items:
		t_item = clock() if _TIMERS else 0
		cls = 'walk'
		# A plain panel/label with no outline and no fill, not selected, moving or an empty placeholder, draws nothing
		# of its own and is no effect or clip root: skip its whole walk step before the parent, clip and state work.
		blank = getattr(item, '_canvasPaintEmpty', None)
		if blank is not None and item.graphicsEffect() is None and not (item.flags().value & _CLIPS_ANY_VALUE) and blank():
			if _TIMERS:
				tick('walk:blank', t_item)
			continue
		# An item under an effect is drawn as part of the effect's picture, once, where the first of them turns up.
		root = _effectRoot(item, shim, roots)
		if _TIMERS:
			t_item = tick('walk:root', t_item)
		if root is not None:
			key = getCppPointer(root)[0]
			if key in done:
				if _TIMERS:
					tick('walk:root', t_item)
				continue
			done.add(key)
			item = root
			if not item.isVisible():
				if _TIMERS:
					tick('walk:root', t_item)
				continue
		elif not item.isVisible() or item.flags() & QGraphicsItem.GraphicsItemFlag.ItemHasNoContents:
			if _TIMERS:
				tick('walk:root', t_item)
			continue
		opacity = item.effectiveOpacity()
		if opacity <= 0:
			if _TIMERS:
				tick('walk:root', t_item)
			continue
		if _TIMERS:
			t_item = tick('walk:vis', t_item)
		effect = item.graphicsEffect()
		clip = _clipRect(item, clips)
		if item.flags() & _CLIPS_SELF:
			own = item.mapRectToScene(item.shape().boundingRect())
			clip = own if clip is None else clip.intersected(own)
		if _TIMERS:
			t_item = tick('walk:clip', t_item)
		# A cached-mode item with no clip of its own and full opacity draws straight from its picture: the canvas is
		# already clipped to the dirty region and its transform only has to be the device one.
		if root is None and effect is None and _ITEM_CACHE and clip is None and opacity == 1.0 and not (item.flags() & _CLIPS_SELF) and item.cacheMode() != QGraphicsItem.CacheMode.NoCache:
			picture = shim.itemCache.picture(item, shim.base)
			if picture is not None:
				canvas.setTransform(QTransform())
				image = shim._canvasImage(picture.image)
				if image is not None:
					canvas.drawImage(image, QRectF(picture.origin.x(), picture.origin.y(), picture.image.width(), picture.image.height()))
				painted += 1
				canvas.setTransform(shim.base)
				if _TIMERS:
					tick('cache:' + type(item).__name__, t_item)
				continue
		blank = getattr(item, '_canvasPaintEmpty', None)
		if blank is not None and root is None and effect is None and blank():
			if _TIMERS:
				tick('walk:blank', t_item)
			continue
		canvas.save()
		shim._stack.clear()
		shim._pen = QPen(Qt.PenStyle.NoPen)
		shim._brush = QBrush(Qt.BrushStyle.NoBrush)
		shim._opacity = opacity
		shim._mode = QPainter.CompositionMode.CompositionMode_SourceOver
		canvas.setGlobalAlpha(opacity)
		canvas.setGlobalCompositeOperation(QCanvasPainter.CompositeOperation.SourceOver)
		if _TIMERS:
			t_item = tick('walk:state', t_item)
		shim._clip = shim.base.mapRect(clip) if clip is not None else None
		if regionDevice is not None:
			shim._clip = regionDevice if shim._clip is None else shim._clip.intersected(regionDevice)
		if shim._clip is not None and shim._clip.isEmpty():  # nothing of it shows (Canvas would read an empty clip as none)
			canvas.restore()
			if _TIMERS:
				tick('walk:clip', t_item)
			continue
		shim._applyClip()
		shim.setItemTransform(item.sceneTransform())
		if _TIMERS:
			t_item = tick('walk:xform', t_item)
		if root is not None:
			if effect is not None and effect.isEnabled() and shim.effects.supports(effect):
				picture = shim.effects.picture(item, effect, shim.base) or shim.effects.clipPicture(item, shim.base)
			else:
				picture, effect = shim.effects.clipPicture(item, shim.base), None
			canvas.setTransform(QTransform())
			image = shim._canvasImage(picture.image)
			if image is not None:
				canvas.drawImage(image, QRectF(picture.origin.x(), picture.origin.y(), picture.image.width(), picture.image.height()))
			shim.report.lossy[f'{type(effect).__name__} drawn as a cached CPU image' if effect is not None else 'clip path drawn as a cached CPU image'] += 1
			painted += 1
			canvas.restore()
			if _TIMERS:
				tick('effects', t_item)
			continue
		if effect is not None and effect.isEnabled():
			_effectBehind(item, effect, shim)
		if effect is None and _ITEM_CACHE and item.cacheMode() != QGraphicsItem.CacheMode.NoCache:
			picture = shim.itemCache.picture(item, shim.base)
			if picture is not None:
				canvas.setTransform(QTransform())
				image = shim._canvasImage(picture.image)
				if image is not None:
					canvas.drawImage(image, QRectF(picture.origin.x(), picture.origin.y(), picture.image.width(), picture.image.height()))
				painted += 1
				canvas.restore()
				if _TIMERS:
					tick('cache:' + type(item).__name__, t_item)
				continue
		shim._item = item
		try:
			if _pythonPaint(item):
				cls = 'paint:' + type(item).__name__
				item.paint(shim, option, None)
			elif isinstance(item, _NATIVE_PAINTERS):
				cls = 'native:' + type(item).__name__
				_nativePaint(item, shim)
			else:
				if _TIMERS:
					tick('walk:xform', t_item)
				continue
			painted += 1
		except Exception as e:  # noqa: BLE001 - the spike reports what breaks instead of stopping
			shim.report.missing[f'{type(item).__name__}.paint raised {type(e).__name__}: {str(e)[:60]}'] += 1
		finally:
			shim._item = None
			canvas.restore()
			# canvas.restore() brings back the stroke/fill style from before this item: what the shim last set is stale.
			shim._fillStyle = _UNSET
			shim._strokeStyle = _UNSET
			if _TIMERS:
				t_after = tick(cls, t_item)
				tick('restore', t_after)
	t_paint = clock() if _TIMERS else 0
	_paintNightDim(scene, shim, region if region is not None else rect, regionDevice)
	shim._clip = None
	shim._applyClip()
	shim.dropUnseenImages()
	if _TIMERS:
		tick('night', t_paint)
		shim.report.calls['query items'] += len(items)
		counters = shim.report.timers
		for k, v in timers.items():
			counters[k] = counters.get(k, 0.0) + v
	return painted
