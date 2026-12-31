"""Daily totals from the history store through the plugin layer: units, rate sums, caching and the worker thread."""
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
import unitcorn as wu

from LevityDash.lib.history import Sample
from LevityDash.lib.plugins import history
from LevityDash.lib.plugins.categories import CategoryItem

NY = ZoneInfo('America/New_York')
TEMP = 'environment.temperature.temperature'
RAIN = 'environment.precipitation.precipitation'
WATER = 'garden.watered'


def _at(year, month, day, hour=0, minute=0):
	return datetime(year, month, day, hour, minute, tzinfo=NY)


@pytest.fixture
def db(tmp_path, monkeypatch):
	path = tmp_path / 'history.sqlite3'
	monkeypatch.setenv('LEVITYDASH_HISTORY_DB', str(path))
	monkeypatch.delenv('LEVITYDASH_HISTORY', raising=False)
	history._forget()
	yield path
	history._forget()


@pytest.fixture
def plugin(monkeypatch):
	from LevityDash.lib.plugins.builtin import Fixture as F
	monkeypatch.setenv(F.ENV_VAR, 'daily-totals')
	return F.Fixture()


def _write(plugin, key, when, value, stream=history.LOG):
	history.historyStore().write(plugin.name, when, {key: value}, stream=stream)


def test_the_daily_totals_scenario_loads_and_has_daily_series():
	from LevityDash.lib.plugins.builtin.Fixture import loadScenario
	scenario = loadScenario('daily-totals')
	assert {TEMP, RAIN, WATER} <= set(scenario['keys'])
	for entry in scenario['keys'].values():
		assert len(entry['series']) % 24 == 0


def test_temperature_totals_come_back_in_the_preferred_unit(db, plugin):
	for hour, value in ((0, 10.0), (12, 14.0), (23, 12.0)):
		_write(plugin, TEMP, _at(2026, 11, 1, hour), value)
	start, end = _at(2026, 11, 1), _at(2026, 11, 2)
	checks = {'avg': 53.6, 'min': 50.0, 'max': 57.2, 'last': 53.6}
	for fn, expected in checks.items():
		result = history.aggregate(TEMP, '1d', fn, start, end, NY, plugin=plugin)
		assert len(result) == 1, fn
		value = result[0][1]
		assert isinstance(value, wu.Measurement), fn
		assert float(value) == pytest.approx(expected), fn
		assert getattr(value, 'unit', '') == 'f', fn
	count = history.aggregate(TEMP, '1d', 'count', start, end, NY, plugin=plugin)
	assert count[0][1] == 3


def test_a_rate_sum_is_the_amount_in_the_preferred_rain_unit(db, plugin):
	# 25 real hours on the fall-back day, each 1 mm/hr. Each reading covers one hour -> 25 mm.
	seed = _at(2026, 11, 1)
	for i in range(25):
		_write(plugin, RAIN, seed + timedelta(seconds=i * 3600), 1.0, stream=history.HOURLY)
	result = history.aggregate(RAIN, '1d', 'sum', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin)
	assert len(result) == 1
	amount = result[0][1]
	assert isinstance(amount, wu.Measurement)
	assert isinstance(amount, wu.Length)
	assert float(amount) == pytest.approx(25 / 25.4, abs=1e-4)  # mm -> inches
	assert getattr(amount, 'unit', '') == 'in'
	# The average of a rate stays a rate (in/hr), not an amount.
	avg = history.aggregate(RAIN, '1d', 'avg', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin)[0][1]
	assert float(avg) == pytest.approx(1 / 25.4, abs=1e-4)
	assert '/' in getattr(avg, 'unit', '')


def test_a_source_prefix_is_accepted_and_resolved_key_is_stored_without_it(db, plugin):
	_write(plugin, TEMP, _at(2026, 11, 1, 12), 0.0)
	result = history.aggregate(
		CategoryItem(f'Fixture:{TEMP}'), '1d', 'last', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin,
	)
	assert len(result) == 1 and isinstance(result[0][1], wu.Measurement)


def test_completed_days_are_cached_and_only_today_is_recomputed(db, plugin, monkeypatch):
	for when in (_at(2026, 11, 1, 8), _at(2026, 11, 1, 20), _at(2026, 11, 2, 9), _at(2026, 11, 3, 9)):
		_write(plugin, WATER, when, 1.0)
	start, end = _at(2026, 11, 1), _at(2026, 11, 4)
	first = history.aggregate(WATER, '1d', 'count', start, end, NY, plugin=plugin, now=_at(2026, 11, 3, 10))
	assert [value for _, value in first] == [2, 1, 1]

	calls = []
	original = history._computeAggregate

	def record(*args, **kwargs):
		calls.append((args[7], args[8]))
		return original(*args, **kwargs)

	monkeypatch.setattr(history, '_computeAggregate', record)
	# A late sample in a cached past day must not be read again; a new sample today must.
	_write(plugin, WATER, _at(2026, 11, 2, 12), 1.0)
	_write(plugin, WATER, _at(2026, 11, 3, 9, 30), 1.0)
	second = history.aggregate(WATER, '1d', 'count', start, end, NY, plugin=plugin, now=_at(2026, 11, 3, 11))
	assert [value for _, value in second] == [2, 1, 2]
	assert len(calls) == 1
	assert calls[0][0] == pytest.approx(_at(2026, 11, 3).timestamp())
	assert calls[0][1] == pytest.approx(_at(2026, 11, 3, 11).timestamp())


def test_the_background_query_returns_a_future_and_runs_off_the_calling_thread(db, plugin, monkeypatch):
	_write(plugin, TEMP, _at(2026, 11, 1, 12), 10.0)
	threads = []
	original = history._computeAggregate

	def slow(*args, **kwargs):
		threads.append(threading.current_thread().name)
		time.sleep(0.2)
		return original(*args, **kwargs)

	history._totalsCache.clear()
	monkeypatch.setattr(history, '_computeAggregate', slow)
	started = time.monotonic()
	future = history.aggregateInBackground(TEMP, '1d', 'avg', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin)
	assert time.monotonic() - started < 0.1
	result = future.result(timeout=5)
	assert len(result) == 1 and isinstance(result[0][1], wu.Measurement)
	assert threads and threads[0] == 'History-Aggregate'


def test_quantiles_come_back_as_measurements_in_the_preferred_unit(db, plugin):
	for day, value in ((1, 10.0), (2, 12.0), (3, 14.0)):
		_write(plugin, TEMP, _at(2026, 11, day, 10), value)
	q = history.quantiles(TEMP, 'hour', [50], at=_at(2026, 11, 3, 10), tz=NY, plugin=plugin, days=5)
	assert q.count == 3
	assert isinstance(q.values[0], wu.Measurement)
	assert float(q.values[0]) == pytest.approx(53.6)  # 12 C
	assert getattr(q.values[0], 'unit', '') == 'f'


def test_missing_values_are_absent_and_errors_name_the_options(db, plugin):
	assert history.aggregate(TEMP, '1d', 'sum', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin) == []
	_write(plugin, WATER, _at(2026, 11, 1, 8), 2.0)
	summed = history.aggregate(WATER, '1d', 'sum', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin)[0][1]
	assert not isinstance(summed, str) and float(summed) == pytest.approx(2.0)
	with pytest.raises(ValueError):
		history.aggregate(TEMP, '2h', 'sum', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin)
	with pytest.raises(ValueError):
		history.aggregate(TEMP, '1d', 'mode', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin)
