"""The shared retro model, Qt-free: formatting, cells, overflow, alignment, flaws.

Everything here is plain Python so the rules can be unit-tested without a dashboard: how a value
becomes characters, how a display with too few cells overflows, how the glyphs are laid out in a
box, and what a flaw setting means.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
import string
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Iterable, Optional, Sequence

from .glyphs import GlyphTable, GlyphUse, RetroError, dashText, padText, resolveText, spaceUse

__all__ = [
	'Prepared', 'Layout', 'GridLayout', 'prepare', 'formatValue', 'formatWidth', 'cellLayout',
	'gridLayout', 'effectiveFlaws', 'parseFlaws', 'flawKey', 'unitSymbol', 'unitCaption', 'stableSeed',
	'cellRandom', 'DEFAULT_FLAWS', 'FLAW_KEYS', 'canonical', 'readingNumber',
]

#: The named flaws every kind understands (a kind may add its own, such as `tilt`).
FLAW_KEYS = ('ghost', 'lag', 'uneven', 'flicker', 'dust', 'wear', 'dead', 'tilt')
DEFAULT_FLAWS = {
	'ghost': 0.60,    # unlit glyphs behind the lit one, and ghost cells
	'lag': 0.0,       # per-cell start delays (motion kinds)
	'uneven': 0.35,   # per-cell brightness differences
	'flicker': 0.0,   # occasional slow dim; off so a still display runs no timer
	'dust': 0.25,     # specks on the glass
	'wear': 0.0,      # age (cathode poisoning and like)
	'dead': 0.0,      # a dead segment: off by default, never a misread
	'tilt': 0.0,      # per-cell misalignment (flap, drum)
}

#: What `flaws: 0` means for a kind that has not said otherwise.
FLAMMABLE_FLAWS = frozenset(FLAW_KEYS)


def canonical(*parts) -> bytes:
	"""A stable byte key for a cache from plain values."""
	return json.dumps(parts, sort_keys=True, separators=(',', ':'), default=str).encode('utf-8')


# -- formatting ------------------------------------------------------------------------------

def unitSymbol(value) -> Optional[str]:
	"""The unit a measurement shows, if any."""
	return getattr(value, 'unit_symbol', None) if isMeasurement(value) else None


def isMeasurement(value) -> bool:
	return hasattr(value, 'unit_symbol') and isinstance(value, float)


def isNumeric(value) -> bool:
	return isinstance(value, (int, float)) and not isinstance(value, bool)


def formatValue(value, fmt: Optional[str] = None) -> Optional[str]:
	"""A value as the characters a display shows (`format:` as on a label).

	A measurement formats through its own `__format__` so a percentage is 45.8% and a temperature
	carries its degree sign; `{:.0f}` is a template, a bare `.0f` is a Python format spec.
	"""
	if value is None:
		return None
	if isinstance(value, datetime):
		if fmt and '%' in fmt:
			return value.strftime(fmt)
	elif isinstance(value, (date, time, timedelta)):
		if fmt and '%' in fmt and hasattr(value, 'strftime'):
			return value.strftime(fmt)
	if fmt is None:
		if isMeasurement(value):
			return format(value, '')
		return str(value)
	fmt = str(fmt)
	try:
		if '{' in fmt:
			return fmt.format(value)
		if isMeasurement(value) or isNumeric(value):
			return format(value, fmt)
	except (ValueError, TypeError, KeyError):
		pass
	try:
		return fmt.format(value)
	except Exception:  # noqa: BLE001 - a format this display cannot use falls back to the value
		return str(value)


def readingNumber(value, raw: Optional[str] = None) -> Optional[float]:
	"""The numeric reading a gauge kind shows, from the value itself or its formatted text.

	Measurements are floats (with a unit), so `float(value)` is the number; a formatted string
	such as `'46%'` or `'-12.5 °'` yields its leading number. None when nothing numeric is there.
	"""
	if value is not None and not isinstance(value, bool):
		try:
			return float(value)
		except (TypeError, ValueError):
			pass
	if raw is not None:
		text = str(raw).strip().replace('\u2212', '-')
		match = re.search(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', text)
		if match:
			try:
				return float(match.group(0))
			except (TypeError, ValueError):
				pass
	return None


def formatWidth(fmt: Optional[str]) -> Optional[int]:
	"""The width a format template asks for (`{:06.1f}` -> 6), or None."""
	if not fmt or '{' not in str(fmt):
		return None
	widths = []
	try:
		parts = string.Formatter().parse(str(fmt))
	except ValueError:
		return None
	for _, field, spec, _ in parts:
		if field not in (None, '') or not spec:
			continue
		i = 0
		if len(spec) >= 2 and spec[1] in '<>=^':
			i = 2
		elif spec and spec[0] in '<>=^':
			i = 1
		if i < len(spec) and spec[i] in '+- ':
			i += 1
		if i < len(spec) and spec[i] == '#':
			i += 1
		if i < len(spec) and spec[i] == '0':
			i += 1
		match = re.match(r'\d+', spec[i:])
		if match:
			widths.append(int(match.group(0)))
	return max(widths) if widths else None


_PRECISION_RE = re.compile(r'\{:([^{}]*?)\.(\d+)([fFgGeE]?)([^{}]*)\}')


def _precisionOf(fmt: Optional[str]):
	if not fmt:
		return None
	match = _PRECISION_RE.search(str(fmt))
	if match is None:
		return None
	if '{' not in str(fmt):
		return None
	return match


def _precisionTemplate(fmt: str, precision: int, kind: Optional[str] = None) -> Optional[str]:
	match = _precisionOf(fmt)
	if match is None:
		return None
	prefix, _, oldType, suffix = match.groups()
	newType = kind or oldType or 'f'
	return str(fmt)[:match.start()] + '{:' + prefix + '.' + str(precision) + newType + suffix + '}' + str(fmt)[match.end():]


def _fitPrecision(value, fmt: Optional[str], cells: int, table: GlyphTable) -> Optional[str]:
	"""Drop decimals first, then try an exponent; return a text of at most `cells` places, or None."""
	if not isNumeric(value) and not isMeasurement(value):
		return None
	candidates: list[str] = []
	template = None if fmt is None else (str(fmt) if '{' in str(fmt) else '{:' + str(fmt) + '}')
	if template is not None:
		match = _precisionOf(template)
		if match is not None:
			precision = int(match.group(2))
			for n in range(precision - 1, -1, -1):
				candidate = _precisionTemplate(template, n)
				if candidate is not None:
					candidates.append(candidate)
		# Then exponents: a shorter number in scientific notation.
		for p in (1, 0):
			candidate = _precisionTemplate(template, p, kind='e')
			if candidate is not None and '{' in candidate:
				candidates.append(candidate)
	else:
		# No format: try a shorter plain form, then exponents.
		for spec in ('.0f', '.1e', '.0e'):
			candidates.append(('spec', spec))
	for candidate in candidates:
		try:
			if isinstance(candidate, tuple):
				text = format(value, candidate[1])
			else:
				text = candidate.format(value)
		except Exception:  # noqa: BLE001 - a candidate the value refuses is skipped
			continue
		if len(text) <= cells:
			return text
	return None


# -- flaws -----------------------------------------------------------------------------------

def _flawNumber(name: str, value) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'flaws: {name} is a number from 0 to 1, not {value!r}')
	value = float(value)
	if not 0 <= value <= 1:
		raise RetroError(f'flaws: {name} is from 0 (clean) to 1 (very old), not {value!r}')
	return value


def parseFlaws(value, default: Any = None) -> Any:
	"""Validate `flaws:`: a number 0..1, or a mapping of named flaws (each 0..1)."""
	if value is None:
		return default
	if isinstance(value, bool):
		raise RetroError(f'flaws is a number from 0 to 1 or a mapping of named flaws, not {value!r}')
	if isinstance(value, (int, float)):
		return _flawNumber('level', value)
	if isinstance(value, dict):
		if not value:
			return default
		out = {}
		for key, amount in value.items():
			name = str(key).strip().lower()
			if not name or not re.fullmatch(r'[a-z][a-z0-9-]*', name):
				raise RetroError(f'flaws: {key!r} is not a flaw name')
			out[name] = _flawNumber(name, amount)
		return out
	raise RetroError(f'flaws is a number from 0 to 1 or a mapping of named flaws, not {value!r}')


def effectiveFlaws(spec: Any, upClose: bool = True, kindDefaults: Optional[dict] = None) -> dict:
	"""The flaw amounts in force: `flaws: 0..1` scales the defaults, a mapping sets named ones.

	At the across-the-room size every flaw goes to 0 so the number stays crisp.
	"""
	defaults = dict(DEFAULT_FLAWS)
	if kindDefaults:
		defaults.update(kindDefaults)
	if spec is None:
		spec = 0.3
	if isinstance(spec, (int, float)) and not isinstance(spec, bool):
		values = {key: float(amount) * float(spec) for key, amount in defaults.items()}
	elif isinstance(spec, dict):
		values = dict(defaults)
		for key, amount in spec.items():
			values[str(key).lower()] = float(amount)
	else:
		raise RetroError(f'flaws is a number from 0 to 1 or a mapping, not {spec!r}')
	for key in list(values):
		values[key] = max(0.0, min(1.0, float(values[key])))
	if not upClose:
		return {key: 0.0 for key in values}
	return values


def flawKey(values: dict) -> dict:
	"""The part of the effective flaws a glyph picture depends on (flicker moves at paint time)."""
	return {k: round(float(v), 4) for k, v in sorted(values.items()) if k not in ('flicker', 'lag')}


# -- stable per-cell randomness ---------------------------------------------------------------

def stableSeed(*parts) -> str:
	return hashlib.blake2b(':'.join(str(p) for p in parts).encode('utf-8'), digest_size=8).hexdigest()


def cellRandom(seedBase: str, cell: int) -> random.Random:
	return random.Random(int(stableSeed(seedBase, cell), 16))


# -- layout ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Layout:
	cells: int
	cellWidth: float
	cellHeight: float
	gap: float
	left: float
	top: float
	width: float
	height: float

	def rect(self, index: int) -> tuple:
		"""`(x, y, w, h)` of cell `index`."""
		return (self.left + index * (self.cellWidth + self.gap), self.top, self.cellWidth, self.cellHeight)


def cellLayout(rect: tuple, cells: int, aspect: float, gap: float = 0.06) -> Layout:
	"""Letters a row of `cells` cells into `rect` (x, y, w, h), keeping the table's cell aspect."""
	x, y, width, height = (float(v) for v in rect)
	width, height = max(0.0, width), max(0.0, height)
	cells = max(1, int(cells))
	aspect = max(1e-3, float(aspect))
	gapShare = max(0.0, float(gap))
	# total width = (cells * aspect + (cells - 1) * gapShare) * cellHeight
	span = cells * aspect + (cells - 1) * gapShare
	cellHeight = min(height, width / span) if span else 0.0
	cellWidth = cellHeight * aspect
	gapPx = gapShare * cellHeight if cells > 1 else 0.0
	totalW = cells * cellWidth + (cells - 1) * gapPx
	left = x + (width - totalW) / 2
	top = y + (height - cellHeight) / 2
	return Layout(cells, cellWidth, cellHeight, gapPx, left, top, totalW, cellHeight)


