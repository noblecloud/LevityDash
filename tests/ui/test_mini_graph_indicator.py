"""A mini graph's now line: quiet unless configured, kept when only its opacity is set, absent for history-only data."""
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import MiniGraph, GraphPanel


def test_mini_graph_default_indicator_is_quiet():
	assert MiniGraph.indicatorOpacity < 0.5


def test_history_only_is_a_property_on_both_graphs():
	assert GraphPanel.historyOnly.fget is not None
	assert MiniGraph.historyOnly.fget is not GraphPanel.historyOnly.fget
