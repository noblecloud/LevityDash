"""`type: retro`: old-school numerical displays. The shared model; kinds add the shapes.

```yaml
- type: retro
  kind: blocks                 # a kind from `kinds/` (blocks is the reference kind; tasks 68-75 add more)
  key: environment.temperature.temperature   # or text: 'HELLO'
  format: '{:.0f}'             # how the value becomes characters, as on a label
  cells: auto                  # character places; auto = what the format needs
  align: right                 # left | right | center inside the cells (dots: center)
  layout: 5x7                  # a kind's table layout (dots: 5x7 | 7x9)
  grid: auto                   # dots: {cols, rows}; wordclock: list of letter rows
  scroll: {when: overflow, speed: 6}   # dots: scroll an overflowing message, dots per second
  phrase: english-five-minute  # wordclock: a rule set from resources/retro/wordclock/
  look: {}                     # per kind: material, colour, size of segment, ...
  flaws: 0.5                   # 0 clean .. 1 very old, or {ghost: .6, lag: .3, ...}
  on-overflow: precision       # precision | dashes | shrink | scroll (scroll is the dots default)
  missing: blank               # blank | dim | box for a character the table cannot show
  stale-after: 15m             # dim to 40% and stop moving after this long without a value; null never stales
  detail: auto                 # auto (dashboard density) | room (flaws off, no caption) | close
  caption: auto                # false, a string, or auto (the unit when the cells do not carry it)
  sound: {on: false}           # an option, off by default; see `sound.py`
```

A fixed set of character places, never a flexible text box. Cell width and height come from the
item's box; the glyph table fixes the aspect ratio and the item letterboxes. See
`docs/config/dashboard/retro.md` for the model, the glyph table format and how to add a kind.

What the shared item owns: reading `key` (or fixed `text`) and formatting it, `cells`, `align`,
the glyph fallback chain (`resolveText`), the overflow rules (`prepare`), both sizes (`detail`),
the states (loading placeholder, empty powered-blank, normal, stale at 40%), the `flaws` switches,
the atlas (lit/ghost pictures baked on the worker and blitted), the pair flipbook and shared
slow timer used by motion kinds, the caption line, and the `sound` option's hook.
"""
from __future__ import annotations

import math
import time
from typing import Optional

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import Color, theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.utils.shared import now as localNow
from LevityDash.lib.valuesource import openValueSource
from qolkit import Unset

from . import registry
from .atlas import atlas as sharedAtlas
from .flipbook import flipbooks
from .glyphs import GlyphUse, RetroError, spaceUse
from .kinds import base as kindsBase  # noqa: F401 - imports the kinds package (registers them)
from .model import (
	Prepared, canonical, cellLayout, cellRandom, effectiveFlaws, flawKey, formatValue, formatWidth,
	parseFlaws, prepare as prepareDisplay, unitCaption,
)
from .sound import SoundSpec, inQuietHours, masterVolume, parseSound
from .ticker import sharedClock

__all__ = ['Retro']

log = LevityPluginLog.getChild('Retro')

#: The defaults of `flaws:` when no number is given (0 clean .. 1 very old).
DEFAULT_FLAW_LEVEL = 0.35
DEFAULT_STALE = '15m'


def _padPixels(kind, style: dict, pixelHeight: int) -> tuple:
	"""The kind's cell padding in picture pixels for a cell `pixelHeight` px tall."""
	shares = kind.cellPad(style)
	return tuple(max(0, int(round(float(share) * int(pixelHeight)))) for share in shares)


def _refresh(self):
	self._restart()


class _Owner(Panel):
	"""Stands in for `Retro` while its properties are made below (see `Marks`)."""


_Owner.__name__ = 'Retro'

RETURNS = {
	'kind': str, 'key': str, 'text': str, 'format': str, 'cells': object, 'align': str, 'layout': str,
	'onOverflow': str, 'grid': object, 'missing': str, 'flaws': object, 'detail': str, 'caption': object,
	'staleAfter': str, 'sound': dict, 'scroll': dict, 'phrase': str, 'steps': object,
}


def _setting(name: str, default, decode, key: Optional[str] = None, allowNone: bool = False,
             after=_refresh, sortOrder: int = 0):
	"""A `StateProperty` that stores into `_{name}`, decoded by `decode` (as in `Marks`)."""
	attr = f'_{name}'

	def fget(self):
		return getattr(self, attr)

	def fset(self, value):
		setattr(self, attr, value)

	def fdecode(self, value):
		if isinstance(value, dict) and not value:
			return decode(default) if default is not None else None
		return decode(value)

	for function in (fget, fset, fdecode):
		function.__name__ = name
	fget.__annotations__ = {'return': RETURNS.get(name, float)}
	prop = StateProperty(fget, owner=_Owner, key=key or name, default=default, allowNone=allowNone,
	                     sortOrder=sortOrder, after=after)
	return prop.setter(fset).decode(fdecode)


def _oneOf(name: str, value, allowed: tuple):
	value = str(value).strip().lower()
	if value not in allowed:
		raise RetroError(f'{name} is one of {", ".join(allowed)}, not {value!r}')
	return value


def _oneOfOrNone(name: str, value, allowed: tuple):
	"""Like `_oneOf`, but an empty value stays None so the kind's own default applies."""
	if value is None or str(value).strip() == '':
		return None
	return _oneOf(name, value, allowed)


def _gridCount(name: str, value) -> int:
	if isinstance(value, bool) or not isinstance(value, int):
		raise RetroError(f'grid: {name} is a whole number of dots, not {value!r}')
	if not 1 <= value <= 1024:
		raise RetroError(f'grid: {name} is from 1 to 1024 dots, not {value!r}')
	return int(value)


