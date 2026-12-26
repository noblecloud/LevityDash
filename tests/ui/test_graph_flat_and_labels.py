"""What the `Household` template asks of a graph: theme colours, no sun shadow, its own label type, and peak labels that sit
on the line."""
from types import SimpleNamespace

import numpy as np
import pytest

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import Axis, GraphItemData, GraphPanel, LinePlot


def aPlot(dashboard) -> LinePlot:
	return next(item for item in dashboard.scene.items() if isinstance(item, LinePlot))


def test_a_label_is_scaled_to_the_whole_series_not_to_the_labels():
	"""A night with one early dip of 62 and a fall to 38 later drew the 62 at the bottom of the graph."""
	stub = SimpleNamespace(data=(np.arange(4.0), np.array([63.0, 62.0, 69.0, 38.0])), _GraphItemData__parseData=GraphItemData._GraphItemData__parseData)
	_, y = GraphItemData.normalize(stub, y=np.array([62.0, 69.0]), axis=Axis.Y)
	assert y.tolist() == pytest.approx([(62 - 38) / 31, 1.0])


def test_a_graph_throws_shadows_unless_told_not_to(dashboard):
	plot = aPlot(dashboard)
	graph = plot.figure.parent
	assert graph.shadow is True
	try:
		graph.shadow = False
		assert plot._sunCast(4, 1.0, 1.0, 1.0) is None and plot._lineCast() is None
	finally:
		graph.shadow = True


def test_a_plot_takes_a_gradient_from_the_theme(dashboard):
	"""`gradient: $temperature` stayed a string and the render failed on it."""
	plot = aPlot(dashboard)
	assert not isinstance(type(plot).statefulItems['gradient'].decodeValue(plot, '$temperature'), str)


def test_hour_labels_take_a_font_and_a_weight(dashboard):
	labels = next(item.annotations.hourLabels for item in dashboard.scene.items() if isinstance(item, GraphPanel) and getattr(item, 'annotations', None))
	if not len(labels):  # hidden by an earlier test
		labels.resize(2)
	labels.font, labels.weight = 'Nunito', 'Bold'
	try:
		assert {label.font().family() for label in labels} == {'Nunito'}
		assert all(label.font().bold() for label in labels)
	finally:
		labels.font = labels.weight = None
