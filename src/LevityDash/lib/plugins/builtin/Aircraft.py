"""Aircraft near you, from a free ADS-B feed. Off by default, no account or key.

Publishes, every ``interval`` seconds, the ``slots`` aircraft nearest the ``[Location]`` in the main config
(or ``latitude``/``longitude`` below):

- ``aircraft.count``: how many are inside ``radius``, including those past the last slot.
- ``aircraft.near``: how many are inside ``trigger_radius`` (and under ``trigger_altitude``, when that is set).
- ``aircraft.active``: 1 while one is near, and for ``hold`` seconds after the last one leaves, else 0. It is what an
  item's ``when:`` reads, so a radar can stay hidden until something flies over:
  ``when: aircraft.active``. The hold keeps the radar from blinking as a plane slips in and out of the radius.
- ``aircraft.N.callsign``, ``.type`` (``B738``), ``.category`` (the ADS-B emitter category, ``A3``) and
  ``.registration`` for N = 1 to ``slots``: text. The radar draws a silhouette from the type and the category.
- ``aircraft.N.bearing``: degrees clockwise from north, from you to it.
- ``aircraft.N.distance``: nautical miles from you.
- ``aircraft.N.altitude``: feet. ``aircraft.N.speed``: knots over the ground. ``aircraft.N.climb``: feet per
  minute, negative when descending. ``aircraft.N.heading``: degrees, the way it is flying.

Slot 1 is the nearest. A panel binds to a slot and never to an aircraft, so the ranking can change under it,
as with the Host plugin's process table. A slot nobody fills has an empty callsign, which is how a display tells
an empty slot from a plane on the same bearing as the last. ``plot: radar`` of ``type: polar`` reads these.

**It is off until you turn it on.** Set this in ``<config dir>/plugins/Aircraft.toml``, then restart:

	[plugin]
	enabled = true

	[Aircraft]
	source = adsb.fi
	radius = 50
	interval = 60
	fast_interval = 5
	adaptive = True
	lookout = 0
	speed_cap = 500
	straightness = 0
	path_window = 1200
	trail_points = 40
	slots = 20
	trigger_radius = 10
	trigger_altitude = 0
	max_altitude = 0
	military = True
	hold = 60
	facing = ""

``trigger_radius`` is the distance in nautical miles that counts as overhead for ``aircraft.near`` and
``aircraft.active``, ``trigger_altitude`` a ceiling in feet (0 for none) and ``hold`` the seconds ``active`` stays 1
after the last plane leaves. ``max_altitude`` (feet, 0 for none) leaves out aircraft above it for *everything* that
reads the plugin, the sky's contrails included; to keep high airliners off the radar only, leave it at 0 and give the
radar item ``max-altitude:`` instead. ``military = True`` keeps military aircraft (ADS-B ``dbFlags``, published as
``aircraft.N.military``) at any altitude. ``trigger_radius`` may be
larger than ``radius``: ``active`` then comes on while a plane is still outside the scope, before it reaches it.

``straightness`` (percent, 0 for off) leaves out a path that bends more than that, so a helicopter holding a pattern
is not timed as inbound traffic. It only judges what is outside ``radius``: an aircraft already inside the scope is
always published, however it flies, and the filter trims only the watch ring, ``aircraft.approaching`` and the
arrival estimate.

**The poll rate follows what is coming.** ``interval`` is the longest wait, the idle cadence, and ``fast_interval``
the shortest, used while a plane is inside ``radius``. Each fetch reads a wider ring than ``radius`` — ``lookout``,
or by default the distance a ``speed_cap`` knot aircraft covers in one idle interval (500 knots for 60 seconds is
8.3 miles beyond the radius), so nothing can cross in between two polls. Anything in that ring is timed by
``gap / closing speed``, where the closing speed is its ground speed times the cosine of the angle between its track
and its bearing, and the next fetch is a quarter of that time away, clamped between ``fast_interval`` and
``interval``. A jet 6 miles out closing head-on is polled in seconds; a plane crossing your view changes nothing.
``aircraft.checked`` is the time of the last good fetch (it changes on every poll, so the watchdog sees a quiet sky as
publishing). Each change of ``active`` is logged as a warning with the nearest distance, so it shows at the usual
log level. ``aircraft.nextCheck`` publishes the wait it chose, in seconds, and ``aircraft.approaching`` how many are in the
watch ring but outside ``radius``, so an empty radar can still say that something is on its way. ``adaptive = False``
polls at ``interval`` always.

``facing`` is the compass bearing a radar draws at the top: ``180`` or ``S`` puts south up, so the scope reads the
way the screen looks (``[Display] facing-direction`` in config.toml is the display-wide version, and a radar item's
own ``facing:`` wins over both). Blank leaves the radar north up, as it has always been. Anything that is not a
bearing or a compass point is reported, not ignored.

``source`` is one of the public community feeds, ``adsb.fi`` (the default), ``adsb.lol`` or ``airplanes.live``, or
the URL of your own receiver's ``aircraft.json`` (dump1090, readsb, tar1090: ``http://pi.local:8080/data/aircraft.json``).
A receiver of your own returns what it hears, so ``radius`` then only trims. The public feeds ask for a request
every second or so at most; ``interval`` is held at 5 seconds or more for them. ``ground = True`` keeps
aircraft on the ground (they are dropped otherwise). ``latitude`` and ``longitude`` stand in for the main
config's location, for a feed over somewhere else.

They do not carry the same allowance, and that is what decides which one to use. ``adsb.fi`` answers 250 nautical
miles for one request a second, under terms of personal, non-commercial use that ask for credit to adsb.fi and a
link to its home page. ``adsb.lol`` allows 500 requests a day for an address, so a radar polling every 10 seconds
spends the whole day's cap inside two hours and then reads 429 until the window resets. ``airplanes.live``
answers 403 until the project has been cleared with them by email. When a feed does answer 429, the next try waits
for the reset it names rather than ``interval``, so a capped feed recovers on its own.

The public feeds are community run and carry no promise; the plugin logs a failed fetch once (and again every ten minutes while it keeps failing) and keeps trying; a fetch
that has not answered in 20 seconds is given up on, so one stuck request cannot stall the poll.
A scenario that defines a key wins over it, so renders stay repeatable.
"""
import asyncio
import json
import math
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from LevityDash.lib.config import userConfig
from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.ble import LifecyclePlugin
from LevityDash.lib.plugins.builtin.Fixture import buildSchema, ENV_VAR, loadScenario
from LevityDash.lib.plugins.schema import LevityDatagram

