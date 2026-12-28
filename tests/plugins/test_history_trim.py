"""The log of a plugin is trimmed in memory, never in the database, and the series built from it follows."""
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


def test_old_log_entries_leave_memory_and_the_series_but_not_the_database(db, monkeypatch):
	name = _name()
	plugin = _plugin(monkeypatch, name)
	_write_log(plugin, (5, 4, 3))
	history._forget()
	again = _plugin(monkeypatch, name)
	container = again[KEY]
	container.backfill()
	assert history.restoreLog(again) == 3
	container.timeseries.update()
	assert len(again.log.timeseries) == 3
	week = datetime.now(timezone.utc) - timedelta(days=7)
	stored = len(history.historyStore().read(name, since=week))

	# keep three and a half hours: the entries from five and four hours ago go, the one from three stays
	monkeypatch.setattr(history, 'KEEP_FOR', timedelta(hours=3.5))
	from LevityDash.lib.plugins.observation import ObservationLog
	monkeypatch.setattr(ObservationLog, 'keepMargin', timedelta(0))
	settings = history.historyStore().settings
	object.__setattr__(settings, 'restore', 0.01)
	assert again.log.removeOldObservations() == 2
	assert len(again.log.timeseries) == 1
	assert len(history.historyStore().read(name, since=week)) == stored, 'the database keeps everything'
	assert again.log.removeOldObservations() == 0

	container.timeseries.update()   # what the next reading does
	cutoff = datetime.now(timezone.utc) - timedelta(hours=3.6)
	own = [item for item in container.timeseries.list if abs((item.timestamp - datetime.now(timezone.utc)).total_seconds()) < 4 * 3600]
	assert own, 'the series still has the recent points'
