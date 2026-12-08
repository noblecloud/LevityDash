"""Upper-air weather for contrails (Qt-free): what the air at cruise height does to a trail.

A contrail forms below about -40 C and lasts as long as the air is near ice saturation: dry air takes it
away in seconds to minutes, air at or above saturation keeps it for an hour or more and lets it spread into a
cirrus-like sheet, faster where the wind shears. Open-Meteo has temperature, relative humidity and wind at the
pressure levels (300, 250 and 200 hPa) but no ice saturation, so `iceRatio` works it out. Notes and sources:
/mnt/project-files/levitydash/contrails/contrail-research.md. Relative humidity there is taken as over water
(Open-Meteo's docs do not say), the usual convention.
"""
import json
import math
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

LEVELS = (300, 250, 200)
_VARS = ('temperature', 'relative_humidity', 'wind_speed', 'wind_direction')
#: The most seconds a trail lasts on screen (the shader packs life into a float with other numbers).
MAX_LIFE = 1500.0


@dataclass(frozen=True)
class Look:
	"""How one trail looks: seconds it lasts, 0 (crisp line) to 1 (fluffy), and a width multiplier."""
	life: float
	fluff: float
	spread: float


#: level hPa -> (temperature C, relative humidity %, wind m/s, wind direction deg)
Air = Dict[int, Tuple[float, float, float, float]]


def pressureAt(altitudeM: float) -> float:
	"""hPa at a height in metres (standard atmosphere, good to a few percent up to 20 km)."""
	return 1013.25 * (1.0 - altitudeM / 44330.0) ** 5.255


def iceRatio(tempC: float) -> float:
	"""Saturation vapour pressure over water divided by that over ice (Magnus): 1.0 at 0 C, ~1.55 at -45 C."""
	water = math.exp(17.62 * tempC / (243.12 + tempC))
	ice = math.exp(22.46 * tempC / (272.62 + tempC))
	return water / ice


def _lerp(pressure: float, air: Air, index: int) -> float:
	"""A value at `pressure`, interpolated in log pressure between the nearest two levels (held past the ends)."""
	levels = sorted(air)  # 200, 250, 300
	if pressure <= levels[0]:
		return air[levels[0]][index]
	if pressure >= levels[-1]:
		return air[levels[-1]][index]
	for low, high in zip(levels, levels[1:]):
		if low <= pressure <= high:
			f = math.log(pressure / low) / math.log(high / low)
			return air[low][index] * (1 - f) + air[high][index] * f
	return air[levels[-1]][index]


def shear(air: Air) -> float:
	"""Wind shear across the 300 to 200 hPa layer (about 3.6 km deep), m/s per km."""
	if 300 not in air or 200 not in air:
		return 0.0
	vectors = []
	for level in (300, 200):
		_, _, speed, direction = air[level]
		rad = math.radians(direction)
		vectors.append((speed * math.sin(rad), speed * math.cos(rad)))
	return math.hypot(vectors[0][0] - vectors[1][0], vectors[0][1] - vectors[1][1]) / 3.6


def look(air: Optional[Air], altitudeM: float, jitter: float = 0.0) -> Optional[Look]:
	"""The trail's look for a flight at `altitudeM`, or None when there is no upper-air data.

	`jitter` (-1..1) moves the ice saturation a few percent so neighbouring flights are not twins; real
	humidity is patchy at that scale. Life 0 means the air is too warm for a trail at all.
	"""
	if not air:
		return None
	p = pressureAt(altitudeM)
	temp = _lerp(p, air, 0)
	rh = max(1.0, _lerp(p, air, 1))
	if temp > -36.0:
		return Look(0.0, 0.0, 1.0)
	rhi = rh / 100.0 * iceRatio(temp) * (1.0 + 0.08 * jitter)
	s = shear(air)
	if rhi < 1.0:
		dry = max(0.0, min(1.0, (rhi - 0.6) / 0.4))
		life = 10.0 + 170.0 * dry
		fluff = 0.05 + 0.08 * dry
		spread = 0.7 + 0.3 * dry
	else:
		wet = max(0.0, min(1.0, (rhi - 1.0) / 0.3))
		life = 600.0 + (MAX_LIFE - 600.0) * wet
		fluff = 0.25 + 0.5 * wet
		spread = 1.2 + 1.8 * wet
	fluff += 0.15 * max(0.0, min(1.0, (s - 3.0) / 5.0))
	if temp > -40.0:  # marginal: forms, but thinly and briefly
		life *= 0.4
	return Look(min(MAX_LIFE, life), min(1.0, fluff), spread)


def url(lat: float, lon: float) -> str:
	names = ','.join(f'{v}_{level}hPa' for level in LEVELS for v in _VARS)
	query = urllib.parse.urlencode({'latitude': lat, 'longitude': lon, 'hourly': names, 'forecast_days': 2, 'timezone': 'UTC', 'wind_speed_unit': 'ms'})
	return f'https://api.open-meteo.com/v1/forecast?{query}'


def parse(data: dict, now: Optional[datetime] = None) -> Optional[Air]:
	"""The `Air` for the hour nearest `now` from an Open-Meteo answer, or None if it lacks the levels."""
	hourly = data.get('hourly') or {}
	times = hourly.get('time') or []
	if not times:
		return None
	now = now or datetime.now(timezone.utc)
	stamp = now.strftime('%Y-%m-%dT%H:00')
	index = times.index(stamp) if stamp in times else 0
	air: Air = {}
	for level in LEVELS:
		try:
			row = tuple(float(hourly[f'{v}_{level}hPa'][index]) for v in _VARS)
		except (KeyError, IndexError, TypeError, ValueError):
			continue
		air[level] = row
	return air if len(air) == len(LEVELS) else None


def fetch(lat: float, lon: float, timeout: float = 20.0) -> Optional[Air]:
	"""Blocking: ask Open-Meteo for the pressure levels. Call from a worker thread. None on any failure."""
	try:
		with urllib.request.urlopen(url(lat, lon), timeout=timeout) as response:
			return parse(json.loads(response.read()))
	except Exception:  # noqa: BLE001 - offline, rate limited, bad answer: the sky falls back to its constant
		return None
