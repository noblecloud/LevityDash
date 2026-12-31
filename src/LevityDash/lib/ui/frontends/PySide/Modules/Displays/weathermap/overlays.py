"""Overlays for `type: map`: points that come and go on top of the base map and its layer. No Qt: the model of what is
on the map and how it ages, so it can be tested with a clock that is only a number.

```yaml
- type: map
  layer: none                 # a pin map needs no radar underneath; any layer works
  overlays:                   # several at once, drawn in this order
    - source: replay:lightning   # where the points come from (see Sources)
      shape: dot                 # dot | ring | blob | arrow | ship
      color: strike              # a ramp over the point's life (strike | ember | cool), a theme colour or '#rrggbb'
      size: 1                    # a multiplier on the usual size (about 1.2% of the map's shorter side)
      flash: 2s                  # a new point pops and glows this long
      fade: 20m                  # then dims, and is dropped after this long
      floor: 0                   # a point never dims below this share (0..1) before it is dropped
      ttl: 10m                   # a point with an id that has not been updated for this long is dropped
      track: 0                   # seconds of path kept behind a moving point with an id (0 for none)
      label: false               # write the point's label beside it
      max: 500                   # the most points kept; the oldest go first
```

A *point* has a place (`lat`, `lon`) and a `time`, and may have an `id`, a `heading` (degrees clockwise from north), a
`speed` (m/s), a `radius` in metres (how roughly it is placed, drawn as a soft ring) and a `label`. A point **with** an id
replaces the one before it, so a ship that reports again moves; a point **without** one is an event and stays where it
fell until it fades. A point may also carry x/y shares of a picture (for `type: image` pins) or a `value`, `text`, `kind`
and `color` (`kind`: `dot`, `value` in a bubble, `alert` ringed — shared with the picture's `pins:`). The three shapes of life, all from the same settings:

- *lightning*: events, `flash: 2s`, `fade: 20m`: it pops, glows, cools to red and goes.
- *ships*: ids, `ttl: 10m`, `track: 15m`: each report moves the ship; no report for `ttl` and it dims and goes.
- *sightings*: events, `fade: 14d`, `floor: 0.2`: they stay for weeks, quietly, and carry a `radius`.

**Sources.** `replay:lightning`, `replay:ships` and `replay:sightings` make up believable points around the middle of
the view (a storm cell drifting, ships on courses, scattered old reports), to design and test with. Real sources come
from plugins (a plugin hands the map events or tracked points) and are named by their key; they are not wired yet, so
an unknown source draws nothing and warns once.
"""
from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass, field
from typing import Optional, Protocol

__all__ = [
	'Point', 'Layer', 'Source', 'ReplaySource', 'makeSource', 'parseDuration', 'parseLayer', 'RAMPS', 'SHAPES',
	'KINDS', 'formatValue', 'separate',
]

SHAPES = ('dot', 'ring', 'blob', 'arrow', 'ship', 'spark')

#: What a pin is for, shared by map overlays and picture pins: a dot, a dot with its reading in a bubble, or a
#: dot inside an alert ring (optionally with its reading too).
KINDS = ('dot', 'value', 'alert')

#: Colour stops over a point's whole life, newest first. The theme-free ones; anything else is a theme colour or hex.
RAMPS: dict[str, tuple[str, ...]] = {
	'strike': ('#ffffff', '#ffe14d', '#ff9124', '#d03a1a'),
	'ember':  ('#fff2c4', '#ffb347', '#ff6a2a', '#7a1f1f'),
	#: Positioned stops (share of life, colour): white for the first few percent, then quickly yellow, orange, red.
	'storm':  ((0.0, '#ffffff'), (0.012, '#fff27a'), (0.05, '#ffc21a'), (0.16, '#ff7a14'), (0.45, '#f0281e'), (1.0, '#a8123c')),
	'cool':   ('#e8fbff', '#7fe3ff', '#3d8bff', '#3a2f9e'),
}

_UNITS = {'s': 1.0, 'm': 60.0, 'h': 3600.0, 'd': 86400.0, 'w': 7*86400.0}


