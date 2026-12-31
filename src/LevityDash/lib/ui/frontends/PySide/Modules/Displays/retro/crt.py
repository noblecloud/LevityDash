"""CRT and oscilloscope rules, Qt-free: modes, phosphor colours, durations and the trace window.

The display itself is `kinds/crt.py`. Everything here is plain Python so the geometry and the
look validation can be tested without a dashboard: how a key's series is cropped to the screen's
time window and scaled into trace coordinates, and what a `look.persistence` or `window` string
means.
"""
from __future__ import annotations

import math
import re
from typing import Iterable, Optional, Sequence

from .glyphs import RetroError

__all__ = [
	'MODES', 'PHOSPHORS', 'MODES_DOC', 'parseDuration', 'durationText', 'phosphorName',
	'tracePoints', 'baselineFade', 'normaliseTrace',
]

#: The three faces of the CRT (`look.mode`).
MODES = ('scope', 'vector', 'text')

MODES_DOC = {
	'scope': 'an oscilloscope trace of a key\'s series',
	'vector': 'lines of text in the stroke font (`resources/retro/crt/vector.yaml`)',
	'text': 'a terminal readout in the dot-matrix pixel font (`dots/5x7.yaml`)',
}

#: The phosphor colours; a `look.phosphor` may also name any hex or theme token.
PHOSPHORS = {
	'green': '#33ff66',    # P1 green
	'amber': '#ffb000',
	'white': '#e6f2ea',
}

_DURATION = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*$', re.IGNORECASE)
_UNITS = {'ms': 0.001, 's': 1.0, 'm': 60.0, 'h': 3600.0}


def parseDuration(value, what: str, allowZero: bool = False, maximum: Optional[float] = None) -> float:
	"""A duration setting (`1.2s`, `500ms`, `24h` or a number of seconds) as seconds."""
	if isinstance(value, bool) or value is None:
		raise RetroError(f'{what} is a duration such as 1.2s, 500ms or 24h, not {value!r}')
	if isinstance(value, (int, float)):
		seconds = float(value)
	elif isinstance(value, str) and (match := _DURATION.match(value)):
		seconds = float(match.group(1)) * _UNITS[(match.group(2) or 's').lower()]
	else:
		raise RetroError(f'{what} is a duration such as 1.2s, 500ms or 24h, not {value!r}')
	if seconds < 0 or (seconds == 0 and not allowZero):
		raise RetroError(f'{what} is a positive duration, not {value!r}')
	if maximum is not None and seconds > maximum:
		raise RetroError(f'{what} is at most {durationText(maximum)}, not {value!r}')
	return seconds


def durationText(seconds: float) -> str:
	"""A duration in the compact form the docs use (`1.2s`, `500ms`, `24h`)."""
	seconds = float(seconds)
	if seconds >= 3600 and seconds % 3600 == 0:
		return f'{seconds / 3600:g}h'
	if seconds >= 60 and seconds % 60 == 0:
		return f'{seconds / 60:g}m'
	if seconds < 1:
		return f'{seconds * 1000:g}ms'
	return f'{seconds:g}s'


def phosphorName(value) -> str:
	"""Validate a `phosphor` setting: a preset name or any colour string (hex or theme token)."""
	if not isinstance(value, str) or not value.strip():
		raise RetroError(f'crt look: phosphor is green, amber, white or a colour, not {value!r}')
	text = value.strip()
	if text.lower() in PHOSPHORS:
		return text.lower()
	return text


def _pairs(times, values) -> list:
	out = []
	for when, value in zip(times or (), values or ()):
		if when is None or not hasattr(when, 'timestamp'):
			continue
		try:
			number = float(value)
		except (TypeError, ValueError):
			continue
		if not math.isfinite(number):
			continue
		out.append((when.timestamp(), number))
	out.sort(key=lambda pair: pair[0])
	return out


def tracePoints(times: Iterable, values: Iterable, now, windowSeconds: float,
                maximum: int = 4000) -> list:
	"""The visible trace as `(x, y)` pairs in 0..1, x left to right and y top to bottom.

	Only samples from the last `windowSeconds` ending at `now` are drawn. A sample just before the
	window joins the line at the left edge so the trace enters the screen rather than starting
	inside it. With no samples in the window, the most recent few are drawn as a stored trace; with
	no samples at all the list is empty (the scope's flat baseline).
	"""
	pairs = _pairs(times, values)
	if not pairs:
		return []
	nowSec = now.timestamp() if hasattr(now, 'timestamp') else float(now)
	span = max(1e-6, float(windowSeconds))
	start = nowSec - span
	if len(pairs) > maximum:
		pairs = pairs[-maximum:]
	visible = [pair for pair in pairs if pair[0] <= nowSec + 1e-6]
	if not visible:
		visible = pairs[-min(len(pairs), 24):]
	inWindow = [pair for pair in visible if pair[0] >= start]
	if not inWindow:
		inWindow = visible[-min(len(visible), 24):]
	else:
		before = [pair for pair in visible if pair[0] < start]
		if before:
			inWindow = [before[-1]] + inWindow
	if not inWindow:
		return []
	lowT, highT = min(t for t, _ in inWindow), max(t for t, _ in inWindow)
	xStart = start if highT > start else lowT
	xSpan = max(1e-6, nowSec - xStart)
	valuesSeen = [v for _, v in inWindow]
	low, high = min(valuesSeen), max(valuesSeen)
	if high - low < 1e-9:
		pad = max(abs(high) * 0.001, 0.5)
	else:
		pad = (high - low) * 0.10
	low, high = low - pad, high + pad
	out = []
	for (when, value), x in zip(inWindow, [max(0.0, min(1.0, (t - xStart) / xSpan)) for t, _ in inWindow]):
		y = 1.0 - (value - low) / (high - low)
		out.append((x, max(0.0, min(1.0, y))))
	return out


def normaliseTrace(points: Sequence, places: int = 4) -> tuple:
	"""A stable signature of a trace (rounded pairs), for deciding when a new trace arrived."""
	return tuple((round(float(x), places), round(float(y), places)) for x, y in points)


def baselineFade(points: Sequence, t: float, baseline: float = 0.5) -> list:
	"""`points` pulled `t` (0..1) of the way to the flat baseline, x and y kept in `(x, y)`."""
	t = max(0.0, min(1.0, float(t)))
	out = []
	for x, y in points:
		out.append((float(x), float(y) + (baseline - float(y)) * t))
	return out
