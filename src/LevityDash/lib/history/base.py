"""What a history backend is: rows in, rows out. Nothing here knows about plugins, Qt or a database."""
import json
import logging
import math
from abc import ABC, abstractmethod
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone, tzinfo
from typing import Any, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

__all__ = [
	'Sample', 'Extent', 'HistoryBackend', 'Quantiles', 'Rank', 'numberOf', 'toTimestamp', 'fromTimestamp', 'zoneOf',
	 'BUCKETS', 'FUNCTIONS', 'SCOPES', 'SUM_MAX_STEP', 'bucketStart', 'bucketEnd', 'bucketSamples', 'aggregateRows',
	 'quantileRows', 'rankRows', 'percentile', 'percentileRank',
]

log = logging.getLogger('LevityDash.history')

#: Bucket lengths an aggregate can use: an hour, a calendar day or a Monday-start calendar week.
BUCKETS = ('1h', '1d', '1w')
#: How a bucket's samples are combined.
FUNCTIONS = ('sum', 'avg', 'min', 'max', 'count', 'last')
#: What a quantile query compares: all stored years near the date, this hour over N days, or this weekday and hour.
SCOPES = ('season', 'hour', 'weekday-hour')
#: The longest span one rate reading is taken to cover when summed, as in `docs/config/dashboard/expressions.md`.
SUM_MAX_STEP = 2 * 3600.0


def toTimestamp(when: datetime | float) -> float:
	"""Seconds since the epoch, UTC. A naive datetime is taken as UTC."""
	# Not isinstance: LevityDash's shims stand a subclass in for `datetime`, and a plain one is not an instance of it.
	if hasattr(when, 'timestamp'):
		if when.tzinfo is None:
			when = when.replace(tzinfo=timezone.utc)
		return when.timestamp()
	return float(when)


def fromTimestamp(ts: float) -> datetime:
	return datetime.fromtimestamp(ts, timezone.utc)


def numberOf(value: Any) -> Optional[float]:
	"""The number inside a JSON-safe value, for the aggregate queries: a plain number, or the `value` of an encoded measurement."""
	if isinstance(value, bool):
		return None
	if isinstance(value, (int, float)):
		return float(value) if value == value and abs(value) != float('inf') else None
	if isinstance(value, dict) and value.get('__type__') == 'measurement':
		return numberOf(value.get('value'))
	return None


def _jsonSafe(value: Any, depth: int = 0) -> Any:
	if depth > 32:
		return str(value)
	if isinstance(value, dict):
		return {(k if isinstance(k, str) else str(k)): _jsonSafe(v, depth + 1) for k, v in value.items()}
	if isinstance(value, (list, tuple, set, frozenset)):
		return [_jsonSafe(v, depth + 1) for v in value]
	return value


@dataclass(slots=True)
class Sample:
	"""One value of one key of one plugin.

	`stream` says what the row is: `log` (the realtime values a plugin recorded), `hourly`, `daily`, `minutely`
	(forecast and observation endpoints), `realtime` (a snapshot of the current values) or `raw` (a response body as
	fetched, `key` naming the endpoint). `ts` is when the value is *for*; `fetched` is when it was pulled.
	"""
	plugin: str
	stream: str
	key: str
	ts: float
	value: Any
	fetched: float = 0.0
	number: Optional[float] = field(default=None)

	def __post_init__(self):
		if self.number is None:
			self.number = numberOf(self.value)
		if not self.fetched:
			self.fetched = datetime.now(timezone.utc).timestamp()

	def encoded(self) -> str:
		"""The value as JSON text. Never raises: a dict keyed by something other than text (a `CategoryItem`, say) gets
		its keys as `str`, and a value JSON has no type for becomes its `str`."""
		try:
			return json.dumps(self.value, separators=(',', ':'))
		except (TypeError, ValueError):
			return json.dumps(_jsonSafe(self.value), separators=(',', ':'), default=str)


@dataclass(frozen=True, slots=True)
class Extent:
	"""The range of one key over a time span, as the graphs and the daily high and low need it."""
	count: int
	minimum: Optional[float]
	maximum: Optional[float]
	mean: Optional[float]


@dataclass(frozen=True, slots=True)
class Quantiles:
	"""The values of `key` at the requested percentiles in a scope, and how many samples the scope held.

	`values` is in the order the probabilities were asked for. When `count` is 0 `values` is empty: a caller decides
	whether too few samples is a missing answer.
	"""
	count: int
	values: Tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Rank:
	"""Where one value falls in a scope: its percentile (0 to 100) and how many samples the scope held.

	`percentile` is None when the scope held no samples. A caller decides whether too few samples is a missing
	answer.
	"""
	count: int
	percentile: Optional[float]


