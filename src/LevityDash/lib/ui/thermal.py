"""Thermal goo: a temperature that makes the goo text effect hot wax when it is warm and frosted, solid glass when it is cold. Qt-free.

Opt-in, on a ``goo`` text effect (made for a temperature value, ``72°``)::

	text-effect:
	  style: goo
	  thermal: {}                                        # follows the label's own temperature reading (the usual use)
	  thermal: {temperature: 34}                         # a fixed number in °C (or '93°F'), for a lab or a render
	  thermal: {temperature: 41, hot-above: 14, solid-at: 0.7, rond-cold: 0}

Nothing here runs without a ``thermal`` key, and a temperature inside the comfort band is exactly the goo without it.

- Hot: lava-lamp wax. The letters merge and spread more as it warms, the surface is smooth and glossy, and each glyph
  carries a colour gradient lit from inside and below: bright yellow-orange in the hot core, deepening to red-orange
  and deep red at the top and the edges (``wax-*`` knobs). It stops at lava colours; it never goes pink or purple.
- Cold: ice. The goo fades out and from ``solid-at`` of the way to full cold it is gone: solid glyphs with a hard,
  crisp chamfer (a lit facet and a dark one, ``bevel-*`` knobs) over a gradient from pale near-white blue at the lit
  top to deeper cold blue lower and inside (``ice-*`` knobs), under a light frosted sheen (``thermal_overlay.py``).
- Roundness: the label's font ``ROND`` axis follows the temperature (cold ``rond-cold`` sharp, hot ``rond-hot`` round,
  comfort the label's own), and so does its weight (``wght-cold`` thinner, ``wght-hot`` heaviest), which changes the glyph
  outline every effect is built from.
- Colour: near comfort the app's own temperature scale (``$temperature``, ``TemperatureGradient``, anchored on
  ``[Comfort]``, mixed in Oklab) colours the letters; past ``palette-reach`` of the way out it hands over to the lava or
  ice palette, so the ends are clamped to realistic colours.

With no ``temperature`` (or ``temperature: value``) each label follows its own reading, whatever unit it shows in, and a
label with no number is left exactly as written.

The pipeline is three pure steps, so a lab (or a test) can call each on its own:

1. ``heat(spec, temp, low, high)``: where the temperature sits, from -1 (full cold) through 0 (comfort) to +1 (full hot).
   The comfort band is ``[Comfort]`` of the config (``lib/ui/colors/comfort.py``), 12 to 22 °C when the config says
   nothing. Cold is full ``cold-below`` degrees under the low end and hot ``hot-above`` over the high end.
2. ``resolve(spec, temp, low, high)``: everything that follows from the heat, as a ``Resolved``: ``overrides`` (the goo
   ``TextEffect`` fields to change: ``ink``, ``core``, ``spread``...), ``solid`` (the bevel that replaces the goo when
   it is cold enough, or None), ``overlay`` (the frosted sheen) and ``motion`` (wobble, float).
3. ``apply(effect, resolved)``: the ``TextEffect`` to draw.

``ThermalSpec`` holds every knob; each field carries ``metadata`` (label, group, min, max, step, kind) so a UI can build its
controls from ``dataclasses.fields`` without a line of hand-written UI per knob.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, fields, replace
from typing import Any, Optional

import numpy as np

__all__ = ['ThermalSpec', 'ThermalSetting', 'Resolved', 'GROUPS', 'heat', 'resolve', 'apply', 'comfortBand', 'parse', 'parseTemperature',
           'temperatureColour', 'hexToRgb', 'rgbToHex', 'mixOklab', 'KEBAB', 'groups', 'baseOf']

#: The ink the label has when the caller gives none (the milk clock's).
DEFAULT_INK = '#fbf7ec'
#: The goo's own values the liquid knobs scale from, when the caller gives none (`TextEffect`'s defaults).
BASE = {'spread': 0.06, 'liquidity': 0.5, 'viscosity': 0.5, 'rim': 0.0, 'dome': 0.068, 'gloss': 0.0, 'wobble': 0.0, 'wobbleSpeed': 0.0,
        'wobbleSize': 0.3, 'hover': 0.0, 'hoverPeriod': 6.0}
#: A goo needs some reach to be a goo: the least `spread` a faded one is given (0 would mean "follow `depth`").
MIN_SPREAD = 0.0005

GROUPS = ('Mapping', 'Shape', 'Colour', 'Wax', 'Frost', 'Bevel', 'Motion')


def _f(default, label: str, group: str, low=None, high=None, step=None, kind: str = 'float', **extra):
	"""One knob: its default and what a UI needs to draw a control for it."""
	return field(default=default, metadata=dict(label=label, group=group, min=low, max=high, step=step, kind=kind, **extra))


@dataclass(frozen=True)
class ThermalSpec:
	"""Every temperature-reactive knob. Sizes are shares of the text's height, like the rest of ``text-effect``.
	``kind`` is ``float``, ``int``, ``optfloat`` (a number or none) or ``colour``."""

	# -- Mapping: where the temperature sits --
	comfortLow: Optional[float] = _f(None, 'Comfort low (°C)', 'Mapping', -30, 45, 0.5, 'optfloat', note='None follows [Comfort] of the config')
	comfortHigh: Optional[float] = _f(None, 'Comfort high (°C)', 'Mapping', -30, 45, 0.5, 'optfloat', note='None follows [Comfort] of the config')
	coldBelow: float = _f(22.0, 'Full cold below low (°C)', 'Mapping', 1, 60, 0.5, note='Degrees under the comfort low where it is as cold as it gets')
	hotAbove: float = _f(18.0, 'Full hot over high (°C)', 'Mapping', 1, 60, 0.5, note='Degrees over the comfort high where it is as hot as it gets')
	softness: float = _f(0.5, 'Transition softness', 'Mapping', 0, 1, 0.01, note='0 a linear ramp, 1 an eased one')
	curve: float = _f(1.0, 'Curve', 'Mapping', 0.4, 3.0, 0.05, note='Below 1 the look arrives early, above 1 late')
	seed: int = _f(7, 'Frost grain seed', 'Mapping', 0, 999, 1, 'int')

	# -- Shape: the font's roundness follows the temperature (the label's `ROND` axis; a font without one is unchanged) --
	rondCold: float = _f(0.0, 'Cold roundness (ROND)', 'Shape', 0, 100, 1, note='ROND at full cold: sharp')
	rondHot: float = _f(100.0, 'Hot roundness (ROND)', 'Shape', 0, 100, 1, note='ROND at full hot: round')
	rondOwn: Optional[float] = _f(None, 'Comfort roundness (ROND)', 'Shape', 0, 100, 1, 'optfloat', note='None: the label\'s own ROND (100 when it sets none)')
	rondReach: float = _f(0.85, 'Roundness reach', 'Shape', 0.2, 1, 0.01, note='How far to full heat or cold the roundness is fully reached')
	# the font's weight follows it too: cold thinner, comfort the label's own, hot heaviest (Allo's `wght` runs 100 to 900)
	wghtCold: float = _f(560.0, 'Cold weight (wght)', 'Shape', 100, 900, 10, note='wght at full cold: thinner')
	wghtHot: float = _f(900.0, 'Hot weight (wght)', 'Shape', 100, 900, 10, note='wght at full hot: heaviest')
	wghtOwn: Optional[float] = _f(None, 'Comfort weight (wght)', 'Shape', 100, 900, 10, 'optfloat', note='None: the label\'s own wght (400 when it sets none)')
	wghtReach: float = _f(0.85, 'Weight reach', 'Shape', 0.2, 1, 0.01, note='How far to full heat or cold the weight is fully reached')

	# -- Colour: the palettes. The temperature scale colours the comfort edge; the ends are clamped to these --
	colourAmount: float = _f(1.0, 'Palette amount', 'Colour', 0, 1, 0.01, note='How much of the temperature colour replaces the label\'s own ink')
	paletteReach: float = _f(0.3, 'Palette reach', 'Colour', 0.05, 1, 0.01, note='How far under comfort the ice palette has fully taken over from the scale (the lava has its own, `wax-reach`)')
	waxReach: float = _f(0.9, 'Lava reach', 'Colour', 0.05, 1, 0.01, note='How far over comfort the lava palette has fully taken over: a gentle warmth first, full lava at the far end')
	waxEdge: str = _f('#9c1608', 'Wax edge / top', 'Colour', kind='colour', note='Deep red')
	waxMid: str = _f('#f0460e', 'Wax middle', 'Colour', kind='colour', note='Red-orange')
	waxCore: str = _f('#ffc21f', 'Wax core', 'Colour', kind='colour', note='Yellow-orange, the hot middle')
	waxShade: str = _f('#5e0d05', 'Wax shade', 'Colour', kind='colour', note='The colour of the side turned from the light')
	waxAngle: float = _f(270.0, 'Heat from (°)', 'Colour', 0, 360, 1, note='Where the heat comes from: 270 below, 90 above, 0 right')
	waxInside: float = _f(0.5, 'Heat from inside', 'Colour', 0, 1, 0.01, note='How much deeper in is hotter (against the direction)')
	waxContrast: float = _f(1.15, 'Wax contrast', 'Colour', 0.2, 2.5, 0.01, note='How far apart the core and the edge are')
	waxBias: float = _f(0.0, 'Wax bias', 'Colour', -0.5, 0.5, 0.01, note='Positive: hotter all over')
	iceTop: str = _f('#f3faff', 'Ice top (lit face)', 'Colour', kind='colour', note='Pale, near white blue')
	iceMid: str = _f('#a6cdf4', 'Ice middle', 'Colour', kind='colour')
	iceDeep: str = _f('#3a78c9', 'Ice deep', 'Colour', kind='colour', note='Deeper cold blue')
	iceAngle: float = _f(90.0, 'Lit from (°)', 'Colour', 0, 360, 1, note='Where the pale face is: 90 top, 270 below, 0 right')
	iceInside: float = _f(0.35, 'Deeper inside', 'Colour', 0, 1, 0.01, note='How much deeper in is deeper blue')
	iceContrast: float = _f(1.1, 'Ice contrast', 'Colour', 0.2, 2.5, 0.01, note='How far apart the pale face and the deep blue are')
	iceBias: float = _f(0.0, 'Ice bias', 'Colour', -0.5, 0.5, 0.01, note='Positive: paler all over')

	# -- Wax: the hot end --
	spreadHot: float = _f(2.4, 'Spread ×', 'Wax', 0.2, 8, 0.05, note='How far the wax reaches past the letters at full heat')
	liquidityHot: float = _f(0.35, 'Liquidity +', 'Wax', -1, 1, 0.01, note='How readily the letters flow together')
	viscosityHot: float = _f(0.3, 'Viscosity +', 'Wax', -1, 1, 0.01, note='Thick, round, sluggish')
	domeHot: float = _f(1.5, 'Dome ×', 'Wax', 0.1, 4, 0.05, note='How far in from the edge the surface curves')
	glossHot: float = _f(0.7, 'Gloss +', 'Wax', 0, 2, 0.01, note='The shine of the wax')
	rimHot: float = _f(0.05, 'Rim +', 'Wax', 0, 2, 0.01)
	waxDepth: float = _f(0.14, 'Glow depth', 'Wax', 0.02, 0.5, 0.005, note='How far in from the edge the inside glow is fully reached (share of the text height)')

	# -- Frost: the cold end, the finish over the ice --
	solidAt: float = _f(0.65, 'Solid at', 'Frost', 0.2, 1, 0.01, note='How far to full cold the goo is gone and the letters are solid')
	frostAmount: float = _f(0.6, 'Frost amount', 'Frost', 0, 1, 0.01, note='How frosted the flat face gets at full cold')
	frostTint: str = _f('#e6f2ff', 'Frost tint', 'Frost', kind='colour')
	frostWidth: float = _f(0.07, 'Frost reach', 'Frost', 0.01, 0.4, 0.005, note='How far in from the edge the haze reaches')
	frostGrain: float = _f(0.5, 'Frost grain', 'Frost', 0, 1, 0.01, note='The fine frosted haze')
	frostScale: float = _f(0.012, 'Grain size', 'Frost', 0.003, 0.1, 0.001)
	frostRim: float = _f(0.0, 'Frost rim', 'Frost', 0, 1, 0.01, note='The pale line along the edge (the bevel has its own)')

	# -- Bevel: the cut edge of the solid letters: a crisp chamfer, a lit facet and a dark one --
	solidDepth: float = _f(0.045, 'Chamfer width', 'Bevel', 0.005, 0.12, 0.0025, note='How wide the cut is (share of the text height)')
	solidSpread: float = _f(0.0, 'Softness', 'Bevel', 0, 0.05, 0.001, note='0 a crisp edge; blur of the facets')
	solidStrength: float = _f(1.0, 'Strength', 'Bevel', 0, 2, 0.05, note='How much the facets lighten and darken the face')
	bevelHardness: float = _f(0.9, 'Hardness', 'Bevel', 0, 1, 0.01, note='1 two flat tones (lit, dark), 0 a smooth ramp')
	bevelFacets: int = _f(0, 'Facets', 'Bevel', 0, 16, 1, 'int', note='0 smooth curves; n cuts each curved edge into n flat facets')
	bevelAngle: float = _f(125.0, 'Light from (°)', 'Bevel', 0, 360, 1, note='Where the light is: 90 above, 180 left, 125 upper left')
	bevelLit: float = _f(0.85, 'Lit edge', 'Bevel', 0, 1, 0.01, note='How near white the lit facet gets')
	bevelShade: float = _f(0.55, 'Dark edge', 'Bevel', 0, 1, 0.01, note='How deep the dark facet gets')
	bevelLine: float = _f(0.9, 'Edge line', 'Bevel', 0, 1, 0.01, note='The sharp bright line on the lit edge and the dark one opposite')

	# -- Motion: the wax stirs, frost is still --
	wobbleHot: float = _f(0.006, 'Wobble', 'Motion', 0, 0.1, 0.001, note='How far the wax edge stirs')
	wobbleSizeHot: float = _f(0.7, 'Ripple size', 'Motion', 0.05, 2, 0.05)
	wobbleSpeedHot: float = _f(0.15, 'Wobble speed', 'Motion', 0, 2, 0.01, note='Wobbles a second: slow and thick')
	floatHot: float = _f(0.0, 'Float', 'Motion', 0, 0.2, 0.001, note='The wax hovering over its shadow')
	floatPeriodHot: float = _f(9.0, 'Float period (s)', 'Motion', 2, 30, 0.5)


_FIELDS = {f.name: f for f in fields(ThermalSpec)}
#: Every field's YAML key: `hotAbove` is written `hot-above`.
KEBAB = {name: re.sub(r'(?<!^)(?=[A-Z])', '-', name).lower() for name in _FIELDS}
_FROM_KEBAB = {v: k for k, v in KEBAB.items()}


def groups() -> dict[str, list]:
	"""The spec's fields by group, in declaration order: what a UI iterates."""
	out: dict[str, list] = {g: [] for g in GROUPS}
	for f in fields(ThermalSpec):
		out[f.metadata['group']].append(f)
	return out


