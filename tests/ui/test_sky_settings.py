"""`[Sky]` engine settings, quality and feature switches: parsing, precedence (environment over file), the data the host hands the shader, and what the
shader and the Rust engine have to agree on (the `DIS_` bits, the `Q_` names)."""
import re
from pathlib import Path

import pytest

from LevityDash.lib.ui.frontends.PySide.canvas import skysource, skywire
from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource

SHADER = Path(skysource.__file__).parent / 'shaders' / 'clouds.frag'
RUST = Path(skysource.__file__).parents[7] / 'tools' / 'skyrender' / 'src' / 'sky.rs'


# -- engine settings ---------------------------------------------------------------------------------------------------------

def test_engine_defaults_change_nothing():
	options = skywire.engineOptions({}, {})
	assert options == {'sky-engine': 'python', 'engine-nice': 15, 'engine-reproject': 0, 'engine-reproject-blend': 0.25, 'engine-bake-slices': 12, 'engine-chunks': 1, 'engine-piece-ms': 0.0, 'engine-yield-ratio': 0.0, 'engine-yield-ms': 0.0, 'engine-log': False, 'cloud-quality': 'high', 'cloud-clumps': 1.5, 'cloud-natural': 0.0, 'cloud-form': 0.0, 'cloud-form-size': 7.0, 'cloud-puff': 11.0, 'cloud-texture': 0.6, 'cloud-side': False, 'cloud-side-smooth': 0.5, 'cloud-side-edge': 1.0, 'cloud-side-quality': 'light'}
	assert skywire.engineEnv({}, {}) == {}, 'no setting in the file: the child is started exactly as before'
	assert skywire.serviceCommand('gl', 0, 'python')[0:2] != ['wgpu']


def test_engine_file_values_become_the_childs_environment():
	sky = {'sky-engine': 'wgpu', 'engine-nice': 5, 'engine-reproject': 4, 'engine-reproject-blend': 0.4, 'engine-bake-slices': 6, 'engine-chunks': 8, 'engine-yield-ratio': 1.5, 'engine-yield-ms': 2, 'engine-log': True, 'cloud-quality': 'Ultra'}
	assert skywire.engineName(sky, {}) == 'wgpu'
	assert skywire.engineEnv(sky, {}) == {'LEVITY_SKYRENDER_NICE': '5', 'LEVITY_SKYRENDER_REPROJECT': '4', 'LEVITY_SKYRENDER_REPROJECT_BLEND': '0.4',
	                                      'LEVITY_SKYRENDER_BAKE_SLICES': '6', 'LEVITY_SKYRENDER_CHUNKS': '8', 'LEVITY_SKYRENDER_YIELD_RATIO': '1.5', 'LEVITY_SKYRENDER_YIELD_MS': '2.0', 'LEVITY_SKYRENDER_LOG': '1', 'LEVITY_CLOUD_QUALITY': 'ultra'}


def test_the_environment_outranks_the_file():
	sky = {'sky-engine': 'wgpu', 'engine-reproject': 4, 'engine-nice': 5, 'cloud-quality': 'low'}
	environ = {'LEVITY_SKY_ENGINE': 'python', 'LEVITY_SKYRENDER_REPROJECT': '2', 'LEVITY_CLOUD_QUALITY': 'ultra'}
	options = skywire.engineOptions(sky, environ)
	assert options['sky-engine'] == 'python' and options['engine-reproject'] == 2 and options['cloud-quality'] == 'ultra' and options['engine-nice'] == 5
	assert skywire.engineEnv(sky, environ) == {'LEVITY_SKYRENDER_NICE': '5'}, 'a variable that is set already is not written over (the child inherits it)'


def test_the_older_backend_variable_still_works_and_the_new_one_wins():
	assert skywire.engineName({}, {'LEVITY_SKY_BACKEND': 'wgpu'}) == 'wgpu'
	assert skywire.engineName({'sky-engine': 'wgpu'}, {'LEVITY_SKY_BACKEND': 'rhi'}) == 'python'
	assert skywire.engineName({}, {'LEVITY_SKY_BACKEND': 'wgpu', 'LEVITY_SKY_ENGINE': 'python'}) == 'python'


@pytest.mark.parametrize('name,bad', [('sky-engine', 'vulkan'), ('engine-reproject', 3), ('engine-nice', 'lots'), ('cloud-quality', 'extreme'), ('engine-log', 'maybe'), ('engine-chunks', 'many'), ('engine-yield-ratio', 'x')])
def test_an_invalid_value_warns_and_uses_the_default(name, bad, capsys):
	assert skywire.engineOptions({name: bad}, {})[name] == skywire.ENGINE_OPTIONS[name][0]
	assert name in capsys.readouterr().err


