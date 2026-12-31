"""The maths behind `type: ambient`: mood from zones, expressions or percentiles, easing and caption words.

Qt-free, so the item and its tests share it. The style only gets a number from 0 (bad) to 1 (good) and
never sees the readings themselves.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.ui.ambient.tuning import RESTING_MOOD

__all__ = [
	'DEFAULT_SCALE', 'MoodError', 'MoodSpec', 'KeySpec', 'Reading', 'Snapshot', 'RESTING_MOOD', 'TAU', 'SPEED',
	'atom', 'number', 'clamp01', 'smoothstep', 'parseMood', 'parseZone', 'zoneScore', 'scoreZones',
	'combineScores', 'captionFor', 'bucket', 'approach', 'staleFade', 'ageText', 'restTarget',
]

#: Seconds for a mood change to get 63% of the way there; a full change takes a few minutes.
TAU = {'calm': 90.0, 'lively': 45.0, 'still': 120.0}
#: How fast a style's own motion runs, by `motion:`: calm is gentle, lively is a little busier, still is still.
SPEED = {'calm': 1.0, 'lively': 2.3, 'still': 0.0}
#: The theme scale moods are coloured with when a board writes none. Shipped by the default theme.
DEFAULT_SCALE = '$good-to-bad'
#: How far past a zone's edge a reading has to go for its score to reach 0, as a share of the zone's width.
ZONE_REACH = 0.5
_COMBINE = ('worst', 'mean')
_SOURCES = ('zones', 'percentile', 'expression')
_SCOPES = ('season', 'hour', 'weekday-hour')
_MOOD_KEYS = frozenset({'from', 'keys', 'zones', 'combine', 'scale', 'expression', 'expr', 'scope'})


class MoodError(ValueError):
	"""A `mood:` setting that cannot be read."""


@dataclass(frozen=True)
class KeySpec:
	"""One reading a mood is made from: its key or expression, its comfortable zone, and its caption word."""
	key: str
	zone: Optional[tuple[float, float]] = None
	title: str = ''


@dataclass(frozen=True)
class MoodSpec:
	"""What `mood:` asks for: where the number comes from, how several keys combine, and the colour scale."""
	source: str = 'zones'
	keys: tuple[KeySpec, ...] = ()
	combine: str = 'worst'
	expression: Optional[str] = None
	scope: str = 'hour'
	scale: Any = DEFAULT_SCALE


@dataclass(frozen=True)
class Reading:
	"""One pass over the readings: the target mood, what was missing, and why it is low."""
	mood: Optional[float] = None
	missing: tuple[KeySpec, ...] = ()
	causes: tuple[tuple[str, str, float], ...] = ()   # (title, 'low' | 'high', deficit), worst first

	@property
	def missingKeys(self) -> tuple[str, ...]:
		return tuple(spec.key for spec in self.missing)


@dataclass
class Snapshot:
	"""Everything the painter needs: the target, what is shown after easing, staleness and the caption."""
	mood: Optional[float] = None
	shown: float = RESTING_MOOD
	rest: float = 1.0
	restTarget: float = 1.0
	state: str = 'unknown'
	stale: bool = False
	staleAge: float = 0.0
	missing: tuple[str, ...] = ()
	caption: str = ''
	scores: dict = field(default_factory=dict)

	@property
	def good(self) -> bool:
		return self.state == 'good'


def number(value) -> Optional[float]:
	"""A float from whatever a key holds (a measurement, a number), or None; percentages read 0 to 100."""
	if value is None:
		return None
	try:
		result = float(value)
	except (TypeError, ValueError):
		return None
	if getattr(value, 'unit_symbol', None) == '%':
		result *= 100
	return None if math.isnan(result) else result


def clamp01(value: float) -> float:
	return 0.0 if value < 0.0 else 1.0 if value > 1.0 else float(value)


def smoothstep(low: float, high: float, x: float) -> float:
	t = clamp01((x - low) / (high - low)) if high != low else (0.0 if x < low else 1.0)
	return t * t * (3 - 2 * t)


def atom(key: str) -> str:
	"""The last part of a key, lower case, for a caption: `indoor.humidity.humidity` -> `humidity`."""
	text = str(key).partition('#')[0].rsplit('.', 1)[-1].replace('_', ' ').replace('-', ' ').strip()
	return text.lower() or str(key)


def _expression(name: str, text) -> str:
	value = str(text).strip()
	if not value:
		raise MoodError(f'mood {name} needs a key or an expression')
	try:
		Expression.parse(value)
	except ExpressionError as error:
		raise MoodError(f'mood {name}: {error}') from None
	return value


def parseZone(name: str, value) -> tuple[float, float]:
	"""A zone `[low, high]`, put in order."""
	if not isinstance(value, (list, tuple)) or len(value) != 2:
		raise MoodError(f'{name} must be [low, high], not {value!r}')
	low, high = number(value[0]), number(value[1])
	if low is None or high is None or isinstance(value[0], bool) or isinstance(value[1], bool):
		raise MoodError(f'{name} must be two numbers, not {value!r}')
	if low == high:
		raise MoodError(f'{name} low and high must differ')
	return (min(low, high), max(low, high))


def _scale(value):
	if value is None or value == '':
		return DEFAULT_SCALE
	if isinstance(value, str):
		text = value.strip()
		if not text:
			raise MoodError('mood scale needs a theme scale such as $good-to-bad')
		return text if text.startswith('$') else f'${text}'
	if isinstance(value, (dict, list, tuple)):
		return value
	raise MoodError(f'mood scale must be a theme scale or a mapping of stops, not {value!r}')


def parseMood(value) -> Optional[MoodSpec]:
	"""A `MoodSpec` from what a board wrote in `mood:`, or None when it wrote nothing."""
	if value is None:
		return None
	if isinstance(value, str):
		return MoodSpec(source='expression', expression=_expression('expression', value), scale=DEFAULT_SCALE)
	if not isinstance(value, dict):
		raise MoodError(f'mood must be a mapping or an expression, not {value!r}')
	unknown = sorted(set(map(str, value)) - _MOOD_KEYS)
	if unknown:
		raise MoodError(f'mood: unknown keys {unknown}; expected from, keys, zones, combine, scale, expression, scope')
	scale = _scale(value.get('scale'))
	combine = str(value.get('combine', 'worst')).strip().lower()
	if combine not in _COMBINE:
		raise MoodError(f'mood combine is worst or mean, not {value.get("combine")!r}')
	raw_keys = value.get('keys')
	source = value.get('from')
	if source is None:
		source = 'zones' if raw_keys is not None else 'expression'
	source = str(source).strip().lower()
	if source not in _SOURCES:
		raise MoodError(f'mood from is zones, percentile or expression, not {value.get("from")!r}')

	if source == 'expression':
		text = value.get('expression', value.get('expr'))
		if text is None or not str(text).strip():
			raise MoodError('mood from expression needs an expression: a key or expression returning 0 to 1')
		return MoodSpec(source='expression', combine=combine, expression=_expression('expression', text), scale=scale)

	if source == 'percentile':
		if not isinstance(raw_keys, (list, tuple)) or not raw_keys:
			raise MoodError('mood from percentile needs keys: a list of keys')
		specs = []
		for n, entry in enumerate(raw_keys):
			if isinstance(entry, str) and entry.strip():
				key, title = entry.strip(), ''
			elif isinstance(entry, dict) and isinstance(entry.get('key'), str) and entry['key'].strip():
				stray = sorted(set(map(str, entry)) - {'key', 'title'})
				if stray:
					raise MoodError(f'mood percentile key {n + 1}: unknown keys {stray}')
				key, title = entry['key'].strip(), str(entry.get('title') or '')
			else:
				raise MoodError(f'mood percentile key {n + 1} must be a key or {{key, title}}, not {entry!r}')
			specs.append(KeySpec(key, None, title or atom(key)))
		scope = str(value.get('scope', 'hour')).strip().lower()
		if scope not in _SCOPES:
			raise MoodError(f'mood percentile scope is season, hour or weekday-hour, not {value.get("scope")!r}')
		return MoodSpec(source='percentile', keys=tuple(specs), combine=combine, scope=scope, scale=scale)

	# zones
	if not isinstance(raw_keys, (list, tuple)) or not raw_keys:
		raise MoodError('mood from zones needs keys: a list of keys, each with a zone')
	zone_map = value.get('zones')
	if zone_map is not None and not isinstance(zone_map, dict):
		raise MoodError(f'mood zones must be a mapping of key: [low, high], not {zone_map!r}')
	zone_map = {str(k): parseZone(f'mood.zones[{k}]', v) for k, v in (zone_map or {}).items()}
	specs = []
	for n, entry in enumerate(raw_keys):
		if isinstance(entry, str) and entry.strip():
			key, title, zone = entry.strip(), '', zone_map.get(entry.strip())
		elif isinstance(entry, dict):
			stray = sorted(set(map(str, entry)) - {'key', 'zone', 'title'})
			if stray:
				raise MoodError(f'mood key {n + 1}: unknown keys {stray}')
			if not isinstance(entry.get('key'), str) or not entry['key'].strip():
				raise MoodError(f'mood key {n + 1} needs a key')
			key = entry['key'].strip()
			title = str(entry.get('title') or '')
			zone = parseZone(f'mood key {key}', entry['zone']) if entry.get('zone') is not None else zone_map.get(key)
		else:
			raise MoodError(f'mood key {n + 1} must be a key or {{key, zone, title}}, not {entry!r}')
		if zone is None:
			raise MoodError(f'mood key {key!r} has no zone; add zones: {{{key}: [low, high]}} or write it as {{key: {key!r}, zone: [low, high]}}')
		specs.append(KeySpec(key, zone, title or atom(key)))
	return MoodSpec(source='zones', keys=tuple(specs), combine=combine, scale=scale)


def zoneScore(value: float, zone: tuple[float, float], reach: float = ZONE_REACH) -> float:
	"""1 inside the zone, easing to 0 at `reach` of the zone's width past either edge."""
	low, high = zone
	if low <= value <= high:
		return 1.0
	width = max(high - low, 1e-9)
	distance = (low - value) if value < low else (value - high)
	span = max(width * reach, 1e-9)
	return 1.0 - smoothstep(0.0, 1.0, distance / span)


