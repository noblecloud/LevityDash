"""`kind: nixie`: cold-cathode tubes, a stack of bent wire digits in a glass envelope.

A tube holds ten wire digits in depth (0 to 9), the lit one glowing orange and the others dark
but visible behind it, with a mesh anode, rounded glass with a reflection, a warm bloom and a
base with pins. The digit outlines live in `resources/retro/nixie/` as three tube styles:
`tall` (IN-12 thin), `round` (IN-18 bulb) and `flat` (Z568 flat).

```yaml
- type: retro
  kind: nixie
  key: indoor.temperature.temperature#lounge
  format: '{:.0f}'
  cells: 4
  look:
    tube: tall                  # tall | round | flat
    colour: '#ff8a3a'           # lit cathode gas colour (theme tokens such as $accent work)
    off: '#4a2b18'              # unlit wire colour behind the lit digit
    background: '#0d0c0b'       # tube glass; 'none' leaves the board showing through
    glow: 0.6                   # 0..1 warm bloom on the glass
    mesh: 0.4                   # 0..1 faint mesh anode inside the glass
    base: true                  # base cap and pins under the tube
    neon-dots: true             # `.` and `,` burn as little neon dots
    stack: standard             # standard (0 at the back) | reverse (0 at the front)
    reflection: true            # glass reflection and glint (up close)
    speed: 0.08                 # seconds for a digit's cross-fade
  flaws: {ghost: 0.7, uneven: 0.4, flicker: 0.1, wear: 0}
```

`characters`: digits 0-9, plus `+ - . ,` and space; letters and the degree sign are missing and
follow `missing:`. Cathode poisoning (`flaws.wear`) dims a digit that has not lit for a while,
counted for the running app (off by default).
"""
from __future__ import annotations

import threading
import time
import zlib
from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from LevityDash.lib.ui.colors import Color
from ..glyphs import GlyphTable, RetroError, loadTable
from .base import RetroKind

__all__ = ['NixieKind', 'NIXIE']

_TUBES = ('tall', 'round', 'flat')
_STACKS = ('standard', 'reverse')
_DIGITS = '0123456789'

#: When a digit last burned, for cathode poisoning (`flaws.wear`); keyed (table id, glyph).
_lastLit: dict = {}
_lastLitLock = threading.Lock()


def _now() -> float:
	return time.monotonic()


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
		raise RetroError(f'nixie look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'nixie look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


def _flag(name: str, value) -> bool:
	if not isinstance(value, bool):
		raise RetroError(f'nixie look: {name} is true or false, not {value!r}')
	return value


def _mix(a: QColor, b: QColor, t: float) -> QColor:
	t = max(0.0, min(1.0, float(t)))
	return QColor(
		round(a.red() + (b.red() - a.red()) * t),
		round(a.green() + (b.green() - a.green()) * t),
		round(a.blue() + (b.blue() - a.blue()) * t),
		round(a.alpha() + (b.alpha() - a.alpha()) * t),
	)


def _withAlpha(color: QColor, alpha: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, float(alpha) * color.alphaF())))
	return out


