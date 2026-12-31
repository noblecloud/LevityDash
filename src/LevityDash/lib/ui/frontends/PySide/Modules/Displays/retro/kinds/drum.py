"""`kind: drum`: rolling drums — a numbered drum behind a glass window, like a gas pump or odometer.

The ten digits form one strip that turns behind the window. A change rolls forward through the strip
(9 to 0 is one step), with a little motion blur and a small overshoot under `motion: spring`. With
`carry: true` the next drum more significant starts a fraction of a roll before the one to its right
clicks over, so 199 to 200 rolls one drum after another.

```yaml
- type: retro
  kind: drum
  key: home.energy.used
  format: '{:06.1f}'
  look: {digits: 10, window: brass, carry: true, motion: spring, blur: 0.35, speed: 0.22}
```

The table is `resources/retro/drum.yaml`: digits 0-9 plus `.`, `-`, `:` and space (punctuation
does not roll; it changes in one frame). `window` is `brass`, `chrome`, `black` or `none`.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen

from ..glyphs import GlyphTable, RetroError
from ._lettering import displayFamily, drawGlyph, glyphChar, hexColor, mix, withAlpha
from .base import RetroKind

__all__ = ['DrumKind', 'DRUM']

_WINDOWS = ('brass', 'chrome', 'black', 'none')
_MOTIONS = ('spring', 'ease', 'linear')
_DIGITS = '0123456789'
#: Where the next drum starts, as a share of a full roll before the right-hand drum clicks over.
CARRY_LEAD = 0.72


def _number(name: str, value, low: float, high: float) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'drum look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'drum look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


def _flag(name: str, value) -> bool:
	if not isinstance(value, bool):
		raise RetroError(f'drum look: {name} is true or false, not {value!r}')
	return value


def _spring(t: float) -> float:
	"""Ease out with a tiny overshoot (about 2.6% of a digit) and settle at 1."""
	if t <= 0.0:
		return 0.0
	if t >= 1.0:
		return 1.0
	c1 = 0.85
	c3 = c1 + 1.0
	return 1.0 + c3 * (t - 1.0) ** 3 + c1 * (t - 1.0) ** 2


class DrumKind(RetroKind):
	name = 'drum'
	title = 'Rolling drums'
	DEFAULT_ASPECT = 0.62
	DEFAULT_GAP = 0.04
	DEFAULT_CELLS = 4
	TRANSITION = True
	DEFAULT_LOOK = {
		'digits': 10,
		'window': 'brass',
		'carry': True,
		'speed': 0.22,
		'motion': 'spring',
		'blur': 0.35,
		'frames': 7,
		'ink': '#f2efe6',
		'background': '#12100d',
		'max-active': 6,
	}

	# -- look -----------------------------------------------------------------------------------

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		digits = look.get('digits', 10)
		if isinstance(digits, bool) or not isinstance(digits, (int, float)) or int(digits) != digits:
			raise RetroError(f'drum look: digits is the ten digit cards 0-9 (10), not {digits!r}')
		if int(digits) != 10:
			raise RetroError(f'drum look: digits is 10 (the ten digit cards 0-9), not {digits!r}')
		look['digits'] = 10
		window = look.get('window', 'brass')
		if isinstance(window, bool):
			window = 'brass' if window else 'none'
		window = str(window).strip().lower()
		if window in ('gold', 'brazen'):
			window = 'brass'
		if window not in _WINDOWS:
			raise RetroError(f'drum look: window is one of {", ".join(_WINDOWS)}, not {look.get("window")!r}')
		look['window'] = window
		motion = str(look.get('motion', 'spring')).strip().lower()
		if motion not in _MOTIONS:
			raise RetroError(f'drum look: motion is one of {", ".join(_MOTIONS)}, not {look.get("motion")!r}')
		look['motion'] = motion
		look['carry'] = _flag('carry', look.get('carry', True))
		look['speed'] = _number('speed', look.get('speed', 0.22), 0.01, 2.0)
		look['blur'] = _number('blur', look.get('blur', 0.35), 0.0, 1.0)
		frames = look.get('frames', 7)
		if isinstance(frames, bool) or not isinstance(frames, (int, float)) or int(frames) != frames or not 4 <= int(frames) <= 10:
			raise RetroError(f'drum look: frames is a whole number from 4 to 10, not {frames!r}')
		look['frames'] = int(frames)
		maxActive = look.get('max-active', 6)
		if isinstance(maxActive, bool) or not isinstance(maxActive, (int, float)) or int(maxActive) != maxActive or not 1 <= int(maxActive) <= 64:
			raise RetroError(f'drum look: max-active is a whole number from 1 to 64, not {maxActive!r}')
		look['max-active'] = int(maxActive)
		for key in ('ink', 'background'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'drum look: {key} is a colour, not {value!r}')
		return look

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		style['window'] = str(look.get('window', 'brass'))
		style['carry'] = bool(look.get('carry', True))
		style['motion'] = str(look.get('motion', 'spring'))
		style['speed'] = float(look.get('speed', 0.22))
		style['blur'] = float(look.get('blur', 0.35))
		style['frames'] = int(look.get('frames', 7))
		style['max-active'] = int(look.get('max-active', 6))
		style['ink'] = hexColor(look.get('ink'), '#fff2efe6')
		style['background'] = hexColor(look.get('background'), '#ff12100d')
		return style

	# -- motion hooks ---------------------------------------------------------------------------

	def transitionFrames(self, look: dict) -> int:
		return int(look.get('frames', 7))

	def transitionDuration(self, look: dict) -> float:
		try:
			return max(0.01, float(look.get('speed', 0.22)))
		except (TypeError, ValueError):
			return 0.22

	def maxActive(self, look: dict) -> Optional[int]:
		try:
			return max(1, int(look.get('max-active', 6)))
		except (TypeError, ValueError):
			return 6

	def transitionDelays(self, look: dict, table: GlyphTable, oldUses: tuple, newUses: tuple) -> dict:
		"""A carry starts the next drum a fraction of a roll early (199 -> 200, right to left)."""
		if not bool(look.get('carry', True)):
			return {}
		changed = {}
		for index in range(min(len(oldUses), len(newUses))):
			oldGlyph = oldUses[index][0] if oldUses[index] else None
			newGlyph = newUses[index][0] if newUses[index] else None
			if oldGlyph != newGlyph:
				changed[index] = (oldGlyph, newGlyph)
		if not changed:
			return {}
		duration = self.transitionDuration(look)
		delays = {}
		for index in sorted(changed, reverse=True):
			oldGlyph, newGlyph = changed[index]
			oldChar = glyphChar(table, oldGlyph)
			newChar = glyphChar(table, newGlyph)
			delay = 0.0
			right = index + 1
			if right in changed:
				rightOld, rightNew = changed[right]
				rightOldChar = glyphChar(table, rightOld)
				rightNewChar = glyphChar(table, rightNew)
				if (oldChar.isdigit() and newChar.isdigit() and rightOldChar == '9'
				        and rightNewChar == '0'):
					delay = delays.get(right, 0.0) + duration * CARRY_LEAD
			delays[index] = delay
		return delays

	# -- geometry / material --------------------------------------------------------------------

	@staticmethod
	def _windowRect(rect: QRectF, style: dict, upClose: bool) -> QRectF:
		w, h = rect.width(), rect.height()
		if upClose:
			insetX, insetY = w * 0.115, h * 0.075
		else:
			insetX, insetY = w * 0.065, h * 0.045
		return QRectF(rect.left() + insetX, rect.top() + insetY,
		              max(1.0, w - 2 * insetX), max(1.0, h - 2 * insetY))

	@staticmethod
	def _materialColors(name: str) -> tuple:
		if name == 'chrome':
			return '#f4f6f8', '#a5adb5', '#565e66', '#23282c'
		if name == 'black':
			return '#423e39', '#25221f', '#121110', '#080807'
		# brass (the default) and any fallback already validated
		return '#e6c682', '#b08a48', '#664a22', '#332512'

	def _paintHousing(self, painter: QPainter, rect: QRectF, style: dict, upClose: bool) -> QRectF:
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		windowName = str(style.get('window', 'brass'))
		bg = QColor(style.get('background', '#ff12100d'))
		radius = rect.width() * 0.10
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(mix(bg, QColor(0, 0, 0), 0.35))
		painter.drawRoundedRect(rect, radius, radius)
		window = self._windowRect(rect, style, upClose)
		if windowName != 'none':
			thickness = min(rect.width(), rect.height()) * (0.045 if upClose else 0.030)
			bezel = window.adjusted(-thickness, -thickness, thickness, thickness)
			c0, c1, c2, c3 = self._materialColors(windowName)
			grad = QLinearGradient(bezel.topLeft(), bezel.bottomLeft())
			grad.setColorAt(0.0, QColor(c0))
			grad.setColorAt(0.30, QColor(c1))
			grad.setColorAt(0.62, QColor(c2))
			grad.setColorAt(1.0, QColor(c3))
			painter.setPen(QPen(withAlpha(QColor(c3), 0.85), max(0.6, thickness * 0.22)))
			painter.setBrush(grad)
			painter.drawRoundedRect(bezel, radius * 0.75, radius * 0.75)
		# Dark glass behind the strip; the strip and its shading go on top.
		glass = QLinearGradient(window.topLeft(), window.bottomLeft())
		glass.setColorAt(0.0, mix(bg, QColor(255, 245, 225), 0.05))
		glass.setColorAt(0.45, QColor(bg))
		glass.setColorAt(1.0, mix(bg, QColor(0, 0, 0), 0.35))
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(glass)
		painter.drawRoundedRect(window, radius * 0.45, radius * 0.45)
		painter.restore()
		return window

	def _paintGlass(self, painter: QPainter, window: QRectF, style: dict, upClose: bool) -> None:
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		clip = window.adjusted(0.5, 0.5, -0.5, -0.5)
		painter.setClipRect(clip)
		h = window.height()
		# Curved-drum shadow at the top and bottom of the window.
		topGrad = QLinearGradient(0.0, window.top(), 0.0, window.top() + h * (0.26 if upClose else 0.16))
		topGrad.setColorAt(0.0, QColor(0, 0, 0, int(255 * (0.58 if upClose else 0.42))))
		topGrad.setColorAt(1.0, QColor(0, 0, 0, 0))
		painter.fillRect(QRectF(window.left(), window.top(), window.width(), h * 0.26), topGrad)
		bottomGrad = QLinearGradient(0.0, window.bottom() - h * (0.30 if upClose else 0.18), 0.0, window.bottom())
		bottomGrad.setColorAt(0.0, QColor(0, 0, 0, 0))
		bottomGrad.setColorAt(1.0, QColor(0, 0, 0, int(255 * (0.62 if upClose else 0.46))))
		painter.fillRect(QRectF(window.left(), window.bottom() - h * 0.30, window.width(), h * 0.30), bottomGrad)
		if upClose:
			# A soft vertical glass highlight and a thin inner rim.
			highlight = QLinearGradient(window.left(), 0.0, window.right(), 0.0)
			highlight.setColorAt(0.0, QColor(255, 255, 255, 0))
			highlight.setColorAt(0.16, QColor(255, 255, 255, int(255 * 0.07)))
			highlight.setColorAt(0.30, QColor(255, 255, 255, 0))
			highlight.setColorAt(0.80, QColor(255, 255, 255, 0))
			highlight.setColorAt(0.90, QColor(255, 255, 255, int(255 * 0.05)))
			highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
			painter.fillRect(window, highlight)
			painter.setPen(QPen(QColor(255, 248, 230, int(255 * 0.18)), max(0.6, h * 0.007)))
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.drawRoundedRect(window, window.width() * 0.08, window.width() * 0.08)
		painter.restore()

	def _paintBase(self, painter: QPainter, rect: QRectF, style: dict, upClose: bool) -> QRectF:
		return self._paintHousing(painter, rect, style, upClose)

	def _drawDigitAt(self, painter: QPainter, window: QRectF, char: str, centerY: float, pitch: float,
	                 style: dict, family: str, inkAlpha: float = 1.0) -> None:
		if not char:
			return
		box = QRectF(window.left(), centerY - pitch / 2.0, window.width(), pitch)
		drawGlyph(painter, box, char, QColor(style.get('ink', '#fff2efe6')), family,
		          weight=QFont.Weight.Bold, fit=0.80, widthFit=0.78, alpha=inkAlpha)

	def _ease(self, motion: str, t: float) -> float:
		t = max(0.0, min(1.0, float(t)))
		if motion == 'linear':
			return t
		if motion == 'ease':
			return t * t * (3.0 - 2.0 * t)
		return _spring(t)

	# -- drawing --------------------------------------------------------------------------------

	def drawCell(self, painter: QPainter, rect: QRectF, glyph: Optional[str], state: str, style: dict, flaws: dict,
	             table: GlyphTable, upClose: bool) -> None:
		family = displayFamily()
		ghostAmount = max(0.0, min(1.0, float(flaws.get('ghost', 0.0))))
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		window = self._paintBase(painter, rect, style, upClose)
		pitch = window.height()
		centerY = window.center().y()
		ghostKey = glyph or table.ghostKey
		if state == 'missing-blank':
			self._paintGlass(painter, window, style, upClose)
			painter.restore()
			return
		if state in ('ghost', 'blank'):
			char = glyphChar(table, ghostKey)
			alpha = (0.12 + 0.45 * ghostAmount) if upClose else 0.0
			if state == 'ghost' and glyph and glyph != table.ghostKey:
				char = glyphChar(table, glyph)
			elif state == 'blank':
				char = glyphChar(table, table.ghostKey)
			if char and alpha > 0.004:
				painter.save()
				painter.setClipRect(window)
				self._drawDigitAt(painter, window, char, centerY, pitch, style, family, alpha)
				painter.restore()
			self._paintGlass(painter, window, style, upClose)
			painter.restore()
			return
		alpha = 1.0
		if state == 'placeholder':
			char = glyphChar(table, glyph or table.placeholderKey)
			alpha = 0.55
		elif state == 'box':
			char = glyphChar(table, table.boxKey or glyph)
		else:
			char = glyphChar(table, glyph)
		if ghostAmount > 0.004 and upClose and state in ('lit', 'box'):
			# A faint unlit ghost digit behind the lit one, as on a worn drum.
			ghostChar = glyphChar(table, table.ghostKey)
			if ghostChar:
				painter.save()
				painter.setClipRect(window)
				self._drawDigitAt(painter, window, ghostChar, centerY, pitch, style, family, 0.16 * ghostAmount)
				painter.restore()
		if char:
			painter.save()
			painter.setClipRect(window)
			self._drawDigitAt(painter, window, char, centerY, pitch, style, family, alpha)
			painter.restore()
		self._paintGlass(painter, window, style, upClose)
		painter.restore()

	def drawTransitionFrame(self, painter: QPainter, rect: QRectF, oldGlyph: Optional[str], newGlyph: Optional[str],
	                        t: float, style: dict, flaws: dict, table: GlyphTable, upClose: bool) -> None:
		t = max(0.0, min(1.0, float(t)))
		oldChar = glyphChar(table, oldGlyph)
		newChar = glyphChar(table, newGlyph)
		if oldChar == newChar:
			self.drawCell(painter, rect, newGlyph, 'lit', style, flaws, table, upClose)
			return
		family = displayFamily()
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		window = self._paintBase(painter, rect, style, upClose)
		pitch = window.height()
		centerY = window.center().y()
		painter.save()
		painter.setClipRect(window)
		if oldChar.isdigit() and newChar.isdigit():
			oldIndex = int(oldChar)
			newIndex = int(newChar)
			delta = (newIndex - oldIndex) % 10
			if delta == 0:
				delta = 10
			moved = self._ease(str(style.get('motion', 'spring')), t) * delta
			blur = max(0.0, min(1.0, float(style.get('blur', 0.35))))
			first = int(math.floor(moved)) - 1
			last = int(math.floor(moved)) + 3
			for n in range(first, last):
				digit = _DIGITS[(oldIndex + n) % 10]
				yCenter = centerY + (n - moved) * pitch
				if blur > 0.004 and 0.001 < t < 0.999:
					for offset, weight in ((0.10, 0.16), (-0.05, 0.11)):
						self._drawDigitAt(painter, window, digit, yCenter + offset * blur * pitch, pitch,
						                  style, family, weight * blur)
				self._drawDigitAt(painter, window, digit, yCenter, pitch, style, family, 1.0)
		else:
			# Punctuation, a space or the unknown box: no strip, just the new glyph once past half.
			char = oldChar if (t < 0.5 and oldChar) else newChar
			alpha = 1.0
			if 0.0 < t < 1.0 and oldChar and newChar:
				alpha = 1.0 - abs(2.0 * t - 1.0) * 0.5
			if char:
				self._drawDigitAt(painter, window, char, centerY, pitch, style, family, alpha)
		painter.restore()
		self._paintGlass(painter, window, style, upClose)
		painter.restore()


DRUM = DrumKind()
