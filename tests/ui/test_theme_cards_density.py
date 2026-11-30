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


NIGHT = """\
night: {spec}
items:
  - type: group
    geometry: {{x: 10%, y: 10%, width: 40%, height: 30%}}
    items: []
"""


def test_night_by_the_clock_dims_and_switches_the_theme(central, dashboard, tmp_path):
	path = tmp_path / 'night.levity'
	path.write_text(NIGHT.format(spec="{from: '00:00', to: '23:59', fade: 0, dim: 0.4}"))
	central._load(path, interactive=False)
	pump(dashboard.app, 1.0)
	assert theme.forced() is not None and theme.forced().name == 'ember'
	assert dashboard.scene._nightDim == pytest.approx(0.4)
	# a dashboard without `night:` ends it
	path.write_text(NIGHT.format(spec='null'))
	theme.set_night(None)
	central._load(path, interactive=False)
	pump(dashboard.app, 0.3)
	assert dashboard.scene._nightDim == 0 and theme.forced() is None


def test_raised_and_corners_come_through_a_card_style(central, dashboard, tmp_path):
	path = tmp_path / 'raised.levity'
	path.write_text(FILE.format(theme='default', density='null').replace('$card', '$card_raised'))
	central._load(path, interactive=False)
	pump(dashboard.app, 0.3)
	card = central.childPanels[0]
	assert card.borderProp.raised is not None
	assert card.borderProp.corners == 'squircle'