# -- colour (Oklab) --

_M1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566], [0.0883024619, 0.2817188376, 0.6299787005]])
_M2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099], [0.0259040371, 0.7827717662, -0.8086757660]])
_M1I = np.linalg.inv(_M1)
_M2I = np.linalg.inv(_M2)


def toLinear(srgb):
	srgb = np.clip(np.asarray(srgb, np.float64), 0.0, 1.0)
	return np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)


def toSrgb(linear):
	linear = np.clip(np.asarray(linear, np.float64), 0.0, 1.0)
	return np.where(linear <= 0.0031308, linear * 12.92, 1.055 * np.power(linear, 1 / 2.4) - 0.055)


def toOklab(srgb):
	"""Encoded sRGB (..., 3) as Oklab, vectorised."""
	return np.cbrt(toLinear(srgb) @ _M1.T) @ _M2.T


def fromOklab(lab):
	"""Oklab (..., 3) as encoded sRGB, clamped into gamut."""
	return toSrgb((np.asarray(lab, np.float64) @ _M2I.T) ** 3 @ _M1I.T)


def mixOklab(a, b, t):
	"""Mix colours `a` and `b` (encoded sRGB, (..., 3)) in Oklab; `t` broadcasts."""
	la, lb = toOklab(a), toOklab(b)
	t = np.asarray(t, np.float64)[..., None]
	return fromOklab(la + (lb - la) * t)


