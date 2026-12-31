"""`kind: dekatron`: a ring of ten (or 30/60) neon dots with a glow that hops between cathodes.

As a counter (default `steps: 10`) each character place is a ten-dot ring and the glow sits at
the dot for that digit, so a second ring shows the tens. As a seconds hand (`steps: 30` or
`steps: 60`) the whole display is one ring of that many positions and the value, modulo the
steps, walks around it. The glow hops in discrete steps; the previous position fades over
`look.trail` seconds. The ring and every position's glow are baked pictures in the shared atlas.

```yaml
- type: retro
  kind: dekatron
  key: astronomy.second          # any 0..9, 0..29 or 0..59 value
  steps: 60                      # 10 (digits, default) | 30 | 60 (one ring of that many positions)
  look:
    colour: '#ff7a3d'            # neon glow (theme tokens work)
    off: '#3a2418'               # unlit cathode dots and hub
    background: '#0c0a09'        # glass interior; 'none' leaves the board showing through
    glow: 0.55                   # 0..1 bloom around the lit dot
    trail: 0.15                  # seconds the previous position's afterglow lingers (0..2)
    dot: 0.55                    # dot size 0.2..1 (smaller for 60 dots)
    bezel: none                  # none | brass | black | steel (up close)
    glass: true                  # glass gloss (up close)
    reflection: true             # glint on the glass (up close)
  flaws: {ghost: 0.6, uneven: 0.35}
```

`characters`: digits 0-9 only; a character the table cannot show follows `missing:`.
"""
from __future__ import annotations

import math
import time
from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient

from ..atlas import atlas as sharedAtlas
from ..glow import (
	applyLight, choice, flag, glowGain, hexColor, mix, number, paintBezel, paintDisc, paintGlowStroke,
	paintReflection, styleLightKey, withAlpha,
)
from ..glyphs import GlyphTable, RetroError, loadTable
from ..model import cellLayout, flawKey, prepare, readingNumber
from .base import RetroKind

__all__ = ['DekatronKind', 'DEKATRON', 'STEPS', 'positionFor']

#: The ring positions a dekatron ships: decimal digits, or a seconds hand of 30/60 positions.
STEPS = (10, 30, 60)


def positionFor(value: float, steps: int) -> int:
	"""The ring position a numeric reading lands on (modulo the ring's positions)."""
	steps = max(1, int(steps))
	return int(round(float(value))) % steps

_LOOK = {
	'colour': '#ff7a3d',
	'off': '#3a2418',
	'background': '#0c0a09',
	'glow': 0.55,
	'trail': 0.15,
	'dot': 0.55,
	'bezel': 'none',
	'glass': True,
	'reflection': True,
}
_BEZELS = ('none', 'brass', 'black', 'steel')


