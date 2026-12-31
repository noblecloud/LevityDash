"""Frost on glass: how much the weather makes (`lib/ui/frostglass.py`) and the `glass: {ice: ...}` key."""
import pytest

from LevityDash.lib.ui import glass
from LevityDash.lib.ui.frostglass import fromWeather


def test_no_ice_above_freezing_or_without_a_temperature():
	assert fromWeather(None) == 0 and fromWeather(float('nan'), 90) == 0
	assert fromWeather(0, 100) == 0 and fromWeather(12, 100) == 0


def test_grows_with_cold_and_humidity():
	assert fromWeather(-3, 90) == pytest.approx(0.35)
	assert fromWeather(-15, 90) == 1 and fromWeather(-30, 100) == 1
	steps = [fromWeather(t, 90) for t in range(0, -17, -1)]
	assert steps == sorted(steps)
	assert fromWeather(-8, 20) < fromWeather(-8, 50) < fromWeather(-8, 80) == fromWeather(-8)


def test_glass_ice_key():
	assert glass.decode('liquid').ice is None
	assert glass.decode({'style': 'liquid', 'ice': 'off'}).ice is None
	assert glass.decode({'style': 'liquid', 'ice': 'auto'}).ice == 'auto'
	assert glass.decode({'style': 'liquid', 'ice': True}).ice == 'auto'
	assert glass.decode({'style': 'frost', 'ice': 0.4}).ice == 0.4
	assert glass.decode({'style': 'liquid', 'ice': 0.4}).key() == glass.decode('liquid').key()  # ice is not part of the face
	assert glass.decode({'style': 'liquid', 'ice': 0.4}) == glass.decode('liquid')
	with pytest.raises(ValueError):
		glass.decode({'style': 'liquid', 'ice': 3})


def test_glass_dew_key():
	assert glass.decode('liquid').dew is None
	assert glass.decode({'style': 'liquid', 'dew': 'off'}).dew is None
	assert glass.decode({'style': 'liquid', 'dew': 'auto'}).dew == 'auto'
	assert glass.decode({'style': 'liquid', 'dew': True}).dew == 'auto'
	assert glass.decode({'style': 'frost', 'dew': 0.4}).dew == 0.4
	assert glass.decode({'style': 'liquid', 'dew': 0.4}).key() == glass.decode('liquid').key()  # dew is not part of the face
	assert glass.decode({'style': 'liquid', 'dew': 0.4}) == glass.decode('liquid')
	with pytest.raises(ValueError):
		glass.decode({'style': 'liquid', 'dew': 3})
