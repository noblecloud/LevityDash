"""The cloud sky with no widget in the window: `[Sky] clouds = true` together with `[Sky] cloud-gpu = true`.

`CloudSky` (`cloudsky.py`) draws the sky in a `QCanvasPainterWidget`, a QRhiWidget, and every repaint of that widget ends in
a synchronous offscreen GPU frame the main thread waits on (`QRhi::endOffscreenFrame`, 46% of lev's main thread, 12-09).
Here nothing of the sort is in the window, and the GUI thread never waits on the GPU at all. A plain `QObject` asks a render thread
(`skythread.py`, `SkyThread`) for pictures on a timer, never inside a paint, and takes them back as queued signals:

* a cloud frame every `1 / clouds-fps` seconds: ground (the scene's backdrop at `clouds-scale`) plus clouds from `clouds.frag`,
  blended over the sky the engine keeps (`clouds-accumulate`, the whole frame when `_fresh`: a new size or a big change of light),
  read back as one finished picture. A tick that would draw the picture already on screen is skipped: when no input changed
  and the sky clock advanced less than `clouds-step` seconds (the clock already includes `clouds-drift`), the next tick asks
  again instead of marching the same sky;
* the contrails at each `contrail-fps` tick, one transparent picture, with only the area the trails cover (before and after)
  invalidated. A trail is a rigid shape that slides with the wind and only widens and fades, so its *body* (every segment but the newest
  one) is drawn once into a picture of its own, kept per aircraft (`_Body`) and moved by whole pixels as the air carries it
  (`_slideBodies`); each tick draws only the *head* (the segments newer than the body's cut), and a body is drawn again every
  `BODY_REFRESH` seconds to pick up the widening and the fade.

Which engine sits in the thread is `[Sky] cloud-gpu-backend` (`LEVITY_CLOUD_GPU_BACKEND`): `rhi` (default), the Canvas Painter brush
path of `CloudSky` on a QRhi of the thread's own (Metal on macOS, the RHI's OpenGL backend elsewhere), or `gl`, `cloudgpu.py`'s own
GL 4.1 context. A request made while one is still in flight is dropped (`SkyThread.skyBusy`); the next tick asks again. The engine
is made in the thread, so a driver's slow shader compile delays only the first picture, and the thread releases the GIL around the
calls that wait for the GPU (`LEVITY_CLOUD_GIL_TRACE=1` names any that do not).

`LevityScene.drawBackground` then does what it always did, with the picture standing in for the plain ground: it draws the
sky picture scaled to the scene (`paintSky`, a pre-scaled pixmap made once per picture and size, so a repaint is a blit of
the exposed rect), the stars as before (`_drawStars`), then the contrail picture (`paintTrails`). A new cloud frame
invalidates the scene's background layer; nothing else repaints for it.

With `[Sky] cloud-gpu-host = service` (default) the thread is replaced by `SkyServiceClient` (`skyclient.py`): the engine lives in the sky
service process (`skyservice.py`), which survives a restart of the display; a warm one hands over its last picture at connect
(`_restored`), a lost service leaves the last picture up while the client reconnects, and a service that cannot be had falls back to
the thread (`_serviceUnreachable`).

Inputs, light, wind drift and the shader data are shared with `CloudSky` (`skysource.py`).

Glass: the CPU faces (frost and liquid) read the sky from `snapshot()`, the finished picture plus stars plus trails composed
at `glass-refresh` seconds (`_offerToGlass`, then `LevityScene.skyChanged`). `gpu-glass` needs the Canvas widget; here it is
not supported, logged once, and the CPU faces are used.

Start-up: nothing of this runs while the board loads. `bind()` leaves the plain ground in place and `cloud-gpu-delay` seconds
(default 20) after it the render thread is started and makes its engine, then draws the first frame, so a slow compile on a
driver delays no first paint (and, in the thread, no GUI work). The first frames log one WARNING each (backend, RHI or GL driver
strings, thread-side render and readback ms, picture statistics), a GUI-thread step over 50 ms logs its name (once a minute per
step), `LEVITY_CLOUD_GPU_DUMP=dir` saves the pictures as PNG (`cloud-<backend>-<pid>-<driver>-<window>-<name>.png`, so two engines do not
overwrite each other), and a picture that is black over a bright ground is caught (see `_check`) before it is shown.

Fallback: if the engine cannot be made, the shader does not build, a frame fails or the picture is black (the `gl` engine first
tries the ground composited on the CPU), one warning is logged, the thread is told to stop, and the driver unregisters itself
(`scene.skyLayer = None`): the scene draws the plain ground sky exactly as `cloud-draw = false` does. It never retries and never
switches to the other backend.
"""
import getpass
import itertools
import math
import os
import re
import pathlib
import time
from contextlib import contextmanager

from PySide6.QtCore import QCoreApplication, QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from LevityDash.lib.ui.frontends.PySide import cloudgpu
from .skyclient import SkyServiceClient, hostChoice
from .skythread import SkyThread, backendChoice
from .skysource import SkySource, _CLOUD_EPOCH, log

__all__ = ['CloudSkyDriver']

_serials = itertools.count(1)  # one per driver in the process, so two engines' dumps do not overwrite each other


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


#: A single GPU piece of a sky frame longer than this (ms) is logged: on a GPU shared with the display it is a freeze of that length.
LONG_PIECE_MS = 100.0
PIECE_ADVICE = 40

#: Seconds a cached trail body is kept before it is drawn again (it widens and fades meanwhile: ~0.02 to 0.04 px a second).
BODY_REFRESH = 25.0

#: Small changes of the sun (degrees) and cloud cover that are not worth a new cloud frame when only the clock moved:
#: at 0.25 degrees of sun the picture changes by 0.2/255 mean and at 0.005 of cover by 0.3/255 (measured on the Orca bench,
#: docs/reviews/optimization-survey-2.md). Wind angle/speed, wisp, view, types and flags are compared exactly: a tiny
#: change there moves the whole cloud field (0.0005 rad of wind is 4.9/255).
SUN_EPS = math.radians(0.25)
COVER_EPS = 0.005
CLEAR_EPS = 0.002


