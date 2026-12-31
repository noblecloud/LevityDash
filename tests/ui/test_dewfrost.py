"""Morning dew and morning frost: the physical model (`lib/ui/dewfrost.py`), Qt-free.

The table is the brief's cases; the rest pins Magnus, the surface estimate and its caps, the hysteresis, growth and
burn-off over time, hoar versus frozen dew, replay, and the weather feed's replay from history.
"""
from datetime import datetime, timedelta, timezone

import pytest

from LevityDash.lib.ui import dewfrost
from LevityDash.lib.ui.dewfrost import State, Weather, conditions, dewPoint, frostPoint, frostPointOf, mode, replay, step

NIGHT = -10.0


def clearNight(**changes):
	"""A clear, calm night: air 8 C, dew point 7 C unless changed."""
	base = dict(air=8.0, dewPoint=7.0, cloudLow=0.0, cloudMid=0.0, cloudHigh=0.0, wind=0.0, sunAltitude=NIGHT)
	base.update(changes)
	return Weather(**base)


def hourly(weather, hours, start=None):
	start = start or datetime(2026, 1, 15, 18, tzinfo=timezone.utc)
	return [(start + timedelta(hours=h), weather) for h in range(hours + 1)]


# -- the brief's table --

@pytest.mark.parametrize('label, weather, verdict', [
	('clear calm night, air 8, dew point 7', clearNight(), 'dew'),
	('same, low cloud 100%', clearNight(cloudLow=100.0), 'none'),
	('same, wind 6 m/s', clearNight(wind=6.0), 'none'),
	('air 3, dew point 1: air above freezing, surface not', clearNight(air=3.0, dewPoint=1.0), 'hoar'),
	('air 3, dew point -9: black frost', clearNight(air=3.0, dewPoint=-9.0), 'black frost'),
	('air -5, dew point -6: hoar', clearNight(air=-5.0, dewPoint=-6.0), 'hoar'),
	('air -5, dew point -20: trace at most', clearNight(air=-5.0, dewPoint=-20.0), 'black frost'),
	('air 12, dew point 4: spread too big', clearNight(air=12.0, dewPoint=4.0), 'none'),
	('rain falling', clearNight(rain=1.0), 'none'),
	('snow falling', clearNight(air=-5, dewPoint=-6, snowfall=1.0), 'none'),
	('fog: spread 0, light wind', clearNight(air=8.0, dewPoint=8.0, wind=0.3), 'dew'),
])
def test_the_table(label, weather, verdict):
	assert conditions(weather).verdict == verdict, (label, conditions(weather).reason)


def test_the_table_strengths_and_surface():
	dew = conditions(clearNight())
	assert dew.deposit > 0.95 and dew.surface == pytest.approx(4.0) and dew.clear == pytest.approx(1.0)
	assert conditions(clearNight(cloudLow=100.0)).surface == pytest.approx(8.0)   # overcast: the surface stays at air
	assert conditions(clearNight(wind=6.0)).surface == pytest.approx(8.0)          # wind mixes the cooling away

	frost = conditions(clearNight(air=3.0, dewPoint=1.0))
	assert frost.surface == pytest.approx(-1.0) and frost.surface < 0.0 < frost.air
	assert frost.deposit > 0.5                                                       # air is +3 C, surface -1 C
	black = conditions(clearNight(air=3.0, dewPoint=-9.0))
	assert black.deposit == 0.0 and mode(State(), black) == 'black frost'
	assert conditions(clearNight(air=-5.0, dewPoint=-6.0)).deposit > 0.9             # heavy hoar
	assert conditions(clearNight(air=-5.0, dewPoint=-20.0)).deposit == 0.0           # trace at most: nothing
	assert 'too dry' in conditions(clearNight(air=12.0, dewPoint=4.0)).reason
	assert 'rain' in conditions(clearNight(rain=1.0)).reason
	fog = conditions(clearNight(air=8.0, dewPoint=8.0, wind=0.3))
	assert fog.saturated and fog.deposit > 0.95


def test_cloud_layers_weight_low_and_mid_over_high():
	clear = conditions(clearNight()).deposit
	high = conditions(clearNight(cloudHigh=100.0)).deposit
	mid = conditions(clearNight(cloudMid=100.0)).deposit
	low = conditions(clearNight(cloudLow=100.0)).deposit
	assert 0.0 < high <= clear and mid < high and low == 0.0
	assert high > 0.3      # thin cirrus lets most of the cooling through


# -- Magnus --

