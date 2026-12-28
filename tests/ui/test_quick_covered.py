from types import SimpleNamespace

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene

from LevityDash.lib.ui.frontends.PySide.canvas import quickboard

QB = quickboard.QuickBoard


def _scene():
	scene = QGraphicsScene(0, 0, 400, 300)
	scene.addRect(0, 0, 400, 300)
	layer = QGraphicsRectItem(50, 50, 200, 200)
	layer.setZValue(1)
	scene.addItem(layer)
	return scene, layer


def _board(scene, entry):
	return SimpleNamespace(_layers={1: entry}, view=SimpleNamespace(scene=lambda: scene))


def test_a_rect_inside_an_opaque_top_layer_is_covered(qapp):
	scene, layer = _scene()
	entry = {'item': layer, 'covers': QRectF(50, 50, 200, 200)}
	fake = _board(scene, entry)
	assert QB._coveredByLayer(fake, QRectF(60, 60, 50, 50))
	assert not QB._coveredByLayer(fake, QRectF(10, 10, 100, 100))   # reaches outside the layer
	entry['covers'] = None
	assert not QB._coveredByLayer(fake, QRectF(60, 60, 50, 50))     # its picture shows the ground somewhere


def test_an_item_above_the_layer_a_faded_or_hidden_layer_is_not_covered(qapp):
	scene, layer = _scene()
	fake = _board(scene, {'item': layer, 'covers': QRectF(50, 50, 200, 200)})
	above = scene.addRect(70, 70, 30, 30)
	above.setZValue(2)
	assert not QB._coveredByLayer(fake, QRectF(75, 75, 10, 10))
	assert QB._coveredByLayer(fake, QRectF(150, 150, 10, 10))
	layer.setOpacity(0.5)
	assert not QB._coveredByLayer(fake, QRectF(150, 150, 10, 10))
	layer.setOpacity(1.0)
	layer.hide()
	assert not QB._coveredByLayer(fake, QRectF(150, 150, 10, 10))


def test_the_picture_is_measured_for_full_opacity(qapp):
	scene, layer = _scene()
	local = QRectF(0, 0, 40, 30)
	image = QImage(40, 30, QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(QColor(10, 20, 30, 255))
	assert QB._opaqueArea(layer, local, image) is not None
	image.setPixelColor(0, 0, QColor(0, 0, 0, 0))             # a rounded corner
	assert QB._opaqueArea(layer, local, image) is None
	image.fill(QColor(10, 20, 30, 254))
	assert QB._opaqueArea(layer, local, image) is None
	assert QB._opaqueArea(layer, local, image.convertToFormat(QImage.Format.Format_Grayscale8)) is None   # a format it does not read: not opaque


def test_when_the_picture_stops_hiding_the_ground_the_area_is_marked_once(qapp):
	scene, layer = _scene()
	marked = []
	entry = {'item': layer, 'covers': QRectF(50, 50, 200, 200)}
	fake = SimpleNamespace(view=SimpleNamespace(mapFromScene=lambda r: SimpleNamespace(boundingRect=lambda: r.toRect())),
	                       _markView=lambda area: marked.append(area), update=lambda: marked.append('update'))
	QB._coverChanged(fake, entry, QRectF(50, 50, 200, 200))    # still opaque
	assert marked == []
	QB._coverChanged(fake, entry, None)                        # a base tile went missing: the scene change came first and was skipped
	assert marked[0].width() >= 200 and marked[-1] == 'update' and entry['covers'] is None
	marked.clear()
	QB._coverChanged(fake, entry, None)
	assert marked == []
