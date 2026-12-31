"""The maths behind `type: timeline`: slots to events, ranges, lanes, ticks and words.

Qt-free, so the item and the tests share it. Times are epoch seconds inside this module; the
caller passes datetimes or numbers and gets plain floats back. Numbered slots are spelled through
`lib/feed.py` (`slot`, `count`), the one reader every numbered-slot item uses.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable, Optional, Sequence

from LevityDash.lib.feed import slot, count as countKey
from LevityDash.lib.plugins.expressions import Expression, ExpressionError

__all__ = [
	'TimelineError', 'WindowSpec', 'NowSpec', 'SourceSpec', 'Event', 'Cluster', 'Snapshot',
	'SLOT_FIELDS', 'slot', 'countKey', 'parseWindow', 'parseNow', 'parseSources', 'parseLanes',
	'parseOrientation', 'parseShare', 'parseSlots', 'moment', 'flag', 'asText',
	'slotEvent', 'allDaySpan', 'clipTimed', 'clipAllDay', 'pack', 'collapse', 'runsFromFlags',
	'daylightRanges', 'nextEvent', 'hourTicks', 'tickLabel', 'formatAge', 'formatIn',
]


class TimelineError(ValueError):
	"""A `timeline` setting or piece of data that cannot be read."""


#: The fields of one numbered event slot, as `<prefix>.N.<field>`.
SLOT_FIELDS = ('start', 'end', 'title', 'kind', 'all_day')

#: The keys `daylight: true` reads.
SUNRISE_KEY = 'environment.light.sunrise'
SUNSET_KEY = 'environment.light.sunset'

_PREFIX = re.compile(r'^[\w-]+(?:\.[\w-]+)*$')
_ORIENTATIONS = ('auto', 'horizontal', 'vertical')
_DURATION = re.compile(r'^\s*([+-]?\d+(?:\.\d+)?)\s*(ms|s|m|h|d)?\s*$')
_SHARE = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(%)?\s*$')


@dataclass(frozen=True)
class WindowSpec:
	"""The time span the strip shows: `hours` long, starting `offset` hours from now."""
	hours: float = 12.0
	offset: float = -1.0


@dataclass(frozen=True)
class NowSpec:
	"""The now line and its word."""
	line: bool = True
	label: bool = False


@dataclass(frozen=True)
class SourceSpec:
	"""One thing the timeline draws: numbered slots, a series condition, or daylight."""
	kind: str  # slots | ranges | daylight
	prefix: str = ''
	ranges: str = ''
	color: str = '$accent'
	title: str = ''

	def toDict(self) -> dict:
		out: dict = {}
		if self.kind == 'slots':
			out['prefix'] = self.prefix
		elif self.kind == 'ranges':
			out['ranges'] = self.ranges
		else:
			out['daylight'] = True
		out['color'] = self.color
		if self.title:
			out['title'] = self.title
		return out


@dataclass
class Event:
	"""One block: a start and an end, a title, a colour and the lane it packed into."""
	start: Optional[float]
	end: Optional[float] = None
	title: str = ''
	kind: str = ''
	color: str = '$accent'
	source: str = ''
	allDay: bool = False
	index: int = 0
	lane: int = 0

	def copy(self, **changes) -> 'Event':
		values = {
			'start': self.start, 'end': self.end, 'title': self.title, 'kind': self.kind,
			'color': self.color, 'source': self.source, 'allDay': self.allDay,
			'index': self.index, 'lane': self.lane,
		}
		values.update(changes)
		return Event(**values)


@dataclass
class Cluster:
	"""Narrow blocks merged into one `+N` badge."""
	start: float
	end: float
	lane: int
	count: int
	title: str
	color: str = '$accent'
	source: str = ''


@dataclass
class Snapshot:
	"""Everything the painter needs, worked out once when the data or a setting changes."""
	now: float = 0.0
	windowStart: float = 0.0
	windowEnd: float = 12.0 * 3600.0
	events: list[Event] = field(default_factory=list)
	allDay: list[Event] = field(default_factory=list)
	daylight: list[tuple[float, float]] = field(default_factory=list)
	lanes: int = 0
	loaded: bool = True
	stale: bool = False
	staleAge: float = 0.0
	nextEvent: Optional[Event] = None
	nextIn: Optional[float] = None
	empty: bool = False


# -- values -----------------------------------------------------------------------------------

def _number(value) -> Optional[float]:
	if value is None or isinstance(value, bool):
		return None
	try:
		result = float(value)
	except (TypeError, ValueError):
		return None
	return None if math.isnan(result) else result


def moment(value) -> Optional[float]:
	"""A moment as epoch seconds: a datetime, an ISO string, or a number already in seconds."""
	if value is None:
		return None
	if hasattr(value, 'timestamp'):
		try:
			return float(value.timestamp())
		except (TypeError, ValueError):
			return None
	inner = getattr(value, 'value', None)
	if inner is not None and inner is not value and hasattr(inner, 'timestamp'):
		try:
			return float(inner.timestamp())
		except (TypeError, ValueError):
			return None
	if isinstance(value, str):
		text = value.strip()
		if not text:
			return None
		try:
			return datetime.fromisoformat(text).timestamp()
		except ValueError:
			return None
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		return float(value)
	return None


def flag(value) -> bool:
	if value is None:
		return False
	if isinstance(value, str):
		return value.strip().lower() in ('1', 'true', 'yes', 'on')
	if isinstance(value, bool):
		return value
	try:
		return bool(float(value))
	except (TypeError, ValueError):
		return bool(value)


def asText(value) -> str:
	if value is None:
		return ''
	if isinstance(value, str):
		return value.strip()
	inner = getattr(value, 'value', None)
	if inner is not None and inner is not value:
		return asText(inner)
	return str(value).strip()


def _count(value) -> Optional[int]:
	number = _number(value)
	if number is None:
		return None
	return max(0, int(number))


# -- settings ---------------------------------------------------------------------------------

def _hours(value, what: str) -> float:
	if isinstance(value, bool) or value is None:
		raise TimelineError(f'{what} must be a number of hours')
	if isinstance(value, (int, float)):
		return float(value)
	if isinstance(value, str) and (match := _DURATION.match(value)):
		amount, unit = float(match.group(1)), match.group(2) or 'h'
		factor = {'ms': 1 / 3600000, 's': 1 / 3600, 'm': 1 / 60, 'h': 1.0, 'd': 24.0}[unit]
		return amount * factor
	raise TimelineError(f'{what} is {value!r}; write a number of hours such as 12 or -1, or a duration such as 12h')


def parseWindow(value) -> WindowSpec:
	if value is None:
		return WindowSpec()
	if isinstance(value, WindowSpec):
		return value
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		hours = _hours(value, 'window')
		if hours <= 0:
			raise TimelineError(f'window is {value!r}; it must be more than zero hours')
		return WindowSpec(hours, -1.0)
	if not isinstance(value, dict):
		raise TimelineError(f'window is {value!r}; write {{hours: 12, offset: -1}}')
	unknown = set(value) - {'hours', 'offset'}
	if unknown:
		raise TimelineError(f'window has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(unknown))}; it takes hours and offset')
	hours = _hours(value.get('hours', 12), 'window.hours')
	offset = _hours(value.get('offset', -1), 'window.offset')
	if not hours > 0:
		raise TimelineError(f'window.hours is {value.get("hours")!r}; it must be more than zero')
	if hours > 24 * 31:
		raise TimelineError('window.hours must be at most 744 (31 days)')
	if not math.isfinite(offset):
		raise TimelineError('window.offset must be a finite number of hours')
	return WindowSpec(hours, offset)


def parseNow(value) -> NowSpec:
	if value is None:
		return NowSpec()
	if isinstance(value, NowSpec):
		return value
	if isinstance(value, bool):
		return NowSpec(line=value, label=False)
	if not isinstance(value, dict):
		raise TimelineError(f'now is {value!r}; write {{line: true, label: false}} or true/false')
	unknown = set(value) - {'line', 'label'}
	if unknown:
		raise TimelineError(f'now has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(unknown))}; it takes line and label')
	return NowSpec(line=flag(value.get('line', True)), label=flag(value.get('label', False)))


def parseSources(value) -> list[SourceSpec]:
	if value is None:
		return []
	if not isinstance(value, (list, tuple)):
		raise TimelineError(f'sources is {value!r}; it is a list of {{prefix}}, {{ranges}} or {{daylight}} sources')
	out: list[SourceSpec] = []
	for n, item in enumerate(value, start=1):
		if isinstance(item, SourceSpec):
			out.append(item)
			continue
		if not isinstance(item, dict):
			raise TimelineError(f'source {n} is {item!r}; it is a mapping')
		unknown = set(item) - {'prefix', 'ranges', 'daylight', 'color', 'title'}
		if unknown:
			raise TimelineError(f'source {n} has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(unknown))}; it takes prefix, ranges, daylight, color and title')
		chosen = []
		if item.get('prefix') not in (None, ''):
			chosen.append('prefix')
		if item.get('ranges') not in (None, ''):
			chosen.append('ranges')
		if flag(item.get('daylight')):
			chosen.append('daylight')
		if len(chosen) != 1:
			raise TimelineError(f'source {n} needs one of prefix, ranges or daylight: true, not {chosen or "none"}')
		kind = chosen[0]
		color = str(item.get('color') or '$accent').strip() or '$accent'
		title = str(item.get('title') or '').strip()
		if kind == 'prefix':
			prefix = str(item['prefix']).strip()
			if not _PREFIX.match(prefix):
				raise TimelineError(f'source {n} prefix is {prefix!r}; it is a key prefix such as cal or cal.today')
			out.append(SourceSpec('slots', prefix=prefix, color=color, title=title))
		elif kind == 'ranges':
			text = str(item['ranges']).strip()
			try:
				Expression.parse(text)
			except ExpressionError as error:
				raise TimelineError(f'source {n} ranges: {error}') from None
			out.append(SourceSpec('ranges', ranges=text, color=color, title=title))
		else:
			out.append(SourceSpec('daylight', color=color, title=title))
	return out


def parseLanes(value):
	if value is None or value == 'auto':
		return 'auto'
	if isinstance(value, bool):
		raise TimelineError(f'lanes is {value!r}; write auto or a whole number of lanes')
	if isinstance(value, (int, float)):
		if int(value) != value or value < 1:
			raise TimelineError(f'lanes is {value!r}; it must be auto or a whole number from 1')
		return int(value)
	if isinstance(value, str) and value.strip().lower() == 'auto':
		return 'auto'
	if isinstance(value, str) and value.strip().isdigit() and int(value.strip()) >= 1:
		return int(value.strip())
	raise TimelineError(f'lanes is {value!r}; write auto or a whole number of lanes')


def parseOrientation(value) -> str:
	if value is None:
		return 'auto'
	if not isinstance(value, str) or value.strip().lower() not in _ORIENTATIONS:
		raise TimelineError(f'orientation is {value!r}; it is auto, horizontal or vertical')
	return value.strip().lower()


def parseShare(value, what: str = 'minBlock') -> float:
	"""A width as a share of the strip: `1.5%` or a fraction 0..0.5."""
	if value is None:
		return 0.015
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		share = float(value)
		if 0 <= share <= 0.5:
			return share
		raise TimelineError(f'{what} is {value!r}; write a share such as 1.5%')
	if isinstance(value, str) and (match := _SHARE.match(value)):
		amount = float(match.group(1))
		share = amount / 100 if match.group(2) else amount
		if 0 <= share <= 0.5:
			return share
	raise TimelineError(f'{what} is {value!r}; write a share of the strip such as 1.5%')


def parseSlots(value) -> int:
	if value is None:
		return 24
	if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
		raise TimelineError(f'slots is {value!r}; it must be a whole number')
	if not 1 <= value <= 240:
		raise TimelineError(f'slots is {value:g}; it must be from 1 to 240')
	return int(value)


# -- events -----------------------------------------------------------------------------------

def slotEvent(prefix: str, n: int, values: dict, color: str = '$accent', title: str = '') -> Optional[Event]:
	"""One numbered slot's fields as an Event, or None when it has no start and is not all-day."""
	values = values or {}
	start = moment(values.get('start'))
	end = moment(values.get('end'))
	all_day = flag(values.get('all_day'))
	name = asText(values.get('title')) or title
	kind = asText(values.get('kind'))
	if all_day:
		return Event(start=start, end=end, title=name, kind=kind, color=color, source=prefix, allDay=True, index=n)
	if start is None:
		return None
	if end is None or end < start:
		end = start
	return Event(start=start, end=end, title=name, kind=kind, color=color, source=prefix, allDay=False, index=n)


