"""The maths behind `type: heatmap`: day grids, daily/hourly buckets, streaks and labels.

Qt-free, so the item and the tests share it. Times are epoch seconds inside the bucket helpers; the
caller passes the history rows and gets plain `date`s and floats back.
"""
from __future__ import annotations

import math
from calendar import month_abbr
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

__all__ = [
	'HeatmapError', 'LAYOUTS', 'FUNCTIONS', 'DETAILS', 'EMPTIES', 'DEFAULT_DAYS', 'DEFAULT_FN',
	'DEFAULT_LAYOUT', 'DEFAULT_SCALE', 'WEEK_STARTS', 'Cell', 'CalendarGrid', 'HourGrid',
	'parseDays', 'parseValue', 'parseLayout', 'parseWeekStart', 'parseDetail', 'parseToday',
	'parseEmpty', 'parseScale', 'numberOf', 'zoneOf', 'localDate', 'weekdayIndex', 'weekdayOrder',
	'weekdayLetters', 'windowStart', 'aggregateByDay', 'calendarGrid', 'hourGrid', 'streaks',
	'streaksFromDates', 'monthLabels', 'formatNumber', 'formatValue', 'formatDays',
]

class HeatmapError(ValueError):
	"""A `heatmap` setting that cannot be read."""


LAYOUTS = ('calendar', 'hour-by-day')
FUNCTIONS = ('sum', 'avg', 'min', 'max', 'count', 'last')
DETAILS = ('auto', 'room', 'close')
EMPTIES = ('hollow', 'blank')
DEFAULT_DAYS = 180
DEFAULT_FN = 'max'
DEFAULT_LAYOUT = 'calendar'
DEFAULT_SCALE = '$series-1'
#: `week-start` names and the `date.weekday()` they put in the first row.
WEEK_STARTS = {'monday': 0, 'mon': 0, 'sunday': 6, 'sun': 6}


@dataclass
class Cell:
	"""One day's aggregate: missing (`value is None`) is not zero."""
	day: date
	value: Optional[float] = None
	raw: Any = None

	@property
	def present(self) -> bool:
		return self.value is not None


@dataclass
class CalendarGrid:
	"""A calendar grid: weeks across, weekdays down, one cell per day in `start..end`."""
	start: date
	end: date
	weeks: int
	weekStart: int
	cells: list[Cell] = field(default_factory=list)
	buckets: dict[date, tuple[Any, float]] = field(default_factory=dict)

	@property
	def rows(self) -> int:
		return 7

	@property
	def columns(self) -> int:
		return self.weeks

	@property
	def firstColumnOffset(self) -> int:
		return weekdayIndex(self.start, self.weekStart)

	@property
	def hasData(self) -> bool:
		return any(cell.present for cell in self.cells)

	def cellAt(self, day: date) -> Optional[Cell]:
		for cell in self.cells:
			if cell.day == day:
				return cell
		return None

	def position(self, day: date) -> Optional[tuple[int, int]]:
		"""`(column, row)` of a day in the grid, or None when it is outside the range."""
		offset = (day - self.start).days
		if offset < 0 or day > self.end:
			return None
		index = self.firstColumnOffset + offset
		return index // 7, index % 7

	@property
	def presentDays(self) -> set[date]:
		return {cell.day for cell in self.cells if cell.present}


@dataclass
class HourGrid:
	"""A weekday-by-hour grid: seven rows (in week-start order), 24 hour columns."""
	weekStart: int
	values: list[list[Optional[float]]] = field(default_factory=lambda: [[None] * 24 for _ in range(7)])
	raws: list[list[Any]] = field(default_factory=lambda: [[None] * 24 for _ in range(7)])
	presentDays: set[date] = field(default_factory=set)

	@property
	def rows(self) -> int:
		return 7

	@property
	def columns(self) -> int:
		return 24

	@property
	def hasData(self) -> bool:
		return any(value is not None for row in self.values for value in row)

	@property
	def numbers(self) -> list[float]:
		return [value for row in self.values for value in row if value is not None]

	def rowFor(self, day: date) -> int:
		return weekdayIndex(day, self.weekStart)


