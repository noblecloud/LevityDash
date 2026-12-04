"""Draws a label's `text-effect` (`lib/ui/text_effect.py` parses it, `lib/light.py` is the sun).

Every look is a few child path items of the text item, built from its outline: no `paint()` in Python, no
`QGraphicsEffect`, nothing re-rendered per frame. A child inherits the text's transform, so it scales and turns with
the letters and every size here is a share of the text's height. Children that sit behind the text have a negative z
(`shadow`, `emboss`, `extrude`); the lit and dark edges of a `bevel` and the filled-in `goo` sit above it.

The shadow moves with the sun by moving its children, which costs nothing. The other lit looks (`emboss`, `bevel`,
`extrude`) are rebuilt when the light has turned a few degrees, at most once a minute, and only when they follow the
real light (`light: sun`); with a fixed light they are built once with the text.
"""
from __future__ import annotations

import math
import weakref
from typing import Optional

from PySide6.QtCore import QPointF, QTimer
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPainterPathStroker, QPen, Qt
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem
from shiboken6 import isValid

from LevityDash.lib import facing as facinglib, light as lightlib
from LevityDash.lib.ui.text_effect import TextEffect

__all__ = ['TextEffectLayer', 'refreshAll']

#: How often the real light is looked at again.
REFRESH_MS = 60_000
#: A rebuilt look waits until the light has turned this many degrees.
TURN_DEGREES = 4.0
#: Layers a soft shadow is made of (the core and the wider, fainter ones around it).
SHADOW_LAYERS = 5
#: Copies a 3D extrusion is swept from.
EXTRUDE_STEPS = 6

_layers: 'weakref.WeakSet[TextEffectLayer]' = weakref.WeakSet()
_timer: Optional[QTimer] = None


def refreshAll() -> None:
	"""Look at the light again and update every effect that follows it."""
	for layer in list(_layers):
		try:
			layer.refresh()
		except RuntimeError:  # the item is already gone
			_layers.discard(layer)


def _ensureTimer() -> None:
	global _timer
	if _timer is None:
		_timer = QTimer()
		_timer.setInterval(REFRESH_MS)
		_timer.timeout.connect(refreshAll)
		_timer.start()


def _colour(value, fallback: QColor) -> QColor:
	if value is None:
		return QColor(fallback)
	from LevityDash.lib.ui import Color
	return QColor(Color(value).QColor)


def _unit(dx: float, dy: float) -> tuple[float, float]:
	n = math.hypot(dx, dy) or 1.0
	return dx / n, dy / n


