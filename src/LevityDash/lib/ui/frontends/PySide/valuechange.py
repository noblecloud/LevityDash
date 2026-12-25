"""Draws a label's `change-animation` (`lib/ui/value_change.py` holds the styles and parsing).

The text item itself never paints differently. The outgoing text is a child path item (a "ghost") holding the old
outline at its old place; the incoming text is the item as it already is, moved or turned with a `QGraphicsTransform`
and faded with its opacity. `roll` goes one step further: it swaps the item's outline for the characters that did
not change and rolls each changed one in a clipped column of its own. So nothing here adds a Python `paint()` to the
hundreds of text items a dashboard has, and an item that never changes value costs nothing. While a change runs,
each frame sets a few opacities and offsets, and Qt repaints only the small regions involved.

An animation starts from `Text.updateTransform`, once the new outline has its final place, so every effect can map
the old outline (kept with the transform it was shown with) into the item's new frame once, at the start.

`LEVITY_CHANGE_ANIMATION=0` in the environment turns every change animation off, for an A/B on a slow display.
"""
from __future__ import annotations

import math
import os
import re
import time
from typing import NamedTuple, Optional

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QFont, QPainterPath, QPen, QTransform, QVector3D, Qt
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem, QGraphicsRotation, QGraphicsTransform
from shiboken6 import isValid

from LevityDash.lib.ui import Color
from LevityDash.lib.ui.value_change import ChangeSpec, deltaText, direction, number

__all__ = ('ChangeAnimator', 'Before', 'enabled', 'glyphs')

#: How far a slide travels, as a share of the text's height.
SLIDE_TRAVEL = 0.5
#: How bright a flash or tint starts (the opacity of the coloured copy over the new text).
FLASH_PEAK = 0.85
#: The size the new text of a `pop` starts at.
POP_FROM = 0.8
#: How much later each changed column of a `roll` starts than the one to its right, as a share of the duration,
#: and the most all of them may add up to.
ROLL_STAGGER, ROLL_STAGGER_MAX = 0.07, 0.3


def enabled() -> bool:
	return os.environ.get('LEVITY_CHANGE_ANIMATION', '1').strip().lower() not in ('0', 'false', 'no', 'off')


def _motionCurve() -> QEasingCurve:
	"""The theme's `motion` curve (`lib/ui/motion.py`, `smooth` or `spring`), an ease out where there is none."""
	try:
		from LevityDash.lib.ui import motion
		return motion.curve()
	except Exception:
		return QEasingCurve(QEasingCurve.Type.OutCubic)


def _smooth(t: float) -> float:
	return t * t * (3 - 2 * t)


def _clamp(t: float) -> float:
	return 0.0 if t < 0 else 1.0 if t > 1 else t


class Before(NamedTuple):
	"""What the text looked like before the new value was built."""
	path: QPainterPath
	transform: QTransform
	brush: QBrush
	pen: QPen
	text: str


class Glyph(NamedTuple):
	rect: QRectF
	path: QPainterPath


#: How much of the narrower contour a neighbour may overlap before the two count as one glyph, tried in order.
OVERLAPS = (0.25, 0.5, 0.75, 0.95)


def glyphs(path: QPainterPath, expected: Optional[int] = None) -> list[Glyph]:
	"""The outline split into one path per drawn character, left to right.

	A text outline is a list of contours. Contours whose horizontal extents overlap by more than a quarter of the
	narrower one belong to one glyph (the hole of an 8, the dot of an i, the parts of a %); glyphs side by side
	barely overlap, if at all. A space draws nothing, so it has no glyph.

	Tight tracking or a wide round font can push a narrow glyph (a point, a small decimal) under its neighbour by
	more than a quarter. When `expected` (how many characters the text has) is given and the split gives fewer, the
	overlap needed to merge is raised step by step until the count fits, so the point stays its own glyph.
	"""
	subs = _contours(path)
	pieces = sorted(((p.boundingRect(), p) for p in subs if not p.isEmpty()), key=lambda rp: rp[0].left())
	first = _cluster(pieces, OVERLAPS[0], path.fillRule())
	if expected is None or len(first) >= expected:
		return first
	for limit in OVERLAPS[1:]:
		found = _cluster(pieces, limit, path.fillRule())
		if len(found) == expected:
			return found
		if len(found) > expected:
			break
	return first


def _contours(path: QPainterPath) -> list[QPainterPath]:
	subs: list[QPainterPath] = []
	current = None
	types = QPainterPath.ElementType
	i, n = 0, path.elementCount()
	while i < n:
		e = path.elementAt(i)
		if e.type == types.MoveToElement:
			current = QPainterPath()
			current.setFillRule(path.fillRule())
			current.moveTo(e.x, e.y)
			subs.append(current)
			i += 1
		elif e.type == types.LineToElement and current is not None:
			current.lineTo(e.x, e.y)
			i += 1
		elif e.type == types.CurveToElement and current is not None and i + 2 < n:
			c2, end = path.elementAt(i + 1), path.elementAt(i + 2)
			current.cubicTo(e.x, e.y, c2.x, c2.y, end.x, end.y)
			i += 3
		else:
			i += 1
	return subs


def _cluster(pieces, limit: float, fillRule) -> list[Glyph]:
	clusters: list[list] = []
	for rect, piece in pieces:
		if clusters:
			last = clusters[-1]
			overlap = last[0].right() - rect.left()
			if overlap > limit * min(rect.width(), last[0].width()):
				last[0] = last[0].united(rect)
				last[1].addPath(piece)
				continue
		merged = QPainterPath()
		merged.setFillRule(fillRule)
		merged.addPath(piece)
		clusters.append([QRectF(rect), merged])
	return [Glyph(rect, p) for rect, p in clusters]


class _Shift(QGraphicsTransform):
	"""A vertical offset in the parent's pixels, applied after the item's own transform."""

	def __init__(self):
		super().__init__()
		self.dy = 0.0

	def applyTo(self, matrix):
		matrix.translate(0, self.dy)

	def setOffset(self, dy: float):
		if dy != self.dy:
			self.dy = dy
			self.update()


class _Scale(QGraphicsTransform):
	"""A uniform scale about a point in the parent's coordinates, applied after the item's own transform."""

	def __init__(self, centre: QPointF):
		super().__init__()
		self.centre = centre
		self.factor = 1.0

	def applyTo(self, matrix):
		x, y = self.centre.x(), self.centre.y()
		matrix.translate(x, y, 0)
		matrix.scale(self.factor, self.factor, 1)
		matrix.translate(-x, -y, 0)

	def setFactor(self, factor: float):
		if factor != self.factor:
			self.factor = factor
			self.update()


def _child(parent, path: QPainterPath, brush: QBrush, pen: QPen) -> QGraphicsPathItem:
	child = QGraphicsPathItem(path, parent)
	child.setBrush(brush)
	child.setPen(pen)
	child.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
	child.setAcceptHoverEvents(False)
	return child


def _drop(item):
	if item is not None and isValid(item):
		item.setParentItem(None)
		if (scene := item.scene()) is not None:
			scene.removeItem(item)


