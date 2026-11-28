"""The configured location as text, so a dashboard can show which place it is using.

`describe()` is what `$location` resolves to in every dashboard (`CentralPanel._load` adds it to the shared
variables) and what the weather map writes under its stamp. A wrong `[Location]` is then visible at a glance
instead of only in the weather it produces.
"""
from __future__ import annotations

import logging
from typing import Optional

__all__ = ['configured', 'describe', 'formatCoordinates', 'UNKNOWN']

log = logging.getLogger('LevityDash.location')

#: Shown when the config has no usable location and the IP guess failed.
UNKNOWN = 'Location not set'


def formatCoordinates(lat: float, lon: float, places: int = 2) -> str:
	"""`12.34°N 45.67°W`: hemisphere letters instead of signs, which read at a distance."""
	ns = 'N' if lat >= 0 else 'S'
	ew = 'E' if lon >= 0 else 'W'
	return f'{abs(lat):.{places}f}°{ns} {abs(lon):.{places}f}°{ew}'


def configured() -> Optional[tuple[float, float]]:
	"""`(lat, lon)` from `[Location]` (or the IP guess the config makes when it is empty), or None when unknown."""
	try:
		from LevityDash.lib.config import userConfig
		lat, lon = userConfig.loc
		if getattr(userConfig, 'locationKnown', True) is False:
			return None
		return float(lat), float(lon)
	except Exception as error:  # noqa: BLE001 - a missing location must never stop a dashboard loading
		log.warning(f'the location could not be read from the config: {error!r}')
		return None


def describe(places: int = 2) -> str:
	"""The configured place as `12.34°N 45.67°W`, or `UNKNOWN`."""
	where = configured()
	return UNKNOWN if where is None else formatCoordinates(*where, places=places)
