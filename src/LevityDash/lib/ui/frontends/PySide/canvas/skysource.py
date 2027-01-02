"""What the cloud sky drivers have in common, with no Canvas Painter in it: the `[Sky]` settings, the forecast and the sun
as numbers (`cloudTypes`, `sunPlace`, `facingDegrees`), and `SkySource`, which reads the inputs and aircraft, works out the
shader's four vec4 for a cloud frame (`_skyData`) and the contrail segments (`_trailSegments`).

`CloudSky` (`cloudsky.py`, a Canvas Painter component) and `CloudSkyDriver` (`skydriver.py`, the widget-free sky drawn by
the own GL context into the scene's background) both build on it. Nothing here imports `PySide6.QtCanvasPainter`.
"""
import math
import os
import time
import zlib
from datetime import datetime, timezone

from PySide6.QtCore import QObject, QTimer

from LevityDash.lib import atmosphere, upperair
from LevityDash.lib.ui.frontends.PySide import qtLogger

log = qtLogger.getChild('Clouds')

#: Cloud types per layer, in the order the shader numbers them.
LOW = ('cumulus', 'stratocumulus', 'stratus', 'cumulonimbus')
MID = ('altocumulus', 'altostratus')
HIGH = ('cirrus', 'cirrostratus', 'cirrocumulus')

#: The shader's coverage field crosses its threshold late: a 33% forecast reads as almost clear, so the cover
#: is lifted by this power before it reaches the shader (0 -> 0, 1 -> 1, 0.33 -> 0.6).
COVER_GAIN = 0.45