class _Effect:
	"""One running change. `begin` builds what it needs, `frame(t)` (t from 0 to 1) moves it, `end` puts the item
	back exactly as built."""

	def __init__(self, item, before: Before, text: str, spec: ChangeSpec):
		self.item, self.before, self.text, self.spec = item, before, text, spec
		self.opacity = item.opacity()
		self.sign = -1 if direction(before.text, text) < 0 else 1
		self.children: list = []

	def oldToNew(self) -> QTransform:
		"""Maps the old outline's coordinates to the item's present ones."""
		inverse, ok = self.item.transform().inverted()
		return self.before.transform * (inverse if ok else QTransform())

	def centre(self) -> QPointF:
		return self.item.transform().map(self.item.path().boundingRect().center())

	def ghost(self, path=None, transform=None, brush=None, pen=None, ownOpacity=True) -> QGraphicsPathItem:
		before = self.before
		child = _child(self.item, before.path if path is None else path, before.brush if brush is None else brush,
		               before.pen if pen is None else pen)
		if transform is not None:
			child.setTransform(transform)
		if ownOpacity:
			# the item fades in while its ghost fades out: the ghost must not take the item's opacity
			child.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresParentOpacity, True)
		self.children.append(child)
		return child

	def begin(self):
		pass

	def frame(self, t: float):
		pass

	def end(self):
		item = self.item
		for child in self.children:
			_drop(child)
		self.children = []
		if isValid(item):
			if item.transformations():
				item.setTransformations([])
			if item.opacity() != self.opacity:
				item.setOpacity(self.opacity)


class _Fade(_Effect):
	def begin(self):
		self.old = self.ghost(transform=self.oldToNew())

	def frame(self, t):
		k = _smooth(t)
		self.item.setOpacity(self.opacity * k)
		self.old.setOpacity(self.opacity * (1.0 - k))


class _Slide(_Effect):
	def begin(self):
		before = self.before
		height = before.path.boundingRect().height() * abs(before.transform.m22() or 1.0)
		# y grows downward: a rising number arrives from below and leaves upward
		self.travel = self.sign * height * SLIDE_TRAVEL
		self.curve = _motionCurve()
		self.shift = _Shift()
		self.item.setTransformations([self.shift])
		self.old = self.ghost()

	def frame(self, t):
		item, before = self.item, self.before
		p = self.curve.valueForProgress(t)
		self.shift.setOffset(self.travel * (1.0 - p))
		item.setOpacity(self.opacity * min(1.0, t * 2.0))
		self.old.setOpacity(self.opacity * max(0.0, 1.0 - t * 2.0))
		inverse, ok = item.transform().inverted()
		offset = -self.travel * p - self.shift.dy
		self.old.setTransform(before.transform * QTransform.fromTranslate(0, offset) * (inverse if ok else QTransform()))


class _Flash(_Effect):
	def colour(self) -> QColor:
		return Color.role('accent').QColor

	def begin(self):
		glow = self.ghost(path=self.item.path(), brush=QBrush(self.colour()), pen=QPen(Qt.PenStyle.NoPen), ownOpacity=False)
		glow.setZValue(1)
		self.glow = glow

	def frame(self, t):
		self.glow.setOpacity(FLASH_PEAK * (1.0 - t) ** 2)


class _Tint(_Flash):
	def colour(self) -> QColor:
		token = {1: 'good', -1: 'bad'}[self.sign] if direction(self.before.text, self.text) else 'accent'
		return Color.role(token).QColor


class _Pop(_Effect):
	def begin(self):
		self.curve = _motionCurve()
		self.scale = _Scale(self.centre())
		self.item.setTransformations([self.scale])
		self.old = self.ghost(transform=self.oldToNew())

	def frame(self, t):
		factor = POP_FROM + (1.0 - POP_FROM) * self.curve.valueForProgress(t)
		self.scale.setFactor(factor)
		self.item.setOpacity(self.opacity * min(1.0, t * 2.5))
		self.old.setOpacity(self.opacity * max(0.0, 1.0 - t * 3.0))
		# the old text is a child, so it takes the item's scale: undo it, it stays its size while it fades
		own = self.item.transform()
		inverse, ok = own.inverted()
		c = self.scale.centre
		unscale = QTransform.fromTranslate(-c.x(), -c.y()) * QTransform.fromScale(1 / factor, 1 / factor) * QTransform.fromTranslate(c.x(), c.y())
		self.old.setTransform(self.before.transform * unscale * (inverse if ok else QTransform()))


class _Flip(_Effect):
	def begin(self):
		self.turn = QGraphicsRotation()
		self.turn.setAxis(Qt.Axis.XAxis)
		centre = self.centre()
		self.turn.setOrigin(QVector3D(centre.x(), centre.y(), 0))
		self.item.setTransformations([self.turn])
		self.old = self.ghost(transform=self.oldToNew())
		self.fold = QEasingCurve(QEasingCurve.Type.InQuad)
		self.land = _motionCurve()

	def frame(self, t):
		# the first half folds the old text away from the viewer, the second folds the new one down into place
		if t < 0.5:
			self.turn.setAngle(-90.0 * self.fold.valueForProgress(t * 2))
			self.item.setOpacity(0.0)
			self.old.setOpacity(self.opacity)
		else:
			self.turn.setAngle(90.0 * (1.0 - self.land.valueForProgress((t - 0.5) * 2)))
			self.item.setOpacity(self.opacity)
			self.old.setOpacity(0.0)


