"""The presets that ship with the app: each one loads, fills from its own defaults, and the example dashboards use them cleanly."""
from pathlib import Path

import pytest
import yaml

from LevityDash.lib import presets

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = sorted(p.stem for p in (ROOT / 'src/LevityDash/resources/presets').glob('*.yaml'))
DASHBOARDS = sorted(p for p in (ROOT / 'docs/design-references').rglob('*.levity') if 'preset:' in p.read_text())


def _failed(node):
	if isinstance(node, dict):
		yield from ([node] if node.get('type') == presets.FAILED else [])
		for value in node.values():
			yield from _failed(value)
	elif isinstance(node, list):
		for value in node:
			yield from _failed(value)


def test_the_library_is_not_empty():
	assert len(SHIPPED) >= 12


@pytest.mark.parametrize('name', SHIPPED)
def test_a_shipped_preset_expands_from_its_defaults(name):
	item = presets.expand([{'preset': name}])[0]
	assert not list(_failed(item)), [f['message'] for f in _failed(item)]
	assert presets.PRESET not in item, 'a nested preset is expanded too'


@pytest.mark.parametrize('name', SHIPPED)
def test_every_property_of_a_shipped_preset_says_what_it_is(name):
	preset = presets.load(name)
	assert preset.doc, f'{name} has no doc line'
	missing = [p.name for p in preset.props.values() if not p.doc]
	assert not missing, f'{name}: properties without a doc: {missing}'


@pytest.mark.parametrize('dashboard', DASHBOARDS, ids=lambda p: p.name)
def test_a_design_dashboard_uses_presets_without_an_error_tile(dashboard):
	data = presets.expand(yaml.safe_load(dashboard.read_text()))
	assert not list(_failed(data)), [f['message'] for f in _failed(data)]


def _figures(item):
	return next(node['figures'] for node in _walk(item) if isinstance(node, dict) and 'figures' in node)


def _walk(node):
	yield node
	if isinstance(node, dict):
		for value in node.values():
			yield from _walk(value)
	elif isinstance(node, list):
		for value in node:
			yield from _walk(value)


def test_a_sparkline_has_one_figure_until_asked_for_an_overlay():
	item = presets.expand([{'preset': 'sparkline'}])[0]
	figures = _figures(item)
	assert len(figures) == 1
	assert figures[0]['figure'] == 'temperature'


def test_a_sparkline_overlay_is_a_series_in_a_figure_of_its_own():
	"""A humidity share is no temperature: it needs its own normalized range, not the temperature's 60 to 90."""
	item = presets.expand([{'preset': 'sparkline', 'props': {
		'key': 'indoor.temperature.temperature#terrarium', 'min': 70, 'max': 90,
		'overlay': 'indoor.humidity.humidity#terrarium', 'overlay_name': 'humidity'}}])[0]
	temperature, humidity = _figures(item)
	assert temperature['figure'] == 'temperature' and (temperature['min'], temperature['max']) == (70, 90)
	assert humidity['figure'] == 'humidity'
	assert 'indoor.humidity.humidity#terrarium' in humidity, 'the overlay key names the series'
	assert 'min' not in humidity and 'max' not in humidity, 'unset, the overlay fits its own data'
	assert humidity['indoor.humidity.humidity#terrarium']['plot']['opacity'] < 1, 'thin and see-through behind the reading'


def test_a_climate_card_overlays_its_own_humidity_by_identity():
	item = presets.expand([{'preset': 'climate-card', 'props': {'id': 'terrarium', 'temp_min': 70, 'temp_max': 90, 'humid_color': '#14e3c0'}}])[0]
	temperature, humidity = _figures(item)
	assert (temperature['min'], temperature['max']) == (70, 90)
	assert 'indoor.humidity.humidity#terrarium' in humidity
	assert humidity['indoor.humidity.humidity#terrarium']['plot']['color'] == '#14e3c0', 'it takes the card humidity colour'


