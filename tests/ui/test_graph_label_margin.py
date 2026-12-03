"""A label row that is switched off must not keep the margin it asked to be laid out in.

`HourLabels.refresh` measures its labels and moves the graph's margin out to fit them. With the labels off
it hid them but still measured and still reserved: a fixed ~30 px strip (the label height, the offset and 5 px
of padding). On a card's 72 px sparkline that is 41% of the figure, so the plot — and the wind trace's
amplitude with it — was squeezed into the top of the card and read as a flat line. A row that is on still
reserves its margin, and a row switched from one edge to the other hands the first edge back (task 10).
"""
import pytest

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Annotations import DisplayPosition
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import MiniGraph


def _a_labelled_mini_graph(dashboard) -> MiniGraph:
	"""The fixture's precipitation sparkline: a card-sized mini graph whose hour labels are configured."""
	for graph in dashboard.scene.items():
		if isinstance(graph, MiniGraph) and graph.height() > 0 and graph.figures and getattr(graph, 'annotations', None):
			return graph
	pytest.skip('no mini graph with labels in the fixture dashboard')
	return None


def _set(labels, **state):
	"""Set label state the way the config does, so the property's `after` hook runs (a bare attribute write skips it)."""
	for key, value in state.items():
		type(labels).statefulItems[key].setState(labels, value)


def _plot_height(graph: MiniGraph, figure) -> float:
	"""The height, in the graph's own pixels, that the figure leaves its plots."""
	return figure._marginTransform().m22() * graph.height()


def _margins(graph: MiniGraph) -> tuple[float, float]:
	return graph.margins.absoluteTop, graph.margins.absoluteBottom


def _a_quiet_baseline(graph: MiniGraph, labels) -> tuple[float, tuple[float, float]]:
	"""The figure's plot height and the graph's vertical margins with the label row off."""
	_set(labels, enabled=False)
	labels.refresh()
	return _plot_height(graph, graph.figures[0]), _margins(graph)


def test_a_disabled_label_row_leaves_the_plot_at_full_height(dashboard):
	graph = _a_labelled_mini_graph(dashboard)
	labels = graph.annotations.hourLabels
	figure = graph.figures[0]

	whole, quiet = _a_quiet_baseline(graph, labels)
	_set(labels, enabled=True)
	labels.refresh()

	squeezed = _plot_height(graph, figure)
	reserved = sum(_margins(graph)) - sum(quiet)
	assert labels._reservedMargin is not None, 'the labels were on: the margin must have been reserved'
	assert reserved > 5, 'this test needs the labels to take a strip of the figure'
	assert squeezed == pytest.approx(whole - reserved, abs=0.5)

	_set(labels, enabled=False)
	labels.refresh()  # what `DayAnnotations._afterSetState` does when a dashboard loads its annotation state

	assert labels._reservedMargin is None, 'the row still holds the margin it reserved while on'
	assert _margins(graph) == pytest.approx(quiet), 'the graph margins did not come back as they were'
	assert _plot_height(graph, figure) == pytest.approx(whole, abs=0.01), 'the strip did not come back to the plot'


def test_a_label_row_that_is_on_keeps_its_margin(dashboard):
	"""The fix must not turn every label row off: a row that is on still makes room for itself."""
	graph = _a_labelled_mini_graph(dashboard)
	labels = graph.annotations.hourLabels

	whole, _ = _a_quiet_baseline(graph, labels)
	_set(labels, enabled=True)
	labels.refresh()

	assert sum(_margins(graph)) > 5
	assert _plot_height(graph, graph.figures[0]) < whole


def test_a_row_that_moves_edges_hands_the_first_one_back(dashboard):
	graph = _a_labelled_mini_graph(dashboard)
	labels = graph.annotations.hourLabels

	_, quiet = _a_quiet_baseline(graph, labels)
	_set(labels, enabled=True, position=DisplayPosition.Bottom)
	labels.refresh()
	assert graph.margins.absoluteBottom > 5 and graph.margins.absoluteTop == 0

	_set(labels, position=DisplayPosition.Top)
	labels.refresh()
	assert graph.margins.absoluteTop > 5, 'the top edge took the labels'
	assert graph.margins.absoluteBottom == pytest.approx(quiet[1]), 'the bottom margin did not come back as it was'
