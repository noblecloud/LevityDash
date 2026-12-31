"""Live text: `{key}` and `{expression}` fields inside a text item's words.

A `text` item can carry readings, times and durations in a sentence::

    Raining, easing {rain.stops:in}
    Dry until {rain.next_start:time}, then rain
    {percentile(environment.temperature.temperature, season):words} for the time of year

A field is `{source}` or `{source:format}`, where `source` is a key or a
value-source expression (the same syntax `when:` and `key:` take). The format
is one of:

    time           a timestamp as a local clock time: `4 pm`, `4:30 pm` or `16:30`
    ago            a time ago: `20 min ago`; a future time reads `in 20 min`
    in             in a time: `in 20 min`; a past time reads `now`
    rounded        the number rounded to a whole number (`61.5` -> `62`)
    unit           the reading with the unit its key gives (`61.5°`, `45%`)
    words          a percentile (0 to 100) as usual-range words: `warmer than usual`
    and            a list joined as words: `a, b and c`
    plural(one, many)
                   `one` when the number is 1, else `many`

Twelve- or twenty-four-hour clock times come from the locale (`%p` / `%I` in
its time format); pass `hour12=` to force one. Keys with no value yet, a
missing input or a value that cannot take the format leave the whole template
unresolved (`None`), so the item can skip the clause instead of printing
`None`, `nan` or a brace. `{{` and `}}` write literal braces.

Qt-free: the text item binds live values around this module, and tests call
`Template.render` directly.
"""
from __future__ import annotations

import locale
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from numbers import Real
from typing import Any, Callable, Mapping, Optional, Tuple
from zoneinfo import ZoneInfo

import unitcorn as wu

__all__ = ['Field', 'Template', 'format_field', 'format_time', 'usualWords', 'uses_twelve_hour', 'twelve_hour_format']

_MISSING = object()

#: Format names that take no arguments.
_FORMATS = frozenset({'time', 'ago', 'in', 'rounded', 'unit', 'and'})
#: Format names that take arguments in parentheses.
_ARG_FORMATS = frozenset({'plural'})
_NAME = re.compile(r'^[A-Za-z][\w-]*$')


@dataclass(frozen=True)
class Field:
	"""One `{source}` or `{source:format}` field."""
	source: str
	format: Optional[str] = None
	args: Tuple[str, ...] = ()
	raw: str = ''


# -- parsing --------------------------------------------------------------------

def _split_args(text: str) -> Tuple[str, ...]:
	"""Top-level comma-separated arguments; quoted commas and brackets stay together."""
	args, current, depth, quote = [], [], 0, None
	for ch in text:
		if quote:
			current.append(ch)
			if ch == quote:
				quote = None
			continue
		if ch in ('"', "'"):
			quote = ch
			current.append(ch)
		elif ch in '([{':
			depth += 1
			current.append(ch)
		elif ch in ')]}':
			depth = max(0, depth - 1)
			current.append(ch)
		elif ch == ',' and depth == 0:
			args.append(''.join(current).strip())
			current = []
		else:
			current.append(ch)
	if current or args:
		args.append(''.join(current).strip())
	return tuple(args)


def _unquote(text: str) -> str:
	text = text.strip()
	if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
		return text[1:-1]
	return text


def _parse_format(suffix: str) -> Optional[Tuple[str, Tuple[str, ...]]]:
	suffix = suffix.strip()
	if not suffix:
		return None
	match = re.fullmatch(r'([A-Za-z][\w-]*)(?:\((.*)\))?', suffix, re.S)
	if match is None:
		return None
	name, args = match.group(1), match.group(2)
	if name in _FORMATS:
		if args is not None:
			return None
		return name, ()
	if name in _ARG_FORMATS or name == 'words':
		if args is None:
			return (name, ()) if name == 'words' else None
		if not args.strip():
			return (name, ()) if name == 'words' else None
		parts = _split_args(args)
		if name == 'plural' and len(parts) not in (2, 3):
			return None
		if name == 'plural' and any(not p for p in parts):
			return None
		if name == 'words' and len(parts) > 3:
			return None
		return name, parts
	return None


def _last_top_level_colon(text: str) -> Optional[int]:
	depth, quote, found = 0, None, None
	for index, ch in enumerate(text):
		if quote:
			if ch == quote:
				quote = None
			continue
		if ch in ('"', "'"):
			quote = ch
		elif ch in '([{':
			depth += 1
		elif ch in ')]}':
			depth = max(0, depth - 1)
		elif ch == ':' and depth == 0:
			found = index
	return found


