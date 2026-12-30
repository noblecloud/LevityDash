"""The widget that draws the dashboard scene with Qt Canvas Painter, underneath a transparent view."""
import json
import os
import time

from PySide6.QtCanvasPainter import QCanvasOffscreenCanvas, QCanvasPainter, QCanvasPainterWidget
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QGraphicsScene

from .effects import EffectCache
from .shim import CanvasPainterShim, ImageCache, ItemPictureCache, Report, paintScene

__all__ = ['CanvasSceneLayer']

#: Scene units added around each changed region: a shadow or glow reaches past an item's bounding rectangle.
_PAD = 24.0

#: `LEVITY_CANVAS_PICTURES=1`: prototype, items drawn by QPainter into images that the canvas composites.
#: Frames a picture's texture is kept after it was drawn.
_PICTURE_KEEP = 8
_WHY = bool(os.environ.get('LEVITY_CANVAS_WHY'))
_DUMP = os.environ.get('LEVITY_CANVAS_PICTURE_DUMP') or None
_PICTURES = bool(os.environ.get('LEVITY_CANVAS_PICTURES'))

#: Dirty rectangles kept apart; past this the two that cost least to join are joined.
_MAX_RECTS = 6
#: Two rectangles are joined when their union is at most this much larger than the two together (areas).
_JOIN_WASTE = 1.25


def _area(r: QRectF) -> float:
	return r.width() * r.height()


def _kindDeltas(now: dict, before: dict, limit: int = 5) -> dict:
	"""Per-kind counter deltas since the last log line, biggest first (a cleared report gives its new totals)."""
	out = {}
	for k, v in now.items():
		was = before.get(k, 0)
		delta = v - was if v >= was else v
		if delta:
			out[k] = delta
	return dict(sorted(out.items(), key=lambda kv: -kv[1])[:limit])


