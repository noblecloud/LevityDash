"""The colour ways of the `ink` theme: each is grouped under it, reads on its own tiles, and has a night half."""
import pytest

from LevityDash.lib.ui.colors import contrast, theme

WAYS = [name for name, _ in theme.families()['ink']]


@pytest.mark.parametrize('name', WAYS)
def test_a_colour_way_turns_to_a_dark_half_of_its_own_name(name):
	way = theme.load(name)
	night = theme.load(way.section('night')['theme'])
	assert night.mode == 'dark' and night.name in WAYS
	if way.mode == 'light':
		assert night.name == f'{name}-night'
	else:
		assert night.name == name   # picked for the day too, it stays


@pytest.mark.parametrize('name', WAYS)
def test_writing_and_marks_show_on_both_tiles(name):
	way = theme.load(name)
	rgb = lambda token: contrast._rgba(way, token)
	for side in ('dark', 'light'):
		tile = rgb(f'tile-{side}')[:3]
		assert contrast.contrast(rgb(f'ink-{side}')[:3], tile) > 7
		assert contrast.contrast(contrast._over(rgb(f'cap-{side}'), tile), tile) >= 4
		assert contrast.contrast(rgb(f'accent-{side}')[:3], tile) >= 2.8, side