#: Bytes of cached trail bodies kept at device resolution (`[Sky] contrail-body-mb`, default 64): a long trail's body is a picture the size of
#: the window's diagonal strip, and 36 aircraft made several hundred MB. Past it the least recently drawn bodies go (see `_trimBodies`).
BODY_MB = 64.0

#: Seconds an evicted body (or one too big to keep) is not asked for again, so a full cache does not redraw the same body in a loop.
BODY_COOLDOWN = 120.0


class _Body:
	"""One aircraft's trail body as last drawn: its pictures, where it was (`box`, viewport logical pixels, at `t0`), the grid cells and
	rectangles it covered then, the `cut` (birth of the older end of the first segment it does not hold) and how far it has slid since.

	The pictures are `parts`: one pixmap per run of cells (`runs`, a row of the 96 px squares that touch), cut out of the engine's picture,
	not the picture itself. A long diagonal's picture is most of the window and mostly empty; the squares along it are a fifth of that. The
	engine's QImage is not kept at all (a pixmap made from it is a second copy), so a body costs only `bytes`."""
	__slots__ = ('parts', 'bytes', 'box', 'cells', 'runs', 'area', 't0', 'drift', 'cut', 'offset', 'used')

	def __init__(self, image, box, scale, cells, runs, area, t0, drift, cut):
		self.box, self.cells, self.runs, self.area = box, cells, runs, area
		self.parts, self.bytes = self._crop(image, box, scale, runs)
		self.t0, self.drift, self.cut, self.offset = t0, drift, cut, (0, 0)
		self.used = t0

	@staticmethod
	def _crop(image, box, scale, runs):
		"""[(pixmap, logical rect)] for each run's part of `image` (which covers `box` at `scale` pixels per logical pixel), and their bytes.
		Edges are rounded to whole pixels the same way for neighbours, so rows meet exactly and nothing is blended twice."""
		parts, total = [], 0
		for run in runs:
			r = run.intersected(box)
			if r.isEmpty():
				continue
			x0, y0 = round((r.left() - box.x()) * scale), round((r.top() - box.y()) * scale)
			x1, y1 = round((r.right() - box.x()) * scale), round((r.bottom() - box.y()) * scale)
			x0, y0 = max(0, x0), max(0, y0)
			x1, y1 = min(image.width(), x1), min(image.height(), y1)
			if x1 <= x0 or y1 <= y0:
				continue
			pixmap = QPixmap.fromImage(image.copy(x0, y0, x1 - x0, y1 - y0))
			total += pixmap.width() * pixmap.height() * 4
			parts.append((pixmap, QRectF(box.x() + x0 / scale, box.y() + y0 / scale, (x1 - x0) / scale, (y1 - y0) / scale)))
		return parts, total

	def slid(self, now):
		"""Whole logical pixels the air has carried the body since it was drawn."""
		return round(self.drift[0] * (now - self.t0)), round(self.drift[1] * (now - self.t0))

	def layers(self):
		"""[(pixmap, logical rect where it is now)]."""
		dx, dy = self.offset
		return [(pixmap, rect.translated(dx, dy)) for pixmap, rect in self.parts]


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
		self._cpuGround = False
		self._firstTrails = True
		self._dumpDir = os.environ.get('LEVITY_CLOUD_GPU_DUMP') or None
		self._ground = None  # (key, QImage)
		self._serial = next(_serials)
		self._gpuThread = None  # the SkyThread, made when the engine is wanted (`_begin`)
		self._pending = None  # what the cloud frame in flight was made from: (ground, started, pixels)
		self._pendingTrails = None  # (box, area, segments, started)
		self._lastFrame = None  # (data, pixels, ground key, sky clock) of the last cloud frame asked for: `_cloudFrameStill`
		self._everExposed = False  # the window has been on screen once: only then can `isExposed` mean it went away
		self._wasOff = False  # paused because the window was off screen: the first frame back replaces the old sky whole
		self.backend = backendChoice(self.o.get('cloud-gpu-backend'))
		self.host = hostChoice(self.o.get('cloud-gpu-host'))  # `service`: the engine lives in the sky service process (skyservice.py)
		self._connectedAt = None
		self.openSky = None  # `cloud-side` only: an Alpha8 image, how much open sky each pixel of the picture has left, for the stars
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
		self._deviceSky = None  # (key, pixmap): the picture scaled to the window's device size, for a raster viewport (see `paintSky`)
		self._trailGpu = 0.0  # seconds a trail frame takes on the engine (render + readback), smoothed: spaces the next trail frames
		self._trailPaintCost = 0.0  # seconds the repaint after the last trail frame took (`_observePaint`): spaces the next trail frames
		self._trailPaintDue = False
		self._trailRuns = []  # the same cells as rectangles (viewport logical pixels): the only places `paintTrails` draws
		self._trailCells = set()  # the grid cells the contrails cover now (`_cells`), so a trail frame repaints those and not their bounding box
		self._bodies = {}  # aircraft key -> _Body: the cached trail bodies on screen
		self._newBodies = {}  # drawn but not yet shown: they replace the old ones when the head picture made against them arrives
		self._buildCost = 0.0  # seconds the GUI thread spends building one trail frame (`_makeTrails`), smoothed: it paces the next
		self._noBody = {}  # aircraft key -> monotonic time before which no body is made for it again (evicted, or too big to keep)
		self._retired = []  # bodies that no longer fit their trail: still drawn, until the head picture that redraws the whole trail arrives
		self._shown = set()  # aircraft keys the head picture on screen draws
		self.trailStats = {'bodies': 0, 'heads': 0, 'bodyMs': 0.0, 'headMs': 0.0, 'since': time.monotonic()}  # renders asked for and engine ms spent (see `trailReport`)

	@property
	def _trailFrame(self):
		"""The head picture as a QImage (a copy made now: nothing keeps the image, the pixmap is the one copy held), or None. Tests and tools read it."""
		return None if self._trailPixmap is None else self._trailPixmap.toImage()

	@_trailFrame.setter
	def _trailFrame(self, image):
		self._trailPixmap = None if image is None else QPixmap.fromImage(image)

	def _trailsShown(self) -> bool:
		return self._trailPixmap is not None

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
		self.view.paintObserver = self._observePaint
		self._open()
		self.readInputs()
		self._timer.start()
		self._inputsTimer.start()
		if self.o.get('contrails'):
			self._airTimer.start()
			self.refreshAir()
		self._startTimingLog()
		delay = max(0.0, self.o.get('cloud-gpu-delay', 20.0))
		if self.host == 'service':
			delay = 0.0  # nothing is made in this process: the service holds the engine, and a warm one answers with its last picture at once
		self._ready = delay <= 0.0
		if delay > 0.0:
			log.warning(f'cloud sky on the GPU: the context and the first frame are made {delay:.0f} s from now ([Sky] cloud-gpu-delay), after the board is up; plain ground until then')
			self._begun.start(round(delay * 1000))
		else:
			self._soon.start(100)  # the first frame as soon as the window has a size
		if self.host == 'service':
			self._engine()  # connect now: a warm service hands over its last picture before the first request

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
		self._lastFrame = None
		log.warning(f'cloud sky on the GPU: {why}; the sky is drawn without clouds (the plain ground)')
		for timer in (self._timer, self._soon, self._begun, self._trailTimer, self._inputsTimer, self._airTimer):
			timer.stop()
		scene = self.view.scene()
		self._stopThread(wait=False)
		self._picture, self._trailFrame, self._trailPixmap, self._pixmap, self._grabbed, self._snap, self._deviceSky = None, None, None, None, None, None, None
		if scene is not None:
			if scene.skyLayer is self:
				scene.skyLayer = None  # glass pacing, star handling and drawBackground go back to the no-layer behaviour
			scene.refreshBackdrop()

	def _engine(self):
		"""The render thread or the service client, started on first ask (the engine is made in it, never here). None until it is up."""
		if self._gpuThread is None:
			if self.host == 'service':
				self._gpuThread = SkyServiceClient(self.backend, self, session=self.sessionName)
				self._gpuThread.restored.connect(self._restored)
				self._gpuThread.disconnected.connect(self._serviceLost)
				self._gpuThread.unreachable.connect(self._serviceUnreachable)
			else:
				self._gpuThread = SkyThread(self.backend, self)
			self._gpuThread.started.connect(self._engineUp)
			self._gpuThread.sky.connect(self._skyDone)
			self._gpuThread.trails.connect(self._trailsDone)
			self._gpuThread.failed.connect(self._engineFailed)
			app = QCoreApplication.instance()
			if app is not None:
				app.aboutToQuit.connect(self._stopThread)
			self._engineStarted = time.perf_counter()
			if self.host == 'service':
				log.warning(f'cloud sky on the GPU: backend {self.backend} in the sky service process ([Sky] cloud-gpu-host = service); '
				            f'this process makes no GL context and never waits on the GPU')
			else:
				log.warning(f'cloud sky on the GPU: backend {self.backend} in a render thread of its own '
				            f'([Sky] cloud-gpu-backend / LEVITY_CLOUD_GPU_BACKEND); the GUI thread never waits on it')
			self._gpuThread.begin()
		return self._gpuThread if self._gpuThread.ready else None

	def sessionName(self) -> str:
		"""This window's name for the sky service: the user and the dashboard file, so each window has a sky of its own there and a
		restart of this process finds its own sky again. Asked at each connect (the dashboard loads after the driver is made)."""
		base = getattr(self.view.scene(), 'base', None)
		path = getattr(base, 'filePath', None)
		path = getattr(path, 'path', path)  # an EasyPathFile prints as its name; the full path tells two boards of one name apart
		try:
			user = getpass.getuser()
		except Exception:  # noqa: BLE001 - no user database in a container
			user = 'user'
		return f'{user}:{path}' if path else f'{user}:pid-{os.getpid()}'

	def _sessionSlug(self) -> str:
		"""A short file-name-safe form of the session (the dashboard's file name), for dumps."""
		name = self.sessionName()
		stem = os.path.splitext(os.path.basename(name.split(':', 1)[-1]))[0]
		return re.sub(r'[^A-Za-z0-9_-]+', '-', stem).strip('-')[:40] or 'window'

	def skyOffChanged(self, off: bool):
		"""The dashboard's root `sky:` changed (`LevityScene.setSkyOff`): off drops the pictures, on asks for a fresh frame."""
		if self._broken:
			return
		if off:
			self._pending = None
			self._pendingTrails = None
			self._lastFrame = None
			self._picture, self._pixmap, self._trailPixmap, self._trailFrame, self._grabbed, self._snap, self._deviceSky = None, None, None, None, None, None, None
			self._trailRect = QRectF()
			self._trailCells = set()
			self._trailRuns = []
			self._bodies, self._newBodies, self._retired, self._shown = {}, {}, [], set()
			self._framesDone = 0
			self.planes = ()
			self._tracks.clear()  # no trails are laid, so none are remembered
			self._pathSeen.clear()
			self._trailTimer.stop()
		else:
			self._fresh = True
			self._soon.start(0)

	def _skyIsOff(self) -> bool:
		scene = self.view.scene()
		return scene is not None and getattr(scene, 'skyOff', False)

	def _restored(self, image, timings):
		"""The service's last picture, handed over on connecting to a warm engine: shown at once, before any request."""
		scene = self.view.scene()
		if self._broken or scene is None or self._framesDone or self._skyIsOff():
			return
		image = _owned(image) if image.format() != QImage.Format.Format_RGBA8888_Premultiplied else image
		self._picture = image
		self.openSky = timings.get('openSky')
		self._pixmap = QPixmap.fromImage(image)
		self._deviceSky = None
		self._lastFrame = None
		self.frameId += 1
		self._primeDeviceSky()
		log.warning(f'cloud sky: the service\'s last picture ({image.width()}x{image.height()}) is on the screen '
		            f'{(time.perf_counter() - self._engineStarted) * 1000:.0f} ms after this display asked for the sky (no compile)')
		scene.invalidate(scene.sceneRect(), scene.SceneLayer.BackgroundLayer)

	def _serviceLost(self, reason):
		"""The service went away: the last picture stays up, the client reconnects, and the requests in flight are forgotten."""
		self._pending = None
		self._pendingTrails = None
		self._lastFrame = None
		self._fresh = False

	def _serviceUnreachable(self, reason):
		"""No service could be reached or started: the render thread of this process instead, once."""
		log.warning(f'cloud sky on the GPU: {reason}; using a render thread in this process instead ([Sky] cloud-gpu-host = thread)')
		old, self._gpuThread = self._gpuThread, None
		if old is not None:
			old.stop(0)
		self.host = 'thread'
		self._pending = None
		self._pendingTrails = None
		self._fresh = True
		self._soon.start(0)

	def _engineUp(self, info):
		log.warning(f'cloud sky engine up after {(time.perf_counter() - self._engineStarted) * 1000:.0f} ms: '
		            + ', '.join(f'{k} {v:.0f}' if isinstance(v, float) else f'{k} {v}' for k, v in info.items()))
		self._lastFrame = None
		self._fresh = not info.get('warm', False)  # a warm service has its sky; the next frame blends into it
		self._soon.start(0)

	def _engineFailed(self, reason):
		self._fail(f'the {self.backend} engine failed: {reason}')

	def _stopThread(self, wait=True):
		thread = self._gpuThread
		if thread is not None and not thread.dead:
			thread.stop(2000 if wait else 0)
		elif thread is not None and wait:
			thread.stop(2000)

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

	def _offScreen(self) -> bool:
		"""The window is not on screen (occluded, minimised, on another Space): no cloud or trail frames until it is back.

		`QWindow.isExposed()`: on macOS Qt turns it off when the window is fully occluded or on another Space. Anything unclear
		(never exposed yet, no window handle, a test window that was never shown) keeps drawing, as in `quickboard._watchExposure`."""
		try:
			win = self.view.window()
			handle = win.windowHandle()
			if handle is None:
				return False
			if handle.isExposed():
				self._everExposed = True
				return False
			if not win.isVisible():
				return False  # hidden on purpose (the Qt Quick board keeps this window hidden): not off screen
		except (RuntimeError, AttributeError):
			return False
		return bool(self._everExposed)

	def _cloudFrameStill(self, data, pixels, key) -> bool:
		"""True when a new cloud frame would draw the picture already on screen: no input changed and the sky clock moved
		less than `clouds-step` seconds since the last frame asked for. The clock is already scaled by `clouds-drift`, so the
		same step is a fixed, tiny change of the sky whatever the drift: at the default 0.01 it is 20 s of real time, where
		the clouds move about 2.6 px at the cloud resolution (the picture differs by 1.7/255 mean against 1.3/255 between two
		frames one tick apart, both mostly the shader's grain; see docs/reviews/optimization-survey-2.md)."""
		last = self._lastFrame
		if last is None or self._wasOff:
			return False
		step = float(self.o.get('clouds-step', 0.2))
		if step <= 0.0 or self.o.get('clouds-drift', 0.0) <= 0.0:
			return False
		prev, prev_pixels, prev_key, prev_clock = last
		if prev_pixels != pixels or prev_key != key:
			return False
		if abs(data[3][3] - prev_clock) >= step:
			return False
		# exact: window, wisp, view+flags, packed types, wind angle and speed, storm, clear window
		if (data[0] != prev[0] or data[3][0] != prev[3][0] or data[1][2] != prev[1][2] or data[1][3] != prev[1][3]
				or data[2][3] != prev[2][3]):
			return False
		# small tolerances: sun (0.25 deg) and the three covers (0.005); measured differences above
		if abs(data[1][0] - prev[1][0]) >= SUN_EPS or abs(data[1][1] - prev[1][1]) >= SUN_EPS:
			return False
		for i in (0, 1, 2):
			if abs(data[2][i] - prev[2][i]) >= COVER_EPS:
				return False
		for i in (1, 2):
			if abs(data[3][i] - prev[3][i]) >= CLEAR_EPS:
				return False
		return True

	def renderFrame(self):
		"""Ask the render thread for a cloud frame, now, outside any paint. Returns at once: the picture comes back as `_skyDone`."""
		scene = self.view.scene()
		if self._broken or not self._ready or scene is None or self.width() < 2 or self.height() < 2 or self._skyIsOff():
			return  # (`sky: false` in the dashboard: no frame is asked for, the plain ground shows)
		if self._offScreen():
			self._wasOff = True
			if not self._soon.isActive():
				self._soon.start(500)  # look again shortly: the window comes back without a signal this object hears
			return
		if self._wasOff:
			self._wasOff = False
			self._fresh = True  # the kept sky is from before the window went away: replace it whole, do not fade into it
		engine = self._engine()
		if engine is None or engine.skyBusy:
			return  # not up yet (`_engineUp` asks again), or the last frame is still being drawn: dropped, the next tick asks again
		started = time.perf_counter()
		pixels = self.cloudPixels()
		self.clock = (time.time() - _CLOUD_EPOCH) * max(0.0, self.o['clouds-drift'])
		with _step('ground image'):
			key, ground = self._groundImage(pixels)
		data = self._skyData(*pixels, 2)
		if not self._fresh and self._cloudFrameStill(data, pixels, key):
			return  # nothing visible changed: the next tick asks again
		alpha = 1.0 if self._fresh else max(0.05, min(1.0, self.o['clouds-accumulate']))
		self._fresh = False  # a resize while this frame is drawn sets it again, and `_skyDone` then asks for another
		self._pending = (ground, started, pixels)
		if engine.requestSky(pixels, data, ground, key, alpha):
			self._lastFrame = (data, pixels, key, data[3][3])

	def _skyDone(self, image, timings):
		"""A finished cloud frame from the thread (queued onto the GUI thread)."""
		scene = self.view.scene()
		pending, self._pending = self._pending, None
		if self._broken or scene is None or pending is None or self._skyIsOff():
			return
		ground, started, pixels = pending
		first = self._framesDone == 0
		if not first:
			# Off the GUI thread: a long frame is not a freeze by itself. What holds the display up is the longest single piece of GPU work
			# the engine submitted (`max_chunk_ms`, a GPU wait the board and the compositor cannot interleave with), so that is the news.
			piece = timings.get('max_chunk_ms')
			extra = f', longest GPU piece {piece:.0f} ms of {timings.get("submits", 0):.0f}' if piece else ''
			cloudgpu.slowMs('sky frame', timings.get('render', 0.0), 1000.0, 'the sky engine (not the GUI thread)', extra)
			cloudgpu.slowMs('sky readback', timings.get('readback', 0.0), 1000.0, 'the sky engine (not the GUI thread)')
			if piece:
				cloudgpu.slowMs('longest GPU piece of a sky frame', piece, LONG_PIECE_MS, 'the GPU: the display waits behind it', f' ([Sky] engine-piece-ms {PIECE_ADVICE} sizes pieces by time)')
		image = _owned(image) if image.format() != QImage.Format.Format_RGBA8888_Premultiplied else image
		if first:
			log.warning(f'cloud sky first frame: {pixels[0]}x{pixels[1]} (window {self.width()}x{self.height()}, dpr {self.devicePixelRatioF():g}, '
			            f'clouds-scale {self.o["clouds-scale"]:g}, cloud-gpu-max {self.o.get("cloud-gpu-max", 1280):g}), backend {self.backend}, '
			            f'thread side: record {timings.get("record", 0):.0f} ms, render {timings.get("render", 0):.0f} ms, readback {timings.get("readback", 0):.0f} ms, '
			            f'request to picture {(time.perf_counter() - started) * 1000:.0f} ms'
			            + (', ground composited on the CPU' if self._cpuGround else ''))
		if self._checked < 3 and not self._check(ground, image):
			return
		self._framesDone += 1
		self._picture = image
		self.openSky = timings.get('openSky')
		with _step('picture to pixmap'):
			self._pixmap = QPixmap.fromImage(image)
		self._deviceSky = None
		self.frameId += 1
		with _step('sky to device size'):
			self._primeDeviceSky()
		self.frameSeconds = (self.frameSeconds + [(timings.get('render', 0.0) + timings.get('readback', 0.0)) / 1000.0])[-120:]
		with _step('offer to glass'):
			self._offerToGlass()
		with _step('invalidate'):
			scene.invalidate(scene.sceneRect(), scene.SceneLayer.BackgroundLayer)
		if self._fresh:
			self._soon.start(0)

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
			if self.backend == 'gl' and not self._cpuGround and not self._cpuTried:
				self._cpuTried = True
				log.warning('cloud sky: the picture is mostly black over a bright ground; the shader does not read the ground texture here. '
				            'Compositing the ground on the CPU from now on')
				self._gpuThread.setGroundOnCpu(True)
				self._cpuGround = True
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
			if not straight.save(str(folder / f'cloud-{self.backend}-{os.getpid()}-{self._serial}-{self._sessionSlug()}-{name}.png'), 'PNG'):
				log.warning(f'cloud sky: could not save {name} in {folder}')
		except Exception as error:  # noqa: BLE001
			log.warning(f'cloud sky: could not save {name}: {error!r}')

	# -- the contrails ------------------------------------------------------------------------------------------

	def _trailTick(self):
		"""A trail picture, unless it is expensive here: one that costs more than a quarter of the gap between ticks is
		skipped, as in `CloudSky._trailTick`."""
		if not self._ready or self._broken or self._picture is None or self._skyIsOff():
			return  # no engine yet: nothing to draw trails with, and nothing under them
		if self._offScreen():
			self._wasOff = True
			if not self._soon.isActive():
				self._soon.start(500)
			return
		self._slideBodies()
		recent = self.frameSeconds[-5:]
		now = time.monotonic()
		if recent and now - self._trailAt < 4.0 * sorted(recent)[len(recent) // 2]:
			return
		budget = max(0.005, self.o.get('contrail-budget', 0.04))
		if now - self._trailAt < self._trailPaintCost / budget:
			return  # the last trail frame's repaint cost more than `contrail-budget` of the time since: not yet
		# The GPU's side of the same bargain: a trail frame that took 100 ms of the card is asked for no more often than every
		# 100 ms / `contrail-gpu`, however fast the timer ticks (before this only the repaint was paced, never the render).
		gpu = max(0.01, self.o.get('contrail-gpu', 0.06))
		if now - self._trailAt < min(self.MAX_TRAIL_GAP, self._trailGpu / gpu):
			return
		# What building the trails costs the GUI thread is paced like the repaint: a frame whose build took more than `contrail-budget` of the gap
		# since is not asked for again before that gap (at most `MAX_TRAIL_GAP`), so a busy sky cannot take the thread over.
		if now - self._trailAt < min(self.MAX_TRAIL_GAP, self._buildCost / budget):
			return
		self._trailAt = now
		if self.o.get('contrails'):
			started = time.perf_counter()
			try:
				self._makeTrails()
			finally:
				spent = time.perf_counter() - started
				self._buildCost = spent if self._buildCost == 0.0 else 0.7 * self._buildCost + 0.3 * spent

	def _bodyOf(self, group):
		"""(body, index of the first head segment) for a group: the body shown or about to be (`_newBodies` first, since the head being asked
		for is cut against it), or (None, 0) when there is none or the trail no longer has the segment it ended at."""
		body = self._newBodies.get(group.key) or self._bodies.get(group.key)
		if body is None:
			return None, 0
		index = group.indexOf(body.cut)
		return (body, index) if index is not None and index > 0 else (None, 0)

	@staticmethod
	def _onScreen(segments, window: QRectF) -> bool:
		for segment in segments:
			lineWidth, a, b = segment[4], segment[5], segment[6]
			if QRectF(min(a[0], b[0]), min(a[1], b[1]), abs(a[0] - b[0]), abs(a[1] - b[1])).adjusted(-lineWidth, -lineWidth, lineWidth, lineWidth).intersects(window):
				return True
		return False

	def _makeTrails(self):
		scene = self.view.scene()
		w, h = self.width(), self.height()
		if self._broken or scene is None or w < 1 or h < 1:
			return
		window = QRectF(0, 0, w, h)
		# A trail with no stroke inside the window has nothing to draw (and nothing to wait for: a body asked for with no box would be asked for for ever).
		groups = [g for g in self._trailGroups(w, h) if self._onScreen(g.segments, window)]
		live = {g.key for g in groups}
		for key in [k for k in self._bodies if k not in live]:
			self._dropBody(self._bodies.pop(key))
		for key in [k for k in self._newBodies if k not in live]:
			del self._newBodies[key]
		self._shown &= live
		self._noBody = {k: t for k, t in self._noBody.items() if k in live}
		if not groups:
			# No trails: no GPU, no pixmap, and only the place the last ones were is repainted (once).
			if self._trailPixmap is not None or not self._trailRect.isEmpty():
				self._trailPixmap = None
				self._trailsEnded()
			return
		engine = self._engine()
		if engine is None or engine.trailsBusy:
			return  # not up yet, or the last trail picture is still being drawn: the next tick asks again
		scale = max(0.1, min(1.0, self.o.get('contrail-scale', 1.0))) * self.devicePixelRatioF()
		now = time.monotonic()
		heads, due, dueAt = [], None, 0
		for group in groups:
			body, index = self._bodyOf(group)
			if body is None:
				self._newBodies.pop(group.key, None)
				if (old := self._bodies.pop(group.key, None)) is not None:
					self._retired.append(old)  # the trail is drawn whole again by the next head picture; until it lands the old body stays up (no gap)
			heads.extend(group.segments[index:])
			# A body is made for a trail that is already on screen (a new one is drawn whole by a head picture first, so it shows at once) and long enough
			# to have one, and again when it has been kept `BODY_REFRESH` seconds.
			cutAt = group.indexOf(group.cut) if group.cut is not None else None
			if due is None and cutAt and group.key not in self._newBodies and self._noBody.get(group.key, 0.0) <= now and self._onScreen(group.segments[:cutAt], window):
				if (body is None and group.key in self._shown) or (body is not None and now - body.t0 > BODY_REFRESH):
					due, dueAt = group, cutAt
		# One request at a time: a body that is due goes first, the head picture follows on the next tick.
		if due is not None:
			segments = due.segments[:dueAt]
			kind, key, cut, drift = 'body', due.key, due.births[dueAt], due.drift
			shown = None
		else:
			segments, kind, key, cut, drift = heads, 'head', None, 0.0, (0.0, 0.0)
			shown = {g.key for g in groups}
		area, cells = QRectF(), set()
		for segment in segments:
			lineWidth, a, b = segment[4], segment[5], segment[6]
			area = area.united(QRectF(min(a[0], b[0]), min(a[1], b[1]), abs(a[0] - b[0]), abs(a[1] - b[1])).adjusted(-lineWidth, -lineWidth, lineWidth, lineWidth))
			self._cells(a, b, lineWidth, cells)
		box = area.intersected(window).adjusted(-2, -2, 2, 2).intersected(window)
		if box.isEmpty():
			return
		self._pendingTrails = (box, area, len(segments), scale, time.perf_counter(), cells, kind, key, cut, drift, now, shown)
		engine.requestTrails((w, h), scale, segments, (box.x(), box.y(), box.width(), box.height()))

	def _dropBody(self, body):
		"""A body leaves the screen: repaint where it was."""
		off = body.offset
		self._invalidateRuns(body.runs, off, body.area.translated(*off))

	def _invalidateRuns(self, runs, offset, fallback):
		for rect in runs:
			self._invalidateViewRect(rect.translated(*offset))
		if not runs:
			self._invalidateViewRect(fallback)

	def _slideBodies(self, now=None):
		"""Carry each cached body by the whole pixels the air has moved it since it was drawn, repainting the strip it left and the one it enters
		(the cells it covers, moved; a slide of one pixel dirties no more than the cells under the trail)."""
		now = time.monotonic() if now is None else now
		for body in list(self._bodies.values()) + self._retired:
			offset = body.slid(now)
			if offset != body.offset:
				self._invalidateRuns(body.runs, body.offset, body.area.translated(*body.offset))
				body.offset = offset
				self._invalidateRuns(body.runs, offset, body.area.translated(*offset))

	def _trailsDone(self, image, timings):
		pending, self._pendingTrails = self._pendingTrails, None
		scene = self.view.scene()
		if self._broken or scene is None or pending is None:
			return
		box, area, count, scale, started, cells, kind, key, cut, drift, asked, shown = pending
		spent = (timings.get('render', 0.0) + timings.get('readback', 0.0)) / 1000.0
		stats = self.trailStats
		stats['bodies' if kind == 'body' else 'heads'] += 1
		stats['bodyMs' if kind == 'body' else 'headMs'] += spent * 1000.0
		ox, oy = timings.get('origin', (box.x(), box.y()))  # the RHI cuts its box out on a pixel boundary
		placed = QRectF(ox, oy, image.width() / scale, image.height() / scale)  # what the picture's pixels really span
		if kind == 'body':
			# Held until the head picture cut against it arrives: showing it now would draw the old head's segments over it twice.
			body = _Body(image, placed, scale, cells, self._runs(cells), area, asked, drift, cut)
			if body.bytes > self._bodyLimit():
				self._noBody[key] = time.monotonic() + BODY_COOLDOWN  # not even alone: the head picture draws this trail whole
			else:
				self._newBodies[key] = body
			self._trailAt = 0.0
			if self._firstTrails:
				self._dump('trail-body-1', image)
			return
		self._trailGpu = spent if self._trailGpu == 0.0 else 0.5 * self._trailGpu + 0.5 * spent
		before, self._trailRect = self._trailRect, area
		beforeCells, self._trailCells = self._trailCells, cells
		self._trailRuns = self._runs(cells)
		self._trailBox = placed
		with _step('trails to pixmap'):
			self._trailPixmap = QPixmap.fromImage(image)  # the only copy kept: the QImage went with this call (it was a second 20 MB for a window-sized head)
		if self._firstTrails:
			self._firstTrails = False
			self._dump('trails-1', image)
			log.warning(f'cloud sky first trails: {image.width()}x{image.height()} picture for {count} segments over {box.width():.0f}x{box.height():.0f} px, '
			            f'thread side render {timings.get("render", 0):.0f} ms, readback {timings.get("readback", 0):.0f} ms, request to picture {(time.perf_counter() - started) * 1000:.0f} ms')
		with _step('trails invalidate'):
			self._trailPaintDue = True
			for key, body in self._newBodies.items():
				if (old := self._bodies.get(key)) is not None:
					self._dropBody(old)
				self._bodies[key] = body
				body.offset = body.slid(time.monotonic())
				self._invalidateRuns(body.runs, body.offset, body.area.translated(*body.offset))
			self._newBodies = {}
			for old in self._retired:  # the picture that has just landed draws these trails whole
				self._dropBody(old)
			self._retired = []
			self._trimBodies()
			self._shown = set(shown)
			self._invalidateCells(beforeCells | cells, before.united(area))

	def _bodyLimit(self) -> int:
		return int(max(0.0, self.o.get('contrail-body-mb', BODY_MB)) * 1048576)

	def bodyBytes(self) -> int:
		"""Bytes of the trail bodies held: shown, waiting for their head picture, and retired but still on screen."""
		return sum(b.bytes for b in list(self._bodies.values()) + list(self._newBodies.values()) + self._retired)

	def _trimBodies(self) -> None:
		"""Keep the bodies under `contrail-body-mb`: the one drawn least recently goes first. It stays on screen, retired, until the next head
		picture, which no longer cuts against it and so draws the whole trail; and it is not made again for `BODY_COOLDOWN` seconds."""
		limit = self._bodyLimit()
		now = time.monotonic()
		kept = lambda: sum(b.bytes for b in list(self._bodies.values()) + list(self._newBodies.values()))  # (retired ones go with the next head picture)
		while self._bodies and kept() > limit:
			key = min(self._bodies, key=lambda k: self._bodies[k].used)
			self._retired.append(self._bodies.pop(key))
			self._noBody[key] = now + BODY_COOLDOWN

	def _trailsEnded(self):
		before, self._trailRect = self._trailRect, QRectF()
		beforeCells, self._trailCells = self._trailCells, set()
		self._trailRuns = []
		self._trailPixmap = None
		for body in list(self._bodies.values()) + self._retired:
			self._dropBody(body)
		self._bodies, self._newBodies, self._retired, self._shown = {}, {}, [], set()
		self._invalidateCells(beforeCells, before)

	def trailReport(self, reset: bool = True) -> dict:
		"""What the trails cost the engine since the last report: renders by kind, engine milliseconds, per second (`LEVITY_CLOUD_GPU_LOG`, the paint bench)."""
		stats = self.trailStats
		seconds = max(1e-3, time.monotonic() - stats['since'])
		report = {'seconds': seconds, 'bodies': stats['bodies'], 'heads': stats['heads'], 'bodyMs': stats['bodyMs'], 'headMs': stats['headMs'],
		          'msPerSecond': (stats['bodyMs'] + stats['headMs']) / seconds}
		if reset:
			self.trailStats = {'bodies': 0, 'heads': 0, 'bodyMs': 0.0, 'headMs': 0.0, 'since': time.monotonic()}
		return report

	def _observePaint(self, seconds: float):
		"""The view reports each paint's duration: the first one after a trail frame is what that frame cost."""
		if self._trailPaintDue:
			self._trailPaintDue = False
			self._trailPaintCost = seconds if self._trailPaintCost == 0.0 else 0.5 * self._trailPaintCost + 0.5 * seconds

	#: The longest a trail frame is held back by `contrail-gpu` pacing, seconds: trails never freeze, however slow the card.
	MAX_TRAIL_GAP = 2.5

	#: Side (viewport logical pixels) of the squares the contrails' repaint is made of.
	CELL = 96

	def _cells(self, a, b, lineWidth, cells: set) -> None:
		"""Add the grid squares (`CELL` px) that the stroke from `a` to `b`, `lineWidth` wide, touches. A long diagonal's bounding
		box is most of the window; the squares along it are a fifth of that."""
		cell, pad = self.CELL, lineWidth  # as wide as the bounding box was grown by
		length = max(abs(b[0] - a[0]), abs(b[1] - a[1]))
		# Samples no further apart than the stroke is wide: with a square of `pad` around each, no point of the stroke is ever in a cell that is not
		# listed (at half a cell apart, a stroke clipping a corner of a cell between two samples was left out, and that bit of trail was not painted:
		# a gap that came and went as the trail slid across the grid).
		steps = max(1, int(length / max(2.0, min(lineWidth, cell * 0.5))) + 1)
		for i in range(steps + 1):
			t = i / steps
			x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
			for cx in range(int((x - pad) // cell), int((x + pad) // cell) + 1):
				for cy in range(int((y - pad) // cell), int((y + pad) // cell) + 1):
					cells.add((cx, cy))

	def _runs(self, cells: set) -> list:
		"""`cells` as rectangles in viewport logical pixels, the squares of a row that touch joined into one."""
		cell = self.CELL
		window = QRectF(0, 0, self.width(), self.height())
		rows = {}
		for cx, cy in cells:
			rows.setdefault(cy, []).append(cx)
		runs = []
		for cy, xs in rows.items():
			xs.sort()
			start = prev = xs[0]
			for cx in xs[1:] + [None]:
				if cx is not None and cx == prev + 1:
					prev = cx
					continue
				rect = QRectF(start * cell, cy * cell, (prev - start + 1) * cell, cell).intersected(window)
				if not rect.isEmpty():
					runs.append(rect)
				start = prev = cx
		return runs

	def _invalidateCells(self, cells: set, fallback: QRectF) -> None:
		"""Repaint the background over `cells` only instead of `fallback`, their bounding box: every repaint redraws the items
		above the background in the area, so the area is the cost."""
		if not cells:
			self._invalidateViewRect(fallback)
			return
		for rect in self._runs(cells):
			self._invalidateViewRect(rect)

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

	def _rasterViewport(self) -> bool:
		"""True when the view paints on the CPU (a plain widget viewport): a scale there is the CPU's work on every paint."""
		return not isinstance(self.view.viewport(), QOpenGLWidget)

	def _primeDeviceSky(self):
		"""Raster viewport only: scale the new picture to the window's device size once, now, so a repaint is a blit."""
		scene = self.view.scene()
		if self._pixmap is None or scene is None or not self._rasterViewport():
			return
		ratio = self.devicePixelRatioF()
		self._scaledSky(round(self.width() * ratio), round(self.height() * ratio))

	def _scaledSky(self, w: int, h: int):
		"""The cloud picture as a pixmap of `w` x `h` device pixels, kept until a new picture or another size is asked for."""
		w, h = max(1, w), max(1, h)
		kept = self._deviceSky
		if kept is not None and kept[0] == self.frameId and abs(kept[1].width() - w) <= 1 and abs(kept[1].height() - h) <= 1:
			return kept[1]
		pixmap = self._pixmap
		if pixmap.width() == w and pixmap.height() == h:
			scaled = pixmap
		else:
			scaled = QPixmap.fromImage(self._picture.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
		self._deviceSky = (self.frameId, scaled)
		return scaled

	def paintSky(self, painter, rect) -> bool:
		"""The ground and clouds over `rect` (scene coordinates). False when there is no picture yet: the scene draws the plain ground.

		On the GL viewport the picture is drawn at its own (cloud) size, scaled by the painter with bilinear filtering: that is the
		GPU's work on a texture a fifth the size, where a CPU upscale to the device made a 20 MB pixmap per frame (12 to 18 ms a frame,
		~0.1 ms for this). On a raster viewport the painter's scale is the CPU's, and it ran on every repaint of every exposed rect
		(the whole window, 16 ms at 2880x1660, each time a contrail frame or a scroll step repainted it): there the picture is scaled
		once per frame to the device size (`_scaledSky`, made in `_skyDone`) and a repaint is a plain copy of the exposed rect."""
		scene = self.view.scene()
		pixmap = self._pixmap
		if pixmap is None or scene is None or self._skyIsOff():
			return False
		sr = scene.sceneRect()
		target = rect.intersected(sr)
		if sr.isEmpty() or target.isEmpty():
			return False
		if not sr.contains(rect):
			painter.fillRect(rect, scene.backdrop())
		if self._rasterViewport() and self._picture is not None:
			sx = painter.worldTransform().m11() * (painter.device().devicePixelRatioF() if painter.device() else 1.0)
			sy = painter.worldTransform().m22() * (painter.device().devicePixelRatioF() if painter.device() else 1.0)
			pixmap = self._scaledSky(round(sr.width() * sx), round(sr.height() * sy))
			painter.save()
			painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)  # the picture is opaque: a copy, not a blend
		else:
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		kx, ky = pixmap.width() / sr.width(), pixmap.height() / sr.height()
		painter.drawPixmap(target, pixmap, QRectF((target.x() - sr.x()) * kx, (target.y() - sr.y()) * ky, target.width() * kx, target.height() * ky))
		painter.restore()
		return True

	def _trailScene(self, scene) -> QRectF:
		"""Where the head's trail picture goes, in scene coordinates."""
		return self._sceneRect(scene, self._trailBox)

	def _sceneRect(self, scene, b: QRectF) -> QRectF:
		sr = scene.sceneRect()
		kx, ky = sr.width() / max(1.0, self.width()), sr.height() / max(1.0, self.height())
		return QRectF(sr.x() + b.x() * kx, sr.y() + b.y() * ky, b.width() * kx, b.height() * ky)

	def paintTrails(self, painter, rect) -> None:
		"""The contrail pictures over `rect`: each cached body where the air has carried it, then the head picture, only where the trails
		are (the runs of cells): a picture's box is mostly empty, and blending an empty area costs as much as a full one."""
		scene = self.view.scene()
		if scene is None or not self.o.get('contrails') or self._skyIsOff():
			return
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		now = time.monotonic()
		for body in list(self._bodies.values()) + self._retired:
			body.used = now
			for pixmap, place in body.layers():
				self._paintLayer(painter, rect, scene, pixmap, place, ())
		self._paintLayer(painter, rect, scene, self._trailPixmap, self._trailBox, self._trailRuns)
		painter.restore()

	def _paintLayer(self, painter, rect, scene, pixmap, box: QRectF, runs) -> None:
		if pixmap is None:
			return
		whole = self._sceneRect(scene, box)
		if whole.isEmpty():
			return
		sr = scene.sceneRect()
		kx, ky = sr.width() / max(1.0, self.width()), sr.height() / max(1.0, self.height())
		places = [QRectF(sr.x() + r.x() * kx, sr.y() + r.y() * ky, r.width() * kx, r.height() * ky) for r in runs] if runs else [whole]
		sx, sy = pixmap.width() / whole.width(), pixmap.height() / whole.height()
		for place in places:
			target = rect.intersected(place).intersected(whole)
			if target.isEmpty():
				continue
			painter.drawPixmap(target, pixmap, QRectF((target.x() - whole.x()) * sx, (target.y() - whole.y()) * sy, target.width() * sx, target.height() * sy))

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
		if self.o.get('contrails'):
			layers = [layer for body in self._bodies.values() for layer in body.layers()]
			if self._trailPixmap is not None:
				layers.append((self._trailPixmap, self._trailBox))
			for picture, b in layers:
				p.drawPixmap(QRectF(b.x() * pw / max(1, self.width()), b.y() * ph / max(1, self.height()), b.width() * pw / max(1, self.width()), b.height() * ph / max(1, self.height())), picture, QRectF(picture.rect()))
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
