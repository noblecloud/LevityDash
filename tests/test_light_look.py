"""The look of the light (`lib/light.py`): its colour through the day, how long and soft a shadow is for the sun's
height, and the surface light a bevel or goo takes. Pure Python."""
from LevityDash.lib import light as lightlib
from LevityDash.lib.light import Light


def test_a_low_sun_is_warm_noon_is_near_white_and_night_is_cool():
	low = lightlib.tint(Light(100, 2, 0.8, 'sun'))
	noon = lightlib.tint(Light(180, 60, 1, 'sun'))
	night = lightlib.tint(Light(0, 0, 0, 'none'))
	moon = lightlib.tint(Light(200, 30, 0.3, 'moon'))
	assert low[0] > low[1] > low[2]                 # orange
	assert min(noon) > 0.8 and noon[0] - noon[2] < low[0] - low[2]  # near white: warmer at the horizon
	assert night[2] > night[0] and moon[2] > moon[0]  # blue
	assert sum(night) < sum(noon)                   # dim
	assert lightlib.tint(lightlib.fixed('top-left')) == (1.0, 1.0, 1.0)


def test_shadows_get_longer_and_softer_as_the_sun_gets_lower():
	heights = (5, 20, 45, 80)
	reaches = [lightlib.reach(Light(180, a, 1, 'sun')) for a in heights]
	softs = [lightlib.soften(Light(180, a, 1, 'sun')) for a in heights]
	assert reaches == sorted(reaches, reverse=True) and reaches[0] > 1.3 and reaches[-1] < 0.5
	assert softs == sorted(softs, reverse=True) and softs[0] > 2.0 and softs[-1] < 1.05


def test_a_surface_light_never_goes_flat():
	assert lightlib.surface(Light(0, 0, 0, 'none')).strength >= 0.6
	dusk = lightlib.surface(Light(260, 1, 0.55, 'sun'))
	assert dusk.azimuth == 260 and dusk.altitude >= 12 and dusk.strength >= 0.6
	pinned = lightlib.fixed('top')
	assert lightlib.surface(pinned) is pinned


def test_an_overcast_sky_fades_and_spreads_shadows():
	sun = Light(180, 40, 1, 'sun')
	try:
		lightlib.setSky(direct=600, diffuse=100)
		clear = (lightlib.shadowStrength(sun), lightlib.soften(sun))
		lightlib.setSky(direct=20, diffuse=180)
		grey = (lightlib.shadowStrength(sun), lightlib.soften(sun))
		assert clear[0] > 0.95 and grey[0] < 0.25
		assert grey[1] > 3 * clear[1]
		lightlib.setSky(cover=95)                 # no irradiance: the cover alone
		assert lightlib.overcast() > 0.8
		lightlib.setSky(cover=30)
		assert lightlib.overcast() == 0.0
	finally:
		lightlib.setSky()


def test_an_overcast_sunrise_is_cool_not_yellow():
	dawn = Light(100, 3, 0.9, 'sun')
	try:
		lightlib.setSky(direct=500, diffuse=80)
		clear = lightlib.tint(dawn)
		lightlib.setSky(direct=5, diffuse=60)
		grey = lightlib.tint(dawn)
		assert clear[0] > clear[2] + 0.3            # warm under a clear sky
		assert grey[2] >= grey[0]                   # cool under cloud
	finally:
		lightlib.setSky()
