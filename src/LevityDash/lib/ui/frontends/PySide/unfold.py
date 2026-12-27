"""A card that grows: `switch` with `style: unfold`.

Two faces of a switch keep their own `geometry`, one small and one big. A change is drawn from pictures of them: the card
(everything but the content of its `well`) and the well's floor are cut in nine and stretched to the rectangle in between,
so corners, bevels and shadow keep their shape; the well's content keeps its size and is uncovered by the growing well,
aligned so its `anchor` item stays in step. A well with a lens has its picture bent by `lens.refract` on every frame.
"""
from dataclasses import replace
from math import floor
from typing import Callable, NamedTuple, Optional

import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.ui import UILogger as guiLog
from LevityDash.lib.ui.frontends.PySide.snapshot import renderSubtree

try:
	from LevityDash.lib.ui import lens as lensing
except ImportError:
	lensing = None

__all__ = ['Unfold', 'facesOf', 'warmLens', 'ease', 'SECONDS']

log = guiLog.getChild(__name__)

SECONDS = 0.75
CORNER = 0.45    # the nine slices are cut this far in from an edge, a share of the small card's shorter side
FADE = 0.6       # what only the big face has has faded in by this share of the way
_FORMAT = QImage.Format.Format_RGBA8888_Premultiplied


def ease(t: float) -> float:
	"""Cubic ease in and out: the same at both ends, never past."""
	t = min(1.0, max(0.0, t))
	return 4 * t ** 3 if t < 0.5 else 1 - (2 - 2 * t) ** 3 / 2


def _mix(a: QRect, b: QRect, p: float) -> QRect:
	f = lambda x, y: round(x + (y - x) * p)
	return QRect(f(a.x(), b.x()), f(a.y(), b.y()), f(a.width(), b.width()), f(a.height(), b.height()))


class Picture(NamedTuple):
	image: QImage      # device pixels
	rect: QRect        # where it is in the grid (switch coordinates times the scale)


class Face(NamedTuple):
	card: QRect        # the card
	cardPicture: Picture
	well: Optional[QRect]
	floor: Optional[Picture]
	content: Optional[Picture]
	anchor: tuple      # the anchor's place from the well's corner


def _picture(root, scale: float, base: tuple, offset, skip=()) -> Optional[Picture]:
	"""`root` as pixels, placed in the grid. `offset` is `root`'s corner in switch coordinates."""
	x, y = base[0] + offset.x() * scale, base[1] + offset.y() * scale
	drawn = renderSubtree(root, scale, skip=skip, effects=True, phase=(x - floor(x), y - floor(y)))
	if drawn is None:
		return None
	pixmap, rect = drawn
	image = pixmap.toImage().convertToFormat(_FORMAT)
	image.setDevicePixelRatio(1.0)
	return Picture(image, QRect(round(rect.x() * scale + x), round(rect.y() * scale + y), image.width(), image.height()))


def _grid(rect: QRectF, scale: float, base: tuple) -> QRect:
	left, top = round(rect.left() * scale + base[0]), round(rect.top() * scale + base[1])
	return QRect(left, top, round(rect.right() * scale + base[0]) - left, round(rect.bottom() * scale + base[1]) - top)


def _find(face, name: str):
	"""The item called `name` somewhere in `face`."""
	for item in face.childItems():
		if getattr(item, 'stateName', None) == name:
			return item
		if (found := _find(item, name)) is not None:
			return found
	return None


