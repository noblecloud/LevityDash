"""`kind: segments`: segment displays beyond seven (7, 9, 14, 16 and odd shapes).

A layout is a glyph table in `resources/retro/segments/<layout>.yaml`: its `segments` are polygons
on a unit cell (x 0..aspect, y 0..1), its `glyphs` map a character to the segments it lights.
Nothing here knows a particular layout: `layout:` picks the table, and a new shape is a new YAML
file and nothing else.

```yaml
- type: retro
  kind: segments
  layout: 16                   # 7 | 9 | 14 | 16 | battery | weather, or a file in segments/
  key: environment.temperature.temperature
  format: '{:.1f}'
  cells: 5
  look:
    color: '#ff3b1e'           # lit segments (a theme token such as $accent works)
    off: '#3a0c07'             # unlit/ghost segments
    background: '#140a08'      # cell glass; 'none' leaves the board showing through
    glow: 0.35                 # 0..1 soft halo around lit bars
    thickness: 0.11            # bar thickness, a share of the cell height (0.02..0.30)
    gap: 0.03                  # gap between bar ends, a share of the cell height (0..0.20)
    slant: 0                   # italic slant in degrees ('6deg' or 6; -30..30)
    dp: true                   # the decimal point and comma parts light `.` and `,`
    colon: false               # the colon parts light `:` (turn on for clocks)
```

The material of task 69 is a separate property of this kind; it is not built yet. The default
look is a red LED.
"""
from __future__ import annotations

import math
import threading
from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF

from LevityDash.lib.ui.colors import Color
from ..glyphs import GlyphTable, RetroError
from .base import RetroKind

__all__ = ['SegmentsKind', 'SEGMENTS']

_DEFAULT_LOOK = {
	'color': '#ff3b1e',
	'off': '#3a0c07',
	'background': '#140a08',
	'glow': 0.35,
	'thickness': 0.11,
	'gap': 0.03,
	'slant': 0.0,
	'dp': True,
	'colon': False,
}

_DP_GLYPHS = ('.', ',')
_COLON_GLYPHS = (':',)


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


def _number(name: str, value, low: float, high: float) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'segments look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'segments look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


def _boolean(name: str, value) -> bool:
	if not isinstance(value, bool):
		raise RetroError(f'segments look: {name} is true or false, not {value!r}')
	return value


def _angle(value) -> float:
	"""`slant:` in degrees: a number or a string such as `'6deg'` / `'6°'`."""
	if isinstance(value, bool):
		raise RetroError(f'segments look: slant is an angle in degrees, not {value!r}')
	if isinstance(value, (int, float)):
		number = float(value)
	elif isinstance(value, str):
		text = value.strip().lower().removesuffix('degrees').removesuffix('degree').removesuffix('deg').removesuffix('°').strip()
		try:
			number = float(text)
		except ValueError:
			raise RetroError(f"segments look: slant is an angle such as 6 or '6deg', not {value!r}") from None
	else:
		raise RetroError(f'segments look: slant is an angle in degrees, not {value!r}')
	if not -30 <= number <= 30:
		raise RetroError(f'segments look: slant is from -30 to 30 degrees, not {value!r}')
	return number


def _withAlpha(color: QColor, factor: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, out.alphaF() * max(0.0, min(1.0, factor)))))
	return out


