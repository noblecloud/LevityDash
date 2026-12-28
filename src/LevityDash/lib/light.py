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

__all__ = ['Light', 'SkyLight', 'FIXED', 'current', 'override', 'lean', 'fixed', 'parse', 'sky', 'tint', 'reach', 'soften', 'surface', 'setSky', 'overcast', 'hazeShare', 'shadowStrength', 'setAtmosphere', 'atmosphereStrength']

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
	sun: Optional[float] = None  # the sun's altitude even when the moon (or nothing) is the light; sets the sky's colour


@dataclass(frozen=True)
class SkyLight:
	"""The colour of the light, for anything that should look lit by the same sky as the clouds.

	``key`` is the direct light (the sun or moon) and ``ambient`` the light of the whole dome, each as linear RGB 0..1
	with its brightest channel at 1, so it carries the hue only; ``level`` is how bright the dome is (0 night, 1 day).
	Warm and orange with the sun low, near white by day, a cool silver under the moon.
	"""
	key: tuple[float, float, float]
	ambient: tuple[float, float, float]
	level: float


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
		return Light(math.degrees(float(sun.az)), alt, strength, 'sun', alt)
	moon = ephem.Moon(observer)
	malt = math.degrees(float(moon.alt))
	lit = float(moon.phase) / 100.0
	strength = 0.45 * lit * _smooth(malt / 10.0)
	if strength > 0.02:
		return Light(math.degrees(float(moon.az)), malt, strength, 'moon', alt)
	return Light(0.0, 0.0, 0.0, 'none', alt)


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


def _step(a: float, b: float, x: float) -> float:
	return _smooth((x - a) / (b - a))


def _mix(a, b, t):
	return tuple(x + (y - x) * t for x, y in zip(a, b))


def _hue(c):
	top = max(c) or 1.0
	return tuple(round(x / top, 3) for x in c)


#: The colour of the light under full overcast: the cloud's, neutral and a little cool.
OVERCAST_KEY = (0.86, 0.90, 1.0)
OVERCAST_AMBIENT = (0.80, 0.84, 0.92)


_atmosphere: dict = {'set': None, 'read': (0.0, 0.0)}


def setAtmosphere(strength: Optional[float]) -> None:
	"""Pin `[Sky] cloud-atmosphere` (0..1) for this process (a test, a render); ``None`` goes back to the environment and the config."""
	_atmosphere.update(set=strength, read=(0.0, 0.0))


def atmosphereStrength() -> float:
	"""How much of the physical sun and dome colour (`lib/atmosphere.py`, the cloud shader's) the light takes: `LEVITY_CLOUD_ATMOSPHERE`, else
	`[Sky] cloud-atmosphere`, 0 (off, the default) to 1. Read at most every :data:`MAX_AGE` seconds."""
	if _atmosphere['set'] is not None:
		return max(0.0, min(1.0, float(_atmosphere['set'])))
	stamp, value = _atmosphere['read']
	if stamp and time.monotonic() - stamp < MAX_AGE:
		return value
	import os
	raw = os.environ.get('LEVITY_CLOUD_ATMOSPHERE')
	try:
		if not raw:
			from LevityDash.lib.config import userConfig
			raw = userConfig.get('Sky', 'cloud-atmosphere', fallback=None)
		value = max(0.0, min(1.0, float(raw))) if raw not in (None, '') else 0.0
	except Exception:  # noqa: BLE001 - no config or not a number: off
		value = 0.0
	_atmosphere['read'] = (time.monotonic(), value)
	return value


def sky(light: Optional[Light] = None) -> SkyLight:
	"""The sky's light colour for ``light`` (the light now by default).

	The same formulas as the cloud shader (`canvas/shaders/clouds.frag`: ``sunTint``, ``ambTop``, ``golden``,
	``skyDay``), so a glass rim or a text shadow takes the colour the clouds are lit with. Change one, change both.
	A fixed light is plain daylight.
	"""
	light = current() if light is None else light
	if light.body == 'fixed':
		alt = 45.0
	else:
		alt = light.sun if light.sun is not None else (light.altitude if light.body == 'sun' else -20.0)
	y = math.sin(math.radians(alt))
	golden = 1.0 - _step(0.03, 0.35, y)
	level = _step(-0.20, 0.06, y)
	key = _mix((1.0, 0.95, 0.86), (1.0, 0.55, 0.28), golden)
	ambient = _mix((0.52, 0.64, 0.88), (0.64, 0.63, 0.76), golden)
	if (physical := atmosphereStrength()) > 0:
		# The physical sun and dome (the cloud shader's, `lib/atmosphere.py`) for a layer a few km up, mixed into the hand-tuned colours; the overcast mix below still applies on top.
		from LevityDash.lib import atmosphere
		sun, dome = atmosphere.sunlight(alt, 4.0), atmosphere.skylight(alt)
		sun = _hue(sun) if max(sun) > 0.02 else _hue(dome)  # a sun behind the limb has no colour of its own: the dome's
		key = _mix(key, sun, physical)
		ambient = _mix(ambient, _hue(dome) if max(dome) > 1e-4 else ambient, physical)
	if light.body == 'moon' and level < 0.5:
		key = _mix((0.78, 0.84, 1.0), key, level * 2)  # moonlight is sunlight, but the eye reads it cool and silver
	# Under overcast the sun's colour is lost in the cloud: the light is the cloud's own, a neutral cool grey-blue,
	# at sunrise as at noon (Neal 12-07: a rainy sunrise left the milk clock yellow).
	if (grey := overcast()) > 0:
		key = _mix(key, OVERCAST_KEY, grey)
		ambient = _mix(ambient, OVERCAST_AMBIENT, grey)
	return SkyLight(_hue(key), _hue(ambient), round(level, 3))


