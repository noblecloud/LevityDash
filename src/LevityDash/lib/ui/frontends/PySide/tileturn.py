"""How a switch trades one tile for the next: a springy slider, a split flap, a pad of pages, a coin, a cube, a deck.

The two tiles are drawn once into pictures (`snapshot.renderSubtree`) and one `TileTurn` item draws the pictures for the
length of the change, so a frame is a few pixmap draws whatever the tiles hold. The curves are in `lib/ui/motion.py`.

Every style takes a `direction`: the way the old tile leaves (`up`, `down`, `left`, `right`).
"""
from math import cos, pi, radians, sin
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib import shadowstack
from LevityDash.lib.ui import motion
from LevityDash.lib.ui.shadows import stackImage

__all__ = ['TileTurn', 'STYLES', 'DIRECTIONS', 'SECONDS']

# How long each style takes unless the dashboard says so.
SECONDS = {'fade': 0.3, 'slide': 0.55, 'spring': 1.15, 'flap': 0.7, 'pages': 1.1, 'coin': 1.1, 'cube': 1.0, 'deck': 1.0}
STYLES = tuple(SECONDS)
DIRECTIONS = ('up', 'down', 'left', 'right')
# These stay inside the tile's own rectangle, like a window onto a strip. The rest lean out of it a little.
CLIPPED = {'slide', 'spring'}
GAP = 0.06        # space between two tiles of a strip, a share of the way they travel
LEAVES = 3        # blank pages between the old one and the new one
STRIPS = 24       # pieces a bending page is drawn in

Picture = Tuple[QPixmap, QRectF]


def clamp(value: float) -> float:
	return min(1.0, max(0.0, value))


def cardColor(picture: Picture, card: QRectF) -> QColor:
	"""The colour of the tile itself, read just inside the top edge of `card`, above anything on it; see-through where the tile has no face."""
	pixmap, where = picture
	ratio = pixmap.devicePixelRatio()
	x, y = int((card.center().x() - where.x()) * ratio), int((card.y() + 0.02 * min(card.width(), card.height()) - where.y()) * ratio)
	image = pixmap.toImage()
	return image.pixelColor(x, y) if image.valid(x, y) else QColor(0, 0, 0, 0)


def tinted(pixmap: QPixmap, color: QColor) -> QPixmap:
	"""The picture's own outline in one flat colour."""
	flat = QPixmap(pixmap)
	painter = QPainter(flat)
	painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
	painter.fillRect(QRectF(0, 0, flat.width(), flat.height()), color)
	painter.end()
	return flat


