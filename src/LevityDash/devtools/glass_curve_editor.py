"""A curve editor for the glass bevel's cross-section (dev only, used by glass_playground.py).

A square plot of h(x), the bevel's height from the rim (left) to the flat (right), as the glass reads it: the points are
joined by `glass.pchip`, the same monotone curve `decodeEdge` builds, and the faint line is the Snell table
(`glass.edgeTable`) that comes out of it, scaled to its own peak, so you see where the light bends. The whole bevel is
drawn: the shape is squeezed into the first `width` of x and scaled to `height`, and the flat part runs on after it. The
points live in shape space (0..1 each) and are drawn, and dragged, at their place in the bevel: (x * width, h * height).
The shape's ends stay at (0, 0) and (1, 1) of its own box. Drag a point (x stays between its neighbours, h never falls), double-click empty space to add one,
double-click a point or right-click it to remove it. A named shape is shown as it is; the first edit turns it into points.
"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

GAP = 0.01   # the least x between two points, and from either end


class CurveEditor(QWidget):
	#: the decoded edge, and whether the drag has ended (False while moving: a card may rebuild cheaply)
	changed = Signal(object, bool)

	def __init__(self, glass, parent=None):
		super().__init__(parent)
		self.glass = glass
		self.setMinimumSize(240, 240)
		self.setMouseTracking(True)
		self._points = []          # interior (x, h), sorted
		self._shape = 'squircle'   # a decoded named/analytic base shape (or 'chamfer') shown until the first edit, or None when the points rule
		self._w = 1.0              # the share of the bevel the shape covers
		self._h = 1.0              # how tall it rises, in bevel widths
		self._drag = None
		self._hover = None
		self._cache = None

	# -- model ------------------------------------------------------------------------------------------------------

	def points(self):
		"""The interior points as [x, h] lists (what a `edge: [[x, h], ...]` holds)."""
		return [[x, h] for x, h in self._points]

	def edge(self):
		"""The decoded edge the glass takes: the shape shown (or the points), at the width and height."""
		if self._shape == 'chamfer':
			return self.glass.decodeEdge({'shape': 'chamfer', 'width': self._w, 'height': self._h})
		base = self._shape if self._shape is not None else self.glass.decodeEdge(self.points())
		return self.glass.decodeEdge(('shaped', base, self._w, self._h))

	def setWidthHeight(self, width, height):
		self._w, self._h = float(width), float(height)
		self._cache = None
		self.update()

	def setEdge(self, edge):
		"""Show a decoded edge. A point list becomes editable points; a named shape stays itself until it is edited."""
		edge = self.glass.decodeEdge(edge)
		self._w = self._h = 1.0
		if isinstance(edge, tuple) and edge[0] == 'shaped':
			_, edge, self._w, self._h = edge
		elif edge == 'chamfer' or (isinstance(edge, tuple) and edge[0] == 'chamfer'):
			width, angle = (self.glass.CHAMFER_WIDTH, self.glass.CHAMFER_ANGLE) if edge == 'chamfer' else edge[1:]
			self._w, self._h = width, width * math.tan(math.radians(angle))
			edge = 'chamfer'
		if isinstance(edge, tuple) and edge and isinstance(edge[0], tuple):
			self._shape, self._points = None, [p for p in edge[1:-1]]
		else:
			self._shape = edge
			self._points = self.sample(edge)
		self._cache = None
		self._drag = self._hover = None
		self.update()

	def setPoints(self, points):
		self._shape = None
		self._points = sorted((float(x), float(h)) for x, h in points)
		self._cache = None
		self.update()

	def sample(self, edge, n=9):
		"""About `n` points on a shape, kept inside the editor's 0..1 box and never falling: the starting points of an edit."""
		xs = [(i + 1) / (n + 1) for i in range(n)]
		if edge == 'chamfer':
			return [(x, x) for x in xs]   # the ramp in shape space is the diagonal; width and height place it
		if isinstance(edge, str) and isinstance(self.glass.EDGES.get(edge), tuple):
			return [p for p in self.glass.EDGES[edge][1:-1]]
		hs = self.glass.edgeHeight(edge, xs)
		out, top = [], 0.0
		for x, h in zip(xs, hs):
			top = max(top, min(1.0, float(h)))
			out.append((x, top))
		return out

	def _emit(self, final):
		self._cache = None
		self.changed.emit(self.edge(), final)
		self.update()

	def _own(self):
		"""Turn a shown shape into its points before the first edit."""
		self._shape = None

	# -- geometry ---------------------------------------------------------------------------------------------------

	def plot(self):
		side = min(self.width(), self.height()) - 28
		return QRectF(18, 8, side, side)

	def _top(self):
		"""The plot's h range: 1, or higher for a bevel that rises past it."""
		return max(1.0, self._h)

	def toBevel(self, x, h):
		"""A shape-space point's place in the bevel."""
		return x * self._w, h * self._h

	def toPx(self, x, h):
		r = self.plot()
		return QPointF(r.left() + x * r.width(), r.bottom() - h / self._top() * r.height())

	def fromPx(self, pt):
		r = self.plot()
		return (pt.x() - r.left()) / r.width(), (r.bottom() - pt.y()) / r.height() * self._top()

	def _curve(self):
		if self._cache is None:
			xs = [i / 255 for i in range(256)]
			edge = self.edge()
			self._cache = (xs, self.glass.edgeHeight(edge, xs), self.glass.edgeTable(edge))
		return self._cache

	def _hit(self, pos):
		for i, (x, h) in enumerate(self._points):
			c = self.toPx(*self.toBevel(x, h))
			if abs(c.x() - pos.x()) < 9 and abs(c.y() - pos.y()) < 9:
				return i
		return None

	# -- paint ------------------------------------------------------------------------------------------------------

	def paintEvent(self, e):
		p = QPainter(self)
		p.setRenderHint(QPainter.RenderHint.Antialiasing)
		r = self.plot()
		p.fillRect(r, QColor(24, 24, 28))
		p.setPen(QPen(QColor(70, 70, 80), 1, Qt.PenStyle.DotLine))
		for k in (0.25, 0.5, 0.75):
			p.drawLine(self.toPx(k, 0), self.toPx(k, self._top()))
			p.drawLine(QPointF(r.left(), r.bottom() - k * r.height()), QPointF(r.right(), r.bottom() - k * r.height()))
		p.setPen(QPen(QColor(110, 110, 120), 1))
		p.drawRect(r)
		xs, hs, snell = self._curve()
		# the Snell landing offset, scaled to its own peak: where the light bends (faint orange)
		peak = float(max(snell.max(), 1e-9))
		bend = QPainterPath()
		for i, x in enumerate(xs):
			pt = self.toPx(x, float(snell[i]) / peak * self._top())
			bend.moveTo(pt) if i == 0 else bend.lineTo(pt)
		p.setPen(QPen(QColor(240, 170, 70, 110), 1.5))
		p.drawPath(bend)
		curve = QPainterPath()
		for i, x in enumerate(xs):
			pt = self.toPx(x, float(hs[i]))
			curve.moveTo(pt) if i == 0 else curve.lineTo(pt)
		p.setPen(QPen(QColor(110, 200, 255) if self._shape is None else QColor(150, 170, 190), 2))
		p.drawPath(curve)
		p.setPen(QColor(150, 150, 160))
		p.drawText(QPointF(r.left() + 4, r.top() + 12), 'h(x)' + ('' if self._shape is None else f' · {self._label()}') + ('' if (self._w, self._h) == (1.0, 1.0) else f'  w {self._w:.2f} h {self._h:.2f}'))
		if self._w < 1.0:
			p.setPen(QPen(QColor(110, 110, 120), 1, Qt.PenStyle.DashLine))
			p.drawLine(self.toPx(self._w, 0), self.toPx(self._w, self._top()))
		p.drawText(QPointF(r.left(), r.bottom() + 14), 'rim')
		p.setPen(QColor(240, 170, 70, 170))
		p.drawText(QPointF(r.center().x() - 40, r.bottom() + 14), 'Snell offset')
		p.setPen(QColor(150, 150, 160))
		p.drawText(QPointF(r.right() - 18, r.bottom() + 14), 'flat')
		p.setPen(QPen(QColor(255, 255, 255), 1.5))
		for i, (x, h) in enumerate([(0.0, 0.0), *self._points, (1.0, 1.0)]):
			pinned = i in (0, len(self._points) + 1)
			p.setBrush(QColor(90, 90, 100) if pinned else QColor(255, 220, 80) if i - 1 == self._hover else QColor(110, 200, 255))
			p.drawEllipse(self.toPx(*self.toBevel(x, h)), 4.5, 4.5)

	def _label(self):
		return self._shape if isinstance(self._shape, str) else str(self._shape)

	# -- mouse ------------------------------------------------------------------------------------------------------

	def mousePressEvent(self, e):
		i = self._hit(e.position())
		if e.button() == Qt.MouseButton.RightButton:
			if i is not None:
				self._remove(i)
			return
		if e.button() == Qt.MouseButton.LeftButton and i is not None:
			self._drag = i

	def _remove(self, i):
		self._own()
		del self._points[i]
		self._hover = self._drag = None
		self._emit(True)

	def mouseDoubleClickEvent(self, e):
		if e.button() != Qt.MouseButton.LeftButton:
			return
		i = self._hit(e.position())
		if i is not None:
			self._remove(i)
			return
		bx, _ = self.fromPx(e.position())
		x = bx / self._w
		if not GAP < x < 1 - GAP or any(abs(x - px) < GAP for px, _ in self._points):
			return
		h = float(self.glass.pchip([0.0, *[q[0] for q in self._points], 1.0], [0.0, *[q[1] for q in self._points], 1.0], [x])[0])
		self._own()
		lower = max([0.0, *[q[1] for q in self._points if q[0] < x]])
		upper = min([1.0, *[q[1] for q in self._points if q[0] > x]])
		self._points = sorted([*self._points, (x, min(max(h, lower), upper))])
		self._emit(True)

	def mouseMoveEvent(self, e):
		if self._drag is None:
			hit = self._hit(e.position())
			if hit != self._hover:
				self._hover = hit
				self.update()
			return
		i = self._drag
		self._own()
		bx, bh = self.fromPx(e.position())
		x, h = bx / self._w, bh / self._h
		lo = (self._points[i - 1][0] if i else 0.0) + GAP
		hi = (self._points[i + 1][0] if i + 1 < len(self._points) else 1.0) - GAP
		hlo = self._points[i - 1][1] if i else 0.0
		hhi = self._points[i + 1][1] if i + 1 < len(self._points) else 1.0
		self._points[i] = (min(max(x, lo), hi), min(max(h, hlo), hhi))
		self._hover = i
		self._emit(False)

	def mouseReleaseEvent(self, e):
		if self._drag is not None:
			self._drag = None
			self._emit(True)
