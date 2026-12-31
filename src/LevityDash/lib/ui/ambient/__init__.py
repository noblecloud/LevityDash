"""Ambient styles: the looks `type: ambient` hosts.

An **effect** is a module (or any object) with:

- ``NAME``: its name, as a board writes it under ``style:`` (the registry key is also accepted);
- ``FPS``: the frames a second it asks for (required: a style declares its frame rate, default 10);
- ``draw(painter, view, **settings)``: paint one frame into ``view.rect``; everything is a share of the rect,
  never a pixel, and nothing may flash, jump or blink;
- ``look(mood)``: optional but built-ins have it: a plain dict of what a mood of 0..1 turns into, so the
  mapping is testable without a painter;
- ``SETTINGS``: optional ``{name: (default, lowest, highest, doc)}`` for the settings a ``style: {name: ...}``
  mapping may carry.

The item calls ``load(name)``, reads ``FPS`` and merges the board's settings over ``SETTINGS``, then calls
``draw`` at the style's frame rate while the item is visible. A style never sees the readings; it only gets
the eased mood, the theme's mood colour, the palette, whether the mood is resting (dim, still), the night
level from ``lib/light.py`` and an animation clock.

An extension adds one by registering it (extensions are not loaded yet, so this is the Python hook)::

    from LevityDash.lib.ui import ambient

    ambient.register('kelp', kelp_module)      # kelp_module has NAME, FPS, draw, look, SETTINGS

and a board then writes ``style: kelp``. The built-in styles live beside this file: ``breath``,
``glow-orbs``, ``field``, ``mushrooms`` and ``grass``.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor

from .tuning import DEFAULT_FPS, NIGHT_FLOOR, REST_DIM, RESTING_MOOD

__all__ = [
	'EFFECTS', 'STYLES', 'EffectError', 'View', 'available', 'load', 'register', 'unregister', 'fpsFor',
	'settingsFor', 'mix', 'shade', 'alpha', 'brightness',
]

#: Built-in style names, in the order docs and tests list them. `glow-orbs` maps to `gloworbs.py`.
STYLES = ('breath', 'glow-orbs', 'field', 'mushrooms', 'grass')
_BUILTIN = {
	'breath': 'breath',
	'glow-orbs': 'gloworbs',
	'field': 'field',
	'mushrooms': 'mushrooms',
	'grass': 'grass',
}
#: Every effect that can be loaded, by the name a board writes: built-ins and registered extensions.
EFFECTS: dict[str, Any] = {}


class EffectError(ValueError):
	"""An ambient style that cannot be loaded or does not keep the contract."""


@dataclass(frozen=True)
class View:
	"""One frame's share of the world, handed to an effect's `draw`."""
	rect: QRectF
	mood: float                  # 0 bad .. 1 good, already blended toward the resting mood
	rest: float                  # 0 live .. 1 fully resting (no data, or the end of a stale fade)
	pace: float                  # 0 still, ~1 calm, ~2.3 lively; already multiplied by (1 - rest)
	time: float                  # seconds on the animation clock (frozen in a still render)
	motion: str                  # calm | lively | still
	light: float                 # 0 night .. 1 day, from `lib/light.py`
	tone: tuple                  # the sky's key light colour, linear RGB 0..1
	colors: Mapping[str, QColor] # theme tokens: background, surface, text, muted, faint, rule, accent, good, warn, bad
	color: QColor                # the mood colour at `mood`, from the board's scale (resting is mixed toward muted)
	seed: int = 7

	@property
	def brightness(self) -> float:
		"""Overall dimming: the sky's level at night and the resting fade."""
		return (NIGHT_FLOOR + (1.0 - NIGHT_FLOOR) * _clamp(self.light)) * (1.0 - REST_DIM * _clamp(self.rest))

	@property
	def size(self) -> float:
		return min(self.rect.width(), self.rect.height())


def _clamp(value: float) -> float:
	return 0.0 if value < 0.0 else 1.0 if value > 1.0 else float(value)


def mix(a: QColor, b: QColor, t: float) -> QColor:
	"""`a` toward `b` by `t` (0..1), alpha included."""
	t = _clamp(t)
	return QColor.fromRgbF(
		a.redF() + (b.redF() - a.redF()) * t,
		a.greenF() + (b.greenF() - a.greenF()) * t,
		a.blueF() + (b.blueF() - a.blueF()) * t,
		a.alphaF() + (b.alphaF() - a.alphaF()) * t,
	)


