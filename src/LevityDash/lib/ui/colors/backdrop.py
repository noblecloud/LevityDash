"""The dashboard's ground: a flat colour, or a gradient across the whole dashboard.

A dashboard writes it as a root key, ``background:``, beside ``theme:``::

	theme: dusk
	background: sky                       # the sun-and-cloud sky: the three lines below, written for you
	background: $sky                      # a scale of the theme
	background: $background               # a colour token, same as the default
	background: '#101820'                 # a raw colour
	background: {0: '#0b1020', 1: '#2a1f3d'}     # a gradient written in place
	background: {gradient: $sky, angle: 160}     # with a direction
	background: {image: hills.jpg, blur: 0.02, dim: 0.3}   # a picture, blurred and dimmed (see ``wallpaper.py``)
	background: shapes                    # loud 90s geometry; {shapes: 3, palette: lagoon} for another (see ``shapes.py``)

A ground can follow a reading. ``by`` is a key or an expression, ``top`` and ``bottom`` are scales of the theme (or
stops written in place) that are read at the reading's value, and the ground is the gradient between the two colours::

	background:
	  by: astronomy.sun.elevation     # the sun's height in degrees
	  top: $sky-top                   # the colour overhead at that height
	  middle: $sky-mid                # optional: a colour between them (the violet band over the horizon glow)
	  bottom: $sky-horizon            # the colour at the horizon at that height
	  angle: 180                      # optional, as above

``haze`` is a second key, cloud cover as a percentage. Cloud takes the colour out of the sky: ``haze-strength`` (default
0.8) is the share of chroma removed at 100 %, at the same lightness::

	  haze: environment.clouds.cover.cover

The scene watches the readings and repaints when it changes. Until the reading has a value the ground is the theme's
own. Colours between stops mix in Oklab.

Without the key the dashboard takes the theme's ``backdrop`` scale if it has one, and its ``background`` colour if
not. A gradient runs top to bottom unless ``angle`` says otherwise. The angle is in CSS degrees: 0 is towards
the top, 90 towards the right, 180 (the default) towards the bottom. Stops sit at their own values, stretched
over the dashboard, so ``{0: a, 1: b}`` and ``{0: a, 100: b}`` are the same ground.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QBrush, QColor, QLinearGradient

from LevityDash.lib.ui.colors import theme as _theme
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.colors.gradient import Gradient, setStops
from LevityDash.lib.ui.colors.oklch import mix_oklab, oklab_to_srgb, srgb_to_oklab

#: The scale a theme may define to give every dashboard that does not choose its own a gradient ground.
BACKDROP_SCALE = 'backdrop'
DEFAULT_ANGLE = 180.0


class Backdrop:
	"""A resolved ground: ``color`` for a flat one, or ``stops`` (position 0-1, ``QColor``) with an ``angle``."""

	__slots__ = ('color', 'stops', 'angle', 'space', 'wallpaper')

	def __init__(self, color: Optional[QColor] = None, stops: tuple = (), angle: float = DEFAULT_ANGLE, space: str = 'oklab', wallpaper=None):
		self.wallpaper = wallpaper
		self.color = color
		self.stops = stops
		self.angle = angle
		self.space = space

	@property
	def flat(self) -> bool:
		return not self.stops and self.wallpaper is None

	def _wallpaperKey(self):
		return self.wallpaper.key() if self.wallpaper is not None else None

	def __eq__(self, other):
		return isinstance(other, Backdrop) and (self.color, self.stops, self.angle, self.space, self._wallpaperKey()) == (other.color, other.stops, other.angle, other.space, other._wallpaperKey())

	def __hash__(self):
		return hash((self.color.rgba() if self.color else None, tuple((p, c.rgba()) for p, c in self.stops), self.angle, self.space, self._wallpaperKey()))

	def __repr__(self):
		if self.flat:
			return f'Backdrop({self.color.name()})'
		return f'Backdrop({len(self.stops)} stops, {self.angle:g}deg)'

	def brush(self, rect: QRectF) -> QBrush:
		"""A brush that paints the ground over ``rect`` (scene coordinates)."""
		if self.wallpaper is not None:
			from PySide6.QtGui import QGuiApplication, QTransform
			screen = QGuiApplication.primaryScreen()
			scale = min(2.0, max(1.0, screen.devicePixelRatio() if screen else 1.0))
			from PySide6.QtCore import QSize
			image = self.wallpaper.render(QSize(max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale))))
			brush = QBrush(image)
			brush.setTransform(QTransform.fromTranslate(rect.x(), rect.y()).scale(1 / scale, 1 / scale))
			return brush
		if self.flat:
			return QBrush(self.color)
		return QBrush(linearGradient(rect, self.angle, self.stops, self.space))


def linearGradient(rect: QRectF, angle: float, stops, space: str = 'oklab') -> QLinearGradient:
	"""A gradient across ``rect`` in the CSS direction ``angle``, long enough that the corners reach the end stops."""
	radians = math.radians(angle)
	dx, dy = math.sin(radians), -math.cos(radians)
	half = (abs(rect.width() * dx) + abs(rect.height() * dy)) / 2
	centre = rect.center()
	gradient = QLinearGradient(QPointF(centre.x() - dx * half, centre.y() - dy * half), QPointF(centre.x() + dx * half, centre.y() + dy * half))
	setStops(gradient, list(stops), space)
	return gradient


def _gradient(spec: Any, angle: float) -> Backdrop:
	gradient = Gradient.decode(spec)
	items = gradient.as_list
	if not items:
		raise _theme.ThemeError(f'background gradient {spec!r} has no stops')
	values = [float(item.value) for item in items]
	low, span = min(values), (max(values) - min(values)) or 1.0
	stops = tuple(sorted(((v - low) / span, item.color.QColor) for v, item in zip(values, items)))
	return Backdrop(stops=stops, angle=angle, space=getattr(gradient, 'space', 'oklab'))


FOLLOW_KEYS = frozenset({'by', 'top', 'bottom', 'angle', 'haze', 'haze-strength', 'stars', 'star-time', 'star-place', 'milky-way', 'milky-way-gain', 'star-style', 'star-aberration', 'star-view', 'star-fov', 'star-moon', 'facing', 'middle', 'sunset'})
HAZE_STRENGTH = 0.8

#: What ``background: sky`` stands for: the sun's height, the theme's two sky scales, greyed by cloud cover.
SKY = {
	'by': 'astronomy.sun.elevation',
	'top': '$sky-top',
	'middle': '$sky-mid',
	'bottom': '$sky-horizon',
	'haze': 'environment.clouds.cover.cover',
	'sunset': {'high': 'environment.clouds.cover.high', 'mid': 'environment.clouds.cover.mid', 'low': 'environment.clouds.cover.low', 'humidity': 'environment.humidity.humidity', 'aqi': 'environment.airQuality.index', 'pm25': 'environment.airQuality.pm25', 'aerosol': 'environment.airQuality.aerosol'},
}


def normalize(spec: Any) -> Any:
	"""``spec`` with a shorthand (``sky``, ``shapes``) written out.

	``background: sky`` is the whole following ground. ``{sky: true, angle: 170}`` (or ``sky: {angle: 170}``) is the same
	with a setting changed; any key of a following ground (``by``, ``top``, ``bottom``, ``haze``, ``haze-strength``)
	overrides its default, and ``haze: false`` leaves cloud out. Anything else is returned as it came.
	"""
	if isinstance(spec, str) and spec.strip().lower() == 'sky':
		return dict(SKY)
	if isinstance(spec, str) and spec.strip().lower() == 'shapes':
		return {'shapes': 0}
	if isinstance(spec, dict) and 'sky' in spec:
		rest = {k: v for k, v in spec.items() if k != 'sky'}
		extra = spec['sky'] if isinstance(spec['sky'], dict) else {}
		if spec['sky'] in (False, None):
			return rest
		out = {**SKY, **extra, **rest}
		if out.get('haze') in (False, None):
			del out['haze']
		return out
	return spec


def follows(spec: Any) -> Optional[str]:
	"""The key or expression a ``background:`` follows (its ``by``), or ``None`` for a ground that does not move."""
	spec = normalize(spec)
	if isinstance(spec, dict) and 'by' in spec:
		by = spec['by']
		return by if isinstance(by, str) and by.strip() else None
	return None


def sunsetKeys(spec: Any) -> dict:
	"""The ``sunset:`` of a following ground: input name to the key or expression it reads (``{}`` for none)."""
	spec = normalize(spec)
	if isinstance(spec, dict) and 'by' in spec and isinstance(spec.get('sunset'), dict):
		return {str(k): v for k, v in spec['sunset'].items() if isinstance(v, str) and v.strip()}
	return {}


def hazeKey(spec: Any) -> Optional[str]:
	"""The key or expression a following ground's ``haze`` reads (cloud cover, a percentage), or ``None``."""
	spec = normalize(spec)
	if isinstance(spec, dict) and 'by' in spec:
		haze = spec.get('haze')
		return haze if isinstance(haze, str) and haze.strip() else None
	return None


