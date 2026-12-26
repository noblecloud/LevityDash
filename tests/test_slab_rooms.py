"""Theme variants, and the rooms and glass colour a theme brings to a slab wall."""
import numpy as np
import pytest

from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.slabs import Look, Slab
from LevityDash.lib.ui.slabs.cpu import render
from LevityDash.lib.ui.slabs.ground import SHAPES, Room, decodeRooms, paintGround

DARK = [n for n, _ in theme.families()['slab'] if theme.load(n).mode == 'dark']


def test_variants_are_listed_together():
	families = theme.families()
	assert {t for _, t in families['slab']} == {'Tide', 'Aurora', 'Cobalt', 'Ember', 'Graphite', 'Moss', 'Rose'}
	assert ('ink-sand', 'Sand') in families['ink'] and len(families['neon']) == len(families['household']) == 2
	assert families['paper'] == [('paper', 'paper')]
	assert sorted(n for listed in families.values() for n, _ in listed) == theme.available()


def test_a_variant_is_not_inherited_and_a_bad_one_is_named():
	assert theme.decode({'extends': 'slab-ember'}).variant is None
	with pytest.raises(theme.ThemeError, match='variant is'):
		theme.Theme.decode({'variant': 'slab'})


@pytest.mark.parametrize('name', DARK)
def test_each_look_has_a_day_side_that_turns_to_its_own_night(name):
	day = theme.load(name + '-day')
	assert day.mode == 'light' and day.section('night')['theme'] == name
	assert theme.load(name).section('night')['theme'] == name   # picked for the day too, it stays itself
	for side in (theme.load(name), day):
		decodeRooms(side.section('slabs'))


@pytest.mark.parametrize('shape', SHAPES)
def test_every_shape_paints_its_lights_over_the_stops(shape):
	room = Room(('#101010', '#101010'), ('#ff0000',), shape)
	picture = paintGround(320, 200, -30, False, {'night': room})
	assert picture.shape == (200, 320, 3)
	assert picture[..., 0].max() > 30 and picture[..., 1].max() <= 18
	assert np.array_equal(picture, paintGround(320, 200, 0, False, {'night': room}))   # no dusk of its own: the night one


def test_without_rooms_the_ground_is_the_design():
	assert np.array_equal(paintGround(320, 200, -30, False), paintGround(320, 200, -30, False, {}))


@pytest.mark.parametrize('section, words', [
	({'noon': {}}, "'noon' is not one of"),
	({'night': {'stops': ['#000000']}}, 'two colours'),
	({'night': {'stops': ['#000000', 'red']}}, 'not a #rrggbb'),
	({'night': {'stops': ['#000000', '#111111'], 'shape': 'waves'}}, 'waves'),
	({'night': {'stops': ['#000000', '#111111'], 'colour': 1}}, 'unknown colour'),
])
def test_a_bad_room_says_what_is_wrong(section, words):
	with pytest.raises(ValueError, match=words):
		decodeRooms(section)


@pytest.mark.parametrize('engine', ['cpu', 'gpu'])
def test_the_glass_takes_the_themes_colour(engine):
	draw = render
	if engine == 'gpu':
		pytest.importorskip('wgpu')
		from LevityDash.lib.ui.slabs.gpu import SlabEngine
		try:
			draw = SlabEngine().render
		except Exception as error:  # noqa: BLE001
			pytest.skip(f'no adapter: {error!r}')
	ground, light = np.full((120, 200, 3), 20, np.uint8), np.zeros((120, 200, 4), np.uint8)
	slab = [Slab(40, 20, 120, 80, 10)]
	plain = draw(ground, light, slab, Look())[60, 100, :3].astype(int)
	red = draw(ground, light, slab, Look(glass=(.4, .08, .08)))[60, 100, :3].astype(int)
	assert red[0] > plain[0] + 30 and abs(plain[0] - plain[1]) < 12