class TextEffectLayer:
	"""The children one text item has for its effect. Owned by the item; rebuilt when the outline changes."""

	def __init__(self, item):
		self.item = item
		self.effect: Optional[TextEffect] = None
		self.children: list[QGraphicsPathItem] = []
		self._built: Optional[tuple] = None  # (light azimuth, altitude) a sun-following look was built for

	# -- what the light is --

	def _light(self) -> lightlib.Light:
		fixed = lightlib.parse(self.effect.light) if self.effect.light is not None else None
		if fixed is not None:
			return fixed
		if self.effect.light is None and self.effect.style != 'shadow':
			return lightlib.fixed('top-left')
		return lightlib.current()

	def _lean(self, light: lightlib.Light) -> tuple[float, float]:
		"""Which way a shadow falls in the text's own coordinates (y down), with its reach as a share of the longest."""
		bearing = None
		if light.body != 'fixed':
			try:
				bearing = facinglib.resolveFacing(default=None)
			except facinglib.FacingError:
				bearing = None
		dx, dy = lightlib.lean(light, bearing)
		# the text may be rotated (a dial label): turn the shadow back so it stays a shadow on the screen
		angle = math.radians(self.item.rotation() + (self.item.parentItem().rotation() if self.item.parentItem() else 0))
		if angle:
			c, s = math.cos(-angle), math.sin(-angle)
			dx, dy = dx * c - dy * s, dx * s + dy * c
		return dx, dy

	# -- building --

	def set(self, effect: Optional[TextEffect]) -> None:
		self.effect = effect
		self.rebuild()

	def clear(self) -> None:
		from LevityDash.lib.ui.frontends.PySide import itemLifetime
		for child in self.children:
			if isValid(child):
				itemLifetime.dispose(child)
		self.children = []
		self._built = None

	def _child(self, path: QPainterPath, brush: QBrush, pen: QPen = None, z: float = -1.0, pos: QPointF = None, opacity: float = 1.0) -> QGraphicsPathItem:
		child = QGraphicsPathItem(path, self.item)
		child.setBrush(brush)
		child.setPen(pen if pen is not None else QPen(Qt.PenStyle.NoPen))
		child.setZValue(z)
		if z < 0:
			child.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, True)
		child.setOpacity(opacity)
		child.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		child.setAcceptHoverEvents(False)
		if pos is not None:
			child.setPos(pos)
		self.children.append(child)
		return child

	def _ink(self) -> QColor:
		item = self.item
		brush = item.brush()
		if brush.style() != Qt.BrushStyle.NoBrush:
			return brush.color()
		return item.pen().color()

	def rebuild(self) -> None:
		self.clear()
		_layers.discard(self)
		effect, item = self.effect, self.item
		if effect is None or not isValid(item) or item.path().isEmpty():
			return
		path = item.path()
		h = path.boundingRect().height()
		if h <= 0:
			return
		light = self._light()
		if effect.usesSun:
			_layers.add(self)
			_ensureTimer()
		getattr(self, f'_build_{effect.style}')(path, h, light)
		self._built = (round(light.azimuth), round(light.altitude))

	def _build_shadow(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		effect = self.effect
		colour = _colour(effect.color, QColor(0, 0, 0))
		soft = effect.softness * h
		each = 0.55 * effect.strength / SHADOW_LAYERS * 1.6
		offset = self._offset(light, h)
		for k in range(SHADOW_LAYERS):
			layer = QColor(colour)
			layer.setAlphaF(min(1.0, each))
			pen = None
			if k:
				pen = QPen(layer, 2 * soft * k / (SHADOW_LAYERS - 1))
				pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
			self._child(path, QBrush(layer), pen, -1.0, offset, light.strength)

	def _offset(self, light: lightlib.Light, h: float) -> QPointF:
		dx, dy = self._lean(light)
		reach = self.effect.depth * h
		return QPointF(dx * reach, dy * reach)

	def _toward(self, light: lightlib.Light, h: float) -> QPointF:
		"""A step of the effect's depth toward the light, on the screen."""
		dx, dy = _unit(*self._lean(light))
		d = self.effect.depth * h
		return QPointF(-dx * d, -dy * d)

	def _build_emboss(self, path: QPainterPath, h: float, light: lightlib.Light, pressed: bool = False) -> None:
		effect = self.effect
		toward = self._toward(light, h)
		if pressed:
			toward = QPointF(-toward.x(), -toward.y())
		bright = QColor(255, 255, 255)
		bright.setAlphaF(0.55 * effect.strength)
		dark = _colour(effect.color, QColor(0, 0, 0))
		dark.setAlphaF(min(1.0, 0.5 * effect.strength))
		self._child(path, QBrush(bright), z=-1.0, pos=toward, opacity=light.strength or 1.0)
		self._child(path, QBrush(dark), z=-1.0, pos=QPointF(-toward.x(), -toward.y()), opacity=light.strength or 1.0)

	def _build_deboss(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		self._build_emboss(path, h, light, pressed=True)

	def _build_bevel(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		effect = self.effect
		toward = self._toward(light, h)
		lit = path.subtracted(path.translated(-toward.x(), -toward.y()))
		shade = path.subtracted(path.translated(toward.x(), toward.y()))
		bright = QColor(255, 255, 255)
		bright.setAlphaF(0.6 * effect.strength)
		dark = _colour(effect.color, QColor(0, 0, 0))
		dark.setAlphaF(min(1.0, 0.45 * effect.strength))
		self._child(lit, QBrush(bright), z=0.1, opacity=light.strength or 1.0)
		self._child(shade, QBrush(dark), z=0.1, opacity=light.strength or 1.0)

	def _build_extrude(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		effect = self.effect
		away = self._toward(light, h)
		away = QPointF(-away.x(), -away.y())
		swept = QPainterPath(path)
		for k in range(1, EXTRUDE_STEPS + 1):
			swept = swept.united(path.translated(away.x() * k / EXTRUDE_STEPS, away.y() * k / EXTRUDE_STEPS))
		side = _colour(effect.color, self._ink().darker(220))
		side.setAlphaF(side.alphaF() * effect.strength)
		self._child(swept, QBrush(side), z=-1.0)

	def _build_goo(self, path: QPainterPath, h: float, light: lightlib.Light) -> None:
		r = self.effect.depth * h
		stroker = QPainterPathStroker()
		stroker.setWidth(2 * r)
		stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
		stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
		grown = path.united(stroker.createStroke(path))
		closed = grown.subtracted(stroker.createStroke(grown))
		if not closed.isEmpty():
			self._child(closed.united(path), QBrush(self.item.brush() if self.item.brush().style() != Qt.BrushStyle.NoBrush else QBrush(self._ink())), z=0.05)

	# -- following the light --

	def refresh(self) -> None:
		"""The light has moved (a minute went by): a shadow shifts its children, any other look is rebuilt once the
		light has turned enough to see."""
		effect, item = self.effect, self.item
		if effect is None or not isValid(item):
			return
		light = self._light()
		if effect.style == 'shadow':
			h = item.path().boundingRect().height()
			offset = self._offset(light, h)
			for child in self.children:
				if isValid(child):
					child.setPos(offset)
					child.setOpacity(light.strength)
			return
		if self._built is None or math.hypot(light.azimuth - self._built[0], light.altitude - self._built[1]) >= TURN_DEGREES:
			self.rebuild()
