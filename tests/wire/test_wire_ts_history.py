"""The wire timeseries path serves a whole key's stored past, not only what the plugin still holds.

A graph asks for a key, not one observation: `Container.timeseries` merges every source of the key, and after a
restart only the items the plugin still held in memory are in it. The live path fills that gap with
`Container.backfillInBackground` (Graph.connectTimeseries); this covers the same past crossing the wire on a
'ts_response'. Before the backend called `Container.backfill` from `_resolve_ts_request`, a mode=remote graph started
at "now" even though history held days of readings for its key.

Uses a real Fixture plugin, real SQLite history, and the real RemoteBackend/WireServer/WireClient, matching
test_wire_ts_end_to_end.py's transport setup.
"""
import asyncio
import itertools
import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from LevityDash.lib.plugins import history
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.wire.backend import RemoteBackend
from LevityDash.lib.wire.client import WireClient
from LevityDash.lib.wire.messages import build_ts_request, decode_ts_response
from LevityDash.lib.wire.server import WireServer
from PySide6.QtWidgets import QApplication

#: A key the fixture publishes in realtime only (no hourly series): its past can only come from the 'realtime'
#: snapshots `recordRealtime` writes, which is exactly what `readSeries`/`backfill` reads.
KEY = CategoryItem('environment.temperature.high')
#: Container.__new__ caches one instance per (source name, key) for the life of the process, so each test's plugin
#: gets its own name and therefore its own container.
_names = itertools.count()


def _name() -> str:
	return f'WireHistory{next(_names)}'


@pytest.fixture
def db(tmp_path, monkeypatch):
	path = tmp_path / 'history.sqlite3'
	monkeypatch.setenv('LEVITYDASH_HISTORY_DB', str(path))
	monkeypatch.delenv('LEVITYDASH_HISTORY', raising=False)
	history._forget()
	yield path
	history._forget()


def _plugin(monkeypatch, name: str):
	"""A real Fixture plugin under a per-test name. It keeps no log, so `recordRealtime` is its history."""
	from LevityDash.lib.plugins.builtin import Fixture as F
	monkeypatch.setenv(F.ENV_VAR, 'house-day')

	class Recorded(F.Fixture, realtime=True, hourly=True, logged=False):
		pass

	Recorded.name = name
	plugin = Recorded()
	plugin.publish()
	return plugin


def _write_realtime(plugin, hours_ago) -> list:
	"""One realtime snapshot per entry in `hours_ago`, past the store's per-plugin throttle."""
	now = datetime.now(timezone.utc)
	written = []
	for hours in hours_ago:
		when = now - timedelta(hours=hours)
		assert history.recordRealtime(plugin, when=when) > 0
		history.historyStore()._lastWrite.clear()
		written.append(when)
	return written


def _has_near(times, when, tolerance=timedelta(minutes=1)):
	return any(abs((t - when).total_seconds()) <= tolerance.total_seconds() for t in times)


def _request(plugin):
	"""Ask the real backend for KEY's series over a socket, pumping Qt so the backend's Qt-thread hop runs."""
	app = QApplication.instance()
	assert app is not None, 'expected the LevityDash package import to have already constructed a QApplication'
	backend = RemoteBackend(send=lambda message: None)
	backend._plugins[plugin.name] = plugin
	message = build_ts_request(source=plugin.name, key=str(KEY), min_period=timedelta(hours=-6), max_period=timedelta(hours=1))

	async def scenario():
		server = WireServer(on_request=backend.handle_ts_request)
		await server.start()
		client = WireClient(server.url, lambda m: None)
		await client.connect()
		try:
			task = asyncio.ensure_future(client.request(message, timeout=20.0))
			# RemoteBackend marshals the lookup onto the Qt main thread with a queued signal: process events until
			# the request task completes.
			deadline = asyncio.get_running_loop().time() + 20.0
			while not task.done() and asyncio.get_running_loop().time() < deadline:
				app.processEvents()
				await asyncio.sleep(0.01)
			return await task
		finally:
			await client.close()
			await server.stop()

	return asyncio.run(scenario())


def test_ts_response_carries_the_stored_past(db, monkeypatch):
	name = _name()
	plugin = _plugin(monkeypatch, name)
	written = _write_realtime(plugin, (5, 4, 3, 2))
	container = plugin[KEY]
	assert not len(container.timeseries), 'the series starts with nothing before it is rebuilt'

	response = _request(plugin)
	ok, points, error = decode_ts_response(response)
	assert ok, error
	assert points, 'the ts_response carried no points at all'

	times = [when for when, _ in points]
	for when in written:
		# The reading lands in the hour bucket that contains it, so the tolerance is one bucket, not one minute.
		assert _has_near(times, when, tolerance=timedelta(hours=1)), f'the stored reading of {when} did not reach the wire'
	# The past, not only the one live value: the oldest answered point is the oldest stored one (to the
	# bucket its reading fell in).
	assert times[0] <= written[0] + timedelta(hours=1)

	# One point per forecast bucket: the dense stored snapshots are averaged onto the same uniform grid the
	# forecast rows sit on, rather than reaching the graph at their own cadence.
	from LevityDash.lib.wire.backend import _bucketStep
	step = _bucketStep(container.timeseries)
	assert isinstance(step, timedelta)
	seconds = int(step.total_seconds())
	assert all(int(t.timestamp()) % seconds == 0 for t in times), 'a bucket is stamped with its edge, not the mean of its readings'
	gaps = {(b - a).total_seconds() for a, b in zip(times, times[1:])}
	assert all(gap % seconds == 0 for gap in gaps), f'buckets are off the grid: gaps {sorted(gaps)} for a {step} period'
	assert len(points) <= 9, f'a 7-hour window at {step} should be about 8 points, got {len(points)}'

	# A second request reuses the seeded series instead of re-reading history.
	reads = []
	original = history.readSeries

	def counting(*args, **kwargs):
		reads.append(args[2] if len(args) > 2 else None)
		return original(*args, **kwargs)

	monkeypatch.setattr(history, 'readSeries', counting)
	ok, again, error = decode_ts_response(_request(plugin))
	assert ok, error
	for when in written:
		assert _has_near([when for when, _ in again], when, tolerance=timedelta(hours=1)), 'the second response lost the stored past'
	assert not reads, 'the stored points are read once and kept, not re-read on every request'


def test_the_live_path_still_seeds_the_series_directly(db, monkeypatch):
	"""The call the fix uses is the one the live path already made; its behavior is unchanged."""
	name = _name()
	plugin = _plugin(monkeypatch, name)
	written = _write_realtime(plugin, (4, 3))
	container = plugin[KEY]

	assert container.backfill() >= len(written)

	times = [item.timestamp for item in container.timeseries.list]
	assert _has_near(times, written[0])
	assert _has_near(times, written[1])
	assert container.backfill() == 0, 'a second backfill is a no-op'
