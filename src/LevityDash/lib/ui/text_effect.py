"""`text-effect` on a label: a lit look for the letters, drawn from the outline and not from a bitmap. Qt-free.

Styles:

- ``shadow``: a soft drop shadow thrown by the real sun (`lib/light.py`): it falls away from the sun, long and
  sideways when the sun is low, short and straight down at noon, and follows it through the day. At night the moon
  throws a faint one; with no light there is no shadow.
- ``emboss``: the letters stand out of the surface: a bright edge on the lit side and a dark one opposite.
- ``deboss``: the same, pressed in (an engraving).
- ``bevel``: the letters have a chamfered edge, lit on the side toward the light and dark on the other.
- ``extrude``: solid 3D letters: the face is extruded away from the light, with a darker side.
- ``goo``: gooey letters: the gaps between neighbouring letters fill in with rounded blobs where they are close.

Written as a style name, a style and a depth (``shadow 0.08``), or a mapping::

	text-effect: shadow
	text-effect: {style: extrude, depth: 0.12, light: top-left, color: "#334"}

A list stacks several (``[goo, bevel, shadow]``): when one of them is ``goo`` the others are built from the gooey
shape, so a bevel and a shadow follow the blob and not the letters.

Keys: ``style``; ``depth`` (how far the effect reaches, as a share of the text's height; every style has its own
default); ``softness`` (``shadow`` only, the blur as a share of the height); ``light`` (``sun``, ``top``, ``top-left``,
``top-right`` or ``{azimuth, altitude}``; ``shadow`` defaults to ``sun``, the others to ``top-left``); ``wobble``, ``wobble-size`` and ``wobble-speed`` (``goo`` only: how far the blob's outer edge wobbles, how big the
ripples are (both shares of the height) and how many wobbles a second; the letters themselves stay put); ``color`` (the
shadow, the dark side or the extruded side; black or a darker tone of the text when unset); ``spread`` (``bevel``
only: how large and soft its shading is, a share of the height; 0 is a crisp edge); ``liquidity`` (``goo``, 0 to 1: how readily the letters flow together), ``viscosity`` (``goo``, 0 to 1: watery and crisp to thick, round and sluggish), ``spread`` (``goo``: how far the liquid reaches past the letters; ``depth`` when unset), ``blur`` / ``blur-shape`` (box, tent, gaussian or exponential) / ``blur-aspect`` (``goo``: the finish blur's size, kernel and height over width) and ``smooth`` (``goo``: a last softening of the edge); ``strength`` (0 to 3,
how visible, default 1; past 1 it overdrives the lit and dark edges). Sizes are always shares of the text's height, never pixels.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

__all__ = ['BLUR_SHAPES', 'STYLES', 'DEFAULT_DEPTH', 'TextEffect', 'parse', 'parseAll']

STYLES = ('none', 'shadow', 'emboss', 'deboss', 'bevel', 'extrude', 'goo')
#: How far each style reaches, as a share of the text's height.
DEFAULT_DEPTH = {'shadow': 0.07, 'emboss': 0.03, 'deboss': 0.03, 'bevel': 0.035, 'extrude': 0.14, 'goo': 0.06}
DEFAULT_SOFTNESS = 0.05
#: The kernels the goo's finish blur can use.
BLUR_SHAPES = ('box', 'tent', 'gaussian', 'exponential')
_KEYS = {'style', 'depth', 'softness', 'spread', 'light', 'color', 'strength', 'wobble', 'wobble-speed', 'wobble-size', 'edge', 'cut', 'range', 'blur', 'erode', 'liquidity', 'viscosity', 'blur-shape', 'blur-aspect', 'smooth'}


@dataclass(frozen=True)
class TextEffect:
	style: str
	depth: float = None
	softness: float = DEFAULT_SOFTNESS
	light: Any = None        # None: the style's own (the sun for a shadow, top-left otherwise)
	color: Any = None
	strength: float = 1.0
	spread: float = 0.0        # bevel only: how large and soft the shading is, a share of the text height
	wobble: float = 0.0        # goo only: how far the blob's outer edge wobbles, a share of the text height
	wobbleSpeed: float = 0.0   # goo only: wobbles per second; 0 is a frozen, irregular edge
	wobbleSize: float = 0.3    # goo only: the size of one ripple of the edge, a share of the text height
	edge: float = 0.5          # goo only: 0 a melting, soft edge; 1 a crisp cut edge
	cut: Optional[float] = None    # goo only: the finish cut through the blurred picture, 0-1; None follows `liquidity`
	range: Optional[float] = None  # goo only: how narrow the finish cut is, 0-1; None follows `viscosity`
	blur: float = 0.0         # goo only: the finish blur, a share of the text height; 0 follows `depth`
	erode: float = 0.03       # goo only: how far the solid core pulls in from the letters, a share of the height
	liquidity: float = 0.5    # goo only: how readily the letters flow together, 0 stiff (they hug their shapes) to 1 runny
	viscosity: float = 0.5    # goo only: how thick it is, 0 watery (crisp, thin necks, lively) to 1 syrup (round, soft, sluggish)
	blurShape: str = 'gaussian'  # goo only: the kernel of the finish blur: box, tent, gaussian or exponential
	blurAspect: float = 1.0   # goo only: the finish blur's height over its width: above 1 it pools downward like a drip
	smooth: float = 0.0       # goo only: a last softening of the edge after the cut, a share of the text height

	def __post_init__(self):
		if self.depth is None:
			object.__setattr__(self, 'depth', DEFAULT_DEPTH[self.style])

	# -- what the goo's three physical controls come to (an explicit `cut`, `range` or `blur` wins) --

	@property
	def gooReach(self) -> float:
		"""How far the liquid reaches past the letters, a share of the height: `spread`, else `depth`."""
		return self.spread if self.style == 'goo' and self.spread > 0 else self.depth

	@property
	def gooCut(self) -> float:
		"""Where the finish cut starts. Liquidity moves the level of the contour (the middle of the cut) and viscosity
		only how wide the cut is around it, so the two do not change each other's volume."""
		if self.cut is not None:
			return self.cut
		# thick liquid clings: a wider blur thins a stroke's peak, so the level eases down with viscosity to keep it whole
		return max(0.0, 1.0 - 0.6 * self.liquidity - 0.3 * (self.viscosity - 0.5) - self.gooRange / 2)

	@property
	def gooRange(self) -> float:
		return self.range if self.range is not None else 0.1 + 0.2 * self.viscosity

	@property
	def gooBlur(self) -> float:
		return self.blur if self.blur > 0 else self.gooReach * 0.6 * (0.4 + 1.2 * self.viscosity)

	@property
	def gooWobble(self) -> float:
		"""The wobble's amplitude: thick liquid ripples less."""
		return self.wobble * (1.3 - 0.6 * self.viscosity)

	@property
	def gooWobbleSpeed(self) -> float:
		"""The wobble's speed: thick liquid moves slower."""
		return self.wobbleSpeed * (1.5 - self.viscosity)

	@property
	def usesSun(self) -> bool:
		"""True when the picture follows the real light, so it has to be refreshed as the sun moves."""
		return self.light == 'sun' or (self.light is None and self.style == 'shadow')

	def encode(self) -> str | dict:
		out = {'style': self.style}
		if self.depth != DEFAULT_DEPTH[self.style]:
			out['depth'] = self.depth
		if self.softness != DEFAULT_SOFTNESS:
			out['softness'] = self.softness
		for key in ('light', 'color'):
			if getattr(self, key) is not None:
				out[key] = getattr(self, key)
		if self.strength != 1.0:
			out['strength'] = self.strength
		if self.spread:
			out['spread'] = self.spread
		if self.wobble:
			out['wobble'] = self.wobble
		if self.wobbleSpeed:
			out['wobble-speed'] = self.wobbleSpeed
		if self.wobbleSize != 0.3:
			out['wobble-size'] = self.wobbleSize
		if self.edge != 0.5:
			out['edge'] = self.edge
		if self.cut is not None:
			out['cut'] = self.cut
		if self.range is not None:
			out['range'] = self.range
		for key, attr, default in (('liquidity', 'liquidity', 0.5), ('viscosity', 'viscosity', 0.5), ('blur-shape', 'blurShape', 'gaussian'),
		                           ('blur-aspect', 'blurAspect', 1.0), ('smooth', 'smooth', 0.0)):
			if getattr(self, attr) != default:
				out[key] = getattr(self, attr)
		if self.blur:
			out['blur'] = self.blur
		if self.erode != 0.03:
			out['erode'] = self.erode
		return self.style if len(out) == 1 else out