def test_ranges_are_clamped():
	options = skywire.engineOptions({'engine-nice': 40, 'engine-reproject-blend': 3, 'engine-reproject': 1, 'engine-bake-slices': -2}, {})
	assert (options['engine-nice'], options['engine-reproject-blend'], options['engine-reproject'], options['engine-bake-slices']) == (19, 1.0, 4, 0)


def test_yield_settings_are_clamped_and_chunks_is_at_least_one():
	options = skywire.engineOptions({'engine-chunks': 0, 'engine-yield-ratio': -1, 'engine-yield-ms': 99999}, {})
	assert (options['engine-chunks'], options['engine-yield-ratio'], options['engine-yield-ms']) == (1, 0.0, 2000.0)
	assert skywire.engineOptions({'engine-chunks': 500}, {})['engine-chunks'] == 256
	assert skywire.engineOptions({'engine-piece-ms': 5000}, {})['engine-piece-ms'] == 1000.0
	assert skywire.engineEnv({'engine-piece-ms': 60}, {})['LEVITY_SKYRENDER_PIECE_MS'] == '60.0'
	assert 'LEVITY_SKYRENDER_PIECE_MS' in (RUST.parent / 'bin' / 'skyserve.rs').read_text()
	assert skywire.engineOptions({'engine-chunks': 4}, {'LEVITY_SKYRENDER_CHUNKS': '16'})['engine-chunks'] == 16, 'the environment outranks the file'


def test_service_command_follows_the_engine(monkeypatch):
	monkeypatch.setenv('LEVITY_SKYRENDER_BIN', '/x/skyserve')
	monkeypatch.delenv('LEVITY_SKY_BACKEND', raising=False)
	monkeypatch.delenv('LEVITY_SKY_ENGINE', raising=False)
	assert skywire.serviceCommand('rhi', 30, 'wgpu') == ['/x/skyserve', '--idle-exit', '30']
	assert skywire.serviceCommand('rhi', 30, 'python')[1] == '-P'
	assert skywire.serviceCommand('rhi', 30)[1] == '-P'
	monkeypatch.setenv('LEVITY_SKY_ENGINE', 'wgpu')
	assert skywire.serviceCommand('rhi') == ['/x/skyserve']


# -- feature switches --------------------------------------------------------------------------------------------------------

def test_realism_parts_convention():
	every = set(skysource.REALISM_PARTS)
	assert skysource.parseRealismParts('all') == (every, []) and skysource.parseRealismParts('') == (every, [])
	assert skysource.parseRealismParts('none') == (set(), [])
	assert skysource.parseRealismParts('silver, orders')[0] == {'silver', 'orders'}
	assert skysource.parseRealismParts('all, -neighbour, -bounce')[0] == every - {'neighbour', 'bounce'}
	assert skysource.parseRealismParts('-relief')[0] == every - {'relief'}, 'a list that starts with a minus starts from all'
	assert skysource.parseRealismParts('glow,occlusion')[0] == {'orders', 'sky-occlusion'}
	assert skysource.parseRealismParts('silver, sparkle') == ({'silver'}, ['sparkle'])


def test_parts_off_is_zero_at_the_defaults_and_bits_otherwise():
	assert skysource.partsOff(dict(skysource.DEFAULTS)) == 0
	values = dict(skysource.DEFAULTS, **{'cloud-realism-parts': 'all, -silver, -relief', 'cloud-self-shadow': False, 'cloud-grain': False, 'cloud-halo': False})
	assert skysource.partsOff(values) == 1 + 32 + 64 + 128 + 256
	assert skysource.partsOff(dict(skysource.DEFAULTS, **{'cloud-realism-parts': 'none'})) == 63


def test_the_bits_are_the_shaders():
	text = SHADER.read_text()
	declared = {name: int(value) for name, value in re.findall(r'DIS_(\w+) = (\d+)', 'DIS_SILVER' + text.split('const int DIS_SILVER', 1)[1].split(';', 1)[0])}
	assert declared['SILVER'] == skysource.REALISM_PARTS['silver'] and declared['ORDERS'] == skysource.REALISM_PARTS['orders']
	assert declared['NEIGH'] == skysource.REALISM_PARTS['neighbour'] and declared['OCCL'] == skysource.REALISM_PARTS['sky-occlusion']
	assert declared['BOUNCE'] == skysource.REALISM_PARTS['bounce'] and declared['RELIEF'] == skysource.REALISM_PARTS['relief']
	assert (declared['SELF'], declared['GRAIN'], declared['HALO']) == (skysource.DIS_SELF, skysource.DIS_GRAIN, skysource.DIS_HALO)
	assert 2 * sum(declared.values()) + 1 < 2 ** 11, 'storm + 2 F keeps the storm to 1e-4 in a float32'


