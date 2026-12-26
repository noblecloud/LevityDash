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
import asyncio
import math
import os
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

import ephem

from LevityDash.lib.config import userConfig
from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.ble import LifecyclePlugin
from LevityDash.lib.plugins.builtin.Fixture import buildSchema, ENV_VAR, loadScenario
from LevityDash.lib.plugins.schema import LevityDatagram

log = LevityPluginLog.getChild('Astronomy')

ASTRONOMY_KEYS = {
	'astronomy.sun.hour': dict(unit='int', min=0, max=24, title='Hour of day'),
	'astronomy.sun.remaining': dict(unit='int', min=0, max=1440, title='Daylight left (minutes)'),
	'astronomy.sun.elevation': dict(unit='int', min=-90, max=90, title='Sun elevation (degrees)'),
	'astronomy.sun.progress': dict(unit='int', min=0, max=100, title='Share of daylight passed'),
	'astronomy.moon.phase': dict(unit='str', title='Moon phase'),
	'astronomy.moon.lit': dict(unit='%', min=0, max=100, title='Moon lit'),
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


class Astronomy(LifecyclePlugin, realtime=True, hourly=False, logged=False):
	"""Publishes ``ASTRONOMY_KEYS``. See the module docstring."""

	name = 'Astronomy'

	__defaultConfig__ = """
	[plugin]
	enabled = true

	[Astronomy]
	interval = 30
	"""

	def __init__(self):
		self.schema, self._sourceKeys = buildSchema({'keys': {k: dict(v) for k, v in ASTRONOMY_KEYS.items()}}, epoch=True)
		super().__init__()
		self._scenarioKeys = set()
		if os.environ.get(ENV_VAR, '').strip():
			try:
				self._scenarioKeys = {key.partition('#')[0] for key in loadScenario(os.environ[ENV_VAR].strip())['keys']}
			except Exception as e:  # noqa: BLE001 - the Fixture reports a bad scenario
				log.debug(f'Astronomy: no scenario keys to skip: {e}')

	@property
	def interval(self) -> float:
		try:
			return max(5.0, float(self.config.getOrSet('Astronomy', 'interval', '30', self.config.getfloat)))
		except Exception:
			return 30.0

	def publish(self) -> None:
		hour, remaining = sunValues(float(userConfig.lat), float(userConfig.lon))
		phase, lit = moonValues()
		values = {
			'astronomy.sun.hour': hour,
			'astronomy.sun.remaining': remaining,
			'astronomy.sun.elevation': sunElevation(float(userConfig.lat), float(userConfig.lon)),
			'astronomy.sun.progress': sunProgress(float(userConfig.lat), float(userConfig.lon)),
			'astronomy.moon.phase': phase,
			'astronomy.moon.lit': lit,
		}
		realtime = {'time': int(datetime.now().timestamp())}
		for key, value in values.items():
			if key not in self._scenarioKeys:
				realtime[self._sourceKeys[key]] = value
		datagram = LevityDatagram(realtime, schema=self.schema, dataMap=self.schema.dataMaps['realtime'], static=False)
		self.realtime.update(datagram)

	async def onStart(self) -> None:
		self.publish()
		self._ticker = asyncio.ensure_future(self._tick())

	async def _tick(self) -> None:
		while True:
			await asyncio.sleep(self.interval)
			try:
				self.publish()
			except Exception as e:
				log.error(f'Astronomy: publish failed: {e}')

	async def onStop(self) -> None:
		ticker = getattr(self, '_ticker', None)
		if ticker is not None:
			ticker.cancel()


__plugin__ = Astronomy
