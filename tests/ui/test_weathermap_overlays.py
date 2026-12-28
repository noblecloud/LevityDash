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


def test_an_empty_source_name_is_none():
	assert overlays.makeSource('') is None and overlays.makeSource('  ') is None


def test_a_key_source_reads_what_a_plugin_published():
	from LevityDash.lib.points import PointFeed, PointStore, Points
	now = [1_000_000.0]
	store = PointStore(lambda: now[0])
	store.declare('Lightning', 'lightning.strikes', Points('Strikes', keep=1800, limit=100))
	source = overlays.KeySource('lightning.strikes', PointFeed('lightning.strikes', None, store))
	assert source.poll(now[0]) == []
	store.publish('Lightning', 'lightning.strikes', [{'lat': 1.0, 'lon': 2.0, 'time': now[0]}, {'lat': 1.1, 'lon': 2.1, 'time': now[0], 'id': 'a'}])
	got = source.poll(now[0])
	assert sorted((p.id is None, p.lat) for p in got) == [(False, 1.1), (True, 1.0)]
	assert [p.id for p in got if p.id] == ['Lightning:a']
	assert source.poll(now[0]) == []   # nothing new: nothing again
	store.publish('Lightning', 'lightning.strikes', [{'lat': 1.2, 'lon': 2.2, 'time': now[0] + 5, 'id': 'a'}])
	moved = source.poll(now[0] + 5)
	assert len(moved) == 1 and moved[0].lat == 1.2
	layer = Layer(ttl=600, fade=3600)
	layer.add(got, now[0])
	layer.add(moved, now[0] + 5)
	assert 'Lightning:a' in layer.points and layer.points['Lightning:a'].lat == 1.2
	store.publish('Lightning', 'lightning.strikes', [], gone=['a'])
	source.poll(now[0] + 6)
	assert source.takeGone() == ['Lightning:a'] and layer.drop(['Lightning:a'])


class _Feed:
	def __init__(self, value=None):
		self.value, self.closed = value, False

	def get(self):
		return self.value

	def close(self):
		self.closed = True


def test_a_distance_only_strike_makes_a_ring_round_the_station():
	import unitcorn as wu
	distance, last, calls = _Feed(), _Feed(), []
	feeds = {'environment.lightning.distance': distance, 'environment.lightning.last': last}
	source = overlays.RingSource('environment.lightning', open=lambda key, cb: feeds[key], home=lambda: (10.0, 20.0))
	source.watch(lambda: calls.append(1))
	assert source.poll(0) == []
	distance.value, last.value = wu.Length.Mile(10), 1_000_000.0
	source._look()
	rings = source.poll(0)
	assert len(rings) == 1 and rings[0].radius == pytest.approx(16093.44, abs=1) and (rings[0].lat, rings[0].lon) == (10.0, 20.0) and calls
	source._look()
	assert source.poll(0) == []   # the same strike is not a second ring
	last.value = 1_000_030.0
	source._look()
	assert len(source.poll(0)) == 1
	source.release()
	assert distance.closed and last.closed


def test_no_ring_without_a_location():
	feeds = {'d': _Feed(5.0), 'l': _Feed(100.0)}
	source = overlays.RingSource('d|l', open=lambda key, cb: feeds[key], home=lambda: None)
	assert source.poll(0) == []