def _grid(value):
	"""`grid:` is `{cols, rows}` for a dot matrix or a list of letter rows for a word clock."""
	if value is None:
		return None
	if isinstance(value, dict):
		unknown = set(map(str, value)) - {'cols', 'rows'}
		if unknown:
			raise RetroError(f'grid has no setting {", ".join(sorted(unknown))}; it has: cols, rows')
		if 'cols' not in value or 'rows' not in value:
			raise RetroError('grid is {cols, rows} of dots')
		return {'cols': _gridCount('cols', value['cols']), 'rows': _gridCount('rows', value['rows'])}
	if isinstance(value, (list, tuple)):
		rows = []
		for row in value:
			if not isinstance(row, str) or not row:
				raise RetroError(f'grid rows are non-empty strings, not {row!r}')
			if any(len(r) > 64 for r in rows) or len(row) > 64:
				raise RetroError('grid rows are at most 64 letters wide')
			rows.append(str(row))
		if not rows:
			raise RetroError('grid is a non-empty list of letter rows')
		if len(rows) > 64:
			raise RetroError('grid is at most 64 letter rows high')
		width = len(rows[0])
		if any(len(r) != width for r in rows):
			raise RetroError('grid rows are all the same length')
		return rows
	raise RetroError(f'grid is {{cols, rows}} of dots or a list of letter rows, not {value!r}')


def _scroll(value):
	"""`scroll:` for a dot matrix: `{when: overflow|always|never, speed: dots per second}`."""
	if value is None or value == {} or value is True:
		return {}
	if value is False:
		return {'when': 'never'}
	if not isinstance(value, dict):
		raise RetroError(f'scroll is a mapping {{when, speed}}, not {value!r}')
	unknown = set(map(str, value)) - {'when', 'speed'}
	if unknown:
		raise RetroError(f'scroll has no setting {", ".join(sorted(unknown))}; it has: when, speed')
	out = {}
	if 'when' in value:
		out['when'] = _oneOf('scroll: when', value['when'], ('overflow', 'always', 'never'))
	if 'speed' in value:
		speed = value['speed']
		if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0.1 <= float(speed) <= 120:
			raise RetroError(f'scroll: speed is dots per second from 0.1 to 120, not {speed!r}')
		out['speed'] = float(speed)
	return out


def _phrase(value):
	if value is None or str(value).strip() == '':
		return None
	return str(value).strip().lower()


def _steps(value):
	"""`steps:` for a kind that counts around a ring (the dekatron's 10 | 30 | 60 positions)."""
	if value is None:
		return None
	if isinstance(value, bool):
		raise RetroError(f'steps is a whole number, not {value!r}')
	text = str(value).strip().lower()
	if text in ('', 'auto'):
		return None
	try:
		number = int(value)
	except (TypeError, ValueError):
		raise RetroError(f'steps is a whole number, not {value!r}') from None
	if number < 1 or number > 1000:
		raise RetroError(f'steps is a whole number from 1 to 1000, not {value!r}')
	return number


def _lookKeys(value: dict) -> dict:
	"""YAML reads bare `on:` and `off:` keys as booleans; the look's keys are their words."""
	if not isinstance(value, dict):
		return value
	return {('on' if k is True else 'off' if k is False else k): v for k, v in value.items()}


def _look(value):
	if value is None or value == {}:
		return {}
	if not isinstance(value, dict):
		raise RetroError(f'look is a mapping, not {value!r}')
	return _lookKeys(value)


def _layout(value):
	if value is None or str(value).strip() == '':
		return None
	return str(value).strip()


def _expression(name: str, value) -> Optional[str]:
	if value is None or str(value).strip() == '':
		return None
	text = str(value).strip()
	try:
		Expression.parse(text)
	except ExpressionError as error:
		raise RetroError(f'{name}: {error}') from None
	return text


def _cells(value) -> Optional[int]:
	if value is None or value in ('auto', 'Auto', 'AUTO', ''):
		return None
	if isinstance(value, bool):
		raise RetroError(f'cells is a whole number or auto, not {value!r}')
	try:
		number = int(value)
	except (TypeError, ValueError):
		raise RetroError(f'cells is a whole number or auto, not {value!r}') from None
	if number < 1 or number > 64:
		raise RetroError(f'cells is a whole number from 1 to 64, not {value!r}')
	return number


def _layoutText(value) -> Optional[str]:
	if value is None:
		return None
	if isinstance(value, bool):
		raise RetroError(f'layout is a layout name or number, not {value!r}')
	text = str(value).strip()
	if not text or text.lower() == 'auto':
		return None
	return text


def _durationText(value) -> str:
	if value is None:
		return 'never'
	text = str(value).strip()
	if text.lower() in ('never', 'none', 'off'):
		return 'never'
	# parseSeconds warns and returns 0 on nonsense; check the shape here so a bad setting is an error tile.
	if isinstance(value, bool) or (parseSeconds(value, default=-1.0) < 0):
		raise RetroError(f'stale-after is a duration such as 15m, 90s or 2h, or null, not {value!r}')
	return text


def _caption(value):
	if value is None or value is False:
		return False
	if value is True:
		return 'auto'
	text = str(value).strip()
	if not text or text.lower() in ('auto', 'true', 'on'):
		return 'auto'
	if text.lower() in ('false', 'off', 'none'):
		return False
	return text


def _staleSeconds(text) -> Optional[float]:
	if text in (None, 'never'):
		return None
	seconds = parseSeconds(text, default=0.0)
	return seconds if seconds > 0 else None


