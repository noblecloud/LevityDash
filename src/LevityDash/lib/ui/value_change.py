"""`change-animation` on a label: how the text moves when the value it shows changes. Qt-free.

Styles:

- ``none``: the new text replaces the old at once (the default; nothing animates unless a dashboard asks).
- ``fade``: the old text fades out while the new one fades in.
- ``slide``: the old text leaves and the new one arrives a short way along the vertical, upward when the number
  rose and downward when it fell (a text that is not a number goes up). The travel follows the theme's ``motion``
  curve when the theme has one, so ``motion: spring`` lets it settle with a small overshoot.
- ``flash``: the new text replaces the old at once and glows in the theme's ``accent`` for a moment.
- ``tint``: like ``flash``, in the theme's ``good`` when the number rose and ``bad`` when it fell (a stock ticker).
- ``roll``: an odometer: only the characters that changed move, each rolling in its own column, up when the
  number rose and down when it fell. Text whose shape it cannot split (a warped label) slides instead.
- ``slot``: a slot machine: like ``roll``, but a changed digit spins through the digits in between before it lands.
- ``count``: a count-up: the number runs from the old value to the new one (text with no number fades).
- ``pop``: the new text springs in from a little smaller while the old one fades.
- ``flip``: a split-flap board: the old text folds away about its horizontal middle and the new one folds in.
- ``glow``: a soft halo in the theme's ``accent`` swells around the new text and fades.
- ``shake``: the new text shakes sideways a little and settles (for an alert).
- ``delta``: the new text shows at once and a small badge with the difference (``+3``, ``−0.4``) floats up from its
  top right corner, in ``good`` when the number rose and ``bad`` when it fell; text with no number tints instead.
- ``blur``: a numeric-text swap: the old text fades out stretching a little, the new one fades in from a stretch
  and settles upward, with faint offset copies for the motion.
- ``wipe``: an edge sweeps left to right, the new text shows behind it and the old text is wiped away by it.
- ``typewriter``: the new characters appear one at a time, left to right, each with a short fade.
- ``scramble``: a decode: each changed digit or letter shows random ones that settle, left to right, into the new
  character; text it cannot split into characters fades instead.

- ``drum``: a 3D drum: like ``roll``, but each changed digit also tilts about its horizontal axis as it turns, so
  it seems to curve away and back, and the new one settles with a small spring overshoot.
- ``crossfade``: only the digits that changed fade into the new ones, each in its own place; the rest do not move.

- ``goo``: a gooey (metaball) change: the old and the new text melt into rounded blobs that run together and settle
  into the new text. Drawn from a few small pictures made when the change starts, so it costs nothing per frame.
- ``blob``: the digits that change swell into one blob with a noisy, rippling edge, and the new digits come out of it.
- ``morph``: metaballs: the old digits' strokes flow into the new ones' shapes.
- ``drip``: honey: the old digits sag and run down while the new ones pour in from the top.
- ``fill``: the new digits fill up from the bottom like a glass, a wave on top, while the old ones drain away.
- ``boil``: lava: bubbles rise through the changing digits, which boil into a blob and settle as the new ones.
- ``shuffle``: a different one of the liquids (``blob``, ``morph``, ``drip``, ``fill``, ``boil``, ``goo``) each change.
  These keep the digits that do not change still, and on a label with a `goo` text effect every frame is lit as
  that goo (`lib/ui/liquidmorph.py`).

``stagger`` after the style (``blur stagger``, ``slide 600ms stagger``) makes ``fade``, ``slide`` and ``blur`` run
character by character, left to right, instead of on the whole text.

Written as a style name, a style and a time (``slide 500ms``), or ``{style: slide, duration: 0.5s, stagger: true}``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

__all__ = ('STYLES', 'STAGGERABLE', 'DEFAULT_DURATION', 'DURATIONS', 'ChangeSpec', 'defaultDuration', 'parse', 'direction', 'number', 'decimals', 'deltaText')

STYLES = ('none', 'fade', 'slide', 'flash', 'tint', 'roll', 'slot', 'count', 'pop', 'flip', 'glow', 'shake',
          'delta', 'blur', 'wipe', 'typewriter', 'scramble', 'drum', 'crossfade', 'goo',
          'blob', 'morph', 'drip', 'fill', 'boil', 'shuffle')
#: The styles `stagger` can run character by character.
STAGGERABLE = ('fade', 'slide', 'blur')
DEFAULT_DURATION = 0.35
#: A style's time when the dashboard gives none: the ones with more to see take a little longer.
DURATIONS = {'roll': 0.6, 'slot': 0.8, 'count': 0.7, 'pop': 0.45, 'flip': 0.5, 'tint': 0.8,
             'glow': 0.9, 'shake': 0.45, 'delta': 1.2, 'blur': 0.4,
             'wipe': 0.5, 'typewriter': 0.6, 'scramble': 0.7, 'drum': 0.7, 'crossfade': 0.4, 'goo': 0.8,
             'blob': 0.9, 'morph': 0.8, 'drip': 1.1, 'fill': 1.0, 'boil': 0.9, 'shuffle': 0.9}
#: Longest a change may take: a value that changes every second must have settled before the next one.
MAX_DURATION = 2.0

_DURATION = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(ms|s)?\s*$')
_NUMBER = re.compile(r'[-−]?\d+(?:\.\d+)?')


@dataclass(frozen=True)
class ChangeSpec:
	style: str
	duration: float = None
	stagger: bool = False

	def __post_init__(self):
		if self.duration is None:
			object.__setattr__(self, 'duration', defaultDuration(self.style))

	@property
	def ms(self) -> int:
		return int(round(self.duration * 1000))

	def encode(self) -> str | dict:
		if self.duration == defaultDuration(self.style) and not self.stagger:
			return self.style
		out = {'style': self.style}
		if self.duration != defaultDuration(self.style):
			out['duration'] = f'{round(self.duration * 1000)}ms'
		if self.stagger:
			out['stagger'] = True
		return out


def defaultDuration(style: str) -> float:
	return DURATIONS.get(style, DEFAULT_DURATION)


def _seconds(value: Any) -> float:
	if isinstance(value, bool):
		raise ValueError(f'change-animation duration must be a time like 350ms or 0.4s, not {value!r}')
	if isinstance(value, (int, float)):
		seconds = float(value)
	elif isinstance(value, str) and (match := _DURATION.match(value)):
		seconds = float(match.group(1)) / (1000 if match.group(2) == 'ms' else 1)
	else:
		raise ValueError(f'change-animation duration must be a time like 350ms or 0.4s, not {value!r}')
	if not 0 < seconds <= MAX_DURATION:
		raise ValueError(f'change-animation duration must be above 0 and at most {MAX_DURATION:g}s, not {value!r}')
	return seconds


def parse(value: Any) -> Optional[ChangeSpec]:
	"""A spec from what a dashboard wrote, or ``None`` for no animation. Raises ``ValueError`` with the reason."""
	if value is None or value is False:
		return None
	if isinstance(value, ChangeSpec):
		return None if value.style == 'none' else value
	duration: Any = None
	stagger = False
	if isinstance(value, dict):
		unknown = set(value) - {'style', 'duration', 'stagger'}
		if unknown:
			raise ValueError(f'change-animation takes style, duration and stagger, not {", ".join(sorted(map(str, unknown)))}')
		style, duration, stagger = value.get('style', 'fade'), value.get('duration'), value.get('stagger', False)
		if not isinstance(stagger, bool):
			raise ValueError(f'change-animation stagger must be true or false, not {stagger!r}')
	elif value is True:
		style = 'fade'
	elif isinstance(value, str):
		words = value.strip().split()
		if words and words[-1].lower() == 'stagger' and len(words) > 1:
			stagger, words = True, words[:-1]
		style, duration = (words[0], ' '.join(words[1:]) or None) if words else ('', None)
	else:
		raise ValueError(f'change-animation must be {", ".join(STYLES)}, not {value!r}')
	style = str(style).strip().lower()
	if style not in STYLES:
		raise ValueError(f'change-animation must be {", ".join(STYLES)}, not {style!r}')
	if style == 'none':
		return None
	if stagger and style not in STAGGERABLE:
		raise ValueError(f'change-animation stagger goes with {", ".join(STAGGERABLE)}, not {style!r}')
	return ChangeSpec(style, None if duration is None else _seconds(duration), stagger)


def number(text: Optional[str]) -> Optional[float]:
	"""The first number in a displayed string (``'1,013.2 hPa'`` gives 1013.2), or ``None``."""
	if not text:
		return None
	match = _NUMBER.search(text.replace(',', '').replace(' ', ''))
	if match is None:
		return None
	return float(match.group(0).replace('−', '-'))


def direction(old: Optional[str], new: Optional[str]) -> int:
	"""+1 when the number shown rose, -1 when it fell, 0 when either text has none or they are equal."""
	a, b = number(old), number(new)
	if a is None or b is None or a == b:
		return 0
	return 1 if b > a else -1


def decimals(text: Optional[str]) -> int:
	"""How many digits follow the point in the first number of a displayed string."""
	if not text:
		return 0
	match = _NUMBER.search(text.replace(',', '').replace(' ', ''))
	if match is None or '.' not in match.group(0):
		return 0
	return len(match.group(0).split('.')[1])


def deltaText(old: Optional[str], new: Optional[str]) -> Optional[str]:
	"""The difference between two displayed numbers as ``+3`` or ``−0.4`` (U+2212), written with the new text's
	decimal places. ``None`` when either has no number or the difference shows as zero."""
	a, b = number(old), number(new)
	if a is None or b is None:
		return None
	places = decimals(new)
	diff = round(b - a, places)
	if diff == 0:
		return None
	return f'{"+" if diff > 0 else "−"}{abs(diff):.{places}f}'
