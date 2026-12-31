"""Value-source expressions: the parser and evaluator behind computed keys.

A value source in a ``.levity`` file is a key, a number, or an expression
over keys (see docs/tasks/value-sources.md). This module is the part that
needs neither Qt nor the wire: it parses an expression, says which inputs it
reads, gives it a stable computed key, and evaluates it against whatever
supplies those inputs (a ``Resolver``).

Parsing uses ``ast`` and checks every node against an allowlist. Nothing is
ever passed to ``eval``. Two kinds of token are not valid Python, so a
pre-pass swaps them for placeholder names before ``ast`` sees the text:

- keys, including the ``source:`` and ``#identity`` affixes (``#`` would
  otherwise start a comment)
- durations such as ``24h`` or ``3h``

Rules for missing data: an input with no value yet makes the result
``Missing``, never an exception and never ``0``. A conditional only evaluates
the branch it takes, so the other branch may be missing. Errors in the
expression itself (bad syntax, unknown function) raise ``ExpressionError``
at parse time; errors that depend on the values (a bare number added to a
measurement) raise it at evaluation time.
"""
import ast
import hashlib
import operator
import os
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Mapping, Optional, Protocol, Sequence, Tuple
from zoneinfo import ZoneInfo

import unitcorn as wu
from unitcorn.temperature import summingReadings

from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.plugins.places import normalizePlace
from LevityDash.lib.history.base import SCOPES as _SCOPES
from unitcorn.base import _Algebra
from LevityDash.lib.stopunits import StopUnitError, family, measure, toDataUnit

__all__ = [
	'Expression', 'ExpressionError', 'Missing', 'Window', 'SeriesInput', 'PointInput', 'PlacedKey', 'Resolver',
	'RecurringRule', 'localZone', 'COMPUTED_ROOT', 'DEFAULT_STALE', 'DEFAULT_MIN_SAMPLES', 'usualWords',
]

#: The first atom of every computed key, e.g. ``computed.x3f9a0c21b7de``.
COMPUTED_ROOT = 'computed'

#: A reading older than this is left out of an aggregate over a place. One
#: aggregate can change it with ``stale=``, as in ``avg(a.b@home, stale=2h)``.
DEFAULT_STALE = timedelta(hours=1)

#: How many samples a history scope needs before ``percentile``, ``typical``,
#: ``spread``, ``p10``, ``p90`` and ``anomaly`` give a value. A call can change
#: it with ``min_samples=``; ``basis()`` always reports the count.
DEFAULT_MIN_SAMPLES = 14


class ExpressionError(ValueError):
	"""The expression is malformed, or asks for something not allowed."""


class _MissingType:
	__slots__ = ()
	_instance = None

	def __new__(cls):
		if cls._instance is None:
			cls._instance = super().__new__(cls)
		return cls._instance

	def __repr__(self):
		return 'Missing'

	def __bool__(self):
		return False

	def __reduce__(self):
		return (_MissingType, ())


#: The result of an expression whose inputs are not all present yet.
Missing = _MissingType()


@dataclass(frozen=True)
class Window:
	"""A span of time that a window function reads.

	``span=None`` is a calendar day: ``today`` (``day=0``) is local midnight to
	the next local midnight, so it covers observed and forecast points for the
	day; ``yesterday`` (``day=-1``) is the day before. A duration covers the
	past, ending now: ``24h`` is the last 24 hours. ``sofar`` is ``today`` cut off
	at now: local midnight to this moment, observed points only.
	"""
	span: Optional[timedelta] = None
	day: int = 0
	untilNow: bool = False

	def bounds(self, now: datetime) -> Tuple[datetime, datetime]:
		if self.span is None:
			# Overshoot by a few hours and snap back, so each edge is a calendar
			# midnight rather than exactly 24 hours from the last one.
			midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
			start = (midnight + timedelta(days=self.day, hours=3)).replace(hour=0)
			end = (start + timedelta(days=1, hours=3)).replace(hour=0)
			return (start, min(end, now)) if self.untilNow else (start, end)
		return now - abs(self.span), now

	def __str__(self):
		if self.span is None:
			return _SOFAR if self.untilNow else _DAY_NAMES[self.day]
		return _formatDuration(self.span)


@dataclass(frozen=True)
class SeriesInput:
	"""A key read over a window, for ``min``/``max``/``avg``."""
	key: CategoryItem
	window: Window


@dataclass(frozen=True)
class PlacedKey:
	"""A key at a place: every device under ``place`` that publishes ``key``.

	Written ``key@place``, or ``where=place`` beside the key in ``min``, ``max``,
	``avg`` and ``count``. Which devices those are comes from the plugins that
	know their places (``lib/plugins/places.py``).
	"""
	key: CategoryItem
	place: str

	def __str__(self):
		return f'{self.key}@{self.place}'


@dataclass(frozen=True)
class PointInput:
	"""A key read at one moment relative to now, for ``at``."""
	key: CategoryItem
	offset: timedelta


class Resolver(Protocol):
	"""Supplies an expression's inputs. Every method returns ``None`` when it
	has no value, which the evaluator turns into ``Missing``."""

	def current(self, key: CategoryItem) -> Any:
		...

	def series(self, key: CategoryItem, start: datetime, end: datetime) -> Optional[Sequence[Tuple[datetime, Any]]]:
		...

	def at(self, key: CategoryItem, when: datetime) -> Any:
		...

	def members(self, placed: PlacedKey) -> Optional[Sequence[Tuple[Any, Optional[datetime]]]]:
		"""``(value, time of the reading)`` for each device at the place.
		Needed only by an expression that uses a place."""
		...

	def readingTime(self, key: CategoryItem) -> Optional[datetime]:
		"""When ``key`` was last published, for ``reading_age()``. None when it has no reading."""
		...

	def quantiles(self, key: CategoryItem, scope: str, probs: Sequence[float], when: datetime) -> Optional[Tuple[int, Sequence[Any]]]:
		"""``(count, values)`` of ``key`` at those percentiles in ``scope`` around
		``when``, in the key's unit. None when the value source cannot read history."""
		...

	def rank(self, key: CategoryItem, scope: str, value: Any, when: datetime) -> Optional[Tuple[int, Optional[float]]]:
		"""``(count, percentile)``: where ``value`` (the key's current value) falls
		in ``scope`` around ``when``. None when the value source cannot read history."""
		...


# -- tokens that are not valid Python -----------------------------------------

_KEY_PATTERN = re.compile(
	r'(?<![\w.])'
	r'(?:[A-Za-z][\w-]*:)?'          # source: affix
	r'[A-Za-z_]\w*(?:\.(?:\d\w*(?:-\d\w*)+|\w+))+'  # dotted path, at least two atoms; an atom that
	                                 # starts with a digit may hold a range (`soil.moisture.1-3cm`)
	r'(?:#\w+)?'                     # #identity affix
	r'(?:@\w+(?:\.\w+)*)?'          # @place affix
)
_DURATION_PATTERN = re.compile(r'(?<![\w.])(\d+(?:\.\d+)?)(ms|s|m|h|d|w)\b')
_DURATION_UNITS = {
	'ms': timedelta(milliseconds=1),
	's':  timedelta(seconds=1),
	'm':  timedelta(minutes=1),
	'h':  timedelta(hours=1),
	'd':  timedelta(days=1),
	'w':  timedelta(weeks=1),
}

#: A number with a unit: `90°F`, `30 mph`, `0.1 in/hr`, `55%`, `1013 hPa`, `24 m²`, `600 W/m²`. A unit that is only
#: letters needs two of them (`5 m` is not metres) unless it has a power or a slash, and the duration units are left to durations.
_UNIT_PATTERN = re.compile(
	r'(?<![\w.])(\d+(?:\.\d+)?)\s*'
	r'([°º˚]\s?[A-Za-z]+|%'
	r'|[A-Za-z]{2,}(?:[²³]|\^[23])?(?:\s?/\s?[A-Za-z]+(?:[²³]|\^[23])?)?'
	r'|[A-Za-z](?:[²³]|\^[23])(?:\s?/\s?[A-Za-z]+(?:[²³]|\^[23])?)?'
	r'|[A-Za-z]\s?/\s?[A-Za-z]+(?:[²³]|\^[23])?)(?![\w.])'
)
_NOT_UNITS = frozenset({'ms', 'if', 'else', 'and', 'or', 'not', 'is', 'am', 'pm'})

