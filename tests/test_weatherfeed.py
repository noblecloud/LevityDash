"""The live weather behind the frost and the falling rain and snow (lib/ui/weatherfeed.py): units, settings, and who subscribes."""
import pytest

from LevityDash.lib.ui import weatherfeed
from LevityDash.lib.ui.precipitation import Precipitation

wu = pytest.importorskip('unitcorn')


@pytest.mark.parametrize('value, want, expected', [
	(wu.Temperature.Fahrenheit(23), 'C', -5.0),
	(wu.Temperature.Celsius(-5), 'C', -5.0),
	(-5, 'C', -5.0),
	(wu.Precipitation.Hourly(wu.Length.Millimeter(3)), 'mm/h', 3.0),
	(wu.Precipitation.Hourly(wu.Length.Inch(0.1)), 'mm/h', 2.54),
	(2.0, 'mm/h', 2.0),
	(wu.Precipitation.Hourly(wu.Length.Centimeter(2)), 'cm/h', 2.0),
	(wu.Precipitation.Hourly(wu.Length.Inch(1)), 'cm/h', 2.54),
	(wu.derived.Wind(wu.Length.Mile(10), wu.Time.Hour(1)), 'm/s', 4.4704),
	(wu.derived.Wind(wu.Length.Mile(10), wu.Time.Hour(1)).mph, 'm/s', 4.4704),
	(wu.derived.Wind(wu.Length.Kilometer(36), wu.Time.Hour(1)), 'm/s', 10.0),
	(55, '%', 55.0),
	(wu.Humidity(55), '%', 55.0),
	(0.55, '%', 55.0),
	(270, 'deg', 270.0),
])
def test_number_reads_any_shown_unit(value, want, expected):
	assert weatherfeed.number(value, want) == pytest.approx(expected, rel=1e-3)


@pytest.mark.parametrize('value', [None, 'snow', float('nan'), True, object()])
def test_number_is_none_for_no_reading(value):
	assert weatherfeed.number(value, 'mm/h') is None


@pytest.mark.parametrize('text, expected', [
	(None, weatherfeed.Setting()), ('', weatherfeed.Setting()), ('off', weatherfeed.Setting()), (False, weatherfeed.Setting()),
	('auto', weatherfeed.Setting(auto=True)), (True, weatherfeed.Setting(auto=True)),
	('0.6', weatherfeed.Setting(fixed=Precipitation(0.6, 0.0, 0.0))),
	('0.6, 1, -0.3', weatherfeed.Setting(fixed=Precipitation(0.6, 1.0, -0.3))),
	('7, 2, -9', weatherfeed.Setting(fixed=Precipitation(1.0, 1.0, -1.0))),
	('heavy', weatherfeed.Setting()), ('1,2,3,4,5,6', weatherfeed.Setting()),
	('0.6, 1, 0, 0.9', weatherfeed.Setting(fixed=Precipitation(0.6, 1.0, 0.0, 0.9))), ('nan', weatherfeed.Setting()),
])
def test_setting(text, expected):
	assert weatherfeed.parseSetting(text) == expected


def test_off_unless_asked(monkeypatch):
	monkeypatch.delenv('LEVITY_PRECIPITATION', raising=False)
	assert not weatherfeed.setting()
	monkeypatch.setenv('LEVITY_PRECIPITATION', 'auto')
	assert weatherfeed.setting().auto


@pytest.fixture(autouse=True)
def _dewIsolated(monkeypatch):
	"""Each test starts with an empty pane and no history to replay."""
	monkeypatch.setattr(weatherfeed, '_dew', {'state': None, 'at': None, 'look': None, 'said': None})
	monkeypatch.setattr(weatherfeed, '_historyWeather', lambda *a, **k: [])
	monkeypatch.setattr(weatherfeed, '_sunAltitude', lambda: -20.0)


@pytest.fixture
def readings(monkeypatch):
	"""Readings served by hand; the list of names something subscribed to."""
	served, asked = {}, []

	def follow(name):
		asked.append(name)
		return served.get(name)
	monkeypatch.setattr(weatherfeed, '_follow', follow)
	monkeypatch.setattr(weatherfeed, '_facing', lambda: 180.0)
	return served, asked


def test_only_auto_subscribes(readings):
	_, asked = readings
	assert weatherfeed.precipitationNow(weatherfeed.Setting()).amount == 0
	fixed = Precipitation(0.5, 1.0, 0.0)
	assert weatherfeed.precipitationNow(weatherfeed.Setting(fixed=fixed)) == fixed
	assert not asked


def test_auto_without_readings_draws_nothing(readings):
	assert weatherfeed.precipitationNow(weatherfeed.Setting(auto=True)) == Precipitation(0.0, 0.0, 0.0)
	assert weatherfeed.iceAmount() == 0.0


def test_auto_follows_the_weather(readings):
	served, _ = readings
	served.update(rate=1.43, snowfall=1.0, temperature=-6.0, humidity=90.0, windSpeed=6.0, windDirection=270.0)
	now = weatherfeed.precipitationNow(weatherfeed.Setting(auto=True))
	assert now.amount > 0.5 and now.snow == pytest.approx(1.0, abs=0.01) and now.wind == pytest.approx(-0.5, abs=0.01)
	assert now.dry == pytest.approx(0.45, abs=0.01)
	assert weatherfeed.iceAmount() == 0.0   # snowing: no new frost


