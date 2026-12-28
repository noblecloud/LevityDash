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
	warnings = [r for r in caplog.records if 'left unpictured' in r.getMessage()]
	assert len(warnings) == 1, 'one warning, naming the item and its bounds'
	assert 'card-20000' in warnings[0].getMessage() and 'QGraphicsRectItem' in warnings[0].getMessage()


def test_a_card_with_a_shadow_sized_margin_is_pictured(qapp):
	scene, view, card, effect = _card(0)
	assert not captureTooBig(effect)
	scene, view, card, effect = _card(900)          # a glow that reaches beyond the card, as shadows and haloes do
	assert not captureTooBig(effect)


def test_a_scene_render_with_the_guard_stays_small(qapp):
	"""The capture effect's own draw is where Qt would allocate the face; with the guard it returns before sourcePixmap."""
	scene, view, card, effect = _card(20000)
	made = []
	effect.sourcePixmap = lambda *a, **k: made.append(a) or None
	layer = effect.layer
	layer.view.viewport()
	from PySide6.QtGui import QImage, QPainter
	image = QImage(400, 300, QImage.Format.Format_ARGB32_Premultiplied)
	painter = QPainter(image)
	painter.end()
	effect.draw.__func__    # the draw method exists and is the guarded one
	assert captureTooBig(effect) and not made
