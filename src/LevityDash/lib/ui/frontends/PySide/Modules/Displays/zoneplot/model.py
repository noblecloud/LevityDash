"""The maths behind `type: zone-plot`: axes, zones, resampling, state and ETA.

Qt-free, so the item and the tests share it. Times are epoch seconds inside this module; the
caller passes datetimes or numbers and gets plain floats back.
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence, Tuple

from LevityDash.lib.plugins.expressions import Expression, ExpressionError

__all__ = [
	'AxisSpec', 'Shape', 'TrailSpec', 'NEAR', 'AxisError',
	'parseAxis', 'parseShape', 'parseTrail', 'axisZone', 'comfortRange', 'convertComfort',
	'axisRange', 'resampleTrail', 'zoneState', 'pointInPolygon', 'etaSeconds', 'velocity',
	'formatValue', 'formatEta', 'niceTicks', 'seconds', 'number',
]

#: How close to the zone's edge a point has to be to count as `near` (amber rather than green).
NEAR = 0.15


class AxisError(ValueError):
	"""A `zone-plot` setting that cannot be read."""


def number(value) -> Optional[float]:
	if value is None:
		return None
	try:
		result = float(value)
	except (TypeError, ValueError):
		return None
	return None if math.isnan(result) else result


def seconds(value) -> float:
	"""A moment as epoch seconds (a datetime, or already a number)."""
	if hasattr(value, 'timestamp'):
		return float(value.timestamp())
	return float(value)


def _flag(value) -> bool:
	if isinstance(value, str):
		return value.strip().lower() in ('1', 'true', 'yes', 'on')
	return bool(value)


# -- settings ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class AxisSpec:
	"""One axis of the plot: the key, its scale, the happy zone, and how it is named."""
	key: str
	low: Optional[float] = None
	high: Optional[float] = None
	zone: Optional[object] = None  # None | 'comfort' | (float|str, float|str)
	title: str = ''
	decimals: Optional[int] = None


@dataclass(frozen=True)
class Shape:
	kind: str = 'rect'  # rect | ellipse | custom
	points: Tuple[Tuple[float, float], ...] = ()


@dataclass(frozen=True)
class TrailSpec:
	hours: float = 12.0
	fade: bool = True
	enabled: bool = True


def _expression(name: str, text) -> str:
	value = str(text).strip()
	if not value:
		raise AxisError(f'{name} needs a key or an expression')
	try:
		Expression.parse(value)
	except ExpressionError as error:
		raise AxisError(f'{name}: {error}') from None
	return value


def _limits(name: str, value) -> tuple[float, float]:
	if not isinstance(value, (list, tuple)) or len(value) != 2:
		raise AxisError(f'{name}.range must be [low, high]')
	low, high = number(value[0]), number(value[1])
	if low is None or high is None:
		raise AxisError(f'{name}.range must be two numbers')
	if low == high:
		raise AxisError(f'{name}.range low and high must differ')
	return (min(low, high), max(low, high))


def parseZone(name: str, value) -> Optional[object]:
	if value is None:
		return None
	if isinstance(value, str):
		text = value.strip().lower()
		if text in ('comfort', '$comfort', '[comfort]'):
			return 'comfort'
		raise AxisError(f'{name}.zone must be [low, high], `comfort`, or a list of two expressions')
	if not isinstance(value, (list, tuple)) or len(value) != 2:
		raise AxisError(f'{name}.zone must be [low, high], `comfort`, or a list of two expressions')
	parts = []
	for item in value:
		numeric = number(item) if not isinstance(item, bool) else None
		if numeric is not None:
			parts.append(numeric)
		elif isinstance(item, str) and item.strip():
			parts.append(_expression(f'{name}.zone', item))
		else:
			raise AxisError(f'{name}.zone must be two numbers or expressions')
	if all(isinstance(part, float) for part in parts):
		if parts[0] >= parts[1]:
			raise AxisError(f'{name}.zone low must be below high')
		return (parts[0], parts[1])
	return tuple(parts)


def _title(key: str) -> str:
	text = key.partition('#')[0]
	atom = text.split('.')[-1]
	if len(atom) > 1 and atom.replace('_', '').isalnum():
		return atom[:1].upper() + atom[1:]
	return atom or key


def parseAxis(name: str, value) -> Optional[AxisSpec]:
	if value is None:
		return None
	if not isinstance(value, dict):
		raise AxisError(f'{name} must be a mapping with key, range and zone')
	if not value:
		return None
	key = value.get('key')
	if key is None or str(key).strip() == '':
		raise AxisError(f'{name}.key is required')
	key = _expression(f'{name}.key', key)
	low = high = None
	if value.get('range') is not None:
		low, high = _limits(name, value['range'])
	zone = parseZone(name, value.get('zone'))
	title = value.get('title')
	title = _title(key) if title in (None, '') else str(title)
	decimals = value.get('decimals')
	if decimals is not None:
		try:
			decimals = int(decimals)
		except (TypeError, ValueError):
			raise AxisError(f'{name}.decimals must be a whole number') from None
		if not 0 <= decimals <= 6:
			raise AxisError(f'{name}.decimals must be 0 to 6')
	return AxisSpec(key=key, low=low, high=high, zone=zone, title=title, decimals=decimals)


def parseShape(value) -> Shape:
	if value is None or value == '':
		return Shape('rect')
	if isinstance(value, str):
		name = value.strip().lower()
		if name in ('rect', 'rectangle'):
			return Shape('rect')
		if name == 'ellipse':
			return Shape('ellipse')
		if name == 'custom':
			raise AxisError('shape `custom` needs a list of [x, y] points')
		raise AxisError(f'shape must be rect, ellipse or a list of [x, y] points, not {value!r}')
	if isinstance(value, (list, tuple)):
		return _points(value)
	if isinstance(value, dict):
		if 'points' in value:
			return _points(value['points'])
		if 'custom' in value:
			return _points(value['custom'])
		kind = str(value.get('type', 'rect')).strip().lower()
		return parseShape(kind)
	raise AxisError(f'shape must be rect, ellipse or a list of [x, y] points, not {value!r}')


def _points(value) -> Shape:
	if not isinstance(value, (list, tuple)) or len(value) < 3:
		raise AxisError('a custom shape needs at least three [x, y] points')
	points = []
	for pair in value:
		if not isinstance(pair, (list, tuple)) or len(pair) != 2:
			raise AxisError('a custom shape point must be [x, y]')
		x, y = number(pair[0]), number(pair[1])
		if x is None or y is None:
			raise AxisError('a custom shape point must be [x, y]')
		points.append((x, y))
	return Shape('custom', tuple(points))


def _hours(value) -> float:
	if isinstance(value, bool) or value is None:
		raise AxisError('trail.hours must be a positive number of hours')
	if isinstance(value, (int, float)):
		hours = float(value)
	else:
		text = str(value).strip().lower()
		unit = text[-1] if text and text[-1].isalpha() else 'h'
		try:
			numeric = float(text[:-1] if text and text[-1].isalpha() else text)
		except ValueError:
			raise AxisError(f'trail.hours is not a duration: {value!r}') from None
		hours = numeric / 60 if unit == 'm' else numeric / 3600 if unit == 's' else numeric
	if not 0 < hours <= 24 * 60:
		raise AxisError('trail.hours must be greater than 0 and at most 1440')
	return hours


def parseTrail(value) -> TrailSpec:
	if value is None:
		return TrailSpec()
	if isinstance(value, bool):
		return TrailSpec() if value else TrailSpec(0.0, False, False)
	if isinstance(value, (int, float, str)):
		return TrailSpec(_hours(value), True)
	if isinstance(value, dict):
		if not value:
			return TrailSpec()
		hours = _hours(value.get('hours', 12))
		return TrailSpec(hours, _flag(value.get('fade', True)))
	raise AxisError(f'trail must be true/false or a mapping with hours and fade, not {value!r}')


# -- zones ------------------------------------------------------------------------------------

def comfortRange(low: float, high: float, unit: str = '') -> tuple[float, float]:
	"""``[Comfort]`` (Celsius) in the axis' unit, when it is a temperature."""
	unit = str(unit or '').strip()
	try:
		if unit in ('°F', 'F', 'f', 'fahrenheit', 'Fahrenheit'):
			from unitcorn.temperature import Temperature
			return float(Temperature.Fahrenheit(Temperature.Celsius(low))), float(Temperature.Fahrenheit(Temperature.Celsius(high)))
		if unit in ('K', 'kelvin', 'Kelvin'):
			from unitcorn.temperature import Temperature
			return float(Temperature.Kelvin(Temperature.Celsius(low))), float(Temperature.Kelvin(Temperature.Celsius(high)))
	except Exception:  # noqa: BLE001 - no unitcorn or odd unit: stay in C
		pass
	return float(low), float(high)


