"""Volumetric clouds and contrails over the dashboard's own sky: ``[Sky] clouds = true`` in config.toml.

A `QCanvasPainterWidget` under the (transparent, input-only) view, like the canvas renderer's layer, but it
draws only the sky: the scene's ground (`LevityScene.backdrop`, its colour, gradient and sunset mood), raymarched
clouds over it from one Canvas Painter custom brush (`shaders/clouds.frag`, mode 2: clouds only, premultiplied),
the stars on top at full resolution, and a contrail behind each aircraft the Aircraft plugin publishes. The
items are still drawn by the view with QPainter, so nothing else about the dashboard changes, and turning it
off (``clouds = false``, or ``LEVITY_CLOUDS=0``) is the old sky exactly.

The clouds follow the forecast: cover per layer from ``environment.clouds.cover.low|mid|high``, the type from the
cover and the weather code (thunder builds cumulonimbus, a low overcast is stratus), the drift from the wind, the
light from the sun's elevation and its azimuth relative to ``[Sky] facing``. They are drawn at ``clouds-scale`` of
the window (half by default) into a canvas that keeps its contents, each frame blended over the last
(``clouds-accumulate``), so the march's jitter averages into smooth edges; ``clouds-fps`` frames a second.

Settings, all under ``[Sky]``: ``clouds`` (off), ``cloud-draw`` (on; false keeps the layer, with its stars, contrails and glass, but draws no clouds and skips the raymarch), ``clouds-fps`` (0.1, one frame every ten seconds), ``clouds-drift`` (0.01, how fast they move: a
share of real time), ``clouds-clear`` (0.15, the radius around the camera kept clear, a share of the screen
height), ``clouds-scale`` (0.2, of the screen: the march is cheap and the sky is soft anyway), ``clouds-span`` (km of
sky across the screen height, 5), ``clouds-tilt`` (degrees the view leans from straight up, 25), ``clouds-wisp``
(1.3), ``clouds-accumulate`` (0.3), ``contrails`` (on), ``contrail-reach`` (km from you to the edge of the view,
40: aircraft positions are scaled into the window, widths are not), ``contrail-humidity`` (0..1, how close the
upper air is to ice saturation: how long a contrail lasts when the upper-air data (`lib/upperair.py`: Open-Meteo 300/250/200 hPa, fetched hourly) has not arrived, 0.6; with it each trail's life, fluffiness and spread come from ice saturation and wind shear at its flight level), ``contrail-fps`` (3, how often trails move while there are any; fewer when a frame is costly), ``glass-refresh`` (300; seconds between the times glass
cards look at the sky again, 30).

``cloud-gpu`` (off; `LEVITY_CLOUD_GPU=1`/`0`): the cloud frame (ground plus clouds, the same `clouds.frag`) and the contrails are
drawn in an OpenGL 4.1 context of their own (`PySide/cloudgpu.py`, the pattern of `blurgpu.py`), outside the window's frame, and
handed to this layer as pictures: the next cloud frame is drawn shortly before it is due (`_gpuPrepare`, never inside a paint) and
enters `_prePaint` through the same `picture` seam as the sky process, so the accumulation and the `_fresh` rule are unchanged;
the trails are drawn at each `contrail-fps` tick into one picture at `contrail-scale` (0.5) of the window that `paintSky` blits
(`_makeTrails`; `_trailSegments` is the one list both the brush and the GPU path draw). No GL 4.1, or a failure: one warning, and
the layer draws as before. The layer is still a `QCanvasPainterWidget`, so each repaint still ends in the window's offscreen frame;
this only takes the raymarch and the per-segment strokes out of it. `devtools/cloud_gpu_compare.py` prints the difference
from the brush path.

Liquid glass cards (`border.glass: liquid`) are drawn here, on the GPU, every frame (`paintGlass`, `shaders/glass.frag`):
each reads the kept sky picture as its texture, so the clouds bend through the rim as they drift, and the view's own
border paints nothing for them (`drawsGlass`). Frost cards still use the CPU face over `snapshot()`.
"""
import math
import os
import pathlib
import time

from PySide6.QtCanvasPainter import QCanvasCustomBrush, QCanvasImagePattern, QCanvasOffscreenCanvas, QCanvasPainter, QCanvasPainterWidget
from PySide6.QtCore import QObject, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QVector4D
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib import upperair
from LevityDash.lib.ui.frontends.PySide import qtLogger
from .emissive import emissive

__all__ = ['CloudSky', 'CloudSkyLayer', 'settings']

log = qtLogger.getChild('Clouds')

SHADER = pathlib.Path(__file__).parent / 'shaders' / 'clouds.frag.qsb'
GLASS_SHADER = pathlib.Path(__file__).parent / 'shaders' / 'glass.frag.qsb'

#: Cloud types per layer, in the order the shader numbers them.
LOW = ('cumulus', 'stratocumulus', 'stratus', 'cumulonimbus')
MID = ('altocumulus', 'altostratus')
HIGH = ('cirrus', 'cirrostratus', 'cirrocumulus')

#: The shader's coverage field crosses its threshold late: a 33% forecast reads as almost clear, so the cover
#: is lifted by this power before it reaches the shader (0 -> 0, 1 -> 1, 0.33 -> 0.6).
COVER_GAIN = 0.45

DEFAULTS = {
	'clouds-fps': 0.1, 'clouds-drift': 0.01, 'clouds-clear': 0.15, 'clouds-scale': 0.2, 'clouds-span': 5.0, 'clouds-tilt': 25.0, 'clouds-wisp': 1.3,
	'clouds-accumulate': 0.3, 'contrail-reach': 40.0, 'contrail-humidity': 0.6, 'contrail-drift': 1.0, 'contrail-fps': 3.0, 'glass-refresh': 300.0,
	'contrail-scale': 0.5,  # `cloud-gpu` only: the trail picture's size as a share of the window
	'grid': False,  # a white rule on the sky, to see what the glass bends (dev aid)
	'gpu-glass': False,  # draw liquid faces with the shader (off: the CPU face in lib/ui/glass.py paints them)
}

#: Keys the sky follows. A key nothing publishes reads as None and leaves the default.
KEYS = {
	'low': 'environment.clouds.cover.low',
	'mid': 'environment.clouds.cover.mid',
	'high': 'environment.clouds.cover.high',
	'code': 'environment.condition.weatherCode',
	'windDirection': 'environment.wind.direction.direction',
	'windSpeed': 'environment.wind.speed.speed',
	'sun': 'astronomy.sun.elevation',
}
#: Aircraft slots read for contrails.
SLOTS = 10
SLOT_FIELDS = ('path', 'type', 'category', 'altitude', 'heading', 'speed')


def _config():
	from LevityDash.lib.config import userConfig
	return userConfig


def _flag(text, default=False) -> bool:
	if text is None:
		return default
	return str(text).strip().lower() in ('1', 'true', 'yes', 'on')


def settings() -> dict:
	values = dict(DEFAULTS)
	try:
		config = _config()
		for name, default in DEFAULTS.items():
			if isinstance(default, bool):
				continue  # switches are read below; `gpu-glass = true` used to warn that true is not a number
			raw = config.get('Sky', name, fallback=None)
			if raw not in (None, ''):
				try:
					values[name] = float(raw)
				except ValueError:
					log.warning(f'[Sky] {name} = {raw!r} is not a number; using {default}')
		values['contrails'] = _flag(config.get('Sky', 'contrails', fallback=None), True)
		values['grid'] = _flag(config.get('Sky', 'grid', fallback=None), False)
		values['glass-cache'] = _flag(os.environ.get('LEVITY_GLASS_CACHE') or config.get('Sky', 'glass-cache', fallback=None), False)
		# The cloud pass drawn by a child process, handed back as a picture (`skyproc.py`): the main thread no longer waits for it.
		values['sky-process'] = _flag(os.environ.get('LEVITY_SKY_PROCESS') or config.get('Sky', 'sky-process', fallback=None), False)
		# `cloud-draw = false` keeps this layer (ground, stars, contrails, glass) but marches no clouds: no raymarch cost.
		values['cloud-draw'] = _flag(os.environ.get('LEVITY_CLOUD_DRAW') or config.get('Sky', 'cloud-draw', fallback=None), True)
		values['gpu-glass'] = _flag(os.environ.get('LEVITY_GPU_GLASS') or config.get('Sky', 'gpu-glass', fallback=None), False)
		# Each card's GPU glass kept as a picture, redrawn only when the card or the sky picture changes (default on).
		values['glass-card-cache'] = _flag(os.environ.get('LEVITY_GLASS_CARD_CACHE') or config.get('Sky', 'glass-card-cache', fallback=None), True)
	except Exception:  # noqa: BLE001 - no config: defaults
		values['contrails'] = True
		values.setdefault('cloud-draw', True)
	# The cloud pass (and the trails) in an OpenGL context of our own, off the window's frame (`cloudgpu.py`). Off by default.
	try:
		values['cloud-gpu'] = _flag(os.environ.get('LEVITY_CLOUD_GPU') or _config().get('Sky', 'cloud-gpu', fallback=None), False)
	except Exception:  # noqa: BLE001 - no config
		values['cloud-gpu'] = _flag(os.environ.get('LEVITY_CLOUD_GPU'), False)
	if values['cloud-gpu']:
		values['sky-process'] = False  # one way of drawing the clouds elsewhere at a time
	if not values.get('cloud-draw', True):
		# No clouds to average or to drift: a frame is only the ground, so one a few seconds is plenty, and each replaces the last.
		values['clouds-fps'] = min(values['clouds-fps'], 0.5)
		values['clouds-accumulate'] = 1.0
		values['sky-process'] = False
	return values


