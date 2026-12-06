"""A wind speed figure that sets no `max` still spans a few miles an hour, so a calm day is not magnified.

Fitting an axis to the data alone made a 0.5-2 mph wobble fill the whole figure, where it reads as a storm;
a fixed ceiling squashed a windy day. A floor, like the rain figure's, is the middle: at least
`WIND_SPAN_MPH` of span in the unit the plots hold, and more when the wind needs it.
"""
from math import inf
from types import SimpleNamespace

import numpy as np
import pytest
from unitcorn import Length, Temperature
from unitcorn.derived.wind import Wind

from LevityDash.lib.utils.data import WIND_SPAN_MPH, AxisMetaData, _windSpan


def _plot(value):
	return SimpleNamespace(hasData=True, timeseries=SimpleNamespace(first=SimpleNamespace(value=value)))


def test_a_wind_figure_spans_at_least_the_floor_in_mph():
	assert _windSpan([_plot(Wind.MilesPerHour(5))]) == WIND_SPAN_MPH


def test_the_floor_is_in_the_plot_s_own_unit():
	"""A metres-per-second axis spans the same wind, in m/s."""
	assert _windSpan([_plot(Wind.MetersPerSecond(2))]) == pytest.approx(6.0 * 0.44704, rel=1e-3)


def test_other_data_has_no_wind_span():
	assert _windSpan([_plot(Temperature.Celsius(20))]) is None
	assert _windSpan([_plot(Length.Mile(3))]) is None
	assert _windSpan([]) is None


class _Plot:
	hasData = True
	rawData = False
	dataType = Wind

	def __init__(self, speeds):
		self._speeds = np.asarray(speeds, dtype=float)
		self.data = (np.arange(len(self._speeds), dtype=float), self._speeds)
		self.timeseries = SimpleNamespace(first=SimpleNamespace(value=Wind.MilesPerHour(float(self._speeds[0]))))


class _Figure:
	"""The parts of a figure the axis reads: its plots, its limits, and nothing else."""

	def __init__(self, speeds, low=0, high=inf):
		self.plots = [_Plot(speeds)]
		self.lowerLimit = low
		self.upperLimit = high
		log_repr = 'Figure(test)'
		self.log_repr = log_repr


def _axis(speeds, low=0, high=inf) -> AxisMetaData:
	return AxisMetaData(_Figure(speeds, low, high))


def test_a_calm_wind_is_not_magnified_over_the_whole_figure(dashboard):
	axis = _axis([0.5, 1.2, 2.0, 1.4])
	assert axis.max == pytest.approx(WIND_SPAN_MPH)
	assert axis.range == pytest.approx(WIND_SPAN_MPH)


def test_a_windy_day_is_not_squashed_by_the_floor(dashboard):
	axis = _axis([4.0, 9.0, 15.0])
	assert axis.max == pytest.approx(15.0)
	assert axis.range == pytest.approx(11.0)


def test_the_floor_is_measured_from_the_figure_s_own_minimum(dashboard):
	"""A figure with a floor of its own spans `WIND_SPAN_MPH` above it, not from zero."""
	axis = _axis([2.4, 3.0], low=2.0)
	assert axis.max == pytest.approx(2.0 + WIND_SPAN_MPH)


def test_a_figure_with_its_own_max_keeps_it(dashboard):
	axis = _axis([1.0, 2.0], high=25.0)
	assert axis.max == pytest.approx(25.0)