class _Roll(_Effect):
	"""An odometer: the characters that changed roll in their own clipped columns; the rest stay still."""

	def begin(self):
		item, before = self.item, self.before
		self.full = QPainterPath(item.path())
		mapping = self.oldToNew()
		oldChars = [c for c in before.text if not c.isspace()]
		newChars = [c for c in self.text if not c.isspace()]
		old, new = glyphs(before.path, len(oldChars)), glyphs(self.full, len(newChars))
		if len(old) == len(oldChars) and len(new) == len(newChars):
			pairs = self._pairs(old, oldChars, new, newChars)
		else:
			# the outline does not split into one shape per character: roll it whole
			pairs = [(Glyph(before.path.boundingRect(), before.path), Glyph(self.full.boundingRect(), self.full))]
		static = QPainterPath()
		static.setFillRule(self.full.fillRule())
		moving = []
		for o, n in pairs:
			if isinstance(o, str):  # unchanged character: its new glyph stays in the outline
				static.addPath(n.path)
			else:
				moving.append((o, n))
		if not moving:
			self.columns = []
			return
		rects = [mapping.mapRect(o.rect) for o, _ in moving if o is not None] + [n.rect for _, n in moving if n is not None]
		band = QRectF(rects[0])
		for rect in rects[1:]:
			band = band.united(rect)
		pad = band.height() * 0.12
		top, height = band.top() - pad, band.height() + 2 * pad
		self.travel = height * self.sign
		self.curve = _motionCurve()
		self.columns = []
		count = len(moving)
		stagger = min(ROLL_STAGGER, ROLL_STAGGER_MAX / max(1, count - 1)) if count > 1 else 0.0
		for index, (o, n) in enumerate(moving):
			span = QRectF(n.rect) if n is not None else QRectF()
			if o is not None:
				span = span.united(mapping.mapRect(o.rect)) if not span.isNull() else mapping.mapRect(o.rect)
			grow = span.width() * 0.1
			clip = QGraphicsRectItem(QRectF(span.left() - grow, top, span.width() + 2 * grow, height), item)
			clip.setPen(QPen(Qt.PenStyle.NoPen))
			clip.setBrush(QBrush(Qt.BrushStyle.NoBrush))
			clip.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, True)
			clip.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
			self.children.append(clip)
			outgoing = incoming = None
			if o is not None:
				outgoing = _child(clip, o.path, before.brush, before.pen)
				outgoing.setTransform(mapping)
			if n is not None:
				incoming = _child(clip, n.path, item.brush(), item.pen())
			# the rightmost changed character (the smallest place) moves first
			delay = (count - 1 - index) * stagger
			self.columns.append((delay, outgoing, incoming))
		self.stagger = stagger * max(0, count - 1)
		item.setPath(static)

	@staticmethod
	def _pairs(old, oldChars, new, newChars):
		"""Right-aligned pairs, so 9 to 10 keeps the units column: a character that did not change gives the string
		itself (its new glyph stays put), a changed one gives the old and new glyph, either `None` where the other
		text is shorter."""
		size = max(len(old), len(new))
		po, pn = size - len(old), size - len(new)
		pairs = []
		for i in range(size):
			o = old[i - po] if i >= po else None
			n = new[i - pn] if i >= pn else None
			co = oldChars[i - po] if i >= po else None
			cn = newChars[i - pn] if i >= pn else None
			if o is not None and n is not None and co == cn:
				pairs.append((co, n))
			else:
				pairs.append((o, n))
		return pairs

	def frame(self, t):
		span = 1.0 - self.stagger
		for delay, outgoing, incoming in self.columns:
			local = _clamp((t - delay) / span) if span > 0 else 1.0
			p = self.curve.valueForProgress(local)
			if outgoing is not None:
				outgoing.setPos(0, -self.travel * p)
			if incoming is not None:
				incoming.setPos(0, self.travel * (1.0 - p))

	def end(self):
		item = self.item
		super().end()
		if isValid(item) and getattr(self, 'full', None) is not None:
			item.setPath(self.full)


class _ShiftX(QGraphicsTransform):
	"""A horizontal offset in the parent's pixels, applied after the item's own transform."""

	def __init__(self):
		super().__init__()
		self.dx = 0.0

	def applyTo(self, matrix):
		matrix.translate(self.dx, 0)

	def setOffset(self, dx: float):
		if dx != self.dx:
			self.dx = dx
			self.update()


class _Stretch(QGraphicsTransform):
	"""A vertical scale about a point, then a vertical offset, in the parent's pixels."""

	def __init__(self, centre: QPointF):
		super().__init__()
		self.centre = centre
		self.sy, self.dy = 1.0, 0.0

	def applyTo(self, matrix):
		matrix.translate(0, self.dy)
		matrix.translate(self.centre.x(), self.centre.y(), 0)
		matrix.scale(1, self.sy, 1)
		matrix.translate(-self.centre.x(), -self.centre.y(), 0)

	def set(self, sy: float, dy: float):
		if sy != self.sy or dy != self.dy:
			self.sy, self.dy = sy, dy
			self.update()

	def transform(self, sy: float = None, dy: float = None) -> QTransform:
		"""The same map as a `QTransform` (the item's own, or the given scale and offset)."""
		t = QTransform()
		t.translate(0, self.dy if dy is None else dy)
		t.translate(self.centre.x(), self.centre.y())
		t.scale(1, self.sy if sy is None else sy)
		t.translate(-self.centre.x(), -self.centre.y())
		return t


#: `glow`: halo layers as (stroke width, opacity at the peak), the width as a share of the text's height. The widest
#: is faintest and swells last, so the halo seems to spread.
GLOW_LAYERS = ((0.09, 0.30), (0.17, 0.18), (0.27, 0.10))
#: `shake`: swings and how far, as a share of the text's height.
SHAKE_SWINGS, SHAKE_AMPLITUDE = 3.5, 0.08
#: `delta`: the badge's digit height as a share of the text's, and how far it floats, as a share of its own height.
DELTA_SCALE, DELTA_RISE = 0.4, 0.9
#: `blur`: the stretch the text starts or ends at, how far the new text starts below its place (share of height),
#: and the spacing of the faint copies.
BLUR_STRETCH, BLUR_RISE, BLUR_STEP = 0.15, 0.1, 0.05


class _Glow(_Effect):
	"""A halo of stacked wide strokes of the new outline behind the text; no graphics effect."""

	def begin(self):
		item = self.item
		scale = abs(item.transform().m11()) or 1.0
		height = item.path().boundingRect().height() * abs(item.transform().m22() or 1.0)
		colour = Color.role('accent').QColor
		self.layers = []
		for width, peak in GLOW_LAYERS:
			pen = QPen(colour, max(2.0, width * height) / scale)
			pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
			pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			layer = self.ghost(path=item.path(), brush=QBrush(Qt.BrushStyle.NoBrush), pen=pen, ownOpacity=False)
			layer.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, True)
			self.layers.append((layer, peak))

	def frame(self, t):
		for index, (layer, peak) in enumerate(self.layers):
			local = _clamp((t - 0.06 * index) / (1.0 - 0.06 * index))
			# swell over the first third, fade over the rest
			level = _smooth(local / 0.34) if local < 0.34 else (1.0 - _smooth((local - 0.34) / 0.66))
			layer.setOpacity(peak * level)


class _Shake(_Effect):
	"""The new text shows at once and shakes sideways, a damped sine."""

	def begin(self):
		self.shift = _ShiftX()
		self.item.setTransformations([self.shift])
		self.amplitude = self.item.path().boundingRect().height() * abs(self.item.transform().m22() or 1.0) * SHAKE_AMPLITUDE

	def frame(self, t):
		self.shift.setOffset(self.amplitude * math.exp(-3.0 * t) * math.sin(2 * math.pi * SHAKE_SWINGS * t))


class _Delta(_Effect):
	"""A small badge with the difference floats up from the text's top right corner and fades."""

	def begin(self):
		item = self.item
		self.label = deltaText(self.before.text, self.text)
		token = 'good' if direction(self.before.text, self.text) > 0 else 'bad'
		font = QFont(item.font())
		reference = QPainterPath()
		reference.addText(0, 0, font, '0')
		ink = item.path().boundingRect()
		path = QPainterPath()
		path.addText(0, 0, font, self.label)
		scale = DELTA_SCALE * ink.height() / (reference.boundingRect().height() or 1.0)
		path = QTransform.fromScale(scale, scale).map(path)
		rect = path.boundingRect()
		gap = rect.height() * 0.25
		# the badge's right edge on the text's, its bottom just above the text's top
		path.translate(ink.right() - rect.right(), ink.top() - gap - rect.bottom())
		self.rise = rect.height() * DELTA_RISE
		# the badge floats above the text, outside the card a value usually fills and clips to: it lives in the
		# scene itself, over everything, in scene pixels
		toScene = item.sceneTransform()
		path = toScene.map(path)
		self.rise *= abs(toScene.m22()) or 1.0
		badge = QGraphicsPathItem(path)
		badge.setBrush(QBrush(Color.role(token).QColor))
		badge.setPen(QPen(Qt.PenStyle.NoPen))
		badge.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		badge.setAcceptHoverEvents(False)
		badge.setZValue(1e6)
		if (scene := item.scene()) is not None:
			scene.addItem(badge)
		self.children.append(badge)
		self.badge = badge

	def frame(self, t):
		self.badge.setPos(0, -self.rise * (1.0 - (1.0 - t) ** 2))
		self.badge.setOpacity(min(1.0, t / 0.15) * (1.0 - _smooth(_clamp((t - 0.55) / 0.45))))