log = LevityPluginLog.getChild('Aircraft')

#: The most slots the schema declares. ``[Aircraft] slots`` picks how many are published, up to this.
SLOTS_MAX = 40
EARTH_RADIUS_NMI = 3440.065

#: The public feeds, each a URL template with ``{lat}``, ``{lon}`` and ``{radius}``. ``adsb.fi`` answers aircraft
#: around a point; the other two share the readsb ``/v2/point/{lat}/{lon}/{radius}`` shape.
FEEDS: Dict[str, str] = {
	'adsb.fi': 'https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{radius}',
	'adsb.lol': 'https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}',
	'airplanes.live': 'https://api.airplanes.live/v2/point/{lat}/{lon}/{radius}',
}
#: The public feeds' radius ceiling, in nautical miles.
RADIUS_MAX = 250

#: The fields a row publishes. Anything else in a row (``hex``, ``straight``, ``eta``) is for the plugin's own use.
PUBLISHED_FIELDS = (
	'callsign', 'type', 'registration', 'category', 'bearing', 'distance', 'altitude', 'speed', 'climb', 'heading',
	'straight', 'eta', 'path', 'military',
)
#: How long a path is remembered per aircraft (seconds; 20 minutes by default), and the least time it must span
#: before any judgement. ``[Aircraft] path_window`` sets the first, so the trail can be as long as you like.
PATH_WINDOW = 1200.0
#: Seconds one fetch may take, whatever it is stuck in, before the loop gives up on it and tries again.
FETCH_TIMEOUT = 20.0
PATH_MIN_SPAN = 20.0
#: The most points one aircraft's trail carries: the remembered path is decimated evenly to this many.
TRAIL_POINTS = 40

