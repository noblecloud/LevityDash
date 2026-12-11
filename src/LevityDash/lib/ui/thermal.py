"""Thermal goo: a temperature that turns the goo text effect into lava when it is hot and into ice when it is cold. Qt-free.

Opt-in, on a ``goo`` text effect::

	text-effect:
	  style: goo
	  thermal: {temperature: 34}                         # a number in °C (or '93°F')
	  thermal: {temperature: 41, lava-above: 14, crust-coverage: 0.7, ink: {-1: '#cfeaff', 0: null, 1: '#4a1005'}}

Nothing here runs without a ``thermal`` key, and a temperature inside the comfort band is exactly the goo without it.

The pipeline is three pure steps, so a lab (or a test) can call each on its own:

1. ``heat(spec, temp, low, high)``: where the temperature sits, from -1 (frost) through 0 (comfort) to +1 (lava).
   The comfort band is ``[Comfort]`` of the config (``lib/ui/colors/comfort.py``), 18 to 26 °C when the config says
   nothing. Frost is full ``frost-below`` degrees under the low end and lava ``lava-above`` over the high end.
2. ``resolve(spec, temp, low, high)``: everything that follows from the heat, as a ``Resolved``: ``overrides`` (the goo
   ``TextEffect`` fields to change: ``ink``, ``core``, ``spread``, ``rim``...), ``overlay`` (the parameters of the crust,
   frost, crystals, halo and bloom, drawn by ``lib/ui/thermal_overlay.py``) and ``motion`` (wobble, float, speed).
3. ``apply(effect, resolved)``: the ``TextEffect`` with the overrides laid over it.

Colours are blended in Oklab (a colour stop of ``None`` stands for the label's own ink). ``ThermalSpec`` holds every
knob; each field carries ``metadata`` (label, group, min, max, step, kind) so a UI can build its controls from
``dataclasses.fields`` without a line of hand-written UI per knob.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, fields, replace
from typing import Any, Optional

import numpy as np

__all__ = ['ThermalSpec', 'ThermalSetting', 'Resolved', 'GROUPS', 'heat', 'resolve', 'apply', 'comfortBand', 'parse', 'parseTemperature',
           'gradient', 'hexToRgb', 'rgbToHex', 'mixOklab', 'DEFAULT_COMFORT', 'KEBAB', 'groups', 'baseOf']

#: The comfort band when `[Comfort]` of the config says nothing, in °C.
DEFAULT_COMFORT = (18.0, 26.0)
#: The ink the stops of `None` stand for when the caller gives none (the milk clock's).
DEFAULT_INK = '#fbf7ec'
#: The goo's own values the liquid knobs scale from, when the caller gives none (`TextEffect`'s defaults).
BASE = {'spread': 0.06, 'liquidity': 0.5, 'viscosity': 0.5, 'rim': 0.0, 'dome': 0.068, 'gloss': 0.0, 'wobble': 0.0, 'wobbleSpeed': 0.0,
        'wobbleSize': 0.3, 'hover': 0.0, 'hoverPeriod': 6.0}

GROUPS = ('Mapping', 'Gradient', 'Lava', 'Frost', 'Motion', 'Liquid')

Stops = tuple  # ((position, '#rrggbb' | None), ...)


def _f(default, label: str, group: str, low=None, high=None, step=None, kind: str = 'float', **extra):
	"""One knob: its default and what a UI needs to draw a control for it."""
	return field(default=default, metadata=dict(label=label, group=group, min=low, max=high, step=step, kind=kind, **extra))


@dataclass(frozen=True)
class ThermalSpec:
	"""Every temperature-reactive knob. Sizes are shares of the text's height, like the rest of ``text-effect``.
	``kind`` is ``float``, ``int``, ``bool``, ``optfloat`` (a number or none), ``colour``, ``stops`` (colour stops over a
	heat range) or ``choice``."""

	# -- Mapping: where the temperature sits --
	comfortLow: Optional[float] = _f(None, 'Comfort low (°C)', 'Mapping', -30, 45, 0.5, 'optfloat', note='None follows [Comfort] of the config')
	comfortHigh: Optional[float] = _f(None, 'Comfort high (°C)', 'Mapping', -30, 45, 0.5, 'optfloat', note='None follows [Comfort] of the config')
	frostBelow: float = _f(28.0, 'Frost below low (°C)', 'Mapping', 1, 60, 0.5, note='Degrees under the comfort low where the frost is full')
	lavaAbove: float = _f(18.0, 'Lava above high (°C)', 'Mapping', 1, 60, 0.5, note='Degrees over the comfort high where the lava is full')
	softness: float = _f(0.5, 'Transition softness', 'Mapping', 0, 1, 0.01, note='0 a linear ramp, 1 an eased one')
	curve: float = _f(1.0, 'Curve', 'Mapping', 0.4, 3.0, 0.05, note='Below 1 the look arrives early, above 1 late')
	seed: int = _f(7, 'Noise seed', 'Mapping', 0, 999, 1, 'int', note='Which crust, which crystals')

	# -- Gradient: the ink and the core through the range --
	ink: Stops = _f(((-1.0, '#d3ecff'), (-0.5, '#eaf5ff'), (0.0, None), (0.5, '#ffcb87'), (1.0, '#4a1308')),
	                'Ink colours', 'Gradient', -1, 1, None, 'stops', note='Heat -1 frost, 0 comfort, 1 lava; none keeps the ink')
	core: Stops = _f(((-1.0, '#5aa8ec'), (-0.4, '#a6d6f7'), (0.0, None), (0.3, '#ff6a14'), (0.7, '#ff7a14'), (1.0, '#ff9a22')),
	                 'Core colours', 'Gradient', -1, 1, None, 'stops', note='The glow of the middle of the strokes; none is the ink')

	# -- Lava --
	coreDepthHot: float = _f(0.075, 'Core depth', 'Lava', 0.01, 0.4, 0.005, note='How far in from the edge the core is fully reached')
	coreAmountHot: float = _f(1.0, 'Core amount', 'Lava', 0, 1, 0.01)
	glowRadius: float = _f(0.2, 'Glow radius', 'Lava', 0, 0.8, 0.01, note='The halo past the edge')
	glowStrength: float = _f(0.8, 'Glow strength', 'Lava', 0, 2, 0.01)
	emberBloom: float = _f(0.7, 'Ember bloom', 'Lava', 0, 2, 0.01, note='Hot cracks spill light, in linear light')
	crustCoverage: float = _f(0.58, 'Crust coverage', 'Lava', 0, 1, 0.01, note='The share of the surface under cooled skin')
	crustScale: float = _f(0.2, 'Crust scale', 'Lava', 0.03, 0.8, 0.005, note='The size of a plate')
	crustContrast: float = _f(0.88, 'Crust contrast', 'Lava', 0, 1, 0.01, note='How dark the skin is against the core')
	crustCracks: float = _f(0.6, 'Crack glow', 'Lava', 0, 2, 0.01, note='How brightly the cracks show the hot core')
	crustColour: str = _f('#1c0907', 'Crust colour', 'Lava', kind='colour')
	crackColour: str = _f('#ffd36a', 'Crack colour', 'Lava', kind='colour')

	# -- Frost --
	coreDepthCold: float = _f(0.1, 'Core depth', 'Frost', 0.01, 0.4, 0.005)
	coreAmountCold: float = _f(0.55, 'Core amount', 'Frost', 0, 1, 0.01, note='How blue the thick middle of the ice is')
	frostCoverage: float = _f(0.8, 'Frost coverage', 'Frost', 0, 1, 0.01, note='How much of the edge is rimed')
	frostWhiteness: float = _f(0.88, 'Whiteness', 'Frost', 0, 1, 0.01)
	frostTint: str = _f('#d6ecff', 'Frost tint', 'Frost', kind='colour')
	frostThickness: float = _f(0.014, 'Thickness', 'Frost', 0, 0.1, 0.001, note='The rime that grows outward from the edge')
	rimeWidth: float = _f(0.045, 'Rime width', 'Frost', 0.005, 0.3, 0.005, note='How far in from the edge the rime reaches')
	rimeScale: float = _f(0.03, 'Rime noise scale', 'Frost', 0.005, 0.2, 0.005)
	crystalCount: int = _f(80, 'Crystal count', 'Frost', 0, 400, 1, 'int')
	crystalLength: float = _f(0.11, 'Crystal length', 'Frost', 0, 0.4, 0.005)
	crystalBranching: float = _f(0.65, 'Crystal branching', 'Frost', 0, 1, 0.01)
	crystalSparkle: float = _f(0.6, 'Sparkle', 'Frost', 0, 1, 0.01)

	# -- Motion: how the goo moves at each end (the amount at full heat; between, it eases in) --
	wobbleHot: float = _f(0.012, 'Lava wobble', 'Motion', 0, 0.1, 0.001, note='How far the edge churns')
	wobbleSizeHot: float = _f(0.7, 'Lava ripple size', 'Motion', 0.05, 2, 0.05)
	wobbleSpeedHot: float = _f(0.2, 'Lava wobble speed', 'Motion', 0, 2, 0.01, note='Wobbles a second: slow and thick')
	floatHot: float = _f(0.025, 'Lava float', 'Motion', 0, 0.2, 0.001)
	floatPeriodHot: float = _f(9.0, 'Lava float period (s)', 'Motion', 2, 30, 0.5)
	wobbleCold: float = _f(0.0, 'Frost wobble', 'Motion', 0, 0.1, 0.001, note='Frost is nearly still')
	wobbleSpeedCold: float = _f(0.03, 'Frost wobble speed', 'Motion', 0, 2, 0.01)
	floatCold: float = _f(0.0, 'Frost float', 'Motion', 0, 0.2, 0.001)
	animationSpeed: float = _f(1.0, 'Animation speed', 'Motion', 0, 4, 0.05, note='Multiplies every speed above and the crust flow')
	flowSpeed: float = _f(0.12, 'Crust flow', 'Motion', 0, 1, 0.01, note='How far the crust slides over a loop, in plates')
	flowDirection: float = _f(90.0, 'Flow direction (°)', 'Motion', 0, 360, 1, note='0 right, 90 up')

	# -- Liquid: how the goo itself changes (multipliers and additions at full heat) --
	spreadHot: float = _f(1.7, 'Hot spread ×', 'Liquid', 0.1, 4, 0.05, note='Swollen and soft')
	spreadCold: float = _f(0.45, 'Cold spread ×', 'Liquid', 0.1, 4, 0.05, note='Crisp: the letters hug their shape')
	liquidityHot: float = _f(0.3, 'Hot liquidity +', 'Liquid', -1, 1, 0.01)
	liquidityCold: float = _f(-0.4, 'Cold liquidity +', 'Liquid', -1, 1, 0.01)
	viscosityHot: float = _f(0.35, 'Hot viscosity +', 'Liquid', -1, 1, 0.01, note='Thick, round, sluggish')
	viscosityCold: float = _f(-0.4, 'Cold viscosity +', 'Liquid', -1, 1, 0.01, note='Sharp-edged')
	domeHot: float = _f(1.35, 'Hot dome ×', 'Liquid', 0.1, 4, 0.05)
	domeCold: float = _f(0.55, 'Cold dome ×', 'Liquid', 0.1, 4, 0.05)
	rimHot: float = _f(0.05, 'Hot rim +', 'Liquid', 0, 2, 0.01)
	rimCold: float = _f(0.75, 'Cold rim +', 'Liquid', 0, 2, 0.01, note='The icy light at the edge')
	glossHot: float = _f(0.0, 'Hot gloss +', 'Liquid', 0, 2, 0.01)
	glossCold: float = _f(0.55, 'Cold gloss +', 'Liquid', 0, 2, 0.01)


_FIELDS = {f.name: f for f in fields(ThermalSpec)}
#: Every field's YAML key: `crustCoverage` is written `crust-coverage`.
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


def gradient(stops, x, ink=DEFAULT_INK):
	"""The colour of `stops` ((position, hex or None), ...) at `x` (a number or an array), mixed in Oklab, as encoded
	sRGB with shape ``x.shape + (3,)``. A stop of ``None`` is `ink`. Outside the stops the end colours hold."""
	stops = sorted(stops, key=lambda s: s[0])
	inkRGB = hexToRgb(ink) if not isinstance(ink, tuple) else ink
	pos = np.array([float(p) for p, _ in stops])
	lab = toOklab(np.array([hexToRgb(c) if c is not None else inkRGB for _, c in stops]))
	x = np.asarray(x, np.float64)
	out = np.stack([np.interp(x, pos, lab[:, i]) for i in range(3)], axis=-1)
	return fromOklab(out)


# -- the mapping --

def comfortBand() -> tuple[float, float]:
	"""``(low, high)`` in °C: `[Comfort]` of the user's config, else 18 and 26."""
	try:
		from LevityDash.lib.config import userConfig
		if userConfig.has_section('Comfort') and (userConfig.has_option('Comfort', 'low') or userConfig.has_option('Comfort', 'high')):
			from LevityDash.lib.ui.colors import comfort
			low, high = comfort.configured()
			# one end alone moves that end only: the other keeps this module's own band
			if not userConfig.has_option('Comfort', 'low'):
				low = min(DEFAULT_COMFORT[0], high - 1.0)
			if not userConfig.has_option('Comfort', 'high'):
				high = max(DEFAULT_COMFORT[1], low + 1.0)
			return float(low), float(high)
	except Exception:  # noqa: BLE001 - no config (a test, a lab): the built-in band
		pass
	return DEFAULT_COMFORT