def _share(value: Any, name: str, top: float = 1.0) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float, str)):
		raise ValueError(f'text-effect {name} must be a number, not {value!r}')
	text = str(value).strip()
	if text.endswith('%'):
		number = float(text[:-1]) / 100
	elif re.search(r'[a-z]', text, re.I):
		raise ValueError(f'text-effect {name} is a share of the text height (0.05 or 5%), never a size in pixels: {value!r}')
	else:
		number = float(text)
	if not 0 <= number <= top:
		raise ValueError(f'text-effect {name} must be between 0 and {top:g}, not {value!r}')
	return number


def parseAll(value: Any) -> tuple[TextEffect, ...]:
	"""The effects a dashboard wrote: one, or a list stacked in order (``[goo, bevel, shadow]``). Empty for none."""
	if isinstance(value, (list, tuple)):
		return tuple(effect for item in value if (effect := parse(item)) is not None)
	effect = parse(value)
	return (effect,) if effect is not None else ()


def parse(value: Any) -> Optional[TextEffect]:
	"""An effect from what a dashboard wrote, or ``None`` for no effect. Raises ``ValueError`` with the reason."""
	if value is None or value is False:
		return None
	if isinstance(value, TextEffect):
		return value
	fields: dict = {}
	if isinstance(value, str):
		words = value.strip().split()
		style = words[0].lower() if words else ''
		if len(words) > 2:
			raise ValueError(f'text-effect is a style and a depth, like "shadow 0.08", not {value!r}')
		if len(words) == 2:
			fields['depth'] = _share(words[1], 'depth', 0.5)
	elif isinstance(value, dict):
		unknown = set(value) - _KEYS
		if unknown:
			raise ValueError(f'text-effect takes {", ".join(sorted(_KEYS))}, not {", ".join(sorted(map(str, unknown)))}')
		style = str(value.get('style', '')).strip().lower()
		if 'depth' in value:
			fields['depth'] = _share(value['depth'], 'depth', 0.5)
		if 'softness' in value:
			fields['softness'] = _share(value['softness'], 'softness', 0.5)
		if 'strength' in value:
			fields['strength'] = _share(value['strength'], 'strength', top=3.0)
		if 'spread' in value:
			fields['spread'] = _share(value['spread'], 'spread', 0.5)
		if 'wobble' in value:
			fields['wobble'] = _share(value['wobble'], 'wobble', 0.3)
		if 'wobble-size' in value:
			fields['wobbleSize'] = _share(value['wobble-size'], 'wobble-size', 2.0)
			if fields['wobbleSize'] <= 0:
				raise ValueError('text-effect wobble-size must be above 0')
		if 'edge' in value:
			fields['edge'] = _share(value['edge'], 'edge')
		if 'cut' in value:
			fields['cut'] = _share(value['cut'], 'cut')
		if 'erode' in value:
			fields['erode'] = _share(value['erode'], 'erode', 0.5)
		if 'range' in value:
			fields['range'] = _share(value['range'], 'range')
			if fields['range'] <= 0:
				raise ValueError('text-effect range must be above 0')
		if 'blur' in value:
			fields['blur'] = _share(value['blur'], 'blur', 0.2)
		for key, attr in (('liquidity', 'liquidity'), ('viscosity', 'viscosity')):
			if key in value:
				fields[attr] = _share(value[key], key)
		if 'smooth' in value:
			fields['smooth'] = _share(value['smooth'], 'smooth', 0.2)
		if 'blur-aspect' in value:
			aspect = value['blur-aspect']
			if isinstance(aspect, bool) or not isinstance(aspect, (int, float)) or not 0.25 <= aspect <= 4:
				raise ValueError(f'text-effect blur-aspect is the blur\'s height over its width, 0.25 to 4, not {aspect!r}')
			fields['blurAspect'] = float(aspect)
		if 'blur-shape' in value:
			shape = str(value['blur-shape']).strip().lower()
			if shape not in BLUR_SHAPES:
				raise ValueError(f'text-effect blur-shape must be {", ".join(BLUR_SHAPES)}, not {value["blur-shape"]!r}')
			fields['blurShape'] = shape
		if 'wobble-speed' in value:
			speed = value['wobble-speed']
			if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0 <= speed <= 4:
				raise ValueError(f'text-effect wobble-speed is wobbles per second, 0 to 4, not {speed!r}')
			fields['wobbleSpeed'] = float(speed)
		if value.get('color') is not None:
			fields['color'] = value['color']
		if value.get('light') is not None:
			from LevityDash.lib import light as lightlib
			lightlib.parse(value['light'])  # raises for a light that does not exist
			fields['light'] = value['light']
	else:
		raise ValueError(f'text-effect must be {", ".join(STYLES)}, not {value!r}')
	if style not in STYLES:
		raise ValueError(f'text-effect must be {", ".join(STYLES)}, not {style!r}')
	if style == 'none':
		return None
	return TextEffect(style, **fields)
