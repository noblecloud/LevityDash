"""Where the sun and the moon are, sampled across a window, for a graph that has no stored history.

A graph plots keys the plugins publish; these two are not keys. The height of each body is pure maths on
the time and the place (`ephem`, through the same observer `lib/moonorientation.py` builds), so a mini
graph can draw a day of sun and moon without any history behind it and without the plugins running.

No Qt here: the graph asks for a list of `(time, degrees)` and draws it. The place comes from the config
at the call site, never from this module.
"""
from datetime import datetime, timedelta, timezone
from math import degrees
from typing import Callable

import ephem

__all__ = ['SERIES', 'altitude', 'altitudeSeries']

#: The series a plot can name with `series:`. Each body is a fresh ephem object per sample: ephem's
#: Sun/Moon hold their computed state, so sharing one between overlapping calls would mix them up.
SERIES = {
	'sun-altitude':  ephem.Sun,
	'moon-altitude': ephem.Moon,
}


def _observer(lat: float, lon: float) -> ephem.Observer:
	observer = ephem.Observer()
	observer.lat = str(lat)
	observer.lon = str(lon)
	observer.elevation = 0
	# No refraction: the geometric height, the same measure as `astronomy.sun.elevation`.
	observer.pressure = 0
	return observer


def _at(observer: ephem.Observer, when: datetime) -> None:
	observer.date = when.astimezone(timezone.utc).replace(tzinfo=None).strftime('%Y/%m/%d %H:%M:%S')


def altitude(series: str, lat: float, lon: float, when: datetime) -> float:
	"""The height of a body above the horizon in degrees at `when`; negative below it.

	`series` is a name from `SERIES` (`sun-altitude`, `moon-altitude`).
	"""
	try:
		body = SERIES[series]
	except KeyError:
		raise ValueError(f'no series {series!r}; it is one of {sorted(SERIES)}') from None
	observer = _observer(lat, lon)
	_at(observer, when)
	target = body()
	target.compute(observer)
	return degrees(float(target.alt))


def altitudeSeries(
	series: str,
	start: datetime,
	end: datetime,
	step: timedelta,
	lat: float,
	lon: float,
) -> list[tuple[datetime, float]]:
	"""`(time, degrees)` samples of one body, `start` to `end` inclusive, one every `step`.

	A step of zero or less raises rather than looping forever; the caller sizes `step` so a window carries
	a workable number of points.
	"""
	if step <= timedelta(0):
		raise ValueError(f'step must be positive, not {step!r}')
	if end < start:
		start, end = end, start
	try:
		body: Callable[[], ephem.Body] = SERIES[series]
	except KeyError:
		raise ValueError(f'no series {series!r}; it is one of {sorted(SERIES)}') from None
	observer = _observer(lat, lon)
	samples = []
	when = start
	while when <= end:
		_at(observer, when)
		target = body()
		target.compute(observer)
		samples.append((when, degrees(float(target.alt))))
		when = when + step
	return samples
