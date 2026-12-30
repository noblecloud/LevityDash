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
- ``readable``: keeps the label readable over the sky: the ink moves toward white over a darker sky or black over a lighter
  one just far enough to read, with a soft halo only for the mid greys where that is not enough (`lib/ui/readability.py`).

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
only: how large and soft its shading is, a share of the height; 0 is a crisp edge); ``liquidity`` (``goo``, 0 to 1: how readily the letters flow together), ``viscosity`` (``goo``, 0 to 1: watery and crisp to thick, round and sluggish), ``spread`` (``goo``: how far the liquid reaches past the letters; ``depth`` when unset), ``blur`` / ``blur-shape`` (box, tent, gaussian or exponential) / ``blur-aspect`` (``goo``: the finish blur's size, kernel and height over width) and ``smooth`` (``goo``: a last softening of the edge);
``model`` (``goo``: ``field``, the default, sums a pull from every part of the letters like metaballs, so parts join only
where they are close; ``ramp`` is the older nearest-letter ramp, blurred and cut with ``cut``/``range``/``edge``);
``merge`` and ``round`` (``goo`` field: how far apart parts still join, and how much corners and necks round off;
``liquidity`` and ``viscosity`` set them when unset); ``finish-cut`` and ``finish-range`` (``goo`` field: the threshold
after the finish ``blur``, its own knob); ``supersample`` (``goo``: 1 to 4, built finer and scaled down);
``shading``, ``gloss``, ``shine``, ``rim``, ``ambient``, ``dome``, ``relief`` (``goo`` lit as a rounded surface, see the docs);
``tone`` (``goo``: the colour of the shaded side; a darker, softer version of the ink when unset), ``shade`` (``goo``, 0 to 3:
how strongly the surface is shaded, 1 when unset) and ``cast``, ``cast-softness``, ``cast-color``, ``cast-strength`` (``goo``: its own cast shadow, as
``depth``, ``softness``, ``color`` and ``strength`` of a stacked ``shadow``; ``cast`` 0 is none): a goo with a ``tone`` or ``shade`` is lit as a rounded
surface and one with a ``cast`` throws its shadow without a stacked ``bevel`` or ``shadow`` (those still work and win);
``icon`` (``goo``, a clock: the current weather as a gooey icon that runs into the first digit from the left; ``true``, a key, or
``{key, kind, size, gap, neck}``, see ``frontends/PySide/gooicon.py``);
``wobble-frames``; ``thermal`` (``goo``, opt-in: ``{temperature: 34, ...}``, the goo turns to hot wax when warm and to frosted solid letters when cold, in the temperature scale's colour,
see ``lib/ui/thermal.py``; nothing changes without it); ``float`` and ``float-period`` (``goo``: the blob hovers and slowly bobs over its shadow, which
stays on the ground and fades a little as the blob rises); ``strength`` (0 to 3,
how visible, default 1; past 1 it overdrives the lit and dark edges). Sizes are always shares of the text's height, never pixels.

**Looks** (``cloud``, ``water``, ``neon``, ``moss``, ``snow``, ``wind``, ``wool``, ``mercury``, ``wood``, ``fireflies``; ``lib/ui/textlooks``) replace the letters with a
picture of them made of something. They take ``style``, ``light`` and their own module's ``SETTINGS``, nothing else, except the colon's
``orbit`` keys and ``icon`` when the module sets ``ORBIT`` or ``ICON``, and the cast shadow's ``cast``, ``cast-softness``,
``cast-color`` and ``cast-strength`` keys when it sets ``CAST`` (``cloud``):::

	text-effect: {style: cloud, puff: 0.4, light: sun, cast: 0.09, cast-softness: 0.11, cast-strength: 0.6}

A look's cast shadow is the look's own picture blurred, moved down by ``cast`` and tinted ``cast-color``, laid behind it.

``fireflies`` is an **overlay** (``overlay = True`` in its module, ``TextEffect.isOverlay``): it stacks over the letters and any other
effect and never hides them, and in a list it is moved last. ``fairy`` (and ``firefly``) name its variants, so
``text-effect: [moss, {style: fairy, count: 8}]`` works without a second ``style`` key (the parser's ``style`` is the look's name).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

__all__ = ['BLUR_SHAPES', 'GOO_MODELS', 'GOO_SHADINGS', 'STYLES', 'DEFAULT_DEPTH', 'TextEffect', 'parse', 'parseAll']

STYLES = ('none', 'shadow', 'emboss', 'deboss', 'bevel', 'extrude', 'goo', 'readable')
#: How far each style reaches, as a share of the text's height.
DEFAULT_DEPTH = {'shadow': 0.07, 'emboss': 0.03, 'deboss': 0.03, 'bevel': 0.035, 'extrude': 0.14, 'goo': 0.06, 'readable': 0.06}
DEFAULT_SOFTNESS = 0.05
#: The kernels the goo's finish blur can use.
BLUR_SHAPES = ('box', 'tent', 'gaussian', 'exponential')
#: How the goo's shape is made: `field` sums a falloff from every part of the letters (metaballs), `ramp` is the older
#: single ramp from the nearest letter, blurred and cut.
GOO_MODELS = ('field', 'ramp')
#: How a goo with a bevel is lit: `surface` from a rounded height field (diffuse, gloss, rim), `strips` the flat bevel's
#: nested strips.
GOO_SHADINGS = ('surface', 'strips')
_KEYS = {'style', 'depth', 'softness', 'spread', 'light', 'color', 'strength', 'wobble', 'wobble-speed', 'wobble-size', 'edge', 'cut', 'range', 'blur', 'erode', 'liquidity', 'viscosity', 'blur-shape', 'blur-aspect', 'smooth',
         'model', 'merge', 'round', 'finish-cut', 'finish-range', 'supersample', 'shading', 'gloss', 'shine', 'rim', 'ambient',
         'dome', 'relief', 'wobble-frames', 'float', 'float-period', 'core', 'core-depth', 'core-amount', 'orbit', 'orbit-top', 'orbit-bottom', 'orbit-radius', 'thermal',
         'tone', 'shade', 'cast', 'cast-softness', 'cast-color', 'cast-strength', 'icon'}


#: The key a goo's `icon: true` follows: a WMO weather code.
ICON_KEY = 'environment.condition.weatherCode'
#: The icons a goo can show (`frontends/PySide/gooicon.py` draws them).
ICON_KINDS = ('clear', 'clear-night', 'partly', 'partly-night', 'cloud', 'fog', 'rain', 'storm', 'snow')


@dataclass(frozen=True)
class GooIcon:
	"""`icon` on a goo: the weather `key` it follows, or a fixed `kind`; its `size`, its `gap` to the first letter and how thick
	the `neck` between them is, as shares of the text's height."""
	key: str = ICON_KEY
	kind: Optional[str] = None
	size: float = 0.64
	gap: float = 0.075
	neck: float = 0.10

	def encode(self) -> bool | str | dict:
		out = {name: value for name, value, default in (('key', self.key, ICON_KEY), ('kind', self.kind, None), ('size', self.size, 0.64),
		                                                ('gap', self.gap, 0.075), ('neck', self.neck, 0.10)) if value != default}
		if not out:
			return True
		return out['key'] if set(out) == {'key'} else out


def _parseIcon(value: Any) -> Optional[GooIcon]:
	if value is None or value is False:
		return None
	if value is True:
		return GooIcon()
	if isinstance(value, GooIcon):
		return value
	if isinstance(value, str):
		return GooIcon(kind=value) if value in ICON_KINDS else GooIcon(key=value)
	if not isinstance(value, dict):
		raise ValueError(f'text-effect icon is true, a key, or a mapping, not {value!r}')
	if unknown := set(value) - {'key', 'kind', 'size', 'gap', 'neck'}:
		raise ValueError(f'text-effect icon takes key, kind, size, gap and neck, not {", ".join(sorted(map(str, unknown)))}')
	if (kind := value.get('kind')) is not None and kind not in ICON_KINDS:
		raise ValueError(f'text-effect icon kind is one of {", ".join(ICON_KINDS)}, not {kind!r}')
	key = value.get('key', ICON_KEY)
	if not isinstance(key, str) or not key:
		raise ValueError(f'text-effect icon key is a key, not {key!r}')
	sizes = {name: _share(value[name], f'icon {name}', top) for name, top in (('size', 1.5), ('gap', 0.5), ('neck', 0.5)) if name in value}
	if 'size' in sizes and sizes['size'] < 0.1:
		raise ValueError('text-effect icon size must be at least 0.1')
	return GooIcon(key, kind, **sizes)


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
	model: str = 'field'      # goo only: field (metaballs: every part of the letters pulls) or ramp (the older nearest-letter ramp)
	merge: Optional[float] = None   # goo field: how far apart two parts still flow together, a share of the height; None follows `liquidity`
	round: Optional[float] = None   # goo field: how much corners and necks are rounded, a share of the height; None follows `viscosity`
	finishCut: float = 0.5    # goo field: where the threshold after the finish `blur` cuts, 0-1 (lower keeps more)
	finishRange: float = 0.04  # goo field: how wide that threshold is, 0-1 (small is a crisp edge, large a soft one)
	supersample: int = 2      # goo: the picture is built this many times finer and scaled down, for a clean edge
	shading: str = 'surface'  # goo with a bevel: surface (a rounded height field, lit) or strips (the flat bevel's strips)
	gloss: float = 0.0        # goo surface: the specular highlight's strength, 0-2
	shine: float = 0.6        # goo surface: how tight the highlight is, 0 broad and satin to 1 a pin-point
	rim: float = 0.0          # goo surface: light at the rounded edge (as when a liquid glows at its rim), 0-2
	ambient: float = 0.0      # goo surface: lifts the shaded side, 0-1
	relief: float = 0.6       # goo surface: how high the dome stands for its width, 0.1 nearly flat to 2 steep
	dome: Optional[float] = None  # goo surface: how far in from the edge the surface curves, a share of the height; None is the bevel's depth
	wobbleFrames: int = 10    # goo: pictures in one wobble loop
	hover: float = 0.0        # goo, written `float`: how high the blob hovers and bobs over its shadow, a share of the height; 0 sits still
	hoverPeriod: float = 6.0  # goo, written `float-period`: seconds for one bob up and down
	core: Any = None          # goo surface: a colour the middle of the blob glows toward (a lava lamp); the edges keep the ink
	coreDepth: float = 0.14   # goo surface: how far in from the edge the core colour is reached, a share of the height
	coreAmount: float = 1.0   # goo surface: how far toward `core` the middle goes, 0-1
	orbit: float = 0.0        # goo, a clock's colon: the size of the nodules that circle its two dots (every 15 s the top one, every 60 s the bottom one), a share of a dot's radius; 0 is none
	orbitTop: float = 15.0    # goo orbit, written `orbit-top`: seconds for the top nodule to go round; 0 leaves that dot alone
	orbitBottom: float = 60.0 # goo orbit, written `orbit-bottom`: seconds for the bottom nodule to go round; 0 leaves that dot alone
	orbitRadius: Optional[float] = None  # goo orbit, written `orbit-radius`: how far the nodule's centre is from its dot's, in dot radii; None sits it just over the dot's edge
	thermal: Any = None       # goo, opt-in: a `lib/ui/thermal.ThermalSetting` (a temperature and its look); None leaves the goo exactly as it is
	tone: Any = None          # goo: the shaded side's colour; None derives it from the ink (a darker, softer version)
	shade: Optional[float] = None  # goo: how strongly the surface is shaded, 0-3; None is 1 (set either `tone` or `shade` and the goo is lit as a dome)
	cast: float = 0.0         # goo or a `CAST` look: the cast shadow's depth, a share of the height; 0 is none
	castSoftness: float = 0.08  # goo or a `CAST` look, written `cast-softness`: the cast shadow's blur, a share of the height
	castColor: Any = None     # goo or a `CAST` look, written `cast-color`: the cast shadow's colour; black when unset
	castStrength: float = 1.0  # goo or a `CAST` look, written `cast-strength`: how dark the cast shadow is, 0-3
	icon: Optional[GooIcon] = None  # goo: the weather as part of the liquid, left of the text; None is none
	look: tuple = ()          # looks only: what the dashboard set of the look's own `SETTINGS`, as sorted (name, value) pairs

	def __post_init__(self):
		if self.depth is None:
			object.__setattr__(self, 'depth', DEFAULT_DEPTH.get(self.style, 0.0))   # a look has no depth

	@property
	def isLook(self) -> bool:
		"""True for the styles of `lib/ui/textlooks`, which are pictures that replace the letters."""
		return self.style not in STYLES

	@property
	def isOverlay(self) -> bool:
		"""True for a look that stacks over the letters and other effects instead of replacing them (`fireflies`)."""
		if not self.isLook:
			return False
		try:
			from LevityDash.lib.ui import textlooks
			return bool(getattr(textlooks.load(self.style), 'overlay', False))
		except Exception:  # noqa: BLE001 - an unknown or broken look is not an overlay
			return False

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
	def gooMerge(self) -> float:
		"""Field model: the falloff length of each part's pull; two parts closer than about 1.4 of it join."""
		return self.merge if self.merge is not None else 0.004 + 0.03 * self.liquidity

	@property
	def gooRound(self) -> float:
		"""Field model: the softening of the shape's distance field: corners round off and necks thicken."""
		return self.round if self.round is not None else 0.004 + 0.03 * self.viscosity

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
		return self.light in (None, 'sun')   # unset is the sun for every style: everything reacts to it a little

	def encode(self) -> str | dict:
		out = {'style': self.style}
		if self.isLook:
			if self.light is not None:
				out['light'] = self.light
			out.update(self.look)
			for key, attr, default in (('orbit', 'orbit', 0.0), ('orbit-top', 'orbitTop', 15.0),
			                           ('orbit-bottom', 'orbitBottom', 60.0), ('orbit-radius', 'orbitRadius', None),
			                           ('cast', 'cast', 0.0), ('cast-softness', 'castSoftness', 0.08),
			                           ('cast-color', 'castColor', None), ('cast-strength', 'castStrength', 1.0)):
				if getattr(self, attr) != default:
					out[key] = getattr(self, attr)
			if self.icon is not None:
				out['icon'] = self.icon.encode()
			# a look with its own `style` setting (the fairies) encodes as that alias mapping, not just its look name
			return out if len(out) > 1 or 'style' in dict(self.look) else self.style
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
		for key, attr, default in (('model', 'model', 'field'), ('merge', 'merge', None), ('round', 'round', None),
		                           ('finish-cut', 'finishCut', 0.5), ('finish-range', 'finishRange', 0.04), ('supersample', 'supersample', 2),
		                           ('shading', 'shading', 'surface'), ('gloss', 'gloss', 0.0), ('shine', 'shine', 0.6), ('rim', 'rim', 0.0),
		                           ('ambient', 'ambient', 0.0), ('dome', 'dome', None), ('relief', 'relief', 0.6), ('wobble-frames', 'wobbleFrames', 10),
		                           ('float', 'hover', 0.0), ('float-period', 'hoverPeriod', 6.0), ('core', 'core', None),
		                           ('core-depth', 'coreDepth', 0.14), ('core-amount', 'coreAmount', 1.0), ('orbit', 'orbit', 0.0),
		                           ('orbit-top', 'orbitTop', 15.0), ('orbit-bottom', 'orbitBottom', 60.0), ('orbit-radius', 'orbitRadius', None),
		                           ('tone', 'tone', None), ('shade', 'shade', None), ('cast', 'cast', 0.0), ('cast-softness', 'castSoftness', 0.08),
		                           ('cast-color', 'castColor', None), ('cast-strength', 'castStrength', 1.0)):
			if self.style == 'goo' and getattr(self, attr) != default:
				out[key] = getattr(self, attr)
		if self.style == 'goo' and self.thermal is not None:
			out['thermal'] = self.thermal.encode()
		if self.style == 'goo' and self.icon is not None:
			out['icon'] = self.icon.encode()
		return self.style if len(out) == 1 else out


def _styleNames() -> str:
	from LevityDash.lib.ui.textlooks import ALIASES, LOOKS
	return ', '.join((*STYLES, *LOOKS, *ALIASES))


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


#: The keys a look with a colon orbit takes, as the goo does (`ORBIT` in the look's module).
ORBIT_KEYS = ('orbit', 'orbit-top', 'orbit-bottom', 'orbit-radius')
#: The keys of a cast shadow, on a goo or on a look whose module sets `CAST`.
CAST_KEYS = ('cast', 'cast-softness', 'cast-color', 'cast-strength')


def _lookOf(name: str) -> tuple:
	"""The look name and the settings `name` alone sets (an alias is another look with settings of its own: `fairy` is `fireflies` with `style: fairy`)."""
	from LevityDash.lib.ui import textlooks
	if name in textlooks.ALIASES:
		look, preset = textlooks.ALIASES[name]
		return look, dict(preset)
	return name, {}


def _lookModule(name: str):
	"""The module of the look called `name` (or the look an alias names), or None when there is no such look. It is imported
	only here and when the picture is made, so a dashboard with no look never loads it (nor numpy and scipy for it)."""
	from LevityDash.lib.ui import textlooks
	look, _ = _lookOf(name)
	if look not in textlooks.LOOKS:
		return None
	try:
		return textlooks.load(look)
	except Exception as error:  # noqa: BLE001 - a broken or missing look is a mistake in the dashboard's terms, not a crash
		raise ValueError(f'text-effect {name} could not be loaded: {error}') from error


def _lookSettings(name: str) -> Optional[dict]:
	module = _lookModule(name)
	return None if module is None else module.SETTINGS


def _parseOrbit(value: dict, fields: dict) -> None:
	"""Read a colon orbit's keys into `fields`: the same rules for a goo and a look."""
	if 'orbit' in value:
		fields['orbit'] = _share(value['orbit'], 'orbit', 2.0)
	for key, attr in (('orbit-top', 'orbitTop'), ('orbit-bottom', 'orbitBottom')):
		if key in value:
			seconds = value[key]
			if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not (seconds == 0 or 2 <= seconds <= 300):
				raise ValueError(f'text-effect {key} is seconds for one trip round the dot, 2 to 300 (0 for none), not {seconds!r}')
			fields[attr] = float(seconds)
	if 'orbit-radius' in value:
		fields['orbitRadius'] = _share(value['orbit-radius'], 'orbit-radius', 6.0)


def _parseCast(value: dict, fields: dict) -> None:
	"""Read a cast shadow's keys into `fields`: the same rules for a goo and a look."""
	for key, attr, top in (('cast', 'cast', 0.5), ('cast-softness', 'castSoftness', 0.5), ('cast-strength', 'castStrength', 3.0)):
		if key in value:
			fields[attr] = _share(value[key], key, top)
	if value.get('cast-color') is not None:
		fields['castColor'] = value['cast-color']


def _parseLook(style: str, module, value: Any) -> TextEffect:
	settings = module.SETTINGS
	orbits = bool(getattr(module, 'ORBIT', False))
	name, preset = _lookOf(style)
	icons = bool(getattr(module, 'ICON', False))
	casts = bool(getattr(module, 'CAST', False))
	fields: dict = {}
	if isinstance(value, str):
		if len(value.split()) > 1:
			raise ValueError(f'text-effect {style} has no depth: write {{style: {style}, ...}}, not {value!r}')
		chosen = tuple(sorted((key, val) for key, val in preset.items() if not (key in settings and val == settings[key][0])))
		return TextEffect(name, look=chosen)
	allowed = ['style', 'light', *(key for key in settings if key not in ('style', 'light'))]
	if orbits:
		allowed += list(ORBIT_KEYS)
	if icons:
		allowed += ['icon']
	if casts:
		allowed += list(CAST_KEYS)
	if unknown := set(value) - set(allowed):
		raise ValueError(f'text-effect {style} takes {", ".join(allowed)}, not {", ".join(sorted(map(str, unknown)))}')
	if value.get('light') is not None:
		from LevityDash.lib import light as lightlib
		lightlib.parse(value['light'])  # raises for a light that does not exist
		fields['light'] = value['light']
	chosen = []
	for key in sorted(set(value) - {'style', 'light', 'icon'}):
		if orbits and key in ORBIT_KEYS:
			continue
		if casts and key in CAST_KEYS:
			continue
		default, low, high = settings[key][:3]
		given = value[key]
		if isinstance(default, str):
			if not isinstance(given, str):
				raise ValueError(f'text-effect {style} {key} is text (a colour like "#19e3ff"), not {given!r}')
			if isinstance(low, str) and isinstance(high, str) and low and high and low != high and given not in (low, high):
				raise ValueError(f'text-effect {style} {key} is {low} or {high}, not {given!r}')
		elif isinstance(given, bool) and not isinstance(default, bool) or not isinstance(given, (int, float)):
			raise ValueError(f'text-effect {style} {key} must be a number, not {given!r}')
		elif low is not None and not given >= low or high is not None and not given <= high:
			raise ValueError(f'text-effect {style} {key} must be between {low:g} and {high:g}, not {given!r}')
		chosen.append((key, given))
	if orbits:
		_parseOrbit(value, fields)
	if casts:
		_parseCast(value, fields)
	if icons and (icon := _parseIcon(value.get('icon'))) is not None:
		fields['icon'] = icon
	named = {**preset, **dict(chosen)}
	look = tuple(sorted((key, val) for key, val in named.items() if not (key in settings and val == settings[key][0])))
	return TextEffect(name, look=look, **fields)


def parseAll(value: Any) -> tuple[TextEffect, ...]:
	"""The effects a dashboard wrote: one, or a list stacked in order (``[goo, bevel, shadow]``). Empty for none. An overlay
	look (``fireflies``) is moved last, so it draws over the rest whatever order it was written in."""
	if isinstance(value, (list, tuple)):
		effects = tuple(effect for item in value if (effect := parse(item)) is not None)
		if len(effects) > 1:
			over = tuple(effect for effect in effects if effect.isOverlay)
			if over and effects[-len(over):] != over:
				effects = tuple(effect for effect in effects if not effect.isOverlay) + over
		return effects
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
		if (module := _lookModule(style) if style and style not in STYLES else None) is not None:
			return _parseLook(style, module, value)
		if len(words) > 2:
			raise ValueError(f'text-effect is a style and a depth, like "shadow 0.08", not {value!r}')
		if len(words) == 2:
			fields['depth'] = _share(words[1], 'depth', 0.5)
	elif isinstance(value, dict):
		style = str(value.get('style', '')).strip().lower()
		if style not in STYLES and (module := _lookModule(style)) is not None:
			return _parseLook(style, module, value)
		unknown = set(value) - _KEYS
		if unknown:
			raise ValueError(f'text-effect takes {", ".join(sorted(_KEYS))}, not {", ".join(sorted(map(str, unknown)))}')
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
		for key, attr, top in (('merge', 'merge', 0.5), ('round', 'round', 0.2), ('finish-cut', 'finishCut', 1.0), ('finish-range', 'finishRange', 1.0),
		                       ('gloss', 'gloss', 2.0), ('shine', 'shine', 1.0), ('rim', 'rim', 2.0), ('ambient', 'ambient', 1.0), ('dome', 'dome', 0.5), ('relief', 'relief', 2.0), ('float', 'hover', 0.3)):
			if key in value:
				fields[attr] = _share(value[key], key, top)
		if 'core-depth' in value:
			fields['coreDepth'] = _share(value['core-depth'], 'core-depth', 0.5)
			if fields['coreDepth'] <= 0:
				raise ValueError('text-effect core-depth must be above 0')
		if 'core-amount' in value:
			fields['coreAmount'] = _share(value['core-amount'], 'core-amount')
		_parseOrbit(value, fields)
		if value.get('thermal') is not None and value['thermal'] is not False:
			if str(value.get('style', '')).strip().lower() != 'goo':
				raise ValueError('text-effect thermal belongs to the goo style')
			from LevityDash.lib.ui import thermal as thermallib
			fields['thermal'] = thermallib.parse(value['thermal'])
		if (icon := _parseIcon(value.get('icon'))) is not None:
			if style != 'goo':
				raise ValueError('text-effect icon belongs to the goo style')
			fields['icon'] = icon
		for key, attr, top in (('shade', 'shade', 3.0),):
			if key in value:
				fields[attr] = _share(value[key], key, top)
		for key, attr in (('tone', 'tone'), ('cast-color', 'castColor')):
			if value.get(key) is not None:
				fields[attr] = value[key]
		_parseCast(value, fields)
		if value.get('core') is not None:
			fields['core'] = value['core']
		if 'float-period' in value:
			period = value['float-period']
			if isinstance(period, bool) or not isinstance(period, (int, float)) or not 1 <= period <= 30:
				raise ValueError(f'text-effect float-period is seconds for one bob, 1 to 30, not {period!r}')
			fields['hoverPeriod'] = float(period)
		if 'relief' in fields and fields['relief'] < 0.05:
			raise ValueError('text-effect relief must be at least 0.05')
		if fields.get('finishRange', 1) <= 0:
			raise ValueError('text-effect finish-range must be above 0')
		for key, attr, options in (('model', 'model', GOO_MODELS), ('shading', 'shading', GOO_SHADINGS)):
			if key in value:
				choice = str(value[key]).strip().lower()
				if choice not in options:
					raise ValueError(f'text-effect {key} must be {", ".join(options)}, not {value[key]!r}')
				fields[attr] = choice
		for key, attr, low, high in (('supersample', 'supersample', 1, 4), ('wobble-frames', 'wobbleFrames', 2, 40)):
			if key in value:
				number = value[key]
				if isinstance(number, bool) or not isinstance(number, (int, float)) or int(number) != number or not low <= number <= high:
					raise ValueError(f'text-effect {key} must be a whole number from {low} to {high}, not {number!r}')
				fields[attr] = int(number)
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
		raise ValueError(f'text-effect must be {_styleNames()}, not {value!r}')
	if style not in STYLES:
		raise ValueError(f'text-effect must be {_styleNames()}, not {style!r}')
	if style == 'none':
		return None
	return TextEffect(style, **fields)