class TileTurn(QGraphicsItem):
	"""Draws `old` becoming `new` over `rect` (parent coordinates). Both are a pixmap and the rectangle it covers."""

	def __init__(self, parent: QGraphicsItem, rect: QRectF, old: Picture, new: Picture, style: str, direction: str = 'up',
	             seconds: Optional[float] = None, bounce: float = 0.5, done: Optional[Callable[[], None]] = None):
		self.rect = QRectF(rect)
		self.old, self.new = old, new
		self.style, self.direction, self.bounce = style, direction, bounce
		self.vertical = direction in ('up', 'down')
		self.sign = -1 if direction in ('up', 'left') else 1   # which way the old tile goes along the axis
		self.along = rect.height() if self.vertical else rect.width()
		self.across = rect.width() if self.vertical else rect.height()
		self.depth = 3.2 * max(rect.width(), rect.height())     # the eye's distance: nearer bends more
		self.progress = 0.0
		self._tints: dict = {}
		lean = 0.0 if style in CLIPPED else 0.16 * max(rect.width(), rect.height())
		self._bounds = self.rect.adjusted(-lean, -lean, lean, lean)
		super().__init__(parent)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setAcceptHoverEvents(False)
		self.animation = QVariantAnimation()
		self.animation.setStartValue(0.0)
		self.animation.setEndValue(1.0)
		self.animation.setDuration(max(1, int((SECONDS[style] if seconds is None else seconds) * 1000)))
		self.animation.valueChanged.connect(self.setProgress)
		if done is not None:
			self.animation.finished.connect(done)

	def boundingRect(self) -> QRectF:
		return self._bounds

	def start(self) -> None:
		self.animation.start()

	def setProgress(self, value: float) -> None:
		self.progress = float(value)
		self.update()

	def remove(self) -> None:
		"""Stop, and take the pictures off the scene."""
		self.animation.stop()
		scene = self.scene()
		if scene is not None:
			scene.removeItem(self)
		self.setParentItem(None)

	# section drawing

	def paint(self, painter: QPainter, option, widget=None) -> None:
		painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
		if self.style in CLIPPED:
			painter.setClipRect(self.rect, Qt.ClipOperation.IntersectClip)
		getattr(self, f'_{self.style}')(painter, self.progress)

	def _draw(self, painter: QPainter, picture: Picture, transform: Optional[QTransform] = None, part: Optional[QRectF] = None, shade: float = 0.0,
	          opacity: float = 1.0) -> None:
		"""`picture` through `transform` (about the tile's centre), only its `part`, darkened by `shade`."""
		pixmap, where = picture
		if opacity <= 0.002:
			return
		target = where if part is None else where.intersected(part)
		if target.isEmpty():
			return
		ratio = pixmap.devicePixelRatio()
		source = QRectF((target.x() - where.x()) * ratio, (target.y() - where.y()) * ratio, target.width() * ratio, target.height() * ratio)
		painter.save()
		if transform is not None:
			centre = self.rect.center()
			painter.setTransform(QTransform.fromTranslate(-centre.x(), -centre.y()) * transform * QTransform.fromTranslate(centre.x(), centre.y()), True)
		painter.setOpacity(painter.opacity() * min(1.0, opacity))
		painter.drawPixmap(target, pixmap, source)
		if shade > 0.004:
			painter.setOpacity(painter.opacity() * min(1.0, shade))
			painter.drawPixmap(target, self._tinted(picture, QColor(0, 0, 0)), source)
		painter.restore()

	def _tinted(self, picture: Picture, color: QColor) -> QPixmap:
		"""The picture's own outline in one flat colour: a shadow that keeps the tile's round corners."""
		key = (id(picture[0]), color.rgba())
		if key not in self._tints:
			self._tints[key] = tinted(picture[0], color)
		return self._tints[key]

	def _blank(self, picture: Picture) -> Picture:
		"""The tile with nothing on it, for the pages in between: its outline in the colour found near its left edge."""
		return self._tinted(picture, cardColor(picture, self.rect)), picture[1]

	def _shift(self, distance: float) -> QTransform:
		return QTransform.fromTranslate(0, distance) if self.vertical else QTransform.fromTranslate(distance, 0)

	def _scale(self, along: float, across: float) -> QTransform:
		return QTransform.fromScale(across, along) if self.vertical else QTransform.fromScale(along, across)

	def _tilt(self, degrees: float, radius: float = 0.0) -> QTransform:
		"""Turn about the tile's middle line (across the direction of travel), the line `radius` behind the tile."""
		a = radians(degrees)
		c, s = cos(a), sin(a)
		w = 1 - radius * (c - 1) / self.depth
		if self.vertical:
			return QTransform(1, 0, 0, 0, c, s / self.depth, 0, radius * s, w)
		return QTransform(c, 0, s / self.depth, 0, 1, 0, radius * s, 0, w)

	# section styles

	def _slide(self, painter: QPainter, t: float) -> None:
		way = self.along * (1 + GAP)
		p = motion.smooth(t)
		self._draw(painter, self.old, self._shift(self.sign * way * p))
		self._draw(painter, self.new, self._shift(self.sign * way * (p - 1)))

	def _spring(self, painter: QPainter, t: float) -> None:
		"""The strip crouches back, lets go, runs past its stop and swings to rest. A tile stretches with its speed."""
		way = self.along * (1 + GAP)
		p, speed = motion.spring(t, self.bounce), motion.springSpeed(t, self.bounce)
		stretch = min(0.16, abs(speed) * 0.022) * (0.4 + 1.2 * self.bounce)
		shape = self._scale(1 + stretch, 1 - stretch * 0.6)
		self._draw(painter, self.old, shape * self._shift(self.sign * way * p))
		self._draw(painter, self.new, shape * self._shift(self.sign * way * (p - 1)))

	def _flap(self, painter: QPainter, t: float) -> None:
		"""A split-flap board: the half on the far side folds over the middle and lands as the new tile's near half."""
		r, middle = self.rect, self.rect.center()
		if self.vertical:
			first, second = QRectF(r.left(), r.top() - r.height(), r.width(), r.height() * 1.5), QRectF(r.left(), middle.y(), r.width(), r.height() * 1.5)
		else:
			first, second = QRectF(r.left() - r.width(), r.top(), r.width() * 1.5, r.height()), QRectF(middle.x(), r.top(), r.width() * 1.5, r.height())
		if self.vertical:
			first.adjust(-r.width(), 0, r.width(), 0), second.adjust(-r.width(), 0, r.width(), 0)
		else:
			first.adjust(0, -r.height(), 0, r.height()), second.adjust(0, -r.height(), 0, r.height())
		if self.sign < 0:
			first, second = second, first
		angle = 180 * motion.drop(t, self.bounce)       # how far the flap has fallen
		away = angle / 90
		self._draw(painter, self.new, part=first, shade=0.22 * clamp(1 - away))
		self._draw(painter, self.old, part=second, shade=0.22 * clamp(away - 1) if angle < 179.9 else 0)
		turn = -self.sign
		if angle < 90:
			self._draw(painter, self.old, self._tilt(turn * angle), first, shade=0.22 * away)
		else:
			self._draw(painter, self.new, self._tilt(turn * (angle - 180)), second, shade=0.22 * clamp(2 - away))

	def _pages(self, painter: QPainter, t: float) -> None:
		"""A pad flicked through with a thumb: the old page bends away over its bound edge, blank ones follow, the new one is underneath."""
		self._draw(painter, self.new, shade=0.16 * clamp(1 - t * 1.15))
		each = 0.5
		for leaf in range(LEAVES, -1, -1):
			start = leaf / LEAVES * (1 - each) if LEAVES else 0.0
			u = (t - start) / each
			if u >= 1:
				continue
			self._page(painter, self.old if leaf == 0 else self._blank(self.old), clamp(u))

	def _page(self, painter: QPainter, picture: Picture, u: float) -> None:
		"""One page `u` of the way over, in strips from the bound edge out: the free edge leads and the bend runs back to the binding."""
		if u <= 0:
			self._draw(painter, picture)
			return
		r = self.rect
		opacity = 1 - clamp((u - 0.45) / 0.3)
		lift = 100 * motion.smooth(u)
		half, length = self.across / 2, self.along / STRIPS
		place, height = 0.0, 0.0
		far = self.depth * 3        # a page is thin and close to the pad: nearer than this it would swell far past the tile
		edge = lambda at, z, side: (side * half / (1 - z / far), (at - self.along / 2) / (1 - z / far))
		for i in range(STRIPS):
			bend = lift * (0.45 + 0.75 * (i + 0.5) / STRIPS)
			a = radians(min(bend, 96))
			nextPlace, nextHeight = place + length * cos(a), height + length * sin(a)
			corners = [edge(place, height, -1), edge(place, height, 1), edge(nextPlace, nextHeight, 1), edge(nextPlace, nextHeight, -1)]
			flat = [(-half, i * length - self.along / 2), (half, i * length - self.along / 2),
			        (half, (i + 1) * length - self.along / 2), (-half, (i + 1) * length - self.along / 2)]
			transform = QTransform.quadToQuad(self._polygon(flat), self._polygon(corners))
			if isinstance(transform, QTransform):
				bottom, top = sorted((-self.sign * flat[0][1], -self.sign * flat[2][1]))
				c = r.center()
				# half a point over the next strip, so no hairline shows between two
				part = QRectF(r.left(), c.y() + bottom - 0.3, r.width(), top - bottom + 0.6) if self.vertical else QRectF(c.x() + bottom - 0.3, r.top(), top - bottom + 0.6, r.height())
				self._draw(painter, picture, transform, part, shade=0.24 * sin(a) ** 2 * (0.5 + 0.5 * i / STRIPS), opacity=opacity)
			place, height = nextPlace, nextHeight

	def _polygon(self, corners) -> QPolygonF:
		"""Corners given as (across, along from the bound edge), turned to the direction the page goes."""
		return QPolygonF([QPointF(x, -self.sign * y) if self.vertical else QPointF(-self.sign * y, x) for x, y in corners])

	def _coin(self, painter: QPainter, t: float) -> None:
		"""The tile spins about its middle and rocks to rest with the other side up."""
		angle = 180 * motion.spring(t, self.bounce * 0.7)
		size = 1 - 0.1 * sin(pi * clamp(angle / 180))
		front = angle < 90
		lean = angle if front else angle - 180
		self._draw(painter, self.old if front else self.new, self._scale(size, size) * self._tilt(-self.sign * -lean),
		           shade=0.26 * abs(sin(radians(lean))))

	def _cube(self, painter: QPainter, t: float) -> None:
		"""Two faces of a block that rolls a quarter turn."""
		angle = 90 * motion.spring(t, self.bounce * 0.6)
		radius = self.along / 2
		size = 1 - 0.14 * sin(pi * clamp(angle / 90))
		faces = [(self.old, angle), (self.new, angle - 90)]
		for picture, lean in sorted(faces, key=lambda face: -abs(face[1])):
			if abs(lean) < 89:
				self._draw(painter, picture, self._tilt(self.sign * lean, radius) * self._scale(size, size), shade=0.3 * abs(sin(radians(lean))))

	def _deck(self, painter: QPainter, t: float) -> None:
		"""The top card is thrown off and the one under it springs up to its place."""
		rise = motion.spring(clamp((t - 0.12) / 0.88), self.bounce)
		size = 0.84 + 0.16 * rise
		self._draw(painter, self.new, self._scale(size, size) * self._shift(-self.sign * self.along * 0.05 * (1 - rise)), shade=0.3 * clamp(1 - rise))
		u = clamp(t / 0.5)
		gone = u * u * (2.2 * u - 1.2)      # a small pull back first
		throw = QTransform().rotate(self.sign * (7 if self.vertical else 4) * gone) * self._shift(self.sign * self.along * 0.8 * gone)
		self._draw(painter, self.old, throw, opacity=1 - clamp((u - 0.78) / 0.22))