def hexToRgb(value) -> tuple[float, float, float]:
	"""``#rgb``, ``#rrggbb`` (or with alpha, ignored) or a 0..1 triple, as an encoded sRGB triple."""
	if isinstance(value, (tuple, list)) and len(value) in (3, 4) and all(isinstance(v, (int, float)) for v in value):
		return tuple(float(v) for v in value[:3])
	text = str(value).strip()
	match = re.fullmatch(r'#([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})', text)
	if not match:
		raise ValueError(f'thermal colour must be a hex colour like #ffcc00, not {value!r}')
	digits = match.group(1)
	if len(digits) in (3, 4):
		digits = ''.join(c * 2 for c in digits)
	return tuple(int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4))


def rgbToHex(rgb) -> str:
	return '#' + ''.join(f'{int(round(min(1.0, max(0.0, float(c))) * 255)):02x}' for c in rgb[:3])


# -- the app's temperature scale --

_scale: dict = {}


def temperatureColour(temp, low: float, high: float):
	"""The colour of the app's temperature scale (``$temperature``: the active theme's, else ``TemperatureGradient``) at
	`temp` °C (a number or an array), as encoded sRGB, for a comfort band of `low` to `high` °C. The stops are shifted
	with the band exactly as ``Gradient.decode`` does for a dashboard (``colors/comfort.shift``) and mixed in Oklab, so
	this is the colour a gauge or a graph line of the same temperature has."""
	key = (round(float(low), 3), round(float(high), 3))
	stops = _scale.get(key)
	if stops is None:
		from unitcorn.temperature import Temperature
		from LevityDash.lib.ui.colors import comfort
		from LevityDash.lib.ui.colors.gradient import Gradient
		celsius = Temperature.Celsius
		resolved = Gradient._decode('$temperature').resolve(celsius)
		stops = []
		for stop in resolved.values():
			c = stop.color.QColor
			stops.append((comfort.shift(float(stop.value), low, high), (c.redF(), c.greenF(), c.blueF())))
		stops.sort(key=lambda s: s[0])
		if len(_scale) > 16:
			_scale.clear()
		_scale[key] = stops
	pos = np.array([p for p, _ in stops])
	lab = toOklab(np.array([c for _, c in stops]))
	t = np.asarray(temp, np.float64)
	return fromOklab(np.stack([np.interp(t, pos, lab[:, i]) for i in range(3)], axis=-1))