def _smoothstep(a, b, x):
	t = np.clip((np.asarray(x, np.float64) - a) / (b - a), 0.0, 1.0)
	return t * t * (3.0 - 2.0 * t)


def heat(spec: ThermalSpec, temp, low: Optional[float] = None, high: Optional[float] = None):
	"""Where `temp` (°C, a number or an array) sits: -1 at the frost threshold and below, +1 at the lava threshold and
	above, exactly 0 inside the comfort band, never decreasing with the temperature. `low` and `high` default to the
	spec's own override, then to `comfortBand()`."""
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
	t = np.asarray(temp, np.float64)
	hot = np.clip((t - high) / max(spec.lavaAbove, 1e-6), 0.0, 1.0)
	cold = np.clip((low - t) / max(spec.frostBelow, 1e-6), 0.0, 1.0)
	out = []
	for x in (hot, cold):
		eased = x + (x * x * (3.0 - 2.0 * x) - x) * spec.softness
		out.append(np.power(np.clip(eased, 0.0, 1.0), spec.curve))
	result = out[0] - out[1]
	return float(result) if result.ndim == 0 else result


# -- what the heat turns into --

@dataclass(frozen=True)
class Resolved:
	"""The result of ``resolve``. ``overrides`` are `TextEffect` field names (goo), ``overlay`` the parameters of
	``thermal_overlay`` (None where a layer is off), ``motion`` the wobble and float amounts (also `TextEffect` names)
	and the animation's own speed and flow."""
	heat: float
	temperature: float
	overrides: dict
	overlay: dict
	motion: dict

	@property
	def neutral(self) -> bool:
		"""True inside the comfort band: nothing changes, so the goo is exactly the one without a thermal key."""
		return self.heat == 0.0

	@property
	def animated(self) -> bool:
		return bool(self.motion.get('flow')) or bool(self.motion.get('wobbleSpeed'))