def _share(value: Any) -> Optional[float]:
	"""A cloud cover or humidity reading as a share, 0 to 1 (a percentage reads as that), or ``None``."""
	try:
		v = float(value)
	except (TypeError, ValueError):
		return None
	return min(1.0, max(0.0, v / 100.0 if v > 1.0 else v))


def sunsetMood(inputs: dict) -> Optional[tuple]:
	"""How vivid and how red today's dawn and dusk are, from the weather and the air: ``(vivid, warm, pink)``, or ``None``
	when nothing is known (the default colours stand).

	``inputs`` may hold ``high``, ``mid``, ``low`` (cloud cover shares or percentages), ``humidity``, and the air: ``aqi``
	(US index), ``pm25`` (ug/m3) or ``aerosol`` (aerosol optical depth). Real skies: broken high and middle cloud lit from
	below is the drama (``pink`` rises with it), a clear sky is plain, thick low cloud or wet air mutes everything; a little
	smoke or dust (moderate pollution) scatters the blue away and makes the sun redder (``warm``), a lot turns it a dim
	brown. ``vivid`` multiplies the colour strength (about 0.5 to 1.5); ``warm`` and ``pink`` are 0 to 1."""
	high, mid, low = (_share(inputs.get(k)) for k in ('high', 'mid', 'low'))
	humidity = _share(inputs.get('humidity'))
	air = []
	for key, scale in (('aqi', 150.0), ('pm25', 55.0), ('aerosol', 0.8)):
		try:
			air.append(min(1.0, max(0.0, float(inputs[key]) / scale)))
		except (KeyError, TypeError, ValueError):
			pass
	if high is None and mid is None and low is None and humidity is None and not air:
		return None
	up = max(v for v in (high, mid, 0.0) if v is not None)  # the cloud a sunset lights from below
	floor = min(1.0, (low or 0.0) * 1.3)
	drama = 0.45 + 0.55 * max(0.0, 1.0 - abs(up - 0.5) / 0.5) * (1.0 - floor) - 0.4 * max(0.0, (low or 0.0) - 0.5) / 0.5
	if humidity is not None and humidity > 0.8:
		drama -= 0.25 * (humidity - 0.8) / 0.2
	pollution = max(air) if air else 0.0
	drama += 0.18 * math.sin(math.pi * min(1.0, pollution / 0.7)) if pollution < 0.7 else -0.35 * (pollution - 0.7) / 0.3
	warm = min(1.0, pollution * 1.4)
	vivid = 0.55 + 0.9 * min(1.0, max(0.0, drama))
	return round(vivid, 2), round(warm, 2), round(min(1.0, up * 1.3) if up else 0.0, 2)