# -- the mapping --

def comfortBand() -> tuple[float, float]:
	"""``(low, high)`` in °C: `[Comfort]` of the user's config, else the app's own 12 and 22."""
	from LevityDash.lib.ui.colors import comfort
	return comfort.configured()


def _band(spec: ThermalSpec, low: Optional[float] = None, high: Optional[float] = None) -> tuple[float, float]:
	if low is None:
		low = spec.comfortLow
	if high is None:
		high = spec.comfortHigh
	if low is None or high is None:
		cLow, cHigh = comfortBand()
		low = cLow if low is None else low
		high = cHigh if high is None else high
	if not low < high:
		raise ValueError(f'comfort low ({low}) must be below high ({high})')
	return float(low), float(high)


def _smoothstep(a, b, x):
	t = np.clip((np.asarray(x, np.float64) - a) / (b - a), 0.0, 1.0)
	return t * t * (3.0 - 2.0 * t)


def heat(spec: ThermalSpec, temp, low: Optional[float] = None, high: Optional[float] = None):
	"""Where `temp` (°C, a number or an array) sits: -1 at full cold and below, +1 at full hot and above, exactly 0 inside
	the comfort band, never decreasing with the temperature. `low` and `high` default to the spec's own override, then to
	`comfortBand()`."""
	low, high = _band(spec, low, high)
	t = np.asarray(temp, np.float64)
	hot = np.clip((t - high) / max(spec.hotAbove, 1e-6), 0.0, 1.0)
	cold = np.clip((low - t) / max(spec.coldBelow, 1e-6), 0.0, 1.0)
	out = []
	for x in (hot, cold):
		eased = x + (x * x * (3.0 - 2.0 * x) - x) * spec.softness
		out.append(np.power(np.clip(eased, 0.0, 1.0), spec.curve))
	result = out[0] - out[1]
	return float(result) if result.ndim == 0 else result


