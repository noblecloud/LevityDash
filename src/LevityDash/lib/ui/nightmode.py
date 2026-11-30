"""Night mode: after dark the dashboard switches to a night theme and dims.

A dashboard turns it on with a root ``night:`` key (``true`` takes every default)::

	night:
	  theme: ember            # the theme to show at night (default: the day theme's own `night: {theme: ...}`, else ember)
	  dim: 0.35               # how much of the light to take away, 0 to 0.9 (default 0.25)
	  sun: [0, -8]            # the sun's height in degrees where it starts (day side) and ends (night side)
	  # or by the clock instead of the sun:
	  from: '22:00'
	  to: '06:30'
	  fade: 30                # minutes to ramp in and out of the clock hours (default 30)

``amount`` is how deep into the night it is, from 0 (day) to 1 (night). The dim follows it smoothly, so the screen
darkens through twilight; the theme switches once, when it passes a half, with a little hysteresis so that a wobbling
reading does not flip it. Qt-free. The controller that reads the sun and runs the timer is
``frontends/PySide/Modules/NightMode.py``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from LevityDash.lib.ui.colors import theme

DEFAULT_THEME = 'ember'
DEFAULT_SUN = (0.0, -8.0)
ENTER, LEAVE = 0.55, 0.45
KEYS = frozenset({'theme', 'dim', 'sun', 'from', 'to', 'fade'})
SUN_KEY = 'astronomy.sun.elevation'


class NightError(ValueError):
	pass


@dataclass(frozen=True)
class NightSpec:
	theme: Any = DEFAULT_THEME
	dim: float = 0.25
	sun: Optional[tuple[float, float]] = DEFAULT_SUN
	start: Optional[int] = None      # minutes after midnight
	end: Optional[int] = None
	fade: float = 30.0               # minutes

	@property
	def bySun(self) -> bool:
		return self.start is None or self.end is None


def _minutes(value: Any) -> int:
	try:
		hours, minutes = str(value).strip().split(':')
		h, m = int(hours), int(minutes)
	except ValueError:
		raise NightError(f'night: a time is written \'22:00\', not {value!r}')
	if not (0 <= h < 24 and 0 <= m < 60):
		raise NightError(f'night: {value!r} is not a time of day')
	return h * 60 + m


def decode(value: Any, day: Optional['theme.Theme'] = None) -> Optional[NightSpec]:
	"""A ``NightSpec`` from a dashboard's ``night:`` (and the theme's own ``night:`` defaults), or None when it is off."""
	if value in (None, False):
		return None
	if value is not True and not isinstance(value, dict):
		raise NightError(f'night is true or a mapping, not {value!r}')
	base = dict((day or theme.active()).section('night'))
	if isinstance(value, dict):
		base.update(value)
	if (unknown := set(map(str, base)) - KEYS):
		raise NightError(f'night: unknown keys {sorted(unknown)}; expected {", ".join(sorted(KEYS))}')
	clock = 'from' in base or 'to' in base
	if clock and not ('from' in base and 'to' in base):
		raise NightError('night: `from` and `to` go together')
	sun = base.get('sun')
	if sun is not None:
		try:
			a, b = (float(x) for x in sun)
		except (TypeError, ValueError):
			raise NightError(f'night: sun is two heights in degrees, like [0, -8], not {sun!r}')
		if a <= b:
			raise NightError('night: sun is [day height, night height]; the first is the higher')
		sun = (a, b)
	elif not clock:
		sun = DEFAULT_SUN
	dim = float(base.get('dim', 0.25))
	return NightSpec(
		theme=base.get('theme', DEFAULT_THEME),
		dim=min(0.9, max(0.0, dim)),
		sun=sun if not clock else None,
		start=_minutes(base['from']) if clock else None,
		end=_minutes(base['to']) if clock else None,
		fade=max(0.0, float(base.get('fade', 30.0))),
	)


def _smooth(t: float) -> float:
	t = min(1.0, max(0.0, t))
	return t * t * (3 - 2 * t)


def amount(spec: NightSpec, elevation: Optional[float] = None, minutes: Optional[float] = None) -> float:
	"""0 in daylight to 1 at night. ``elevation`` is the sun's height in degrees, ``minutes`` the local time as minutes after midnight."""
	if spec.bySun:
		if elevation is None or spec.sun is None:
			return 0.0
		high, low = spec.sun
		return _smooth((high - elevation) / (high - low))
	if minutes is None:
		return 0.0
	start, end, fade = spec.start, spec.end, spec.fade
	if start == end:
		return 0.0
	span = (end - start) % 1440
	since = (minutes - start) % 1440
	if since >= span:
		return 0.0
	# in the hours: up over the first `fade` minutes, down over the last `fade` minutes
	return _smooth(min(since, span - since) / fade) if fade else 1.0


class Hysteresis:
	"""Turns ``amount`` into night / not night without flipping on a wobble."""

	def __init__(self, night: bool = False):
		self.night = night

	def update(self, level: float) -> bool:
		if self.night and level < LEAVE:
			self.night = False
		elif not self.night and level >= ENTER:
			self.night = True
		return self.night


def dimFor(spec: NightSpec, level: float) -> float:
	"""The opacity of the black laid over the dashboard at ``level``."""
	return spec.dim * level
