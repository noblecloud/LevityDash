"""`type: polar`: a plot whose angle is a direction or a time of day and whose radius is a value.

```yaml
- type: polar
  plot: rose                  # rose | trail | clock | carousel | radar
  direction: environment.wind.direction.direction   # rose and trail
  speed: environment.wind.speed.speed               # rose and trail; a key or an expression
  window: today               # today | 24h | +24h | 3d
  sectors: 16                 # rose: petals round the compass
  rings: 4                    # about this many value rings
  max: 30                     # outer ring: percent of time (rose), speed (trail), value (clock)
  gradient: WindSpeedGradient # colours by speed (rose, trail) or by value (clock)
  form: spokes                # rose: spokes | petals | dial | classic
  style: plain                # plain | vivid: vivid adds a soft glow under the petals and the trail
  facing: S                   # the bearing drawn at the top (rose and trail; the radar has it too)
```

Every label on the plots is sized as a share of the plot's radius, so it is the same card at any
size: the cardinals and ring values are set to be read across a room, the hour stamps and the small
line under the centre value to be read up close.

```yaml
- type: polar
  plot: clock
  key: environment.temperature.temperature
  span: 24                    # 24 | 12 hours round the face
  top: noon                   # noon | midnight, for a 24 hour face
  daylight: true              # a lit pie from today's sunrise to sunset behind the line
  accent: '#ff9124'           # the line, when there is no gradient
```

```yaml
- type: polar
  plot: carousel
  direction: environment.wind.direction.direction   # one current value, not a series
  view: 120                   # degrees across the strip
  compass: 16                 # letters: 4 | 8 | 16
  legend: true                # the bearing and its name under the pointer
```

```yaml
- type: polar
  plot: radar
  prefix: aircraft            # the slots to read: aircraft.1.bearing, aircraft.1.distance, ... aircraft.N.callsign
  slots: 20                   # how many slots to read, from the nearest
  max: 50                     # the rim, in the slots' distance unit (nautical miles for the Aircraft plugin)
  rings: 4
  labels: 6                   # name this many of the nearest; 0 for none
  ceiling: 40000              # altitude that takes the last colour of the gradient (feet)
  max-altitude: 10000         # leave out anything above this (feet; military still shows); 0 or absent for none
  sweep: true                 # a sweep line turning once every 8 seconds
  glyphs: true                # a silhouette of each aircraft's kind, turned to its heading; false for dots
  glyph-scale: 1              # a multiplier on the silhouette's size, so the traffic reads from across a room
  trail: true                 # draw `prefix.N.path` as a line behind each blip, fading with age
  facing: S                   # the bearing drawn at the top; unset follows the plugin, then the display's
  basemap: outline            # off | outline | roads: coast, land and borders, and optionally the major roads
```

Click a blip to open its details (type, category, altitude, speed, heading, distance, bearing), and click it again
to close them. Click the radar's empty sky to open the whole radar larger, over the dashboard: the same disc and
blips, filling the screen, with the details panel available there too. Click outside the disc, or the empty sky
inside it, to close that. The radar keeps no state of its own: the next slot ranking moves the panel with the plane.

A radar puts each thing at its bearing from you and its distance from the middle, out to `max`; north is up unless
`facing` says otherwise (see below). It
reads current values, not series: for each slot `N` of `prefix` the keys `prefix.N.bearing`, `.distance`, `.altitude`,
`.heading`, `.speed`, `.callsign`, `.type` and `.category`, with `prefix.count` saying how many slots are filled (the `Aircraft`
plugin publishes exactly these). The colour follows altitude through `gradient` (or the theme's cool-to-hot
ramp), the short tail follows heading and speed. `legend: false` drops the count in the corner and `altitudes: false`
the flight level after each name.

`facing` is the compass bearing the radar draws at the top — a number clockwise from north or a compass point
(`S`, `SSW`). Unset, it follows the plugin's own setting (`[Aircraft] facing`) and then `[Display] facing-direction`
in config.toml, so the scope reads the way the screen looks; unset everywhere is north up. `lib/facing.py` holds the
order for every direction-dependent item.

`basemap` draws the ground under the blips, centred on the same `[Location]` the radar is and out to `max`: `off`
(the default) leaves the radar as it was, `outline` draws land, coasts and borders, and `roads` adds the major roads.
Natural Earth is public domain; the roads are OpenStreetMap (ODbL), credited in the corner when they are shown.
The vectors are fetched once on a worker, cached in the user cache directory (`LEVITY_BASEMAP_CACHE` overrides it)
and refreshed weekly, so launch never waits; with no cache and no network the radar simply draws bare. Stroke widths
and colours are shares of the plot radius and theme tokens, so it follows the card and the theme.

To show the radar only while something is overhead, give the item `when: aircraft.active` (the Aircraft plugin holds it
on for `hold` seconds after the last plane leaves, so the radar does not blink); `when: aircraft.near > 0` is the same
without the hold, and `when: aircraft.count > 0` any plane in range.

The carousel is a strip of compass letters that slides so the current direction stays under a pointer
in the middle (`[w N e]`). It reads one live value (`lib/valuesource.py`), not a series, and slides the
short way round, so 350 to 10 does not spin through south.

The other plots read whole series from the dispatcher (`feed.SeriesFeed`), so they draw the same
values a graph of that key would. `key`, `direction` and `speed` also take an expression over keys
(`key: environment.temperature.temperature - environment.temperature.dewpoint`, `speed: max(a, b)`).
It is evaluated at every sample time (`series.derive`), because a computed key holds one value and no
history. A time where an input has no sample yet is left out. Maths lives in `geometry.py` and the painting in `draw.py`; this
file reads the settings, owns the feeds and chooses what to hand to the painter.
"""
import math
import os
import time
from datetime import datetime, timedelta
from typing import Any, Optional

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib import facing as facingLib
from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import Color, Gradient, theme
from LevityDash.lib.ui.frontends.PySide.flipbook import Flipbook
from LevityDash.lib.ui.frontends.PySide.utils import cacheItem
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import basemap, basemap_paint, draw, radar
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import Series, openCurrent, openFeed, openValue
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.geometry import (
	parseWindow, roseBins, windowBounds,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.loader import Loader
from LevityDash.lib.utils.shared import now as localNow

#: What a radar reads from each slot, and whether it is text.
_RADAR_FIELDS = {'callsign': True, 'type': True, 'category': True, 'bearing': False, 'distance': False, 'altitude': False, 'heading': False, 'speed': False, 'path': True, 'military': False}
_SWEEP_SECONDS = 8.0
#: `LEVITY_BAKE=0` draws the sweep live instead of from frames baked on workers.
_BAKE = os.environ.get('LEVITY_BAKE', '1') != '0'

__all__ = ['Polar']

log = LevityPluginLog.getChild('Polar')

_PLOTS = ('rose', 'trail', 'clock', 'carousel', 'radar')


def _aboveLimit(values: dict, slot: int, limit: float) -> bool:
	"""True for a radar slot above `limit` feet (0 for none), unless the slot is military."""
	if limit <= 0:
		return False
	return (values.get(('altitude', slot)) or 0) > limit and not values.get(('military', slot))


def _oneOf(name: str, value, allowed: tuple):
	if value not in allowed:
		raise ValueError(f'{name} is one of {", ".join(map(str, allowed))}, not {value!r}')
	return value


def _expression(name: str, value) -> Optional[str]:
	"""The text of a key or an expression over keys, or None. Text that is neither says why."""
	if value is None or str(value).strip() == '':
		return None
	text = str(value).strip()
	try:
		Expression.parse(text)
	except ExpressionError as error:
		raise ValueError(f'{name}: {error}') from None
	return text


def _plain(value) -> Optional[float]:
	"""A number from whatever a key holds: a measurement's value, or a plain number."""
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import number
	return number(value)


class Polar(Panel, tag='polar'):
	"""A polar plot panel. The settings are listed in the module docstring."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._plot = 'rose'
		self._key = None
		self._direction = None
		self._speed = None
		self._window = 'today'
		self._sectors = 16
		self._rings = 4
		self._max = None
		self._min = None
		self._gradient = None
		self._accent = None
		self._compass = 8
		self._span = 24
		self._top = 'noon'
		self._smooth = True
		self._stamps = 6
		self._legend = True
		self._marks = True
		self._daylight = True
		self._view = 120.0
		self._shown: Optional[float] = None
		self._slide = None
		self._source = None
		self._sourceText = None
		self._prefix = 'aircraft'
		self._facing: Optional[float] = None
		self._facingDeg: Optional[float] = None
		self._facingWarned = False
		self._slots = 20
		self._labels = 6
		self._ceiling = 40000.0
		self._maxAltitude = 0.0
		self._sweep = False
		self._levels = True
		self._glyphs = True
		self._glyphScale = 1.0
		self._trail = True
		self._basemap = 'off'
		self._basemapImage = None
		self._basemapCredit = None
		self._basemapKey = None
		self._basemapTried = None
		self._basemapAt = 0.0
		self._basemapLoader = None
		self._basemapWarned = False
		self._basemaps: dict = {}  # key -> (image, credit): one per disc size, so the panel and its popover keep their own
		self._basemapTriedAt: dict = {}
		self._radarParts: tuple = ()
		self._selected: Optional[int] = None
		self._overlay = None
		self._sweepTimer = None
		self._style = 'plain'
		self._form = 'spokes'
		self._radarSources: list = []
		self._radarValues: dict = {}
		self._feeds: dict[str, object] = {}
		self._feedText: dict[str, str] = {}
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._basemapLoader = Loader(workers=1)
		# A clock face's hand moves; a minute is coarse enough and the timer is made on the GUI thread.
		self._clock = QTimer(interval=60_000)
		self._clock.timeout.connect(self.update)
		self._clock.start()
		# Every change calls `update()`, which drops the cached pixmap; between changes a repaint caused by
		# another item costs a blit, not the whole plot again.
		cacheItem(self)
		self._connect()

	@property
	def isEmpty(self) -> bool:
		return False

	def refresh(self):
		# A changed `facing`, or a changed plugin or global setting, is read again on the next paint.
		self._facingDeg = None
		self.update()

	def _changed(self):
		self.update()

	def _connectDirection(self):
		"""The carousel reads one live value, so it takes a value feed, not a series feed."""
		text = self._direction if self._plot == 'carousel' else None
		if text == self._sourceText:
			return
		self._dropSource()
		self._sourceText = text
		if text:
			try:
				self._source = openValue(text, self._follow)
			except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
				log.warning(f'polar direction {text!r}: {error!r}; it shows no data')

	def _connectRadar(self):
		"""A radar reads one current value per field per slot, so it opens a value source for each."""
		wanted = (self._prefix, self._slots) if self._plot == 'radar' else None
		if wanted == getattr(self, '_radarWanted', None):
			self._startSweep()
			return
		self._dropRadar()
		self._radarWanted = wanted
		self._startSweep()
		if wanted is None:
			return
		keys = [('count', None, f'{self._prefix}.count')]
		keys += [(field, n, f'{self._prefix}.{n}.{field}') for n in range(1, self._slots + 1) for field in _RADAR_FIELDS]
		for field, slot, key in keys:
			try:
				source = openCurrent(key, lambda value, field=field, slot=slot: self._radarChanged(field, slot, value))
			except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
				log.warning(f'polar radar {key!r}: {error!r}; it shows no data')
				continue
			if not source.opened:
				continue
			self._radarSources.append(source)
			self._radarChanged(field, slot, source.get())

	def _radarChanged(self, field: str, slot, value):
		if type(value).__name__ == 'UnsetType':
			return
		if value is None:  # the key lost its reading, or a stand-in has none
			if self._radarValues.pop((field, slot), None) is not None:
				Polar._scheduleRadarRepaint(self)
			return
		if _RADAR_FIELDS.get(field, False):  # the field table says which slots hold text, so a new one cannot be missed
			value = str(value).strip()
		else:
			value = _plain(value)
			if value is None:
				return
		if (field, slot) in self._radarValues and self._radarValues[(field, slot)] == value:
			return  # the plugin republishes every slot's every field: only a change is worth a repaint
		self._radarValues[(field, slot)] = value
		Polar._scheduleRadarRepaint(self)

	def _scheduleRadarRepaint(self):
		# One repaint for the whole batch (a poll sets ~8 fields of 15 slots), a quarter second at the latest.
		timer = getattr(self, '_radarRepaint', None)
		if timer is None:
			timer = self._radarRepaint = QTimer()
			timer.setSingleShot(True)
			timer.setInterval(250)
			timer.timeout.connect(lambda: Polar._radarRepaintNow(self))
		if not timer.isActive():
			from LevityDash.lib.utils.shared import startTimerSafe
			startTimerSafe(timer)

	def _radarRepaintNow(self):
		self.update()
		if self._overlay is not None:
			self._overlay.update()

	def _dropRadar(self):
		sources, self._radarSources = self._radarSources, []
		for source in sources:
			try:
				source.close()
			except Exception:  # noqa: BLE001
				pass
		self._radarValues.clear()

	def _startSweep(self):
		on = self._plot == 'radar' and self._sweep
		if on and self._sweepTimer is None:
			# The sweep is an item of its own between the radar's still layers (see `RadarPart`): a turn repaints the
			# slice it leaves and the slice it enters, from the cached layers, instead of the whole radar 15 times a second.
			if not self._radarParts:
				self._radarParts = makeRadarParts(self, self, lambda: QRectF(self.rect()))
			self._sweepTimer = QTimer(interval=66)
			self._sweepTimer.timeout.connect(self._sweepTick)
			self._sweepTimer.start()
		elif not on and self._sweepTimer is not None:
			self._sweepTimer.stop()
			self._sweepTimer = None
		if not on and self._radarParts:
			dropRadarParts(self._radarParts)
			self._radarParts = ()
			super().update()

	def _sweepTick(self):
		"""Turn the sweep: the popover's when it is open (it covers the panel), else the panel's."""
		overlay = self._overlay
		parts = getattr(overlay, '_radarParts', ()) if overlay is not None else self._radarParts
		for part in parts:
			if part.part == 'sweep':
				part.tick()

	def update(self, *args):
		"""Repaint, and with it the radar's own layers (an item's `update()` does not reach its children)."""
		super().update(*args)
		for part in self._radarParts:
			part.refresh()

	def _dropSource(self):
		source, self._source = self._source, None
		if source is not None:
			source.close()

	def _follow(self, target: Optional[float]):
		"""Slide the carousel to a new direction, the short way round the circle. None: there is no reading, so it empties."""
		if target is None:
			if self._slide is not None:
				self._slide.stop()
			self._shown = None
			self.update()
			return
		target %= 360
		if self._shown is None or not self.isVisible():
			self._shown = target
			self.update()
			return
		start = self._shown
		delta = ((target - start + 180) % 360) - 180
		if self._slide is not None:
			self._slide.stop()
		if abs(delta) < 0.01:
			return
		self._slide = QVariantAnimation(self, startValue=0.0, endValue=delta, duration=700)
		self._slide.setEasingCurve(QEasingCurve.Type.InOutCubic)
		self._slide.valueChanged.connect(lambda step, start=start: self._step(start + step))
		self._slide.start()

	def _step(self, degrees: float):
		self._shown = float(degrees) % 360
		self.update()

	# -- data ---------------------------------------------------------------------------------

	def _connect(self):
		"""Open a feed for each key the current plot reads, and close the ones it no longer reads.

		A key is a key or an expression over keys (`temperature - dewpoint`); an expression is
		evaluated at every sample, so the plot gets a whole series, not one value."""
		wanted = {
			'rose': {'direction': self._direction, 'speed': self._speed},
			'trail': {'direction': self._direction, 'speed': self._speed},
			'clock': {'value': self._key},
			'carousel': {},
			'radar': {},
		}[self._plot]
		wanted = {name: key for name, key in wanted.items() if key}
		self._connectDirection()
		self._connectRadar()
		for name in list(self._feeds):
			if wanted.get(name) != self._feedText.get(name):
				self._feeds.pop(name).close()
				self._feedText.pop(name, None)
		for name, key in wanted.items():
			if name not in self._feeds:
				try:
					self._feeds[name] = openFeed(str(key), self._changed)
					self._feedText[name] = str(key)
				except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
					log.warning(f'polar {name} {key!r}: {error!r}; it shows no data')
		self.update()

	def release(self):
		"""Stop the clock and let go of every feed. A dashboard reload and `delete` both end here."""
		self._clock.stop()
		if self._sweepTimer is not None:
			self._sweepTimer.stop()
			self._sweepTimer = None
		self._dropRadar()
		self._radarWanted = None
		if self._basemapLoader is not None:
			self._basemapLoader.close()
			self._basemapLoader = None
		self._basemapImage = None
		self._basemaps.clear()
		if self._radarParts:
			dropRadarParts(self._radarParts)
			self._radarParts = ()
		if self._slide is not None:
			self._slide.stop()
		self._dropSource()
		for feed in self._feeds.values():
			feed.close()
		self._feeds.clear()
		self._feedText.clear()

	def delete(self):
		self.release()
		super().delete()

	def _series(self, name: str) -> Series:
		feed = self._feeds.get(name)
		return feed.series if feed is not None else Series()

	def _windowed(self, series: Series) -> Series:
		start, end = windowBounds(parseWindow(self._window), localNow())
		return series.between(start, end)

	# -- settings -----------------------------------------------------------------------------

	@StateProperty(key='plot', default='rose', allowNone=False, after=_connect, repr=True)
	def plot(self) -> str:
		return self._plot

	@plot.setter
	def plot(self, value: str):
		self._plot = value

	@plot.decode
	def plot(self, value) -> str:
		return _oneOf('plot', str(value).lower(), _PLOTS)

	@StateProperty(key='key', default=None, after=_connect, repr=True)
	def key(self) -> Optional[str]:
		return self._key

	@key.setter
	def key(self, value: Optional[str]):
		self._key = value

	@key.decode
	def key(self, value) -> Optional[str]:
		return _expression('key', value)

	@StateProperty(key='direction', default=None, after=_connect, repr=True)
	def direction(self) -> Optional[str]:
		return self._direction

	@direction.setter
	def direction(self, value: Optional[str]):
		self._direction = value

	@direction.decode
	def direction(self, value) -> Optional[str]:
		return _expression('direction', value)

	@StateProperty(key='speed', default=None, after=_connect, repr=True)
	def speed(self) -> Optional[str]:
		return self._speed

	@speed.setter
	def speed(self, value: Optional[str]):
		self._speed = value

	@speed.decode
	def speed(self, value) -> Optional[str]:
		return _expression('speed', value)

	@StateProperty(key='prefix', default='aircraft', allowNone=False, after=_connect)
	def prefix(self) -> str:
		return self._prefix

	@prefix.setter
	def prefix(self, value: str):
		self._prefix = value

	@prefix.decode
	def prefix(self, value) -> str:
		text = str(value).strip().strip('.')
		if not text:
			raise ValueError('prefix is the start of the keys a radar reads, like aircraft')
		return text

	@StateProperty(key='facing', default=None, after=refresh)
	def facing(self) -> Optional[float]:
		"""The compass bearing drawn at the top of this plot, in degrees clockwise from north, or None.

		None follows the plugin's own ``facing`` (``[Aircraft] facing``) and then ``[Display] facing-direction`` in
		config.toml; see `lib/facing.py`. Unset everywhere is north up, the radar's long-standing picture. The rose
		and the trail read it too: ``facing: 180`` puts south at the top and turns the petals and the letters with it.
		"""
		return self._facing

	@facing.setter
	def facing(self, value: Optional[float]):
		self._facing = value

	@facing.decode
	def facing(self, value) -> Optional[float]:
		# Parsed when the dashboard loads, so a compass point that is not one is reported then, not on every paint.
		return facingLib.parseFacing(value, 'facing')

	@StateProperty(key='slots', default=20, allowNone=False, after=_connect)
	def slots(self) -> int:
		return self._slots

	@slots.setter
	def slots(self, value: int):
		self._slots = value

	@slots.decode
	def slots(self, value) -> int:
		return max(1, min(60, int(value)))

	@StateProperty(key='labels', default=6, allowNone=False, after=refresh)
	def labels(self) -> int:
		return self._labels

	@labels.setter
	def labels(self, value: int):
		self._labels = value

	@labels.decode
	def labels(self, value) -> int:
		return max(0, int(value))

	@StateProperty(key='ceiling', default=40000.0, allowNone=False, after=refresh)
	def ceiling(self) -> float:
		return self._ceiling

	@ceiling.setter
	def ceiling(self, value: float):
		self._ceiling = value

	@ceiling.decode
	def ceiling(self, value) -> float:
		value = float(value)
		if value <= 0:
			raise ValueError(f'ceiling is above zero, not {value}')
		return value

	@StateProperty(key='max-altitude', default=0.0, allowNone=False, after=refresh)
	def maxAltitude(self) -> float:
		"""Blips above this altitude (feet) are left out of this radar only; 0 for none. Military ones always show."""
		return self._maxAltitude

	@maxAltitude.setter
	def maxAltitude(self, value: float):
		self._maxAltitude = value

	@maxAltitude.decode
	def maxAltitude(self, value) -> float:
		value = float(value or 0)
		if value < 0:
			raise ValueError(f'max-altitude is 0 or more, not {value}')
		return value

	@StateProperty(key='sweep', default=False, allowNone=False, after=_connect)
	def sweep(self) -> bool:
		return self._sweep

	@sweep.setter
	def sweep(self, value: bool):
		self._sweep = bool(value)

	@StateProperty(key='glyphs', default=True, allowNone=False, after=refresh)
	def glyphs(self) -> bool:
		return self._glyphs

	@glyphs.setter
	def glyphs(self, value: bool):
		self._glyphs = bool(value)

	@StateProperty(key='glyph-scale', default=1.0, allowNone=False, after=refresh)
	def glyphScale(self) -> float:
		return self._glyphScale

	@glyphScale.setter
	def glyphScale(self, value: float):
		self._glyphScale = value

	@glyphScale.decode
	def glyphScale(self, value) -> float:
		return max(0.1, min(6.0, float(value)))

	@StateProperty(key='trail', default=True, allowNone=False, after=refresh)
	def trail(self) -> bool:
		return self._trail

	@trail.setter
	def trail(self, value: bool):
		self._trail = bool(value)

	def _basemapChanged(self):
		self._basemapImage = None
		self._basemapCredit = None
		self._basemapKey = None
		self._basemapTried = None
		self._basemaps.clear()
		self._basemapTriedAt.clear()
		self.update()
		if self._overlay is not None:
			self._overlay.update()

	@StateProperty(key='basemap', default='off', allowNone=False, after=_basemapChanged)
	def basemap(self) -> str:
		"""What to draw under the radar: ``off`` (nothing), ``outline`` (land, coast, borders) or ``roads``."""
		return self._basemap

	@basemap.setter
	def basemap(self, value: str):
		self._basemap = value

	@basemap.decode
	def basemap(self, value) -> str:
		return _oneOf('basemap', str(value).strip().lower(), basemap.BASEMAP_MODES)

	@StateProperty(key='altitudes', default=True, allowNone=False, after=refresh)
	def altitudes(self) -> bool:
		return self._levels

	@altitudes.setter
	def altitudes(self, value: bool):
		self._levels = bool(value)

	@StateProperty(key='window', default='today', allowNone=False, after=refresh)
	def window(self) -> str:
		return self._window

	@window.setter
	def window(self, value: str):
		self._window = value

	@window.decode
	def window(self, value) -> str:
		parseWindow(value)
		return str(value)

	@StateProperty(key='sectors', default=16, allowNone=False, after=refresh)
	def sectors(self) -> int:
		return self._sectors

	@sectors.setter
	def sectors(self, value: int):
		self._sectors = value

	@sectors.decode
	def sectors(self, value) -> int:
		return _oneOf('sectors', int(value), (4, 8, 12, 16, 24, 32))

	@StateProperty(key='rings', default=4, allowNone=False, after=refresh)
	def rings(self) -> int:
		return self._rings

	@rings.setter
	def rings(self, value: int):
		self._rings = value

	@rings.decode
	def rings(self, value) -> int:
		return max(1, min(12, int(value)))

	@StateProperty(key='max', default=None, after=refresh)
	def max(self) -> Optional[float]:
		return self._max

	@max.setter
	def max(self, value: Optional[float]):
		self._max = value

	@max.decode
	def max(self, value) -> Optional[float]:
		return None if value is None else float(value)

	@StateProperty(key='min', default=None, after=refresh)
	def min(self) -> Optional[float]:
		return self._min

	@min.setter
	def min(self, value: Optional[float]):
		self._min = value

	@min.decode
	def min(self, value) -> Optional[float]:
		return None if value is None else float(value)

	@StateProperty(key='gradient', default=None, after=refresh, decoder=Gradient.decode)
	def gradient(self) -> Optional[Gradient]:
		return self._gradient

	@gradient.setter
	def gradient(self, value: Optional[Gradient]):
		self._gradient = value

	@StateProperty(key='accent', default=None, after=refresh)
	def accent(self) -> Optional[Color]:
		return self._accent

	@accent.setter
	def accent(self, value: Optional[Color]):
		self._accent = value

	@accent.decode
	def accent(self, value) -> Optional[Color]:
		return None if value is None else Color.decode(value)

	@accent.encode
	def accent(self, value: Optional[Color]) -> Optional[str]:
		return None if value is None else str(value)

	@StateProperty(key='compass', default=8, allowNone=False, after=refresh)
	def compass(self) -> int:
		return self._compass

	@compass.setter
	def compass(self, value: int):
		self._compass = value

	@compass.decode
	def compass(self, value) -> int:
		return _oneOf('compass', int(value), (4, 8, 16))

	@StateProperty(key='span', default=24, allowNone=False, after=refresh)
	def span(self) -> int:
		return self._span

	@span.setter
	def span(self, value: int):
		self._span = value

	@span.decode
	def span(self, value) -> int:
		return _oneOf('span', int(value), (12, 24))

	@StateProperty(key='top', default='noon', allowNone=False, after=refresh)
	def top(self) -> str:
		return self._top

	@top.setter
	def top(self, value: str):
		self._top = value

	@top.decode
	def top(self, value) -> str:
		return _oneOf('top', str(value).lower(), ('noon', 'midnight'))

	@StateProperty(key='view', default=120.0, allowNone=False, after=refresh)
	def view(self) -> float:
		return self._view

	@view.setter
	def view(self, value: float):
		self._view = value

	@view.decode
	def view(self, value) -> float:
		value = float(value)
		if not 20 <= value <= 360:
			raise ValueError(f'view is 20 to 360 degrees, not {value}')
		return value

	@StateProperty(key='smooth', default=True, allowNone=False, after=refresh)
	def smooth(self) -> bool:
		return self._smooth

	@smooth.setter
	def smooth(self, value: bool):
		self._smooth = bool(value)

	@StateProperty(key='stamps', default=6, allowNone=False, after=refresh)
	def stamps(self) -> int:
		return self._stamps

	@stamps.setter
	def stamps(self, value: int):
		self._stamps = value

	@stamps.decode
	def stamps(self, value) -> int:
		return max(0, int(value))

	@StateProperty(key='legend', default=True, allowNone=False, after=refresh)
	def legend(self) -> bool:
		return self._legend

	@legend.setter
	def legend(self, value: bool):
		self._legend = bool(value)

	@StateProperty(key='form', default='spokes', allowNone=False, after=refresh)
	def form(self) -> str:
		"""Rose: ``spokes`` (default), ``petals``, ``dial`` or ``classic``."""
		return self._form

	@form.setter
	def form(self, value: str):
		self._form = value

	@form.decode
	def form(self, value) -> str:
		return _oneOf('form', str(value).lower(), draw.ROSE_FORMS)

	@StateProperty(key='style', default='plain', allowNone=False, after=refresh)
	def style(self) -> str:
		"""``plain`` (the quiet default) or ``vivid`` (a soft glow under the petals and the trail)."""
		return self._style

	@style.setter
	def style(self, value: str):
		self._style = value

	@style.decode
	def style(self, value) -> str:
		return _oneOf('style', str(value).lower(), ('plain', 'vivid'))

	@StateProperty(key='daylight', default=True, allowNone=False, after=refresh)
	def daylight(self) -> bool:
		"""Clock: light the face between today's sunrise and sunset."""
		return self._daylight

	@daylight.setter
	def daylight(self, value: bool):
		self._daylight = bool(value)

	@StateProperty(key='marks', default=True, allowNone=False, after=refresh)
	def marks(self) -> bool:
		return self._marks

	@marks.setter
	def marks(self, value: bool):
		self._marks = bool(value)

	# -- painting -----------------------------------------------------------------------------

	def _look(self) -> draw.Look:
		active = theme.active()
		accent = self._accent.QColor if self._accent is not None else active.color('accent').QColor
		return draw.Look(
			text=active.color('text').QColor, muted=active.color('muted').QColor, faint=active.color('faint').QColor,
			rule=active.color('rule').QColor, accent=accent, background=active.color('background').QColor,
			display=active.font('display'), mono=active.font('mono'),
			ramp=tuple(active.color(t).QColor for t in ('info', 'good', 'warn', 'bad')),
		)

	def _colorFor(self, look: draw.Look, series: Series, lo: float, hi: float):
		"""A function from a value to its colour: the gradient when there is one, else the theme's cool-to-hot ramp."""
		gradient = self._gradient
		if gradient is not None:
			if gradient.hasUnits and series.cls is not None:
				gradient = gradient.resolve(series.cls)
			return lambda value: gradient.get_color_for_value(value).QColor
		span = (hi - lo) or 1.0
		return lambda value: draw.rampColor(look.ramp, (value - lo) / span)

	def paint(self, painter: QPainter, option, widget=None):
		rect = QRectF(self.rect())
		if rect.width() < 8 or rect.height() < 8:
			return
		look = self._look()
		try:
			match self._plot:
				case 'rose':
					self._paintRose(painter, look, rect)
				case 'trail':
					self._paintTrail(painter, look, rect)
				case 'clock':
					self._paintClock(painter, look, rect)
				case 'radar':
					self._paintRadar(painter, look, rect)
				case 'carousel':
					draw.drawCarousel(painter, look, rect, self._shown, self._view, self._compass, self._legend)
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if getattr(self, '_paintError', None) != repr(error):
				self._paintError = repr(error)
				log.exception(f'polar {self._plot} failed to paint: {error!r}')

	def _blips(self) -> list:
		"""The filled slots as `radar.Blip`s: the first `count` of them, or every slot with a name when there is no count."""
		values = self._radarValues
		count = values.get(('count', None))
		blips = []
		for n in range(1, self._slots + 1):
			name = values.get(('callsign', n))
			distance = values.get(('distance', n))
			bearing = values.get(('bearing', n))
			if distance is None or bearing is None or distance <= 0 or (count is not None and n > count) or name == '':
				continue
			if _aboveLimit(self._radarValues, n, getattr(self, '_maxAltitude', 0.0)):
				continue
			blips.append(radar.Blip(
				name or '?', bearing, distance, values.get(('altitude', n), 0.0),
				values.get(('heading', n), 0.0), values.get(('speed', n), 0.0),
				values.get(('type', n), ''), values.get(('category', n), ''), slot=n,
			))
		return blips

	def _popoverRows(self, blip: radar.Blip) -> list[tuple[str, str]]:
		"""The lines under a blip's name: only what the slot published, in its own units."""
		rows = []
		if blip.kind:
			rows.append(('Type', blip.kind))
		category = self._radarValues.get(('category', blip.slot))
		if category:
			rows.append(('Category', str(category)))
		rows.append(('Altitude', f'{blip.altitude:,.0f} ft'))
		rows.append(('Speed', f'{blip.speed:,.0f} kt'))
		rows.append(('Heading', f'{blip.heading:,.0f}°'))
		rows.append(('Distance', f'{blip.distance:.1f} nmi'))
		rows.append(('Bearing', f'{blip.bearing:,.0f}°'))
		return rows

	def _pluginFacing(self) -> Any:
		"""The ``facing`` a plugin for this radar's prefix publishes, if it has one (the Aircraft plugin does)."""
		try:
			from LevityDash import LevityDashboard
			plugin = LevityDashboard.plugins.get(self._prefix.capitalize())
		except Exception:  # noqa: BLE001 - no plugins yet (a render, a test): the item and the global still apply
			return None
		return getattr(plugin, 'facing', None)

	def radarFacing(self) -> float:
		"""The bearing drawn at the top of the radar: this item's `facing`, else the plugin's, else the global.

		See `lib/facing.py` for the precedence. An unreadable setting is logged once and the radar stays north up,
		rather than silently ignoring a typo for ever.
		"""
		return self.facingDegrees()

	def facingDegrees(self) -> float:
		"""The bearing drawn at the top of this plot, in degrees clockwise from north (0 is north up).

		Every direction-dependent plot reads its orientation from here — the radar, and the rose and
		trail — so `facing` means the same thing everywhere. The order is `lib/facing.py`'s: the item's
		own `facing`, then the plugin's setting (only the Aircraft plugin has one), then
		``[Display] facing-direction``.
		"""
		if self._facingDeg is None:
			plugin = self._pluginFacing() if getattr(self, '_plot', 'radar') == 'radar' else None
			try:
				self._facingDeg = facingLib.resolveFacing(self._facing, plugin, default=0.0) or 0.0
			except facingLib.FacingError as error:
				if not self._facingWarned:
					self._facingWarned = True
					log.error(f'radar {self.stateName or "polar"}: {error}; drawing north up')
				self._facingDeg = 0.0
		return self._facingDeg

	def _basemapCenter(self) -> Optional[tuple[float, float]]:
		"""The radar's centre: the plugin's location, else `[Location]`. None when neither is known."""
		try:
			from LevityDash import LevityDashboard
			plugin = LevityDashboard.plugins.get(self._prefix.capitalize())
		except Exception:  # noqa: BLE001 - no plugins yet (a render, a test); the configured location still applies
			plugin = None
		try:
			location = getattr(plugin, 'location', None)
		except Exception:  # noqa: BLE001 - a plugin with no usable location must not break the paint
			location = None
		if location:
			try:
				lat, lon = float(location[0]), float(location[1])
			except (TypeError, ValueError, IndexError):
				pass
			else:
				if math.isfinite(lat) and math.isfinite(lon):
					return lat, lon
		from LevityDash.lib import locationtext
		return locationtext.configured()

	def _basemapStyleKey(self, look: draw.Look) -> tuple[int, int]:
		return look.muted.rgba(), look.faint.rgba()

	def _ensureBasemap(self, rect: QRectF, look: draw.Look):
		"""The key of the basemap this view needs; asks a worker for it if it is not here or in flight. Never blocks.

		The panel and its enlarged popover are discs of different sizes, so each keeps its own picture: one shared
		"current" basemap made each of them ask for its size in turn and throw the other's away when it arrived, so
		with the popover open the worker redrew the map without end."""
		center = self._basemapCenter() if self._basemap != 'off' and self._plot == 'radar' else None
		if center is None:
			self._basemapImage = None
			self._basemapKey = None
			return None
		top = self.radarTop()
		_, _, radius = radar.plotCircleFor(rect)
		if radius < 12 or top <= 0:
			return None
		key = (
			round(center[0], 4), round(center[1], 4), round(float(top), 4), self._basemap,
			round(radius/8.0)*8.0, self._basemapStyleKey(look),
		)
		self._basemapKey = key
		if key in self._basemaps:
			return key
		loader = self._basemapLoader
		if loader is None or loader.busy(key):
			return key
		# A failed fetch (offline at launch) is retried in an hour, not on every sweep repaint.
		if time.monotonic() - self._basemapTriedAt.get(key, -1e9) < 3600.0:
			return key
		self._basemapTriedAt[key] = time.monotonic()
		self._basemapTried = key
		self._basemapAt = time.monotonic()
		style = basemap_paint.styleFor(look)
		latitude, longitude, range_, mode, _, _ = key

		def job():
			data = basemap.load((latitude, longitude), range_, mode)
			if data.isEmpty:
				return None, ''
			return basemap_paint.render(radius, data, (latitude, longitude), range_, style), data.attribution

		loader.request(key, job, self._basemapArrived)
		return key

	def _basemapArrived(self, key, result, error) -> None:
		"""A worker's basemap, on the GUI thread, kept for its disc size. A failure is silent (and retried in an hour)."""
		image, credit = (None, None) if error is not None else (result or (None, ''))
		if image is None:
			return
		self._basemaps[key] = (image, credit)
		while len(self._basemaps) > 4:
			self._basemaps.pop(next(iter(self._basemaps)))
		self._basemapImage, self._basemapCredit = image, credit
		self.update()
		if self._overlay is not None:
			self._overlay.update()

	def drawRadarInto(self, painter: QPainter, rect: QRectF, part: str = 'all') -> None:
		"""Paint the radar into ``rect``: what the panel draws, and what the enlarged popover draws, so they agree.

		``part`` is `radar.drawRadar`'s: ``under`` and ``over`` are the still layers on either side of a sweep item."""
		look = self._look()
		key = None
		if part != 'over':
			try:
				key = self._ensureBasemap(rect, look)
			except Exception as error:  # noqa: BLE001 - a map problem must never stop the radar painting
				if not self._basemapWarned:
					self._basemapWarned = True
					log.debug(f'radar {self.stateName or "polar"}: basemap unavailable: {error!r}')
		# A picture made for another size still lines up (it is drawn at the plot's diameter) while this one is made.
		image, credit = self._basemaps.get(key) or (self._basemapImage, self._basemapCredit)
		if key is None and self._basemapKey is None:
			image, credit = None, None
		blips = self.radarBlips()
		top = self.radarTop()
		colorFor = self._colorFor(look, Series(), 0.0, self._ceiling)
		sweep = None
		if self._sweep and part == 'all':
			sweep = sweepAngle()
		radar.drawRadar(
			painter, look, rect, blips, top, self._rings, self._compass, colorFor, self._labels, self._levels,
			sweep, legend=self._legend, glyphs=self._glyphs, glyphScale=self._glyphScale,
			paths=self.radarPaths() if self._trail and part != 'under' else None, facing=self.radarFacing(),
			basemap=image, basemapCredit=credit, part=part,
		)
		if part == 'under':
			return
		selected = next((blip for blip in blips if blip.slot == self._selected), None)
		if selected is None:
			self._selected = None
		else:
			radar.drawPopover(painter, look, rect, selected, self._popoverRows(selected), top, self.radarFacing())

	def radarBlips(self) -> list:
		"""The blips a click can land on, in the order the panel draws them."""
		return self._blips()

	def radarPaths(self) -> list:
		"""Each filled slot's trail, from the ``path`` string the plugin publishes: ``[(age, bearing, distance)]``."""
		try:
			from LevityDash.lib.plugins.builtin.Aircraft import decodePath
		except Exception:  # noqa: BLE001 - no Aircraft plugin, no trails; a radar over other keys still draws
			return []
		paths = []
		for n in range(1, self._slots + 1):
			text = self._radarValues.get(('path', n))
			if not text or _aboveLimit(self._radarValues, n, getattr(self, '_maxAltitude', 0.0)):
				continue
			points = decodePath(str(text))
			if len(points) > 1:
				paths.append(points)
		return paths

	def radarTop(self) -> float:
		"""The distance of the rim, in the slots' own unit."""
		return self._max if self._max is not None else 50.0

	def selectRadarSlot(self, slot: Optional[int]) -> None:
		"""Open a slot's details, or close them with None; the enlarged popover follows the panel."""
		self._selected = slot
		self.update()
		if self._overlay is not None:
			self._overlay.update()

	def openRadarPopover(self) -> None:
		"""Open the radar larger, over the dashboard. One at a time; a second click closes the first."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.popover import RadarPopover
		if self._overlay is not None:
			self._overlay.close()
		scene = self.scene()
		if scene is None:
			return
		self._overlay = RadarPopover(self)
		scene.addItem(self._overlay)

	def _clickRadar(self, pos) -> None:
		"""Click a blip for its details; click the empty sky to open the radar larger."""
		hit = radar.hitBlip(QRectF(self.rect()), self.radarBlips(), self.radarTop(), pos)
		if hit is None:
			self.openRadarPopover()
		else:
			self.selectRadarSlot(None if hit.slot == self._selected else hit.slot)

	def mousePressEvent(self, mouseEvent):
		if self._plot == 'radar' and mouseEvent.button() == Qt.MouseButton.LeftButton:
			self._clickRadar(mouseEvent.pos())
		super().mousePressEvent(mouseEvent)

	def itemChange(self, change, value):
		if change == QGraphicsItem.GraphicsItemChange.ItemSceneChange and value is None and self._overlay is not None:
			self._overlay.close()
		return super().itemChange(change, value)

	def _paintRadar(self, painter, look, rect):
		self.drawRadarInto(painter, rect, 'under' if self._radarParts else 'all')

	def _pairs(self):
		"""Direction and speed samples that share a timestamp, inside the window."""
		directions, speeds = self._windowed(self._series('direction')), self._windowed(self._series('speed'))
		speedAt = dict(zip(speeds.times, speeds.values))
		times, ds, ss = [], [], []
		for when, direction in zip(directions.times, directions.values):
			if when in speedAt:
				times.append(when)
				ds.append(direction)
				ss.append(speedAt[when])
		return times, ds, ss, directions, speeds

	def _paintRose(self, painter, look, rect):
		times, directions, speeds, dirSeries, speedSeries = self._pairs()
		edges = None
		top = max(speeds, default=0.0)
		rose = roseBins(directions, speeds, self._sectors, edges, calmBelow=0.0)
		colorFor = self._colorFor(look, speedSeries, 0.0, max(rose.edges[-1], 1.0))
		binColors = []
		for i, lower in enumerate(rose.edges):
			upper = rose.edges[i + 1] if i + 1 < len(rose.edges) else lower + (rose.edges[1] - rose.edges[0] if len(rose.edges) > 1 else 1)
			binColors.append(colorFor((lower + upper) / 2))
		draw.drawRose(
			painter, look, rect, rose, binColors, speedSeries.unit, self._max, self._rings, self._compass,
			self._series('direction').now, self._legend,
			currentSpeed=speedSeries.now, facing=self.facingDegrees(), style=self._style, form=self._form,
		)

	def _paintTrail(self, painter, look, rect):
		times, directions, speeds, dirSeries, speedSeries = self._pairs()
		if parseWindow(self._window)[0] != 'ahead':
			# A trail is where the wind has been, so a forecast hour does not belong on it.
			cutoff = localNow() + timedelta(minutes=30)
			keep = [i for i, when in enumerate(times) if when <= cutoff]
			times, directions, speeds = [times[i] for i in keep], [directions[i] for i in keep], [speeds[i] for i in keep]
		colorFor = self._colorFor(look, speedSeries, 0.0, max(speeds, default=1.0))
		draw.drawTrail(
			painter, look, rect, times, directions, speeds, speedSeries.unit, colorFor, self._max, self._rings,
			self._compass, self._stamps,
			currentSpeed=speedSeries.now, facing=self.facingDegrees(), style=self._style,
		)

	def _paintClock(self, painter, look, rect):
		series = self._windowed(self._series('value'))
		if len(series):
			lo = self._min if self._min is not None else min(series.values)
			hi = self._max if self._max is not None else max(series.values)
			pad = (hi - lo) * 0.05 or 1.0
			if self._min is None:
				lo -= pad
			if self._max is None:
				hi += pad
		else:
			# No hours to draw yet (a restart before the history is back, or a key that has never had one):
			# the face still appears, with the current value in it, rather than the card going blank.
			lo, hi = 0.0, 1.0
		colorFor = self._colorFor(look, series, lo, hi) if self._gradient is not None else None
		draw.drawClock(
			painter, look, rect, series.times, series.values, series.unit, self._span, self._top,
			lo, hi, self._rings, colorFor, localNow(), self._series('value').now, self._smooth, self._marks,
			self._daylightHours() if self._daylight else None,
		)

	def _daylightHours(self):
		"""Today's sunrise and sunset as hours of the day, from `[Location]`; None if unknown or a polar day."""
		try:
			from LevityDash.lib.config import userConfig
			from LevityDash.lib.plugins.builtin.Astronomy import _sunTimes
			now = localNow()
			rise, sset = _sunTimes(float(userConfig.lat), float(userConfig.lon), now)
		except Exception:  # noqa: BLE001 - no location: no pie
			return None
		if rise is None or sset is None:
			return None
		return rise.hour + rise.minute / 60, sset.hour + sset.minute / 60