def test_magnus_points():
	assert dewPoint(20.0, 50.0) == pytest.approx(9.26, abs=0.01)     # the textbook 20 C / 50% point
	assert dewPoint(10.0, 100.0) == pytest.approx(10.0, abs=1e-6)
	assert frostPoint(0.0, 100.0) == pytest.approx(0.0, abs=1e-6)
	assert frostPoint(-5.0, 80.0) > dewPoint(-5.0, 80.0)             # over ice the frost point is a little warmer below 0
	assert frostPointOf(3.0, 1.0) == pytest.approx(1.24, abs=0.05)   # a dew point of 1 C has a frost point of 1.2 C
	assert frostPointOf(3.0, 1.0) > 1.0


def test_dew_point_from_humidity_when_no_reading():
	weather = Weather(air=8.0, humidity=93.0, cloudLow=0.0, wind=0.0, sunAltitude=NIGHT)
	cond = conditions(weather)
	assert cond.dewPoint == pytest.approx(dewPoint(8.0, 93.0)) == pytest.approx(6.9, abs=0.1)
	assert cond.verdict == 'dew'


# -- the surface estimate, measured surfaces and missing inputs --

def test_measured_surface_replaces_the_estimate():
	cold = Weather(air=5.0, dewPoint=2.0, cloudLow=0.0, wind=0.0, sunAltitude=NIGHT, surface=-2.0)
	cond = conditions(cold)
	assert not cond.surfaceEstimated and cond.surface == -2.0
	assert cond.verdict == 'hoar'
	warm = clearNight(surface=10.0)
	cond = conditions(warm)
	assert not cond.surfaceEstimated and cond.verdict == 'none'


def test_sun_above_the_horizon_means_no_cooling():
	day = clearNight(sunAltitude=20.0)
	cond = conditions(day)
	assert cond.surface == pytest.approx(8.0) and cond.verdict == 'none'
	night = conditions(clearNight(sunAltitude=-10.0))
	dusk = conditions(clearNight(sunAltitude=-3.0))
	assert night.surface < dusk.surface < 8.0


def test_missing_cloud_and_wind_cap_at_half_and_say_so():
	missing = conditions(Weather(air=8.0, dewPoint=7.0, sunAltitude=NIGHT))
	assert missing.capped == ('cloud', 'wind') and missing.cap == pytest.approx(0.5)
	assert missing.deposit <= 0.5
	assert 'no cloud' in missing.reason and 'no wind' in missing.reason
	assert conditions(Weather(air=-5.0, dewPoint=-6.0, sunAltitude=NIGHT)).deposit <= 0.5

	onlyWind = conditions(Weather(air=8.0, dewPoint=7.0, cloudLow=0.0, sunAltitude=NIGHT))
	assert onlyWind.capped == ('wind',) and onlyWind.deposit <= 0.5 and 'no cloud' not in onlyWind.reason
	onlyCloud = conditions(Weather(air=8.0, dewPoint=7.0, wind=0.0, sunAltitude=NIGHT))
	assert onlyCloud.capped == ('cloud',) and onlyCloud.deposit <= 0.5
	# a total cloud cover stands in for the layers: no cap
	total = conditions(Weather(air=8.0, dewPoint=7.0, cloudCover=0.0, wind=0.0, sunAltitude=NIGHT))
	assert total.capped == () and total.cap == 1.0 and total.verdict == 'dew'


def test_missing_temperature_or_dew_point_draws_nothing():
	noAir = conditions(Weather(dewPoint=7.0, wind=0.0, sunAltitude=NIGHT))
	assert noAir.verdict == 'none' and noAir.surface is None and 'air' in noAir.reason
	noPoint = conditions(Weather(air=8.0, cloudLow=0.0, wind=0.0, sunAltitude=NIGHT))
	assert noPoint.verdict == 'none' and noPoint.dewPoint is None and noPoint.surface is None
	assert step(None, Weather(dewPoint=7.0, wind=0.0, sunAltitude=NIGHT), 600).water == 0.0
	assert step(None, Weather(air=8.0, cloudLow=0.0, wind=0.0, sunAltitude=NIGHT), 600).water == 0.0


# -- the accumulator: growth, hysteresis, burn-off --

def test_dew_builds_over_a_night_to_heavy():
	state = replay(hourly(clearNight(), 12))
	assert state.water == pytest.approx(1.0, abs=0.02) and state.ice == 0.0
	assert mode(state) == 'dew'