_KEY_PREFIX = '__key'
_UNIT_PREFIX = '__unit'
_DURATION_PREFIX = '__duration'
#: A scope argument written without quotes: `percentile(a.b, season)` or `typical(a.b, weekday-hour)`.
_SCOPE_ARGUMENT = re.compile(r'(,\s*)(weekday-hour|season|hour)(?=\s*[,)])')

#: Names an expression may use besides keys.
_TODAY = 'today'
_YESTERDAY = 'yesterday'
#: Local midnight to now: `today` without the hours still to come.
_SOFAR = 'sofar'
_VALUE = 'value'
#: How long the displayed value has been what it is, for a display that maps it to a state (status lights).
_AGE = 'age'
#: The calendar-day windows: name to days from today.
_DAYS = {_TODAY: 0, _YESTERDAY: -1, _SOFAR: 0}
_DAY_NAMES = {0: _TODAY, -1: _YESTERDAY}
_RESERVED_NAMES = frozenset({_TODAY, _YESTERDAY, _SOFAR, _VALUE, _AGE})

_WINDOW_FUNCTIONS = frozenset({'min', 'max', 'avg', 'sum', 'event', 'event_age', 'event_length'})
#: Functions that read the history scopes: where the current value falls, and its typical range.
_HISTORY_FUNCTIONS = frozenset({'percentile', 'typical', 'spread', 'p10', 'p90', 'anomaly', 'basis'})
#: The history functions that need enough samples before they answer; `basis()` always answers.
_HISTORY_SAMPLE_FUNCTIONS = frozenset({'percentile', 'typical', 'spread', 'p10', 'p90', 'anomaly'})
#: Keywords that change how many samples a history scope needs.
_HISTORY_KEYWORDS = frozenset({'min_samples', 'min'})
#: Functions that can take keys at a place, and the one that counts them.
_AGGREGATES = frozenset({'min', 'max', 'avg', 'count'})
_FUNCTIONS = frozenset({'min', 'max', 'avg', 'count', 'at', 'abs', 'sign', 'to', 'sum', 'event', 'event_age', 'event_length', 'until', 'since', 'next', 'reading_age', *_HISTORY_FUNCTIONS})
#: The functions that work on the latest event of a rate: its amount, how long ago it began, how long it lasted.
_EVENT_FUNCTIONS = frozenset({'event', 'event_age', 'event_length'})
#: Functions that read the clock, so a computed key of one has to be worked out again as time passes.
_CLOCK_FUNCTIONS = frozenset({'until', 'since', 'next', 'reading_age'})
#: The functions whose string argument is a time (an ISO instant or a recurring rule), not a unit.
_TIME_FUNCTIONS = frozenset({'until', 'since', 'next'})
#: How far back `event()` looks for the start of the event it totals.
EVENT_LOOKBACK = timedelta(days=3)
#: A rate under this (mm/hr) is a dry reading, for `event()`: forecast services publish traces of 0.001.
EVENT_MEASURABLE_MM_HR = 0.01
#: The most one reading is taken to cover when it is summed, so a gap in the log is not filled with rain.
SUM_MAX_STEP = timedelta(hours=2)
#: Other names for a function. ``mean`` is the plain word for ``avg``.
_ALIASES = {'mean': 'avg'}

_BINARY_OPERATORS: Dict[type, Callable] = {
	ast.Add:  operator.add,
	ast.Sub:  operator.sub,
	ast.Mult: operator.mul,
	ast.Div:  operator.truediv,
}
_COMPARISONS: Dict[type, Callable] = {
	ast.Lt:    operator.lt,
	ast.LtE:   operator.le,
	ast.Gt:    operator.gt,
	ast.GtE:   operator.ge,
	ast.Eq:    operator.eq,
	ast.NotEq: operator.ne,
}
#: Operators where a bare number next to a measurement is ambiguous: is the
#: 5 in ``temperature - 5`` Celsius or Fahrenheit? Multiplying and dividing
#: by a bare number has no such problem.
_UNIT_SENSITIVE = frozenset({ast.Add, ast.Sub, *_COMPARISONS})

_ALLOWED_NODES = (
	ast.Expression, ast.Load, ast.keyword,
	ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.Name, ast.Constant,
	ast.UAdd, ast.USub, ast.Not, ast.And, ast.Or,
	*_BINARY_OPERATORS, *_COMPARISONS,
)


def _formatDuration(span: timedelta) -> str:
	seconds = span.total_seconds()
	sign = '-' if seconds < 0 else ''
	seconds = abs(seconds)
	for suffix, unit in (('w', 604800), ('d', 86400), ('h', 3600), ('m', 60), ('s', 1)):
		if seconds >= unit and seconds % unit == 0:
			return f'{sign}{int(seconds // unit)}{suffix}'
	return f'{sign}{seconds}s'


def _mean(values: Sequence[Any]) -> Any:
	"""The mean, in the first value's unit. Temperature readings add only inside
	`summingReadings`; a mean of readings is the case that allows."""
	with summingReadings():
		return sum(values[1:], values[0]) / len(values)


def usualWords(percentile: Optional[float], higher: str = 'warmer', lower: str = 'cooler', usual: str = 'usual') -> str:
	"""A percentile (0 to 100) as words a sentence can use: `warmer than usual`, `usual`, `much cooler than usual`.

	For plain numbers pass a neutral pair, such as `higher='higher'` and `lower='lower'`. None gives an empty
	string, so a template can leave the phrase out rather than say `None`.
	"""
	if percentile is None:
		return ''
	try:
		value = float(percentile)
	except (TypeError, ValueError):
		return ''
	if value >= 95:
		return f'much {higher} than usual'
	if value >= 75:
		return f'{higher} than usual'
	if value > 25:
		return usual
	if value > 5:
		return f'{lower} than usual'
	return f'much {lower} than usual'


# -- times ----------------------------------------------------------------------

_WEEKDAYS = {
	'mon': 0, 'tue': 1, 'tues': 1, 'wed': 2, 'thu': 3, 'thur': 3, 'thurs': 3, 'fri': 4, 'sat': 5, 'sun': 6,
	'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3, 'friday': 4, 'saturday': 5, 'sunday': 6,
}
_RULE_PATTERN = re.compile(r'^(?:(?P<day>[A-Za-z]+)\s+)?(?P<hour>\d{1,2}):(?P<minute>\d{2})(?:\s*(?P<ampm>am|pm))?$', re.IGNORECASE)


@dataclass(frozen=True)
class RecurringRule:
	"""A recurring time: a weekday and clock time, or a clock time every day."""
	weekday: Optional[int]
	hour: int
	minute: int

	def __str__(self):
		day = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[self.weekday] + ' ' if self.weekday is not None else ''
		return f'{day}{self.hour:02d}:{self.minute:02d}'


def _parseRule(text: Any, expression: str = '') -> RecurringRule:
	match = _RULE_PATTERN.match(text.strip()) if isinstance(text, str) else None
	if match is None:
		raise ExpressionError(f'{expression!r}: {text!r} is not a recurring time; write a weekday and time such as \'Fri 18:00\'')
	day = match.group('day')
	weekday = None
	if day is not None:
		if day.lower() not in _WEEKDAYS:
			raise ExpressionError(f'{expression!r}: {day!r} is not a weekday; use Mon, Tue, Wed, Thu, Fri, Sat or Sun')
		weekday = _WEEKDAYS[day.lower()]
	hour, minute = int(match.group('hour')), int(match.group('minute'))
	ampm = match.group('ampm')
	if ampm:
		if not 1 <= hour <= 12:
			raise ExpressionError(f'{expression!r}: {hour} {ampm} is not a clock time')
		hour = (hour % 12) + (12 if ampm.lower() == 'pm' else 0)
	elif not (0 <= hour <= 23 and 0 <= minute <= 59):
		raise ExpressionError(f'{expression!r}: {match.group("hour")}:{match.group("minute")} is not a clock time')
	if not 0 <= minute <= 59:
		raise ExpressionError(f'{expression!r}: {minute} is not a minute of the hour')
	return RecurringRule(weekday, hour, minute)