def test_a_climate_card_can_put_the_dew_point_on_the_temperature_axis_instead():
	item = presets.expand([{'preset': 'climate-card', 'props': {
		'id': 'terrarium', 'overlay': None, 'secondary': 'indoor.temperature.dewpoint#terrarium'}}])[0]
	temperature = _figures(item)[0]
	assert len(_figures(item)) == 1, 'the dew point is in degrees, so it shares the temperature figure'
	assert 'indoor.temperature.dewpoint#terrarium' in temperature
	assert 'indoor.humidity.humidity#terrarium' not in temperature


def test_a_climate_card_with_both_series_off_has_the_graph_it_always_had():
	item = presets.expand([{'preset': 'climate-card', 'props': {'overlay': None, 'secondary': None}}])[0]
	figures = _figures(item)
	assert len(figures) == 1 and list(figures[0]) == ['figure', 'min', 'max', 'indoor.temperature.temperature#bedroom']


def _ring_colour(props: dict):
	"""The humidity ring's colour, decoded: a bound colour when it follows a value."""
	from LevityDash.lib.ui.colors.bound import decodeColor

	item = presets.expand([{'preset': 'climate-card', 'props': props}])[0]
	spec = next(node['fill']['color'] for node in _walk(item) if isinstance(node, dict) and 'fill' in node and 'color' in node['fill'])
	return decodeColor(spec)


def _droplet(props: dict) -> dict:
	item = presets.expand([{'preset': 'climate-card', 'props': props}])[0]
	return next(node for node in _walk(item) if isinstance(node, dict) and node.get('icon') == 'mdi:water-alert')


def test_a_room_with_no_floor_keeps_one_colour_at_every_humidity():
	"""The default floor is 0%, so no reading is under it: a room that never sets one looks exactly as it did."""
	from unitcorn import Humidity

	colour = _ring_colour({'humid_color': '#14e3c0', 'humid_low_color': '#ff9124'})
	assert colour.colorFor(Humidity(20)).hex == colour.colorFor(Humidity(80)).hex == '#14e3c0'


def test_a_terrarium_below_its_floor_flags_and_at_or_above_it_does_not():
	from unitcorn import Humidity

	colour = _ring_colour({'humid_low': '60%', 'humid_low_color': '#ff9124', 'humid_color': '#14e3c0'})
	assert colour.colorFor(Humidity(48)).hex == '#ff9124'
	assert colour.colorFor(Humidity(60)).hex == '#14e3c0', 'the floor itself is not dry'
	assert colour.colorFor(Humidity(72)).hex == '#14e3c0'


def test_the_droplet_is_the_second_cue_and_follows_the_same_floor():
	"""Colour alone is one signal; the droplet is a shape, and it reads the same floor."""
	from LevityDash.lib.plugins.expressions import Expression

	droplet = _droplet({'id': 'terrarium', 'humid_low': '60%'})
	assert droplet['when'] == 'indoor.humidity.humidity#terrarium < 60%'
	assert Expression.parse(droplet['when']) is not None


def test_a_room_with_no_floor_never_shows_the_droplet():
	assert _droplet({'id': 'bedroom'})['when'] == 'indoor.humidity.humidity#bedroom < 0%'



def test_a_sparkline_layers_property_makes_a_cascade():
	"""One preset, one figure: `layers` (bottom first) expands to the plots the cascade draws, and no plain series."""
	item = presets.expand([{'preset': 'sparkline', 'props': {
		'key': None, 'min': 0, 'max': 1,
		'layers': [{'key': 'environment.clouds.cover.low', 'color': '$info'},
		           {'key': 'environment.clouds.cover.mid', 'color': '$muted'},
		           {'key': 'environment.clouds.cover.high', 'color': '$faint'}]}}])[0]
	assert not list(_failed(item))
	(cover,) = _figures(item)
	assert cover['figure'] == 'temperature'
	assert [layer['key'] for layer in cover['layers']] == ['environment.clouds.cover.low',
	                                                       'environment.clouds.cover.mid',
	                                                       'environment.clouds.cover.high']
	assert 'environment.temperature.temperature' not in cover, 'a cascade is written instead of a series'


def test_a_sparkline_without_layers_does_not_write_the_key():
	item = presets.expand([{'preset': 'sparkline'}])[0]
	(temperature,) = _figures(item)
	assert 'layers' not in temperature
