"""Numbers out of an instrument's feeds, in the unit the config prefers.

```yaml
# used by the instruments, not an item of its own
```
"""
from __future__ import annotations

from bisect import bisect_left
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

import unitcorn as wu
from unitcorn.temperature import Temperature

from LevityDash.lib.plugins.utils import localizeValue
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import number
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.forecastdata import remember

__all__ = ['Readings', 'readings', 'valueAt', 'isCelsius', 'unitName']


class Readings(NamedTuple):
	times: list
	values: list
	#: The current value, or None
	now: Optional[float]
	#: A localized sample, to ask which unit the numbers are in; None for bare numbers
	sample: object


def _local(value):
	if isinstance(value, wu.Measurement):
		try:
			return remember('local', value, localizeValue)
		except Exception:  # noqa: BLE001 - a unit the config cannot name keeps its own
			return value
	return value


def _number(value) -> Optional[float]:
	"""The number as it is read out. unitcorn holds a percentage as a fraction (45 % is 0.45)."""
	if (out := number(value)) is None or out != out:
		return None
	if any(c.__name__ == 'Percentage' for c in type(value).__mro__):
		return out * 100
	return out


def valueAt(times: list, values: list, when: datetime, slack: timedelta = timedelta(minutes=90)) -> Optional[float]:
	"""The series at `when`, straight between samples; None further than `slack` outside what it holds."""
	if not times:
		return None
	i = bisect_left(times, when)
	if i == 0:
		return values[0] if times[0] - when <= slack else None
	if i == len(times):
		return values[-1] if when - times[-1] <= slack else None
	a, b = times[i - 1], times[i]
	t = (when - a) / (b - a) if b > a else 1.0
	return values[i - 1] + (values[i] - values[i - 1]) * t


def readings(instrument, series: str = 'value', current: Optional[str] = 'now') -> Readings:
	"""The series followed as `series`, with the current value from `followNow(current)`, else the series'."""
	data = instrument.series(series)
	raw = data.raw if data.raw is not None else data.values
	pairs, sample = [], None
	for when, item in sorted(zip(data.times, raw), key=lambda p: p[0]):
		item = _local(item)
		if (value := _number(item)) is None:
			continue
		if sample is None and isinstance(item, wu.Measurement):
			sample = item
		pairs.append((when, value))
	times, values = [p[0] for p in pairs], [p[1] for p in pairs]

	held = instrument.current(current) if current else None
	if number(held) is None and data.now is not None:
		held = data.now
		if data.cls is not None and issubclass(data.cls, wu.Measurement):
			try:
				held = data.cls(data.now)
			except Exception:  # noqa: BLE001 - some units cannot be made from a bare number
				held = None
	held = _local(held)
	now = _number(held)
	if now is None:
		now = valueAt(times, values, instrument.now())
	elif sample is None and isinstance(held, wu.Measurement):
		sample = held
	return Readings(times, values, now, sample)


def isCelsius(sample) -> bool:
	return isinstance(sample, Temperature.Celsius)


def unitName(sample) -> str:
	return type(sample).__name__ if sample is not None else ''
