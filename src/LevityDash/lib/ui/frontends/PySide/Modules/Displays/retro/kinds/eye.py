"""`kind: eye`: a magic eye (tuning eye) — a green fluorescent disc with a dark fan.

The fan closes as the value rises (`close-on: rise`, the default) or opens as it rises
(`close-on: fall`). The fan angle is a smooth function of the value, so the eye draws one of 64
pre-baked fan angle pictures and cross-fades the old and new pictures for one frame. A slight
flicker/jitter is there only when `flaws.flicker` > 0.

```yaml
- type: retro
  kind: eye
  key: indoor.humidity.humidity#lounge
  format: '{:.0f}'
  look:
    range: [0, 100]            # the value range mapped to the fan (low, high)
    close-on: rise             # rise: closes as the value rises | fall: opens as it rises
    colour: '#86ff6a'          # phosphor green (theme tokens work)
    off: '#17331f'             # dark fan tint, scale marks and the unlit glass
    background: '#0a0f0b'      # glass interior; 'none' leaves the board showing through
    glow: 0.55                 # 0..1 bloom around the eye
    fan-angle: 300             # degrees of dark fan when fully open (30..350)
    bezel: brass               # brass | black | steel | none (up close only)
    glass: true                # gloss and glint on the glass (up close)
    scale: true                # tick marks around the eye (up close)
    fade: 0.10                 # seconds for the one-frame angle crossfade
  flaws: {flicker: 0.05, dust: 0.3}
```

The eye takes only numbers. A value outside `range` clamps to the ends; a non-numeric text
follows `missing:` (`blank`/`dim` dark, `box` a lit unknown mark).
"""
from __future__ import annotations

import math
import time
from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient

from ..atlas import atlas as sharedAtlas
from ..glow import (
	applyLight, choice, flag, glowGain, hexColor, mix, number, paintBezel, paintGlowStroke, paintReflection,
	styleLightKey, withAlpha,
)
from ..glyphs import GlyphTable, RetroError, loadTable
from ..model import flawKey, readingNumber
from .base import RetroKind

__all__ = ['EyeKind', 'EYE', 'closedFraction', 'fanAngle', 'FAN_ANGLES']

#: How many fan angle pictures are baked across the range (brief: e.g. 64).
FAN_ANGLES = 64

_LOOK = {
	'range': [0, 100],
	'close-on': 'rise',
	'colour': '#86ff6a',
	'off': '#17331f',
	'background': '#0a0f0b',
	'glow': 0.55,
	'fan-angle': 300.0,
	'bezel': 'brass',
	'glass': True,
	'scale': True,
	'fade': 0.10,
}
_CLOSE_ON = ('rise', 'fall')
_BEZELS = ('brass', 'black', 'steel', 'none')


def _range(value: Any) -> list:
	if isinstance(value, str):
		parts = [p.strip() for p in value.replace('..', ',').split(',') if p.strip()]
	else:
		parts = value
	if not isinstance(parts, (list, tuple)) or len(parts) != 2:
		raise RetroError(f'eye look: range is [low, high] numbers, not {value!r}')
	low, high = parts
	if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (low, high)):
		raise RetroError(f'eye look: range is [low, high] numbers, not {value!r}')
	low, high = float(low), float(high)
	if not low < high:
		raise RetroError(f'eye look: range low must be below high, not {value!r}')
	return [low, high]


def closedFraction(value: float, rng=(0.0, 100.0), closeOn: str = 'rise') -> float:
	"""How far the fan is closed (0 fully open .. 1 closed) for `value` in `rng`."""
	low, high = float(rng[0]), float(rng[1])
	span = high - low
	if span <= 0:
		return 1.0
	t = max(0.0, min(1.0, (float(value) - low) / span))
	return t if closeOn == 'rise' else 1.0 - t


def fanAngle(value: float, rng=(0.0, 100.0), closeOn: str = 'rise', maxFan: float = 300.0) -> float:
	"""The dark fan's angle in degrees (0 closed .. `maxFan` fully open) for `value`."""
	return float(maxFan) * (1.0 - closedFraction(value, rng, closeOn))