def parseDuration(value, default: Optional[float] = None) -> float:
	"""Seconds from `90`, `'90'`, `'2s'`, `'20m'`, `'6h'`, `'14d'`, `'2w'`."""
	if value is None:
		if default is None:
			raise ValueError('a duration is missing')
		return default
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		seconds = float(value)
	else:
		text = str(value).strip().lower()
		try:
			seconds = float(text[:-1])*_UNITS[text[-1]] if text and text[-1] in _UNITS else float(text)
		except (ValueError, KeyError):
			raise ValueError(f'{value!r} is not a duration; write seconds or a number with s, m, h, d or w, like 20m') from None
	if seconds < 0 or not math.isfinite(seconds):
		raise ValueError(f'a duration cannot be {value!r}')
	return seconds


@dataclass
class Point:
	lat: float
	lon: float
	time: float                       #: when it happened or was last reported (seconds, the same clock as the layer's `now`)
	id: Optional[str] = None
	heading: Optional[float] = None
	speed: Optional[float] = None
	altitude: Optional[float] = None  #: metres
	radius: Optional[float] = None    #: metres of doubt about the place
	label: Optional[str] = None
	weight: Optional[float] = None
	extra: Optional[dict] = None
	x: Optional[float] = None         #: a place as a 0..1 share of a picture, for items that pin on an image and not a map
	y: Optional[float] = None
	value: Optional[object] = None    #: the reading a `kind: value` or `kind: alert` pin shows (a Measurement or a number)
	text: Optional[str] = None        #: the reading as written, when the caller has already formatted it
	key: Optional[str] = None          #: the key a value pin reads, kept for reference (the item holds the source)
	kind: Optional[str] = None         #: per-point override of `Layer.kind` (`dot`, `value` or `alert`)
	color: Optional[str] = None        #: per-point colour override (a resolved hex or a theme token/ramp)
	anchor: Optional[tuple[float, float]] = None  #: true place in pixels before a collision nudge; leader points here
	prev_text: Optional[str] = None    #: the reading before a change, while `text_phase` runs from 0 to 1
	text_phase: float = 1.0
	text_style: str = 'fade'
	text_direction: int = 1            #: 1 when the new number is higher, -1 when lower
	#: set by the painter: what was last drawn, so only a change repaints
	drawn: Optional[tuple] = field(default=None, repr=False, compare=False)


class Source(Protocol):
	def poll(self, now: float) -> list[Point]:
		"""New or updated points since the last call."""


@dataclass
class Layer:
	"""One overlay: its style, its life rules and the points it holds."""
	source: str = ''
	shape: str = 'dot'
	kind: str = 'dot'
	color: str = 'accent'
	size: float = 1.0
	flash: float = 2.0
	fade: float = 1200.0
	floor: float = 0.0
	ttl: Optional[float] = None
	track: float = 0.0
	label: bool = False
	label_size: float = 1.5    #: label font size as a multiple of the pin's base radius (map default; pictures use 1.05)
	max: int = 500
	points: dict = field(default_factory=dict)
	tracks: dict = field(default_factory=dict)
	_serial: int = 0

	def add(self, points, now: float):
		for point in points:
			if point.id is not None:
				key = str(point.id)
				old = self.points.get(key)
				if old is not None and point.heading is None and (old.lat, old.lon) != (point.lat, point.lon):
					point.heading = bearing(old.lat, old.lon, point.lat, point.lon)   # a ship that did not say, still has a course
				if self.track > 0:
					trail = self.tracks.setdefault(key, deque(maxlen=400))
					if old is not None:
						trail.append((old.lat, old.lon, old.time))
				self.points[key] = point
			else:
				self._serial += 1
				self.points[f'#{self._serial}'] = point
		if len(self.points) > self.max:
			for key, _ in sorted(self.points.items(), key=lambda kv: kv[1].time)[:len(self.points) - self.max]:
				self.points.pop(key, None)
				self.tracks.pop(key, None)

	def drop(self, keys) -> bool:
		"""Remove tracked points by key (a source says they are gone). True when any was held."""
		found = False
		for key in keys:
			found = (self.points.pop(key, None) is not None) or found
			self.tracks.pop(key, None)
		return found

	def lifetime(self, point: Point) -> float:
		return min(self.ttl, self.fade) if point.id is not None and self.ttl else self.fade

	def age(self, point: Point, now: float) -> float:
		return max(0.0, now - point.time)

	def expire(self, now: float) -> bool:
		"""Drop what has lived out its life, and track points that have gone old. True when anything went."""
		gone = [k for k, p in self.points.items() if self.age(p, now) >= self.lifetime(p)]
		for key in gone:
			self.points.pop(key, None)
			self.tracks.pop(key, None)
		if self.track > 0:
			for trail in self.tracks.values():
				while trail and now - trail[0][2] > self.track:
					trail.popleft()
		return bool(gone)

	def strength(self, point: Point, now: float) -> float:
		"""0..1 how present the point is: full while it flashes, then easing down to `floor` over its life."""
		age = self.age(point, now)
		life = self.lifetime(point)
		if age <= self.flash or life <= self.flash:
			return 1.0
		left = 1.0 - (age - self.flash)/(life - self.flash)
		return self.floor + (1.0 - self.floor)*max(0.0, min(1.0, left))

	def phase(self, point: Point, now: float) -> float:
		"""0 when new to 1 at the end of its life: where on the colour ramp it is."""
		life = self.lifetime(point)
		return min(1.0, self.age(point, now)/life) if life > 0 else 1.0

	def flashing(self, point: Point, now: float) -> float:
		"""1 at birth falling to 0 as the flash ends; 0 after."""
		return max(0.0, 1.0 - self.age(point, now)/self.flash) if self.flash > 0 else 0.0

	def busy(self, now: float) -> bool:
		"""Anything still in its flash, so the picture has to move quickly."""
		return any(self.age(p, now) < self.flash for p in self.points.values())


