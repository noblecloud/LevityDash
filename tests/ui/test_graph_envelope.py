"""A source far denser than the plot keeps its extremes instead of being averaged into a straight line.

A WeatherFlow station reports every 3 s. Resampled to one point per few pixels and smoothed, a day of gusts
becomes the average breeze and every spike between two drawing points is gone. `envelope` keeps each drawing
point's lowest and highest sample instead, so the trace reads as the band the wind actually moved in (task 10).
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from LevityDash.lib.plugins.observation import TimeSeriesItem
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import DENSE_SAMPLES_PER_POINT, GraphItemData, envelope


def _a_dense_hour(seconds: int = 3) -> tuple[np.ndarray, np.ndarray]:
	"""An hour at one sample every `seconds`: a steady 5 mph with one gust and one lull."""
	start = datetime(2026, 6, 21, 9, tzinfo=timezone.utc).timestamp()
	x = np.arange(start, start + 3600, seconds, dtype=float)
	y = np.full_like(x, 5.0)
	y[len(y) // 3] = 20.0
	y[2 * len(y) // 3] = 2.0
	return x, y


def test_the_envelope_keeps_the_gust_and_the_lull():
	x, y = _a_dense_hour()
	ex, ey = envelope(x, y, 60.0)

	assert ey.min() == 2.0 and ey.max() == 20.0, 'an extreme between two points was dropped'
	assert np.all(np.diff(ex) >= 0), 'the samples left in time order'


def test_averaging_the_same_buckets_loses_them():
	"""What the old resample to the drawing grid did: the gust is a fifth of the way into the mean."""
	x, y = _a_dense_hour()
	ex, ey = envelope(x, y, 60.0)
	buckets = np.split(y, 60)
	widest = max(np.ptp(bucket) for bucket in buckets)
	assert ey.max() - ey.min() == pytest.approx(18.0)
	assert widest == pytest.approx(15.0), 'the extremes live inside one bucket, within a minute of each other'


def test_a_sparser_series_passes_through_unchanged():
	x = np.arange(0.0, 600.0, 100.0)
	y = np.array([1.0, 3.0, 2.0, 5.0, 4.0, 6.0])
	ex, ey = envelope(x, y, 100.0)
	assert ex.tolist() == x.tolist()
	assert ey.tolist() == y.tolist()


def test_each_bucket_contributes_at_most_two_points():
	x, y = _a_dense_hour()
	ex, ey = envelope(x, y, 60.0)
	assert 60 <= len(ex) <= 2 * 60, 'one or two points per minute, never one per sample'
	assert ex[0] == x[0] and ex[-1] <= x[-1]


def test_a_dense_series_is_not_interpolated_through_the_graph_item():
	"""The graph item's own resample takes the envelope when the source is dense enough."""
	start = datetime(2026, 6, 21, 9, tzinfo=timezone.utc)
	start = start.replace(tzinfo=None)
	samples = [TimeSeriesItem(y, start + timedelta(seconds=i * 3)) for i, y in enumerate(_a_dense_hour()[1])]
	item = SimpleNamespace(
		list=samples, resolution=5, interpolate=True, smooth=True, dataType=float, _graphic=None,
		graph=SimpleNamespace(secondsPerPixel=60.0),  # 24 h over ~1400 px
	)
	x, y = GraphItemData.data.func(item)

	assert len(x) < len(samples) / 2, 'the envelope, not one point per sample'
	assert y.max() == pytest.approx(20.0) and y.min() == pytest.approx(2.0)