class _Blur(_Effect):
	"""A numeric-text swap: the old text fades out stretching, the new one fades in from a stretch and settles
	upward. Faint offset copies (two a text) stand in for motion blur while it moves fastest."""

	def begin(self):
		item, before = self.item, self.before
		self.curve = _motionCurve()
		self.tr = _Stretch(self.centre())
		item.setTransformations([self.tr])
		height = item.path().boundingRect().height() * abs(item.transform().m22() or 1.0)
		self.height, self.step = height, height * BLUR_STEP
		self.old = self.ghost()
		self.oldCopies = [self.ghost() for _ in (0, 1)]
		self.newCopies = []
		for _ in (0, 1):
			copy = _child(item, item.path(), item.brush(), item.pen())
			self.children.append(copy)
			self.newCopies.append(copy)

	def frame(self, t):
		item, before = self.item, self.before
		p = self.curve.valueForProgress(t)
		sy, dy = 1.0 + BLUR_STRETCH * (1.0 - p), self.height * BLUR_RISE * (1.0 - p)
		self.tr.set(sy, dy)
		item.setOpacity(self.opacity * _smooth(_clamp((t - 0.1) / 0.6)))
		oldOpacity = self.opacity * (1.0 - _smooth(_clamp(t / 0.6)))
		self.old.setOpacity(oldOpacity)
		inverse, ok = item.transform().inverted()
		inverse = inverse if ok else QTransform()
		undo, _ = self.tr.transform().inverted()
		stretched = QTransform()
		stretched.translate(self.tr.centre.x(), self.tr.centre.y())
		stretched.scale(1, 1.0 + BLUR_STRETCH * _smooth(t))
		stretched.translate(-self.tr.centre.x(), -self.tr.centre.y())
		base = before.transform * stretched
		self.old.setTransform(base * undo * inverse)
		# motion blur: the old text smears while it leaves (first 40%), the new one trails while it arrives
		leaving = _clamp(1.0 - t / 0.4)
		for copy, k in zip(self.oldCopies, (-1, 1)):
			copy.setOpacity(oldOpacity * 0.3 * leaving)
			copy.setTransform(base * QTransform.fromTranslate(0, k * self.step) * undo * inverse)
		arriving = _clamp(1.0 - p / 0.6)
		local = self.step / (abs(item.transform().m22()) or 1.0)
		for copy, k in zip(self.newCopies, (1, 2)):
			copy.setOpacity(0.3 * arriving)
			copy.setPos(0, k * local)
class _Delegating(_Effect):
	"""An effect that may find it cannot draw this change and hands it to another style (`fallback`) instead."""
	fallback = _Fade

	def __init__(self, *args):
		super().__init__(*args)
		self.inner: Optional[_Effect] = None
		self.full: Optional[QPainterPath] = None

	def usable(self) -> bool:
		return True

	def build(self):
		pass

	def begin(self):
		if self.usable():
			self.build()
		else:
			self.inner = self.fallback(self.item, self.before, self.text, self.spec)
			self.inner.begin()

	def frame(self, t: float):
		if self.inner is not None:
			self.inner.frame(t)
		else:
			self.draw(t)

	def draw(self, t: float):
		pass

	def end(self):
		item = self.item
		if self.inner is not None:
			self.inner.end()
			self.inner = None
		super().end()
		if isValid(item) and self.full is not None:
			item.setPath(self.full)

	def root(self) -> QGraphicsRectItem:
		"""One invisible parent for everything this effect adds, so the item has one child while it runs."""
		root = QGraphicsRectItem(QRectF(), self.item)
		root.setPen(QPen(Qt.PenStyle.NoPen))
		root.setBrush(QBrush(Qt.BrushStyle.NoBrush))
		root.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.children.append(root)
		return root

	def hideOutline(self):
		self.full = QPainterPath(self.item.path())
		self.item.setPath(QPainterPath())


def _clipRect(parent) -> QGraphicsRectItem:
	clip = QGraphicsRectItem(QRectF(), parent)
	clip.setPen(QPen(Qt.PenStyle.NoPen))
	clip.setBrush(QBrush(Qt.BrushStyle.NoBrush))
	clip.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, True)
	clip.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
	return clip


class _Wipe(_Delegating):
	"""An edge sweeps left to right: the new text shows behind it, the old text is wiped away by it."""

	def build(self):
		item, before = self.item, self.before
		mapping = self.oldToNew()
		self.hideOutline()
		band = self.full.boundingRect().united(mapping.mapRect(before.path.boundingRect()))
		pad = band.height() * 0.15
		self.band = band.adjusted(-pad, -pad, pad, pad)
		root = self.root()
		self.fresh, self.stale = _clipRect(root), _clipRect(root)
		_child(self.fresh, self.full, item.brush(), item.pen())
		old = _child(self.stale, before.path, before.brush, before.pen)
		old.setTransform(mapping)
		self.draw(0.0)

	def draw(self, t: float):
		band = self.band
		x = band.left() + band.width() * _smooth(t)
		self.fresh.setRect(QRectF(band.left(), band.top(), x - band.left(), band.height()))
		self.stale.setRect(QRectF(x, band.top(), band.right() - x, band.height()))


class _Typewriter(_Delegating):
	"""The new characters appear one at a time, left to right, each with a short fade."""
	fallback = _Wipe
	#: The longest a character may wait for the one before it, in seconds; a long string is spread over the duration.
	STEP = 0.09
	#: How long the old text takes to fade out, and how long each character takes to fade in, as shares of the duration.
	OUT, IN = 0.15, 0.12

	def usable(self) -> bool:
		self.parts = glyphs(self.item.path(), len([c for c in self.text if not c.isspace()]))
		return bool(self.parts) and len(self.parts) == len([c for c in self.text if not c.isspace()])

	def build(self):
		item = self.item
		self.hideOutline()
		root = self.root()
		self.old = _child(root, self.before.path, self.before.brush, self.before.pen)
		self.old.setTransform(self.oldToNew())
		self.letters = []
		for part in self.parts:
			letter = _child(root, part.path, item.brush(), item.pen())
			letter.setOpacity(0.0)
			self.letters.append(letter)
		count = len(self.letters)
		room = 1.0 - self.IN - self.OUT * 0.5
		self.step = min(room / count, self.STEP / max(0.05, self.spec.duration))
		self.start = self.OUT * 0.5
		self.draw(0.0)

	def draw(self, t: float):
		self.old.setOpacity(max(0.0, 1.0 - t / self.OUT))
		for i, letter in enumerate(self.letters):
			k = _clamp((t - self.start - i * self.step) / self.IN)
			if letter.opacity() != k:
				letter.setOpacity(k)


