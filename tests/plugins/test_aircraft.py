import pytest

from LevityDash.lib.plugins.builtin.Aircraft import (
	AIRCRAFT_KEYS, SLOTS_MAX, Aircraft, bearingDistance, closingSpeed, feedUrl, lookoutRadius, nextInterval,
	decodePath, encodePath, parseAircraft, pathStraightness, projectPath, retryDelay, slotValues, toXY,
)

HOME = (40.0, -75.0)


def plane(lat, lon, **extra):
	return {'hex': 'abc123', 'flight': 'UAL123 ', 'lat': lat, 'lon': lon, 'alt_baro': 12000, 'gs': 250.4,
	        'track': 91.6, 'baro_rate': -640, 't': 'B738', **extra}


def test_bearing_and_distance_follow_the_compass():
	north, dn = bearingDistance(*HOME, 41.0, -75.0)
	east, de = bearingDistance(*HOME, 40.0, -74.0)
	assert north == pytest.approx(0, abs=0.01) and dn == pytest.approx(60, abs=0.5)
	assert east == pytest.approx(90, abs=0.5) and de == pytest.approx(46, abs=1)
	assert bearingDistance(*HOME, 39.0, -76.0)[0] == pytest.approx(218, abs=1)


def test_nearest_first_and_fields_are_cleaned():
	far, near = plane(41.0, -75.0, flight='FAR1'), plane(40.1, -75.0)
	rows = parseAircraft({'ac': [far, near]}, *HOME, radius=100)
	assert [r['callsign'] for r in rows] == ['UAL123', 'FAR1']
	assert rows[0]['altitude'] == 12000 and rows[0]['speed'] == 250 and rows[0]['heading'] == 92
	assert rows[0]['climb'] == -640 and rows[0]['type'] == 'B738'


def test_left_out_without_a_position_beyond_the_radius_or_on_the_ground():
	data = {'ac': [{'hex': 'x'}, plane(45.0, -75.0), plane(40.1, -75.0, alt_baro='ground', flight='GND')]}
	assert parseAircraft(data, *HOME, radius=50) == []
	rows = parseAircraft(data, *HOME, radius=50, ground=True)
	assert [r['callsign'] for r in rows] == ['GND'] and rows[0]['altitude'] == 0


def test_a_receivers_file_reads_like_a_public_feed():
	rows = parseAircraft({'aircraft': [{'hex': 'a1b2c3', 'lat': 40.2, 'lon': -75.0, 'altitude': 3000, 'track': 10}]}, *HOME, radius=50)
	assert rows[0]['callsign'] == 'a1b2c3' and rows[0]['altitude'] == 3000 and rows[0]['heading'] == 10


def test_slots_fill_nearest_first_and_blank_the_ones_that_emptied():
	rows = parseAircraft({'ac': [plane(40.1, -75.0), plane(40.2, -75.0, flight='B')]}, *HOME, radius=50)
	out = slotValues(rows, slots=3, previous=0)
	assert out['aircraft.count'] == 2 and out['aircraft.2.callsign'] == 'B'
	assert 'aircraft.3.callsign' not in out
	gone = slotValues(rows[:1], slots=3, previous=2)
	assert gone['aircraft.2.callsign'] == '' and gone['aircraft.2.distance'] == 0
	assert 'aircraft.3.callsign' not in gone and gone['aircraft.2.path'] == ''
	assert slotValues(rows * 30, slots=99)['aircraft.count'] == 60 and f'aircraft.{SLOTS_MAX + 1}.callsign' not in slotValues(rows * 30, slots=99)


def test_every_published_key_is_declared():
	rows = parseAircraft({'ac': [plane(40.1, -75.0)] * SLOTS_MAX}, *HOME, radius=50)
	judged = [dict(row, straight=92, eta=47, path='25:69.6:0.2;0:50.8:0.7') for row in rows]
	published = slotValues(judged, SLOTS_MAX)
	assert set(published) <= set(AIRCRAFT_KEYS), set(published) - set(AIRCRAFT_KEYS)
	assert published['aircraft.1.path'] == '25:69.6:0.2;0:50.8:0.7' and published['aircraft.1.eta'] == 47
	# An internal field must never leak into a published key: the schema would not know it.
	assert not any(key.endswith('.hex') for key in published)


