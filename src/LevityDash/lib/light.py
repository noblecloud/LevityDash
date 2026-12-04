"""Where the light on the dashboard comes from: the sun by day, the moon by night. Pure Python, no Qt.

A text effect that casts a shadow (`lib/ui/text_effect.py`) asks :func:`current` for the light and :func:`lean` for
which way, on the screen, a shadow falls. The light is the real sun above the ``[Location]`` in config, so a shadow
swings round through the day: it is long and sideways at sunrise and sunset, short and straight down at noon. At
night the moon takes over, faint and scaled by how much of it is lit, and with both down there is no light at all.

``[Display] facing-direction`` (`lib/facing.py`) says which compass direction the screen looks toward. A sun to the
right of that direction lights the text from the right, so its shadow falls to the left; a sun straight ahead or
straight behind leaves no sideways shadow, only the downward one.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

__all__ = ['Light', 'FIXED', 'current', 'override', 'lean', 'fixed', 'parse']

#: How long a light is reused. The sun moves a quarter of a degree a minute: more often is wasted work.
MAX_AGE = 30.0


@dataclass(frozen=True)
class Light:
	"""A light: ``azimuth`` clockwise from north and ``altitude`` above the horizon, both in degrees; ``strength`` is
	0 (dark) to 1 (full sun); ``body`` says what it is (``sun``, ``moon``, ``fixed`` or ``none``)."""
	azimuth: float
	altitude: float
	strength: float
	body: str = 'sun'


#: Named fixed lights, as they fall on a screen that looks south: `top` from straight above, `top-left` the classic
#: way a button is lit. These ignore the time and the facing direction.
FIXED = {
	'top': (180.0, 60.0),
	'top-left': (135.0, 45.0),
	'top-right': (225.0, 45.0),
}
_pinned: Optional[Light] = None
_cache: tuple = (0.0, None)


def _smooth(x: float) -> float:
	x = 0.0 if x < 0 else 1.0 if x > 1 else x
	return x * x * (3 - 2 * x)


def fixed(name: str) -> Light:
	az, alt = FIXED[name]
	return Light(az, alt, 1.0, 'fixed')


def parse(value) -> Optional[Light]:
	"""A fixed light from what a dashboard wrote (``top-left`` or ``{azimuth: 120, altitude: 30}``), or ``None`` for
	``sun`` (the real one). Raises ``ValueError`` for anything else."""
	if value in (None, '', 'sun', True):
		return None
	if isinstance(value, Light):
		return value
	if isinstance(value, str) and value.strip().lower() in FIXED:
		return fixed(value.strip().lower())
	if isinstance(value, dict) and set(value) <= {'azimuth', 'altitude'} and value:
		try:
			return Light(float(value.get('azimuth', 180)) % 360, max(0.0, min(90.0, float(value.get('altitude', 45)))), 1.0, 'fixed')
		except (TypeError, ValueError):
			pass
	raise ValueError(f'light must be sun, {", ".join(FIXED)} or {{azimuth, altitude}}, not {value!r}')


def override(light: Optional[Light]) -> None:
	"""Pin the light (a test, a render that must be repeatable); ``None`` goes back to the sky."""
	global _pinned, _cache
	_pinned, _cache = light, (0.0, None)


def compute(lat: float, lon: float, now: Optional[datetime] = None) -> Light:
	"""The light at a place and time. The sun when it is up (fading through the last degrees of twilight), else the
	moon, else darkness."""
	import ephem
	now = (now or datetime.now()).astimezone()
	observer = ephem.Observer()
	observer.lat, observer.lon = str(lat), str(lon)
	observer.pressure = 0
	observer.date = now.astimezone(timezone.utc).replace(tzinfo=None)
	sun = ephem.Sun(observer)
	alt = math.degrees(float(sun.alt))
	strength = _smooth((alt + 4.0) / 8.0)
	if strength > 0:
		return Light(math.degrees(float(sun.az)), alt, strength, 'sun')
	moon = ephem.Moon(observer)
	malt = math.degrees(float(moon.alt))
	lit = float(moon.phase) / 100.0
	strength = 0.45 * lit * _smooth(malt / 10.0)
	if strength > 0.02:
		return Light(math.degrees(float(moon.az)), malt, strength, 'moon')
	return Light(0.0, 0.0, 0.0, 'none')


def current() -> Light:
	"""The light now, from ``[Location]`` in config (cached for :data:`MAX_AGE` seconds)."""
	global _cache
	if _pinned is not None:
		return _pinned
	stamp, light = _cache
	if light is not None and time.monotonic() - stamp < MAX_AGE:
		return light
	try:
		from LevityDash.lib.config import userConfig
		light = compute(float(userConfig.lat), float(userConfig.lon))
	except Exception:  # noqa: BLE001 - no location or no ephem: a quiet top light beats no text
		light = fixed('top-left')
	_cache = (time.monotonic(), light)
	return light


def lean(light: Light, facing: Optional[float] = None) -> tuple[float, float]:
	"""Which way a shadow falls on the screen, as ``(dx, dy)`` with y pointing down, and how far as a share of the
	longest it goes (1 is the longest, at the horizon).

	``facing`` is the compass bearing the screen looks toward (south, 180, when unset). The sideways part is the sun's
	sideways part: the sun to the right throws the shadow left. The downward part is how high the sun is, so a low
	sun gives a long shadow that lies sideways and a high one a short shadow that drops. Never zero: with the sun in
	line with the screen the shadow still falls a little downward.
	"""
	facing = 180.0 if facing is None else facing
	rel = math.radians(light.azimuth - facing)
	alt = math.radians(light.altitude)
	dx, dy = -math.sin(rel) * math.cos(alt), math.sin(alt)
	length = math.hypot(dx, dy)
	if length < 0.35:
		dx, dy, length = dx * 0.35 / (length or 1), dy + (0.35 - length), 0.35
	scale = 1.0 - 0.5 * math.sin(alt)  # 1 at the horizon, half at the zenith
	norm = math.hypot(dx, dy)
	return dx / norm * scale, dy / norm * scale
