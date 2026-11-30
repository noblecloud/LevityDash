"""A dashboard writes `border: $card` and `spacing: $space_3`; the theme and the density decide what they are."""
import pytest

from LevityDash import LevityDashboard
from LevityDash.lib.ui import density
from LevityDash.lib.ui.colors import theme
from tests.conftest import pump

FILE = """\
theme: {theme}
density: {density}
items:
  - type: group
    name: card-one
    geometry: {{x: 10%, y: 10%, width: 40%, height: 30%}}
    border: $card
    items: []
"""


@pytest.fixture
def central(dashboard):
	panel = LevityDashboard.CENTRAL_PANEL
	saved = panel.filePath
	yield panel
	density.reset()
	theme.reset()
	if saved is not None:
		panel._load(saved.path if hasattr(saved, 'path') else saved, interactive=False)
		pump(dashboard.app, 0.3)


def load(central, dashboard, tmp_path, **kw):
	path = tmp_path / 'cards.levity'
	path.write_text(FILE.format(**kw))
	central._load(path, interactive=False)
	pump(dashboard.app, 0.3)
	return central.childPanels[0]


def test_card_token_becomes_the_theme_border(central, dashboard, tmp_path):
	card = load(central, dashboard, tmp_path, theme='glass', density='null')
	assert card.borderProp.glass is not None and card.borderProp.glass.style == 'frost'
	card = load(central, dashboard, tmp_path, theme='default', density='null')
	assert card.borderProp.glass is None
	assert card.borderProp.enabled


def test_density_comes_from_the_file_and_select_wins(central, dashboard, tmp_path):
	load(central, dashboard, tmp_path, theme='default', density='near')
	assert central._sharedVars['space_3'] == '3mm'
	density.select('room')
	load(central, dashboard, tmp_path, theme='default', density='near')
	assert central._sharedVars['space_3'] == '6mm'
