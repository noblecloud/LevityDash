"""A figure's plots share one time axis, even when one of them holds only a few hours.

``normalize`` divides x by the figure's shared span (``figureTimeRangeMaxMin``, the shortest end minus the
earliest start across its plots). ``dataTransform`` must scale x by that same span: it used each plot's own
range instead, which only cancels when every plot covers the same times. On the home board the dewpoint
series once came back as six hours of history, so the shared span collapsed to ~19 h while the temperature
plot still held 16 days. Its path was stretched about 8x and the pixmap clipped at the figure's normal
width; the visible temperature line was a few morning hours stretched across the graph - a flat line that
stopped a little past half way. Fix: scale by the figure span that normalize already used.
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphItemData

GRAPH_SPAN = timedelta(hours=95)
PLOT_SPAN = timedelta(days=16)


def _dataTransform(figureSpan: timedelta, plotSpan: timedelta):
	item = SimpleNamespace(
		hasData=True,
		data=(np.array([0.0, 1.0]), np.array([0.0, 1.0])),
		figure=SimpleNamespace(
			graph=SimpleNamespace(timeframe=SimpleNamespace(rangeSeconds=GRAPH_SPAN.total_seconds())),
			dataValueRange=SimpleNamespace(min=0.0, range=1.0),
			figureTimeRangeMaxMin=figureSpan,
		),
		timeframe=SimpleNamespace(range=plotSpan),
	)
	return GraphItemData.dataTransform.func(item)


def test_a_short_sibling_does_not_stretch_the_long_plots():
	"""A 19 h shared span (a six-hour dewpoint sibling) must still scale a 16-day plot by 19 h."""
	figureSpan = timedelta(hours=19)
	transform = _dataTransform(figureSpan, PLOT_SPAN)

	assert transform.m11() * GRAPH_SPAN.total_seconds() == pytest.approx(figureSpan.total_seconds())


def test_every_plot_scales_by_the_same_shared_span():
	"""Short and long plots in one figure must map the same timestamp to the same fraction of the graph."""
	figureSpan = timedelta(hours=19)
	short, long = _dataTransform(figureSpan, timedelta(hours=19)), _dataTransform(figureSpan, PLOT_SPAN)

	assert short.m11() == pytest.approx(long.m11())
	# normalize divided by figureSpan; cancelling that denominator puts a time t at (t - start) / GRAPH_SPAN
	for offset in (timedelta(hours=5), timedelta(hours=60), timedelta(hours=90)):
		fraction = (offset.total_seconds() / figureSpan.total_seconds()) * long.m11()
		assert fraction == pytest.approx(offset / GRAPH_SPAN)


def test_equal_ranges_reduce_to_the_old_scaling():
	"""No change when every plot covers the same times."""
	transform = _dataTransform(PLOT_SPAN, PLOT_SPAN)

	assert transform.m11() == pytest.approx(PLOT_SPAN / GRAPH_SPAN)


class _FakeSeries:
	def __init__(self, timestamps):
		self.list = [SimpleNamespace(timestamp=t) for t in timestamps]

	def __len__(self):
		return len(self.list)


class _FakeContainer:
	_tsPeriod = (-3 * 3600, 3 * 3600)

	def __init__(self, timestamps):
		self.timeseries = _FakeSeries(timestamps)
		self.requests = []

	def prepare_for_ts_connection(self, request):
		self.requests.append(request)


def _ensure_requested(start, end, timestamps):
	plot = SimpleNamespace(
		graph=SimpleNamespace(timeframe=SimpleNamespace(historicalStart=start, end=end)),
		log_repr='GraphItem temperatureDewpoint',
	)
	container = _FakeContainer(timestamps)
	GraphItemData._ensureRemoteWindow(plot, container)
	return container.requests


def test_a_remote_series_shorter_than_the_graph_window_is_requested_again():
	start, end = datetime(2027, 1, 1, 8), datetime(2027, 1, 5, 7)
	short = [datetime(2027, 1, 1, h) for h in range(3, 10)]  # the six-hour snapshot that broke the figure

	assert len(_ensure_requested(start, end, short)) == 1


def test_a_remote_series_covering_the_visible_window_is_left_alone():
	start, end = datetime(2027, 1, 1, 8), datetime(2027, 1, 5, 7)

	assert _ensure_requested(start, end, [start, end + timedelta(hours=1)]) == []