# -- what the heat turns into --

@dataclass(frozen=True)
class Resolved:
	"""The result of ``resolve``. ``overrides`` are `TextEffect` field names (goo, plus the ``ink`` the picture is
	drawn in), ``solid`` the bevel that takes the goo's place when it is cold enough (None while it is still goo),
	``overlay`` the parameters of ``thermal_overlay``'s colour gradient (``gradient``) and frosted sheen (``frost``), ``motion``
	the wobble and float amounts and ``axes`` the font axes (``ROND``, ``wght``) the outline is built with."""
	heat: float
	temperature: float
	overrides: dict
	overlay: dict
	motion: dict
	solid: Optional[dict] = None
	axes: Optional[dict] = None   # the font axes for this temperature, {'ROND': .., 'wght': ..} (None: leave the label's own)

	@property
	def rond(self) -> Optional[float]:
		return None if not self.axes else self.axes.get('ROND')

	@property
	def wght(self) -> Optional[float]:
		return None if not self.axes else self.axes.get('wght')

	@property
	def neutral(self) -> bool:
		"""True inside the comfort band: nothing changes, so the goo is exactly the one without a thermal key."""
		return self.heat == 0.0

	@property
	def animated(self) -> bool:
		return bool(self.motion.get('wobbleSpeed'))


