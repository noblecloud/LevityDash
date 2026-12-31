"""``lava-ice``: a temperature label that turns to lava when it is hot and to ice when it is freezing. Qt-free.

Opt-in on a label. Drawn with wgpu by `frontends/PySide/thermalpicture.py`, or by the Quick board where that is on
(`frontends/PySide/canvas/quickthermal.py`):::

	valueLabel:
	  lava-ice: true
	  lava-ice: {lava-from: 90°F, ice-until: 28°F}

Between the two, and whenever the label shows anything but a whole number of degrees, it looks as it always did.
With ``stone: true`` one stone material is drawn there instead: warm cracked basalt, comfortable dry stone, damp,
beads, frost and ice skin, handing over to lava at ``lava-from`` and to ice where the state table ends (14 °F at
the default anchors); see `lib/ui/thermal_state.py`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, NamedTuple, Optional

from LevityDash.lib.ui.thermal import parseTemperature
from LevityDash.lib.ui.thermal_state import iceEnd, spanFahrenheit

__all__ = ['LavaIce', 'Reading', 'celsiusOf', 'decode', 'read']

NUMBER = re.compile(r'^\s*([-−]?\d{1,3})\s*(°?)\s*$')
KEYS = {'lava-from': 'lavaFrom', 'ice-until': 'iceUntil', 'stone': 'stone'}


@dataclass(frozen=True)
class LavaIce:
	lavaFrom: float = 30.0    # °C: this warm or warmer is lava (86°F)
	iceUntil: float = 1.0     # °C: this cold or colder is the cold anchor (34°F, still melting)
	stone: bool = False       # draw the stone look between the two anchors and down to the table's ice end
	spec: Any = True          # as written

	def encode(self):
		return self.spec

	@property
	def span(self) -> tuple:
		return self.iceUntil, self.lavaFrom


class Reading(NamedTuple):
	number: int
	unit: str        # 'f' or 'c'
	sign: str        # '°', or '' when the label shows the bare number
	look: str        # 'lava', 'stone' or 'ice'


def decode(value: Any) -> Optional[LavaIce]:
	"""A `LavaIce` from what a dashboard wrote, or None for none. Raises ``ValueError`` with the reason."""
	if value is None or value is False or isinstance(value, LavaIce):
		return value or None
	if value is True:
		return LavaIce()
	if not isinstance(value, dict):
		raise ValueError(f'lava-ice is true or a mapping like {{lava-from: 90°F, ice-until: 28°F}}, not {value!r}')
	if unknown := set(map(str, value)) - set(KEYS):
		raise ValueError(f'lava-ice takes {" and ".join(KEYS)}, not {", ".join(sorted(unknown))}')
	named = {}
	for key, raw in value.items():
		if key == 'stone':
			if not isinstance(raw, bool):
				raise ValueError(f'lava-ice stone is true or false, not {raw!r}')
			named['stone'] = raw
		else:
			named[KEYS[key]] = parseTemperature(raw)
	made = LavaIce(**named, spec=dict(value))
	if not made.iceUntil < made.lavaFrom:
		raise ValueError('lava-ice ice-until must be colder than lava-from')
	return made


def celsiusOf(value: Any) -> Optional[float]:
	"""The °C of a temperature reading, however deep an observation wraps it. None for anything that does not say it is a temperature."""
	for _ in range(4):
		if value is None or isinstance(value, (bool, str)):
			return None
		celsius = getattr(value, 'celsius', None)
		if celsius is not None:
			try:
				celsius = float(celsius)
			except (TypeError, ValueError, ArithmeticError):
				return None
			return celsius if celsius == celsius else None
		value = getattr(value, 'value', None)
	return None


def _iceEndCelsius(spec: LavaIce) -> float:
	"""The temperature (°C) where the state table's ice end falls for this label's anchors."""
	span_f = iceEnd(spec.span)
	return (span_f - 32.0) / 1.8


def read(text: Optional[str], celsius: Optional[float], spec: LavaIce) -> Optional[Reading]:
	"""What to draw for a label that shows ``text`` for a reading of ``celsius``, or None when it keeps its own look."""
	match = NUMBER.match(text or '')
	if match is None or celsius is None:
		return None
	if celsius >= spec.lavaFrom:
		look = 'lava'
	elif spec.stone:
		if celsius <= _iceEndCelsius(spec):
			look = 'ice'
		else:
			cold, hot = spanFahrenheit(spec.span)
			dry = cold + (44.0 - 34.0) * (hot - cold) / 52.0     # the table's 44 °F dry-stone anchor, in this span
			look = 'rock' if celsius * 1.8 + 32.0 >= dry else 'stone'
	elif celsius <= spec.iceUntil:
		look = 'ice'
	else:
		return None
	number = int(match[1].replace('−', '-'))
	unit = 'f' if abs((number - 32) / 1.8 - celsius) < abs(number - celsius) else 'c'
	return Reading(number, unit, match[2], look)
