"""`type: map`: a weather map in the dashboard's own colours.

```yaml
- type: map
  layer: radar                # radar | temperature | wind | clouds | none
  zoom: 7                     # 1 world .. 16 street; radar data stops at 7 and is stretched past that
  lat: 40.7                   # the centre; both left out: [Location] from the config
  lon: -74.0
  basemap: auto               # auto | dark | light | none; auto follows the theme's background
  scheme: darksky             # darksky | apple | neon | classic: the rain and temperature colours
  borders: 1                  # how strongly coasts, borders and rivers stand out, 0 to 3
  picker: true                # buttons, top right, to switch layer: true for all four, or a list of layers
  labels: true                # place names over the data
  opacity: 0.9                # of the data layer; left out: 0.92 for radar, 0.74 for the fields
  animate: true               # radar: loop the last two hours; false shows the latest picture
  speed: 600                  # radar: milliseconds a frame shows (the newest one stays three times as long)
  smooth: flow                # radar: off | fade | flow; pictures between the 10 minute frames (flow moves the rain)
  smooth-steps: 7             # radar: how many pictures between two frames
  refresh: 300                # radar: seconds between asking for new pictures
  marker: true                # a dot where [Location] is
  legend: true                # the colour scale, bottom left
  stamp: true                 # the layer's name and time, top left
  range: [0, 20]              # wind (m/s) and temperature (°C): the ends of the scale; temperature follows [Comfort] when left out
  tiles: https://example.org/{z}/{x}/{y}.png   # your own base map (XYZ), in place of the built-in one
```

`radar` is RainViewer's composite of national weather radars: the service paints its own colours, so each colour is
read back as an echo strength (`palette.rainviewerIntensity`) and drawn again in an Oklch palette that belongs to the
dashboard. `temperature`, `wind` and `clouds` come from one Open-Meteo request for a coarse grid of points over the view
(about 70, asked again every half hour), smoothed with a spline into a picture, so they show the pattern across the
region, not any one town. The temperature ramp's quiet middle is your `[Comfort]` range. Wind draws an arrow at each
grid point too.

The base map is Esri's grey canvas, read as sea and land and tinted with the theme's `background`, `text` and `faint`
so it sits in the dashboard instead of on it. Click the map to pause or resume the radar loop. Tiles are cached on disk.
Free services, no keys; their terms ask for credit, which is printed small in the corner.

`smooth: flow` works out how the rain moved between each pair of frames and makes `smooth-steps` pictures that carry
it along that path (`motion.py`), so the loop glides instead of jumping. They are made once per pair, one pair at a
time on a worker, and kept as one byte a pixel; playing the loop only draws them. A new frame every 10 minutes
costs one new pair. `fade` blends without moving, for a slower machine.

Geometry lives in `geo.py`, the sources in `data.py`, colour in `palette.py`, spline smoothing in `field.py`, the
in-between pictures in `motion.py` and thread handling in `loader.py`; this file reads the settings and paints.
"""
from __future__ import annotations

import math
import os
import time
from datetime import datetime
from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QBrush, QTransform
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import data, motion, overlays, palette
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.field import upsample, wrapDegrees
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.geo import Viewport
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.loader import Loader, toArray, toImage
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.overlayitem import OverlayPart
from LevityDash.lib.ui.frontends.PySide.utils import cacheItem
from LevityDash.lib.ui.frontends.PySide.canvas import syncstats as _stats

__all__ = ['WeatherMap']

log = LevityPluginLog.getChild('WeatherMap')

_LAYERS = ('radar', 'temperature', 'wind', 'clouds', 'none')
_BASEMAPS = ('auto', 'dark', 'light', 'none')
_SCHEMES = tuple(palette.SCHEMES)
_FIELD_REFRESH = 1800.0
_RETRY = 60.0
_TILE_LIMIT = 320  #: tiles kept in memory, per kind
#: `hide-when-clear`: echo at least this strong (0..1, a light shower) over at least this share of the view counts as rain.
_ECHO_LEVEL = 0.05
_ECHO_SHARE = 0.002
#: The view a hidden map judges by before it has ever been laid out, in item pixels.
_NOMINAL = (360.0, 300.0)


def _oneOf(name: str, value, allowed: tuple):
	if value not in allowed:
		raise ValueError(f'{name} is one of {", ".join(map(str, allowed))}, not {value!r}')
	return value


def _tilesUrl(value) -> Optional[str]:
	if value is None or str(value).strip() == '':
		return None
	text = str(value).strip()
	if not text.startswith(('http://', 'https://')) or not all(f'{{{part}}}' in text for part in 'zxy'):
		raise ValueError('tiles is an http(s) URL with {z}, {x} and {y} in it')
	return text


def _remember(cache: dict, key, value, limit: int = _TILE_LIMIT):
	cache[key] = value
	while len(cache) > limit:
		cache.pop(next(iter(cache)))


def _rgb(token: str) -> np.ndarray:
	color = theme.active().color(token).QColor
	return np.array([color.red(), color.green(), color.blue()], dtype=np.float64)


def _luma(rgb: np.ndarray) -> float:
	return float((0.2126*rgb[0] + 0.7152*rgb[1] + 0.0722*rgb[2])/255.0)


def _unit(section: str, default: str) -> str:
	try:
		from LevityDash.lib.config import userConfig
		return (userConfig.get('Units', section, fallback=default) or default).strip().lower()
	except Exception:  # noqa: BLE001 - no config yet
		return default


def _temperatureText(celsius: float) -> str:
	if _unit('temperature', 'c').startswith('f'):
		return f'{celsius*9/5 + 32:.0f}°'
	return f'{celsius:.0f}°'


def _windText(ms: float) -> str:
	unit = _unit('wind', 'm/s')
	if unit.startswith('mph') or unit.startswith('mi'):
		return f'{ms*2.2369363:.0f} mph'
	if unit.startswith('k') and 'n' not in unit[:2]:
		return f'{ms*3.6:.0f} km/h' if unit.startswith('km') else f'{ms*1.943844:.0f} kt'
	if unit.startswith('kn') or unit.startswith('kt'):
		return f'{ms*1.943844:.0f} kt'
	return f'{ms:.0f} m/s'


def _homeLocation() -> Optional[tuple[float, float]]:
	"""`[Location]` from the config, the same source the weather plugins use, or None when it is unknown."""
	from LevityDash.lib import locationtext
	return locationtext.configured()


_FALLBACK = (20.0, 0.0)


