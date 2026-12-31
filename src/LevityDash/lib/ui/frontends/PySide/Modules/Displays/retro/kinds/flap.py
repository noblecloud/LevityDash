"""`kind: flap`: a split-flap board — a card per cell, hinged at the middle.

Each cell shows the top leaf of one card and the bottom leaf of another. A change flips through the
cards in the look's `sequence` one at a time (each flip `speed` seconds), so A to F plays five flips
and F back to A plays the rest of the cycle. Cells start at seeded random delays from the `lag`
flaw, so a board clatters instead of moving in lockstep; `max-active` caps how many animate at once.

```yaml
- type: retro
  kind: flap
  text: 'DELAYED'
  cells: 8
  look: {sequence: alphanumeric, card: '#12110f', ink: '#f2efe6', hinge: true, gap: 0.02, speed: 0.07}
  flaws: {lag: 0.4, tilt: 0.1}
```

Cards: `resources/retro/flap.yaml` lists the character cards and the named card orders
(`alphanumeric`, `alphabet`, `digits`, `numeric`). Lowercase folds to upper through the table;
a character with no card follows `missing:`. When stale the board stays as it was (it cannot dim)
and the small lamp on its frame goes out. A `flap` cue plays per card and an optional `board` cue
for the whole-board clatter (sound is off by default).
"""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QLineF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen

from .. import player
from ..glyphs import GlyphTable, RetroError
from ._lettering import displayFamily, drawGlyph, glyphChar, hexColor, mix, withAlpha
from .base import RetroKind

__all__ = ['FlapKind', 'FLAP']

_SEQUENCE_NAMES_FALLBACK = {
	'alphanumeric': ' ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,-:+/%°',
	'alphabet': 'ABCDEFGHIJKLMNOPQRSTUVWXYZ',
	'letters': 'ABCDEFGHIJKLMNOPQRSTUVWXYZ',
	'digits': '0123456789',
	'numeric': '0123456789.-:',
}


def _number(name: str, value, low: float, high: float) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'flap look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'flap look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


def _flag(name: str, value) -> bool:
	if not isinstance(value, bool):
		raise RetroError(f'flap look: {name} is true or false, not {value!r}')
	return value