# -- settings ---------------------------------------------------------------------------------

def _int(value, name: str) -> int:
	if isinstance(value, bool) or value is None:
		raise HeatmapError(f'{name} must be a whole number, not {value!r}')
	try:
		number = float(value)
	except (TypeError, ValueError):
		raise HeatmapError(f'{name} must be a whole number, not {value!r}') from None
	if number != int(number):
		raise HeatmapError(f'{name} must be a whole number, not {value!r}')
	return int(number)


def parseDays(value) -> int:
	"""`days` is how many days back the grid draws, ending today (1 to 1000)."""
	days = _int(value, 'days')
	if not 1 <= days <= 1000:
		raise HeatmapError(f'days must be 1 to 1000, not {value!r}')
	return days


def parseValue(value) -> str:
	"""The aggregate a cell is: `sum`, `avg`, `min`, `max`, `count` or `last`."""
	if value is None:
		return DEFAULT_FN
	name = str(value).strip().lower()
	if name in ('average', 'mean'):
		name = 'avg'
	if name not in FUNCTIONS:
		raise HeatmapError(f'value must be one of {", ".join(FUNCTIONS)}, not {value!r}')
	return name


def parseLayout(value) -> str:
	"""`calendar` (weeks across, weekdays down) or `hour-by-day` (weekdays down, hours across)."""
	if value is None:
		return DEFAULT_LAYOUT
	name = str(value).strip().lower().replace('_', '-').replace(' ', '-')
	if name in ('hourbyday', 'hour-day', 'hours-by-day'):
		name = 'hour-by-day'
	if name not in LAYOUTS:
		raise HeatmapError(f'layout must be one of {", ".join(LAYOUTS)}, not {value!r}')
	return name


def parseWeekStart(value) -> int:
	"""The first weekday row: `monday` (default) or `sunday`; returns a `date.weekday()` value."""
	if value is None:
		return WEEK_STARTS['monday']
	name = str(value).strip().lower()
	if name not in WEEK_STARTS:
		raise HeatmapError(f'week-start must be monday or sunday, not {value!r}')
	return WEEK_STARTS[name]


def parseDetail(value) -> str:
	if value is None:
		return 'auto'
	name = str(value).strip().lower()
	if name not in DETAILS:
		raise HeatmapError(f'detail must be auto, room or close, not {value!r}')
	return name


def parseToday(value) -> bool:
	"""`today: outline` (default) outlines today's cell; `none` or `false` draws it bare."""
	if value is None:
		return True
	if isinstance(value, bool):
		return value
	text = str(value).strip().lower()
	if text in ('outline', 'ring', 'on', 'true', 'yes', '1'):
		return True
	if text in ('none', 'off', 'false', 'no', '0', ''):
		return False
	raise HeatmapError(f'today must be outline or none, not {value!r}')


def parseEmpty(value) -> str:
	"""How a day with no data is drawn: `hollow` (default) or `blank`."""
	if value is None:
		return 'hollow'
	name = str(value).strip().lower()
	if name not in EMPTIES:
		raise HeatmapError(f'empty must be hollow or blank, not {value!r}')
	return name


def parseScale(value) -> Any:
	"""A colour-token ramp (`$series-1`), a theme scale (`$load`), `comfort`, a gradient or stops."""
	if value is None or value == '':
		return DEFAULT_SCALE
	if isinstance(value, str):
		text = value.strip()
		if not text:
			return DEFAULT_SCALE
		if text.lower() in ('comfort', '$comfort', '[comfort]'):
			return 'comfort'
		return text
	if isinstance(value, (dict, list, tuple)):
		return value
	raise HeatmapError(f'scale must be a theme colour/scale, `comfort`, or a gradient, not {value!r}')


