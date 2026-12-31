"""The history queries (lib/history): bucketed totals and percentiles, the same from every store.

A server test runs only when `LEVITYDASH_TEST_INFLUXDB` or `LEVITYDASH_TEST_QUESTDB` names `host:port`, as in
`test_backends.py`; SQLite always runs.
"""
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from LevityDash.lib import history as H
from LevityDash.lib.history import Sample, SQLiteBackend

NY = ZoneInfo('America/New_York')


def _at(year, month, day, hour=0, minute=0, fold=0):
	return datetime(year, month, day, hour, minute, tzinfo=NY, fold=fold)


@pytest.fixture
def sqlite(tmp_path):
	backend = SQLiteBackend(tmp_path / 'q.sqlite3')
	yield backend
	backend.close()


def _seed(backend, plugin='Q'):
	rows = []
	# A missing day before this range: March 7 has two samples (10 + 20), March 10 has none.
	for hour, value in ((0, 10.0), (12, 20.0)):
		rows.append(Sample(plugin, 'log', 'stats', _at(2026, 3, 7, hour).timestamp(), value))
	# Spring-forward day, 2026-03-08 America/New_York: 23 real hours. One reading per real hour, values 1..23.
	start = _at(2026, 3, 8)
	for i in range(23):
		rows.append(Sample(plugin, 'log', 'stats', start.timestamp() + i * 3600, float(i + 1)))
	# March 9 and a zero day on March 11: a zero bucket is present, not missing.
	rows.append(Sample(plugin, 'log', 'stats', _at(2026, 3, 9, 12).timestamp(), 100.0))
	rows.append(Sample(plugin, 'log', 'stats', _at(2026, 3, 11, 6).timestamp(), 0.0))
	# Fall-back day, 2026-11-01 America/New_York: 25 real hours. One reading per real hour, values 1..25.
	start = _at(2026, 11, 1)
	for i in range(25):
		rows.append(Sample(plugin, 'log', 'stats', start.timestamp() + i * 3600, float(i + 1)))
	# A rate key on March 7: 2 mm/hr at 00:00, 3 at 01:00 and 4 at 06:00 (a 5-hour gap, capped at 2 hours).
	for hour, value in ((0, 2.0), (1, 3.0), (6, 4.0)):
		rows.append(Sample(plugin, 'log', 'rain', _at(2026, 3, 7, hour).timestamp(), value))
	# A non-numeric row and a measurement-encoded number.
	rows.append(Sample(plugin, 'log', 'note', _at(2026, 3, 8, 9).timestamp(), 'cloudy'))
	rows.append(Sample(plugin, 'log', 'm', _at(2026, 3, 8, 9).timestamp(), {'__type__': 'measurement', 'value': 4.0, 'unit': 'C'}))
	# Percentile fixture around 2026-01-03 15:30 local (a Saturday); made-up numbers.
	probe = [
		(2025, 12, 1, 15, 30, 777), (2025, 12, 18, 3, 0, 500), (2025, 12, 20, 15, 30, 80),
		(2025, 12, 25, 15, 30, 50), (2025, 12, 26, 3, 0, 70), (2025, 12, 27, 15, 30, 60),
		(2025, 1, 3, 15, 30, 20), (2024, 12, 25, 15, 30, 10), (2026, 1, 3, 15, 15, 5),
		(2026, 1, 3, 14, 30, 888), (2025, 7, 4, 15, 30, 999), (2026, 1, 10, 15, 30, 30),
	]
	for year, month, day, hour, minute, value in probe:
		rows.append(Sample(plugin, 'log', 'probe', _at(year, month, day, hour, minute).timestamp(), float(value)))
	backend.write(rows)
	backend.flush()