class DekatronKind(RetroKind):
	name = 'dekatron'
	title = 'Dekatron'
	DEFAULT_ASPECT = 1.0
	DEFAULT_GAP = 0.08
	DEFAULT_CELLS = 1
	DEFAULT_LOOK = _LOOK
	DEFAULT_FLAWS = {}
	shrinkable = False
	WHOLE = True

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		return loadTable(self.name, layout)

	def validateSteps(self, steps) -> None:
		try:
			value = int(steps)
		except (TypeError, ValueError):
			raise RetroError(f'dekatron steps is 10, 30 or 60, not {steps!r}') from None
		if value not in STEPS or (isinstance(steps, float) and steps != value):
			raise RetroError(f'dekatron steps is 10, 30 or 60, not {steps!r}')

	# -- look ----------------------------------------------------------------------------------

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		look = super().normalizeLook(raw, table)
		look['bezel'] = choice('bezel', look.get('bezel', 'none'), _BEZELS, 'dekatron')
		look['glow'] = number('glow', look.get('glow', 0.55), 0.0, 1.0, 'dekatron')
		look['trail'] = number('trail', look.get('trail', 0.15), 0.0, 2.0, 'dekatron')
		look['dot'] = number('dot', look.get('dot', 0.55), 0.2, 1.0, 'dekatron')
		look['glass'] = flag('glass', look.get('glass', True), 'dekatron')
		look['reflection'] = flag('reflection', look.get('reflection', True), 'dekatron')
		for key in ('colour', 'off', 'background'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'dekatron look: {key} is a colour, not {value!r}')
		return look

	def styleKey(self, look: dict, table: Optional[GlyphTable], upClose: bool):
		return styleLightKey()

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		style = dict(look)
		style['bezel'] = str(look.get('bezel', 'none'))
		style['colour'] = hexColor(look.get('colour'), '#ffff7a3d', 'dekatron')
		style['off'] = hexColor(look.get('off'), '#ff3a2418', 'dekatron')
		style['background'] = hexColor(look.get('background'), '#ff0c0a09', 'dekatron')
		style['glow'] = float(look.get('glow', 0.55))
		style['trail'] = float(look.get('trail', 0.15))
		style['dot'] = float(look.get('dot', 0.55))
		style['glass'] = bool(look.get('glass', True))
		style['reflection'] = bool(look.get('reflection', True))
		return applyLight(style)

	# -- geometry ------------------------------------------------------------------------------

	@staticmethod
	def _cell(rect: QRectF, style: dict, upClose: bool) -> dict:
		"""The cell's square ring geometry: the cell is letterboxed square, the ring inside it."""
		aspect = 1.0
		layout = cellLayout((rect.left(), rect.top(), rect.width(), rect.height()), 1, aspect, 0.0)
		x, y, w, h = layout.rect(0)
		size = max(1.0, min(w, h))
		cx, cy = x + w * 0.5, y + h * 0.5
		return {'rect': QRectF(x, y, w, h), 'cx': cx, 'cy': cy, 'size': size,
		        'glassR': size * 0.405, 'bezelR': size * 0.475}

	def _metrics(self, rect: QRectF, steps: int, style: dict, upClose: bool) -> dict:
		geo = self._cell(rect, style, upClose)
		geo['ringR'] = geo['glassR'] * 0.76
		spacing = 2.0 * math.pi * geo['ringR'] / max(1, steps)
		dotShare = max(0.2, min(1.0, float(style.get('dot', 0.55))))
		base = min(geo['size'] * 0.055, spacing * 0.40)
		geo['dotR'] = max(geo['size'] * 0.007, base * dotShare)
		geo['steps'] = int(steps)
		return geo

	@staticmethod
	def _point(geo: dict, pos: int) -> QPointF:
		angle = -math.pi / 2.0 + 2.0 * math.pi * (pos % geo['steps']) / geo['steps']
		return QPointF(geo['cx'] + math.cos(angle) * geo['ringR'], geo['cy'] + math.sin(angle) * geo['ringR'])

	# -- drawing pieces ------------------------------------------------------------------------

	def _paintBase(self, painter: QPainter, rect: QRectF, steps: int, style: dict, flaws: dict,
	               upClose: bool) -> None:
		geo = self._metrics(rect, steps, style, upClose)
		off = QColor(style['off'])
		background = QColor(style['background'])
		geo_rect = geo['rect']
		circle = QRectF(geo['cx'] - geo['glassR'], geo['cy'] - geo['glassR'],
		                geo['glassR'] * 2, geo['glassR'] * 2)

		bezel = style.get('bezel', 'none')
		if upClose and bezel != 'none':
			outerRect = QRectF(geo['cx'] - geo['bezelR'], geo['cy'] - geo['bezelR'],
			                   geo['bezelR'] * 2, geo['bezelR'] * 2)
			paintBezel(painter, outerRect, circle, bezel, upClose)

		paintDisc(painter, circle, style, off, upClose)

		# Faint guide ring through the cathodes.
		painter.save()
		ringPen = QPen(withAlpha(off, 0.28 if upClose else 0.18), max(0.6, geo['size'] * 0.006))
		painter.setPen(ringPen)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.drawEllipse(QPointF(geo['cx'], geo['cy']), geo['ringR'], geo['ringR'])

		# The unlit cathode dots: dimly lit when up close, still readable from across the room.
		ghost = float(flaws.get('ghost', 0.0) or 0.0)
		alpha = (0.32 + 0.58 * ghost) if upClose else 0.45
		painter.setPen(Qt.PenStyle.NoPen)
		for pos in range(steps):
			pt = self._point(geo, pos)
			dotR = geo['dotR']
			painter.setBrush(withAlpha(off, alpha))
			painter.drawEllipse(pt, dotR, dotR)
			if upClose and geo['size'] >= 60:
				painter.setBrush(withAlpha(mix(off, QColor(240, 232, 220, 255), 0.35), alpha * 0.45))
				painter.drawEllipse(pt, dotR * 0.42, dotR * 0.42)

		# The hub and centre pin.
		hubColour = mix(background, off, 0.72)
		painter.setPen(QPen(withAlpha(off, 0.45), max(0.6, geo['size'] * 0.007)))
		painter.setBrush(hubColour)
		painter.drawEllipse(QPointF(geo['cx'], geo['cy']), geo['size'] * 0.055, geo['size'] * 0.055)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(withAlpha(mix(off, QColor(255, 244, 228, 255), 0.30), 0.70))
		painter.drawEllipse(QPointF(geo['cx'], geo['cy']), geo['size'] * 0.018, geo['size'] * 0.018)
		painter.restore()

		if upClose and style.get('reflection', True):
			clip = QPainterPath()
			clip.addEllipse(circle)
			paintReflection(painter, clip, circle, style, upClose)

	def _paintGlow(self, painter: QPainter, rect: QRectF, steps: int, pos: int, style: dict,
	               flaws: dict, upClose: bool, intensity: float = 1.0) -> None:
		if intensity <= 0.004:
			return
		geo = self._metrics(rect, steps, style, upClose)
		pt = self._point(geo, pos)
		dotR = geo['dotR']
		colour = QColor(style['colour'])
		glow = max(0.0, min(1.0, float(style.get('glow', 0.0))))
		gain = glowGain(style)
		white = QColor(255, 245, 230, 255)
		painter.save()
		painter.setPen(Qt.PenStyle.NoPen)
		if glow > 0.004:
			radius = dotR * (5.0 + 6.0 * glow)
			halo = QRadialGradient(pt, radius)
			halo.setColorAt(0.0, withAlpha(colour, 0.55 * glow * gain * intensity))
			halo.setColorAt(0.42, withAlpha(colour, 0.16 * glow * gain * intensity))
			halo.setColorAt(1.0, withAlpha(colour, 0.0))
			painter.setBrush(halo)
			painter.drawEllipse(QRectF(pt.x() - radius, pt.y() - radius, radius * 2, radius * 2))
		painter.setBrush(withAlpha(colour, 0.42 * intensity * (0.5 + 0.5 * glow)))
		painter.drawEllipse(pt, dotR * 1.75, dotR * 1.75)
		painter.setBrush(withAlpha(mix(colour, white, 0.20), 0.95 * intensity))
		painter.drawEllipse(pt, dotR, dotR)
		painter.setBrush(withAlpha(mix(colour, white, 0.68), 0.96 * intensity))
		painter.drawEllipse(pt, dotR * 0.45, dotR * 0.45)
		painter.restore()

	def _paintBox(self, painter: QPainter, rect: QRectF, steps: int, style: dict, flaws: dict,
	              upClose: bool) -> None:
		geo = self._metrics(rect, steps, style, upClose)
		side = geo['size'] * 0.26
		path = QPainterPath()
		path.addRect(QRectF(geo['cx'] - side * 0.5, geo['cy'] - side * 0.5, side, side))
		colour = QColor(style['colour'])
		paintGlowStroke(painter, path, max(1.0, geo['size'] * 0.022), colour, 1.0,
		                float(style.get('glow', 0.0)), glowGain(style), white=QColor(255, 245, 230, 255))

	# -- atlas pictures ------------------------------------------------------------------------

	def _baseImage(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, steps: int, style: dict,
	               flaws: dict, upClose: bool) -> Optional[Any]:
		try:
			dpr = max(1.0, min(3.0, float(painter.device().devicePixelRatioF())))
		except Exception:  # noqa: BLE001
			dpr = 1.0
		pixelW = max(1, round(rect.width() * dpr))
		pixelH = max(1, round(rect.height() * dpr))
		key = sharedAtlas().keyFor(self.name, table.id, f'ring:{steps}', 'base', pixelW, pixelH, style,
		                           flawKey(flaws), upClose, item._themeName())
		image = sharedAtlas().get(key)
		if image is None:
			styleSnapshot, flawsSnapshot = dict(style), dict(flaws)

			def draw(p: QPainter, r: QRectF) -> None:
				DEKATRON._paintBase(p, r, steps, styleSnapshot, flawsSnapshot, upClose)

			sharedAtlas().request(key, pixelW, pixelH, draw, callback=item._picturesLanded)
		return image

	def _drawBase(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, steps: int, style: dict,
	              flaws: dict, upClose: bool) -> None:
		image = self._baseImage(item, painter, rect, table, steps, style, flaws, upClose)
		if image is None:
			self._paintBase(painter, rect, steps, style, flaws, upClose)
		else:
			painter.drawImage(rect, image)

	def _drawGlowLayer(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, steps: int, pos: int,
	                   style: dict, flaws: dict, upClose: bool, opacity: float = 1.0) -> None:
		if opacity <= 0.004:
			return
		try:
			dpr = max(1.0, min(3.0, float(painter.device().devicePixelRatioF())))
		except Exception:  # noqa: BLE001
			dpr = 1.0
		pixelW = max(1, round(rect.width() * dpr))
		pixelH = max(1, round(rect.height() * dpr))
		key = sharedAtlas().keyFor(self.name, table.id, f'glow:{steps}:{pos}', 'lit', pixelW, pixelH,
		                           style, flawKey(flaws), upClose, item._themeName())
		image = sharedAtlas().get(key)
		painter.save()
		painter.setOpacity(max(0.0, min(1.0, painter.opacity() * opacity)))
		if image is None:
			styleSnapshot, flawsSnapshot = dict(style), dict(flaws)

			def draw(p: QPainter, r: QRectF) -> None:
				DEKATRON._paintGlow(p, r, steps, pos, styleSnapshot, flawsSnapshot, upClose)

			sharedAtlas().request(key, pixelW, pixelH, draw, callback=item._picturesLanded)
			self._paintGlow(painter, rect, steps, pos, style, flaws, upClose)
		else:
			painter.drawImage(rect, image)
		painter.restore()

	def _drawRing(self, item, painter: QPainter, cellRect: QRectF, table: GlyphTable, steps: int, pos: int,
	              key: str, state: dict, style: dict, flaws: dict, upClose: bool, now: float, stale: bool,
	              opacity: float = 1.0) -> None:
		trail = float(style.get('trail', 0.15))
		if stale:
			rings = state.setdefault('rings', {})
			rec = rings.get(key)
			if rec is None:
				rings[key] = rec = {'pos': pos, 'prev': None, 'start': 0.0}
			rec['pos'] = pos
			rec['prev'] = None
		else:
			rings = state.setdefault('rings', {})
			rec = rings.get(key)
			if rec is None:
				rings[key] = rec = {'pos': pos, 'prev': None, 'start': 0.0}
			elif rec['pos'] != pos:
				rec['prev'] = rec['pos'] if trail > 0 else None
				rec['start'] = now
				rec['pos'] = pos
		self._drawBase(item, painter, cellRect, table, steps, style, flaws, upClose)
		prev = rec.get('prev')
		if prev is not None and not stale and trail > 0:
			elapsed = now - rec.get('start', now)
			if elapsed < trail:
				self._drawGlowLayer(item, painter, cellRect, table, steps, prev, style, flaws, upClose,
				                    1.0 - elapsed / trail)
			else:
				rec['prev'] = None
		if pos is not None:
			self._drawGlowLayer(item, painter, cellRect, table, steps, pos, style, flaws, upClose, opacity)

	# -- whole-display drawing -----------------------------------------------------------------

	def _drawRings(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, style: dict, flaws: dict,
	               upClose: bool, mode: str, raw: Optional[str], stale: bool, now: float) -> None:
		steps = int(getattr(item, '_steps', None) or 10)
		state = item._kindState.get('dekatron')
		if state is None:
			state = item._kindState['dekatron'] = {'rings': {}, 'layout': None}
		trail = float(style.get('trail', 0.15))

		if steps in (30, 60):
			# One ring of 30 or 60 positions; the value modulo `steps` is the glow's position.
			layoutKey = (steps, 1)
			if state.get('layout') != layoutKey:
				state['rings'] = {}
				state['layout'] = layoutKey
			if mode == 'loading':
				self._drawBase(item, painter, rect, table, steps, style, flaws, upClose)
				self._drawGlowLayer(item, painter, rect, table, steps, 0, style, flaws, upClose, 0.4)
				return
			if mode == 'empty':
				state['rings'].clear()
				self._drawBase(item, painter, rect, table, steps, style, flaws, upClose)
				return
			value = readingNumber(item._value if item._key is not None else None, raw)
			if value is None:
				missing = getattr(item, '_missing', 'blank') or 'blank'
				for ch in sorted(set(str(raw or ''))):
					if ch not in ' 0123456789+-.,':
						table.resolveChar(ch, missing)
				self._drawBase(item, painter, rect, table, steps, style, flaws, upClose)
				if missing == 'box':
					self._paintBox(painter, rect, steps, style, flaws, upClose)
				return
			pos = positionFor(value, steps)
			self._drawRing(item, painter, rect, table, steps, pos, 'ring', state, style, flaws, upClose,
			               now, stale)
			return

		# `steps: 10`: one ten-dot ring per character place, decimal digits.
		if state.get('layout') is not None and state.get('layout') != (steps, 'digits'):
			state['rings'] = {}
		state['layout'] = (steps, 'digits')
		if mode == 'normal':
			policy = item._effectiveOverflow()
			if policy == 'scroll' and not self.SCROLL:
				policy = 'dashes'
			fixed = None if item._key is not None else raw
			value = item._value if item._key is not None else None
			prepared = prepare(value, fixed, item._format, item._cells, item._effectiveAlign(), policy,
			                   item._missing, table=table, shrinkable=False, defaultCells=table.defaultCells)
			uses = item._usesFor('normal', prepared, table, self)
		else:
			uses = item._usesFor(mode, None, table, self)
		area = (rect.left(), rect.top(), rect.width(), rect.height())
		layout = cellLayout(area, len(uses), table.aspect, table.gap)
		if layout.cellWidth <= 0.5 or layout.cellHeight <= 0.5:
			return
		liveKeys = set()
		for index, (glyph, useState, use) in enumerate(uses):
			x, y, w, h = layout.rect(index)
			cellRect = QRectF(x, y, w, h)
			key = str(index)
			liveKeys.add(key)
			if useState in ('ghost', 'blank', 'missing-blank'):
				rings = state.setdefault('rings', {})
				rec = rings.get(key)
				if rec is not None:
					rec['prev'] = None
					rec['pos'] = None
				self._drawBase(item, painter, cellRect, table, steps, style, flaws, upClose)
				continue
			if useState == 'box':
				rings = state.setdefault('rings', {})
				rec = rings.get(key)
				if rec is not None:
					rec['prev'] = None
				self._drawBase(item, painter, cellRect, table, steps, style, flaws, upClose)
				self._paintBox(painter, cellRect, steps, style, flaws, upClose)
				continue
			position = None
			if glyph is not None and str(glyph).isdigit():
				position = int(glyph)
			if useState == 'placeholder':
				position = position if position is not None else 0
				self._drawRing(item, painter, cellRect, table, steps, position, key, state, style, flaws,
				               upClose, now, stale, opacity=0.45)
				continue
			if position is None:
				self._drawBase(item, painter, cellRect, table, steps, style, flaws, upClose)
				continue
			self._drawRing(item, painter, cellRect, table, steps, position, key, state, style, flaws,
			               upClose, now, stale)
		# Forget rings for places that no longer exist (a shorter reading).
		rings = state.setdefault('rings', {})
		for key in list(rings):
			if key not in liveKeys:
				rings.pop(key, None)

	def drawDisplay(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, style: dict, flaws: dict,
	                upClose: bool, mode: str, raw: Optional[str], stale: bool) -> None:
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			if rect.width() < 4 or rect.height() < 4:
				return
			now = item._tickTime or time.monotonic()
			self._drawRings(item, painter, rect, table, style, flaws, upClose, mode, raw, stale, now)
		finally:
			painter.restore()

	# -- motion hooks --------------------------------------------------------------------------

	def _activeTrail(self, item, now: Optional[float] = None) -> bool:
		state = item._kindState.get('dekatron')
		if not state:
			return False
		style = getattr(item, '_styleCache', None) or {}
		trail = float(style.get('trail', 0.15))
		if trail <= 0:
			return False
		now = now if now is not None else (item._tickTime or time.monotonic())
		for rec in state.get('rings', {}).values():
			prev = rec.get('prev')
			if prev is not None and now - rec.get('start', now) < trail:
				return True
		return False

	def wantsTick(self, item) -> bool:
		return self._activeTrail(item)

	def tick(self, item, now: float) -> bool:
		state = item._kindState.get('dekatron')
		dirty = False
		if state:
			style = getattr(item, '_styleCache', None) or {}
			trail = float(style.get('trail', 0.15))
			for rec in state.get('rings', {}).values():
				if rec.get('prev') is not None:
					if now - rec.get('start', now) >= trail:
						rec['prev'] = None
					dirty = True
		if not dirty:
			try:
				dirty = float(item._flawValues().get('flicker', 0.0)) > 0
			except Exception:  # noqa: BLE001
				dirty = False
		return dirty


DEKATRON = DekatronKind()