def test_feed_urls():
	assert feedUrl('adsb.fi', 40.0, -75.0, 49.2) == 'https://opendata.adsb.fi/api/v3/lat/40.0000/lon/-75.0000/dist/50'
	assert feedUrl('ADSB.FI', 40.0, -75.0, 900).endswith('/dist/250')
	assert feedUrl('adsb.lol', 40.0, -75.0, 49.2) == 'https://api.adsb.lol/v2/point/40.0000/-75.0000/50'
	assert feedUrl('airplanes.live', 40.0, -75.0, 900).endswith('/250')
	assert feedUrl('http://pi.local:8080/data/aircraft.json', 0, 0, 1) == 'http://pi.local:8080/data/aircraft.json'
	with pytest.raises(ValueError):
		feedUrl('file:///etc/passwd', 0, 0, 1)


def test_the_default_source_is_adsb_fi():
	defaults = Aircraft.__defaultConfig__
	assert isinstance(defaults, str) and 'source = "adsb.fi"' in defaults


def test_a_capped_feed_waits_for_its_own_reset():
	class Capped(Exception):
		headers = {'x-ratelimit-reset': '24631'}

	assert retryDelay(Capped(), 10) == 24631
	assert retryDelay(Capped(), 30000) == 30000          # never shorter than the interval
	assert retryDelay(Capped(), 90000) == 86400          # never longer than a day
	assert retryDelay(ValueError('no headers'), 10) == 10

	class Soon(Exception):
		headers = {'Retry-After': '2'}
	assert retryDelay(Soon(), 10) == 10


def _traffic(distance, bearing, heading, speed):
	return {'distance': distance, 'bearing': bearing, 'heading': heading, 'speed': speed}


def test_the_poll_rate_follows_what_is_closing_on_you():
	head_on = _traffic(8.0, 90, 270, 120)   # due east of you, flying west, straight at you
	crossing = _traffic(8.0, 90, 0, 120)    # northbound across your view
	away = _traffic(8.0, 90, 90, 120)       # eastbound, gone
	assert closingSpeed(head_on) == pytest.approx(120)
	assert closingSpeed(crossing) == pytest.approx(0, abs=1e-9)
	assert closingSpeed(away) == pytest.approx(-120)

	radius, idle, fast = 2.5, 120.0, 5.0
	# 5.5 nmi left at 120 kt is 165 s of flying; polled a quarter of the way there is 41 s.
	assert nextInterval([head_on], radius, idle, fast) == pytest.approx(5.5 / 120 * 3600 / 4)
	assert nextInterval([head_on], 2.5, 30.0, fast) == 30.0, 'never slower than the idle interval'
	assert nextInterval([crossing], radius, idle, fast) == idle
	assert nextInterval([away], radius, idle, fast) == idle
	assert nextInterval([], radius, idle, fast) == idle
	assert nextInterval([_traffic(1.0, 0, 0, 100)], radius, idle, fast) == fast  # already overhead: as often as allowed


def test_the_wait_stays_between_the_fast_and_idle_intervals():
	assert nextInterval([_traffic(3.0, 90, 270, 480)], 2.5, 30.0, 5.0) == 5.0    # a quarter of 3.75 s is under the floor
	assert nextInterval([_traffic(9.0, 90, 270, 60)], 2.5, 30.0, 5.0) == 30.0     # 390 s away: no faster than idle
	assert nextInterval([_traffic(2.0, 90, 270, 120)], 2.5, 30.0, 5.0) == 5.0     # inside the radius


def test_the_lookout_ring_grows_with_the_idle_interval():
	assert lookoutRadius(2.2, 30) == pytest.approx(2.2 + 500 * 30 / 3600)
	assert lookoutRadius(2.2, 60) > lookoutRadius(2.2, 30), 'a slower idle poll must watch further out'
	assert lookoutRadius(240, 3600) == 250, 'the public feeds cap the ring at 250 nmi'
	assert lookoutRadius(2.2, 0) == 2.2, 'a zero idle interval watches no further than the radius'


