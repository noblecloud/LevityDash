import pytest
import asyncio
from types import SimpleNamespace

from LevityDash.lib.plugins.ble import SharedScanner


def test_forgetSeen_empties_the_table_bleak_keeps():
	scanner = SimpleNamespace(_backend=SimpleNamespace(seen_devices={'a': 1, 'b': 2}))
	assert SharedScanner.seenCount(scanner) == 2
	assert SharedScanner.forgetSeen(scanner) == 2
	assert SharedScanner.seenCount(scanner) == 0


def test_a_backend_without_a_table_is_left_alone():
	scanner = SimpleNamespace(_backend=SimpleNamespace())
	assert SharedScanner.seenCount(scanner) is None
	assert SharedScanner.forgetSeen(scanner) == 0


def test_the_prune_loop_empties_it_on_the_interval():
	async def run():
		shared = SharedScanner()
		shared.PRUNE_EVERY = 0.01
		scanner = SimpleNamespace(_backend=SimpleNamespace(seen_devices={'a': 1}))
		task = asyncio.ensure_future(shared._pruneLoop(scanner))
		await asyncio.sleep(0.05)
		task.cancel()
		return scanner._backend.seen_devices
	assert asyncio.run(run()) == {}


def test_dispatch_counts_advertisements_and_deliveries():
	shared = SharedScanner()
	shared.subscribe('a', lambda d, x: d == 1, lambda d, x: None)
	shared.dispatch(1, None)
	shared.dispatch(2, None)
	assert (shared.advertisements, shared.delivered) == (2, 1)


def test_plainAdvertisement_turns_data_to_bytes_and_keeps_the_rest():
	from LevityDash.lib.plugins.ble import plainAdvertisement

	class Data:   # stands in for an NSData: buffer-like, not bytes
		def __init__(self, raw): self.raw = raw
		def __bytes__(self): return self.raw
		def __buffer__(self, flags): return memoryview(self.raw)
		def bytes(self): return memoryview(self.raw)

	adv = {'kCBAdvDataManufacturerData': Data(b'\x01\x02abc'), 'kCBAdvDataServiceData': {'uuid': Data(b'xy')},
		'kCBAdvDataLocalName': 'GVH5102', 'kCBAdvDataServiceUUIDs': ['u1']}
	for _ in range(1):
		plain = plainAdvertisement(adv)
		assert plain['kCBAdvDataManufacturerData'] == b'\x01\x02abc'
		assert plain['kCBAdvDataManufacturerData'][2:] == b'abc'
		assert plain['kCBAdvDataServiceData'] == {'uuid': b'xy'}
		assert plain['kCBAdvDataLocalName'] == 'GVH5102' and plain['kCBAdvDataServiceUUIDs'] == ['u1']


def test_installPlainAdvertisements_wraps_the_callback_and_declines_other_backends():
	from LevityDash.lib.plugins.ble import installPlainAdvertisements
	seen = []
	backend = SimpleNamespace(_manager=SimpleNamespace(callbacks={}))
	backend._manager.callbacks[id(backend)] = lambda p, a, r: seen.append((p, a, r))
	assert installPlainAdvertisements(SimpleNamespace(_backend=backend)) is True
	backend._manager.callbacks[id(backend)]('per', {'k': b'v'}, -50)
	assert seen == [('per', {'k': b'v'}, -50)]
	assert installPlainAdvertisements(SimpleNamespace(_backend=SimpleNamespace())) is False


def test_the_conversion_is_on_for_macos_and_the_switch_turns_it_off(monkeypatch):
	import LevityDash.lib.plugins.ble as ble
	monkeypatch.delenv('LEVITY_BLE_PLAIN', raising=False)
	monkeypatch.setattr(ble.sys, 'platform', 'darwin')
	assert ble.plainAdvertisementsWanted() is True
	monkeypatch.setattr(ble.sys, 'platform', 'linux')
	assert ble.plainAdvertisementsWanted() is False
	monkeypatch.setenv('LEVITY_BLE_PLAIN', '1')
	assert ble.plainAdvertisementsWanted() is True
	monkeypatch.setattr(ble.sys, 'platform', 'darwin')
	monkeypatch.setenv('LEVITY_BLE_PLAIN', '0')
	assert ble.plainAdvertisementsWanted() is False