def parseLayer(spec) -> Layer:
	"""A `Layer` from one `overlays:` entry; says what is wrong in words."""
	if not isinstance(spec, dict):
		raise ValueError(f'an overlay is a set of settings (source, shape, ...), not {spec!r}')
	spec = {str(k).lower().replace('_', '-'): v for k, v in spec.items()}
	known = {'type', 'source', 'shape', 'kind', 'color', 'size', 'flash', 'fade', 'floor', 'ttl', 'track', 'label', 'max'}
	if extra := sorted(set(spec) - known):
		raise ValueError(f'overlay setting {extra[0]!r} is not one of {", ".join(sorted(known - {"type"}))}')
	if spec.get('type', 'pins') not in ('pins', 'points'):
		raise ValueError(f"overlay type {spec['type']!r} is not 'pins'")
	shape = str(spec.get('shape', 'dot')).lower()
	if shape not in SHAPES:
		raise ValueError(f'overlay shape {shape!r} is not one of {", ".join(SHAPES)}')
	kind = str(spec.get('kind', 'dot')).lower()
	if kind not in KINDS:
		raise ValueError(f'overlay kind {kind!r} is not one of {", ".join(KINDS)}')
	layer = Layer(
		source=str(spec.get('source', '')),
		shape=shape,
		kind=kind,
		color=str(spec.get('color', 'accent')),
		size=float(spec.get('size', 1.0)),
		flash=parseDuration(spec.get('flash'), 0.0),
		fade=parseDuration(spec.get('fade'), 1200.0),
		floor=min(1.0, max(0.0, float(spec.get('floor', 0.0)))),
		ttl=parseDuration(spec['ttl']) if spec.get('ttl') is not None else None,
		track=parseDuration(spec.get('track'), 0.0),
		label=bool(spec.get('label', False)),
		max=max(1, int(spec.get('max', 500))),
	)
	if layer.size <= 0:
		raise ValueError('overlay size must be above 0')
	if layer.fade <= 0:
		raise ValueError('overlay fade must be above 0')
	return layer


# -- geometry ------------------------------------------------------------------------------------------------------