def test_a_minute_at_a_time_builds_frost_and_dew_weatherfeed_steps_every_minute():
	# weatherfeed.dewNow() advances the model once a minute; a minute of hoar at full strength is only 0.22/60 = 0.0037, so a
	# per-step cleanup of amounts under EPSILON (0.005) would wipe it before it could build.
	frost = State()
	for _ in range(8 * 60):
		frost = step(frost, clearNight(air=-5.0, dewPoint=-6.0), 1)
	assert frost.ice > 0.85 and mode(frost) == 'hoar'
	dew = State()
	for _ in range(8 * 60):
		dew = step(dew, clearNight(air=10.0, dewPoint=7.0, wind=0.5), 1)
	assert dew.water > 0.3 and mode(dew) == 'dew'


def test_frost_builds_slowly_to_heavy_hoar():
	weather = clearNight(air=-5.0, dewPoint=-6.0)
	two = replay(hourly(weather, 2))
	eight = replay(hourly(weather, 8))
	assert 0.1 < two.ice < eight.ice
	assert eight.ice > 0.85 and mode(eight) == 'hoar' and not eight.frozenFromDew
	assert two.ice < eight.ice   # slower than dew: still building after two hours


def test_black_frost_draws_nothing():
	weather = clearNight(air=3.0, dewPoint=-9.0)
	state = replay(hourly(weather, 12))
	cond = conditions(weather)
	assert state.water == 0.0 and state.ice == 0.0
	assert mode(state, cond) == 'black frost'


def test_hysteresis_holds_through_a_wobble():
	margin = clearNight(dewPoint=7.05, surface=6.95)   # 0.1 K under: inside the band, not enough to start
	state = State()
	for _ in range(30):
		state = step(state, margin, 10)
	assert state.water == 0.0 and state.stage == 'none'

	state = step(state, clearNight(dewPoint=7.25, surface=6.95), 60)   # 0.3 K under: starts
	assert state.stage == 'dew' and state.water > 0.0
	held = state.water
	for i in range(20):   # wobble between +0.15 and -0.05 K: active, inside the band, so it holds
		state = step(state, clearNight(dewPoint=7.0 + (0.1 if i % 2 else -0.1), surface=6.95), 10)
	assert state.stage == 'dew' and state.water == pytest.approx(held)
	assert state.water > 0.0

	state = step(state, clearNight(dewPoint=6.55, surface=6.95, wind=0.5, shortwave=300.0), 120)   # -0.4 K: stops and dries
	assert state.stage == 'none' and state.water < held


def test_dew_burns_off_within_one_to_three_hours_on_a_clear_windy_sunrise():
	state = replay(hourly(clearNight(), 8))
	gone = None
	for i in range(1, 37):
		weather = Weather(air=10.0, dewPoint=7.0, cloudLow=0.0, cloudMid=0.0, cloudHigh=0.0, wind=1.0,
		                  sunAltitude=i * 1.2, shortwave=min(500.0, 100.0 + i * 18.0))
		state = step(state, weather, 10)
		if gone is None and state.water <= 0.01:
			gone = i * 10 / 60
	assert gone is not None and 1.0 <= gone <= 3.0


def test_dew_stays_longer_on_a_grey_still_morning():
	clear = grey = replay(hourly(clearNight(), 8))
	for i in range(1, 19):   # three hours
		greyWeather = Weather(air=10.0, dewPoint=7.0, cloudLow=40.0, cloudMid=40.0, cloudHigh=0.0, wind=0.2,
		                      sunAltitude=5.0, shortwave=35.0)
		sunnyWeather = Weather(air=10.0, dewPoint=7.0, cloudLow=0.0, wind=1.0, sunAltitude=5.0,
		                       shortwave=min(500.0, 100.0 + i * 30.0))
		grey = step(grey, greyWeather, 10)
		clear = step(clear, sunnyWeather, 10)
	assert grey.water > 0.05
	assert grey.water > clear.water


def test_frost_turns_wet_and_goes_under_a_clear_morning_sun():
	state = replay(hourly(clearNight(air=-5.0, dewPoint=-6.0), 8))
	start = state.ice
	wet = gone = None
	for i in range(1, 37):
		weather = Weather(air=2.0, dewPoint=-1.0, cloudLow=0.0, wind=0.5, sunAltitude=-3.0 + i * 0.8,
		                  shortwave=min(500.0, 30.0 + i * 14.0))
		state = step(state, weather, 10)
		if wet is None and state.ice < 0.6 * start and state.liquid > 0.1:
			wet = i * 10 / 60
		if gone is None and state.water <= 0.01:
			gone = i * 10 / 60
	assert wet is not None and gone is not None
	assert wet < gone <= 4.0
	assert state.ice == 0.0


