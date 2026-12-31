"""`type: flow`: nodes, links, layouts, units, balance, states, motion and rendering."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from PySide6.QtGui import QColor, QImage, QPainter
from qolkit import Unset

from LevityDash.lib.stopunits import measure
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.flow import item as flow_item, model
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.flow.item import Flow
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.flow.model import (
	FlowError, ScaleSpec, buildSnapshot, balanceTolerance, convertRaw, dotPositions, formatNumber,
	formatValue, fractionOf, hubIndex, layoutPositions, parseDetail, parseLayout, parseLinks, parseMotion,
	parseNodes, parsePlacement, parseScale, parseTolerance, rewriteNodeNames, signedFlow, unitInfo, autoScale,
	formatAge,
)
from LevityDash.lib.utils import shared

PAPER = '#f4f2ed'


@pytest.fixture(autouse=True)
def _clean_theme():
	theme.reset()
	yield
	theme.reset()


def _kw(value):
	return measure(value, 'kW')


def _pct(value):
	return measure(value, '%')


class _Feed:
	def __init__(self, value=None, has_value=True):
		self.value = value
		self.has_value = has_value
		self.callbacks = []
		self.closed = False

	def get(self):
		return self.value if self.has_value else Unset

	def push(self, value):
		self.value = value
		self.has_value = True
		for callback in list(self.callbacks):
			callback(value)

	def close(self):
		self.closed = True


NODES = [
	{'name': 'solar', 'key': 'test.solar.power', 'icon': 'kl:sun'},
	{'name': 'battery', 'key': 'test.battery.power', 'icon': 'kl:battery', 'fill': 'test.battery.level'},
	{'name': 'house', 'key': 'test.load.power', 'icon': 'kl:home', 'hub': True},
	{'name': 'grid', 'key': 'test.grid.power', 'icon': 'kl:power'},
]
LINKS = [
	{'from': 'solar', 'to': 'house'},
	{'from': 'battery', 'to': 'house', 'signed': True},
	{'from': 'grid', 'to': 'house', 'signed': True},
]


def _at():
	return datetime(2026, 10, 7, 15, 40, tzinfo=timezone.utc).astimezone()


def _flow(dashboard, monkeypatch, values=None, *, clock=None, nodes=None, links=None, **settings):
	"""Build a flow item in a sandbox; `values` maps key -> raw reading (or None); absent keys never report."""
	values = {} if values is None else dict(values)
	clock = clock if clock is not None else {'now': _at()}
	monkeypatch.setattr(shared, 'now', lambda: clock['now'])
	feeds = {}

	def opener(key, callback=None):
		if key not in feeds:
			if key in values:
				feeds[key] = _Feed(values[key], True)
			else:
				feeds[key] = _Feed(None, False)
		feed = feeds[key]
		if callback is not None:
			feed.callbacks.append(callback)
		return feed

	monkeypatch.setattr(flow_item, 'openCurrent', opener)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '40%'})
	state = {
		'type': 'flow', 'name': 'flow',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'nodes': nodes if nodes is not None else NODES,
		'links': links if links is not None else LINKS,
		'scale': {'max': '6 kW'},
		'detail': 'close',
		**settings,
	}
	sandbox.state = {'items': [state]}
	dashboard.app.processEvents()
	item = next(c for c in sandbox.childPanels if isinstance(c, Flow))
	item._motionTimer.stop()
	return sandbox, item, feeds, clock


def _done(dashboard, sandbox):
	for child in list(sandbox.childPanels):
		child.delete()
	sandbox.scene().removeItem(sandbox)


def _paint(item, width=None, height=None, bg=PAPER) -> QImage:
	rect = item.rect()
	width = int(width or max(1, rect.width()))
	height = int(height or max(1, rect.height()))
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(QColor(bg))
	painter = QPainter(image)
	painter.scale(width / max(1.0, rect.width()), height / max(1.0, rect.height()))
	item.paint(painter, None, None)
	painter.end()
	return image


def _bytes(image: QImage) -> bytes:
	return image.constBits().tobytes()


def _non_bg(image: QImage, bg=PAPER) -> int:
	background = QColor(bg)
	count = 0
	for x in range(0, image.width(), 2):
		for y in range(0, image.height(), 2):
			if image.pixelColor(x, y) != background:
				count += 1
	return count


DAY = {
	'test.solar.power': _kw(4.2),
	'test.battery.power': _kw(-1.8),
	'test.load.power': _kw(2.4),
	'test.grid.power': _kw(0.0),
	'test.battery.level': _pct(78),
}


# -- the maths ---------------------------------------------------------------------------------

def test_parse_flow_settings():
	nodes = parseNodes(NODES)
	assert [node.name for node in nodes] == ['solar', 'battery', 'house', 'grid']
	assert nodes[0].title == 'Solar' and nodes[2].hub is True
	assert nodes[1].fill == 'test.battery.level'
	links = parseLinks(LINKS, nodes)
	assert [(link.fromName, link.toName, link.signed) for link in links] == [
		('solar', 'house', False), ('battery', 'house', True), ('grid', 'house', True),
	]
	assert parsePlacement('20%') == pytest.approx(0.2)
	assert parsePlacement(0.5) == 0.5
	assert layout_positions_type(nodes)
	with pytest.raises(FlowError):
		parseNodes([{'name': 'twice'}, {'name': 'twice'}])
	with pytest.raises(FlowError):
		parseNodes(['solar'])
	with pytest.raises(FlowError):
		parseNodes([{'name': 'solar', 'colour': 'red'}])
	with pytest.raises(FlowError):
		parseNodes([{'name': 'two words'}])
	with pytest.raises(FlowError):
		parseLinks([{'from': 'solar', 'to': 'nowhere'}], nodes)
	with pytest.raises(FlowError):
		parseLinks([{'from': 'solar', 'to': 'solar'}], nodes)
	with pytest.raises(FlowError):
		parseLinks([{'from': 'solar', 'to': 'house', 'amount': 'min(nope, 2)'}], nodes)
	with pytest.raises(FlowError):
		parseLayout('diagonal')
	with pytest.raises(FlowError):
		parseMotion('sparkle')
	with pytest.raises(FlowError):
		parseDetail('medium')
	with pytest.raises(FlowError):
		parsePlacement('20')

	assert parseLayout(None) == 'hub'
	assert parseMotion(None) == 'dots'
	assert parseDetail(None) == 'auto'
	assert parseScale({'max': '6 kW'}) == ScaleSpec(6.0, 'kW')
	assert parseScale('2500 W') == ScaleSpec(2500.0, 'W')
	assert parseScale({'max': 6}) == ScaleSpec(6.0, None)
	with pytest.raises(FlowError):
		parseScale({'max': '6 kW', 'min': 0})
	with pytest.raises(FlowError):
		parseScale({'max': 0})
	with pytest.raises(FlowError):
		parseScale({'max': '6 blorps'})
	assert parseTolerance('0.3 kW') == (0.3, 'kW')
	assert parseTolerance(None) is None
	with pytest.raises(FlowError):
		parseTolerance(-1)


def layout_positions_type(nodes):
	return isinstance(layoutPositions(nodes, 'hub'), dict)


def test_layouts_put_the_hub_in_the_middle_and_others_around_it():
	nodes = parseNodes(NODES)
	hub = layoutPositions(nodes, 'hub')
	assert hub['house'] == (0.5, 0.5)
	assert hub['solar'] == pytest.approx((0.16, 0.5))
	assert hub['battery'] == pytest.approx((0.84, 0.22))
	assert hub['grid'] == pytest.approx((0.84, 0.78))
	assert hubIndex(nodes, 'hub') == 2

	row = layoutPositions(nodes, 'row')
	assert [row[n][1] for n in ('solar', 'battery', 'house', 'grid')] == [0.5, 0.5, 0.5, 0.5]
	assert row['solar'][0] < row['battery'][0] < row['house'][0] < row['grid'][0]
	assert row['solar'][0] == pytest.approx(0.12) and row['grid'][0] == pytest.approx(0.88)

	custom_nodes = parseNodes([{**NODES[0], 'x': '30%', 'y': '12%'}, NODES[2]])
	custom = layoutPositions(custom_nodes, 'custom')
	assert custom['solar'] == pytest.approx((0.3, 0.12))
	assert custom['house'][1] == 0.5  # a node without y falls back to the row's centre line

	unmarked = parseNodes(NODES[:1] + NODES[3:])
	assert hubIndex(unmarked, 'hub') == 0  # no hub marked: the first node acts as the hub
	assert hubIndex(unmarked, 'row') is None


def test_units_convert_to_the_scale_unit_or_the_first_reading():
	display = unitInfo([_kw(4.2)], ScaleSpec(6.0, 'kW'))
	assert display.symbol == 'kW' and display.cls is not None
	assert convertRaw(measure(2500, 'W'), display) == pytest.approx(2.5)
	assert convertRaw(_kw(4.2), display) == pytest.approx(4.2)
	assert convertRaw(None, display) is None
	assert convertRaw('nope', display) is None
	plain = unitInfo([2500.0], None)
	assert plain.cls is None and plain.symbol == ''
	assert convertRaw(3.5, plain) == 3.5
	inferred = unitInfo([_kw(4.2)], None)
	assert inferred.symbol == 'kW'
	assert fractionOf(_pct(78)) == pytest.approx(0.78)
	assert fractionOf(0.5) == pytest.approx(0.5)
	assert fractionOf(120) == pytest.approx(1.0)
	assert fractionOf(None) is None
	assert signedFlow(2.0, True) == (2.0, False)
	assert signedFlow(-2.0, True) == (2.0, True)
	assert signedFlow(2.0, False) == (2.0, False)
	assert signedFlow(-2.0, False) == (0.0, False)
	assert signedFlow(None, True) == (None, False)
	assert autoScale([1.0, None, -4.0, 2.0]) == 4.0
	assert autoScale([0.0, None]) == 1.0
	assert balanceTolerance(6.0) == pytest.approx(0.3)
	assert balanceTolerance(6.0, 0.1) == pytest.approx(0.1)
	assert formatNumber(2.4) == '2.4' and formatNumber(0.0) == '0' and formatNumber(None) == '—'
	assert formatValue(2.4, 'kW') == '2.4 kW' and formatValue(78, '%') == '78%'
	assert formatAge(20) == 'just now' and formatAge(1500) == '25 min ago' and formatAge(7200) == '2 h ago'
	assert dotPositions(3, 0.0) == pytest.approx([0.0, 1 / 3, 2 / 3])
	assert dotPositions(3, 0.1) == pytest.approx([0.1, 0.1 + 1 / 3, 0.1 + 2 / 3])
	assert dotPositions(0, 0.5) == []


def test_link_expressions_may_name_nodes():
	nodes = parseNodes(NODES)
	assert rewriteNodeNames('min(solar, house)', nodes) == 'min(test.solar.power, test.load.power)'
	assert rewriteNodeNames('test.solar.power + solar', nodes) == 'test.solar.power + test.solar.power'
	assert rewriteNodeNames('max(solar, ghost)', nodes) == 'max(test.solar.power, ghost)'
	with pytest.raises(FlowError):
		parseLinks([{'from': 'solar', 'to': 'house', 'amount': 'max(solar, ghost)'}], nodes)
	keyless = parseNodes([{'name': 'solar'}])
	with pytest.raises(FlowError):
		rewriteNodeNames('min(solar, 2)', keyless)
	links = parseLinks([{'from': 'solar', 'to': 'house', 'amount': 'min(solar, house)'}], nodes)
	assert links[0].amount == 'min(solar, house)'


def test_build_snapshot_reverses_signed_flows_and_checks_the_balance():
	nodes = parseNodes(NODES)
	positions = layoutPositions(nodes, 'hub')
	values = [4.2, -1.8, 2.4, 0.0]
	fills = [None, 0.78, None, None]
	amounts = [4.2, -1.8, 0.0]
	raws = [_kw(4.2), _kw(-1.8), _kw(2.4), _kw(0.0)]
	snap = buildSnapshot(nodes, positions, values, fills, parseLinks(LINKS, nodes), amounts, raws,
		hub=2, unit='kW', scaleMax=6.0, tolerance=0.3, loaded=True, reported=True)
	assert snap.loaded and not snap.placeholder and not snap.stale
	solar, battery, grid = snap.links
	assert (solar.source, solar.target) == (0, 2) and solar.magnitude == pytest.approx(4.2)
	assert solar.active and not solar.dashed and solar.share == pytest.approx(4.2 / 6)
	assert (battery.source, battery.target) == (2, 1)  # negative battery: house -> battery
	assert battery.magnitude == pytest.approx(1.8) and battery.active
	assert grid.magnitude == 0.0 and not grid.active and not grid.dashed
	assert snap.net == pytest.approx(2.4) and snap.balanceOff == pytest.approx(0.0)
	assert not snap.balanceWarn and snap.balanceTolerance == pytest.approx(0.3)
	assert snap.nodes[1].fill == pytest.approx(0.78)

	# The doctor: the house reads 3.4 kW but only 2.4 kW arrives.
	doctored = buildSnapshot(nodes, positions, [4.2, -1.8, 3.4, 0.0], fills, parseLinks(LINKS, nodes), amounts, raws,
		hub=2, unit='kW', scaleMax=6.0, tolerance=0.3, loaded=True, reported=True)
	assert doctored.net == pytest.approx(2.4)
	assert doctored.balanceOff == pytest.approx(-1.0)
	assert doctored.balanceWarn

	# Missing where it matters: the house has no value and the battery is hollow.
	missing = buildSnapshot(nodes, positions, [4.2, None, None, 0.0], fills, parseLinks(LINKS, nodes), [4.2, None, 0.0], raws,
		hub=2, unit='kW', scaleMax=6.0, tolerance=0.3, loaded=True, reported=True)
	assert missing.nodes[1].missing and missing.nodes[2].missing
	battery_link = missing.links[1]
	assert battery_link.dashed and not battery_link.active and battery_link.magnitude is None
	assert missing.links[0].dashed and not missing.links[0].active  # its endpoint (house) is missing
	assert missing.net is None

	empty = buildSnapshot(nodes, positions, [None] * 4, [None] * 4, parseLinks(LINKS, nodes), [None] * 3, [],
		hub=2, loaded=False, reported=False)
	assert empty.placeholder and not empty.loaded


# -- the item ----------------------------------------------------------------------------------

def test_item_reads_values_and_the_balance(dashboard, monkeypatch):
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, DAY)
	try:
		snap = item.snapshot()
		assert snap.unit == 'kW'
		assert [node.value for node in snap.nodes] == pytest.approx([4.2, -1.8, 2.4, 0.0])
		assert snap.nodes[1].fill == pytest.approx(0.78)
		assert snap.hub == 2 and snap.net == pytest.approx(2.4) and not snap.balanceWarn
		assert snap.links[1].source == 2 and snap.links[1].target == 1  # battery charging: house -> battery
		assert snap.links[2].magnitude == 0.0 and not snap.links[2].active

		image = _paint(item, width=520, height=360)
		assert _non_bg(image) > 200

		# Night: the battery discharges now and the flow reverses with the same magnitude.
		feeds['test.solar.power'].push(_kw(0.0))
		feeds['test.battery.power'].push(_kw(1.8))
		feeds['test.load.power'].push(_kw(1.8))
		snap = item.snapshot()
		assert snap.links[0].magnitude == pytest.approx(0.0) and not snap.links[0].active
		assert snap.links[1].source == 1 and snap.links[1].target == 2
		assert snap.links[1].magnitude == pytest.approx(1.8) and snap.links[1].active
		assert snap.net == pytest.approx(1.8) and not snap.balanceWarn
	finally:
		_done(dashboard, sandbox)


def test_warning_badge_and_doctored_balance(dashboard, monkeypatch):
	values = dict(DAY)
	values['test.load.power'] = _kw(3.4)
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values)
	try:
		snap = item.snapshot()
		assert snap.balanceWarn and snap.balanceOff == pytest.approx(-1.0)
		assert snap.balanceOff is not None and abs(snap.balanceOff) > snap.balanceTolerance
		image = _paint(item, width=520, height=360)
		assert _non_bg(image) > 200
	finally:
		_done(dashboard, sandbox)


def test_link_amount_expression_reads_node_names(dashboard, monkeypatch):
	nodes = [
		{'name': 'solar', 'key': 'test.solar.power', 'icon': 'kl:sun'},
		{'name': 'house', 'key': 'test.load.power', 'icon': 'kl:home', 'hub': True},
	]
	links = [{'from': 'solar', 'to': 'house', 'amount': 'min(solar, house)'}]
	values = {'test.solar.power': _kw(4.2), 'test.load.power': _kw(2.4)}
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values, nodes=nodes, links=links)
	try:
		assert item.snapshot().links[0].magnitude == pytest.approx(2.4)
		feeds['test.solar.power'].push(_kw(1.0))
		assert item.snapshot().links[0].magnitude == pytest.approx(1.0)
	finally:
		_done(dashboard, sandbox)


def test_sign_change_reverses_motion_without_a_jump(dashboard, monkeypatch):
	values = dict(DAY)
	values['test.battery.power'] = _kw(1.0)
	values['test.load.power'] = _kw(1.0)
	values['test.grid.power'] = _kw(0.0)
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values)
	try:
		feed = feeds['test.battery.power']
		# Drive the animation by hand across the sign change: phase must move continuously.
		monkeypatch.setattr(flow_item.time, 'monotonic', lambda: next(ticks))
		ticks = iter([0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1])
		item._lastMono = next(ticks)
		phases = []
		magnitudes = []
		directions = []
		for amount in (1.0, 0.5, 0.2, 0.0, -0.2, -0.5, -1.0):
			feed.push(_kw(amount))
			snap = item.snapshot()
			link = snap.links[1]
			magnitudes.append(link.magnitude)
			directions.append((link.source, link.target))
			before = item._phase[1]
			item._motionTick()
			after = item._phase[1]
			delta = (after - before + 0.5) % 1.0 - 0.5
			phases.append(delta)
		# No jump: every step is at most the capped speed times the tick's 0.1 s.
		limit = model.baseSpeed(False) * 0.1 + 1e-6
		assert all(abs(delta) <= limit for delta in phases)
		# Velocity passes through zero and then points the other way.
		assert phases[0] > 0 and phases[-1] < 0
		assert phases[3] == pytest.approx(0.0, abs=1e-9)
		# Direction flips only at zero, and magnitude shrinks continuously into it.
		assert directions[0] == directions[1] == directions[2] == (1, 2)
		assert directions[3] == (1, 2)  # zero has no direction change yet
		assert directions[4] == directions[5] == directions[6] == (2, 1)
		assert magnitudes[2] == pytest.approx(0.2) and magnitudes[4] == pytest.approx(0.2)
		assert magnitudes[3] == pytest.approx(0.0)

		# The stroke width is the same for +2 and -2 kW (only direction changes).
		item._motionTimer.stop()
		feed.push(_kw(2.0))
		plus = item._buildFrame(item.rect(), item.snapshot(), True)
		feed.push(_kw(-2.0))
		minus = item._buildFrame(item.rect(), item.snapshot(), True)
		assert plus.paths[1].length() == pytest.approx(minus.paths[1].length(), rel=1e-6)
		assert plus.widths[1] == pytest.approx(minus.widths[1])
		assert plus.paths[1].pointAtPercent(0.1).x() == pytest.approx(minus.paths[1].pointAtPercent(0.1).x())
	finally:
		_done(dashboard, sandbox)


def test_states_hollow_dashed_stale_zero_and_placeholder(dashboard, monkeypatch):
	# Missing node: the water node's key never reports, so it is hollow and its link dashed and still.
	values = dict(DAY)
	nodes = NODES + [{'name': 'water', 'key': 'test.water.power', 'icon': 'kl:droplet'}]
	links = LINKS + [{'from': 'water', 'to': 'house', 'signed': True}]
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values, nodes=nodes, links=links)
	try:
		snap = item.snapshot()
		assert snap.nodes[4].missing
		water_link = snap.links[3]
		assert water_link.dashed and not water_link.active and water_link.magnitude is None
		assert snap.links[1].active and not snap.links[1].dashed
		assert _non_bg(_paint(item, width=520, height=360)) > 200
	finally:
		_done(dashboard, sandbox)

	# Zero flow is a hairline with no dots; motion timer does not run.
	values = dict(DAY)
	values['test.solar.power'] = _kw(0.0)
	values['test.battery.power'] = _kw(0.0)
	values['test.grid.power'] = _kw(0.0)
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values)
	try:
		snap = item.snapshot()
		assert all(not link.active for link in snap.links)
		frame = item._buildFrame(item.rect(), snap, True)
		assert all(width == pytest.approx(frame.hairline) for width in frame.widths)
		item._updateMotion()
		assert not item._motionTimer.isActive()
	finally:
		_done(dashboard, sandbox)

	# Unknown: feeds report None -> hollow nodes, dashed links, but not a placeholder.
	values = {key: None for key in ('test.solar.power', 'test.battery.power', 'test.load.power', 'test.grid.power')}
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values)
	try:
		snap = item.snapshot()
		assert snap.reported and not snap.loaded and not snap.placeholder
		assert all(node.missing for node in snap.nodes)
		assert all(link.dashed for link in snap.links)
		assert _non_bg(_paint(item, width=420, height=280)) > 100
	finally:
		_done(dashboard, sandbox)

	# Never loaded: no feed has reported -> placeholder glyph.
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, {})
	try:
		snap = item.snapshot()
		assert snap.placeholder and not snap.loaded and not snap.reported
		image = _paint(item, width=420, height=280)
		assert _non_bg(image) > 5
	finally:
		_done(dashboard, sandbox)

	# Stale: all valued readings older than stale-after stop motion and dim values.
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, DAY)
	try:
		assert not item.snapshot().stale
		clock['now'] = clock['now'] + timedelta(minutes=20)
		item._refreshStale()
		snap = item.snapshot()
		assert snap.stale
		item._updateMotion()
		assert not item._motionTimer.isActive()
		item._motionTimer.start()  # pretend it was running before the data went quiet
		item._motionTick()
		assert not item._motionTimer.isActive()
		assert _non_bg(_paint(item, width=520, height=360)) > 200
	finally:
		_done(dashboard, sandbox)


def test_two_sizes_and_motion_modes(dashboard, monkeypatch):
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, DAY, detail='room')
	try:
		assert not item._upClose()
		snap = item.snapshot()
		frame = item._buildFrame(item.rect(), snap, False)
		room_image = _paint(item, width=420, height=300)
		assert _non_bg(room_image) > 150
		assert frame.valueSize == 0.0  # no value text up close
	finally:
		_done(dashboard, sandbox)

	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, DAY, detail='close')
	try:
		assert item._upClose()
		close_image = _paint(item, width=420, height=300)
		assert _bytes(close_image) != _bytes(room_image)
	finally:
		_done(dashboard, sandbox)

	# Motion: dots animate from one timer; none stops it; pulse paints without dots.
	for mode in ('dots', 'pulse', 'none'):
		sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, DAY, motion=mode)
		try:
			item._updateMotion()
			if mode == 'none':
				assert not item._motionTimer.isActive()
			else:
				assert item._motionTimer.isActive()
			image = _paint(item, width=420, height=300)
			assert _non_bg(image) > 150
		finally:
			_done(dashboard, sandbox)


def test_motion_stops_when_hidden_or_stale_or_low(dashboard, monkeypatch):
	values = dict(DAY)
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values, nodes=NODES[:3] + [NODES[3]], links=LINKS[:1])
	try:
		item._updateMotion()
		assert item._motionTimer.isActive()
		monkeypatch.setattr(flow_item.time, 'monotonic', lambda: 10.0)
		item._lastMono = 9.0
		start = item._phase[0]
		item._motionTick()
		assert item._phase[0] != start  # a tick advances the dots
		item.setVisible(False)
		item._updateMotion()
		assert not item._motionTimer.isActive()
		item.setVisible(True)
		item._updateMotion()
		assert item._motionTimer.isActive()
	finally:
		_done(dashboard, sandbox)

	# Under the threshold: a 0.01 kW flow on a 6 kW scale draws no motion.
	values = dict(DAY)
	values['test.solar.power'] = _kw(0.01)
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values, links=LINKS[:1])
	try:
		snap = item.snapshot()
		assert not snap.links[0].active and snap.links[0].magnitude > 0
		item._updateMotion()
		assert not item._motionTimer.isActive()
	finally:
		_done(dashboard, sandbox)


def test_bound_node_colour_and_custom_layout_render(dashboard, monkeypatch):
	nodes = [
		{'name': 'solar', 'key': 'test.solar.power', 'icon': 'kl:sun', 'x': '25%', 'y': '20%',
		 'color': {'scale': '$load', 'of': 'test.solar.power'}},
		{'name': 'house', 'key': 'test.load.power', 'icon': 'kl:home', 'hub': True, 'x': '65%', 'y': '70%'},
	]
	links = [{'from': 'solar', 'to': 'house'}]
	values = {'test.solar.power': _kw(4.2), 'test.load.power': _kw(2.4)}
	sandbox, item, feeds, clock = _flow(dashboard, monkeypatch, values, nodes=nodes, links=links, layout='custom')
	try:
		snap = item.snapshot()
		assert snap.nodes[0].cx == pytest.approx(0.25) and snap.nodes[0].cy == pytest.approx(0.2)
		assert _non_bg(_paint(item, width=420, height=300)) > 100
	finally:
		_done(dashboard, sandbox)


# -- the scenario and board --------------------------------------------------------------------

def test_the_scenario_and_board_agree():
	from LevityDash.lib.plugins.builtin.Fixture import loadScenario
	scenario = loadScenario('flow')
	keys = scenario['keys']
	for prefix in ('day', 'night', 'export', 'doctored'):
		assert {f'{prefix}.solar.power', f'{prefix}.battery.power', f'{prefix}.load.power',
		        f'{prefix}.grid.power', f'{prefix}.battery.level'} <= set(keys)
	# Sunny: solar + battery + grid flows into the house add up.
	day = keys
	assert day['day.solar.power']['value'] + day['day.battery.power']['value'] + day['day.grid.power']['value'] == pytest.approx(day['day.load.power']['value'])
	# Night discharge: battery is positive (towards the house), solar and grid are zero.
	assert day['night.battery.power']['value'] > 0 and day['night.load.power']['value'] == pytest.approx(day['night.battery.power']['value'])
	# Export: grid is negative (away from the house).
	assert day['export.grid.power']['value'] < 0
	assert day['export.solar.power']['value'] + day['export.battery.power']['value'] + day['export.grid.power']['value'] == pytest.approx(day['export.load.power']['value'])
	# Doctored: the flows add to 2.4 while the house says 3.4.
	flows = day['doctored.solar.power']['value'] + day['doctored.battery.power']['value'] + day['doctored.grid.power']['value']
	assert flows == pytest.approx(2.4) and day['doctored.load.power']['value'] == pytest.approx(3.4)

	board = yaml.safe_load(Path('docs/design-references/flow.levity').read_text())
	items = board['items']
	assert all(item['type'] == 'flow' for item in items)
	names = {item['name'] for item in items}
	assert {'flow-day-close', 'flow-day-room', 'flow-night-close', 'flow-night-room',
	        'flow-export-close', 'flow-export-room', 'flow-doctored'} <= names
	details = {item.get('detail') for item in items}
	assert 'close' in details and 'room' in details
	layouts = {item.get('layout') for item in items}
	assert {'hub', 'row', 'custom'} <= layouts
	# Every node key in the board is in the scenario, except the deliberately missing water node.
	for item in items:
		for node in item['nodes']:
			if node['name'] == 'water':
				assert node['key'] not in keys
			else:
				assert node['key'] in keys, node['key']
			if 'fill' in node:
				assert node['fill'] in keys
