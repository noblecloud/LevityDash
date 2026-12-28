"""The weather outside, as the numbers the frost on the glass and the falling rain and snow are drawn from.

One set of value sources, opened the first time something asks and shared by everything after that, so a board with no
`glass: {ice: auto}` and no precipitation layer never subscribes to anything. A reading nobody publishes stays None, and
the two `fromWeather` functions know what to do without it.
"""
from __future__ import annotations

import math
import os
import time
from typing import Any, NamedTuple, Optional

from LevityDash.lib.log import LevityLogger
from LevityDash.lib.ui import frostglass, precipitation

__all__ = ['KEYS', 'Setting', 'iceAmount', 'number', 'parseSetting', 'precipitationNow', 'quality', 'rainRate', 'setting']

log = LevityLogger.getChild('weatherFeed')

#: name -> (key, what its number is turned into)
KEYS = {
	'temperature': ('environment.temperature.temperature', 'C'),
	'humidity': ('environment.humidity.humidity', '%'),
	'rate': ('environment.precipitation.precipitation', 'mm/h'),
	'snowfall': ('environment.precipitation.show', 'cm/h'),
	'windSpeed': ('environment.wind.speed.speed', 'm/s'),
	'windDirection': ('environment.wind.direction.direction', 'deg'),
	'code': ('environment.condition.weatherCode', 'code'),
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
	try:
		if name not in _sources:
			from LevityDash.lib.valuesource import openValueSource
			source = openValueSource(key, f'weather {name}', 'the frost and the falling rain and snow do without it')
			if source is not None:
				source.subscribe(_ignore)      # so that the key is asked for and its best plugin followed
			_sources[name] = source
		if (source := _sources[name]) is not None and (found := number(source.get(), want)) is not None:
			reading[:2] = found, now
	except Exception:  # noqa: BLE001 - no reading is the safe answer
		_warnOnce(name, f'weather {name} ({key}) could not be read; the frost and the falling rain and snow do without it until it can')
	if now - reading[1] > KEEP:
		reading[0] = None
	return reading[0]


def rainRate() -> Optional[float]:
	"""All that falls, as water in mm/h: what `glass: {rain: auto}` follows, the same reading as the falling rain's."""
	return _follow('rate')


#: As far as `ice: auto` lets the frost in. Real cards are written on to within a few pixels of their edges: at 0.25 a caption or two
#: has ice behind it, at 0.5 the small ones cannot be read. A number in the board's YAML may still go to 1.
AUTO_ICE_MOST = 0.25


def iceAmount() -> float:
	"""The frost for `glass: {ice: auto}`: it shows soon after freezing, then creeps up to `AUTO_ICE_MOST`."""
	return AUTO_ICE_MOST * frostglass.fromWeather(_follow('temperature'), _follow('humidity')) ** 0.6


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
