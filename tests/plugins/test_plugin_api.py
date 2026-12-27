"""`lib/plugins/api.py`: a plugin publishes plain values, `None` clears one, a bad one never breaks its key, and keys
can be added while it runs."""
import asyncio
import time
from itertools import count

import pytest

from LevityDash.lib.plugins.api import HttpError, Key, PollingPlugin, SourcePlugin
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.plugins.observation import TimeSeriesItem
from LevityDash.lib.utils.various import NoValue
from LevityDash.lib.wire.bridge import LoopbackBridge
from LevityDash.lib.wire.containers import RemoteSource
from datetime import datetime, timedelta, timezone  # after LevityDash, which puts its own `datetime` in place

NOW = 'toy.power.now'
_serial = count()


class Toy(SourcePlugin):
	keys = {
		NOW: Key('W', 'House power'),
		'toy.status': Key('text', 'Status'),
		'toy.share': Key('%', 'Share'),
		'toy.fraction': Key('%', 'Share', fraction=True),
		'toy.count': Key('number', 'Count'),
		'toy.since': Key('time', 'Since'),
		'toy.running': Key('bool', 'Running'),
		'toy.speed': Key(('mi', 'hr'), 'Speed', type='wind'),
	}
	settings = {'host': 'meter.local', 'port': 80, 'names': ['a', 'b'], 'loud': False}


class Poller(PollingPlugin):
	keys = {NOW: Key('W')}
	interval = 30


@pytest.fixture
def toy():
	# Containers are kept per plugin name, so each test gets a plugin of a name of its own.
	return type(f'Toy{next(_serial)}', (Toy,), {})()


@pytest.fixture
def lines(monkeypatch):
	"""What a plugin logs at warning or above."""
	def attach(plugin):
		said = []
		monkeypatch.setattr(plugin, 'pluginLog', type('Log', (), {
			**{level: (lambda self, message, *a, _l=level, **k: said.append(message) if _l in ('warning', 'error') else None) for level in ('debug', 'info', 'warning', 'error')},
			'exception': lambda self, e, **k: said.append(repr(e)),
		})())
		return said
	return attach


def value(plugin, key):
	return plugin[key].value.value


def test_plain_values_arrive_in_their_units(toy):
	when = datetime(2026, 7, 1, 12, tzinfo=timezone.utc)
	toy.publish({NOW: 412.5, 'toy.status': 'idle', 'toy.share': 45.8, 'toy.fraction': 0.458, 'toy.count': '3', 'toy.since': when, 'toy.running': 'off', 'toy.speed': 12})
	assert float(value(toy, NOW)) == 412.5 and str(value(toy, NOW)).endswith('W')
	assert value(toy, 'toy.status') == 'idle'
	assert float(value(toy, 'toy.share')) == pytest.approx(0.458) and str(value(toy, 'toy.share')).startswith('46')
	assert float(value(toy, 'toy.fraction')) == pytest.approx(0.458)
	assert float(value(toy, 'toy.count')) == 3
	assert value(toy, 'toy.since').timestamp() == when.timestamp()
	assert value(toy, 'toy.running') is False or value(toy, 'toy.running') == False  # noqa: E712
	assert toy[NOW].title == 'House power'


def test_a_plugin_can_say_when_a_reading_was_taken(toy):
	import _datetime  # the plain class, which a plugin can end up with
	taken = _datetime.datetime.now(_datetime.timezone.utc) - _datetime.timedelta(seconds=90)
	toy.publish({NOW: 1}, at=taken)
	assert toy[NOW].value.timestamp.timestamp() == pytest.approx(taken.timestamp(), abs=15)


def test_a_percentage_under_one_is_not_taken_for_a_fraction(toy):
	toy.publish({'toy.share': 0.4})
	assert float(value(toy, 'toy.share')) == pytest.approx(0.004)


