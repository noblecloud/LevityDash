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