def coverShare(value) -> float:
	"""A cloud cover as a share 0..1: a reading already in shares stays as it is, a percentage is divided by 100.

	The forecast's cover keys arrive as shares (0.33 for 33%: the wire keeps the unit's own value), while a
	hand-written number is a percentage. Dividing a share by 100 again made every sky look clear.
	"""
	try:
		number = float(value)
	except (TypeError, ValueError):
		return 0.0
	number = max(0.0, number)
	return number if number <= 1.0 else min(1.0, number / 100.0)


def shaderCover(value) -> float:
	"""A cover as the shader should hear it: what the forecast says, lifted so a partly clouded sky reads as one."""
	return coverShare(value) ** COVER_GAIN


def _number(value):
	try:
		return float(getattr(value, 'value', value))
	except (TypeError, ValueError):
		return None


def cloudTypes(low: float, mid: float, high: float, code) -> tuple[int, int, int, float]:
	"""(low type, mid type, high type, storm 0..1) from the cover (0..1 each) and the WMO weather code."""
	code = int(code) if code is not None else 0
	storm = 1.0 if code >= 95 else 0.6 if code in (65, 67, 75, 82, 86) else 0.35 if code >= 51 else 0.0
	if code >= 95:
		lowType = LOW.index('cumulonimbus')
	elif low > 0.85 or code in (45, 48):
		lowType = LOW.index('stratus')
	elif low > 0.55:
		lowType = LOW.index('stratocumulus')
	else:
		lowType = LOW.index('cumulus')
	midType = MID.index('altostratus') if mid > 0.7 else MID.index('altocumulus')
	highType = HIGH.index('cirrostratus') if high > 0.8 else HIGH.index('cirrus')
	return lowType, midType, highType, storm


def sunAzimuth() -> float | None:
	"""The sun's azimuth in degrees from north, at the configured location, or None."""
	place = sunPlace()
	return None if place is None else place[0]


def sunPlace() -> tuple[float, float] | None:
	"""The sun's (azimuth, elevation) in degrees at the configured location, or None. Arithmetic, so it is right
	from the first frame, before any plugin has published `astronomy.sun.elevation`."""
	try:
		import ephem
		from datetime import datetime, timezone
		config = _config()
		observer = ephem.Observer()
		observer.lat, observer.lon = str(float(config.lat)), str(float(config.lon))
		observer.pressure = 0
		observer.date = datetime.now(timezone.utc).replace(tzinfo=None)
		sun = ephem.Sun(observer)
		return math.degrees(float(sun.az)), math.degrees(float(sun.alt))
	except Exception:  # noqa: BLE001 - no location: the sun stays where the default puts it
		return None


def facingDegrees() -> float:
	try:
		from LevityDash.lib import facing
		value = facing.resolveFacing(None, facing.skyFacing(), default=180.0)
		return 180.0 if value is None else float(value)
	except Exception:  # noqa: BLE001
		return 180.0


_emissive = emissive

#: The sky's clock starts here (2026-01-01 UTC), so `clock` is a share of the seconds since, whatever the process start.
_CLOUD_EPOCH = 1767225600.0


def _owned(image: QImage) -> QImage:
	"""`image` as RGBA8888 with pixels of its own.

	`grabCanvas` hands back a picture of the widget's readback buffer, and on Qt 6.12 that memory is reused by
	the next frame. `convertToFormat` does not copy when the format already matches, so a QImage kept across
	frames went on pointing at freed bytes and `snapshot()`'s `scaled()` read them (SIGSEGV in QImage::copy,
	12-06)."""
	converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
	return converted.copy() if converted.isNull() is False else converted


def setGlassUniforms(brush, layerW, layerH, x, y, cw, ch, radius, exponent, glass, dpr=1.0) -> None:
	"""Pack one card's glass into the brush's four vec4 slots (`shaders/glass.frag` unpacks them). Sizes are logical
	pixels; `layerH` is negative when the sky picture is stored bottom up; `exponent` 4 is a squircle, 2 round."""
	r, g, b = (max(0, min(255, round(c * 255))) for c in glass.tint)
	lx, ly = glass.light
	angle = math.atan2(ly, lx) % (2 * math.pi)
	corners = 1 if exponent > 2.5 else 0
	zoom = min(4000, round(max(.25, glass.zoom) * 1000))
	saturate = min(4095, round(max(0.0, glass.saturate) * 1000))
	amount = min(1000, round(max(0.0, glass.tintAmount) * 1000))
	haze = min(4095, round(max(0.0, glass.haze) * 1000))
	shine = min(4095, round(max(0.0, glass.shine) * 100))
	brush.setData1(QVector4D(layerW, layerH, x, y))
	cr, cg, cb = (max(0, min(15, round(c * 15))) for c in getattr(glass, 'color', (1.0, 1.0, 1.0)))
	brush.setData2(QVector4D(cw, ch, radius, corners + 2 * round(dpr * 100) + 2048 * (cr * 256 + cg * 16 + cb)))
	brush.setData3(QVector4D(glass.depth, glass.bend, glass.dispersion, zoom * 4096 + saturate))
	brush.setData4(QVector4D(glass.blur, amount * 8192 + round(angle * 1000), haze * 4096 + shine, r * 65536 + g * 256 + b))


def _smooth01(x: float) -> float:
	x = max(0.0, min(1.0, x))
	return x * x * (3 - 2 * x)


