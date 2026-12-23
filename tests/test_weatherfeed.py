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
	assert 0.1 < weatherfeed.iceAmount() < weatherfeed.AUTO_ICE_MOST


def test_auto_ice_never_reaches_the_labels(readings):
	readings[0].update(temperature=-40.0, humidity=100.0)
	assert weatherfeed.iceAmount() == pytest.approx(weatherfeed.AUTO_ICE_MOST)
