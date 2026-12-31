"""The weather outside, as the numbers the frost on the glass and the falling rain and snow are drawn from.

One set of value sources, opened the first time something asks and shared by everything after that, so a board with no
`glass: {ice: auto}` and no precipitation layer never subscribes to anything. A reading nobody publishes stays None, and
the two `fromWeather` functions know what to do without it.
"""
from __future__ import annotations

import bisect
import math
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple, Optional

from LevityDash.lib.log import LevityLogger
from LevityDash.lib.ui import dewfrost, frostglass, precipitation

__all__ = ['AUTO_DEW_MOST', 'AUTO_ICE_MOST', 'Dew', 'KEYS', 'Setting', 'dewNow', 'iceAmount', 'number', 'parseSetting', 'precipitationNow', 'quality', 'rainRate', 'setting']

log = LevityLogger.getChild('weatherFeed')

#: name -> (key, what its number is turned into)
KEYS = {
	'temperature': ('environment.temperature.temperature', 'C'),
	'humidity': ('environment.humidity.humidity', '%'),
	'dewPoint': ('environment.temperature.dewpoint', 'C'),
	'rate': ('environment.precipitation.precipitation', 'mm/h'),
	'snowfall': ('environment.precipitation.show', 'cm/h'),
	'windSpeed': ('environment.wind.speed.speed', 'm/s'),
	'windDirection': ('environment.wind.direction.direction', 'deg'),
	'code': ('environment.condition.weatherCode', 'code'),
	'cloudLow': ('environment.clouds.cover.low', '%'),
	'cloudMid': ('environment.clouds.cover.mid', '%'),
	'cloudHigh': ('environment.clouds.cover.high', '%'),
	'cloudCover': ('environment.clouds.cover.cover', '%'),
	'surfaceTemp': ('environment.soil.temperature.temperature', 'C'),
	'shortwave': ('environment.light.irradiance', 'W/m^2'),
}

#: More keys for the same reading, tried in order when the first has no source or no value. The station's own measurement
#: first where it has one (WeatherFlow's solar radiation), then the forecast's.
ALIASES = {
	'cloudCover': ('environment.clouds.cover',),
	'shortwave': ('environment.light.irradiance.irradiance',),
}

_LENGTHS = {'mm': 0.001, 'cm': 0.01, 'm': 1.0, 'km': 1000.0, 'in': 0.0254, 'ft': 0.3048, 'mi': 1609.344, 'nmi': 1852.0}
_TIMES = {'s': 1.0, 'sec': 1.0, 'min': 60.0, 'h': 3600.0, 'hr': 3600.0, 'd': 86400.0, 'day': 86400.0}
_SPEEDS = {'mph': 0.44704, 'kph': 1 / 3.6, 'kmh': 1 / 3.6, 'mps': 1.0, 'kn': 0.514444, 'kt': 0.514444, 'kts': 0.514444, 'knots': 0.514444}

#: What the speeds in `KEYS` are wanted in: how many of each make 1 m/s
_WANTED = {'m/s': 1.0, 'mm/h': 3.6e6, 'cm/h': 3.6e5}


def _perSecond(unit: str) -> Optional[float]:
	"""How many m/s one of ``unit`` is; None for one that is not a speed."""
	unit = unit.strip().casefold()
	if unit in _SPEEDS:
		return _SPEEDS[unit]
	length, slash, time = unit.partition('/')
	if slash and length in _LENGTHS and time in _TIMES:
		return _LENGTHS[length] / _TIMES[time]
	return None


def number(value: Any, want: str) -> Optional[float]:
	"""A reading as a plain number in ``want`` (`C`, `%`, `mm/h`, `cm/h`, `m/s`, `deg`, `code`), whatever unit it is shown in. None if it is not one.

	A number without a unit is taken to be in ``want`` already."""
	if isinstance(value, bool):
		return None
	try:
		if want == 'C':
			value = getattr(value, 'celsius', value)
		found = float(value)
	except (TypeError, ValueError):
		return None
	if not math.isfinite(found):
		return None
	if want in _WANTED and (unit := str(getattr(value, 'unit', '') or '')):
		if (factor := _perSecond(unit)) is None:
			return None
		found *= factor * _WANTED[want]
	elif want == '%' and found <= 1.0:
		found *= 100.0   # unitcorn's Humidity(88%) is the number 0.88
	return found