def formatValue(value, precision: Optional[int] = None, units: bool = True) -> Optional[str]:
	"""A reading as written: a Measurement keeps its unit and precision (unless told otherwise), a plain number is
	written without trailing zeros. Returns None for no value (never '0')."""
	if value is None:
		return None
	try:
		from unitcorn import Measurement
	except Exception:  # noqa: BLE001 - Qt-free tests without unitcorn
		Measurement = None
	if isinstance(Measurement, type) and isinstance(value, Measurement):
		if precision is not None:
			try:
				import copy as _copy
				value = _copy.copy(value)
				value.precision = int(precision)
			except Exception:  # noqa: BLE001
				pass
		try:
			text = str(value)
			if not units:
				text = getattr(value, 'withoutUnit', text)
				symbol = getattr(value, 'unit_symbol', '') or ''
				if symbol and text.endswith(symbol):
					stripped = text[:-len(symbol)].strip()
					if stripped:
						text = stripped
		except Exception:  # noqa: BLE001
			text = str(value)
		return text.strip() or None
	if isinstance(value, bool):
		return str(value)
	try:
		number = float(value)
	except (TypeError, ValueError):
		text = str(value).strip()
		return text or None
	if number != number:  # NaN: nothing to draw
		return None
	if precision is not None:
		return f'{number:.{int(precision)}f}'
	if number == int(number):
		return str(int(number))
	return f'{number:g}'


def separate(boxes, gap: float = 0.0, passes: int = 8, bounds=None):
	"""Move later boxes away from earlier overlapping ones, for pins that would sit on top of each other.

	`boxes` is a list of `(left, top, width, height)` preferred places (pixels); `bounds` is an optional
	`(left, top, right, bottom)` to keep them inside. Returns one `(dx, dy)` offset per box; the anchor (the
	box's preferred place) stays where it was, so the caller can draw a leader from anchor to nudged place.
	The push is along the axis with the smaller overlap, away from the earlier box.
	"""
	offsets = [[0.0, 0.0] for _ in boxes]
	for i in range(len(boxes)):
		if not boxes[i] or boxes[i][2] <= 0 or boxes[i][3] <= 0:
			continue
		for _ in range(passes):
			moved = False
			for j in range(i):
				if not boxes[j] or boxes[j][2] <= 0 or boxes[j][3] <= 0:
					continue
				ax = boxes[i][0] + offsets[i][0]
				ay = boxes[i][1] + offsets[i][1]
				bx = boxes[j][0] + offsets[j][0]
				by = boxes[j][1] + offsets[j][1]
				aw, ah = boxes[i][2], boxes[i][3]
				bw, bh = boxes[j][2], boxes[j][3]
				overlap_x = min(ax + aw, bx + bw) - max(ax, bx) + gap
				overlap_y = min(ay + ah, by + bh) - max(ay, by) + gap
				if overlap_x <= 0 or overlap_y <= 0:
					continue
				cxi, cyi = ax + aw/2, ay + ah/2
				cxj, cyj = bx + bw/2, by + bh/2
				if overlap_y <= overlap_x:
					offsets[i][1] += overlap_y if cyi >= cyj else -overlap_y
				else:
					offsets[i][0] += overlap_x if cxi >= cxj else -overlap_x
				moved = True
			if bounds is not None:
				left, top, right, bottom = bounds
				ax = boxes[i][0] + offsets[i][0]
				ay = boxes[i][1] + offsets[i][1]
				if ax < left:
					offsets[i][0] += left - ax
				if ay < top:
					offsets[i][1] += top - ay
				if ax + boxes[i][2] > right:
					offsets[i][0] -= ax + boxes[i][2] - right
				if ay + boxes[i][3] > bottom:
					offsets[i][1] -= ay + boxes[i][3] - bottom
			if not moved:
				break
	return [(dx, dy) for dx, dy in offsets]


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
	p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
	y = math.sin(dl)*math.cos(p2)
	x = math.cos(p1)*math.sin(p2) - math.sin(p1)*math.cos(p2)*math.cos(dl)
	return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def move(lat: float, lon: float, heading: float, km: float) -> tuple[float, float]:
	"""Where `km` along `heading` from a place leads (flat-earth step; the replay only needs it plausible)."""
	rad = math.radians(heading)
	dlat = km*math.cos(rad)/111.2
	dlon = km*math.sin(rad)/(111.2*max(0.05, math.cos(math.radians(lat))))
	return lat + dlat, lon + dlon


# -- replay sources ------------------------------------------------------------------------------------------------