def _faceOf(switch, face, scale: float, base: tuple, wellName: str, anchorName: str) -> Optional[Face]:
	well = _find(face, wellName) if wellName else None
	card = face.mapRectToItem(switch, face.rect())
	picture = _picture(face, scale, base, face.mapToItem(switch, face.rect().topLeft()) - face.rect().topLeft(), skip=(well,) if well else ())
	if picture is None:
		return None
	if well is None:
		return Face(_grid(card, scale, base), picture, None, None, None, (0, 0))
	offset = well.mapToItem(switch, well.rect().topLeft()) - well.rect().topLeft()
	border = getattr(well, '_border', None)
	ground = _picture(well, scale, base, offset, skip=tuple(c for c in well.childItems() if c is not border)) if border is not None else None
	content = _picture(well, scale, base, offset, skip=(border,) if border is not None else ())
	anchor = _find(well, anchorName) if anchorName else None
	at = anchor.mapRectToItem(well, anchor.rect()).topLeft() if anchor is not None else well.rect().topLeft()
	rect = _grid(well.mapRectToItem(switch, well.rect()), scale, base)
	return Face(_grid(card, scale, base), picture, rect, ground, content, ((at.x() - well.rect().x()) * scale, (at.y() - well.rect().y()) * scale))


def warmLens(switch, big, scale: float, faces: tuple) -> None:
	"""Work out the big well's lens map ahead of the first change (the maps are kept by `lensMap`)."""
	well = faces[1].well
	if well is None:
		return
	image = QImage(well.size(), _FORMAT)
	image.fill(0)
	Lensing(switch, _find(big, switch.unfoldWell), scale).apply(image, well)


def originOf(switch, scale: float) -> tuple:
	"""Where the switch's corner falls between device pixels, as the grid counts them (0 on a turned board)."""
	transform = switch.sceneTransform()
	if not transform.isAffine():
		return 0.0, 0.0
	at = transform.map(switch.rect().topLeft() * 0)
	return at.x() * scale % 1.0, at.y() * scale % 1.0


def facesOf(switch, small, big, scale: float, wellName: str, anchorName: str) -> Optional[tuple]:
	"""The pictures of both faces, or None when either cannot be drawn. Only the face being drawn is shown meanwhile,
	because a card's shadow is cut out round the cards beside it."""
	shown = [(face, face.isVisible()) for face in (small, big)]
	try:
		out = []
		for face, other in ((small, big), (big, small)):
			face.setVisible(True)
			other.setVisible(False)
			out.append(_faceOf(switch, face, scale, originOf(switch, scale), wellName, anchorName))
	finally:
		for face, visible in shown:
			face.setVisible(visible)
	if None in out or (out[0].well is None) != (out[1].well is None):
		return None
	return tuple(out)


class Lensing:
	"""The lens of a well, if it has one, for a well of any height."""

	def __init__(self, switch, well, scale: float):
		self.map = self.strips = None
		border = getattr(well, '_border', None) if well is not None else None
		sunken = getattr(border, 'sunken', None)
		self.lens = getattr(sunken, 'lens', None) if lensing is not None else None
		if self.lens is None or getattr(self.lens, 'enabled', None) is False:
			self.lens = None
			return
		from LevityDash.lib.ui import raised
		path = border.path().boundingRect()
		self.unit, self.scale = border._boardUnit(), scale
		self.radius = border.radius_px(path) * scale
		self.squircle = border.corners != 'round'
		self.light = raised.currentLamp()
		fill = getattr(border, '_fill', None)
		self.dark = fill is not None and fill.QColor.lightnessF() < 0.5
		from LevityDash.lib.ui.frontends.PySide.lenseffect import NIGHT_SHINE, shadeOf
		self.shade = shadeOf(border)
		if self.dark:      # as the still well does (`lenseffect`)
			self.lens = replace(self.lens, shine=self.lens.shine * NIGHT_SHINE)

	def apply(self, image: QImage, full: QRect) -> QImage:
		"""`image` (the well now) bent; `full` is the well at its biggest, whose map is cut down to fit."""
		if self.lens is None or image.height() < 4:
			return image
		w, h = image.width(), image.height()
		try:
			build = lambda w, h: lensing.lensMap(w, h, self.radius, self.lens, self.unit, self.scale, self.light, self.squircle, self.shade, self.dark)
			rgba = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine() // 4, 4)[:, :w]
			if w != full.width():
				out = lensing.refract(rgba, build(w, h))
			else:
				self.map = self.map or build(w, full.height())
				if self.lens.shape == 'pane' and min(h, full.height()) >= 4 * self.map.margin:
					out = self._strips(rgba, h)
				else:
					out = lensing.refract(rgba, self.map if h == full.height() else self.map.sliced(h))
			out = np.ascontiguousarray(out)
			return QImage(out.data, w, h, w * 4, _FORMAT).copy()
		except Exception:
			log.exception('the lens could not be drawn over a growing well')
			self.lens = None
			return image

	def _strips(self, rgba: np.ndarray, h: int) -> np.ndarray:
		"""A pane in three strips: the top and bottom bevels, and the rows between, which are all alike. Each strip's map is
		the same whatever the height, so it is worked out once: the same picture as `sliced(h)`, several times sooner."""
		m, H = self.map.margin, self.map.height
		if self.strips is None:
			cut = lambda a, b: lensing.LensMap(*(v[a:b] for v in (self.map.dx, self.map.dy, self.map.fx, self.map.fy, self.map.gloss, self.map.mask)))
			self.strips = cut(0, 2 * m), cut(H - 2 * m, H), cut(m, 2 * m)
		top, bottom, middle = self.strips
		out = rgba.copy()
		out[:m] = lensing.refract(rgba[:2 * m], top)[:m]
		out[h - m:] = lensing.refract(rgba[h - 2 * m:], bottom)[m:]
		for y in range(m, h - m, m):
			y = min(y, h - 2 * m)
			out[y:y + m] = lensing.refract(rgba[y:y + m], middle)
		return out


