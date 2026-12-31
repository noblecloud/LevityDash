"""The model of `pins:` on an `image` item: parsing, placement shares and the text a pin shows. Qt-free.

A pin is placed by a 0..1 share of the picture (`x`, `y`) or by `lat`/`lon` when the image declares geographic
`bounds` (a drawn map). Its `style` is the shared pin kind: `dot`, `value` (a reading in a bubble) or `alert`
(a ringed dot). Value pins read `key:`; pins can also come from numbered slots, `pins: {prefix: room}` reading
`room.N.x`, `.y`, `.label`, `.value` (and `.lat`, `.lon`, `.kind`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Optional

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import overlays
from LevityDash.lib.ui.value_change import ChangeSpec, parse as parseChange

__all__ = [
	'PIN_STYLES', 'SLOT_FIELDS', 'PinSpec', 'PinList', 'PinSlots', 'PinSet', 'PinDefaults', 'parsePins',
	'parsePinDefaults', 'parseBounds', 'parseStyle', 'parseSize', 'parseLabelMode', 'mapGeo',
	'formatPinText', 'ageText',
]

PIN_STYLES = overlays.KINDS
SLOT_FIELDS = ('x', 'y', 'lat', 'lon', 'label', 'value', 'kind')

_PIN_KEYS = {'x', 'y', 'lat', 'lon', 'label', 'key', 'style', 'kind', 'id', 'precision', 'size', 'color'}
_DEFAULT_KEYS = {'size', 'color', 'label', 'units', 'precision', 'stale-after', 'change-animation', 'style', 'kind'}


@dataclass(frozen=True)
class PinSpec:
	"""One pin as written in a board file."""
	x: Optional[float] = None
	y: Optional[float] = None
	lat: Optional[float] = None
	lon: Optional[float] = None
	label: Optional[str] = None
	key: Optional[str] = None
	style: Optional[str] = None
	id: Optional[str] = None
	precision: Optional[int] = None
	size: Optional[float] = None          #: dot diameter as a share of the shorter side
	color: Any = None                     #: a colour, or `{scale, of}` bound colour
	raw: dict = field(default_factory=dict, compare=False, repr=False)


@dataclass(frozen=True)
class PinList:
	pins: tuple[PinSpec, ...]


@dataclass(frozen=True)
class PinSlots:
	prefix: str
	slots: int = 20


@dataclass(frozen=True)
class PinSet:
	"""Fixed pins and one numbered-slot block together in the same picture."""
	pins: tuple[PinSpec, ...]
	slots: Optional[PinSlots] = None


@dataclass(frozen=True)
class PinDefaults:
	size: float = 0.04                    #: dot diameter as a share of the shorter side
	color: Any = '$accent'
	label: str = 'on-near'                #: on-near | always | off
	units: str = 'on-near'                #: on-near | always | off
	precision: Optional[int] = None
	stale_after: Optional[float] = 900.0
	change: Optional[ChangeSpec] = None
	style: str = 'value'                  #: dot | value | alert; a pin's own style overrides it


def _number(value, name: str, low: Optional[float] = None, high: Optional[float] = None) -> float:
	if isinstance(value, bool):
		raise ValueError(f'{name} must be a number, not {value!r}')
	try:
		result = float(value)
	except (TypeError, ValueError):
		raise ValueError(f'{name} must be a number, not {value!r}') from None
	if result != result:
		raise ValueError(f'{name} must be a number, not {value!r}')
	if low is not None and result < low:
		raise ValueError(f'{name} must be at least {low}, not {value!r}')
	if high is not None and result > high:
		raise ValueError(f'{name} must be at most {high}, not {value!r}')
	return result


def parseStyle(value) -> str:
	if value is None:
		return 'dot'
	text = str(value).strip().lower()
	if text in ('pin', 'dot', 'plain'):
		text = 'dot'
	if text not in PIN_STYLES:
		raise ValueError(f'pin style is one of {", ".join(PIN_STYLES)}, not {value!r}')
	return text


def parseSize(value) -> Optional[float]:
	"""`5%` or `0.05`: the pin's dot diameter as a share of the shorter side."""
	if value is None or value is False:
		return None
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		share = float(value)
		if 0 < share <= 1:
			return share
		raise ValueError(f'pin size is a share such as 5%, not {value!r}')
	text = str(value).strip()
	try:
		if text.endswith('%'):
			share = float(text[:-1])/100.0
			if 0 < share <= 1:
				return share
		else:
			share = float(text)
			if 0 < share <= 1:
				return share
	except ValueError:
		pass
	raise ValueError(f'pin size is a share such as 5%, not {value!r}')


def parseLabelMode(value, default: str = 'on-near') -> str:
	if value is None:
		return default
	if isinstance(value, bool):
		return 'always' if value else 'off'
	text = str(value).strip().lower().replace('_', '-')
	if text in ('on-near', 'near', 'close', 'on-close'):
		return 'on-near'
	if text in ('always', 'on', 'true', 'yes', 'show'):
		return 'always'
	if text in ('off', 'none', 'false', 'no', 'hide', 'never'):
		return 'off'
	raise ValueError(f'pin label is on-near, always or off, not {value!r}')