def zoneOf(tz: Any) -> tzinfo:
	"""A DST-aware zone for `tz`: an IANA name, a zoneinfo or pytz zone, or None for UTC."""
	if tz is None:
		return timezone.utc
	if isinstance(tz, tzinfo):
		name = getattr(tz, 'zone', None) or getattr(tz, 'key', None)
		if not isinstance(name, str):
			return tz
		try:
			return ZoneInfo(name)
		except Exception:  # noqa: BLE001 - a fixed zone (UTC) or a pytz zone with no IANA name
			return tz
	name = str(tz)
	try:
		return ZoneInfo(name)
	except Exception:  # noqa: BLE001
		raise ValueError(f'{tz!r} is not a time zone name')


def _checkBucket(bucket: str) -> None:
	if bucket not in BUCKETS:
		raise ValueError(f'bucket must be one of {", ".join(BUCKETS)}, not {bucket!r}')


def bucketStart(ts: float, bucket: str, tz: Any = None) -> Tuple[float, datetime]:
	"""`(start timestamp, start in tz)` of the bucket holding `ts`. Day and week edges are local midnights."""
	_checkBucket(bucket)
	zone = zoneOf(tz)
	local = datetime.fromtimestamp(ts, zone)
	if bucket == '1h':
		start = local.replace(minute=0, second=0, microsecond=0)
	elif bucket == '1d':
		start = local.replace(hour=0, minute=0, second=0, microsecond=0)
	else:
		day = local.date() - timedelta(days=local.weekday())
		start = datetime(day.year, day.month, day.day, tzinfo=zone)
	return start.timestamp(), start


def bucketEnd(start: datetime, bucket: str, tz: Any = None) -> Tuple[float, datetime]:
	"""`(end timestamp, end in tz)` of the bucket that begins at `start` (a local aware datetime in `tz`)."""
	_checkBucket(bucket)
	zone = zoneOf(tz)
	if bucket == '1h':
		# One real hour later: over a clock change that is the next local hour boundary, not a wall-clock step.
		end = (start.astimezone(timezone.utc) + timedelta(hours=1)).astimezone(zone)
		return end.timestamp(), end
	days = 1 if bucket == '1d' else 7
	day = start.date() + timedelta(days=days)
	end = datetime.combine(day, time.min, tzinfo=zone)
	return end.timestamp(), end


def bucketSamples(
	rows: Iterable[Tuple[float, Optional[float]]], bucket: str, start: float, end: float, tz: Any = None,
) -> List[Tuple[datetime, float, List[Tuple[float, Optional[float]]]]]:
	"""The rows in `[start, end)` grouped by bucket, oldest first.

	Each entry is `(bucket start in tz, effective end timestamp, rows)`. The effective end is the bucket's own end
	or `end` when the query stops inside the bucket, which is what the last rate reading is measured to. Empty
	buckets are left out, so a missing bucket is absent rather than 0.
	"""
	_checkBucket(bucket)
	zone = zoneOf(tz)
	slots: dict = {}
	for ts, number in rows:
		if not (start <= ts < end):
			continue
		key, startDt = bucketStart(ts, bucket, zone)
		slot = slots.get(key)
		if slot is None:
			slotEnd, _ = bucketEnd(startDt, bucket, zone)
			slot = slots[key] = [startDt, min(slotEnd, end), []]
		slot[2].append((ts, number))
	return [(slot[0], slot[1], slot[2]) for _, slot in sorted(slots.items())]


def _numeric(rows: Sequence[Tuple[float, Optional[float]]]) -> List[Tuple[float, float]]:
	out = []
	for ts, number in rows:
		if number is None or isinstance(number, bool):
			continue
		try:
			value = float(number)
		except (TypeError, ValueError):
			continue
		if math.isfinite(value):
			out.append((ts, value))
	out.sort(key=lambda pair: pair[0])
	return out


def _rateSpans(readings: Sequence[Tuple[float, float]], end: float) -> List[float]:
	"""How long each reading counts for, in seconds: to the next reading, the last to `end` or the gap before it,
	never more than `SUM_MAX_STEP`. The rule `sum()` uses in `docs/config/dashboard/expressions.md`."""
	spans = []
	n = len(readings)
	for i, (ts, _) in enumerate(readings):
		nxt = readings[i + 1][0] if i + 1 < n else end
		step = nxt - ts
		if i + 1 == n and i:
			step = min(step, ts - readings[i - 1][0])
		spans.append(min(max(step, 0.0), SUM_MAX_STEP))
	return spans


