"""The painted sky and the room behind the slab wall: the Qt-free picture maths."""
import numpy as np
import pytest

from LevityDash.lib.ui.slabs.ground import STOPS, _weights, paintGround
from LevityDash.lib.ui.slabs.skypaint import _hash, moonVeil, paintSky, skyWeights, sunStops, sunStrength


def test_the_noise_hash_is_the_pages():
	def page(x, y):
		h = (x*374761393 + y*668265263) & 0xffffffff
		h = ((h ^ (h >> 13))*1274126177) & 0xffffffff
		return ((h ^ (h >> 16)) & 0xffffffff)/4294967295

	points = [(0, 0), (1, 2), (37, 91), (-3, 5), (1000, -1000)]
	x = np.array([p[0] for p in points]).astype(np.int32).astype(np.uint32)
	y = np.array([p[1] for p in points]).astype(np.int32).astype(np.uint32)
	assert _hash(x, y) == pytest.approx([page(*p) for p in points], abs=1e-6)


@pytest.mark.parametrize('sun, day', [(-30, False), (0, False), (30, True), (None, False), (None, True)])
def test_ground_has_its_size_and_is_the_same_each_time(sun, day):
	a = paintGround(320, 200, sun, day)
	assert a.shape == (200, 320, 3) and a.dtype == np.uint8
	assert np.array_equal(a, paintGround(320, 200, sun, day))


def test_each_theme_keeps_to_its_own_palettes():
	for sun in range(-40, 61, 3):
		dark, light = _weights(sun, False), _weights(sun, True)
		assert dark.get('day', 0) == 0 and light.get('night', 0) == 0
		assert sum(dark.values()) == pytest.approx(1) and sum(light.values()) == pytest.approx(1)
	assert _weights(-20, False)['night'] == 1 and _weights(0, False)['dusk'] == 1 and _weights(20, True)['day'] == 1
	assert set(STOPS) == {'night', 'dusk', 'day', 'pale'}


@pytest.mark.parametrize('sun, name', [(-40, 'night'), (0, 'dusk'), (25, 'day'), (None, 'day')])
def test_the_three_reference_skies_are_whole_palettes(sun, name):
	assert skyWeights(sun) == {name: 1.0}


def test_palettes_blend_without_a_jump():
	before = paintSky(98, 92, -12, 30, scale=1).astype(int)
	for sun in np.arange(-11.5, 16, .5):
		after = paintSky(98, 92, float(sun), 30, scale=1).astype(int)
		assert np.abs(after - before)[..., :3].mean() < 8
		before = after


@pytest.mark.parametrize('sun', (None, -40, -6, 0, 5, 40))
@pytest.mark.parametrize('cover', (None, 0, 60, 100, 250, -4))
def test_sky_paints_for_anything_and_melts_away_at_the_foot(sun, cover):
	sky = paintSky(196, 184, sun, cover)
	assert sky.shape == (184, 196, 4) and sky.dtype == np.uint8
	assert sky[0, :, 3].min() > 200 and sky[-10:, :, 3].max() == 0


def test_a_lid_of_cloud_takes_the_blue_out():
	clear, lid = (paintSky(196, 184, 30, c)[:90, :, :3].astype(float) for c in (0, 100))
	blueness = lambda a: (a[..., 2] - a[..., 0]).mean()
	assert blueness(lid) < .5*blueness(clear)


def test_cloud_hides_the_sun_and_veils_the_moon():
	assert sunStrength(30, 0) == 1 and sunStrength(30, 100) < .05
	assert sunStrength(0, 0) == 0 and sunStrength(None, None) == 1
	assert moonVeil(50, 0).min() == 1 and moonVeil(50, 100).min() < .6
	assert [p for p, _ in sunStops(2)] == [0, .13, .3, 1] and sunStops(40)[0][1] == (255, 252, 240, 1.0)