def _lerp(a, b, t):
	return a + (b - a) * t


def resolve(spec: ThermalSpec, temp_c: float, low: Optional[float] = None, high: Optional[float] = None, ink=None, base: Optional[dict] = None) -> Resolved:
	"""Everything the temperature `temp_c` (°C) asks for. `ink` (hex, the label's own colour) fills the ``None`` stops;
	`base` holds the goo's own ``spread``, ``liquidity``, ``viscosity``, ``rim``, ``dome``, ``gloss`` the liquid knobs scale
	from (`BASE` for any left out). Pure: the same numbers give the same result."""
	h = float(heat(spec, temp_c, low, high))
	if h == 0.0:
		return Resolved(0.0, float(temp_c), {}, {}, {})
	b = {**BASE, **(base or {})}
	inkRGB = hexToRgb(ink if ink is not None else DEFAULT_INK)
	hot, cold = max(h, 0.0), max(-h, 0.0)
	w = hot or cold   # how far from comfort: 0..1
	sign = 'Hot' if hot else 'Cold'

	def pick(name):
		return getattr(spec, name + sign)

	overrides = {
		'ink': rgbToHex(gradient(spec.ink, h, inkRGB)),
		'core': rgbToHex(gradient(spec.core, h, inkRGB)),
		'coreAmount': float(_lerp(0.0, pick('coreAmount'), _smoothstep(0.0, 0.35, w))),
		'coreDepth': float(pick('coreDepth')),
		'spread': float(b['spread'] * math.exp(math.log(max(pick('spread'), 1e-3)) * w)),
		'liquidity': float(np.clip(b['liquidity'] + pick('liquidity') * w, 0.0, 1.0)),
		'viscosity': float(np.clip(b['viscosity'] + pick('viscosity') * w, 0.0, 1.0)),
		'dome': float(b['dome'] * math.exp(math.log(max(pick('dome'), 1e-3)) * w)),
		'rim': float(np.clip(b['rim'] + pick('rim') * w, 0.0, 2.0)),
		'gloss': float(np.clip(b['gloss'] + pick('gloss') * w, 0.0, 2.0)),
	}
	speed = spec.animationSpeed
	motion = {
		'wobble': float(pick('wobble') * w), 'wobbleSize': float(spec.wobbleSizeHot),
		'wobbleSpeed': float(pick('wobbleSpeed') * speed * w) if (pick('wobble') * w) > 0 else 0.0,
		'hover': float(pick('float') * w), 'hoverPeriod': float(spec.floatPeriodHot / max(speed, 1e-3)),
		'speed': float(speed),
		'flow': float(spec.flowSpeed * speed) if hot > 0.2 else 0.0,
		'flowDirection': float(spec.flowDirection),
	}
	if motion['hover'] <= 0:
		motion['hoverPeriod'] = BASE['hoverPeriod']

	overlay: dict = {'seed': int(spec.seed), 'heat': h}
	crustOn = _smoothstep(0.12, 0.6, hot)
	crustShare = crustOn * (1.0 - 0.3 * _smoothstep(0.75, 1.0, hot))   # fully molten: a little less skin
	crackRGB = hexToRgb(spec.crackColour)
	coreHot = gradient(spec.core, max(hot, 0.5), inkRGB)
	overlay['crust'] = ({
		'coverage': float(spec.crustCoverage * crustShare), 'scale': float(spec.crustScale), 'contrast': float(spec.crustContrast),
		'cracks': float(spec.crustCracks), 'skin': hexToRgb(spec.crustColour),
		'crack': tuple(float(v) for v in mixOklab(crackRGB, coreHot, 0.5 * _smoothstep(0.5, 1.0, hot))),
		'strength': float(crustOn), 'flowDirection': float(spec.flowDirection), 'flowAmount': float(spec.flowSpeed * speed),
	} if hot > 0.1 and spec.crustCoverage > 0 else None)
	haloOn = _smoothstep(0.15, 0.8, hot)
	overlay['halo'] = ({'radius': float(spec.glowRadius), 'strength': float(spec.glowStrength * haloOn),
	                    'color': tuple(float(v) for v in gradient(spec.core, 0.3 + 0.3 * hot, inkRGB))}
	                   if hot > 0.1 and spec.glowRadius > 0 and spec.glowStrength > 0 else None)
	overlay['bloom'] = ({'radius': float(spec.glowRadius * 0.45), 'strength': float(spec.emberBloom * haloOn)}
	                    if hot > 0.1 and spec.emberBloom > 0 else None)
	frostOn = _smoothstep(0.08, 0.6, cold)
	tint = hexToRgb(spec.frostTint)
	overlay['frost'] = ({
		'coverage': float(spec.frostCoverage * frostOn), 'whiteness': float(spec.frostWhiteness), 'tint': tint,
		'thickness': float(spec.frostThickness * frostOn), 'width': float(spec.rimeWidth * (0.4 + 0.6 * frostOn)),
		'scale': float(spec.rimeScale), 'sparkle': float(spec.crystalSparkle), 'strength': float(frostOn),
	} if cold > 0.05 and spec.frostCoverage > 0 else None)
	crystalsOn = _smoothstep(0.3, 0.9, cold)
	overlay['crystals'] = ({
		'count': int(round(spec.crystalCount * crystalsOn)), 'length': float(spec.crystalLength * (0.5 + 0.5 * crystalsOn)),
		'branching': float(spec.crystalBranching), 'sparkle': float(spec.crystalSparkle), 'tint': tint, 'strength': float(crystalsOn),
	} if cold > 0.3 and spec.crystalCount > 0 and spec.crystalLength > 0 else None)
	overlay['reach'] = overlayReach(overlay)
	return Resolved(h, float(temp_c), overrides, overlay, motion)