@pytest.mark.parametrize('bad', ['unavailable', '', float('nan'), float('inf'), [1, 2], {'a': 1}, b'1'])
def test_number_bad_number(toy, lines, bad):
	said = lines(toy)
	toy.publish({NOW: 1})
	for _ in range(3):
		toy.publish({NOW: bad, 'toy.count': 7})
	assert value(toy, NOW) is NoValue
	assert float(value(toy, 'toy.count')) == 7, 'the other keys of the batch go on'
	assert len(said) == 1 and NOW in said[0], 'said once, not once per poll'
	toy.publish({NOW: 5})
	assert float(value(toy, NOW)) == 5


def test_bad_text_through_the_old_route_does_not_break_the_key(toy):
	"""The bug as it was: a stored word made every later update of the key raise `'str' has no attribute 'dimension'`."""
	def push(v):
		at = datetime.now(timezone.utc)
		toy.realtime.update({'timestamp': int(at.timestamp()), CategoryItem(NOW): TimeSeriesItem(v, at), CategoryItem('toy.count'): TimeSeriesItem(7, at)})
	push(1)
	push('unavailable')
	push([1])
	assert float(value(toy, NOW)) == 1 and float(value(toy, 'toy.count')) == 7
	push(5)
	assert float(value(toy, NOW)) == 5


def test_an_update_that_raises_does_not_leave_the_plugin_mute(toy, monkeypatch):
	def boom(*_):
		raise RuntimeError('boom')
	with monkeypatch.context() as patch:
		patch.setattr(type(toy.realtime), 'calculateMissing', boom)
		with pytest.raises(RuntimeError):
			toy.publish({NOW: 1})
	assert not toy.realtime.accumulator.muted


def test_none_clears_and_tells_the_displays(toy):
	toy.publish({NOW: 1})
	heard = []
	toy.publisher.connectSlot(lambda data: heard.append({str(k) for keys in data.keys.values() for k in keys}))
	toy.publish({NOW: None})
	assert value(toy, NOW) is NoValue and not toy[NOW].value.isValid
	assert heard == [{NOW}]
	toy.publish({NOW: None})
	assert heard == [{NOW}], 'cleared already: nothing new to say'
	assert not [k for k, _ in toy.realtime.archived.items() if str(k) == NOW] or toy.realtime.archived[CategoryItem(NOW)] is not None


def test_a_key_that_never_had_a_value_is_left_alone(toy):
	toy.publish({NOW: None})
	assert CategoryItem(NOW) not in toy.realtime


def test_none_reaches_a_remote_display(toy):
	bridge, source = LoopbackBridge(dispatcher=None), RemoteSource(name='Toy')

	def relay():
		return bridge._relay(source, CategoryItem(NOW), toy[NOW])

	toy.publish({NOW: 1})
	assert float(relay().value.value) == 1
	toy.publish({NOW: None})
	remote = relay()
	assert remote.value.value is NoValue and remote.value.isCleared and not remote.value.isValid
	toy.publish({NOW: 2})
	remote = relay()
	assert float(remote.value.value) == 2 and remote.value.isValid


def test_an_unknown_key_is_named_once(toy, lines):
	said = lines(toy)
	toy.publish({'toy.nope': 1, NOW: 2})
	toy.publish({'toy.nope': 1, NOW: 3})
	assert float(value(toy, NOW)) == 3
	assert len(said) == 1 and 'toy.nope' in said[0] and 'declare' in said[0]


def test_devices_behind_one_key_stay_apart(toy):
	toy.publish({f'{NOW}#attic': 1, f'{NOW}#cellar': 2})
	assert (float(value(toy, f'{NOW}#attic')), float(value(toy, f'{NOW}#cellar'))) == (1, 2)
	toy.publish({f'{NOW}#attic': None})
	assert value(toy, f'{NOW}#attic') is NoValue and float(value(toy, f'{NOW}#cellar')) == 2


def test_keys_can_be_declared_while_running(toy):
	toy.publish({NOW: 1})
	toy.declare({'toy.new': Key('c', 'New one')})
	toy.publish({'toy.new': 20, NOW: 2})
	assert toy['toy.new'].title == 'New one' and 'º' in f"{value(toy, 'toy.new'):unit}" or '°' in str(value(toy, 'toy.new'))
	assert float(value(toy, NOW)) == 2
	remote = LoopbackBridge(dispatcher=None)._relay(RemoteSource(name='Toy'), CategoryItem('toy.new'), toy['toy.new'])
	assert remote.title == 'New one' and float(remote.value.value) == float(value(toy, 'toy.new'))