class _Scramble(_Delegating):
	"""A decode: each changed digit or letter shows random ones that settle, left to right, into the new character."""
	fallback = _Fade
	#: Random characters shown per column, and how often the shown one changes.
	VARIANTS, RATE = 6, 20
	#: When the first and the last changed column settle, as shares of the duration.
	FIRST, LAST = 0.3, 0.9
	DIGITS, UPPER = '0123456789', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'

	def usable(self) -> bool:
		self.oldChars = [c for c in self.before.text if not c.isspace()]
		self.newChars = [c for c in self.text if not c.isspace()]
		self.old = glyphs(self.before.path, len(self.oldChars))
		self.new = glyphs(self.item.path(), len(self.newChars))
		return bool(self.new) and len(self.old) == len(self.oldChars) and len(self.new) == len(self.newChars)

	def pool(self, char: str) -> Optional[str]:
		if char.isdigit():
			return self.DIGITS
		if char.isalpha():
			return self.UPPER if char.isupper() else self.UPPER.lower()
		return None

	def build(self):
		import random
		item = self.item
		font = item.font()
		self.hideOutline()
		static = QPainterPath()
		static.setFillRule(self.full.fillRule())
		offset = len(self.newChars) - len(self.oldChars)
		changed = []
		for i, (glyph, char) in enumerate(zip(self.new, self.newChars)):
			j = i - offset
			same = 0 <= j < len(self.oldChars) and self.oldChars[j] == char
			pool = self.pool(char)
			if same or pool is None:
				static.addPath(glyph.path)
			else:
				changed.append((glyph, char, pool))
		root = self.root()
		self.static = _child(root, static, item.brush(), item.pen())
		self.columns = []
		count = len(changed)
		for index, (glyph, char, pool) in enumerate(changed):
			final = _child(root, glyph.path, item.brush(), item.pen())
			final.setVisible(False)
			ref = QPainterPath()
			ref.addText(0, 0, font, char)
			refBox = ref.boundingRect()
			scale = glyph.rect.height() / refBox.height() if refBox.height() > 0 else 1.0
			faces = []
			for ch in random.sample([c for c in pool if c != char], min(self.VARIANTS, len(pool) - 1)):
				raw = QPainterPath()
				raw.addText(0, 0, font, ch)
				box = raw.boundingRect()
				# the real character's scale, centred on its column and standing on its baseline
				fit = QTransform()
				fit.translate(glyph.rect.center().x() - box.center().x() * scale, glyph.rect.bottom() - refBox.bottom() * scale)
				fit.scale(scale, scale)
				face = _child(root, fit.map(raw), item.brush(), item.pen())
				face.setVisible(False)
				faces.append(face)
			settle = self.FIRST + (self.LAST - self.FIRST) * (index + 1) / count
			self.columns.append([settle, final, faces, -1])
		self.draw(0.0)

	def draw(self, t: float):
		step = int(t * self.spec.duration * self.RATE)
		for column in self.columns:
			settle, final, faces, shown = column
			target = -2 if t >= settle or not faces else step % len(faces)
			if target == shown:
				continue
			if 0 <= shown < len(faces):
				faces[shown].setVisible(False)
			if target == -2:
				final.setVisible(True)
			else:
				faces[target].setVisible(True)
			column[3] = target


#: A `slot` strip never holds more than this many digits: a column spins at most once round.
SLOT_MAX_DIGITS = 10
#: The longest a `count` goes between two rebuilds of its text, in seconds (about 30 a second).
COUNT_INTERVAL = 1 / 30
_COUNT_NUMBER = re.compile(r'[-−]?\d[\d,]*(?:\.(\d+))?')


class _Slot(_Roll):
	"""A slot machine: like `roll`, but a changed digit spins through the digits in between before it lands."""

	def _pairs(self, old, oldChars, new, newChars):
		pairs = _Roll._pairs(old, oldChars, new, newChars)
		# remember the characters of each column that moves, in the order `_Roll.begin` keeps them
		size = max(len(old), len(new))
		po, pn = size - len(old), size - len(new)
		chars = []
		for i, pair in enumerate(pairs):
			if not isinstance(pair[0], str):
				chars.append((oldChars[i - po] if i >= po else None, newChars[i - pn] if i >= pn else None))
		self.chars = chars
		return pairs

	def begin(self):
		self.chars = []
		self.strips = []
		super().begin()
		if not getattr(self, 'columns', None) or len(self.chars) != len(self.columns):
			return
		clips = [c for c in self.children if isinstance(c, QGraphicsRectItem)]
		if len(clips) != len(self.columns):
			return
		mapping, kept = self.oldToNew(), []
		pitch = abs(self.travel)
		for (delay, outgoing, incoming), (co, cn), clip in zip(self.columns, self.chars, clips):
			steps = self._steps(co, cn)
			if steps is None or outgoing is None or incoming is None:
				kept.append((delay, outgoing, incoming))
				continue
			strip = self._strip(co, cn, steps, outgoing, incoming, pitch, mapping)
			if strip is None:
				kept.append((delay, outgoing, incoming))
				continue
			_drop(outgoing)
			_drop(incoming)
			child = _child(clip, strip, self.item.brush(), self.item.pen())
			self.strips.append((delay, child, steps))
		self.columns = kept

	def _steps(self, co, cn):
		"""How many digits the strip moves through between the old and the new one, or `None` for a non-digit."""
		if not (co and cn and co.isdecimal() and cn.isdecimal()):
			return None
		a, b = int(co), int(cn)
		n = (b - a) % 10 if self.sign > 0 else (a - b) % 10
		return min(n, SLOT_MAX_DIGITS - 1) or None

	def _strip(self, co, cn, steps, outgoing, incoming, pitch, mapping):
		item = self.item
		font = item.font()
		target = incoming.path().boundingRect()
		probe = QPainterPath()
		probe.addText(0, 0, font, cn)
		ink = probe.boundingRect()
		if ink.height() <= 0 or target.height() <= 0:
			return None
		scale = target.height() / ink.height()
		strip = QPainterPath()
		strip.setFillRule(incoming.path().fillRule())
		a = int(co)
		for k in range(steps + 1):
			y = self.sign * k * pitch
			if k == 0:
				strip.addPath(QTransform.fromTranslate(0, y).map(mapping.map(outgoing.path())))
			elif k == steps:
				strip.addPath(QTransform.fromTranslate(0, y).map(incoming.path()))
			else:
				digit = str((a + self.sign * k) % 10)
				glyph = QPainterPath()
				glyph.addText(0, 0, font, digit)
				b = glyph.boundingRect()
				place = QTransform()
				place.translate(target.center().x() - b.center().x() * scale, target.bottom() - b.bottom() * scale + y)
				place.scale(scale, scale)
				strip.addPath(place.map(glyph))
		return strip

	def frame(self, t):
		super().frame(t)
		span = 1.0 - self.stagger
		for delay, child, steps in self.strips:
			local = _clamp((t - delay) / span) if span > 0 else 1.0
			p = SLOT_EASE.valueForProgress(local)
			child.setPos(0, -self.sign * steps * abs(self.travel) * p)


SLOT_EASE = QEasingCurve(QEasingCurve.Type.OutQuart)


