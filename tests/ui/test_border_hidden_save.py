"""A card hidden by `when:` (or a radar with no rain) still has its border in a save."""
import pytest

from tests.conftest import pump
from LevityDash.lib.ui.frontends.PySide.Modules import Panel


@pytest.fixture
def box(dashboard):
	item = Panel(parent=dashboard.scene.base, geometry={'x': '10%', 'y': '10%', 'width': '40%', 'height': '30%'})
	yield item
	if item.scene() is not None:
		item.scene().removeItem(item)


def test_a_hidden_card_keeps_its_border_in_a_save(dashboard, box):
	box.state = {'border': {'enabled': True, 'radius': '12%', 'weight': 0, 'fill': '#ffffff22'}}
	pump(dashboard.app, 0.2)
	assert box.borderProp.enabled is True
	box.setVisible(False)
	assert box.borderProp.enabled is True  # what a save reads: the card is only out of sight
