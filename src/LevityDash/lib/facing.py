"""The compass direction a dashboard looks toward, for everything whose picture depends on it.

Some items draw the world from a particular point of view: the sky picture (a south-facing, 120 degree view by
default, `lib/ui/colors/starsky.py`), the Moon's tilt and the aircraft radar (north up). Rather than each of them
reading config on its own, every one calls :func:`resolveFacing`, so the order is the same everywhere:

	the item's own setting  >  the plugin's setting  >  ``[Display] facing-direction`` in config.toml

A *facing* is a bearing in degrees, clockwise from north (0 is north, 90 east, 180 south, 270 west), or a compass
word (``N``, ``NE``, ``SSW``, ``north``, ``north-east``). :func:`parseFacing` normalises either to degrees and
raises :class:`FacingError` for anything else — an unreadable setting is reported, never quietly ignored.

Unset everywhere gives the item's own default (:func:`resolveFacing`'s ``default``), which is today's behaviour:
nothing changes unless somebody sets a facing. Pure Python, no Qt, so a plugin or the backend may use it too.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Optional

__all__ = ['COMPASS', 'FacingError', 'UNSET', 'configuredFacing', 'parseFacing', 'resolveFacing', 'skyFacing']

#: The 16 compass points, clockwise from north.
COMPASS = ('N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW')

#: Spoken forms a compass point also answers to.
_SPOKEN = {
	'north': 'N', 'east': 'E', 'south': 'S', 'west': 'W',
	'northeast': 'NE', 'southeast': 'SE', 'southwest': 'SW', 'northwest': 'NW',
	'northnortheast': 'NNE', 'eastnortheast': 'ENE', 'eastsoutheast': 'ESE', 'southsoutheast': 'SSE',
	'southsouthwest': 'SSW', 'westsouthwest': 'WSW', 'westnorthwest': 'WNW', 'northnorthwest': 'NNW',
}

#: Keys a mapping (an item's state, a dashboard's `background:`) may hold the setting under.
KEYS = ('facing', 'facing-direction', 'facing_direction')

#: A value the caller did not supply, as opposed to one that is explicitly ``None`` (unset).
UNSET = object()


class FacingError(ValueError):
	"""A facing direction that is not a bearing or a compass point."""


def _suggestions() -> str:
	return f'degrees from 0 to 360 (0 is north, clockwise) or a compass point ({", ".join(COMPASS)}; ' \
	       f'also written out, as north or north-east)'


def parseFacing(value: Any, name: str = 'facing') -> Optional[float]:
	"""A facing as degrees clockwise from north, in ``[0, 360)``; ``None`` when it is unset.

	``value`` is a number, a numeric string, or a compass point (16-point code or the word). Anything else raises
	:class:`FacingError`, which names the setting and the forms that work.
	"""
	if value is None:
		return None
	if isinstance(value, bool):
		raise FacingError(f'{name}: {value!r} is not a direction; use {_suggestions()}')
	if isinstance(value, (int, float)):
		degrees = float(value)
	elif isinstance(value, str):
		text = value.strip()
		if not text:
			return None
		try:
			degrees = float(text)
		except ValueError:
			key = text.casefold().replace('-', '').replace(' ', '').replace('_', '')
			point = _SPOKEN.get(key) or (key.upper() if key.upper() in COMPASS else None)
			if point is None:
				raise FacingError(f'{name}: {value!r} is not a direction; use {_suggestions()}') from None
			degrees = COMPASS.index(point) * (360 / len(COMPASS))
	else:
		raise FacingError(f'{name}: {value!r} is not a direction; use {_suggestions()}')
	if not math.isfinite(degrees):
		raise FacingError(f'{name}: {value!r} is not a direction; use {_suggestions()}')
	return float(degrees % 360.0)


def _raw(source: Any, name: str) -> Any:
	"""The setting one level holds: a mapping's ``facing`` key, an object's ``facing`` attribute, or the value itself."""
	if source is None or source is UNSET:
		return None
	if isinstance(source, Mapping):
		for key in KEYS:
			if key in source:
				return source[key]
		return None
	if isinstance(source, str) or isinstance(source, (int, float)):
		return source
	for key in KEYS:
		if hasattr(source, key):
			return getattr(source, key)
	return None


def configuredFacing(config: Any = None) -> Any:
	"""``[Display] facing-direction`` from config.toml, or None. Read lazily, so this module imports without one."""
	if config is None:
		try:
			from LevityDash.lib.config import userConfig
		except Exception:  # noqa: BLE001 - no config (a test, the backend before it loads): nothing is set
			return None
		config = userConfig
	try:
		return config.get('Display', 'facing-direction', fallback=None)
	except Exception:  # noqa: BLE001 - a config without the key is unset, not an error
		return None


def skyFacing(config: Any = None) -> Any:
	"""``[Sky] facing``: the sky picture's own setting, which stands in for a plugin's on a picture the app draws.

	The sky has no plugin, so its ``[Sky]`` section is its middle level: it wins over ``[Display] facing-direction``,
	which wins over nothing, exactly as a plugin's setting does.
	"""
	if config is None:
		try:
			from LevityDash.lib.config import userConfig
		except Exception:  # noqa: BLE001 - no config: nothing is set
			return None
		config = userConfig
	try:
		return config.get('Sky', 'facing', fallback=None)
	except Exception:  # noqa: BLE001 - a config without the section is unset, not an error
		return None


def resolveFacing(
	widget: Any = None, plugin: Any = None, *, default: Optional[float] = None,
	global_: Any = UNSET, name: str = 'facing',
) -> Optional[float]:
	"""The bearing an item looks toward, in degrees clockwise from north.

	``widget`` wins over ``plugin``, which wins over ``[Display] facing-direction`` in config.toml; each may be a raw
	value or something holding a ``facing`` setting (an item's state mapping, a `background:` mapping, a plugin). Unset
	everywhere returns ``default`` unchanged. ``global_`` overrides the config read, so a caller that already has the
	setting (a test, a render with a pinned config) can pass it in.

	A setting that cannot be read raises :class:`FacingError` naming the level it came from, rather than falling back: a
	dashboard that says ``facing: souwest`` is a mistake worth seeing.
	"""
	for source, level in ((widget, 'the item'), (plugin, 'the plugin')):
		value = _raw(source, name)
		if value is None:
			continue
		try:
			return parseFacing(value, name)
		except FacingError as error:
			raise FacingError(f'{level} {error}') from None
	if global_ is UNSET:
		global_ = configuredFacing()
	if global_ is not None:
		value = _raw(global_, name)
		if value not in (None, ''):
			try:
				return parseFacing(value, '[Display] facing-direction')
			except FacingError as error:
				raise FacingError(f'the global {error}') from None
	return default