def overlayReach(overlay: dict) -> float:
	"""How far past the edge the overlay paints, a share of the text's height: the picture is padded by this much."""
	reach = 0.0
	if (halo := overlay.get('halo')):
		reach = max(reach, halo['radius'] * 1.6)
	if (bloom := overlay.get('bloom')):
		reach = max(reach, bloom['radius'] * 2.5)
	if (frost := overlay.get('frost')):
		reach = max(reach, frost['thickness'] * 2.5)
	if (crystals := overlay.get('crystals')) and crystals['count'] > 0:
		reach = max(reach, crystals['length'] * 1.15)
	return reach


def apply(effect, resolved: Resolved, still: bool = False):
	"""`effect` (a goo `TextEffect`) with the resolved overrides and motion laid over it: the goo to draw. A
	neutral result gives `effect` back unchanged. Wobble and float the effect already has are kept when larger. `still` leaves the motion out (a thumbnail, a drag)."""
	if resolved.neutral:
		return effect
	changes = {k: v for k, v in resolved.overrides.items() if k != 'ink'}   # the ink is the label's own, not a goo field
	m = resolved.motion
	if still:
		return replace(effect, **changes)
	if m.get('wobble', 0) > effect.wobble:
		changes.update(wobble=m['wobble'], wobbleSize=m['wobbleSize'], wobbleSpeed=max(m['wobbleSpeed'], effect.wobbleSpeed),
		               wobbleFrames=min(effect.wobbleFrames, 6))   # each picture carries the overlay: fewer of them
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

	def withTemperature(self, temp: float) -> 'ThermalSetting':
		return replace(self, temperature=float(temp))

	def encode(self) -> dict:
		out: dict = {'temperature': round(self.temperature, 2)}
		defaults = ThermalSpec()
		for f in fields(ThermalSpec):
			value, default = getattr(self.spec, f.name), getattr(defaults, f.name)
			if value != default:
				if f.metadata['kind'] == 'stops':
					value = {float(p): c for p, c in value}
				out[KEBAB[f.name]] = value
		return out


