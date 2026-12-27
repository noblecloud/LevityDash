"""The sun, from the clock and the configured location. No network, no key.

Publishes realtime keys that a sun-arc dial and a moon tile read:

- ``astronomy.sun.hour``: the local hour of day as a decimal (15.5 is 15:30).
- ``astronomy.sun.elevation``: the sun's height above the horizon in degrees, negative at night
  (-6 is the end of civil twilight, -18 full dark). A dashboard's ``background: {by: ...}`` follows it.
- ``astronomy.sun.remaining``: minutes of daylight left today. It is 0 at night
  and counts down from the day's length at sunrise.
- ``astronomy.sun.progress``: how much of today's daylight has passed, 0 before sunrise to 100 from sunset on.
- ``astronomy.moon.phase``: the name of the moon's phase (``Waxing gibbous``).
- ``astronomy.moon.lit``: the share of the moon's face that is lit, in percent.

Sunrise and sunset come from ``ephem``, the same library the moon uses, for the
``[Location]`` latitude and longitude in the main config. During a polar day
or night the day is treated as the whole 24 hours or nothing.

The plugin is on by default. Set ``enabled = false`` in
``<config dir>/plugins/Astronomy.toml`` to turn it off. A scenario that defines
either key wins over it, so renders stay repeatable.
"""
import math
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

import ephem

from LevityDash.lib.plugins.api import Key, PollingPlugin

ASTRONOMY_KEYS = {
	'astronomy.sun.hour': Key('number', 'Hour of day'),
	'astronomy.sun.remaining': Key('number', 'Daylight left (minutes)'),
	'astronomy.sun.elevation': Key('number', 'Sun elevation (degrees)'),
	'astronomy.sun.progress': Key('number', 'Share of daylight passed'),
	'astronomy.moon.phase': Key('text', 'Moon phase'),
	'astronomy.moon.lit': Key('%', 'Moon lit'),
}


def _sunTimes(lat: float, lon: float, now: datetime) -> Tuple[Optional[datetime], Optional[datetime]]:
	"""Today's sunrise and sunset as aware local datetimes, or ``None`` for a polar day or night."""
	observer = ephem.Observer()
	observer.lat, observer.lon = str(lat), str(lon)
	observer.pressure = 0
	observer.horizon = '-0:34'
	localNoon = now.replace(hour=12, minute=0, second=0, microsecond=0)
	observer.date = localNoon.astimezone(timezone.utc).replace(tzinfo=None)
	sun = ephem.Sun()
	try:
		rise = observer.previous_rising(sun, use_center=True).datetime().replace(tzinfo=timezone.utc).astimezone(now.tzinfo)
		sset = observer.next_setting(sun, use_center=True).datetime().replace(tzinfo=timezone.utc).astimezone(now.tzinfo)
	except (ephem.AlwaysUpError, ephem.NeverUpError):
		return None, None
	return rise, sset


def sunValues(lat: float, lon: float, now: Optional[datetime] = None) -> Tuple[float, float]:
	"""``(hour, minutes of daylight left)`` at ``now``. Pure, so a test can call it."""
	now = (now or datetime.now()).astimezone()
	hour = round(now.hour + now.minute / 60 + now.second / 3600, 4)
	rise, sset = _sunTimes(lat, lon, now)
	if rise is None:
		up = ephem.Observer()
		up.lat, up.lon, up.date = str(lat), str(lon), now.astimezone(timezone.utc).replace(tzinfo=None)
		sun = ephem.Sun(up)
		return hour, (1440.0 if float(sun.alt) > 0 else 0.0)
	if now >= sset or now < rise:
		return hour, 0.0
	return hour, round((sset - now) / timedelta(minutes=1), 1)


def sunElevation(lat: float, lon: float, now: Optional[datetime] = None) -> float:
	"""The sun's height above the horizon at ``now`` in degrees, negative below it. Pure, so a test can call it."""
	now = (now or datetime.now()).astimezone()
	observer = ephem.Observer()
	observer.lat, observer.lon = str(lat), str(lon)
	observer.pressure = 0
	observer.date = now.astimezone(timezone.utc).replace(tzinfo=None)
	return round(math.degrees(float(ephem.Sun(observer).alt)), 2)


def sunProgress(lat: float, lon: float, now: Optional[datetime] = None) -> float:
	"""The share of today's daylight that has passed, 0 to 100. Pure, so a test can call it."""
	now = (now or datetime.now()).astimezone()
	rise, sset = _sunTimes(lat, lon, now)
	if rise is None or sset <= rise:
		return 0.0
	return round(max(0.0, min(1.0, (now - rise) / (sset - rise))) * 100, 1)


def moonValues(now: Optional[datetime] = None) -> Tuple[str, float]:
	"""``(phase name, percent lit)`` at ``now``. Pure, so a test can call it."""
	when = (now or datetime.now()).astimezone().astimezone(timezone.utc).replace(tzinfo=None)
	date = ephem.Date(when)
	last, nxt = ephem.previous_new_moon(date), ephem.next_new_moon(date)
	age = (date - last) / (nxt - last)              # 0 new, .5 full
	lit = round(float(ephem.Moon(date).phase), 1)
	if lit >= 99.0:
		name = 'Full moon'
	elif lit <= 1.0:
		name = 'New moon'
	elif 0.22 <= age <= 0.28:
		name = 'First quarter'
	elif 0.72 <= age <= 0.78:
		name = 'Last quarter'
	else:
		shape = 'crescent' if lit < 50 else 'gibbous'
		name = f"{'Waxing' if age < 0.5 else 'Waning'} {shape}"
	return name, lit


class Astronomy(PollingPlugin):
	"""Publishes ``ASTRONOMY_KEYS``. See the module docstring."""

	keys = ASTRONOMY_KEYS
	settings = {'interval': 30}
	settingsSection = 'Astronomy'
	enabledByDefault = True
	interval = 30
	minInterval = 5

	async def fetch(self) -> dict:
		lat, lon = self.location
		hour, remaining = sunValues(lat, lon)
		phase, lit = moonValues()
		return {
			'astronomy.sun.hour': hour,
			'astronomy.sun.remaining': remaining,
			'astronomy.sun.elevation': sunElevation(lat, lon),
			'astronomy.sun.progress': sunProgress(lat, lon),
			'astronomy.moon.phase': phase,
			'astronomy.moon.lit': lit,
		}


__plugin__ = Astronomy
