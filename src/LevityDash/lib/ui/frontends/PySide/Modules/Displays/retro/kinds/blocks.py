"""`kind: blocks`: the shared task's reference kind, chunky 3x5 square blocks (see `blocks.yaml`).

It is not one of the old-school kinds of tasks 68-75; it exists so the shared model (tables,
atlas blits, flaws, both sizes, states, overflow) has a drawing to test and render.

```yaml
- type: retro
  kind: blocks
  look:
    color: '#ffb000'        # lit blocks (a theme token such as $accent works)
    off: '#3a2a10'          # ghost blocks behind the lit ones, and an unlit display
    background: '#15120d'   # cell glass; 'none' leaves the board showing through
    shape: square           # square | round
    glow: 0.35              # 0..1 soft halo around lit blocks
```
"""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter

from LevityDash.lib.ui.colors import Color
from ..glyphs import GlyphTable, RetroError
from .base import RetroKind

__all__ = ['BlocksKind', 'BLOCKS']

_LOOK_KEYS = ('color', 'off', 'background', 'shape', 'glow')


def _hex(spec: Any, fallback: str) -> str:
	"""A colour setting (hex, name or `$token`) as #AARRGGBB, or `fallback` for none/empty."""
	if spec is None:
		return fallback
	if isinstance(spec, str) and spec.strip().lower() in ('', 'none', 'transparent'):
		return '#00000000'
	try:
		color = Color.decode(spec).QColor
	except Exception:  # noqa: BLE001 - a bad colour must not stop a paint
		return fallback
	if not color.isValid():
		return fallback
	return color.name(QColor.NameFormat.HexArgb)


def _number(name: str, value, low: float = 0.0, high: float = 1.0) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'blocks look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'blocks look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


class BlocksKind(RetroKind):
	name = 'blocks'
	title = 'Block cells (reference)'
	DEFAULT_LOOK = {
		'color': '#ffb000',
		'off': '#3a2a10',
		'background': '#15120d',
		'shape': 'square',
		'glow': 0.35,
	}
	DEFAULT_FLAWS = {}

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		if look.get('shape') not in ('square', 'round'):
			raise RetroError(f"blocks look: shape is square or round, not {look.get('shape')!r}")
		look['glow'] = _number('glow', look.get('glow', 0.35))
		for key in ('color', 'off', 'background'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'blocks look: {key} is a colour, not {value!r}')
		return look

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		style['color'] = _hex(look.get('color'), '#ffffb000')
		style['off'] = _hex(look.get('off'), '#ff3a2a10')
		style['background'] = _hex(look.get('background'), '#ff15120d')
		style['shape'] = str(look.get('shape', 'square'))
		style['glow'] = float(look.get('glow', 0.35))
		return style

	@staticmethod
	def _rows(data: Any):
		"""A glyph's bitmap as rows of '0'/'1'; None when it is not a block glyph."""
		if not isinstance(data, (list, tuple)) or not data:
			return None
		rows = []
		for row in data:
			if isinstance(row, str):
				text = row.strip()
			elif isinstance(row, (list, tuple)):
				text = ''.join('1' if v else '0' for v in row)
			else:
				return None
			if not text or any(c not in '01' for c in text):
				return None
			rows.append(text)
		width = max(len(r) for r in rows)
		if any(len(r) != width for r in rows):
			return None
		return rows

	def _paintBlocks(self, painter: QPainter, rect: QRectF, rows, cols: int, color: QColor, radius: float,
	                 inset: float, shape: str) -> None:
		if rows is None:
			return
		height = len(rows)
		pad = min(rect.width(), rect.height()) * inset
		innerW, innerH = rect.width() - 2 * pad, rect.height() - 2 * pad
		if innerW <= 0 or innerH <= 0:
			return
		slotW, slotH = innerW / cols, innerH / height
		margin = min(slotW, slotH) * 0.10
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(color)
		for r, row in enumerate(rows):
			for c, bit in enumerate(row):
				if bit != '1':
					continue
				x = rect.left() + pad + c * slotW + margin
				y = rect.top() + pad + r * slotH + margin
				box = QRectF(x, y, slotW - 2 * margin, slotH - 2 * margin)
				if shape == 'round' or radius > 0:
					painter.drawRoundedRect(box, radius * box.width(), radius * box.height())
				else:
					painter.drawRect(box)

	def drawCell(self, painter: QPainter, rect: QRectF, glyph: Optional[str], state: str, style: dict, flaws: dict,
	             table: GlyphTable, upClose: bool) -> None:
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		# Cell glass.
		bg = QColor(style.get('background', '#00000000'))
		if bg.alpha():
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(bg)
			radius = rect.width() * 0.10
			painter.drawRoundedRect(rect, radius, radius)
		shape = style.get('shape', 'square')
		blockRadius = 0.16 if shape == 'square' else 0.5
		lit = QColor(style.get('color', '#ffffb000'))
		off = QColor(style.get('off', '#ff3a2a10'))
		glow = max(0.0, min(1.0, float(style.get('glow', 0.0))))
		ghostAmount = max(0.0, min(1.0, float(flaws.get('ghost', 0.0))))
		ghostRows = self._rows(table.dataFor(table.ghostKey)) if table.ghostKey else None
		glyphRows = self._rows(table.dataFor(glyph))
		boxRows = self._rows(table.dataFor(table.boxKey))
		placeholderRows = self._rows(table.dataFor(table.placeholderKey))
		cols = 3
		inset = 0.07

		if state == 'missing-blank':
			painter.restore()
			return

		ghost = QColor(off)
		if state in ('ghost', 'blank'):
			rows = glyphRows if state == 'ghost' else ghostRows
			if rows is None and state == 'ghost':
				rows = boxRows or ghostRows
			if rows is not None:
				alpha = (0.14 + 0.65 * ghostAmount) if state == 'ghost' else (0.45 * ghostAmount)
				if alpha > 0.004:
					ghost.setAlphaF(max(0.0, min(1.0, alpha * off.alphaF())))
					self._paintBlocks(painter, rect, rows, cols, ghost, blockRadius, inset, shape)
			painter.restore()
			return

		rows = glyphRows
		alpha = 1.0
		if state == 'box':
			rows = boxRows or ['111', '111', '111', '111', '111']
		elif state == 'placeholder':
			rows = placeholderRows or boxRows or ['000', '010', '111', '010', '000']
			alpha = 0.55
		elif rows is None:
			rows = boxRows or ['111', '111', '111', '111', '111']

		# Ghost blocks behind the lit ones (the unlit cells of the display show faintly).
		if ghostRows is not None and ghostAmount > 0.004:
			ghost.setAlphaF(max(0.0, min(1.0, ghostAmount * 0.35 * off.alphaF())))
			self._paintBlocks(painter, rect, ghostRows, cols, ghost, blockRadius, inset, shape)

		# Soft halo under the lit blocks (a baked picture, no blur at paint time).
		if glow > 0.004 and alpha >= 0.999:
			halo = QColor(lit)
			halo.setAlphaF(max(0.0, min(1.0, glow * 0.16 * lit.alphaF())))
			haloRect = rect.adjusted(-rect.width() * 0.02 * glow, -rect.height() * 0.02 * glow,
			                         rect.width() * 0.02 * glow, rect.height() * 0.02 * glow)
			haloRows = rows
			self._paintBlocks(painter, haloRect, haloRows, cols, halo, blockRadius, inset, shape)
		lit.setAlphaF(max(0.0, min(1.0, alpha * lit.alphaF())))
		self._paintBlocks(painter, rect, rows, cols, lit, blockRadius, inset, shape)
		painter.restore()


BLOCKS = BlocksKind()
