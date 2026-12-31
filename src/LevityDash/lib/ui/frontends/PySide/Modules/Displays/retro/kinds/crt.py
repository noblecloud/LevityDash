"""`kind: crt`: a green CRT and oscilloscope — scope trace, vector text and pixel text.

```yaml
- type: retro
  kind: crt
  key: environment.pressure.pressure
  look:
    mode: scope                 # scope | vector | text
    phosphor: green             # green (P1) | amber | white | a colour
    persistence: 1.2s           # phosphor afterglow of old traces (0 = none)
    graticule: true             # the scope's grid (up close only)
    curvature: 0.04             # 0 flat .. 0.15 bulbous glass
    scanlines: 0.3              # 0..1 horizontal scanline strength
    glow: 0.55                  # 0..1 phosphor bloom
    bezel: true                 # curved glass frame, vignette and reflection
    reflection: 0.2             # 0..1 glass reflection
    background: auto            # dark glass; `none` leaves the board showing through
    window: 24h                 # how much history the scope draws
    readout: true               # current value and unit in a corner (scope, up close)
```

- `mode: scope` reads the key's series through the polar feed (`feed.openFeed`) and draws the
  visible window as a glowing trace. Phosphor persistence is a **flipbook of old traces**: the
  previous path is kept and drawn with falling alpha for `persistence` seconds; no per-pixel buffer
  and no full-screen pass. With no value the scope draws a dim flat baseline; a stale source
  freezes the trace and fades it to the baseline over the persistence time.
- `mode: vector` draws text in the stroke font in `resources/retro/crt/vector.yaml`;
  `mode: text` draws a terminal readout in the `dots/5x7.yaml` pixel font. Both use the shared
  cell row, overflow and fallback chain, the glyph atlas, and the CRT glass.
- The curvature, scanlines, vignette and reflection are baked once into a **bezel picture**
  (cached in the shared atlas and built on a worker); the curve is also the clip of the picture.
  Across the room the graticule, scanlines, curvature and reflection drop away.
"""
from __future__ import annotations

import time
from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient

from LevityDash.lib.ui.colors import Color, theme

from .. import crt as crtModel
from ..atlas import atlas as sharedAtlas
from ..glyphs import GlyphTable, RetroError, loadTable
from ..model import canonical, cellLayout, flawKey, prepare, unitCaption
from .base import RetroKind
from .dots import drawGlyphCell

__all__ = ['CrtKind', 'CRT']

_LOOK_KEYS = (
	'mode', 'phosphor', 'persistence', 'graticule', 'curvature', 'scanlines', 'glow', 'bezel',
	'reflection', 'background', 'window', 'readout',
)

_DEFAULT_LOOK = {
	'mode': 'scope',
	'phosphor': 'green',
	'persistence': '0.8s',
	'graticule': True,
	'curvature': 0.04,
	'scanlines': 0.3,
	'glow': 0.55,
	'bezel': True,
	'reflection': 0.2,
	'background': 'auto',
	'window': '24h',
	'readout': True,
}

#: The standard look tokens every kind shares and a CRT does not use.
_MAX_PERSISTENCE = 10.0
_MAX_WINDOW = 7 * 24 * 3600.0
_MAX_TRACES = 8


def _number(name: str, value, low: float, high: float) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'crt look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'crt look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


def _boolean(name: str, value) -> bool:
	if not isinstance(value, bool):
		raise RetroError(f'crt look: {name} is true or false, not {value!r}')
	return value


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


def _mix(onHex: str, bgHex: str, share: float) -> str:
	on = QColor(onHex)
	bg = QColor(bgHex)
	if not bg.isValid() or bg.alpha() == 0:
		bg = QColor('#ff050806')
	if not on.isValid():
		return bgHex
	out = QColor(
		round(on.red() * share + bg.red() * (1 - share)),
		round(on.green() * share + bg.green() * (1 - share)),
		round(on.blue() * share + bg.blue() * (1 - share)),
		255,
	)
	return out.name(QColor.NameFormat.HexArgb)