def test_frame_data_is_unchanged_at_the_defaults_and_carries_the_flags_when_set():
	source = SkySource(None)
	source.o['cloud-light-cache'] = True
	source.o['cloud-realism'] = 0.6
	plain = source._skyData(640, 400, 2)
	assert plain[2][3] == 0.0 or plain[2][3] <= 1.0, 'storm alone'
	source.o['cloud-grain'] = False
	source.o['cloud-realism-parts'] = 'all, -neighbour'
	data = source._skyData(640, 400, 2)
	assert data[2][3] == plain[2][3] + 2.0 * (4 + 128)
	assert data[0] == plain[0] and data[3] == plain[3]
	import numpy
	assert float(numpy.float32(data[2][3])) - 2 * (4 + 128) == pytest.approx(plain[2][3], abs=1e-4)
	assert source._skyData(640, 400, 1)[2][3] == plain[2][3], 'contrail strokes carry no switches'
	source.o['cloud-wisps'] = False
	assert source._skyData(640, 400, 2)[0][2] == 0.0
	source.o['cloud-wisps'] = True
	assert source._skyData(640, 400, 2)[0][2] == source.o['clouds-wisp']


def test_the_light_key_ignores_the_switches():
	from LevityDash.lib.ui.frontends.PySide.canvas import skydraw
	base = ((640.0, 400.0, 1.3, 2550125.0), (0.3, 0.7, 1.2, 1.0), (0.4, 0.1, 0.1, 0.6), (2.0 + 100 * 2, 0.15, 0.09, 12.5))
	off = (base[0], base[1], (0.4, 0.1, 0.1, 0.6 + 2.0 * 132), base[3])
	assert skydraw.lightKey(base) == skydraw.lightKey(off)


def test_settings_reads_the_switches_from_the_environment(monkeypatch):
	monkeypatch.setenv('LEVITY_CLOUD_GRAIN', '0')
	monkeypatch.setenv('LEVITY_CLOUD_REALISM_PARTS', 'silver')
	monkeypatch.setenv('LEVITY_CLOUD_HALO', 'false')
	values = skysource.settings()
	assert values['cloud-grain'] is False and values['cloud-halo'] is False and values['cloud-realism-parts'] == 'silver'
	assert skysource.partsOff(values) == (2 + 4 + 8 + 16 + 32) + 128 + 256


# -- quality (the Rust engine's names) -----------------------------------------------------------------------------------------

def test_every_quality_define_is_a_default_the_shader_has():
	rust = RUST.read_text()
	shader = SHADER.read_text()
	used = set(re.findall(r'\("(Q_\w+)"', rust))
	assert used, 'the presets are in sky.rs'
	for name in used:
		assert f'#ifndef {name}' in shader, f'{name} has no #ifndef default in clouds.frag'
	for preset in ('PRESET_LOW', 'PRESET_MEDIUM', 'PRESET_ULTRA'):
		assert preset in rust


def test_quality_defaults_equal_the_old_literals():
	text = SHADER.read_text()
	defaults = dict(re.findall(r'#define (Q_\w+)\s+([0-9.]+)', text))
	assert defaults['Q_MARCH_MAX'] == '320' and defaults['Q_STEPS_MID'] == '48' and defaults['Q_STEPS_LOW'] == '64' and defaults['Q_STEPS_LOW_FLAT'] == '40'
	assert defaults['Q_DT_MIN'] == '0.04' and defaults['Q_DT_MAX'] == '0.15' and defaults['Q_CT_VIS'] == '7' and defaults['Q_SHADOW_STEPS'] == '5'


# -- the side view -----------------------------------------------------------------------------------------------------------

