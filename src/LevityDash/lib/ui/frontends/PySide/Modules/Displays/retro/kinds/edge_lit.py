"""`kind: edge-lit`: engraved acrylic sheets lit from an edge, a flat nixie.

Each character place is a stack of clear sheets; only the sheet for the reading is lit, its
fine engraved strokes glowing white-blue and fading into the plastic, with the LED light at the
edge of that sheet. A digit change fades the old engraving out and the new one in through the
shared pair flipbook (task 69/70's `flipbook.py`). The stroke shapes live in
`resources/retro/edge-lit.yaml`.

```yaml
- type: retro
  kind: edge-lit
  key: outdoor.temperature.temperature
  format: '{:.1f}'
  cells: 4
  look:
    colour: '#d8efff'            # lit engraving (theme tokens work)
    off: '#28323b'               # unlit engraving ghost and sheet edges
    background: '#0e1318'        # acrylic panel; 'none' leaves the board showing through
    edge: '#7fd8ff'              # LED glow along the lit sheet's edge
    glow: 0.55                   # 0..1 halo around the engraving
    thickness: 0.028             # engraving stroke, share of the cell height (0.005..0.12)
    stack: true                  # show the stacked sheets behind (up close)
    reflection: true             # gloss on the sheet (up close)
    speed: 0.25                  # seconds for a digit's fade (pair flipbook)
  flaws: {ghost: 0.5, uneven: 0.3}
```

`characters`: digits 0-9 and a short set of symbols (`+ - . , : / % °`); anything else follows
`missing:`. `on-overflow: shrink` is refused (fixed hardware).
"""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen

from ..glow import (
	applyLight, flag, glowGain, hexColor, mix, number, paintGlowStroke, paintReflection, styleLightKey,
	withAlpha,
)
from ..glyphs import GlyphTable, RetroError, loadTable
from .base import RetroKind

__all__ = ['EdgeLitKind', 'EDGE_LIT']

_LOOK = {
	'colour': '#d8efff',
	'off': '#28323b',
	'background': '#0e1318',
	'edge': '#7fd8ff',
	'glow': 0.55,
	'thickness': 0.028,
	'stack': True,
	'reflection': True,
	'speed': 0.25,
}