def aggregateRows(
	rows: Iterable[Tuple[float, Optional[float]]], bucket: str, fn: str, start: float, end: float, tz: Any = None,
	rate: bool = False,
) -> List[Tuple[datetime, float]]:
	"""Combine the numeric samples of `[start, end)` per bucket. `rate` makes `sum` add a per-hour rate as the time
	it covers, like the `sum()` rule; a missing bucket is not returned."""
	if fn not in FUNCTIONS:
		raise ValueError(f'fn must be one of {", ".join(FUNCTIONS)}, not {fn!r}')
	_checkBucket(bucket)
	out = []
	for startDt, bucketEndTs, samples in bucketSamples(rows, bucket, start, end, tz):
		if fn == 'count':
			out.append((startDt, len(samples)))
			continue
		values = _numeric(samples)
		if not values:
			continue
		if fn == 'sum':
			if rate:
				total = math.fsum(value * (span / 3600.0) for (_, value), span in zip(values, _rateSpans(values, bucketEndTs)))
			else:
				total = math.fsum(value for _, value in values)
			out.append((startDt, total))
		elif fn == 'avg':
			out.append((startDt, math.fsum(value for _, value in values) / len(values)))
		elif fn == 'min':
			out.append((startDt, min(value for _, value in values)))
		elif fn == 'max':
			out.append((startDt, max(value for _, value in values)))
		else:  # last
			out.append((startDt, values[-1][1]))
	return out


def _scopeFilter(scope: str, atTs: float, zone: tzinfo, days: float, weeks: float, seasonDays: float) -> Tuple[float, Any]:
	"""`(since timestamp, predicate(local datetime))` for a quantile scope."""
	if scope == 'season':
		# The same 15 days either side of the reference date in every stored year. Use a leap year so 2-29 exists.
		ref = datetime.fromtimestamp(atTs, zone).replace(year=2000)
		refOrdinal = ref.date().toordinal()

		def inSeason(local: datetime) -> bool:
			ordinal = local.replace(year=2000).date().toordinal()
			# The year 2000 has 366 days; the distance wraps across New Year.
			gap = abs(ordinal - refOrdinal)
			return min(gap, 366 - gap) <= seasonDays

		return 0.0, inSeason
	now = datetime.fromtimestamp(atTs, zone)
	if scope == 'hour':
		startDay = now.date() - timedelta(days=int(days))
		since = datetime.combine(startDay, time.min, tzinfo=zone).timestamp()

		def sameHour(local: datetime) -> bool:
			return local.hour == now.hour

		return since, sameHour
	if scope == 'weekday-hour':
		startDay = now.date() - timedelta(days=int(weeks) * 7)
		since = datetime.combine(startDay, time.min, tzinfo=zone).timestamp()

		def sameWeekdayHour(local: datetime) -> bool:
			return local.weekday() == now.weekday() and local.hour == now.hour

		return since, sameWeekdayHour
	raise ValueError(f'scope must be one of {", ".join(SCOPES)}, not {scope!r}')


def percentile(values: Sequence[float], prob: float) -> Optional[float]:
	"""Linear interpolation between the two nearest ranks (the usual R-7 / numpy definition)."""
	if not values:
		return None
	ordered = sorted(values)
	if len(ordered) == 1:
		return ordered[0]
	if not 0 <= prob <= 100:
		raise ValueError(f'a percentile must be between 0 and 100, not {prob!r}')
	rank = (prob / 100.0) * (len(ordered) - 1)
	low = math.floor(rank)
	high = math.ceil(rank)
	if low == high:
		return ordered[low]
	fraction = rank - low
	return ordered[low] + (ordered[high] - ordered[low]) * fraction


def percentileRank(values: Sequence[float], value: float) -> Optional[float]:
	"""Where `value` falls in `values`, 0 to 100: its interpolated position between the sorted samples.

	The inverse of `percentile`: a value sitting at the 90th percentile of the samples comes back near 90. A value
	equal to a sample uses the middle of a run of equal samples; a value at or below the smallest is 0, at or above
	the largest is 100.
	"""
	if not values:
		return None
	ordered = sorted(float(v) for v in values)
	value = float(value)
	if len(ordered) == 1:
		return 50.0 if value == ordered[0] else (0.0 if value < ordered[0] else 100.0)
	if value <= ordered[0]:
		return 0.0
	if value >= ordered[-1]:
		return 100.0
	low = bisect_left(ordered, value)
	if low < len(ordered) and ordered[low] == value:
		high = bisect_right(ordered, value) - 1
		position = (low + high) / 2.0
	else:
		below, above = ordered[low - 1], ordered[low]
		position = (low - 1) + (value - below) / (above - below)
	return max(0.0, min(100.0, position / (len(ordered) - 1) * 100.0))


