"""The cloud frame drawn in a render thread of its own: the GUI thread never waits on the GPU.

`CloudSkyDriver` (the widget-free sky) hands a *request* to a `SkyThread` (plain values: the shader's four vec4, the ground
`QImage`, the contrail segments) and gets the finished picture back as a queued signal. Nothing here blocks the GUI thread: not
a shader compile, not a GPU frame, not a read-back. One request of each kind is in flight at a time; a request made while one
is still running is dropped (`requestSky` returns False) and the driver asks again at its next tick.

Two engines can sit in the thread (`[Sky] cloud-gpu-backend = rhi | gl`, `LEVITY_CLOUD_GPU_BACKEND`; default `rhi`):

* `rhi` (`RhiWorker`): the proven Canvas Painter path, the brush `clouds.frag.qsb` that `CloudSky` runs in a QRhiWidget, here on a
  `QRhi` of the thread's own and `QCanvasPainterFactory`'s painter, drawn into `QCanvasOffscreenCanvas`es (scratch and accum, the
  `_fresh` rule of `CloudSky._prePaint`) and read back from the accum canvas's texture. The drawing is `skydraw.py`, shared with
  `CloudSky`. Metal on macOS, OpenGL ES 2 (the RHI's GL backend, a desktop 3.3/4.1 core context) elsewhere. A frame is one
  `QRhi` offscreen frame; PySide6 does not expose its command buffer (`beginOffscreenFrame` takes the buffer by value and never
  hands one back), so `_beginOffscreenFrame` calls the C++ method through ctypes. If that is not possible the backend says so and
  the driver falls back to the plain ground sky.
* `gl` (`GlWorker`): `cloudgpu.py`'s own OpenGL 4.1 context and plain GLSL, now made and used in this thread (the surface is made on
  the GUI thread and passed in).

The first frame is where a driver compiles the shader; it now takes as long as it takes in the thread, with the board running.
"""
from __future__ import annotations

import ctypes
import glob
import os
import sys
import threading
import time

from PySide6.QtCore import QObject, QRectF, QSize, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QImage, QOffscreenSurface, QSurfaceFormat

from LevityDash.lib.ui.frontends.PySide import cloudgpu, qtLogger
from . import skydraw

log = qtLogger.getChild('Clouds')

__all__ = ['SkyThread', 'backendChoice', 'makeSurface']

SHADER = os.path.join(os.path.dirname(__file__), 'shaders', 'clouds.frag.qsb')
#: The same shader built with `-D NOISE_TILE`: value noise from the baked tile (`[Sky] cloud-noise-tile`). Compiled the first time a frame asks.
TILE_SHADER = os.path.join(os.path.dirname(__file__), 'shaders', 'clouds-tile.frag.qsb')
BACKENDS = ('rhi', 'gl')

#: `QRhi::beginOffscreenFrame(QRhiCommandBuffer **cb, QFlags<BeginFrameFlag>)`, Itanium ABI (Linux, macOS).
_BEGIN_OFFSCREEN = '_ZN4QRhi19beginOffscreenFrameEPP17QRhiCommandBuffer6QFlagsINS_14BeginFrameFlagEE'
_END_OFFSCREEN = '_ZN4QRhi17endOffscreenFrameE6QFlagsINS_12EndFrameFlagEE'
_END_PAINT = '_ZN21QCanvasRhiPaintDriver8endPaintE6QFlagsINS_12EndPaintFlagEE'


def backendChoice(value) -> str:
	"""`rhi` or `gl` from a setting (anything else warns once and is `rhi`)."""
	text = str(value or 'rhi').strip().lower()
	if text not in BACKENDS:
		log.warning(f'[Sky] cloud-gpu-backend = {value!r} is not one of {", ".join(BACKENDS)}; using rhi')
		return 'rhi'
	return text


def makeSurface(core=None) -> QOffscreenSurface:
	"""An offscreen surface for a GL context made in a render thread. Qt wants it made on the GUI thread."""
	fmt = QSurfaceFormat()
	if core is None:
		core = (4, 1) if sys.platform == 'darwin' else (3, 3)
	fmt.setVersion(*core)
	fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
	surface = QOffscreenSurface()
	surface.setFormat(fmt)
	surface.create()
	return surface


