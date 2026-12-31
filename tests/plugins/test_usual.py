"""`is this normal?`: history percentiles as expressions, the unit conversion and the sample threshold."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from unitcorn.temperature import Celsius, Fahrenheit

from LevityDash.lib.plugins import history
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.plugins.computed import _SnapshotResolver
from LevityDash.lib.plugins.expressions import Expression, ExpressionError, Missing, usualWords

NY = ZoneInfo('America/New_York')
TEMP = 'environment.temperature.temperature'


def _at(month, day, hour=10):
	return datetime(2026, month, day, hour, tzinfo=NY)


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


def _write(plugin, when, value):
	history.historyStore().write(plugin.name, when, {TEMP: value}, stream=history.LOG)


def _resolver(plugin, current, at):
	key = CategoryItem(TEMP)
	return _SnapshotResolver({key: current}, {}, {}, {}, {key: plugin}), key, at


def test_rank_compares_in_the_keys_own_unit(db, plugin):
	for day, value in ((1, 10.0), (2, 12.0), (3, 14.0)):
		_write(plugin, _at(11, day), value)
	at = _at(11, 3)
	# 12 °C is the middle of three, whether passed as Celsius or Fahrenheit.
	assert history.rank(TEMP, 'hour', Celsius(12), at=at, tz=NY, plugin=plugin, days=5).percentile == pytest.approx(50.0)
	ranked = history.rank(TEMP, 'hour', Fahrenheit(53.6), at=at, tz=NY, plugin=plugin, days=5)
	assert ranked.count == 3
	assert ranked.percentile == pytest.approx(50.0)
	maxed = history.rank(TEMP, 'hour', Fahrenheit(57.2), at=at, tz=NY, plugin=plugin, days=5)
	assert maxed.percentile == pytest.approx(100.0)


def test_functions_answer_below_min_samples_and_basis_says_how_many(db, plugin):
	for day, value in ((1, 10.0), (2, 12.0), (3, 14.0)):
		_write(plugin, _at(11, day), value)
	at = _at(11, 3)
	resolver, key, _ = _resolver(plugin, Fahrenheit(57.2), at)
	for text in (f'percentile({TEMP}, hour)', f'typical({TEMP}, hour)', f'spread({TEMP}, hour)',
	             f'anomaly({TEMP}, hour)'):
		expression = Expression.parse(text)
		assert expression.evaluate(resolver, at) is Missing, text
		assert expression.evaluateCounted(resolver, at)[1] == 3, text
	assert Expression.parse(f'basis({TEMP}, hour)').evaluate(resolver, at) == 3
	assert bool(Expression.parse(f'percentile({TEMP}, hour) > 90').evaluate(resolver, at)) is False


def test_an_explicit_min_samples_lets_the_functions_answer(db, plugin):
	for day, value in ((1, 10.0), (2, 12.0), (3, 14.0)):
		_write(plugin, _at(11, day), value)
	at = _at(11, 3)
	resolver, key, _ = _resolver(plugin, Fahrenheit(57.2), at)
	minimum = ', min_samples=3'
	percentile = Expression.parse(f'percentile({TEMP}, hour{minimum})').evaluate(resolver, at)
	assert percentile == pytest.approx(100.0)
	typical = Expression.parse(f'typical({TEMP}, hour{minimum})').evaluate(resolver, at)
	assert float(typical) == pytest.approx(53.6)
	assert Expression.parse(f'anomaly({TEMP}, hour{minimum})').evaluate(resolver, at) == Fahrenheit(57.2) - Fahrenheit(53.6)
	assert Expression.parse(f'spread({TEMP}, hour{minimum})').evaluate(resolver, at) == (
		Fahrenheit(56.48) - Fahrenheit(50.72)
	)
	assert Expression.parse(f'percentile({TEMP}, hour{minimum}) > 90').evaluate(resolver, at) is True
	assert Expression.parse(f'p10({TEMP}, hour{minimum})').evaluate(resolver, at) == Fahrenheit(50.72)
	assert Expression.parse(f'p90({TEMP}, hour{minimum})').evaluate(resolver, at) == Fahrenheit(56.48)


def test_usual_words_walk_the_scales():
	assert usualWords(97) == 'much warmer than usual'
	assert usualWords(90) == 'warmer than usual'
	assert usualWords(50) == 'usual'
	assert usualWords(10) == 'cooler than usual'
	assert usualWords(2) == 'much cooler than usual'
	assert usualWords(90, higher='higher', lower='lower') == 'higher than usual'
	assert usualWords(None) == ''


def test_a_scope_is_the_same_word_quoted_or_bare():
	assert Expression.parse(f'percentile({TEMP}, season)') == Expression.parse(f"percentile({TEMP}, 'season')")
	assert Expression.parse(f'typical({TEMP}, weekday-hour, min_samples=5)') == Expression.parse(
		f"typical({TEMP}, 'weekday-hour', min_samples=5)")
	with pytest.raises(ExpressionError):
		Expression.parse(f'percentile({TEMP}, month)')
	with pytest.raises(ExpressionError):
		Expression.parse(f'percentile({TEMP}, season, min_samples=0)')


def test_the_normal_scenario_loads_with_its_history_block():
	from LevityDash.lib.plugins.builtin.Fixture import loadScenario
	scenario = loadScenario('normal')
	assert {'normal.cool', 'normal.mild', 'normal.warm', 'normal.learning'} <= set(scenario['keys'])
	assert set(scenario['history']) == set(scenario['keys'])
	assert len(scenario['history']['normal.learning']['values']) == 4


def test_a_computed_percentile_publishes_its_basis(db, plugin):
	"""The computed engine reads the store through its snapshot resolver and publishes the sample count."""
	import time
	from PySide6.QtCore import QCoreApplication, QObject, Signal
	from LevityDash.lib.plugins.computed import ComputedEngine, COUNT_ATOM
	from LevityDash.lib.plugins.expressions import Expression

	for day, value in ((1, 10.0), (2, 12.0), (3, 14.0)):
		_write(plugin, _at(11, day), value)
	at = _at(11, 3)

	class _Observation:
		def __init__(self, value, taken):
			self.value, self.timestamp = value, taken

	class _Latest:
		def __init__(self, observation, source):
			self.value, self.source = observation, source

	class _Container:
		def __init__(self, value, taken, source):
			self.value = _Latest(_Observation(value, taken), source)
			self.source = source

		def __bool__(self):
			return True

	class _Dispatcher(QObject):
		new_keys_signal = Signal(object)

		def __init__(self, container):
			super().__init__()
			self.container, self.remote = container, None

		def connect_plugin(self, source):
			return True

		def getContainer(self, key, default=None):
			return self.container if str(key) == TEMP else default

	engine = ComputedEngine(_Dispatcher(_Container(Fahrenheit(57.2), at, plugin)))
	engine.clock = lambda: at
	expression = Expression.parse(f'percentile({TEMP}, hour, min_samples=3)')
	engine.register(expression)
	entry = engine._entries[expression.key]
	end = time.monotonic() + 5
	while time.monotonic() < end and entry.state != 'idle':
		QCoreApplication.processEvents()
		time.sleep(0.01)
	assert entry.state == 'idle'
	assert float(engine.source[expression.key].value.rawValue) == pytest.approx(100.0)
	count = engine.source[CategoryItem([*expression.key, COUNT_ATOM])].value.rawValue
	assert float(count) == 3
	engine.release(expression.key)
	engine._executor.shutdown(wait=True)