def localZone() -> Optional[ZoneInfo]:
	"""The system time zone as a DST-aware ZoneInfo, or None when it cannot be named."""
	names = []
	if timezoneName := os.environ.get('TZ'):
		names.append(timezoneName.lstrip(':'))
	try:
		parts = Path('/etc/localtime').resolve().parts
		if 'zoneinfo' in parts:
			names.append('/'.join(parts[parts.index('zoneinfo') + 1:]))
	except OSError:
		pass
	for name in names:
		try:
			return ZoneInfo(name)
		except Exception:  # noqa: BLE001 - a TZ value that is not a zone name
			continue
	return None


def _isNextCall(node: ast.AST) -> bool:
	return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'next'


def _parseInstant(text: str, expression: str = '') -> datetime:
	try:
		return datetime.fromisoformat(text.strip())
	except ValueError:
		raise ExpressionError(f"{expression!r}: {text!r} is not an ISO time; write one such as '2027-01-09T12:00'") from None


def _aware(value: datetime, now: datetime, zone: Optional[Any] = None) -> datetime:
	"""``value`` with a zone: a naive wall time is read in ``zone`` (the system zone, else now's)."""
	if value.tzinfo is not None:
		return value
	return value.replace(tzinfo=zone if zone is not None else now.tzinfo)


def _nextOccurrence(now: datetime, rule: RecurringRule, zone: Optional[Any] = None) -> datetime:
	"""The next instant ``rule`` names after ``now`` in its zone.

	Wall-clock time: a weekday with a clock time is that weekday at that time, today if still ahead and next week
	otherwise; a clock time with no weekday is today or tomorrow. Across a daylight-saving change the clock time
	stays the same (18:00 is 18:00), a time skipped in spring moves forward by the gap, and a time that happens
	twice in autumn is its first occurrence.
	"""
	zone = zone if zone is not None else now.tzinfo
	date = now.date()
	if rule.weekday is not None:
		date += timedelta(days=(rule.weekday - now.weekday()) % 7)

	def at(day) -> datetime:
		candidate = datetime.combine(day, time(rule.hour, rule.minute), tzinfo=zone)
		if candidate.tzinfo is None:
			return candidate
		# Through UTC: with one zone object both sides Python subtracts wall clocks, ignoring the offset, and
		# astimezone(same zone) is a no-op. Going via UTC also moves a time skipped in spring by the gap.
		return candidate.astimezone(timezone.utc).astimezone(zone)

	candidate = at(date)
	if candidate <= now:
		candidate = at(date + timedelta(days=7 if rule.weekday is not None else 1))
	return candidate


def _between(later: datetime, earlier: datetime) -> timedelta:
	"""``later - earlier`` in real time, across a daylight-saving change: both aware sides go through UTC."""
	if later.tzinfo is not None and earlier.tzinfo is not None:
		return later.astimezone(timezone.utc) - earlier.astimezone(timezone.utc)
	return later - earlier


# -- parsing --------------------------------------------------------------------

class Expression:
	"""A parsed, checked expression.

	``key`` is the computed key the result is published under. It comes from
	the parsed form, not the text, so spacing and redundant brackets do not
	change it: two panels writing the same expression differently share one
	computation.

	``plainKey`` is set when the whole expression is one key. Callers should
	subscribe to that key directly instead of computing anything.
	"""
	__slots__ = ('text', 'key', 'plainKey', 'keys', 'series', 'points', 'places', 'stales', 'usesValue', 'usesAge', 'usesClock', 'usesHistory', '_tree', '_placeholders')

	_interned: Dict[str, 'Expression'] = {}

	text: str
	key: CategoryItem
	plainKey: Optional[CategoryItem]
	#: Keys read at their current value.
	keys: FrozenSet[CategoryItem]
	#: Keys read at a place. Which devices they mean is decided when it is evaluated.
	places: FrozenSet[PlacedKey]
	#: How old a reading at a place can be before an aggregate leaves it out: each
	#: ``stale=`` written, and the default for any aggregate that has none.
	stales: FrozenSet[timedelta]
	series: FrozenSet[SeriesInput]
	points: FrozenSet[PointInput]
	#: True when the expression refers to ``value``, the displayed value of
	#: the item it belongs to.
	usesValue: bool
	#: True when the expression refers to ``age``, how long that value has been what it is (a duration).
	usesAge: bool
	#: True when the expression reads the clock (``until``, ``since``, ``next``, ``reading_age``), so its
	#: result changes with time and has to be worked out again as it passes.
	usesClock: bool
	#: True when the expression reads the history scopes (`percentile`, `typical`, ...), so it needs a
	#: recompute when the day rolls over as well as when its keys update.
	usesHistory: bool

	@classmethod
	def parse(cls, text: str) -> 'Expression':
		if not isinstance(text, str):
			raise ExpressionError(f'an expression must be text, not {type(text).__name__}')
		text = text.strip()
		if (existing := cls._interned.get(text)) is not None:
			return existing
		expression = cls(text)
		cls._interned[text] = expression
		return expression

	def __init__(self, text: str):
		self.text = text
		if not text:
			raise ExpressionError('the expression is empty')
		source, placeholders = _substitute(text)
		try:
			tree = ast.parse(source, mode='eval')
		except SyntaxError as e:
			raise ExpressionError(f'cannot parse {text!r}: {e.msg}') from None
		_renameAliases(tree)
		_applyKeywords(tree, placeholders, text)
		self._tree = tree
		self._placeholders = placeholders
		_check(tree, placeholders, text)

		self.keys, self.series, self.points, self.places, self.usesValue, self.usesAge = _inputs(tree, placeholders, text)
		self.usesClock = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _CLOCK_FUNCTIONS
		                     for n in ast.walk(tree))
		self.usesHistory = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _HISTORY_FUNCTIONS
		                       for n in ast.walk(tree))
		self.stales = _stales(tree, placeholders) if self.places else frozenset()
		body = tree.body
		if isinstance(body, ast.Name) and isinstance(placeholders.get(body.id), CategoryItem):
			self.plainKey = placeholders[body.id]
		else:
			self.plainKey = None
		digest = hashlib.sha1(_canonical(tree, placeholders).encode()).hexdigest()[:12]
		self.key = CategoryItem(f'{COMPUTED_ROOT}.x{digest}')

	def __repr__(self):
		return f'Expression({self.text!r})'

	def __eq__(self, other):
		if isinstance(other, Expression):
			return self.key == other.key
		return NotImplemented

	def __hash__(self):
		return hash(self.key)

	@property
	def inputKeys(self) -> FrozenSet[CategoryItem]:
		"""Every key this expression reads, in any form."""
		return self.keys | {i.key for i in self.series} | {i.key for i in self.points}

	def evaluate(self, resolver: Resolver, now: Optional[datetime] = None, value: Any = Missing, age: Any = Missing) -> Any:
		"""Evaluate against ``resolver``. Returns ``Missing`` when an input
		the result depends on has no value. ``age`` is a timedelta (how long
		``value`` has been what it is), or a measurement of time."""
		return self.evaluateCounted(resolver, now, value, age)[0]

	def evaluateCounted(self, resolver: Resolver, now: Optional[datetime] = None, value: Any = Missing, age: Any = Missing) -> Tuple[Any, int]:
		"""``(result, count)``: the result, and the count of readings at a place it used, or the fewest
		samples its history scopes held. It is 0 for an expression with neither."""
		if now is None:
			now = datetime.now().astimezone()
		if isinstance(age, timedelta):
			age = _asTime(age)
		evaluator = _Evaluator(resolver, now, value, age, self._placeholders, self.text)
		result = evaluator.eval(self._tree.body)
		return result, (evaluator.basis if evaluator.basis is not None else evaluator.counted)