@dataclass(frozen=True)
class GridLayout:
	"""A rectangular grid of cells letterboxed into a box, keeping the cell aspect and gap."""
	cols: int
	rows: int
	cellWidth: float
	cellHeight: float
	gap: float
	left: float
	top: float
	width: float
	height: float

	def rect(self, index: int) -> tuple:
		"""`(x, y, w, h)` of flat cell `index` (`row * cols + col`)."""
		row, col = divmod(int(index), self.cols)
		return (self.left + col * (self.cellWidth + self.gap),
		        self.top + row * (self.cellHeight + self.gap), self.cellWidth, self.cellHeight)

	def cell(self, row: int, col: int) -> tuple:
		return (self.left + col * (self.cellWidth + self.gap),
		        self.top + row * (self.cellHeight + self.gap), self.cellWidth, self.cellHeight)


def gridLayout(rect: tuple, cols: int, rows: int, aspect: float, gap: float = 0.06) -> GridLayout:
	"""Letter a `cols` x `rows` grid into `rect`, keeping the cell aspect and gap.

	`gap` is a share of the cell height, as in `cellLayout`. A square dot grid is `aspect=1, gap=0`.
	"""
	x, y, width, height = (float(v) for v in rect)
	width, height = max(0.0, width), max(0.0, height)
	cols, rows = max(1, int(cols)), max(1, int(rows))
	aspect = max(1e-3, float(aspect))
	gapShare = max(0.0, float(gap))
	across = cols * aspect + (cols - 1) * gapShare
	down = rows + (rows - 1) * gapShare
	cellHeight = min(height / down, width / across) if across > 0 and down > 0 else 0.0
	cellWidth = cellHeight * aspect
	gapPx = gapShare * cellHeight
	totalW = cols * cellWidth + (cols - 1) * gapPx
	totalH = rows * cellHeight + (rows - 1) * gapPx
	left = x + (width - totalW) / 2
	top = y + (height - totalH) / 2
	return GridLayout(cols, rows, cellWidth, cellHeight, gapPx, left, top, totalW, totalH)