def sweepAngle() -> float:
	"""The sweep's bearing now: once round every `_SWEEP_SECONDS`, the same for every radar on the scene."""
	return (time.monotonic() % _SWEEP_SECONDS) / _SWEEP_SECONDS * 360


_OVER_LAYER = os.environ.get('LEVITY_QUICK_RADAR_OVER', '0').lower() in ('1', 'true', 'yes')


class RadarPart(QGraphicsItem):
	"""One layer of a radar with a sweep, over the item that paints the still `under` layer (a panel or its popover).

	``sweep`` is the turning line and its trail, repainted by `tick()` over only the slice it leaves and enters; ``over``
	is the trails, blips and names, cached, so a sweep frame costs two pixmap blits and a small pie, not the whole
	radar. ``area`` gives the rect the radar is drawn in, in the host's coordinates."""

	def __init__(self, host: QGraphicsItem, radar_, part: str, area):
		super().__init__(host)
		self.part = part
		self._radar = radar_
		self._area = area
		self._rect = QRectF(area())
		self._angle = sweepAngle()
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setAcceptHoverEvents(False)
		self.setZValue(1 if part == 'over' else 0)
		if part == 'sweep' or (part == 'over' and _OVER_LAYER):
			self.quickLayer = True   # ('over': the trails, blips and names, with LEVITY_QUICK_RADAR_OVER=1: a data change repaints that picture, not the tiles under it)  # the Quick board shows the turning sweep as a picture of its own, so a turn does not capture the whole card again
		if part == 'over':
			cacheItem(self)

	def boundingRect(self) -> QRectF:
		return self._rect

	def refresh(self) -> None:
		"""The host changed: follow its size and repaint (the over layer's cache is dropped)."""
		rect = QRectF(self._area())
		if rect != self._rect:
			self.prepareGeometryChange()
			self._rect = rect
		self.update()

	_spinning = False   # the Quick board turns this picture itself: `paint` draws the sweep at bearing 0 and `tick` does nothing

	def quickSpin(self):
		"""What the Quick board needs to turn the sweep on the GPU: (milliseconds a turn takes, the pivot in this item's coordinates), or None."""
		if self.part != 'sweep':
			return None
		cx, cy, drawn = radar.sweepPivot(self._rect)
		return (_SWEEP_SECONDS * 1000.0, QPointF(cx, cy)) if drawn else None

	def tick(self) -> None:
		if self._spinning:
			return
		before = self._angle
		self._angle = sweepAngle()
		facing = self._radar.radarFacing()
		self.update(radar.sweepBounds(self._rect, before, facing).united(radar.sweepBounds(self._rect, self._angle, facing)))

	#: Frames of the sweep baked on workers (3 degrees apart): a sweep frame is then one blit.
	_BOOK_FRAMES = 120

	def _bookFrame(self, ratio: float):
		"""The baked picture of the sweep at the current angle, or None (not built yet, too big, or off)."""
		look, facing, rect = self._radar._look(), self._radar.radarFacing(), QRectF(self._rect)
		key = (look, facing, rect.getRect(), ratio)
		try:
			hash(key)
		except TypeError:
			key = (repr(look), facing, rect.getRect(), ratio)
		book = getattr(self, '_book', None)
		if book is None:
			book = self._book = Flipbook(self._BOOK_FRAMES, lambda i: None)
		if key != book._key:
			count = self._BOOK_FRAMES

			def make(i, look=look, facing=facing, rect=rect, ratio=ratio, count=count):
				angle = i * 360.0 / count
				box = radar.sweepBounds(rect, angle, facing).adjusted(-2, -2, 2, 2)
				image = QImage(max(1, round(box.width() * ratio)), max(1, round(box.height() * ratio)), QImage.Format.Format_ARGB32_Premultiplied)
				image.setDevicePixelRatio(ratio)
				image.fill(Qt.GlobalColor.transparent)
				p = QPainter(image)
				p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
				p.translate(-box.topLeft())
				radar.drawSweep(p, look, rect, angle, facing)
				p.end()
				return image, box.topLeft()

			book.start(key, make, estimateBytes=int(rect.width() * rect.height() * ratio * ratio * 4 * 0.4 * count))
		return book.frame(round(self._angle / 360.0 * self._BOOK_FRAMES))

	def paint(self, painter: QPainter, option, widget=None) -> None:
		try:
			if self.part == 'over':
				if getattr(self, '_quickSkip', False) and not getattr(self, '_quickDrawing', False):
					return   # the Quick board shows this layer as a picture of its own
				self._radar.drawRadarInto(painter, self._rect, 'over')
			elif getattr(self, '_quickSkip', False) and not getattr(self, '_quickDrawing', False):
				return   # the Quick board shows the sweep as a layer of its own: not once more inside the card's picture
			elif self._spinning:
				painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
				radar.drawSweep(painter, self._radar._look(), self._rect, 0.0, self._radar.radarFacing())   # the board turns this picture
			else:
				baked = self._bookFrame(painter.device().devicePixelRatioF() if painter.device() is not None else 1.0) if _BAKE else None
				if baked is not None:
					painter.drawImage(baked[1], baked[0])
					return
				painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
				radar.drawSweep(painter, self._radar._look(), self._rect, self._angle, self._radar.radarFacing())
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			log.debug(f'radar {self.part}: {error!r}')


def makeRadarParts(host: QGraphicsItem, radar_, area) -> tuple:
	return RadarPart(host, radar_, 'sweep', area), RadarPart(host, radar_, 'over', area)


def dropRadarParts(parts) -> None:
	# The parts are Python-owned QGraphicsItems with paint/boundingRect overrides: removing
	# and dropping them inside a paint pass frees the wrapper Qt is still walking (see
	# itemLifetime). dispose() takes them out of the scene now and frees them next turn.
	from LevityDash.lib.ui.frontends.PySide import itemLifetime
	for part in parts:
		try:
			itemLifetime.dispose(part)
		except RuntimeError:
			pass