def _scopeValues(
	rows: Iterable[Tuple[float, Optional[float]]], scope: str, atTs: float, zone: tzinfo, days: float, weeks: float,
	seasonDays: float,
) -> List[float]:
	"""The numeric samples of `rows` inside `scope` around `atTs` in `zone`."""
	if scope not in SCOPES:
		raise ValueError(f'scope must be one of {", ".join(SCOPES)}, not {scope!r}')
	since, predicate = _scopeFilter(scope, atTs, zone, days, weeks, seasonDays)
	values = []
	for ts, number in _numeric(rows):
		if ts < since or ts > atTs:
			continue
		if predicate(datetime.fromtimestamp(ts, zone)):
			values.append(number)
	return values


def quantileRows(rows: Iterable[Tuple[float, Optional[float]]], scope: str, probs, at: datetime | float | None = None,
		tz: Any = None, *, days: float = 30, weeks: float = 52, seasonDays: float = 15) -> Quantiles:
	"""Percentiles of `rows` (`(ts, number)`) in `scope` around `at` (default now), in `tz`."""
	if scope not in SCOPES:
		raise ValueError(f'scope must be one of {", ".join(SCOPES)}, not {scope!r}')
	zone = zoneOf(tz)
	atTs = datetime.now(timezone.utc).timestamp() if at is None else toTimestamp(at)
	probs = list(probs)
	for prob in probs:
		if isinstance(prob, bool) or not isinstance(prob, (int, float)) or not 0 <= float(prob) <= 100:
			raise ValueError(f'a percentile must be between 0 and 100, not {prob!r}')
	values = _scopeValues(rows, scope, atTs, zone, days, weeks, seasonDays)
	if not values:
		return Quantiles(0, ())
	return Quantiles(len(values), tuple(percentile(values, float(prob)) for prob in probs))


def rankRows(rows: Iterable[Tuple[float, Optional[float]]], scope: str, value: float,
		at: datetime | float | None = None, tz: Any = None, *, days: float = 30, weeks: float = 52,
		seasonDays: float = 15) -> Rank:
	"""Where `value` falls (0 to 100) among the numeric samples of `rows` in `scope` around `at`, in `tz`."""
	zone = zoneOf(tz)
	atTs = datetime.now(timezone.utc).timestamp() if at is None else toTimestamp(at)
	values = _scopeValues(rows, scope, atTs, zone, days, weeks, seasonDays)
	return Rank(len(values), percentileRank(values, value))