#: Seconds between two looks at one reading, however often it is asked for, and how long the last reading stands after its source has none.
LOOK_EVERY, KEEP = 1.0, 60.0

_sources: dict = {}    # name -> the open value source; None for one that can't be opened
_readings: dict = {}   # name -> [the last reading as a number or None, when it was read, when it was last looked for]
_warned: set = set()


def _warnOnce(about: str, text: str) -> None:
	"""A warning with the traceback of the error being handled, once per ``about``: whoever asks, asks every few seconds."""
	if about not in _warned:
		_warned.add(about)
		log.warning(text, exc_info=True)


def _ignore(reading: Any) -> None:
	pass


def _follow(name: str) -> Optional[float]:
	"""The reading of ``KEYS[name]`` now, None without one. The first call subscribes.

	The value is read from its source each time instead of kept from the source's announcements: one that came before anybody listened, or
	that never came, must not leave the board dry in the rain. What fails is tried again on the next call and warned about once."""
	now = time.monotonic()
	reading = _readings.setdefault(name, [None, -math.inf, -math.inf])
	if now - reading[2] < LOOK_EVERY:
		return reading[0]
	reading[2] = now
	key, want = KEYS[name]
	found = None
	for candidate in (key, *ALIASES.get(name, ())):
		slot = (name, candidate)
		try:
			if slot not in _sources:
				from LevityDash.lib.valuesource import openValueSource
				source = openValueSource(candidate, f'weather {name}', 'the frost and the falling rain and snow do without it')
				if source is not None:
					source.subscribe(_ignore)      # so that the key is asked for and its best plugin followed
				_sources[slot] = source
			if (source := _sources[slot]) is not None and (found := number(source.get(), want)) is not None:
				break
		except Exception:  # noqa: BLE001 - no reading is the safe answer
			_warnOnce(candidate, f'weather {name} ({candidate}) could not be read; the frost and the falling rain and snow do without it until it can')
	if found is not None:
		reading[:2] = found, now
	if now - reading[1] > KEEP:
		reading[0] = None
	return reading[0]


def rainRate() -> Optional[float]:
	"""All that falls, as water in mm/h: what `glass: {rain: auto}` follows, the same reading as the falling rain's."""
	return _follow('rate')


#: As far as `ice: auto` lets the frost in: 1.0 is a pane frosted over. A number in the board's YAML may also go to 1.
#: The cap is not a readability guard: full frost drops small white captions to about 2:1 contrast. Keeping text readable
#: under heavy frost needs thinning behind the text or dark ink, not a lower cap.
AUTO_ICE_MOST = 1.0
#: The same cap for `dew: auto`: the film and packed beads cover the whole pane, 1.0 is a fully beaded pane.
AUTO_DEW_MOST = 1.0
#: How much of the frost shader creeps between beads that froze after forming as dew (`frozen dew`). 0: frozen beads sit on
#: the film, and any frost creep paints the wrong ice around them.
FROZEN_DEW_FROST = 0.0
#: How often the dew/frost accumulator moves on, seconds: a minute at most, as the brief asks ("update the amount at most once a minute").
DEW_EVERY = 60.0
#: How much history is replayed at start, hours (the brief: the last 18 to 24 h).
REPLAY_HOURS = 24.0
#: Spacing of the replayed history, minutes, and how stale a stored reading may be and still stand for a moment.
REPLAY_STEP = 10.0
HISTORY_MAX_AGE = 3 * 3600.0


class Dew(NamedTuple):
	"""What is on the glass now: `water` all of it (liquid and frozen, 0..1), `ice` the frozen part, `mode` one of
	`dew`, `hoar`, `frozen dew`, `black frost` or `none`, and `condition`, the instantaneous reading behind it."""
	water: float = 0.0
	ice: float = 0.0
	frozenFromDew: bool = False
	mode: str = 'none'
	condition: Optional[dewfrost.Conditions] = None

	@property
	def liquid(self) -> float:
		return max(0.0, self.water - self.ice)


_dew: dict = {'state': None, 'at': None, 'look': None, 'said': None}


def _sunAltitude() -> Optional[float]:
	"""The sun's altitude now from `lib/light.py` (the sun's own altitude even when the moon is the light), or None
	without a location."""
	try:
		from LevityDash.lib import light as lightlib
		light = lightlib.current()
		if light.sun is not None:
			return float(light.sun)
		return float(light.altitude) if light.body == 'sun' else (-20.0 if light.body != 'fixed' else None)
	except Exception:  # noqa: BLE001 - no sun reading: the model does without cooling
		return None


