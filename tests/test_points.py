"""`lib/points.py`: points for maps, from a plugin to a reader, in one process, over the wire and over a restart."""
import asyncio
import json
import time
from datetime import datetime, timezone
from itertools import count

import pytest

from LevityDash.lib import points as module
from LevityDash.lib.plugins import history
from LevityDash.lib.plugins.api import Key, Points, SourcePlugin
from LevityDash.lib.points import PointFeed, PointStore, cleanPoint, openPoints
from LevityDash.lib.wire.client import WireClient
from LevityDash.lib.wire.server import WireServer

STRIKES = 'lightning.strikes'
_serial = count()


class Clock:
	now = 1000.0

	def __call__(self):
		return self.now


@pytest.fixture
def clock():
	return Clock()


@pytest.fixture
def store(clock):
	store = PointStore(clock)
	store.declare('Lightning', STRIKES, Points('Strikes', keep=100, limit=3))
	store.declare('Ships', 'ships', Points('Ships', keep=50))
	return store


def at(time, **more):
	return {'lat': 1.0, 'lon': 2.0, 'time': float(time), **more}


# -- one point --

def test_a_point_is_cleaned():
	when = datetime(2026, 7, 1, tzinfo=timezone.utc)
	clean = cleanPoint({'lat': '40.5', 'lon': 286, 'time': when, 'id': 7, 'speed': 'fast', 'heading': 90, 'label': 'Tern', 'nonsense': 1,
		'extra': {'kind': 'cargo', 'crew': 4, 'route': [1, 2], 'bad': float('nan')}}, now=5)
	assert clean == {'lat': 40.5, 'lon': -74.0, 'time': when.timestamp(), 'id': '7', 'heading': 90.0, 'label': 'Tern', 'extra': {'kind': 'cargo', 'crew': 4}}
	assert cleanPoint({'lat': 1, 'lon': 2}, now=5)['time'] == 5


@pytest.mark.parametrize('point', [{}, {'lat': 91, 'lon': 0}, {'lat': None, 'lon': 0}, {'lat': 1, 'lon': 'x'}, {'lat': 1, 'lon': 1, 'time': 'today'}, {'lat': 1, 'lon': 1, 'time': 1798385121000}, 'here'])
def test_a_point_without_a_place_or_time_is_refused(point):
	with pytest.raises(ValueError):
		cleanPoint(point, now=5)


# -- the store --

def test_events_add_up_and_run_out(store, clock):
	store.publish('Lightning', STRIKES, [at(950), at(990)])
	store.publish('Lightning', STRIKES, [at(990)])
	feed = PointFeed(STRIKES, store=store)
	assert [p['time'] for p in feed.points] == [950, 990, 990] and feed.points[0]['source'] == 'Lightning' and 'n' not in feed.points[0]
	store.publish('Lightning', STRIKES, [at(995), at(800)])
	assert [p['time'] for p in feed.points] == [990, 990, 995], 'the limit drops the oldest, and one too old never comes in'
	clock.now = 1092
	assert [p['time'] for p in feed.points] == [995], 'no plugin has to say so'


def test_a_tracked_point_moves_and_goes(store, clock):
	feed = PointFeed('ships', store=store)
	store.publish('Ships', 'ships', [at(990, id='a', heading=10), at(990, id='b')])
	new, gone = feed.changes()
	assert {p['id'] for p in new} == {'a', 'b'} and gone == ()
	assert store.publish('Ships', 'ships', [at(990, id='a', heading=10)]) == [], 'the same again is no news'
	store.publish('Ships', 'ships', [at(1000, id='a', heading=20)], gone=['b', 'nobody'])
	new, gone = feed.changes()
	assert [p['heading'] for p in new] == [20] and gone == (('Ships', 'b'),)
	assert feed.changes() == ((), ())
	clock.now = 1051
	assert feed.changes() == ((), (('Ships', 'a'),)) and feed.points == ()


def test_two_sources_share_a_key(store):
	store.declare('Other', STRIKES, Points(keep=100))
	store.publish('Lightning', STRIKES, [at(990, id='x')])
	store.publish('Other', STRIKES, [at(980, id='x')])
	assert [p['source'] for p in PointFeed(STRIKES, store=store).points] == ['Other', 'Lightning']
	assert [p['source'] for p in PointFeed(STRIKES, 'Other', store=store).points] == ['Other']
	assert (openPoints('Other:a.b').key, openPoints('Other:a.b').source, openPoints('a.b').source) == ('a.b', 'Other', None)


# -- over the wire --

