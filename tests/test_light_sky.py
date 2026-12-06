from LevityDash.lib import light as L


def test_low_sun_is_warm_high_sun_near_white():
	low = L.sky(L.Light(90, 2, 1, 'sun', 2))
	high = L.sky(L.Light(180, 40, 1, 'sun', 40))
	assert low.key[2] < 0.5 < high.key[2]
	assert high.level == 1.0


def test_night_is_dark_and_moon_cool():
	moon = L.sky(L.Light(200, 30, .3, 'moon', -30))
	assert moon.level == 0.0
	assert moon.key[2] == 1.0 and moon.key[0] < 1.0


def test_fixed_light_is_daylight():
	assert L.sky(L.fixed('top-left')).level == 1.0