def _weatherNow() -> dewfrost.Weather:
	"""The readings the dew and frost model uses, from the shared value sources."""
	return dewfrost.Weather(
		air=_follow('temperature'), humidity=_follow('humidity'), dewPoint=_follow('dewPoint'),
		cloudLow=_follow('cloudLow'), cloudMid=_follow('cloudMid'), cloudHigh=_follow('cloudHigh'), cloudCover=_follow('cloudCover'),
		wind=_follow('windSpeed'), surface=_follow('surfaceTemp'), shortwave=_follow('shortwave'),
		sunAltitude=_sunAltitude(), rain=_follow('rate'), snowfall=_follow('snowfall'))


def _look(state: dewfrost.State, weather: dewfrost.Weather) -> Dew:
	cond = dewfrost.conditions(weather)
	return Dew(state.water, state.ice, state.frozenFromDew, dewfrost.mode(state, cond), cond)


def _sunAt(when: datetime, cache: Optional[dict] = None) -> Optional[float]:
	"""The sun's altitude at a past moment, for replay, from the configured location. None without one."""
	if cache is not None and when in cache:
		return cache[when]
	value = None
	try:
		from LevityDash.lib import light as lightlib
		from LevityDash.lib.config import userConfig
		value = float(lightlib.compute(float(userConfig.lat), float(userConfig.lon), when).sun or -90.0)
	except Exception:  # noqa: BLE001 - no location or no ephem: replay goes without sun altitude
		value = None
	if cache is not None:
		cache[when] = value
	return value


def _historyWeather(since: datetime, until: datetime) -> list:
	"""`[(when, Weather)]` from the history store for the last `since..until`, sampled every `REPLAY_STEP` minutes with each
	reading carried forward (a few hours at most). Empty when history is off or holds nothing. Never raises."""
	try:
		from LevityDash import LevityDashboard
		from LevityDash.lib.plugins import history
		store = history.historyStore()
	except Exception:  # noqa: BLE001 - no data layer (a model test, a stripped frontend): nothing to replay
		return []
	if store is None:
		return []
	now = datetime.now(timezone.utc)
	since = since.astimezone(timezone.utc) if since.tzinfo else since.replace(tzinfo=timezone.utc)
	until = until.astimezone(timezone.utc) if until.tzinfo else until.replace(tzinfo=timezone.utc)
	series: dict = {}
	names = ('temperature', 'humidity', 'dewPoint', 'cloudLow', 'cloudMid', 'cloudHigh', 'cloudCover', 'windSpeed', 'surfaceTemp', 'shortwave', 'rate', 'snowfall')
	for name in names:
		key, want = KEYS[name]
		for candidate in (key, *ALIASES.get(name, ())):
			try:
				container = LevityDashboard.get_container(candidate)
			except Exception:  # noqa: BLE001
				container = None
			if not container:
				continue
			points: dict = {}
			for item in list(container.values()):
				plugin = getattr(item, 'source', None)
				if plugin is None:
					continue
				try:
					for when, value in history.readSeries(plugin, candidate, since):
						found = number(value, want)
						if found is not None:
							points[when.timestamp()] = found
				except Exception:  # noqa: BLE001 - one source's history missing: the others stand
					continue
			if points:
				series[name] = (sorted(points), points)
				break
	if 'temperature' not in series:
		return []
	start = max(since.timestamp(), min(times[0] for times, _ in series.values()))
	end = min(until.timestamp(), (now + timedelta(seconds=1)).timestamp())
	if end <= start:
		return []
	rows, sunCache = [], {}
	wanted = ['humidity', 'dewPoint', 'cloudLow', 'cloudMid', 'cloudHigh', 'cloudCover', 'windSpeed', 'surfaceTemp', 'shortwave', 'rate', 'snowfall']
	step = REPLAY_STEP * 60.0
	t = start
	while t <= end + 1e-6:
		values = {}
		for name in ('temperature', *wanted):
			entry = series.get(name)
			if entry is None:
				continue
			times, points = entry
			i = bisect.bisect_right(times, t) - 1
			if i >= 0 and t - times[i] <= HISTORY_MAX_AGE:
				values[name] = points[times[i]]
		if values.get('temperature') is not None:
			when = datetime.fromtimestamp(t, tz=timezone.utc)
			rows.append((when, dewfrost.Weather(sunAltitude=_sunAt(when, sunCache), **values)))
		t += step
	return rows