def _libraries():
	"""PySide's own QtGui and QtCanvasPainter libraries (the process-wide lookup first)."""
	import PySide6
	root = os.path.join(os.path.dirname(PySide6.__file__), 'Qt', 'lib')
	found = [None]
	for name in ('Gui', 'CanvasPainter'):
		found += (glob.glob(os.path.join(root, f'libQt6{name}.so*')) + glob.glob(os.path.join(root, f'Qt{name}.framework', 'Versions', '*', f'Qt{name}'))
		          + glob.glob(os.path.join(root, f'Qt{name}.framework', f'Qt{name}')))
	return found


_symbols: dict = {}


def _function(mangled: str, restype, argtypes):
	"""A C++ function of Qt as a ctypes function (cached), or None when it is not reachable. ctypes lets go of the GIL for the whole call."""
	if mangled in _symbols:
		return _symbols[mangled]
	function = None
	for handle in _libraries():
		try:
			function = ctypes.CDLL(handle)[mangled]
			function.restype = restype
			function.argtypes = argtypes
			break
		except (OSError, AttributeError):
			function = None
	_symbols[mangled] = function
	return function


def _beginFunction():
	function = _function(_BEGIN_OFFSCREEN, ctypes.c_int, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_int])
	if function is None:
		raise RuntimeError('QRhi.beginOffscreenFrame is not reachable from Python on this platform')
	return function


def _cpp(obj) -> int:
	import shiboken6
	return shiboken6.getCppPointer(obj)[0]


def _endOffscreenFrame(rhi) -> None:
	"""`QRhi.endOffscreenFrame()` through ctypes: the frame's GPU work (a first frame's shader compile too) runs here, and PySide's own
	wrapper keeps the GIL through all of it. Falls back to the wrapper."""
	function = _function(_END_OFFSCREEN, ctypes.c_int, [ctypes.c_void_p, ctypes.c_int])
	if function is None:
		rhi.endOffscreenFrame()
	elif function(_cpp(rhi), 0) != 0:
		raise RuntimeError('QRhi.endOffscreenFrame failed')


def _endPaint(driver) -> None:
	"""`QCanvasRhiPaintDriver.endPaint()` through ctypes, for the same reason: it records the canvas's draws and makes the pipelines
	(the shader is compiled here the first time)."""
	function = _function(_END_PAINT, None, [ctypes.c_void_p, ctypes.c_int])
	if function is None:
		driver.endPaint()
	else:
		function(_cpp(driver), 0)


def _beginOffscreenFrame(rhi):
	"""Begin an offscreen frame on `rhi` and return its `QRhiCommandBuffer`. PySide6's `QRhi.beginOffscreenFrame(cb)` takes the
	command buffer by value, so it can never give the one the frame made back; this calls the C++ method with a pointer of our own."""
	import shiboken6
	from PySide6.QtGui import QRhiCommandBuffer
	out = ctypes.c_void_p()
	result = _beginFunction()(_cpp(rhi), ctypes.byref(out), 0)
	if result != 0 or not out.value:
		raise RuntimeError(f'QRhi.beginOffscreenFrame answered {result}')
	return shiboken6.wrapInstance(out.value, QRhiCommandBuffer)


class _Trace:
	"""`LEVITY_CLOUD_GIL_TRACE=1`: which calls in the render thread keep the GUI thread's Python from running. A PySide call that does
	not let go of the GIL freezes every Python callback (the whole board) for as long as it takes, however many threads there are; a plain
	Python thread that wakes every 2 ms notices (`gap`), and each step of a frame reports its own time and the longest silence in it."""

	enabled = os.environ.get('LEVITY_CLOUD_GIL_TRACE', '').lower() in ('1', 'true', 'yes', 'on')
	_stamps: list = []
	_started = False
	report: dict = {}

	@classmethod
	def _run(cls):
		while True:
			cls._stamps.append(time.perf_counter())
			time.sleep(0.002)
			if len(cls._stamps) > 100000:
				del cls._stamps[:50000]

	@classmethod
	def step(cls, name):
		return _Step(cls, name)

	@classmethod
	def gap(cls, since: float) -> float:
		import bisect
		xs = cls._stamps[bisect.bisect_left(cls._stamps, since - 0.01):]
		return max([b - a for a, b in zip(xs, xs[1:])] + [0.0]) * 1000


