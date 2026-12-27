"""A graph keeps the window it had before a restart: its series is seeded from the stored history.

`restoreLog` only refilled a plugin's own log, and it runs after the dashboard (and its graphs) are built; a
forecast-only plugin (OpenMeteo) keeps no log at all. Two halves fix that: the restored log now announces its keys on
the plugin's publisher, and `MeasurementTimeSeries.backfill` seeds a graph's or a polar plot's series with the stored
realtime snapshots and past forecast rows, which no log ever held.
"""
import asyncio
import itertools
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from LevityDash.lib.plugins import history
from LevityDash.lib.plugins.categories import CategoryItem

KEY = CategoryItem('environment.temperature.temperature')
#: Container.__new__ caches one instance per (source name, key) for the life of the process, so each test's plugin
#: gets its own name and therefore its own container and its own worker pool.
_names = itertools.count()


def _name() -> str:
	return f'Logged{next(_names)}'



@pytest.fixture
def db(tmp_path, monkeypatch):
	path = tmp_path / 'history.sqlite3'
	monkeypatch.setenv('LEVITYDASH_HISTORY_DB', str(path))
	monkeypatch.delenv('LEVITYDASH_HISTORY', raising=False)
	history._forget()
	yield path
	history._forget()


def _plugin(monkeypatch, name: str):
	"""A logged plugin with fixed values, built the way the Fixture builds itself. `name` is the same across a
	restart, and unique to the test, so one test's container or stored rows never leak into another's."""
	from LevityDash.lib.plugins.builtin import Fixture as F
	monkeypatch.setenv(F.ENV_VAR, 'house-day')

	class Logged(F.Fixture, realtime=True, hourly=True, logged=True):
		pass

	Logged.name = name
	plugin = Logged()
	plugin.publish()
	return plugin


def _time(entry) -> datetime:
	"""An observation's own time, whether it kept it as a datetime or wrapped it in an ObservationTimestamp."""
	when = entry.timestamp
	while not isinstance(when, datetime):
		when = when.value
	return when


def _write_log(plugin, hours_ago):
	"""Write one log entry per hour, each past the store's one-a-minute throttle."""
	now = datetime.now(timezone.utc)
	written = []
	for hours in hours_ago:
		when = now - timedelta(hours=hours)
		assert history.recordLog(plugin, plugin.realtime.archived.items(), when=when) > 0
		history.historyStore()._lastWrite.clear()
		written.append(when)
	return written


def _readingsNear(series, entry) -> list:
	"""The points that draw `entry`'s reading: those within the log period of it, without the forecast's own.

	A series holds the hourly forecast's past hours too, so within 5 minutes of the top of an hour there is a
	forecast point next to the reading. That is another value, not a second copy. A reading taken exactly on the
	hour shares the forecast's slot, so a point at its own time counts whatever its kind.
	"""
	observed = entry[KEY].timestamp
	return [
		item.timestamp for item in series.list
		if abs((item.timestamp - _time(entry)).total_seconds()) <= 301
		and ('Hourly' not in type(item).__name__ or item.timestamp == observed)
	]


def test_a_restarted_series_gets_the_stored_window_back(db, monkeypatch, caplog):
	name = _name()
	plugin = _plugin(monkeypatch, name)
	written = _write_log(plugin, (5, 4, 3))

	history._forget()  # a restart: a new process opens the file again
	again = _plugin(monkeypatch, name)
	container = again[KEY]
	assert not len(container.timeseries), 'the plugin starts with its in-memory series empty'

	import logging as logging_module
	caplog.set_level(logging_module.INFO, logger=container.timeseries.log.name)
	assert container.backfill() > 0  # the past hours of the hourly forecast, which no log holds

	# Then the plugins start: the log is restored and announces its keys, which is what reaches the series.
	assert history.restoreLog(again) == 3
	container.timeseries.update()

	series = container.timeseries
	times = [item.timestamp for item in series.list]  # what the graph and the polar plot read
	assert times == sorted(times), 'the restored points are in time order'
	for when in written:
		assert any(abs((t - when).total_seconds()) < 301 for t in times), f'{when} was not restored'
	restored = [record for record in caplog.records if 'stored points of temperature from history' in record.getMessage()]
	assert restored and restored[0].levelno == logging_module.INFO  # how many points, at INFO, per key