# -- dates and numbers ------------------------------------------------------------------------

def zoneOf(zone) -> Any:
	"""A `tzinfo` from a name or an already-tz-aware object (UTC when nothing is given)."""
	if zone is None:
		return timezone.utc
	if isinstance(zone, str):
		return ZoneInfo(zone)
	return zone


def numberOf(raw) -> Optional[float]:
	"""The number inside a bucket value (a measurement or a plain number), or None."""
	if raw is None or isinstance(raw, bool):
		return None
	try:
		number = float(raw)
	except (TypeError, ValueError):
		return None
	if math.isnan(number) or math.isinf(number):
		return None
	return number


def localDate(timestamp, zone) -> date:
	"""The local calendar day a bucket-start timestamp falls on."""
	return datetime.fromtimestamp(float(timestamp), tz=zoneOf(zone)).date()


def weekdayIndex(day: date, weekStart: int = 0) -> int:
	"""Row index of `day`: 0 for `weekStart`, up to 6 the day before it."""
	return (day.weekday() - weekStart) % 7


def weekdayOrder(weekStart: int = 0) -> list[int]:
	"""`date.weekday()` values in row order: Monday-first or Sunday-first."""
	return [(weekStart + row) % 7 for row in range(7)]


def weekdayLetters(weekStart: int = 0) -> list[str]:
	"""One letter per row, in week-start order (`M T W T F S S` or `S M T W T F S`)."""
	abbr = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
	return [abbr[day][0] for day in weekdayOrder(weekStart)]


def windowStart(today: date, days: int, zone) -> datetime:
	"""The aware midnight of the first day of a `days`-long window ending on `today`."""
	first = today - timedelta(days=days - 1)
	return datetime.combine(first, time.min, tzinfo=zoneOf(zone))


def aggregateByDay(rows: Iterable[tuple[Any, Any]], zone) -> dict[date, tuple[Any, float]]:
	"""`{local day: (raw value, number)}` from `(bucket start, value)` rows; missing buckets are absent."""
	out: dict[date, tuple[Any, float]] = {}
	zone = zoneOf(zone)
	for timestamp, raw in rows or ():
		number = numberOf(raw)
		if number is None:
			continue
		try:
			ts = timestamp.timestamp() if hasattr(timestamp, 'timestamp') else float(timestamp)
		except (TypeError, ValueError):
			continue
		out[localDate(ts, zone)] = (raw, number)
	return out


# -- grids ------------------------------------------------------------------------------------

def calendarGrid(rows, today: date, days: int, zone, weekStart: int = 0) -> CalendarGrid:
	"""A calendar grid ending on `today`. A key with fewer days than asked draws only its own days."""
	buckets = aggregateByDay(rows, zone)
	first = today - timedelta(days=days - 1)
	if buckets:
		earliest = min(buckets)
		if earliest > first:
			first = earliest
	if first > today:
		first = today
	span = (today - first).days + 1
	cells = []
	for offset in range(span):
		day = first + timedelta(days=offset)
		raw, number = buckets.get(day, (None, None))
		cells.append(Cell(day, number, raw))
	offset = weekdayIndex(first, weekStart)
	weeks = (offset + span - 1) // 7 + 1
	return CalendarGrid(start=first, end=today, weeks=weeks, weekStart=weekStart, cells=cells, buckets=buckets)