@dataclass(frozen=True)
class UnitLiteral:
	"""A number written with a unit. It takes the unit of whatever it is compared with."""
	number: float
	unit: str


def _substitute(text: str) -> Tuple[str, Dict[str, Any]]:
	placeholders: Dict[str, Any] = {}

	def rule(match: re.Match) -> str:
		# `next(Fri 18:00)` is not Python: quote the rule so `ast` reads it as a string literal.
		return f'next({match.group("rule").strip()!r})'

	text = re.sub(r'\bnext\s*\(\s*(?P<rule>[A-Za-z0-9:\s]+?)\s*\)', rule, text)

	def key(match: re.Match) -> str:
		# Nothing would run - a key is only ever looked up - but a dunder
		# atom is never a real key and reads like an escape attempt.
		if any(atom.startswith('__') for atom in re.split(r'[.:#@]', match.group(0))):
			raise ExpressionError(f'{text!r}: {match.group(0)!r} is not a valid key')
		name = f'{_KEY_PREFIX}{len(placeholders)}'
		base, at, place = match.group(0).partition('@')
		item = CategoryItem(base)
		if at and item.identity:
			raise ExpressionError(f'{text!r}: {match.group(0)!r} names a device with # and a place with @; use one')
		placeholders[name] = PlacedKey(item, normalizePlace(place)) if at else item
		return name

	def duration(match: re.Match) -> str:
		name = f'{_DURATION_PREFIX}{len(placeholders)}'
		placeholders[name] = float(match.group(1)) * _DURATION_UNITS[match.group(2)]
		return name

	def unitLiteral(match: re.Match) -> str:
		unit = re.sub(r'\s+', '', match.group(2))
		if unit.lower() in _NOT_UNITS:
			return match.group(0)
		try:
			found = measure(float(match.group(1)), unit)
		except Exception:  # noqa: BLE001 - not a unit unitcorn knows: leave the text for the parser to refuse
			return match.group(0)
		if family(type(found)) == 'time':
			return match.group(0)  # spans are durations (`3h`), which only a window or an offset takes
		name = f'{_UNIT_PREFIX}{len(placeholders)}'
		placeholders[name] = UnitLiteral(float(match.group(1)), unit)
		return name

	text = _KEY_PATTERN.sub(key, text)
	text = _UNIT_PATTERN.sub(unitLiteral, text)
	text = _DURATION_PATTERN.sub(duration, text)
	text = _SCOPE_ARGUMENT.sub(lambda match: f"{match.group(1)}'{match.group(2)}'", text)
	return text, placeholders


def _renameAliases(tree: ast.AST) -> None:
	"""Rewrite an alias such as ``mean`` to its function in call position, so
	``mean(a, b)`` and ``avg(a, b)`` are the same expression with the same key."""
	for node in ast.walk(tree):
		if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _ALIASES:
			node.func.id = _ALIASES[node.func.id]


def _isPlaced(node: ast.AST, placeholders: Mapping[str, Any]) -> bool:
	return isinstance(node, ast.Name) and isinstance(placeholders.get(node.id), PlacedKey)


def _placeOf(node: ast.AST, placeholders: Mapping[str, Any], text: str) -> str:
	"""The place written after ``where=``: ``home.upstairs`` (read as a key by
	the substitution) or a single word such as ``bedroom``."""
	if isinstance(node, ast.Name):
		found = placeholders.get(node.id)
		if isinstance(found, CategoryItem):
			return normalizePlace(str(found))
		if found is None and node.id not in _FUNCTIONS and node.id not in _RESERVED_NAMES:
			return normalizePlace(node.id)
	raise ExpressionError(f'{text!r}: where= takes a place such as home.upstairs')


def _applyKeywords(tree: ast.AST, placeholders: Dict[str, Any], text: str) -> None:
	"""Turn ``f(key, where=place)`` into ``f(key@place)``: one form after this,
	so both spellings are the same expression with the same computed key."""
	for node in ast.walk(tree):
		if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.keywords):
			continue
		kept = []
		for keyword in node.keywords:
			if keyword.arg != 'where' or node.func.id not in _AGGREGATES:
				kept.append(keyword)
				continue
			place = _placeOf(keyword.value, placeholders, text)
			keyArgs = [i for i, arg in enumerate(node.args) if _isKey(arg, placeholders)]
			if len(keyArgs) != 1:
				raise ExpressionError(f'{text!r}: where= goes with exactly one key; write key@place for each of several')
			name = f'{_KEY_PREFIX}{len(placeholders)}'
			placeholders[name] = PlacedKey(placeholders[node.args[keyArgs[0]].id], place)
			node.args[keyArgs[0]] = ast.copy_location(ast.Name(id=name, ctx=ast.Load()), node.args[keyArgs[0]])
		node.keywords = kept


def _dimensionOf(cls: type) -> Any:
	"""What ``cls`` measures: its exponent vector when the algebra has one, else the family."""
	try:
		return _Algebra.vectorOf(cls(1))
	except Exception:  # noqa: BLE001 - a class the algebra has no dimension for
		return family(cls)


def _unitText(node: ast.AST) -> Optional[str]:
	"""The unit named by the second argument of ``to``: a bare word (``kWh``) or a string (``'ft²'``)."""
	if isinstance(node, ast.Name):
		return node.id
	if isinstance(node, ast.Constant) and isinstance(node.value, str):
		return node.value
	return None


def _scopeOf(node: ast.AST) -> Optional[str]:
	"""The scope named by the second argument of a history function, if it is one of the scopes."""
	if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in _SCOPES:
		return node.value
	return None


def _check(tree: ast.AST, placeholders: Mapping[str, Any], text: str) -> None:
	unitArgs = {id(call.args[1]) for call in ast.walk(tree)
	            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'to' and len(call.args) == 2}
	# A string in `until('2027-01-09T12:00')`, `since('…')` or `next('Fri 18:00')` is a time, not free text.
	timeArgs = {id(arg) for call in ast.walk(tree)
	            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in _TIME_FUNCTIONS
	            for arg in call.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)}
	# The scope of `percentile(a.b, season)` is a word, not free text either.
	scopeArgs = {id(call.args[1]) for call in ast.walk(tree)
	             if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in _HISTORY_FUNCTIONS
	             and len(call.args) >= 2 and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str)}
	for node in ast.walk(tree):
		if not isinstance(node, _ALLOWED_NODES):
			raise ExpressionError(f'{text!r}: {type(node).__name__} is not allowed in an expression')
		if id(node) in unitArgs or id(node) in timeArgs or id(node) in scopeArgs:
			continue
		match node:
			case ast.Constant(value=value):
				if isinstance(value, bool) or not isinstance(value, (int, float)):
					raise ExpressionError(f'{text!r}: only numbers are allowed as literals, not {value!r}')
			case ast.Name(id=name):
				if name not in placeholders and name not in _RESERVED_NAMES and name not in _FUNCTIONS:
					raise ExpressionError(f'{text!r}: unknown name {name!r} (a key needs at least two parts, like a.b)')
			case ast.Call(func=func, args=args, keywords=keywords):
				if not isinstance(func, ast.Name) or func.id not in _FUNCTIONS:
					raise ExpressionError(f'{text!r}: unknown function {ast.unparse(func)!r}')
				for keyword in keywords:
					if keyword.arg == 'stale' and func.id in _AGGREGATES and _durationOf(keyword.value, placeholders) is not None:
						continue
					if keyword.arg == 'stale' and func.id in _AGGREGATES:
						raise ExpressionError(f'{text!r}: stale= takes a duration, like stale=2h')
					if keyword.arg in _HISTORY_KEYWORDS and func.id in _HISTORY_SAMPLE_FUNCTIONS:
						value = keyword.value
						if isinstance(value, ast.Constant) and isinstance(value.value, (int, float)) and not isinstance(value.value, bool) and value.value >= 1:
							continue
						raise ExpressionError(f'{text!r}: {keyword.arg}= takes a whole number of samples, like min_samples=14')
					raise ExpressionError(f'{text!r}: {func.id}() takes no keyword argument {keyword.arg}=')
				_checkCall(func.id, args, placeholders, text)
	# A function name is only allowed in call position.
	called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
	for node in ast.walk(tree):
		if isinstance(node, ast.Name) and node.id in _FUNCTIONS and id(node) not in called:
			raise ExpressionError(f'{text!r}: {node.id} is a function; call it as {node.id}(...)')
	# Durations and today only make sense as a window or an offset, or, for a
	# duration, as a factor or divisor: a rate times a duration is an amount.
	allowed = set()
	for node in ast.walk(tree):
		if isinstance(node, ast.Call) and len(node.args) == 2 and (_isWindowCall(node, placeholders) or _isAtExpression(node, placeholders)):
			allowed.update(id(n) for n in ast.walk(node.args[1]))
		elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Div)):
			allowed.update(id(side) for side in (node.left, node.right) if _isDuration(side, placeholders))
		elif isinstance(node, ast.Compare) and any(
			(isinstance(n, ast.Name) and n.id == _AGE)
			or (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _CLOCK_FUNCTIONS)
			for n in ast.walk(node)
		):
			# `age > 10m`, `until(a.b) < 10m`: a duration beside a time, the place a span is a value to compare with.
			allowed.update(id(n) for n in ast.walk(node) if _isDuration(n, placeholders))
		if isinstance(node, ast.Call):
			for keyword in node.keywords:
				allowed.update(id(n) for n in ast.walk(keyword.value))
	for node in ast.walk(tree):
		if isinstance(node, ast.Name) and id(node) not in allowed:
			if node.id in _DAYS or isinstance(placeholders.get(node.id), timedelta):
				raise ExpressionError(
					f'{text!r}: a duration, today or yesterday can only be the second argument of min, max, avg or at; '
					f'a duration can also multiply or divide a measurement'
				)
	for node in ast.walk(tree):
		if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Div)):
			if _isDuration(node.left, placeholders) and _isDuration(node.right, placeholders):
				raise ExpressionError(f'{text!r}: two durations cannot be multiplied or divided')