AIRCRAFT_KEYS: Dict[str, dict] = {
	'aircraft.count': dict(unit='int', title='Aircraft in range'),
	'aircraft.near': dict(unit='int', title='Aircraft overhead'),
	'aircraft.active': dict(unit='int', title='Aircraft overhead (hold)'),
	'aircraft.nextCheck': dict(unit='int', title='Next check (s)'),
	'aircraft.approaching': dict(unit='int', title='Aircraft inbound (outside range)'),
	'aircraft.checked': dict(unit='int', title='Last good fetch (epoch s)'),
}
for _n in range(1, SLOTS_MAX + 1):
	AIRCRAFT_KEYS.update({
		f'aircraft.{_n}.callsign': dict(unit='str', title='Callsign'),
		f'aircraft.{_n}.type': dict(unit='str', title='Type'),
		f'aircraft.{_n}.registration': dict(unit='str', title='Registration'),
		f'aircraft.{_n}.category': dict(unit='str', title='Category'),
		f'aircraft.{_n}.bearing': dict(unit='int', title='Bearing (degrees)'),
		f'aircraft.{_n}.distance': dict(unit='int', title='Distance (nmi)'),
		f'aircraft.{_n}.altitude': dict(unit='int', title='Altitude (ft)'),
		f'aircraft.{_n}.speed': dict(unit='int', title='Ground speed (kt)'),
		f'aircraft.{_n}.climb': dict(unit='int', title='Climb (ft/min)'),
		f'aircraft.{_n}.heading': dict(unit='int', title='Heading (degrees)'),
		f'aircraft.{_n}.straight': dict(unit='int', title='Path straightness (%)'),
		f'aircraft.{_n}.path': dict(unit='str', title='Path'),
		f'aircraft.{_n}.eta': dict(unit='int', title='Arrival (s)'),
		f'aircraft.{_n}.military': dict(unit='int', title='Military (1 or 0)'),
	})


def bearingDistance(lat: float, lon: float, toLat: float, toLon: float) -> tuple[float, float]:
	"""``(degrees clockwise from north, nautical miles)`` from the first point to the second, along the great circle."""
	p1, p2 = math.radians(lat), math.radians(toLat)
	dLon = math.radians(toLon - lon)
	y = math.sin(dLon) * math.cos(p2)
	x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dLon)
	bearing = (math.degrees(math.atan2(y, x)) + 360) % 360
	a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dLon / 2) ** 2
	return bearing, 2 * EARTH_RADIUS_NMI * math.asin(min(1.0, math.sqrt(a)))


def _number(value: Any) -> Optional[float]:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		return None
	return None if value != value else float(value)


def parseAircraft(data: dict, lat: float, lon: float, radius: float, ground: bool = False,
		maxAltitude: float = 0, military: bool = True) -> List[Dict[str, Any]]:
	"""The aircraft in a readsb-style reply (``ac`` from the public feeds, ``aircraft`` from a receiver), nearest first.

	Bearing and distance are worked out here from the position, so a receiver's file, which has neither, reads the
	same as a public feed. An aircraft with no position, or past ``radius``, is left out; so is one on the ground,
	unless ``ground``. ``maxAltitude`` (feet, 0 for none) drops aircraft above it, except military ones (the feeds'
	``dbFlags`` bit 0) while ``military`` is true. Pure, so a test can call it.
	"""
	rows = []
	for ac in (data.get('ac') if 'ac' in data else data.get('aircraft')) or []:
		if not isinstance(ac, dict):
			continue
		acLat, acLon = _number(ac.get('lat')), _number(ac.get('lon'))
		if acLat is None or acLon is None:
			continue
		altitude = ac.get('alt_baro', ac.get('altitude'))
		onGround = altitude == 'ground'
		if onGround and not ground:
			continue
		bearing, distance = bearingDistance(lat, lon, acLat, acLon)
		if distance > radius:
			continue
		isMilitary = bool(int(_number(ac.get('dbFlags')) or 0) & 1)
		if maxAltitude > 0 and not onGround:
			height = _number(altitude) or _number(ac.get('alt_geom')) or 0
			if height > maxAltitude and not (military and isMilitary):
				continue
		climb = _number(ac.get('baro_rate', ac.get('geom_rate', ac.get('vert_rate'))))
		rows.append({
			'hex': str(ac.get('hex') or '').strip(),
			'callsign': str(ac.get('flight') or '').strip() or str(ac.get('r') or ac.get('hex') or '?').strip(),
			'type': str(ac.get('t') or '').strip(),
			'registration': str(ac.get('r') or '').strip(),
			'category': str(ac.get('category') or '').strip(),
			'bearing': round(bearing, 1),
			'distance': round(distance, 1),
			'altitude': 0 if onGround else round(_number(altitude) or _number(ac.get('alt_geom')) or 0),
			'speed': round(_number(ac.get('gs')) or 0),
			'climb': round(climb or 0),
			'heading': round(_number(ac.get('track', ac.get('true_heading'))) or 0),
			'military': int(isMilitary),
		})
	rows.sort(key=lambda row: row['distance'])
	return rows