def axisZone(axis: AxisSpec, unit: str = '', values: Optional[dict] = None) -> Optional[tuple[float, float]]:
	"""The axis' zone as ``(low, high)`` in the axis' own units, or None."""
	zone = axis.zone
	if zone is None:
		return None
	if zone == 'comfort':
		from LevityDash.lib.ui.colors import comfort
		low, high = comfort.configured()
		if not unit:
			try:
				from LevityDash.lib.config import userConfig
				unit = userConfig.get('Units', 'temperature', fallback='C') or 'C'
			except Exception:  # noqa: BLE001 - no config yet: Celsius
				unit = ''
		return comfortRange(low, high, unit)
	if isinstance(zone, (list, tuple)) and len(zone) == 2:
		values = values or {}
		resolved = []
		for i, part in enumerate(zone):
			if isinstance(part, str):
				part = number(values.get((axis.key, i)))
				if part is None:
					return None
			resolved.append(float(part))
		low, high = sorted(resolved)
		if low == high:
			return None
		return (low, high)
	return None


def axisRange(axis: AxisSpec, trail: Sequence[Tuple[float, float, float]], index: int, zone: Optional[tuple], current: Optional[float]) -> tuple[float, float]:
	"""The axis' scale: its `range:`, or a padded fit around the trail, zone and current value."""
	if axis.low is not None and axis.high is not None:
		return (axis.low, axis.high)
	seen = [point[index + 1] for point in trail]
	if current is not None:
		seen.append(current)
	if zone is not None:
		seen.extend(zone)
	if not seen:
		return (0.0, 1.0)
	low, high = min(seen), max(seen)
	if low == high:
		pad = abs(low) * 0.1 or 1.0
		return (low - pad, high + pad)
	pad = (high - low) * 0.12
	return (low - pad, high + pad)