class NixieKind(RetroKind):
	name = 'nixie'
	title = 'Nixie tubes'
	DEFAULT_ASPECT = 0.48
	DEFAULT_GAP = 0.07
	DEFAULT_CELLS = 4
	TRANSITION = True
	DEFAULT_LOOK = {
		'tube': 'tall',
		'colour': '#ff8a3a',
		'off': '#4a2b18',
		'background': '#0d0c0b',
		'glow': 0.6,
		'mesh': 0.4,
		'base': True,
		'neon-dots': True,
		'stack': 'standard',
		'reflection': True,
		'speed': 0.08,
	}
	#: Ghost digits are still faintly there across the room (0.2), so the number reads.
	ROOM_GHOST = 0.20

	# -- table / look --------------------------------------------------------------------------

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		return loadTable(self.name, layout or self.DEFAULT_LOOK['tube'])

	def defaultLayout(self) -> Optional[str]:
		return self.DEFAULT_LOOK['tube']

	def tableLayout(self, look: Any) -> Optional[str]:
		if not isinstance(look, dict):
			return None
		tube = str(look.get('tube', self.DEFAULT_LOOK['tube'])).strip().lower()
		if tube not in _TUBES:
			raise RetroError(f'nixie look: tube is one of {", ".join(_TUBES)}, not {tube!r}')
		return tube

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		tube = str(look.get('tube', 'tall')).strip().lower()
		if tube not in _TUBES:
			raise RetroError(f'nixie look: tube is one of {", ".join(_TUBES)}, not {tube!r}')
		look['tube'] = tube
		stack = str(look.get('stack', 'standard')).strip().lower()
		if stack not in _STACKS:
			raise RetroError(f'nixie look: stack is standard or reverse, not {stack!r}')
		look['stack'] = stack
		look['glow'] = _number('glow', look.get('glow', 0.6))
		look['mesh'] = _number('mesh', look.get('mesh', 0.4))
		look['speed'] = _number('speed', look.get('speed', 0.08), 0.01, 1.0)
		for key in ('base', 'neon-dots', 'reflection'):
			look[key] = _flag(key, look.get(key, True))
		for key in ('colour', 'off', 'background'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'nixie look: {key} is a colour, not {value!r}')
		return look

	def styleKey(self, look: dict, table: Optional[GlyphTable], upClose: bool):
		"""The light level participates in the picture key, so a day/night rebuild is a new picture."""
		try:
			from LevityDash.lib import light as lightlib
			return {'light': round(float(lightlib.sky().level), 2)}
		except Exception:  # noqa: BLE001
			return {'light': 1.0}

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		style['tube'] = str(look.get('tube', 'tall'))
		style['stack'] = str(look.get('stack', 'standard'))
		style['colour'] = _hex(look.get('colour'), '#ffff8a3a')
		style['off'] = _hex(look.get('off'), '#ff4a2b18')
		style['background'] = _hex(look.get('background'), '#ff0d0c0b')
		style['glow'] = float(look.get('glow', 0.6))
		style['mesh'] = float(look.get('mesh', 0.4))
		style['base'] = bool(look.get('base', True))
		style['neon-dots'] = bool(look.get('neon-dots', True))
		style['reflection'] = bool(look.get('reflection', True))
		style['speed'] = float(look.get('speed', 0.08))
		try:
			from LevityDash.lib import light as lightlib
			level = max(0.0, min(1.0, float(lightlib.sky().level)))
			tint = lightlib.tint(lightlib.current())
			tint = [round(float(c), 3) for c in tint]
		except Exception:  # noqa: BLE001 - no light or no location: plain daylight
			level, tint = 1.0, [1.0, 1.0, 1.0]
		style['daylight'] = level
		style['night'] = 1.0 - level
		style['tint'] = tint
		return style

	# -- glyph outlines ------------------------------------------------------------------------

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

	# -- geometry ------------------------------------------------------------------------------

	@staticmethod
	def _geometry(rect: QRectF, style: dict) -> dict:
		w, h = rect.width(), rect.height()
		hasBase = bool(style.get('base', True))
		x0 = rect.left() + w * 0.10
		x1 = rect.right() - w * 0.10
		top = rect.top() + h * 0.045
		bottom = rect.bottom() - h * (0.21 if hasBase else 0.06)
		gw, gh = max(1e-3, x1 - x0), max(1e-3, bottom - top)
		tube = style.get('tube', 'tall')
		radius = {'tall': 0.20, 'round': 0.48, 'flat': 0.07}.get(tube, 0.20)
		path = QPainterPath()
		path.addRoundedRect(QRectF(x0, top, gw, gh), gw * radius, gw * radius)
		inner = QRectF(x0 + gw * 0.08, top + gh * 0.045, gw * 0.84, gh * 0.91)
		baseRect = None
		pins = []
		if hasBase:
			bw = gw * (0.66 if tube == 'round' else 0.60)
			bx = x0 + (gw - bw) / 2
			baseRect = QRectF(bx, bottom - h * 0.005, bw, h * 0.105)
			for i in range(4):
				px = bx + bw * (0.15 + 0.70 * i / 3)
				pins.append((px, baseRect.bottom(), rect.bottom() - h * 0.012))
		return {'rect': rect, 'w': w, 'h': h, 'x0': x0, 'x1': x1, 'top': top, 'bottom': bottom,
		        'gw': gw, 'gh': gh, 'path': path, 'inner': inner, 'base': baseRect, 'pins': pins}

	# -- tube material -------------------------------------------------------------------------

	def _paintTube(self, painter: QPainter, geo: dict, style: dict, flaws: dict, table: GlyphTable, upClose: bool) -> None:
		rect, w, h, path = geo['rect'], geo['w'], geo['h'], geo['path']
		bg = QColor(style.get('background', '#00000000'))
		off = QColor(style.get('off', '#ff4a2b18'))
		tube = style.get('tube', 'tall')

		# Pins behind the base.
		for px, y0, y1 in geo['pins']:
			pin = QPen(_withAlpha(off, 0.55 if upClose else 0.35), max(0.8, w * 0.018))
			pin.setCapStyle(Qt.PenCapStyle.RoundCap)
			painter.setPen(pin)
			painter.drawLine(QPointF(px, y0), QPointF(px, y1))

		# Glass envelope: dark interior with a faint rim.
		if bg.alpha():
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(bg)
			painter.drawPath(path)
		rim = QPen(_withAlpha(_mix(off, QColor(230, 226, 215, 255), 0.35), 0.30 if upClose else 0.18),
		           max(0.8, w * 0.012))
		painter.setPen(rim)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.drawPath(path)

		# Faint mesh anode inside the glass.
		mesh = float(style.get('mesh', 0.0))
		if mesh > 0.004:
			alpha = mesh * (0.20 if upClose else 0.08)
			color = _mix(off, QColor(235, 225, 205, 255), 0.55)
			pen = QPen(_withAlpha(color, alpha), max(0.6, w * 0.006))
			painter.save()
			painter.setClipPath(path)
			painter.setPen(pen)
			stepY = h * 0.075
			y = geo['top'] + stepY * 0.6
			while y < geo['bottom']:
				painter.drawLine(QPointF(geo['x0'], y), QPointF(geo['x1'], y))
				y += stepY
			stepX = w * 0.085
			x = geo['x0'] + stepX * 0.7
			while x < geo['x1']:
				painter.drawLine(QPointF(x, geo['top']), QPointF(x, geo['bottom']))
				x += stepX
			painter.restore()

		# Base cap and pins' home.
		base = geo.get('base')
		if base is not None:
			baseColor = _mix(QColor(style.get('background', '#ff0d0c0b')), QColor(38, 31, 24, 255), 0.55)
			painter.setPen(QPen(_withAlpha(off, 0.35), max(0.7, w * 0.008)))
			painter.setBrush(baseColor)
			radius = base.height() * (0.35 if tube != 'flat' else 0.15)
			painter.drawRoundedRect(base, radius, radius)

	def _paintBloom(self, painter: QPainter, geo: dict, style: dict, intensity: float) -> None:
		glow = float(style.get('glow', 0.0))
		if glow <= 0.004 or intensity <= 0.004:
			return
		rect, w, h = geo['rect'], geo['w'], geo['h']
		colour = QColor(style.get('colour', '#ffff8a3a'))
		gain = 0.45 + 0.80 * float(style.get('night', 0.0))
		# A little light spilling around the glass.
		outer = QRadialGradient(QPointF(rect.center().x(), rect.center().y() - h * 0.04),
		                        max(w, h) * 0.72)
		outer.setColorAt(0.0, _withAlpha(colour, 0.10 * glow * gain * intensity))
		outer.setColorAt(0.55, _withAlpha(colour, 0.035 * glow * gain * intensity))
		outer.setColorAt(1.0, _withAlpha(colour, 0.0))
		painter.save()
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(outer)
		painter.drawRect(rect)
		painter.restore()
		# Warm bloom on the glass.
		inner = QRadialGradient(QPointF(rect.center().x(), rect.center().y()),
		                         max(w, h) * 0.48)
		inner.setColorAt(0.0, _withAlpha(colour, 0.20 * glow * gain * intensity))
		inner.setColorAt(1.0, _withAlpha(colour, 0.0))
		painter.save()
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(inner)
		painter.drawPath(geo['path'])
		painter.restore()

	def _paintReflection(self, painter: QPainter, geo: dict, style: dict, upClose: bool) -> None:
		if not upClose or not style.get('reflection', True):
			return
		rect, w, h = geo['rect'], geo['w'], geo['h']
		day = float(style.get('daylight', 1.0))
		alpha = 0.04 + 0.22 * day
		painter.save()
		painter.setClipPath(geo['path'])
		painter.setPen(Qt.PenStyle.NoPen)
		# Left-hand gloss: a soft vertical band.
		x0 = geo['x0'] + geo['gw'] * 0.12
		x1 = geo['x0'] + geo['gw'] * 0.24
		tint = style.get('tint') or (1.0, 1.0, 1.0)
		glossColor = QColor(round(255 * tint[0]), round(248 * tint[1]), round(235 * tint[2]), 255)
		grad = QLinearGradient(QPointF(x0, geo['top']), QPointF(x1, geo['bottom']))
		grad.setColorAt(0.0, QColor(glossColor.red(), glossColor.green(), glossColor.blue(), 0))
		grad.setColorAt(0.25, QColor(glossColor.red(), glossColor.green(), glossColor.blue(), int(255 * alpha)))
		grad.setColorAt(0.55, QColor(glossColor.red(), glossColor.green(), glossColor.blue(), int(255 * alpha * 0.45)))
		grad.setColorAt(1.0, QColor(glossColor.red(), glossColor.green(), glossColor.blue(), 0))
		painter.setBrush(grad)
		gloss = QPainterPath()
		gloss.addRoundedRect(QRectF(x0, geo['top'] + geo['gh'] * 0.10, x1 - x0, geo['gh'] * 0.78),
		                     (x1 - x0) * 0.5, (x1 - x0) * 0.5)
		painter.drawPath(gloss)
		# A thin glint near the top right.
		glint = QPen(QColor(glossColor.red(), glossColor.green(), glossColor.blue(), int(255 * alpha * 0.65)),
		             max(0.7, w * 0.012))
		glint.setCapStyle(Qt.PenCapStyle.RoundCap)
		painter.setPen(glint)
		painter.drawLine(QPointF(geo['x0'] + geo['gw'] * 0.67, geo['top'] + geo['gh'] * 0.16),
		                 QPointF(geo['x0'] + geo['gw'] * 0.80, geo['top'] + geo['gh'] * 0.20))
		painter.restore()

	# -- wires ---------------------------------------------------------------------------------

	def _pathFor(self, strokes, inner: QRectF, offset=(0.0, 0.0)) -> QPainterPath:
		path = QPainterPath()
		ox, oy = offset
		for stroke in strokes:
			x, y = stroke[0]
			path.moveTo(inner.left() + x * inner.width() + ox, inner.top() + y * inner.height() + oy)
			for x, y in stroke[1:]:
				path.lineTo(inner.left() + x * inner.width() + ox, inner.top() + y * inner.height() + oy)
		return path

	def _drawStrokePath(self, painter: QPainter, path: QPainterPath, width: float, color: QColor, alpha: float,
	                    style: dict, intensity: float, lit: bool) -> None:
		painter.setBrush(Qt.BrushStyle.NoBrush)
		if not lit:
			pen = QPen(_withAlpha(color, alpha * intensity), width)
			pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
			painter.setPen(pen)
			painter.drawPath(path)
			return
		glow = float(style.get('glow', 0.6))
		gain = 0.45 + 0.80 * float(style.get('night', 0.0))
		white = QColor(255, 247, 230, 255)
		# Halo, gas body, white-hot core: a layered pen is the bake-time blur.
		layers = (
			(width * (3.0 + 1.2 * glow), _mix(color, white, 0.05), alpha * intensity * glow * 0.16 * gain),
			(width * (1.7 + 0.5 * glow), color, alpha * intensity * (0.28 + 0.26 * glow) * gain),
			(width * 1.0, _mix(color, white, 0.15), alpha * intensity * 0.88),
			(width * 0.42, _mix(color, white, 0.68), alpha * intensity * 0.96),
		)
		for widthPx, layerColor, layerAlpha in layers:
			if layerAlpha <= 0.004:
				continue
			pen = QPen(_withAlpha(layerColor, layerAlpha), max(0.7, widthPx))
			pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
			painter.setPen(pen)
			painter.drawPath(path)

	def _depthOffset(self, depth: float, geo: dict) -> tuple:
		"""The small parallax offset of a digit plane (depth 0 back .. 9 front)."""
		shift = (depth - 4.5) / 4.5
		return (shift * geo['w'] * 0.022, -shift * geo['h'] * 0.012)

	def _stackOrder(self, style: dict) -> list:
		digits = list(_DIGITS)
		return digits if style.get('stack', 'standard') == 'standard' else digits[::-1]

	def _markLit(self, table: GlyphTable, glyph: Optional[str], flaws: dict) -> None:
		if not glyph or float(flaws.get('wear', 0.0)) <= 0.0:
			return
		with _lastLitLock:
			_lastLit[(table.id, glyph)] = _now()

	def _wearFactor(self, table: GlyphTable, glyph: str, wear: float) -> float:
		if wear <= 0.0:
			return 1.0
		with _lastLitLock:
			last = _lastLit.get((table.id, glyph))
		if last is None:
			return 1.0
		age = max(0.0, _now() - last)
		# A digit unlit for an hour or more goes dim; the count is kept for the running app.
		if age < 3600.0:
			return 1.0
		return max(0.25, 1.0 - wear * 0.65 * min(1.0, (age - 3600.0) / 3600.0))

	def _paintGlyph(self, painter: QPainter, geo: dict, glyph: Optional[str], style: dict, flaws: dict,
	                table: GlyphTable, upClose: bool, intensity: float = 1.0, ghost: bool = False,
	                depth: Optional[float] = None) -> None:
		if not glyph:
			return
		strokes = self._strokes(table, glyph)
		if not strokes:
			return
		inner = geo['inner']
		rectH = geo['h']
		wire = float(table.data.get('wire', 0.045)) if isinstance(table.data, dict) else 0.045
		width = max(0.8, rectH * wire)
		if depth is not None:
			width *= 0.55 + 0.36 * (depth / 9.0)
		offset = self._depthOffset(depth, geo) if depth is not None else (0.0, 0.0)
		path = self._pathFor(strokes, inner, offset)
		if ghost:
			color = QColor(style.get('off', '#ff4a2b18'))
			alpha = 0.40 * float(flaws.get('_ghostAmount', 0.0)) if '_ghostAmount' in flaws else 0.40
			# per-digit wear dims a digit that has not burned for a while
			wear = float(flaws.get('wear', 0.0))
			factor = self._wearFactor(table, glyph, wear) if glyph in _DIGITS else 1.0
			self._drawStrokePath(painter, path, width, color, alpha * factor, style, 1.0, lit=False)
			return
		if intensity <= 0.004:
			return
		self._markLit(table, glyph, flaws)
		# Uneven glow: each wire of the glyph burns a little differently, seeded by its key.
		uneven = float(flaws.get('uneven', 0.0))
		colour = QColor(style.get('colour', '#ffff8a3a'))
		boost = 1.55 if (style.get('neon-dots', True) and glyph in ('.', ',')) else 1.0
		if uneven > 0.0:
			for index, stroke in enumerate(strokes):
				seed = (zlib.crc32(f'{glyph}:{index}'.encode('utf-8')) & 0xffff) / 65535.0
				factor = max(0.4, 1.0 - uneven * 0.45 * seed)
				sub = self._pathFor([stroke], inner, offset)
				self._drawStrokePath(painter, sub, width, colour, factor * intensity, style, 1.0, lit=True)
		else:
			self._drawStrokePath(painter, path, width * (1.35 if boost > 1.0 else 1.0), colour, intensity, style, 1.0, lit=True)

	def _paintGhostStack(self, painter: QPainter, geo: dict, style: dict, flaws: dict, table: GlyphTable,
	                     upClose: bool, skip: Optional[set] = None, amount: Optional[float] = None) -> None:
		ghostAmount = (float(flaws.get('ghost', 0.0)) if upClose else self.ROOM_GHOST) if amount is None else amount
		ghostAmount = max(0.0, min(1.0, ghostAmount))
		if ghostAmount <= 0.004:
			return
		skip = {g for g in (skip or set()) if g}
		flaws = dict(flaws)
		flaws['_ghostAmount'] = ghostAmount
		painter.save()
		painter.setClipPath(geo['path'])
		order = self._stackOrder(style)
		for depth, glyph in enumerate(order):
			if glyph in skip:
				continue
			self._paintGlyph(painter, geo, glyph, style, flaws, table, upClose, ghost=True, depth=float(depth))
		painter.restore()

	def _digitDepth(self, style: dict, glyph: Optional[str]) -> float:
		if glyph not in _DIGITS:
			return 4.5
		order = self._stackOrder(style)
		return float(order.index(glyph))

	# -- drawing -------------------------------------------------------------------------------

	def drawCell(self, painter: QPainter, rect: QRectF, glyph: Optional[str], state: str, style: dict, flaws: dict,
	             table: GlyphTable, upClose: bool) -> None:
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		try:
			if state == 'missing-blank':
				return
			geo = self._geometry(rect, style)
			self._paintTube(painter, geo, style, flaws, table, upClose)
			if state in ('ghost', 'blank'):
				painter.save()
				painter.setClipPath(geo['path'])
				if state == 'ghost' and glyph and glyph != table.ghostKey and self._strokes(table, glyph):
					# `missing: dim`: the ghost of the unknown glyph, not the whole stack.
					flaws = dict(flaws)
					flaws['_ghostAmount'] = 0.55 if upClose else self.ROOM_GHOST
					self._paintGlyph(painter, geo, glyph, style, flaws, table, upClose, ghost=True)
				else:
					amount = None if state == 'ghost' else (0.35 * self.ROOM_GHOST if not upClose else 0.35 * float(flaws.get('ghost', 0.0)))
					if state == 'blank' and upClose:
						amount = 0.35 * max(float(flaws.get('ghost', 0.0)), self.ROOM_GHOST)
					self._paintGhostStack(painter, geo, style, flaws, table, upClose, amount=amount)
				painter.restore()
				return

			if state == 'box':
				ghostGlyph = table.boxKey or 'box'
				self._paintGhostStack(painter, geo, style, flaws, table, upClose, skip={ghostGlyph})
				self._paintGlyph(painter, geo, ghostGlyph, style, flaws, table, upClose, intensity=1.0)
				self._paintBloom(painter, geo, style, 1.0)
				self._paintReflection(painter, geo, style, upClose)
				return

			if state == 'placeholder':
				target = glyph or table.placeholderKey or table.ghostKey
				self._paintGhostStack(painter, geo, style, flaws, table, upClose, skip={target})
				self._paintGlyph(painter, geo, target, style, flaws, table, upClose, intensity=0.55)
				self._paintBloom(painter, geo, style, 0.55)
				self._paintReflection(painter, geo, style, upClose)
				return

			# lit: the whole unlit stack behind, the lit cathode last and hottest.
			skip = {glyph} if glyph else set()
			self._paintGhostStack(painter, geo, style, flaws, table, upClose, skip=skip)
			if glyph:
				depth = self._digitDepth(style, glyph)
				painter.save()
				painter.setClipPath(geo['path'])
				self._paintGlyph(painter, geo, glyph, style, flaws, table, upClose, intensity=1.0, depth=depth)
				painter.restore()
			self._paintBloom(painter, geo, style, 1.0)
			self._paintReflection(painter, geo, style, upClose)
		finally:
			painter.restore()

	# -- motion: the cross-fade between two glowing cathodes ------------------------------------

	def transitionFrames(self, look: dict) -> int:
		return 5

	def transitionDuration(self, look: dict) -> float:
		try:
			return max(0.01, float(look.get('speed', 0.08)))
		except (TypeError, ValueError):
			return 0.08

	def drawTransitionFrame(self, painter: QPainter, rect: QRectF, oldGlyph: Optional[str], newGlyph: Optional[str],
	                        t: float, style: dict, flaws: dict, table: GlyphTable, upClose: bool) -> None:
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		try:
			t = max(0.0, min(1.0, float(t)))
			geo = self._geometry(rect, style)
			self._paintTube(painter, geo, style, flaws, table, upClose)
			skip = {g for g in (oldGlyph, newGlyph) if g}
			self._paintGhostStack(painter, geo, style, flaws, table, upClose, skip=skip)
			painter.save()
			painter.setClipPath(geo['path'])
			if oldGlyph and oldGlyph not in (' ', None) and t < 0.999:
				self._paintGlyph(painter, geo, oldGlyph, style, flaws, table, upClose,
				                 intensity=1.0 - t, depth=self._digitDepth(style, oldGlyph))
			if newGlyph and newGlyph not in (' ', None) and t > 0.001:
				self._paintGlyph(painter, geo, newGlyph, style, flaws, table, upClose,
				                 intensity=t, depth=self._digitDepth(style, newGlyph))
			painter.restore()
			self._paintBloom(painter, geo, style, 1.0 - abs(2.0 * t - 1.0) * 0.35)
			self._paintReflection(painter, geo, style, upClose)
		finally:
			painter.restore()


NIXIE = NixieKind()
