"""Night mode: how dark it is from the sun or the clock, and when the theme flips."""
import pytest

from LevityDash.lib.ui import nightmode
from LevityDash.lib.ui.colors import theme


@pytest.fixture(autouse=True)
def clean():
	theme.reset()
	yield
	theme.reset()


def test_off_by_default_and_true_takes_the_defaults():
	assert nightmode.decode(None) is None and nightmode.decode(False) is None
	spec = nightmode.decode(True)
	assert spec.theme == 'ember' and spec.bySun and spec.sun == (0.0, -8.0) and 0 < spec.dim < 1


def test_the_themes_night_section_gives_defaults_and_the_dashboard_wins():
	chosen = theme.Theme.decode({'extends': 'default', 'night': {'theme': 'mono', 'dim': 0.5}})
	assert nightmode.decode(True, chosen).theme == 'mono'
	assert nightmode.decode({'dim': 0.1}, chosen).theme == 'mono'
	assert nightmode.decode({'theme': 'neon'}, chosen).theme == 'neon'


@pytest.mark.parametrize('bad', ['yes', {'colour': 'red'}, {'from': '22:00'}, {'sun': [-8, 0]}, {'from': '25:00', 'to': '06:00'}, {'sun': 3}])
def test_bad_specs_say_why(bad):
	with pytest.raises(nightmode.NightError):
		nightmode.decode(bad)


def test_sun_amount_is_smooth_between_the_heights():
	spec = nightmode.decode({'sun': [0, -8]})
	assert nightmode.amount(spec, 20) == 0
	assert nightmode.amount(spec, 0) == 0
	assert nightmode.amount(spec, -4) == pytest.approx(0.5)
	assert nightmode.amount(spec, -30) == 1
	assert nightmode.amount(spec, -2) < nightmode.amount(spec, -6)
	assert nightmode.amount(spec, None) == 0


def test_clock_amount_ramps_in_and_out_across_midnight():
	spec = nightmode.decode({'from': '22:00', 'to': '06:30', 'fade': 30})
	at = lambda h, m=0: nightmode.amount(spec, None, h * 60 + m)
	assert at(12) == 0
	assert at(23) == 1 and at(3) == 1
	assert 0 < at(22, 10) < 1
	assert at(21, 45) == 0
	assert 0 < at(6, 15) < 1 and at(6, 45) == 0


def test_hysteresis_does_not_flap():
	state = nightmode.Hysteresis()
	assert [state.update(x) for x in (0.2, 0.5, 0.56, 0.5, 0.46, 0.44, 0.5)] == [False, False, True, True, True, False, False]


def test_dim_follows_the_level():
	spec = nightmode.decode({'dim': 0.4})
	assert nightmode.dimFor(spec, 0) == 0 and nightmode.dimFor(spec, 1) == 0.4 and nightmode.dimFor(spec, 0.5) == pytest.approx(0.2)
	assert nightmode.decode({'dim': 5}).dim == 0.9


def test_night_theme_replaces_the_dashboards_until_the_day():
	theme.activate('neon')
	assert theme.active().name == 'neon'
	theme.set_night('ember')
	assert theme.active().name == 'ember' and theme.forced().name == 'ember'
	theme.set_night(None)
	assert theme.forced() is None and theme.active().name == 'default'  # the dashboard's own is applied again at the next load