class EyeKind(RetroKind):
	name = 'eye'
	title = 'Magic eye (tuning eye)'
	DEFAULT_ASPECT = 1.0
	DEFAULT_GAP = 0.08
	DEFAULT_CELLS = 1
	DEFAULT_LOOK = _LOOK
	#: A slight flicker/jitter only when flaws > 0; off at `flaws: 0`, so a clean eye has no timer.
	DEFAULT_FLAWS = {'flicker': 0.10}
	shrinkable = False
	WHOLE = True

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		return loadTable(self.name, layout)

	# -- look ----------------------------------------------------------------------------------

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		look['range'] = _range(look.get('range', _LOOK['range']))
		look['close-on'] = choice('close-on', look.get('close-on', 'rise'), _CLOSE_ON, 'eye')
		look['bezel'] = choice('bezel', look.get('bezel', 'brass'), _BEZELS, 'eye')
		look['glow'] = number('glow', look.get('glow', 0.55), 0.0, 1.0, 'eye')
		look['fan-angle'] = number('fan-angle', look.get('fan-angle', 300.0), 30.0, 350.0, 'eye')
		look['fade'] = number('fade', look.get('fade', 0.10), 0.0, 1.0, 'eye')
		look['glass'] = flag('glass', look.get('glass', True), 'eye')
		look['scale'] = flag('scale', look.get('scale', True), 'eye')
		for key in ('colour', 'off', 'background'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'eye look: {key} is a colour, not {value!r}')
		return look

	def styleKey(self, look: dict, table: Optional[GlyphTable], upClose: bool):
		return styleLightKey()

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		style['range'] = _range(look.get('range', _LOOK['range']))
		style['close-on'] = str(look.get('close-on', 'rise'))
		style['bezel'] = str(look.get('bezel', 'brass'))
		style['colour'] = hexColor(look.get('colour'), '#ff86ff6a', 'eye')
		style['off'] = hexColor(look.get('off'), '#ff17331f', 'eye')
		style['background'] = hexColor(look.get('background'), '#ff0a0f0b', 'eye')
		style['glow'] = float(look.get('glow', 0.55))
		style['fan-angle'] = float(look.get('fan-angle', 300.0))
		style['fade'] = float(look.get('fade', 0.10))
		style['glass'] = bool(look.get('glass', True))
		style['scale'] = bool(look.get('scale', True))
		return applyLight(style)

	# -- geometry / face -----------------------------------------------------------------------

	@staticmethod
	def _geometry(rect: QRectF) -> dict:
		size = max(1.0, min(rect.width(), rect.height()))
		cx, cy = rect.center().x(), rect.center().y()
		return {'cx': cx, 'cy': cy, 'size': size, 'glassR': size * 0.365, 'bezelR': size * 0.445,
		        'rect': rect}

	@staticmethod
	def _wedgePath(cx: float, cy: float, radius: float, fanDeg: float) -> Optional[QPainterPath]:
		if fanDeg <= 0.05:
			return None
		path = QPainterPath()
		path.moveTo(cx, cy)
		path.arcTo(QRectF(cx - radius, cy - radius, radius * 2, radius * 2), 90.0 - fanDeg * 0.5, fanDeg)
		path.closeSubpath()
		return path

	def _paintFace(self, painter: QPainter, rect: QRectF, closedT: float, style: dict, flaws: dict,
	               upClose: bool, mode: str = 'normal') -> None:
		geo = self._geometry(rect)
		cx, cy, size = geo['cx'], geo['cy'], geo['size']
		glassR = geo['glassR']
		circle = QRectF(cx - glassR, cy - glassR, glassR * 2, glassR * 2)
		colour = QColor(style['colour'])
		background = QColor(style['background'])
		off = QColor(style['off'])
		glow = float(style.get('glow', 0.0))
		gain = glowGain(style)
		maxFan = float(style.get('fan-angle', 300.0))
		lit = 1.0 if mode == 'normal' else (0.0 if mode in ('empty', 'ghost', 'blank') else 0.45)

		# Bloom spilling around the glass.
		if glow > 0.004 and lit > 0.004:
			outer = QRadialGradient(QPointF(cx, cy), glassR * 1.42)
			outer.setColorAt(0.0, withAlpha(colour, 0.16 * glow * gain * lit))
			outer.setColorAt(0.55, withAlpha(colour, 0.05 * glow * gain * lit))
			outer.setColorAt(1.0, withAlpha(colour, 0.0))
			painter.save()
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(outer)
			painter.drawEllipse(QRectF(cx - glassR * 1.42, cy - glassR * 1.42,
			                           glassR * 2.84, glassR * 2.84))
			painter.restore()

		# Bezel only up close: across the room the eye is one big disc, no bezel detail.
		bezel = style.get('bezel', 'brass')
		if upClose and bezel != 'none':
			outerRect = QRectF(cx - geo['bezelR'], cy - geo['bezelR'], geo['bezelR'] * 2, geo['bezelR'] * 2)
			paintBezel(painter, outerRect, circle, bezel, upClose)

		fanDeg = maxFan * (1.0 - max(0.0, min(1.0, closedT)))
		fanColor = mix(background, off, 0.45)

		if mode in ('empty', 'loading', 'ghost', 'blank'):
			# A dark eye with its fan faintly visible.
			painter.save()
			painter.setPen(Qt.PenStyle.NoPen)
			grad = QRadialGradient(QPointF(cx, cy), glassR)
			grad.setColorAt(0.0, mix(background, off, 0.34))
			grad.setColorAt(1.0, background)
			painter.setBrush(grad)
			painter.drawEllipse(circle)
			fan = self._wedgePath(cx, cy, glassR, maxFan)
			if fan is not None:
				painter.setBrush(withAlpha(off, 0.36))
				painter.drawPath(fan)
			painter.setPen(QPen(withAlpha(mix(off, QColor(235, 230, 215, 255), 0.35), 0.30), max(0.7, size * 0.012)))
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.drawEllipse(circle)
			painter.restore()
			if mode == 'loading':
				# A dim centre mark: the eye is powered but waiting for its reading.
				painter.save()
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(withAlpha(mix(colour, QColor(255, 255, 255, 255), 0.25), 0.55))
				radius = glassR * 0.065
				painter.drawEllipse(QPointF(cx, cy), radius, radius)
				painter.restore()
		else:
			# Lit phosphor disc, the dark fan wedge and the centre pivot.
			painter.save()
			painter.setPen(Qt.PenStyle.NoPen)
			grad = QRadialGradient(QPointF(cx, cy), glassR)
			grad.setColorAt(0.0, mix(colour, QColor(255, 255, 255, 255), 0.20))
			grad.setColorAt(0.55, colour)
			grad.setColorAt(0.86, mix(colour, background, 0.22))
			grad.setColorAt(1.0, mix(colour, background, 0.45))
			painter.setBrush(grad)
			painter.drawEllipse(circle)

			# A faint concentric target ring near the rim.
			painter.setPen(QPen(withAlpha(mix(colour, background, 0.45), 0.65), max(0.7, size * 0.007)))
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.drawEllipse(QRectF(cx - glassR * 0.84, cy - glassR * 0.84,
			                           glassR * 1.68, glassR * 1.68))

			fan = self._wedgePath(cx, cy, glassR, fanDeg)
			if fan is not None:
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(fanColor)
				painter.drawPath(fan)

			# Centre pivot.
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(fanColor)
			painter.drawEllipse(QPointF(cx, cy), glassR * 0.11, glassR * 0.11)
			painter.setPen(QPen(withAlpha(mix(colour, QColor(255, 255, 255, 255), 0.40), 0.55),
			                    max(0.7, size * 0.007)))
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.drawEllipse(QPointF(cx, cy), glassR * 0.16, glassR * 0.16)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(withAlpha(mix(colour, QColor(255, 255, 255, 255), 0.65), 0.85))
			painter.drawEllipse(QPointF(cx, cy), glassR * 0.035, glassR * 0.035)
			painter.restore()

			if mode == 'box':
				# `missing: box`: a lit unknown frame across the dark face, never a false reading.
				side = glassR * 0.44
				path = QPainterPath()
				path.addRect(QRectF(cx - side * 0.5, cy - side * 0.5, side, side))
				paintGlowStroke(painter, path, max(1.0, size * 0.022), colour, 1.0,
				                float(style.get('glow', 0.0)), gain, white=QColor(250, 255, 248, 255))

		# Scale marks and glass gloss up close.
		if upClose:
			if style.get('scale', True) and bezel != 'none':
				tickColour = mix(colour, QColor(255, 255, 255, 255), 0.50)
				for i in range(12):
					angle = math.radians(-90.0 + i * 30.0)
					major = (i % 3 == 0)
					r0 = glassR * 1.025
					r1 = glassR * (1.105 if major else 1.075)
					pen = QPen(withAlpha(tickColour, 0.55 if major else 0.32), max(0.6, size * (0.010 if major else 0.006)))
					pen.setCapStyle(Qt.PenCapStyle.RoundCap)
					painter.setPen(pen)
					painter.drawLine(QPointF(cx + math.cos(angle) * r0, cy + math.sin(angle) * r0),
					                 QPointF(cx + math.cos(angle) * r1, cy + math.sin(angle) * r1))
			if style.get('glass', True):
				clip = QPainterPath()
				clip.addEllipse(circle)
				paintReflection(painter, clip, circle, style, upClose)

		painter.save()
		painter.setPen(QPen(withAlpha(mix(off, QColor(235, 230, 215, 255), 0.40), 0.32), max(0.7, size * 0.010)))
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.drawEllipse(circle)
		painter.restore()

	# -- whole-display drawing -----------------------------------------------------------------

	def _paintFanPicture(self, painter: QPainter, rect: QRectF, index: int, style: dict, flaws: dict,
	                     upClose: bool) -> None:
		closedT = index / max(1, FAN_ANGLES - 1)
		self._paintFace(painter, rect, closedT, style, flaws, upClose, 'normal')

	def _drawIndex(self, item, painter: QPainter, rect: QRectF, index: int, table: GlyphTable, style: dict,
	               flaws: dict, upClose: bool, opacity: float = 1.0) -> None:
		index = max(0, min(FAN_ANGLES - 1, int(index)))
		try:
			dpr = max(1.0, min(3.0, float(painter.device().devicePixelRatioF())))
		except Exception:  # noqa: BLE001
			dpr = 1.0
		pixelW = max(1, round(rect.width() * dpr))
		pixelH = max(1, round(rect.height() * dpr))
		key = sharedAtlas().keyFor(self.name, table.id, f'fan:{index}', 'lit', pixelW, pixelH, style,
		                           flawKey(flaws), upClose, item._themeName())
		image = sharedAtlas().get(key)
		painter.save()
		painter.setOpacity(max(0.0, min(1.0, painter.opacity() * opacity)))
		if image is None:
			styleSnapshot = dict(style)
			flawsSnapshot = dict(flaws)

			def draw(p: QPainter, r: QRectF) -> None:
				EYE._paintFanPicture(p, r, index, styleSnapshot, flawsSnapshot, upClose)

			sharedAtlas().request(key, pixelW, pixelH, draw, callback=item._picturesLanded)
			self._paintFanPicture(painter, rect, index, style, flaws, upClose)
		else:
			painter.drawImage(rect, image)
		painter.restore()

	def drawDisplay(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, style: dict, flaws: dict,
	                upClose: bool, mode: str, raw: Optional[str], stale: bool) -> None:
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			if rect.width() < 4 or rect.height() < 4:
				return
			if mode == 'loading':
				self._paintFace(painter, rect, 1.0, style, flaws, upClose, 'loading')
				return
			if mode == 'empty':
				self._paintFace(painter, rect, 1.0, style, flaws, upClose, 'empty')
				return

			value = readingNumber(item._value if item._key is not None else None, raw)
			if value is None:
				missing = getattr(item, '_missing', 'blank') or 'blank'
				for ch in sorted(set(str(raw or ''))):
					if ch not in ' 0123456789+-.,':
						table.resolveChar(ch, missing)
				self._paintFace(painter, rect, 0.0, style, flaws, upClose,
				                'box' if missing == 'box' else 'empty')
				return

			closed = closedFraction(value, style['range'], style['close-on'])
			target = int(round(closed * (FAN_ANGLES - 1)))
			now = item._tickTime or time.monotonic()
			state = item._kindState.get('eye')
			if state is None:
				state = item._kindState['eye'] = {'index': target, 'from': None, 'start': None}
			fade = float(style.get('fade', 0.10))
			if stale:
				state['index'] = target
				state['from'] = None
				state['start'] = None
				self._drawIndex(item, painter, rect, target, table, style, flaws, upClose)
				return
			if state['index'] != target:
				state['from'] = state['index']
				state['index'] = target
				state['start'] = now if fade > 0 else None
			elif state.get('start') is None:
				state['from'] = None

			# A slight jitter between adjacent baked fan angles, only when flaws put flicker in.
			jitter = 0
			flicker = float(flaws.get('flicker', 0.0) or 0.0)
			if flicker > 0:
				try:
					phase = item._noise(0)['flickerPhase']
				except Exception:  # noqa: BLE001
					phase = 0.0
				amplitude = min(1.2, 0.60 + 1.40 * min(1.0, flicker))
				jitter = int(round(math.sin(now * 2.1 + phase) * amplitude))

			fromIndex = state.get('from')
			start = state.get('start')
			if fromIndex is not None and start is not None and fade > 0:
				p = max(0.0, min(1.0, (now - start) / fade))
				if p >= 1.0:
					state['from'] = None
					state['start'] = None
					self._drawIndex(item, painter, rect, target + jitter, table, style, flaws, upClose)
				else:
					# One-frame crossfade: blend two baked pictures, no per-frame drawing.
					self._drawIndex(item, painter, rect, fromIndex, table, style, flaws, upClose, 1.0 - p)
					self._drawIndex(item, painter, rect, target, table, style, flaws, upClose, p)
			else:
				state['from'] = None
				self._drawIndex(item, painter, rect, target + jitter, table, style, flaws, upClose)
		finally:
			painter.restore()

	# -- motion hooks --------------------------------------------------------------------------

	def wantsTick(self, item) -> bool:
		state = item._kindState.get('eye')
		return bool(state and state.get('start') is not None)

	def tick(self, item, now: float) -> bool:
		state = item._kindState.get('eye')
		dirty = bool(state and state.get('start') is not None)
		if not dirty:
			try:
				dirty = float(item._flawValues().get('flicker', 0.0)) > 0
			except Exception:  # noqa: BLE001
				dirty = False
		return dirty


EYE = EyeKind()