# -- preparing the characters ------------------------------------------------------------------

@dataclass(frozen=True)
class Prepared:
	text: Optional[str]          # exactly `cells` characters, or None when there is no value
	raw: Optional[str]           # the formatted text before overflow/padding
	cells: int
	uses: tuple                  # tuple[GlyphUse, ...]
	shrunk: bool = False
	overflow: Optional[str] = None   # None | 'precision' | 'dashes' | 'shrink'


def _autoCells(raw: Optional[str], fmt: Optional[str], fixedText: bool, defaultCells: int) -> int:
	width = None if fixedText else formatWidth(fmt)
	if raw is not None:
		n = max(1, len(raw))
		if width:
			n = max(n, width)
		return n
	if width:
		return max(1, width)
	return max(1, defaultCells)


def prepare(value, text: Optional[str], fmt: Optional[str], cells: Optional[int], align: str = 'right',
            onOverflow: str = 'precision', missing: str = 'blank', table: Optional[GlyphTable] = None,
            shrinkable: bool = True, defaultCells: int = 4) -> Prepared:
	"""The characters the display shows, through formatting, overflow, alignment and the fallback chain.

	`cells` is an int or None for `auto` (`what the format needs`). `text` is fixed text; when it is
	None the value is formatted with `fmt`.
	"""
	if table is None:
		raise RetroError('prepare needs a GlyphTable')
	shrinkable = bool(shrinkable)
	requested = None if cells in (None, 'auto', '') else int(cells)
	if requested is not None and requested < 1:
		raise RetroError(f'cells must be 1 or more, not {cells!r}')
	if onOverflow not in ('precision', 'dashes', 'shrink'):
		raise RetroError(f'on-overflow is precision, dashes or shrink, not {onOverflow!r}')
	if align not in ('left', 'right', 'center'):
		raise RetroError(f'align is left, right or center, not {align!r}')
	fixed = text is not None
	raw = str(text) if fixed else formatValue(value, fmt)
	width = None if fixed else formatWidth(fmt)
	if requested is None:
		cells_n = _autoCells(raw, fmt, fixed, defaultCells or table.defaultCells)
	else:
		cells_n = requested
	if raw is None:
		return Prepared(None, None, cells_n, (), False, None)
	overflow = None
	shrunk = False
	if len(raw) > cells_n:
		policy = onOverflow
		if policy == 'shrink' and shrinkable:
			cells_n = max(1, len(raw))
			shrunk = True
			overflow = 'shrink'
		elif policy == 'precision':
			candidate = _fitPrecision(value, None if fixed else fmt, cells_n, table)
			if candidate is not None:
				raw = candidate
				overflow = 'precision'
			else:
				raw = dashText(cells_n, table, align)
				overflow = 'dashes'
		else:
			raw = dashText(cells_n, table, align)
			overflow = 'dashes'
	display = padText(raw, cells_n, align)
	uses = tuple(resolveText(display, table, missing))
	return Prepared(display, raw, cells_n, uses, shrunk, overflow)


def unitCaption(value, shownText: Optional[str], caption: Any, upClose: bool) -> Optional[str]:
	"""The small caption line under the up-close display: `caption: false` off, a string, or `auto`
	(the unit when the cells do not already carry it)."""
	if not upClose or caption in (False, None):
		return None
	if isinstance(caption, str):
		text = caption.strip()
		if text and text.lower() != 'auto':
			return text
	symbol = unitSymbol(value)
	if symbol and (not shownText or symbol not in shownText):
		return symbol
	return None