def combineScores(scores: Sequence[float], combine: str = 'worst') -> float:
	"""`worst` is the lowest key (one bad reading pulls the mood down); `mean` averages them."""
	if not scores:
		return RESTING_MOOD
	if combine == 'mean':
		return clamp01(sum(scores) / len(scores))
	return clamp01(min(scores))


def scoreZones(pairs: Sequence[tuple[KeySpec, Optional[float]]], combine: str = 'worst') -> Reading:
	"""Score keys that each have a comfortable zone. Any missing reading leaves the mood unknown."""
	missing: list[KeySpec] = []
	scores: dict[str, float] = {}
	causes: list[tuple[str, str, float]] = []
	for spec, value in pairs:
		if value is None or spec.zone is None:
			missing.append(spec)
			continue
		score = zoneScore(value, spec.zone)
		scores[spec.key] = score
		deficit = 1.0 - score
		if deficit > 1e-9:
			direction = 'high' if value > spec.zone[1] else 'low'
			causes.append((spec.title or atom(spec.key), direction, deficit))
	if missing:
		return Reading(mood=None, missing=tuple(missing), causes=tuple(sorted(causes, key=lambda c: -c[2])))
	causes.sort(key=lambda c: -c[2])
	return Reading(mood=combineScores([scores[spec.key] for spec, _ in pairs], combine), causes=tuple(causes))


