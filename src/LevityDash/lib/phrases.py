"""One line of weather words made from hourly data. No Qt here.

```python
forecast = Forecast(now, rain=[(when, mm_per_hour)], cover=[(when, 0..1)], temperature=[(when, celsius)])
headline(forecast)  # 'Rain by 11 tonight'
detail(forecast)    # 'Heaviest around 3 am'
```

Times are aware datetimes, one sample covering the hour it starts in. An hour with no sample is unknown, not dry.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional, Sequence

__all__ = ['Forecast', 'hourly', 'headline', 'detail', 'gusts', 'sky', 'clockWords', 'TRACE']

#: mm/h under which a reading is not called rain.
TRACE = 0.05
#: Celsius at or under which what falls is called snow.
SNOW_AT = 1.5
HOUR = timedelta(hours=1)
#: Dry hours that may sit inside one spell of rain when looking for its heaviest hour.
SPELL_GAP = 3
#: Cloud cover from which a rainless day is called dry rather than clear.
OVERCAST = 0.65

DIRECTIONS = ('north', 'northeast', 'east', 'southeast', 'south', 'southwest', 'west', 'northwest')

Samples = Sequence[tuple[datetime, float]]


def hourly(pairs: Samples) -> list[tuple[datetime, float]]:
	"""One sample an hour from hourly data: a source may add a reading for this very moment, made by interpolating
	between two hours, and that must not count as rain before it starts. Finer data is returned whole."""
	pairs = sorted(((t, v) for t, v in pairs if v is not None and v == v), key=lambda p: p[0])
	steps = sorted((b[0] - a[0]).total_seconds() for a, b in zip(pairs, pairs[1:]) if b[0] > a[0])
	if not steps or steps[len(steps) // 2] < 2700:
		return pairs
	first: dict = {}
	for when, value in pairs:
		first.setdefault(when.replace(minute=0, second=0, microsecond=0), (when, value))
	return list(first.values())


@dataclass
class Forecast:
	now: datetime
	rain: Samples = ()
	cover: Samples = ()
	temperature: Samples = ()
	hours: dict = field(init=False)

	def __post_init__(self):
		self.hours = {}
		for when, value in hourly(self.rain):
			hour = self._hour(when)
			self.hours[hour] = max(self.hours.get(hour, 0.0), float(value))

	def _hour(self, when: datetime) -> datetime:
		if when.tzinfo is not None and self.now.tzinfo is not None:
			when = when.astimezone(self.now.tzinfo)
		return when.replace(minute=0, second=0, microsecond=0)

	@property
	def thisHour(self) -> datetime:
		return self._hour(self.now)

	def wet(self, hour: datetime) -> bool:
		return self.hours.get(hour, 0.0) >= TRACE

	@property
	def last(self) -> Optional[datetime]:
		return max(self.hours) if self.hours else None

	@property
	def raining(self) -> bool:
		return self.wet(self.thisHour)

	def nextRain(self) -> Optional[datetime]:
		return min((h for h in self.hours if h > self.thisHour and self.wet(h)), default=None)

	def kind(self, hour: datetime) -> str:
		"""'Snow' or 'Rain', from the temperature nearest `hour` (within three hours)."""
		near = [(abs((self._hour(t) - hour).total_seconds()), v) for t, v in self.temperature if v is not None]
		if near:
			gap, value = min(near, key=lambda p: p[0])
			if gap <= 3 * 3600 and value <= SNOW_AT:
				return 'Snow'
		return 'Rain'

	def window(self) -> tuple[datetime, str]:
		"""How far 'Clear ...' speaks for, and the words for it."""
		today = self.thisHour.replace(hour=0)
		if self.now.hour < 5:
			return today.replace(hour=6), 'tonight'
		if self.now.hour >= 16:
			return (today + timedelta(days=1)).replace(hour=6), 'tonight'
		return today + timedelta(days=1), 'all day'

	def covered(self, end: datetime) -> Optional[datetime]:
		"""The first unknown hour from now to before `end`, or None when every one is known."""
		hour = self.thisHour
		while hour < end:
			if hour not in self.hours:
				return hour
			hour += HOUR
		return None

	def stops(self) -> Optional[datetime]:
		"""While raining: the first of two dry hours, or None when the data stops or breaks first."""
		hour = self.thisHour + HOUR
		while hour in self.hours:
			after = hour + HOUR
			if not self.wet(hour) and (after not in self.hours or not self.wet(after)):
				return hour
			hour = after
		return None

	def meanCover(self, end: datetime) -> Optional[float]:
		values = [v for t, v in self.cover if v is not None and self.thisHour <= self._hour(t) < end]
		return sum(values) / len(values) if values else None


def clockWords(hour: int) -> str:
	if hour % 24 == 0:
		return 'midnight'
	if hour % 24 == 12:
		return 'noon'
	return f'{hour % 12} {"am" if hour % 24 < 12 else "pm"}'


def _byWords(now: datetime, start: datetime) -> str:
	"""'11 tonight', '2 this afternoon', '3 am', 'noon'."""
	h = start.hour
	if start.date() != now.date() or h in (0, 12):
		return clockWords(h)
	part = 'this morning' if h < 12 else 'this afternoon' if h < 17 else 'this evening' if h < 20 else 'tonight'
	return f'{h % 12} {part}'


def _soon(f: Forecast) -> Optional[datetime]:
	"""The start of rain close enough for the headline to carry it."""
	start = f.nextRain()
	end, _ = f.window()
	return start if start is not None and start < end else None


def headline(f: Forecast) -> str:
	now = f.thisHour
	if not any(h >= now for h in f.hours):
		return 'No forecast'
	if f.raining:
		kind, end = f.kind(now), f.stops()
		if end is None:
			last = f.last
			if last - now > timedelta(hours=24) and f.covered(last) is None:
				return f'{kind} through {last:%A}'
			return f'{"Snowing" if kind == "Snow" else "Raining"} now'
		if end - now > timedelta(hours=24):
			return f'{kind} through {(end - HOUR):%A}'
		tomorrow = ' tomorrow' if end.date() != now.date() and end.hour >= 6 else ''
		return f'{kind} until {clockWords(end.hour)}{tomorrow}'
	if (start := _soon(f)) is not None:
		return f'{f.kind(start)} by {_byWords(f.now, start)}'
	end, words = f.window()
	if f.covered(end) is not None:
		return 'Dry for now'
	cover = f.meanCover(end)
	return f'{"Dry" if cover is not None and cover >= OVERCAST else "Clear"} {words}'


def _peak(f: Forecast, first: datetime) -> datetime:
	peak, hour, dry = first, first, 0
	while hour < first + timedelta(hours=24) and dry <= SPELL_GAP:
		if f.wet(hour):
			dry = 0
			if f.hours[hour] > f.hours.get(peak, 0.0):
				peak = hour
		else:
			dry += 1
		hour += HOUR
	return peak


def _arrival(f: Forecast, start: datetime) -> str:
	today = f.thisHour.date()
	# midnight reads as the end of the evening before it
	day = (start - HOUR).date() if start.hour == 0 else start.date()
	ahead = (day - today).days
	if ahead <= 0:
		when = 'tonight' if start.hour == 0 or start.hour >= 20 else 'today'
	elif ahead == 1:
		when = 'tomorrow'
	elif ahead < 7:
		when = f'{day:%A}'
	else:
		when = f'{day:%B} {day.day}'
	return f'{f.kind(start)} arrives {when} at {clockWords(start.hour)}'


def detail(f: Forecast) -> str:
	now = f.thisHour
	if not any(h >= now for h in f.hours):
		return ''
	first = now if f.raining else _soon(f)
	if first is not None:
		peak = _peak(f, first)
		if peak == now:
			return 'Heaviest right now'
		tomorrow = ' tomorrow' if peak.date() != now.date() and peak.hour >= 12 else ''
		return f'Heaviest around {clockWords(peak.hour)}{tomorrow}'
	if (start := f.nextRain()) is not None:
		return _arrival(f, start)
	last = f.last
	end, _ = f.window()
	if (hole := f.covered(last + HOUR)) is not None:
		return 'Forecast has a gap' if hole <= last else ''
	if last < end - HOUR:
		return f'Forecast ends at {clockWords((last + HOUR).hour)}'
	ahead = (last.date() - now.date()).days
	if ahead <= 0:
		return 'No rain through tonight'
	if ahead >= 7:
		return 'No rain in the next 7 days'
	return f'No rain through {last:%A}'


def gusts(speed: Optional[float], bearing: Optional[float] = None) -> str:
	if speed is None or speed != speed:
		return ''
	words = f'Gusts {speed:.0f}'
	if bearing is not None and bearing == bearing:
		words += f', {DIRECTIONS[int((bearing % 360) / 45 + 0.5) % 8]}'
	return words


def sky(cover: Optional[float]) -> str:
	if cover is None or cover != cover:
		return ''
	return 'Clear' if cover < 0.25 else 'Partly cloudy' if cover < OVERCAST else 'Cloudy'