def allDaySpan(event: Event, now: float) -> tuple[float, float]:
	"""The whole local day an all-day event covers (its own start/end when they are a real span)."""
	if event.start is not None and event.end is not None and event.end > event.start:
		return event.start, event.end
	anchor = event.start if event.start is not None else now
	day = datetime.fromtimestamp(anchor).astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
	return day.timestamp(), (day + timedelta(days=1)).timestamp()


def clipTimed(events: Iterable[Event], start: float, end: float) -> list[Event]:
	"""Timed events clipped to the window; an event across an edge keeps the part inside it."""
	out: list[Event] = []
	for event in events:
		if event.allDay or event.start is None:
			continue
		s = float(event.start)
		e = float(event.end) if event.end is not None else s
		if e < s:
			e = s
		if e <= start and s < start:
			continue
		if s >= end:
			continue
		cs = max(s, start)
		ce = min(e, end)
		if ce < cs:
			ce = cs
		out.append(event.copy(start=cs, end=ce))
	return out


def clipAllDay(events: Iterable[Event], start: float, end: float, now: float) -> list[Event]:
	"""All-day events whose day touches the window, with their span clipped to it."""
	out: list[Event] = []
	for event in events:
		if not event.allDay:
			continue
		s, e = allDaySpan(event, now)
		if e <= start or s >= end:
			continue
		out.append(event.copy(start=max(s, start), end=min(e, end)))
	return out