class _Count(_Fade):
	"""A count-up: the number runs from the old value to the new one, in the item's font, drawn as one child path
	that is rebuilt only when the shown string changes (and at most 30 times a second). Text without a number fades."""

	def begin(self):
		old, new = number(self.before.text), number(self.text)
		match = _COUNT_NUMBER.search(self.text)
		target = self.item.path()
		self.counting = old is not None and new is not None and match is not None and not target.isEmpty()
		if not self.counting:
			return super().begin()
		self.old, self.new = old, new
		self.decimals = len(match.group(1) or '')
		self.grouped = ',' in match.group(0)
		self.prefix, self.suffix = self.text[:match.start()], self.text[match.end():]
		self.full = QPainterPath(target)
		self.target = target.boundingRect()
		self.font = self.item.font()
		reference = QPainterPath()
		reference.addText(0, 0, self.font, self.text)
		ink = reference.boundingRect()
		self.scale = self.target.height() / ink.height() if ink.height() > 0 else 1.0
		self.shown = None
		self.stamp = 0.0
		self.curve = QEasingCurve(QEasingCurve.Type.OutCubic)
		self.child = _child(self.item, QPainterPath(), self.item.brush(), self.item.pen())
		self.children.append(self.child)
		self.item.setPath(QPainterPath())

	def shownText(self, value: float) -> str:
		body = f'{value:,.{self.decimals}f}' if self.grouped else f'{value:.{self.decimals}f}'
		return self.prefix + body + self.suffix

	def rebuild(self, text: str):
		path = QPainterPath()
		path.addText(0, 0, self.font, text)
		ink = path.boundingRect()
		place = QTransform()
		place.translate(self.target.right() - ink.right() * self.scale, self.target.bottom() - ink.bottom() * self.scale)
		place.scale(self.scale, self.scale)
		path = place.map(path)
		path.setFillRule(self.full.fillRule())
		self.child.setPath(path)
		self.shown = text

	def frame(self, t):
		if not self.counting:
			return super().frame(t)
		text = self.shownText(self.old + (self.new - self.old) * self.curve.valueForProgress(t))
		now = time.monotonic()
		if text != self.shown and (self.shown is None or t >= 1.0 or now - self.stamp >= COUNT_INTERVAL):
			self.rebuild(text)
			self.stamp = now

	def end(self):
		item = self.item
		super().end()
		if isValid(item) and getattr(self, 'full', None) is not None:
			item.setPath(self.full)


#: `drum`: how far a digit tilts at the edge of the drum, in degrees, and how far the landing overshoots.
DRUM_TILT, DRUM_OVERSHOOT = 70.0, 1.2


class _Drum(_Roll):
	"""A 3D drum: the changed digits roll like `roll`, and each also tilts about its horizontal axis as it turns, so
	the old digit curves away over the top of the drum and the new one curves in, settling with a small overshoot."""

	def begin(self):
		super().begin()
		self.stagger = getattr(self, 'stagger', 0.0)
		self.leave = QEasingCurve(QEasingCurve.Type.InOutCubic)
		self.land = QEasingCurve(QEasingCurve.Type.OutBack)
		self.land.setOvershoot(DRUM_OVERSHOOT)
		self.drums = []
		for delay, outgoing, incoming in self.columns:
			out = None if outgoing is None else (outgoing.transform(), outgoing.path().boundingRect().center())
			if out is not None:
				out = (out[0], out[0].map(out[1]))
			inn = None if incoming is None else incoming.path().boundingRect().center()
			self.drums.append((out, inn))

	@staticmethod
	def tilted(angle: float, centre: QPointF) -> QTransform:
		t = QTransform()
		t.translate(centre.x(), centre.y())
		t.rotate(angle, Qt.Axis.XAxis)
		t.translate(-centre.x(), -centre.y())
		return t

	def frame(self, t):
		span = 1.0 - self.stagger
		for (delay, outgoing, incoming), (out, inn) in zip(self.columns, self.drums):
			local = _clamp((t - delay) / span) if span > 0 else 1.0
			q = self.leave.valueForProgress(local)
			b = self.land.valueForProgress(local)
			if outgoing is not None:
				outgoing.setPos(0, -self.travel * q)
				base, centre = out
				outgoing.setTransform(base * self.tilted(DRUM_TILT * self.sign * q, centre))
				outgoing.setOpacity(1.0 - _smooth(_clamp((q - 0.3) / 0.7)))
			if incoming is not None:
				incoming.setPos(0, self.travel * (1.0 - b))
				incoming.setTransform(self.tilted(-DRUM_TILT * self.sign * (1.0 - b), inn))
				incoming.setOpacity(_smooth(_clamp(local * 2.5)))


class _Crossfade(_Roll):
	"""Only the characters that changed fade, each in its own place and all at once; the rest stay still."""

	def begin(self):
		super().begin()
		self.columns = [(0.0, o, i) for _, o, i in self.columns]
		self.stagger = 0.0

	def frame(self, t):
		k = _smooth(t)
		for _, outgoing, incoming in self.columns:
			if outgoing is not None:
				outgoing.setOpacity(1.0 - k)
			if incoming is not None:
				incoming.setOpacity(k)


#: `stagger`: how much of the duration the starts of the first and last character are spread over, and how far
#: a `slide` or `blur` letter travels (shares of its height) and stretches.
STAGGER_SPREAD, STAGGER_RISE, STAGGER_STRETCH = 0.5, 0.5, 0.15


class _Staggered(_Delegating):
	"""`fade`, `slide` or `blur` run character by character, left to right: the old text leaves at once and each
	new character arrives a little after the one before it."""
	fallback = _Fade
	mode = 'fade'

	def usable(self) -> bool:
		self.parts = glyphs(self.item.path(), len([c for c in self.text if not c.isspace()]))
		return bool(self.parts) and len(self.parts) == len([c for c in self.text if not c.isspace()])

	def build(self):
		item, before = self.item, self.before
		self.hideOutline()
		root = self.root()
		self.old = _child(root, before.path, before.brush, before.pen)
		self.old.setTransform(self.oldToNew())
		self.letters = [_child(root, part.path, item.brush(), item.pen()) for part in self.parts]
		for letter in self.letters:
			letter.setOpacity(0.0)
		self.centres = [part.path.boundingRect().center() for part in self.parts]
		self.height = self.full.boundingRect().height()
		self.curve = _motionCurve()
		count = len(self.letters)
		self.step = STAGGER_SPREAD / max(1, count - 1)
		self.span = 1.0 - (STAGGER_SPREAD if count > 1 else 0.0)
		self.draw(0.0)

	def draw(self, t: float):
		self.old.setOpacity(max(0.0, 1.0 - t / 0.25))
		for i, (letter, centre) in enumerate(zip(self.letters, self.centres)):
			local = _clamp((t - i * self.step) / self.span)
			p = self.curve.valueForProgress(local)
			letter.setOpacity(_smooth(_clamp(local * 2.5)))
			if self.mode == 'fade':
				continue
			shape = QTransform()
			shape.translate(0, self.sign * self.height * STAGGER_RISE * (1.0 - p) * (0.2 if self.mode == 'blur' else 1.0))
			if self.mode == 'blur':
				shape.translate(centre.x(), centre.y())
				shape.scale(1, 1.0 + STAGGER_STRETCH * (1.0 - p))
				shape.translate(-centre.x(), -centre.y())
			letter.setTransform(shape)