class FlapKind(RetroKind):
	name = 'flap'
	title = 'Split-flap board'
	DEFAULT_ASPECT = 0.68
	DEFAULT_GAP = 0.035
	DEFAULT_CELLS = 8
	TRANSITION = True
	DIM_ON_STALE = False
	STEP_CUE = 'flap'
	BOARD_CUE = 'board'
	DEFAULT_LOOK = {
		'sequence': 'alphanumeric',
		'card': '#12110f',
		'ink': '#f2efe6',
		'hinge': True,
		'gap': 0.02,
		'speed': 0.07,
		'frames': 5,
		'shadow': 0.35,
		'shine': 0.25,
		'max-active': 4,
		'lamp': True,
		'lamp-color': '#ff4d3a',
	}

	# -- look / sequence -----------------------------------------------------------------------

	@staticmethod
	def _sequence(table: GlyphTable, look: dict) -> list:
		raw = look.get('sequence', 'alphanumeric')
		named = {}
		if isinstance(table.data, dict) and isinstance(table.data.get('sequences'), dict):
			named = {str(k).strip().lower(): str(v) for k, v in table.data['sequences'].items()}
		if not named:
			named = dict(_SEQUENCE_NAMES_FALLBACK)
		if raw is None:
			raw = 'alphanumeric'
		if isinstance(raw, str):
			text = raw.strip()
			lower = text.lower()
			if lower in named:
				text = named[lower]
			elif len(text) < 2:
				raise RetroError(f'flap look: sequence is a card order or a named sequence '
				                 f'({", ".join(sorted(named))}), not {raw!r}')
			cards = list(text)
		elif isinstance(raw, (list, tuple)):
			cards = [str(c) for c in raw if str(c) != '']
		else:
			raise RetroError(f'flap look: sequence is a card order (string or list) or a named sequence, not {raw!r}')
		if not cards:
			raise RetroError('flap look: sequence has no cards')
		seen = set()
		for card in cards:
			if len(card) != 1:
				raise RetroError(f'flap look: sequence cards are one character each, not {card!r}')
			if card in seen:
				raise RetroError(f'flap look: sequence repeats the card {card!r}')
			seen.add(card)
			if not table.has(card) or (card != ' ' and card not in table.coverage):
				raise RetroError(f'flap look: sequence card {card!r} is not in the {table.id} table; '
				                 f'it can show {table.coverage}')
		return cards

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		if table is not None:
			self._sequence(table, look)
		look['hinge'] = _flag('hinge', look.get('hinge', True))
		look['lamp'] = _flag('lamp', look.get('lamp', True))
		look['gap'] = _number('gap', look.get('gap', 0.02), 0.0, 0.2)
		look['speed'] = _number('speed', look.get('speed', 0.07), 0.01, 1.0)
		look['shadow'] = _number('shadow', look.get('shadow', 0.35), 0.0, 1.0)
		look['shine'] = _number('shine', look.get('shine', 0.25), 0.0, 1.0)
		frames = look.get('frames', 5)
		if isinstance(frames, bool) or not isinstance(frames, (int, float)) or int(frames) != frames or not 4 <= int(frames) <= 8:
			raise RetroError(f'flap look: frames is a whole number from 4 to 8, not {frames!r}')
		look['frames'] = int(frames)
		maxActive = look.get('max-active', 4)
		if isinstance(maxActive, bool) or not isinstance(maxActive, (int, float)) or int(maxActive) != maxActive or not 1 <= int(maxActive) <= 64:
			raise RetroError(f'flap look: max-active is a whole number from 1 to 64, not {maxActive!r}')
		look['max-active'] = int(maxActive)
		for key in ('card', 'ink', 'lamp-color'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'flap look: {key} is a colour, not {value!r}')
		return look

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		style['card'] = hexColor(look.get('card'), '#ff12110f')
		style['ink'] = hexColor(look.get('ink'), '#fff2efe6')
		style['lamp-color'] = hexColor(look.get('lamp-color'), '#ffff4d3a')
		style['hinge'] = bool(look.get('hinge', True))
		style['lamp'] = bool(look.get('lamp', True))
		style['gap'] = float(look.get('gap', 0.02))
		style['speed'] = float(look.get('speed', 0.07))
		style['shadow'] = float(look.get('shadow', 0.35))
		style['shine'] = float(look.get('shine', 0.25))
		style['frames'] = int(look.get('frames', 5))
		style['max-active'] = int(look.get('max-active', 4))
		return style

	# -- motion hooks ---------------------------------------------------------------------------

	def transitionFrames(self, look: dict) -> int:
		return int(look.get('frames', 5))

	def transitionDuration(self, look: dict) -> float:
		try:
			return max(0.005, float(look.get('speed', 0.07)))
		except (TypeError, ValueError):
			return 0.07

	def maxActive(self, look: dict) -> Optional[int]:
		try:
			return max(1, int(look.get('max-active', 4)))
		except (TypeError, ValueError):
			return 4

	def transitionPath(self, look: dict, table: GlyphTable, oldGlyph: Optional[str],
	                   newGlyph: Optional[str]) -> list:
		if oldGlyph == newGlyph:
			return [oldGlyph]
		try:
			sequence = self._sequence(table, look)
		except Exception:  # noqa: BLE001 - a bad sequence falls back to one flip
			return [oldGlyph, newGlyph]
		if oldGlyph not in sequence or newGlyph not in sequence:
			return [oldGlyph, newGlyph]
		start, end = sequence.index(oldGlyph), sequence.index(newGlyph)
		cards = len(sequence)
		steps = (end - start) % cards
		if steps == 0:
			return [oldGlyph]
		return [sequence[(start + step) % cards] for step in range(steps + 1)]

	def playCue(self, item, cue: str, volume: float, cell: Optional[int]) -> bool:
		return player.playCue(cue, volume, cell)

	# -- cards ----------------------------------------------------------------------------------

	@staticmethod
	def _halfRects(rect: QRectF, style: dict, upClose: bool) -> tuple:
		"""`(topRect, bottomRect, gapPx)` of the two leaves; at the room size there is no gap detail."""
		gapPx = rect.height() * float(style.get('gap', 0.02)) if upClose else 0.0
		half = max(0.5, (rect.height() - gapPx) / 2.0)
		top = QRectF(rect.left(), rect.top(), rect.width(), half)
		bottom = QRectF(rect.left(), rect.top() + half + gapPx, rect.width(), half)
		return top, bottom, gapPx

	def _paintCard(self, painter: QPainter, rect: QRectF, style: dict, upClose: bool) -> None:
		card = QColor(style.get('card', '#ff12110f'))
		radius = rect.width() * 0.075
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		if not upClose:
			# Across the room: one bold dark card, no edge shine or leaf shading.
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(card)
			painter.drawRoundedRect(rect, radius, radius)
			painter.restore()
			return
		shine = float(style.get('shine', 0.25))
		grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
		grad.setColorAt(0.0, mix(card, QColor(255, 250, 235), 0.05 + 0.07 * shine))
		grad.setColorAt(0.48, QColor(card))
		grad.setColorAt(0.52, mix(card, QColor(0, 0, 0), 0.14))
		grad.setColorAt(1.0, mix(card, QColor(0, 0, 0), 0.24 + 0.10 * shine))
		pen = QPen(withAlpha(mix(card, QColor(255, 248, 230), 0.30 + 0.30 * shine), 0.45 + 0.25 * shine),
		           max(0.7, rect.width() * 0.011))
		painter.setPen(pen)
		painter.setBrush(grad)
		painter.drawRoundedRect(rect, radius, radius)
		painter.restore()

	def _paintHinge(self, painter: QPainter, rect: QRectF, style: dict, upClose: bool,
	                top: QRectF, bottom: QRectF, gapPx: float) -> None:
		if not upClose:
			return
		painter.save()
		shadow = float(style.get('shadow', 0.35))
		card = QColor(style.get('card', '#ff12110f'))
		ink = QColor(style.get('ink', '#fff2efe6'))
		midTop = top.bottom()
		midBottom = bottom.top()
		# The slit between the two leaves.
		if gapPx > 0.4:
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(QColor(2, 2, 2, 235))
			painter.drawRect(QRectF(rect.left() + rect.width() * 0.02, midTop, rect.width() * 0.96, gapPx))
			edge = QPen(withAlpha(mix(card, QColor(255, 245, 225), 0.42), 0.32), max(0.5, rect.height() * 0.004))
			painter.setPen(edge)
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.drawLine(QLineF(rect.left() + rect.width() * 0.03, midTop, rect.right() - rect.width() * 0.03, midTop))
			painter.drawLine(QLineF(rect.left() + rect.width() * 0.03, midBottom, rect.right() - rect.width() * 0.03, midBottom))
		# Slight fold shadow below the top leaf and above the bottom leaf.
		if shadow > 0.004:
			band = max(0.6, rect.height() * 0.055)
			topGrad = QLinearGradient(0.0, midTop - band, 0.0, midTop)
			topGrad.setColorAt(0.0, QColor(0, 0, 0, 0))
			topGrad.setColorAt(1.0, QColor(0, 0, 0, int(255 * 0.55 * shadow)))
			painter.fillRect(QRectF(top.left(), midTop - band, top.width(), band), topGrad)
			bottomGrad = QLinearGradient(0.0, midBottom, 0.0, midBottom + band)
			bottomGrad.setColorAt(0.0, QColor(0, 0, 0, int(255 * 0.45 * shadow)))
			bottomGrad.setColorAt(1.0, QColor(0, 0, 0, 0))
			painter.fillRect(QRectF(bottom.left(), midBottom, bottom.width(), band), bottomGrad)
		if style.get('hinge', True):
			hingeY = (midTop + midBottom) / 2.0 if gapPx > 0.4 else rect.center().y()
			pen = QPen(withAlpha(mix(card, ink, 0.55), 0.42), max(0.6, rect.height() * 0.006))
			painter.setPen(pen)
			painter.drawLine(QLineF(rect.left() + rect.width() * 0.035, hingeY,
			                        rect.right() - rect.width() * 0.035, hingeY))
		painter.restore()

	def _paintFace(self, painter: QPainter, rect: QRectF, char: str, style: dict, upClose: bool,
	               family: str, inkAlpha: float = 1.0) -> None:
		self._paintCard(painter, rect, style, upClose)
		top, bottom, gapPx = self._halfRects(rect, style, upClose)
		if char:
			ink = QColor(style.get('ink', '#fff2efe6'))
			for region in (top, bottom):
				painter.save()
				painter.setClipRect(region)
				drawGlyph(painter, rect, char, ink, family, fit=0.80, widthFit=0.78, alpha=inkAlpha)
				painter.restore()
		self._paintHinge(painter, rect, style, upClose, top, bottom, gapPx)

	def _char(self, table: GlyphTable, glyph: Optional[str]) -> str:
		return glyphChar(table, glyph)

	def drawCell(self, painter: QPainter, rect: QRectF, glyph: Optional[str], state: str, style: dict, flaws: dict,
	             table: GlyphTable, upClose: bool) -> None:
		family = displayFamily()
		ghostAmount = max(0.0, min(1.0, float(flaws.get('ghost', 0.0))))
		if state == 'missing-blank' or state == 'blank':
			self._paintFace(painter, rect, '', style, upClose, family)
			return
		if state == 'ghost':
			if not glyph or glyph == table.ghostKey:
				self._paintFace(painter, rect, '', style, upClose, family)
			else:
				self._paintFace(painter, rect, self._char(table, glyph), style, upClose, family,
				                inkAlpha=min(1.0, (0.16 + 0.55 * ghostAmount) if upClose else 0.22))
			return
		if state == 'placeholder':
			self._paintFace(painter, rect, self._char(table, glyph or table.placeholderKey), style, upClose, family, 0.55)
			return
		if state == 'box':
			self._paintFace(painter, rect, self._char(table, table.boxKey or glyph), style, upClose, family)
			return
		self._paintFace(painter, rect, self._char(table, glyph), style, upClose, family)

	# -- motion: one card folding down over the hinge ------------------------------------------

	def _paintHalf(self, painter: QPainter, rect: QRectF, char: str, region: QRectF, style: dict,
	               family: str, inkAlpha: float = 1.0) -> None:
		if not char:
			return
		painter.save()
		painter.setClipRect(region)
		drawGlyph(painter, rect, char, QColor(style.get('ink', '#fff2efe6')), family,
		          fit=0.80, widthFit=0.78, alpha=inkAlpha)
		painter.restore()

	def drawTransitionFrame(self, painter: QPainter, rect: QRectF, oldGlyph: Optional[str], newGlyph: Optional[str],
	                        t: float, style: dict, flaws: dict, table: GlyphTable, upClose: bool) -> None:
		t = max(0.0, min(1.0, float(t)))
		oldChar = self._char(table, oldGlyph)
		newChar = self._char(table, newGlyph)
		if oldChar == newChar:
			self.drawCell(painter, rect, newGlyph, 'lit', style, flaws, table, upClose)
			return
		family = displayFamily()
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		self._paintCard(painter, rect, style, upClose)
		top, bottom, gapPx = self._halfRects(rect, style, upClose)
		midTop, midBottom = top.bottom(), bottom.top()
		ink = QColor(style.get('ink', '#fff2efe6'))
		shadow = float(style.get('shadow', 0.35))

		if t < 0.5:
			p = max(0.0, min(1.0, t / 0.5))
			# Behind the falling top leaf: the new top half; the bottom still shows the old leaf.
			self._paintHalf(painter, rect, newChar, top, style, family)
			self._paintHalf(painter, rect, oldChar, bottom, style, family)
			flapH = top.height() * (1.0 - p)
			if oldChar and flapH > 0.3:
				target = QRectF(rect.left(), midTop - flapH, rect.width(), flapH * 2.0)
				painter.save()
				painter.setClipRect(top)
				drawGlyph(painter, target, oldChar, ink, family, fit=0.80, widthFit=0.78)
				if shadow > 0.004 or p > 0.01:
					painter.fillRect(QRectF(rect.left(), midTop - flapH, rect.width(), flapH),
					                 QColor(0, 0, 0, int(255 * (0.18 * p + 0.28 * shadow * p))))
				# The falling leaf's bottom edge shadow.
				painter.fillRect(QRectF(rect.left(), midTop - max(0.5, flapH * 0.08), rect.width(), max(0.5, flapH * 0.08)),
				                 QColor(0, 0, 0, int(255 * 0.55 * (0.35 + 0.65 * p))))
				painter.restore()
		else:
			p = max(0.0, min(1.0, (t - 0.5) / 0.5))
			# Top has landed on the new card; the old bottom leaf falls away beneath it.
			self._paintHalf(painter, rect, newChar, top, style, family)
			self._paintHalf(painter, rect, newChar, bottom, style, family)
			flapH = bottom.height() * (1.0 - p)
			if oldChar and flapH > 0.3:
				target = QRectF(rect.left(), midBottom, rect.width(), flapH * 2.0)
				painter.save()
				painter.setClipRect(bottom)
				drawGlyph(painter, target, oldChar, ink, family, fit=0.80, widthFit=0.78)
				if shadow > 0.004 or p > 0.01:
					painter.fillRect(QRectF(rect.left(), midBottom, rect.width(), flapH),
					                 QColor(0, 0, 0, int(255 * (0.16 * p + 0.24 * shadow * p))))
				painter.fillRect(QRectF(rect.left(), midBottom, rect.width(), max(0.5, flapH * 0.10)),
				                 QColor(0, 0, 0, int(255 * 0.55 * (0.35 + 0.65 * p))))
				painter.restore()
		self._paintHinge(painter, rect, style, upClose, top, bottom, gapPx)
		painter.restore()

	# -- the board's stale lamp -----------------------------------------------------------------

	def drawOverlay(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, style: dict, flaws: dict,
	                upClose: bool, mode: str, stale: bool) -> None:
		if not style.get('lamp', True):
			return
		radius = max(1.6, min(rect.width(), rect.height()) * 0.018)
		cx = rect.right() - radius * 2.4
		cy = rect.top() + radius * 2.4
		center = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
		lamp = QColor(style.get('lamp-color', '#ffff4d3a'))
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		if stale:
			body = mix(lamp, QColor(18, 15, 13), 0.78)
			glowColor = QColor(0, 0, 0, 0)
		else:
			body = lamp
			glowColor = withAlpha(lamp, 0.28)
		if glowColor.alpha():
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(glowColor)
			painter.drawEllipse(center.adjusted(-radius * 0.7, -radius * 0.7, radius * 0.7, radius * 0.7))
		painter.setPen(QPen(withAlpha(mix(lamp, QColor(255, 255, 255), 0.35) if stale else QColor(10, 8, 7), 0.55),
		                    max(0.5, radius * 0.28)))
		painter.setBrush(body)
		painter.drawEllipse(center)
		if not stale:
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(withAlpha(QColor(255, 255, 255), 0.55))
			painter.drawEllipse(QRectF(cx - radius * 0.45, cy - radius * 0.55, radius * 0.38, radius * 0.32))
		painter.restore()


FLAP = FlapKind()