class _Step:
	def __init__(self, trace, name):
		self.trace, self.name = trace, name

	def __enter__(self):
		if self.trace.enabled:
			if not self.trace._started:
				self.trace._started = True
				threading.Thread(target=self.trace._run, daemon=True).start()
				time.sleep(0.02)
			self.t0 = time.perf_counter()
		return self

	def __exit__(self, *exc):
		if self.trace.enabled:
			ms = (time.perf_counter() - self.t0) * 1000
			gap = self.trace.gap(self.t0)
			entry = self.trace.report.setdefault(self.name, {'calls': 0, 'max-ms': 0.0, 'max-gap-ms': 0.0})
			entry['calls'] += 1
			entry['max-ms'] = max(entry['max-ms'], ms)
			entry['max-gap-ms'] = max(entry['max-gap-ms'], gap)
			if gap > 50.0 and ms > 50.0:
				log.warning(f'cloud sky render thread: {self.name} took {ms:.0f} ms and held the GIL for {gap:.0f} ms of it (the GUI thread\'s Python cannot run meanwhile)')
		return False


def _statsLine(image) -> str:
	try:
		return cloudgpu.describe(cloudgpu.pictureStats(image))
	except Exception as error:  # noqa: BLE001
		return f'unmeasured ({error!r})'


# -- the workers: they live in the render thread ----------------------------------------------------------------------------


class _Worker(QObject):
	"""Signals back to the GUI side; a request that raises is a `failed`, never an exception in the thread."""
	started = Signal(object)  # info dict
	sky = Signal(object, object)  # QImage, timings
	trails = Signal(object, object)
	failed = Signal(str)

	def __init__(self, surface):
		super().__init__()
		self.surface = surface

	def _failure(self, what: str, error: BaseException):
		log.warning(f'cloud sky render thread: {what}: {error!r}')
		self.failed.emit(f'{what}: {error}')

	@Slot()
	def stop(self):
		try:
			self.cleanup()
		except Exception:  # noqa: BLE001 - at exit
			pass
		QThread.currentThread().quit()

	def cleanup(self):
		pass


class _Session:
	"""What the RHI engine keeps for one window's sky: its two canvases (the accumulated sky and the scratch frame blended into it), the
	ground image, the trail canvas. The compiled shader, the painter and the QRhi are shared by every session; nothing here is, so two
	windows with different grounds or sizes never blend into each other (a shared accum canvas did exactly that)."""

	def __init__(self):
		self.size = None
		self.scratch = self.accum = None
		self.scratchImage = self.accumImage = None
		self.groundKey = None
		self.groundImage = None
		self.trailCanvas = None
		self.trailSize = None
		self.trailMade = 0  # trail canvases made so far (a test reads it: it must not grow with every frame)
		self.frames = 0
		self.light = self.lightImage = None  # the baked light cache over the noise tile (a canvas and its image) and when it was baked
		self.noise = self.noiseImage = None  # the noise tile alone (baked once; a light bake reads it)
		self.lightKey = None
		self.lightData = None
		self.lightWall = 0.0
		self.lightClock = 0.0
		self.lightMs = 0.0
		self.baked = False  # the last _bakeLight call baked
		self.bakes = 0

	def release(self, painter) -> None:
		for canvas in (self.scratch, self.accum, self.trailCanvas, self.light, self.noise):
			if canvas is not None:
				try:
					painter.destroyCanvas(canvas)
				except Exception:  # noqa: BLE001 - at exit or after the painter went
					pass
		for image in (self.groundImage, self.scratchImage, self.accumImage, self.lightImage, self.noiseImage):
			if image is not None:
				try:
					painter.removeImage(image)
				except Exception:  # noqa: BLE001
					pass
		self.scratch = self.accum = self.trailCanvas = self.groundImage = self.scratchImage = self.accumImage = None
		self.light = self.noise = self.lightImage = self.noiseImage = None
		self.size = self.trailSize = None