def slotValues(rows: List[Dict[str, Any]], slots: int, previous: int = 0) -> Dict[str, Any]:
	"""``{key: value}`` for ``rows``: the count, and one slot of fields for each of the first ``slots``.

	``previous`` is how many slots the last reading filled; the ones this reading leaves empty are blanked once
	(empty callsign, zeros), so a display does not keep a plane that has gone.
	"""
	slots = max(0, min(SLOTS_MAX, slots))
	out: Dict[str, Any] = {'aircraft.count': len(rows)}
	for n in range(1, max(slots, 0) + 1):
		if n <= len(rows):
			for field in PUBLISHED_FIELDS:
				out[f'aircraft.{n}.{field}'] = rows[n - 1].get(field, 0)
			for field in ('callsign', 'type', 'registration', 'category', 'path'):
				out[f'aircraft.{n}.{field}'] = rows[n - 1].get(field, '')
		elif n <= previous:
			for field in ('callsign', 'type', 'registration', 'category', 'path'):
				out[f'aircraft.{n}.{field}'] = ''
			for field in ('bearing', 'distance', 'altitude', 'speed', 'climb', 'heading', 'straight', 'eta', 'military'):
				out[f'aircraft.{n}.{field}'] = 0
	return out


def overhead(rows: List[Dict[str, Any]], radius: float, ceiling: float = 0) -> int:
	"""How many of ``rows`` are inside ``radius`` nautical miles and, when ``ceiling`` is above 0, below it in feet."""
	return sum(1 for row in rows if row['distance'] <= radius and (ceiling <= 0 or row['altitude'] <= ceiling))


def holdActive(near: int, now: float, lastNear: Optional[float], hold: float) -> tuple[int, Optional[float]]:
	"""``(active, last time one was near)``: active while one is near and for ``hold`` seconds after. Pure."""
	if near > 0:
		return 1, now
	if lastNear is not None and now - lastNear < hold:
		return 1, lastNear
	return 0, lastNear


def closingSpeed(row: Dict[str, Any]) -> float:
	"""Knots toward you: ground speed times the cosine of the angle between its track and its bearing, negated.

	The outgoing radial component is ``speed * cos(heading - bearing)``, so a plane flying away closes at a negative
	rate and one pointed straight at you closes at its whole ground speed. A plane crossing your view closes at zero.
	"""
	speed = _number(row.get('speed')) or 0.0
	angle = math.radians((_number(row.get('heading')) or 0.0) - (_number(row.get('bearing')) or 0.0))
	return -speed * math.cos(angle)


def lookoutRadius(radius: float, idle: float, speedCap: float = 500.0) -> float:
	"""How far out to watch so nothing can cross ``radius`` unseen between two polls at ``idle`` seconds. Pure.

	It is the distance a ``speedCap`` aircraft covers in one idle interval: 500 knots is about 0.139 nautical miles a
	second, so a 60 second idle poll watches 8.3 miles further out. The feed's own ceiling wins when it is closer.
	"""
	return min(RADIUS_MAX, max(radius, radius + speedCap * idle / 3600.0))


def nextInterval(rows: List[Dict[str, Any]], radius: float, idle: float, fast: float, factor: float = 4.0) -> float:
	"""Seconds to wait before the next fetch, from what is heading your way. Pure.

	Anything inside ``radius`` gets the fastest cadence there is. Anything outside is timed by the distance it still
	has to cover at its closing speed and polled ``factor`` times before it arrives, so a jet 6 miles out and a
	trainer 6 miles out are polled in proportion to when each will actually be overhead. Nothing closing on you gets
	the idle interval. Clamped between ``fast`` and ``idle``.
	"""
	fast, idle = max(1.0, fast), max(1.0, idle)
	if idle < fast:
		fast, idle = idle, fast
	best = idle
	for row in rows:
		gap = row['distance'] - radius
		if gap <= 0:
			return fast
		approach = closingSpeed(row)
		if approach < 1.0:  # flying across, or away
			continue
		best = min(best, gap / approach * 3600.0 / max(1.0, factor))
	return max(fast, min(idle, best))


def toXY(bearing: float, distance: float) -> tuple[float, float]:
	"""(east, north) in nautical miles for a bearing and a distance from you."""
	angle = math.radians(bearing)
	return distance * math.sin(angle), distance * math.cos(angle)


