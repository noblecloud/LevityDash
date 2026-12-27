"""The weather as the falling rain and snow's inputs (`lib/ui/precipitation.py`)."""
import math

import pytest

from LevityDash.lib.ui.precipitation import fromWeather


def test_dry_is_nothing():
	for rate in (None, 0, 0.01, float('nan'), -1):
		assert fromWeather(rate, tempC=-5, windSpeed=8, windDirection=90)[:3] == (0, 0, 0)


def test_amount_grows_with_the_rate_and_tops_out():
	drizzle, light, heavy, more = (fromWeather(r, tempC=15).amount for r in (0.1, 1.0, 8.0, 40.0))
	assert 0 < drizzle < light < heavy == more == 1


def test_snowfall_decides_the_share_and_temperature_stands_in():
	assert fromWeather(1.0, snowfall=0.7).snow == 1
	assert fromWeather(2.0, snowfall=0.7).snow == pytest.approx(0.5)
	assert fromWeather(2.0, snowfall=0.0, tempC=-3).snow == 0
	assert fromWeather(1.0, tempC=-4).snow == 1
	assert fromWeather(1.0, tempC=1.25).snow == pytest.approx(0.5)
	assert fromWeather(1.0, tempC=8).snow == 0
	assert fromWeather(1.0).snow == 0


def test_snow_alone_counts_and_looks_heavy_at_less_water():
	assert fromWeather(0.0, snowfall=1.0).snow == 1
	assert fromWeather(None, snowfall=2.5).amount == 1
	assert fromWeather(2.0, tempC=-5).amount > fromWeather(2.0, tempC=10).amount


def test_wind_is_the_part_across_the_screen():
	# looking south, west is on the right: a west wind blows to the left, an east wind to the right
	assert fromWeather(1, windSpeed=6, windDirection=270).wind == pytest.approx(-0.5)
	assert fromWeather(1, windSpeed=6, windDirection=90).wind == pytest.approx(0.5)
	assert fromWeather(1, windSpeed=40, windDirection=90).wind == 1
	assert fromWeather(1, windSpeed=6, windDirection=180).wind == pytest.approx(0)
	assert fromWeather(1, windSpeed=6, windDirection=270, facing=0).wind == pytest.approx(0.5)
	assert fromWeather(1, windSpeed=6).wind == 0 and math.isfinite(fromWeather(1, windSpeed=float('nan'), windDirection=1).wind)


def test_the_kind_of_rain():
	drizzle, steady, downpour = (fromWeather(r, tempC=12).heft for r in (0.15, 2.0, 12.0))
	assert drizzle == 0 and 0.4 < steady < 0.6 and downpour == 1
	assert fromWeather(3.0, tempC=12, code=53).heft <= 0.15   # drizzle, however much of it
	assert fromWeather(0.8, tempC=12, code=95).heft == 1      # thunder
	assert fromWeather(0.8, tempC=12, code=80).heft >= 0.75   # a shower
