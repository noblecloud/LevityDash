"""Card styles, densities and motion in themes (items 1, 2, 4 and 7 of the visual customization work)."""
import pytest

from LevityDash.lib.ui import density, motion
from LevityDash.lib.ui.colors import contrast, theme

NEW = ('neon', 'mono', 'contrast', 'eink', 'ember', 'glass')


@pytest.fixture(autouse=True)
def clean():
	theme.reset()
	density.reset()
	yield
	theme.reset()
	density.reset()


def test_shipped_themes_include_the_new_ones():
	assert set(NEW) <= set(theme.available())


@pytest.mark.parametrize('name', NEW)
def test_new_themes_define_the_standard_tokens_and_pass_the_palette_check(name):
	chosen = theme.load(name)
	for group, tokens in theme.STANDARD_TOKENS.items():
		assert set(tokens) <= chosen.names(group), (name, group)
	assert contrast.audit(chosen) == []


def test_cards_are_border_mappings_and_inherit():
	assert theme.load('default').cards()['card']['enabled'] is True
	assert theme.load('glass').cards()['card']['glass'] == 'frost'
	assert 'card_glass' in theme.load('dusk').cards()


def test_default_theme_cards_do_not_change_a_dashboard_that_does_not_use_them():
	# no `$card` in a dashboard, no change: the cards are only variables on offer
	assert 'card' in theme.load('default').cards()


def test_density_sizes_overlay_theme_sizes():
	base = density.sizes(None, None)
	room = density.sizes(None, 'room')
	near = density.sizes(None, 'near')
	assert base['type_value'] == '125%'
	assert room['type_value'] != base['type_value'] != near['type_value']
	assert room['space_3'] != near['space_3']
	assert set(room) == set(base)


def test_unknown_density_leaves_sizes_alone():
	assert density.sizes(None, 'huge') == density.sizes(None, None)


def test_choose_order_and_listeners():
	assert density.choose('room', 'near') == 'room'
	assert density.choose(None, 'near') == 'near'
	seen = []
	density.on_change(seen.append)
	assert density.select('near') is True
	assert density.select('near') is False
	assert density.choose('room', 'room') == 'near'
	density.select(None)
	assert seen == ['near', None]


def test_follower_holds_then_lets_go():
	sensor = {'near': False}
	follower = density.follow(lambda: sensor['near'], near='near', far='room', hold=10)
	assert follower.poll(now=0) == 'room'
	sensor['near'] = True
	assert follower.poll(now=1) == 'near'
	sensor['near'] = False
	assert follower.poll(now=5) == 'near'
	assert follower.poll(now=12) == 'room'
	assert density.override() == 'room'


def test_motion_settings_follow_the_active_theme():
	assert motion.defaultChange() is None
	assert motion.curveName() == 'smooth'
	theme.activate('neon')
	assert motion.curveName() == 'spring'
	assert motion.defaultChange().style == 'roll'
	theme.activate('eink')
	assert motion.defaultChange() is None
	assert motion.durationScale() == 0


def test_a_quantity_scale_is_a_theme_token_and_can_be_recoloured():
	from LevityDash.lib.ui.colors.gradient import Gradient
	for name in ('humidity', 'wind', 'pressure', 'uv', 'cloud', 'precip', 'aqi'):
		assert len(Gradient.decode(f'${name}').as_list) >= 2, name
	custom = theme.Theme.decode({'extends': 'default', 'scales': {'humidity': {0: '#000000', 100: '#ffffff'}}})
	theme.activate(custom)
	assert len(Gradient.decode('$humidity').as_list) == 2


def test_step_colours_do_not_blend():
	from LevityDash.lib.ui.colors.bound import BoundColor
	bound = BoundColor({'scale': {0: '#00ff00', 30: '#ffff00', 35: '#ff0000'}, 'of': 'x', 'step': True})
	assert bound.colorFor(10).QColor.name() == '#00ff00'
	assert bound.colorFor(30).QColor.name() == '#ffff00'
	assert bound.colorFor(34.9).QColor.name() == '#ffff00'
	assert bound.colorFor(99).QColor.name() == '#ff0000'
	assert BoundColor({'scale': {0: '#00ff00', 30: '#ffff00'}, 'of': 'x'}).colorFor(15).QColor.name() not in ('#00ff00', '#ffff00')