def pathStraightness(fixes: List[tuple]) -> Optional[float]:
	"""How straight a path is, 1.0 for a line: the direct distance over the distance actually flown.

	``fixes`` are ``(time, bearing, distance)`` oldest first. None until the path spans ``PATH_MIN_SPAN`` seconds or
	has flown anything at all, so an aircraft is kept by every caller until its path can be judged. A helicopter
	holding a pattern scores low; a transit scores near 1.0; a parked aircraft is unjudged, not crooked.
	"""
	if len(fixes) < 2:
		return None
	span = fixes[-1][0] - fixes[0][0]
	if span < PATH_MIN_SPAN:
		return None
	points = [toXY(bearing, distance) for _, bearing, distance in fixes]
	flown = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))
	if flown < 0.05:
		return None
	direct = math.hypot(points[-1][0] - points[0][0], points[-1][1] - points[0][1])
	return max(0.0, min(1.0, direct / flown))


def projectPath(fixes: List[tuple]) -> Optional[tuple[float, float]]:
	"""``(heading, knots)`` read from a whole path rather than from the newest fix, or None when it is too short.

	The heading and speed come from the displacement between the oldest and the newest fix, so one jittery ``track``
	value cannot swing the answer. Pure, so a test can call it.
	"""
	if len(fixes) < 2:
		return None
	span = fixes[-1][0] - fixes[0][0]
	if span <= 0:
		return None
	start, end = toXY(fixes[0][1], fixes[0][2]), toXY(fixes[-1][1], fixes[-1][2])
	east, north = (end[0] - start[0]) / span, (end[1] - start[1]) / span
	speed = math.hypot(east, north) * 3600.0
	if speed < 2.0:  # parked, or hovering
		return None
	return math.degrees(math.atan2(east, north)) % 360.0, speed


def decodePath(text: str) -> List[tuple[float, float, float]]:
	"""``[(age, bearing, distance)]`` from an encoded trail, oldest first; an empty list for a missing or bad one."""
	points = []
	for chunk in (text or '').split(';'):
		parts = chunk.split(':')
		if len(parts) != 3:
			continue
		try:
			points.append((float(parts[0]), float(parts[1]), float(parts[2])))
		except ValueError:
			continue
	return points


