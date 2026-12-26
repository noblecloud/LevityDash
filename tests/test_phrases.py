from datetime import datetime, timedelta, timezone

import pytest

from LevityDash.lib import phrases
from LevityDash.lib.phrases import Forecast, detail, headline

EST = timezone(timedelta(hours=-5))


def at(day, hour=0, minute=0):
	return datetime(2026, 12, day, hour, minute, tzinfo=EST)


def rain(wet: dict, start=at(22), hours=16 * 24, skip=()):
	"""Hourly rain from `start`, dry but for `wet` ({time: mm/h}), leaving out the hours in `skip`."""
	times = (start + timedelta(hours=i) for i in range(hours))
	return [(t, wet.get(t, 0.0)) for t in times if t not in skip]


#: the reference week's first storm
STORM = {at(23, 21): 0.4, at(23, 23): 4.7}
STORM.update({at(24, h): v for h, v in enumerate((6.5, 4.0, 3.6, 9.4, 8.3, 3.2, 6.1))})


def words(now, wet=STORM, **kwargs):
	forecast = Forecast(now, rain=kwargs.pop('samples', None) or rain(wet), **kwargs)
	return headline(forecast), detail(forecast)


def test_the_reference_night():
	assert words(at(23, 22, 30)) == ('Rain by 11 tonight', 'Heaviest around 3 am')


def test_the_reference_dusk_and_day():
	assert words(at(22, 16, 28)) == ('Clear tonight', 'Rain arrives tomorrow at 9 pm')
	assert words(at(22, 13)) == ('Clear all day', 'Rain arrives tomorrow at 9 pm')


def test_a_reading_made_up_for_this_moment_is_not_rain_yet():
	samples = sorted(rain(STORM) + [(at(23, 22, 30), 2.35)])
	assert words(at(23, 22, 30), samples=samples)[0] == 'Rain by 11 tonight'


def test_finer_than_hourly_data_keeps_its_hardest_minute():
	samples = [(at(22, 13) + timedelta(minutes=m), 3.0 if m == 20 else 0.0) for m in range(0, 180, 5)]
	assert Forecast(at(22, 13, 30), rain=samples).raining


@pytest.mark.parametrize('now, start, expected', [
	(at(22, 8), at(22, 9), 'Rain by 9 this morning'),
	(at(22, 8, 40), at(22, 12), 'Rain by noon'),
	(at(22, 12, 5), at(22, 14), 'Rain by 2 this afternoon'),
	(at(22, 15), at(22, 18), 'Rain by 6 this evening'),
	(at(22, 22), at(23, 0), 'Rain by midnight'),
	(at(22, 22), at(23, 3), 'Rain by 3 am'),
	(at(23, 2), at(23, 4), 'Rain by 4 this morning'),
])
def test_rain_later(now, start, expected):
	assert words(now, {start: 1.0})[0] == expected


@pytest.mark.parametrize('now, start, expected', [
	(at(22, 9), at(23, 0), 'Rain arrives tonight at midnight'),
	(at(22, 9), at(23, 2), 'Rain arrives tomorrow at 2 am'),
	(at(22, 9), at(23, 12), 'Rain arrives tomorrow at noon'),
	(at(22, 9), at(26, 17), 'Rain arrives Saturday at 5 pm'),
	(at(22, 9), datetime(2027, 1, 2, 9, tzinfo=EST), 'Rain arrives January 2 at 9 am'),
])
def test_rain_after_the_window(now, start, expected):
	assert words(now, {start: 1.0}) == ('Clear all day', expected)


def test_raining_now():
	wet = {at(22, h): 1.0 for h in range(20, 24)}
	wet.update({at(23, 0): 1.0, at(23, 1): 5.0, at(23, 2): 1.0})
	assert words(at(22, 20, 10), wet) == ('Rain until 3 am', 'Heaviest around 1 am')
	assert words(at(23, 1, 10), wet)[1] == 'Heaviest right now'


def test_one_dry_hour_does_not_end_the_rain():
	wet = {at(22, 10): 1.0, at(22, 12): 1.0}
	assert words(at(22, 10), wet)[0] == 'Rain until 1 pm'


def test_rain_that_stops_at_noon_midnight_or_tomorrow():
	assert words(at(22, 10), {at(22, 10): 1.0, at(22, 11): 1.0})[0] == 'Rain until noon'
	assert words(at(22, 23), {at(22, 23): 1.0})[0] == 'Rain until midnight'
	assert words(at(22, 20), {at(22, 20) + timedelta(hours=i): 1.0 for i in range(19)})[0] == 'Rain until 3 pm tomorrow'


def test_rain_that_lasts():
	wet = {at(22, 9) + timedelta(hours=i): 1.0 for i in range(58)}
	assert words(at(22, 9), wet)[0] == 'Rain through Thursday'


def test_a_trace_is_not_rain():
	assert words(at(22, 13), {at(22, 14): 0.04}) == ('Clear all day', 'No rain in the next 7 days')


def test_no_rain_in_the_data():
	assert words(at(22, 13), samples=rain({}, hours=4 * 24)) == ('Clear all day', 'No rain through Friday')
	assert words(at(22, 13), samples=rain({}, hours=24)) == ('Clear all day', 'No rain through tonight')


def test_an_overcast_day_is_dry_not_clear():
	cover = [(at(22, h), 0.9) for h in range(24)]
	assert words(at(22, 13), {}, cover=cover)[0] == 'Dry all day'


@pytest.mark.parametrize('temperature, kind', [(-4.0, 'Snow'), (1.0, 'Snow'), (4.0, 'Rain')])
def test_snow_near_freezing(temperature, kind):
	temps = [(at(22, h), temperature) for h in range(24)]
	assert words(at(22, 18), {at(22, 21): 1.0}, temperature=temps)[0] == f'{kind} by 9 tonight'


def test_a_gap_is_not_dry_weather():
	samples = rain({}, skip=(at(22, 16), at(22, 17)))
	assert words(at(22, 13), samples=samples) == ('Dry for now', 'Forecast has a gap')


def test_data_that_stops_early():
	assert words(at(22, 13), samples=rain({}, hours=18)) == ('Dry for now', 'Forecast ends at 6 pm')
	assert words(at(22, 13), {at(22, 13): 1.0}, samples=rain({at(22, 13): 1.0}, hours=14))[0] == 'Raining now'


@pytest.mark.parametrize('samples', [[], [(at(20, 1), 2.0)]])
def test_nothing_to_go_on(samples):
	forecast = Forecast(at(22, 13), rain=samples)
	assert (headline(forecast), detail(forecast)) == ('No forecast', '')


def test_times_in_another_zone_are_read_as_local():
	samples = [(t.astimezone(timezone.utc), v) for t, v in rain(STORM)]
	assert words(at(23, 22, 30), samples=samples) == ('Rain by 11 tonight', 'Heaviest around 3 am')


def test_gusts_and_sky():
	assert phrases.gusts(34.2, 135) == 'Gusts 34, southeast'
	assert phrases.gusts(12, 350) == 'Gusts 12, north'
	assert phrases.gusts(12, None) == 'Gusts 12'
	assert phrases.gusts(None, 90) == ''
	assert [phrases.sky(c) for c in (0.0, 0.4, 1.0, None)] == ['Clear', 'Partly cloudy', 'Cloudy', '']