def _mean(values: Sequence[Any]) -> Any:
	"""The mean of readings. A sum of temperature readings is refused outside this, because it
	depends on the unit; the mean of them does not."""
	with summingReadings():
		return sum(values[1:], values[0]) / len(values)


def _isDuration(node: ast.AST, placeholders: Mapping[str, Any]) -> bool:
	return isinstance(node, ast.Name) and isinstance(placeholders.get(node.id), timedelta)


def _asTime(span: timedelta) -> wu.Time:
	"""A duration as a measurement of time, in the largest unit that holds it whole, so
	``rain / 3h`` is per hour and not per second."""
	seconds = span.total_seconds()
	for unit, size in ((wu.Time.Day, 86400), (wu.Time.Hour, 3600), (wu.Time.Minute, 60)):
		if seconds and seconds % size == 0:
			return unit(seconds / size)
	return wu.Time.Second(seconds)


def _lengthOfTime(span: timedelta) -> wu.Time:
	"""A span for a reader, in hours from an hour up (`9.2 hr`) and in minutes under it: `_asTime` picks the largest
	unit that holds a span whole, which turns 9 hours 12 minutes into 552 minutes."""
	seconds = span.total_seconds()
	return wu.Time.Hour(seconds / 3600) if seconds >= 3600 else wu.Time.Minute(seconds / 60)


def _isKey(node: ast.AST, placeholders: Mapping[str, Any]) -> bool:
	return isinstance(node, ast.Name) and isinstance(placeholders.get(node.id), CategoryItem)


def _durationOf(node: ast.AST, placeholders: Mapping[str, Any]) -> Optional[timedelta]:
	"""The duration a node spells, allowing a leading sign, else None."""
	match node:
		case ast.Name(id=name) if isinstance(placeholders.get(name), timedelta):
			return placeholders[name]
		case ast.UnaryOp(op=ast.USub(), operand=operand):
			inner = _durationOf(operand, placeholders)
			return -inner if inner is not None else None
		case ast.UnaryOp(op=ast.UAdd(), operand=operand):
			return _durationOf(operand, placeholders)
	return None


def _windowOf(node: ast.AST, placeholders: Mapping[str, Any]) -> Optional[Window]:
	if isinstance(node, ast.Name) and node.id in _DAYS:
		return Window(day=_DAYS[node.id], untilNow=node.id == _SOFAR)
	if (span := _durationOf(node, placeholders)) is not None:
		return Window(span)
	return None


def _seriesWindow(node: ast.Call, placeholders: Mapping[str, Any]) -> Optional[Window]:
	"""The window a call reads its series over: the second argument, or for `event(key, gap)` the lookback."""
	if node.func.id in _EVENT_FUNCTIONS:
		return Window(EVENT_LOOKBACK)
	return _windowOf(node.args[1], placeholders)


def _isAtExpression(node: ast.AST, placeholders: Mapping[str, Any]) -> bool:
	"""``at(expression, offset)``: a calculation worked out as it would have been at that time."""
	return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'at'
	        and len(node.args) == 2 and not _isKey(node.args[0], placeholders))


def _isWindowCall(node: ast.Call, placeholders: Mapping[str, Any]) -> bool:
	"""``min/max/avg(key, window)`` or ``at(key, offset)``."""
	name = node.func.id
	if name == 'at':
		# `at(key, offset)`; any other first argument is a whole expression read at that time (`_atTime`)
		return bool(node.args) and _isKey(node.args[0], placeholders)
	if name in _EVENT_FUNCTIONS:
		return len(node.args) == 2 and _durationOf(node.args[1], placeholders) is not None
	if name == 'sum':
		return len(node.args) == 2 and _windowOf(node.args[1], placeholders) is not None
	return name in _WINDOW_FUNCTIONS and len(node.args) == 2 and _windowOf(node.args[1], placeholders) is not None


def _checkCall(name: str, args: Sequence[ast.AST], placeholders: Mapping[str, Any], text: str) -> None:
	match name:
		case 'to':
			unit = _unitText(args[1]) if len(args) == 2 else None
			if unit is None:
				raise ExpressionError(f'{text!r}: to() takes a value and a unit, like to(a.b * 3h, kWh) or to(a.b, \'ft²\')')
			try:
				measure(1, unit)
			except StopUnitError as e:
				raise ExpressionError(f'{text!r}: {e}') from e
		case 'at':
			if len(args) != 2 or _durationOf(args[1], placeholders) is None:
				raise ExpressionError(f'{text!r}: at() takes a key or an expression and an offset, like at(a.b, -3h)')
		case 'abs' | 'sign':
			if len(args) != 1:
				raise ExpressionError(f'{text!r}: {name}() takes one argument')
		case 'sum':
			if len(args) != 2 or not _isKey(args[0], placeholders) or _windowOf(args[1], placeholders) is None:
				raise ExpressionError(f'{text!r}: sum() takes a rate key and a window, like sum(a.b, 24h)')
		case 'event' | 'event_age' | 'event_length':
			if len(args) != 2 or not _isKey(args[0], placeholders) or _durationOf(args[1], placeholders) is None:
				raise ExpressionError(f'{text!r}: {name}() takes a rate key and the dry gap that ends an event, like event(a.b, 6h)')
		case 'avg':
			if len(args) == 2 and _windowOf(args[1], placeholders) is not None:
				if not _isKey(args[0], placeholders):
					raise ExpressionError(f'{text!r}: the first argument of avg() must be a key (a window reads one device, not a place)')
			elif len(args) < 2 and not any(_isPlaced(a, placeholders) for a in args):
				raise ExpressionError(f'{text!r}: avg() takes a key and a window, like avg(a.b, 24h), or two or more values, or keys at a place')
		case 'min' | 'max':
			if not args:
				raise ExpressionError(f'{text!r}: {name}() needs arguments')
			if len(args) == 2 and _windowOf(args[1], placeholders) is not None:
				if not _isKey(args[0], placeholders):
					raise ExpressionError(f'{text!r}: {name}() over a window needs a key as its first argument (a window reads one device, not a place)')
			elif len(args) < 2 and not any(_isPlaced(a, placeholders) for a in args):
				raise ExpressionError(f'{text!r}: {name}() takes a key and a window, or two or more values, or keys at a place')
		case 'count':
			if not args:
				raise ExpressionError(f'{text!r}: count() needs keys, like count(a.b, where=home)')
			if not all(_isKey(a, placeholders) or _isPlaced(a, placeholders) for a in args):
				raise ExpressionError(f'{text!r}: count() takes keys, or keys at a place')
		case 'until' | 'since':
			if len(args) != 1:
				raise ExpressionError(f'{text!r}: {name}() takes one argument: a time key, an ISO time in quotes, or next(...)')
			arg = args[0]
			isTime = _isKey(arg, placeholders) or (isinstance(arg, ast.Constant) and isinstance(arg.value, str)) or _isNextCall(arg)
			if not isTime:
				raise ExpressionError(f'{text!r}: {name}() takes a time key, an ISO time in quotes, or next(...)')
			if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and name != 'next':
				_parseInstant(arg.value, text)
		case 'next':
			if len(args) != 1 or not (isinstance(args[0], ast.Constant) and isinstance(args[0].value, str)):
				raise ExpressionError(f'{text!r}: next() takes a recurring time, like next(Fri 18:00) or next(\'18:00\')')
			_parseRule(args[0].value, text)
		case 'reading_age':
			if len(args) != 1 or not _isKey(args[0], placeholders):
				raise ExpressionError(f'{text!r}: reading_age() takes one key, like reading_age(a.b)')
		case 'percentile' | 'typical' | 'spread' | 'p10' | 'p90' | 'anomaly' | 'basis':
			if len(args) != 2 or not _isKey(args[0], placeholders) or _scopeOf(args[1]) is None:
				raise ExpressionError(
					f'{text!r}: {name}() takes a key and a scope: season, hour or weekday-hour, like {name}(a.b, season)'
				)