def encodePath(fixes: List[tuple], now: float, points: int = TRAIL_POINTS) -> str:
	"""One compact trail: ``age:bearing:distance`` triples separated by ``;``, oldest first, at most ``points`` of them.

	A dashboard reads the whole path from this one string, so a trail survives a reload. Evenly decimated, so a long
	remembered path still describes its own shape.
	"""
	if not fixes:
		return ''
	step = max(1, len(fixes) // max(1, points))
	sampled = fixes[::step]
	if sampled[-1] is not fixes[-1]:
		sampled = sampled + [fixes[-1]]
	return ';'.join(f'{max(0, round(now - when))}:{bearing:.1f}:{distance:.1f}' for when, bearing, distance in sampled)


def feedUrl(source: str, lat: float, lon: float, radius: float) -> str:
	"""The URL to fetch for a ``[Aircraft] source``: a named public feed, or a receiver's own URL as written."""
	template = FEEDS.get(source.strip().lower())
	if template is None:
		if not source.strip().lower().startswith(('http://', 'https://')):
			raise ValueError(f'Aircraft source {source!r} is not one of {", ".join(FEEDS)} or an http(s) URL')
		return source.strip()
	return template.format(lat=f'{lat:.4f}', lon=f'{lon:.4f}', radius=int(min(RADIUS_MAX, max(1, math.ceil(radius)))))


def fetch(url: str, timeout: float = 10.0) -> dict:
	"""One GET of ``url`` as JSON. Blocking; the plugin runs it in a thread."""
	request = urllib.request.Request(url, headers={'User-Agent': 'LevityDash', 'Accept': 'application/json'})
	with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - an http(s) URL, checked by feedUrl
		return json.load(response)


def retryDelay(error: BaseException, default: float) -> float:
	"""Seconds to wait after a failed fetch: the feed's own ``Retry-After`` or ``x-ratelimit-reset``, else ``default``.

	The public feeds cap requests for an address, so retrying at ``interval`` after a 429 spends the cap again and
	the feed never recovers; the reset header says when it will answer. Never shorter than ``default``, never longer
	than a day. Pure, so a test can call it.
	"""
	headers = getattr(error, 'headers', None)
	if headers is not None:
		for name in ('Retry-After', 'x-ratelimit-reset'):
			value = headers.get(name)
			try:
				seconds = float(str(value).strip())
			except (TypeError, ValueError):
				continue
			if seconds > 1e12:  # a reset given as epoch milliseconds
				seconds = seconds / 1000.0 - time.time()
			elif seconds > 1e9:  # ... or as an epoch time, not a wait
				seconds -= time.time()
			return min(86400.0, max(default, seconds))
	return default


class Aircraft(LifecyclePlugin, realtime=True, hourly=False, logged=False):
	"""Publishes ``AIRCRAFT_KEYS``. See the module docstring."""

	name = 'Aircraft'

	__defaultConfig__ = """
	[plugin]
	enabled = false

	[Aircraft]
	source = "adsb.fi"
	radius = 50
	interval = 60
	fast_interval = 5
	adaptive = true
	lookout = 0
	speed_cap = 500
	straightness = 0
	path_window = 1200
	trail_points = 40
	slots = 20
	ground = false
	trigger_radius = 10
	trigger_altitude = 0
	max_altitude = 0
	military = true
	hold = 60
	facing = ""
	latitude = ""
	longitude = ""
	"""

	def __init__(self):
		self.schema, self._sourceKeys = buildSchema({'keys': {k: dict(v) for k, v in AIRCRAFT_KEYS.items()}}, epoch=True)
		super().__init__()
		self._previous = 0
		self._lastGood: Optional[float] = None
		self._lastNear: Optional[float] = None
		self._next: Optional[float] = None
		self._approaching = 0
		self._paths: Dict[str, List[tuple]] = {}
		self._failed: Optional[str] = None
		self._failures = 0
		self._failureLogged = 0.0
		# Its own threads: a fetch stuck in name resolution (which the socket timeout does not cover) must not hold
		# the loop or the threads other plugins share.
		self._pool: Optional[ThreadPoolExecutor] = None
		self._scenarioKeys = set()
		if os.environ.get(ENV_VAR, '').strip():
			try:
				self._scenarioKeys = {key.partition('#')[0] for key in loadScenario(os.environ[ENV_VAR].strip())['keys']}
			except Exception as e:  # noqa: BLE001 - the Fixture reports a bad scenario
				log.debug(f'Aircraft: no scenario keys to skip: {e}')

	def _get(self, name: str, default: str) -> str:
		try:
			return str(self.config.getOrSet('Aircraft', name, default)).strip()
		except Exception:
			return default

	@property
	def refreshPeriod(self) -> timedelta:
		"""What the watchdog may expect: a fetch every ``interval`` at the slowest."""
		return timedelta(seconds=self.interval)

	@property
	def source(self) -> str:
		return self._get('source', 'adsb.fi') or 'adsb.fi'

	@property
	def radius(self) -> float:
		try:
			return max(1.0, float(self._get('radius', '50')))
		except ValueError:
			return 50.0

	@property
	def facing(self) -> Optional[str]:
		"""``[Aircraft] facing``: the bearing a radar draws at the top, or None for north up.

		Degrees clockwise from north (``180``) or a compass point (``S``). A dashboard's radar item may override it with
		its own ``facing:``, and ``[Display] facing-direction`` in config.toml sets it for every direction-dependent
		item when this is unset; see `lib/facing.py`. Left unset, the radar is north up as it always was.
		"""
		return self._get('facing', '') or None

	@property
	def slots(self) -> int:
		try:
			return max(1, min(SLOTS_MAX, int(self._get('slots', '20'))))
		except ValueError:
			return 20

	@property
	def interval(self) -> float:
		"""The longest wait between fetches: the idle cadence when nothing is heading in."""
		try:
			value = float(self._get('interval', '60'))
		except ValueError:
			value = 60.0
		return max(1.0 if self.source.lower().startswith('http') else 5.0, value)

	@property
	def fastInterval(self) -> float:
		"""The shortest wait between fetches, used while something is inside ``radius``."""
		floor = 1.0 if self.source.lower().startswith('http') else 5.0
		try:
			value = float(self._get('fast_interval', '5'))
		except ValueError:
			value = 5.0
		return max(floor, min(self.interval, value))

	@property
	def adaptive(self) -> bool:
		return self._get('adaptive', 'True').lower() in ('1', 'true', 'yes', 'on')

	@property
	def speedCap(self) -> float:
		"""The fastest ground speed a poll has to plan for, in knots."""
		return self._number('speed_cap', 500) or 500.0

	@property
	def lookout(self) -> float:
		"""The distance actually watched: ``lookout`` when set above ``radius``, else the distance anything can cross
		in one idle interval at ``speed_cap``."""
		configured = self._number('lookout', 0)
		if configured > self.radius:
			return min(RADIUS_MAX, configured)
		return lookoutRadius(self.radius, self.interval, self.speedCap)

	@property
	def ground(self) -> bool:
		return self._get('ground', 'False').lower() in ('1', 'true', 'yes', 'on')

	@property
	def location(self) -> tuple[float, float]:
		try:
			return float(self._get('latitude', '')), float(self._get('longitude', ''))
		except ValueError:
			return float(userConfig.lat), float(userConfig.lon)

	def _number(self, name: str, default: float) -> float:
		try:
			return max(0.0, float(self._get(name, str(default))))
		except ValueError:
			return default

	def _remember(self, rows: List[Dict[str, Any]], now: float) -> Dict[str, List[tuple]]:
		"""Append this reading to each aircraft's path and forget what is older than ``path_window``. Keyed by hex."""
		window = self._number('path_window', PATH_WINDOW) or PATH_WINDOW
		seen: Dict[str, List[tuple]] = {}
		for row in rows:
			key = row.get('hex') or row.get('callsign') or '?'
			points = self._paths.setdefault(key, [])
			points.append((now, row['bearing'], row['distance']))
			while points and now - points[0][0] > window:
				points.pop(0)
			seen[key] = points
		for key in [key for key, points in self._paths.items() if not points or now - points[-1][0] > window * 2]:
			self._paths.pop(key, None)
		return seen

	def _judged(self, rows: List[Dict[str, Any]], now: float) -> List[Dict[str, Any]]:
		"""Rows with the path read out of them: heading and speed from the trajectory, its straightness, and the time
		until it reaches ``radius``. A path outside ``radius`` that bends more than ``straightness`` (percent) is
		dropped, once it is long enough to judge; an aircraft inside ``radius`` is never dropped for its path shape,
		since its position is a fact and the filter exists to keep local traffic out of the arrival estimate."""
		paths = self._remember(rows, now)
		floor = self._number('straightness', 0) / 100.0
		judged = []
		for row in rows:
			key = row.get('hex') or row.get('callsign') or '?'
			points = paths.get(key, [])
			row = dict(row)
			projection = projectPath(points)
			if projection is not None:
				row['heading'], row['speed'] = round(projection[0]), round(projection[1])
			straight = pathStraightness(points)
			row['straight'] = 0 if straight is None else round(straight * 100)
			row['path'] = encodePath(points, now, int(self._number('trail_points', TRAIL_POINTS)))
			if floor > 0 and straight is not None and straight < floor and row['distance'] > self.radius:
				continue  # a path that bends this much is local traffic, not a transit: only trims the watch ring
			closing = closingSpeed(row)
			if row['distance'] <= self.radius:
				row['eta'] = 0
			elif closing > 0.5:
				row['eta'] = round((row['distance'] - self.radius) / closing * 3600)
			else:
				row['eta'] = -1
			judged.append(row)
		judged.sort(key=lambda row: row['distance'])
		return judged

	def _logActive(self, active: int, near: int, rows: Optional[List[Dict[str, Any]]]) -> None:
		"""One warning line each time ``active`` turns on or off, with the nearest distance, so the log shows it."""
		nearest = min((row['distance'] for row in rows or []), default=None)
		log.warning(f'Aircraft: active {"on" if active else "off"} ({near} near' + (f', nearest {nearest:.1f} nmi' if nearest is not None else '') + ')')

	def publishRows(self, rows: Optional[List[Dict[str, Any]]], watched: Optional[List[Dict[str, Any]]] = None) -> None:
		"""Publish a reading. ``None`` is a failed fetch: the slots stay as they were and only ``active`` is brought up to date.

		``watched`` is every aircraft the feed answered with, out to the lookout ring; ``near`` and ``active`` count
		those, so ``trigger_radius`` can be larger than ``radius`` (the slots only ever hold what is inside ``radius``)."""
		now = time.monotonic()
		if rows is not None:
			self._lastGood = now
		elif self._previous and self._lastGood is not None and now - self._lastGood > max(60.0, 3 * self.interval):
			rows = []  # the feed has been dead long enough that what is on the slots is history: clear them
		near = overhead((watched if watched is not None else rows) or [], self._number('trigger_radius', 10), self._number('trigger_altitude', 0))
		active, self._lastNear = holdActive(near, now, self._lastNear, self._number('hold', 60))
		if active != getattr(self, '_wasActive', None):
			first = getattr(self, '_wasActive', None) is None
			self._wasActive = active
			if first and not active:
				pass  # the first reading is quiet: nothing to report
			else:
				self._logActive(active, near, watched if watched is not None else rows)
		values = {'aircraft.near': near, 'aircraft.active': active} if rows is None else {
			**slotValues(rows, self.slots, self._previous), 'aircraft.near': near, 'aircraft.active': active}
		values['aircraft.nextCheck'] = round(self._next if self._next is not None else self.interval)
		values['aircraft.approaching'] = self._approaching
		if rows is not None:
			# Changes on every good fetch, so a quiet sky still counts as publishing: the watchdog only sees a value
			# that changes, and an idle reading is the same one poll after poll.
			values['aircraft.checked'] = int(time.time())
		if rows is not None:
			self._previous = min(len(rows), self.slots)
		realtime = {'time': int(datetime.now().timestamp())}
		for key, value in values.items():
			if key not in self._scenarioKeys:
				realtime[self._sourceKeys[key]] = value
		datagram = LevityDatagram(realtime, schema=self.schema, dataMap=self.schema.dataMaps['realtime'], static=False)
		self.realtime.update(datagram)

	async def _fetch(self, url: str) -> dict:
		"""``fetch`` on this plugin's own threads, given up on after ``FETCH_TIMEOUT`` whatever it is stuck in."""
		if self._pool is None:
			self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='Aircraft-fetch')
		future = asyncio.get_running_loop().run_in_executor(self._pool, fetch, url)
		try:
			return await asyncio.wait_for(future, FETCH_TIMEOUT)
		except asyncio.TimeoutError:
			raise TimeoutError(f'no answer from the feed in {FETCH_TIMEOUT:.0f} s') from None

	def _reportFailure(self, error: BaseException, delay: float) -> None:
		"""Log a failed fetch: at once when it is new, then a reminder every ten minutes while it repeats."""
		now = time.monotonic()
		self._failures += 1
		if self._failed != str(error):
			self._failed = str(error)
			self._failureLogged = now
			log.error(f'Aircraft: fetch failed: {error}; trying again in {delay:.0f} s')
		elif now - self._failureLogged > 600:
			self._failureLogged = now
			log.warning(f'Aircraft: still failing ({self._failures} fetches in a row): {error}')

	async def publish(self) -> None:
		lat, lon = self.location
		watch = max(self.radius, self.lookout, self._number('trigger_radius', 10))
		url = feedUrl(self.source, lat, lon, watch)
		data = await self._fetch(url)
		seen = parseAircraft(data, lat, lon, watch, self.ground,
			self._number('max_altitude', 0), self._get('military', 'True').lower() in ('1', 'true', 'yes', 'on'))
		rows = self._judged(seen, time.monotonic())
		# The watch ring decides the cadence; only what is inside `radius` is published, so the radar stays yours.
		if self.adaptive:
			self._next = nextInterval(rows, self.radius, self.interval, self.fastInterval)
		self._approaching = sum(1 for row in rows if row['distance'] > self.radius)
		self.publishRows([row for row in rows if row['distance'] <= self.radius], watched=rows)
		if self._failed:
			log.info(f'Aircraft: the feed is back after {self._failures} failed fetches')
			self._failed = None
			self._failures = 0

	async def onStart(self) -> None:
		self._ticker = asyncio.ensure_future(self._tick())

	async def _tick(self) -> None:
		while True:
			delay = self._next if self._next is not None else self.interval
			try:
				await self.publish()
				delay = self._next if self._next is not None else self.interval
			except asyncio.CancelledError:
				raise
			except Exception as e:
				delay = retryDelay(e, delay)  # a capped feed names its own reset
				self._reportFailure(e, delay)
				self.publishRows(None)  # a dead feed must not leave `active` stuck on
			await asyncio.sleep(delay)

	async def onStop(self) -> None:
		ticker = getattr(self, '_ticker', None)
		if ticker is not None:
			ticker.cancel()
		pool, self._pool = self._pool, None  # a restart makes a new one
		if pool is not None:
			pool.shutdown(wait=False, cancel_futures=True)


__plugin__ = Aircraft