def test_a_frontend_gets_everything_and_then_what_is_new(store, clock):
	"""Real sockets, two frontends: one from the start and one that comes later. An event is never held twice."""
	first, late = PointStore(clock), PointStore(clock)

	async def settled(want):
		for _ in range(200):
			await asyncio.sleep(0.01)
			if want():
				return
		raise AssertionError('it did not arrive')

	async def scenario():
		server = WireServer()
		loop = asyncio.get_running_loop()
		store.listen(lambda message: asyncio.run_coroutine_threadsafe(server.broadcast(message), loop))
		server.snapshot = store.messages
		await server.start()
		one, two = WireClient(server.url, first.apply), WireClient(server.url, late.apply)
		await one.connect()
		store.publish('Lightning', STRIKES, [at(980), at(990)])
		store.publish('Ships', 'ships', [at(990, id='a', extra={'kind': 'cargo'})])
		await settled(lambda: len(first.read(STRIKES)) == 2 and first.read('ships'))
		store.publish('Lightning', STRIKES, [at(995)])  # goes out while the second one connects
		await two.connect()
		await settled(lambda: len(late.read(STRIKES)) == 3 and len(first.read(STRIKES)) == 3)
		store.publish('Ships', 'ships', [], gone=['a'])
		await settled(lambda: not late.read('ships') and not first.read('ships'))
		assert late.read(STRIKES) == first.read(STRIKES) == store.read(STRIKES)
		for client in (one, two):
			await client.close()
		await server.stop()
	asyncio.run(scenario())


def test_the_message(store):
	store.publish('Ships', 'ships', [at(990, id='a')])
	message = json.loads(json.dumps(store.messages()[1]))
	assert {k: v for k, v in message.items() if k != 'points'} == {'type': 'points', 'source': 'Ships', 'key': 'ships', 'keep': 50, 'limit': 500, 'full': True, 'gone': []}
	other = PointStore(store.clock)
	other.apply({**message, 'points': [at(980, id='old')]})
	other.apply(message)
	assert [p['id'] for p in other.read('ships')] == ['a'], 'a full message replaces what was held'


# -- from a plugin, with the callback on the GUI thread --

@pytest.fixture
def plugin():
	class Storm(SourcePlugin):
		keys = {'storm.count': Key('number', 'Strikes'), 'storm.strikes': Points('Strikes', keep=600), 'storm.cells': Points('Cells', history=True)}
	made = type(f'Storm{next(_serial)}', (Storm,), {})()
	yield made
	with module.store._lock:
		for name in [name for name in module.store._sets if name[0].startswith('Storm')]:
			del module.store._sets[name]


def test_a_plugin_publishes_and_an_item_hears_it_once(dashboard, plugin):
	import threading
	feed, heard = openPoints('storm.strikes'), []
	feed.subscribe(lambda feed: heard.append((threading.current_thread(), len(feed.points))))
	said = []
	plugin.pluginLog.warning, warning = lambda message: said.append(message), plugin.pluginLog.warning
	try:
		def work():
			for _ in range(5):
				plugin.publishPoints('storm.strikes', [{'lat': 1, 'lon': 2}, {'lat': 100, 'lon': 2}])
			plugin.publishPoints('storm.count', [])
		worker = threading.Thread(target=work)
		worker.start()
		worker.join()
		dashboard.wait_until(lambda: heard)
		dashboard.app.processEvents()
		assert heard == [(threading.main_thread(), 5)]
		assert len(said) == 2 and 'needs a lat' in said[0] and 'storm.count' in said[1]
		feed.release()
		plugin.publishPoints('storm.strikes', [{'lat': 1, 'lon': 2}])
		dashboard.app.processEvents()
		assert len(heard) == 1
	finally:
		plugin.pluginLog.warning = warning
		feed.release()


def test_events_come_back_after_a_restart(plugin, tmp_path, monkeypatch):
	monkeypatch.setenv('LEVITYDASH_HISTORY', 'on')
	monkeypatch.setenv('LEVITYDASH_HISTORY_DB', str(tmp_path / 'h.sqlite3'))
	history._forget()
	try:
		now = time.time()
		same = {'lat': 1, 'lon': 2, 'time': now - 10}
		plugin.publishPoints('storm.strikes', [same, same, {'lat': 1, 'lon': 2, 'time': now, 'id': 'tracked'}])
		plugin.publishPoints('storm.cells', [{'lat': 3, 'lon': 4, 'id': 'cell', 'label': 'A'}])
		for held in module.store._sets.values():
			if held.source == plugin.name:
				held.points = {}
		history.restoreLog(plugin)
		strikes = openPoints(f'{plugin.name}:storm.strikes').points
		assert len(strikes) == 2 and all(abs(p['time'] - now + 10) < 0.01 and 'id' not in p for p in strikes), 'events, not things that move'
		assert [p['label'] for p in openPoints('storm.cells').points] == ['A'], 'asked for with history=True'
	finally:
		history._forget()