def pack(events: Sequence[Event], lanes='auto') -> list[list[Event]]:
	"""Put clipped events into lanes: greedy by start, back-to-back sharing one lane.

	`lanes: auto` adds a lane whenever none is free; a whole number caps the lanes, putting an
	overlapping event on the lane that finishes first. Returns the lanes, each in start order.
	"""
	if not events:
		return []
	order = sorted(events, key=lambda e: (e.start if e.start is not None else 0.0, e.end if e.end is not None else 0.0, e.index, e.title))
	if lanes == 'auto' or lanes is None:
		ends: list[float] = []
		for event in order:
			s = event.start or 0.0
			e = event.end if event.end is not None else s
			assigned = False
			for i, last in enumerate(ends):
				if last <= s + 1e-9:
					event.lane = i
					ends[i] = e
					assigned = True
					break
			if not assigned:
				event.lane = len(ends)
				ends.append(e)
		count = len(ends)
	else:
		count = int(lanes)
		lanes_end: list[Optional[float]] = [None] * count
		for event in order:
			s = event.start or 0.0
			e = event.end if event.end is not None else s
			free = [i for i, last in enumerate(lanes_end) if last is None or last <= s + 1e-9]
			if free:
				i = free[0]
			else:
				i = min(range(count), key=lambda k: lanes_end[k] if lanes_end[k] is not None else -float('inf'))
			event.lane = i
			lanes_end[i] = e
	out: list[list[Event]] = [[] for _ in range(count)]
	for event in order:
		out[event.lane].append(event)
	return out