def test_overhead_counts_inside_the_radius_and_under_the_ceiling():
	from LevityDash.lib.plugins.builtin.Aircraft import overhead
	rows = [{'distance': 3, 'altitude': 2000}, {'distance': 8, 'altitude': 30000}, {'distance': 20, 'altitude': 1000}]
	assert overhead(rows, 10) == 2
	assert overhead(rows, 10, ceiling=10000) == 1
	assert overhead([], 10) == 0


def test_active_holds_after_the_last_plane_leaves_and_then_drops():
	from LevityDash.lib.plugins.builtin.Aircraft import holdActive
	assert holdActive(2, 100.0, None, 60) == (1, 100.0)
	assert holdActive(0, 130.0, 100.0, 60) == (1, 100.0)   # 30 s after: still on
	assert holdActive(0, 161.0, 100.0, 60) == (0, 100.0)   # 61 s after: off
	assert holdActive(0, 5.0, None, 60) == (0, None)       # never seen


def test_max_altitude_drops_high_aircraft_but_keeps_military():
	low = plane(40.1, -75.0, flight='LOW', alt_baro=3000)
	jet = plane(40.11, -75.0, flight='JET', alt_baro=36000)
	mil = plane(40.12, -75.0, flight='MIL', alt_baro=36000, dbFlags=1)
	rows = parseAircraft({'ac': [low, jet, mil]}, *HOME, radius=50, maxAltitude=10000)
	assert {r['callsign'] for r in rows} == {'LOW', 'MIL'}
	rows = parseAircraft({'ac': [low, jet, mil]}, *HOME, radius=50, maxAltitude=10000, military=False)
	assert {r['callsign'] for r in rows} == {'LOW'}
	rows = parseAircraft({'ac': [low, jet, mil]}, *HOME, radius=50)
	assert len(rows) == 3
	assert {r['callsign']: r['military'] for r in rows} == {'LOW': 0, 'JET': 0, 'MIL': 1}


def test_a_straight_transit_scores_high_and_a_circuit_scores_low():
	import math
	# A transit: 6 miles due north, then 6 more due north, in 30 s steps.
	straight = [(0.0, 0, 3.0), (30.0, 0, 4.0), (60.0, 0, 5.0), (90.0, 0, 6.0)]
	assert pathStraightness(straight) == pytest.approx(1.0)
	# A left-hand circuit three miles out, a quarter turn per 30 s.
	circle = [(30.0 * i, (90 * i) % 360, 3.0) for i in range(5)]
	assert pathStraightness(circle) < 0.7
	# Too short in time, or not moving: unjudged rather than crooked.
	assert pathStraightness([(0.0, 0, 3.0), (5.0, 10, 3.5)]) is None
	assert pathStraightness([(0.0, 0, 3.0), (60.0, 0, 3.0)]) is None
	assert pathStraightness([]) is None


def _judging(monkeypatch, *, radius=10.0, straightness=50.0):
	"""A bare Aircraft with only what ``_judged`` reads: a path memory, its numbers, and a radius."""
	plugin = Aircraft.__new__(Aircraft)
	plugin._paths = {}
	settings = {'straightness': straightness, 'path_window': 1200.0, 'trail_points': 40.0}
	monkeypatch.setattr(plugin, '_number', lambda name, default: settings.get(name, default), raising=False)
	monkeypatch.setattr(Aircraft, 'radius', property(lambda self: radius))
	return plugin


def _orbit(distance, callsign='N12345', polls=6):
	"""One poll per 30 s of a left-hand orbit at ``distance`` nmi: a quarter turn each poll."""
	return [
		{'hex': callsign, 'callsign': callsign, 'distance': distance, 'bearing': (90 * i) % 360,
		 'altitude': 2000, 'speed': 100, 'heading': (90 * i + 90) % 360, 'climb': 0}
		for i in range(polls)
	]


def _judge_all(plugin, rows):
	judged = []
	for i, row in enumerate(rows):
		judged = plugin._judged([row], i * 30.0)
	return judged