def _parse_field(content: str) -> Optional[Field]:
	content = content.strip()
	if not content:
		return None
	colon = _last_top_level_colon(content)
	if colon is not None:
		source = content[:colon].strip()
		parsed = _parse_format(content[colon + 1:])
		if parsed is not None and source:
			name, args = parsed
			return Field(source, name, args, content)
	return Field(content, None, (), content)


def _parts(text: str):
	parts, buffer = [], []
	i, n = 0, len(text)
	while i < n:
		ch = text[i]
		if ch == '{' and i + 1 < n and text[i + 1] == '{':
			buffer.append('{')
			i += 2
			continue
		if ch == '}' and i + 1 < n and text[i + 1] == '}':
			buffer.append('}')
			i += 2
			continue
		if ch == '{':
			end = text.find('}', i + 1)
			if end == -1:
				buffer.append(ch)
				i += 1
				continue
			content = text[i + 1:end]
			if '{' in content:
				buffer.append(ch)
				i += 1
				continue
			field = _parse_field(content)
			if field is None:
				buffer.append(text[i:end + 1])
				i = end + 1
				continue
			if buffer:
				parts.append(''.join(buffer))
				buffer = []
			parts.append(field)
			i = end + 1
			continue
		buffer.append(ch)
		i += 1
	if buffer:
		parts.append(''.join(buffer))
	return tuple(parts)


class Template:
	"""A text with live `{...}` fields, parsed once."""

	def __init__(self, text: str):
		self.text = text
		self.parts = _parts(text)

	@classmethod
	def parse(cls, text: str) -> 'Template':
		return cls(text)

	@property
	def has_fields(self) -> bool:
		return any(isinstance(part, Field) for part in self.parts)

	@property
	def fields(self) -> Tuple[Field, ...]:
		return tuple(part for part in self.parts if isinstance(part, Field))

	@property
	def sources(self) -> Tuple[str, ...]:
		"""The source text of every field, in order, without repeats."""
		seen = []
		for field in self.fields:
			if field.source not in seen:
				seen.append(field.source)
		return tuple(seen)

	def render(self, resolve: Callable[[str], Any], now: Optional[datetime] = None, zone: Any = None,
			hour12: Optional[bool] = None, stamp: Optional[Callable[[str], Optional[datetime]]] = None) -> Optional[str]:
		"""The words with every field filled, or None when any field has no value to give."""
		if now is None:
			now = datetime.now().astimezone()
		out = []
		for part in self.parts:
			if isinstance(part, str):
				out.append(part)
				continue
			try:
				value = resolve(part.source)
			except Exception:
				return None
			if _is_missing(value):
				return None
			try:
				text = format_field(part, value, now=now, zone=zone, hour12=hour12,
					stamp=(stamp(part.source) if stamp is not None else None))
			except (TypeError, ValueError, OverflowError, ZeroDivisionError):
				return None
			if text is None:
				return None
			out.append(text)
		return ''.join(out)


def _is_missing(value: Any) -> bool:
	if value is None or value is _MISSING:
		return True
	# The expression Missing sentinel and qolkit's Unset, without importing them at parse time.
	typeName = type(value).__name__
	if typeName in ('_MissingType', '_UnsetType', 'NoValueType'):
		return True
	if isinstance(value, float) and math.isnan(value):
		return True
	return False


# -- formatting -----------------------------------------------------------------

def _round_half_up(number: float) -> int:
	return int(math.floor(abs(number) + 0.5)) * (1 if number >= 0 else -1)


def _number_text(number: float) -> str:
	if isinstance(number, bool):
		return str(number)
	value = float(number)
	if value.is_integer():
		return str(int(value))
	text = f'{value:.2f}'.rstrip('0').rstrip('.')
	return text or '0'


def _is_measurement(value: Any) -> bool:
	return isinstance(value, wu.Measurement)


def _measurement_text(value: Any) -> str:
	"""The measurement as its own key formats it, unit included where the unit has one."""
	return str(value).strip()


def _is_datetime(value: Any) -> bool:
	# LevityDash's datetime is a shim subclass, which is not isinstance() of the stdlib class.
	return hasattr(value, 'year') and hasattr(value, 'month') and hasattr(value, 'tzinfo') and hasattr(value, 'hour')