class Retro(Panel, tag='retro'):
	"""A retro display. The settings are listed in the module docstring."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._ready = False
		self._kind = 'blocks'
		self._layout = None
		self._kindObj = None
		self._table = None
		self._tableKey = None
		self._key = None
		self._text = None
		self._format = None
		self._cells = None
		self._align = None
		self._layout = None
		self._onOverflow = None
		self._grid = None
		self._missing = 'blank'
		self._flaws = DEFAULT_FLAW_LEVEL
		self._scroll = {}
		self._look = {}
		self._detail = 'auto'
		self._caption = 'auto'
		self._staleAfter = DEFAULT_STALE
		self._staleLimit: Optional[float] = 900.0
		self._phrase = None
		self._steps = None
		self._sound = {}
		self._kindState: dict = {}

		self._source = None
		self._sourceKey = None
		self._seriesFeed = None
		self._seriesKey = None
		self._value = None
		self._received = False
		self._lastSeen: Optional[float] = None
		self._stale = False
		self._staleTimer: Optional[QTimer] = None

		self._styleKey = None
		self._styleCache = None
		self._noiseCache: dict = {}
		self._seedName = ''
		self._prevMode = None
		self._prevUses = None
		self._transitions: dict = {}
		self._pendingTransitions: list = []
		self._transitionMaxActive: Optional[int] = None
		self._tickTime = 0.0
		self._subscribed = False
		self._paintError = None

		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._staleTimer = QTimer()
		self._staleTimer.setSingleShot(True)
		self._staleTimer.timeout.connect(self._checkStale)
		self._ready = True
		self._seedName = str(getattr(self, 'stateName', None) or '')
		self._restart()

	@property
	def isEmpty(self) -> bool:
		if self._kindObj is not None and getattr(self._kindObj, 'SELF_SOURCED', False):
			return False
		return not self._key and self._text is None

	# -- settings -----------------------------------------------------------------------------

	kind = _setting('kind', 'blocks', lambda v: registry.getKind(v).name, sortOrder=10)
	key = _setting('key', None, lambda v: _expression('key', v), allowNone=True, sortOrder=11)
	text = _setting('text', None, lambda v: None if v is None or str(v) == '' else str(v), allowNone=True, sortOrder=12)
	format = _setting('format', None, lambda v: None if v is None or str(v).strip() == '' else str(v),
	                  allowNone=True, sortOrder=13)
	cells = _setting('cells', None, _cells, allowNone=True, sortOrder=14)
	align = _setting('align', None, lambda v: _oneOfOrNone('align', v, ('left', 'right', 'center')), allowNone=True, sortOrder=15)
	onOverflow = _setting('onOverflow', None, lambda v: _oneOfOrNone('on-overflow', v, ('precision', 'dashes', 'shrink', 'scroll')),
	                      key='on-overflow', allowNone=True, sortOrder=18)
	missing = _setting('missing', 'blank', lambda v: _oneOf('missing', v, ('blank', 'dim', 'box')), sortOrder=20)
	flaws = _setting('flaws', DEFAULT_FLAW_LEVEL, lambda v: parseFlaws(v, default=DEFAULT_FLAW_LEVEL), sortOrder=21)
	scroll = _setting('scroll', {}, _scroll, sortOrder=22)
	detail = _setting('detail', 'auto', lambda v: _oneOf('detail', v, ('auto', 'room', 'close')), sortOrder=24)
	caption = _setting('caption', 'auto', _caption, allowNone=True, sortOrder=25)
	staleAfter = _setting('staleAfter', DEFAULT_STALE, _durationText, key='stale-after', sortOrder=26)
	sound = _setting('sound', {}, parseSound, sortOrder=27)

	@StateProperty(key='layout', default=None, sortOrder=16, allowNone=True, after=_refresh)
	def layout(self) -> object:
		return self._layout

	@layout.setter
	def layout(self, value):
		self._layout = value

	@layout.decode
	def layout(self, value):
		layout = _layout(value)
		if layout is not None:
			kind = registry.KINDS.get(self._kind)
			if kind is not None:
				kind.validateLayout(layout)
		return layout

	@StateProperty(key='phrase', default=None, sortOrder=17, allowNone=True, after=_refresh)
	def phrase(self) -> object:
		return self._phrase

	@phrase.setter
	def phrase(self, value):
		self._phrase = value

	@phrase.decode
	def phrase(self, value):
		phrase = _phrase(value)
		kind = registry.KINDS.get(self._kind)
		if kind is not None:
			kind.validatePhrase(phrase)
			if self._grid is not None:
				kind.validateGridSetting(self._grid, phrase=phrase, layout=self._layout)
		return phrase

	@StateProperty(key='grid', default=None, sortOrder=19, allowNone=True, after=_refresh)
	def grid(self) -> object:
		return self._grid

	@grid.setter
	def grid(self, value):
		self._grid = value

	@grid.decode
	def grid(self, value):
		grid = _grid(value)
		kind = registry.KINDS.get(self._kind)
		if kind is not None:
			kind.validateGridSetting(grid, phrase=self._phrase, layout=self._layout)
		return grid

	@StateProperty(key='steps', default=None, sortOrder=19, allowNone=True, after=_refresh)
	def steps(self) -> object:
		return self._steps

	@steps.setter
	def steps(self, value):
		self._steps = value

	@steps.decode
	def steps(self, value):
		steps = _steps(value)
		if steps is not None:
			kind = registry.KINDS.get(self._kind)
			if kind is not None:
				kind.validateSteps(steps)
		return steps

	@StateProperty(key='look', default={}, sortOrder=23, after=_refresh)
	def look(self) -> object:
		return self._look

	@look.setter
	def look(self, value):
		self._look = dict(value) if isinstance(value, dict) else {}

	@look.decode
	def look(self, value):
		value = _look(value)
		if value == {}:
			return {}
		# Validate against the kind's look when the kind is known; a kind with a layout validates at restart.
		try:
			kind = registry.getKind(self._kind)
			table = self._kindTable(kind)
		except Exception:  # noqa: BLE001 - a table that needs a layout is validated in `_restart`
			table = None
			kind = registry.KINDS.get(self._kind)
			if kind is None:
				return dict(value)
		kind.normalizeLook(dict(value), table)
		return dict(value)

	# -- kind / table / source -----------------------------------------------------------------

	@staticmethod
	def _kindTable(kind):
		layout = None
		try:
			layout = kind.defaultLayout()
		except NotImplementedError:
			pass
		return kind.table(layout)
	def _selectTable(self):
		kind = registry.getKind(self._kind)
		self._kindObj = kind
		layout = getattr(self, '_layout', None)
		if layout in (None, ''):
			layout = kind.tableLayout(self._look)
			if layout is None:
				layout = kind.defaultLayout()
		key = (kind.name, layout)
		if self._table is None or self._tableKey != key:
			self._table = kind.table(layout)
			self._tableKey = key
			self._transitions.clear()
			self._pendingTransitions.clear()
			self._prevMode = None
			self._prevUses = None
			self._styleKey = None
			self._styleCache = None
			self._noiseCache.clear()
			self._kindState.clear()
		# Validate the look now (it may have been decoded before a layout was known).
		kind.normalizeLook(self._look, self._table)
		if self._steps is not None:
			kind.validateSteps(self._steps)

	def _restart(self):
		if not getattr(self, '_ready', False):
			return
		self._seedName = str(getattr(self, 'stateName', None) or '')
		self._staleLimit = _staleSeconds(self._staleAfter)
		self._selectTable()
		self._connect()
		self._applyStale(self._computeStale())
		self._syncTick()
		self._scheduleStale()
		self.update()

	def _closeSeries(self):
		feed, self._seriesFeed = self._seriesFeed, None
		self._seriesKey = None
		if feed is not None:
			try:
				feed.close()
			except Exception:  # noqa: BLE001
				pass

	def _closeSource(self):
		source, self._source = self._source, None
		self._sourceKey = None
		self._closeSeries()
		if source is not None:
			try:
				source.release()
			except Exception:  # noqa: BLE001
				pass

	def _connectSeries(self):
		wanted = self._key if (self._kindObj is not None and getattr(self._kindObj, 'SERIES', False)) else None
		if wanted == self._seriesKey:
			return
		self._closeSeries()
		self._seriesKey = wanted
		if wanted is None:
			return
		try:
			from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openFeed
			self._seriesFeed = openFeed(wanted, self._seriesChanged)
		except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
			log.warning(f'retro {self._kind} series {wanted!r}: {error!r}; it stays empty')
			self._seriesFeed = None

	def _seriesChanged(self):
		try:
			self.update()
		except RuntimeError:
			pass  # deleted by a reload while the feed outlived it

	def _connect(self):
		if self._key is None:
			self._closeSource()
			return
		if self._sourceKey != self._key:
			self._closeSource()
			try:
				source = openValueSource(self._key, f'retro {self._kind}', 'it shows no value')
			except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
				log.warning(f'retro {self._kind} {self._key!r}: {error!r}; it shows no value')
				source = None
			self._source = source
			self._sourceKey = self._key
			self._value = None
			self._received = False
			self._lastSeen = None
			if source is not None:
				try:
					source.subscribe(lambda value: self._got(value))
				except Exception:  # noqa: BLE001
					pass
				current = source.get()
				if current is not Unset:
					self._received = True
					if current is not None:
						self._value = current
						self._lastSeen = self._clockNow()
		self._connectSeries()

	def _got(self, value):
		if value is None or value is Unset:
			self._value = None
			self._received = True
			self._lastSeen = None
		else:
			self._value = value
			self._received = True
			self._lastSeen = self._clockNow()
		self._applyStale(self._computeStale())
		self._scheduleStale()
		try:
			self.update()
		except RuntimeError:
			pass  # deleted by a reload while the source outlived it

	# -- stale ---------------------------------------------------------------------------------

	@staticmethod
	def _clockNow() -> float:
		return localNow().timestamp()

	def _computeStale(self) -> bool:
		if self._value is None or self._lastSeen is None or not self._staleLimit:
			return False
		return self._clockNow() - self._lastSeen > self._staleLimit

	def _applyStale(self, stale: bool) -> None:
		if stale == self._stale:
			return
		self._stale = stale
		if stale:
			self._transitions.clear()
			self._pendingTransitions.clear()
		self._syncTick()

	def _checkStale(self):
		self._applyStale(self._computeStale())
		self._scheduleStale()
		self.update()

	def _scheduleStale(self):
		timer = getattr(self, '_staleTimer', None)
		if timer is None:
			return
		timer.stop()
		if self._stale or self._value is None or self._lastSeen is None or not self._staleLimit:
			return
		remaining = self._lastSeen + self._staleLimit - self._clockNow()
		if remaining <= 0:
			QTimer.singleShot(0, self._checkStale)
			return
		timer.start(int(min(remaining, 3600) * 1000) + 50)

	# -- motion: the one shared slow timer ---------------------------------------------------

	def _flawValues(self, upClose: Optional[bool] = None) -> dict:
		kind = self._kindObj
		return effectiveFlaws(self._flaws, self._upClose() if upClose is None else upClose,
		                      getattr(kind, 'DEFAULT_FLAWS', None))

	def _needsTick(self) -> bool:
		if self._stale:
			if self._kindObj is None:
				return False
			try:
				return bool(self._kindObj.wantsTickWhileStale(self))
			except Exception:  # noqa: BLE001
				return False
		if self._transitions or self._pendingTransitions:
			return True
		if self._kindObj is not None and self._tickVisibleLook():
			return True
		try:
			return self._flawValues().get('flicker', 0.0) > 0
		except Exception:  # noqa: BLE001
			return False

	def _tickVisibleLook(self) -> bool:
		try:
			return bool(self._kindObj.wantsTick(self))
		except Exception:  # noqa: BLE001
			return False

	def _tickVisible(self) -> bool:
		try:
			return self._needsTick() and self.isVisible() and self.scene() is not None
		except RuntimeError:
			return False

	def _syncTick(self):
		if not getattr(self, '_ready', False):
			return
		want = self._needsTick()
		clock = sharedClock()
		if want and not self._subscribed:
			clock.subscribe(self)
			self._subscribed = True
		elif not want and self._subscribed:
			clock.unsubscribe(self)
			self._subscribed = False
		elif self._subscribed:
			clock.refresh()

	def _tick(self, now: float):
		self._tickTime = now
		expired = []
		for index, transition in list(self._transitions.items()):
			steps = int(transition.get('steps', 1))
			if now - transition['start'] >= transition['duration']:
				if steps > 1 and int(transition.get('lastStep', 0)) < steps - 1:
					transition['lastStep'] = steps - 1
					self._transitionCue(index, transition, steps - 1)
				expired.append(index)
				continue
			if steps > 1:
				step, _ = self._transitionStep(transition, now)
				if step > int(transition.get('lastStep', -1)):
					transition['lastStep'] = step
					self._transitionCue(index, transition, step)
		for index in expired:
			self._transitions.pop(index, None)
		dirty = bool(expired)
		if self._pumpTransitions(now):
			dirty = True
		if not dirty:
			kind = self._kindObj
			if kind is not None:
				try:
					dirty = bool(kind.tick(self, now))
				except Exception:  # noqa: BLE001 - a failed tick keeps the display alive
					dirty = True
			else:
				dirty = True
		if dirty:
			self.update()
		if expired and not self._needsTick():
			self._syncTick()

	def itemChange(self, change, value):
		try:
			if self._ready and change in (
				QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged,
				QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged,
			):
				self._syncTick()
		except Exception:  # noqa: BLE001
			pass
		return super().itemChange(change, value)

	# -- size / style --------------------------------------------------------------------------

	def _densityName(self):
		try:
			from LevityDash.lib.ui import density
			from LevityDash.lib.config import userConfig
			scene = self.scene()
			base = getattr(scene, 'base', None) if scene is not None else None
			dashboard = getattr(base, 'density', None)
			config = userConfig.get('Display', 'density', fallback=None)
			return density.choose(dashboard, config)
		except Exception:  # noqa: BLE001
			return None

	def _upClose(self) -> bool:
		if self._detail == 'close':
			return True
		if self._detail == 'room':
			return False
		return self._densityName() != 'room'

	def _themeName(self):
		try:
			return str(getattr(theme.active(), 'name', '') or '')
		except Exception:  # noqa: BLE001
			return ''

	def _styleFor(self, kind, table, upClose: bool) -> dict:
		look = kind.normalizeLook(self._look, table)
		key = (kind.name, table.id, canonical(look), self._themeName(), bool(upClose),
		       canonical(kind.styleKey(look, table, upClose)))
		if self._styleKey != key or self._styleCache is None:
			self._styleCache = kind.resolveStyle(look, table, upClose)
			self._styleKey = key
		return self._styleCache

	def _noise(self, index: int) -> dict:
		key = (self._seedName, self._kind, index)
		noise = self._noiseCache.get(key)
		if noise is None:
			rng = cellRandom(self._seedName or 'retro', index)
			noise = {
				'uneven': rng.random(),
				'flickerPhase': rng.random() * 2 * math.pi,
				'flickerRate': 2.0 + 2.4 * rng.random(),
				'dust': [(rng.random(), rng.random(), rng.random(), rng.random()) for _ in range(10)],
			}
			self._noiseCache[key] = noise
		return noise

	# -- states --------------------------------------------------------------------------------

	def _effectiveOverflow(self) -> str:
		"""`on-overflow`, or the kind's own default when the item does not set one."""
		if self._onOverflow is not None:
			return self._onOverflow
		kind = self._kindObj
		return getattr(kind, 'DEFAULT_OVERFLOW', 'precision') if kind is not None else 'precision'

	def _effectiveAlign(self) -> str:
		"""`align`, or the kind's own default when the item does not set one."""
		if self._align is not None:
			return self._align
		kind = self._kindObj
		return getattr(kind, 'DEFAULT_ALIGN', 'right') if kind is not None else 'right'

	def _resolved(self, table, kind) -> tuple:
		"""`(mode, value, prepared_or_none, caption_text)` for the current reading."""
		upClose = self._upClose()
		if getattr(kind, 'SELF_SOURCED', False):
			return 'normal', None, None, unitCaption(None, None, self._caption, upClose)
		value = self._value if self._key is not None else None
		mode = 'normal'
		prepared = None
		fixedText = None if self._key is not None else self._text
		if self._key is not None:
			if not self._received:
				mode = 'loading'
			elif self._value is None:
				mode = 'empty'
		elif fixedText is None:
			mode = 'loading'
		if mode == 'normal':
			policy = self._effectiveOverflow()
			if policy == 'scroll' and not getattr(kind, 'SCROLL', False):
				policy = 'dashes'
			prepared = prepareDisplay(
				value, fixedText, self._format, self._cells, self._effectiveAlign(), policy,
				self._missing, table=table, shrinkable=kind.shrinkable,
				defaultCells=kind.defaultCells(table),
			)
			if prepared.text is None:
				mode = 'empty'
		caption = unitCaption(value, prepared.text if prepared is not None else None, self._caption, upClose)
		return mode, value, prepared, caption

	def _resolvedRaw(self, table, kind) -> tuple:
		"""`(mode, value, raw_text, caption_text)` for a whole-display kind (the unpadded reading)."""
		upClose = self._upClose()
		if getattr(kind, 'SELF_SOURCED', False):
			return 'normal', None, None, unitCaption(None, None, self._caption, upClose)
		value = self._value if self._key is not None else None
		mode = 'normal'
		raw = None
		fixedText = None if self._key is not None else self._text
		if self._key is not None:
			if not self._received:
				mode = 'loading'
			elif self._value is None:
				mode = 'empty'
			else:
				raw = formatValue(self._value, self._format)
		elif fixedText is None:
			mode = 'loading'
		else:
			raw = str(fixedText)
		if mode == 'normal' and raw is None:
			mode = 'empty'
		caption = unitCaption(value, raw, self._caption, upClose)
		return mode, value, raw, caption

	def _usesFor(self, mode: str, prepared: Optional[Prepared], table, kind) -> tuple:
		if mode == 'normal' and prepared is not None:
			cells = prepared.cells
			out = []
			for use in prepared.uses:
				if use.status == 'exact' or use.status == 'folded' or use.status == 'approximated':
					out.append((use.glyph, 'lit', use))
				elif use.status == 'blank':
					out.append((use.glyph, 'blank', use))
				elif use.status == 'missing-blank':
					out.append((None, 'missing-blank', use))
				elif use.status == 'missing-dim':
					out.append((use.glyph, 'ghost', use))
				elif use.status == 'missing-box':
					out.append((use.glyph, 'box', use))
				else:
					out.append((use.glyph, 'lit', use))
			return tuple(out)
		width = self._cells
		if width is None:
			width = formatWidth(self._format) or kind.defaultCells(table)
		cells = max(1, int(width))
		blankUse = spaceUse(table)
		blank = (blankUse.glyph, 'blank', blankUse)
		if mode == 'loading':
			placeholder = table.placeholderKey or table.boxKey
			uses = [(placeholder, 'placeholder', GlyphUse('', placeholder, 'placeholder'))]
			uses += [blank] * (cells - 1)
			return tuple(uses)
		ghost = table.ghostKey
		return tuple((ghost, 'ghost', GlyphUse('', ghost, 'ghost')) for _ in range(cells))

	# -- painting ------------------------------------------------------------------------------

	def _cellOpacity(self, flaws: dict, index: int, stale: bool, state: str) -> float:
		noise = self._noise(index)
		factor = 1.0
		if stale and getattr(self._kindObj, 'DIM_ON_STALE', True):
			factor *= 0.40
		uneven = flaws.get('uneven', 0.0)
		if uneven > 0:
			factor *= 1.0 - uneven * 0.5 * noise['uneven']
		flicker = flaws.get('flicker', 0.0)
		if flicker > 0 and not stale and state in ('lit', 'box', 'ghost', 'placeholder'):
			t = self._tickTime
			phase = t * noise['flickerRate'] + noise['flickerPhase']
			dip = max(0.0, math.sin(phase)) ** 12   # an occasional slow dim, not a strobe
			factor *= 1.0 - flicker * 0.55 * dip
		return max(0.0, min(1.0, factor))

	def _captionFont(self, cellHeight: float) -> tuple:
		try:
			family = theme.active().font('body')
		except Exception:  # noqa: BLE001
			family = None
		font = QFont(family) if family else QFont()
		font.setPixelSize(max(1, round(cellHeight * 0.16)))
		return font, QColor(Color.decode('$muted').QColor)

	def _paintDust(self, painter: QPainter, layout, flaws: dict) -> None:
		dust = flaws.get('dust', 0.0)
		if dust <= 0:
			return
		painter.save()
		painter.setPen(Qt.PenStyle.NoPen)
		count = max(0, min(10, int(round(dust * 18))))
		for index in range(layout.cells):
			if count <= 0:
				break
			x, y, w, h = layout.rect(index)
			for u, v, a, r in self._noise(index)['dust'][:count]:
				color = QColor(255, 250, 238, int(max(0.0, min(1.0, dust * 0.55 * (0.3 + 0.7 * a))) * 255))
				painter.setBrush(color)
				px, py = x + w * u, y + h * v
				radius = max(0.4, min(w, h) * (0.006 + 0.014 * r))
				painter.drawEllipse(QRectF(px - radius, py - radius, radius * 2, radius * 2))
		painter.restore()

	def _transitionStep(self, transition: dict, now: float) -> tuple:
		"""`(step, t)` of an active cell transition at `now`."""
		steps = int(transition.get('steps', 1))
		stepDuration = max(1e-6, float(transition.get('stepDuration', transition.get('duration', 0.0))))
		elapsed = max(0.0, now - float(transition['start']))
		position = (elapsed + 1e-9) / stepDuration
		if position >= steps:
			return steps - 1, 1.0
		step = int(position)
		return step, max(0.0, min(1.0, position - step))

	def _transitionCue(self, index: int, transition: dict, step: int) -> None:
		cue = getattr(self._kindObj, 'STEP_CUE', None)
		if not cue:
			return
		try:
			self.soundCue(cue, cell=index)
		except Exception:  # noqa: BLE001 - sound never delays or breaks a visual change
			pass

	def _requestTransitionFrames(self, transition: dict) -> None:
		kind = transition.get('kind')
		table = transition.get('table')
		if kind is None or table is None:
			return
		style = transition['style']
		flaws = transition['flaws']
		upClose = transition['upClose']
		count = int(transition['count'])
		picW, picH = int(transition['picW']), int(transition['picH'])
		fkey = transition['fkey']
		themeName = transition['themeName']
		pad = transition['pad']
		book = flipbooks()
		for stepIndex, (frm, to, frmState, toState) in enumerate(transition['pairs']):
			key = book.keyFor(kind.name, table.id, frm, frmState, to, toState, count, picW, picH,
			                  style, fkey, upClose, themeName)
			transition['keys'][stepIndex] = key

			def drawFrame(painter, rect, frame, frm=frm, to=to, count=count, kind=kind, table=table,
			              style=style, flaws=flaws, upClose=upClose, pad=pad):
				t = frame / max(1, count - 1)
				core = rect.adjusted(pad[0], pad[1], -pad[2], -pad[3])
				kind.drawTransitionFrame(painter, core, frm, to, t, style, flaws, table, upClose)

			book.request(key, count, picW, picH, drawFrame, callback=self._picturesLanded)

	def _pumpTransitions(self, now: float) -> bool:
		"""Start queued cells in delay order while fewer than `max-active` are animating."""
		if not self._pendingTransitions:
			return False
		activated = False
		limit = self._transitionMaxActive
		self._pendingTransitions.sort(key=lambda d: (float(d.get('ready', 0.0)), int(d.get('index', 0))))
		while self._pendingTransitions:
			if limit is not None and len(self._transitions) >= limit:
				break
			candidate = self._pendingTransitions[0]
			if float(candidate.get('ready', 0.0)) > now:
				break
			self._pendingTransitions.pop(0)
			candidate['start'] = max(float(candidate.get('ready', now)), now)
			index = candidate['index']
			self._transitions[index] = candidate
			candidate['lastStep'] = 0
			self._requestTransitionFrames(candidate)
			self._transitionCue(index, candidate, 0)
			activated = True
		return activated

	def _advanceTransitions(self, mode: str, uses: tuple, kind, table, style: dict, flaws: dict,
	                        upClose: bool, pixelW: int, pixelH: int, themeName: str, duration: float,
	                        animated: bool):
		if mode != 'normal' or not animated or self._stale:
			if mode != 'normal' or not animated or self._stale:
				self._transitions.clear()
				self._pendingTransitions.clear()
			self._prevMode = mode
			self._prevUses = uses
			return
		previousUses, previousMode = self._prevUses, self._prevMode
		self._prevMode = mode
		self._prevUses = uses
		if previousUses is None or previousMode != 'normal':
			return
		if uses == previousUses:
			return   # a repaint while a change is still playing keeps it going
		now = self._tickTime or time.monotonic()
		fkey = flawKey(flaws)
		look = kind.normalizeLook(self._look, table)
		count = max(2, int(kind.transitionFrames(look)))
		padL, padT, padR, padB = _padPixels(kind, style, pixelH)
		picW, picH = pixelW + padL + padR, pixelH + padT + padB
		lag = max(0.0, float(flaws.get('lag', 0.0)))
		seed = self._seedName or 'retro'
		try:
			delays = kind.transitionDelays(look, table, previousUses, uses) or {}
		except Exception:  # noqa: BLE001 - bad timing falls back to no extra delay
			delays = {}
		self._transitionMaxActive = kind.maxActive(look)
		if self._transitionMaxActive is not None:
			try:
				self._transitionMaxActive = max(1, int(self._transitionMaxActive))
			except (TypeError, ValueError):
				self._transitionMaxActive = None

		descriptors = []
		for index, (glyph, state, use) in enumerate(uses):
			old = previousUses[index] if index < len(previousUses) else None
			if old is None:
				continue
			oldGlyph, oldState, _ = old
			if oldGlyph == glyph and oldState == state:
				continue
			try:
				path = list(kind.transitionPath(look, table, oldGlyph, glyph) or [])
			except Exception:  # noqa: BLE001 - a bad path falls back to one pair
				path = []
			if not path:
				path = [oldGlyph, glyph]
			if len(path) == 1:
				path = [oldGlyph, glyph]
			steps = max(1, len(path) - 1)
			stepDuration = max(0.001, float(duration))
			pairs, keys = [], []
			for stepIndex in range(steps):
				fromGlyph, toGlyph = path[stepIndex], path[stepIndex + 1]
				fromState = oldState if stepIndex == 0 else 'lit'
				toState = state if stepIndex == steps - 1 else 'lit'
				pairs.append((fromGlyph, toGlyph, fromState, toState))
				keys.append(None)
			try:
				noiseDelay = lag * float(cellRandom(f'{seed}:lag', index).random()) if lag > 0 else 0.0
			except Exception:  # noqa: BLE001
				noiseDelay = 0.0
			try:
				delay = float(delays.get(index, 0.0)) + noiseDelay
			except (TypeError, ValueError):
				delay = noiseDelay
			delay = max(0.0, delay)
			transition = {
				'index': index, 'old': oldGlyph, 'oldState': oldState, 'new': glyph, 'newState': state,
				'path': path, 'pairs': pairs, 'keys': keys, 'steps': steps,
				'start': now + delay, 'ready': now + delay, 'duration': stepDuration * steps,
				'stepDuration': stepDuration, 'count': count, 'lastStep': -1,
				'kind': kind, 'table': table, 'style': style, 'flaws': flaws, 'upClose': upClose,
				'picW': picW, 'picH': picH, 'fkey': fkey, 'themeName': themeName,
				'pad': (padL, padT, padR, padB),
			}
			self._transitions.pop(index, None)
			self._pendingTransitions = [d for d in self._pendingTransitions if d.get('index') != index]
			descriptors.append(transition)

		if not descriptors:
			return
		boardCue = getattr(kind, 'BOARD_CUE', None)
		if boardCue and len(descriptors) > 1:
			try:
				spec = self.soundSpec()
				if spec.on and spec.cue == boardCue:
					self.soundCue(boardCue, strength=min(1.0, len(descriptors) / 8.0))
			except Exception:  # noqa: BLE001 - sound never delays a visual change
				pass
		self._pendingTransitions.extend(descriptors)
		self._pumpTransitions(now)

	def _picturesLanded(self):
		try:
			self.update()
		except RuntimeError:
			pass

	def _paintDustArea(self, painter: QPainter, area: QRectF, flaws: dict) -> None:
		dust = flaws.get('dust', 0.0)
		if dust <= 0:
			return
		count = max(0, min(10, int(round(dust * 18))))
		if count <= 0:
			return
		painter.save()
		painter.setPen(Qt.PenStyle.NoPen)
		for u, v, a, r in self._noise(0)['dust'][:count]:
			color = QColor(255, 250, 238, int(max(0.0, min(1.0, dust * 0.55 * (0.3 + 0.7 * a))) * 255))
			painter.setBrush(color)
			px, py = area.left() + area.width() * u, area.top() + area.height() * v
			radius = max(0.4, min(area.width(), area.height()) * (0.004 + 0.010 * r))
			painter.drawEllipse(QRectF(px - radius, py - radius, radius * 2, radius * 2))
		painter.restore()

	def _drawWhole(self, kind, painter: QPainter, rect: QRectF, table, style: dict, flaws: dict,
	               upClose: bool) -> None:
		mode, value, raw, caption = self._resolvedRaw(table, kind)
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		try:
			area = QRectF(rect)
			captionH = 0.0
			if caption:
				captionH = max(2.0, rect.height() * 0.14)
				area.setHeight(max(1.0, rect.height() - captionH))
			opacity = self._cellOpacity(flaws, 0, self._stale, 'lit')
			painter.save()
			painter.setOpacity(max(0.0, min(1.0, painter.opacity() * opacity)))
			kind.drawDisplay(self, painter, area, table, style, flaws, upClose, mode, raw, self._stale)
			painter.restore()
			self._paintDustArea(painter, area, flaws)
			if caption:
				font, ink = self._captionFont(area.height())
				painter.setFont(font)
				painter.setPen(ink)
				captionRect = QRectF(rect.left(), area.bottom(), rect.width(), captionH)
				painter.drawText(captionRect, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter), str(caption))
		finally:
			painter.restore()
		self._syncTick()

	def drawInto(self, painter: QPainter, rect: QRectF):
		"""The picture of the current reading on `painter`, in `rect`. Also what tests and renders call."""
		kind = registry.getKind(self._kind)
		table = self._table
		if table is None:
			self._selectTable()
			table = self._table
		upClose = self._upClose()
		self._applyStale(self._computeStale())
		flaws = self._flawValues(upClose)
		style = self._styleFor(kind, table, upClose)
		if getattr(kind, 'WHOLE', False):
			self._drawWhole(kind, painter, rect, table, style, flaws, upClose)
			return
		mode, value, prepared, caption = self._resolved(table, kind)
		uses = self._usesFor(mode, prepared, table, kind)

		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		try:
			area = QRectF(rect)
			captionH = 0.0
			if caption:
				captionH = max(2.0, rect.height() * 0.14)
				area.setHeight(max(1.0, rect.height() - captionH))
			layout = cellLayout((area.left(), area.top(), area.width(), area.height()), len(uses), table.aspect, table.gap)
			if layout.cellWidth <= 0.5 or layout.cellHeight <= 0.5:
				return
			try:
				dpr = max(1.0, min(3.0, float(painter.device().devicePixelRatioF())))
			except Exception:  # noqa: BLE001
				dpr = 1.0
			pixelW = max(1, round(layout.cellWidth * dpr))
			pixelH = max(1, round(layout.cellHeight * dpr))
			themeName = self._themeName()
			fkey = flawKey(flaws)
			look = kind.normalizeLook(self._look, table)
			animated = kind.hasTransition(look)
			duration = kind.transitionDuration(look) if animated else 0.0
			self._advanceTransitions(mode, uses, kind, table, style, flaws, upClose, pixelW, pixelH, themeName, duration, animated)
			if animated and (self._transitions or self._pendingTransitions):
				self._syncTick()

			padL, padT, padR, padB = _padPixels(kind, style, pixelH)
			picW, picH = pixelW + padL + padR, pixelH + padT + padB
			tilt = max(0.0, float(flaws.get('tilt', 0.0)))
			seed = self._seedName or 'retro'
			for index, (glyph, state, use) in enumerate(uses):
				x, y, w, h = layout.rect(index)
				cellRect = QRectF(x, y, w, h)
				cellTarget = QRectF(x - padL / dpr, y - padT / dpr, picW / dpr, picH / dpr)
				opacity = self._cellOpacity(flaws, index, self._stale, state)
				painter.save()
				painter.setOpacity(opacity)
				if tilt > 0.004:
					rng = cellRandom(f'{seed}:tilt', index)
					angle = (rng.random() - 0.5) * 2.0 * tilt * 4.0
					dx = (rng.random() - 0.5) * 2.0 * tilt * layout.cellWidth * 0.035
					dy = (rng.random() - 0.5) * 2.0 * tilt * layout.cellHeight * 0.025
					center = cellRect.center()
					painter.translate(dx, dy)
					painter.translate(center.x(), center.y())
					painter.rotate(angle)
					painter.translate(-center.x(), -center.y())
				transition = self._transitions.get(index) if mode == 'normal' else None
				if transition is not None:
					now = self._tickTime or time.monotonic()
					step, progress = self._transitionStep(transition, now)
					pairs = transition.get('pairs') or []
					if pairs and step < len(pairs):
						fromGlyph, toGlyph = pairs[step][0], pairs[step][1]
					else:
						fromGlyph, toGlyph = transition.get('old'), transition.get('new')
					keys = transition.get('keys') or []
					key = keys[step] if step < len(keys) else None
					frames = flipbooks().get(key) if key else None
					if frames:
						frameIndex = min(len(frames) - 1, int(round(progress * (len(frames) - 1))))
						painter.drawImage(cellTarget, frames[frameIndex])
					else:
						kind.drawTransitionFrame(painter, cellRect, fromGlyph, toGlyph, progress,
						                         style, flaws, table, upClose)
				else:
					key = sharedAtlas().keyFor(kind.name, table.id, glyph, state, picW, picH, style, fkey, upClose, themeName)
					image = sharedAtlas().get(key)
					if image is None:
						def draw(painter, imageRect, glyph=glyph, state=state, style=style, flaws=flaws, kind=kind,
						         table=table, upClose=upClose, pad=(padL, padT, padR, padB)):
							core = imageRect.adjusted(pad[0], pad[1], -pad[2], -pad[3])
							kind.drawCell(painter, core, glyph, state, style, flaws, table, upClose)
						sharedAtlas().request(key, picW, picH, draw, callback=self._picturesLanded)
						kind.drawCell(painter, cellRect, glyph, state, style, flaws, table, upClose)
					else:
						painter.drawImage(cellTarget, image)
				painter.restore()

			self._paintDust(painter, layout, flaws)
			if caption:
				font, ink = self._captionFont(layout.cellHeight)
				painter.setFont(font)
				painter.setPen(ink)
				captionRect = QRectF(rect.left(), area.bottom(), rect.width(), captionH)
				painter.drawText(captionRect, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter), str(caption))
			try:
				kind.drawOverlay(self, painter, rect, table, style, flaws, upClose, mode, self._stale)
			except Exception:  # noqa: BLE001 - a frame overlay must not stop the cells
				pass
		finally:
			painter.restore()

	def paint(self, painter: QPainter, option=None, widget=None):
		rect = QRectF(self.rect())
		if rect.width() < 4 or rect.height() < 4:
			return
		try:
			self.drawInto(painter, rect)
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if self._paintError != repr(error):
				self._paintError = repr(error)
				log.exception(f'retro {self._kind} failed to paint: {error!r}')

	# -- sound (the hook only; kinds ship their cues) -----------------------------------------

	def soundSpec(self) -> SoundSpec:
		spec = parseSound(self._sound)
		return SoundSpec(on=bool(spec.get('on', False)), volume=float(spec.get('volume', 0.4)),
		                 quietHours=spec.get('quiet-hours', 'night'), cue=spec.get('cue', 'auto'))

	def _nightActive(self) -> bool:
		try:
			scene = self.scene()
			base = getattr(scene, 'base', None) if scene is not None else None
			nm = getattr(base, '_nightMode', None)
			return bool(nm is not None and float(getattr(nm, 'level', 0.0)) >= 0.5)
		except Exception:  # noqa: BLE001
			return False

	def soundCue(self, cue: str = 'auto', cell: Optional[int] = None, strength: float = 1.0) -> bool:
		"""Ask for a cue after a visual change. Returns True when an audio backend would play it.

		Off by default (`sound: {on: false}`), silent in quiet hours and when `on` is off; sound must
		never delay a visual change, so call this after the cell has been drawn or queued.
		"""
		try:
			spec = self.soundSpec()
		except Exception:  # noqa: BLE001
			return False
		if not spec.on:
			return False
		requested = str(cue).strip().lower()
		if requested in ('none', 'off') or spec.cue == 'none':
			return False
		if spec.cue != 'auto' and requested != 'auto' and requested != spec.cue:
			return False
		volume = spec.volume * masterVolume() * max(0.0, min(1.0, float(strength)))
		if volume <= 0:
			return False
		now = localNow()
		minutes = now.hour * 60 + now.minute + now.second / 60
		if inQuietHours(spec, minutes, self._nightActive()):
			return False
		return bool(self._playSound(requested if requested != 'auto' else spec.cue, volume, cell))

	def _playSound(self, cue: str, volume: float, cell: Optional[int]) -> bool:
		"""Let the kind play its own cue (a flap board ships a soft clack); silent by default."""
		kind = self._kindObj
		if kind is None:
			return False
		try:
			return bool(kind.playCue(self, cue, volume, cell))
		except Exception:  # noqa: BLE001 - sound never breaks the item
			return False

	# -- lifecycle -----------------------------------------------------------------------------

	def release(self):
		"""Stop timers, let go of the value source and the shared clock. Reload and `delete` both end here."""
		for timer in (getattr(self, '_staleTimer', None),):
			if timer is not None:
				timer.stop()
		self._closeSource()
		if self._subscribed:
			try:
				sharedClock().unsubscribe(self)
			except Exception:  # noqa: BLE001
				pass
			self._subscribed = False
		self._transitions.clear()
		self._pendingTransitions.clear()
		self._kindState.clear()

	def delete(self):
		self.release()
		super().delete()