# -- the trail ---------------------------------------------------------------------------------

def _medianStep(times: Sequence[float]) -> Optional[float]:
	gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
	if not gaps:
		return None
	return gaps[len(gaps) // 2]


def _interp(times: Sequence[float], values: Sequence[float], when: float) -> Optional[float]:
	if not times or when < times[0] or when > times[-1]:
		return None
	i = bisect_left(times, when)
	if i < len(times) and abs(times[i] - when) < 1e-6:
		return values[i]
	if i == 0:
		return values[0] if abs(times[0] - when) < 1e-6 else None
	lo, hi = i - 1, i
	if hi >= len(times):
		return values[-1] if abs(times[-1] - when) < 1e-6 else None
	span = times[hi] - times[lo]
	if span <= 0:
		return values[hi]
	share = (when - times[lo]) / span
	return values[lo] + (values[hi] - values[lo]) * share


def _clean(series) -> tuple[list, list]:
	pairs = sorted(((seconds(t), number(v)) for t, v in zip(series.times, series.values) if number(v) is not None), key=lambda pair: pair[0])
	return [p[0] for p in pairs], [p[1] for p in pairs]


def resampleTrail(x, y, now: float, hours: float) -> list[tuple[float, float, float]]:
	"""Both keys' history on the slower key's grid within the last `hours`, up to `now`."""
	start, end = now - hours * 3600, now
	xt, xv = _clean(x)
	yt, yv = _clean(y)
	kept_x = [(t, v) for t, v in zip(xt, xv) if start <= t <= end]
	kept_y = [(t, v) for t, v in zip(yt, yv) if start <= t <= end]
	if len(kept_x) < 2 or len(kept_y) < 2:
		return []
	xt, xv = [p[0] for p in kept_x], [p[1] for p in kept_x]
	yt, yv = [p[0] for p in kept_y], [p[1] for p in kept_y]
	step_x, step_y = _medianStep(xt), _medianStep(yt)
	if step_x is None or step_y is None:
		return []
	# The slower key sets the grid; the faster one is interpolated onto its timestamps.
	if step_x >= step_y:
		grid = [(t, xv[i]) for i, t in enumerate(xt)]
		other = (yt, yv)
		slower_first = True
	else:
		grid = [(t, yv[i]) for i, t in enumerate(yt)]
		other = (xt, xv)
		slower_first = False
	out = []
	for when, slower_value in grid:
		other_value = _interp(other[0], other[1], when)
		if other_value is None:
			continue
		out.append((when, slower_value, other_value) if slower_first else (when, other_value, slower_value))
	return out


def velocity(points: Sequence[Tuple[float, float, float]], now: float, window: float = 3600.0) -> tuple[float, float]:
	"""Least-squares drift (x and y per second) over the trail's last `window` seconds, or its last few points."""
	recent = [p for p in points if p[0] >= now - window]
	if len(recent) < 2:
		recent = list(points[-4:])
	if len(recent) < 2:
		return (0.0, 0.0)
	n = len(recent)
	mean_t = sum(p[0] for p in recent) / n
	mean_x = sum(p[1] for p in recent) / n
	mean_y = sum(p[2] for p in recent) / n
	denom = sum((p[0] - mean_t) ** 2 for p in recent)
	if denom <= 0:
		return (0.0, 0.0)
	vx = sum((p[0] - mean_t) * (p[1] - mean_x) for p in recent) / denom
	vy = sum((p[0] - mean_t) * (p[2] - mean_y) for p in recent) / denom
	return (vx, vy)


# -- the zone as a shape -----------------------------------------------------------------------

def pointInPolygon(x: float, y: float, points: Sequence[Tuple[float, float]]) -> bool:
	inside = False
	n = len(points)
	j = n - 1
	for i in range(n):
		xi, yi = points[i]
		xj, yj = points[j]
		if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-300) + xi):
			inside = not inside
		j = i
	return inside


