"""One pure function: temperature to the stone's state. Qt-free.

`stateAt(celsius, span)` returns a `State`: twelve 0..1 channels, each a smoothstep of the temperature, so one
material walks from molten lava through warm cracked basalt, quiet dry stone, damp stone, beads, frost and ice skin
to clear ice without a band or a jump anywhere. The anchor temperatures are the °F values of the task table and
default span (34..86 °F, i.e. 1..30 °C); a label with `lava-from` / `ice-until` set stretches the whole table to
those two anchors. Anchors keep their distance from the two ends as a fraction of the span.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Iterable

__all__ = ['State', 'stateAt', 'spanFahrenheit', 'iceEnd', 'DEFAULT_SPAN', 'ANCHORS']

#: The span the table was written in: ice-until 1 °C (34 °F) to lava-from 30 °C (86 °F), as °C.
DEFAULT_SPAN = (1.0, 30.0)


def _clamp(x: float) -> float:
	return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def _ss(a: float, b: float, x: float) -> float:
	"""Smoothstep from `a` (0) to `b` (1); works with a > b too, so it can fall as the temperature rises."""
	if a == b:
		return 1.0 if x >= b else 0.0
	t = _clamp((x - a) / (b - a))
	return t * t * (3.0 - 2.0 * t)


@dataclass(frozen=True)
class State:
	"""The twelve channels of the stone look, each 0..1."""
	molten: float = 0.0        # seam glow
	crust: float = 1.0         # plate cover
	matte: float = 1.0         # 1 dry stone -> 0 wet
	damp: float = 0.0          # film of water
	beads: float = 0.0         # count/size threshold for droplets
	drip: float = 0.0          # rare runners, only when damp and above freezing
	rime: float = 0.0          # frost on beads and seams
	crackWiden: float = 0.0    # white cracks opening
	skin: float = 0.0          # how far ice has grown in from the edges
	core: float = 1.0          # 1 stone -> 0 gone
	clarity: float = 1.0       # ice clearness, from freeze.weather
	thaw: float = 0.0          # round/wet ice near 32 °F

	def values(self) -> tuple:
		return tuple(getattr(self, f.name) for f in fields(self))

	def __iter__(self):
		return iter(self.values())


#: Anchor temperatures in the default table's °F: (value at the warm end, value at the cold end) helpers below.
def spanFahrenheit(span: Iterable[float] | None = None) -> tuple[float, float]:
	"""The two anchors as °F: (ice-until, lava-from). Defaults to 34 °F .. 86 °F."""
	cold_c, hot_c = DEFAULT_SPAN if span is None else tuple(span)
	return cold_c * 1.8 + 32.0, hot_c * 1.8 + 32.0


def _temperature(fahrenheit: float, span: Iterable[float] | None = None) -> float:
	"""A table anchor (°F at the default span) mapped into the label's own span."""
	cold, hot = spanFahrenheit(span)
	d0 = 86.0 - 34.0
	return cold + (fahrenheit - 34.0) * (hot - cold) / d0


def iceEnd(span: Iterable[float] | None = None) -> float:
	"""The temperature (°F) at which the table's ice end (14 °F at the default span) falls for this span."""
	return _temperature(14.0, span)


ANCHORS = dict(molten=68.0, crust=86.0, damp=56.0, beads=56.0, drip=48.0, rime=36.0, skin=34.0, core=12.0, clarity=15.8)


def stateAt(celsius: float, span: Iterable[float] | None = None) -> State:
	"""The stone's state at `celsius` (°C). `span` is `(ice_until_c, lava_from_c)` or None for the defaults."""
	cold, hot = spanFahrenheit(span)
	f = celsius * 1.8 + 32.0
	d0 = 86.0 - 34.0
	scale = (hot - cold) / d0
	t = lambda anchor: cold + (anchor - 34.0) * scale        # noqa: E731 - a table anchor in this span
	fc = 1.0 if hot <= cold else (f - cold) / (hot - cold)

	molten = _ss(t(68.0), t(86.0), f)
	crust = 1.0 - 0.45 * _ss(t(80.0), t(86.0), f)
	matte = _ss(t(44.0), t(56.0), f)
	damp = _ss(t(56.0), t(44.0), f) * (1.0 - _ss(t(34.0), t(20.0), f))
	beads = _ss(t(56.0), t(36.0), f)
	drip = _ss(t(48.0), t(38.0), f) * (1.0 - _ss(t(36.0), t(28.0), f))
	rime = _ss(t(36.0), t(24.0), f)
	crackWiden = _ss(t(34.0), t(26.0), f)
	skin = _ss(t(34.0), t(14.0), f)
	core = _ss(t(13.0), t(28.0), f)
	# freeze.weather's thaw: ease(-9, 1 °C) and its `wet` property (0 until the thaw is well under way).
	thaw_full = _ss(-9.0, 1.0, celsius)
	clarity = 1.0 - thaw_full
	thaw = _clamp((thaw_full - 0.35) / 0.65)
	# `fc` is kept in the signature's spirit: anchors below the cold end still ride the same scale.
	_ = fc
	return State(molten, crust, matte, damp, beads, drip, rime, crackWiden, skin, core, clarity, thaw)
