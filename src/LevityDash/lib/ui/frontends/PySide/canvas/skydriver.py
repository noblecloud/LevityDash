"""The cloud sky with no widget in the window: `[Sky] clouds = true` together with `[Sky] cloud-gpu = true`.

`CloudSky` (`cloudsky.py`) draws the sky in a `QCanvasPainterWidget`, a QRhiWidget, and every repaint of that widget ends in
a synchronous offscreen GPU frame the main thread waits on (`QRhi::endOffscreenFrame`, 46% of lev's main thread, 12-09).
Here nothing of the sort is in the window. A plain `QObject` renders the sky in the own GL context of `cloudgpu.py`, beside the
window, on a timer, never inside a paint:

* a cloud frame every `1 / clouds-fps` seconds: ground (the scene's backdrop at `clouds-scale`, uploaded when it changes) plus
  clouds from `clouds.frag`, blended over the sky the context keeps (`clouds-accumulate`, the whole frame when `_fresh`: a new
  size or a big change of light), read back as one finished picture (`cloudgpu.renderSky`);
* the contrails at each `contrail-fps` tick (`cloudgpu.renderTrails`), one transparent picture, with only the area the
  trails cover (before and after) invalidated.

`LevityScene.drawBackground` then does what it always did, with the picture standing in for the plain ground: it draws the
sky picture scaled to the scene (`paintSky`, a pre-scaled pixmap made once per picture and size, so a repaint is a blit of
the exposed rect), the stars as before (`_drawStars`), then the contrail picture (`paintTrails`). A new cloud frame
invalidates the scene's background layer; nothing else repaints for it.

Inputs, light, wind drift and the shader data are shared with `CloudSky` (`skysource.py`).

Glass: the CPU faces (frost and liquid) read the sky from `snapshot()`, the finished picture plus stars plus trails composed
at `glass-refresh` seconds (`_offerToGlass`, then `LevityScene.skyChanged`). `gpu-glass` needs the Canvas widget; here it is
not supported, logged once, and the CPU faces are used.

Start-up: nothing of this runs while the board loads. `bind()` leaves the plain ground in place and `cloud-gpu-delay` seconds
(default 20) after it the engine is made (context, shader compile and link) and the first frame drawn, so a slow compile on a
driver delays no first paint. The first frames log one WARNING each (GL strings and compile time from `cloudgpu`, render and
readback ms, picture statistics), a GUI-thread step over 50 ms logs its name (once a minute per step), `LEVITY_CLOUD_GPU_DUMP=dir`
saves the pictures as PNG, and a picture that is black over a bright ground is caught (see `_check`) before it is shown.

Fallback: if the own context cannot be made, the shader does not build or a frame fails, one warning is logged and the driver
unregisters itself (`scene.skyLayer = None`): the scene draws the plain ground sky exactly as `cloud-draw = false` does. It
never retries.
"""
import os
import pathlib
import time
from contextlib import contextmanager

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QPainter, QPixmap

from LevityDash.lib.ui.frontends.PySide import cloudgpu
from .skysource import SkySource, _CLOUD_EPOCH, log

__all__ = ['CloudSkyDriver']


@contextmanager
def _step(name: str):
	"""A GUI-thread step: over 50 ms it is logged by name (`cloudgpu.slow`, at most once a minute per step)."""
	started = time.perf_counter()
	try:
		yield
	finally:
		cloudgpu.slow(name, started)


def _owned(image: QImage) -> QImage:
	"""`image` as RGBA8888 with pixels of its own (the glass code reads three bytes of four, and keeps the picture)."""
	converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
	return converted.copy() if not converted.isNull() else converted