def test_a_circling_aircraft_inside_the_radius_is_never_hidden_by_the_path_filter(monkeypatch):
	plugin = _judging(monkeypatch, radius=10.0, straightness=50)
	judged = _judge_all(plugin, _orbit(3.0))
	assert judged, 'inside the radius its position is a fact: the radar must draw it, however it flies'
	assert judged[0]['straight'] < 50, 'the orbit really is below the floor'
	published = slotValues(judged, 5)
	assert published['aircraft.count'] == 1 and published['aircraft.1.callsign'] == 'N12345'
	assert published['aircraft.1.path'], 'its trail is still published with it'


def test_the_path_filter_still_drops_a_bending_approach_outside_the_radius(monkeypatch):
	plugin = _judging(monkeypatch, radius=10.0, straightness=50)
	assert _judge_all(plugin, _orbit(30.0)) == []


def test_a_straight_approach_outside_the_radius_is_still_kept(monkeypatch):
	plugin = _judging(monkeypatch, radius=10.0, straightness=50)
	rows = [{'hex': 'TRANSIT', 'callsign': 'TRANSIT', 'distance': 30.0 - i, 'bearing': 0.0,
	         'altitude': 2000, 'speed': 100, 'heading': 180, 'climb': 0} for i in range(4)]
	assert _judge_all(plugin, rows), 'the filter trims bending paths, not every approach'


def test_with_the_filter_off_a_bending_path_is_kept_inside_and_outside(monkeypatch):
	plugin = _judging(monkeypatch, radius=10.0, straightness=0)
	assert _judge_all(plugin, _orbit(3.0))
	plugin = _judging(monkeypatch, radius=10.0, straightness=0)
	assert _judge_all(plugin, _orbit(30.0))


def test_the_heading_comes_from_the_path_not_from_one_jittery_fix():
	# Due north of you, 10 nmi out, closing 2 nmi a minute: southbound at 120 kt. The middle fix jitters off to
	# bearing 20, which must not move the answer.
	fixes = [(0.0, 0.0, 10.0), (60.0, 20.0, 8.0), (120.0, 0.0, 6.0)]
	heading, speed = projectPath(fixes)
	assert heading == pytest.approx(180.0, abs=0.5)
	assert speed == pytest.approx(120.0, abs=1.0)
	assert projectPath([(0.0, 0, 5.0)]) is None
	assert projectPath([(0.0, 0, 5.0), (60.0, 0, 5.0)]) is None, 'a parked or hovering aircraft projects nothing'


def test_the_published_trail_round_trips_and_keeps_its_shape():
	now = 1000.0
	fixes = [(now - 300, 10.0, 4.0), (now - 240, 20.0, 4.5), (now - 60, 35.0, 6.0)]
	text = encodePath(fixes, now)
	assert text, 'a path encodes to something'
	points = decodePath(text)
	assert points[0] == (pytest.approx(300), pytest.approx(10.0), pytest.approx(4.0))
	assert points[-1] == (pytest.approx(60), pytest.approx(35.0), pytest.approx(6.0))
	assert decodePath('') == [] and decodePath('nonsense') == []


def test_a_long_path_is_decimated_but_keeps_both_ends():
	now = 5000.0
	fixes = [(now - 1200 + i * 10, i % 360, 5.0 + i * 0.01) for i in range(121)]
	points = decodePath(encodePath(fixes, now, points=20))
	assert len(points) <= 21, 'at most the cap, plus the newest fix'
	assert points[0][0] == pytest.approx(1200) and points[-1][1] == pytest.approx(120)


def test_a_reset_given_as_an_epoch_time_is_a_wait_not_a_day():
	import time

	class Epoch(Exception):
		headers = {'x-ratelimit-reset': str(int(time.time()) + 120)}

	class EpochMs(Exception):
		headers = {'x-ratelimit-reset': str(int(time.time() * 1000) + 120000)}

	assert 100 <= retryDelay(Epoch(), 10) <= 125
	assert 100 <= retryDelay(EpochMs(), 10) <= 125


def _bare(monkeypatch=None):
	"""An Aircraft with no schema or dashboard, enough to call ``_fetch`` and ``publishRows``."""
	plugin = Aircraft.__new__(Aircraft)
	plugin._pool = None
	plugin._failed, plugin._failures, plugin._failureLogged = None, 0, 0.0
	return plugin