def test_live_data_appends_without_duplicating_the_stored_points(db, monkeypatch):
	name = _name()
	plugin = _plugin(monkeypatch, name)
	written = _write_log(plugin, (5, 4, 3))
	history._forget()
	again = _plugin(monkeypatch, name)
	container = again[KEY]
	container.backfill()
	before = len(container.timeseries)

	asyncio.run(again.logValues())  # the first live reading after the restart
	again.log.update(again.realtime.archived)  # logValues schedules the log update on a worker; do it here
	container.timeseries.update()
	series = container.timeseries

	# The live reading is one point, not two: the log entry and the realtime value it was archived from have the same
	# time, and the series keys on it.
	entry = next(iter(again.log.timeseries.values()))
	assert len(_readingsNear(series, entry)) == 1, 'the live reading is duplicated'
	assert len(series) >= before, 'a backfilled point was lost when the live data arrived'


def test_a_restored_log_and_the_stored_points_are_drawn_once(db, monkeypatch):
	name = _name()
	plugin = _plugin(monkeypatch, name)
	_write_log(plugin, (5, 4, 3))
	history._forget()
	again = _plugin(monkeypatch, name)
	container = again[KEY]
	container.backfill()  # a graph, built before the log was restored
	assert history.restoreLog(again) == 3  # then the plugins start
	container.timeseries.update()

	series = container.timeseries
	entries = list(again.log.timeseries.values())
	assert entries
	for entry in entries:
		near = _readingsNear(series, entry)
		assert len(near) == 1, f'the restored reading of {_time(entry)} is drawn {len(near)} times'


def test_a_backend_that_cannot_be_read_leaves_the_live_data_alone(db, monkeypatch):
	name = _name()
	plugin = _plugin(monkeypatch, name)
	_write_log(plugin, (2,))
	history._forget()
	again = _plugin(monkeypatch, name)
	store = history.historyStore()

	def unavailable(*args, **kwargs):
		raise OSError('the history server is down')

	monkeypatch.setattr(store.backend, 'read', unavailable)
	container = again[KEY]
	assert container.backfill() == 0  # no exception, just no stored points

	asyncio.run(again.logValues())
	container.timeseries.update()
	assert len(container.timeseries) >= 1, 'live data still reaches the series'


def test_the_read_runs_off_the_calling_thread(db, monkeypatch):
	name = _name()
	plugin = _plugin(monkeypatch, name)
	_write_log(plugin, (3,))
	history._forget()
	again = _plugin(monkeypatch, name)
	store = history.historyStore()
	original = store.backend.read
	threads = []

	def slow(*args, **kwargs):
		threads.append(threading.current_thread().name)
		time.sleep(0.4)
		return original(*args, **kwargs)

	monkeypatch.setattr(store.backend, 'read', slow)
	from PySide6.QtCore import QCoreApplication
	app = QCoreApplication.instance() or QCoreApplication([])
	container = again[KEY]
	started = time.monotonic()
	container.backfillInBackground()
	assert time.monotonic() - started < 0.3, 'scheduling the read must not wait for it'

	deadline = time.monotonic() + 10
	while time.monotonic() < deadline and not (threads and len(container.timeseries)):
		app.processEvents()
		time.sleep(0.02)
	assert threads and threads[0] != threading.current_thread().name
	assert len(container.timeseries) >= 1


def test_a_forecast_endpoint_keeps_the_hours_that_have_passed(db, monkeypatch):
	name = _name()
	plugin = _plugin(monkeypatch, name)  # publishing the hourly rows records the hours already past
	now = datetime.now(timezone.utc)
	history.historyStore()._lastWrite.clear()
	written = history.recordTimeseries(plugin.hourly)
	assert written > 0

	store = history.historyStore()
	rows = store.backend.read(plugin.name, history.HOURLY, now - timedelta(days=2), None, str(KEY))
	assert rows
	assert all(row.ts <= now.timestamp() for row in rows), 'an hour still ahead is not history'

	history._forget()  # a restart: a forecast-only plugin has nothing per key otherwise
	again = _plugin(monkeypatch, name)
	points = history.readSeries(again, KEY, now - timedelta(days=1))
	assert points
	assert any(abs((when - datetime.fromtimestamp(rows[0].ts, timezone.utc)).total_seconds()) < 1 for when, _ in points)