DEFAULTS = {
	'clouds-fps': 0.1, 'clouds-step': 0.2, 'clouds-drift': 0.01, 'clouds-clear': 0.15, 'clouds-scale': 0.2, 'clouds-span': 5.0, 'clouds-tilt': 25.0, 'clouds-wisp': 1.3,
	'clouds-accumulate': 0.3, 'contrail-reach': 40.0, 'contrail-humidity': 0.6, 'contrail-drift': 1.0, 'contrail-fps': 1.5, 'contrail-size': 1.7, 'contrail-variety': 1.0, 'glass-refresh': 300.0,
	'cloud-side': False,  # wgpu engine only: look at the clouds from the side, upright towards the horizon, with cumulus, storms, stratocumulus and altocumulus built as heaps (dearer)
	'cloud-side-tilt': 50.0,  # `cloud-side` only: degrees the view leans from straight up towards the horizon it faces (stands in for clouds-tilt)
	'cloud-side-span': 7.0,  # `cloud-side` only: km of sky across the screen height (stands in for clouds-span; at most 9.9)
	'cloud-light-cache': False,  # bake the layers' light into a small volume and read it in the march (rhi backend; much cheaper per frame)
	'cloud-noise-tile': False,  # read the value noise from the baked noise tile too (needs the light cache; a GPU may prefer the fetch to the hashes, llvmpipe does not)
	'cloud-realism': 0.0,  # 0..1, needs the light cache: silver-lined edges, glowing interiors, sky occlusion (no air shafts yet: a screen-space pass is planned)
	'cloud-atmosphere': 0.0,  # 0..1: light the sky, clouds and contrails from a physical atmosphere (a low sun reddens, clouds stay lit from below after sunset; see lib/atmosphere.py). 0 = the old hand-tuned colours exactly
	'cloud-realism-parts': 'all',  # which parts of `cloud-realism` run: all, none, a list of parts to keep (`silver, orders`) or `all, -neighbour` to drop some (see REALISM_PARTS)
	'cloud-fluid': 0.0,  # 0..1, wgpu with `cloud-side` only: a periodic 3D texture from a small fluid simulation shapes the density at cloud edges (torn, wispy rims) and the high sheet's fibres; 0 = off, the picture as before
	'cloud-grain': True,  # the per-frame dither against banding (with the light cache); off saves nothing much but is the old look
	'cloud-halo': True,  # sun disc, glow, 22 degree halo and lens ghosts (the full-sky pass only: the service draws clouds over the app's own sky)
	'cloud-wisps': True,  # the torn wispy edges and veils of cumulus (clouds-wisp sets how much); off draws none
	'cloud-self-shadow': True,  # realism's near-field self-shadow: the dearest part of it (needs cloud-realism)
	'contrail-budget': 0.04,  # `cloud-gpu` only: the share of the GUI thread the contrail repaints may take; a slower repaint spaces the trail frames out
	'contrail-body-mb': 64.0,  # `cloud-gpu` only: megabytes of cached trail bodies at device size; past it the least recently drawn go (their trails are drawn whole by the head picture)
	'contrail-gpu': 0.06,  # `cloud-gpu` only: the share of the GPU's time trail frames may take; a slower frame spaces the next ones out (at most 2.5 s)
	'contrail-scale': 1.0,  # `cloud-gpu` only: the trail picture's size as a share of the window (times the display's pixel ratio); trails are a few pixels thin, so keep it 1
	'cloud-gpu-delay': 20.0,  # `cloud-gpu` only: seconds after the board is shown before the context is made and the first frame drawn (0: at once)
	'cloud-gpu-max': 1280.0,  # `cloud-gpu` only: the longer side of a cloud frame in pixels, whatever the window and `clouds-scale` say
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
#: Contrail segments overlap by this many km at each joint and cross-fade (`clouds.frag` `CT_E`).
CROSSFADE = 0.15
#: A trail's own kilometre is this share of a window kilometre: the window is scaled for the clouds (1-3 km up) and a trail is ~10 km up, so it is
#: drawn at 1/4 the size (`clouds.frag` `CT_DIST`). A fresh trail is then 1-2 px wide, a minute-old one ~4, a spread band tens.
CONTRAIL_DIST = 0.25


def ctWidth(age: float, spread: float = 1.0) -> float:
	"""Half-width scale of a trail's plume in km, `age` seconds after the aircraft (`clouds.frag` `ctWidth`, the same formula). `spread` above 1.1
	(only supersaturated air, `upperair.look`) lets it widen into a band; below that it stays a thin line however long it lasts."""
	return 0.004 + 0.0022 * age ** 0.72 * min(spread, 1.0) + max(spread - 1.1, 0.0) * 0.001 * age ** 0.9

#: How far one trail's size and look may stray from the common one at `contrail-variety` 1 (a share either way): each aircraft draws its own number from its name, once.
TRAIL_SIZE_SPREAD = 0.3
TRAIL_LIFE_SPREAD = 0.3


class TrailClass:
	"""A kind of contrail, so that trails differ at a glance and not by a few percent: how long it lasts (`life` times, at least `floor` seconds), how it
	disperses (`spread`: None keeps what the air says, else a range of the band's width; `fluff` added: ragged edges), how big it is drawn, whether the
	twin lines of a two-engine aircraft are shown apart (`twin`: the wingspan the shader sees is multiplied, since a real pair is a few metres apart,
	under a pixel from this far away) and whether it breaks up into pieces (`patchy`: the share of its segments left out)."""
	__slots__ = ('name', 'weight', 'life', 'floor', 'spread', 'fluff', 'size', 'twin', 'patchy')

	def __init__(self, name, weight, life=1.0, floor=0.0, spread=None, fluff=0.0, size=1.0, twin=1.0, patchy=0.0):
		self.name, self.weight, self.life, self.floor, self.spread, self.fluff, self.size, self.twin, self.patchy = name, weight, life, floor, spread, fluff, size, twin, patchy


#: What the aircraft of a sky are, by weight: mostly crisp short streaks and steady thin lines, some patchy ones that break up, long ones that outlast the rest,
#: and rarely one that spreads into a wide band (Neal 12-13: big spread trails are liked but rare).
TRAIL_CLASSES = (
	TrailClass('crisp', 0.24, life=0.45, floor=70.0, spread=(0.7, 0.9), fluff=-0.15, size=0.9, twin=3.0),
	TrailClass('steady', 0.31, life=1.0, floor=260.0, spread=(0.9, 1.0), size=1.1, twin=2.6),
	TrailClass('patchy', 0.20, life=1.1, floor=300.0, spread=(0.9, 1.2), fluff=0.35, size=1.15, patchy=0.34),
	TrailClass('long', 0.18, life=2.4, floor=700.0, spread=(1.0, 1.15), fluff=0.1, size=1.3, twin=2.0),
	TrailClass('spreading', 0.07, life=1.8, floor=600.0, spread=(1.9, 3.0), fluff=0.3, size=1.1),
)


def trailClass(key) -> TrailClass:
	"""The kind of trail this aircraft lays, fixed by its name."""
	r = (trailSeed(key, 'class') + 1.0) / 2.0 * sum(c.weight for c in TRAIL_CLASSES)
	for c in TRAIL_CLASSES:
		r -= c.weight
		if r <= 0.0:
			return c
	return TRAIL_CLASSES[-1]


def trailSeed(key, salt: str = '') -> float:
	"""A number in -1..1 that belongs to this aircraft (and `salt`, another dimension of it): the same at every frame and in every run, unlike `hash()`."""
	return (zlib.crc32(f'{key}|{salt}'.encode()) % 20001) / 10000.0 - 1.0

#: Aircraft slots read for contrails.
SLOTS = 10
SLOT_FIELDS = ('path', 'type', 'category', 'altitude', 'heading', 'speed', 'callsign')


#: The parts of `cloud-realism` that `cloud-realism-parts` switches, and the bit of each in the shader's `DIS_` flags (data3.w = storm + 2 * bits that are OFF).
REALISM_PARTS = {'silver': 1, 'orders': 2, 'neighbour': 4, 'sky-occlusion': 8, 'bounce': 16, 'relief': 32}
#: The same flags for the other switches (`cloud-self-shadow`, `cloud-grain`, `cloud-halo`).
DIS_SELF, DIS_GRAIN, DIS_HALO = 64, 128, 256
_PART_ALIASES = {'glow': 'orders', 'interior-glow': 'orders', 'scattering': 'orders', 'neighbours': 'neighbour', 'neighbor': 'neighbour', 'occlusion': 'sky-occlusion', 'sky': 'sky-occlusion',
                 'ground-bounce': 'bounce', 'back-lit': 'relief', 'backlit': 'relief', 'silver-lining': 'silver'}


def parseRealismParts(text) -> tuple[set, list]:
	"""`(parts that run, unknown words)` from `cloud-realism-parts`: a comma list read left to right, starting from all the parts when the list
	begins with `all` or a `-part`, from none when it begins with `none` or a part. `all` and `none` set the whole set, `part` adds it, `-part` removes it.
	So `all` (the default) is every part, `silver, orders` only those two, `all, -neighbour, -bounce` all but two, `none` plain `cloud-realism` without any of them."""
	words = [w.strip().lower() for w in str(text if text is not None else 'all').replace(';', ',').split(',') if w.strip()]
	if not words:
		return set(REALISM_PARTS), []
	current = set(REALISM_PARTS) if words[0] == 'all' or words[0].startswith('-') else set()
	unknown = []
	for word in words:
		if word == 'all':
			current = set(REALISM_PARTS)
		elif word == 'none':
			current = set()
		else:
			name = word[1:].strip() if word.startswith('-') else word
			name = _PART_ALIASES.get(name, name)
			if name not in REALISM_PARTS:
				unknown.append(word)
			elif word.startswith('-'):
				current.discard(name)
			else:
				current.add(name)
	return current, unknown


def partsOff(values) -> int:
	"""The shader's flags F of what is switched OFF (0 at the defaults), from the settings `values` (`settings()`): data3.w = storm + 2 F."""
	running, _ = parseRealismParts(values.get('cloud-realism-parts', 'all'))
	off = sum(bit for name, bit in REALISM_PARTS.items() if name not in running)
	if not _flag(values.get('cloud-self-shadow'), True):
		off += DIS_SELF
	if not _flag(values.get('cloud-grain'), True):
		off += DIS_GRAIN
	if not _flag(values.get('cloud-halo'), True):
		off += DIS_HALO
	return off


def _config():
	from LevityDash.lib.config import userConfig
	return userConfig


def _flag(text, default=False) -> bool:
	if text is None:
		return default
	return str(text).strip().lower() in ('1', 'true', 'yes', 'on')


def _sideView(values: dict, config) -> None:
	"""`[Sky] cloud-side`: puts the side view's camera into `values`, if it is on and the wgpu engine runs (the Qt shader has only the straight-up look)."""
	from LevityDash.lib.ui.frontends.PySide.canvas import skywire
	names = ('sky-engine', 'cloud-side')
	options = skywire.engineOptions({name: config.get('Sky', name, fallback=None) for name in names})
	values['clouds-tilt'] = max(0.0, min(80.0, values['clouds-tilt']))
	values['cloud-side'] = options['cloud-side'] and options['sky-engine'] == 'wgpu'
	if options['cloud-side'] and not values['cloud-side']:
		log.warning('[Sky] cloud-side needs sky-engine = wgpu; keeping the usual view')
	if values['cloud-side']:
		values['clouds-tilt'] = -max(20.0, min(75.0, values['cloud-side-tilt']))  # negative: the horizon is below the picture, not above it
		values['clouds-span'] = max(2.0, min(9.9, values['cloud-side-span']))
		values['cloud-light-cache'] = True  # the heaps read their noise from the tile that is baked with it, for half the cost


def settings() -> dict:
	values = dict(DEFAULTS)
	try:
		config = _config()
		for name, default in DEFAULTS.items():
			if isinstance(default, (bool, str)):
				continue  # switches and words are read below; `gpu-glass = true` used to warn that true is not a number
			raw = config.get('Sky', name, fallback=None)
			if raw not in (None, ''):
				try:
					values[name] = float(raw)
				except ValueError:
					log.warning(f'[Sky] {name} = {raw!r} is not a number; using {default}')
		values['contrails'] = _flag(os.environ.get('LEVITY_CONTRAILS') or config.get('Sky', 'contrails', fallback=None), True)
		for name, variable in (('cloud-grain', 'LEVITY_CLOUD_GRAIN'), ('cloud-halo', 'LEVITY_CLOUD_HALO'), ('cloud-wisps', 'LEVITY_CLOUD_WISPS'), ('cloud-self-shadow', 'LEVITY_CLOUD_SELF_SHADOW')):
			values[name] = _flag(os.environ.get(variable) or config.get('Sky', name, fallback=None), True)
		values['cloud-realism-parts'] = str(os.environ.get('LEVITY_CLOUD_REALISM_PARTS') or config.get('Sky', 'cloud-realism-parts', fallback=None) or 'all')
		for word in parseRealismParts(values['cloud-realism-parts'])[1]:
			log.warning(f"[Sky] cloud-realism-parts: {word!r} is not a part ({', '.join(REALISM_PARTS)}); ignored")
		values['grid'] = _flag(config.get('Sky', 'grid', fallback=None), False)
		values['glass-cache'] = _flag(os.environ.get('LEVITY_GLASS_CACHE') or config.get('Sky', 'glass-cache', fallback=None), False)
		# The cloud pass drawn by a child process, handed back as a picture (`skyproc.py`): the main thread no longer waits for it.
		values['sky-process'] = _flag(os.environ.get('LEVITY_SKY_PROCESS') or config.get('Sky', 'sky-process', fallback=None), False)
		if values['sky-process']:
			log.warning('[Sky] sky-process is deprecated: its child froze the board when the frontend still had a widget syncing. Use cloud-gpu = true with cloud-gpu-host = service (skyservice.py)')
		# `cloud-draw = false` keeps this layer (ground, stars, contrails, glass) but marches no clouds: no raymarch cost.
		values['cloud-draw'] = _flag(os.environ.get('LEVITY_CLOUD_DRAW') or config.get('Sky', 'cloud-draw', fallback=None), True)
		values['cloud-light-cache'] = _flag(os.environ.get('LEVITY_CLOUD_LIGHT_CACHE') or config.get('Sky', 'cloud-light-cache', fallback=None), False)
		values['cloud-noise-tile'] = _flag(os.environ.get('LEVITY_CLOUD_NOISE_TILE') or config.get('Sky', 'cloud-noise-tile', fallback=None), False)
		if os.environ.get('LEVITY_CLOUD_REALISM'):
			values['cloud-realism'] = float(os.environ['LEVITY_CLOUD_REALISM'])
		if os.environ.get('LEVITY_CLOUD_ATMOSPHERE'):
			values['cloud-atmosphere'] = float(os.environ['LEVITY_CLOUD_ATMOSPHERE'])

		if os.environ.get('LEVITY_CLOUD_FLUID'):
			values['cloud-fluid'] = float(os.environ['LEVITY_CLOUD_FLUID'])
		_sideView(values, config)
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
	# Which engine the render thread of `cloud-gpu` runs: `rhi` (Canvas Painter on a QRhi of its own, the proven brush path) or `gl` (cloudgpu.py's own GL 4.1 context).
	try:
		values['cloud-gpu-backend'] = str(os.environ.get('LEVITY_CLOUD_GPU_BACKEND') or _config().get('Sky', 'cloud-gpu-backend', fallback=None) or 'rhi').strip().lower()
	except Exception:  # noqa: BLE001 - no config
		values['cloud-gpu-backend'] = str(os.environ.get('LEVITY_CLOUD_GPU_BACKEND') or 'rhi').strip().lower()
	# Where that engine runs: in a render thread of this process (`thread`) or in the sky service process (`service`, default), which
	# keeps its compiled engine and its sky across restarts of the display (`skyservice.py`).
	try:
		values['cloud-gpu-host'] = str(os.environ.get('LEVITY_CLOUD_GPU_HOST') or _config().get('Sky', 'cloud-gpu-host', fallback=None) or 'service').strip().lower()
	except Exception:  # noqa: BLE001 - no config
		values['cloud-gpu-host'] = str(os.environ.get('LEVITY_CLOUD_GPU_HOST') or 'service').strip().lower()
	if values['cloud-gpu']:
		if values['sky-process']:
			log.warning('[Sky] sky-process is deprecated (the froze-the-board child of 12-09) and is ignored with cloud-gpu; use cloud-gpu-host = service')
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


#: The sky's clock starts here (2026-01-01 UTC), so `clock` is a share of the seconds since, whatever the process start.
_CLOUD_EPOCH = 1767225600.0


def _smooth01(x: float) -> float:
	x = max(0.0, min(1.0, x))
	return x * x * (3 - 2 * x)


#: A remembered trail point older than this (upperair.MAX_LIFE plus a margin) is forgotten: it is past any trail's life.
TRACK_KEEP = upperair.MAX_LIFE + 60.0
#: Nautical miles between the newest fix of a track and the next one beyond which it is another aircraft (a reused callsign), not the same one.
TRACK_JUMP = 40.0
#: Most tracks remembered at once, live and ghost: past it the ones heard longest ago go (a busy sky leaves a ghost behind every plane that passes, and
#: each is walked at every trail frame).
MAX_TRACKS = 36


def _polarGap(a, b) -> float:
	"""Nautical miles between two (bearing, distance) places."""
	return math.sqrt(max(0.0, a[1] ** 2 + b[1] ** 2 - 2.0 * a[1] * b[1] * math.cos(math.radians(a[0] - b[0]))))


class TrailTrack:
	"""One aircraft's path as this display remembers it, on its own clock.

	The Aircraft plugin republishes the whole path at every poll, as ages in whole seconds from the moment it published, decimated to 40 points
	in a phase that shifts with every fix. Read afresh each time, the same bit of air had a different birth and a different shape at each poll
	(the display notices a new path up to five seconds late, `_readAircraft`), so a cached body of the trail never matched the next path and was drawn
	again, and dropped for a moment while it was. Here the first path is taken whole and then only its newest fix is added at each poll, with a time
	on this display's clock that is never revised: a point keeps its `t` (and so the birth the noise runs on) for as long as it is remembered.

	`key` is the aircraft (callsign, or the slot when it has none), so a trail keeps its identity when planes are re-ranked into other slots. `points` is
	`[(t, bearing, distance)]`, oldest first; `chain` is the points thinned so that no two are closer than the strokes' overlap, thinned once as they come
	(not afresh at each frame), so that which points a trail is drawn through does not change as the oldest ones age out."""
	__slots__ = ('key', 'row', 'points', 'chain', 'path', 'chainKey', 'chainT', 'heard', 'life', 'headFix', 'headShown', 'headOffset', 'headT')

	def __init__(self, key):
		self.key, self.row, self.points, self.chain, self.path = key, None, [], [], None
		self.headFix, self.headShown, self.headOffset, self.headT = None, None, (0.0, 0.0), 0.0  # the head's smoothing (`SkySource._smoothHead`)
		self.chainKey, self.chainT, self.heard, self.life = None, None, 0.0, None  # `life`: seconds its trail lasts, once `_trailGroups` has worked it out

	def ingest(self, row: dict, now: float) -> None:
		"""Take a published row (`path`, `seen` and the rest) in; the same path twice adds nothing."""
		from LevityDash.lib.plugins.builtin.Aircraft import decodePath
		path = str(row.get('path') or '')
		if not path:
			return
		self.row = row
		self.heard = now
		if path == self.path:
			return
		self.path = path
		seen = row.get('seen', now)
		decoded = [(seen - age, bearing, distance) for age, bearing, distance in decodePath(path)]
		if not decoded:
			return
		newest = decoded[-1]
		if not self.points or _polarGap(self.points[-1][1:], newest[1:]) > TRACK_JUMP or newest[0] < self.points[0][0]:
			self.points, self.chain, self.chainT = sorted(decoded), [], None  # the first sight of it (or another aircraft under the same name)
		elif newest[0] > self.points[-1][0] + 1.0 and newest[1:] != self.points[-1][1:]:
			self.points.append((min(newest[0], now), newest[1], newest[2]))
		cut = now - TRACK_KEEP
		while len(self.points) > 2 and self.points[0][0] < cut:
			self.points.pop(0)

	def thin(self, key, place, minimum: float) -> None:
		"""Keep `chain` up to date: a point joins it when its on-screen place (`place(point)`, undrifted pixels) is `minimum` px from the chain's last point.
		`key` names the geometry (window, view): a new one starts the chain again."""
		if key != self.chainKey:
			self.chainKey, self.chain, self.chainT = key, [], None
		floor = self.points[0][0] if self.points else 0.0
		while self.chain and self.chain[0][0] < floor:
			self.chain.pop(0)
		for point in self.points:
			if self.chainT is not None and point[0] <= self.chainT:
				continue
			if not self.chain:
				self.chain.append(point)
			else:
				a, b = place(self.chain[-1]), place(point)
				if math.hypot(a[0] - b[0], a[1] - b[1]) >= minimum:
					self.chain.append(point)
			self.chainT = point[0]


class TrailGroup:
	"""One aircraft's contrail: its segments (`SkySource._trailSegments` tuples, oldest first), the birth of each one's older end on the trails' noise
	clock (seconds; what the shader's noise runs on, so a bit of trail keeps its birth as it ages) and `drift`, how far the air carries the trail
	on screen per second (px, x right and y down). `cut` is the birth where a cached body ends and the head begins (the older end of the segment
	after the last one that can still change shape), or None while the trail is too short to have a body; `live` is False for a trail whose
	aircraft is no longer reported (it fades out at its newer end, `SkySource._trailGroups`)."""
	__slots__ = ('key', 'drift', 'segments', 'births', 'cut', 'live')

	def __init__(self, key, drift, segments, births, cut=None, live=True):
		self.key, self.drift, self.segments, self.births, self.cut, self.live = key, drift, segments, births, cut, live

	def indexOf(self, cut: float, tolerance: float = 0.75):
		"""The index of the segment whose older end was born at `cut` (a cached body ended there), or None when no segment starts there any more."""
		for i, birth in enumerate(self.births):
			if abs(birth - cut) <= tolerance:
				return i
		return None


class SkySource(QObject):
	"""What both sky drivers share: the forecast and aircraft inputs, the sun and wind, the shader's four vec4 for a cloud
	frame (`_skyData`) and the contrail segments (`_trailSegments`). It owns no picture and no widget: `CloudSky` draws
	into a Canvas Painter widget, `CloudSkyDriver` into the scene's background through the own GL context."""

	def __init__(self, view, parent=None):
		super().__init__(parent)
		self.view = view
		self.o = settings()
		self._fresh = True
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
		self._tracks = {}  # aircraft key -> TrailTrack: what each aircraft's trail is made of, kept while it is reported and after (`_trailGroups`)
		self._origin = time.monotonic()  # the zero of the trails' noise clock (see `_trailGroups`)
		self.frameSeconds = []
		# Contrails move every frame while there are any: the cloud frame (one every ten seconds) moved them in jumps.
		self._trailTimer = QTimer(self)
		self._trailTimer.setInterval(max(20, round(1000 / max(1.0, self.o.get('contrail-fps', 15.0)))))
		# Upper-air weather for the contrails: asked for once an hour on a thread, never in a frame.
		self._airTimer = QTimer(self)
		self._airTimer.setInterval(3600 * 1000)
		self._airTimer.timeout.connect(self.refreshAir)
		self._inputsTimer = QTimer(self)
		self._inputsTimer.setInterval(5000)
		self._inputsTimer.timeout.connect(self.readInputs)

	paintsBackground = False  # True for the widget-free driver, which `LevityScene.drawBackground` asks to paint the sky
	_trailFrame = None  # QImage: the contrails drawn by `cloudgpu.renderTrails`
	_trailFrameNew = False

	def _trailsShown(self) -> bool:
		return self._trailFrame is not None

	def update(self):
		"""Something the picture depends on changed (a frame is due): the subclass repaints."""

	def _trailsEnded(self):
		"""The last plane left: its picture of trails is dropped."""
		self.update()

	_timingTimer = None

	def _startTimingLog(self):
		"""`LEVITY_FRAME_LOG` or `LEVITY_CLOUD_GPU_LOG=1`: once a minute the average own-context render and readback milliseconds of
		each kind of pass (cloud frame, trails) since the last line, so a display can be measured without code. At WARNING with
		`LEVITY_CLOUD_GPU_LOG=1` (a display that logs only warnings sees it), at INFO with `LEVITY_FRAME_LOG` alone."""
		if self._timingTimer is not None or not (os.environ.get('LEVITY_FRAME_LOG') or os.environ.get('LEVITY_CLOUD_GPU_LOG', '').lower() in ('1', 'true', 'yes', 'on')):
			return
		self._timingTimer = QTimer(self)
		self._timingTimer.setInterval(60_000)
		self._timingTimer.timeout.connect(self._logTimings)
		self._timingTimer.start()

	def _logTimings(self):
		from LevityDash.lib.ui.frontends.PySide import cloudgpu
		report = cloudgpu.timingReport()
		if report:
			(log.warning if os.environ.get('LEVITY_CLOUD_GPU_LOG', '').lower() in ('1', 'true', 'yes', 'on') else log.info)('cloud gpu, last minute: ' + ', '.join(f'{name} {avg:.1f} ms avg over {calls}' for name, (avg, calls) in sorted(report.items())))

	def _trailTick(self):
		raise NotImplementedError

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
				elif name in ('low', 'mid', 'high') and abs(coverShare(number) - coverShare(self.inputs.get(name, number))) > 0.25:
					# The forecast turned a lot cloudier (or clearer): blending 30% of it into the kept sky every ten seconds
					# takes minutes to show it, so the next frame is drawn whole.
					self._fresh = True
					self.update()
				self.inputs[name] = number
		forced = os.environ.get('LEVITY_SKY_FORCE_COVER', '').strip()
		if forced and not getattr(self, '_warnedForce', False):
			self._warnedForce = True
			log.warning(f'LEVITY_SKY_FORCE_COVER={forced}: the sky ignores the forecast cloud cover (a test aid; unset it for the real sky)')
		if forced:  # a test aid: 'low,mid,high' as shares (0.6,0.2,0.3), so a clear day can still be benchmarked under cloud
			try:
				for name, share in zip(('low', 'mid', 'high'), (float(v) for v in forced.split(','))):
					self.inputs[name] = share
			except ValueError:
				log.warning(f'LEVITY_SKY_FORCE_COVER={forced!r} is not low,mid,high as numbers; ignored')
		if (az := sunAzimuth()) is not None:
			self.sunAz = az
		self._readAircraft()

	def _skyIsOff(self) -> bool:
		"""The dashboard has no sky (root `sky: false`): nothing about the aircraft is read, tracked or built. The driver knows its scene."""
		return False

	def _readAircraft(self):
		if self._skyIsOff():
			self.planes = ()
			self._tracks.clear()
			self._pathSeen.clear()
			if self._trailTimer.isActive():
				self._trailTimer.stop()
			return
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
			row['slot'] = n
			row['key'] = str(row.get('callsign') or '').strip() or n  # who it is, not where it is ranked: slots are reshuffled as planes come and go
			planes.append(row)
		self.planes = planes
		if planes and self.o.get('contrails'):
			if not self._trailTimer.isActive():
				self._trailTimer.start()
		elif self._trailTimer.isActive():
			self._trailTimer.stop()
			if self._trailsShown():
				self._trailFrame, self._trailFrameNew = None, True  # the last picture of trails goes away with the last plane
				self._trailsEnded()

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

	def _tilt(self):
		"""Degrees the view leans from the zenith. Negative is the side view (`cloud-side`): it leans the other way, so the horizon it faces is below
		the picture and clouds stand upright; the shader's z then points away from that horizon (`_ahead`)."""
		return max(-80.0, min(80.0, self.o['clouds-tilt']))

	def _ahead(self):
		"""Which way along the shader's z the board faces: 1, or -1 in the side view."""
		return -1.0 if self._tilt() < 0.0 else 1.0

	def _view(self):
		tilt = math.radians(self._tilt())
		return (0.0, math.cos(tilt), math.sin(tilt)), (0.0, -math.sin(tilt), math.cos(tilt))

	def _viewCode(self, altitude=None, span=None):
		code = round((self.o['clouds-span'] if span is None else span) * 10) * 1000 + self._tilt() + 100
		if altitude is not None:
			code += round(altitude * 10) * 100000
		return code

	def _types(self, mode):
		i = self.inputs
		low, mid, high = (shaderCover(i[k]) for k in ('low', 'mid', 'high'))
		# The side view's types go by the forecast's own shares: the lift above would call a 30% sky stratocumulus and never show whole cumulus in it.
		shares = (coverShare(i[k]) for k in ('low', 'mid', 'high')) if _flag(self.o.get('cloud-side')) else (low, mid, high)
		lowType, midType, highType, storm = cloudTypes(*shares, i.get('code'))
		return lowType + 4 * midType + 8 * highType + 100 * mode, (low, mid, high, storm)

	def _windRelative(self):
		"""Where the wind blows to, in degrees clockwise from the way the view faces (the forecast gives where from)."""
		return ((self.inputs.get('windDirection') or 0.0) + 180.0 - self.facing) % 360.0

	def _atmosphere(self) -> float:
		"""`[Sky] cloud-atmosphere`, 0..1 (rides on the wind angle: `atmosphere.packWind`)."""
		try:
			return max(0.0, min(1.0, float(self.o.get('cloud-atmosphere') or 0.0)))
		except (TypeError, ValueError):
			return 0.0

	def _windAngle(self):
		"""The shader's wind angle: its clouds move against `WINDV = (cos, sin)` in (x right, z up the screen)."""
		return self._ahead() * math.radians(-90.0 - self._windRelative())

	def _sunAngle(self):
		"""The shader's sun azimuth: from its +z towards +x (right). In the side view +z is behind the board, so it is counted from the other side."""
		angle = math.radians(((self.sunAz - self.facing) + 180.0) % 360.0 - 180.0)
		return angle if self._ahead() > 0.0 else math.pi - angle

	def _fluidTurns(self, mode=2) -> float:
		"""`cloud-fluid` as the shader reads it: whole units of 4 added to the wind speed in data2.w (the speed is at most 3), strength x 10 of them (`clouds.frag`
		header, `FLUID`). 0 unless the side view is on and the frame is a sky frame (modes 0 and 2; contrail strokes pack data2.w another way); data2.z is not used
		(`cloud-atmosphere` keeps whole turns there)."""
		if mode not in (0, 2) or not _flag(self.o.get('cloud-side')):
			return 0.0
		try:
			return 4.0 * round(max(0.0, min(1.0, float(self.o.get('cloud-fluid') or 0.0))) * 10)
		except (TypeError, ValueError):
			return 0.0

	def _windSpeed(self):
		return max(0.0, min(3.0, (self.inputs.get('windSpeed') or 0.0) / 12.0))

	def _skyData(self, w, h, mode=2):
		"""The shader's four vec4 slots for a cloud frame, as tuples (the child process takes them as they are)."""
		packed, (low, mid, high, storm) = self._types(mode)
		sunAz = self._sunAngle()
		sunEl = math.radians(self.inputs.get('sun') or 0.0)
		wind = atmosphere.packWind(self._windAngle(), self._atmosphere())
		clear = max(0.0, min(0.49, self.o.get('clouds-clear', 0.0)))
		# The window closes as the sky fills: a hole in an overcast deck reads as a void (Neal, 12-06). Full
		# window up to half cover, none at 90%, judged on the thickest layer.
		clear *= 1.0 - _smooth01((max(low, mid, high) - 0.5) / 0.4)
		view = self._viewCode()
		if mode in (0, 2) and _flag(self.o.get('cloud-light-cache')):
			flags = 1 + 4 * round(max(0.0, min(1.0, float(self.o.get('cloud-realism') or 0.0))) * 10)
			if _flag(self.o.get('cloud-noise-tile')):
				flags += 64  # skydraw.FLAG_NOISE_TILE (that module needs Canvas Painter, this one must not)
			view += 100000 * flags  # the light cache, see skydraw.lightRequest
		off = partsOff(self.o) if mode in (0, 2) else 0
		if off:
			storm += 2.0 * off  # the shader's DIS_ flags above the storm (clouds.frag header); zero at the defaults, which leaves the frame data as it was
		wisp = self.o['clouds-wisp'] if _flag(self.o.get('cloud-wisps'), True) else 0.0
		return ((w, h, wisp, view), (sunAz, sunEl, wind, self._windSpeed() + self._fluidTurns(mode)),
		        (low, mid, high, storm), (packed, clear, clear * 0.6, self.clock))

	def _toWindow(self, bearing, distanceNm, altitude, w, h):
		"""A point `distanceNm` along `bearing` from you, at `altitude` km, to widget pixels: scaled into the window so
		`contrail-reach` km lands at the edge, centred on the point straight overhead."""
		span = self.o['clouds-span']
		k = (span * 0.5) / max(1.0, self.o['contrail-reach'])
		rel = math.radians(bearing - self.facing)
		d = distanceNm * 1.852 * k
		x, z = d * math.sin(rel), d * math.cos(rel) * self._ahead()
		_, up = self._view()
		u = x / span
		v = z * up[2] / span  # the centre of the view is the point overhead, so its own height drops out
		return u * h + 0.5 * w, -v * h + 0.5 * h

	def _trailSegments(self, w, h):
		"""Every contrail segment to draw, oldest aircraft first: `(data1, data2, data3, data4, line width, a, b)`, the
		shader's four vec4 (mode 1) as tuples, the stroke's width in pixels and its two ends. The brush path strokes them
		(`paintContrails`); the GPU path (`cloudgpu.renderTrails`) draws the same list, so the two cannot disagree."""
		for group in self._trailGroups(w, h):
			yield from group.segments

	#: A trail whose aircraft has not been reported for this many seconds is no longer being laid: its newer end fades out instead of stopping.
	GHOST_AFTER = 20.0
	#: The extrapolation from the newest fix to where the aircraft is now stops at this many seconds past it (a feed that has gone quiet).
	EXTRAPOLATE_MAX = 90.0

	def _updateTracks(self, now):
		"""Feed `self.planes` into the per-aircraft tracks; forget those that are past any trail's life. Returns the tracks in the order they were first seen."""
		taken = set()
		for index, plane in enumerate(self.planes):
			key = plane.get('key', plane.get('slot', index))
			if key in taken:
				key = f'{key}#{plane.get("slot", index)}'
			taken.add(key)
			track = self._tracks.get(key)
			if track is None:
				track = self._tracks[key] = TrailTrack(key)
			track.ingest(plane, now)
		# A track whose aircraft is gone is forgotten when its trail has run out (its own life, once known; the longest any lasts before that), not
		# kept for the longest life of all: with a busy sky that was dozens of ghosts walked at every frame.
		for key in [k for k, t in self._tracks.items() if not t.points or (k not in taken and now - t.points[-1][0] > min(TRACK_KEEP, (t.life or TRACK_KEEP) + 5.0))]:
			del self._tracks[key]
		if len(self._tracks) > MAX_TRACKS:
			for key in sorted((k for k in self._tracks if k not in taken), key=lambda k: self._tracks[k].heard)[:len(self._tracks) - MAX_TRACKS]:
				del self._tracks[key]
		return list(self._tracks.values())

	#: Seconds a trail's head takes to settle onto a new fix of its aircraft (the guess from the last fix is never quite right, and drew a hop at each poll).
	HEAD_SETTLE = 6.0

	def _smoothHead(self, track, end, now, driftX, driftY):
		"""The head of a trail, `end` (age, px), without the hop when the aircraft's next fix lands: the head was extrapolated from the last fix, and at the next one it
		is put where the aircraft really is. Instead of drawing that jump, the difference at the moment the fix arrives is carried and fades out over `HEAD_SETTLE` seconds."""
		fix = track.points[-1][0]
		x, y = end[2]
		if track.headFix is not None and fix != track.headFix and track.headShown is not None:
			dt = now - track.headT
			# where the head was last drawn, carried on by the air's drift since
			sx, sy = track.headShown[0] + driftX * dt, track.headShown[1] + driftY * dt
			ox, oy = sx - x, sy - y
			track.headOffset = (ox, oy) if math.hypot(ox, oy) < 80.0 else (0.0, 0.0)  # (further than that is another aircraft, not a correction)
		elif track.headT:
			k = math.exp(-max(0.0, now - track.headT) / self.HEAD_SETTLE)
			track.headOffset = (track.headOffset[0] * k, track.headOffset[1] * k)
		track.headFix = fix
		shown = (x + track.headOffset[0], y + track.headOffset[1])
		track.headShown, track.headT = shown, now
		return (end[0], end[1], shown)

	def _trailGroups(self, w, h):
		"""The same segments grouped by aircraft: `TrailGroup`s, each with the birth (seconds on the trails' noise clock) of every segment's older end
		and the speed the trail's air drifts at on screen. A trail is a rigid shape that slides: what a cache of it needs to know (`skydriver`).

		The points a trail is drawn through come from the aircraft's `TrailTrack`, not from the path string of this poll: they and their births stay
		put from one frame to the next, and a trail stays after its aircraft is gone from the slots (`GHOST_AFTER`), fading out at its newer end as it
		does at its older one: a trail has a soft end wherever it ends (`soft`, the per-end opacity `data3.w` carries)."""
		from LevityDash.lib.airframes import airframe, persistence, spreadFrom
		now = time.monotonic()
		tracks = self._updateTracks(now)
		pack = lambda p: min(4095, max(0, round(p[0] + 1024))) * 4096 + min(4095, max(0, round(p[1] + 1024)))
		k = (self.o['clouds-span'] * 0.5) / max(1.0, self.o['contrail-reach'])
		wind = self._windSpeed()
		windRad = atmosphere.packWind(self._windAngle(), self._atmosphere())
		toward = math.radians(self._windRelative())
		# The trail drifts downwind as the clouds do (`WINDV * 0.03` km/s in the shader), scaled into the window by
		# the same `k` as the aircraft positions. Without `k` the trail drifted 16 times too fast against the plane
		# laying it (40 km reach), so it bent into a curve behind the plane and raced off the screen (Neal, 12-06).
		# (And at CONTRAIL_DIST of it: a trail ten kilometres up crosses the sky a quarter as fast as a cloud at three.)
		drift = 0.03 * (0.3 + wind) * self.o['contrail-drift'] * k * CONTRAIL_DIST
		dx, dz = math.sin(toward) * drift, math.cos(toward) * drift * self._ahead()
		noiseNow = now - self._origin
		span = self.o['clouds-span']
		# The strokes overlap each other by CROSSFADE km at each joint and the shader fades one out as the next fades in (`clouds.frag`,
		# `contrail`): a butt-capped stroke leaves a gap on the outside of a bend and a doubled wedge on the inside, which drew as a tick
		# at every joint. So a segment is never shorter than twice that, and its stroke runs CROSSFADE past each joint (the trail's own
		# two ends stay as they are: `data3.w` flags them).
		baseSize = max(0.3, float(self.o.get('contrail-size', 1.0)))
		variety = max(0.0, min(1.0, float(self.o.get('contrail-variety', 1.0))))
		widest = baseSize * (1.0 + TRAIL_SIZE_SPREAD * variety) * (1.0 + 0.3 * variety)  # the biggest a trail is drawn: the chain's points are thinned for that, so any trail's strokes overlap
		ext = CROSSFADE / span * h * CONTRAIL_DIST * widest
		geometry = (w, h, span, self.o['contrail-reach'], round(self.facing, 2), self.o.get('clouds-tilt'), baseSize, variety)
		packedTypes, (low, mid, high, storm) = self._types(1)  # the same for every segment of the frame
		# `_toWindow` with the frame's constants worked out once (it ran per point per frame, its view matrix and all).
		_, up = self._view()
		scaleK, upz, facing, cx, cy = k * 1.852, self._ahead() * up[2] / span, self.facing, 0.5 * w, 0.5 * h

		def toWindow(bearing, distanceNm):
			rel = math.radians(bearing - facing)
			d = distanceNm * scaleK
			return d * math.sin(rel) / span * h + cx, -(d * math.cos(rel) * upz) * h + cy

		for track in tracks:
			plane = track.row
			if plane is None or not track.points:
				continue
			altitudeFt = _number(plane.get('altitude')) or 0.0
			altitude = altitudeFt * 0.0003048
			# Upper-air weather (lib/upperair.py) sets how long this trail lasts and how fluffy it is; a flight's own
			# altitude picks its level, and its type and heading nudge the humidity so flights are not twins.
			# Without the data (offline, not yet fetched) `contrail-humidity` stands in, crisp and fixed.
			# (Its own number counts most: the type and heading alone made every airliner on a heading the same trail.)
			jitter = max(-1.0, min(1.0, 0.35 * (zlib.crc32(f'{plane.get("type") or ""}|{round((_number(plane.get("heading")) or 0.0) / 15.0)}'.encode()) % 2001 / 1000.0 - 1.0)
			                       + 1.3 * variety * trailSeed(track.key, 'humidity')))
			trail = upperair.look(self.air, altitude * 1000.0, jitter)
			if trail is None:
				trail = upperair.Look(min(upperair.MAX_LIFE, persistence(altitude, self.o['contrail-humidity'])), 0.3, spreadFrom(self.o['contrail-humidity']))
			life, fluff, spreadBy = trail.life, trail.fluff, trail.spread
			kind = trailClass(track.key)
			if life > 0:
				life = min(upperair.MAX_LIFE, max(life * (1.0 + (kind.life - 1.0) * variety), kind.floor * variety)) * (1.0 + TRAIL_LIFE_SPREAD * variety * trailSeed(track.key, 'life'))
				life = min(upperair.MAX_LIFE, life)
			fluff = max(0.0, min(1.0, fluff + (kind.fluff + 0.2 * trailSeed(track.key, 'fluff')) * variety))
			if kind.spread is not None:
				lo, hi = kind.spread
				spreadBy = spreadBy + (lo + (hi - lo) * (trailSeed(track.key, 'spread') + 1.0) / 2.0 - spreadBy) * variety
			# This trail's size: the window's span is what the shader sizes a trail by (`CTK`), so a bigger trail is a smaller span in its own view code.
			sizeT = baseSize * (1.0 + (kind.size - 1.0) * variety) * (1.0 + TRAIL_SIZE_SPREAD * variety * trailSeed(track.key, 'size'))
			span10 = max(10, round(span * 10.0 / sizeT))
			dist = CONTRAIL_DIST * span * 10.0 / span10  # the share of a window kilometre a trail kilometre is, as the shader will have it
			trailExt = CROSSFADE / span * h * dist
			track.life = life
			if life <= 0 or altitude < 6.0:
				continue
			span_m, engines = airframe(str(plane.get('type') or ''), str(plane.get('category') or ''))
			if engines >= 2:
				span_m *= 1.0 + (kind.twin - 1.0) * variety  # (the shader's twin lines sit a share of the wingspan apart)
			track.thin(geometry, lambda p: toWindow(p[1], p[2]), 2.0 * ext)
			if not track.chain:
				continue
			ghost = now - track.heard > self.GHOST_AFTER

			def place(point):
				"""(t, age, px) of a remembered point: where it is now, with the drift since it was laid down (screen y is down, the shader's z is up)."""
				age = max(0.0, now - point[0])
				x, y = toWindow(point[1], point[2])
				return point[0], age, (x + dx * age / span * h, y - dz * age / span * h)

			newest = track.points[-1]
			pixels = [place(p) for p in track.chain]
			end = place(newest)
			heading, knots = _number(plane.get('heading')), _number(plane.get('speed'))
			if not ghost and heading is not None and knots:
				# Extend to where the aircraft is now, from its heading and speed.
				ahead = knots * 0.000514 * min(end[1], self.EXTRAPOLATE_MAX) * k  # km in the window
				rel = math.radians(heading - self.facing)
				_, up = self._view()
				hx, hy = end[2]
				end = (end[0], 0.0, (hx + ahead * math.sin(rel) / span * h, hy - ahead * math.cos(rel) * self._ahead() * up[2] / span * h))
			if not ghost:
				end = self._smoothHead(track, end, now, dx / span * h, -dz / span * h)
			spreadQ = 0.6 + 0.3 * min(9, max(0, round((spreadBy - 0.6) / 0.3)))  # what the shader is told
			# A trail with no stroke anywhere near the window is not built at all (the driver would drop it: it draws nothing). Nearest a stroke can reach
			# is its widest, at the end of its life.
			reach = 2.0 * (span_m / 1000 * 0.4 + 0.00035 * life + 3.4 * ctWidth(life, spreadQ)) / span * h * dist + 4.0 + 2.0 * trailExt
			xs, ys = [p[2][0] for p in pixels] + [end[2][0]], [p[2][1] for p in pixels] + [end[2][1]]
			if max(xs) < -reach or min(xs) > w + reach or max(ys) < -reach or min(ys) > h + reach:
				continue
			kept = pixels
			if len(kept) > 1 and math.hypot(end[2][0] - kept[-1][2][0], end[2][1] - kept[-1][2][1]) < 2.0 * trailExt:
				kept = kept[:-1]
			kept = kept + [end]
			cutT = track.chain[-2][0] if len(track.chain) >= 3 else None
			pairs = [(b, a) for b, a in zip(kept, kept[1:]) if a[1] < life and abs(a[2][0] - b[2][0]) + abs(a[2][1] - b[2][1]) >= 0.5]
			if kind.patchy and variety > 0.0 and len(pairs) > 4:
				# Patches: a few segments of its middle left out. The neighbours fade towards the gap over the cross-fade, so the pieces have soft ends. A segment's
				# birth does not change as the trail ages, so the same ones are always left out, and the one a body is cut at is always kept.
				kept2, last = [], True
				for i, pair in enumerate(pairs):
					edge = i == 0 or i >= len(pairs) - 2 or (cutT is not None and abs(pair[0][0] - cutT) < 1e-6)
					gap = not edge and last and (zlib.crc32(f'{track.key}|gap|{round(pair[0][0] - self._origin)}'.encode()) % 100) < kind.patchy * variety * 100
					last = not gap
					if not gap:
						kept2.append(pair)
				pairs = kept2
			group = TrailGroup(track.key, (dx / span * h, -dz / span * h), [], [], None, not ghost)
			# Soft ends. The oldest remembered point (the path is only kept so long, and a trail begins where the aircraft was first seen) and, for a trail
			# whose aircraft has gone, the newest, fade over `fadeFor` seconds of trail instead of ending on an edge; a trail that runs out of life first
			# is already faded to nothing there.
			oldest, youngest = now - track.chain[0][0], max(0.0, now - newest[0])
			fadeFor = min(150.0, max(15.0, 0.35 * (oldest - youngest)))
			soft = lambda age: ((_smooth01((oldest - age) / fadeFor) if oldest < life else 1.0) * (_smooth01((age - youngest) / fadeFor) if ghost else 1.0))
			for index, ((tB, ageB, b), (tA, ageA, a)) in enumerate(pairs):
				birth = tB - self._origin
				if cutT is not None and group.cut is None and abs(tB - cutT) < 1e-6:
					group.cut = birth
				trueB = ageB
				ageB = min(ageB, life)
				length = math.hypot(a[0] - b[0], a[1] - b[1])
				ux, uy = (a[0] - b[0]) / length, (a[1] - b[1]) / length  # towards the newer end
				head, tail = index == len(pairs) - 1, index == 0
				slope = (ageB - ageA) / length  # seconds per pixel, older towards b
				trueSlope = (trueB - ageA) / length
				if not head:
					a = (a[0] + ux * trailExt, a[1] + uy * trailExt)
					ageA = max(0.0, ageA - slope * trailExt)
				if not tail:
					b = (b[0] - ux * trailExt, b[1] - uy * trailExt)
					ageB = ageB + slope * trailExt
					trueB = trueB + trueSlope * trailExt
				d1 = (w, h, min(4095, round(ageA)) * 4096 + min(4095, round(ageB)), self._viewCode(min(13.5, max(7.0, altitude)), span10 / 10.0))
				d2 = (self._sunAngle(), math.radians(self.inputs.get('sun') or 0.0), windRad,
					min(upperair.MAX_LIFE, round(life)) * 10000 + round(fluff * 9) * 1000 + min(9, max(0, round((spreadBy - 0.6) / 0.3))) * 100
					+ min(90, round(min(3.0, wind * self.o['contrail-drift']) * 30)))
				packed = packedTypes
				fadeA, fadeB = round((1.0 - soft(ageA)) * 100), round((1.0 - soft(trueB)) * 100)  # how much opacity each end gives up, in hundredths
				d3 = (low, mid, high, storm + 2.0 * (int(head) + 2 * int(tail)) + 16.0 * (101 * fadeA + fadeB))
				d4 = (packed + 1000 * min(engines, 8) + 10000 * round(span_m), pack(a), pack(b), noiseNow)
				width = (span_m / 1000 * 0.4 + 0.00035 * ageB + 3.4 * ctWidth(ageB, spreadQ)) / span * h * dist  # half width: the plume's reach (clouds.frag ctWidth)
				group.segments.append((d1, d2, d3, d4, max(6.0, width * 2.0 + 4.0), a, b))
				group.births.append(birth)
			if group.segments:
				yield group
