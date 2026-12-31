"""Tests for the computed-key engine's bookkeeping (lib/plugins/computed.py).

Only the parts that are hard to see from a running dashboard: refcounting,
and that a malformed expression never raises into dashboard load. The
evaluation path and the wire round trip are checked by running the real
backend and frontend (see the value-sources brief).
"""
import logging

import pytest
from PySide6.QtCore import QCoreApplication, QObject, Signal

from LevityDash.lib.plugins import computed
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.plugins.computed import ComputedEngine, acquireValueSource, releaseValueSource

TEXT = 'max(environment.temperature.temperature, today)'


class StubDispatcher(QObject):
	"""The slice of PluginValueDirectory the engine touches. No containers,
	so every computation finds its inputs missing."""

	new_keys_signal = Signal(object)

	def __init__(self):
		super().__init__()
		self.connected = []
		self.remote = None

	def connect_plugin(self, plugin):
		self.connected.append(plugin)
		return True

	def getContainer(self, key, default=None):
		return default


@pytest.fixture
def engine(monkeypatch):
	engine = ComputedEngine(StubDispatcher())
	monkeypatch.setattr(computed, '_engine', engine)
	monkeypatch.setattr(computed, '_remote', lambda: None)
	yield engine
	# A worker still computing would emit on an engine Python is about to free.
	engine._executor.shutdown(wait=True)
	QCoreApplication.sendPostedEvents(engine)


def test_register_and_release_are_refcounted(engine):
	first = acquireValueSource(TEXT)
	# Different spacing, same expression: one computed key, one computation.
	second = acquireValueSource('max( environment.temperature.temperature ,today )')
	assert first == second
	assert first[0] == 'computed'
	assert engine.refcount(first) == 2

	releaseValueSource(TEXT)
	assert first in engine
	releaseValueSource(TEXT)
	assert first not in engine
	# A release with nothing left to release is harmless.
	releaseValueSource(TEXT)
	assert engine.refcount(first) == 0


def test_plain_key_registers_nothing(engine):
	key = acquireValueSource('environment.temperature.temperature')
	assert key == CategoryItem('environment.temperature.temperature')
	assert key not in engine
	assert not engine._entries


@pytest.mark.parametrize('text', ['max(environment.temperature.temperature,', 'open(a.b)', 'value * 2', None, ''])
def test_malformed_expression_returns_none_without_raising(engine, caplog, text):
	with caplog.at_level(logging.ERROR):
		assert acquireValueSource(text) is None
		releaseValueSource(text)
	assert not engine._entries
	assert any(repr(text) in record.getMessage() for record in caplog.records)


# -- places ----------------------------------------------------------------------

class _Reading:
	def __init__(self, value, taken):
		self.value = value
		self.timestamp = taken


class _Container:
	"""What `getContainer(key).value.value` reads: one reading."""

	def __init__(self, value, taken):
		self.value = type('Latest', (), {'value': _Reading(value, taken)})()

	def __bool__(self):
		return True


class _PlacedDispatcher(StubDispatcher):
	def __init__(self, readings):
		super().__init__()
		self.readings = readings

	def getContainer(self, key, default=None):
		return self.readings.get(str(key), default)


def _wait(engine, entry, timeout=5.0):
	import time
	from PySide6.QtCore import QCoreApplication
	end = time.monotonic() + timeout
	while time.monotonic() < end:
		QCoreApplication.processEvents()
		if entry.state == 'idle':
			return
		time.sleep(0.01)
	raise AssertionError('the computation did not finish')


class _Placed:
	def __init__(self, **places):
		self.places = places


def test_an_aggregate_over_a_place_publishes_its_value_and_a_member_count(monkeypatch):
	from datetime import datetime, timedelta
	from LevityDash import LevityDashboard
	from unitcorn.temperature import Fahrenheit
	from LevityDash.lib.plugins.expressions import Expression

	fresh, old = datetime.now().astimezone(), datetime.now().astimezone() - timedelta(hours=2)
	readings = {
		'indoor.temperature.temperature#bedroom': _Container(Fahrenheit(20), fresh),
		'indoor.temperature.temperature#office': _Container(Fahrenheit(24), fresh),
		'indoor.temperature.temperature#attic': _Container(Fahrenheit(99), old),
	}
	plugins = [_Placed(bedroom='home.upstairs.bedroom', office='home.upstairs.office', attic='home.upstairs.attic', garage='home.garage')]
	monkeypatch.setattr(type(LevityDashboard.plugins), '__iter__', lambda self: iter(plugins))

	engine = ComputedEngine(_PlacedDispatcher(readings))
	expression = Expression.parse('avg(indoor.temperature.temperature, where=home.upstairs)')
	engine.register(expression)
	entry = engine._entries[expression.key]
	_wait(engine, entry)

	# The old attic reading is left out: 2 of the 3 devices there.
	assert engine.source[expression.key].value.rawValue == Fahrenheit(22)
	countKey = CategoryItem([*expression.key, computed.COUNT_ATOM])
	assert engine.source[countKey].value.rawValue == 2
	# The three upstairs devices are watched, and the garage is not.
	assert {str(k) for k in engine._memberKeys(entry)} == set(list(readings))
	assert all(expression.key in engine._dependents[CategoryItem(k)] for k in readings)

	engine.release(expression.key)
	assert not engine._dependents