def _lerp(a, b, t):
	return a + (b - a) * t


def _stops(inkNow, palette, amount: float, contrast: float):
	"""The three colours of a ramp (low, middle, high) as the palette at `amount` over the label's ink, spread about the
	middle by `contrast` (Oklab)."""
	cols = [mixOklab(inkNow, hexToRgb(c), amount) for c in palette]
	mid = toOklab(cols[1])
	out = []
	for position, col in zip((0.0, 0.5, 1.0), cols):
		lab = mid + (toOklab(col) - mid) * contrast
		out.append((position, tuple(float(v) for v in fromOklab(lab))))
	return tuple(out)


def resolve(spec: ThermalSpec, temp_c: float, low: Optional[float] = None, high: Optional[float] = None, ink=None, base: Optional[dict] = None,
            rond: Optional[float] = None, wght: Optional[float] = None) -> Resolved:
	"""Everything the temperature `temp_c` (°C) asks for. `ink` (hex, the label's own colour) is what the palette
	replaces; `base` holds the goo's own ``spread``, ``liquidity``, ``viscosity``, ``rim``, ``dome``, ``gloss`` the liquid
	knobs scale from (`BASE` for any left out); `rond` and `wght` are the label's own ``ROND`` (the spec's ``rond-own``, else 100) and ``wght`` (``wght-own``, else 400).
	Pure: the same numbers give the same result."""
	low, high = _band(spec, low, high)
	h = float(heat(spec, temp_c, low, high))
	if h == 0.0:
		return Resolved(0.0, float(temp_c), {}, {}, {})
	b = {**BASE, **(base or {})}
	inkRGB = np.array(hexToRgb(ink if ink is not None else DEFAULT_INK))
	hot, cold = max(h, 0.0), max(-h, 0.0)
	w = hot or cold   # how far from comfort: 0..1
	# Near comfort the app's temperature scale colours the letters; further out the palette takes over, so the ends
	# are lava and ice and never the scale's pinks and purples.
	scale = temperatureColour(float(temp_c), low, high)
	inkNow = mixOklab(inkRGB, scale, spec.colourAmount * float(_smoothstep(0.0, 0.08, w)))
	amount = spec.colourAmount * float(_smoothstep(0.0, spec.waxReach if hot else spec.paletteReach, w))
	own = float(spec.rondOwn if spec.rondOwn is not None else (rond if rond is not None else 100.0))
	target = spec.rondHot if hot else spec.rondCold
	rondNow = float(own + (target - own) * float(_smoothstep(0.0, spec.rondReach, w)))
	ownW = float(spec.wghtOwn if spec.wghtOwn is not None else (wght if wght is not None else 400.0))
	targetW = spec.wghtHot if hot else spec.wghtCold
	wghtNow = float(ownW + (targetW - ownW) * float(_smoothstep(0.0, spec.wghtReach, w)))
	motion: dict = {}
	overlay: dict = {}
	solid = None

	if hot:
		contrast = spec.waxContrast * (0.5 + 0.5 * w)
		stops = _stops(inkNow, (spec.waxEdge, spec.waxMid, spec.waxCore), amount, 1.0)
		overlay = {'seed': int(spec.seed), 'heat': h, 'gradient': {
			'stops': stops, 'angle': float(spec.waxAngle), 'inside': float(spec.waxInside), 'invert': False,
			'depth': float(spec.waxDepth), 'contrast': float(contrast), 'bias': float(spec.waxBias + 0.12 * (1.0 - w))}}
		overrides: dict = {'ink': rgbToHex(stops[1][1])}
		overrides.update(
			spread=float(b['spread'] * math.exp(math.log(max(spec.spreadHot, 1e-3)) * w)),
			liquidity=float(np.clip(b['liquidity'] + spec.liquidityHot * w, 0.0, 1.0)),
			viscosity=float(np.clip(b['viscosity'] + spec.viscosityHot * w, 0.0, 1.0)),
			dome=float(b['dome'] * math.exp(math.log(max(spec.domeHot, 1e-3)) * w)),
			gloss=float(np.clip(b['gloss'] + spec.glossHot * w, 0.0, 2.0)),
			rim=float(np.clip(b['rim'] + spec.rimHot * w, 0.0, 2.0)),
			tone=rgbToHex(mixOklab(stops[0][1], hexToRgb(spec.waxShade), 0.7)),
		)
		# the light that falls on the wax is warm, so a highlight is yellow-white and never a pink wash
		overlay['lightTint'] = tuple(float(v) for v in mixOklab(stops[2][1], (1.0, 1.0, 1.0), 0.45))
		motion = {'wobble': float(spec.wobbleHot * w), 'wobbleSize': float(spec.wobbleSizeHot),
		          'wobbleSpeed': float(spec.wobbleSpeedHot * w) if spec.wobbleHot * w > 0 else 0.0,
		          'hover': float(spec.floatHot * w), 'hoverPeriod': float(spec.floatPeriodHot) if spec.floatHot * w > 0 else BASE['hoverPeriod']}
	else:
		stops = _stops(inkNow, (spec.iceDeep, spec.iceMid, spec.iceTop), amount, 1.0)
		overrides = {'ink': rgbToHex(stops[1][1])}
		# the goo fades out as it gets cold: less reach, less merging, crisper, until it is gone at `solidAt`
		fade = 1.0 - float(_smoothstep(0.0, spec.solidAt, w))
		overrides.update(
			spread=float(max(MIN_SPREAD, b['spread'] * fade)),
			liquidity=float(b['liquidity'] * fade),
			viscosity=float(b['viscosity'] * fade),
			dome=float(b['dome'] * (0.4 + 0.6 * fade)),
			tone=rgbToHex(mixOklab(stops[0][1], hexToRgb('#04143a'), 0.4)),
		)
		frostOn = float(_smoothstep(0.05, 0.95, w))
		overlay = {'seed': int(spec.seed), 'heat': h, 'gradient': {
			'stops': stops, 'angle': float(spec.iceAngle), 'inside': float(spec.iceInside), 'invert': True,
			'depth': 0.14, 'contrast': float(spec.iceContrast * (0.5 + 0.5 * w)), 'bias': float(spec.iceBias + 0.1 * (1.0 - w))}}
		if spec.frostAmount > 0:
			overlay['frost'] = {
				'amount': float(spec.frostAmount * frostOn), 'tint': hexToRgb(spec.frostTint), 'width': float(spec.frostWidth),
				'grain': float(spec.frostGrain), 'scale': float(spec.frostScale), 'rim': float(spec.frostRim)}
		if w >= spec.solidAt:
			dark = mixOklab(stops[0][1], hexToRgb('#04143a'), 0.45)
			solid = {'depth': float(spec.solidDepth), 'spread': float(spec.solidSpread), 'strength': float(spec.solidStrength),
			         'hardness': float(spec.bevelHardness), 'facets': int(spec.bevelFacets), 'angle': float(spec.bevelAngle),
			         'lit': float(spec.bevelLit), 'shade': float(spec.bevelShade), 'line': float(spec.bevelLine),
			         'color': rgbToHex(dark)}
	return Resolved(h, float(temp_c), overrides, overlay, motion, solid, {'ROND': rondNow, 'wght': wghtNow})


