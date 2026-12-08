from LevityDash.lib import upperair as ua

DRY = {300: (-50.0, 20.0, 30.0, 270.0), 250: (-55.0, 20.0, 35.0, 270.0), 200: (-58.0, 20.0, 30.0, 270.0)}
WET = {300: (-50.0, 90.0, 30.0, 270.0), 250: (-55.0, 90.0, 45.0, 250.0), 200: (-58.0, 90.0, 20.0, 290.0)}
WARM = {300: (-30.0, 90.0, 20.0, 0.0), 250: (-33.0, 90.0, 20.0, 0.0), 200: (-36.0, 90.0, 20.0, 0.0)}


def test_ice_ratio():
	assert abs(ua.iceRatio(0.0) - 1.0) < 0.01
	assert 1.45 < ua.iceRatio(-45.0) < 1.65


def test_dry_air_is_short_and_crisp():
	v = ua.look(DRY, 11000)
	assert v.life < 100 and v.fluff < 0.2


def test_wet_air_lasts_and_fluffs():
	v = ua.look(WET, 11000)
	assert v.life > 900 and v.fluff > 0.6 and v.spread > 2


def test_warm_air_forms_nothing():
	assert ua.look(WARM, 9000).life == 0.0


def test_no_data_is_none():
	assert ua.look(None, 11000) is None


def test_life_fits_the_shader_packing():
	assert ua.look(WET, 11000).life <= ua.MAX_LIFE


def test_parse():
	hours = ['2026-12-08T13:00', '2026-12-08T14:00']
	hourly = {'time': hours}
	for level in ua.LEVELS:
		for name in ua._VARS:
			hourly[f'{name}_{level}hPa'] = [1.0, 2.0]
	from datetime import datetime, timezone
	air = ua.parse({'hourly': hourly}, datetime(2026, 12, 8, 14, 20, tzinfo=timezone.utc))
	assert air[250][0] == 2.0
