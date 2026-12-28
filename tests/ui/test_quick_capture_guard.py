import logging
from types import SimpleNamespace

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene, QGraphicsView

from LevityDash.lib.ui.frontends.PySide.canvas import glassquick
from LevityDash.lib.ui.frontends.PySide.canvas.glassquick import _Capture, captureTooBig


def _card(width):
	scene = QGraphicsScene(0, 0, 400, 300)
	view = QGraphicsView(scene)
	view.resize(400, 300)
	card = QGraphicsRectItem(20, 20, 100, 80)
	card.setBrush(QColor(200, 50, 50))
	scene.addItem(card)
	if width:
		reach = QGraphicsRectItem(-width / 2, 0, width, 10, card)   # the effect's "show everything" item
		reach.setPen(QColor(0, 0, 0, 0))
	layer = SimpleNamespace(view=view)
	effect = _Capture(layer, card, f'card-{width}')
	card.setGraphicsEffect(effect)
	return scene, view, card, effect


def test_an_item_twenty_thousand_units_wide_inside_a_card_is_not_pictured(qapp, caplog):
	glassquick._OVERSIZE_WARNED.clear()
	scene, view, card, effect = _card(20000)
	with caplog.at_level(logging.WARNING):
		assert captureTooBig(effect)
		assert captureTooBig(effect)
	warnings = [r for r in caplog.records if 'pictured from its own rectangle' in r.getMessage()]
	assert len(warnings) == 1, 'one warning, naming the item and its bounds'
	assert 'pictured from its own rectangle' in warnings[0].getMessage() and 'card-20000' in warnings[0].getMessage() and 'QGraphicsRectItem' in warnings[0].getMessage()


def test_a_card_with_a_shadow_sized_margin_is_pictured(qapp):
	scene, view, card, effect = _card(0)
	assert not captureTooBig(effect)
	scene, view, card, effect = _card(900)          # a glow that reaches beyond the card, as shadows and haloes do
	assert not captureTooBig(effect)


def test_the_card_is_still_pictured_from_its_own_rectangle(qapp):
	"""The picture is the card and 128 px around it, never the 20,000 units: the rest of the card still shows."""
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QImage, QPainter
	scene, view, card, effect = _card(20000)
	got = []

	class Probe(_Capture):
		def draw(self, painter):
			got.append(glassquick.clippedCapture(self))

	card.setGraphicsEffect(None)
	view.show()
	qapp.processEvents()
	probe = Probe(effect.layer, card, 'probe')
	card.setGraphicsEffect(probe)
	image = QImage(400, 300, QImage.Format.Format_ARGB32_Premultiplied)
	painter = QPainter(image)
	painter.setTransform(view.viewportTransform())
	scene.render(painter, QRectF(0, 0, 400, 300), QRectF(0, 0, 400, 300))
	painter.end()
	assert got and got[0] is not None
	picture, corner = got[0]
	assert picture.width() <= 100 + 256 + 2 and picture.height() <= 80 + 256 + 2
	card_in_view = view.mapFromScene(card.mapToScene(card.boundingRect().topLeft()))
	assert picture.pixelColor(round(card_in_view.x() - corner.x() + 30), round(card_in_view.y() - corner.y() + 40)).red() == 200   # the card's own fill is in it


def test_at_pixel_ratio_two_the_clipped_picture_matches_the_normal_one(qapp):
	"""Size, place and pixels of the clipped capture against Qt's own source picture of the same card, on a device with ratio 2."""
	import numpy as np
	from PySide6.QtCore import QPoint, QRectF, Qt
	from PySide6.QtGui import QImage, QPainter
	scene, view, card, effect = _card(0)
	card.setGraphicsEffect(None)   # (the view paints once on show: not with the capture effect)
	view.show()
	qapp.processEvents()   # laid out, so the scene sits in the view where mapFromScene says
	card.setBrush(QColor(200, 50, 50))
	inner = QGraphicsRectItem(30, 30, 40, 30, card)
	inner.setBrush(QColor(20, 90, 200))
	inner.setPen(QColor(0, 0, 0, 0))

	class Ratio:                      # the view as seen on a ratio-2 screen: only the ratio differs
		def __init__(self, real):
			self.real = real

		def devicePixelRatioF(self):
			return 2.0

		def __getattr__(self, name):
			return getattr(self.real, name)

	got = {}

	class Probe(_Capture):
		def draw(self, painter):
			offset = QPoint()
			normal = self.sourcePixmap(Qt.CoordinateSystem.DeviceCoordinates, offset, QGraphicsEffect.PixmapPadMode.NoPad).toImage()
			got['normal'], got['offset'] = normal.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied), offset
			got['clipped'] = glassquick.clippedCapture(self)

	from PySide6.QtWidgets import QGraphicsEffect
	probe = Probe(SimpleNamespace(view=Ratio(view)), card, 'ratio2')
	card.setGraphicsEffect(probe)
	image = QImage(800, 600, QImage.Format.Format_ARGB32_Premultiplied)
	image.setDevicePixelRatio(2.0)
	painter = QPainter(image)
	painter.setTransform(view.viewportTransform())   # the view's own place for the scene, as the viewport's painter has it
	scene.render(painter, QRectF(0, 0, 400, 300), QRectF(0, 0, 400, 300))
	painter.end()
	normal, offset = got['normal'], got['offset']
	clipped, corner = got['clipped']
	assert normal.devicePixelRatio() == 2.0 and normal.width() >= 200 and normal.height() >= 160, "Qt's picture of the card at ratio 2 is in device pixels"
	assert clipped.width() >= normal.width() and clipped.height() >= normal.height(), 'the clipped picture holds the card and its margin, in device pixels'
	# size and pixels: the card's ink in both, cut at its bounding box
	def ink(image):
		a = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)[:, :, 3]
		ys, xs = np.nonzero(a)
		return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
	nx0, ny0, nx1, ny1 = ink(normal)
	cx0, cy0, cx1, cy1 = ink(clipped)
	assert (cx1 - cx0, cy1 - cy0) == (nx1 - nx0, ny1 - ny0), 'the card has the same size in device pixels'
	a = np.frombuffer(normal.copy(nx0, ny0, nx1 - nx0, ny1 - ny0).constBits(), np.uint8).astype(int)
	b = np.frombuffer(clipped.copy(cx0, cy0, cx1 - cx0, cy1 - cy0).constBits(), np.uint8).astype(int)
	assert abs(a - b).max() <= 1, 'the same pixels'
	# place: the card lies where the view puts it, relative to the picture's corner, in device pixels
	card_in_view = view.mapFromScene(card.mapToScene(card.boundingRect().topLeft()))
	assert abs(cx0 - round((card_in_view.x() - corner.x()) * 2)) <= 2 and abs(cy0 - round((card_in_view.y() - corner.y()) * 2)) <= 2, 'the corner is where the face is put'