def apply(effect, resolved: Resolved, still: bool = False):
	"""`effect` (a goo `TextEffect`) with the resolved overrides and motion laid over it: the effect to draw. A neutral
	result gives `effect` back unchanged; a solid one is a `bevel` (the goo is gone). Wobble and float the effect already
	has are kept when larger. `still` leaves the motion out (a thumbnail, a drag)."""
	if resolved.neutral:
		return effect
	if resolved.solid is not None:
		s = resolved.solid
		from LevityDash.lib.ui.text_effect import TextEffect
		return TextEffect('bevel', depth=s['depth'], spread=s['spread'], strength=s['strength'], color=s['color'], light=effect.light)
	changes = {k: v for k, v in resolved.overrides.items() if k != 'ink'}   # the ink is the label's own, not a goo field
	m = resolved.motion
	if still:
		return replace(effect, **changes)
	if m.get('wobble', 0) > effect.wobble:
		changes.update(wobble=m['wobble'], wobbleSize=m['wobbleSize'], wobbleSpeed=max(m['wobbleSpeed'], effect.wobbleSpeed))
	if m.get('hover', 0) > effect.hover:
		changes.update(hover=m['hover'], hoverPeriod=m['hoverPeriod'])
	return replace(effect, **changes)


def baseOf(effect) -> dict:
	"""The goo values `resolve` scales from, read off a `TextEffect`."""
	return {'spread': effect.gooReach, 'liquidity': effect.liquidity, 'viscosity': effect.viscosity, 'rim': effect.rim,
	        'dome': effect.dome if effect.dome is not None else BASE['dome'], 'gloss': effect.gloss}


# -- the `thermal:` key of a text effect --