def collapse(events: Sequence[Event], span: float, min_fraction: float = 0.015) -> list:
	"""Blocks narrower than `min_fraction` of the strip merge into a `+N` cluster when close together.

	A lone narrow block stays as an Event (the painter draws it at the minimum width), never a `+1`.
	"""
	if not events:
		return []
	span = max(1e-9, float(span))
	minimum = max(0.0, float(min_fraction)) * span
	out: list = []
	group: list[Event] = []
	group_end = 0.0

	def flush():
		nonlocal group
		if not group:
			return
		if len(group) == 1:
			out.append(group[0])
		else:
			out.append(Cluster(
				start=group[0].start or 0.0, end=group[-1].end if group[-1].end is not None else group[-1].start or 0.0,
				lane=group[0].lane, count=len(group), title=f'+{len(group)}', color=group[0].color, source=group[0].source,
			))
		group = []

	for event in sorted(events, key=lambda e: (e.start or 0.0, e.end if e.end is not None else 0.0, e.index, e.title)):
		s = event.start or 0.0
		e = event.end if event.end is not None else s
		narrow = (e - s) < minimum
		if narrow:
			if group and s - group_end > minimum:
				flush()
			group.append(event)
			group_end = max(group_end if len(group) > 1 else s, e)
		else:
			flush()
			out.append(event)
	flush()
	return out


