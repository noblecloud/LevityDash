"""A graph that takes any source ends up on the ranked one, whichever source answered first."""
from LevityDash.lib.plugins.plugin import AnySource
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphItemData


class Container:
	def __init__(self, name, timeseries=True):
		self.name = name
		self.timeseries = [] if timeseries else None
		self.requests = []

	def prepare_for_ts_connection(self, request):
		self.requests.append(request)

	def __repr__(self):
		return self.name


class Multi:
	def __init__(self, ranked):
		self.ranked = ranked

	def getTimeseries(self, source, strict=False, fetched=True):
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


def test_a_remote_graph_asks_the_ranked_source_for_its_series_then_moves():
	"""mode=remote: the ranked source's series is not fetched yet, so it never showed up as a candidate and the
	graph stayed on whichever source it had fetched first (lev 12-24)."""
	pirate, openMeteo = Container('PirateWeather'), Container('OpenMeteo', timeseries=False)
	item = _graph(pirate, openMeteo)
	GraphItemData.reconsiderSource(item)
	GraphItemData.reconsiderSource(item)
	assert item.connected == [] and len(openMeteo.requests) == 1
	openMeteo.timeseries = []
	openMeteo.requests[0].callback()
	assert item.connected == [openMeteo]