class _StaggeredSlide(_Staggered):
	fallback = _Slide
	mode = 'slide'


class _StaggeredBlur(_Staggered):
	fallback = _Blur
	mode = 'blur'


from LevityDash.lib.ui.frontends.PySide.texteffect import CHANGE_LOG, timed as _timed  # noqa: E402


class _Goo(_Effect):
	"""A metaball change. The old and the new outline are drawn as two masks; each frame mixes them, blurs the mix and
	cuts it at a threshold, which is what makes nearby shapes run together into rounded blobs. All frames are made up
	front (a few small `numpy` blurs), so playing them is one pixmap swap per tick."""

	#: Pixels a picture may have, so a huge label stays cheap; it is scaled up smoothly past that.
	MAX_PIXELS = 120_000
	#: The blur at its widest, as a share of the text's height.
	BLUR = 0.09
	GAIN = 40.0
	#: The liquid's movement (`lib/ui/liquidmorph.MORPHS`); each liquid change style is this class with another.
	MORPH = 'goo'

	@_timed('goo-begin')
	def begin(self):
		import numpy as np
		from PySide6.QtGui import QImage, QPainter, QPixmap
		from PySide6.QtWidgets import QGraphicsPixmapItem
		from LevityDash.lib.ui.raised import _blur

		item = self.item
		old = self.oldToNew().map(self.before.path)
		new = item.path()
		frames = max(8, min(16, int(self.spec.duration * 24)))
		# A label with `text-effect: goo` melts its own lit goo: every frame comes from that goo's pipeline, so the
		# change runs milk into milk. (Its item paints no glyphs, so its brush is empty and flat frames came out black.)
		layer = next((l for l in getattr(item, '_effectLayers', ()) if l.effect is not None and l.effect.style == 'goo'), None)
		if layer is not None:
			built = self._takeMelt(layer, layer.silhouette(old), layer.silhouette(new), frames) \
			        or layer.gooTransition(layer.silhouette(old), layer.silhouette(new), frames, self.BLUR, self.MORPH)
			if built is not None:
				self._make, ctx = built
				self.pixmaps = [None] * frames
				self.grounds = [None] * frames
				first = self._make(0)
				self.under = None
				if isinstance(first, tuple):   # a hovering goo: the blob melts in the air over its own shadow
					self.pixmaps[0], self.grounds[0] = first
					self.under = layer._gooItem(ctx, self.grounds[0], item)
					self.under.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresParentOpacity, True)
					self.under.setOpacity(self.opacity)
					self.children.append(self.under)
				else:
					self.pixmaps[0] = first
				self.shown = layer._gooItem(ctx, self.pixmaps[0], item)
				self.shown.moveBy(0, -layer.hoverLift())
				self.shown.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresParentOpacity, True)
				self.shown.setOpacity(self.opacity)
				self.children.append(self.shown)
				self.index = 0
				item.setOpacity(0.0)
				# Each lit frame costs tens of ms (more on the display's 2014 CPU): made in the paint it stalled every
				# other animation and the melt itself jumped (Neal, 12-06). Make them on a thread, in order; a frame
				# not ready yet keeps the last one shown.
				self._ready = {}
				arrays = getattr(self._make, 'arrays', None)
				if arrays is not None:
					import threading
					stop = self._stop = threading.Event()
					ready = self._ready

					def work():
						for i in range(1, frames):
							if stop.is_set():
								return
							try:
								ready[i] = arrays(i)
							except Exception:  # noqa: BLE001 - the frame is then made on demand as before
								return
					threading.Thread(target=work, name='goo-frames', daemon=True).start()
				return
		rect = old.boundingRect().united(new.boundingRect())
		height = max(new.boundingRect().height(), old.boundingRect().height(), 1e-6)
		pad = self.BLUR * height * 1.5
		rect = rect.adjusted(-pad, -pad, pad, pad)
		scale = 1.0
		if (scene := item.scene()) is not None and scene.views():
			view = scene.views()[0]
			t = item.deviceTransform(view.viewportTransform())
			scale = math.hypot(t.m11(), t.m12()) or 1.0
		scale = min(scale, math.sqrt(self.MAX_PIXELS / max(rect.width() * rect.height(), 1e-6)))
		w, h = max(2, math.ceil(rect.width() * scale)), max(2, math.ceil(rect.height() * scale))

		def mask(path):
			image = QImage(w, h, QImage.Format.Format_Alpha8)
			image.fill(0)
			painter = QPainter(image)
			painter.setRenderHint(QPainter.RenderHint.Antialiasing)
			painter.scale(scale, scale)
			painter.translate(-rect.left(), -rect.top())
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(QColor(255, 255, 255))
			painter.drawPath(path)
			painter.end()
			raw = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w]
			return raw.astype(np.float32) / 255

		a, b = mask(old), mask(new)
		ink = getattr(item, '_effectInk', None)
		brush = item.brush() if item.brush().style() != Qt.BrushStyle.NoBrush else QBrush(item.pen().color())
		colour = QColor(ink) if ink is not None else brush.color()
		rgb = np.array([colour.red(), colour.green(), colour.blue()], np.float32) / 255
		from LevityDash.lib.ui.liquidmorph import Morph
		shapes = Morph(self.MORPH, a, b, height * scale, self.BLUR)
		self.pixmaps = []
		for i in range(frames):
			alpha = shapes.shape(i / (frames - 1))
			total = alpha * colour.alphaF()
			rgba = np.zeros((h, w, 4), np.uint8)
			rgba[..., :3] = (rgb * total[..., None] * 255 + .5).astype(np.uint8)  # premultiplied
			rgba[..., 3] = (total * 255 + .5).astype(np.uint8)
			image = QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
			self.pixmaps.append(QPixmap.fromImage(image))
		self.shown = QGraphicsPixmapItem(self.pixmaps[0], item)
		self.shown.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
		self.shown.setOffset(0, 0)
		self.shown.setPos(rect.topLeft())
		self.shown.setScale(1.0 / scale)
		self.shown.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresParentOpacity, True)
		self.shown.setOpacity(self.opacity)
		self.shown.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.children.append(self.shown)
		self.index = 0
		item.setOpacity(0.0)

	def _takeMelt(self, layer, old, new, frames):
		"""The change made ahead of time (`TextEffectLayer.prebakeTransition`), if it is for this change: the same goo,
		liquid and length, the outlines where they were expected and the ink the colour it was. None otherwise."""
		item = self.item
		melt = item.__dict__.pop('_melt', None)
		if melt is None:
			return None
		self._melt = melt
		h = max(new.boundingRect().height(), old.boundingRect().height(), 1e-6)
		tol = 0.01 * h

		def close(a, b):
			return abs(a.left() - b.left()) <= tol and abs(a.top() - b.top()) <= tol and abs(a.right() - b.right()) <= tol and abs(a.bottom() - b.bottom()) <= tol

		why = None
		if melt.failed or melt.layer is not layer or melt.effect is not layer.effect:
			why = 'layer changed'
		elif melt.morph != self.MORPH or melt.frames != frames:
			why = 'other liquid'
		elif not close(melt.old, old.boundingRect()) or not close(melt.new, new.boundingRect()):
			why = 'outline moved'
		elif melt.icon != layer.iconKind():
			why = 'other weather'
		elif melt.ink != QColor(layer._ink()):
			why = 'ink changed'
		if why is not None:
			melt.stop.set()
			self._melt = None
		if CHANGE_LOG:
			print(f'changelog melt-bake {"hit" if why is None else "miss: " + why}', flush=True)
		return melt.built if why is None else None

	def end(self):
		stop = getattr(self, '_stop', None)
		if stop is not None:
			stop.set()  # the worker making frames stops after the one it is on
		if (melt := getattr(self, '_melt', None)) is not None:
			melt.stop.set()
		super().end()

	def frame(self, t):
		index = min(len(self.pixmaps) - 1, int(t * len(self.pixmaps)))
		if index != self.index:
			self.index = index
			if self.pixmaps[index] is None and getattr(self, '_stop', None) is not None:
				made = self._ready.pop(index, None)
				if made is None:
					# Not made yet: show the latest that is, rather than stall the GUI thread for it.
					back = next((j for j in range(index, -1, -1) if self.pixmaps[j] is not None or j in self._ready), None)
					if back is None or back == self.index:
						return
					index = self.index = back
					if self.pixmaps[back] is None:
						made = self._ready.pop(back)
				if made is not None:
					made = self._make.pixmaps(made)
					if isinstance(made, tuple):
						self.pixmaps[index], self.grounds[index] = made
					else:
						self.pixmaps[index] = made
			if self.pixmaps[index] is None:   # a lit goo frame, made the first time it is shown
				made = self._make(index)
				if isinstance(made, tuple):
					self.pixmaps[index], self.grounds[index] = made
				else:
					self.pixmaps[index] = made
			self.shown.setPixmap(self.pixmaps[index])
			if getattr(self, 'under', None) is not None and self.grounds[index] is not None:
				self.under.setPixmap(self.grounds[index])