def test_a_fetch_that_never_answers_is_given_up_on(monkeypatch):
	import asyncio
	import threading
	from LevityDash.lib.plugins.builtin import Aircraft as module

	release = threading.Event()
	monkeypatch.setattr(module, 'fetch', lambda url, timeout=10.0: release.wait(30))
	monkeypatch.setattr(module, 'FETCH_TIMEOUT', 0.2)
	plugin = _bare()
	try:
		with pytest.raises(TimeoutError, match='no answer'):
			asyncio.run(plugin._fetch('http://x'))
	finally:
		release.set()
		plugin._pool.shutdown(wait=False)


def test_a_plane_past_radius_but_inside_the_trigger_still_makes_it_active(monkeypatch):
	from types import SimpleNamespace
	from LevityDash.lib.plugins.builtin import Aircraft as module

	sent = []
	monkeypatch.setattr(module, 'LevityDatagram', lambda realtime, **kwargs: realtime)
	plugin = _bare()
	plugin._previous, plugin._lastNear, plugin._next, plugin._approaching, plugin._lastGood = 0, None, 5, 0, None
	plugin._scenarioKeys = set()
	plugin._sourceKeys = {key: key for key in AIRCRAFT_KEYS}
	plugin.schema = SimpleNamespace(dataMaps={'realtime': None})
	monkeypatch.setattr(Aircraft, 'realtime', property(lambda self: SimpleNamespace(update=sent.append)))
	monkeypatch.setattr(plugin, '_number', lambda name, default: {'trigger_radius': 7.3, 'trigger_altitude': 0, 'hold': 60}.get(name, default), raising=False)
	monkeypatch.setattr(Aircraft, 'slots', property(lambda self: 20))
	monkeypatch.setattr(Aircraft, 'interval', property(lambda self: 60.0))

	outside = {'distance': 6.0, 'altitude': 3000}  # beyond radius 4.2, inside the trigger 7.3
	plugin.publishRows([], watched=[outside])
	assert sent[-1]['aircraft.active'] == 1 and sent[-1]['aircraft.near'] == 1
	plugin._lastNear = None
	plugin.publishRows([])  # without the wider list nothing is near
	assert sent[-1]['aircraft.near'] == 0


def test_a_quiet_sky_still_publishes_every_poll():
	"""The watchdog counts a publish only when a value changes; ``aircraft.checked`` keeps an idle plugin alive."""
	import time
	from datetime import timedelta
	plugin = Aircraft()
	hits = []
	plugin.publisher.connectSlot(lambda data: hits.append(1))
	plugin.publishRows([])
	first = len(hits)
	time.sleep(2.5)
	plugin.publishRows([])
	assert len(hits) > first, 'a second poll with the same empty sky must still count as a publish'
	assert plugin.refreshPeriod == timedelta(seconds=plugin.interval)


def test_a_failed_fetch_does_not_touch_the_heartbeat(monkeypatch):
	import time
	plugin = Aircraft()
	plugin.publishRows([])
	stamp = int(plugin.realtime[next(k for k in plugin.realtime.keys() if str(k) == 'aircraft.checked')].value)
	time.sleep(2.5)
	plugin.publishRows(None)
	again = int(plugin.realtime[next(k for k in plugin.realtime.keys() if str(k) == 'aircraft.checked')].value)
	assert again == stamp


def test_the_facing_setting_is_the_aircraft_section_and_unset_is_none(monkeypatch):
	"""`[Aircraft] facing` is the plugin level of `lib/facing.py`: a compass point or degrees, blank for unset."""
	plugin = Aircraft.__new__(Aircraft)
	monkeypatch.setattr(plugin, '_get', lambda name, default: {'facing': 'SSW'}.get(name, default), raising=False)
	assert plugin.facing == 'SSW'
	monkeypatch.setattr(plugin, '_get', lambda name, default: default, raising=False)
	assert plugin.facing is None
	monkeypatch.setattr(plugin, '_get', lambda name, default: '180', raising=False)
	assert plugin.facing == '180'