def _mooded(color: QColor, mood: tuple, weight: float, rotate: float) -> QColor:
	"""``color`` with its colour strength scaled by the mood's ``vivid`` and its hue turned ``rotate`` degrees (towards red
	is negative), both by ``weight`` (1 at the horizon sun, fading to 0 by day and night)."""
	L, a, b = srgb_to_oklab((color.redF(), color.greenF(), color.blueF()))
	k = 1.0 + (mood[0] - 1.0) * weight
	angle = math.radians(rotate * weight)
	a, b = k * (a * math.cos(angle) - b * math.sin(angle)), k * (a * math.sin(angle) + b * math.cos(angle))
	out = oklab_to_srgb((L, a, b))
	return QColor.fromRgbF(*(min(1.0, max(0.0, c)) for c in out), color.alphaF())


def _hazed(color: QColor, share: float) -> QColor:
	"""``color`` with ``share`` of its chroma gone, at the same lightness: the sky under cloud."""
	r, g, b = srgb_to_oklab((color.redF(), color.greenF(), color.blueF()))
	grey = (r, 0.0, 0.0)
	out = mix_oklab((color.redF(), color.greenF(), color.blueF()), oklab_to_srgb(grey), share)
	return QColor.fromRgbF(*(min(1.0, max(0.0, c)) for c in out), color.alphaF())