def _aggregateSuite(backend, plugin='Q'):
	_seed(backend, plugin)

	# Missing days are absent, a zero day is present.
	sums = backend.aggregate(plugin, 'log', 'stats', '1d', 'sum', _at(2026, 3, 5), _at(2026, 3, 12), NY)
	byDay = {(dt.year, dt.month, dt.day): value for dt, value in sums}
	assert set(byDay) == {(2026, 3, 7), (2026, 3, 8), (2026, 3, 9), (2026, 3, 11)}
	assert byDay[(2026, 3, 7)] == pytest.approx(30.0)
	assert byDay[(2026, 3, 9)] == pytest.approx(100.0)
	assert byDay[(2026, 3, 11)] == pytest.approx(0.0)  # not missing
	assert (2026, 3, 10) not in byDay

	# Spring-forward day: 23 hours, sum 1..23 = 276; count 23; avg 12; min 1; max 23; last 23.
	start, end = _at(2026, 3, 8), _at(2026, 3, 9)
	checks = {
		'count': 23, 'min': 1.0, 'max': 23.0, 'last': 23.0, 'avg': 12.0, 'sum': 276.0,
	}
	for fn, expected in checks.items():
		result = backend.aggregate(plugin, 'log', 'stats', '1d', fn, start, end, NY)
		assert len(result) == 1, fn
		assert result[0][0].date() == start.date() and result[0][0].utcoffset().total_seconds() == -5 * 3600
		assert result[0][1] == pytest.approx(expected), fn

	# Fall-back day: 25 hours, sum 1..25 = 325; count 25; hourly buckets are 25 distinct real hours, with the
	# repeated 01:00 appearing twice (its two starts differ by an hour).
	start, end = _at(2026, 11, 1), _at(2026, 11, 2)
	sums = backend.aggregate(plugin, 'log', 'stats', '1d', 'sum', start, end, NY)
	assert len(sums) == 1 and sums[0][1] == pytest.approx(325.0)
	assert sums[0][0].date() == start.date() and sums[0][0].utcoffset().total_seconds() == -4 * 3600
	count = backend.aggregate(plugin, 'log', 'stats', '1d', 'count', start, end, NY)
	assert count[0][1] == 25
	hours = backend.aggregate(plugin, 'log', 'stats', '1h', 'count', start, end, NY)
	assert len(hours) == 25
	assert len({dt.timestamp() for dt, _ in hours}) == 25
	oneOclock = [dt for dt, _ in hours if dt.hour == 1]
	assert len(oneOclock) == 2 and oneOclock[0].timestamp() != oneOclock[1].timestamp()

	# Weeks start on Monday local midnight.
	weeks = backend.aggregate(plugin, 'log', 'stats', '1w', 'count', _at(2026, 3, 5), _at(2026, 3, 12), NY)
	assert [(dt.date().isoformat(), value) for dt, value in weeks] == [('2026-03-02', 25), ('2026-03-09', 2)]

	# A rate key's sum follows the expression sum() rule: 2*1h + 3*2h + 4*2h = 16.
	rain = backend.aggregate(plugin, 'log', 'rain', '1d', 'sum', _at(2026, 3, 7), _at(2026, 3, 8), NY, rate=True)
	assert len(rain) == 1 and rain[0][1] == pytest.approx(16.0)

	# A non-numeric row: no numeric aggregate bucket, but count sees it.
	day = (_at(2026, 3, 8), _at(2026, 3, 9))
	assert backend.aggregate(plugin, 'log', 'note', '1d', 'sum', *day, NY) == []
	assert backend.aggregate(plugin, 'log', 'note', '1d', 'count', *day, NY)[0][1] == 1
	assert backend.aggregate(plugin, 'log', 'm', '1d', 'max', *day, NY)[0][1] == pytest.approx(4.0)

	# Percentiles in the three scopes around 2026-01-03 15:30 New York.
	at = _at(2026, 1, 3, 15, 30)
	season = backend.quantiles(plugin, 'log', 'probe', 'season', [50, 90], at, NY)
	assert season.count == 8
	assert season.values == (pytest.approx(55.0), pytest.approx(322.4))
	hour = backend.quantiles(plugin, 'log', 'probe', 'hour', [50, 90], at, NY, days=30)
	assert hour.count == 4
	assert hour.values == (pytest.approx(55.0), pytest.approx(74.0))
	weekday = backend.quantiles(plugin, 'log', 'probe', 'weekday-hour', [50, 90], at, NY, weeks=52)
	assert weekday.count == 3
	assert weekday.values == (pytest.approx(60.0), pytest.approx(76.0))
	empty = backend.quantiles(plugin, 'log', 'nothing', 'hour', [50], at, NY)
	assert (empty.count, empty.values) == (0, ())

	# Where a value falls: the 90th percentile value sits at 90, and the scope's count matches.
	ranked = backend.rank(plugin, 'log', 'probe', 'season', 322.4, at, NY)
	assert ranked.count == 8
	assert ranked.percentile == pytest.approx(90.0, abs=1.0)
	low = backend.rank(plugin, 'log', 'probe', 'season', 5.0, at, NY)
	assert low.percentile == pytest.approx(0.0)
	emptyRank = backend.rank(plugin, 'log', 'nothing', 'hour', 1.0, at, NY)
	assert (emptyRank.count, emptyRank.percentile) == (0, None)


