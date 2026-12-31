"""`kind: blocks`: the shared task's reference kind, chunky 3x5 square blocks (see `blocks.yaml`).

It is not one of the old-school kinds of tasks 68-75; it exists so the shared model (tables,
atlas blits, flaws, both sizes, states, overflow) has a drawing to test and render.

Task 69's segment materials can be applied to it as a working look layer before the `segments`
kind of task 68 lands:

```yaml
- type: retro
  kind: blocks
  look:
    material: vfd            # led, led-red/green/amber, vfd, numitron, plasma, lcd, bubble-led
    colour: '#7fffd4'        # material settings (see `lib/ui/retro/materials/`)
    mesh: 0.6
    filament: true
    glow: 0.5
```

Without `material:` the kind draws its vector blocks as before:

```yaml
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

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter

from LevityDash.lib.ui.colors import Color
from ..glyphs import GlyphTable, RetroError
from .. import materials as material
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
		'material': None,
	}
	DEFAULT_FLAWS = {}

	# -- look ---------------------------------------------------------------------------------

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		base = dict(self.DEFAULT_LOOK)
		if raw is None or raw == {}:
			return base
		if not isinstance(raw, dict):
			raise RetroError(f'blocks look is a mapping, not {raw!r}')
		materialName = raw.get('material')
		if materialName in (None, '', False):
			unknown = set(raw) - set(self.DEFAULT_LOOK)
			if unknown:
				raise RetroError(f'blocks look has no setting {", ".join(sorted(map(str, unknown)))}; '
				                 f'it has: {", ".join(sorted(self.DEFAULT_LOOK))}')
			out = base
			out.update(raw)
			if out.get('shape') not in ('square', 'round'):
				raise RetroError(f"blocks look: shape is square or round, not {out.get('shape')!r}")
			out['glow'] = _number('glow', out.get('glow', 0.35))
			for key in ('color', 'off', 'background'):
				value = out.get(key)
				if value is not None and not isinstance(value, str):
					raise RetroError(f'blocks look: {key} is a colour, not {value!r}')
			out['material'] = None
			return out
		if not isinstance(materialName, str):
			raise RetroError(f'blocks look: material is a material name, not {materialName!r}')
		shape = raw.get('shape', base.get('shape', 'square'))
		if shape not in ('square', 'round'):
			raise RetroError(f"blocks look: shape is square or round, not {shape!r}")
		rawMaterial = {key: value for key, value in raw.items() if key not in ('material', 'shape')}
		try:
			canonical, settings = material.normalize(materialName, rawMaterial, upClose=True)
		except material.MaterialError as error:
			raise RetroError(str(error)) from None
		return {'material': canonical, 'shape': shape, **settings}

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		if look.get('material'):
			try:
				style = material.resolveStyle(look['material'], look, upClose)
			except material.MaterialError as error:
				raise RetroError(str(error)) from None
			style['shape'] = str(look.get('shape', 'square'))
			return style
		style = dict(look)
		style['color'] = _hex(look.get('color'), '#ffffb000')
		style['off'] = _hex(look.get('off'), '#ff3a2a10')
		style['background'] = _hex(look.get('background'), '#ff15120d')
		style['shape'] = str(look.get('shape', 'square'))
		style['glow'] = float(look.get('glow', 0.35))
		style['material'] = None
		return style

	# -- motion / padding ---------------------------------------------------------------------

	def cellPad(self, style: dict) -> tuple:
		if style.get('material'):
			return material.cellPad(style)
		return (0.0, 0.0, 0.0, 0.0)

	def hasTransition(self, look: Optional[dict] = None) -> bool:
		return bool(look and look.get('material') == 'numitron')

	def transitionFrames(self, look: dict) -> int:
		return 10 if look.get('material') == 'numitron' else 5

	def transitionDuration(self, look: dict) -> float:
		if look.get('material') == 'numitron':
			return max(float(look.get('warm', 0.12)), float(look.get('cool', 0.40)))
		return super().transitionDuration(look)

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

	# -- material support: glyph bitmaps as masks ---------------------------------------------

	@staticmethod
	def _boxCoverage(width: int, height: int, cx: float, cy: float, bw: float, bh: float, radius: float) -> np.ndarray:
		out = np.zeros((height, width), np.float32)
		x0 = max(0, int(np.floor(cx - bw / 2.0)))
		x1 = min(width, int(np.ceil(cx + bw / 2.0)))
		y0 = max(0, int(np.floor(cy - bh / 2.0)))
		y1 = min(height, int(np.ceil(cy + bh / 2.0)))
		if x1 <= x0 or y1 <= y0:
			return out
		yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5
		qx = np.abs(xx - cx) - (bw / 2.0 - radius)
		qy = np.abs(yy - cy) - (bh / 2.0 - radius)
		sd = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - radius
		out[y0:y1, x0:x1] = np.clip(0.5 - sd, 0.0, 1.0)
		return out

	def _gridMasks(self, rows, width: int, height: int, shape: str = 'square'):
		"""`(lit mask, unlit mask)` of a block glyph in a cell of `width` x `height` pixels."""
		empty = np.zeros((height, width), np.float32)
		if rows is None:
			return empty, empty.copy()
		nrows, cols = len(rows), len(rows[0])
		pad = min(width, height) * 0.07
		innerW, innerH = width - 2 * pad, height - 2 * pad
		slotW, slotH = innerW / cols, innerH / nrows
		margin = min(slotW, slotH) * 0.10
		bw, bh = slotW - 2 * margin, slotH - 2 * margin
		radius = (0.5 if shape == 'round' else 0.16) * min(bw, bh)
		lit = np.zeros((height, width), np.float32)
		full = np.zeros((height, width), np.float32)
		for r, row in enumerate(rows):
			for c in range(cols):
				cx = pad + c * slotW + margin + bw / 2.0
				cy = pad + r * slotH + margin + bh / 2.0
				cov = self._boxCoverage(width, height, cx, cy, bw, bh, radius)
				full = np.maximum(full, cov)
				if row[c] == '1':
					lit = np.maximum(lit, cov)
		return lit, np.clip(full - lit, 0.0, 1.0).astype(np.float32)

	@staticmethod
	def _dpr(painter: QPainter) -> float:
		try:
			return max(1.0, min(3.0, float(painter.device().devicePixelRatioF())))
		except Exception:  # noqa: BLE001
			return 1.0

	def _materialTarget(self, rect: QRectF, dpr: float, padPx: tuple) -> QRectF:
		wpx = max(1, int(round(rect.width() * dpr)))
		hpx = max(1, int(round(rect.height() * dpr)))
		pl, pt, pr, pb = padPx
		return QRectF(rect.left() - pl / dpr, rect.top() - pt / dpr,
		              (wpx + pl + pr) / dpr, (hpx + pt + pb) / dpr)

	def _drawMaterial(self, painter: QPainter, rect: QRectF, glyph: Optional[str], state: str, style: dict,
	                  flaws: dict, table: GlyphTable, upClose: bool) -> None:
		name = style['material']
		settings = material.styleSettings(style)
		shape = style.get('shape', 'square')
		dpr = self._dpr(painter)
		wpx = max(1, int(round(rect.width() * dpr)))
		hpx = max(1, int(round(rect.height() * dpr)))
		padPx = material.padPixels(style, hpx)
		target = self._materialTarget(rect, dpr, padPx)
		paper = material.paper(name, settings, wpx, hpx)

		ghostAmount = max(0.0, min(1.0, float(flaws.get('ghost', 0.0))))
		ghostRows = self._rows(table.dataFor(table.ghostKey)) if table.ghostKey else None
		glyphRows = self._rows(table.dataFor(glyph))
		boxRows = self._rows(table.dataFor(table.boxKey))
		placeholderRows = self._rows(table.dataFor(table.placeholderKey))

		if name == 'lcd':
			# A stale LCD fades its dark segments towards the pale ground: keep the glass at full
			# opacity and let the shared stale dimming act on the ghost/lit layers above it.
			current = painter.opacity()
			painter.setOpacity(1.0)
			material.drawLayer(painter, target, paper)
			painter.setOpacity(current)
		else:
			material.drawLayer(painter, target, paper)
		if state == 'missing-blank':
			return

		zeros = np.zeros((hpx, wpx), np.float32)
		if state in ('ghost', 'blank'):
			rows = glyphRows if state == 'ghost' else ghostRows
			if rows is None and state == 'ghost':
				rows = boxRows or ghostRows
			if rows is not None:
				litBits, _ = self._gridMasks(rows, wpx, hpx, shape)
				_, ghostPic = material.pictures(name, settings, zeros, litBits, hpx)
				opacity = (0.55 + 0.45 * ghostAmount) if state == 'ghost' else 0.45 * ghostAmount
				material.drawLayer(painter, target, ghostPic, opacity)
			return

		rows = glyphRows
		if state == 'box':
			rows = boxRows or (['1' * 3] * 5)
		elif state == 'placeholder':
			rows = placeholderRows or boxRows or (['000', '010', '111', '010', '000'])
		elif rows is None:
			rows = boxRows or (['1' * 3] * 5)
		litMask, unlitMask = self._gridMasks(rows, wpx, hpx, shape)
		litPic, ghostPic = material.pictures(name, settings, litMask, unlitMask, hpx)
		if ghostAmount > 0.004:
			material.drawLayer(painter, target, ghostPic, min(1.0, 0.65 * ghostAmount))
		opacity = 0.55 if state == 'placeholder' else 1.0
		material.drawLayer(painter, target, litPic, opacity)

	# -- drawing ------------------------------------------------------------------------------

	def drawCell(self, painter: QPainter, rect: QRectF, glyph: Optional[str], state: str, style: dict, flaws: dict,
	             table: GlyphTable, upClose: bool) -> None:
		if style.get('material'):
			self._drawMaterial(painter, rect, glyph, state, style, flaws, table, upClose)
			return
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

	def drawTransitionFrame(self, painter: QPainter, rect: QRectF, oldGlyph: Optional[str], newGlyph: Optional[str],
	                        t: float, style: dict, flaws: dict, table: GlyphTable, upClose: bool) -> None:
		if style.get('material') != 'numitron':
			self.drawCell(painter, rect, newGlyph, 'lit', style, flaws, table, upClose)
			return
		name = style['material']
		settings = material.styleSettings(style)
		shape = style.get('shape', 'square')
		dpr = self._dpr(painter)
		wpx = max(1, int(round(rect.width() * dpr)))
		hpx = max(1, int(round(rect.height() * dpr)))
		padPx = material.padPixels(style, hpx)
		target = self._materialTarget(rect, dpr, padPx)
		paper = material.paper(name, settings, wpx, hpx)
		oldRows = self._rows(table.dataFor(oldGlyph)) if oldGlyph else None
		newRows = self._rows(table.dataFor(newGlyph)) if newGlyph else None
		if oldRows is None and newRows is None:
			self._drawMaterial(painter, rect, newGlyph, 'lit', style, flaws, table, upClose)
			return
		if oldRows is None:
			oldRows = ['0' * len(newRows[0])] * len(newRows)
		if newRows is None:
			newRows = ['0' * len(oldRows[0])] * len(oldRows)
		oldLit, oldUnlit = self._gridMasks(oldRows, wpx, hpx, shape)
		newLit, _ = self._gridMasks(newRows, wpx, hpx, shape)
		full = np.clip(oldLit + oldUnlit, 0, 1)
		union = np.clip(oldLit + newLit, 0, 1)
		unlit = np.clip(full - union, 0, 1)
		litPic, ghostPic = material.transition(name, settings, oldLit, newLit, unlit, hpx, t)
		ghostAmount = max(0.0, min(1.0, float(flaws.get('ghost', 0.0))))
		material.drawLayer(painter, target, paper)
		if ghostAmount > 0.004:
			material.drawLayer(painter, target, ghostPic, min(1.0, 0.65 * ghostAmount))
		material.drawLayer(painter, target, litPic)


BLOCKS = BlocksKind()