class WeatherMap(Panel, tag='map'):
	"""A weather map panel. The settings are listed in the module docstring."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._ready = False
		self._layer = 'radar'
		self._lat: Optional[float] = None
		self._lon: Optional[float] = None
		self._zoom = 7.0
		self._zoomClose: Optional[float] = None  #: the zoom while rain is near (`zoom-close`)
		self._closeKm = 120.0
		self._near = False
		self._nearFrame = None  #: the radar frame time the nearness was last worked out for
		self._basemap = 'auto'
		self._scheme = 'darksky'
		self._borders = 1.0
		self._labels = True
		self._opacity: Optional[float] = None
		self._animate = True
		self._speed = 600
		self._refresh = 300.0
		self._marker = True
		self._legend = True
		self._stamp = True
		self._picker: tuple[str, ...] = ()
		self._place = True
		self._hideWhenClear = False
		self._radius: Optional[str | float] = None
		self._echo: Optional[bool] = None  #: rain in view, once known
		self._lastSize: Optional[tuple[float, float]] = None
		self._range: Optional[tuple[float, float]] = None
		self._tiles: Optional[str] = None
		self._paused = False
		self._smooth = 'off'
		self._smoothSteps = 7
		self._sub = 0  #: which in-between picture after `_shown` is up; 0 is the frame itself
		# data
		self._frames: list[data.Frame] = []
		self._framesAt = 0.0
		self._shown = 0
		self._base: dict = {}
		self._tint: dict = {}
		self._radar: dict = {}  #: echo strength per tile, 0..1 floats
		self._radarImages: dict = {}  #: those painted in the scheme
		self._tweens: dict = {}  #: (from, to, view, mode, steps) -> ([one byte a pixel, ...], (x, y, w, h))
		self._tweenAsked = None  #: the pair being made now; one at a time keeps the burst small
		self._tweenImage: Optional[tuple] = None  #: (key, index, scheme, QImage): the one on screen
		self._colorTables: dict = {}
		self._fieldGrid: Optional[data.FieldGrid] = None
		self._fieldKey = None
		self._fieldAt = 0.0
		self._fieldImage: Optional[tuple] = None
		self._failed: dict = {}
		self._warned: set = set()
		self._viewKey = None
		self._overlaySpecs: Optional[list] = None  #: the `overlays:` setting as written
		self._overlayLayers: list = []
		self._overlayPart: Optional[OverlayPart] = None
		self._overlayView = None
		self._loader: Optional[Loader] = None
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._loader = Loader()
		self._stepper = QTimer(singleShot=True)
		self._stepper.timeout.connect(self._step)
		self._ticker = QTimer(interval=30_000)
		self._ticker.timeout.connect(self._tick)
		self._ticker.start()
		cacheItem(self)
		self._ready = True
		self.signals.resized.connect(self._resized)
		self._syncOverlays()
		self._reload()

	# -- life ---------------------------------------------------------------------------------

	@property
	def isEmpty(self) -> bool:
		return False

	def refresh(self):
		self.update()

	def release(self):
		self._ready = False
		if self._overlayPart is not None:
			self._overlayPart.release()
		for timer in (getattr(self, '_stepper', None), getattr(self, '_ticker', None)):
			if timer is not None:
				timer.stop()
		if self._loader is not None:
			self._loader.close()

	def delete(self):
		self.release()
		super().delete()

	def _resized(self, *_):
		self._fieldImage = None
		self._reload()

	def itemChange(self, change, value):
		if change == QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged and value and self._ready:
			self._reload()
		elif change in (QGraphicsItem.GraphicsItemChange.ItemParentHasChanged, QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged):
			if self._hideWhenClear:
				self._applyEcho()  # the card is found again: the map may have been made before its card was placed
		return super().itemChange(change, value)

	# -- view ---------------------------------------------------------------------------------

	def _center(self) -> tuple[float, float]:
		if self._lat is not None and self._lon is not None:
			return self._lat, self._lon
		home = _homeLocation()
		if home is None:
			if not getattr(self, '_warnedNoHome', False):
				self._warnedNoHome = True
				log.warning(
					'map: no location. [Location] latitude and longitude are not set in the config and the IP guess failed, '
					'so the map is centred on the world. Set them, or give the map lat and lon.'
				)
			return _FALLBACK
		return home

	def _viewport(self) -> Optional[Viewport]:
		rect = self.rect()
		if rect.width() >= 8 and rect.height() >= 8:
			width, height = self._lastSize = rect.width(), rect.height()
		elif self._hideWhenClear:  # held out of its band before it was ever drawn: judge a card-sized view
			width, height = self._lastSize or _NOMINAL
		else:
			return None
		lat, lon = self._center()
		return Viewport(lat, lon, self._zoomNow(), width, height)

	def _zoomNow(self) -> float:
		return self._zoomClose if self._near and self._zoomClose else self._zoom

	def _baseStyle(self) -> Optional[data.Basemap]:
		"""The built-in base map to draw, or None for no map."""
		if self._basemap == 'none':
			return None
		if self._basemap == 'auto':
			dark = _luma(_rgb('background')) < 0.5
		else:
			dark = self._basemap == 'dark'
		return data.BASEMAPS['dark' if dark else 'light']

	def _baseUrl(self, base: data.Basemap, z: int, x: int, y: int) -> str:
		if self._tiles:
			return self._tiles.format(z=z, x=x, y=y, s='a', r='')
		return data.basemapUrl(base, z, x, y)

	def _gridSize(self, vp: Viewport) -> tuple[int, int]:
		columns = int(max(6, min(10, round(vp.width/110) + 1)))
		rows = int(max(4, min(7, round(vp.height/110) + 1)))
		return columns, rows

	# -- asking -------------------------------------------------------------------------------

	def _reload(self, *_):
		"""Ask for whatever the current view needs and does not have. Cheap to call: what is held or in flight is skipped."""
		if not self._ready or self._loader is None:
			return
		vp = self._viewport()
		if vp is None:
			return
		base = self._baseStyle()
		if base is not None:
			self._askTiles(vp, base, 'base')
			if self._labels and not self._tiles:
				self._askTiles(vp, data.BASEMAPS[base.name + '-labels'], 'labels')
		if self._layer == 'radar':
			self._askFrames()
			self._askRadarTiles(vp)
			self._askTweens(vp)
			self._schedule()
		elif self._layer in ('temperature', 'wind', 'clouds'):
			self._askFields(vp)
		if self._overlayPart is not None and (view := (vp.lat, vp.lon, vp.zoom, vp.width, vp.height)) != self._overlayView:
			self._overlayView = view
			self._overlayPart.refresh()   # the map moved or resized: the pins follow; a tile arriving does not do this
		self.update()

	def _due(self, key) -> bool:
		failed = self._failed.get(key)
		return failed is None or time.monotonic() - failed > _RETRY

	def _askTiles(self, vp: Viewport, base: data.Basemap, kind: str):
		for spot in vp.tiles(base.max_zoom):
			key = (kind, base.name, *spot.key)
			if key in self._base or not self._due(key):
				continue
			url = self._baseUrl(base, *spot.key)
			self._loader.request(key, lambda url=url: _decodeBase(data.fetch(url, ttl=7*86400)), self._arrived)

	def _askFrames(self):
		if self._loader.busy(('index',)) or not self._due(('index',)):
			return
		if self._frames and time.monotonic() - self._framesAt < self._refresh:
			return
		self._loader.request(('index',), data.radarFrames, self._arrived)

	def _askRadarTiles(self, vp: Viewport):
		"""Newest picture first, so something shows at once; then the older ones for the loop."""
		spots = vp.tiles(data.RADAR_MAX_ZOOM)
		if self._zoomClose and self._zoomNow() != self._zoom:  # the wide view's tiles too, to see rain coming
			lat, lon = self._center()
			spots += [s for s in Viewport(lat, lon, self._zoom, vp.width, vp.height).tiles(data.RADAR_MAX_ZOOM) if s.key not in {t.key for t in spots}]
		for frame in reversed(self._frames if self._animate else self._frames[-1:]):
			for spot in spots:
				key = ('radar', frame.time, *spot.key)
				if key in self._radar or self._loader.busy(key) or not self._due(key):
					continue
				url = data.radarUrl(frame, *spot.key)
				self._loader.request(key, lambda url=url: palette.rainviewerIntensity(toArray(data.fetch(url, ttl=3600))), self._arrived)

	def _askFields(self, vp: Viewport):
		columns, rows = self._gridSize(vp)
		points = vp.grid(columns, rows)
		key = ('fields', round(vp.lat, 2), round(vp.lon, 2), round(vp.zoom, 2), columns, rows, round(vp.width), round(vp.height))
		if key == self._fieldKey and self._fieldGrid is not None and time.monotonic() - self._fieldAt < _FIELD_REFRESH:
			return
		if self._loader.busy(('fields',)) or not self._due(('fields',)):
			return
		self._fieldKey = key
		self._loader.request(('fields',), lambda: data.fetchFields(points, ttl=_FIELD_REFRESH/2), self._arrived)

	def _smoothing(self) -> bool:
		return self._smooth != 'off' and self._layer == 'radar' and self._animate and self._smoothSteps > 0

	def _tweenKey(self, index: int, vp: Viewport):
		"""The in-between pictures from frame `index` to the next, for this view and these settings."""
		if not 0 <= index < len(self._frames) - 1:
			return None
		view = (round(vp.lat, 4), round(vp.lon, 4), round(vp.zoom, 3), round(vp.width), round(vp.height))
		return 'tween', self._frames[index].time, self._frames[index + 1].time, view, self._smooth, self._smoothSteps

	def _radarView(self, vp: Viewport, frame: data.Frame) -> Optional[tuple[np.ndarray, tuple]]:
		"""The frame's echo strength over the view as one array, and the item rect it covers. None while a tile is missing."""
		spots = vp.tiles(data.RADAR_MAX_ZOOM)
		if not spots:
			return None
		size = spots[0].size
		left, top = min(s.left for s in spots), min(s.top for s in spots)
		tiles = []
		for spot in spots:
			values = self._radar.get(('radar', frame.time, *spot.key))
			if values is None:
				return None
			tiles.append((round((spot.left - left)/size), round((spot.top - top)/size), values))
		tile = int(tiles[0][2].shape[0])
		whole, _ = motion.mosaic(tiles, tile)
		k = tile/size  # array pixels per item pixel
		x0, y0 = max(0, int(math.floor(-left*k))), max(0, int(math.floor(-top*k)))
		x1, y1 = min(whole.shape[1], int(math.ceil((vp.width - left)*k))), min(whole.shape[0], int(math.ceil((vp.height - top)*k)))
		if x1 - x0 < 2 or y1 - y0 < 2:
			return None
		rect = (left + x0/k, top + y0/k, (x1 - x0)/k, (y1 - y0)/k)
		return np.ascontiguousarray(whole[y0:y1, x0:x1]), rect

	def _askTweens(self, vp: Optional[Viewport] = None):
		"""Start making the in-between pictures of the newest pair that has none, if nothing is being made now.
		Only while the map is on screen: a map held out of its band waits until it shows."""
		if self._tweenAsked is not None or not self._smoothing() or not self._ready or self._loader is None or not self.isVisible():
			return
		vp = vp or self._viewport()
		if vp is None:
			return
		for index in range(len(self._frames) - 2, -1, -1):
			key = self._tweenKey(index, vp)
			if key is None or key in self._tweens or not self._due(key):
				continue
			early = self._radarView(vp, self._frames[index])
			late = early and self._radarView(vp, self._frames[index + 1])
			if not late:
				continue
			(a, rect), (b, _) = early, late
			steps, mode = self._smoothSteps, self._smooth
			if self._loader.request(key, lambda a=a, b=b: (motion.inBetween(a, b, steps, mode), rect), self._arrived):
				self._tweenAsked = key
			return

	def _tweensFor(self, index: int, vp: Viewport) -> Optional[tuple]:
		key = self._tweenKey(index, vp) if self._smoothing() else None
		return None if key is None else self._tweens.get(key)

	# -- answers ------------------------------------------------------------------------------

	def _arrived(self, key, result, error):
		kind = key[0]
		if kind == 'tween' and key == self._tweenAsked:
			self._tweenAsked = None
		if error is not None:
			self._failed[key] = time.monotonic()
			if kind not in self._warned:  # once per kind: a tile that 404s must not fill the log
				self._warned.add(kind)
				log.warning(f'map {kind}: {error!r}; trying again in {int(_RETRY)} s')
			else:
				log.debug(f'map {kind}: {error!r}')
			return
		self._warned.discard(kind)
		self._failed.pop(key, None)
		if kind in ('base', 'labels'):
			_remember(self._base, key, result)
		elif kind == 'tween':
			_remember(self._tweens, key, result, limit=max(24, 2*len(self._frames)))
			self._askTweens()
			return  # nothing on screen changes until the loop reaches it
		elif kind == 'radar':
			_remember(self._radar, key, result, limit=_TILE_LIMIT*2)
			self._judge()
			self._askTweens()
		elif kind == 'index':
			self._frames = result
			self._dropGoneFrames()
			self._framesAt = time.monotonic()
			self._shown = len(self._frames) - 1
			self._judge()
			if (vp := self._viewport()) is not None:
				self._askRadarTiles(vp)
			self._schedule()
		elif kind == 'fields':
			self._fieldGrid = result
			self._fieldAt = time.monotonic()
			self._fieldImage = None
		self.update()

	def _dropGoneFrames(self) -> None:
		"""Radar tiles and their coloured pictures of frames that have left the loop are never drawn again: free them now, not when the
		tile limit pushes them out (a 10 minute loop on a busy view held up to 640 of each, ~170 MB of pictures and as much of floats)."""
		times = {frame.time for frame in self._frames}
		for key in [k for k in self._radar if k[1] not in times]:
			del self._radar[key]
		for key in [k for k in self._radarImages if k[0][1] not in times]:
			del self._radarImages[key]

	def _tick(self):
		"""Twice a minute: ask again for what is old or failed."""
		if self.isVisible() or self._hideWhenClear:  # a held-out map still looks for rain
			self._reload()

	# -- the loop -----------------------------------------------------------------------------

	def _complete(self, frame: data.Frame, spots) -> bool:
		return all(('radar', frame.time, *s.key) in self._radar for s in spots)

	def _schedule(self):
		if self._layer != 'radar' or not self._animate or self._paused or len(self._frames) < 2 or not self._ready:
			self._stepper.stop()
			return
		if not self._stepper.isActive():
			self._stepper.start(self._speed)

	def _step(self):
		if getattr(self, '_quickPaused', False):   # the Quick board's window is not on screen: hold the loop, look again in a second
			self._stepper.start(1000)
			return
		if not self._ready or self._layer != 'radar' or not self._animate or self._paused or not self._frames:
			return
		vp = self._viewport()
		if vp is None:
			return
		spots = vp.tiles(data.RADAR_MAX_ZOOM)
		count = len(self._frames)
		between = self._tweensFor(self._shown, vp)
		if between is not None and self._sub < len(between[0]) and self._complete(self._frames[self._shown], spots):
			self._sub += 1  # the next picture between this frame and the one after
			self.update()
			self._stepper.start(max(16, int(self._speed/(len(between[0]) + 1))))
			return
		self._sub = 0
		for hop in range(1, count + 1):  # the next picture that has all its tiles
			index = (self._shown + hop) % count
			if self._complete(self._frames[index], spots):
				self._shown = index
				break
		self.update()
		if self._shown == count - 1:
			self._stepper.start(self._speed*3)
		elif (ahead := self._tweensFor(self._shown, vp)) is not None:
			self._stepper.start(max(16, int(self._speed/(len(ahead[0]) + 1))))
		else:
			self._stepper.start(self._speed)

	def mousePressEvent(self, mouseEvent):
		if mouseEvent.button() == Qt.MouseButton.LeftButton and self.pickAt(mouseEvent.pos()):
			mouseEvent.accept()
			return
		if self._layer == 'radar' and self._animate and mouseEvent.button() == Qt.MouseButton.LeftButton:
			self._paused = not self._paused
			self._schedule()
			self.update()
		super().mousePressEvent(mouseEvent)

	def pickAt(self, point: QPointF) -> bool:
		"""Switch to the layer whose picker button is under `point`; False when no button is."""
		for layer, box in self._pickerBoxes(QRectF(self.rect())):
			if box.contains(point):
				if layer != self._layer:
					self.layer = layer
					self._paused = False
					self._reload()
					self._schedule()
					self.update()
				return True
		return False

	# -- settings -----------------------------------------------------------------------------

	@StateProperty(key='layer', default='radar', allowNone=False, after=_reload, repr=True)
	def layer(self) -> str:
		return self._layer

	@layer.setter
	def layer(self, value: str):
		# a word is already "decoded" to the loader, so the decoder never sees a misspelling: check here too
		self._layer = _oneOf('layer', str(value).lower(), _LAYERS)
		if self._hideWhenClear:
			self._applyEcho()

	@layer.decode
	def layer(self, value) -> str:
		return _oneOf('layer', str(value).lower(), _LAYERS)

	@StateProperty(key='lat', default=None, after=_reload)
	def lat(self) -> Optional[float]:
		return self._lat

	@lat.setter
	def lat(self, value: Optional[float]):
		self._lat = value

	@lat.decode
	def lat(self, value) -> Optional[float]:
		if value is None:
			return None
		value = float(value)
		if not -90 <= value <= 90:
			raise ValueError(f'lat is -90 to 90, not {value}')
		return value

	@StateProperty(key='lon', default=None, after=_reload)
	def lon(self) -> Optional[float]:
		return self._lon

	@lon.setter
	def lon(self, value: Optional[float]):
		self._lon = value

	@lon.decode
	def lon(self, value) -> Optional[float]:
		if value is None:
			return None
		value = float(value)
		if not -180 <= value <= 180:
			raise ValueError(f'lon is -180 to 180, not {value}')
		return value

	@StateProperty(key='zoom-close', default=None, allowNone=True, after=_reload)
	def zoomClose(self) -> Optional[float]:
		"""Radar only: the zoom to use while rain is within `close-km` of the centre (the `zoom` otherwise), so a storm
		coming at you is big enough to read. Unset keeps the zoom fixed. Tiles are only drawn at zoom 7, so a bigger
		number is a closer look at the same picture."""
		return self._zoomClose

	@zoomClose.setter
	def zoomClose(self, value: Optional[float]):
		self._zoomClose = value
		self._near, self._nearFrame = False, None

	@zoomClose.decode
	def zoomClose(self, value) -> Optional[float]:
		if value is None:
			return None
		value = float(value)
		if not 1 <= value <= 16:
			raise ValueError(f'zoom-close is 1 to 16, not {value}')
		return value

	@StateProperty(key='close-km', default=120.0, allowNone=False, after=_reload)
	def closeKm(self) -> float:
		"""With `zoom-close`: how near rain has to be, in km from the centre, to zoom in. It zooms out again at 1.4 times this."""
		return self._closeKm

	@closeKm.setter
	def closeKm(self, value: float):
		self._closeKm = value
		self._nearFrame = None

	@closeKm.decode
	def closeKm(self, value) -> float:
		value = float(value)
		if value <= 0:
			raise ValueError('close-km is above 0')
		return value

	@StateProperty(key='zoom', default=7.0, allowNone=False, after=_reload)
	def zoom(self) -> float:
		return self._zoom

	@zoom.setter
	def zoom(self, value: float):
		self._zoom = value

	@zoom.decode
	def zoom(self, value) -> float:
		value = float(value)
		if not 1 <= value <= 16:
			raise ValueError(f'zoom is 1 to 16, not {value}')
		return value

	@StateProperty(key='basemap', default='auto', allowNone=False, after=_reload)
	def basemap(self) -> str:
		return self._basemap

	@basemap.setter
	def basemap(self, value: str):
		self._basemap = _oneOf('basemap', str(value).lower(), _BASEMAPS)

	@basemap.decode
	def basemap(self, value) -> str:
		return _oneOf('basemap', str(value).lower(), _BASEMAPS)

	@StateProperty(key='scheme', default='darksky', allowNone=False, after=refresh)
	def scheme(self) -> str:
		return self._scheme

	@scheme.setter
	def scheme(self, value: str):
		self._scheme = _oneOf('scheme', str(value).lower().replace(' ', '').replace('-', ''), _SCHEMES)

	@scheme.decode
	def scheme(self, value) -> str:
		return _oneOf('scheme', str(value).lower().replace(' ', '').replace('-', ''), _SCHEMES)

	@StateProperty(key='borders', default=1.0, allowNone=False, after=refresh)
	def borders(self) -> float:
		"""How strongly coasts, borders and rivers stand out: 0 as the base map draws them, 1 the default, up to 3."""
		return self._borders

	@borders.setter
	def borders(self, value: float):
		value = float(value)
		if not 0.0 <= value <= 3.0:
			raise ValueError(f'borders is 0 to 3, not {value}')
		self._borders = value

	@borders.decode
	def borders(self, value) -> float:
		value = float(value)
		if not 0.0 <= value <= 3.0:
			raise ValueError(f'borders is 0 to 3, not {value}')
		return value

	@StateProperty(key='labels', default=True, allowNone=False, after=_reload)
	def labels(self) -> bool:
		return self._labels

	@labels.setter
	def labels(self, value: bool):
		self._labels = bool(value)

	@StateProperty(key='opacity', default=None, after=refresh)
	def opacity(self) -> Optional[float]:
		return self._opacity

	@opacity.setter
	def opacity(self, value: Optional[float]):
		self._opacity = value

	@opacity.decode
	def opacity(self, value) -> Optional[float]:
		return None if value is None else max(0.0, min(1.0, float(value)))

	@StateProperty(key='animate', default=True, allowNone=False, after=_reload)
	def animate(self) -> bool:
		return self._animate

	@animate.setter
	def animate(self, value: bool):
		self._animate = bool(value)

	@StateProperty(key='speed', default=600, allowNone=False, after=_reload)
	def speed(self) -> int:
		return self._speed

	@speed.setter
	def speed(self, value: int):
		self._speed = value

	@speed.decode
	def speed(self, value) -> int:
		return max(50, min(10_000, int(value)))

	@StateProperty(key='smooth', default='off', allowNone=False, after=_reload)
	def smooth(self) -> str:
		"""Radar: `flow` makes pictures between the 10 minute frames that move the rain along its path, `fade` blends
		them without moving, `off` steps from frame to frame. Made once per pair of frames, on a worker."""
		return self._smooth

	@smooth.setter
	def smooth(self, value: str):
		self._smooth = self._smoothValue(value)
		self._sub = 0
		self._tweenImage = None

	@smooth.decode
	def smooth(self, value) -> str:
		return self._smoothValue(value)

	@staticmethod
	def _smoothValue(value) -> str:
		if isinstance(value, bool):
			return 'flow' if value else 'off'
		return _oneOf('smooth', str(value).strip().lower(), motion.MODES)

	@StateProperty(key='smooth-steps', default=7, allowNone=False, after=_reload)
	def smoothSteps(self) -> int:
		"""Radar: how many pictures `smooth` puts between two frames, 1 to 30. Each one shows `speed / (steps + 1)` ms."""
		return self._smoothSteps

	@smoothSteps.setter
	def smoothSteps(self, value: int):
		self._smoothSteps = value
		self._sub = 0

	@smoothSteps.decode
	def smoothSteps(self, value) -> int:
		return max(1, min(30, int(value)))

	@StateProperty(key='refresh', default=300.0, allowNone=False, after=_reload)
	def refreshSeconds(self) -> float:
		return self._refresh

	@refreshSeconds.setter
	def refreshSeconds(self, value: float):
		self._refresh = value

	@refreshSeconds.decode
	def refreshSeconds(self, value) -> float:
		return max(60.0, float(value))

	@StateProperty(key='marker', default=True, allowNone=False, after=refresh)
	def marker(self) -> bool:
		return self._marker

	@marker.setter
	def marker(self, value: bool):
		self._marker = bool(value)

	@StateProperty(key='legend', default=True, allowNone=False, after=refresh)
	def legend(self) -> bool:
		return self._legend

	@legend.setter
	def legend(self, value: bool):
		self._legend = bool(value)

	@StateProperty(key='stamp', default=True, allowNone=False, after=refresh)
	def stamp(self) -> bool:
		return self._stamp

	@stamp.setter
	def stamp(self, value: bool):
		self._stamp = bool(value)

	@StateProperty(key='picker', default=None, after=refresh)
	def picker(self) -> Optional[list]:
		"""Buttons, top right, that switch the layer: a list of layers, `true` for all four, or nothing for none."""
		return list(self._picker) or None

	@picker.setter
	def picker(self, value):
		self._picker = _pickerLayers(value)

	@picker.decode
	def picker(self, value):
		return list(_pickerLayers(value)) or None

	@StateProperty(key='place', default=True, allowNone=False, after=refresh)
	def place(self) -> bool:
		"""Write the map's centre under the stamp (`12.34°N 45.67°W`, or `Location not set`), so a wrong place shows."""
		return self._place

	@place.setter
	def place(self, value: bool):
		self._place = bool(value)

	@StateProperty(key='radius', default=None, after=refresh)
	def radius(self) -> Optional[str | float]:
		"""Round the map's corners: pixels, or a share of its shorter side (`6%`), to sit inside a rounded card."""
		return self._radius

	@radius.setter
	def radius(self, value):
		self._radius = _radiusValue(value)

	@radius.decode
	def radius(self, value):
		return _radiusValue(value)

	def _cornerRadius(self, rect: QRectF) -> float:
		value = self._radius
		if value is None:
			return 0.0
		if isinstance(value, str):
			return min(rect.width(), rect.height())*float(value.rstrip('%'))/100.0
		return float(value)

	@StateProperty(key='hide-when-clear', default=False, allowNone=False, sortOrder=60)
	def hideWhenClear(self) -> bool:
		"""Radar only: keep the map's card out of its band (or the map hidden) until rain shows in the view. No answer yet,
		or a failed one, counts as clear."""
		return self._hideWhenClear

	@hideWhenClear.setter
	def hideWhenClear(self, value: bool):
		self._hideWhenClear = bool(value)
		self._applyEcho()
		if self._hideWhenClear:
			self._reload()

	def _card(self) -> Panel:
		"""What `hide-when-clear` holds out: the map's card, the ancestor that sits in a band, switch or stack that closes
		up around a hidden item; the map itself when there is none."""
		item = self
		while isinstance(parent := item.parentItem(), Panel):
			if hasattr(parent, 'childConditionChanged') or hasattr(parent, '_reflowShown'):
				return item
			item = parent
		return self

	def _judge(self):
		self._judgeNear()
		self._judgeEcho()

	def _judgeNear(self):
		"""`zoom-close`: zoom in while rain is within `close-km` of the map's centre, out again once it is 40% further.

		Looked for on the wide view (the `zoom`), in the newest radar picture that has all its tiles, once per picture;
		a few array operations over at most four tiles."""
		if not self._zoomClose or self._layer != 'radar' or not self._ready:
			return
		lat, lon = self._center()
		vp = Viewport(lat, lon, self._zoom, *(self._lastSize or _NOMINAL))
		spots = vp.tiles(data.RADAR_MAX_ZOOM)
		for frame in reversed([f for f in self._frames if not f.forecast] or self._frames):
			if not self._complete(frame, spots):
				continue
			if frame.time == self._nearFrame:
				return
			self._nearFrame = frame.time
			metres = 156543.03*math.cos(math.radians(lat))/2.0**vp.zoom  # a pixel of the wide view
			best = math.inf
			for spot in spots:
				intensity = self._radar[('radar', frame.time, *spot.key)]
				rows, cols = np.nonzero(intensity >= _ECHO_LEVEL)
				if not rows.size:
					continue
				n = intensity.shape[0]
				x = spot.left + (cols + .5)*spot.size/n - vp.width/2.0
				y = spot.top + (rows + .5)*spot.size/n - vp.height/2.0
				best = min(best, float(np.sqrt(x*x + y*y).min())*metres/1000.0)
			near = best <= self._closeKm*(1.4 if self._near else 1.0)
			if near != self._near:
				self._near = near
				log.debug(f'map: rain {best:.0f} km away, {"zooming in" if near else "zooming out"}')
				self._reload()
			return

	def _judgeEcho(self):
		"""Whether the newest radar picture that has all its tiles shows rain in the view."""
		if not self._hideWhenClear or self._layer != 'radar' or (vp := self._viewport()) is None:
			return
		spots = vp.tiles(data.RADAR_MAX_ZOOM)
		frames = [f for f in self._frames if not f.forecast] or self._frames
		for frame in reversed(frames):
			if self._complete(frame, spots):
				tiles = [(spot, self._radar[('radar', frame.time, *spot.key)]) for spot in spots]
				echo = echoShare(tiles, vp.width, vp.height) >= _ECHO_SHARE
				if echo != self._echo:
					self._echo = echo
					log.debug(f'map: {"rain" if echo else "no rain"} in view')
					self._applyEcho()
				return

	def _applyEcho(self):
		card = self._card()
		blocked = self._hideWhenClear and self._layer == 'radar' and not self._echo
		if (previous := getattr(self, '_blockedCard', None)) is not None and previous is not card:
			previous.condition.block(self, False)
		self._blockedCard = card
		card.condition.block(self, blocked)

	@StateProperty(key='range', default=None, after=refresh)
	def range(self) -> Optional[list]:
		return None if self._range is None else list(self._range)

	@range.setter
	def range(self, value):
		self._range = None if value is None else tuple(value)
		self._fieldImage = None

	@range.decode
	def range(self, value):
		if value is None:
			return None
		low, high = (float(v) for v in value)
		if not low < high:
			raise ValueError(f'range is [low, high] with low below high, not {value!r}')
		return [low, high]

	@StateProperty(key='overlays', default=None, after=refresh)
	def overlays(self) -> Optional[list]:
		"""Points over the map, several at once, each with its own source, look and ageing (`overlays.py`)."""
		return self._overlaySpecs

	@overlays.setter
	def overlays(self, value):
		self._overlayLayers = [overlays.parseLayer(spec) for spec in (value or [])]
		self._overlaySpecs = [dict(spec) for spec in value] if value else None
		if self._ready:
			self._syncOverlays()

	@overlays.decode
	def overlays(self, value):
		if value is None:
			return None
		if isinstance(value, dict):
			value = [value]
		for spec in value:
			overlays.parseLayer(spec)
		return [dict(spec) for spec in value]

	def _syncOverlays(self):
		"""Make, change or remove the child that draws the points. A map with no overlays has no child and costs nothing extra."""
		if not self._overlayLayers:
			if self._overlayPart is not None:
				part, self._overlayPart = self._overlayPart, None
				part.release()
				# Route through itemLifetime: a settings change can drop the overlay while a
				# paint pass still holds its wrapper (see itemLifetime).
				from LevityDash.lib.ui.frontends.PySide import itemLifetime
				itemLifetime.dispose(part)
			return
		if self._overlayPart is None:
			self._overlayPart = OverlayPart(self)
		self._overlayView = None
		self._overlayPart.setLayers(self._overlayLayers)

	@StateProperty(key='tiles', default=None, after=_reload)
	def tiles(self) -> Optional[str]:
		return self._tiles

	@tiles.setter
	def tiles(self, value: Optional[str]):
		self._tiles = _tilesUrl(value)

	@tiles.decode
	def tiles(self, value) -> Optional[str]:
		return _tilesUrl(value)

	# -- painting -----------------------------------------------------------------------------

	def _tintColors(self, base: data.Basemap) -> tuple[np.ndarray, np.ndarray]:
		"""The colours sea and land are painted in: the theme's background, and that pulled a little towards its text."""
		background, text = _rgb('background'), _rgb('text')
		sea = background
		land = background + (text - background)*(0.17 if base.dark else 0.10)
		return sea, land

	def _baseImage(self, base: data.Basemap, spot) -> Optional[QImage]:
		key = ('base', base.name, *spot.key)
		lum = self._base.get(key)
		if lum is None:
			return None
		sea, land = self._tintColors(base)
		tint = (key, tuple(sea), tuple(land), self._borders)
		image = self._tint.get(tint)
		if image is None:
			span = (base.land - base.water) or 1.0
			t = (lum[0] - base.water)/span
			t = np.clip(np.where(t > 1.0, 1.0 + (t - 1.0)*3.0, t), 0.0, 2.2)[..., None]  # roads and towns sit just above land: lift them
			rgb = sea + (land - sea)*t
			# Coasts, borders and rivers are thin lines a shade off the land around them, dark on the dark map, so they
			# vanish. Wherever a pixel differs from its neighbours, draw towards the text colour instead.
			below = base.land - lum[0]  # how far under the land a pixel is
			near = _spread(lum[0], 1)
			# not next to anything brighter than land: the base's own state names are pale letters with dark edges
			line = np.where((below > span*0.15) & (near < base.land + span*0.3), near - lum[0], 0.0)/span
			line = np.clip((line - 0.15)*1.6, 0.0, 1.0)[..., None]
			rgb = rgb + (_rgb('text') - rgb)*np.clip(line*(0.42 if base.dark else 0.30)*self._borders, 0.0, 1.0)
			out = np.empty(rgb.shape[:2] + (4,), dtype=np.uint8)
			out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
			out[..., 3] = 255
			image = toImage(out)
			for stale in [k for k in self._tint if k[0] == key]:
				del self._tint[stale]
			_remember(self._tint, tint, image)
		return image

	def _labelImage(self, base: data.Basemap, spot) -> Optional[QImage]:
		key = ('labels', base.name, *spot.key)  # `base` is the labels map itself, as `_askTiles` keyed it
		tile = self._base.get(key)
		if tile is None:
			return None
		color = theme.active().color('text').QColor
		tint = (key, color.rgba())
		image = self._tint.get(tint)
		if image is None:
			lum, alpha = tile
			glyph = alpha*np.clip(lum*1.8, 0.0, 1.0)  # the tile draws bright glyphs inside a dark halo of its own
			halo = (alpha - glyph).clip(0.0, 1.0)*0.55  # keep that halo, in the background colour, so names read over rain
			ground = _rgb('background')
			ink = np.array([color.red(), color.green(), color.blue()], dtype=np.float64)
			glyph = np.clip(glyph*1.25, 0.0, 1.0)
			a = glyph + halo*(1.0 - glyph)
			mix = glyph/np.maximum(a, 1e-6)
			rgb = ground + (ink - ground)*mix[..., None]
			out = np.empty(alpha.shape + (4,), dtype=np.uint8)
			out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
			out[..., 3] = np.clip(a*color.alpha(), 0, 255).astype(np.uint8)
			image = toImage(out)
			_remember(self._tint, tint, image)
		return image

	@staticmethod
	def _text(painter: QPainter, point: QPointF, text: str, color: QColor):
		"""Text with a soft dark edge, so it reads over a pale layer as well as a dark map."""
		shadow = QColor(theme.active().color('background').QColor)
		shadow.setAlpha(190)
		for dx, dy in ((0.0, 1.2), (1.0, 0.6), (-1.0, 0.6), (0.0, -0.6)):
			painter.setPen(shadow)
			painter.drawText(QPointF(point.x() + dx, point.y() + dy), text)
		painter.setPen(color)
		painter.drawText(point, text)

	def _font(self, size: float, weight=QFont.Weight.DemiBold) -> QFont:
		font = QFont(theme.active().font('display'))
		font.setPixelSize(max(6, int(round(size))))
		font.setWeight(weight)
		return font

	quickMayCover = True   # its picture may be fully opaque: the Quick board measures that and skips tile repaints under it

	quickLayer = True   # the Quick board (canvas/quickboard.py) shows this display as a picture of its own

	def paint(self, painter: QPainter, option, widget=None):
		if getattr(self, '_quickSkip', False) and not getattr(self, '_quickDrawing', False):
			return   # hosted: the tiles and the card's face do not hold the map; its own picture does
		rect = QRectF(self.rect())
		if rect.width() < 8 or rect.height() < 8:
			return
		try:
			if _stats.ON:
				t = time.perf_counter()
				self._paint(painter, rect)
				_stats.note('map-paint-ms', 'total (overlays = total - base - radar/layer)', (time.perf_counter() - t) * 1000)
			else:
				self._paint(painter, rect)
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if getattr(self, '_paintError', None) != repr(error):
				self._paintError = repr(error)
				log.exception(f'map failed to paint: {error!r}')

	_UNDERLAY = os.environ.get('LEVITY_MAP_UNDERLAY', '1').lower() not in ('0', 'false', 'no')
	_kept = None   #: {slot: (key, QImage)}: parts of the map kept as pictures of the card until something under them changes

	def _keptPicture(self, slot: str, painter: QPainter, rect: QRectF, key, draw) -> bool:
		"""Draw `draw(painter)` (item coordinates) from a picture of the card kept for as long as `key` stays the same (the radar loop repaints
		the card 8 times a second over the same base tiles and place names). The picture is made in device pixels with the painter's own
		transform shifted by whole pixels, so its pixels are the ones direct drawing gives, at any fractional place or pixel ratio. False,
		drawing nothing, for a rotated or sheared device or an enormous card, or `LEVITY_MAP_UNDERLAY=0`; the caller then draws as before.
		The key must hold everything `draw` reads."""
		if not self._UNDERLAY:
			return False
		device = painter.deviceTransform()
		if device.isRotating() or device.m11() <= 0 or abs(device.m11() - device.m22()) > 1e-6 or device.m12() or device.m21():
			return False
		box = device.mapRect(rect)
		aligned = box.toAlignedRect()
		if aligned.width() < 8 or aligned.height() < 8 or aligned.width() * aligned.height() > 12_000_000:
			return False
		full = (key, aligned.width(), aligned.height(), round(device.m11(), 6), round(box.x() - aligned.x(), 3), round(box.y() - aligned.y(), 3), rect.getRect())
		store = self.__dict__.setdefault('_kept', {})
		kept = store.get(slot)
		if kept is None or kept[0] != full:
			t = time.perf_counter()
			picture = QImage(aligned.width(), aligned.height(), QImage.Format.Format_ARGB32_Premultiplied)
			picture.fill(Qt.GlobalColor.transparent)
			maker = QPainter(picture)
			maker.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
			maker.setTransform(device * QTransform.fromTranslate(-aligned.x(), -aligned.y()))
			draw(maker)
			maker.end()
			store[slot] = kept = (full, picture)
			if _stats.ON:
				_stats.note('map-underlay', slot + ' made', (time.perf_counter() - t) * 1000)
		elif _stats.ON:
			_stats.note('map-underlay', slot + ' reused')
		# resetTransform() keeps the device's own pixel ratio: the target is in device pixels / ratio
		ratio = painter.device().devicePixelRatioF() or 1.0
		painter.save()
		painter.resetTransform()
		painter.drawImage(QRectF(aligned.x() / ratio, aligned.y() / ratio, aligned.width() / ratio, aligned.height() / ratio), kept[1])
		painter.restore()
		return True

	def _paintUnderlay(self, painter: QPainter, vp: Viewport, base: data.Basemap, rect: QRectF) -> bool:
		"""The base map from a picture kept until a base tile (its picture key: a base tile arriving or a retint), the view, the size, the scale or
		the style changes."""
		spots = [(spot.left, spot.top, spot.size, (image := self._baseImage(base, spot)) and image.cacheKey() or 0) for spot in vp.tiles(base.max_zoom)]

		def draw(maker):
			for spot in vp.tiles(base.max_zoom):
				image = self._baseImage(base, spot)
				if image is not None:
					maker.drawImage(QRectF(spot.left, spot.top, spot.size, spot.size), image)
		return self._keptPicture('base', painter, rect, (tuple(spots), base.name), draw)

	def _paintLabels(self, painter: QPainter, vp: Viewport, base: data.Basemap, rect: QRectF) -> None:
		"""Place names, kept clear of the stamp, legend, picker and credit: a clip path made by subtracting each of them from the card and
		a picture per tile, the dearest part of the overlays, kept as one picture while none of it changes."""
		labels = data.BASEMAPS[base.name + '-labels']
		clear = self._keepClear(rect, base)
		spots = [(spot.left, spot.top, spot.size, (image := self._labelImage(labels, spot)) and image.cacheKey() or 0) for spot in vp.tiles(labels.max_zoom)]

		def draw(maker):
			maker.save()
			clip = QPainterPath()
			clip.addRect(rect)
			for area in clear:
				hole = QPainterPath()
				hole.addRect(area)
				clip = clip.subtracted(hole)
			maker.setClipPath(clip, Qt.ClipOperation.IntersectClip)
			for spot in vp.tiles(labels.max_zoom):
				image = self._labelImage(labels, spot)
				if image is not None:
					maker.drawImage(QRectF(spot.left, spot.top, spot.size, spot.size), image)
			maker.restore()
		if not self._keptPicture('labels', painter, rect, (tuple(spots), tuple(a.getRect() for a in clear), base.name), draw):
			draw(painter)

	def _paint(self, painter: QPainter, rect: QRectF):
		vp = self._viewport()
		if vp is None:
			return
		if self._viewKey != (vp.width, vp.height):  # the first paint, or a size that arrived without a signal
			self._viewKey = (vp.width, vp.height)
			QTimer.singleShot(0, self._reload)
		painter.save()
		painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
		if (corner := self._cornerRadius(rect)) > 0:
			rounded = QPainterPath()
			rounded.addRoundedRect(rect, corner, corner)
			painter.setClipPath(rounded)
		else:
			painter.setClipRect(rect)
		base = self._baseStyle()
		t0 = time.perf_counter() if _stats.ON else 0.0
		if base is not None:
			if not self._paintUnderlay(painter, vp, base, rect):
				for spot in vp.tiles(base.max_zoom):
					image = self._baseImage(base, spot)
					if image is not None:
						painter.drawImage(QRectF(spot.left, spot.top, spot.size, spot.size), image)
		if _stats.ON:
			t1 = time.perf_counter()
			_stats.note('map-paint-ms', 'base', (t1 - t0) * 1000)
		painter.setOpacity(self._opacity if self._opacity is not None else (0.92 if self._layer == 'radar' else 0.74))
		self._paintLayer(painter, vp, rect)
		painter.setOpacity(1.0)
		if _stats.ON:
			t2 = time.perf_counter()
			_stats.note('map-paint-ms', 'radar/layer', (t2 - t1) * 1000)
			self._paintedAt = t2
		t3 = time.perf_counter() if _stats.ON else 0.0
		if base is not None and self._labels and not self._tiles:
			self._paintLabels(painter, vp, base, rect)
		if _stats.ON:
			_stats.note('map-paint-ms', 'labels', (time.perf_counter() - t3) * 1000)
		self._paintMarker(painter, vp)
		self._paintLegend(painter, rect)
		self._paintPicker(painter, rect)
		self._paintCredit(painter, rect, base)
		painter.restore()

	def _paintLayer(self, painter: QPainter, vp: Viewport, rect: QRectF):
		if self._layer == 'radar':
			if self._sub and (image := self._betweenImage(vp)) is not None:
				painter.drawImage(QRectF(*image[0]), image[1])
				return
			frame = self._currentFrame(vp)
			if frame is None:
				return
			for spot in vp.tiles(data.RADAR_MAX_ZOOM):
				image = self._radarImage(('radar', frame.time, *spot.key))
				if image is not None:
					painter.drawImage(QRectF(spot.left, spot.top, spot.size, spot.size), image)
		elif self._layer in ('temperature', 'wind', 'clouds'):
			image = self._fieldPicture(vp)
			if image is not None:
				painter.drawImage(rect, image)
			if self._layer == 'wind':
				self._paintArrows(painter, vp)

	def _radarImage(self, key) -> Optional[QImage]:
		intensity = self._radar.get(key)
		if intensity is None:
			return None
		cached = (key, self._scheme)
		image = self._radarImages.get(cached)
		if image is None:
			image = toImage(palette.colorize(intensity, palette.lut(palette.precipRamp(self._scheme))))
			_remember(self._radarImages, cached, image, limit=_TILE_LIMIT*2)
		return image

	def _colorTable(self) -> list[int]:
		"""The scheme's rain colours as a Qt colour table (`#AARRGGBB` ints), index = strength*255."""
		table = self._colorTables.get(self._scheme)
		if table is None:
			rgba = palette.lut(palette.precipRamp(self._scheme)).astype(np.uint32)
			table = self._colorTables[self._scheme] = [int(v) for v in (rgba[:, 3] << 24) | (rgba[:, 0] << 16) | (rgba[:, 1] << 8) | rgba[:, 2]]
		return table

	def _betweenImage(self, vp: Viewport) -> Optional[tuple]:
		"""`(rect, QImage)` for the in-between picture on screen, or None (draw the frame)."""
		key = self._tweenKey(self._shown, vp) if self._smoothing() else None
		between = None if key is None else self._tweens.get(key)
		if between is None or not 0 < self._sub <= len(between[0]):
			return None
		index = self._sub - 1
		held = self._tweenImage
		if held is None or held[:3] != (key, index, self._scheme):
			values = np.ascontiguousarray(between[0][index])
			h, w = values.shape
			image = QImage(values.data, w, h, w, QImage.Format.Format_Indexed8).copy()
			image.setColorTable(self._colorTable())
			held = self._tweenImage = (key, index, self._scheme, image)
		return between[1], held[3]

	def _currentFrame(self, vp: Viewport) -> Optional[data.Frame]:
		if not self._frames:
			return None
		spots = vp.tiles(data.RADAR_MAX_ZOOM)
		if self._animate:
			order = [self._shown % len(self._frames)] + list(range(len(self._frames) - 1, -1, -1))
		else:
			order = list(range(len(self._frames) - 1, -1, -1))
		for index in order:
			if self._complete(self._frames[index], spots):
				return self._frames[index]
		return None

	# fields

	def _fieldScale(self):
		"""`(stops, lo, hi)` for the current field layer."""
		if self._layer == 'temperature':
			stops, lo, hi = palette.temperatureRamp(scheme=self._scheme)
			if self._range is not None:
				lo, hi = self._range
				stops, _, _ = palette.temperatureRamp(*_bandFor(lo, hi), scheme=self._scheme)
			return stops, lo, hi
		if self._layer == 'wind':
			lo, hi = self._range or (0.0, 22.0)
			return palette.WIND, lo, hi
		return palette.CLOUDS, 0.0, 100.0

	def _fieldPicture(self, vp: Viewport) -> Optional[QImage]:
		grid = self._fieldGrid
		if grid is None:
			return None
		key = (self._layer, self._scheme, self._range, round(vp.width), round(vp.height), id(grid))
		if self._fieldImage is not None and self._fieldImage[0] == key:
			return self._fieldImage[1]
		name = {'temperature': 'temperature', 'wind': 'wind', 'clouds': 'clouds'}[self._layer]
		stops, lo, hi = self._fieldScale()
		w, h = max(16, int(vp.width/3)), max(16, int(vp.height/3))
		picture = upsample(grid.values[name], h, w)
		image = toImage(palette.colorize(picture, palette.lut(stops), lo, hi))
		self._fieldImage = (key, image)
		return image

	def _paintArrows(self, painter: QPainter, vp: Viewport):
		grid = self._fieldGrid
		if grid is None:
			return
		speed, direction = grid.values['wind'], grid.values['direction']
		rows, columns = speed.shape
		color = theme.active().color('text').QColor
		scale = min(vp.width/columns, vp.height/rows)
		lo, hi = self._range or (0.0, 22.0)
		painter.save()
		for r in range(rows):
			for c in range(columns):
				s, d = speed[r, c], direction[r, c]
				if not (np.isfinite(s) and np.isfinite(d)):
					continue
				px, py = vp.width*c/(columns - 1), vp.height*r/(rows - 1)
				length = scale*(0.22 + 0.28*min(1.0, max(0.0, (s - lo)/(hi - lo))))
				if not (length/2 <= px <= vp.width - length/2 and length/2 <= py <= vp.height - length/2):
					continue  # an arrow cut by the edge reads as a wrong direction
				painter.save()
				painter.translate(px, py)
				painter.rotate(d + 180.0)  # direction is where the wind comes from; the arrow flies the other way
				painter.setPen(QPen(color, max(1.4, scale*0.035), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
				head = length*0.32
				painter.drawLine(QPointF(0, length/2), QPointF(0, -length/2))
				painter.drawLine(QPointF(0, -length/2), QPointF(-head, -length/2 + head))
				painter.drawLine(QPointF(0, -length/2), QPointF(head, -length/2 + head))
				painter.restore()
		painter.restore()

	# furniture

	def _paintMarker(self, painter: QPainter, vp: Viewport):
		if not self._marker:
			return
		home = _homeLocation()
		if home is None:
			return
		x, y = vp.project(*home)
		if not (0 <= x <= vp.width and 0 <= y <= vp.height):
			return
		radius = max(4.0, min(vp.width, vp.height)*0.012)
		accent = theme.active().color('accent').QColor
		text = theme.active().color('text').QColor
		halo = QColor(accent)
		halo.setAlpha(70)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(halo)
		painter.drawEllipse(QPointF(x, y), radius*2.6, radius*2.6)
		painter.setBrush(accent)
		painter.setPen(QPen(text, max(1.5, radius*0.28)))
		painter.drawEllipse(QPointF(x, y), radius, radius)

	def _legendSpec(self):
		"""`(stops, from, to, left label, right label, title)`: the ramp, the part of it the bar shows (0..1), and its words."""
		if self._layer == 'radar':
			return palette.precipRamp(self._scheme), 0.0, 1.0, 'Light', 'Heavy', 'Rain'
		stops, lo, hi = self._fieldScale()
		if self._layer == 'temperature':
			# Show the band people live in, not the whole -30 to 52 °C the ramp can paint.
			low, high = (-8.0, 42.0) if self._range is None else (lo, hi)
			if self._range is None:
				from LevityDash.lib.ui.colors import comfort
				c_low, c_high = comfort.configured()
				low, high = comfort.shift(low, c_low, c_high), comfort.shift(high, c_low, c_high)
			return stops, (low - lo)/(hi - lo), (high - lo)/(hi - lo), _temperatureText(low), _temperatureText(high), 'Temperature'
		if self._layer == 'wind':
			return stops, 0.0, 1.0, 'Calm', _windText(hi), 'Wind'
		return stops, 0.0, 1.0, 'Clear', 'Overcast', 'Cloud'

	def _paintLegend(self, painter: QPainter, rect: QRectF):
		if self._layer == 'none':
			return
		if self._stamp:
			self._paintStamp(painter, rect)
		if not self._legend:
			return
		stops, t0, t1, left, right, _ = self._legendSpec()
		x0, y0, barW, barH, size = self._legendGeometry(rect)
		font = self._font(size)
		metrics = QFontMetricsF(font)
		text = theme.active().color('text').QColor
		gradient = QLinearGradient(x0, 0, x0 + barW, 0)
		table = range(48)
		for i in range(len(table)):
			f = i/(len(table) - 1)
			r, g, b, a = (int(v*255) for v in palette.ramp(stops, t0 + (t1 - t0)*f))
			gradient.setColorAt(f, QColor(r, g, b, max(a, 110)))
		path = QPainterPath()
		path.addRoundedRect(QRectF(x0, y0, barW, barH), barH/2, barH/2)
		painter.setPen(QPen(QColor(0, 0, 0, 70), 1))
		painter.setBrush(QBrush(gradient))
		painter.drawPath(path)
		painter.setFont(font)
		baseline = y0 + barH + size*0.25 + metrics.ascent()
		self._text(painter, QPointF(x0, baseline), left, text)
		self._text(painter, QPointF(x0 + barW - metrics.horizontalAdvance(right), baseline), right, text)

	def _stampSpec(self, rect: QRectF):
		"""`(label, font, baseline point)` of the stamp."""
		unit = min(rect.width(), rect.height())
		margin = unit*0.04
		size = max(11.0, unit*0.052)
		_, _, _, _, _, title = self._legendSpec()
		when = None
		if self._layer == 'radar':
			vp = self._viewport()
			frame = self._currentFrame(vp) if vp is not None else None
			if frame is not None:
				when = datetime.fromtimestamp(frame.time).astimezone()
		elif self._fieldGrid is not None and self._fieldGrid.time:
			when = datetime.fromtimestamp(self._fieldGrid.time).astimezone()
		label = title.upper() if when is None else f'{title.upper()}  {when.strftime("%-I:%M %p").lstrip("0")}'
		if self._layer == 'radar' and self._paused:
			label += '  ❚❚'
		font = self._font(size)
		font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 104)
		return label, font, QPointF(rect.left() + margin, rect.top() + margin + QFontMetricsF(font).ascent())

	def _placeText(self) -> str:
		"""The map's centre as coordinates, or `Location not set` when it fell back to the world view."""
		from LevityDash.lib import locationtext
		if self._lat is not None and self._lon is not None:
			return locationtext.formatCoordinates(self._lat, self._lon)
		home = _homeLocation()
		return locationtext.UNKNOWN if home is None else locationtext.formatCoordinates(*home)

	def _placeSpec(self, rect: QRectF):
		"""`(text, font, baseline point)` of the place line under the stamp, or None when it is off."""
		if not self._place:
			return None
		_, stampFont, stampPoint = self._stampSpec(rect)
		stampMetrics = QFontMetricsF(stampFont)
		font = self._font(stampFont.pointSizeF()*0.72 if stampFont.pointSizeF() > 0 else stampFont.pixelSize()*0.72)
		metrics = QFontMetricsF(font)
		y = stampPoint.y() + stampMetrics.descent() + metrics.ascent() + stampMetrics.height()*0.15
		return self._placeText(), font, QPointF(stampPoint.x(), y)

	def _paintStamp(self, painter: QPainter, rect: QRectF):
		label, font, point = self._stampSpec(rect)
		painter.setFont(font)
		self._text(painter, point, label, theme.active().color('text').QColor)
		self._paintPlace(painter, rect)

	def _paintPlace(self, painter: QPainter, rect: QRectF):
		spec = self._placeSpec(rect)
		if spec is None:
			return
		text, font, point = spec
		from LevityDash.lib import locationtext
		role = 'warn' if text == locationtext.UNKNOWN else 'muted'
		painter.setFont(font)
		self._text(painter, point, text, theme.active().color(role).QColor)

	def _legendGeometry(self, rect: QRectF):
		"""`(x, y, bar width, bar height, font size)` of the legend."""
		unit = min(rect.width(), rect.height())
		margin = unit*0.04
		size = max(10.0, unit*0.045)
		metrics = QFontMetricsF(self._font(size))
		barW = max(90.0, min(rect.width()*0.34, unit*0.55))
		barH = max(5.0, size*0.42)
		return rect.left() + margin, rect.bottom() - margin - metrics.height() - barH - size*0.25, barW, barH, size

	def _creditSpec(self, rect: QRectF, base: Optional[data.Basemap]):
		"""`(text, font, baseline point)` of the credit line, or None."""
		parts = []
		if base is not None:
			parts.append('Esri, © OpenStreetMap' if not self._tiles else 'map tiles: see source')
		if self._layer == 'radar':
			parts.append('RainViewer')
		elif self._layer in ('temperature', 'wind', 'clouds'):
			parts.append(self._fieldGrid.source if self._fieldGrid is not None else 'Open-Meteo')
		if not parts:
			return None
		unit = min(rect.width(), rect.height())
		font = self._font(max(7.0, unit*0.026), QFont.Weight.Normal)
		metrics = QFontMetricsF(font)
		text = ' · '.join(parts)
		return text, font, QPointF(rect.right() - unit*0.03 - metrics.horizontalAdvance(text), rect.bottom() - unit*0.03 - metrics.descent())

	def _keepClear(self, rect: QRectF, base: Optional[data.Basemap]) -> list[QRectF]:
		"""Where the stamp, legend and credit sit, so place names stay out from under them."""
		areas = []

		def textBox(text, font, point):
			metrics = QFontMetricsF(font)
			pad = metrics.height()*0.3
			return QRectF(point.x() - pad, point.y() - metrics.ascent() - pad, metrics.horizontalAdvance(text) + pad*2, metrics.height() + pad*2)

		if self._layer != 'none':
			if self._stamp:
				areas.append(textBox(*self._stampSpec(rect)))
				if (place := self._placeSpec(rect)) is not None:
					areas.append(textBox(*place))
			if self._legend:
				x, y, w, h, size = self._legendGeometry(rect)
				pad = size*0.4
				areas.append(QRectF(x - pad, y - pad, w + pad*2, h + size*0.25 + QFontMetricsF(self._font(size)).height() + pad*2))
		areas.extend(box for _, box in self._pickerBoxes(rect))
		if (credit := self._creditSpec(rect, base)) is not None:
			areas.append(textBox(*credit))
		return areas

	def _pickerFont(self, rect: QRectF) -> QFont:
		return self._font(max(10.0, min(rect.width(), rect.height())*0.04))

	def _pickerBoxes(self, rect: QRectF) -> list[tuple[str, QRectF]]:
		"""`(layer, box)` of each picker button, right to left from the top right corner."""
		if not self._picker:
			return []
		metrics = QFontMetricsF(self._pickerFont(rect))
		unit = min(rect.width(), rect.height())
		margin, gap = unit*0.04, unit*0.012
		padX, height = metrics.height()*0.55, metrics.height()*1.45
		boxes, right = [], rect.right() - margin
		for layer in reversed(self._picker):
			width = metrics.horizontalAdvance(_PICKER_NAMES[layer]) + padX*2
			boxes.append((layer, QRectF(right - width, rect.top() + margin, width, height)))
			right -= width + gap
		return list(reversed(boxes))

	def _paintPicker(self, painter: QPainter, rect: QRectF):
		boxes = self._pickerBoxes(rect)
		if not boxes:
			return
		font = self._pickerFont(rect)
		metrics = QFontMetricsF(font)
		painter.setFont(font)
		text = QColor(theme.active().color('text').QColor)
		ground = QColor(theme.active().color('background').QColor)
		for layer, box in boxes:
			on = layer == self._layer
			fill = QColor(text if on else ground)
			fill.setAlpha(235 if on else 170)
			edge = QColor(text)
			edge.setAlpha(255 if on else 110)
			painter.setPen(QPen(edge, max(1.0, box.height()*0.05)))
			painter.setBrush(fill)
			painter.drawRoundedRect(box, box.height()/2, box.height()/2)
			label = _PICKER_NAMES[layer]
			x = box.center().x() - metrics.horizontalAdvance(label)/2
			y = box.center().y() + (metrics.ascent() - metrics.descent())/2
			painter.setPen(ground if on else text)
			painter.drawText(QPointF(x, y), label)

	def _paintCredit(self, painter: QPainter, rect: QRectF, base: Optional[data.Basemap]):
		credit = self._creditSpec(rect, base)
		if credit is None:
			return
		text, font, point = credit
		painter.setFont(font)
		self._text(painter, point, text, QColor(theme.active().color('muted').QColor))


_PICKER_NAMES = {'radar': 'Rain', 'temperature': 'Temp', 'wind': 'Wind', 'clouds': 'Cloud'}


def _radiusValue(value) -> Optional[str | float]:
	"""`None`, a number of pixels, or a percentage string; anything else is an error that says so."""
	if value is None or value is False:
		return None
	if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
		return float(value)
	text = str(value).strip()
	try:
		if text.endswith('%') and 0 <= float(text[:-1]) <= 50:
			return text
		if text.endswith('px'):
			text = text[:-2]
		if float(text) >= 0:
			return float(text)
	except ValueError:
		pass
	raise ValueError(f'map radius {value!r} must be pixels or a share such as 6%')


def echoShare(tiles, width: float, height: float, level: float = _ECHO_LEVEL) -> float:
	"""The share of a `width` x `height` view with echo at least `level`, from `(TileSpot, intensity)` pairs."""
	seen = wet = 0
	for spot, intensity in tiles:
		n = intensity.shape[0]
		scale = n/spot.size
		x0, x1 = max(0.0, -spot.left)*scale, min(spot.size, width - spot.left)*scale
		y0, y1 = max(0.0, -spot.top)*scale, min(spot.size, height - spot.top)*scale
		x0, x1, y0, y1 = (int(max(0, min(n, round(v)))) for v in (x0, x1, y0, y1))
		if x1 <= x0 or y1 <= y0:
			continue
		window = intensity[y0:y1, x0:x1]
		seen += window.size
		wet += int(np.count_nonzero(window >= level))
	return wet/seen if seen else 0.0


def _pickerLayers(value) -> tuple[str, ...]:
	"""The layers a `picker:` value offers, in order."""
	if value is None or value is False:
		return ()
	if value is True:
		return tuple(_PICKER_NAMES)
	if isinstance(value, str):
		value = [value]
	layers = []
	for layer in value:
		layer = str(layer).lower()
		_oneOf('picker', layer, tuple(_PICKER_NAMES))
		if layer not in layers:
			layers.append(layer)
	return tuple(layers)


def _bandFor(lo: float, hi: float) -> tuple[float, float]:
	"""A comfort band that makes `palette.temperatureRamp` span exactly `lo`..`hi`: the built-in scale's 12..22 °C middle,
	moved to the same fraction of the span."""
	from LevityDash.lib.ui.colors import comfort
	built = (comfort.DEFAULT_LOW + 30.0)/82.0, (comfort.DEFAULT_HIGH + 30.0)/82.0
	return lo + (hi - lo)*built[0], lo + (hi - lo)*built[1]


def _spread(values: np.ndarray, radius: int) -> np.ndarray:
	"""The largest value within `radius` pixels of each pixel (a square dilation)."""
	out = values
	for _ in range(radius):
		padded = np.pad(out, 1, mode='edge')
		h, w = out.shape
		out = np.maximum.reduce([padded[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
	return out


def _decodeBase(body: bytes):
	"""A base-map tile as `(lum, alpha)`: luma 0..1 and alpha 0..1 floats, which is all the tint needs."""
	rgba = toArray(body).astype(np.float32)/255.0
	lum = 0.2126*rgba[..., 0] + 0.7152*rgba[..., 1] + 0.0722*rgba[..., 2]
	return lum, rgba[..., 3]

