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

Fallback: if the own context cannot be made, the shader does not build or a frame fails, one warning is logged and the driver
unregisters itself (`scene.skyLayer = None`): the scene draws the plain ground sky exactly as `cloud-draw = false` does. It
never retries.
"""
import time

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QPainter, QPixmap

from .skysource import SkySource, _CLOUD_EPOCH, log

__all__ = ['CloudSkyDriver']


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
		self._pixmaps = {}  # (w, h) -> QPixmap of the picture scaled for the device
		self._trailPixmap = None
		self._trailRect = QRectF()  # where the contrails are now, in the viewport's logical pixels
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
		self._soon.start(100)  # the first frame as soon as the window has a size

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
		for timer in (self._timer, self._soon, self._trailTimer, self._inputsTimer, self._airTimer):
			timer.stop()
		scene = self.view.scene()
		self._picture, self._trailFrame, self._trailPixmap, self._pixmaps = None, None, None, {}
		if scene is not None:
			if scene.skyLayer is self:
				scene.skyLayer = None  # glass pacing, star handling and drawBackground go back to the no-layer behaviour
			scene.refreshBackdrop()

	def _gpu(self):
		from LevityDash.lib.ui.frontends.PySide import cloudgpu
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
		return self._ground

	def renderFrame(self):
		"""One cloud frame, now, outside any paint."""
		scene = self.view.scene()
		if self._broken or scene is None or self.width() < 2 or self.height() < 2:
			return
		started = time.perf_counter()
		gpu = self._gpu()
		if gpu is None:
			return
		ratio = self.devicePixelRatioF() * max(0.1, min(1.0, self.o['clouds-scale']))
		pixels = (max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)))
		self.clock = (time.time() - _CLOUD_EPOCH) * max(0.0, self.o['clouds-drift'])
		key, ground = self._groundImage(pixels)
		data = self._skyData(*pixels, 2)
		alpha = 1.0 if self._fresh else max(0.05, min(1.0, self.o['clouds-accumulate']))
		image = gpu.renderSky(pixels[0], pixels[1], data, ground, key, alpha)
		if image is None:
			self._fail('the cloud frame could not be drawn')
			return
		self._fresh = False
		self._picture = image
		self._pixmaps = {}
		self.frameId += 1
		self.frameSeconds = (self.frameSeconds + [time.perf_counter() - started])[-120:]
		self._offerToGlass()
		scene.invalidate(scene.sceneRect(), scene.SceneLayer.BackgroundLayer)

	# -- the contrails ------------------------------------------------------------------------------------------

	def _trailTick(self):
		"""A trail picture, unless it is expensive here: one that costs more than a quarter of the gap between ticks is
		skipped, as in `CloudSky._trailTick`."""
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
		gpu = self._gpu()
		if gpu is None:
			return
		scale = max(0.1, min(1.0, self.o.get('contrail-scale', 0.5))) * self.devicePixelRatioF()
		segments = []
		area = QRectF()
		for d1, d2, d3, d4, lineWidth, a, b in self._trailSegments(w, h):
			segments.append(((d1, d2, d3, d4), lineWidth / 2.0, (a[0], a[1], b[0], b[1])))
			area = area.united(QRectF(min(a[0], b[0]), min(a[1], b[1]), abs(a[0] - b[0]), abs(a[1] - b[1])).adjusted(-lineWidth, -lineWidth, lineWidth, lineWidth))
		image = gpu.renderTrails(w, h, scale, segments)
		if image is None:
			self._fail('the contrail picture could not be drawn')
			return
		before, self._trailRect = self._trailRect, area
		self._trailFrame = image
		self._trailPixmap = QPixmap.fromImage(image)
		self.frameSeconds = (self.frameSeconds + [time.perf_counter() - started])[-120:]
		self._invalidateViewRect(before.united(area))

	def _trailsEnded(self):
		before, self._trailRect = self._trailRect, QRectF()
		self._trailPixmap = None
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

	def _skyPixmap(self, size):
		pixmap = self._pixmaps.get(size)
		if pixmap is None:
			if len(self._pixmaps) >= 3:  # a grab at another scale now and then; not one per size ever asked for
				self._pixmaps.pop(next(iter(self._pixmaps)))
			scaled = self._picture.scaled(size[0], size[1], Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
			pixmap = self._pixmaps[size] = QPixmap.fromImage(scaled)
		return pixmap

	@staticmethod
	def _scale(painter) -> float:
		return painter.worldTransform().m11() * (painter.device().devicePixelRatioF() if painter.device() else 1.0)

	def paintSky(self, painter, rect) -> bool:
		"""The ground and clouds over `rect` (scene coordinates). False when there is no picture yet: the scene draws the plain ground."""
		scene = self.view.scene()
		if self._picture is None or scene is None:
			return False
		sr = scene.sceneRect()
		target = rect.intersected(sr)
		if sr.isEmpty() or target.isEmpty():
			return False
		scale = self._scale(painter)
		size = (max(1, round(sr.width() * scale)), max(1, round(sr.height() * scale)))
		pixmap = self._skyPixmap(size)
		if not sr.contains(rect):
			painter.fillRect(rect, scene.backdrop())
		kx, ky = pixmap.width() / sr.width(), pixmap.height() / sr.height()
		painter.drawPixmap(target, pixmap, QRectF((target.x() - sr.x()) * kx, (target.y() - sr.y()) * ky, target.width() * kx, target.height() * ky))
		return True

	def paintTrails(self, painter, rect) -> None:
		scene = self.view.scene()
		pixmap = self._trailPixmap
		if pixmap is None or scene is None or not self.o.get('contrails'):
			return
		sr = scene.sceneRect()
		target = rect.intersected(sr)
		if target.isEmpty():
			return
		kx, ky = pixmap.width() / sr.width(), pixmap.height() / sr.height()
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawPixmap(target, pixmap, QRectF((target.x() - sr.x()) * kx, (target.y() - sr.y()) * ky, target.width() * kx, target.height() * ky))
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
		self._compose(scene)
		if cards:
			scene.skyChanged()

	def _compose(self, scene):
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
			p.drawImage(QRectF(0, 0, pw, ph), self._trailFrame)
		p.end()
		self._grabbed = _owned(image)
		self._snap = None

	def snapshot(self, width, height):
		"""The sky as glass last looked at it (ground, clouds, stars, contrails) as a QImage of `width` x `height`, or None
		before the first frame."""
		image = self._grabbed
		if image is None or image.isNull():
			return None
		key = (id(image), width, height)
		if self._snap is not None and self._snap[0] == key:
			return self._snap[1]
		if image.width() != width or image.height() != height:
			image = image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
		self._snap = (key, image)
		return image