_DURATION = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h|d|w)?\s*$')
_UNITS = {'ms': 0.001, 's': 1.0, 'm': 60.0, 'h': 3600.0, 'd': 86400.0, 'w': 604800.0}


def _seconds(value, default: float = 0.0) -> float:
	"""A duration in seconds, including `160ms` for tests and small boards; bad input raises."""
	if value is None or value is False:
		return default
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		return max(0.0, float(value))
	if isinstance(value, str) and (match := _DURATION.match(value)):
		return float(match.group(1))*_UNITS[match.group(2) or 's']
	raise ValueError(f'stale-after must be a duration such as 30m or 500ms, not {value!r}')


def parseBounds(value):
	"""`{west, east, south, north}` or `[west, south, east, north]` -> `(west, south, east, north)`."""
	if value is None or value is False:
		return None
	if isinstance(value, dict):
		normal = {str(k).strip().lower(): v for k, v in value.items()}
		keys = set(normal)
		wanted = {'west', 'east', 'south', 'north'}
		if keys != wanted:
			missing = sorted(wanted - keys)
			extra = sorted(keys - wanted)
			detail = f'missing {", ".join(missing)}' if missing else f'unknown {", ".join(extra)}'
			raise ValueError(f'bounds takes west, east, south and north ({detail})')
		west = _number(normal.get('west'), 'bounds.west', -180, 180)
		east = _number(normal.get('east'), 'bounds.east', -180, 180)
		south = _number(normal.get('south'), 'bounds.south', -90, 90)
		north = _number(normal.get('north'), 'bounds.north', -90, 90)
	elif isinstance(value, (list, tuple)) and len(value) == 4:
		west, south, east, north = (_number(v, 'bounds') for v in value)
	else:
		raise ValueError(f'bounds is [west, south, east, north] or a mapping, not {value!r}')
	if not west < east:
		raise ValueError(f'bounds west must be below east, not {value!r}')
	if not south < north:
		raise ValueError(f'bounds south must be below north, not {value!r}')
	return west, south, east, north


def mapGeo(lat: float, lon: float, bounds) -> tuple[float, float]:
	"""`(x, y)` shares of a picture from a place and the picture's `(west, south, east, north)` bounds."""
	west, south, east, north = bounds
	return (float(lon) - west)/(east - west), (north - float(lat))/(north - south)


def _parsePin(value) -> PinSpec:
	if not isinstance(value, dict):
		raise ValueError(f'a pin is a mapping of x, y, label, key and style, not {value!r}')
	spec = {str(k).strip().lower().replace('_', '-'): v for k, v in value.items()}
	unknown = sorted(set(spec) - _PIN_KEYS)
	if unknown:
		raise ValueError(f'pin setting {unknown[0]!r} is not one of {", ".join(sorted(_PIN_KEYS))}')
	x = y = lat = lon = None
	if spec.get('x') is not None or spec.get('y') is not None:
		if spec.get('x') is None or spec.get('y') is None:
			raise ValueError('a pin has both x and y (0..1 shares of the picture)')
		x = _number(spec['x'], 'pin x', 0.0, 1.0)
		y = _number(spec['y'], 'pin y', 0.0, 1.0)
	if spec.get('lat') is not None or spec.get('lon') is not None:
		if spec.get('lat') is None or spec.get('lon') is None:
			raise ValueError('a pin has both lat and lon')
		lat = _number(spec['lat'], 'pin lat', -90.0, 90.0)
		lon = _number(spec['lon'], 'pin lon', -180.0, 180.0)
	if (x is None or y is None) and (lat is None or lon is None):
		raise ValueError('a pin needs x and y (0..1 of the picture) or lat and lon with the image bounds')
	style = None
	if spec.get('style') is not None or spec.get('kind') is not None:
		style = parseStyle(spec.get('kind') if spec.get('kind') is not None else spec.get('style'))
	label = spec.get('label')
	label = None if label is None else str(label)
	key = spec.get('key')
	key = None if key is None else str(key).strip() or None
	identifier = spec.get('id')
	identifier = None if identifier is None else str(identifier)
	precision = None
	if spec.get('precision') is not None:
		precision = int(_number(spec['precision'], 'pin precision', 0, 6))
	size = parseSize(spec.get('size'))
	return PinSpec(
		x=x, y=y, lat=lat, lon=lon, label=label, key=key, style=style, id=identifier,
		precision=precision, size=size, color=spec.get('color'), raw=dict(value),
	)


def _parseSlots(spec) -> PinSlots:
	prefix = str(spec['prefix']).strip().rstrip('.')
	if not prefix:
		raise ValueError('pins prefix names the keys to read, such as room')
	slots = 20
	if spec.get('slots') is not None:
		slots = int(_number(spec['slots'], 'pins slots', 1, 64))
	return PinSlots(prefix=prefix, slots=slots)