def _inputs(tree: ast.AST, placeholders: Mapping[str, Any], text: str):
	keys, series, points, places = set(), set(), set(), set()
	windowed = set()
	for node in ast.walk(tree):
		if _isAtExpression(node, placeholders):
			# Every key of the expression is read at the offset, so each is a point and none is a plain input.
			offset = _durationOf(node.args[1], placeholders)
			for inner in ast.walk(node.args[0]):
				if _isKey(inner, placeholders):
					points.add(PointInput(placeholders[inner.id], offset))
					windowed.add(id(inner))
		elif isinstance(node, ast.Call) and _isWindowCall(node, placeholders):
			key = placeholders[node.args[0].id]
			windowed.add(id(node.args[0]))
			if node.func.id == 'at':
				points.add(PointInput(key, _durationOf(node.args[1], placeholders)))
			else:
				series.add(SeriesInput(key, _seriesWindow(node, placeholders)))
	usesValue = usesAge = False
	for node in ast.walk(tree):
		if _isKey(node, placeholders) and id(node) not in windowed:
			keys.add(placeholders[node.id])
		elif _isPlaced(node, placeholders):
			places.add(placeholders[node.id])
		elif isinstance(node, ast.Name) and node.id == _VALUE:
			usesValue = True
		elif isinstance(node, ast.Name) and node.id == _AGE:
			usesAge = True
	return frozenset(keys), frozenset(series), frozenset(points), frozenset(places), usesValue, usesAge


def _stales(tree: ast.AST, placeholders: Mapping[str, Any]) -> FrozenSet[timedelta]:
	found = set()
	for node in ast.walk(tree):
		if isinstance(node, ast.Call) and node.func.id in _AGGREGATES:
			given = [abs(_durationOf(k.value, placeholders)) for k in node.keywords if k.arg == 'stale']
			found.add(given[0] if given else DEFAULT_STALE)
	return frozenset(found) or frozenset({DEFAULT_STALE})


def _canonical(tree: ast.AST, placeholders: Mapping[str, Any]) -> str:
	"""A dump of the tree with placeholders swapped back for what they stand
	for, so the computed key depends on meaning rather than numbering."""

	class Restore(ast.NodeTransformer):
		def visit_Name(self, node: ast.Name):
			match placeholders.get(node.id):
				case CategoryItem() as key:
					return ast.copy_location(ast.Constant(f'key:{key!s}'), node)
				case PlacedKey() as placed:
					return ast.copy_location(ast.Constant(f'key:{placed!s}'), node)
				case timedelta() as span:
					return ast.copy_location(ast.Constant(f'duration:{span.total_seconds()}'), node)
				case UnitLiteral() as literal:
					return ast.copy_location(ast.Constant(f'unit:{literal.number:g}{literal.unit}'), node)
			return node

	restored = Restore().visit(ast.parse(ast.unparse(tree), mode='eval'))
	return ast.dump(restored, annotate_fields=False, include_attributes=False)


# -- evaluation -----------------------------------------------------------------

def _isMeasurement(value: Any) -> bool:
	return isinstance(value, wu.Measurement)


def _isBareNumber(value: Any) -> bool:
	return isinstance(value, (int, float)) and not isinstance(value, bool) and not _isMeasurement(value)