# -- how the light looks on a lit thing (text effects): from the same sky colour as the clouds and glass --

def tint(light: Light) -> tuple[float, float, float]:
	"""The colour a lit surface takes, 0-1 RGB, from :func:`sky`: warm orange for a low sun, near white by day, cool
	silver under the moon, and the dome's cool blue in the dark, dimmer at night. A fixed light is white."""
	if light.body == 'fixed':
		return (1.0, 1.0, 1.0)
	look = sky(light)
	colour = look.key if light.body == 'moon' else _mix(look.ambient, look.key, look.level)
	dim = 0.62 + 0.38 * look.level
	return tuple(round(c * dim, 3) for c in colour)


def reach(light: Light) -> float:
	"""How long a shadow is for its `depth`: 1.6 times at the horizon, 0.45 with the sun overhead. A fixed light keeps
	the length :func:`lean` gives it."""
	if light.body == 'fixed':
		return math.hypot(*lean(light))
	low = 1.0 - math.sin(math.radians(max(0.0, min(90.0, light.altitude))))
	return 0.45 + 1.15 * low ** 1.3


# -- how much of the light is direct: a clear sky throws sharp shadows, an overcast one almost none --

_sky: dict = {'direct': None, 'diffuse': None, 'cover': None}


def setSky(direct: Optional[float] = None, diffuse: Optional[float] = None, cover: Optional[float] = None) -> None:
	"""What the forecast says about the sky now: ``direct`` and ``diffuse`` irradiance (W/m², OpenMeteo's
	``environment.light.irradiance.direct|diffuse``) and the cloud ``cover`` (0-1 or a percentage). Any may be None."""
	if cover is not None and cover > 1.0:
		cover = cover / 100.0
	_sky.update(direct=direct, diffuse=diffuse, cover=cover)


def overcast() -> float:
	"""How diffuse the light is, 0 (clear: sharp shadows) to 1 (overcast: none). From the share of the sunlight that
	comes diffuse when the forecast has both irradiances and the sun gives enough of them to tell; else from the cloud
	cover, which counts only once it is well over half."""
	direct, diffuse, cover = _sky['direct'], _sky['diffuse'], _sky['cover']
	if direct is not None and diffuse is not None and direct + diffuse > 25.0:
		share = diffuse / (direct + diffuse)          # about 0.15 on a clear day, 1 under thick cloud
		return max(0.0, min(1.0, (share - 0.2) / 0.7))
	if cover is not None:
		return max(0.0, min(1.0, (cover - 0.4) / 0.55)) ** 1.3
	return 0.0


def hazeShare() -> float:
	"""How much of the sunlight is scattered, 0 (clear, hard sun) to 1 (thick cloud). Unlike :func:`overcast` it starts to
	count in a partly cloudy or hazy sky (a glass rim shines less well there; a shadow still reads), so a rim can go
	dimmer and more even while the shadows stay."""
	direct, diffuse, cover = _sky['direct'], _sky['diffuse'], _sky['cover']
	if direct is not None and diffuse is not None and direct + diffuse > 25.0:
		share = diffuse / (direct + diffuse)
		return max(0.0, min(1.0, (share - 0.15) / 0.6))
	if cover is not None:
		return max(0.0, min(1.0, (cover - 0.1) / 0.75))
	return 0.0


def shadowStrength(light: Light) -> float:
	"""How dark a shadow is for this light: its strength, and under an overcast sky almost nothing."""
	if light.body == 'fixed':
		return light.strength
	return light.strength * (1.0 - 0.88 * overcast())


def soften(light: Light) -> float:
	"""How much softer a shadow is than its `softness` says: a low sun's light comes through more air and a longer
	shadow spreads more, so up to 2.6 times at the horizon, 1 overhead; the moon's is a little softer again, and an
	overcast sky spreads it up to four times more."""
	if light.body == 'fixed':
		return 1.0
	low = 1.0 - math.sin(math.radians(max(0.0, min(90.0, light.altitude))))
	return (1.0 + 1.6 * low ** 2) * (1.25 if light.body == 'moon' else 1.0) * (1.0 + 3.0 * overcast())


def surface(light: Light) -> Light:
	"""The light for a lit surface (a bevel, an emboss, a goo) rather than a shadow: the sun's or the moon's direction,
	but never so faint that the shape stops reading, and top-left in the dark."""
	if light.body == 'fixed':
		return light
	if light.body == 'none':
		az, alt = FIXED['top-left']
		return Light(az, alt, 0.6, 'fixed')
	return Light(light.azimuth, max(light.altitude, 12.0), max(0.6, light.strength), light.body)