class TileMove:
	"""One tile on its way from one place and shape to another, for `TileMoves`.

	`old` and `new` are its picture before and after; `start` and `end` the rectangles its card covers. The card itself
	is stretched with its corners kept, and what is on it fades from the one layout to the other without being squashed.
	"""

	def __init__(self, old: Picture, start: QRectF, new: Picture, end: QRectF, appear: float = 1.0, vanish: float = 1.0):
		self.old, self.new = old, new
		self.start, self.end = QRectF(start), QRectF(end)
		self.appear, self.vanish = appear, vanish     # opacity at the start and at the end
		self.same = old[0].cacheKey() == new[0].cacheKey()
		self.corner = 0.28 * min(start.width(), start.height(), end.width(), end.height())
		self.faces = None if self.same else [(tinted(pic[0], cardColor(pic, card)), pic[1], card) for pic, card in ((old, self.start), (new, self.end))]
		self.shadow = None
		if not self.same and end.width() * end.height() > start.width() * start.height() and cardColor(old, self.start).alpha() > 200:
			# The one coming up rises off the board, so it does not melt into the tiles it passes over.
			size = min(start.width(), start.height())
			path = QPainterPath()
			path.addRoundedRect(self.start, 0.1 * size, 0.1 * size)
			image, bounds = stackImage(path, shadowstack.stack(0, 0.1 * size, 0.09 * size), old[0].devicePixelRatio(), strength=0.3)
			self.shadow = QPixmap.fromImage(image), bounds

	def rectAt(self, p: float) -> QRectF:
		a, b = self.start, self.end
		if p < 0:       # the pull back: a small tile only just, and one that steps down not at all, or it would swell over its neighbours
			p *= 0.3 if b.width() * b.height() > a.width() * a.height() * 1.01 else 0.0
		mix = lambda a, b: a + (b - a) * p
		return QRectF(mix(a.x(), b.x()), mix(a.y(), b.y()), max(1.0, mix(a.width(), b.width())), max(1.0, mix(a.height(), b.height())))

	def paint(self, painter: QPainter, p: float, t: float, scale: float) -> None:
		opacity = clamp(self.appear + (self.vanish - self.appear) * clamp(t * 1.6))
		if opacity <= 0.002:
			return
		rect = self.rectAt(p)
		base = painter.opacity() * opacity
		painter.setOpacity(base)
		if self.same:
			pixmap, where = self.new
			painter.drawPixmap(where.translated(rect.topLeft() - self.end.topLeft()), pixmap, QRectF(pixmap.rect()))
			painter.setOpacity(base / opacity)
			return
		if self.shadow is not None and (lift := sin(pi * clamp(p))) > 0.02:
			(pixmap, bounds), card = self.shadow, self.start
			edges = bounds.left() - card.left(), bounds.top() - card.top(), bounds.right() - card.right(), bounds.bottom() - card.bottom()
			painter.setOpacity(base * lift)
			self._card(painter, pixmap, bounds, bounds, rect.adjusted(*edges), scale, max(abs(edge) for edge in edges) + self.corner)
		blend = motion.smooth((t - 0.12) / 0.3)
		for index, share in ((0, 1.0), (1, blend)):
			painter.setOpacity(base * share)
			self._card(painter, *self.faces[index], rect, scale)
		painter.save()
		painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
		for (pixmap, where), card, share in ((self.old, self.start, 1 - motion.smooth((t - 0.08) / 0.28)), (self.new, self.end, motion.smooth((t - 0.2) / 0.3))):
			if share <= 0.002:
				continue
			size = rect.width() / card.width()
			painter.setOpacity(base * share)
			painter.drawPixmap(QRectF(rect.x() + (where.x() - card.x()) * size, rect.y() + (where.y() - card.y()) * size, where.width() * size, where.height() * size),
			                   pixmap, QRectF(pixmap.rect()))
		painter.restore()
		painter.setOpacity(base / opacity)

	def _card(self, painter: QPainter, pixmap: QPixmap, where: QRectF, card: QRectF, rect: QRectF, scale: float, corner: Optional[float] = None) -> None:
		"""The bare card in nine pieces: corners as they are, sides and middle stretched. Cuts fall on whole pixels, so no seam shows."""
		ratio = pixmap.devicePixelRatio()
		c = min(corner or self.corner, rect.width() / 2, rect.height() / 2, card.width() / 2, card.height() / 2)
		snap = lambda v: round(v * scale) / scale
		xs = [snap(v) for v in (rect.left(), rect.left() + c, rect.right() - c, rect.right())]
		ys = [snap(v) for v in (rect.top(), rect.top() + c, rect.bottom() - c, rect.bottom())]
		sx = [round((v - where.x()) * ratio) for v in (card.left(), card.left() + c, card.right() - c, card.right())]
		sy = [round((v - where.y()) * ratio) for v in (card.top(), card.top() + c, card.bottom() - c, card.bottom())]
		smooth = painter.testRenderHint(QPainter.RenderHint.Antialiasing)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
		for i in range(3):
			for j in range(3):
				painter.drawPixmap(QRectF(xs[i], ys[j], xs[i + 1] - xs[i], ys[j + 1] - ys[j]), pixmap,
				                   QRectF(sx[i], sy[j], max(1, sx[i + 1] - sx[i]), max(1, sy[j + 1] - sy[j])))
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, smooth)


