"""The weather as the inputs of the falling rain and snow behind the board (glass_quick/Precipitation.qml). Qt-free.

`fromWeather` gives `amount` (0 nothing .. 1 a downpour or a heavy fall), `snow` (the share of it that is snow, between
for sleet), `wind` (-1 blowing to the left of the screen .. 1 to the right) and `dry` (what kinds of flake: 0 wet snow in fat
clumps .. 1 dry snow, smaller and looser) and `heft` (what kind of rain: 0 drizzle, 0.5 steady rain, 1 a storm's fat drops).
"""
from __future__ import annotations

import math
from typing import NamedTuple, Optional

__all__ = ['Precipitation', 'fromWeather', 'MIN_RATE']

#: Under this much water (mm/h) nothing is drawn: a model's trace of rain, not weather.
MIN_RATE = 0.05

#: Water (mm/h) and fresh snow (cm/h) from which the fall is as heavy as it gets.
FULL_RAIN = 8.0
FULL_SNOW = 2.5

#: A cm of fresh snow holds about this many mm of water (Open-Meteo counts 7 cm of snow as 10 mm).
MM_PER_CM = 10 / 7

#: Without a snowfall figure the temperature says which it is: snow at or under the first, rain at or over the second (°C).
ALL_SNOW, ALL_RAIN = 0.0, 2.5

#: Snow at or over the first is wet and sticks together in fat clumps; at or under the second it is dry (°C).
WET_SNOW, DRY_SNOW = -1.0, -12.0

#: What kind of rain a rate is when no weather code says: (mm/h, heft), straight between the points.
_HEFT = ((0.2, 0.0), (1.0, 0.4), (4.0, 0.55), (10.0, 1.0))

#: Wind across the screen (m/s) that slants the fall all the way.
FULL_WIND = 12.0


class Precipitation(NamedTuple):
	amount: float
	snow: float
	wind: float
	dry: float = 0.35
	heft: float = 0.5


def _number(value) -> Optional[float]:
	if value is None:
		return None
	value = float(value)
	return value if math.isfinite(value) else None


def _amount(rate: float, full: float) -> float:
	"""A trace shows faintly; `full` and over is 1. Logarithmic, as the eye reads it."""
	return min(1.0, 0.12 + 0.88 * math.log1p(rate) / math.log1p(full))


def _heft(rate: float, code: Optional[float]) -> float:
	"""The kind of rain, from how hard it falls and the WMO weather code: drizzle stays fine, showers and thunder bring fat drops."""
	heft = _HEFT[0][1] if rate <= _HEFT[0][0] else _HEFT[-1][1]
	for (r0, h0), (r1, h1) in zip(_HEFT, _HEFT[1:]):
		if r0 < rate <= r1:
			heft = h0 + (h1 - h0) * (rate - r0) / (r1 - r0)
	if code is None:
		return heft
	if 51 <= code <= 57:
		return min(heft, 0.15)
	if 61 <= code <= 67:
		return min(max(heft, 0.4), 0.7)
	if 80 <= code <= 82:
		return max(heft, 0.75)
	if code >= 95:
		return 1.0
	return heft


def fromWeather(rate: Optional[float], snowfall: Optional[float] = None, tempC: Optional[float] = None,
                windSpeed: Optional[float] = None, windDirection: Optional[float] = None, facing: float = 180.0, code: Optional[float] = None) -> Precipitation:
	"""``rate`` is all precipitation as water (mm/h), ``snowfall`` the fresh snow (cm/h), ``windDirection`` the bearing the
	wind comes *from* and ``facing`` the bearing the screen looks toward (`lib/facing.py`). ``code`` is the WMO weather code. Any may be None or NaN.

	A ``snowfall`` figure, 0 included, decides the snow share; only without one does the temperature."""
	rate, snowfall, tempC = _number(rate), _number(snowfall), _number(tempC)
	water = max(rate or 0.0, 0.0)
	frozen = max(snowfall or 0.0, 0.0)
	water = max(water, frozen * MM_PER_CM)
	if water < MIN_RATE:
		return Precipitation(0.0, 0.0, 0.0)
	if snowfall is not None:
		share = min(1.0, frozen * MM_PER_CM / water)
	elif tempC is not None:
		share = min(1.0, max(0.0, (ALL_RAIN - tempC) / (ALL_RAIN - ALL_SNOW)))
	else:
		share = 0.0
	amount = (1 - share) * _amount(water, FULL_RAIN) + share * _amount(water / MM_PER_CM, FULL_SNOW)
	speed, direction = _number(windSpeed), _number(windDirection)
	wind = 0.0
	if speed is not None and direction is not None:
		across = speed * math.sin(math.radians(direction + 180.0 - facing))   # + toward the right of the screen
		wind = max(-1.0, min(1.0, across / FULL_WIND))
	dry = 0.35 if tempC is None else min(1.0, max(0.0, (WET_SNOW - tempC) / (WET_SNOW - DRY_SNOW)))
	return Precipitation(round(amount, 3), round(share, 3), round(wind, 3), round(dry, 3), round(_heft(water, _number(code)), 3))