def _autoBackground(onHex: str) -> str:
	"""Dark tinted glass made from the phosphor colour."""
	on = QColor(onHex)
	if not on.isValid():
		on = QColor('#33ff66')
	out = QColor(
		round(4 + on.red() * 0.045),
		round(5 + on.green() * 0.045),
		round(4 + on.blue() * 0.045),
		255,
	)
	return out.name(QColor.NameFormat.HexArgb)


def _withAlpha(color: QColor, factor: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, out.alphaF() * max(0.0, min(1.0, float(factor))))))
	return out


def _normaliseTrace(points):
	return crtModel.normaliseTrace(points, 4)


def screenPath(rect: QRectF, curvature: float = 0.0) -> QPainterPath:
	"""The curved glass outline of a screen `rect` (a bulged rounded rectangle)."""
	width, height = rect.width(), rect.height()
	if width <= 1 or height <= 1:
		return QPainterPath()
	curve = max(0.0, min(0.2, float(curvature)))
	bulge = min(width, height) * curve * 0.5
	inset = min(width, height) * 0.035 + bulge
	left, top = rect.left() + inset, rect.top() + inset
	right, bottom = rect.right() - inset, rect.bottom() - inset
	if right - left < 2 or bottom - top < 2:
		return QPainterPath()
	corner = min(width, height) * (0.05 if curve <= 0.001 else 0.025)
	cx, cy = (left + right) * 0.5, (top + bottom) * 0.5
	path = QPainterPath()
	path.moveTo(left + corner, top)
	path.quadTo(cx, top - bulge, right - corner, top)
	path.quadTo(right + bulge, cy, right - corner, bottom)
	path.quadTo(cx, bottom + bulge, left + corner, bottom)
	path.quadTo(left - bulge, cy, left + corner, top)
	path.closeSubpath()
	return path