class ReplaySource:
	"""Made-up points around `(lat, lon)`, `span` km across, that follow the clock handed to `poll`. Seeded, so a test and a
	picture show the same thing twice."""

	def __init__(self, kind: str, seed: int = 7):
		if kind not in ('lightning', 'ships', 'sightings'):
			raise ValueError(f'no replay called {kind!r}; try lightning, ships or sightings')
		self.kind = kind
		self._rng = random.Random(seed)
		self._centre: Optional[tuple[float, float, float]] = None
		self._last: Optional[float] = None
		self._state: list = []

	def aim(self, lat: float, lon: float, span: float):
		"""Where the view is. Called whenever it changes; the first call decides where the story happens."""
		if self._centre is None:
			self._centre = (lat, lon, max(10.0, span))

	def poll(self, now: float) -> list[Point]:
		if self._centre is None:
			return []
		first = self._last is None
		since = 0.0 if first else now - self._last
		self._last = now
		return getattr(self, f'_{self.kind}')(now, since, first)

	def _scatter(self, spread: float) -> tuple[float, float]:
		lat, lon, span = self._centre
		return move(*move(lat, lon, 0.0, self._rng.gauss(0, span*spread)), 90.0, self._rng.gauss(0, span*spread))

	def _lightning(self, now, since, first):
		"""A cell some way off, drifting north-east, striking every few seconds while it lasts."""
		rng = self._rng
		lat, lon, span = self._centre
		if first:
			self._state = [move(lat, lon, rng.uniform(0, 360), span*0.2), 45.0]
		cell, heading = self._state
		back = 540.0 if first else min(since, 60.0)
		out = []
		for _ in range(max(0, int(rng.gauss(back*0.25, math.sqrt(back*0.25))))):
			t = now - rng.uniform(0.0, back)
			drift = move(*cell, heading, 0.002*(t - now))
			latp, lonp = move(*move(*drift, 0.0, rng.gauss(0, span*0.05)), 90.0, rng.gauss(0, span*0.07))
			out.append(Point(latp, lonp, t))
		if not first:
			self._state[0] = move(*cell, heading, 0.002*since)
		return out

	def _ships(self, now, since, first):
		rng = self._rng
		lat, lon, span = self._centre
		step = 10.0   # a ship reports every 10 s
		if first:
			self._state = []
			for i in range(9):
				self._state.append({
					'id': f'{rng.randrange(200000000, 799999999)}', 'at': move(lat, lon, rng.uniform(0, 360), span*rng.uniform(0.05, 0.45)),
					'heading': rng.choice((20, 70, 110, 200, 250, 300)) + rng.uniform(-8, 8), 'knots': rng.choice((0.3, 8.0, 11.0, 14.0, 18.0)),
					'next': now - 1200.0, 'silent': now + 120.0 if i == 8 else None,   # the last one stops reporting two minutes in
					'label': rng.choice(('MV Alder', 'Tern', 'Corvus', 'Halcyon', 'Pelican', 'Meridian', 'Sable', 'Orchard Bay', 'Vega')),
				})
		out = []
		for ship in self._state:
			while ship['next'] <= now:
				at = ship['next']
				ship['next'] += step
				ship['at'] = move(*ship['at'], ship['heading'], ship['knots']*1.852/3600.0*step)
				ship['heading'] += rng.uniform(-1.5, 1.5)
				if ship['silent'] is not None and at > ship['silent']:
					continue
				out.append(Point(*ship['at'], at, id=ship['id'], heading=ship['heading'], speed=ship['knots']*0.5144, label=ship['label']))
		return out

	def _sightings(self, now, since, first):
		rng = self._rng
		out = []
		if first:
			for _ in range(14):
				place = self._scatter(0.18)
				out.append(Point(*place, now - rng.uniform(0.2, 13.0)*86400.0, radius=rng.choice((2000, 5000, 10000, 20000)), label=rng.choice(('triangle, silent', 'lights in a row', 'orange orb', 'disc, hovering', 'fast, no sound'))))
		elif rng.random() < since/600.0:
			out.append(Point(*self._scatter(0.18), now, radius=rng.choice((2000, 5000, 10000)), label='orange orb'))
		return out