def _is_duration(value: Any) -> bool:
	return isinstance(value, timedelta) or isinstance(value, wu.Time)


def _local_zone():
	try:
		return datetime.now().astimezone().tzinfo
	except Exception:
		return None


def _resolve_zone(zone: Any):
	if zone is None:
		return _local_zone()
	if isinstance(zone, str):
		return ZoneInfo(zone)
	return zone


def _clock(dt: datetime, now: datetime, zone: Any):
	"""`dt` and `now` in the same zone, ready to compare and format."""
	target = _resolve_zone(zone)
	if target is None:
		target = now.tzinfo if now.tzinfo is not None else dt.tzinfo
	if target is not None:
		if dt.tzinfo is not None:
			dt = dt.astimezone(target)
		else:
			dt = dt.replace(tzinfo=target)
		if now.tzinfo is not None:
			now = now.astimezone(target)
		else:
			now = now.replace(tzinfo=target)
	elif dt.tzinfo is not None and now.tzinfo is not None:
		now = now.astimezone(dt.tzinfo)
	return dt, now


def _from_epoch(value: Any, now: datetime, zone: Any) -> Optional[datetime]:
	"""A plain number in a time format is epoch seconds."""
	if _is_measurement(value) or isinstance(value, bool) or not isinstance(value, Real):
		return None
	try:
		target = _resolve_zone(zone) or (now.tzinfo if now.tzinfo is not None else _local_zone())
		return datetime.fromtimestamp(float(value), tz=target)
	except (OverflowError, OSError, ValueError):
		return None


def _time_format() -> str:
	"""The locale's time format (`T_FMT`), or an empty string."""
	try:
		if hasattr(locale, 'nl_langinfo') and hasattr(locale, 'T_FMT'):
			return locale.nl_langinfo(locale.T_FMT) or ''
	except Exception:
		pass
	return ''


def uses_twelve_hour(fmt: Optional[str] = None) -> bool:
	"""Whether the clock is written 12-hour style: `%p` or `%I` in the locale's time format."""
	format_ = _time_format() if fmt is None else fmt
	if '%p' in format_ or '%I' in format_ or '%r' in format_:
		return True
	if '%H' in format_ or '%k' in format_:
		return False
	# A platform without nl_langinfo: let strftime write a sample and look for AM/PM.
	try:
		sample = datetime.now().strftime('%X')
	except Exception:
		return False
	return any(mark in sample for mark in ('AM', 'PM', 'am', 'pm'))


def twelve_hour_format() -> bool:
	return uses_twelve_hour()


def format_time(value: datetime, now: Optional[datetime] = None, zone: Any = None, hour12: Optional[bool] = None) -> str:
	"""A timestamp as a clock time in the locale's or the given clock style."""
	if now is None:
		now = datetime.now().astimezone()
	dt, _ = _clock(value, now, zone)
	return _time_text(dt, uses_twelve_hour() if hour12 is None else hour12)


def _time_text(dt: datetime, hour12: bool) -> str:
	if hour12:
		hour = dt.hour % 12 or 12
		minutes = f':{dt.minute:02d}' if dt.minute else ''
		return f'{hour}{minutes} {"am" if dt.hour < 12 else "pm"}'
	return f'{dt.hour:02d}:{dt.minute:02d}'


def _span_text(seconds: float) -> str:
	seconds = abs(seconds)
	if seconds < 1:
		return 'now'
	if seconds < 59.5:
		return f'{max(1, _round_half_up(seconds))} sec'
	if seconds < 3570:
		return f'{max(1, _round_half_up(seconds / 60))} min'
	if seconds < 86340:
		return f'{max(1, _round_half_up(seconds / 3600))} hr'
	days = max(1, _round_half_up(seconds / 86400))
	return f'{days} {"day" if days == 1 else "days"}'


def _duration_seconds(value: Any) -> float:
	if isinstance(value, timedelta):
		return value.total_seconds()
	try:
		return float(value)
	except (TypeError, ValueError):
		return math.nan


def _words(value: Any, args: Tuple[str, ...]) -> Optional[str]:
	if isinstance(value, bool) or not isinstance(value, Real):
		return None
	number = float(value)
	if not math.isfinite(number):
		return None
	options = [_unquote(arg) for arg in args]
	higher = options[0] if len(options) > 0 else 'warmer'
	lower = options[1] if len(options) > 1 else 'cooler'
	usual = options[2] if len(options) > 2 else 'usual'
	return usualWords(number, higher=higher, lower=lower, usual=usual)


