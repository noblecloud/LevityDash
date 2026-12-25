"""Dev-only: pictures of single items of the preview scene: what a drag moves, what it moves over, and where ink is."""
from contextlib import contextmanager
from typing import Optional, Tuple

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QImage, QPainter
from PySide6.QtWidgets import QGraphicsItem

#: How far outside its box an item's ink may reach (glows, shadows, the goo's icon), in board px.
PAD = 60

# Called on the class: an item may have a setting of the same name (a map's `opacity`), which hides the method.
_opacity, _setOpacity = QGraphicsItem.opacity, QGraphicsItem.setOpacity


def _render(scene, source: QRectF, scale: float) -> QImage:
	image = QImage((source.size() * scale).toSize(), QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(Qt.GlobalColor.transparent)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	scene.render(painter, QRectF(image.rect()), source)
	painter.end()
	return image


@contextmanager
def _alone(scene, item):
	"""Only `item` and what is inside it paints: no ground, no ancestors, no other items."""
	# Qt keeps the first `drawBackground` it finds, so the ground is taken away through what that method calls.
	stand = {'backdrop': lambda *_: QBrush(Qt.GlobalColor.transparent), '_drawStars': lambda *_: None, '_nightDim': 0.0}
	saved = {n: scene.__dict__[n] for n in stand if n in scene.__dict__}
	scene.__dict__.update(stand)
	hidden, empty = [], []
	node = item
	while node is not None:
		parent = node.parentItem()
		for other in (parent.childItems() if parent is not None else [i for i in scene.items() if i.parentItem() is None]):
			if other is not node and other.isVisible():
				hidden.append((other, _opacity(other)))
				_setOpacity(other, 0)
		if parent is not None and not parent.flags() & QGraphicsItem.GraphicsItemFlag.ItemHasNoContents:
			parent.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, True)
			empty.append(parent)
		node = parent
	try:
		yield
	finally:
		for other, opacity in hidden:
			_setOpacity(other, opacity)
		for parent in empty:
			parent.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		for n in stand:
			scene.__dict__.pop(n, None)
		scene.__dict__.update(saved)


def alone(scene, item, scale: float = 2.0) -> Tuple[QImage, QRectF]:
	"""`item` on transparent and the scene rectangle the picture covers."""
	box = item.mapRectToScene(item.boundingRect() | item.childrenBoundingRect())
	box = box.adjusted(-PAD, -PAD, PAD, PAD).toAlignedRect()
	source = QRectF(box)
	with _alone(scene, item):
		return _render(scene, source, scale), source


def without(scene, item, scale: float = 2.0) -> QImage:
	"""The whole scene, `item` left out."""
	opacity = _opacity(item)
	_setOpacity(item, 0)
	try:
		return _render(scene, scene.sceneRect(), scale)
	finally:
		_setOpacity(item, opacity)


def ink(image: QImage, source: QRectF, floor: int = 110) -> Optional[QRectF]:
	"""The bounds of the pixels at least `floor` opaque (soft shadows and glows fall below it), in scene units."""
	alpha = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width(), 3]
	rows, cols = np.nonzero(alpha >= floor)
	if not len(rows):
		return None
	sx, sy = source.width() / image.width(), source.height() / image.height()
	return QRectF(source.x() + cols.min() * sx, source.y() + rows.min() * sy, (cols.max() + 1 - cols.min()) * sx, (rows.max() + 1 - rows.min()) * sy)