class HistoryBackend(ABC):
	"""A place samples are kept. Every method is safe to call from any thread and never raises: a backend that
	cannot do what was asked logs it (once, not per call) and returns an empty answer."""

	name: str = 'backend'

	@abstractmethod
	def write(self, samples: Iterable[Sample]) -> None:
		"""Keep `samples`. A row with the same plugin, stream, key and `ts` replaces the older one."""

	@abstractmethod
	def read(self, plugin: str, stream: str, since: datetime | float, until: datetime | float | None = None, key: str | None = None) -> List[Sample]:
		"""The samples of `plugin`'s `stream` with `since <= ts <= until`, oldest first; `key` narrows to one key."""

	@abstractmethod
	def extent(self, plugin: str, stream: str, key: str, since: datetime | float, until: datetime | float | None = None) -> Extent:
		"""Count, minimum, maximum and mean of the numbers of `key` over the span."""

	@abstractmethod
	def latest(self, plugin: str, stream: str, key: str | None = None) -> Optional[Sample]:
		"""The newest sample of the stream (of one key), or None."""

	@abstractmethod
	def prune(self, stream: str | None, before: datetime | float) -> None:
		"""Delete samples with `ts < before` (all streams when `stream` is None)."""

	def has(self, plugin: str, stream: str, key: str, since: datetime | float, until: datetime | float | None = None) -> bool:
		"""True when at least one sample of `key` on `stream` is in the span.

		The base says True (safe, more work); a backend overrides it with a cheap existence query so the plugin
		layer can use the pushed-down aggregate when only one stream holds a key.
		"""
		return True

	def values(self, plugin: str, stream: str, key: str, since: datetime | float, until: datetime | float | None = None) -> List[Tuple[float, Optional[float]]]:
		"""`(ts, number)` of `key`'s samples with `since <= ts <= until`, oldest first. A backend overrides this to

		read only the two columns the aggregate queries need, which keeps a year of one key cheap. Rows whose value
		is not a number keep `None` so `count` still sees them.
		"""
		return [(sample.ts, sample.number) for sample in self.read(plugin, stream, since, until, key)]

	def aggregate(
		self, plugin: str, stream: str, key: str, bucket: str, fn: str, start: datetime | float,
		end: datetime | float, tz: Any = None, rate: bool = False,
	) -> List[Tuple[datetime, float]]:
		"""`key` of `plugin`'s `stream` combined per `bucket` (`1h`, `1d`, `1w`) over `[start, end)`.

		`fn` is `sum`, `avg`, `min`, `max`, `count` or `last`; `tz` sets the calendar boundaries (daylight-saving days
		follow it). `rate=True` makes `sum` follow the rate rule of `docs/config/dashboard/expressions.md`: each
		reading counts for the time to the next, at most two hours, and a per-hour reading becomes its amount.
		Only buckets with samples are returned, oldest first, with the bucket start in `tz`. Never raises for a
		backend failure; an unreadable store gives `[]`.
		"""
		if fn not in FUNCTIONS:
			raise ValueError(f'fn must be one of {", ".join(FUNCTIONS)}, not {fn!r}')
		_checkBucket(bucket)
		zone = zoneOf(tz)
		startTs, endTs = toTimestamp(start), toTimestamp(end)
		if endTs <= startTs:
			return []
		try:
			rows = self.values(plugin, stream, key, startTs, endTs)
		except Exception:  # noqa: BLE001 - a backend failure is an empty answer
			log.exception(f'{plugin}: the history could not be aggregated')
			return []
		return aggregateRows(rows, bucket, fn, startTs, endTs, zone, rate=rate)

	def quantiles(
		self, plugin: str, stream: str, key: str, scope: str, probs: Sequence[float],
		at: datetime | float | None = None, tz: Any = None, *, days: float = 30, weeks: float = 52,
		seasonDays: float = 15,
	) -> Quantiles:
		"""Percentiles of `key`'s numeric samples in a scope around `at` (default now).

		`scope`: `season` is the same time of year (15 days either side of the date, in every stored year), `hour`
		is the same hour of day over the last `days` days, and `weekday-hour` is the same weekday and hour over the
		last `weeks` weeks. `tz` decides the local dates and hours. `count` says how many samples the scope held;
		with none, `values` is empty.
		"""
		if scope not in SCOPES:
			raise ValueError(f'scope must be one of {", ".join(SCOPES)}, not {scope!r}')
		atTs = datetime.now(timezone.utc).timestamp() if at is None else toTimestamp(at)
		zone = zoneOf(tz)
		try:
			rows = self.values(plugin, stream, key, 0.0, atTs)
		except Exception:  # noqa: BLE001 - a backend failure is an empty answer
			log.exception(f'{plugin}: the history could not be read for quantiles')
			return Quantiles(0, ())
		return quantileRows(rows, scope, probs, atTs, zone, days=days, weeks=weeks, seasonDays=seasonDays)

	def rank(
		self, plugin: str, stream: str, key: str, scope: str, value: float,
		at: datetime | float | None = None, tz: Any = None, *, days: float = 30, weeks: float = 52,
		seasonDays: float = 15,
	) -> Rank:
		"""Where `value` falls (0 to 100) among `key`'s numeric samples in a scope around `at` (default now).

		The scopes are those of `quantiles`. `count` says how many samples the scope held; with none, `percentile`
		is None.
		"""
		if scope not in SCOPES:
			raise ValueError(f'scope must be one of {", ".join(SCOPES)}, not {scope!r}')
		atTs = datetime.now(timezone.utc).timestamp() if at is None else toTimestamp(at)
		zone = zoneOf(tz)
		try:
			rows = self.values(plugin, stream, key, 0.0, atTs)
		except Exception:  # noqa: BLE001 - a backend failure is an empty answer
			log.exception(f'{plugin}: the history could not be read for a percentile')
			return Rank(0, None)
		return rankRows(rows, scope, value, atTs, zone, days=days, weeks=weeks, seasonDays=seasonDays)

	def flush(self, timeout: float = 5.0) -> None:
		"""Wait until everything written so far can be read back. Backends that write at once do nothing."""

	def close(self) -> None:
		"""Release the file or connection."""

	@property
	def healthy(self) -> bool:
		return True