def test_frost_stays_under_an_overcast_freezing_morning():
	state = replay(hourly(clearNight(air=-5.0, dewPoint=-6.0), 8))
	before = state.ice
	for _ in range(36):
		weather = Weather(air=-2.0, dewPoint=-4.0, cloudLow=100.0, wind=1.0, sunAltitude=10.0, shortwave=30.0)
		state = step(state, weather, 10)
	assert state.ice == pytest.approx(before, abs=1e-6)
	assert state.water > 0.95


def test_rain_washes_dew_away_and_grows_none():
	state = replay(hourly(clearNight(), 4))
	assert state.water > 0.0
	for _ in range(12):
		state = step(state, clearNight(rain=1.5), 10)
	assert state.water == 0.0
	dry = replay(hourly(clearNight(rain=1.5), 6))
	assert dry.water == 0.0


# -- the two kinds of frost --

def test_dew_that_freezes_is_frozen_dew_and_a_direct_freeze_is_hoar():
	dew = replay(hourly(clearNight(), 8))
	frozen = step(dew, clearNight(air=-2.0, dewPoint=-2.0), 60)
	assert frozen.frozenFromDew and frozen.ice == pytest.approx(dew.water, abs=0.02)
	assert mode(frozen) == 'frozen dew'

	straight = replay(hourly(clearNight(air=-5.0, dewPoint=-6.0), 8))
	assert straight.ice > 0.85 and not straight.frozenFromDew and mode(straight) == 'hoar'


def test_frozen_dew_melts_back_to_wet_beads_before_it_goes():
	frozen = step(replay(hourly(clearNight(), 8)), clearNight(air=-2.0, dewPoint=-2.0), 60)
	weather = clearNight(air=4.0, dewPoint=2.0, wind=0.5, shortwave=300.0)
	state = step(frozen, weather, 30)
	assert state.frozenFromDew and 0.0 < state.ice < frozen.ice and state.liquid > 0.0
	assert mode(state) == 'frozen dew'


# -- replay --

def test_replay_runs_in_time_order_and_extends_to_until():
	start = datetime(2026, 1, 15, 20, tzinfo=timezone.utc)
	rows = [(start + timedelta(hours=h), clearNight()) for h in range(5)]
	state = replay(rows, until=start + timedelta(hours=8))
	assert state.minutes == pytest.approx(8 * 60)
	assert state.water == pytest.approx(1.0, abs=0.05)
	shuffled = replay(list(reversed(rows)), until=start + timedelta(hours=8))
	assert shuffled.water == pytest.approx(state.water)
	assert replay([]).water == 0.0


# -- the weather feed: history replay at start --

def _fakeFeed(monkeypatch, readings, history=()):
	from LevityDash.lib.ui import weatherfeed
	monkeypatch.setattr(weatherfeed, '_historyWeather', lambda since, until: list(history))
	monkeypatch.setattr(weatherfeed, '_follow', lambda name: readings.get(name))
	monkeypatch.setattr(weatherfeed, '_sunAltitude', lambda: NIGHT)
	clock = [1000.0]
	monkeypatch.setattr(weatherfeed, 'time', type('Clock', (), {'monotonic': staticmethod(lambda: clock[0])}))
	monkeypatch.setattr(weatherfeed, '_dew', {'state': None, 'at': None, 'look': None, 'said': None})
	return weatherfeed, clock


def test_weather_feed_rebuilds_a_frosty_morning_from_history(monkeypatch):
	now = datetime.now(timezone.utc)
	rows = [(now - timedelta(hours=h), clearNight(air=-5.0, dewPoint=-6.0)) for h in range(12, -1, -1)]
	readings = {'temperature': -5.0, 'dewPoint': -6.0, 'cloudLow': 0.0, 'cloudMid': 0.0, 'cloudHigh': 0.0, 'windSpeed': 0.0}
	feed, _ = _fakeFeed(monkeypatch, readings, rows)
	look = feed.dewNow()
	assert look.water > 0.85 and look.ice > 0.85 and look.mode == 'hoar'
	assert feed.iceAmount() == pytest.approx(feed.AUTO_ICE_MOST * look.ice)


def test_weather_feed_without_history_starts_empty_and_says_so(monkeypatch):
	readings = {'temperature': 8.0, 'dewPoint': 7.0, 'cloudLow': 0.0, 'cloudMid': 0.0, 'cloudHigh': 0.0, 'windSpeed': 0.0}
	feed, clock = _fakeFeed(monkeypatch, readings)
	said = []
	monkeypatch.setattr(feed.log, 'warning', lambda text, *a, **k: said.append(text))
	look = feed.dewNow()
	assert look.water == 0.0 and look.mode == 'none'
	assert any('no history' in line for line in said)

	clock[0] += 60.5   # a minute later the accumulator has moved
	look = feed.dewNow()
	assert look.water > 0.0 and look.mode == 'dew'


