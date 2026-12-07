"""The widget that draws the dashboard scene with Qt Canvas Painter, underneath a transparent view."""
import json
import os
import time

from PySide6.QtCanvasPainter import QCanvasOffscreenCanvas, QCanvasPainter, QCanvasPainterWidget
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QTransform

from .effects import EffectCache
from .shim import CanvasPainterShim, ImageCache, Report, paintScene

__all__ = ['CanvasSceneLayer']

#: Scene units added around each changed region: a shadow or glow reaches past an item's bounding rectangle.
_PAD = 24.0


class CanvasSceneLayer(QCanvasPainterWidget):
	"""Keeps the scene in a retained GPU texture and re-records only the regions that changed.

	Walking every item of a 6,000 to 12,000 item scene in Python each frame is far slower than QPainter,
	which repaints only dirty rectangles. This does the same: `scene.changed` collects dirty regions, and
	`prePaint` clears and redraws just those (clipped, items that touch them only) into an offscreen canvas
	that keeps its contents; `paint` then draws that texture. A new size or view transform repaints it all.

	It sits below the `QGraphicsView`, which keeps every event (mouse, keys, hover, selection) but paints
	nothing in this mode. The view's own transform (`fitInView`) is applied when recording.
	"""

	def __init__(self, view, parent=None, sky=None):
		super().__init__(parent)
		self.view = view
		#: A `CloudSky` (`[Sky] clouds`): ground, clouds, stars and contrails are drawn first, then the glass
		#: faces, then the items. Its frames and the items' dirty regions are independent: a cloud frame records
		#: no item, and an item change does not march the clouds.
		self.sky = sky
		if sky is not None:
			sky.widget = self
			sky.framebufferIsSky = False
		self.report = Report()
		#: Seconds the Python side spent recording each of the last frames.
		self.recordSeconds = []
		#: (dirty area in scene units squared or -1 for everything, items painted, seconds) per recorded frame.
		self.frames = []
		self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
		self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
		self._connected = None
		self._canvas = None
		self._image = None
		self._pixels = QSize()
		self._transform = None
		#: None: repaint everything. A rectangle in scene units: repaint that. An empty one: nothing to do.
		self._dirty = None
		#: Converted paths kept between frames (`CanvasPainterShim.cache`): most paths do not change.
		self.pathCache = {}
		#: Pictures of the ground kept across frames (`CanvasPainterShim.ground`): the star layer, as Canvas Painter holds it.
		self.groundImages = {}
		#: Canvas images by source picture, kept across frames (`CanvasPainterShim.imageCache`).
		self.images = ImageCache()
		#: Effect pictures (`effects.EffectCache`) kept across frames, dropped when a changed region touches them.
		self.effects = EffectCache()
		#: Items found to clip to a curved shape while painting (`CanvasPainterShim.clipItems`): drawn as CPU pictures from then on.
		self.clipItems = set()
		#: `LEVITY_CANVAS_LOG=<path>` appends a line a second with what the Python record cost: the canvas tier's
		#: own frame log, since the view's (`frametiming.py`) never sees a paint in this mode.
		self._logPath = os.environ.get('LEVITY_CANVAS_LOG') or None
		self._logAt = time.monotonic()
		self._profilePath = os.environ.get('LEVITY_CANVAS_PROFILE') or None
		self._logFrames = []
		self._logCounters = {}

	def _counters(self) -> dict:
		"""Running totals of what the shim and the effect cache did, for the frame log (which logs their change)."""
		r, e = self.report, self.effects
		return {
			'paths_converted': r.pathsConverted, 'path_cache_hits': r.pathCacheHits, 'convert_ms': r.convertSeconds * 1000,
			'images_uploaded': r.imagesUploaded, 'effects_built': e.built, 'effects_hits': e.hits,
			'effects_ms': e.seconds * 1000, 'effects_source_ms': e.sourceSeconds * 1000,
			'lossy': sum(r.lossy.values()), 'paths_drawn': r.calls['paths drawn'], 'text_drawn': r.calls['text drawn'],
		}

	def _log(self, area: float, painted: int, seconds: float) -> None:
		"""`LEVITY_CANVAS_LOG=<path>`: append one JSON line a second with what the Python record cost.

		The view's own frame log (`frametiming.py`) never sees a paint in this mode - the view stays transparent
		and the layer draws - so the canvas tier needs its own."""
		if self._logPath is None:
			return
		self._logFrames.append((area, painted, seconds))
		now = time.monotonic()
		if now - self._logAt < 1.0:
			return
		recent, self._logFrames = self._logFrames, []
		elapsed, self._logAt = now - self._logAt, now
		secondsList = sorted(f[2] for f in recent)
		areas = [f[0] for f in recent]
		line = {
			'time': time.strftime('%Y-%m-%dT%H:%M:%S'),
			'seconds': round(elapsed, 2),
			'frames': len(recent),
			'record_ms': {'mean': round(sum(secondsList) / len(secondsList) * 1000, 2), 'max': round(secondsList[-1] * 1000, 2)},
			'full': sum(1 for a in areas if a < 0),
			'area': round(sum(a for a in areas if a > 0) / max(1, sum(1 for a in areas if a > 0)), 1),
			'items': round(sum(f[1] for f in recent) / len(recent), 1),
		}
		now_c = self._counters()
		for k, v in now_c.items():
			before = self._logCounters.get(k, 0)
			line[k] = round(v - before if v >= before else v, 1)  # a smaller total: the report was cleared
		self._logCounters = now_c
		try:
			with open(self._logPath, 'a') as file:
				file.write(json.dumps(line) + '\n')
		except OSError:
			self._logPath = None

	def bind(self):
		scene = self.view.scene()
		if scene is None or scene is self._connected:
			return
		self._connected = scene
		scene.changed.connect(self._sceneChanged)
		if self.sky is not None:
			self.sky.bind()

	def invalidate(self):
		"""Repaint the whole scene on the next frame."""
		self._dirty = None
		self.effects.clear()
		self.update()

	def _sceneChanged(self, regions=None):
		if regions:
			self.effects.invalidate(regions)
		if self._dirty is None:
			self.update()
			return
		if not regions:
			# `changed` also fires with no regions after a frame that had nothing new; asking for a frame then made
			# an empty paint after every real one, and so a steady loop on a scene that never stops changing.
			return
		dirty = self._dirty
		for r in regions or ():
			dirty = dirty.united(r.adjusted(-_PAD, -_PAD, _PAD, _PAD)) if not dirty.isNull() else r.adjusted(-_PAD, -_PAD, _PAD, _PAD)
		self._dirty = dirty
		self.update()

	def resizeEvent(self, event):
		super().resizeEvent(event)
		if self.sky is not None:
			self.sky.resized()
		self.invalidate()

	def _ensureCanvas(self, painter, ratio):
		pixels = QSize(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)))
		if self._canvas is not None and pixels == self._pixels:
			return False
		if self._canvas is not None:
			painter.destroyCanvas(self._canvas)
		self._canvas = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag.PreserveContents)
		self._image = None
		self._pixels = pixels
		self._dirty = None
		return True

	def prePaint(self, painter):
		if self.sky is not None:
			self.sky.prePaint(self, painter)
		scene = self.view.scene()
		if scene is None:
			return
		ratio = self.devicePixelRatioF()
		self._ensureCanvas(painter, ratio)
		transform = QTransform(self.view.viewportTransform())
		if transform != self._transform:
			self._transform = transform
			self._dirty = None
		dirty = self._dirty
		if dirty is not None and dirty.isNull():
			return
		started = time.perf_counter()
		self._dirty = QRectF()
		view = transform * QTransform.fromScale(ratio, ratio)
		if dirty is None:
			region = None
		else:
			region = dirty.intersected(scene.sceneRect().adjusted(-_PAD, -_PAD, _PAD, _PAD))
			if region.isEmpty():
				return
		self.beginCanvasPainting(self._canvas)
		painter.resetClipping()
		painter.resetTransform()
		painter.setTransform(view)
		if region is not None:
			device = QRectF(view.mapRect(region).toAlignedRect())
			painter.setClipRect(device)
			painter.save()
			painter.resetTransform()
			painter.clearRect(device)
			painter.restore()
		else:
			painter.clearRect(QRectF(0, 0, self._pixels.width(), self._pixels.height()))
		shim = CanvasPainterShim(painter, self.report, ratio)
		shim.cache = self.pathCache
		shim.ground = self.groundImages
		shim.effects = self.effects
		shim.imageCache = self.images
		shim.clipItems = self.clipItems
		ground = None if getattr(scene, 'skyLayer', None) is not None else scene.backdrop()  # the cloud layer draws its own
		if self._profilePath and region is None:  # `LEVITY_CANVAS_PROFILE=<path>`: cProfile of each full repaint, worst kept
			import cProfile
			profile = cProfile.Profile()
			profile.enable()
			painted = paintScene(scene, shim, ground, scene.sceneRect(), None)
			profile.disable()
			profile.dump_stats(self._profilePath + f'.{len(self.frames)}')
		else:
			painted = paintScene(scene, shim, ground, scene.sceneRect(), region if region is not None else None)
		area = region.width() * region.height() if region is not None else -1.0
		seconds = time.perf_counter() - started
		self.frames.append((area, painted, seconds))
		del self.frames[:-120]
		self._log(area, painted, seconds)
		painter.resetClipping()
		self.endCanvasPainting()
		if shim.redraw:  # items that just moved to the picture route: draw their place again
			for r in shim.redraw:
				self._dirty = self._dirty.united(r.adjusted(-_PAD, -_PAD, _PAD, _PAD)) if not self._dirty.isNull() else r.adjusted(-_PAD, -_PAD, _PAD, _PAD)
			self.update()
		self.recordSeconds.append(time.perf_counter() - started)
		del self.recordSeconds[:-120]

	def paint(self, painter):
		if self.sky is not None:
			started = time.perf_counter()
			w, h = self.width(), self.height()
			if self.sky._accumImage is not None:
				self.sky.paintSky(painter, w, h)
				self.sky.paintGlassFaces(painter, w, h)
			self.sky.noteFramePainted(started)
		if self._canvas is None:
			return
		if self._image is None:
			# The canvas holds premultiplied colour; over a sky (not an opaque ground) it must be drawn as such, or a
			# translucent fill is multiplied by its alpha twice.
			self._image = painter.addImage(self._canvas, QCanvasPainter.ImageFlag.Premultiplied) if self.sky is not None else painter.addImage(self._canvas)
		painter.drawImage(self._image, QRectF(0, 0, self.width(), self.height()))