class SegmentsKind(RetroKind):
	name = 'segments'
	title = 'Segment displays'
	DEFAULT_ASPECT = 0.64
	DEFAULT_CELLS = 4
	DEFAULT_LOOK = _DEFAULT_LOOK
	DEFAULT_FLAWS = {}
	#: A fixed set of bars, not a flexible text box: `on-overflow: shrink` falls back to dashes.
	shrinkable = False

	def __init__(self):
		self._geometryCache: dict = {}
		self._geometryLock = threading.Lock()

	def defaultLayout(self) -> str:
		return '7'

	# -- table ---------------------------------------------------------------------------------

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		name = str(layout).strip().lower() if layout not in (None, '', 'auto') else '7'
		table = super().table(name)
		self._validate(table)
		return table

	@staticmethod
	def _validate(table: GlyphTable) -> None:
		data = table.data if isinstance(table.data, dict) else {}
		segments = data.get('segments')
		if not isinstance(segments, dict) or not segments:
			raise RetroError(f'segments layout {table.id!r} has no segments geometry')
		for name, points in segments.items():
			if not isinstance(points, (list, tuple)) or len(points) < 3:
				raise RetroError(f'segments layout {table.id!r}: segment {name!r} is not a polygon')
			for point in points:
				if not isinstance(point, (list, tuple)) or len(point) != 2 or not all(isinstance(v, (int, float)) for v in point):
					raise RetroError(f'segments layout {table.id!r}: segment {name!r} has a bad point')
		fixed = data.get('fixed') or []
		if not isinstance(fixed, (list, tuple)):
			raise RetroError(f'segments layout {table.id!r}: fixed must be a list of segment names')
		for name in fixed:
			if str(name) not in segments:
				raise RetroError(f'segments layout {table.id!r}: fixed names {name!r}, which is not a segment')
		for key, value in table.glyphs.items():
			if not isinstance(value, (list, tuple)):
				raise RetroError(f'segments layout {table.id!r}: glyph {key!r} is a list of segment names')
			for name in value:
				if str(name) not in segments:
					raise RetroError(f'segments layout {table.id!r}: glyph {key!r} names {name!r}, which is not a segment')

	# -- look ----------------------------------------------------------------------------------

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		look['glow'] = _number('glow', look.get('glow', 0.35), 0.0, 1.0)
		look['thickness'] = _number('thickness', look.get('thickness', 0.11), 0.02, 0.30)
		look['gap'] = _number('gap', look.get('gap', 0.03), 0.0, 0.20)
		look['slant'] = _angle(look.get('slant', 0.0))
		look['dp'] = _boolean('dp', look.get('dp', True))
		look['colon'] = _boolean('colon', look.get('colon', False))
		for key in ('color', 'off', 'background'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'segments look: {key} is a colour, not {value!r}')
		return look

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		style['color'] = _hex(look.get('color'), '#ffff3b1e')
		style['off'] = _hex(look.get('off'), '#ff3a0c07')
		style['background'] = _hex(look.get('background'), '#ff140a08')
		style['glow'] = float(look.get('glow', 0.35))
		style['thickness'] = float(look.get('thickness', 0.11))
		style['gap'] = float(look.get('gap', 0.03))
		style['slant'] = float(look.get('slant', 0.0))
		style['dp'] = bool(look.get('dp', True))
		style['colon'] = bool(look.get('colon', False))
		return style

	# -- geometry ------------------------------------------------------------------------------

	def _geometry(self, table: GlyphTable, style: dict) -> dict:
		"""Every segment polygon in cell units, with the look's thickness, gap and slant applied."""
		data = table.data if isinstance(table.data, dict) else {}
		nominal = float(data.get('thickness', 0.11) or 0.11)
		thickness = float(style.get('thickness', nominal))
		gap = float(style.get('gap', 0.0))
		slant = float(style.get('slant', 0.0))
		key = (str(table.path or table.id), round(thickness, 5), round(gap, 5), round(slant, 4))
		with self._geometryLock:
			cached = self._geometryCache.get(key)
		if cached is not None:
			return cached
		fixed = set(map(str, data.get('fixed') or []))
		segments = data.get('segments') or {}
		tan = math.tan(math.radians(slant)) if slant else 0.0
		out = {}
		for name, points in segments.items():
			pts = [(float(x), float(y)) for x, y in points]
			if name not in fixed and (gap or abs(thickness - nominal) > 1e-9):
				pts = self._fitBar(pts, gap, thickness / nominal)
			if tan:
				pts = [(x + tan * (0.5 - y), y) for x, y in pts]
			out[str(name)] = tuple(pts)
		with self._geometryLock:
			self._geometryCache[key] = out
		return out

	@staticmethod
	def _fitBar(points: list, gap: float, thicknessScale: float):
		"""Shorten a bar along its long axis by `gap`, and scale its thickness about the centre line."""
		best = None
		bestD = -1.0
		for i in range(len(points)):
			x0, y0 = points[i]
			for j in range(i + 1, len(points)):
				x1, y1 = points[j]
				d = (x1 - x0) ** 2 + (y1 - y0) ** 2
				if d > bestD:
					bestD = d
					best = (x0, y0, x1, y1)
		if best is None:
			return points
		x0, y0, x1, y1 = best
		length = math.hypot(x1 - x0, y1 - y0)
		if length <= 1e-6:
			return points
		ux, uy = (x1 - x0) / length, (y1 - y0) / length
		vx, vy = -uy, ux
		us = [x * ux + y * uy for x, y in points]
		vs = [x * vx + y * vy for x, y in points]
		umin, umax = min(us), max(us)
		vmin, vmax = min(vs), max(vs)
		midU, midV = (umin + umax) / 2, (vmin + vmax) / 2
		spanU = max(1e-6, umax - umin)
		scaleU = max(0.05, (spanU - max(0.0, gap)) / spanU)
		out = []
		for (x, y), pu, pv in zip(points, us, vs):
			nu = midU + (pu - midU) * scaleU
			nv = midV + (pv - midV) * thicknessScale
			out.append((nu * ux + nv * vx, nu * uy + nv * vy))
		return out

	@staticmethod
	def _parts(table: GlyphTable, key: Optional[str]) -> tuple:
		if key is None:
			return ()
		data = table.dataFor(key)
		if not isinstance(data, (list, tuple)):
			return ()
		return tuple(str(part) for part in data)

	def _polygon(self, points, rect: QRectF, aspect: float) -> QPolygonF:
		a = max(1e-3, float(aspect))
		return QPolygonF([QPointF(rect.left() + x / a * rect.width(), rect.top() + y * rect.height()) for x, y in points])

	# -- drawing -------------------------------------------------------------------------------

	def _drawParts(self, painter: QPainter, rect: QRectF, geometry: dict, parts, color: QColor, aspect: float,
	               pen: Optional[QPen] = None, gradient: Optional[QLinearGradient] = None) -> None:
		if pen is not None:
			painter.setPen(pen)
			painter.setBrush(Qt.BrushStyle.NoBrush)
			for name in parts:
				points = geometry.get(name)
				if points:
					painter.drawPolygon(self._polygon(points, rect, aspect))
			return
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(gradient if gradient is not None else color)
		for name in parts:
			points = geometry.get(name)
			if points:
				painter.drawPolygon(self._polygon(points, rect, aspect))

	def drawCell(self, painter: QPainter, rect: QRectF, glyph: Optional[str], state: str, style: dict, flaws: dict,
	             table: GlyphTable, upClose: bool) -> None:
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			painter.setClipRect(rect)
			geometry = self._geometry(table, style)
			aspect = float(table.aspect)

			# Cell glass.
			bg = QColor(style.get('background', '#00000000'))
			if bg.alpha():
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(bg)
				radius = min(rect.width(), rect.height()) * 0.08
				painter.drawRoundedRect(rect, radius, radius)

			if state == 'missing-blank':
				return
			if state == 'lit' and glyph is not None:
				if glyph in _DP_GLYPHS and not style.get('dp', True):
					return
				if glyph in _COLON_GLYPHS and not style.get('colon', False):
					return

			lit = QColor(style.get('color', '#ffff3b1e'))
			off = QColor(style.get('off', '#ff3a0c07'))
			glow = max(0.0, min(1.0, float(style.get('glow', 0.0))))
			ghostAmount = max(0.0, min(1.0, float(flaws.get('ghost', 0.0) or 0.0)))
			ghostGlyph = table.ghostKey
			ghostParts = self._parts(table, ghostGlyph)

			if state in ('ghost', 'blank'):
				key = glyph if state == 'ghost' and table.has(glyph) else table.ghostKey
				parts = self._parts(table, key)
				if not parts:
					return
				alpha = (0.14 + 0.65 * ghostAmount) if state == 'ghost' else (0.45 * ghostAmount)
				if alpha <= 0.004:
					return
				self._drawParts(painter, rect, geometry, parts, _withAlpha(off, alpha), aspect)
				return

			if state == 'box':
				parts = self._parts(table, table.boxKey) if table.has(table.boxKey) else ghostParts
				alpha = 1.0
			elif state == 'placeholder':
				key = table.placeholderKey if table.has(table.placeholderKey) else table.boxKey
				parts = self._parts(table, key) if table.has(key) else ghostParts
				alpha = 0.55
			else:
				parts = self._parts(table, glyph) if table.has(glyph) else ghostParts
				alpha = 1.0

			# Ghost segments behind the lit ones (up close, when flaws put some ghost in).
			if ghostParts and ghostAmount > 0.004 and state != 'placeholder':
				self._drawParts(painter, rect, geometry, ghostParts, _withAlpha(off, ghostAmount * 0.35), aspect)

			if not parts:
				return

			# Soft halo under the lit bars: a baked outline, no blur at paint time.
			if glow > 0.004 and alpha >= 0.999:
				halo = _withAlpha(lit, glow * 0.22)
				width = max(0.8, min(rect.width(), rect.height()) * 0.09 * glow)
				pen = QPen(halo, width)
				pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
				pen.setCapStyle(Qt.PenCapStyle.RoundCap)
				self._drawParts(painter, rect, geometry, parts, halo, aspect, pen=pen)

			# Lit bars, with a slight vertical bevel gradient up close.
			if upClose and alpha >= 0.999:
				top = _withAlpha(lit.lighter(116), alpha)
				mid = _withAlpha(lit, alpha)
				bottom = _withAlpha(lit.darker(110), alpha)
				gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
				gradient.setColorAt(0.0, top)
				gradient.setColorAt(0.45, mid)
				gradient.setColorAt(1.0, bottom)
				self._drawParts(painter, rect, geometry, parts, mid, aspect, gradient=gradient)
			else:
				self._drawParts(painter, rect, geometry, parts, _withAlpha(lit, alpha), aspect)
		finally:
			painter.restore()


SEGMENTS = SegmentsKind()
