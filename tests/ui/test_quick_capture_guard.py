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
	from PySide6.QtGui import QImage, QPainter
	scene, view, card, effect = _card(20000)
	got = []

	class Probe(_Capture):
		def draw(self, painter):
			got.append(glassquick.clippedCapture(self))

	probe = Probe(effect.layer, card, 'probe')
	card.setGraphicsEffect(probe)
	image = QImage(400, 300, QImage.Format.Format_ARGB32_Premultiplied)
	painter = QPainter(image)
	scene.render(painter)
	painter.end()
	assert got and got[0] is not None
	picture, corner = got[0]
	assert picture.width() <= 100 + 256 + 2 and picture.height() <= 80 + 256 + 2
	assert picture.pixelColor(round(20 - corner.x() + 30), round(20 - corner.y() + 40)).red() == 200   # the card's own fill is in it