def parsePins(value):
	"""A validated list of pins (`PinList`), numbered slots (`PinSlots`) or both (`PinSet`); None for no pins.

	Fixed pins are a list of `{x, y, label, key, style}` (or `lat`/`lon`); slots are `{prefix: room}` (with an
	optional `slots: 20`). A list may hold fixed pins and a `{prefix: room}` block together, and a mapping may
	carry `prefix` plus `fixed: [...]`; both put slot pins and fixed pins in one picture.
	"""
	if value is None or value is False:
		return None
	if isinstance(value, dict):
		spec = {str(k).strip().lower().replace('_', '-'): v for k, v in value.items()}
		if 'prefix' not in spec:
			raise ValueError(f'pins is a list of pins, or {{prefix: room}} for numbered slots, not {value!r}')
		unknown = sorted(set(spec) - {'prefix', 'slots', 'fixed'})
		if unknown:
			raise ValueError(f'pins setting {unknown[0]!r} is not one of prefix, slots, fixed')
		slots = _parseSlots(spec)
		if spec.get('fixed') is not None:
			fixed_value = spec['fixed']
			if not isinstance(fixed_value, (list, tuple)):
				raise ValueError(f'pins fixed is a list of pins, not {fixed_value!r}')
			fixed = tuple(_parsePin(entry) for entry in fixed_value)
			if fixed:
				return PinSet(pins=fixed, slots=slots)
		return slots
	if isinstance(value, (list, tuple)):
		if not value:
			return None
		fixed: list[PinSpec] = []
		slots: Optional[PinSlots] = None
		for entry in value:
			if isinstance(entry, dict) and any(str(k).strip().lower() == 'prefix' for k in entry):
				block = {str(k).strip().lower().replace('_', '-'): v for k, v in entry.items()}
				unknown = sorted(set(block) - {'prefix', 'slots'})
				if unknown:
					raise ValueError(f'pins setting {unknown[0]!r} is not one of prefix, slots')
				if slots is not None:
					raise ValueError('pins takes one {prefix: ...} block at a time')
				slots = _parseSlots(block)
				continue
			fixed.append(_parsePin(entry))
		if fixed and slots is not None:
			return PinSet(pins=tuple(fixed), slots=slots)
		if fixed:
			return PinList(tuple(fixed))
		if slots is not None:
			return slots
		return None
	raise ValueError(f'pins is a list of pins, or {{prefix: room}}, not {value!r}')


def parsePinDefaults(value) -> PinDefaults:
	"""`pin-defaults:` drawn over every pin: size, colour, label, units, precision, stale-after, change-animation."""
	if value is None or value is False:
		return PinDefaults()
	if not isinstance(value, dict):
		raise ValueError(f'pin-defaults is a mapping of size, color, label and units, not {value!r}')
	spec = {str(k).strip().lower().replace('_', '-'): v for k, v in value.items()}
	unknown = sorted(set(spec) - _DEFAULT_KEYS)
	if unknown:
		raise ValueError(f'pin-defaults setting {unknown[0]!r} is not one of {", ".join(sorted(_DEFAULT_KEYS))}')
	style = 'value'
	if spec.get('style') is not None or spec.get('kind') is not None:
		style = parseStyle(spec.get('kind') if spec.get('kind') is not None else spec.get('style'))
	precision = None
	if spec.get('precision') is not None:
		precision = int(_number(spec['precision'], 'pin precision', 0, 6))
	stale_after: Optional[float] = 900.0
	if 'stale-after' in spec:
		raw = spec['stale-after']
		if raw is None or raw is False:
			stale_after = None
		else:
			seconds = _seconds(raw, 900.0)
			stale_after = seconds if seconds > 0 else None
	change = None
	if spec.get('change-animation') is not None:
		change = parseChange(spec['change-animation'])
		if spec['change-animation'] is not False and str(spec['change-animation']).strip().lower() != 'none' and change is None:
			raise ValueError(f'pin change-animation {spec["change-animation"]!r} is not a change-animation style')
	return PinDefaults(
		size=parseSize(spec.get('size')) if spec.get('size') is not None else 0.04,
		color=spec.get('color') if spec.get('color') is not None else '$accent',
		label=parseLabelMode(spec.get('label'), 'on-near'),
		units=parseLabelMode(spec.get('units'), 'on-near'),
		precision=precision,
		stale_after=stale_after,
		change=change,
		style=style,
	)


def formatPinText(raw, precision: Optional[int] = None, units: bool = True) -> Optional[str]:
	"""The reading as a pin shows it; None when there is none (never a zero)."""
	return overlays.formatValue(raw, precision=precision, units=units)


def ageText(seconds: float) -> str:
	"""A small age beside a stale pin: `12s`, `3m`, `2h`, `4d`."""
	seconds = max(0.0, float(seconds))
	for suffix, size in (('d', 86400), ('h', 3600), ('m', 60)):
		if seconds >= size:
			return f'{int(seconds//size)}{suffix}'
	return f'{int(seconds)}s'