def _sideSource(monkeypatch, on=True, **sky):
	values = {'cloud-side': 'true' if on else 'false', 'sky-engine': 'wgpu', **sky}

	class Config:
		@staticmethod
		def get(section, name, fallback=None):
			return values.get(name, fallback) if section == 'Sky' else fallback
	for name in ('LEVITY_SKY_ENGINE', 'LEVITY_SKY_BACKEND', 'LEVITY_CLOUD_SIDE'):
		monkeypatch.delenv(name, raising=False)
	monkeypatch.setattr(skysource, '_config', lambda: Config)
	source = SkySource(None)
	source.o = skysource.settings()
	source.facing, source.sunAz = 180.0, 200.0
	return source


def test_the_side_view_is_off_by_default_and_needs_the_wgpu_engine(monkeypatch):
	assert _sideSource(monkeypatch, on=False).o['clouds-tilt'] == 25.0
	python = _sideSource(monkeypatch, **{'sky-engine': 'python'})
	assert python.o['cloud-side'] is False and python.o['clouds-tilt'] == 25.0
	side = _sideSource(monkeypatch)
	assert side.o['cloud-side'] and side._viewCode() == 70050 and side.o['cloud-light-cache']
	assert _sideSource(monkeypatch, **{'cloud-side-tilt': '90', 'cloud-side-span': '40'})._viewCode() == 99025, 'clamped to what the view code can carry'
	assert _sideSource(monkeypatch, on=False, **{'clouds-tilt': '-30'}).o['clouds-tilt'] == 0.0, 'the usual view never leans the other way'


def test_the_side_view_looks_towards_the_horizon_it_faces(monkeypatch):
	import math
	up, side = _sideSource(monkeypatch, on=False), _sideSource(monkeypatch)
	# The shader's z points away from that horizon, so the sun ahead of the board has a negative z and keeps its left or right.
	for source, ahead in ((up, 1.0), (side, -1.0)):
		angle = source._sunAngle()
		assert math.sin(angle) == pytest.approx(math.sin(math.radians(20.0)))
		assert math.cos(angle) == pytest.approx(ahead * math.cos(math.radians(20.0)))
	# An aircraft further off in the facing direction is nearer the horizon: lower in the side view; left and right stay.
	x, y = side._toWindow(180.0, 10.0, 10.0, 1280, 800)
	assert x == pytest.approx(640.0) and y > 400.0
	assert up._toWindow(180.0, 10.0, 10.0, 1280, 800)[1] < 400.0
	assert side._toWindow(270.0, 10.0, 10.0, 1280, 800)[0] == pytest.approx(up._toWindow(270.0, 10.0, 10.0, 1280, 800)[0]) and side._toWindow(270.0, 10.0, 10.0, 1280, 800)[0] > 640.0
	# Wind: the same sideways, turned round along z.
	up.inputs['windDirection'] = side.inputs['windDirection'] = 230.0
	assert math.cos(side._windAngle()) == pytest.approx(math.cos(up._windAngle())) and math.sin(side._windAngle()) == pytest.approx(-math.sin(up._windAngle()))


def test_the_side_view_settings_reach_the_child():
	sky = {'sky-engine': 'wgpu', 'cloud-side': True, 'cloud-side-smooth': 4}
	assert skywire.engineEnv(sky, {}) == {'LEVITY_CLOUD_SIDE': '1', 'LEVITY_CLOUD_SIDE_SMOOTH': '1.0'}
	assert skywire.engineEnv(dict(sky, **{'cloud-side-quality': 'Full'}), {})['LEVITY_CLOUD_SIDE_QUALITY'] == 'full'
	assert skywire.engineOptions({'cloud-side-quality': 'best'}, {})['cloud-side-quality'] == 'light', 'an unknown value gives the default'
	assert skywire.engineOptions({'cloud-side-edge': 4}, {})['cloud-side-edge'] == 2.0
	assert 'LEVITY_CLOUD_SIDE_EDGE' in (RUST.parent / 'bin' / 'skyserve.rs').read_text()
	assert 'LEVITY_CLOUD_SIDE_QUALITY' in (RUST.parent / 'bin' / 'skyserve.rs').read_text()
	assert 'LEVITY_CLOUD_SIDE_SMOOTH' in (RUST.parent / 'bin' / 'skyserve.rs').read_text()