def _seedState(now: datetime, fresh: bool = True) -> dewfrost.State:
	"""A pane rebuilt by replaying the last `REPLAY_HOURS` from the history store, so a restart at 7 AM keeps a frosty
	morning. Without history it starts empty and says so."""
	since = now - timedelta(hours=REPLAY_HOURS)
	try:
		rows = _historyWeather(since, now)
	except Exception:  # noqa: BLE001 - replay must never stop the board
		log.warning('dew/frost: the history could not be read for replay; starting with nothing on the glass', exc_info=True)
		rows = []
	if not rows:
		log.warning('dew/frost: no history to replay; starting with nothing on the glass')
		return dewfrost.State()
	state = dewfrost.replay(rows, until=now)
	if _dewLogging():
		log.warning(f'dew replay: {len(rows)} rows over {REPLAY_HOURS:g} h -> water={state.water:.2f} ice={state.ice:.2f} frozenFromDew={state.frozenFromDew} stage={state.stage}')
	return state


def _dewLogging() -> bool:
	return os.environ.get('LEVITY_DEW_LOG', '').lower() not in ('', '0', 'false', 'no')


def _sayDew(weather: dewfrost.Weather, look: Dew) -> None:
	"""`LEVITY_DEW_LOG=1` prints the raw inputs, the surface temperature, the points, the verdict, why, and the accumulator,
	at first and on each change."""
	if not _dewLogging():
		return
	cond = look.condition
	def fmt(value):
		return 'None' if value is None else f'{value:g}' if isinstance(value, (int, float)) else str(value)
	raw = ' '.join(f'{name}={fmt(getattr(weather, name))}' for name in ('air', 'humidity', 'dewPoint', 'cloudLow', 'cloudMid', 'cloudHigh', 'cloudCover', 'wind', 'surface', 'shortwave', 'sunAltitude', 'rain', 'snowfall'))
	line = (f'dew auto: {raw} -> surface={fmt(cond.surface)}{" (estimated)" if cond.surfaceEstimated else " (measured)"} dewPoint={fmt(cond.dewPoint)} '
	        f'frostPoint={fmt(cond.frostPoint)} verdict={cond.verdict} mode={look.mode} deposit={fmt(round(cond.deposit, 2))} cap={fmt(cond.cap)} '
	        f'water={look.water:.2f} ice={look.ice:.2f} stage={"frozen dew" if look.frozenFromDew and look.ice > 0 else "dew" if look.liquid > 0 else "-"} '
	        f'why="{cond.reason}"')
	if line != _dew['said']:
		_dew['said'] = line
		log.warning(line)      # a board's log is often set to warnings only


def dewNow() -> Dew:
	"""What dew and frost the weather has put on the glass: the accumulator advanced at most once a minute, seeded by replaying
	history on the first call (`LEVITY_DEW_LOG=1` logs the inputs, the surface and the points, the verdict and why, and the
	accumulator)."""
	now = time.monotonic()
	cache = _dew
	state = cache['state']
	if state is not None and cache['at'] is not None and now - cache['at'] < DEW_EVERY:
		return cache['look']
	weather = _weatherNow()
	if state is None:
		state = _seedState(datetime.now(timezone.utc))
		cache['state'] = state
		cache['at'] = now
		look = _look(state, weather)
		cache['look'] = look
	else:
		minutes = max(0.0, (now - (cache['at'] if cache['at'] is not None else now)) / 60.0)
		state = dewfrost.step(state, weather, minutes)
		cache['state'] = state
		cache['at'] = now
		look = _look(state, weather)
		cache['look'] = look
	_sayDew(weather, look)
	return look


def iceAmount() -> float:
	"""The frost for `glass: {ice: auto}`: the frozen share of the model's accumulator, capped at `AUTO_ICE_MOST` (1.0, a
	frosted pane). The hoar shader grows a matte cover from the edges; beads that froze after forming as dew are drawn as
	beads (`dewNow`)."""
	return AUTO_ICE_MOST * dewNow().ice


# -- the falling rain and snow --

class Setting(NamedTuple):
	"""`[Sky] precipitation`: ``auto`` follows the weather, otherwise ``fixed`` is drawn; both unset is off."""
	auto: bool = False
	fixed: Optional[precipitation.Precipitation] = None

	def __bool__(self) -> bool:
		return self.auto or self.fixed is not None