def _distanceToPolygon(x: float, y: float, points: Sequence[Tuple[float, float]]) -> float:
	best = float('inf')
	n = len(points)
	for i in range(n):
		x1, y1 = points[i]
		x2, y2 = points[(i + 1) % n]
		dx, dy = x2 - x1, y2 - y1
		length = dx * dx + dy * dy
		if length <= 0:
			dist = math.hypot(x - x1, y - y1)
		else:
			t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length))
			dist = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
		if dist < best:
			best = dist
	return best


def _polygonBox(points: Sequence[Tuple[float, float]]) -> tuple[float, float, float, float]:
	xs = [p[0] for p in points]
	ys = [p[1] for p in points]
	return min(xs), max(xs), min(ys), max(ys)


def zoneState(x: float, y: float, shape: Shape, zx: Optional[tuple[float, float]], zy: Optional[tuple[float, float]], near: float = NEAR) -> Optional[str]:
	"""`inside`, `near` (within `near` of the edge) or `outside`; None when there is no zone."""
	if shape.kind == 'custom':
		points = shape.points
		inside = pointInPolygon(x, y, points)
		if not inside:
			return 'outside'
		lo_x, hi_x, lo_y, hi_y = _polygonBox(points)
		scale = min(hi_x - lo_x, hi_y - lo_y) or 1.0
		return 'near' if _distanceToPolygon(x, y, points) < near * scale * 0.5 else 'inside'
	if zx is None or zy is None:
		return None
	zx0, zx1 = zx
	zy0, zy1 = zy
	span_x, span_y = zx1 - zx0, zy1 - zy0
	if span_x <= 0 or span_y <= 0:
		return None
	if shape.kind == 'ellipse':
		cx, cy = (zx0 + zx1) / 2, (zy0 + zy1) / 2
		rx, ry = span_x / 2, span_y / 2
		r = math.hypot((x - cx) / rx, (y - cy) / ry)
		if r > 1.0:
			return 'outside'
		return 'near' if r > 1.0 - near else 'inside'
	# rect (default)
	if not (zx0 <= x <= zx1 and zy0 <= y <= zy1):
		return 'outside'
	margin_x = min(x - zx0, zx1 - x) / span_x
	margin_y = min(y - zy0, zy1 - y) / span_y
	return 'near' if min(margin_x, margin_y) < near else 'inside'


# -- time to leave the zone --------------------------------------------------------------------