EFFECTS = {
	'fade': _Fade,
	'slide': _Slide,
	'flash': _Flash,
	'tint': _Tint,
	'pop': _Pop,
	'flip': _Flip,
	'roll': _Roll,
	'glow': _Glow,
	'shake': _Shake,
	'delta': _Delta,
	'blur': _Blur,
	'wipe': _Wipe,
	'typewriter': _Typewriter,
	'scramble': _Scramble,
	'slot': _Slot,
	'count': _Count,
	'drum': _Drum,
	'goo': _Goo,
	'blob': type('_Blob', (_Goo,), {'MORPH': 'blob'}),
	'morph': type('_Morph', (_Goo,), {'MORPH': 'morph'}),
	'drip': type('_Drip', (_Goo,), {'MORPH': 'drip'}),
	'fill': type('_Fill', (_Goo,), {'MORPH': 'fill'}),
	'boil': type('_Boil', (_Goo,), {'MORPH': 'boil'}),
	'crossfade': _Crossfade,
}

#: The liquids `shuffle` picks from.
SHUFFLE = ('blob', 'morph', 'drip', 'fill', 'boil', 'goo')

#: `stagger` swaps these styles for their character-by-character versions.
STAGGERED = {'fade': _Staggered, 'slide': _StaggeredSlide, 'blur': _StaggeredBlur}

#: What a style falls back to when the text is warped and cannot be split into columns.
WARP_FALLBACK = {'roll': 'slide', 'slot': 'slide', 'drum': 'slide', 'crossfade': 'fade'}


class ChangeAnimator:
	"""One per text item, created the first time its value changes with an animation set."""

	def __init__(self, item):
		self.item = item
		self.animation: Optional[QVariantAnimation] = None
		self.effect: Optional[_Effect] = None

	@property
	def running(self) -> bool:
		return self.animation is not None

	@property
	def spec(self) -> Optional[ChangeSpec]:
		return self.effect.spec if self.effect is not None else None

	@staticmethod
	def capture(item, text: str, transform: Optional[QTransform] = None) -> Before:
		"""`transform` is the one the text was last shown with; the item's own may already be reset for a rebuild."""
		transform = QTransform(transform if transform is not None else item.transform())
		# under a look the item paints nothing itself: the letters that leave are drawn plain, in the colour it kept
		brush = QBrush(item._effectInk) if getattr(item, '_lookInk', False) else QBrush(item.brush())
		return Before(QPainterPath(item.path()), transform, brush, QPen(item.pen()), text)

	def plan(self, spec: ChangeSpec) -> str:
		"""The liquid the next change will use: for `shuffle`, one picked now (never the one before) and kept for
		`start`, so a change can be made ahead of time (`Text.prebakeChange`); any other style as written."""
		if spec.style != 'shuffle':
			return spec.style
		if (planned := self.__dict__.pop('_planned', None)) is not None:
			self._planned = planned
			return planned
		import random
		choices = [s for s in SHUFFLE if s != getattr(self, '_lastShuffle', None)]
		style = self._lastShuffle = self._planned = random.choice(choices)
		return style

	def start(self, spec: ChangeSpec, before: Before, text: str):
		self.stop()
		item = self.item
		if not isValid(item) or before.path.isEmpty():
			return
		style = spec.style
		if style == 'shuffle':
			style = self.plan(spec)
			self.__dict__.pop('_planned', None)
		if getattr(item, '_warpActive', False):
			style = WARP_FALLBACK.get(style, style)
		if style == 'delta' and deltaText(before.text, text) is None:
			style = 'tint'
		effect = (STAGGERED.get(style) if spec.stagger else None) or EFFECTS[style]
		effect = effect(item, before, text, spec)
		effect.begin()
		self.effect = effect
		animation = QVariantAnimation()
		animation.setStartValue(0.0)
		animation.setEndValue(1.0)
		from LevityDash.lib.ui import motion
		animation.setDuration(max(1, int(spec.ms * motion.durationScale())))
		animation.valueChanged.connect(self._frame)
		animation.finished.connect(self.stop)
		self.animation = animation
		self._frame(0.0)
		animation.start()

	def _frame(self, t):
		effect = self.effect
		if effect is None or not isValid(self.item):
			return
		effect.frame(_clamp(float(t)))

	def stop(self):
		"""End a running change at its last frame: the item as built, nothing added, nothing moved."""
		animation, self.animation = self.animation, None
		if animation is not None:
			try:
				animation.valueChanged.disconnect(self._frame)
				animation.finished.disconnect(self.stop)
			except (RuntimeError, TypeError):
				pass
			animation.stop()
		effect, self.effect = self.effect, None
		if effect is not None:
			effect.end()
			self._dropCache()

	def _dropCache(self):
		"""Throw away the item's cached picture. A roll swaps the outline twice (changed glyphs out, then back in),
		and a pixmap cached in between would keep showing the digit-less outline: the real window, which paints
		through the cache, then lacks the digit while a scene render, which does not, shows it."""
		item = self.item
		if not isValid(item):
			return
		mode = item.cacheMode()
		if mode != QGraphicsItem.CacheMode.NoCache:
			item.setCacheMode(QGraphicsItem.CacheMode.NoCache)
			item.setCacheMode(mode)
		item.update()