class KeySource:
	"""Points a plugin published under a key (`lib/points.py`): `lightning.strikes`, or `Source:key` for one source alone.

	An event comes once; a point with an id replaces the one before it (the layer keys it `Source:id`, so two sources
	that both number their ships from 1 do not meet). `takeGone()` is what the plugin took back since the last call.
	"""

	def __init__(self, key: str, feed=None):
		self.key = key
		if feed is None:
			from LevityDash.lib.points import openPoints
			feed = openPoints(key)
		self._feed = feed
		self._gone: list[str] = []

	def watch(self, callback) -> None:
		"""Call `callback()` on the GUI thread when points came or went, so a new strike does not wait for the next tick."""
		self._feed.subscribe(lambda _feed: callback())

	def poll(self, now: float) -> list[Point]:
		new, gone = self._feed.changes()
		self._gone.extend(f'{source}:{id_}' for source, id_ in gone)
		return [self._point(raw) for raw in new]

	def takeGone(self) -> list[str]:
		gone, self._gone = self._gone, []
		return gone

	@staticmethod
	def _point(raw: dict) -> Point:
		return Point(
			lat=raw['lat'], lon=raw['lon'], time=raw['time'], id=f"{raw.get('source', '')}:{raw['id']}" if 'id' in raw else None,
			heading=raw.get('heading'), speed=raw.get('speed'), altitude=raw.get('altitude'), radius=raw.get('radius'),
			label=raw.get('label'), weight=raw.get('weight'), extra=raw.get('extra'),
			value=raw.get('value'), text=raw.get('text'), key=raw.get('key'), kind=raw.get('kind'), color=raw.get('color'),
			x=raw.get('x'), y=raw.get('y'),
		)

	def release(self) -> None:
		self._feed.release()


class RingSource:
	"""A strike a station only measured the distance of (a Tempest says "12 km", not which way): a ring round the station.

	`rings:environment.lightning` reads `environment.lightning.distance` and `.last` (the time of the last strike); a new
	ring comes each time `.last` changes. Name both keys, `rings:DISTANCE|TIME`, for other sources. The ring is centred on
	`[Location]` (read when the map starts, never written anywhere) and its radius is the distance.
	"""

	def __init__(self, spec: str, open=None, home=None):
		distance, _, last = spec.partition('|')
		if not last:
			distance, last = f'{distance}.distance', f'{distance}.last'
		if open is None:
			from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openCurrent as open
		if home is None:
			from LevityDash.lib import locationtext
			home = locationtext.configured
		self._home = home
		self._pending: list[Point] = []
		self._seen = None
		self._callback = None
		self._distance = open(distance, lambda *_: self._look())
		self._last = open(last, lambda *_: self._look())
		self._look()

	@staticmethod
	def _km(value) -> Optional[float]:
		if value is None:
			return None
		try:
			return float(value.km) if hasattr(value, 'km') else float(value)
		except (TypeError, ValueError):
			return None

	@staticmethod
	def _epoch(value) -> Optional[float]:
		if value is None:
			return None
		if hasattr(value, 'timestamp'):
			return float(value.timestamp())
		try:
			return float(value)
		except (TypeError, ValueError):
			return None

	def _look(self) -> None:
		when, km = self._epoch(self._last.get()), self._km(self._distance.get())
		if when is None or km is None or when == self._seen or km < 0:
			return
		self._seen = when
		home = self._home()
		if home is None:
			return
		self._pending.append(Point(home[0], home[1], when, radius=km*1000.0, label=f'{km:.0f} km'))
		if self._callback is not None:
			self._callback()

	def watch(self, callback) -> None:
		self._callback = callback

	def poll(self, now: float) -> list[Point]:
		out, self._pending = self._pending, []
		return out

	def release(self) -> None:
		self._callback = None
		for feed in (self._distance, self._last):
			feed.close()


def makeSource(name: str, seed: int = 7) -> Optional[Source]:
	"""The source called `name`: a replay, or the points under a plugin's key."""
	if name.startswith('replay:'):
		return ReplaySource(name.split(':', 1)[1], seed)
	if name.startswith('rings:'):
		return RingSource(name.split(':', 1)[1].strip())
	if name.strip():
		return KeySource(name.strip())
	return None