def _sliced(painter: QPainter, picture: Picture, card: QRect, rect: QRect, cut: int) -> None:
	"""`picture` of a card at `card` drawn for a card at `rect`: nine pieces, corners and edges as they are."""
	p = picture.rect
	# at least one row and column is left between the cuts, to stretch
	cutX = min(cut, (card.width() - 1) // 2, rect.width() // 2)
	cutY = min(cut, (card.height() - 1) // 2, rect.height() // 2)

	def stops(lo, size, cardLo, cardSize, dstLo, dstSize, c):
		src = (0, cardLo - lo + c, cardLo - lo + cardSize - c, size)
		dst = (dstLo - (cardLo - lo), dstLo + c, dstLo + dstSize - c, dstLo + dstSize + (lo + size - cardLo - cardSize))
		return src, dst

	sx, dx = stops(p.x(), p.width(), card.x(), card.width(), rect.x(), rect.width(), cutX)
	sy, dy = stops(p.y(), p.height(), card.y(), card.height(), rect.y(), rect.height(), cutY)
	for i in range(3):
		for j in range(3):
			source = QRect(sx[i], sy[j], sx[i + 1] - sx[i], sy[j + 1] - sy[j])
			target = QRect(dx[i], dy[j], dx[i + 1] - dx[i], dy[j + 1] - dy[j])
			if not source.isEmpty() and not target.isEmpty():
				painter.drawImage(target, picture.image, source)


def _lerped(rect: QRect, share: float, first: Callable, second: Callable) -> QImage:
	"""Two drawings of `rect` mixed evenly, `share` of the second: what is see-through mixes too, so the ends are exact."""
	def layer(draw):
		image = QImage(rect.size(), _FORMAT)
		image.fill(0)
		painter = QPainter(image)
		painter.translate(-rect.topLeft())
		draw(painter)
		painter.end()
		return image

	if share <= 0.002:
		return layer(first)
	if share >= 0.998:
		return layer(second)
	out = layer(first)
	painter = QPainter(out)
	painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)    # with an opacity: a straight mix
	painter.setOpacity(share)
	painter.drawImage(0, 0, layer(second))
	painter.end()
	return out


class Unfold(QGraphicsItem):
	"""Draws the card between its small and big face; `progress` 0 is the small one, 1 the big one."""

	def __init__(self, parent, small, big, faces: tuple, scale: float, seconds: float, done: Callable[[], None]):
		super().__init__(parent)
		self.smallChild, self.bigChild = small, big
		self.small, self.big = faces
		self.scale, self.seconds, self.done = scale, seconds, done
		self.base = originOf(parent, scale)
		self.progress = 0.0
		self.towards = 1.0
		self.lens = Lensing(parent, _find(big, parent.unfoldWell) if parent.unfoldWell else None, scale)
		self.cut = max(1, int(CORNER * min(self.small.card.width(), self.small.card.height())))
		union = self.small.cardPicture.rect.united(self.big.cardPicture.rect)
		self._bounds = QRectF((union.x() - self.base[0]) / scale, (union.y() - self.base[1]) / scale, union.width() / scale, union.height() / scale).adjusted(-4, -4, 4, 4)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setAcceptHoverEvents(False)
		self.animation = QVariantAnimation()
		self.animation.setStartValue(0.0)
		self.animation.setEndValue(1.0)
		self.animation.valueChanged.connect(self._step)
		self.animation.finished.connect(done)
		self._from = 0.0

	def boundingRect(self) -> QRectF:
		return self._bounds

	def go(self, towards: float) -> None:
		"""Run from where it is now to `towards` (0 small, 1 big). Also how a change is turned round."""
		self.animation.blockSignals(True)
		self.animation.stop()
		self._from, self.towards = self.progress, towards
		self.animation.setDuration(max(1, int(self.seconds * 1000 * max(0.4, abs(towards - self._from)))))
		self.animation.blockSignals(False)
		self.animation.start()

	def _step(self, value: float) -> None:
		self.setProgress(self._from + (self.towards - self._from) * ease(float(value)))

	def setProgress(self, value: float) -> None:
		self.progress = float(value)
		self.update()

	def remove(self) -> None:
		self.animation.stop()
		scene = self.scene()
		if scene is not None:
			scene.removeItem(self)
		self.setParentItem(None)

	def paint(self, painter: QPainter, option, widget=None) -> None:
		p, s, b = self.progress, self.small, self.big
		card = _mix(s.card, b.card, p)
		lower = lambda face: (lambda to, face=face: _sliced(to, face.cardPicture, face.card, card, self.cut))
		# the whole card with its shadow, on the grid
		reach = [f.cardPicture.rect.translated(-f.card.topLeft()) for f in (s, b)]
		left = min(r.left() for r in reach)
		top = min(r.top() for r in reach)
		right = max(f.cardPicture.rect.right() - f.card.right() for f in (s, b))
		bottom = max(f.cardPicture.rect.bottom() - f.card.bottom() for f in (s, b))
		around = card.adjusted(left, top, right, bottom)
		layers = [(around, _lerped(around, p, lower(s), lower(b)))]
		if b.well is not None:
			layers.append(self._well(p))
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		scale = self.scale
		for rect, image in layers:
			x, y = (rect.x() - self.base[0]) / scale, (rect.y() - self.base[1]) / scale
			painter.drawImage(QRectF(x, y, rect.width() / scale, rect.height() / scale), image)
		painter.restore()

	def _well(self, p: float) -> tuple:
		s, b = self.small, self.big
		rect = _mix(s.well, b.well, p)
		floors = [(lambda to, f=f: _sliced(to, f.floor, f.well, rect, self.cut)) if f.floor else (lambda to: None) for f in (s, b)]
		image = _lerped(rect, p, *floors)
		at = tuple(s.anchor[i] + (b.anchor[i] - s.anchor[i]) * p for i in (0, 1))
		share = ease(p / FADE)

		def content(face):
			def draw(to):
				if face.content is None:
					return
				inside = face.content.rect.translated(-face.well.topLeft())
				to.drawImage(rect.x() + inside.x() + round(at[0] - face.anchor[0]), rect.y() + inside.y() + round(at[1] - face.anchor[1]), face.content.image)
			return draw

		painter = QPainter(image)
		painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)    # clipped to the well's shape
		painter.drawImage(0, 0, _lerped(rect, share, content(s), content(b)))
		painter.end()
		return rect, self.lens.apply(image, b.well)