class CrtKind(RetroKind):
	name = 'crt'
	title = 'Green CRT and oscilloscope'
	DEFAULT_ASPECT = 0.62
	DEFAULT_CELLS = 4
	DEFAULT_LOOK = dict(_DEFAULT_LOOK)
	DEFAULT_FLAWS = {}
	#: A fixed screen: text and vector modes do not shrink off the glass.
	shrinkable = False
	#: The scope reads the key's series (the shared item opens the polar feed).
	SERIES = True
	WHOLE = True
	DEFAULT_ALIGN = 'left'

	# -- tables ---------------------------------------------------------------------------------

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		name = str(layout).strip().lower() if layout not in (None, '', 'auto') else None
		if name == 'vector':
			table = loadTable('crt', 'vector')
			self._validateVector(table)
			return table
		if name in (None, 'text', '5x7'):
			return loadTable('dots', '5x7')
		if name == '7x9':
			return loadTable('dots', '7x9')
		raise RetroError(f"crt layout is vector, text (5x7) or 7x9, not {layout!r}")

	def defaultLayout(self) -> Optional[str]:
		return None

	def tableLayout(self, look: Any) -> Optional[str]:
		"""Vector mode picks the stroke table; text and scope use the pixel table (scope draws a trace)."""
		mode = str(look.get('mode', self.DEFAULT_LOOK['mode'])).strip().lower() if isinstance(look, dict) else 'scope'
		return 'vector' if mode == 'vector' else None

	def validateLayout(self, layout: str) -> None:
		self.table(layout)

	def defaultCells(self, table: GlyphTable) -> int:
		return table.defaultCells or self.DEFAULT_CELLS

	@staticmethod
	def _validateVector(table: GlyphTable) -> None:
		for key, data in table.glyphs.items():
			if not isinstance(data, (list, tuple)):
				raise RetroError(f'crt vector table: glyph {key!r} is a list of strokes')
			for stroke in data:
				if not isinstance(stroke, (list, tuple)) or len(stroke) < 2:
					raise RetroError(f'crt vector table: glyph {key!r} has a stroke that is a list of points')
				for point in stroke:
					if (not isinstance(point, (list, tuple)) or len(point) != 2
							or not all(isinstance(v, (int, float)) for v in point)):
						raise RetroError(f'crt vector table: glyph {key!r} has a bad stroke point')

	# -- look ------------------------------------------------------------------------------------

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		mode = str(look.get('mode', 'scope')).strip().lower()
		if mode not in crtModel.MODES:
			raise RetroError(f'crt look: mode is one of {", ".join(crtModel.MODES)}, not {look.get("mode")!r}')
		look['mode'] = mode
		look['phosphor'] = crtModel.phosphorName(look.get('phosphor', 'green'))
		background = look.get('background', 'auto')
		if not isinstance(background, str) or not background.strip():
			raise RetroError(f'crt look: background is a colour, auto or none, not {background!r}')
		look['background'] = background
		look['persistence'] = crtModel.parseDuration(look.get('persistence', '0.8s'), 'crt look: persistence',
		                                              allowZero=True, maximum=_MAX_PERSISTENCE)
		look['window'] = crtModel.parseDuration(look.get('window', '24h'), 'crt look: window',
		                                         allowZero=False, maximum=_MAX_WINDOW)
		look['curvature'] = _number('curvature', look.get('curvature', 0.04), 0.0, 0.15)
		look['scanlines'] = _number('scanlines', look.get('scanlines', 0.3), 0.0, 1.0)
		look['glow'] = _number('glow', look.get('glow', 0.55), 0.0, 1.0)
		look['reflection'] = _number('reflection', look.get('reflection', 0.2), 0.0, 1.0)
		for key in ('graticule', 'bezel', 'readout'):
			look[key] = _boolean(key, look.get(key, self.DEFAULT_LOOK[key]))
		return look

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		spec = str(look.get('phosphor', 'green')).strip()
		preset = crtModel.PHOSPHORS.get(spec.lower())
		on = _hex(preset or spec, crtModel.PHOSPHORS['green'])
		backgroundSpec = look.get('background', 'auto')
		if isinstance(backgroundSpec, str) and backgroundSpec.strip().lower() == 'auto':
			background = _autoBackground(on)
		elif isinstance(backgroundSpec, str) and backgroundSpec.strip().lower() in ('none', 'transparent'):
			background = '#00000000'
		else:
			background = _hex(backgroundSpec, _autoBackground(on))
		off = _mix(on, background, 0.28)
		style.update({
			'on': on,
			'off': off,
			'background': background,
			'glow': float(look.get('glow', 0.55)),
			'persistence': float(look.get('persistence', 0.8)),
			'window': float(look.get('window', 86400.0)),
			'graticule': bool(look.get('graticule', True)),
			'curvature': float(look.get('curvature', 0.04)),
			'scanlines': float(look.get('scanlines', 0.3)),
			'reflection': float(look.get('reflection', 0.2)),
			'bezel': bool(look.get('bezel', True)),
			'readout': bool(look.get('readout', True)),
		})
		if not upClose:
			# Across the room: one trace, one colour, no graticule detail, no scanlines or glass.
			style.update({
				'graticule': False,
				'scanlines': 0.0,
				'curvature': 0.0,
				'reflection': 0.0,
				'bezel': False,
				'readout': False,
				'glow': float(look.get('glow', 0.55)) * 0.55,
			})
		return style

	# -- timing ----------------------------------------------------------------------------------

	def wantsTick(self, item) -> bool:
		state = item._kindState.get('crt')
		if not state:
			return False
		return bool(state.get('snapshots')) and self._persistenceOf(item) > 0

	def wantsTickWhileStale(self, item) -> bool:
		state = item._kindState.get('crt')
		return bool(state and state.get('staleFade'))

	def tick(self, item, now: float) -> bool:
		state = item._kindState.get('crt')
		if state is None:
			return False
		persistence = self._persistenceOf(item)
		snapshots = state.get('snapshots') or []
		if snapshots and persistence > 0:
			state['snapshots'] = [snap for snap in snapshots if now - snap['when'] < persistence]
		if item._stale and state.get('staleFade'):
			return True
		return bool(state.get('snapshots'))

	def _persistenceOf(self, item) -> float:
		try:
			style = item._styleCache
			if style is None:
				style = self.resolveStyle(self.normalizeLook(item._look, item._table), item._table, item._upClose())
			return float(style.get('persistence', 0.8))
		except Exception:  # noqa: BLE001
			return 0.8

	# -- painting --------------------------------------------------------------------------------

	def drawDisplay(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, style: dict, flaws: dict,
	                upClose: bool, mode: str, raw: Optional[str], stale: bool) -> None:
		rect = QRectF(rect)
		if rect.width() <= 1 or rect.height() <= 1:
			return
		now = item._tickTime or time.monotonic()
		state = item._kindState.get('crt')
		if state is None:
			state = item._kindState['crt'] = {
				'snapshots': [], 'current': None, 'staleStart': None, 'staleFade': False, 'mode': None,
			}
		displayMode = style.get('mode', 'scope')
		if state.get('mode') != displayMode:
			state.update({'mode': displayMode, 'snapshots': [], 'current': None, 'staleStart': None, 'staleFade': False})

		screen = screenPath(rect, style.get('curvature', 0.0))
		if not screen.isEmpty():
			bg = QColor(style.get('background', '#00000000'))
			if bg.alpha():
				painter.save()
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(bg)
				painter.drawPath(screen)
				painter.restore()

		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			if not screen.isEmpty():
				painter.setClipPath(screen)
			if displayMode == 'scope':
				if style.get('graticule'):
					self._drawGraticule(painter, rect, style)
				self._drawScope(item, painter, rect, style, mode, raw, stale, now, state, upClose)
			else:
				self._drawTextScreen(item, painter, rect, table, style, flaws, upClose, mode, raw,
				                     vector=(displayMode == 'vector'))
		finally:
			painter.restore()

		if style.get('bezel', True) and upClose:
			self._drawBezelPicture(item, painter, rect, style, upClose)

	# -- bezel ------------------------------------------------------------------------------------

	def _bezelKey(self, rect: QRectF, style: dict, upClose: bool) -> tuple:
		pixelW = max(1, int(round(rect.width())))
		pixelH = max(1, int(round(rect.height())))
		key = canonical('crt-bezel', pixelW, pixelH, style.get('background'), style.get('on'),
		                round(float(style.get('scanlines', 0.0)), 3), round(float(style.get('curvature', 0.0)), 3),
		                round(float(style.get('reflection', 0.0)), 3), bool(upClose))
		return key, pixelW, pixelH

	def _drawBezelPicture(self, item, painter: QPainter, rect: QRectF, style: dict, upClose: bool) -> None:
		key, pixelW, pixelH = self._bezelKey(rect, style, upClose)
		image = sharedAtlas().get(key)
		if image is None:
			def draw(p: QPainter, r: QRectF) -> None:
				self._drawBezel(p, r, style)
			sharedAtlas().request(key, pixelW, pixelH, draw, callback=item._picturesLanded)
			self._drawBezel(painter, rect, style)
		else:
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
			painter.drawImage(rect, image)
			painter.restore()

	def _drawBezel(self, painter: QPainter, rect: QRectF, style: dict) -> None:
		"""The bezel picture: frame, curved screen mask, scanlines, vignette and reflection."""
		painter.save()
		try:
			path = screenPath(rect, style.get('curvature', 0.0))
			if path.isEmpty():
				return
			background = QColor(style.get('background', '#00000000'))
			if background.alpha() > 0:
				# The bezel frame is everything outside the curved screen: filled solid, the glass
				# inside stays transparent for the trace and text painted under this picture.
				frame = QPainterPath()
				frame.addRect(rect)
				frame = frame.subtracted(path)
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(QColor('#090b0a'))
				painter.drawPath(frame)
			painter.save()
			painter.setClipPath(path)
			# Scanlines: fine dark bands over the lit phosphor.
			scan = max(0.0, min(1.0, float(style.get('scanlines', 0.0))))
			if scan > 0.001:
				spacing = max(2.2, rect.height() / 110.0)
				pen = QPen(QColor(0, 0, 0, int(255 * min(0.55, scan * 0.42))))
				pen.setWidthF(max(0.7, spacing * 0.36))
				painter.setPen(pen)
				y = rect.top()
				while y <= rect.bottom() + spacing:
					painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
					y += spacing
			# Vignette: darker edges, the middle of the tube brightest.
			vignette = QRadialGradient(rect.center(), max(rect.width(), rect.height()) * 0.72)
			vignette.setColorAt(0.0, QColor(0, 0, 0, 0))
			vignette.setColorAt(0.62, QColor(0, 0, 0, 18))
			vignette.setColorAt(1.0, QColor(0, 0, 0, 118))
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(vignette)
			painter.drawPath(path)
			# Reflection: a soft diagonal glass sheen and a highlight near the top edge.
			reflection = max(0.0, min(1.0, float(style.get('reflection', 0.0))))
			if reflection > 0.001:
				sheen = QLinearGradient(rect.topLeft(), rect.bottomRight())
				sheen.setColorAt(0.0, QColor(255, 255, 255, int(255 * min(0.20, reflection * 0.11))))
				sheen.setColorAt(0.32, QColor(255, 255, 255, 0))
				sheen.setColorAt(0.78, QColor(255, 255, 255, 0))
				sheen.setColorAt(1.0, QColor(255, 255, 255, int(255 * min(0.10, reflection * 0.04))))
				painter.fillPath(path, sheen)
				top = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.16))
				top.setColorAt(0.0, QColor(255, 255, 255, int(255 * min(0.16, reflection * 0.08))))
				top.setColorAt(1.0, QColor(255, 255, 255, 0))
				painter.fillPath(path, top)
			painter.restore()
			# Inner edge shadow and rim.
			painter.setBrush(Qt.BrushStyle.NoBrush)
			rim = QPen(QColor(0, 0, 0, 170), max(1.4, min(rect.width(), rect.height()) * 0.014))
			painter.setPen(rim)
			painter.drawPath(path)
		finally:
			painter.restore()

	# -- graticule and trace ---------------------------------------------------------------------

	def _drawGraticule(self, painter: QPainter, rect: QRectF, style: dict) -> None:
		on = QColor(style.get('on', '#33ff66'))
		w, h = rect.width(), rect.height()
		line = max(0.7, min(w, h) * 0.0022)
		painter.save()
		try:
			pen = QPen(_withAlpha(on, 0.16), line)
			painter.setPen(pen)
			for i in range(1, 10):
				x = rect.left() + w * i / 10.0
				painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
			for i in range(1, 6):
				y = rect.top() + h * i / 6.0
				painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
			pen = QPen(_withAlpha(on, 0.28), max(line, min(w, h) * 0.0030))
			painter.setPen(pen)
			painter.drawLine(QPointF(rect.center().x(), rect.top()), QPointF(rect.center().x(), rect.bottom()))
			painter.drawLine(QPointF(rect.left(), rect.center().y()), QPointF(rect.right(), rect.center().y()))
		finally:
			painter.restore()

	@staticmethod
	def _pointsToPath(rect: QRectF, points) -> QPainterPath:
		path = QPainterPath()
		if not points:
			return path
		first = True
		for x, y in points:
			px = rect.left() + float(x) * rect.width()
			py = rect.top() + float(y) * rect.height()
			if first:
				path.moveTo(px, py)
				first = False
			else:
				path.lineTo(px, py)
		return path

	def _drawTrace(self, painter: QPainter, rect: QRectF, points, style: dict, alpha: float,
	               bloom: bool = True) -> None:
		if not points or alpha <= 0.004:
			return
		on = QColor(style.get('on', '#33ff66'))
		path = self._pointsToPath(rect, points)
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			height = rect.height()
			if len(points) == 1:
				px = rect.left() + float(points[0][0]) * rect.width()
				py = rect.top() + float(points[0][1]) * rect.height()
				radius = max(1.2, height * 0.010)
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(_withAlpha(on, alpha))
				painter.drawEllipse(QPointF(px, py), radius, radius)
				return
			glow = max(0.0, min(1.0, float(style.get('glow', 0.55))))
			passes = []
			if bloom and glow > 0.004:
				passes.append((max(2.4, height * 0.060), _withAlpha(on, alpha * 0.10 * glow)))
				passes.append((max(1.8, height * 0.032), _withAlpha(on, alpha * 0.22 * glow)))
				passes.append((max(1.3, height * 0.017), _withAlpha(on, alpha * 0.40 * glow)))
			passes.append((max(1.2, height * 0.010), _withAlpha(on, alpha)))
			for width, colour in passes:
				pen = QPen(colour, width)
				pen.setCapStyle(Qt.PenCapStyle.RoundCap)
				pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
				painter.setPen(pen)
				painter.drawPath(path)
		finally:
			painter.restore()

	def _drawBaseline(self, painter: QPainter, rect: QRectF, style: dict, alpha: float = 0.75) -> None:
		off = QColor(style.get('off', '#0a2a14'))
		height = rect.height()
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			pen = QPen(_withAlpha(off, alpha), max(1.1, height * 0.0075))
			pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			painter.setPen(pen)
			y = rect.center().y()
			painter.drawLine(QPointF(rect.left() + rect.width() * 0.05, y), QPointF(rect.right() - rect.width() * 0.05, y))
		finally:
			painter.restore()

	def _drawReadout(self, item, painter: QPainter, rect: QRectF, style: dict, raw: Optional[str]) -> None:
		if raw is None:
			return
		text = str(raw)
		try:
			caption = unitCaption(item._value, text, item._caption, True)
		except Exception:  # noqa: BLE001
			caption = None
		if caption and caption not in text:
			text = f'{text} {caption}'
		try:
			family = theme.active().font('mono')
		except Exception:  # noqa: BLE001
			family = None
		font = QFont(family) if family else QFont()
		font.setPixelSize(max(7, int(round(rect.height() * 0.085))))
		painter.save()
		try:
			painter.setFont(font)
			pen = QPen(_withAlpha(QColor(style.get('on', '#33ff66')), 0.88))
			painter.setPen(pen)
			box = QRectF(rect.left() + rect.width() * 0.105, rect.top() + rect.height() * 0.085,
			             rect.width() * 0.72, rect.height() * 0.16)
			painter.drawText(box, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
		finally:
			painter.restore()

	def _drawScope(self, item, painter: QPainter, rect: QRectF, style: dict, mode: str, raw: Optional[str],
	               stale: bool, now: float, state: dict, upClose: bool) -> None:
		persistence = max(0.0, float(style.get('persistence', 0.0)))
		series = getattr(getattr(item, '_seriesFeed', None), 'series', None)
		points = []
		if mode == 'normal' and series is not None and len(series):
			try:
				points = crtModel.tracePoints(series.times, series.values, _clockNow(item), style.get('window', 86400.0))
			except Exception:  # noqa: BLE001 - a bad series must not take the dashboard down
				points = []
		if not points:
			if mode in ('loading', 'empty'):
				state.update({'snapshots': [], 'current': None, 'staleStart': None, 'staleFade': False})
			self._drawBaseline(painter, rect, style, 0.55)
			return
		if stale:
			if state.get('staleStart') is None:
				state['staleStart'] = now
			fadeT = 1.0 if persistence <= 0 else max(0.0, min(1.0, (now - state['staleStart']) / persistence))
			state['staleFade'] = fadeT < 1.0
			current = state.get('current')
			if current is None:
				current = {'points': list(points), 'sig': _normaliseTrace(points)}
				state['current'] = current
			frozen = [tuple(point) for point in current.get('points', points)]
			faded = crtModel.baselineFade(frozen, fadeT, 0.5)
			self._drawSnapshots(painter, rect, style, state, now, persistence)
			self._drawTrace(painter, rect, faded, style, 1.0 if fadeT < 1.0 else 0.6)
			if upClose and style.get('readout', True):
				self._drawReadout(item, painter, rect, style, raw)
			return
		state['staleStart'] = None
		state['staleFade'] = False
		sig = _normaliseTrace(points)
		if persistence > 0:
			previous = state.get('current')
			snapshots = list(state.get('snapshots') or [])
			if previous is not None and previous.get('sig') != sig:
				snapshots.append({'when': now, 'points': [tuple(p) for p in previous.get('points', [])],
				                  'sig': previous.get('sig')})
				snapshots = snapshots[-_MAX_TRACES:]
			snapshots = [snap for snap in snapshots if now - snap['when'] < persistence]
			state['snapshots'] = snapshots
			state['current'] = {'points': [tuple(p) for p in points], 'sig': sig}
		else:
			state['snapshots'] = []
			state['current'] = {'points': [tuple(p) for p in points], 'sig': sig}
		self._drawSnapshots(painter, rect, style, state, now, persistence)
		self._drawTrace(painter, rect, points, style, 1.0)
		if upClose and style.get('readout', True):
			self._drawReadout(item, painter, rect, style, raw)

	def _drawSnapshots(self, painter: QPainter, rect: QRectF, style: dict, state: dict, now: float,
	                   persistence: float) -> None:
		if persistence <= 0:
			return
		for snap in state.get('snapshots') or []:
			age = now - snap['when']
			if age >= persistence:
				continue
			alpha = max(0.0, 1.0 - max(0.0, age) / persistence)
			self._drawTrace(painter, rect, snap.get('points', []), style, alpha * 0.55, bloom=False)

	# -- vector and text -------------------------------------------------------------------------

	def _drawTextScreen(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, style: dict,
	                    flaws: dict, upClose: bool, mode: str, raw: Optional[str], vector: bool) -> None:
		if mode == 'empty':
			return
		width, height = rect.width(), rect.height()
		pad = min(width, height) * 0.075
		area = rect.adjusted(pad, pad, -pad, -pad)
		if area.width() <= 1 or area.height() <= 1:
			return
		uses = []
		if mode == 'loading':
			placeholder = table.placeholderKey or table.boxKey
			if placeholder:
				cells = max(1, int(item._cells)) if item._cells not in (None, 'auto', '') else self.defaultCells(table)
				uses = [(placeholder, 'placeholder')] + [(None, 'blank')] * (cells - 1)
		else:
			fixed = None if item._key is not None else (raw or '').replace('\n', ' ')
			value = item._value if item._key is not None else None
			policy = item._effectiveOverflow()
			overflow = policy if policy in ('precision', 'dashes', 'shrink') else 'precision'
			align = item._effectiveAlign()
			prepared = prepare(
				value, fixed, item._format, item._cells, align, overflow, item._missing, table=table,
				shrinkable=self.shrinkable, defaultCells=self.defaultCells(table),
			)
			if prepared.text is None:
				return
			for use in prepared.uses:
				if use.status in ('exact', 'folded', 'approximated'):
					uses.append((use.glyph, 'lit'))
				elif use.status == 'blank':
					uses.append((use.glyph, 'blank'))
				elif use.status == 'missing-blank':
					uses.append((None, 'missing-blank'))
				elif use.status == 'missing-dim':
					uses.append((use.glyph, 'ghost'))
				elif use.status == 'missing-box':
					uses.append((use.glyph, 'box'))
				else:
					uses.append((use.glyph, 'lit'))
		if not uses:
			return
		lay = cellLayout((area.left(), area.top(), area.width(), area.height()), len(uses), table.aspect, table.gap)
		if lay.cellWidth <= 0.5 or lay.cellHeight <= 0.5:
			return
		try:
			dpr = max(1.0, min(3.0, float(painter.device().devicePixelRatioF())))
		except Exception:  # noqa: BLE001
			dpr = 1.0
		pixelW = max(1, int(round(lay.cellWidth * dpr)))
		pixelH = max(1, int(round(lay.cellHeight * dpr)))
		fkey = flawKey(flaws)
		themeName = item._themeName()
		dotStyle = dict(style)
		dotStyle.update({'shape': 'square', 'pitch': 0.9})
		cacheStyle = style if vector else dotStyle
		for index, (glyph, state) in enumerate(uses):
			if state in ('blank', 'missing-blank') or glyph is None:
				continue
			x, y, w, h = lay.rect(index)
			cellRect = QRectF(x, y, w, h)
			key = sharedAtlas().keyFor('crt', table.id, glyph, state, pixelW, pixelH, cacheStyle, fkey,
			                           upClose, themeName)
			image = sharedAtlas().get(key)
			if image is not None:
				painter.drawImage(cellRect, image)
				continue
			if vector:
				def draw(p: QPainter, r: QRectF, glyph=glyph, state=state) -> None:
					self._drawVectorCell(p, r, table, glyph, state, style, upClose)
			else:
				def draw(p: QPainter, r: QRectF, glyph=glyph, state=state) -> None:
					drawGlyphCell(p, r, table, glyph, dotStyle, state, upClose)
			sharedAtlas().request(key, pixelW, pixelH, draw, callback=item._picturesLanded)
			if vector:
				self._drawVectorCell(painter, cellRect, table, glyph, state, style, upClose)
			else:
				drawGlyphCell(painter, cellRect, table, glyph, dotStyle, state, upClose)

	def _drawVectorCell(self, painter: QPainter, rect: QRectF, table: GlyphTable, glyph: str, state: str,
	                    style: dict, upClose: bool) -> None:
		data = table.dataFor(glyph)
		if not data:
			return
		lit = state in ('lit', 'box', 'placeholder')
		on = QColor(style.get('on', '#33ff66'))
		off = QColor(style.get('off', '#0a2a14'))
		colour = on if lit else off
		if state == 'ghost':
			colour = _withAlpha(off, 0.8)
		stroke = max(1.1, rect.height() * (0.050 if glyph != 'placeholder' else 0.040))
		glow = max(0.0, min(1.0, float(style.get('glow', 0.55)))) if lit else 0.0
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			passes = []
			if glow > 0.004:
				passes.append((stroke * 2.4, _withAlpha(colour, 0.12 * glow), Qt.PenCapStyle.RoundCap))
				passes.append((stroke * 1.5, _withAlpha(colour, 0.22 * glow), Qt.PenCapStyle.RoundCap))
			passes.append((stroke, colour, Qt.PenCapStyle.RoundCap))
			for width, penColour, cap in passes:
				pen = QPen(penColour, width)
				pen.setCapStyle(cap)
				pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
				painter.setPen(pen)
				for strokePoints in data:
					polygon = QPolygonF([
						QPointF(rect.left() + float(x) * rect.width(), rect.top() + float(y) * rect.height())
						for x, y in strokePoints
					])
					painter.drawPolyline(polygon)
		finally:
			painter.restore()


def _clockNow(item):
	try:
		from LevityDash.lib.utils.shared import now as localNow
		return localNow()
	except Exception:  # noqa: BLE001
		from datetime import datetime
		return datetime.now().astimezone()


CRT = CrtKind()
