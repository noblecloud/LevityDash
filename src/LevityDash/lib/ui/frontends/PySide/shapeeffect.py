"""`effect` on anything that is drawn: the text effects (`text-effect`, `texteffect.py`) on a shape instead of letters.

A text effect only ever needs three things from its item: an outline (`path()`), one ink and one size every share is of.
A `ShapeEffect` is that item for a shape. Give it the shape's silhouette, its colour and its thickness, and the very same
layer that dresses letters (`TextEffectLayer`: shadow, emboss, bevel, extrude, goo, and the looks cloud, water, neon...)
dresses the shape: one path for both, no copy of any effect per item.

**Things that move.** A gauge arc or a bar changes with its value, and some looks take seconds to make. So the picture is
never made for the value: the shape is dressed whole (the full track) and the value only *reveals* it, by moving a clip
(`setReveal`). The picture is made again only when what it is made from changes: the colour, the light, the size.

Until the first picture lands (and for an effect that fails), the plain shape shows in its ink, clipped the same way.
"""
from __future__ import annotations

import math

from typing import Optional

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPainterPathStroker, QPen, QTransform, Qt
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem
from shiboken6 import isValid

from LevityDash.lib.ui.frontends.PySide import itemLifetime

__all__ = ['ShapeEffect', 'stroked', 'revealRegion']


def stroked(path: QPainterPath, width: float, cap: Qt.PenCapStyle = Qt.PenCapStyle.FlatCap, join: Qt.PenJoinStyle = Qt.PenJoinStyle.RoundJoin) -> QPainterPath:
	"""The area a pen of `width` covers along `path`: the silhouette of a stroked line, a bar or an arc."""
	stroker = QPainterPathStroker()
	stroker.setWidth(max(width, 1e-3))
	stroker.setCapStyle(cap)
	stroker.setJoinStyle(join)
	return stroker.createStroke(path)


def revealRegion(upTo: QPainterPath, width: float, reach: float, start: Optional[QPointF] = None) -> QPainterPath:
	"""Where a picture of a stroked line shows while the line is only drawn `upTo` (the part of the line's path from its start to the
	value). The cut at the value is square across the stroke; the sides and the start keep `reach` for the effect's glow and shadow."""
	region = stroked(upTo, width + 2 * reach, Qt.PenCapStyle.FlatCap)
	if start is not None:
		disc = QPainterPath()
		r = width / 2 + reach
		disc.addEllipse(start, r, r)
		# only the half behind the start: a whole disc would show the line up to its radius whatever the value, and a fat bar is short
		ahead = upTo.pointAtPercent(min(0.01, 1.0))
		angle = math.degrees(math.atan2(ahead.y() - start.y(), ahead.x() - start.x())) if ahead != start else 0.0
		behind = QPainterPath()
		behind.addRect(-r - 1, -r - 1, r + 1, 2 * r + 2)
		move = QTransform()
		move.translate(start.x(), start.y())
		move.rotate(angle)
		region = region.united(disc.intersected(move.map(behind)))
	return region


class _Item(QGraphicsPathItem):
	"""The item a `TextEffectLayer` dresses. It stands where a `Text` stands: it has an outline and one ink, and while a picture
	of an effect is up it paints nothing itself."""

	#: What every share (`depth: 0.06`) is of, in the outline's own units.
	effectUnit: Optional[float] = None
	isIcon = True
	_lookInk = False
	_gooInk = False
	_effectInk = None

	def __init__(self, parent):
		super().__init__(parent)
		self._ink = QColor(Qt.GlobalColor.white)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setPen(QPen(Qt.PenStyle.NoPen))
		self._applyInk()

	def _applyInk(self) -> None:
		covered = self._lookInk or self._gooInk
		self._effectInk = QColor(self._ink) if covered else None
		self.setBrush(QBrush(Qt.BrushStyle.NoBrush) if covered else QBrush(self._ink))


