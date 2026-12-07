"""A graph can draw a series nothing publishes: the sun's and the moon's height, sampled across its window.

`series:` on a graph item replaces its key with a computed series (lib/altitudes.py): no container, no history,
sampled across the graph's own past-and-future window from the configured place. The plot still names its key
so a click, a title or a hover reads as before.
"""
from datetime import datetime, timedelta, timezone

import pytest

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphItemData, MiniGraph


@pytest.fixture
def a_mini_graph_item(dashboard):
	graph = next((i for i in dashboard.scene.items() if isinstance(i, MiniGraph) and i.figures and i.height() > 0), None)
	if graph is None or not graph.figures[0].plotData:
		pytest.skip('no mini graph in the fixture dashboard')
	return graph, graph.figures[0].plotData[0]


@pytest.fixture
def an_equatorial_place(monkeypatch):
	"""The config's place, replaced: the equator on the prime meridian, a made-up spot with easy geometry."""
	from LevityDash.lib import config

	monkeypatch.setattr(config.userConfig.__class__, 'lat', property(lambda self: 0.0), raising=False)
	monkeypatch.setattr(config.userConfig.__class__, 'lon', property(lambda self: 0.0), raising=False)


def test_a_computed_series_is_sampled_across_the_whole_window(a_mini_graph_item, an_equatorial_place):
	graph, item = a_mini_graph_item
	item.computedSeries = 'sun-altitude'
	samples = item._computedList('sun-altitude')

	assert len(samples) == GraphItemData.SERIES_SAMPLES + 1
	assert samples[0].timestamp <= graph.timeframe.historicalStart
	assert samples[-1].timestamp >= graph.timeframe.end
	assert all(isinstance(float(s.value), float) for s in samples)
	assert min(float(s.value) for s in samples) >= -90 and max(float(s.value) for s in samples) <= 90


def test_a_moved_window_samples_a_moved_sky(a_mini_graph_item, an_equatorial_place, monkeypatch):
	graph, item = a_mini_graph_item
	first = item._computedList('moon-altitude')

	class Shifted:
		historicalStart = graph.timeframe.historicalStart + timedelta(hours=6)
		end = graph.timeframe.end + timedelta(hours=6)

	monkeypatch.setattr(type(graph), 'timeframe', property(lambda self: Shifted))
	second = item._computedList('moon-altitude')
	assert second[0].timestamp - first[0].timestamp == timedelta(hours=6), 'the window, not a clock, sets what is sampled'
	assert [round(float(s.value), 1) for s in second] != [round(float(s.value), 1) for s in first]


def test_an_unknown_series_draws_nothing(a_mini_graph_item, an_equatorial_place):
	graph, item = a_mini_graph_item
	assert item._computedList('venus-altitude') == []


def test_a_computed_item_has_no_container_to_wait_for(a_mini_graph_item, an_equatorial_place):
	_, item = a_mini_graph_item
	item.computedSeries = 'sun-altitude'
	item.setContainer(None)  # a keyed item would ask the dispatcher to tell it when the key appears
	assert item.computedSeries == 'sun-altitude'
	assert item._GraphItemData__connectedContainer is None


def test_the_now_marker_sits_where_the_clock_says(a_mini_graph_item):
	"""The window's start is the left edge, so a marker at three quarters of the range is at three quarters of it."""
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import CurrentTimeIndicator

	graph, _ = a_mini_graph_item
	indicator = next((i for i in graph.proxy.childItems() if isinstance(i, CurrentTimeIndicator)), None)
	if indicator is None:
		pytest.skip('this graph has no now marker')
	when = graph.timeframe.start + graph.timeframe.range * 0.75
	indicator._time = lambda: when
	indicator.updatePosition()
	assert indicator.pos().x() == pytest.approx(graph.width() * 0.75, abs=0.5)