class RhiWorker(_Worker):
	"""Canvas Painter on a QRhi of this thread's own, the brush path of `CloudSky` without a widget. See the module docstring."""

	name = 'rhi'

	def __init__(self, surface):
		super().__init__(surface)
		self.rhi = None
		self.factory = None
		self.painter = None
		self.driver = None
		self.brush = None
		self.tileBrush = None  # the NOISE_TILE build of the shader, made the first time a frame asks for it
		self.active = None  # the brush this frame draws and bakes with
		self.flip = False
		self.sessions: dict = {}  # session key -> _Session: what one window's sky keeps between frames (the engine above is shared)
		self.frames = 0

	def _implementation(self):
		from PySide6.QtGui import QRhi
		choice = os.environ.get('LEVITY_CLOUD_RHI', '').lower()
		if choice == 'gles2' or choice == 'gl':
			return QRhi.Implementation.OpenGLES2
		if choice == 'metal':
			return QRhi.Implementation.Metal
		return QRhi.Implementation.Metal if sys.platform == 'darwin' else QRhi.Implementation.OpenGLES2

	def _create(self):
		from PySide6.QtGui import QRhi, QRhiGles2InitParams, QRhiInitParams
		wanted = self._implementation()
		attempts = [wanted]
		if wanted != QRhi.Implementation.OpenGLES2:
			attempts.append(QRhi.Implementation.OpenGLES2)  # Metal not reachable from here: the RHI's own GL backend
		errors = []
		for implementation in attempts:
			try:
				if implementation == QRhi.Implementation.OpenGLES2:
					params = QRhiGles2InitParams()
					params.fallbackSurface = self.surface
				else:
					params = QRhiInitParams()  # Metal's init params are not exposed in Python; the base class does for the default device
				rhi = QRhi.create(implementation, params)
			except Exception as error:  # noqa: BLE001
				rhi = None
				errors.append(f'{implementation.name}: {error!r}')
			if rhi is not None:
				return rhi
			errors.append(f'{implementation.name}: no QRhi')
		raise RuntimeError('no QRhi could be created (' + '; '.join(errors) + ')')

	@Slot()
	def start(self):
		started = time.perf_counter()
		try:
			from PySide6.QtCanvasPainter import QCanvasCustomBrush, QCanvasPainterFactory
			self.rhi = self._create()
			self.flip = bool(self.rhi.isYUpInFramebuffer())
			self.factory = QCanvasPainterFactory()
			self.painter = self.factory.create(self.rhi)
			if self.painter is None or not self.factory.isValid():
				raise RuntimeError('QCanvasPainterFactory could not make a painter for this QRhi')
			self.driver = self.factory.paintDriver()
			self.brush = QCanvasCustomBrush()
			self.brush.setFragmentShader(SHADER)
			_beginFunction()  # fail now, not at the first frame, when the call is not reachable
		except Exception as error:  # noqa: BLE001
			self._failure('the QRhi could not be set up', error)
			return
		info = {'backend': 'rhi', 'rhi': self.rhi.backendName(), 'setup-ms': (time.perf_counter() - started) * 1000, 'y-up': self.flip}
		try:
			driver = self.rhi.driverInfo()
			info['device'] = str(bytes(driver.deviceName), 'utf-8', 'replace') if hasattr(driver, 'deviceName') else ''
			info['device-type'] = driver.deviceType.name
		except Exception as error:  # noqa: BLE001 - driver info is a nicety (PySide has returned a deleted QByteArray here)
			info['device'] = f'unknown ({error!r})'
		log.warning(f"cloud sky RHI: backend {info['rhi']}, device {info['device']!r} ({info.get('device-type', '?')}), y-up {self.flip}, set up in {info['setup-ms']:.0f} ms")
		self.started.emit(info)

	def cleanup(self):
		if self.rhi is not None:
			for session in self.sessions.values():
				session.release(self.painter)
			self.sessions.clear()
			self.painter = self.driver = self.brush = self.tileBrush = self.active = self.factory = None
			self.rhi = None

	def _brushFor(self, data):
		"""The brush for a frame: the plain shader, or the NOISE_TILE build when the frame's flags ask for value noise from the tile."""
		if not int(data[0][3] // 100000) & skydraw.FLAG_NOISE_TILE or not os.path.exists(TILE_SHADER):
			return self.brush
		if self.tileBrush is None:
			from PySide6.QtCanvasPainter import QCanvasCustomBrush
			self.tileBrush = QCanvasCustomBrush()
			self.tileBrush.setFragmentShader(TILE_SHADER)
		return self.tileBrush

	def _session(self, key) -> _Session:
		session = self.sessions.get(key)
		if session is None:
			session = self.sessions[key] = _Session()
		return session

	@Slot(object)
	def dropSession(self, key):
		"""Free one window's canvases (the service does it for a session idle too long)."""
		session = self.sessions.pop(key, None)
		if session is not None and self.painter is not None:
			session.release(self.painter)

	# -- one frame ---------------------------------------------------------------------------------------------------

	def _readback(self, canvas, cb):
		"""Queue a read-back of `canvas`'s texture; returns the result object the frame's end fills."""
		from PySide6.QtGui import QRhiReadbackDescription, QRhiReadbackResult
		result = QRhiReadbackResult()
		batch = self.rhi.nextResourceUpdateBatch()
		batch.readBackTexture(QRhiReadbackDescription(canvas.texture()), result)
		cb.resourceUpdate(batch)
		return result

	def _image(self, result, crop=None) -> QImage:
		"""The read-back as a QImage that owns its pixels, upright; with `crop` (a QRect in the upright picture) only that part.

		Built over the read-back's own bytes, with no `bytes()` copy of a frame that can be 20 MB, and a crop is taken before the flip, so a
		box cut out of a window-sized canvas costs a box, not the window twice."""
		size, data = result.pixelSize, result.data  # `data` stays alive until the copy below
		image = QImage(memoryview(data), size.width(), size.height(), size.width() * 4, QImage.Format.Format_RGBA8888_Premultiplied)
		if crop is None:
			return image.flipped(Qt.Orientation.Vertical) if self.flip else image.copy()
		if self.flip:
			from PySide6.QtCore import QRect
			crop = QRect(crop.x(), size.height() - crop.y() - crop.height(), crop.width(), crop.height())
		part = image.copy(crop.intersected(image.rect()))
		return part.flipped(Qt.Orientation.Vertical) if self.flip else part

	def _canvases(self, session, pixels):
		from PySide6.QtCanvasPainter import QCanvasOffscreenCanvas
		if session.size == pixels:
			return False
		for image in (session.scratchImage, session.accumImage):
			if image is not None:
				self.painter.removeImage(image)  # the painter keeps an image's texture reference until it is told
		for canvas in (session.scratch, session.accum):
			if canvas is not None:
				self.painter.destroyCanvas(canvas)
		session.accum = self.painter.createCanvas(QSize(*pixels), 1, QCanvasOffscreenCanvas.Flag.PreserveContents)
		session.scratch = self.painter.createCanvas(QSize(*pixels), 1, QCanvasOffscreenCanvas.Flag(0))
		session.scratchImage = self.painter.addImage(session.scratch)
		session.accumImage = self.painter.addImage(session.accum)
		session.size = pixels
		return True

	#: Seconds before a baked light cache is baked again (the key below, a change of the view, the sun or the weather, bakes sooner).
	LIGHT_INTERVAL = float(os.environ.get('LEVITY_CLOUD_LIGHT_INTERVAL', '60'))

	def _bakeLight(self, session, data, cb):
		"""Bake the layers' light into the session's cache picture when it is missing, stale or for another sky; returns its image.
		Recorded into the frame being made (the caller has begun it), before the cloud pass that reads it."""
		from PySide6.QtCanvasPainter import QCanvasImagePattern, QCanvasOffscreenCanvas
		key = skydraw.lightKey(data)
		now = time.monotonic()
		if session.light is None:
			session.light = self.painter.createCanvas(QSize(*skydraw.ATLAS_SIZE), 1, QCanvasOffscreenCanvas.Flag(0))
			session.light.setFillColor(QColor(0, 0, 0, 0))
			session.lightImage = self.painter.addImage(session.light)
			session.lightKey = None
		if session.noise is None:
			# The noise tile alone, baked once: the light bake reads it (a canvas is never read while it is drawn into), and the
			# combined picture gets its own copy of it below, so no image is ever drawn over another (alpha is a noise channel).
			session.noise = self.painter.createCanvas(QSize(*skydraw.NOISE_SIZE), 1, QCanvasOffscreenCanvas.Flag(0))
			session.noise.setFillColor(QColor(0, 0, 0, 0))
			session.noiseImage = self.painter.addImage(session.noise)
			self.driver.beginPaint(session.noise, cb)
			self._fillNoise(data, QRectF(0, 0, *skydraw.NOISE_SIZE))
			_endPaint(self.driver)
		session.baked = False
		if skydraw.rebakeDue(session.lightData, data, session.lightKey, now - session.lightWall, self.LIGHT_INTERVAL):
			started = time.perf_counter()
			self.driver.beginPaint(session.light, cb)
			self.painter.resetTransform()
			self.painter.setGlobalAlpha(1.0)
			skydraw.setSkyData(self.active, skydraw.bakeData(data, self.flip))
			self.painter.setFillStyle(QCanvasImagePattern(session.noiseImage, 0.0, 0.0, float(skydraw.NOISE_SIZE[0]), float(skydraw.NOISE_SIZE[1])))
			self.painter.setFillStyle(self.active)
			self.painter.fillRect(QRectF(0, 0, *skydraw.LIGHT_SIZE))
			self._fillNoise(data, QRectF(0, skydraw.LIGHT_SIZE[1], *skydraw.NOISE_SIZE))
			if skydraw.lightRequest(data):
				# The second page (illuminated mass, light from below) reads the noise tile too and goes under the copy of it.
				# Only the realism pack reads it, so at realism 0 it is not drawn.
				skydraw.setSkyData(self.active, skydraw.bakeData2(data, self.flip))
				self.painter.setFillStyle(QCanvasImagePattern(session.noiseImage, 0.0, 0.0, float(skydraw.NOISE_SIZE[0]), float(skydraw.NOISE_SIZE[1])))
				self.painter.setFillStyle(self.active)
				self.painter.fillRect(QRectF(0, skydraw.PAGE2_ROW, *skydraw.LIGHT_SIZE))
			_endPaint(self.driver)
			session.lightKey, session.lightData, session.lightWall, session.lightClock = key, data, now, data[3][3]
			session.baked = True
			session.bakes += 1
			session.lightMs = (time.perf_counter() - started) * 1000  # recording only: the GPU runs it with the frame
		return session.lightImage

	def _fillNoise(self, data, rect):
		"""Draw the noise tile (shader mode 5) over `rect`, in canvas pixels: its rows are the tile's, from `rect`'s top."""
		self.painter.resetTransform()
		self.painter.setGlobalAlpha(1.0)
		skydraw.setSkyData(self.active, skydraw.noiseData(data))
		self.painter.setFillStyle(self.active)
		self.painter.fillRect(rect)

	@Slot(object)
	def renderSky(self, job):
		if self.rhi is None:
			return
		try:
			started = time.perf_counter()
			w, h = job['pixels']
			session = self._session(job.get('session'))
			grown = self._canvases(session, (w, h))
			ground = job['ground']
			if job['groundKey'] != session.groundKey or grown or session.groundImage is None:
				if session.groundImage is not None:
					self.painter.removeImage(session.groundImage)
				session.groundImage = self.painter.addImage(ground)
				session.groundKey = job['groundKey']
			alpha = 1.0 if (job['alpha'] >= 0.999 or grown or session.frames == 0) else max(0.05, min(1.0, job['alpha']))
			rect = QRectF(0, 0, w, h)
			data = job['data']
			realism = skydraw.lightRequest(data)
			self.active = self._brushFor(data)
			cb = _beginOffscreenFrame(self.rhi)
			self.driver.resetForNewFrame()
			light = None
			if realism is not None:
				light = self._bakeLight(session, data, cb)
				data = skydraw.frameData(data, self.flip, data[3][3] - session.lightClock)
			with _Trace.step('rhi beginPaint scratch'):
				self.driver.beginPaint(session.scratch, cb)
			with _Trace.step('rhi record clouds'):
				skydraw.drawGroundAndClouds(self.painter, self.active, rect, session.groundImage, data, True, light)
			with _Trace.step('rhi endPaint scratch'):
				_endPaint(self.driver)
			with _Trace.step('rhi beginPaint accum'):
				self.driver.beginPaint(session.accum, cb)
			skydraw.blendImage(self.painter, session.scratchImage, rect, alpha)
			with _Trace.step('rhi endPaint accum'):
				_endPaint(self.driver)
			result = self._readback(session.accum, cb)
			painted = time.perf_counter()
			with _Trace.step('rhi endOffscreenFrame'):
				_endOffscreenFrame(self.rhi)
			waited = time.perf_counter()
			image = self._image(result)
			done = time.perf_counter()
		except Exception as error:  # noqa: BLE001
			self._failure('the cloud frame failed', error)
			return
		session.frames += 1
		self.frames += 1
		timings = {'record': (painted - started) * 1000, 'render': (waited - started) * 1000, 'readback': (done - waited) * 1000}
		if light is not None and session.baked:
			timings['light'] = session.lightMs  # only on a frame that rebaked, so a report counts the rebakes
		cloudgpu._note({'render': timings['render'], 'readback': timings['readback']})
		self.sky.emit(image, timings)

	@staticmethod
	def _scaled(segments, k):
		"""The contrail segments in the pixels of a canvas `k` times the window. The shader reads `fragCoord` as the post-transform
		vertex, in the same units as its own `res` (`data1.xy`) and as the ends it unpacks from `data4.yz`, so a painter transform
		(a scale to make the picture smaller, a translate to a box) leaves it looking at the wrong place and draws nothing: the sizes are
		scaled here instead and the painter's transform stays the identity."""
		pack = lambda x, y: min(4095, max(0, round(x + 1024))) * 4096 + min(4095, max(0, round(y + 1024)))
		for d1, d2, d3, d4, lineWidth, a, b in segments:
			a2, b2 = (a[0] * k, a[1] * k), (b[0] * k, b[1] * k)
			yield ((d1[0] * k, d1[1] * k, d1[2], d1[3]), d2, d3, (d4[0], pack(*a2), pack(*b2), d4[3]), lineWidth * k, a2, b2)

	@Slot(object)
	def renderTrails(self, job):
		if self.rhi is None:
			return
		from PySide6.QtCanvasPainter import QCanvasOffscreenCanvas
		from PySide6.QtCore import QRect
		try:
			started = time.perf_counter()
			session = self._session(job.get('session'))
			scale, (bx, by, bw, bh), segments = job['scale'], job['box'], job['segments']
			x0, y0 = int(bx * scale), int(by * scale)
			x1, y1 = -(-round((bx + bw) * scale * 1000) // 1000), -(-round((by + bh) * scale * 1000) // 1000)
			# The canvas runs from the window's own origin to the box's far corner (the shader needs real window coordinates), and the
			# box is cut out of the read-back.
			pw, ph = max(1, x1), max(1, y1)
			extent = skydraw.canvasExtent((pw, ph), session.trailSize)
			if session.trailSize != extent:
				if session.trailCanvas is not None:
					self.painter.destroyCanvas(session.trailCanvas)
				session.trailCanvas = self.painter.createCanvas(QSize(*extent), 1, QCanvasOffscreenCanvas.Flag(0))
				session.trailCanvas.setFillColor(QColor(0, 0, 0, 0))
				session.trailSize = extent
				session.trailMade += 1
			cb = _beginOffscreenFrame(self.rhi)
			self.driver.resetForNewFrame()
			self.driver.beginPaint(session.trailCanvas, cb)
			self.painter.resetTransform()
			self.painter.setGlobalAlpha(1.0)
			skydraw.strokeSegments(self.painter, self.brush, list(self._scaled(segments, scale)))
			_endPaint(self.driver)
			result = self._readback(session.trailCanvas, cb)
			painted = time.perf_counter()
			_endOffscreenFrame(self.rhi)
			waited = time.perf_counter()
			image = self._image(result, QRect(x0, y0, max(1, pw - x0), max(1, ph - y0)))  # the canvas may be bigger than the box needs
			done = time.perf_counter()
		except Exception as error:  # noqa: BLE001
			self._failure('the contrail frame failed', error)
			return
		timings = {'record': (painted - started) * 1000, 'render': (waited - started) * 1000, 'readback': (done - waited) * 1000, 'segments': len(segments),
		           'origin': (x0 / scale, y0 / scale)}
		cloudgpu._note({'trails-render': timings['render'], 'trails-readback': timings['readback'], 'segments': len(segments)})
		self.trails.emit(image, timings)


class GlWorker(_Worker):
	"""`cloudgpu.py`'s own GL 4.1 context, made and used in this thread."""

	name = 'gl'

	@Slot()
	def start(self):
		started = time.perf_counter()
		try:
			cloudgpu.enable()
			cloudgpu.reset()
			if not cloudgpu.available(self.surface):
				raise RuntimeError('no OpenGL 4.1 context or the shader did not build')
		except Exception as error:  # noqa: BLE001
			self._failure('the GL context could not be set up', error)
			return
		info = {'backend': 'gl', 'setup-ms': (time.perf_counter() - started) * 1000}
		info.update({k: v for k, v in cloudgpu.info.items()})
		self.started.emit(info)

	def cleanup(self):
		cloudgpu.shutdown()

	@Slot(bool)
	def groundOnCpu(self, on):
		cloudgpu.setGroundOnCpu(bool(on))

	@Slot(object)
	def dropSession(self, key):
		cloudgpu.dropSession(key)

	@Slot(object)
	def renderSky(self, job):
		started = time.perf_counter()
		w, h = job['pixels']
		image = cloudgpu.renderSky(w, h, skydraw.withoutLight(job['data']), job['ground'], job['groundKey'], job['alpha'], job.get('debug', 0), job.get('session'))
		if image is None:
			self.failed.emit('the cloud frame could not be drawn')
			return
		timings = dict(cloudgpu.lastTimings)
		timings['record'] = 0.0
		self.sky.emit(image, timings)

	@Slot(object)
	def renderTrails(self, job):
		w, h = job['window']
		segments = [((d1, d2, d3, d4), lineWidth / 2.0, (a[0], a[1], b[0], b[1])) for d1, d2, d3, d4, lineWidth, a, b in job['segments']]
		image = cloudgpu.renderTrails(w, h, job['scale'], segments, job['box'])
		if image is None:
			self.failed.emit('the contrail picture could not be drawn')
			return
		self.trails.emit(image, dict(cloudgpu.lastTimings))


# -- the GUI-side handle ------------------------------------------------------------------------------------------------


class SkyThread(QObject):
	"""A render thread and the engine in it. All methods are for the GUI thread and return at once.

	`started(info)` once the engine is made, `sky(image, timings)` and `trails(image, timings)` per finished request,
	`failed(reason)` when the engine could not be made or a request failed (the engine is then unusable: stop it)."""

	started = Signal(object)
	sky = Signal(object, object)
	trails = Signal(object, object)
	failed = Signal(str)

	_toStart = Signal()
	_toSky = Signal(object)
	_toTrails = Signal(object)
	_toStop = Signal()
	_toGroundCpu = Signal(bool)
	_toDrop = Signal(object)

	def __init__(self, backend: str = 'rhi', parent=None):
		super().__init__(parent)
		self.backend = backendChoice(backend)
		self.info: dict = {}
		self.ready = False
		self.dead = False
		self.skyBusy = False
		self.trailsBusy = False
		self._surface = makeSurface((4, 1) if self.backend == 'gl' else None)  # made here, on the GUI thread
		self._thread = QThread()
		self._thread.setObjectName(f'cloud-sky-{self.backend}')
		self._worker = (RhiWorker if self.backend == 'rhi' else GlWorker)(self._surface)
		self._worker.moveToThread(self._thread)
		self._toStart.connect(self._worker.start)
		self._toSky.connect(self._worker.renderSky)
		self._toTrails.connect(self._worker.renderTrails)
		self._toStop.connect(self._worker.stop)
		self._toDrop.connect(self._worker.dropSession)
		if self.backend == 'gl':
			self._toGroundCpu.connect(self._worker.groundOnCpu)
		self._worker.started.connect(self._onStarted)
		self._worker.sky.connect(self._onSky)
		self._worker.trails.connect(self._onTrails)
		self._worker.failed.connect(self._onFailed)
		self._began = False

	def begin(self):
		"""Start the thread and make the engine in it (once)."""
		if self._began:
			return
		self._began = True
		self._thread.start()
		self._toStart.emit()

	def _onStarted(self, info):
		self.info = dict(info)
		self.ready = True
		self.started.emit(info)

	def _onSky(self, image, timings):
		self.skyBusy = False
		self.sky.emit(image, timings)

	def _onTrails(self, image, timings):
		self.trailsBusy = False
		self.trails.emit(image, timings)

	def _onFailed(self, reason):
		self.skyBusy = self.trailsBusy = False
		self.dead = True
		self.failed.emit(reason)

	def requestSky(self, pixels, data, ground, groundKey, alpha, debug=0, session=None) -> bool:
		"""Ask for a cloud frame; False (nothing sent) while the engine is not up or a frame is still in flight. `session` names the
		window the frame is for: each keeps its own accumulated sky, ground and canvases (the service draws for several windows)."""
		if not self.ready or self.dead or self.skyBusy:
			return False
		self.skyBusy = True
		self._toSky.emit({'pixels': tuple(pixels), 'data': data, 'ground': ground, 'groundKey': groundKey, 'alpha': float(alpha), 'debug': debug, 'session': session})
		return True

	def requestTrails(self, window, scale, segments, box, session=None) -> bool:
		if not self.ready or self.dead or self.trailsBusy:
			return False
		self.trailsBusy = True
		self._toTrails.emit({'window': tuple(window), 'scale': float(scale), 'segments': list(segments), 'box': tuple(box), 'session': session})
		return True

	def dropSession(self, session) -> None:
		"""Free what one window's sky kept in the engine (canvases, targets)."""
		if self.ready and not self.dead:
			self._toDrop.emit(session)

	def setGroundOnCpu(self, on: bool) -> None:
		self._toGroundCpu.emit(bool(on))

	def stop(self, wait_ms: int = 3000) -> bool:
		"""Stop the engine in its thread and the thread. True when it ended in time; otherwise the thread is left behind (a hung
		driver cannot be joined) and the process goes on without it."""
		self.dead = True
		if not self._began:
			return True
		self._toStop.emit()
		if wait_ms <= 0:
			return False
		if self._thread.wait(wait_ms):
			return True
		log.warning(f'cloud sky render thread ({self.backend}) did not stop in {wait_ms} ms; it is left behind')
		return False
