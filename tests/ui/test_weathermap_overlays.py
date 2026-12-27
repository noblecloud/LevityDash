"""Map overlays: how points age (Qt-free model, a clock that is a number) and the map item holding them."""
import pytest

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import overlays
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.overlays import Layer, Point, ReplaySource, parseDuration, parseLayer


def test_durations_read_units():
	assert parseDuration('2s') == 2 and parseDuration('20m') == 1200 and parseDuration('14d') == 14*86400 and parseDuration(90) == 90
	with pytest.raises(ValueError):
		parseDuration('soon')


def test_a_layer_says_what_is_wrong():
	with pytest.raises(ValueError, match='shape'):
		parseLayer({'shape': 'star'})
	with pytest.raises(ValueError, match='setting'):
		parseLayer({'colour': 'red'})
	assert parseLayer({'source': 'replay:lightning', 'fade': '20m', 'flash': '2s'}).fade == 1200


def test_an_event_flashes_dims_and_goes():
	layer = Layer(flash=2, fade=100)
	layer.add([Point(1, 1, 1000)], 1000)
	p = next(iter(layer.points.values()))
	assert layer.strength(p, 1001) == 1 and layer.flashing(p, 1000) == 1
	assert 0 < layer.strength(p, 1050) < 1 and layer.flashing(p, 1050) == 0
	assert not layer.expire(1099)
	assert layer.expire(1100) and not layer.points


def test_a_point_with_an_id_replaces_itself_and_keeps_a_track():
	layer = Layer(fade=3600, ttl=600, track=900)
	layer.add([Point(10, 10, 0, id='s1')], 0)
	layer.add([Point(10.1, 10.1, 10, id='s1')], 10)
	assert len(layer.points) == 1 and len(layer.tracks['s1']) == 1
	assert layer.points['s1'].heading is not None   # worked out from the move
	layer.expire(700)   # not heard from for ttl
	assert not layer.points and not layer.tracks


def test_floor_keeps_old_reports_faintly_visible():
	layer = Layer(fade=86400, floor=0.2)
	layer.add([Point(0, 0, 0)], 0)
	p = next(iter(layer.points.values()))
	assert layer.strength(p, 86000) == pytest.approx(0.2, abs=0.01)


def test_max_drops_the_oldest():
	layer = Layer(max=3, fade=1000)
	layer.add([Point(0, 0, t) for t in range(5)], 5)
	assert sorted(p.time for p in layer.points.values()) == [2, 3, 4]


@pytest.mark.parametrize('kind', ['lightning', 'ships', 'sightings'])
def test_replay_is_repeatable_and_moves_with_the_clock(kind):
	a, b = ReplaySource(kind, 3), ReplaySource(kind, 3)
	for s in (a, b):
		s.aim(37.0, -90.0, 200.0)
	first = a.poll(1000.0)
	assert first and [(p.lat, p.lon) for p in first] == [(p.lat, p.lon) for p in b.poll(1000.0)]
	assert all(-90 < p.lat < 90 for p in first)
	assert a.poll(1030.0) is not None   # later polls do not break


def test_ships_report_again_and_one_goes_quiet():
	layer = Layer(fade=7200, ttl=600, track=900)
	source = ReplaySource('ships', 5)
	source.aim(37.0, -90.0, 200.0)
	now = 10_000.0
	layer.add(source.poll(now), now)
	ids = set(layer.points)
	assert len(ids) == 9
	for _ in range(90):
		now += 10
		layer.add(source.poll(now), now)
		layer.expire(now)
	assert 0 < len(layer.points) < 9   # the quiet one has dropped out
	assert set(layer.points) < ids | set(layer.points)
	assert all(layer.tracks.get(i) for i in layer.points)


def test_unknown_sources_are_none():
	assert overlays.makeSource('lightning.strikes') is None