def test_a_value_that_is_not_a_buffer_passes_through_and_does_not_spoil_the_others():
	import collections.abc
	from LevityDash.lib.plugins import ble

	class Array:   # an NSArray stand-in: a Sequence by registration only, neither list nor tuple, no buffer
		def __init__(self, *items): self.elements = items
		def __iter__(self): return iter(self.elements)
		def __len__(self): return len(self.elements)
		def __getitem__(self, i): return self.elements[i]
	collections.abc.Sequence.register(Array)

	class Data:
		def __init__(self, raw): self.raw = raw
		def __buffer__(self, flags): return memoryview(self.raw)

	class Broken:   # a buffer whose copy fails
		def __buffer__(self, flags): raise BufferError('nope')

	services = Array('u1', 'u2')
	before = dict(ble.PLAIN_STATS)
	plain = ble.plainAdvertisement({'kCBAdvDataServiceUUIDs': services, 'kCBAdvDataManufacturerData': Data(b'\x01\x02xyz'),
		'odd': Broken(), 'kCBAdvDataTxPowerLevel': 8})
	assert plain['kCBAdvDataServiceUUIDs'] is services
	assert plain['kCBAdvDataManufacturerData'] == b'\x01\x02xyz'
	assert isinstance(plain['odd'], Broken) and plain['kCBAdvDataTxPowerLevel'] == 8
	assert ble.PLAIN_STATS['converted'] == before['converted'] + 1
	assert ble.PLAIN_STATS['failed_values'] == before['failed_values'] + 1
	ble.plainAdvertisement({'kCBAdvDataLocalName': 'x'})
	assert ble.PLAIN_STATS['untouched'] == before['untouched'] + 1


def test_the_pool_is_pushed_and_popped_in_order_on_the_same_thread_even_when_it_raises(monkeypatch):
	import threading
	import LevityDash.lib.plugins.ble as ble
	events = []
	counter = iter(range(1, 100))

	def push():
		token = next(counter)
		events.append(('push', token, threading.get_ident()))
		return token

	def pop(token):
		events.append(('pop', token, threading.get_ident()))

	monkeypatch.setattr(ble, '_poolFunctions', (push, pop))
	for k in ble.POOL_STATS:
		ble.POOL_STATS[k] = 0

	def discovered(central, peripheral, adv, rssi):
		if peripheral == 'bad':
			raise ValueError('boom')
		return 'ok'

	manager = SimpleNamespace(did_discover_peripheral=discovered)
	scanner = SimpleNamespace(_backend=SimpleNamespace(_manager=manager))
	assert ble.installAutoreleasePool(scanner) is True
	assert manager.did_discover_peripheral('c', 'good', {}, 1) == 'ok'
	with pytest.raises(ValueError):
		manager.did_discover_peripheral('c', 'bad', {}, 1)
	assert [(e[0], e[1]) for e in events] == [('push', 1), ('pop', 1), ('push', 2), ('pop', 2)]
	assert len({e[2] for e in events}) == 1
	assert ble.POOL_STATS == {'entered': 2, 'left': 2, 'raised': 1}
	assert ble.installAutoreleasePool(SimpleNamespace(_backend=SimpleNamespace())) is False


def test_no_python_object_stands_for_the_pool(monkeypatch):
	"""The crash: a `gc.get_objects()` list held the pool object and dropped it on another thread. With push/pop there is nothing to hold."""
	import gc
	import LevityDash.lib.plugins.ble as ble
	seen = []
	monkeypatch.setattr(ble, '_poolFunctions', (lambda: 7, lambda token: seen.extend(
		type(o).__name__ for o in gc.get_objects() if type(o).__name__ == 'NSAutoreleasePool')))
	manager = SimpleNamespace(did_discover_peripheral=lambda *a: None)
	assert ble.installAutoreleasePool(SimpleNamespace(_backend=SimpleNamespace(_manager=manager))) is True
	manager.did_discover_peripheral('c', 'p', {}, 1)
	assert seen == []


def test_without_libobjc_the_pool_is_declined(monkeypatch):
	import LevityDash.lib.plugins.ble as ble
	monkeypatch.setattr(ble, '_poolFunctions', ())
	manager = SimpleNamespace(did_discover_peripheral=lambda *a: None)
	original = manager.did_discover_peripheral
	assert ble.installAutoreleasePool(SimpleNamespace(_backend=SimpleNamespace(_manager=manager))) is False
	assert manager.did_discover_peripheral is original


def test_the_pool_switch(monkeypatch):
	import LevityDash.lib.plugins.ble as ble
	monkeypatch.delenv('LEVITY_BLE_POOL', raising=False)
	monkeypatch.setattr(ble.sys, 'platform', 'darwin')
	assert ble.autoreleasePoolWanted() is True
	monkeypatch.setenv('LEVITY_BLE_POOL', 'off')
	assert ble.autoreleasePoolWanted() is False
	monkeypatch.setattr(ble.sys, 'platform', 'linux')
	monkeypatch.delenv('LEVITY_BLE_POOL')
	assert ble.autoreleasePoolWanted() is False