def runsFromFlags(times: Sequence, flags: Sequence) -> list[tuple[float, float]]:
	"""The intervals where a series condition holds. Each sample covers one sample step forward."""
	pairs: list[tuple[float, bool]] = []
	for when, value in zip(times, flags):
		stamp = moment(when)
		if stamp is None:
			continue
		pairs.append((stamp, flag(value)))
	if not pairs:
		return []
	pairs.sort(key=lambda pair: pair[0])
	steps = sorted(b - a for (a, _), (b, _) in zip(pairs, pairs[1:]) if b > a)
	step = steps[len(steps) // 2] if steps else 3600.0
	if step <= 0:
		step = 3600.0
	out: list[tuple[float, float]] = []
	cur_start = None
	cur_end = None
	for stamp, on in pairs:
		if on:
			if cur_start is None:
				cur_start, cur_end = stamp, stamp + step
			elif stamp - cur_end <= step * 1.25:
				cur_end = max(cur_end, stamp + step)
			else:
				out.append((cur_start, cur_end))
				cur_start, cur_end = stamp, stamp + step
		else:
			if cur_start is not None:
				out.append((cur_start, cur_end))
				cur_start = cur_end = None
	if cur_start is not None and cur_end is not None:
		out.append((cur_start, cur_end))
	return out


def daylightRanges(sunrise: Optional[float], sunset: Optional[float], start: float, end: float) -> list[tuple[float, float]]:
	"""Sunrise-to-sunset spans for every day that touches the window, shifted by whole days."""
	if sunrise is None or sunset is None or sunset <= sunrise or end <= start:
		return []
	sr, ss = float(sunrise), float(sunset)
	span = ss - sr
	anchor = datetime.fromtimestamp(sr).astimezone()
	day0 = anchor.replace(hour=0, minute=0, second=0, microsecond=0)
	base0 = day0.timestamp()
	offset = sr - base0
	first = math.floor((start - base0) / 86400) - 1
	last = math.ceil((end - base0) / 86400) + 1
	out: list[tuple[float, float]] = []
	for d in range(first, last + 1):
		base = (day0 + timedelta(days=d)).timestamp()
		s = base + offset
		e = s + span
		if e <= start or s >= end:
			continue
		out.append((max(s, start), min(e, end)))
	return out


def nextEvent(events: Sequence[Event], now: float) -> Optional[Event]:
	"""The event starting next; an event already under way only when nothing is ahead."""
	timed = [event for event in events if not event.allDay and event.start is not None]
	timed.sort(key=lambda e: (e.start, e.end if e.end is not None else e.start, e.index, e.title))
	ongoing = None
	for event in timed:
		if event.start > now:
			return event
		end = event.end if event.end is not None else event.start
		if end > now and ongoing is None:
			ongoing = event
	return ongoing


# -- ticks and words --------------------------------------------------------------------------

def hourTicks(start: float, end: float, max_ticks: int = 8, tz=None) -> list[datetime]:
	"""Local clock ticks across the window, thinned to at most `max_ticks`; aligned on midnight."""
	if end <= start or max_ticks < 1:
		return []
	local = datetime.fromtimestamp(start, tz=tz) if tz is not None else datetime.fromtimestamp(start).astimezone()
	midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
	base = midnight.timestamp()
	for hours in (1, 2, 3, 6, 12, 24, 48, 96, 168):
		step = hours * 3600.0
		index = math.ceil((start - base) / step - 1e-9)
		if index < 0:
			index = 0
		count = int(math.floor((end - base) / step + 1e-9)) - index + 1
		if count < 1:
			continue
		if count > max_ticks:
			continue
		ticks = []
		for i in range(count):
			tick = midnight + timedelta(seconds=(index + i) * step)
			if start - 1e-6 <= tick.timestamp() <= end + 1e-6:
				ticks.append(tick)
		return ticks
	return []


def tickLabel(when: datetime) -> str:
	"""An hour tick, written like the graph's: `2p`, `12a`; the day's short name at midnight."""
	if when.hour == 0 and when.minute == 0:
		return when.strftime('%a')
	hour = when.hour % 12 or 12
	return f'{hour}{"a" if when.hour < 12 else "p"}'


def formatAge(seconds: float) -> str:
	"""`just now`, `25 min ago`, `2 h ago` — the words after `synced`."""
	seconds = max(0.0, float(seconds))
	if seconds < 45:
		return 'just now'
	if seconds < 3600:
		minutes = max(1, int(round(seconds / 60)))
		return f'{minutes} min ago'
	if seconds < 48 * 3600:
		hours = int(round(seconds / 3600))
		return f'{hours} h ago'
	return f'{int(seconds / 86400)} d ago'


def formatIn(seconds: Optional[float]) -> str:
	"""`now`, `in 40 min`, `in 2 h 15 min`, `in 1 d 3 h`."""
	if seconds is None:
		return ''
	if seconds <= 0:
		return 'now'
	if seconds < 60:
		return 'in <1 min'
	minutes = int(round(seconds / 60))
	if minutes < 60:
		return f'in {max(1, minutes)} min'
	hours, rem = divmod(minutes, 60)
	if hours < 24:
		return f'in {hours} h' + (f' {rem} min' if rem else '')
	days, rem = divmod(hours, 24)
	return f'in {days} d' + (f' {rem} h' if rem else '')