def test_the_season_scope_crosses_a_year_boundary():
	"""15 days either side of the date in every stored year, including dates from the year before."""
	at = _at(2026, 1, 10, 12)
	rows = [
		(_at(2025, 12, 28, 12).timestamp(), 10.0),   # 13 days before, in the previous year
		(_at(2026, 1, 5, 12).timestamp(), 90.0),
		(_at(2026, 4, 3, 12).timestamp(), 500.0),    # outside the season
	]
	q = H.quantileRows(rows, 'season', [50], at)
	assert q.count == 2
	assert q.values == (pytest.approx(50.0),)
	r = H.rankRows(rows, 'season', 90.0, at)
	assert (r.count, r.percentile) == (2, pytest.approx(100.0))


def test_sqlite_runs_the_shared_query_suite(sqlite):
	_aggregateSuite(sqlite)


def test_bad_bucket_or_fn_raises(sqlite):
	with pytest.raises(ValueError):
		sqlite.aggregate('Q', 'log', 'stats', '2h', 'sum', _at(2026, 3, 7), _at(2026, 3, 8), NY)
	with pytest.raises(ValueError):
		sqlite.aggregate('Q', 'log', 'stats', '1d', 'median', _at(2026, 3, 7), _at(2026, 3, 8), NY)
	with pytest.raises(ValueError):
		sqlite.quantiles('Q', 'log', 'stats', 'month', [50], _at(2026, 3, 7), NY)


def test_a_year_of_one_hourly_key_is_fast_on_sqlite(tmp_path):
	"""A 365-day heatmap asks for a whole year at once; on the SQLite fallback it stays well under a second."""
	backend = SQLiteBackend(tmp_path / 'year.sqlite3')
	start = _at(2025, 1, 1)
	rows = [Sample('Y', 'log', 'k', start.timestamp() + i * 3600, float(i % 24)) for i in range(365 * 24)]
	backend.write(rows)
	t0 = time.perf_counter()
	result = backend.aggregate('Y', 'log', 'k', '1d', 'sum', start, _at(2025, 1, 1).replace(year=2026), NY)
	elapsed = time.perf_counter() - t0
	backend.close()
	assert len(result) == 365
	assert elapsed < 0.5, f'a 365-day query took {elapsed:.3f}s'


SERVERS = {
	'influxdb': ('LEVITYDASH_TEST_INFLUXDB', lambda host, port: H.InfluxDBBackend(host, port, 'levity')),
	'questdb': ('LEVITYDASH_TEST_QUESTDB', lambda host, port: H.QuestDBBackend(host, port)),
}


@pytest.mark.parametrize('name', sorted(SERVERS))
def test_a_server_runs_the_shared_query_suite(name):
	variable, make = SERVERS[name]
	where = os.environ.get(variable)
	if not where:
		pytest.skip(f'{variable}=host:port names a running {name}')
	host, _, port = where.partition(':')
	backend = make(host, int(port))
	assert backend.connect()
	try:
		_aggregateSuite(backend, plugin=f'Q{int(time.time() * 1000)}')
	finally:
		backend.close()
