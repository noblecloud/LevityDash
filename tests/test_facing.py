"""The one facing-direction resolver: precedence, compass parsing, and that unset changes nothing."""
import pytest

from LevityDash.lib import facing


def test_a_bearing_is_degrees_clockwise_from_north():
	assert facing.parseFacing(0) == 0.0
	assert facing.parseFacing(90) == 90.0
	assert facing.parseFacing(180) == 180.0
	assert facing.parseFacing(-90) == 270.0
	assert facing.parseFacing(450) == 90.0
	assert facing.parseFacing('350') == 350.0
	assert facing.parseFacing(12.5) == 12.5


def test_a_compass_point_is_its_bearing():
	assert facing.parseFacing('N') == 0.0
	assert facing.parseFacing('E') == 90.0
	assert facing.parseFacing('S') == 180.0
	assert facing.parseFacing('W') == 270.0
	assert facing.parseFacing('NE') == 45.0
	assert facing.parseFacing('SSW') == 202.5
	assert facing.parseFacing('NNW') == 337.5


def test_a_compass_point_may_be_written_out_or_lower_case():
	assert facing.parseFacing('north') == 0.0
	assert facing.parseFacing('south-west') == 225.0
	assert facing.parseFacing('North East') == 45.0
	assert facing.parseFacing('  ssw ') == 202.5


def test_unset_is_none():
	assert facing.parseFacing(None) is None
	assert facing.parseFacing('') is None
	assert facing.parseFacing('   ') is None


@pytest.mark.parametrize('value', ['souwest', 'north-by-north-west', 'up', 10j, True])
def test_anything_else_is_a_clear_error(value):
	with pytest.raises(facing.FacingError) as caught:
		facing.parseFacing(value, 'facing')
	message = str(caught.value)
	assert 'facing' in message and 'compass point' in message
	assert repr(value) in message


def test_the_item_wins_over_the_plugin_wins_over_the_global():
	assert facing.resolveFacing('N', 'S', global_='W') == 0.0
	assert facing.resolveFacing(None, 'S', global_='W') == 180.0
	assert facing.resolveFacing(None, None, global_='W') == 270.0


def test_nothing_set_returns_the_items_own_default():
	assert facing.resolveFacing(None, None, default=190.0, global_=None) == 190.0
	assert facing.resolveFacing({}, None, default=None, global_=None) is None


def test_a_setting_may_be_a_mapping_or_an_object():
	class Widget:
		facing = 'ESE'

	assert facing.resolveFacing({'facing': 'NNE'}, None, global_=None) == 22.5
	assert facing.resolveFacing(Widget(), None, global_=None) == 112.5
	assert facing.resolveFacing({'facing-direction': 'E'}, None, global_=None) == 90.0
	assert facing.resolveFacing({'star-view': 'south'}, None, global_=None) is None  # another key is not this one


def test_zero_is_a_setting_not_an_absence():
	assert facing.resolveFacing(0, 'S', global_='W') == 0.0
	assert facing.resolveFacing({'facing': 0}, None, global_='W') == 0.0


def test_an_unreadable_setting_names_its_level():
	with pytest.raises(facing.FacingError) as caught:
		facing.resolveFacing('souwest', None, global_=None)
	assert 'the item' in str(caught.value)
	with pytest.raises(facing.FacingError) as caught:
		facing.resolveFacing(None, 'souwest', global_=None)
	assert 'the plugin' in str(caught.value)
	with pytest.raises(facing.FacingError) as caught:
		facing.resolveFacing(None, None, global_='souwest')
	assert 'global' in str(caught.value)


def test_the_global_is_read_from_config_when_it_is_not_passed(monkeypatch):
	monkeypatch.setattr(facing, 'configuredFacing', lambda config=None: 'SW')
	assert facing.resolveFacing(None, None, default=0.0) == 225.0
	assert facing.resolveFacing(None, None, default=0.0, global_=None) == 0.0  # passed explicitly, config is not read


def test_the_sky_reads_its_own_section(monkeypatch):
	class Config:
		def get(self, section, key, fallback=None):
			return 'ENE' if (section, key) == ('Sky', 'facing') else fallback

	assert facing.skyFacing(Config()) == 'ENE'
	assert facing.skyFacing(object()) is None  # a config without the section is unset, not an error