class ShapeEffect:
	"""One shape's effect. Owned by whatever draws the shape (a bar, a gauge, a graph); it adds two items under `parent`: a clip
	(the reveal) and the dressed shape inside it, and never touches how the owner draws anything else."""

	def __init__(self, parent: QGraphicsItem, z: float = 0.0):
		self.clip = QGraphicsPathItem(parent)
		self.clip.setPen(QPen(Qt.PenStyle.NoPen))
		self.clip.setBrush(QBrush(Qt.BrushStyle.NoBrush))
		self.clip.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, True)
		self.clip.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.clip.setZValue(z)
		self.item = _Item(self.clip)
		from LevityDash.lib.ui.frontends.PySide.texteffect import TextEffectLayer
		self._layerType = TextEffectLayer
		self.layers: tuple = ()
		self._effects: tuple = ()
		self._made: Optional[tuple] = None
		self._noClip = QPainterPath()

	# -- what is dressed --

	def set(self, effects, path: QPainterPath, ink: QColor, unit: float) -> None:
		"""Dress `path` (the whole shape, in the parent's coordinates) in `effects` (what `text_effect.parseAll` made; a tuple stacks
		them), its ink `ink` and its thickness `unit`. Nothing is redone when nothing changed."""
		effects = tuple(effects or ())
		made = (effects, path, ink.rgba(), round(unit, 2))
		if made == self._made:
			return
		item = self.item
		inkChanged = self._made is None or self._made[2] != made[2]
		self._made = made
		item._ink = QColor(ink)
		item.effectUnit = unit
		item.setPath(path)
		item._applyInk()
		self._sync(effects, force=effects != self._effects)
		self._effects = effects
		self.fit()
		if inkChanged and not self._asEffectsChanged(effects):
			from LevityDash.lib.ui.frontends.PySide import lookpicture
			for layer in self.layers:
				lookpicture.inkChanged(layer)

	def fit(self) -> None:
		"""While a new picture is made, the one up (made for the shape's old size) is stretched to the new outline, so a shape that was
		resized never shows a picture of the wrong size, which a look that takes seconds to make would leave up."""
		new = self.item.path().boundingRect()
		for layer in self.layers:
			picture, made = layer.__dict__.get('_lookItem'), layer.__dict__.get('_lookMadeFor')
			if picture is None or made is None or not isValid(picture):
				continue
			old, pos = made
			if old.width() <= 0 or old.height() <= 0 or new.width() <= 0 or new.height() <= 0:
				continue
			sx, sy = new.width() / old.width(), new.height() / old.height()
			picture.setTransform(QTransform.fromScale(sx, sy))
			picture.setPos(QPointF(new.left() + sx * (pos.x() - old.left()), new.top() + sy * (pos.y() - old.top())))

	def _asEffectsChanged(self, effects) -> bool:
		return False

	def _sync(self, effects: tuple, force: bool) -> None:
		layers = list(self.layers)
		while len(layers) > len(effects):
			layers.pop().set(None)
		while len(layers) < len(effects):
			layers.append(self._layerType(self.item))
		self.layers = tuple(layers)
		for layer, effect in zip(layers, effects):
			layer.stack = effects
			layer.set(effect)

	def setReveal(self, region: Optional[QPainterPath]) -> None:
		"""Show only `region` of the dressed shape (None: all of it). Cheap: nothing is remade."""
		clipping = region is not None
		if region is None:
			# Everything shows, so nothing is clipped. The clip item's bounds still count as part of the card (a Quick board captures the
			# card at the size of its children's bounds), so they stay close to the shape: its own bounds plus the effect's reach.
			reach = (self.item.effectUnit or 0.0) * 1.5
			region = QPainterPath()
			region.addRect(QRectF(self.item.path().boundingRect()).adjusted(-reach, -reach, reach, reach))
		if bool(self.clip.flags() & QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape) != clipping:
			self.clip.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, clipping)
		self.clip.setPath(region)

	def setVisible(self, shown: bool) -> None:
		self.clip.setVisible(shown)

	def clear(self) -> None:
		for layer in self.layers:
			layer.set(None)
		self.layers = ()
		self._effects = ()
		self._made = None

	def dispose(self) -> None:
		self.clear()
		if isValid(self.clip):
			itemLifetime.dispose(self.clip)