def bucket(mood: Optional[float]) -> str:
	if mood is None:
		return 'unknown'
	if mood >= 0.66:
		return 'good'
	if mood >= 0.33:
		return 'mixed'
	return 'bad'


def ageText(seconds: float) -> str:
	seconds = max(0.0, float(seconds))
	if seconds < 90:
		return f'{int(seconds)}s'
	if seconds < 90 * 60:
		return f'{int(seconds / 60)}m'
	if seconds < 48 * 3600:
		return f'{int(seconds / 3600)}h'
	return f'{int(seconds / 86400)}d'


def captionFor(reading: Reading, stale: bool = False, staleAge: float = 0.0) -> str:
	"""Words for the up-close caption, strongest cause first; never a reading or a number of its unit."""
	if reading.mood is None:
		if len(reading.missing) > 1:
			return 'no data'
		if reading.missing:
			spec = reading.missing[0]
			return f'no {spec.title or atom(spec.key)}'
		return 'no data'
	if stale:
		return f'stale {ageText(staleAge)}'
	if reading.causes:
		title, direction, _ = reading.causes[0]
		return f'{title} {direction}'
	return ''


def approach(current: float, target: float, dt: float, motion: str = 'calm') -> float:
	"""Move `current` toward `target` the way a mood changes: a little each frame, over minutes."""
	if dt <= 0:
		return current
	tau = TAU.get(motion, TAU['calm'])
	if current == target:
		return target
	return target + (current - target) * math.exp(-dt / tau)


def staleFade(age: float, staleAfter: Optional[float]) -> float:
	"""0 while fresh, easing to 1 across the stale window once the reading is older than `staleAfter`."""
	if not staleAfter or staleAfter <= 0 or age <= staleAfter:
		return 0.0
	return smoothstep(0.0, 1.0, (age - staleAfter) / staleAfter)


def restTarget(mood: Optional[float], age: float, staleAfter: Optional[float], stale: bool = False) -> float:
	"""How much of the resting state to show: 1 with no data, eases across the stale window when stale, else 0."""
	if mood is None:
		return 1.0
	if stale:
		return staleFade(age, staleAfter)
	return 0.0