def test_a_declared_unit_can_change(toy):
	toy.publish({NOW: 3})
	toy.declare({NOW: Key('kW', 'House power')})
	assert CategoryItem(NOW) not in toy.realtime, 'a reading in the old unit is not kept as one in the new'
	toy.publish({NOW: 3})
	assert str(value(toy, NOW)).endswith('kW') and toy[NOW].metadata['sourceUnit'] == 'kW'


@pytest.mark.parametrize('unit', ['w', 'Watts', 'special', ('mi', 'nope'), ('W', 'hr'), ('mi',)])
def test_a_unit_nobody_knows_is_refused_where_it_is_written(unit):
	with pytest.raises(ValueError):
		Key(unit)


def test_the_near_miss_is_named():
	with pytest.raises(ValueError, match="did you mean 'W'"):
		Key('w')


# -- settings ------------------------------------------------------------------


def test_settings_make_the_config_file_and_keep_their_types(toy, monkeypatch, lines):
	assert toy.enabled is False
	assert (toy.setting('host'), toy.setting('port'), toy.setting('names'), toy.setting('loud')) == ('meter.local', 80, ['a', 'b'], False)
	section = toy.config[toy.settingsSection]
	try:
		section['port'], section['loud'], section['names'] = '8080', 'yes', 'x, y'
		assert (toy.setting('port'), toy.setting('loud'), toy.setting('names')) == (8080, True, ['x', 'y'])
		said = lines(toy)
		section['port'] = 'eighty'
		assert toy.setting('port') == 80 and toy.setting('port') == 80
		assert len(said) == 1 and 'port' in said[0]
	finally:
		section['port'], section['loud'], section['names'] = '80', 'False', 'a, b'


def test_a_secret_comes_from_the_environment(toy, monkeypatch, lines):
	said = lines(toy)
	section = toy.config[toy.settingsSection]
	section['host'] = 'env:TOY_HOST'
	try:
		assert toy.setting('host') == 'meter.local' and 'TOY_HOST' in said[0]
		monkeypatch.setenv('TOY_HOST', 'hunter2')
		assert toy.setting('host') == 'hunter2'
		assert not any('hunter2' in line for line in said)
	finally:
		section['host'] = 'meter.local'


# -- polling -------------------------------------------------------------------


def test_one_poll_publishes_and_says_when_the_next_is():
	class P1(Poller):
		async def fetch(self):
			return {NOW: 5}
	plugin = P1()
	assert asyncio.run(plugin.poll()) == 30
	assert float(value(plugin, NOW)) == 5
	assert plugin.refreshPeriod == timedelta(seconds=30)
	assert plugin.lastContact is not None, 'a source that answers the same thing for hours is not silent'


def test_a_blocking_fetch_runs_on_a_thread_of_the_plugins_own():
	import threading
	names = []

	class P2(Poller):
		def fetch(self):
			names.append(threading.current_thread().name)
			return {NOW: 5}
	plugin = P2()
	asyncio.run(plugin.poll())
	assert names[0].startswith('P2-fetch') and float(value(plugin, NOW)) == 5


def test_a_fetch_that_never_answers_is_given_up_on(lines):
	import threading
	release = threading.Event()

	class P3(Poller):
		timeout = 0.1

		def fetch(self):
			release.wait(20)
	plugin = P3()
	said = lines(plugin)
	started = time.monotonic()
	try:
		async def once():
			await plugin.poll()
			assert time.monotonic() - started < 5
			release.set()
		asyncio.run(once())
	finally:
		release.set()
	assert len(said) == 1 and 'no answer' in said[0]