def usualWords(percentile: Optional[float], higher: str = 'warmer', lower: str = 'cooler', usual: str = 'usual') -> str:
	"""The expression language's usual-range words (task 56), imported only when a `:words` field needs them."""
	from LevityDash.lib.plugins.expressions import usualWords as words
	return words(percentile, higher=higher, lower=lower, usual=usual)


def _list_text(value: Any) -> Optional[str]:
	if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple, set, frozenset)):
		return None
	items = [_default_text(item) for item in value if not _is_missing(item)]
	items = [item for item in items if item]
	if not items:
		return None
	if len(items) == 1:
		return items[0]
	if len(items) == 2:
		return f'{items[0]} and {items[1]}'
	return ', '.join(items[:-1]) + f' and {items[-1]}'


def _default_text(value: Any) -> Optional[str]:
	if _is_missing(value):
		return None
	if _is_datetime(value):
		return _time_text(value, uses_twelve_hour())
	if _is_duration(value):
		return _span_text(_duration_seconds(value))
	if _is_measurement(value):
		return _measurement_text(value)
	if isinstance(value, bool):
		return str(value)
	if isinstance(value, Real):
		number = float(value)
		if not math.isfinite(number):
			return None
		return _number_text(number)
	return str(value)


def format_field(field: Field, value: Any, now: Optional[datetime] = None, zone: Any = None,
		hour12: Optional[bool] = None, stamp: Optional[datetime] = None) -> Optional[str]:
	"""`value` in `field`'s format; None when the value cannot take it."""
	if now is None:
		now = datetime.now().astimezone()
	name = field.format
	if name is None:
		if _is_datetime(value):
			dt, _ = _clock(value, now, zone)
			return _time_text(dt, uses_twelve_hour() if hour12 is None else hour12)
		return _default_text(value)
	if name == 'time':
		dt = value if _is_datetime(value) else _from_epoch(value, now, zone)
		if dt is None:
			return None
		dt, _ = _clock(dt, now, zone)
		return _time_text(dt, uses_twelve_hour() if hour12 is None else hour12)
	if name in ('ago', 'in'):
		if _is_datetime(value):
			dt, current = _clock(value, now, zone)
			seconds = (dt - current).total_seconds()
		elif _is_duration(value):
			seconds = _duration_seconds(value)
			if math.isnan(seconds):
				return None
			seconds = abs(seconds)
			if name == 'in':
				return 'now' if seconds < 1 else f'in {_span_text(seconds)}'
			return 'now' if seconds < 1 else f'{_span_text(seconds)} ago'
		else:
			number = _from_epoch(value, now, zone)
			if number is None:
				return None
			dt, current = _clock(number, now, zone)
			seconds = (dt - current).total_seconds()
		if name == 'in':
			return 'now' if seconds <= 0 else f'in {_span_text(seconds)}'
		if seconds >= 0:
			return f'in {_span_text(seconds)}' if seconds >= 1 else 'now'
		return f'{_span_text(-seconds)} ago' if -seconds >= 1 else 'now'
	if name == 'rounded':
		if isinstance(value, bool):
			return None
		if _is_measurement(value):
			rounded = _round_half_up(float(value))
			try:
				unit = getattr(value, 'unit_symbol', '') or ''
			except Exception:
				unit = ''
			return f'{rounded}{unit}' if unit else str(rounded)
		if isinstance(value, Real):
			number = float(value)
			if not math.isfinite(number):
				return None
			return str(_round_half_up(number))
		return None
	if name == 'unit':
		if _is_measurement(value):
			return _measurement_text(value)
		if isinstance(value, bool):
			return None
		if isinstance(value, Real):
			number = float(value)
			if not math.isfinite(number):
				return None
			return _number_text(number)
		return None
	if name == 'words':
		return _words(value, field.args)
	if name == 'and':
		return _list_text(value)
	if name == 'plural':
		if isinstance(value, bool) or not isinstance(value, Real):
			return None
		number = float(value)
		if not math.isfinite(number):
			return None
		options = [_unquote(arg) for arg in field.args]
		if number == 0 and len(options) >= 3:
			return options[2]
		return options[0] if number == 1 else options[1]
	return None