def addDirty(rects: list, new: QRectF) -> list:
	"""`rects` with `new` added: joined to any it overlaps or nearly fills a rectangle with, so a ticking item and a
	clock on the other side of the dashboard are two small repaints, not one that holds everything between them."""
	new = QRectF(new)
	merged = True
	while merged:
		merged = False
		for i, r in enumerate(rects):
			u = r.united(new)
			if r.intersects(new) or _area(u) <= (_area(r) + _area(new)) * _JOIN_WASTE:
				new = u
				del rects[i]
				merged = True
				break
	rects.append(new)
	while len(rects) > _MAX_RECTS:
		best = None
		for i in range(len(rects)):
			for j in range(i + 1, len(rects)):
				cost = _area(rects[i].united(rects[j])) - _area(rects[i]) - _area(rects[j])
				if best is None or cost < best[0]:
					best = (cost, i, j)
		_, i, j = best
		rects[i] = rects[i].united(rects[j])
		del rects[j]
	return rects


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
		#: None: repaint everything. A list of rectangles in scene units: repaint those. An empty list: nothing to do.
		self._dirty = None
		#: Converted paths kept between frames (`CanvasPainterShim.cache`): most paths do not change.
		self.pathCache = {}
		#: Pictures of the ground kept across frames (`CanvasPainterShim.ground`): the star layer, as Canvas Painter holds it.
		self.groundImages = {}
		#: Canvas images by source picture, kept across frames (`CanvasPainterShim.imageCache`).
		self.images = ImageCache()
		#: Cached pictures of items with a `cacheMode` (`CanvasPainterShim.itemCache`), kept across frames.
		self.itemCache = ItemPictureCache()
		#: Effect pictures (`effects.EffectCache`) kept across frames, dropped when a changed region touches them.
		self.effects = EffectCache()
		#: Items found to clip to a curved shape while painting (`CanvasPainterShim.clipItems`): drawn as CPU pictures from then on.
		self.clipItems = set()
		#: `LEVITY_CANVAS_LOG=<path>` appends a line a second with what the Python record cost: the canvas tier's
		#: own frame log, since the view's (`frametiming.py`) never sees a paint in this mode.
		self._logPath = os.environ.get('LEVITY_CANVAS_LOG') or None
		self._logAt = time.monotonic()
		#: `LEVITY_CANVAS_CPU=1`: `record_ms` counts thread CPU time rather than wall time (for benchmarking on a busy machine).
		self._clock = time.thread_time if os.environ.get('LEVITY_CANVAS_CPU') else time.perf_counter
		self._profilePath = os.environ.get('LEVITY_CANVAS_PROFILE') or None
		#: `LEVITY_CANVAS_PROFILE_AFTER=<seconds>`: start profiling this long after the layer exists (skips startup).
		self._profileAt = time.monotonic() + float(os.environ.get('LEVITY_CANVAS_PROFILE_AFTER') or 0)
		self._profile = None
		self._pictureImages = []
		self._pictureFrame = 0
		self.pictureStats = []
		self._pictureDumped = 0
		self._pictureFailed = False
		self._profiled = 0
		self._logFrames = []
		self._logCounters = {}
		self._logLossy = {}
		self._logMissing = {}
		#: Frames presented since start (`frameSubmitted`), for the log's `presented` delta (regions vs frames).
		self._presented = 0
		self._logPresented = 0
		self.frameSubmitted.connect(self._countPresented)

	def _countPresented(self):
		self._presented += 1

	def _counters(self) -> dict:
		"""Running totals of what the shim and the effect cache did, for the frame log (which logs their change)."""
		r, e = self.report, self.effects
		return {
			'paths_converted': r.pathsConverted, 'path_cache_hits': r.pathCacheHits, 'convert_ms': r.convertSeconds * 1000,
			'images_uploaded': r.imagesUploaded, 'effects_built': e.built, 'effects_hits': e.hits,
			'effects_ms': e.seconds * 1000, 'effects_source_ms': e.sourceSeconds * 1000,
			'effects_stale': e.stale, 'lossy': sum(r.lossy.values()), 'missing': sum(r.missing.values()),
			'item_cache_built': self.itemCache.built, 'item_cache_hits': self.itemCache.hits,
			'query_items': r.calls['query items'],
			'paths_drawn': r.calls['paths drawn'], 'text_drawn': r.calls['text drawn'],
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
			'presented': self._presented - self._logPresented,
			'record_ms': {'mean': round(sum(secondsList) / len(secondsList) * 1000, 2), 'max': round(secondsList[-1] * 1000, 2)},
			'full': sum(1 for a in areas if a < 0),
			'area': round(sum(a for a in areas if a > 0) / max(1, sum(1 for a in areas if a > 0)), 1),
			'items': round(sum(f[1] for f in recent) / len(recent), 1),
		}
		if self.pictureStats:  # `LEVITY_CANVAS_WHY`: the pictures of this second that QPainter left nearly empty, and how many there were
			line['pictures'] = {'n': len(self.pictureStats), 'empty': [r for r in self.pictureStats if r[1] < 0.02][:4]}
			self.pictureStats = []
		top = sorted(self.effects.byKind.items(), key=lambda kv: -kv[1][1])[:4]
		self.effects.byKind = {}
		line['effects_top'] = {k: {'n': n, 'ms': round(sec * 1000, 1)} for k, (n, sec) in top}
		now_c = self._counters()
		for k, v in now_c.items():
			before = self._logCounters.get(k, 0)
			line[k] = round(v - before if v >= before else v, 1)  # a smaller total: the report was cleared
		self._logCounters = now_c
		self._logPresented = self._presented
		if self.effects.why:  # `LEVITY_CANVAS_WHY`: why pictures were made stale; replaces the count with the breakdown
			line['effects_stale'] = dict(sorted(self.effects.why.items(), key=lambda kv: -kv[1])[:5])
			self.effects.why = {}
		lossyNow, missingNow = dict(self.report.lossy), dict(self.report.missing)
		if top := _kindDeltas(lossyNow, self._logLossy):
			line['lossy_top'] = top
		if top := _kindDeltas(missingNow, self._logMissing):
			line['missing_top'] = top
		self._logLossy, self._logMissing = lossyNow, missingNow
		timersNow = getattr(self.report, 'timers', None)
		if timersNow:  # `LEVITY_CANVAS_TIMERS=1`: ms per frame in each walk/paint phase (and item class)
			frames = max(1, len(recent))
			line['timers_ms'] = {k: round(v / frames * 1000, 3) for k, v in timersNow.items()}
			timersNow.clear()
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
		self.itemCache.clear()
		# The canvas walk queries only the dirty region; with its Python items a Qt BSP index costs more to query and keep
		# updated than the linear scan (measured ~1.5-2.1 ms vs ~1.0 ms per record for the same region on the home board).
		scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
		self.effects.sceneArea = scene.sceneRect().width() * scene.sceneRect().height()
		scene.changed.connect(self._sceneChanged)
		if os.environ.get('LEVITY_CANVAS_WHY'):
			self._traceWholeScene(scene)
		if self.sky is not None:
			self.sky.bind()

	def _traceWholeScene(self, scene):
		"""`LEVITY_CANVAS_WHY=1`: name who dirties the whole scene. Python calls to `scene.update` and `scene.invalidate` log
		their caller, and the first whole-scene change lists the items that are as large as the scene (an item that big
		updating is a whole-scene change)."""
		import logging
		import traceback
		log = logging.getLogger(__name__)
		for name in ('update', 'invalidate'):
			original = getattr(scene, name)

			def wrapped(*args, _original=original, _name=name, **kw):
				rect = args[0] if args and hasattr(args[0], 'width') else None
				if rect is None or rect.width() * rect.height() >= 0.9 * scene.sceneRect().width() * scene.sceneRect().height():
					frames = traceback.extract_stack(limit=5)[:-1]
					if self._wholeCount < 40:  # a flood of warnings through rich costs more than the thing being traced
						self._wholeCount += 1
						log.warning('whole-scene scene.%s from %s', _name, ' < '.join(f'{f.name}@{os.path.basename(f.filename)}:{f.lineno}' for f in reversed(frames)))
				return _original(*args, **kw)
			setattr(scene, name, wrapped)
		self._wholeListed = False
		self._wholeCount = 0
		# Items as large as the scene (CentralPanel, the busy blocker): their own `update` is a whole-scene change.
		from ..Modules.CentralPanel import CentralPanel
		original = CentralPanel.update

		def updated(self_, *a, _original=original, **kw):
			if self._wholeCount < 40:
				self._wholeCount += 1
				frames = traceback.extract_stack(limit=6)[:-1]
				log.warning('CentralPanel.update from %s', ' < '.join(f'{f.name}@{os.path.basename(f.filename)}:{f.lineno}' for f in reversed(frames)))
			return _original(self_, *a, **kw)
		CentralPanel.update = updated

	def _listBigItems(self):
		scene = self._connected
		area = scene.sceneRect().width() * scene.sceneRect().height()
		import logging
		big = [f'{type(i).__name__}[{getattr(i, "name", "") if not callable(getattr(i, "name", "")) else i.name()}]' for i in scene.items() if i.sceneBoundingRect().width() * i.sceneBoundingRect().height() >= 0.9 * area]
		logging.getLogger(__name__).warning('items as large as the scene: %s', big[:12])

	def invalidate(self):
		"""Repaint the whole scene on the next frame."""
		self._dirty = None
		self.effects.clear()
		self.update()

	def redraw(self):
		"""Repaint the whole scene on the next frame, keeping cached item and effect pictures.

		For a change behind the items (the ground: `refreshBackdrop`): the scene's items did not change, so the
		effect pictures are still exact and do not need to be rebuilt."""
		self._dirty = None
		self.update()

	def _sceneChanged(self, regions=None):
		if regions:
			self.effects.invalidate(regions)
			if getattr(self, '_wholeListed', True) is False and self._connected is not None:
				sr = self._connected.sceneRect()
				if any(r.width() * r.height() >= 0.9 * sr.width() * sr.height() for r in regions):
					self._wholeListed = True
					self._listBigItems()
		if self._dirty is None:
			self.update()
			return
		if not regions:
			# `changed` also fires with no regions after a frame that had nothing new; asking for a frame then made
			# an empty paint after every real one, and so a steady loop on a scene that never stops changing.
			return
		dirty = self._dirty
		for r in regions:
			addDirty(dirty, r.adjusted(-_PAD, -_PAD, _PAD, _PAD))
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
		if dirty is not None and not dirty:
			return
		started = time.perf_counter()
		self._dirty = []
		view = transform * QTransform.fromScale(ratio, ratio)
		if dirty is None:
			regions = [None]
		else:
			bounds = scene.sceneRect().adjusted(-_PAD, -_PAD, _PAD, _PAD)
			regions = [r for r in (d.intersected(bounds) for d in dirty) if not r.isEmpty()]
			if not regions:
				return
		self.beginCanvasPainting(self._canvas)
		shim = CanvasPainterShim(painter, self.report, ratio)
		shim.cache = self.pathCache
		shim.ground = self.groundImages
		shim.effects = self.effects
		shim.imageCache = self.images
		shim.itemCache = self.itemCache
		shim.clipItems = self.clipItems
		shim.redraw = []
		ground = None if getattr(scene, 'skyLayer', None) is not None else scene.backdrop()  # the cloud layer draws its own
		for region in regions:
			t0 = self._clock()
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
			if _PICTURES and not self._pictureFailed:
				try:
					painted = self._recordPicture(painter, scene, view, region)
				except Exception:  # noqa: BLE001 - the cleared area must not stay empty: the shim paints it, and pictures stop
					import logging
					logging.getLogger(__name__).exception('Canvas pictures failed; the shim paints from now on')
					self._pictureFailed = True
					painted = paintScene(scene, shim, ground, scene.sceneRect(), region)
			elif self._profilePath and time.monotonic() >= self._profileAt:  # `LEVITY_CANVAS_PROFILE=<path>`: every record in one cProfile, written every 20 records
				if self._profile is None:
					import cProfile
					self._profile = cProfile.Profile()
				self._profile.enable()
				painted = paintScene(scene, shim, ground, scene.sceneRect(), region)
				self._profile.disable()
				self._profiled += 1
				if self._profiled % 20 == 0:
					self._profile.dump_stats(self._profilePath)
			else:
				painted = paintScene(scene, shim, ground, scene.sceneRect(), region)
			area = region.width() * region.height() if region is not None else -1.0
			seconds = self._clock() - t0
			self.frames.append((area, painted, seconds))
			self._log(area, painted, seconds)
		del self.frames[:-120]
		painter.resetClipping()
		self.endCanvasPainting()
		if shim.redraw:  # items that just moved to the picture route: draw their place again
			for r in shim.redraw:
				addDirty(self._dirty, r.adjusted(-_PAD, -_PAD, _PAD, _PAD))
			self.update()
		self.recordSeconds.append(time.perf_counter() - started)
		del self.recordSeconds[:-120]

	def _recordPicture(self, painter, scene, view: QTransform, region):
		"""`LEVITY_CANVAS_PICTURES=1` (prototype): QPainter draws the items of `region` into an image (`scene.render`, so
		the items' own caches and effects apply) and the canvas only composites it as a texture. No Python walk of the
		items by the shim, so what costs is what QPainter costs plus one upload of the changed rectangle."""
		from PySide6.QtCore import QRect
		from PySide6.QtGui import QImage, QPainter as QtPainter
		# An image is freed a few frames after it was drawn, not at the next record: the GPU runs behind the recording (Metal
		# keeps frames in flight), and a texture freed under a queued draw comes out as a black box until a later frame
		# paints the place again.
		self._pictureFrame += 1
		keep = [(f, ci) for f, ci in self._pictureImages if self._pictureFrame - f <= _PICTURE_KEEP]
		for f, ci in self._pictureImages:
			if self._pictureFrame - f > _PICTURE_KEEP:
				painter.removeImage(ci)
		self._pictureImages = keep
		full = QRect(0, 0, self._pixels.width(), self._pixels.height())
		device = full if region is None else view.mapRect(region).toAlignedRect().intersected(full)
		if device.isEmpty():
			return 0
		image = QImage(device.size(), QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(Qt.GlobalColor.transparent)  # not fill(0): that overload set is ambiguous (a GlobalColor would be opaque)
		p = QtPainter(image)
		p.setRenderHints(QtPainter.RenderHint.Antialiasing | QtPainter.RenderHint.TextAntialiasing | QtPainter.RenderHint.SmoothPixmapTransform)
		source = view.inverted()[0].mapRect(QRectF(device))
		scene.render(p, QRectF(0, 0, device.width(), device.height()), source)
		p.end()
		if _WHY or _DUMP:  # `LEVITY_CANVAS_WHY=1`: how much of each picture QPainter really drew (an empty one is the QPainter side's fault)
			import numpy as np
			a = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[::4, ::4, 3]
			share = float((a > 8).mean())
			self.pictureStats.append((device.getRect(), round(share, 3)))
			if _DUMP and self._pictureDumped < 60 and region is not None:
				self._pictureDumped += 1
				image.save(f'{_DUMP}/picture-{self._pictureDumped:03d}-{device.x()}x{device.y()}-{round(share, 2)}.png')
		# The QImage is premultiplied; read as straight alpha, every translucent pixel is multiplied by its alpha twice
		# (the same rule as `paint` below for the canvas itself): a translucent card or shadow came out dark.
		ci = painter.addImage(image, QCanvasPainter.ImageFlag.Premultiplied)
		self._pictureImages.append((self._pictureFrame, ci))
		self.report.imagesUploaded += 1
		painter.save()
		painter.resetTransform()
		painter.drawImage(ci, QRectF(device))
		painter.restore()
		return 1

	def paint(self, painter):
		if self.sky is not None:
			started = time.perf_counter()
			w, h = self.width(), self.height()
			if self.sky.gcReady:  # the sky and the glass, kept (`CloudSkyLayer._composeCache`)
				painter.drawImage(self.sky._gcImage, QRectF(0, 0, w, h))
				self.sky.paintGlassFaces(painter, w, h)
			elif self.sky._accumImage is not None:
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