def test_auto_ice_reaches_a_frosted_pane_at_a_heavy_hoar(readings, monkeypatch):
	served, _ = readings
	clock = [1000.0]
	monkeypatch.setattr(weatherfeed, 'time', type('Clock', (), {'monotonic': staticmethod(lambda: clock[0])}))
	served.update(temperature=-40.0, humidity=100.0, cloudLow=0.0, cloudMid=0.0, cloudHigh=0.0, windSpeed=0.0)
	for _ in range(700):
		clock[0] += 61
		weatherfeed.dewNow()
	assert weatherfeed.AUTO_ICE_MOST == 1.0
	assert weatherfeed.iceAmount() == pytest.approx(weatherfeed.AUTO_ICE_MOST)   # the whole pane, not a capped 0.25


# -- the sources themselves --

class Source:
	"""A value source whose announcements never arrive: only looking at it shows the reading."""
	def __init__(self, value):
		self.value, self.subscribers = value, 0

	def get(self):
		if isinstance(self.value, Exception):
			raise self.value
		return self.value

	def subscribe(self, callback):
		self.subscribers += 1
		return lambda: None


@pytest.fixture
def sources(monkeypatch):
	"""Sources by key, on a clock moved by hand."""
	from LevityDash.lib import valuesource
	from LevityDash.lib.ui import weatherfeed as feed

	served, clock = {}, [1000.0]
	for name, fresh in (('_sources', {}), ('_readings', {}), ('_warned', set()), ('_said', [None, None])):
		monkeypatch.setattr(feed, name, fresh)
	monkeypatch.setattr(feed, 'time', type('Clock', (), {'monotonic': staticmethod(lambda: clock[0])}))
	monkeypatch.setattr(feed, '_facing', lambda: 180.0)
	valuesource.installStandIn(lambda key, *_: served.get(key))
	yield served, clock
	valuesource.installStandIn(None)


RATE = weatherfeed.KEYS['rate'][0]


def test_rain_that_was_never_announced_still_falls(sources):
	from qolkit import Unset
	served, clock = sources
	served[RATE] = Source(Unset)
	assert weatherfeed.precipitationNow(weatherfeed.Setting(auto=True)).amount == 0
	served[RATE].value = wu.Precipitation.Hourly(wu.Length.Inch(0.1))
	clock[0] += 5
	assert weatherfeed.precipitationNow(weatherfeed.Setting(auto=True)).amount > 0.5
	assert served[RATE].subscribers == 1


def test_rain_on_the_glass_follows_the_same_reading(sources):
	from LevityDash.lib.ui import rainglass
	from LevityDash.lib.ui.frontends.PySide.Modules.Panel import rainIntensity
	served, clock = sources
	served[RATE] = Source(wu.Precipitation.Hourly(wu.Length.Inch(0.1)))
	assert rainIntensity() == pytest.approx(rainglass.fromRate(2.54))
	served[RATE].value = wu.Precipitation.Hourly(wu.Length.Inch(0))
	clock[0] += 5
	assert rainIntensity() == 0


def test_a_reading_that_is_gone_stands_a_minute(sources):
	from qolkit import Unset
	served, clock = sources
	served[RATE] = Source(3.0)
	assert weatherfeed.rainRate() == 3.0
	served[RATE].value = Unset
	clock[0] += 30
	assert weatherfeed.rainRate() == 3.0
	clock[0] += 31
	assert weatherfeed.rainRate() is None


def test_a_failing_source_warns_once_and_is_tried_again(sources, monkeypatch):
	said = []
	monkeypatch.setattr(weatherfeed.log, 'warning', lambda text, *_, **__: said.append(text))
	served, clock = sources
	served[RATE] = Source(RuntimeError('not yet'))
	for _ in range(5):
		assert weatherfeed.rainRate() is None
		clock[0] += 5
	assert len(said) == 1 and RATE in said[0]
	served[RATE].value = 2.0
	assert weatherfeed.rainRate() == 2.0


def test_the_log_says_what_auto_draws_when_it_changes(sources, monkeypatch):
	said = []
	monkeypatch.setattr(weatherfeed.log, 'warning', lambda text, *_, **__: said.append(text))
	monkeypatch.setenv('LEVITY_PRECIPITATION_LOG', '1')
	served, clock = sources
	served[RATE] = Source(2.0)
	for rate in (2.0, 2.0, 4.0):
		served[RATE].value = rate
		weatherfeed.precipitationNow(weatherfeed.Setting(auto=True))
		clock[0] += 5
	assert [('rate=2.0' in line, 'rate=4.0' in line) for line in said] == [(True, False), (False, True)]


def test_a_source_that_was_not_there_when_asked_is_connected_later(monkeypatch):
	"""The key's answer finds no container yet; the check a few seconds later must connect it."""
	from LevityDash.lib import valuesource

	class Channel:
		def connectSlot(self, slot):
			return True

		def disconnectSlot(self, slot):
			pass

	class Key:
		container = None

		def getPreferredSourceContainer(self, requester, plugin, callback):
			callback()

		def onRankChange(self, callback):
			self.check = callback

		def getRealtimeContainer(self, *_):
			return self.container

	key = Key()
	key.value = type('Value', (), {'now': type('Now', (), {'value': 2.0})})
	monkeypatch.setattr(valuesource, 'LevityDashboard', type('Board', (), {'get_container': staticmethod(lambda _: key)}))
	got = []
	source = valuesource.KeySource(RATE, RATE)
	source.subscribe(got.append)
	assert got == []
	key.container = type('Container', (), {'channel': Channel(), 'log_repr': 'late'})()
	key.check()
	assert got == [2.0]
