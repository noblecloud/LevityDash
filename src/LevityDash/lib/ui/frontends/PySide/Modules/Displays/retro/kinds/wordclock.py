"""`kind: wordclock`: a grid of letters where the words of the time light up and the rest stay dim.

```yaml
- type: retro
  kind: wordclock
  grid: ['ITLISASTIME', 'ACQUARTERDC', ...]   # optional: the rule's own grid is the default
  phrase: english-five-minute                 # a rule set from resources/retro/wordclock/
  look: {on: '#ffb000', off: '#3a3122', background: '#0f0e0c', shape: round, pitch: 0.85, fade: 0.35}
```

The phrase rules are JSON (`retro/wordclock.py`): a grid and the words for each five-minute step.
The item lights the phrase's words in the grid; a second pair, noon and midnight are all
`TWELVE`; the time rounds to the nearest five minutes. When the lit set changes it fades over
`look.fade` seconds (the shared slow timer wakes at the minute; nothing repaints while it is still).
Letters are drawn with the `dots` 5x7 bitmap font and cached in the shared glyph atlas.
"""
from __future__ import annotations

import time
from typing import Any, Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter

from LevityDash.lib.utils.shared import now as localNow

from .. import wordclock
from ..atlas import atlas as sharedAtlas
from ..glyphs import GlyphTable, RetroError, loadTable
from ..model import flawKey, gridLayout
from .base import RetroKind
from .dots import drawGlyphCell, resolveDotLook

__all__ = ['WordclockKind', 'WORDCLOCK']

_LOOK_KEYS = ('on', 'off', 'background', 'shape', 'pitch', 'glow', 'fade')


def _number(name: str, value, low: float, high: float) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'wordclock look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'wordclock look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


