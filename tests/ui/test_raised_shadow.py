"""A raised card's shadow on the board: painted, moved by the sun, and never cast on the card beside it."""
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QStyleOptionGraphicsItem

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from tests.conftest import pump

BORDER = {'enabled': True, 'radius': '10%', 'weight': 0, 'fill': '#ffffff', 'raised': 'soft'}


@pytest.fixture
def cards(dashboard):
	pair = [Panel(parent=dashboard.scene.base, geometry={'x': x, 'y': '20%', 'width': '28%', 'height': '40%'}) for x in ('20%', '49%')]
	for card in pair:
		card.state = {'border': dict(BORDER)}
	pump(dashboard.app, 0.2)
	yield pair
	lightlib.override(None)
	for card in pair:
		if card.scene() is not None:
			card.scene().removeItem(card)


def paint(edge):
	"""The border alone on white, and a function giving how light it is at a place in the card, as shares of its size."""
	bounds = edge.boundingRect()
	image = QImage(bounds.size().toSize(), QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(QColor('white'))
	painter = QPainter(image)
	painter.translate(-bounds.topLeft())
	edge.paint(painter, QStyleOptionGraphicsItem())
	painter.end()
	rect = edge.path().boundingRect()

	def at(x, y):
		where = QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height()) - bounds.topLeft()
		return image.pixelColor(where.toPoint()).lightness()
	return at


def test_the_shadow_follows_the_sun_and_is_built_again(dashboard, cards):
	edge = cards[0].borderProp
	lightlib.override(lightlib.Light(180, 45, 1, 'sun'))
	at = paint(edge)
	assert at(0.5, 1.03) < 235 and at(0.5, 0.5) == 255
	first = edge._shadow
	paint(edge)
	assert edge._shadow is first
	lightlib.override(lightlib.Light(90, 5, 1, 'sun'))
	paint(edge)
	assert edge._shadow is not first
	pump(dashboard.app, 0.05)


def test_a_card_does_not_shade_the_card_beside_it(dashboard, cards):
	lightlib.override(lightlib.Light(180, 45, 1, 'sun'))
	left, right = (card.borderProp for card in cards)
	gap = right.sceneBoundingRect()
	assert gap.intersects(left.sceneBoundingRect())
	assert paint(right)(-0.08, 0.5) == 255        # on the left card
	assert paint(right)(-0.018, 0.5) < 250        # in the gap between them