def alpha(color: QColor, value: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(_clamp(out.alphaF() * value))
	return out


def shade(color: QColor, view: View, bright: float = 1.0, opacity: float = 1.0) -> QColor:
	"""The mood colour darkened/brightened by `bright` and the night/rest brightness, with an opacity."""
	color = QColor(color)
	factor = view.brightness * max(0.0, bright)
	if factor <= 1.0:
		color = mix(QColor('#000000'), color, factor)
	else:
		color = mix(color, QColor('#ffffff'), min(1.0, factor - 1.0))
	# take a little of the sky's key light into the bright end: warm at a low sun, cool under the moon
	sky = QColor.fromRgbF(*view.tone)
	color = mix(color, sky, 0.12 * _clamp(bright) * _clamp(view.light))
	return alpha(color, opacity)


def _validate(name: str, effect: Any):
	if not isinstance(name, str) or not name.strip():
		raise EffectError(f'ambient style needs a name, not {name!r}')
	draw = getattr(effect, 'draw', None)
	if not callable(draw):
		raise EffectError(f'ambient style {name!r} must define draw(painter, view, **settings)')
	fps = getattr(effect, 'FPS', None)
	if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not (0 < float(fps) <= 30):
		raise EffectError(f'ambient style {name!r} must declare FPS (frames a second, above 0 and at most 30)')
	return effect


def register(name: str, effect: Any, replace: bool = False):
	"""Add an effect extension under `name`, so a board can write `style: <name>`."""
	key = str(name).strip().lower()
	_validate(key, effect)
	if key in EFFECTS and not replace:
		raise EffectError(f'ambient style {key!r} is already registered')
	EFFECTS[key] = effect
	return effect


def unregister(name: str) -> None:
	EFFECTS.pop(str(name).strip().lower(), None)


def load(name: str) -> Any:
	"""The effect for a board's `style:`, from registered extensions or the built-ins beside this file."""
	key = str(name).strip().lower()
	if key in EFFECTS:
		return EFFECTS[key]
	if key not in _BUILTIN:
		known = ', '.join(available())
		raise EffectError(f'style must be one of {known}, not {name!r}')
	try:
		module = importlib.import_module(f'{__name__}.{_BUILTIN[key]}')
	except Exception as error:  # noqa: BLE001 - a broken extension must not take the dashboard down
		raise EffectError(f'ambient style {key!r} could not be loaded: {error!r}') from error
	_validate(key, module)
	EFFECTS[key] = module
	return module


def available() -> tuple[str, ...]:
	seen = list(STYLES)
	seen.extend(name for name in EFFECTS if name not in seen)
	return tuple(seen)


def fpsFor(effect: Any) -> float:
	return float(getattr(effect, 'FPS', DEFAULT_FPS))


def settingsFor(effect: Any, extra: Optional[Mapping[str, Any]] = None) -> dict:
	"""Defaults from the effect's `SETTINGS`, checked and overridden by a board's `style: {name: ..., ...}`."""
	spec = getattr(effect, 'SETTINGS', None) or {}
	out: dict[str, Any] = {}
	for key, entry in spec.items():
		default, low, high = (entry[0], entry[1], entry[2]) if isinstance(entry, tuple) and len(entry) >= 3 else (entry, None, None)
		out[key] = default
	extra = dict(extra or {})
	if spec:
		unknown = sorted(set(map(str, extra)) - set(spec))
		if unknown:
			raise EffectError(f'style {getattr(effect, "NAME", "?")!r}: unknown settings {unknown}; it takes {", ".join(sorted(spec))}')
	else:
		for key in extra:
			if not str(key).isidentifier():
				raise EffectError(f'style setting {key!r} must be a name')
	for key, value in extra.items():
		if key not in out:
			out[key] = value
			continue
		entry = spec[key]
		low, high = (entry[1], entry[2]) if isinstance(entry, tuple) and len(entry) >= 3 else (None, None)
		if isinstance(out[key], bool):
			out[key] = bool(value)
		elif isinstance(out[key], (int, float)) and not isinstance(value, bool):
			try:
				number = float(value)
			except (TypeError, ValueError):
				raise EffectError(f'style setting {key!r} must be a number, not {value!r}') from None
			if low is not None:
				number = max(float(low), number)
			if high is not None:
				number = min(float(high), number)
			out[key] = int(round(number)) if isinstance(out[key], int) else number
		else:
			out[key] = value
	return out
