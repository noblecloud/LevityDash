from types import SimpleNamespace

from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene

from LevityDash.lib.ui.frontends.PySide.canvas import quickboard


class _Layer(QGraphicsRectItem):
	opaque = True

	def quickOpaque(self):
		return self.opaque


def _board(scene, *layers):
	QuickBoard = quickboard.QuickBoard
	fake = SimpleNamespace(_layers={id(i): {'item': i} for i in layers}, view=SimpleNamespace(scene=lambda: scene))
	return lambda rect: QuickBoard._coveredByLayer(fake, rect)


def _scene():
	scene = QGraphicsScene(0, 0, 400, 300)
	ground = scene.addRect(0, 0, 400, 300)
	layer = _Layer(50, 50, 200, 200)
	layer.setZValue(1)
	scene.addItem(layer)
	return scene, ground, layer


def test_a_rect_inside_an_opaque_top_layer_is_covered(qapp):
	scene, _, layer = _scene()
	covered = _board(scene, layer)
	assert covered(QRectF(60, 60, 50, 50))
	assert not covered(QRectF(10, 10, 100, 100))   # reaches outside the layer
	layer.opaque = False
	assert not covered(QRectF(60, 60, 50, 50))     # the map does not hide the ground yet


def test_an_item_above_the_layer_or_a_faded_layer_is_not_covered(qapp):
	scene, _, layer = _scene()
	covered = _board(scene, layer)
	above = scene.addRect(70, 70, 30, 30)
	above.setZValue(2)
	assert not covered(QRectF(75, 75, 10, 10))
	assert covered(QRectF(150, 150, 10, 10))
	layer.setOpacity(0.5)
	assert not covered(QRectF(150, 150, 10, 10))
	layer.setOpacity(1.0)
	layer.hide()
	assert not covered(QRectF(150, 150, 10, 10))


def test_when_the_layer_stops_hiding_the_ground_the_skipped_area_is_marked(qapp):
	QuickBoard = quickboard.QuickBoard
	scene, _, layer = _scene()
	marked = []
	entry = {'item': layer}
	fake = SimpleNamespace(_layers={id(layer): entry}, view=SimpleNamespace(scene=lambda: scene, mapFromScene=lambda r: SimpleNamespace(boundingRect=lambda: r.toRect())),
	                       _markView=lambda area: marked.append(area), update=lambda: marked.append('update'))
	assert QuickBoard._coveredByLayer(fake, QRectF(60, 60, 20, 20)) and entry['opaque'] is True   # a change under the map is skipped
	QuickBoard._watchCover(fake, entry)
	assert marked == []                                  # still hiding the ground: nothing to do
	layer.opaque = False                                 # a base tile went missing; the paint says so only now
	QuickBoard._watchCover(fake, entry)
	assert marked[0].x() <= 50 and marked[0].width() >= 200 and marked[-1] == 'update'   # the layer's whole area, painted by the next sync
	marked.clear()
	QuickBoard._watchCover(fake, entry)
	assert marked == []                                  # once