def test_failures_wait_longer_and_are_said_once(lines):
	class P4(Poller):
		failing = True
		failures = 0

		async def fetch(self):
			if self.failing:
				raise HttpError('http://meter.local/status: 500 Oops', 500)
			return {NOW: 1}

		def onFailure(self, error):
			self.failures += 1
	plugin = P4()
	said = lines(plugin)

	async def run():
		waits = [await plugin.poll() for _ in range(6)]
		plugin.failing = False
		return waits, await plugin.poll()
	waits, after = asyncio.run(run())
	assert waits == [30, 60, 120, 240, 300, 300] and after == 30
	assert plugin.failures == 6
	assert len(said) == 2 and '500 Oops' in said[0] and 'working again after 6' in said[1]


def test_the_source_can_ask_to_be_left_alone_for_longer():
	class P5(Poller):
		async def fetch(self):
			raise HttpError('429', 429, {'Retry-After': '900'})
	assert asyncio.run(P5().poll()) == 900


def test_a_fetch_can_choose_the_next_wait():
	class P6(Poller):
		async def fetch(self):
			return {}

		def nextWait(self):
			return 7
	assert asyncio.run(P6().poll()) == 7


def test_the_interval_comes_from_the_config_when_it_is_there():
	class Slow(Poller):
		settings = {'interval': 45}
	assert Slow().pollInterval == 45


def test_start_polls_until_it_is_stopped_and_can_start_again():
	class Live(Poller):
		interval = 1
		fetched = 0

		async def fetch(self):
			type(self).fetched += 1
			return {NOW: self.fetched}

	plugin = Live()

	def wait(condition):
		end = time.monotonic() + 10
		while not condition():
			assert time.monotonic() < end
			time.sleep(0.02)
	for _ in range(2):
		before = Live.fetched
		plugin.start()
		wait(lambda: Live.fetched > before and plugin.running)
		plugin.stop()
		wait(lambda: 'loop' not in plugin.__dict__)


def test_nothing_is_fetched_without_a_location_when_it_needs_one(monkeypatch, lines):
	from LevityDash.lib.config import userConfig

	class Local(Poller):
		requiresLocation = True
		fetched = 0

		async def fetch(self):
			self.fetched += 1
			return {}
	plugin = Local()
	said = lines(plugin)
	monkeypatch.setattr(userConfig, 'locationKnown', False, raising=False)
	asyncio.run(plugin.poll())
	asyncio.run(plugin.poll())
	assert plugin.fetched == 0 and len(said) == 1
	monkeypatch.setattr(userConfig, 'locationKnown', True, raising=False)
	asyncio.run(plugin.poll())
	assert plugin.fetched == 1


# -- the plugins that moved onto it --------------------------------------------


def test_host_shows_a_share_as_a_share():
	"""It publishes 0.375 for 37.5 %, and used to show it as 0 %."""
	from LevityDash.lib.plugins.builtin.Host import Host
	host = Host()
	host.publish({'system.cpu.usage': 0.375})
	assert float(value(host, 'system.cpu.usage')) == pytest.approx(0.375)


def test_a_scenario_keeps_its_own_keys(monkeypatch):
	monkeypatch.setenv('LEVITYDASH_FIXTURE', 'hot-clear-day')
	from LevityDash.lib.plugins.builtin.Fixture import loadScenario
	mine = next(iter(loadScenario('hot-clear-day')['keys'])).partition('#')[0]

	class Shadow(SourcePlugin):
		keys = {mine: Key('number'), NOW: Key('W')}
	plugin = Shadow()
	plugin.publish({mine: 1, NOW: 2})
	assert CategoryItem(mine) not in plugin.realtime and float(value(plugin, NOW)) == 2


def test_a_plugin_says_how_many_keys_it_has_published(toy):
	"""The Plugins menu shows this count. The `keys` mapping of a class must not hide the method it comes from."""
	from LevityDash.lib.wire.messages import plugin_key_count
	assert plugin_key_count(toy) == len(toy.keys())
	before = plugin_key_count(toy)
	toy.publish({NOW: 41, 'toy.status': 'on'})
	assert plugin_key_count(toy) >= before + 2