class WordclockKind(RetroKind):
	name = 'wordclock'
	title = 'Word clock'
	DEFAULT_PHRASE = 'english-five-minute'
	DEFAULT_LOOK = {
		'on': '#ffb000',
		'off': '#4a3e2c',
		'background': '#0f0e0c',
		'shape': 'round',
		'pitch': 0.85,
		'glow': 0.30,
		'fade': 0.35,
	}
	DEFAULT_FLAWS = {}
	shrinkable = False
	DEFAULT_OVERFLOW = 'precision'
	WHOLE = True
	SELF_SOURCED = True

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		return loadTable('dots', layout or '5x7')

	def defaultLayout(self) -> Optional[str]:
		return '5x7'

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		if isinstance(raw, dict):
			raw = {('on' if k is True else 'off' if k is False else k): v for k, v in raw.items()}
		look = super().normalizeLook(raw, table)
		shape = str(look.get('shape', 'round')).strip().lower()
		if shape not in ('round', 'square'):
			raise RetroError(f"wordclock look: shape is round or square, not {look.get('shape')!r}")
		look['shape'] = shape
		look['pitch'] = _number('pitch', look.get('pitch', 0.85), 0.2, 1.0)
		look['glow'] = _number('glow', look.get('glow', 0.30), 0.0, 1.0)
		look['fade'] = _number('fade', look.get('fade', 0.35), 0.0, 5.0)
		for key in ('on', 'off', 'background'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'wordclock look: {key} is a colour, not {value!r}')
		return look

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = resolveDotLook(dict(look, mode='led'), table, upClose)
		style['fade'] = float(look.get('fade', 0.35))
		return style

	def _phraseOf(self, item) -> str:
		return str(item._phrase or self.DEFAULT_PHRASE).strip().lower()

	def validateLayout(self, layout: str) -> None:
		self.table(layout)

	def validatePhrase(self, phrase: Optional[str]) -> None:
		wordclock.loadRule(phrase or self.DEFAULT_PHRASE)

	def validateGridSetting(self, grid, phrase: Optional[str] = None, layout: Optional[str] = None) -> None:
		rule = wordclock.loadRule(phrase or self.DEFAULT_PHRASE)
		table = self.table(layout)
		if grid is None:
			grid = rule.get('grid')
			if not grid:
				raise RetroError('wordclock needs grid: a list of letter rows (this phrase has no default grid)')
		elif isinstance(grid, dict):
			raise RetroError('wordclock grid is a list of letter rows, not {cols, rows} of dots')
		grid = [str(row) for row in grid]
		if not grid or any(not row for row in grid):
			raise RetroError('wordclock grid is a non-empty list of non-empty letter rows')
		width = len(grid[0])
		if any(len(row) != width for row in grid):
			raise RetroError('wordclock grid rows are all the same length')
		for row in grid:
			for ch in row:
				if ch != ' ' and not table.canShow(ch):
					raise RetroError(f'wordclock grid has {ch!r}, which is not in the {table.id} table')
		wordclock.validateGrid(grid, rule)

	@staticmethod
	def _gridFor(item, rule: dict) -> list:
		grid = item._grid
		if grid is None:
			grid = rule.get('grid')
			if not grid:
				raise RetroError('wordclock needs grid: a list of letter rows (this phrase has no default grid)')
		elif isinstance(grid, dict):
			raise RetroError('wordclock grid is a list of letter rows, not {cols, rows} of dots')
		grid = [str(row) for row in grid]
		if not grid or any(not row for row in grid):
			raise RetroError('wordclock grid is a non-empty list of non-empty letter rows')
		width = len(grid[0])
		if any(len(row) != width for row in grid):
			raise RetroError('wordclock grid rows are all the same length')
		return grid

	def _resolved(self, item):
		"""`(rule, grid)` for this item, from the validated cache or re-read."""
		rule = getattr(item, '_wordclockRule', None)
		grid = getattr(item, '_wordclockGrid', None)
		if rule is None or grid is None:
			rule = wordclock.loadRule(self._phraseOf(item))
			grid = self._gridFor(item, rule)
			item._wordclockRule = rule
			item._wordclockGrid = grid
		return rule, grid

	def wantsTick(self, item) -> bool:
		return True

	def tick(self, item, now: float) -> bool:
		state = item._kindState.get('wordclock')
		current = wordclock.minuteKey(localNow())
		if state is None or state.get('minuteKey') != current:
			return True
		if state.get('fadeStart') is not None:
			duration = float(self.normalizeLook(item._look, item._table).get('fade', 0.35))
			if duration <= 0 or now - state['fadeStart'] >= duration:
				state['fadeStart'] = None
			return True
		return False

	def drawDisplay(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, style: dict, flaws: dict,
	                upClose: bool, mode: str, raw: Optional[str], stale: bool) -> None:
		rule, grid = self._resolved(item)
		rows, cols = len(grid), len(grid[0])
		lay = gridLayout((rect.left(), rect.top(), rect.width(), rect.height()), cols, rows, table.aspect, table.gap)
		if lay.cellHeight <= 0 or lay.cellWidth <= 0:
			return
		themeName = item._themeName()
		fkey = flawKey(flaws)
		try:
			dpr = max(1.0, min(3.0, float(painter.device().devicePixelRatioF())))
		except Exception:  # noqa: BLE001
			dpr = 1.0

		# Cell glass behind the letters.
		bg = QColor(style['background'])
		if bg.alpha():
			painter.save()
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(bg)
			radius = min(rect.width(), rect.height()) * 0.04
			painter.drawRoundedRect(rect, radius, radius)
			painter.restore()

		moment = localNow()
		words = wordclock.phraseWords(rule, moment.hour, moment.minute)
		cells = wordclock.litCells(grid, rule, words)
		lit = wordclock.litIndices(grid, cells)
		mkey = wordclock.minuteKey(moment)
		fade = float(style.get('fade', 0.35))
		now = item._tickTime or time.monotonic()
		state = item._kindState.get('wordclock')
		if state is None:
			state = item._kindState['wordclock'] = {
				'minuteKey': mkey, 'lit': lit, 'prevLit': lit, 'fadeStart': None,
			}
		elif state.get('minuteKey') != mkey:
			state['prevLit'] = state.get('lit', lit)
			state['lit'] = lit
			state['minuteKey'] = mkey
			state['fadeStart'] = now if fade > 0 else None
		if state.get('fadeStart') is None:
			t = 1.0
			state['prevLit'] = lit
		else:
			t = max(0.0, min(1.0, (now - state['fadeStart']) / max(1e-6, fade)))
			if t >= 1.0:
				state['fadeStart'] = None
				state['prevLit'] = lit
		prevLit = state.get('prevLit', lit)

		for index in range(rows * cols):
			row, col = divmod(index, cols)
			ch = grid[row][col]
			if ch == ' ':
				continue
			use = table.resolveChar(ch, 'blank')
			glyph = use.glyph
			if not glyph:
				continue
			x, y, w, h = lay.rect(index)
			cellRect = QRectF(x, y, w, h)
			pixelW = max(1, round(lay.cellWidth * dpr))
			pixelH = max(1, round(lay.cellHeight * dpr))

			def cellImage(stateName: str):
				key = sharedAtlas().keyFor('wordclock', table.id, glyph, stateName, pixelW, pixelH, style, fkey,
				                           upClose, themeName)
				image = sharedAtlas().get(key)
				if image is None:
					def draw(p, r, glyph=glyph, stateName=stateName):
						drawGlyphCell(p, r, table, glyph, style, stateName, upClose)
					sharedAtlas().request(key, pixelW, pixelH, draw, callback=item._picturesLanded)
					return None
				return image

			ghost = cellImage('ghost')
			if ghost is not None:
				painter.drawImage(cellRect, ghost)
			else:
				drawGlyphCell(painter, cellRect, table, glyph, style, 'ghost', upClose)

			wasLit = index in prevLit
			isLit = index in lit
			if isLit and wasLit:
				alpha = 1.0
			elif isLit:
				alpha = t
			elif wasLit:
				alpha = 1.0 - t
			else:
				alpha = 0.0
			if alpha <= 0.004:
				continue
			litImage = cellImage('lit')
			painter.save()
			painter.setOpacity(max(0.0, min(1.0, painter.opacity() * alpha)))
			if litImage is not None:
				painter.drawImage(cellRect, litImage)
			else:
				drawGlyphCell(painter, cellRect, table, glyph, style, 'lit', upClose)
			painter.restore()


WORDCLOCK = WordclockKind()