@dataclass(frozen=True)
class ThermalSetting:
	"""What a ``thermal`` key parses to: a temperature (°C) and a spec."""
	temperature: float = 0.0
	spec: ThermalSpec = field(default_factory=ThermalSpec)
	#: True when the key says ``temperature: value`` (or leaves it out): the look follows the label's own reading,
	#: and ``temperature`` is only what a lab or a test shows when the label has no reading.
	follow: bool = False

	def withTemperature(self, temp: float) -> 'ThermalSetting':
		return replace(self, temperature=float(temp))

	def encode(self) -> dict:
		out: dict = {'temperature': 'value' if self.follow else round(self.temperature, 2)}
		defaults = ThermalSpec()
		for f in fields(ThermalSpec):
			value, default = getattr(self.spec, f.name), getattr(defaults, f.name)
			if value != default:
				out[KEBAB[f.name]] = value
		return out


#: What ``temperature:`` says to follow the label's own reading instead of a number.
FOLLOW = ('value', 'auto', 'follow', 'live')
_TEMP = re.compile(r'^\s*([-+]?(?:\d+\.?\d*|\.\d+))\s*°?\s*([cCfFkK]?)\s*$')


def parseTemperature(value: Any) -> float:
	"""A temperature in °C from a number, or text like ``31``, ``88°F``, ``300K``. Following the
	label's own reading is ``temperature: value`` (see ``FOLLOW``), handled by ``parse``."""
	if isinstance(value, bool):
		raise ValueError(f'thermal temperature must be a number, not {value!r}')
	if isinstance(value, (int, float)):
		number, unit = float(value), 'C'
	elif isinstance(value, str):
		match = _TEMP.match(value)
		if not match:
			raise ValueError(f'thermal temperature must be a number in °C (like 31 or 88°F), or "value" to follow the label: {value!r}')
		number, unit = float(match.group(1)), (match.group(2) or 'C').upper()
	else:
		raise ValueError(f'thermal temperature must be a number, not {value!r}')
	if unit == 'F':
		number = (number - 32.0) * 5.0 / 9.0
	elif unit == 'K':
		number -= 273.15
	if not -90.0 <= number <= 70.0:
		raise ValueError(f'thermal temperature {number:.1f} °C is out of range (-90 to 70)')
	return number


def _number(value, name: str, low, high, integer: bool = False) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise ValueError(f'thermal {name} must be a number, not {value!r}')
	if integer and int(value) != value:
		raise ValueError(f'thermal {name} must be a whole number, not {value!r}')
	if low is not None and not low <= value <= high:
		raise ValueError(f'thermal {name} must be between {low:g} and {high:g}, not {value!r}')
	return int(value) if integer else float(value)


def parse(value: Any) -> Optional[ThermalSetting]:
	"""A `ThermalSetting` from what a dashboard wrote under ``thermal:``, or None for none (None, False). ``True`` or a bare
	number mean a spec of defaults at that temperature. Raises ``ValueError`` with the reason."""
	if value is None or value is False:
		return None
	if isinstance(value, ThermalSetting):
		return value
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		return ThermalSetting(parseTemperature(value))
	if not isinstance(value, dict):
		raise ValueError(f'thermal must be a mapping like {{temperature: 31}}, not {value!r}')
	known = {'temperature', *_FROM_KEBAB}
	unknown = set(map(str, value)) - known
	if unknown:
		raise ValueError(f'thermal takes {", ".join(sorted(known))}, not {", ".join(sorted(unknown))}')
	kwargs: dict = {}
	for key, raw in value.items():
		if key == 'temperature':
			continue
		name = _FROM_KEBAB[key]
		meta = _FIELDS[name].metadata
		kind = meta['kind']
		if kind == 'colour':
			hexToRgb(raw)
			kwargs[name] = str(raw).lower()
		elif kind == 'optfloat':
			kwargs[name] = None if raw is None else _number(raw, key, meta['min'], meta['max'])
		else:
			kwargs[name] = _number(raw, key, meta['min'], meta['max'], integer=kind == 'int')
	spec = ThermalSpec(**kwargs)
	if spec.comfortLow is not None and spec.comfortHigh is not None and not spec.comfortLow < spec.comfortHigh:
		raise ValueError('thermal comfort-low must be below comfort-high')
	raw = value.get('temperature', 'value')
	if isinstance(raw, str) and raw.strip().lower() in FOLLOW:
		return ThermalSetting(0.0, spec, follow=True)
	return ThermalSetting(parseTemperature(raw), spec)