def parseSetting(text: Any) -> Setting:
	"""`off` (or nothing), `auto`, or up to five numbers: how heavy (0..1), the share that is snow (0..1), the wind (-1..1), how dry the snow is (0 fat wet
	clumps .. 1) and what kind of rain it is (0 drizzle .. 1 a storm)."""
	text = str(text if text is not None else '').strip().casefold()
	if text in ('', 'off', 'none', 'false', 'no', '0'):
		return Setting()
	if text in ('auto', 'on', 'true', 'yes'):
		return Setting(auto=True)
	try:
		parts = [float(p) for p in text.split(',')]
		if not 1 <= len(parts) <= 5 or not all(math.isfinite(p) for p in parts):
			raise ValueError
	except ValueError:
		log.warning(f'[Sky] precipitation = {text!r} is not off, auto or up to five numbers (amount, snow, wind, dry, heft); it stays off')
		return Setting()
	amount, snow, wind, dry, heft = (*parts, *(0.0, 0.0, 0.0, 0.35, 0.5)[len(parts):])
	return Setting(fixed=precipitation.Precipitation(max(0.0, min(1.0, amount)), max(0.0, min(1.0, snow)), max(-1.0, min(1.0, wind)), max(0.0, min(1.0, dry)), max(0.0, min(1.0, heft))))


def _option(name: str, variable: str) -> Any:
	if (value := os.environ.get(variable)) not in (None, ''):
		return value
	try:
		from LevityDash.lib.config import userConfig
		return userConfig.get('Sky', name, fallback=None)
	except Exception:  # noqa: BLE001 - no config: unset
		return None


def setting() -> Setting:
	"""`[Sky] precipitation` in config.toml, or `LEVITY_PRECIPITATION`, which wins. Off unless one says otherwise."""
	return parseSetting(_option('precipitation', 'LEVITY_PRECIPITATION'))


def quality() -> int:
	"""0 two depths, 1 (default) four, 2 four at the screen's own pixels: `[Sky] precipitation-quality` or `LEVITY_PRECIPITATION_QUALITY`."""
	try:
		return max(0, min(2, int(_option('precipitation-quality', 'LEVITY_PRECIPITATION_QUALITY') or 1)))
	except ValueError:
		return 1


def _facing() -> float:
	try:
		from LevityDash.lib.facing import resolveFacing, skyFacing
		return resolveFacing(None, skyFacing(), default=180.0)
	except Exception:  # noqa: BLE001 - a facing that cannot be read is reported where the sky is drawn
		return 180.0


_said: list = [None, None]       # what `_say` logged last, and when auto was first asked for


def _say(now: precipitation.Precipitation, readings: dict) -> None:
	"""`LEVITY_PRECIPITATION_LOG=1` logs what `auto` reads and draws, at first and on each change. Without it, only a rain rate that stays away."""
	if _said[1] is None:
		_said[1] = time.monotonic()
	if readings['rate'] is None and time.monotonic() - _said[1] > 60 and 'no rate' not in _warned:
		_warned.add('no rate')
		log.warning(f'[Sky] precipitation = auto, but {KEYS["rate"][0]} has had no value for a minute; nothing falls until it has')
	if os.environ.get('LEVITY_PRECIPITATION_LOG', '').lower() in ('', '0', 'false', 'no'):
		return
	text = ' '.join(f'{name}={value if value is None else round(value, 2)}' for name, value in readings.items())
	if (line := f'precipitation auto: {text} -> amount={now.amount:g} snow={now.snow:g} wind={now.wind:g} dry={now.dry:g} heft={now.heft:g}') != _said[0]:
		_said[0] = line
		log.warning(line)      # a board's log is often set to warnings only


def precipitationNow(chosen: Setting) -> precipitation.Precipitation:
	"""What to draw now for ``chosen``."""
	if chosen.fixed is not None:
		return chosen.fixed
	if not chosen.auto:
		return precipitation.Precipitation(0.0, 0.0, 0.0)
	found = {name: _follow(name) for name in ('rate', 'snowfall', 'temperature', 'windSpeed', 'windDirection', 'code')}
	now = precipitation.fromWeather(found['rate'], found['snowfall'], found['temperature'], found['windSpeed'], found['windDirection'], _facing(), found['code'])
	_say(now, found)
	return now