def test_weather_feed_does_not_move_more_than_once_a_minute(monkeypatch):
	readings = {'temperature': 8.0, 'dewPoint': 7.0, 'cloudLow': 0.0, 'cloudMid': 0.0, 'cloudHigh': 0.0, 'windSpeed': 0.0}
	feed, clock = _fakeFeed(monkeypatch, readings)
	first = feed.dewNow()
	clock[0] += 1.0
	again = feed.dewNow()
	assert again.water == first.water
	clock[0] += 60.0
	later = feed.dewNow()
	assert later.water > first.water


def test_weather_feed_builds_hoar_at_its_own_minute_cadence(monkeypatch):
	readings = {'temperature': -5.0, 'dewPoint': -6.0, 'cloudLow': 0.0, 'cloudMid': 0.0, 'cloudHigh': 0.0, 'windSpeed': 0.0}
	feed, clock = _fakeFeed(monkeypatch, readings)
	look = feed.dewNow()
	for _ in range(60):
		clock[0] += 60.5
		look = feed.dewNow()
	assert look.mode == 'hoar' and look.ice > 0.15


def test_weather_feed_caps_missing_cloud_and_wind(monkeypatch):
	readings = {'temperature': 8.0, 'dewPoint': 7.0}
	feed, clock = _fakeFeed(monkeypatch, readings)
	for _ in range(20):
		clock[0] += 60.5
		look = feed.dewNow()
	assert look.condition is not None and look.condition.cap == pytest.approx(0.5)
	assert look.water <= 0.5 + 1e-6


# -- what a card asks the model for --

def test_card_coat_caps_and_kinds(monkeypatch):
	from LevityDash.lib.ui import glass as glasslib, weatherfeed
	from LevityDash.lib.ui.frontends.PySide.canvas import glassquick
	assert weatherfeed.AUTO_DEW_MOST == 1.0 and weatherfeed.AUTO_ICE_MOST == 1.0
	assert weatherfeed.FROZEN_DEW_FROST == 0.55
	monkeypatch.setattr(weatherfeed, 'dewNow', lambda: weatherfeed.Dew(water=0.8, ice=0.6, frozenFromDew=True, mode='frozen dew'))
	mostIce, mostDew, creep = weatherfeed.AUTO_ICE_MOST, weatherfeed.AUTO_DEW_MOST, weatherfeed.FROZEN_DEW_FROST
	dew, freeze, ice = glassquick.cardCoat(glasslib.decode({'style': 'liquid', 'dew': 'auto'}))
	assert dew == pytest.approx(mostDew * 0.8) and freeze == pytest.approx(0.75) and ice == pytest.approx(mostDew * 0.6 * creep)
	# an `ice` card also draws the frozen beads (it is frost), with the frost creeping between them
	dew, freeze, ice = glassquick.cardCoat(glasslib.decode({'style': 'liquid', 'ice': 'auto'}))
	assert dew == pytest.approx(mostIce * 0.8) and freeze == pytest.approx(0.75) and ice == pytest.approx(mostIce * 0.6 * creep)

	monkeypatch.setattr(weatherfeed, 'dewNow', lambda: weatherfeed.Dew(water=0.6, ice=0.6, frozenFromDew=False, mode='hoar'))
	assert glassquick.cardCoat(glasslib.decode({'style': 'liquid', 'ice': 'auto'})) == (0.0, 0.0, pytest.approx(mostIce * 0.6))
	assert glassquick.cardCoat(glasslib.decode({'style': 'liquid', 'dew': 'auto'})) == (0.0, 0.0, 0.0)
	assert glassquick.cardCoat(glasslib.decode({'style': 'liquid', 'dew': 0.4})) == (0.4, 0.0, 0.0)


def test_card_coat_black_frost_draws_nothing(monkeypatch):
	from LevityDash.lib.ui import glass as glasslib, weatherfeed
	from LevityDash.lib.ui.frontends.PySide.canvas import glassquick
	monkeypatch.setattr(weatherfeed, 'dewNow', lambda: weatherfeed.Dew(condition=conditions(clearNight(air=3.0, dewPoint=-9.0))))
	assert glassquick.cardCoat(glasslib.decode({'style': 'liquid', 'dew': 'auto', 'ice': 'auto'})) == (0.0, 0.0, 0.0)
