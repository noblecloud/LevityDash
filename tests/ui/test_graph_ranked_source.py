"""A graph that takes any source ends up on the ranked one, whichever source answered first."""
from LevityDash.lib.plugins.plugin import AnySource
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphItemData


class Container:
	def __init__(self, name):
		self.name = name

	def __repr__(self):
		return self.name


class Multi:
	def __init__(self, ranked):
		self.ranked = ranked

	def getTimeseries(self, source, strict=False):
		return self.ranked


def _graph(connected, ranked, source=AnySource):
	item = GraphItemData.__new__(GraphItemData)
	item.__dict__.update({'_source': source, '_container': Multi(ranked), '_GraphItemData__connectedContainer': connected, 'connected': [], '_key': type('K', (), {'name': 'precipitation'})()})
	item.connectTimeseries = lambda container: item.connected.append(container)
	return item


def test_a_graph_on_the_first_answer_moves_to_the_ranked_source():
	pirate, openMeteo = Container('PirateWeather'), Container('OpenMeteo')
	item = _graph(pirate, openMeteo)
	GraphItemData.reconsiderSource(item)
	assert item.connected == [openMeteo]


def test_a_graph_already_on_the_ranked_source_stays():
	openMeteo = Container('OpenMeteo')
	item = _graph(openMeteo, openMeteo)
	GraphItemData.reconsiderSource(item)
	assert item.connected == []


def test_a_graph_with_a_named_source_is_left_alone():
	item = _graph(Container('PirateWeather'), Container('OpenMeteo'), source=object())
	GraphItemData.reconsiderSource(item)
	assert item.connected == []