_TEMP = re.compile(r'^\s*([-+]?(?:\d+\.?\d*|\.\d+))\s*°?\s*([cCfFkK]?)\s*$')


def parseTemperature(value: Any) -> float:
	"""A temperature in °C from a number, or text like ``31``, ``88°F``, ``300K``. A key (``environment.temperature``) is the
	hook for a live temperature, not built yet."""
	if isinstance(value, bool):
		raise ValueError(f'thermal temperature must be a number, not {value!r}')
	if isinstance(value, (int, float)):
		number, unit = float(value), 'C'
	elif isinstance(value, str):
		match = _TEMP.match(value)
		if not match:
			# HOOK: binding `temperature` to a live data key (a value source of the item) goes here. Not implemented:
			# the engine takes a number, and `TextEffectLayer._thermalTemperature` is the one place that would read a key.
			raise ValueError(f'thermal temperature must be a number in °C (like 31 or 88°F); binding it to a key is not built yet: {value!r}')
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


def _stops(value, name: str, low: float, high: float) -> tuple:
	if isinstance(value, dict):
		items = list(value.items())
	elif isinstance(value, (list, tuple)):
		items = []
		for item in value:
			if isinstance(item, dict) and 'at' in item:
				items.append((item['at'], item.get('color', item.get('colour'))))
			elif isinstance(item, (list, tuple)) and len(item) == 2:
				items.append((item[0], item[1]))
			else:
				raise ValueError(f'thermal {name} stops are {{heat: colour}} or [heat, colour] pairs, not {item!r}')
	else:
		raise ValueError(f'thermal {name} must be a mapping of heat to colour, not {value!r}')
	if not items:
		raise ValueError(f'thermal {name} needs at least one colour stop')
	out = []
	for position, colour in items:
		position = _number(position, f'{name} position', low, high)
		if colour is not None and str(colour).strip().lower() not in ('none', 'null', 'ink'):
			hexToRgb(colour)
			out.append((position, rgbToHex(hexToRgb(colour)) if not str(colour).startswith('#') else str(colour).lower()))
		else:
			out.append((position, None))
	out.sort(key=lambda s: s[0])
	if len({p for p, _ in out}) != len(out):
		raise ValueError(f'thermal {name} has two stops at the same heat')
	return tuple(out)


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
	if 'temperature' not in value:
		raise ValueError('thermal needs a temperature (°C), like thermal: {temperature: 31}')
	kwargs: dict = {}
	for key, raw in value.items():
		if key == 'temperature':
			continue
		name = _FROM_KEBAB[key]
		meta = _FIELDS[name].metadata
		kind = meta['kind']
		if kind == 'stops':
			kwargs[name] = _stops(raw, key, meta['min'], meta['max'])
		elif kind == 'colour':
			hexToRgb(raw)
			kwargs[name] = str(raw).lower()
		elif kind == 'optfloat':
			kwargs[name] = None if raw is None else _number(raw, key, meta['min'], meta['max'])
		else:
			kwargs[name] = _number(raw, key, meta['min'], meta['max'], integer=kind == 'int')
	spec = ThermalSpec(**kwargs)
	if spec.comfortLow is not None and spec.comfortHigh is not None and not spec.comfortLow < spec.comfortHigh:
		raise ValueError('thermal comfort-low must be below comfort-high')
	return ThermalSetting(parseTemperature(value['temperature']), spec)