class CloudSkyDriver(SkySource):
	"""See the module docstring. `view` is the `LevitySceneView` whose scene's background this sky is."""

	paintsBackground = True
	frameId = 0

	def __init__(self, view, parent=None):
		super().__init__(view, parent)
		self._broken = False
		self._picture = None  # QImage, opaque premultiplied: ground and clouds at the cloud resolution
		self._pixmap = None  # the picture as a pixmap at the cloud resolution; the paint scales it (bilinear), see `paintSky`
		self._trailPixmap = None
		self._trailBox = QRectF()  # the area (viewport logical pixels) the trail picture covers
		self._trailRect = QRectF()  # where the contrails are now, in the viewport's logical pixels
		self._ready = True  # `bind` holds the engine back until the board has been up for `cloud-gpu-delay` seconds
		self._begun = QTimer(self)
		self._begun.setSingleShot(True)
		self._begun.timeout.connect(self._begin)
		self._checked = 0  # sky frames inspected so far (the first three, again after a switch of the compositing)
		self._framesDone = 0
		self._cpuTried = False
		self._firstTrails = True
		self._dumpDir = os.environ.get('LEVITY_CLOUD_GPU_DUMP') or None
		self._ground = None  # (key, QImage)
		self._grabbed = None  # the picture glass cards look at (`snapshot`): sky, stars and trails as of the last offer
		self._snap = None
		self._glassAt = 0.0
		self._trailAt = 0.0
		self._due = False
		if self.o.get('gpu-glass'):
			log.warning('[Sky] gpu-glass needs the Canvas widget and is not supported with cloud-gpu (no widget in the window); glass cards use the CPU faces')
			self.o['gpu-glass'] = False
		self._timer = QTimer(self)
		self._timer.setInterval(max(20, round(1000 / max(0.01, self.o['clouds-fps']))))
		self._timer.timeout.connect(self.renderFrame)
		self._soon = QTimer(self)
		self._soon.setSingleShot(True)
		self._soon.timeout.connect(self.renderFrame)
		self._trailTimer.timeout.connect(self._trailTick)

	# -- the window it is the background of ---------------------------------------------------------------------

	def width(self):
		return self.view.viewport().width()

	def height(self):
		return self.view.viewport().height()

	def devicePixelRatioF(self):
		return self.view.devicePixelRatioF()

	def drawsGlass(self, glass) -> bool:
		return False  # CPU faces only (see the module docstring)

	def bind(self):
		scene = self.view.scene()
		if scene is None:
			return
		scene.skyLayer = self
		self.view.viewport().installEventFilter(self)
		self._open()
		self.readInputs()
		self._timer.start()
		self._inputsTimer.start()
		if self.o.get('contrails'):
			self._airTimer.start()
			self.refreshAir()
		self._startTimingLog()
		delay = max(0.0, self.o.get('cloud-gpu-delay', 20.0))
		self._ready = delay <= 0.0
		if delay > 0.0:
			log.warning(f'cloud sky on the GPU: the context and the first frame are made {delay:.0f} s from now ([Sky] cloud-gpu-delay), after the board is up; plain ground until then')
			self._begun.start(round(delay * 1000))
		else:
			self._soon.start(100)  # the first frame as soon as the window has a size

	def _begin(self):
		self._ready = True
		self._fresh = True
		self.renderFrame()

	def eventFilter(self, watched, event):
		if event.type() == QEvent.Type.Resize and not self._broken:
			self.resized()
		return False

	def resized(self):
		self._fresh = True
		self._glassAt = 0.0  # a picture composed at the old size would look stale through the glass
		self._soon.start(250)  # one frame once the size has settled

	def update(self):
		if self._fresh and not self._broken and not self._soon.isActive():
			self._soon.start(300)

	# -- the cloud frame ----------------------------------------------------------------------------------------

	def _fail(self, why: str):
		"""One warning, then the plain ground sky for good."""
		if self._broken:
			return
		self._broken = True
		log.warning(f'cloud sky on the GPU: {why}; the sky is drawn without clouds (the plain ground)')
		for timer in (self._timer, self._soon, self._begun, self._trailTimer, self._inputsTimer, self._airTimer):
			timer.stop()
		scene = self.view.scene()
		self._picture, self._trailFrame, self._trailPixmap, self._pixmap, self._grabbed, self._snap = None, None, None, None, None, None
		if scene is not None:
			if scene.skyLayer is self:
				scene.skyLayer = None  # glass pacing, star handling and drawBackground go back to the no-layer behaviour
			scene.refreshBackdrop()

	def _gpu(self):
		cloudgpu.enable()
		if not cloudgpu.available():
			self._fail('no OpenGL 4.1 context here')
			return None
		return cloudgpu

	def _groundImage(self, pixels):
		"""The scene's ground at the cloud resolution, remade when the backdrop, the size or the scene changes."""
		scene = self.view.scene()
		rect = scene.sceneRect()
		key = (scene.groundVersion, pixels, rect.getRect())
		if self._ground is not None and self._ground[0] == key:
			return self._ground
		ground = QImage(pixels[0], pixels[1], QImage.Format.Format_RGBA8888_Premultiplied)
		ground.fill(Qt.GlobalColor.black)
		p = QPainter(ground)
		p.scale(pixels[0] / max(1.0, rect.width()), pixels[1] / max(1.0, rect.height()))
		p.translate(-rect.topLeft())
		p.fillRect(rect, scene.backdrop())
		p.end()
		self._ground = (key, ground)
		self._dump('ground', ground)
		return self._ground

	def cloudPixels(self):
		"""The cloud frame's size: the window in device pixels times `clouds-scale`, its longer side held to `cloud-gpu-max` (a
		marched frame costs by its pixels, and a big window on a slow GPU is the one that stalls)."""
		ratio = self.devicePixelRatioF() * max(0.1, min(1.0, self.o['clouds-scale']))
		w, h = max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))
		limit = max(64, round(self.o.get('cloud-gpu-max', 1280)))
		if max(w, h) > limit:
			k = limit / max(w, h)
			w, h = max(1, round(w * k)), max(1, round(h * k))
		return w, h

	def renderFrame(self):
		"""One cloud frame, now, outside any paint."""
		scene = self.view.scene()
		if self._broken or not self._ready or scene is None or self.width() < 2 or self.height() < 2:
			return
		started = time.perf_counter()
		first = self._framesDone == 0
		with _step('making the engine'):
			gpu = self._gpu()
		if gpu is None:
			return
		pixels = self.cloudPixels()
		self.clock = (time.time() - _CLOUD_EPOCH) * max(0.0, self.o['clouds-drift'])
		with _step('ground image'):
			key, ground = self._groundImage(pixels)
		data = self._skyData(*pixels, 2)
		alpha = 1.0 if self._fresh else max(0.05, min(1.0, self.o['clouds-accumulate']))
		with _step('render and readback'):
			image = gpu.renderSky(pixels[0], pixels[1], data, ground, key, alpha)
		if image is None:
			self._fail('the cloud frame could not be drawn')
			return
		timings = dict(cloudgpu.lastTimings)
		for name in ('render', 'readback'):
			if timings.get(name, 0.0) > 50.0:
				cloudgpu.slowMs(f'GPU {name}', timings[name])
		if first:
			log.warning(f'cloud sky first frame: {pixels[0]}x{pixels[1]} (window {self.width()}x{self.height()}, dpr {self.devicePixelRatioF():g}, '
			            f'clouds-scale {self.o["clouds-scale"]:g}, cloud-gpu-max {self.o.get("cloud-gpu-max", 1280):g}), render {timings.get("render", 0):.0f} ms, '
			            f'readback {timings.get("readback", 0):.0f} ms, whole step {(time.perf_counter() - started) * 1000:.0f} ms'
			            + (', ground composited on the CPU' if gpu.groundOnCpu() else ''))
		if self._checked < 3 and not self._check(ground, image):
			return
		self._framesDone += 1
		self._fresh = False
		self._picture = image
		with _step('picture to pixmap'):
			self._pixmap = QPixmap.fromImage(image)
		self.frameId += 1
		self.frameSeconds = (self.frameSeconds + [time.perf_counter() - started])[-120:]
		with _step('offer to glass'):
			self._offerToGlass()
		with _step('invalidate'):
			scene.invalidate(scene.sceneRect(), scene.SceneLayer.BackgroundLayer)

	# -- checking the first pictures ------------------------------------------------------------------------------

	def _check(self, ground, image) -> bool:
		"""Look at the first three sky pictures: log the ground's and the picture's colour statistics, save them with
		`LEVITY_CLOUD_GPU_DUMP`, and catch a black sky. A picture whose mean luma is under 0.35 of a bright ground's (above 0.15)
		is not clouds over that ground. The first time the ground is composited on the CPU instead of sampled in the shader (the
		texture is the likeliest thing to be wrong on a driver); if the picture is still black, the plain ground sky for good.
		True when the picture may be shown."""
		self._checked += 1
		n = self._checked
		try:
			g, p = cloudgpu.pictureStats(ground), cloudgpu.pictureStats(image)
		except Exception as error:  # noqa: BLE001 - statistics are a diagnostic, never a reason to lose the sky
			log.warning(f'cloud sky: could not measure frame {n}: {error!r}')
			return True
		log.warning(f'cloud sky frame {n}: ground {cloudgpu.describe(g)}; picture {cloudgpu.describe(p)}')
		self._dump(f'sky-{n}', image)
		if g['luma'] > 0.15 and p['luma'] < 0.35 * g['luma']:
			if not cloudgpu.groundOnCpu() and not self._cpuTried:
				self._cpuTried = True
				log.warning('cloud sky: the picture is mostly black over a bright ground; the shader does not read the ground texture here. '
				            'Compositing the ground on the CPU from now on')
				cloudgpu.setGroundOnCpu(True)
				self._checked = 0
				self._fresh = True
				self._soon.start(50)
				return False
			self._fail(f'the picture is mostly black over a bright ground (luma {p["luma"]:.2f} against {g["luma"]:.2f})')
			return False
		return True

	def _dump(self, name: str, image) -> None:
		"""`LEVITY_CLOUD_GPU_DUMP=/dir`: the first of each kind of picture as PNG, in full colour (straight alpha, no quantising)."""
		if not self._dumpDir or image is None or image.isNull():
			return
		try:
			folder = pathlib.Path(self._dumpDir)
			folder.mkdir(parents=True, exist_ok=True)
			straight = image.convertToFormat(QImage.Format.Format_RGBA8888)
			if not straight.save(str(folder / f'cloud-{name}.png'), 'PNG'):
				log.warning(f'cloud sky: could not save {name} in {folder}')
		except Exception as error:  # noqa: BLE001
			log.warning(f'cloud sky: could not save {name}: {error!r}')

	# -- the contrails ------------------------------------------------------------------------------------------

	def _trailTick(self):
		"""A trail picture, unless it is expensive here: one that costs more than a quarter of the gap between ticks is
		skipped, as in `CloudSky._trailTick`."""
		if not self._ready or self._broken or self._picture is None:
			return  # no engine yet: nothing to draw trails with, and nothing under them
		recent = self.frameSeconds[-5:]
		now = time.monotonic()
		if recent and now - self._trailAt < 4.0 * sorted(recent)[len(recent) // 2]:
			return
		self._trailAt = now
		if self.o.get('contrails'):
			self._makeTrails()

	def _makeTrails(self):
		scene = self.view.scene()
		w, h = self.width(), self.height()
		if self._broken or scene is None or w < 1 or h < 1:
			return
		started = time.perf_counter()
		segments = []
		area = QRectF()
		for d1, d2, d3, d4, lineWidth, a, b in self._trailSegments(w, h):
			segments.append(((d1, d2, d3, d4), lineWidth / 2.0, (a[0], a[1], b[0], b[1])))
			area = area.united(QRectF(min(a[0], b[0]), min(a[1], b[1]), abs(a[0] - b[0]), abs(a[1] - b[1])).adjusted(-lineWidth, -lineWidth, lineWidth, lineWidth))
		if not segments:
			# No trails: no GL, no pixmap, and only the place the last ones were is repainted (once).
			if self._trailPixmap is not None or self._trailFrame is not None or not self._trailRect.isEmpty():
				self._trailFrame = None
				self._trailsEnded()
			return
		gpu = self._gpu()
		if gpu is None:
			return
		scale = max(0.1, min(1.0, self.o.get('contrail-scale', 0.5))) * self.devicePixelRatioF()
		box = area.intersected(QRectF(0, 0, w, h)).adjusted(-2, -2, 2, 2).intersected(QRectF(0, 0, w, h))
		if box.isEmpty():
			return
		with _step('trails render and readback'):
			image = gpu.renderTrails(w, h, scale, segments, (box.x(), box.y(), box.width(), box.height()))
		if image is None:
			self._fail('the contrail picture could not be drawn')
			return
		before, self._trailRect = self._trailRect, area
		self._trailFrame = image
		self._trailBox = QRectF(box.x(), box.y(), image.width() / scale, image.height() / scale)  # what the picture's pixels really span
		with _step('trails to pixmap'):
			self._trailPixmap = QPixmap.fromImage(image)
		if self._firstTrails:
			self._firstTrails = False
			self._dump('trails-1', image)
			log.warning(f'cloud sky first trails: {image.width()}x{image.height()} picture for {len(segments)} segments over {box.width():.0f}x{box.height():.0f} px')
		self.frameSeconds = (self.frameSeconds + [time.perf_counter() - started])[-120:]
		with _step('trails invalidate'):
			self._invalidateViewRect(before.united(area))

	def _trailsEnded(self):
		before, self._trailRect = self._trailRect, QRectF()
		self._trailPixmap = None
		self._trailFrame = None
		self._invalidateViewRect(before)

	def _invalidateViewRect(self, rect: QRectF):
		"""Repaint the background where `rect` (viewport logical pixels) is, and no more."""
		scene = self.view.scene()
		if scene is None or rect.isEmpty():
			return
		sr = scene.sceneRect()
		kx, ky = sr.width() / max(1.0, self.width()), sr.height() / max(1.0, self.height())
		area = QRectF(sr.x() + rect.x() * kx, sr.y() + rect.y() * ky, rect.width() * kx, rect.height() * ky).adjusted(-2, -2, 2, 2)
		scene.invalidate(area.intersected(sr), scene.SceneLayer.BackgroundLayer)

	# -- what `LevityScene.drawBackground` draws ------------------------------------------------------------------

	def paintSky(self, painter, rect) -> bool:
		"""The ground and clouds over `rect` (scene coordinates). False when there is no picture yet: the scene draws the plain ground.

		The picture is drawn at its own (cloud) size, scaled by the painter with bilinear filtering: on the GL viewport that is
		the GPU's work on a texture a fifth the size, where a CPU upscale to the device made a 20 MB pixmap per frame (12 to 18 ms
		a frame here, ~0.1 ms for this; a full repaint costs about the same either way)."""
		scene = self.view.scene()
		pixmap = self._pixmap
		if pixmap is None or scene is None:
			return False
		sr = scene.sceneRect()
		target = rect.intersected(sr)
		if sr.isEmpty() or target.isEmpty():
			return False
		if not sr.contains(rect):
			painter.fillRect(rect, scene.backdrop())
		kx, ky = pixmap.width() / sr.width(), pixmap.height() / sr.height()
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawPixmap(target, pixmap, QRectF((target.x() - sr.x()) * kx, (target.y() - sr.y()) * ky, target.width() * kx, target.height() * ky))
		painter.restore()
		return True

	def _trailScene(self, scene) -> QRectF:
		"""Where the trail picture goes, in scene coordinates."""
		sr = scene.sceneRect()
		kx, ky = sr.width() / max(1.0, self.width()), sr.height() / max(1.0, self.height())
		b = self._trailBox
		return QRectF(sr.x() + b.x() * kx, sr.y() + b.y() * ky, b.width() * kx, b.height() * ky)

	def paintTrails(self, painter, rect) -> None:
		scene = self.view.scene()
		pixmap = self._trailPixmap
		if pixmap is None or scene is None or not self.o.get('contrails'):
			return
		whole = self._trailScene(scene)
		target = rect.intersected(whole)
		if target.isEmpty() or whole.isEmpty():
			return
		kx, ky = pixmap.width() / whole.width(), pixmap.height() / whole.height()
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawPixmap(target, pixmap, QRectF((target.x() - whole.x()) * kx, (target.y() - whole.y()) * ky, target.width() * kx, target.height() * ky))
		painter.restore()

	# -- the sky glass looks at ---------------------------------------------------------------------------------

	def _offerToGlass(self):
		"""Compose the picture glass cards look at (sky, stars, trails at device size), every `glass-refresh` seconds at most
		and only while there are cards (the first one is made at once), then tell the scene."""
		scene = self.view.scene()
		now = time.monotonic()
		cards = bool(getattr(scene, '_glassBorders', None))
		if self._grabbed is not None and (now < self._glassAt or not cards):
			return
		if cards:
			self._glassAt = now + max(1.0, self.o.get('glass-refresh', 30.0))
		with _step('compose for glass'):
			self._compose(scene)
		if cards:
			scene.skyChanged()

	def _compose(self, scene):
		"""Ground and clouds, then the stars, then the trails, drawn in that order onto an opaque black image at device size:
		what `paintSky`, `_drawStars` and `paintTrails` put on the screen, so glass looks at the sky as it is drawn."""
		ratio = self.devicePixelRatioF()
		pw, ph = max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))
		image = QImage(pw, ph, QImage.Format.Format_RGBA8888_Premultiplied)
		image.fill(Qt.GlobalColor.black)
		p = QPainter(image)
		p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		p.drawImage(QRectF(0, 0, pw, ph), self._picture)
		rect = scene.sceneRect()
		p.save()
		p.scale(pw / max(1.0, rect.width()), ph / max(1.0, rect.height()))
		p.translate(-rect.topLeft())
		try:
			scene._drawStars(p, rect)
		except Exception as error:  # noqa: BLE001 - the stars are a nicety; never take the sky down
			log.debug(f'stars: {error!r}')
		p.restore()
		if self._trailFrame is not None and self.o.get('contrails'):
			b = self._trailBox
			p.drawImage(QRectF(b.x() * pw / max(1, self.width()), b.y() * ph / max(1, self.height()), b.width() * pw / max(1, self.width()), b.height() * ph / max(1, self.height())), self._trailFrame)
		p.end()
		first = self._grabbed is None
		self._grabbed = _owned(image)
		self._snap = None
		if first:
			self._dump('glass-1', self._grabbed)

	def snapshot(self, width, height):
		"""The sky as glass last looked at it (ground, clouds, stars, contrails) as a QImage of `width` x `height`, or None
		before the first frame."""
		image = self._grabbed
		if image is None or image.isNull():
			return None
		key = (id(image), width, height)
		if self._snap is not None and self._snap[0] == key and self._snap[2] is image:
			return self._snap[1]
		if image.width() != width or image.height() != height:
			with _step('glass snapshot scale'):
				image = image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
		self._snap = (key, image, self._grabbed)
		return image