class CloudSky(QObject):
	"""The sky itself: ground, clouds, stars, contrails and the GPU glass faces. See the module docstring.

	It owns no widget. It draws into whichever `QCanvasPainterWidget` hands it the painter: `CloudSkyLayer` (the sky
	alone under the QPainter view) or `CanvasSceneLayer` (the whole frame, items too). The widget calls `prePaint`
	(the cloud pass, into this component's offscreen canvases), then in `paint` `paintSky` and `paintGlass`.
	"""

	def __init__(self, view, parent=None):
		super().__init__(parent)
		self.view = view
		self.widget = None
		self.o = settings()
		self.brush = QCanvasCustomBrush()
		self.brush.setFragmentShader(str(SHADER))
		self.glassBrush = None
		if GLASS_SHADER.exists():
			self.glassBrush = QCanvasCustomBrush()
			self.glassBrush.setFragmentShader(str(GLASS_SHADER))
		self._glassRects = ()
		self._glassTimer = QTimer(self)
		self._glassTimer.setInterval(120)
		self._glassTimer.timeout.connect(self._checkGlass)
		self._accum = self._scratch = None
		self._accumImage = self._scratchImage = None
		self._glassSrc = None
		self._glassSrcImage = None
		self._pixels = QSize()
		self._fresh = True
		self._ground = None  # (key, QCanvasImage)
		self._groundQ = None  # the same ground as a QImage
		self._proc = None
		self._procImage = None
		self._procPicture = None
		self._procGroundKey = None
		self._gpuBroken = False
		self._gpuAheadFrame = None  # (key, QImage): the next cloud frame, drawn ahead by `_gpuPrepare`
		self._gpuAheadPending = False
		self._trailFrame = None  # QImage: the contrails drawn by `cloudgpu.renderTrails`
		self._trailFrameNew = False
		self._trailImage = None  # the layer's id of that picture
		if self.o.get('sky-process'):
			self._startProcess()
		self._groundPending = None  # (key, QImage) made on the GUI thread, uploaded in prePaint
		self._stars = None
		self._starsPending = None
		self._started = time.monotonic()
		self._nextFrame = 0.0
		self.clock = 0.0
		# The sun starts where it really is (a guess of 40 degrees drew the first frames as a bright noon sky, and with
		# one cloud frame every 10 s blending in 30% at a time, those white clouds hung on for a minute at night).
		place = sunPlace()
		self.inputs = {'low': 0.3, 'mid': 0.0, 'high': 0.1, 'code': 0, 'windDirection': 270.0, 'windSpeed': 8.0,
		               'sun': place[1] if place is not None else 40.0}
		self.sunAz = 180.0
		self.facing = facingDegrees()
		self._sources = {}
		self._slots = {}
		self._pathSeen = {}
		self.frameSeconds = []
		self._timer = QTimer(self)
		self._timer.setInterval(max(20, round(1000 / max(0.01, self.o['clouds-fps']))))
		self._timer.timeout.connect(self.update)
		# Contrails move every frame while there are any: the cloud frame (one every ten seconds) moved them in jumps.
		# A repaint between cloud frames only blits the kept clouds and strokes the trails, so this is cheap.
		self._trailTimer = QTimer(self)
		self._trailTimer.setInterval(max(20, round(1000 / max(1.0, self.o.get('contrail-fps', 15.0)))))
		self._trailTimer.timeout.connect(self._trailTick)
		# Upper-air weather for the contrails: asked for once an hour on a thread, never in a frame.
		self._airTimer = QTimer(self)
		self._airTimer.setInterval(3600 * 1000)
		self._airTimer.timeout.connect(self.refreshAir)
		self._inputsTimer = QTimer(self)
		self._inputsTimer.setInterval(5000)
		self._inputsTimer.timeout.connect(self.readInputs)

	# -- the widget this draws into -----------------------------------------------------------------------------

	def width(self):
		return self.widget.width() if self.widget is not None else 0

	def height(self):
		return self.widget.height() if self.widget is not None else 0

	def devicePixelRatioF(self):
		return self.widget.devicePixelRatioF() if self.widget is not None else 1.0

	def _trailTick(self):
		"""A trail frame, unless the layer is expensive here: a frame that costs more than a quarter of the gap
		between trail frames is skipped (on the 2014 display a whole-window frame is ~250 ms, and 15 a second
		made band slides choppy, 12-06), so trails never take more than ~25% of the GUI thread."""
		recent = self.frameSeconds[-5:]
		if recent:
			cost = sorted(recent)[len(recent) // 2]
			now = time.monotonic()
			if now - getattr(self, '_trailAt', 0.0) < 4.0 * cost:
				return
			self._trailAt = now
		self._trailVersion += 1
		if self._gpuWanted() and self.o.get('contrails'):
			self._makeTrails()
		self.update()

	def update(self):
		if self.widget is not None:
			self.widget.update()

	def beginCanvasPainting(self, canvas):
		self.widget.beginCanvasPainting(canvas)

	def endCanvasPainting(self):
		self.widget.endCanvasPainting()

	def rhi(self):
		return self.widget.rhi()

	# -- wiring -------------------------------------------------------------------------------------------------

	def bind(self):
		scene = self.view.scene()
		if scene is None:
			return
		scene.skyLayer = self
		self._open()
		self.readInputs()
		self._timer.start()
		self._inputsTimer.start()
		if self.o.get('contrails'):
			self._airTimer.start()
			self.refreshAir()
		if self.glassBrush is not None and self.o.get('gpu-glass'):
			self._glassTimer.start()  # only the GPU faces need the layer to follow the cards

	def _open(self):
		if self._sources:
			return
		try:
			from LevityDash.lib.valuesource import openValueSource
		except Exception as error:  # noqa: BLE001
			log.warning(f'clouds cannot read the forecast ({error}); they keep their defaults')
			return
		for name, key in KEYS.items():
			self._sources[name] = openValueSource(key, f'cloud sky {name}', 'the clouds keep their default')
		if self.o.get('contrails'):
			for n in range(1, SLOTS + 1):
				for field in SLOT_FIELDS:
					self._slots[(n, field)] = openValueSource(f'aircraft.{n}.{field}', 'cloud sky contrail', 'no contrail')

	def readInputs(self):
		"""Poll the forecast and the aircraft on the GUI thread (a few times a minute is plenty for the sky)."""
		for name, source in self._sources.items():
			if source is None:
				continue
			try:
				value = source.get()
			except Exception:  # noqa: BLE001 - a key with no value yet
				continue
			if (number := _number(value)) is not None:
				if name == 'sun':
					# The dispatcher hands over its schema's epoch fill before the first real observation, which at
					# night is a daytime elevation: the clouds then drew lit against a dark sky for the first frames.
					# The sun's place is arithmetic, so a reading far from it is not this evening's sun: keep the real one.
					# (Checked against the sun itself, by day or night: the light's own `body` is the moon after dark, so
					# the old check let a daytime fill through at night, which is when it shows.)
					place = sunPlace()
					if place is not None and abs(number - place[1]) > 5.0:
						number = place[1]
					if abs(number - self.inputs.get('sun', number)) > 3.0:
						self._fresh = True  # the light changed a lot: draw the next frame now and whole, not blended
						self.update()
				self.inputs[name] = number
		if (az := sunAzimuth()) is not None:
			self.sunAz = az
		self._readAircraft()

	def _readAircraft(self):
		now = time.monotonic()
		planes = []
		for n in range(1, SLOTS + 1):
			row = {}
			for field in SLOT_FIELDS:
				source = self._slots.get((n, field))
				try:
					value = source.get() if source is not None else None
				except Exception:  # noqa: BLE001
					value = None
				row[field] = getattr(value, 'value', value)
			path = str(row.get('path') or '')
			if not path:
				continue
			# Ages in the path are as of when it was published: note when we first saw this one.
			seen = self._pathSeen.get(n)
			if seen is None or seen[0] != path:
				self._pathSeen[n] = seen = (path, now)
			row['seen'] = seen[1]
			planes.append(row)
		self.planes = planes
		if planes and self.o.get('contrails'):
			if not self._trailTimer.isActive():
				self._trailTimer.start()
		elif self._trailTimer.isActive():
			self._trailTimer.stop()
			if self._trailFrame is not None:
				self._trailFrame, self._trailFrameNew = None, True  # the last picture of trails goes away with the last plane
				self.update()

	planes = ()
	#: `upperair.Air` for the hour, or None until the first answer (trails then use `contrail-humidity`).
	air = None

	def refreshAir(self):
		import threading

		def work():
			try:
				from LevityDash.lib.config import userConfig
				lat, lon = float(userConfig.lat), float(userConfig.lon)
			except Exception:  # noqa: BLE001 - no location: keep the constant
				return
			if (air := upperair.fetch(lat, lon)) is not None:
				self.air = air  # one reference swap; the GUI thread only reads it
		threading.Thread(target=work, name='contrail-air', daemon=True).start()

	def resized(self):
		self._fresh = True
		# The picture frost glass refracts was composed (and read back) at the old size, and is kept for `glass-refresh`
		# seconds: a window that grew from its first small size left the cards looking at a stale, black frame (12-06).
		self._glassAt = 0.0

	# -- drawing ------------------------------------------------------------------------------------------------

	def _ensureCanvases(self, painter):
		ratio = self.devicePixelRatioF() * max(0.1, min(1.0, self.o['clouds-scale']))
		pixels = QSize(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)))
		if self._accum is not None and pixels == self._pixels:
			return
		for canvas in (self._accum, self._scratch, self._glassSrc):
			if canvas is not None:
				painter.destroyCanvas(canvas)
		self._accum = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag.PreserveContents)
		self._scratch = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag(0))
		self._glassSrc = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag.PreserveContents)  # a refresh blends over the last sky
		self._accumImage = self._scratchImage = self._glassSrcImage = None
		self._pixels = pixels
		self._fresh = True
		self._ground = None

	def _groundImages(self, painter):
		"""The scene's ground at the cloud resolution and its stars at full resolution, remade when it changes."""
		scene = self.view.scene()
		if scene is None:
			return
		rect = scene.sceneRect()
		key = (scene.groundVersion, self._pixels.width(), self._pixels.height(), rect.getRect(), self.width(), self.height())
		if self._ground is not None and self._ground[0] == key:
			return
		ground = QImage(self._pixels, QImage.Format.Format_RGBA8888_Premultiplied)
		ground.fill(Qt.GlobalColor.black)
		p = QPainter(ground)
		p.scale(self._pixels.width() / max(1.0, rect.width()), self._pixels.height() / max(1.0, rect.height()))
		p.translate(-rect.topLeft())
		p.fillRect(rect, scene.backdrop())
		p.end()
		ratio = self.devicePixelRatioF()
		stars = QImage(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)), QImage.Format.Format_RGBA8888_Premultiplied)
		stars.fill(Qt.GlobalColor.transparent)
		p = QPainter(stars)
		p.scale(stars.width() / max(1.0, rect.width()), stars.height() / max(1.0, rect.height()))
		p.translate(-rect.topLeft())
		try:
			scene._drawStars(p, rect)
		except Exception as error:  # noqa: BLE001 - the stars are a nicety; never take the sky down
			log.debug(f'stars: {error!r}')
		p.end()
		stars = _emissive(stars)
		for old in (self._ground, self._stars):
			if old is not None:
				painter.removeImage(old[1])
		self._groundQ = ground  # the child process draws the clouds over this
		self._ground = (key, painter.addImage(ground))
		self._stars = (key, painter.addImage(stars))

	def _view(self):
		tilt = math.radians(max(0.0, min(80.0, self.o['clouds-tilt'])))
		return (0.0, math.cos(tilt), math.sin(tilt)), (0.0, -math.sin(tilt), math.cos(tilt))

	def _viewCode(self, altitude=None):
		code = round(self.o['clouds-span'] * 10) * 1000 + max(0.0, min(80.0, self.o['clouds-tilt'])) + 100
		if altitude is not None:
			code += round(altitude * 10) * 100000
		return code

	def _types(self, mode):
		i = self.inputs
		low, mid, high = (shaderCover(i[k]) for k in ('low', 'mid', 'high'))
		lowType, midType, highType, storm = cloudTypes(low, mid, high, i.get('code'))
		return lowType + 4 * midType + 8 * highType + 100 * mode, (low, mid, high, storm)

	def _windRelative(self):
		"""Where the wind blows to, in degrees clockwise from the way the view faces (the forecast gives where from)."""
		return ((self.inputs.get('windDirection') or 0.0) + 180.0 - self.facing) % 360.0

	def _windAngle(self):
		"""The shader's wind angle: its clouds move against `WINDV = (cos, sin)` in (x right, z up the screen)."""
		return math.radians(-90.0 - self._windRelative())

	def _windSpeed(self):
		return max(0.0, min(3.0, (self.inputs.get('windSpeed') or 0.0) / 12.0))

	def _setSky(self, w, h, mode=2):
		data = self._skyData(w, h, mode)
		self.brush.setData1(QVector4D(*data[0]))
		self.brush.setData2(QVector4D(*data[1]))
		self.brush.setData3(QVector4D(*data[2]))
		self.brush.setData4(QVector4D(*data[3]))

	def _skyData(self, w, h, mode=2):
		"""The shader's four vec4 slots for a cloud frame, as tuples (the child process takes them as they are)."""
		packed, (low, mid, high, storm) = self._types(mode)
		sunAz = math.radians(((self.sunAz - self.facing) + 180.0) % 360.0 - 180.0)
		sunEl = math.radians(self.inputs.get('sun') or 0.0)
		wind = self._windAngle()
		clear = max(0.0, min(0.49, self.o.get('clouds-clear', 0.0)))
		# The window closes as the sky fills: a hole in an overcast deck reads as a void (Neal, 12-06). Full
		# window up to half cover, none at 90%, judged on the thickest layer.
		clear *= 1.0 - _smooth01((max(low, mid, high) - 0.5) / 0.4)
		return ((w, h, self.o['clouds-wisp'], self._viewCode()), (sunAz, sunEl, wind, self._windSpeed()),
		        (low, mid, high, storm), (packed, clear, clear * 0.6, self.clock))

	def prePaint(self, widget, painter):
		self._prePaint(widget, painter)
		self._composeCache(widget, painter)
		if self.glassBrush is not None and self.o.get('gpu-glass') and self.o.get('glass-card-cache', True):
			try:
				self._renderGlassCache(painter)
			except Exception as error:  # noqa: BLE001 - glass must not take the sky down
				self._glassAtlas = None
				if not getattr(self, '_glassCacheWarned', False):
					self._glassCacheWarned = True
					log.warning(f'glass card cache failed, drawing the shader every frame: {error!r}')

	# -- each card's GPU glass, kept --------------------------------------------------------------------------------

	_glassSrcGen = 0
	_glassAtlas = None  # (canvas, image, pixels): every card's glass, drawn where it is in the window
	_glassAtlasKey = None
	glassRenders = 0

	def _cardKey(self, card, dpr):
		x, y, cw, ch, radius, exponent, glass, _opacity, _clip = card
		return (round(x, 1), round(y, 1), round(cw, 1), round(ch, 1), round(radius, 1), exponent, glass.key())

	def _renderGlassCache(self, painter) -> None:
		"""Draw the liquid cards' glass into a canvas of its own, only when a card moved or changed, or the sky picture
		they look at changed (every `glass-refresh`). Every layer frame (each cloud frame, contrail tick and card poll)
		ran the shader for every card: on the 2014 wall a whole-window frame is ~250 ms, and the fans ran (Neal 12-09).
		Now a frame draws the kept picture under each card.

		One window-sized canvas, cards drawn at their own place with no transform: the shader's `fragCoord` is the
		transformed vertex, so a card drawn translated (or scaled for the device ratio) into a small canvas of its own
		came out empty (as in 34bf6263)."""
		if self._accumImage is None:
			return
		w, h = self.width(), self.height()
		dpr = self.devicePixelRatioF()
		cards = self._glassCards()
		key = (tuple(self._cardKey(card, dpr) for card in cards), self._glassSrcGen, w, h, round(dpr, 2), self._skyFlipped())
		if key == self._glassAtlasKey and self._glassAtlas is not None:
			return
		pixels = QSize(max(1, round(w * dpr)), max(1, round(h * dpr)))
		if self._glassAtlas is None or self._glassAtlas[2] != pixels:
			if self._glassAtlas is not None:
				painter.destroyCanvas(self._glassAtlas[0])
			canvas = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag(0))
			self._glassAtlas = (canvas, None, pixels)
		canvas = self._glassAtlas[0]
		self.beginCanvasPainting(canvas)
		painter.resetClipping()
		painter.resetTransform()
		painter.setGlobalAlpha(1.0)
		# An offscreen canvas has no device ratio: it is drawn in its own pixels. So the cards go in at device pixels
		# with a ratio of 1, which is the same sum the shader does in the window (it works in device pixels).
		W, H = pixels.width(), pixels.height()
		for x, y, cw, ch, radius, exponent, glass, _opacity, _clip in cards:
			x, y, cw, ch, radius = x * dpr, y * dpr, cw * dpr, ch * dpr, radius * dpr
			painter.setFillStyle(QCanvasImagePattern(self._glassSrcImage or self._accumImage, 0.0, 0.0, float(W), float(H)))
			setGlassUniforms(self.glassBrush, W, -H if self._skyFlipped() else H, x, y, cw, ch, radius, exponent, glass, 1.0)
			painter.setFillStyle(self.glassBrush)
			painter.fillRect(QRectF(x - 2, y - 2, cw + 4, ch + 4))
		self.endCanvasPainting()
		if self._glassAtlas[1] is None:
			self._glassAtlas = (canvas, painter.addImage(canvas, QCanvasPainter.ImageFlag.Premultiplied), pixels)
		self._glassAtlasKey = key
		self.glassRenders += len(cards)

	# -- the sky and the glass, kept ------------------------------------------------------------------------------

	_gcCanvas = None
	_gcImage = None
	_gcKey = None
	_gcPixels = QSize()
	#: True when `_gcImage` holds the sky and glass of the current frame: `paint` then draws that one picture.
	gcReady = False
	_trailVersion = 0

	def _composeCache(self, widget, painter):
		"""`[Sky] glass-cache` (`LEVITY_GLASS_CACHE=1`), for the shared widget (sky and items in one): the sky, stars and
		contrails drawn into a canvas of their own, only when the sky frame or the trails changed (the glass is not in it:
		drawing the shader into an offscreen canvas lost the cards at ratio 2). Every items frame repaints this widget whole, and each time ran the glass shader once per card (a
		whole-window frame is ~250 ms on the 2014 wall); now it draws the one kept picture."""
		self.gcReady = False
		if not self.o.get('glass-cache') or self.framebufferIsSky or self._accumImage is None:
			return
		w, h = self.width(), self.height()
		ratio = self.devicePixelRatioF()
		key = (self.frameId, self._trailVersion, w, h, ratio)
		pixels = QSize(max(1, round(w * ratio)), max(1, round(h * ratio)))
		if self._gcCanvas is None or pixels != self._gcPixels:
			if self._gcCanvas is not None:
				painter.destroyCanvas(self._gcCanvas)
			self._gcCanvas = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag.PreserveContents)
			self._gcPixels = pixels
			self._gcImage = None
			self._gcKey = None
		if key != self._gcKey:
			self.beginCanvasPainting(self._gcCanvas)
			painter.resetClipping()
			painter.resetTransform()
			painter.setGlobalAlpha(1.0)
			painter.scale(ratio, ratio)
			self.paintSky(painter, w, h)
			painter.resetTransform()
			self.endCanvasPainting()
			self._gcKey = key
		if self._gcImage is None:
			self._gcImage = painter.addImage(self._gcCanvas, QCanvasPainter.ImageFlag.Premultiplied)
		self.gcReady = True

	def _prePaint(self, widget, painter):
		self.widget = widget
		started = time.perf_counter()
		now = time.monotonic()
		# A sky that crawls: the shader's clock is a share of real time, so the drift is barely noticeable and the
		# noise does not churn.
		# From the wall clock, not from this start: every restart (each deploy) began at 0 and drew the same clouds in the
		# same places (Neal, 12-08). Now the sky keeps drifting through restarts and is different from day to day.
		self.clock = (time.time() - _CLOUD_EPOCH) * max(0.0, self.o['clouds-drift'])
		self._ensureCanvases(painter)
		self._groundImages(painter)
		# A repaint is not a new frame: every paint used to march the clouds again, so the layer rendered as fast as
		# anything repainted it. Until the next frame is due, put the kept picture through a cheap blit instead (a
		# prePaint that paints nothing makes Canvas Painter ask for another frame at once).
		if not self._fresh and now < self._nextFrame:
			self._blitKept(painter)
			return
		# With the sky process the clouds were drawn ahead of time: the picture is taken now, when the frame is due, so
		# this layer's GPU passes run in the same order as when it draws them itself. No picture yet: draw them here.
		frame, picture = self._procTake(), None
		if frame is None:
			frame = self._gpuTake()
		if frame is not None:
			picture = painter.addImage(frame)
		self._nextFrame = now + 1.0 / max(0.01, self.o['clouds-fps'])
		w, h = self._pixels.width(), self._pixels.height()
		rect = QRectF(0, 0, w, h)
		if self._scratchImage is None:
			self._scratchImage = painter.addImage(self._scratch)
			self._accumImage = painter.addImage(self._accum)
		# One opaque frame of ground plus clouds, then blended over the kept frames: a lerp, because the frame is opaque.
		self.beginCanvasPainting(self._scratch)
		painter.resetTransform()
		painter.setGlobalAlpha(1.0)
		if picture is not None:
			painter.drawImage(picture, rect)
		else:
			if self._ground is not None:
				painter.drawImage(self._ground[1], rect)
			if self.o.get('cloud-draw', True):
				self._setSky(w, h, 2)
				painter.setFillStyle(self.brush)
				painter.fillRect(rect)
		self.endCanvasPainting()
		self.beginCanvasPainting(self._accum)
		painter.resetTransform()
		painter.setGlobalAlpha(1.0 if self._fresh else max(0.05, min(1.0, self.o['clouds-accumulate'])))
		self._fresh = False
		painter.drawImage(self._scratchImage, rect)
		self.endCanvasPainting()
		# The picture the glass shader samples: the kept sky plus the stars (the stars are drawn on top of it, in
		# their own image, so a pane would otherwise show clouds through but no stars).
		self._composeGlassSource(painter, w, h)
		self._prepSeconds = time.perf_counter() - started
		self.frameId += 1
		self._composeSnapshot(painter)
		self._noteFrame(now)
		if picture is not None:
			self.procFrames += 1
			if self._procPicture is not None:
				painter.removeImage(self._procPicture)
			self._procPicture = picture
		if self._proc is not None and self._proc.ready:
			self._procAsk(self._proc)  # the next frame, drawn while this one is shown
		elif picture is not None and self._gpuWanted() and not self._gpuAheadPending:
			self._gpuAheadPending = True  # the next cloud frame, drawn in our own context shortly before it is due
			QTimer.singleShot(round(max(0.0, 0.8 / max(0.01, self.o['clouds-fps'])) * 1000), self._gpuPrepare)

	def _blitKept(self, painter):
		"""No new cloud frame: put the kept picture through a cheap blit (a prePaint that paints nothing makes Canvas
		Painter ask for another frame at once)."""
		w, h = self._pixels.width(), self._pixels.height()
		rect = QRectF(0, 0, w, h)
		if not self.o.get('cloud-draw', True):
			# Every blit is a whole offscreen GPU frame that the main thread waits on (`QRhi::endOffscreenFrame`,
			# 46% of its time on lev, 12-09), and a contrail tick or a glass card repaints the layer often. With no
			# clouds there is nothing to keep warm; checked offscreen: a prePaint that draws nothing does not loop.
			return
		if self._accumImage is not None:
			# Into the scratch canvas, which the next frame redraws whole: drawing the kept picture onto itself read
			# and wrote one texture in a pass (Qt warned on every repaint, and a merged frame repaints often).
			self.beginCanvasPainting(self._scratch)
			painter.resetTransform()
			painter.setGlobalAlpha(1.0)
			painter.drawImage(self._accumImage, rect)
			self.endCanvasPainting()

	# -- the cloud pass in an OpenGL context of our own (`cloudgpu.py`) ---------------------------------------------

	def _gpuWanted(self) -> bool:
		return bool(self.o.get('cloud-gpu')) and not self._gpuBroken and bool(self.o.get('cloud-draw', True))

	def _gpuGive(self, what):
		"""`what(cloudgpu)`, or None after one warning when the context is not there: the layer then draws as before."""
		from LevityDash.lib.ui.frontends.PySide import cloudgpu
		cloudgpu.enable()
		if not cloudgpu.available():
			self._gpuBroken = True
			log.warning('[Sky] cloud-gpu is on but there is no OpenGL 4.1 context here; the clouds are drawn in the window as before')
			return None
		return what(cloudgpu)

	def _gpuFrame(self, clock):
		"""One cloud frame over the ground, as a picture, with the shader's clock at `clock`; None when it cannot be drawn here."""
		if self._ground is None or self._groundQ is None:
			return None
		w, h = self._pixels.width(), self._pixels.height()
		before, self.clock = self.clock, clock
		try:
			data = self._skyData(w, h, 2)
		finally:
			self.clock = before
		image = self._gpuGive(lambda gpu: gpu.render(w, h, data, self._groundQ, self._ground[0]))
		if image is None and not self._gpuBroken:
			self._gpuBroken = True
			log.warning('the cloud pass on the GPU failed; the clouds are drawn in the window as before')
		return image

	def _gpuTake(self):
		"""The cloud frame for this paint: the one drawn ahead when it still fits (same size and ground, no big change of
		light since), otherwise drawn now."""
		if not self._gpuWanted():
			return None
		ahead, self._gpuAheadFrame = self._gpuAheadFrame, None
		key = (self._pixels.width(), self._pixels.height(), self._ground[0] if self._ground is not None else None)
		if ahead is not None and ahead[0] == key and not self._fresh:
			return ahead[1]
		return self._gpuFrame(self.clock)

	def _gpuPrepare(self):
		"""Draw the next cloud frame now, outside any paint, as it will be when it is due (the clock moved on to then)."""
		self._gpuAheadPending = False
		if not self._gpuWanted() or self._ground is None:
			return
		remaining = max(0.0, self._nextFrame - time.monotonic())
		clock = (time.time() + remaining - _CLOUD_EPOCH) * max(0.0, self.o['clouds-drift'])
		image = self._gpuFrame(clock)
		if image is not None:
			self._gpuAheadFrame = ((self._pixels.width(), self._pixels.height(), self._ground[0]), image)

	def _makeTrails(self):
		"""The contrails drawn in our own context, kept as one picture the layer blits until the next tick."""
		w, h = self.width(), self.height()
		if w < 1 or h < 1:
			return
		scale = max(0.1, min(1.0, self.o.get('contrail-scale', 0.5))) * self.devicePixelRatioF()
		segments = []
		for d1, d2, d3, d4, lineWidth, a, b in self._trailSegments(w, h):
			segments.append(((d1, d2, d3, d4), lineWidth / 2.0, (a[0], a[1], b[0], b[1])))
		image = self._gpuGive(lambda gpu: gpu.renderTrails(w, h, scale, segments))
		if image is None:
			self._gpuBroken = True
			return
		self._trailFrame, self._trailFrameNew = image, True

	def _paintTrailPicture(self, painter, w, h):
		if self._trailFrameNew:
			if self._trailImage is not None:
				painter.removeImage(self._trailImage)
				self._trailImage = None
			if self._trailFrame is not None:
				self._trailImage = painter.addImage(self._trailFrame)
			self._trailFrameNew = False
		if self._trailImage is not None:
			painter.drawImage(self._trailImage, QRectF(0, 0, w, h))

	# -- the cloud pass in a child process (`skyproc.py`) --------------------------------------------------------

	def _startProcess(self):
		try:
			from .skyproc import SkyProcess
			self._proc = SkyProcess(self._procFrame, self._procDied, str(SHADER))
			log.info('clouds: the cloud pass runs in a child process')
		except Exception as error:  # noqa: BLE001 - the sky draws its own clouds instead
			self._proc = None
			log.warning(f'sky process did not start ({error!r}); the clouds are drawn in this process')

	def _procFrame(self, image):
		if image is not None:
			self._procImage = image  # kept until the frame is due (`_procTake`); a repaint now would only blit

	def _procTake(self):
		"""The child's picture for this frame, or None (not ready, not back yet, or drawn for another window size)."""
		image, self._procImage = self._procImage, None
		if image is None or self._proc is None or not self._proc.ready:
			return None
		if image.width() != self._pixels.width() or image.height() != self._pixels.height():
			return None
		return image

	def _procDied(self):
		proc, self._proc = self._proc, None
		if proc is not None:
			proc.close()
			log.warning('the sky process stopped; the clouds are drawn in this process again')
		self._procImage = None
		self.update()

	def _procAsk(self, proc):
		"""Ask for the next frame, as it will be when it is due: the clock moved on by one interval."""
		if proc.stuck():
			self._procDied()
			return
		w, h = self._pixels.width(), self._pixels.height()
		if self._ground is None or self._groundQ is None:
			return
		ground = None
		if self._procGroundKey != self._ground[0]:
			ground = bytes(self._groundQ.constBits())[:w * h * 4]
		clock = self.clock
		self.clock = clock + max(0.0, self.o['clouds-drift']) / max(0.01, self.o['clouds-fps'])
		try:
			data = self._skyData(w, h, 2)
		finally:
			self.clock = clock
		if proc.request(w, h, data, ground) and ground is not None:
			self._procGroundKey = self._ground[0]

	frameId = 0
	procFrames = 0  # cloud frames drawn by the sky process
	_glassAt = 0.0
	_snap = None

	def _noteFrame(self, now):
		"""Tell the scene its glass cards should look at the sky again, every `glass-refresh` seconds at most."""
		if now < self._glassAt:
			return
		scene = self.view.scene()
		if scene is None or not getattr(scene, '_glassBorders', None):
			return
		self._glassAt = now + max(1.0, self.o.get('glass-refresh', 30.0))
		# `_composeSnapshot` ran for this frame; the picture's arrival (`_grabDone`) tells the scene.

	def drawsGlass(self, glass) -> bool:
		"""Whether this layer draws a card of this glass (liquid, with the shader built), so the view's border paints nothing."""
		return bool(self.o.get('gpu-glass')) and self.glassBrush is not None and glass is not None and glass.style == 'liquid'

	def _glassCards(self):
		"""(rect in this widget, radius, exponent, glass) of every liquid glass card the view shows, top to bottom."""
		scene = self.view.scene()
		cards = []
		for border in list(getattr(scene, '_glassBorders', ()) or ()):
			try:
				glass = border.glassFace() if hasattr(border, 'glassFace') else getattr(border, '_glass', None)
				if border.scene() is not scene or not border.isVisible() or not self.drawsGlass(glass) or not border._glassed():
					continue
				if hasattr(border, 'glassHeld') and border.glassHeld():
					continue  # its band is mid-step and the card carries its own face for the length of it
				local = border.path().boundingRect()
				rect = self.view.mapFromScene(border.mapToScene(local)).boundingRect()
				# A card scrolled out of a band (or anything that clips its children) is still visible to Qt, only
				# clipped: the view hides it, so this layer must too (Neal saw stray faces behind the band, 12-06).
				clip = QRectF(rect)
				parent = border.parentItem()
				while parent is not None:
					if parent.flags() & QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape:
						clip = clip.intersected(QRectF(self.view.mapFromScene(parent.mapToScene(parent.boundingRect())).boundingRect()))
					parent = parent.parentItem()
				if clip.width() < 1 or clip.height() < 1:
					continue
				scale = self.view.transform().m11() * border.sceneTransform().m11()
				radius = border.radius_px(local) * scale
				# Opacity of the card and everything above it: a card fading out takes its glass with it.
				cards.append((rect.x(), rect.y(), rect.width(), rect.height(), radius, 4.0 if border.corners == 'squircle' else 2.0, glass, border.effectiveOpacity(), clip))
			except RuntimeError:
				continue
		cards.sort(key=lambda c: (c[1], c[0]))
		return cards

	def _checkGlass(self):
		"""Cards move, appear and hide without this layer hearing of it: compare twice a second and repaint the cards
		that changed. The area is the cards that came or went, not the window: a whole-window frame of this layer is
		~250 ms on the wall, a few cards is a fraction of that."""
		rects = tuple((c[0], c[1], c[2], c[3], round(c[4], 1), c[5], c[6].key(), round(c[7], 2), c[8].getRect()) for c in self._glassCards())
		if rects == self._glassRects:
			return
		before = {r[:4] for r in self._glassRects}
		after = {r[:4] for r in rects}
		self._glassRects = rects
		changed = before ^ after or after or before
		area = QRectF()
		for x, y, w, h in changed:
			area = area.united(QRectF(x, y, w, h))
		if self.widget is None or area.isEmpty():
			self.update()
		else:
			self.widget.update(area.toAlignedRect().adjusted(-2, -2, 2, 2))

	def _skyFlipped(self) -> bool:
		"""Whether the kept sky picture is stored bottom up (an offscreen canvas on OpenGL; not on Metal or D3D), so the
		glass shader, which reads the raw texture, must flip it."""
		try:
			rhi = self.rhi()
			return bool(rhi.isYUpInFramebuffer()) if rhi is not None else False
		except Exception:
			return False

	GRID = 20
	GRID_MAJOR = 100

	def paintGrid(self, painter, w, h) -> None:
		"""A white rule over the sky: the glass bends it, so a bevel can be judged against a straight line."""
		painter.save()
		painter.resetTransform()
		painter.setFillStyle(QColor(255, 255, 255, 150))
		for x in range(0, int(w), self.GRID):
			painter.fillRect(QRectF(x, 0, 1, h))
		for y in range(0, int(h), self.GRID):
			painter.fillRect(QRectF(0, y, w, 1))
		painter.setFillStyle(QColor(255, 255, 255, 230))
		for x in range(0, int(w), self.GRID_MAJOR):
			painter.fillRect(QRectF(x, 0, 2, h))
		for y in range(0, int(h), self.GRID_MAJOR):
			painter.fillRect(QRectF(0, y, w, 2))
		painter.restore()

	def applyGrid(self, ground, scale: float = 1.0) -> None:
		"""Draw the same rule into the ground the glass cards sample, so the bevel bends the lines, not just the sky."""
		if not self.o.get('grid'):
			return
		step = max(1, round(self.GRID * scale))
		major = max(step, round(self.GRID_MAJOR * scale))
		ground[:, ::step, :] = ground[:, ::step, :] * 0.4 + 0.6
		ground[::step, :, :] = ground[::step, :, :] * 0.4 + 0.6
		ground[:, ::major, :] = 0.98
		ground[::major, :, :] = 0.98

	def _composeGlassSource(self, painter, w, h) -> None:
		"""The picture glass reads: the kept sky plus the stars, which are drawn after it.

		The shader samples one texture, and the stars live in their own image drawn on top of the accumulated sky, so
		without this a pane looked through the clouds but not through the stars.
		"""
		if self._glassSrc is None or self._accumImage is None:
			return
		# The GPU glass looks at a new sky only every `glass-refresh` seconds, like the CPU faces: it lags the
		# clouds a little, and the layer does no extra pass on the frames between (Neal 12-08, the fans).
		# A refresh is blended in over a few cloud frames (alpha 0.4 each), so the glass drifts to the new sky
		# instead of jumping.
		now = time.monotonic()
		first = self._glassSrcImage is None
		passes = getattr(self, '_glassSrcPasses', 0)
		if not first and passes <= 0:
			if now < getattr(self, '_glassSrcAt', 0.0):
				return
			self._glassSrcAt = now + max(1.0, self.o.get('glass-refresh', 300.0))
			passes = 4
		self._glassSrcPasses = 0 if first else passes - 1
		alpha = 1.0 if first else 0.4
		if self._glassSrcImage is None:
			self._glassSrcImage = painter.addImage(self._glassSrc)
		self._glassSrcGen += 1  # each kept card face is drawn again from the new picture (`_renderGlassCache`)
		rect = QRectF(0, 0, w, h)
		self.beginCanvasPainting(self._glassSrc)
		painter.resetTransform()
		painter.setGlobalAlpha(alpha)
		painter.drawImage(self._accumImage, rect)
		if self._stars is not None:
			# The source canvas is at cloud resolution, so a one-pixel star would be averaged away: drawing the
			# stars twice keeps their light after the downscale (a canvas painter has no blend mode to ask for).
			painter.drawImage(self._stars[1], rect)
			painter.drawImage(self._stars[1], rect)
		self.endCanvasPainting()

	def paintGlass(self, painter, w, h, scale=1.0):
		"""Each liquid glass card's face, from the kept sky picture (the image pattern is the shader's `tex`)."""
		if self._accumImage is None:
			return
		cards = self._glassCards()
		if cards and not getattr(self, '_glassLogged', False):
			self._glassLogged = True
			scene = self.view.scene()
			borders = getattr(scene, '_glassBorders', None) if scene is not None else None
			log.warning(f'glass: brush={self.glassBrush is not None} borders={None if borders is None else len(borders)} cards={len(cards or [])}')
		if not cards:
			return
		if self._glassAtlas is not None and self._glassAtlas[1] is not None and scale == 1.0 and self.o.get('glass-card-cache', True):
			# The kept picture (`_renderGlassCache`), shown through each card's clip: no shader in a frame.
			image = self._glassAtlas[1]
			painter.save()
			painter.resetTransform()
			for card in cards:
				painter.setClipRect(card[8])
				painter.setGlobalAlpha(max(0.0, min(1.0, card[7])))
				painter.drawImage(image, QRectF(0, 0, w, h))
			painter.resetClipping()
			painter.restore()
			return
		painter.save()
		painter.resetTransform()
		if scale != 1.0:  # an offscreen canvas of device pixels (`_composeCache`): card rectangles are in the widget's logical ones
			painter.scale(scale, scale)
		for x, y, cw, ch, radius, exponent, glass, opacity, clip in cards:
			painter.setClipRect(clip)
			painter.setGlobalAlpha(max(0.0, min(1.0, opacity)))
			painter.setFillStyle(QCanvasImagePattern(self._glassSrcImage or self._accumImage, 0.0, 0.0, float(w), float(h)))
			setGlassUniforms(self.glassBrush, w, -h if self._skyFlipped() else h, x, y, cw, ch, radius, exponent, glass, self.devicePixelRatioF())
			painter.setFillStyle(self.glassBrush)
			painter.fillRect(QRectF(x - 1, y - 1, cw + 2, ch + 2))
		painter.resetClipping()  # Canvas Painter's clip outlives restore()
		painter.restore()

	#: Whether the widget's framebuffer holds only the sky. False when the widget also draws the items: `snapshot`
	#: then reads back the sky's own composed canvas instead, or frost glass would refract the cards.
	framebufferIsSky = True
	_composed = None
	_composedPixels = QSize()

	def _composeSnapshot(self, painter) -> None:
		"""Draw the whole sky (clouds, stars, contrails) into a canvas of its own at device resolution, for `snapshot`.
		Only when a glass card wants it (or none has a picture yet), and only on a new frame.

		Always this way, also when the framebuffer is only the sky: `grabFramebuffer` there was a synchronous GPU
		read-back on the GUI thread, 2.2 s cold and ~170 ms warm on the 2014 wall, and every glass face built after a
		band step waited on it. This read-back is asynchronous (`_requestGrab`), so the GUI thread never waits."""
		scene = self.view.scene()
		if scene is None or time.monotonic() < self._glassAt:
			return
		if self._grabbed is not None and not getattr(scene, '_glassBorders', None):
			return
		ratio = self.devicePixelRatioF()
		pixels = QSize(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)))
		if self._composed is None or pixels != self._composedPixels:
			if self._composed is not None:
				painter.destroyCanvas(self._composed)
			self._composed = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag.PreserveContents)
			self._composedPixels = pixels
		self.beginCanvasPainting(self._composed)
		painter.resetClipping()
		painter.resetTransform()
		painter.setGlobalAlpha(1.0)
		painter.scale(ratio, ratio)
		self.paintSky(painter, self.width(), self.height())
		painter.resetTransform()
		self.endCanvasPainting()
		self._composedFrame = self.frameId
		# The read-back is asynchronous and must not run inside a paint: ask for it as soon as the frame is done.
		if not self._grabPending:
			self._grabPending = True
			QTimer.singleShot(0, self._requestGrab)

	_composedFrame = -1
	_grabPending = False
	_grabbed = None

	def _requestGrab(self):
		try:
			try:
				self.widget.grabCanvas(self._composed, self, self._grabDone)
			except TypeError:  # Qt 6.11 takes (canvas, callback); 6.12 added the receiver
				self.widget.grabCanvas(self._composed, self._grabDone)
			self.widget.update()  # the read-back completes in the next frame, so make sure there is one
		except Exception as error:  # noqa: BLE001 - glass falls back to the plain ground
			self._grabPending = False
			if not getattr(self, '_grabWarned', False):  # it was a debug line, so lev ran without clouds in its glass for days
				self._grabWarned = True
				log.warning(f'sky read-back failed, glass faces will have no clouds: {error!r}')

	def _grabDone(self, image):
		self._grabPending = False
		if image is None or image.isNull():
			return
		self._grabbed = _owned(image)
		self._snap = None
		scene = self.view.scene()
		if scene is not None and getattr(scene, '_glassBorders', None):
			scene.skyChanged()  # the cards look at this picture now

	def snapshot(self, width, height):
		"""The sky as it is drawn now (ground, clouds, stars, contrails) as a QImage of `width` x `height`, or None before the first frame.
		Kept until the next read-back lands: it is never read synchronously, since that is a GPU stall on the GUI thread."""
		if self._accumImage is None or self.frameId == 0:
			return None
		key = (id(self._grabbed), width, height)
		if self._snap is not None and self._snap[0] == key:
			return self._snap[1]
		try:
			# The sky's own composed canvas, read back asynchronously (`_composeSnapshot`); None until the first arrives.
			image = self._grabbed
		except Exception as error:  # noqa: BLE001 - glass falls back to the plain ground
			log.debug(f'snapshot: {error!r}')
			return None
		if image is None or image.isNull():
			return None
		image = _owned(image)
		if image.width() != width or image.height() != height:
			image = image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
		self._snap = (key, image)
		return image

	def paintSky(self, painter, w, h):
		"""The kept clouds over the ground, the stars, the contrails and the dev grid, at `w` x `h` logical pixels."""
		if self._accumImage is None:
			return
		painter.drawImage(self._accumImage, QRectF(0, 0, w, h))
		if self._stars is not None:
			painter.drawImage(self._stars[1], QRectF(0, 0, w, h))
		if self.o.get('contrails') and self._gpuWanted():
			self._paintTrailPicture(painter, w, h)  # drawn in our own context at the trail tick (`_makeTrails`)
		elif self.o.get('contrails'):
			try:
				self.paintContrails(painter, w, h)
			except Exception as error:  # noqa: BLE001 - a bad path must not take the sky down
				log.debug(f'contrails: {error!r}')
		if self.o.get('grid'):
			self.paintGrid(painter, w, h)

	def paintGlassFaces(self, painter, w, h):
		"""`paintGlass` when `[Sky] gpu-glass` is on and the shader is built; a failure there never takes the sky down."""
		if self.glassBrush is None or not self.o.get('gpu-glass'):
			return
		try:
			self.paintGlass(painter, w, h)
		except Exception as error:  # noqa: BLE001 - glass must not take the sky down
			log.debug(f'glass: {error!r}')
			if not getattr(self, '_glassWarned', False):
				self._glassWarned = True
				log.warning(f'glass face failed: {error!r}')

	def noteFramePainted(self, started):
		self.frameSeconds = (self.frameSeconds + [getattr(self, '_prepSeconds', 0.0) + time.perf_counter() - started])[-120:]

	# -- contrails ----------------------------------------------------------------------------------------------

	def _toWindow(self, bearing, distanceNm, altitude, w, h):
		"""A point `distanceNm` along `bearing` from you, at `altitude` km, to widget pixels: scaled into the window so
		`contrail-reach` km lands at the edge, centred on the point straight overhead."""
		span = self.o['clouds-span']
		k = (span * 0.5) / max(1.0, self.o['contrail-reach'])
		rel = math.radians(bearing - self.facing)
		d = distanceNm * 1.852 * k
		x, z = d * math.sin(rel), d * math.cos(rel)
		_, up = self._view()
		u = x / span
		v = z * up[2] / span  # the centre of the view is the point overhead, so its own height drops out
		return u * h + 0.5 * w, -v * h + 0.5 * h

	def paintContrails(self, painter, w, h):
		painter.save()
		painter.setLineCap(QCanvasPainter.LineCap.Butt)
		for d1, d2, d3, d4, lineWidth, a, b in self._trailSegments(w, h):
			self.brush.setData1(QVector4D(*d1))
			self.brush.setData2(QVector4D(*d2))
			self.brush.setData3(QVector4D(*d3))
			self.brush.setData4(QVector4D(*d4))
			painter.setLineWidth(lineWidth)
			painter.setStrokeStyle(self.brush)
			painter.beginPath()
			painter.moveTo(*a)
			painter.lineTo(*b)
			painter.stroke()
		painter.restore()

	def _trailSegments(self, w, h):
		"""Every contrail segment to draw, oldest aircraft first: `(data1, data2, data3, data4, line width, a, b)`, the
		shader's four vec4 (mode 1) as tuples, the stroke's width in pixels and its two ends. The brush path strokes them
		(`paintContrails`); the GPU path (`cloudgpu.renderTrails`) draws the same list, so the two cannot disagree."""
		from LevityDash.lib.airframes import airframe, persistence
		from LevityDash.lib.plugins.builtin.Aircraft import decodePath
		now = time.monotonic()
		pack = lambda p: min(4095, max(0, round(p[0] + 1024))) * 4096 + min(4095, max(0, round(p[1] + 1024)))
		k = (self.o['clouds-span'] * 0.5) / max(1.0, self.o['contrail-reach'])
		wind = self._windSpeed()
		windRad = self._windAngle()
		toward = math.radians(self._windRelative())
		# The trail drifts downwind as the clouds do (`WINDV * 0.03` km/s in the shader), scaled into the window by
		# the same `k` as the aircraft positions. Without `k` the trail drifted 16 times too fast against the plane
		# laying it (40 km reach), so it bent into a curve behind the plane and raced off the screen (Neal, 12-06).
		drift = 0.03 * (0.3 + wind) * self.o['contrail-drift'] * k
		dx, dz = math.sin(toward) * drift, math.cos(toward) * drift
		for plane in self.planes:
			altitudeFt = _number(plane.get('altitude')) or 0.0
			altitude = altitudeFt * 0.0003048
			# Upper-air weather (lib/upperair.py) sets how long this trail lasts and how fluffy it is; a flight's own
			# altitude picks its level, and its type and heading nudge the humidity so flights are not twins.
			# Without the data (offline, not yet fetched) `contrail-humidity` stands in, crisp and fixed.
			jitter = (hash((str(plane.get('type') or ''), round((_number(plane.get('heading')) or 0.0) / 15.0))) % 2001) / 1000.0 - 1.0
			trail = upperair.look(self.air, altitude * 1000.0, jitter)
			if trail is None:
				trail = upperair.Look(min(upperair.MAX_LIFE, persistence(altitude, self.o['contrail-humidity'])), 0.3, 1.0)
			life, fluff, spreadBy = trail.life, trail.fluff, trail.spread
			if life <= 0 or altitude < 6.0:
				continue
			span_m, engines = airframe(str(plane.get('type') or ''), str(plane.get('category') or ''))
			since = now - plane['seen']
			points = [(age + since, bearing, dist) for age, bearing, dist in decodePath(plane['path'])]
			if not points:
				continue
			# Extend to where the aircraft is now, from its heading and speed.
			heading, knots = _number(plane.get('heading')), _number(plane.get('speed'))
			newest = points[-1]
			pixels = []
			for age, bearing, dist in points:
				px = self._toWindow(bearing, dist, altitude, w, h)
				# Drift since that point was laid down (screen y is down, the shader's z is up).
				pixels.append((age, (px[0] + dx * age / self.o['clouds-span'] * h, px[1] - dz * age / self.o['clouds-span'] * h)))
			if heading is not None and knots:
				ahead = knots * 0.000514 * newest[0] * k  # km in the window
				rel = math.radians(heading - self.facing)
				_, up = self._view()
				hx, hy = pixels[-1][1]
				pixels.append((0.0, (hx + ahead * math.sin(rel) / self.o['clouds-span'] * h, hy - ahead * math.cos(rel) * up[2] / self.o['clouds-span'] * h)))
			for (ageB, b), (ageA, a) in zip(pixels, pixels[1:]):
				if ageA >= life or abs(a[0] - b[0]) + abs(a[1] - b[1]) < 0.5:
					continue
				ageB = min(ageB, life)
				d1 = (w, h, min(4095, round(ageA)) * 4096 + min(4095, round(ageB)), self._viewCode(min(13.5, max(7.0, altitude))))
				d2 = (math.radians(((self.sunAz - self.facing) + 180.0) % 360.0 - 180.0), math.radians(self.inputs.get('sun') or 0.0), windRad,
					min(upperair.MAX_LIFE, round(life)) * 10000 + round(fluff * 9) * 1000 + min(9, max(0, round((spreadBy - 0.6) / 0.3))) * 100
					+ min(90, round(min(3.0, wind * self.o['contrail-drift']) * 30)))
				packed, (low, mid, high, storm) = self._types(1)
				d3 = (low, mid, high, storm)
				d4 = (packed + 1000 * min(engines, 8) + 10000 * round(span_m), pack(a), pack(b), self.clock)
				width = (span_m / 1000 * 0.4 + 0.00035 * ageB + 7.0 * spreadBy * (1.0 + 0.5 * fluff) * (0.002 + 0.0011 * ageB ** 0.72 + 0.00012 * max(ageB - 40, 0))) / self.o['clouds-span'] * h
				yield d1, d2, d3, d4, max(6.0, width * 2.0 + 4.0), a, b


class CloudSkyLayer(QCanvasPainterWidget):
	"""The sky alone, under the (transparent, input-only) QPainter view: a `QCanvasPainterWidget` around a `CloudSky`."""

	def __init__(self, view, parent=None):
		super().__init__(parent)
		self.sky = CloudSky(view, self)
		self.sky.widget = self
		self.view = view
		self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
		self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

	def bind(self):
		self.sky.bind()

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self.sky.resized()

	def prePaint(self, painter):
		self.sky.prePaint(self, painter)

	def paint(self, painter):
		started = time.perf_counter()
		if self.sky._accumImage is None:
			return
		w, h = self.width(), self.height()
		self.sky.paintSky(painter, w, h)
		self.sky.paintGlassFaces(painter, w, h)
		self.sky.noteFramePainted(started)
