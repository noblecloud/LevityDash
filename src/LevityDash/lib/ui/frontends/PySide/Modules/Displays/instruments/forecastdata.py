"""What the forecast instruments share: series turned into plain numbers in the units they draw in.

No `type:` of its own. Temperatures are shown in the configured unit, rain is worked in mm/h, wind in mph.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta
from typing import Optional

import unitcorn as wu
from PySide6.QtGui import QColor

from LevityDash.lib.phrases import hourly
from LevityDash.lib.plugins.utils import localizeValue
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.colors.gradient import Gradient
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import mix
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series

__all__ = ['Samples', 'shown', 'fahrenheit', 'celsius', 'millimetres', 'milesPerHour', 'fraction', 'heat', 'tint', 'inches']


#: Unit conversions already made: {(which, class of the measurement, its number): the answer}. A series is hundreds of
#: measurements that several instruments read again at every tick, most of them the same few numbers, and making a
#: measurement in another unit costs far more than looking one up.
_made: dict = {}


def remember(which: str, raw, make):
	"""`make(raw)`, kept by what it depends on: the measurement's class and number."""
	key = which, type(raw), float(raw)
	try:
		return _made[key]
	except KeyError:
		if len(_made) > 20000:
			_made.clear()
		out = _made[key] = make(raw)
		return out


def _raw(series: Series, i: int):
	raw = series.raw[i] if series.raw is not None else None
	return raw if isinstance(raw, wu.Measurement) else None


def shown(series: Series, i: int) -> float:
	"""The sample as the dashboard shows it: in the configured unit."""
	raw = _raw(series, i)
	return remember('shown', raw, lambda r: float(localizeValue(r))) if raw is not None else float(series.values[i])


def fahrenheit(series: Series, i: int) -> float:
	raw = _raw(series, i)
	if raw is not None:
		return remember('fahrenheit', raw, lambda r: float(wu.temperature.Fahrenheit(r)))
	value = float(series.values[i])
	return value * 9 / 5 + 32 if series.unit.lower().lstrip('°') == 'c' else value


def celsius(series: Series, i: int) -> float:
	return (fahrenheit(series, i) - 32) * 5 / 9


def millimetres(series: Series, i: int) -> float:
	"""A rain rate as mm/h."""
	raw = _raw(series, i)
	if raw is not None and hasattr(type(raw), 'mmh'):
		return remember('mmh', raw, lambda r: float(r.mmh))
	value = float(series.values[i])
	return value * 25.4 if series.unit.lower().startswith('in') else value


def milesPerHour(series: Series, i: int) -> float:
	raw = _raw(series, i)
	if raw is not None and hasattr(type(raw), 'mph'):
		return remember('mph', raw, lambda r: float(r.mph))
	value = float(series.values[i])
	scale = {'km/h': 0.621371, 'kmh': 0.621371, 'm/s': 2.236936, 'kn': 1.150779}
	return value * scale.get(series.unit.lower(), 1.0)


def fraction(series: Series, i: int) -> float:
	"""Cloud cover as 0 to 1, whether it came as a percentage measurement or a number out of 100."""
	value = float(series.values[i])
	if _raw(series, i) is not None:
		return value
	return value / 100 if value > 1 else value


def inches() -> bool:
	"""True when the configured rain unit is inches."""
	try:
		return any(str(wu.config.localUnits[k]).startswith('in') for k in ('precipitation', 'precipitationRate') if k in wu.config.localUnits)
	except Exception:  # noqa: BLE001 - no [Units] section
		return False


class Samples:
	"""A series converted once, with lookup between samples. Holes longer than the sampling rate stay holes."""

	def __init__(self, series: Series, convert=shown, onTheHour: bool = False):
		pairs = []
		for i, when in enumerate(series.times):
			try:
				value = convert(series, i)
			except (TypeError, ValueError):
				continue
			if value == value:
				pairs.append((when, value))
		pairs.sort(key=lambda p: p[0])
		if onTheHour:  # rain: see `phrases.hourly`
			pairs = hourly(pairs)
		pairs = [(when.timestamp(), value, when) for when, value in pairs]
		self.stamps = [p[0] for p in pairs]
		self.values = [p[1] for p in pairs]
		self.times: list[datetime] = [p[2] for p in pairs]
		steps = sorted(b - a for a, b in zip(self.stamps, self.stamps[1:]) if b > a)
		#: seconds: the longest step between samples that still counts as continuous
		self.gap = max(steps[len(steps) // 2] * 1.75, 900) if steps else 3600 * 1.75

	def __len__(self):
		return len(self.values)

	def pairs(self) -> list[tuple[datetime, float]]:
		return list(zip(self.times, self.values))

	def at(self, stamp: float) -> Optional[float]:
		"""Straight between neighbours; None outside the data or inside a hole."""
		i = bisect_right(self.stamps, stamp)
		if i == 0:
			return None
		a = i - 1
		if self.stamps[a] == stamp:
			return self.values[a]
		if i == len(self.stamps) or self.stamps[i] - self.stamps[a] > self.gap:
			return None
		t = (stamp - self.stamps[a]) / (self.stamps[i] - self.stamps[a])
		return self.values[a] * (1 - t) + self.values[i] * t

	def hour(self, stamp: float) -> Optional[float]:
		"""The sample that covers `stamp`: the last one at or before it, within an hour."""
		i = bisect_right(self.stamps, stamp)
		return self.values[i - 1] if i and stamp - self.stamps[i - 1] < 3600 else None

	def between(self, start: float, end: float) -> list[tuple[float, float]]:
		a, b = bisect_left(self.stamps, start), bisect_left(self.stamps, end)
		return list(zip(self.stamps[a:b], self.values[a:b]))

	def runs(self) -> list[tuple[float, float]]:
		"""The (first, last) stamp of each unbroken stretch."""
		if not self.stamps:
			return []
		spans, start = [], self.stamps[0]
		for a, b in zip(self.stamps, self.stamps[1:]):
			if b - a > self.gap:
				spans.append((start, a))
				start = b
		return spans + [(start, self.stamps[-1])]


def heat(f: float) -> QColor:
	"""The theme's `temperature` scale at `f` degrees Fahrenheit."""
	name = theme.active().name
	stops = _stops.get(name)
	if stops is None:
		gradient = Gradient._decode('$temperature').resolve(wu.temperature.Fahrenheit)
		stops = _stops[name] = sorted((float(s.value), QColor(s.color.QColor)) for s in gradient.values())
	if f <= stops[0][0]:
		return QColor(stops[0][1])
	for (a, ca), (b, cb) in zip(stops, stops[1:]):
		if f <= b:
			return mix(ca, cb, (f - a) / (b - a) if b > a else 1.0)
	return QColor(stops[-1][1])


_stops: dict = {}


def tint(f: float, day: bool) -> QColor:
	"""The line and bar colour: near white (dark glass) or slate (pale glass), only leaning toward warm or cool."""
	# the literals are the reference's: a base a little off the ink, and day heat pushed toward a burnt orange
	if day:
		return mix(QColor('#59686b'), mix(heat(f), QColor('#c46a2c'), .22), .88)
	return mix(QColor('#eef4f2'), heat(f), .50)
