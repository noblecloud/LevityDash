import pytest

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


def test_atmosphere_off_is_the_old_colour_and_on_is_mixed_with_overcast():
	low = L.Light(90, 2, 1, 'sun', 2)
	L.setAtmosphere(None)
	old = L.sky(low)
	L.setAtmosphere(0.0)
	assert L.sky(low) == old
	try:
		L.setAtmosphere(1.0)
		physical = L.sky(low)
		assert physical.key != old.key and physical.key[2] < 0.5 and max(physical.key) == 1.0
		L.setSky(cover=1.0)  # full overcast still pulls the colour to the cloud's own
		try:
			assert L.sky(low).key == pytest.approx(L.OVERCAST_KEY, abs=0.01)
		finally:
			L.setSky(cover=None)
	finally:
		L.setAtmosphere(None)
