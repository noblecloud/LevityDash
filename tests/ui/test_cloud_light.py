"""The cloud sky's light cache: the flags the host packs into the shader's data and what the bake and frame data make of them."""
import math

from LevityDash.lib.ui.frontends.PySide.canvas import skydraw

BASE = ((640.0, 400.0, 1.3, 50125.0), (0.3, 0.7, 1.2, 1.0), (0.4, 0.1, 0.1, 0.0), (2.0 + 100 * 2, 0.15, 0.09, 12.5))


def withFlags(realism: float = 0.0, tile: bool = False):
	d1, d2, d3, d4 = BASE
	flags = 1 + 4 * round(realism * 10) + (skydraw.FLAG_NOISE_TILE if tile else 0)
	return (d1[0], d1[1], d1[2], d1[3] + 100000 * flags), d2, d3, d4


def test_off_by_default():
	assert skydraw.lightRequest(BASE) is None


def test_flags_carry_the_realism():
	assert skydraw.lightRequest(withFlags(0.0)) == 0.0
	assert skydraw.lightRequest(withFlags(0.6)) == 0.6
	assert skydraw.lightRequest(withFlags(1.0)) == 1.0


def test_noise_tile_flag_is_its_own_bit_and_leaves_the_realism_alone():
	assert skydraw.FLAG_NOISE_TILE == 64
	assert skydraw.lightRequest(withFlags(0.6, tile=True)) == 0.6
	assert skydraw.lightRequest(withFlags(1.0, tile=True)) == 1.0
	top = max(skydraw.FLAG_CACHE | skydraw.FLAG_FLIP | skydraw.FLAG_NOISE_TILE | 4 * 10, 0)
	assert top * 100000 + 99999 < 2 ** 24  # the flags ride in a float32 with the view code: every integer stays exact
	assert skydraw.lightKey(withFlags(0.6, tile=True)) != skydraw.lightKey(withFlags(0.6))
	assert skydraw.lightKey(withFlags(0.6)) != skydraw.lightKey(withFlags(0.5))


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
	assert skydraw.ATLAS_SIZE == (skydraw.LIGHT_SIZE[0], skydraw.LIGHT_SIZE[1] + skydraw.NOISE_SIZE[1] + skydraw.LIGHT_SIZE[1])
	assert skydraw.PAGE2_ROW == skydraw.LIGHT_SIZE[1] + skydraw.NOISE_SIZE[1]
	assert int(skydraw.bakeData(withFlags(0.3), True)[0][3] // 100000) & 2
	assert not int(skydraw.bakeData(withFlags(0.3))[0][3] // 100000) & 2


def test_second_page_bake_is_mode_6_or_7_with_the_same_flags():
	d1, d2, d3, d4 = skydraw.bakeData2(withFlags(0.3, tile=True), True)
	assert int(d4[0] // 100) % 10 == 6 and int(d4[0]) % 100 == 2
	assert int(d1[3] // 100000) & skydraw.FLAG_FLIP and int(d1[3] // 100000) & skydraw.FLAG_NOISE_TILE
	full = (BASE[0], BASE[1], BASE[2], (2.0, 0.0, 0.0, 1.0))
	assert int(skydraw.bakeData2(full)[3][0] // 100) % 10 == 7


def test_sky_source_packs_the_noise_tile_option():
	from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource
	source = SkySource(None)
	source.o['cloud-light-cache'] = True
	source.o['cloud-realism'] = 0.6
	plain = source._skyData(640, 400, 2)
	assert skydraw.lightRequest(plain) == 0.6 and not int(plain[0][3] // 100000) & skydraw.FLAG_NOISE_TILE
	source.o['cloud-noise-tile'] = True
	tiled = source._skyData(640, 400, 2)
	assert skydraw.lightRequest(tiled) == 0.6 and int(tiled[0][3] // 100000) & skydraw.FLAG_NOISE_TILE
	assert tiled[0][3] % 100000 == plain[0][3] % 100000
	source.o['cloud-light-cache'] = False
	assert skydraw.lightRequest(source._skyData(640, 400, 2)) is None


def test_noise_tile_frames_use_the_tile_build_of_the_shader():
	"""Value noise from the tile is its own build of the shader (a compile-time branch: carrying both in one made the compile 3x longer)."""
	import os
	from LevityDash.lib.ui.frontends.PySide.canvas import skythread
	assert os.path.exists(skythread.SHADER) and os.path.exists(skythread.TILE_SHADER)
	assert open(skythread.SHADER, 'rb').read() != open(skythread.TILE_SHADER, 'rb').read()
	worker = skythread.RhiWorker.__new__(skythread.RhiWorker)
	worker.brush, worker.tileBrush = 'plain', None
	assert worker._brushFor(withFlags(0.6)) == 'plain'
	assert worker._brushFor(BASE) == 'plain'


def moved(data, wind=0.0, cover=0.0, sun=0.0, speed=0.0):
	d1, d2, d3, d4 = data
	return d1, (d2[0], d2[1] + sun, d2[2] + wind, d2[3] + speed), (d3[0], d3[1] + cover, d3[2], d3[3]), d4


def test_key_is_coarse_for_gusty_live_data():
	a = withFlags(0.3)
	assert skydraw.lightKey(a)[1] == skydraw.lightKey(moved(a, speed=0.8))[1]  # the wind's speed is not in the key
	assert skydraw.lightKey(a) == skydraw.lightKey(moved(a, wind=0.04))
	assert skydraw.lightKey(a) == skydraw.lightKey(moved(a, cover=0.03))
	assert skydraw.lightKey(a) != skydraw.lightKey(moved(a, wind=0.4))
	assert skydraw.lightKey(a) != skydraw.lightKey(moved(a, cover=0.15))


def test_rebake_is_throttled_unless_the_sky_jumps():
	a = withFlags(0.3)
	key = skydraw.lightKey(a)
	assert skydraw.rebakeDue(None, a, None, 0.0)
	assert not skydraw.rebakeDue(a, moved(a, speed=1.0), key, 5.0)
	changed = moved(a, cover=0.15)
	assert skydraw.lightKey(changed) != key
	assert not skydraw.rebakeDue(a, changed, key, 5.0)  # a new key inside 15 s waits
	assert skydraw.rebakeDue(a, changed, key, 15.5)
	assert skydraw.rebakeDue(a, moved(a, cover=0.3), key, 1.0)  # a cover jumped by more than 0.25
	assert skydraw.rebakeDue(a, moved(a, sun=math.radians(2.5)), key, 1.0)
	assert not skydraw.rebakeDue(a, moved(a, sun=math.radians(0.5)), key, 1.0)
	assert skydraw.rebakeDue(a, a, key, 61.0)  # the interval
	assert skydraw.rebakeDue(a, withFlags(0.4), key, 1.0)  # a structural change never waits


def test_page_two_is_only_baked_with_realism():
	assert not skydraw.lightRequest(withFlags(0.0))  # skythread._bakeLight skips the second page on this
	assert skydraw.lightRequest(withFlags(0.1))
	import inspect
	from LevityDash.lib.ui.frontends.PySide.canvas import skythread
	source = inspect.getsource(skythread.RhiWorker._bakeLight)
	assert source.index('if skydraw.lightRequest(data):') < source.index('bakeData2')