class _SourceReading:
	def __init__(self, value):
		self.value = value


class _Multi(dict):
	"""Containers by source name; `.value` is the preferred source's container, as in MultiSourceContainer."""

	def __init__(self, preferred, **containers):
		super().__init__(containers)
		self._preferred = preferred

	@property
	def value(self):
		return self[self._preferred]


class _SourceDispatcher(StubDispatcher):
	def __init__(self, containers):
		super().__init__()
		self.containers = containers

	def getContainer(self, key, default=None):
		return self.containers.get(str(key.path) if hasattr(key, 'path') else '.'.join(key), default)


def test_a_key_with_a_source_reads_that_source_not_the_preferred_one():
	from unitcorn.temperature import Fahrenheit

	class _Box:
		def __init__(self, degrees):
			self.value = _SourceReading(Fahrenheit(degrees))

	multi = _Multi('OpenMeteo', OpenMeteo=_Box(70), PirateWeather=_Box(75))
	engine = ComputedEngine(_SourceDispatcher({'environment.temperature.high': multi}))
	from LevityDash.lib.plugins.expressions import Expression
	expression = Expression.parse('max(OpenMeteo:environment.temperature.high, PirateWeather:environment.temperature.high)')
	engine.register(expression)
	_wait(engine, engine._entries[expression.key])
	assert engine.source[expression.key].value.rawValue == Fahrenheit(75)

	spread = Expression.parse('PirateWeather:environment.temperature.high - OpenMeteo:environment.temperature.high')
	engine.register(spread)
	_wait(engine, engine._entries[spread.key])
	assert engine.source[spread.key].value.rawValue == 5


def test_a_reading_with_no_value_is_left_out_of_a_window():
	"""A recorded reading with no entry yet answers NoValue, a bare object(). A max over a window that held one
	published it, and the wire could not serialise it: on lambda that dropped the frontend every few seconds."""
	from datetime import datetime, timedelta, timezone
	from types import SimpleNamespace
	from LevityDash.lib.plugins.computed import _SnapshotResolver
	from LevityDash.lib.utils.various import NoValue

	t0 = datetime(2026, 11, 20, tzinfo=timezone.utc)
	items = [SimpleNamespace(timestamp=t0 + timedelta(hours=h), value=v) for h, v in ((0, 40.0), (1, NoValue), (2, 55.0))]

	class Series(list):
		def __getitem__(self, index):
			if isinstance(index, slice):
				return list(self)
			if isinstance(index, datetime):
				return next(i for i in self if i.timestamp == index)
			return list.__getitem__(self, index)

	key = 'indoor.humidity.humidity'
	resolver = _SnapshotResolver({}, {key: Series(items)})
	assert [v for _, v in resolver.series(key, t0, t0 + timedelta(hours=3))] == [40.0, 55.0]
	assert resolver.at(key, t0 + timedelta(hours=1)) is None


# -- clock expressions -----------------------------------------------------------

def test_until_recomputes_by_itself_as_the_clock_passes(monkeypatch):
	"""A clock expression ticks once a second with no input change: the expiry timer reschedules it."""
	import time
	from datetime import datetime, timedelta, timezone
	from LevityDash.lib.plugins.expressions import Expression

	base = datetime(2026, 10, 7, 15, 40, tzinfo=timezone(timedelta(hours=-4)))
	now = [base.replace(microsecond=900000)]
	target = base + timedelta(seconds=30)
	readings = {'parcel.eta': _Container(target, base)}
	engine = ComputedEngine(_PlacedDispatcher(readings))
	engine.clock = lambda: now[0]
	expression = Expression.parse('until(parcel.eta)')
	engine.register(expression)
	try:
		entry = engine._entries[expression.key]
		_wait(engine, entry)
		QCoreApplication.processEvents()
		first = float(engine.source[expression.key].value.rawValue)
		assert first == pytest.approx(30.0)

		now[0] = now[0] + timedelta(seconds=3)
		end = time.monotonic() + 3
		second = first
		while time.monotonic() < end:
			QCoreApplication.processEvents()
			value = engine.source[expression.key].value
			if value is not None and value.rawValue is not None:
				second = float(value.rawValue)
				if second < first:
					break
			time.sleep(0.01)
		# The timer ran a little past the second boundary: moment rounded to whole seconds.
		assert 26.0 <= second < 28.0, second
	finally:
		engine.release(expression.key)
		engine._executor.shutdown(wait=True)
		QCoreApplication.sendPostedEvents(engine)


def test_reading_age_uses_the_time_the_key_was_published():
	from datetime import datetime, timedelta, timezone
	from LevityDash.lib.plugins.expressions import Expression

	now = datetime(2026, 10, 7, 15, 40, tzinfo=timezone(timedelta(hours=-4)))
	target = now + timedelta(days=5)
	readings = {'parcel.eta': _Container(target, now - timedelta(minutes=20))}
	engine = ComputedEngine(_PlacedDispatcher(readings))
	engine.clock = lambda: now
	expression = Expression.parse('reading_age(parcel.eta) >= 15m')
	engine.register(expression)
	try:
		entry = engine._entries[expression.key]
		_wait(engine, entry)
		QCoreApplication.processEvents()
		assert engine.source[expression.key].value.rawValue is True
	finally:
		engine.release(expression.key)
		engine._executor.shutdown(wait=True)
		QCoreApplication.sendPostedEvents(engine)