def _sample(spec: Any, value: float) -> QColor:
	"""The colour of the scale ``spec`` (a token, or stops written in place) at ``value``, mixed in Oklab between stops."""
	items = sorted(Gradient.decode(spec).as_list, key=lambda item: float(item.value))
	if not items:
		raise _theme.ThemeError(f'background scale {spec!r} has no stops')
	if value <= float(items[0].value):
		return items[0].color.QColor
	for low, high in zip(items, items[1:]):
		a, b = float(low.value), float(high.value)
		if value <= b:
			t = (value - a) / ((b - a) or 1.0)
			ca, cb = low.color.QColor, high.color.QColor
			r, g, bl = mix_oklab((ca.redF(), ca.greenF(), ca.blueF()), (cb.redF(), cb.greenF(), cb.blueF()), t)
			return QColor.fromRgbF(r, g, bl, ca.alphaF() + (cb.alphaF() - ca.alphaF()) * t)
	return items[-1].color.QColor


def _follow(spec: dict, value: Optional[float], active: _theme.Theme, haze: Optional[float] = None, mood: Optional[tuple] = None) -> Backdrop:
	unknown = set(spec) - FOLLOW_KEYS
	if unknown:
		raise _theme.ThemeError(f'background: unknown keys {sorted(map(str, unknown))}; expected {", ".join(sorted(FOLLOW_KEYS))}')
	missing = {'top', 'bottom'} - set(spec)
	if missing:
		raise _theme.ThemeError(f'background: a ground that follows {spec["by"]!r} needs {" and ".join(sorted(missing))}')
	if value is None:
		return Backdrop(color=active.color('background').QColor)
	angle = float(spec.get('angle', DEFAULT_ANGLE))
	top, bottom = _sample(spec['top'], value), _sample(spec['bottom'], value)
	middle = _sample(spec['middle'], value) if spec.get('middle') else None
	if mood is not None and value is not None:
		weight = math.exp(-(value / 7.0) ** 2)  # strongest with the sun on the horizon, gone an hour or so either side
		if weight > 0.01:
			top = _mooded(top, mood, weight * 0.4, 0.0)
			middle = _mooded(middle, mood, weight, 14.0 * mood[2] - 6.0 * mood[1]) if middle is not None else None  # pink with high cloud
			bottom = _mooded(bottom, mood, weight, -26.0 * mood[1] + 4.0 * (1.0 - mood[2]))  # smoke and dust turn it red, a clear sky gold
	share = min(1.0, max(0.0, haze)) * float(spec.get('haze-strength', HAZE_STRENGTH)) if haze is not None else 0.0
	if share > 0:
		top, bottom = _hazed(top, share), _hazed(bottom, share)
		middle = _hazed(middle, share) if middle is not None else None
	if middle is not None:  # a band between them, so dawn and dusk read as violet over orange, not one smear
		return Backdrop(stops=((0.0, top), (0.6, middle), (1.0, bottom)), angle=angle, space='oklab')
	return Backdrop(stops=((0.0, top), (1.0, bottom)), angle=angle, space='oklab')


