"""The cloud sky's light cache: the flags the host packs into the shader's data and what the bake and frame data make of them."""
from LevityDash.lib.ui.frontends.PySide.canvas import skydraw

BASE = ((640.0, 400.0, 1.3, 50125.0), (0.3, 0.7, 1.2, 1.0), (0.4, 0.1, 0.1, 0.0), (2.0 + 100 * 2, 0.15, 0.09, 12.5))


def withFlags(realism: float = 0.0):
	d1, d2, d3, d4 = BASE
	return (d1[0], d1[1], d1[2], d1[3] + 100000 * (1 + 4 * round(realism * 10))), d2, d3, d4


def test_off_by_default():
	assert skydraw.lightRequest(BASE) is None


def test_flags_carry_the_realism():
	assert skydraw.lightRequest(withFlags(0.0)) == 0.0
	assert skydraw.lightRequest(withFlags(0.6)) == 0.6


def test_bake_data_changes_only_the_mode():
	d1, d2, d3, d4 = skydraw.bakeData(withFlags(0.3))
	assert int(d4[0] // 100) % 10 == 3 and int(d4[0]) % 100 == 2
	assert (d1, d2, d3) == withFlags(0.3)[:3]
	full = (BASE[0], BASE[1], BASE[2], (2.0 + 0, 0.0, 0.0, 1.0))
	assert int(skydraw.bakeData(full)[3][0] // 100) % 10 == 4


def test_key_ignores_the_clock_but_not_the_sun():
	a = withFlags()
	moved = (a[0], a[1], a[2], (a[3][0], a[3][1], a[3][2], 99.0))
	assert skydraw.lightKey(a) == skydraw.lightKey(moved)
	sun = (a[0], (a[1][0], a[1][1] + 0.05, a[1][2], a[1][3]), a[2], a[3])
	assert skydraw.lightKey(a) != skydraw.lightKey(sun)


def test_frame_data_sets_flip_and_age_without_losing_the_wisp():
	d1 = skydraw.frameData(withFlags(0.2), True, 1.5)[0]
	assert abs(d1[2] % 4.0 - 1.3) < 1e-6 and int(d1[2] // 4.0) == 1500
	assert int(d1[3] // 100000) & 2 and int(d1[3] // 100000) & 1
	assert skydraw.withoutLight(skydraw.frameData(withFlags(0.2), True, 1.5))[0][3] == 50125.0


def test_noise_bake_is_mode_5_and_the_atlas_holds_both_pictures():
	d4 = skydraw.noiseData(withFlags(0.3))[3]
	assert int(d4[0] // 100) % 10 == 5 and int(d4[0]) % 100 == 2
	assert skydraw.ATLAS_SIZE == (skydraw.LIGHT_SIZE[0], skydraw.LIGHT_SIZE[1] + skydraw.NOISE_SIZE[1])
	assert int(skydraw.bakeData(withFlags(0.3), True)[0][3] // 100000) & 2
	assert not int(skydraw.bakeData(withFlags(0.3))[0][3] // 100000) & 2