def test_the_side_view_picks_cloud_types_from_the_forecasts_own_cover(monkeypatch):
	"""The cover is lifted for the shader (30% is sent as 58%); types picked from the lifted number made a partly cloudy sky stratocumulus."""
	from LevityDash.lib.ui.frontends.PySide.canvas.skysource import LOW, MID
	kinds = {}
	for low, code in ((0.35, 2), (0.70, 3), (0.95, 3), (0.9, 95)):
		source = _sideSource(monkeypatch)
		source.inputs.update(low=low, mid=0.5, high=0.0, code=code)
		packed = source._types(2)[0]
		kinds[low] = LOW[packed % 4]
		assert MID[packed % 100 // 4 % 2] == 'altocumulus'
	assert kinds == {0.35: 'cumulus', 0.70: 'stratocumulus', 0.95: 'stratus', 0.9: 'cumulonimbus'}


def test_the_side_views_open_sky_comes_off_the_picture_as_a_mask(monkeypatch):
	"""Its alpha channel carries how much sky each pixel has left (for the stars): the client splits it off and the picture is opaque."""
	from PySide6.QtGui import QImage
	from LevityDash.lib.ui.frontends.PySide.canvas import skyclient
	pixels = bytes([10, 200, 30, 0, 5, 6, 7, 128])

	class Frames:
		def read(self, path, slot, frame, size, make):
			return make(pixels)

		def release(self, path):
			pass

	client = skyclient.SkyServiceClient.__new__(skyclient.SkyServiceClient)
	client._frames = Frames()
	notice = {'path': '', 'slot': 0, 'frameId': 1, 'nbytes': 8, 'w': 2, 'h': 1, 'timings': {'render': 1.0, 'openSky': 1}}
	image, timings = skyclient.SkyServiceClient._read(client, notice)
	assert bytes(image.constBits()) == bytes([10, 200, 30, 255, 5, 6, 7, 255]) and image.format() == skyclient.PREMULTIPLIED
	assert timings['openSky'].format() == QImage.Format.Format_Alpha8 and bytes(timings['openSky'].constBits())[:2] == bytes([0, 128])
	notice['timings'] = {'render': 1.0}
	image, timings = skyclient.SkyServiceClient._read(client, notice)
	assert bytes(image.constBits()) == pixels and 'openSky' not in timings, 'the usual view is handed on as it came'


def test_cloud_atmosphere_rides_on_the_wind_angle_and_is_absent_at_the_default():
	from LevityDash.lib import atmosphere
	assert skysource.DEFAULTS['cloud-atmosphere'] == 0.0
	source = SkySource(None)
	plain = source._skyData(640, 400, 2)
	assert plain[1][2] == source._windAngle(), 'off: the frame data is as it was'
	source.o['cloud-atmosphere'] = 0.7
	data = source._skyData(640, 400, 2)
	assert atmosphere.unpackWind(data[1][2]) == pytest.approx((source._windAngle(), 0.7), abs=1e-9)
	assert data[0] == plain[0] and data[2] == plain[2] and data[3] == plain[3] and data[1][:2] == plain[1][:2] and data[1][3] == plain[1][3]
	source.o['cloud-atmosphere'] = 5.0
	assert atmosphere.unpackWind(source._skyData(640, 400, 2)[1][2])[1] == 1.0

def test_cloud_fluid_is_off_by_default_and_rides_on_units_of_four_in_the_wind_speed(monkeypatch):
	"""`cloud-fluid`: strength x 10 whole units of 4 added to data2.w (the wind speed, at most 3); data2.z stays the wind angle. Side view and sky frames only."""
	monkeypatch.delenv('LEVITY_CLOUD_FLUID', raising=False)
	side = _sideSource(monkeypatch)
	assert side.o['cloud-fluid'] == 0.0
	plain = side._skyData(864, 540, 0)
	assert plain[1][3] == side._windSpeed(), 'off: the frame data are what they were'
	on = _sideSource(monkeypatch, **{'cloud-fluid': '0.5'})
	data = on._skyData(864, 540, 0)
	assert data[1][3] == pytest.approx(on._windSpeed() + 20.0) and data[1][2] == plain[1][2]
	assert int(data[1][3] // 4) == 5 and data[1][3] % 4 == pytest.approx(on._windSpeed())
	assert _sideSource(monkeypatch, **{'cloud-fluid': '7'})._skyData(864, 540, 2)[1][3] // 4 == 10, 'clamped to 1'
	assert on._skyData(864, 540, 1)[1][3] == on._windSpeed(), 'contrail strokes pack data2.w another way'
	assert _sideSource(monkeypatch, on=False, **{'cloud-fluid': '1'})._skyData(864, 540, 0)[1][3] == pytest.approx(side._windSpeed()), 'the usual view takes none'
	monkeypatch.setenv('LEVITY_CLOUD_FLUID', '1')
	assert _sideSource(monkeypatch)._skyData(864, 540, 0)[1][3] // 4 == 10, 'the environment outranks the file'