def decode(spec: Any = None, active: Optional[_theme.Theme] = None, value: Optional[float] = None, haze: Optional[float] = None, mood: Optional[tuple] = None) -> Backdrop:
	"""The ground a ``background:`` value names, read against ``active`` (default: the active theme).

	``value`` is the current reading of a ground that follows one (``by:``); ``None`` until it has one.
	``haze`` is the reading of its ``haze:`` key as a share, 0 to 1 (a percentage reads as that); ``None`` means clear.
	"""
	active = active or _theme.active()
	angle = DEFAULT_ANGLE
	spec = normalize(spec)
	if isinstance(spec, dict) and 'by' in spec:
		return _follow(spec, value, active, haze, mood)
	if isinstance(spec, dict) and 'image' in spec:
		from LevityDash.lib.ui.colors.wallpaper import Wallpaper
		return Backdrop(color=active.color('background').QColor, wallpaper=Wallpaper(spec, active))
	if isinstance(spec, dict) and 'shapes' in spec:
		from LevityDash.lib.ui.colors.shapes import Shapes
		return Backdrop(color=active.color('background').QColor, wallpaper=Shapes(spec, active))
	if isinstance(spec, dict) and 'gradient' in spec:
		unknown = set(spec) - {'gradient', 'angle'}
		if unknown:
			raise _theme.ThemeError(f'background: unknown keys {sorted(map(str, unknown))}; expected gradient, angle')
		angle = float(spec.get('angle', DEFAULT_ANGLE))
		spec = spec['gradient']
	if spec is None:
		if BACKDROP_SCALE in active.names('scales'):
			return _gradient(f'${BACKDROP_SCALE}', angle)
		return Backdrop(color=active.color('background').QColor)
	if _theme.is_token(spec):
		group, _ = active.find(_theme.token_name(spec))
		if group == 'scales':
			return _gradient(spec, angle)
		if group == 'colors':
			return Backdrop(color=Color.decode(active.resolve(spec, 'colors')).QColor)
		raise _theme.ThemeError(f'background: ${_theme.token_name(spec)} is a {group[:-1]}, not a colour or a scale')
	if isinstance(spec, (dict, list, tuple)) and not _theme.is_modifier_spec(spec) and not _isColorTuple(spec):
		return _gradient(active.resolve(spec), angle)
	return Backdrop(color=Color.decode(active.resolve(spec)).QColor)


def _isColorTuple(spec) -> bool:
	return isinstance(spec, (list, tuple)) and len(spec) in (3, 4) and all(isinstance(v, (int, float)) for v in spec)


#: Stars begin to show at this sun height (degrees, civil twilight) and are all out at ``STAR_FULL``.
STAR_FULL, STAR_FIRST = -12.0, -3.0
#: The magnitude ``stars: true`` draws to. 4.0 is a clear-suburb naked eye; the tone curve now draws
#: faint stars honestly, so a darker limit (4.5, 5.5, 6) reads as a field of dust rather than a sky.
STAR_LIMIT = 4.0


def starLimit(spec: Any) -> Optional[float]:
	"""The faintest magnitude a ground's ``stars:`` draws (``true`` is 4.0, a number is the limit), or ``None`` for no stars.

	Only a ground that follows a reading has stars: the reading is the sun's height."""
	spec = normalize(spec)
	if not (isinstance(spec, dict) and 'by' in spec):
		return None
	stars = spec.get('stars')
	if stars is True:
		return STAR_LIMIT
	if isinstance(stars, (int, float)) and not isinstance(stars, bool):
		return max(1.0, min(6.5, float(stars)))
	return None


def starOptions(spec: Any) -> dict:
	"""``star-time`` (an ISO instant that pins the sky, for renders and tests) and ``star-place`` (``[lat, lon]``,
	default the configured location) of a ground that has stars."""
	spec = normalize(spec)
	return {k: spec[k] for k in ('star-time', 'star-place', 'milky-way', 'milky-way-gain', 'star-style', 'star-aberration', 'star-view', 'star-fov', 'star-moon', 'facing') if isinstance(spec, dict) and k in spec}


def twilight(elevation: Optional[float]) -> float:
	"""How dark the sky is for stars, 0 (sun up) to 1 (the sun 12 degrees down or lower), smoothly."""
	if elevation is None:
		return 0.0
	t = min(1.0, max(0.0, (STAR_FIRST - elevation) / (STAR_FIRST - STAR_FULL)))
	return t * t * (3 - 2 * t)


def skyAlpha(elevation: Optional[float], haze: Optional[float] = None) -> float:
	"""Whether the sky layer draws at all: 1 with a reading, 0 without. It is light, not a transparency — cloud and
	twilight thin the layer from inside (the star limit and the light itself), never by fading it out."""
	return 0.0 if elevation is None else 1.0


def starAlpha(elevation: Optional[float], haze: Optional[float] = None) -> float:
	"""How visible the star layer is, 0 to 1: none while the sun is up, full in the dark, thinned by cloud."""
	cloud = min(1.0, max(0.0, haze)) if haze is not None else 0.0
	return twilight(elevation) * (1.0 - 0.45 * cloud)


__all__ = ('starLimit', 'starOptions', 'starAlpha', 'skyAlpha', 'sunsetKeys', 'sunsetMood', 'twilight', 'STAR_LIMIT', 'BACKDROP_SCALE', 'Backdrop', 'DEFAULT_ANGLE', 'SKY', 'decode', 'follows', 'hazeKey', 'linearGradient', 'normalize')
