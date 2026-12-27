"""The weather outside, as the numbers the frost on the glass and the falling rain and snow are drawn from.

One set of value sources, opened the first time something asks and shared by everything after that, so a board with no
`glass: {ice: auto}` and no precipitation layer never subscribes to anything. A reading nobody publishes stays None, and
the two `fromWeather` functions know what to do without it.
"""
from __future__ import annotations

import math
import os
from typing import Any, NamedTuple, Optional

from LevityDash.lib.log import LevityLogger
from LevityDash.lib.ui import frostglass, precipitation

__all__ = ['KEYS', 'Setting', 'iceAmount', 'number', 'parseSetting', 'precipitationNow', 'quality', 'setting']

log = LevityLogger.getChild('weatherFeed')

#: name -> (key, what its number is turned into)
KEYS = {
	'temperature': ('environment.temperature.temperature', 'C'),
	'humidity': ('environment.humidity.humidity', '%'),
	'rate': ('environment.precipitation.precipitation', 'mm/h'),
	# Open-Meteo reports snowfall in cm but the plugin declares it as mm, so the number it carries as "mm/hr" is cm/h.
	'snowfall': ('environment.precipitation.show', 'mm/h'),
	'windSpeed': ('environment.wind.speed.speed', 'm/s'),
	'windDirection': ('environment.wind.direction.direction', 'deg'),
	'code': ('environment.condition.weatherCode', 'code'),
}

_LENGTHS = {'mm': 0.001, 'cm': 0.01, 'm': 1.0, 'km': 1000.0, 'in': 0.0254, 'ft': 0.3048, 'mi': 1609.344, 'nmi': 1852.0}
_TIMES = {'s': 1.0, 'sec': 1.0, 'min': 60.0, 'h': 3600.0, 'hr': 3600.0, 'd': 86400.0, 'day': 86400.0}
_SPEEDS = {'mph': 0.44704, 'kph': 1 / 3.6, 'kmh': 1 / 3.6, 'mps': 1.0, 'kn': 0.514444, 'kt': 0.514444, 'kts': 0.514444, 'knots': 0.514444}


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
	"""A reading as a plain number in ``want`` (`C`, `%`, `mm/h`, `m/s`, `deg`, `code`), whatever unit it is shown in. None if it is not one.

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
	if want in ('mm/h', 'm/s') and (unit := str(getattr(value, 'unit', '') or '')):
		if (factor := _perSecond(unit)) is None:
			return None
		found *= factor * (3.6e6 if want == 'mm/h' else 1.0)
	elif want == '%' and found <= 1.0:
		found *= 100.0   # unitcorn's Humidity(88%) is the number 0.88
	return found


_values: dict = {}
_bindings: dict = {}


def _follow(name: str) -> Optional[float]:
	"""The last reading of ``KEYS[name]``, subscribing on the first call."""
	if name not in _bindings:
		_bindings[name] = None
		key, want = KEYS[name]
		try:
			from LevityDash.lib.stateful import Binding
			from LevityDash.lib.valuesource import openValueSource
			source = openValueSource(key, f'weather {name}', 'the frost and the falling rain and snow do without it')
			if source is not None:
				def read(reading):
					found = number(getattr(reading, 'value', reading), want)
					if found is not None:
						_values[name] = found
				_bindings[name] = Binding(source, read)
		except Exception:  # noqa: BLE001 - no reading is the safe answer
			log.debug('weather %s could not be followed', name, exc_info=True)
	return _values.get(name)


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


def precipitationNow(chosen: Setting) -> precipitation.Precipitation:
	"""What to draw now for ``chosen``."""
	if chosen.fixed is not None:
		return chosen.fixed
	if not chosen.auto:
		return precipitation.Precipitation(0.0, 0.0, 0.0)
	return precipitation.fromWeather(_follow('rate'), _follow('snowfall'), _follow('temperature'), _follow('windSpeed'), _follow('windDirection'), _facing(), _follow('code'))