def hourGrid(rows, weekStart: int = 0, zone=None) -> HourGrid:
	"""Weekday-by-hour averages of hourly buckets. Each cell is the mean of that weekday-hour's buckets."""
	zone = zoneOf(zone)
	sums = [[0.0] * 24 for _ in range(7)]
	counts = [[0] * 24 for _ in range(7)]
	firstRaw: list[list[Any]] = [[None] * 24 for _ in range(7)]
	present: set[date] = set()
	for timestamp, raw in rows or ():
		number = numberOf(raw)
		if number is None:
			continue
		try:
			ts = timestamp.timestamp() if hasattr(timestamp, 'timestamp') else float(timestamp)
		except (TypeError, ValueError):
			continue
		moment = datetime.fromtimestamp(ts, tz=zone)
		day = moment.date()
		hour = moment.hour
		row = weekdayIndex(day, weekStart)
		sums[row][hour] += number
		counts[row][hour] += 1
		if firstRaw[row][hour] is None:
			firstRaw[row][hour] = raw
		present.add(day)
	values: list[list[Optional[float]]] = [[None] * 24 for _ in range(7)]
	raws: list[list[Any]] = [[None] * 24 for _ in range(7)]
	for row in range(7):
		for hour in range(24):
			count = counts[row][hour]
			if not count:
				continue
			value = sums[row][hour] / count
			values[row][hour] = value
			raw = firstRaw[row][hour]
			if raw is not None and not isinstance(raw, (int, float)):
				try:
					raws[row][hour] = type(raw)(value)
				except Exception:  # noqa: BLE001 - a measurement type that cannot be rebuilt from the mean
					raws[row][hour] = value
			else:
				raws[row][hour] = value
	return HourGrid(weekStart=weekStart, values=values, raws=raws, presentDays=present)


# -- summaries --------------------------------------------------------------------------------

def streaksFromDates(dates: Iterable[date], today: date) -> tuple[int, int]:
	"""`(current, longest)` runs of consecutive days that have data. A missing day breaks a run."""
	present = {day for day in dates if day <= today}
	current = 0
	day = today
	while day in present:
		current += 1
		day -= timedelta(days=1)
	longest = run = 0
	previous: Optional[date] = None
	for day in sorted(present):
		if previous is not None and day == previous + timedelta(days=1):
			run += 1
		else:
			run = 1
		longest = max(longest, run)
		previous = day
	return current, longest


def streaks(grid: CalendarGrid) -> tuple[int, int]:
	return streaksFromDates(grid.presentDays, grid.end)


def monthLabels(grid: CalendarGrid, minGap: int = 3) -> list[tuple[int, str]]:
	"""`(column, 'Oct')` labels where the month changes, thinned so labels do not touch."""
	firstWeek = grid.start - timedelta(days=weekdayIndex(grid.start, grid.weekStart))
	out: list[tuple[int, str]] = []
	lastMonth: Optional[int] = None
	lastColumn: Optional[int] = None
	for column in range(grid.weeks):
		found: Optional[date] = None
		for row in range(7):
			day = firstWeek + timedelta(days=column * 7 + row)
			if grid.start <= day <= grid.end:
				found = day
				break
		if found is None:
			continue
		if found.month != lastMonth:
			if lastColumn is None or column - lastColumn >= minGap:
				out.append((column, month_abbr[found.month]))
				lastMonth = found.month
				lastColumn = column
	return out


def formatNumber(value: Optional[float]) -> str:
	if value is None:
		return '—'
	number = float(value)
	if abs(number - round(number)) < 1e-9:
		return str(int(round(number)))
	if abs(number) >= 100:
		return f'{number:.0f}'
	return f'{number:.1f}'.rstrip('0').rstrip('.')


def formatValue(raw, number: Optional[float] = None) -> str:
	"""A value as words: the number and its unit symbol when it has one (`54°`, `12 mm`, `3`)."""
	if number is None:
		number = numberOf(raw)
	text = formatNumber(number)
	symbol = getattr(raw, 'unit_symbol', None) if raw is not None else None
	if not symbol and raw is not None:
		symbol = getattr(raw, 'unit', None)
	if not symbol:
		return text
	if symbol in ('°', '%', '°C', '°F'):
		return f'{text}{symbol}'
	return f'{text} {symbol}'


def formatDays(days: int) -> str:
	return '1 day' if days == 1 else f'{days} days'