class TileMoves(QGraphicsItem):
	"""Plays several `TileMove`s at once on one spring; the last in the list is on top. `lag` starts the tiles below it a touch later."""

	def __init__(self, parent: QGraphicsItem, rect: QRectF, moves: list, seconds: float, bounce: float, scale: float, done: Optional[Callable[[], None]] = None):
		self.moves, self.bounce, self.scale = moves, bounce, scale
		self.progress = 0.0
		lean = 0.1 * max(rect.width(), rect.height())
		self._bounds = rect.adjusted(-lean, -lean, lean, lean)
		super().__init__(parent)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setAcceptHoverEvents(False)
		self.animation = QVariantAnimation()
		self.animation.setStartValue(0.0)
		self.animation.setEndValue(1.0)
		self.animation.setDuration(max(1, int(seconds * 1000)))
		self.animation.valueChanged.connect(self.setProgress)
		if done is not None:
			self.animation.finished.connect(done)

	boundingRect = TileTurn.boundingRect
	start = TileTurn.start
	setProgress = TileTurn.setProgress
	remove = TileTurn.remove

	def paint(self, painter: QPainter, option, widget=None) -> None:
		painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
		count = len(self.moves)
		for index, move in enumerate(self.moves):
			late = 0.12 * (1 - (index + 1) / count)
			t = clamp((self.progress - late) / (1 - late))
			p = motion.spring(t, self.bounce)
			move.paint(painter, 1 + (p - 1) * 0.22 if p > 1 else p, t, self.scale)     # the gaps are small: a full overshoot would cover the neighbours