class EdgeLitKind(RetroKind):
	name = 'edge-lit'
	title = 'Edge-lit acrylic'
	DEFAULT_ASPECT = 0.54
	DEFAULT_GAP = 0.06
	DEFAULT_CELLS = 4
	DEFAULT_LOOK = _LOOK
	DEFAULT_FLAWS = {}
	#: An engraved sheet has no shrinkable cell; `on-overflow: shrink` falls back to dashes.
	shrinkable = False
	TRANSITION = True
	#: Ghost engravings are still faintly there across the room, so an unlit cell reads.
	ROOM_GHOST = 0.18

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		return loadTable(self.name, layout)

	# -- look ----------------------------------------------------------------------------------

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		look['glow'] = number('glow', look.get('glow', 0.55), 0.0, 1.0, 'edge-lit')
		look['thickness'] = number('thickness', look.get('thickness', 0.028), 0.005, 0.12, 'edge-lit')
		look['speed'] = number('speed', look.get('speed', 0.25), 0.01, 1.0, 'edge-lit')
		look['stack'] = flag('stack', look.get('stack', True), 'edge-lit')
		look['reflection'] = flag('reflection', look.get('reflection', True), 'edge-lit')
		for key in ('colour', 'off', 'background', 'edge'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'edge-lit look: {key} is a colour, not {value!r}')
		return look

	def styleKey(self, look: dict, table: Optional[GlyphTable], upClose: bool):
		return styleLightKey()

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		style['colour'] = hexColor(look.get('colour'), '#ffd8efff', 'edge-lit')
		style['off'] = hexColor(look.get('off'), '#ff28323b', 'edge-lit')
		style['background'] = hexColor(look.get('background'), '#ff0e1318', 'edge-lit')
		style['edge'] = hexColor(look.get('edge'), '#ff7fd8ff', 'edge-lit')
		style['glow'] = float(look.get('glow', 0.55))
		style['thickness'] = float(look.get('thickness', 0.028))
		style['speed'] = float(look.get('speed', 0.25))
		style['stack'] = bool(look.get('stack', True))
		style['reflection'] = bool(look.get('reflection', True))
		return applyLight(style)

	# -- engraving shapes ----------------------------------------------------------------------

	@staticmethod
	def _strokes(table: GlyphTable, glyph: Optional[str]):
		data = table.dataFor(glyph)
		if isinstance(data, dict):
			data = data.get('strokes')
		if not isinstance(data, (list, tuple)):
			return None
		strokes = []
		for stroke in data:
			if not isinstance(stroke, (list, tuple)):
				continue
			points = []
			for point in stroke:
				if not isinstance(point, (list, tuple)) or len(point) < 2:
					continue
				try:
					points.append((float(point[0]), float(point[1])))
				except (TypeError, ValueError):
					continue
			if points:
				strokes.append(points)
		return strokes or None

	def _pathFor(self, strokes, inner: QRectF, offset=(0.0, 0.0)) -> QPainterPath:
		path = QPainterPath()
		ox, oy = offset
		for stroke in strokes:
			x, y = stroke[0]
			path.moveTo(inner.left() + x * inner.width() + ox, inner.top() + y * inner.height() + oy)
			for x, y in stroke[1:]:
				path.lineTo(inner.left() + x * inner.width() + ox, inner.top() + y * inner.height() + oy)
		return path

	@staticmethod
	def _sheetRect(rect: QRectF) -> QRectF:
		margin = min(rect.width(), rect.height()) * 0.05
		return rect.adjusted(margin, margin, -margin, -margin)

	def _inner(self, rect: QRectF) -> QRectF:
		sheet = self._sheetRect(rect)
		return sheet.adjusted(sheet.width() * 0.04, sheet.height() * 0.04,
		                      -sheet.width() * 0.04, -sheet.height() * 0.04)

	# -- sheet material ------------------------------------------------------------------------

	def _paintPanel(self, painter: QPainter, rect: QRectF, style: dict, upClose: bool,
	                litIntensity: float) -> None:
		sheet = self._sheetRect(rect)
		background = QColor(style['background'])
		off = QColor(style['off'])
		edge = QColor(style['edge'])
		glow = max(0.0, min(1.0, float(style.get('glow', 0.0))))
		gain = glowGain(style)
		radius = max(1.0, min(sheet.width(), sheet.height()) * 0.09)

		painter.save()
		# Sheets behind: the stack reads as several clear plates.
		if upClose and style.get('stack', True):
			dx = sheet.width() * 0.022
			dy = sheet.height() * 0.016
			for i in (2, 1):
				back = sheet.translated(-dx * i, -dy * i)
				backPath = QPainterPath()
				backPath.addRoundedRect(back, radius, radius)
				backFill = mix(background, off, 0.42)
				if background.alpha():
					painter.setPen(QPen(withAlpha(off, 0.55), max(0.6, min(sheet.width(), sheet.height()) * 0.012)))
					painter.setBrush(backFill)
					painter.drawPath(backPath)
				else:
					painter.setPen(QPen(withAlpha(off, 0.50), max(0.6, min(sheet.width(), sheet.height()) * 0.012)))
					painter.setBrush(Qt.BrushStyle.NoBrush)
					painter.drawPath(backPath)

		sheetPath = QPainterPath()
		sheetPath.addRoundedRect(sheet, radius, radius)
		if background.alpha():
			grad = QLinearGradient(QPointF(sheet.left(), sheet.top()), QPointF(sheet.left(), sheet.bottom()))
			grad.setColorAt(0.0, mix(background, edge, 0.07))
			grad.setColorAt(0.55, background)
			grad.setColorAt(1.0, mix(background, edge, 0.03))
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(grad)
			painter.drawPath(sheetPath)
			painter.setPen(QPen(withAlpha(mix(off, background, 0.45), 0.75),
			                    max(0.6, min(sheet.width(), sheet.height()) * 0.014)))
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.drawPath(sheetPath)

		# The LED light at the sheet's bottom edge, strongest for a lit sheet.
		if litIntensity > 0.004 and (glow > 0.004 or litIntensity > 0.05):
			painter.save()
			painter.setClipPath(sheetPath)
			edgeAlpha = max(0.0, min(1.0, (0.30 + 0.55 * glow) * gain * litIntensity))
			bandH = sheet.height() * (0.16 + 0.38 * glow)
			led = QLinearGradient(QPointF(sheet.left(), sheet.bottom()), QPointF(sheet.left(), sheet.bottom() - bandH))
			led.setColorAt(0.0, withAlpha(edge, edgeAlpha))
			led.setColorAt(0.35, withAlpha(edge, edgeAlpha * 0.35))
			led.setColorAt(1.0, withAlpha(edge, 0.0))
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(led)
			painter.drawRect(QRectF(sheet.left(), sheet.bottom() - bandH, sheet.width(), bandH))
			linePen = QPen(withAlpha(mix(edge, QColor(255, 255, 255, 255), 0.35), min(1.0, 0.85 * litIntensity + 0.1)),
			               max(0.8, sheet.height() * 0.028))
			linePen.setCapStyle(Qt.PenCapStyle.RoundCap)
			painter.setPen(linePen)
			painter.drawLine(QPointF(sheet.left() + sheet.width() * 0.08, sheet.bottom() - sheet.height() * 0.025),
			                 QPointF(sheet.right() - sheet.width() * 0.08, sheet.bottom() - sheet.height() * 0.025))
			painter.restore()

		if upClose and style.get('reflection', True):
			paintReflection(painter, sheetPath, sheet, style, upClose)
		painter.restore()

	# -- engraving -----------------------------------------------------------------------------

	def _paintStrokes(self, painter: QPainter, rect: QRectF, glyph: Optional[str], style: dict, flaws: dict,
	                  table: GlyphTable, upClose: bool, intensity: float, ghost: bool = False,
	                  offset: tuple = (0.0, 0.0)) -> None:
		if not glyph or intensity <= 0.004:
			return
		strokes = self._strokes(table, glyph)
		if not strokes:
			return
		inner = self._inner(rect)
		ox, oy = offset[0] * rect.width(), offset[1] * rect.height()
		path = self._pathFor(strokes, inner, (ox, oy))
		width = max(0.8, rect.height() * float(style.get('thickness', 0.028)))
		if ghost:
			off = QColor(style['off'])
			painter.save()
			painter.setBrush(Qt.BrushStyle.NoBrush)
			pen = QPen(withAlpha(off, min(1.0, intensity)), max(0.6, width * 0.8))
			pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
			painter.setPen(pen)
			painter.drawPath(path)
			# A faint wider ghost sheath reads as an engraving in clear plastic.
			sheath = QPen(withAlpha(off, min(1.0, intensity * 0.35)), max(0.8, width * 2.0))
			sheath.setCapStyle(Qt.PenCapStyle.RoundCap)
			sheath.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
			painter.setPen(sheath)
			painter.drawPath(path)
			painter.restore()
			return
		paintGlowStroke(painter, path, width, QColor(style['colour']), intensity,
		                float(style.get('glow', 0.0)), glowGain(style),
		                white=QColor(248, 253, 255, 255), core=0.38)

	# -- cell ----------------------------------------------------------------------------------

	def drawCell(self, painter: QPainter, rect: QRectF, glyph: Optional[str], state: str, style: dict,
	             flaws: dict, table: GlyphTable, upClose: bool) -> None:
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			if rect.width() < 2 or rect.height() < 2:
				return
			ghostAmount = max(0.0, min(1.0, float(flaws.get('ghost', 0.0) or 0.0)))
			ghostKey = table.ghostKey
			boxKey = table.boxKey or ghostKey
			placeholderKey = table.placeholderKey or ghostKey

			if state == 'missing-blank':
				self._paintPanel(painter, rect, style, upClose, 0.0)
				return

			if state in ('ghost', 'blank'):
				self._paintPanel(painter, rect, style, upClose, 0.0)
				key = glyph if state == 'ghost' and table.has(glyph) else ghostKey
				if state == 'ghost':
					amount = (0.20 + 0.65 * ghostAmount) if upClose else self.ROOM_GHOST
				else:
					amount = (0.45 * ghostAmount) if upClose else (0.45 * self.ROOM_GHOST)
				self._paintStrokes(painter, rect, key, style, flaws, table, upClose, amount, ghost=True)
				return

			if state == 'box':
				self._paintPanel(painter, rect, style, upClose, 0.55)
				if upClose and ghostAmount > 0.004 and ghostKey:
					self._paintStrokes(painter, rect, ghostKey, style, flaws, table, upClose,
					                   0.22 * ghostAmount, ghost=True, offset=(-0.018, -0.012))
				self._paintStrokes(painter, rect, boxKey, style, flaws, table, upClose, 0.85)
				return

			if state == 'placeholder':
				self._paintPanel(painter, rect, style, upClose, 0.40)
				if upClose and ghostAmount > 0.004 and ghostKey:
					self._paintStrokes(painter, rect, ghostKey, style, flaws, table, upClose,
					                   0.20 * ghostAmount, ghost=True, offset=(-0.018, -0.012))
				self._paintStrokes(painter, rect, placeholderKey, style, flaws, table, upClose, 0.50)
				return

			# lit
			self._paintPanel(painter, rect, style, upClose, 1.0)
			if upClose and ghostAmount > 0.004 and ghostKey:
				# Unlit sheets behind: faint engraving ghosts, offset for the stack depth.
				self._paintStrokes(painter, rect, ghostKey, style, flaws, table, upClose,
				                   0.30 * ghostAmount, ghost=True, offset=(-0.018, -0.012))
				self._paintStrokes(painter, rect, ghostKey, style, flaws, table, upClose,
				                   0.16 * ghostAmount, ghost=True, offset=(-0.036, -0.024))
			self._paintStrokes(painter, rect, glyph, style, flaws, table, upClose, 1.0)
		finally:
			painter.restore()

	# -- motion: fade one engraving out and the other in ---------------------------------------

	def transitionFrames(self, look: dict) -> int:
		return 6

	def transitionDuration(self, look: dict) -> float:
		try:
			return max(0.01, float(look.get('speed', 0.25)))
		except (TypeError, ValueError):
			return 0.25

	def drawTransitionFrame(self, painter: QPainter, rect: QRectF, oldGlyph: Optional[str], newGlyph: Optional[str],
	                        t: float, style: dict, flaws: dict, table: GlyphTable, upClose: bool) -> None:
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			if rect.width() < 2 or rect.height() < 2:
				return
			t = max(0.0, min(1.0, float(t)))
			ghostAmount = max(0.0, min(1.0, float(flaws.get('ghost', 0.0) or 0.0)))
			ghostKey = table.ghostKey
			self._paintPanel(painter, rect, style, upClose, 1.0 - abs(2.0 * t - 1.0) * 0.18)
			if upClose and ghostAmount > 0.004 and ghostKey:
				self._paintStrokes(painter, rect, ghostKey, style, flaws, table, upClose,
				                   0.24 * ghostAmount, ghost=True, offset=(-0.018, -0.012))
			if oldGlyph and oldGlyph not in (' ', None) and t < 0.999:
				self._paintStrokes(painter, rect, oldGlyph, style, flaws, table, upClose, 1.0 - t)
			if newGlyph and newGlyph not in (' ', None) and t > 0.001:
				self._paintStrokes(painter, rect, newGlyph, style, flaws, table, upClose, t)
		finally:
			painter.restore()


EDGE_LIT = EdgeLitKind()