def _rayExitPolygon(x: float, y: float, vx: float, vy: float, points: Sequence[Tuple[float, float]]) -> Optional[float]:
	best = None
	n = len(points)
	for i in range(n):
		x1, y1 = points[i]
		x2, y2 = points[(i + 1) % n]
		ex, ey = x2 - x1, y2 - y1
		denom = vx * ey - vy * ex
		if abs(denom) < 1e-12:
			continue
		dx, dy = x1 - x, y1 - y
		t = (dx * ey - dy * ex) / denom
		u = (dx * vy - dy * vx) / denom
		if t > 1e-9 and -1e-9 <= u <= 1.0 + 1e-9:
			if best is None or t < best:
				best = t
	return best


def etaSeconds(x: float, y: float, vx: float, vy: float, shape: Shape, zx: Optional[tuple[float, float]], zy: Optional[tuple[float, float]], near: float = NEAR) -> Optional[float]:
	"""Seconds until a steady drift leaves the zone, or None when it is not heading out."""
	if math.hypot(vx, vy) < 1e-12:
		return None
	state = zoneState(x, y, shape, zx, zy, near)
	if state not in ('inside', 'near'):
		return None
	if shape.kind == 'custom':
		t = _rayExitPolygon(x, y, vx, vy, shape.points)
		return None if t is None else max(0.0, t)
	if zx is None or zy is None:
		return None
	zx0, zx1 = zx
	zy0, zy1 = zy
	if shape.kind == 'ellipse':
		cx, cy = (zx0 + zx1) / 2, (zy0 + zy1) / 2
		rx, ry = (zx1 - zx0) / 2, (zy1 - zy0) / 2
		if rx <= 0 or ry <= 0:
			return None
		dx, dy = (x - cx) / rx, (y - cy) / ry
		dvx, dvy = vx / rx, vy / ry
		a = dvx * dvx + dvy * dvy
		b = 2 * (dx * dvx + dy * dvy)
		c = dx * dx + dy * dy - 1.0
		disc = b * b - 4 * a * c
		if disc < 0:
			return None
		root = (-b + math.sqrt(disc)) / (2 * a)
		if root < 0:
			root = (-b - math.sqrt(disc)) / (2 * a)
		return max(0.0, root)
	# rect: whichever boundary the drift reaches first
	times = []
	if vx > 1e-12:
		times.append((zx1 - x) / vx)
	elif vx < -1e-12:
		times.append((zx0 - x) / vx)
	if vy > 1e-12:
		times.append((zy1 - y) / vy)
	elif vy < -1e-12:
		times.append((zy0 - y) / vy)
	future = [t for t in times if t >= -1e-9]
	if not future:
		return None
	return max(0.0, min(future))


# -- text --------------------------------------------------------------------------------------

def _decimals(span: float, axis: Optional[AxisSpec] = None) -> int:
	if axis is not None and axis.decimals is not None:
		return axis.decimals
	if span >= 50:
		return 0
	if span >= 5:
		return 1
	if span >= 0.8:
		return 2
	return 3


def formatValue(value: Optional[float], span: float, axis: Optional[AxisSpec] = None) -> str:
	if value is None:
		return '—'
	digits = _decimals(span, axis)
	text = f'{value:.{digits}f}'
	if '.' in text:
		text = text.rstrip('0').rstrip('.')
	return text or '0'


def formatEta(seconds: Optional[float]) -> str:
	"""``about 40 min``, the words beside the heading arrow."""
	if seconds is None:
		return ''
	minutes = max(0.0, float(seconds) / 60)
	if minutes < 1.0:
		return 'under a min'
	if minutes < 60.0:
		return f'about {max(1, int(round(minutes)))} min'
	hours, mins = divmod(int(round(minutes)), 60)
	return f'about {hours}h' + (f' {mins}m' if mins else '')


def niceTicks(low: float, high: float, target: int = 4) -> list[float]:
	if high <= low:
		return [low]
	raw = (high - low) / max(1, target)
	mag = 10 ** math.floor(math.log10(raw))
	norm = raw / mag
	step = (1 if norm < 1.5 else 2 if norm < 3 else 5 if norm < 7 else 10) * mag
	start = math.ceil(low / step - 1e-9) * step
	ticks = []
	value = start
	while value <= high + step * 1e-9:
		ticks.append(round(value, 10))
		value += step
	return ticks