class _Evaluator:
	__slots__ = ('resolver', 'now', 'value', 'age', 'placeholders', 'text', 'counted', 'basis', 'asOf')

	def __init__(self, resolver: Resolver, now: datetime, value: Any, age: Any, placeholders: Mapping[str, Any], text: str, asOf: Optional[datetime] = None):
		#: When the keys are read, for an expression inside ``at``; None reads them as they are now.
		self.asOf = asOf
		#: Readings at a place that the aggregates used so far.
		self.counted = 0
		#: The fewest samples any history scope of this expression held, once one was read.
		self.basis: Optional[int] = None
		self.resolver = resolver
		self.now = now
		self.value = value
		self.age = age
		self.placeholders = placeholders
		self.text = text

	def eval(self, node: ast.AST) -> Any:
		match node:
			case ast.Constant(value=value):
				return value
			case ast.Name(id=name):
				return self._name(name)
			case ast.UnaryOp(op=op, operand=operand):
				return self._unary(op, self.eval(operand))
			case ast.BinOp(left=left, op=op, right=right):
				return self._binary(op, self.eval(left), self.eval(right))
			case ast.Compare(left=left, ops=ops, comparators=comparators):
				return self._compare(left, ops, comparators)
			case ast.BoolOp(op=op, values=values):
				return self._boolean(op, values)
			case ast.IfExp(test=test, body=body, orelse=orelse):
				condition = self.eval(test)
				if condition is Missing:
					return Missing
				return self.eval(body if condition else orelse)
			case ast.Call():
				return self._call(node)
		raise ExpressionError(f'{self.text!r}: cannot evaluate {type(node).__name__}')

	def _name(self, name: str) -> Any:
		if name == _VALUE:
			return self.value
		if name == _AGE:
			return self.age
		key = self.placeholders[name]
		if isinstance(key, UnitLiteral):
			return key
		if isinstance(key, timedelta):
			return _asTime(key)
		if isinstance(key, PlacedKey):
			# Out of an aggregate a place has to name one device, as `where:` on a panel does.
			members = self._members(key, DEFAULT_STALE)
			return members[0] if len(members) == 1 else Missing
		if self.asOf is not None:
			return self._present(self.resolver.at(key, self.asOf))
		return self._present(self.resolver.current(key))

	def _members(self, placed: PlacedKey, stale: timedelta) -> list:
		"""The values at ``placed`` that are not older than ``stale``."""
		members = getattr(self.resolver, 'members', None)
		if members is None:
			raise ExpressionError(f'{self.text!r}: this value source cannot read places')
		fresh = []
		for value, timestamp in members(placed) or ():
			if value is None:
				continue
			if timestamp is not None:
				try:
					if self.now - (timestamp if timestamp.tzinfo else timestamp.astimezone()) > stale:
						continue
				except TypeError:
					pass
			fresh.append(value)
		return fresh

	@staticmethod
	def _present(value: Any) -> Any:
		return Missing if value is None else value

	def _unary(self, op: ast.unaryop, operand: Any) -> Any:
		if operand is Missing:
			return Missing
		match op:
			case ast.Not():
				return not operand
			case ast.UAdd():
				return operand
			case ast.USub():
				if isinstance(operand, UnitLiteral):
					return UnitLiteral(-operand.number, operand.unit)
				return -operand
		raise ExpressionError(f'{self.text!r}: unknown operator {type(op).__name__}')

	def _asQuantity(self, operand: Any) -> Any:
		"""A unit literal in a product or a quotient stands for itself (`24m²`, `0.5kW`), not for the unit of its other side.
		A percent or degree literal still takes the other side's unit."""
		if isinstance(operand, UnitLiteral) and operand.unit[0] not in '%°º˚':
			try:
				return measure(operand.number, operand.unit)
			except StopUnitError as e:
				raise ExpressionError(f'{self.text!r}: {e}') from e
		return operand

	def _withUnits(self, left: Any, right: Any, change: bool = False) -> Tuple[Any, Any]:
		"""A unit literal beside a measurement, as a measurement of the same class."""
		for literal, other, swap in ((right, left, False), (left, right, True)):
			if isinstance(literal, UnitLiteral):
				if not _isMeasurement(other):
					raise ExpressionError(f'{self.text!r}: {literal.number:g}{literal.unit} needs a measurement to compare with')
				if change and isinstance(other, wu.Temperature):
					# `temperature - 5°F` takes 5 degrees off a reading: the literal is a change
					try:
						reading = measure(literal.number, literal.unit)
					except StopUnitError as e:
						raise ExpressionError(f'{self.text!r}: {e}') from e
					converted = type(reading).change(float(reading))
					return (converted, other) if swap else (other, converted)
				try:
					number = toDataUnit(literal.number, literal.unit, type(other))
				except StopUnitError as e:
					raise ExpressionError(f'{self.text!r}: {e}') from e
				try:
					converted = type(other)(number)
				except TypeError:
					# A rate (`in/hr`) cannot be built from a bare number; build it from the
					# literal as a measurement instead, which converts to the data's unit.
					converted = type(other)(measure(literal.number, literal.unit))
				return (converted, other) if swap else (other, converted)
		return left, right

	def _checkUnits(self, op: ast.AST, left: Any, right: Any) -> None:
		if type(op) not in _UNIT_SENSITIVE:
			return
		if (_isMeasurement(left) and _isBareNumber(right)) or (_isBareNumber(left) and _isMeasurement(right)):
			measurement = left if _isMeasurement(left) else right
			bare = right if _isMeasurement(left) else left
			if type(op) in _COMPARISONS and bare == 0 and not isinstance(measurement, wu.Temperature):
				# Zero is the same in every unit of a measure that starts at zero, so
				# `rain > 0` is not ambiguous. Celsius and Fahrenheit zeros differ, so a
				# temperature still has to name a second key.
				return
			if type(measurement) is wu.Measurement and not measurement.unit:
				# A plain count or index (an `int` reading such as the air quality index, or a
				# slot count) has no unit to get wrong: `queue.count - 6` is a count.
				return
			raise ExpressionError(
				f'{self.text!r}: a bare number next to a {type(measurement).__name__} is ambiguous, '
				f'because its unit is not known; only multiply or divide a measurement by a bare number'
			)

	def _binary(self, op: ast.operator, left: Any, right: Any) -> Any:
		if left is Missing or right is Missing:
			return Missing
		if isinstance(op, (ast.Mult, ast.Div)):
			left, right = self._asQuantity(left), self._asQuantity(right)
		left, right = self._withUnits(left, right, change=isinstance(op, (ast.Add, ast.Sub)))
		self._checkUnits(op, left, right)
		try:
			return _BINARY_OPERATORS[type(op)](left, right)
		except ZeroDivisionError:
			return Missing
		except (TypeError, ValueError) as e:
			raise ExpressionError(f'{self.text!r}: {e}') from e

	def _compare(self, left: ast.AST, ops: Sequence[ast.cmpop], comparators: Sequence[ast.AST]) -> Any:
		current = self.eval(left)
		if current is Missing:
			return Missing
		for op, comparator in zip(ops, comparators):
			following = self.eval(comparator)
			if following is Missing:
				return Missing
			current, following = self._withUnits(current, following)
			self._checkUnits(op, current, following)
			if not _COMPARISONS[type(op)](current, following):
				return False
			current = following
		return True

	def _boolean(self, op: ast.boolop, values: Sequence[ast.AST]) -> Any:
		result = Missing
		for node in values:
			result = self.eval(node)
			if result is Missing:
				return Missing
			if isinstance(op, ast.And) and not result:
				return result
			if isinstance(op, ast.Or) and result:
				return result
		return result

	def _scopeCount(self, count: int) -> None:
		self.basis = count if self.basis is None else min(self.basis, count)

	def _minimum(self, node: ast.Call) -> float:
		for keyword in node.keywords:
			if keyword.arg in _HISTORY_KEYWORDS and isinstance(keyword.value, ast.Constant):
				try:
					return float(keyword.value.value)
				except (TypeError, ValueError):
					break
		return float(DEFAULT_MIN_SAMPLES)

	def _historyQuantiles(self, key: CategoryItem, scope: str, probs: Sequence[float]):
		"""``(count, values)`` from the resolver's history, in the key's unit."""
		method = getattr(self.resolver, 'quantiles', None)
		if method is None:
			raise ExpressionError(f'{self.text!r}: this value source cannot read history')
		try:
			result = method(key, scope, tuple(probs), self.now)
		except ExpressionError:
			raise
		except Exception as error:  # noqa: BLE001 - a history store failure is a bad value, not a crash
			raise ExpressionError(f'{self.text!r}: the history could not be read: {error}') from error
		if result is None:
			return 0, ()
		if hasattr(result, 'count') and hasattr(result, 'values'):
			return int(result.count), tuple(result.values)
		count, values = result
		return int(count), tuple(values)

	def _historyRank(self, key: CategoryItem, scope: str, value: Any):
		"""``(count, percentile)`` from the resolver's history for one current value."""
		method = getattr(self.resolver, 'rank', None)
		if method is None:
			raise ExpressionError(f'{self.text!r}: this value source cannot read history')
		try:
			result = method(key, scope, value, self.now)
		except ExpressionError:
			raise
		except Exception as error:  # noqa: BLE001 - a history store failure is a bad value, not a crash
			raise ExpressionError(f'{self.text!r}: the history could not be read: {error}') from error
		if result is None:
			return 0, None
		count, percentile = result
		return int(count), (None if percentile is None else float(percentile))

	@staticmethod
	def _difference(high: Any, low: Any, text: str) -> Any:
		try:
			return high - low
		except (TypeError, ValueError) as error:
			raise ExpressionError(f'{text!r}: {error}') from error

	def _historyCall(self, node: ast.Call) -> Any:
		"""A percentile, typical value, spread or anomaly from the key's own history."""
		name = node.func.id
		args = node.args
		key = self.placeholders[args[0].id]
		scope = _scopeOf(args[1])
		minimum = self._minimum(node)
		if name == 'basis':
			count, _ = self._historyQuantiles(key, scope, ())
			self._scopeCount(count)
			return count
		if name in ('percentile', 'anomaly'):
			current = self.eval(args[0])
			if current is Missing:
				count, _ = self._historyQuantiles(key, scope, ())
				self._scopeCount(count)
				return Missing
		if name == 'percentile':
			count, percentile = self._historyRank(key, scope, current)
			self._scopeCount(count)
			if count < minimum or percentile is None:
				return Missing
			return float(percentile)
		probs = {'typical': (50,), 'spread': (10, 90), 'p10': (10,), 'p90': (90,), 'anomaly': (50,)}[name]
		count, values = self._historyQuantiles(key, scope, probs)
		self._scopeCount(count)
		if count < minimum or len(values) < len(probs):
			return Missing
		if name == 'typical':
			return values[0]
		if name == 'p10':
			return values[0]
		if name == 'p90':
			return values[0]
		if name == 'anomaly':
			return self._difference(current, values[0], self.text)
		return self._difference(values[1], values[0], self.text)  # spread: p90 - p10

	def _aggregate(self, node: ast.Call) -> Any:
		"""``min``, ``max``, ``avg`` or ``count`` over values. A key at a place
		stands for every fresh reading there, and an old or empty one is left
		out; any other argument with no value makes the result ``Missing``.
		"""
		name = node.func.id
		stale = DEFAULT_STALE
		for keyword in node.keywords:
			if keyword.arg == 'stale':
				stale = abs(_durationOf(keyword.value, self.placeholders))
		values = []
		for arg in node.args:
			if _isPlaced(arg, self.placeholders):
				members = self._members(self.placeholders[arg.id], stale)
				self.counted += len(members)
				values.extend(members)
				continue
			value = self.eval(arg)
			if value is Missing:
				if name == 'count':
					continue
				return Missing
			values.append(value)
		if name == 'count':
			return len(values)
		if not values:
			return Missing
		match name:
			case 'min':
				return min(values)
			case 'max':
				return max(values)
		return _mean(values)

	def _convert(self, value: Any, unit: str) -> Any:
		"""``value`` in ``unit``: the energy of a power times a time, in kWh."""
		if value is Missing:
			return Missing
		if not _isMeasurement(value):
			raise ExpressionError(f'{self.text!r}: to() needs a measurement, not a plain number')
		target = type(measure(1, unit))
		if isinstance(value, wu.Temperature.Change) and issubclass(target, wu.Temperature):
			target = target.change  # a change converts in its own units: 10 °C is 18 °F
		elif _dimensionOf(target) != _dimensionOf(type(value)):
			raise ExpressionError(f'{self.text!r}: {unit} does not measure what the value does ({type(value).__name__})')
		try:
			return target(value)
		except (TypeError, ValueError) as e:
			raise ExpressionError(f'{self.text!r}: {e}') from e

	def _accumulate(self, name: str, points, end: datetime, gap: Optional[timedelta]) -> Any:
		"""`sum` and `event`: a rate series added up into an amount. Each reading covers the time to the next one
		(the last one to the end of the window), never more than `SUM_MAX_STEP`, so a rate of 2 mm/hr over an hour is 2 mm.

		`event` totals only the most recent rain event: readings above `EVENT_MEASURABLE_MM_HR`, joined while the dry
		stretch between them is shorter than `gap`. It is 0 when the lookback has no rain and Missing with no readings."""
		readings = sorted(((t, v) for t, v in points or () if v is not None), key=lambda p: p[0])
		if not readings:
			return Missing
		spans = []
		for i, (t, _) in enumerate(readings):
			nxt = readings[i + 1][0] if i + 1 < len(readings) else end
			step = nxt - t
			if i + 1 == len(readings) and i:
				step = min(step, t - readings[i - 1][0])  # the last reading covers what the one before did, not the wait for the next
			spans.append(min(max(step, timedelta(0)), SUM_MAX_STEP))
		amounts = [v * _asTime(span) for (_, v), span in zip(readings, spans)]
		if name == 'sum':
			return sum(amounts[1:], amounts[0])
		dry = wu.Precipitation.Hourly(wu.Length.Millimeter(EVENT_MEASURABLE_MM_HR))
		wet = [i for i, (_, v) in enumerate(readings) if v > dry]
		if not wet:
			return amounts[0] * 0 if name == 'event' else Missing
		first = last = wet[-1]
		for i in reversed(wet[:-1]):
			if readings[first][0] - (readings[i][0] + spans[i]) >= gap:
				break
			first = i
		began = readings[first][0]
		if name == 'event_age':
			return _lengthOfTime(max(end - began, timedelta(0)))  # `end` is now: the window ends there
		if name == 'event_length':
			# Still raining (the last wet reading covers up to now): to now; else to the end of the last wet reading.
			over = min(readings[last][0] + spans[last], end)
			return _lengthOfTime(max(over - began, timedelta(0)))
		return sum(amounts[first + 1:last + 1], amounts[first])

	def _call(self, node: ast.Call) -> Any:
		name = node.func.id
		args = node.args
		if name in _HISTORY_FUNCTIONS:
			return self._historyCall(node)
		if _isAtExpression(node, self.placeholders):
			when = self.now + _durationOf(args[1], self.placeholders)
			inner = _Evaluator(self.resolver, when, self.value, self.age, self.placeholders, self.text, asOf=when)
			result = inner.eval(args[0])
			self.counted += inner.counted
			if inner.basis is not None:
				self._scopeCount(inner.basis)
			return result
		if _isWindowCall(node, self.placeholders):
			key = self.placeholders[args[0].id]
			if name == 'at':
				offset = _durationOf(args[1], self.placeholders)
				return self._present(self.resolver.at(key, self.now + offset))
			start, end = _seriesWindow(node, self.placeholders).bounds(self.now)
			points = self.resolver.series(key, start, end)
			if name == 'sum' or name in _EVENT_FUNCTIONS:
				return self._accumulate(name, points, end, _durationOf(args[1], self.placeholders) if name in _EVENT_FUNCTIONS else None)
			values = [v for _, v in points or () if v is not None]
			if not values:
				return Missing
			match name:
				case 'min':
					return min(values)
				case 'max':
					return max(values)
				case 'avg':
					return _mean(values)
		if name in _AGGREGATES:
			return self._aggregate(node)
		if name in ('until', 'since'):
			return self._until(name, args[0])
		if name == 'next':
			rule = self.eval(args[0])
			if rule is Missing:
				return Missing
			return _nextOccurrence(self.now, _parseRule(rule, self.text))
		if name == 'reading_age':
			return self._readingAge(args[0])
		if name == 'to':
			return self._convert(self.eval(args[0]), _unitText(args[1]))
		values = [self.eval(arg) for arg in args]
		if any(v is Missing for v in values):
			return Missing
		match name:
			case 'abs':
				return abs(values[0])
			case 'sign':
				try:
					number = float(values[0])
				except (TypeError, ValueError) as e:
					raise ExpressionError(f'{self.text!r}: sign() needs a number') from e
				return 1.0 if number > 0 else -1.0 if number < 0 else 0.0
		raise ExpressionError(f'{self.text!r}: cannot call {name}()')

	def _until(self, name: str, node: ast.AST) -> Any:
		"""How long until (or since) a time: a key's reading, an ISO instant, or the result of ``next()``."""
		value = self.eval(node)
		if value is Missing:
			return Missing
		if isinstance(value, str):
			target = _parseInstant(value, self.text)
		elif hasattr(value, 'year') and hasattr(value, 'tzinfo'):
			# A real datetime or LevityDash's shim subclass of it (the two do not isinstance each other).
			target = value
		else:
			raise ExpressionError(f'{self.text!r}: {name}() needs a time, not {value!r}')
		moment = self.now.replace(microsecond=0)
		zone = self.now.tzinfo
		if target.tzinfo is None:
			target = target.replace(tzinfo=zone or localZone())
		elif moment.tzinfo is None:
			target = target.replace(tzinfo=None)
		span = _between(target, moment) if name == 'until' else _between(moment, target)
		return wu.Time.Second(span.total_seconds())

	def _readingAge(self, node: ast.AST) -> Any:
		"""How long ago a key was published, as a duration."""
		method = getattr(self.resolver, 'readingTime', None)
		if method is None:
			raise ExpressionError(f'{self.text!r}: this value source cannot read reading ages')
		key = self.placeholders[node.id]
		stamp = method(key)
		if stamp is None:
			return Missing
		if stamp.tzinfo is None:
			stamp = stamp.replace(tzinfo=self.now.tzinfo or localZone())
		elif self.now.tzinfo is None:
			stamp = stamp.replace(tzinfo=None)
		return _lengthOfTime(max(_between(self.now, stamp), timedelta(0)))
