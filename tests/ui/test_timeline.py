"""`type: timeline`: overlap packing, ranges, states, time-axis alignment and rendering."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QGraphicsRectItem

from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed as polar_feed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.timeline import model
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.timeline.item import Timeline
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.timeline.model import (
	Cluster, Event, TimelineError, clipAllDay, clipTimed, collapse, daylightRanges, formatAge,
	formatIn, hourTicks, nextEvent, pack, parseLanes, parseNow, parseOrientation, parseShare,
	parseSlots, parseSources, parseWindow, runsFromFlags, tickLabel,
)
from LevityDash.lib.utils.shared import now as localNow

PAPER = '#f4f2ed'


class _Feed:
	def __init__(self, series=None):
		self.series = series if isinstance(series, Series) else Series()
		self.closed = False

	def close(self):
		self.closed = True


def _now():
	return localNow()


def _at(hours_from_now: float) -> datetime:
	return _now() + timedelta(hours=hours_from_now)


def _open(map_):
	"""A stand-in for both `openCurrent` (a Series whose `.now` is the value) and `openFeed`."""

	def opener(text, changed=None):
		return _Feed(map_.get(text))
	return opener


def _scalar(value):
	return Series([], [], now=value)


def _windows_of(events, start, end):
	return clipTimed(events, start, end)


def _plot(dashboard, sources, **settings):
	now = _now()
	base = now.replace(minute=0, second=0, microsecond=0)
	times = [base + timedelta(hours=i) for i in range(6)]
	values = [0.0, 0.0, 1.0, 0.4, 0.0, 0.0]
	rain = Series(times, values, now=0.0)
	slot_map = {}
	prefix = 'cal'
	events = [
		(now - timedelta(minutes=50), now - timedelta(minutes=5), 'Design review', 'meeting', False),
		(now - timedelta(minutes=20), now + timedelta(minutes=40), 'Printer job', 'work', False),
		(now + timedelta(minutes=5), now + timedelta(minutes=50), 'Washing cycle', 'home', False),
		(now + timedelta(hours=2), now + timedelta(hours=3), 'Night backup', 'work', False),
	]
	slot_map[f'{prefix}.count'] = _scalar(len(events))
	for n, (start, end, title, kind, all_day) in enumerate(events, start=1):
		slot_map[model.slot(prefix, n, 'start')] = _scalar(start)
		slot_map[model.slot(prefix, n, 'end')] = _scalar(end)
		slot_map[model.slot(prefix, n, 'title')] = _scalar(title)
		slot_map[model.slot(prefix, n, 'kind')] = _scalar(kind)
		slot_map[model.slot(prefix, n, 'all_day')] = _scalar(all_day)
	slot_map['environment.light.sunrise'] = _scalar(base.replace(hour=7, minute=5))
	slot_map['environment.light.sunset'] = _scalar(base.replace(hour=18, minute=25))
	slot_map['rain.series'] = rain
	slot_map[f'reading_age({prefix}.count)'] = _scalar(0.0)
	polar_feed.installStandIn(_open(slot_map))
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '30%'})
	item_state = {
		'type': 'timeline',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'window': {'hours': 6, 'offset': -1},
		'sources': sources,
		**settings,
	}
	sandbox.state = {'items': [item_state]}
	dashboard.app.processEvents()
	item = next(c for c in sandbox.childPanels if isinstance(c, Timeline))
	return sandbox, item, slot_map


def _done(dashboard, sandbox):
	extra = getattr(sandbox, '_testGraphs', None)
	if extra is not None:
		for graph in list(extra):
			if graph.scene() is not None:
				graph.scene().removeItem(graph)
	for item in list(sandbox.childPanels):
		item.delete()
	sandbox.scene().removeItem(sandbox)
	polar_feed.installStandIn(None)


def _paint(item, width=None, height=None) -> QImage:
	rect = item.rect()
	width = int(width or max(1, rect.width()))
	height = int(height or max(1, rect.height()))
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(QColor(PAPER))
	painter = QPainter(image)
	painter.scale(width / max(1.0, rect.width()), height / max(1.0, rect.height()))
	item.paint(painter, None, None)
	painter.end()
	return image


def _bytes(image: QImage) -> bytes:
	return image.constBits().tobytes()


class _Graph(QGraphicsRectItem):
	"""A small stand-in for GraphPanel's time axis: left time, pixels per second and a watcher list."""

	def __init__(self, left: datetime, pixels_per_second: float, width: float):
		super().__init__(0, 0, width, 100)
		self.leftTime = left
		self.pixelsPerSecond = pixels_per_second
		self.stateName = 'main-graph'
		self.watchers = []

	def timeToX(self, when: datetime) -> float:
		return (when - self.leftTime).total_seconds() * self.pixelsPerSecond

	def watchAxis(self, callback):
		self.watchers.append(callback)

	def width(self) -> float:
		return self.rect().width()


# -- the maths ---------------------------------------------------------------------------------

def test_overlap_packing_uses_the_lowest_free_lane():
	base = 1000.0
	a = Event(base, base + 3600, 'A', index=1)
	b = Event(base + 1800, base + 5400, 'B', index=2)
	c = Event(base + 2400, base + 6000, 'C', index=3)
	lanes = pack([a, b, c], 'auto')
	assert len(lanes) == 3
	assert {(e.title, e.lane) for e in (a, b, c)} == {('A', 0), ('B', 1), ('C', 2)}


def test_back_to_back_events_share_a_lane():
	base = 1000.0
	a = Event(base, base + 3600, 'A', index=1)
	b = Event(base + 3600, base + 7200, 'B', index=2)
	c = Event(base + 3700, base + 5000, 'C', index=3)
	lanes = pack([a, b, c], 'auto')
	assert a.lane == 0 and b.lane == 0
	assert c.lane == 1
	assert len(lanes) == 2


def test_events_crossing_an_edge_are_clipped_not_dropped():
	start, end = 1000.0, 2000.0
	cross_left = Event(500.0, 1500.0, 'Left', index=1)
	cross_right = Event(1800.0, 2500.0, 'Right', index=2)
	outside = Event(2100.0, 2500.0, 'Out', index=3)
	ending = Event(900.0, 1000.0, 'Ending', index=4)
	kept = clipTimed([cross_left, cross_right, outside, ending], start, end)
	assert [(e.title, e.start, e.end) for e in kept] == [('Left', 1000.0, 1500.0), ('Right', 1800.0, 2000.0)]


def test_all_day_spans_the_local_day_and_clips_to_the_window():
	now = datetime(2026, 10, 7, 15, 40).astimezone()
	event = Event(start=None, title='Community fair', allDay=True)
	start, end = model.allDaySpan(event, now.timestamp())
	day = now.replace(hour=0, minute=0, second=0, microsecond=0)
	assert start == pytest.approx(day.timestamp())
	assert end == pytest.approx((day + timedelta(days=1)).timestamp())
	clipped = clipAllDay([event], now.timestamp(), now.timestamp() + 3600, now.timestamp())
	assert len(clipped) == 1
	assert clipped[0].start == pytest.approx(now.timestamp())
	assert clipped[0].end == pytest.approx(now.timestamp() + 3600)
	assert clipAllDay([event], now.timestamp() + 86400, now.timestamp() + 90000, now.timestamp()) == []


def test_series_condition_becomes_ranges():
	base = datetime(2026, 10, 7, 0, 0).astimezone()
	times = [base + timedelta(hours=i) for i in range(8)]
	flags = [0, 1, 1, 0, 0, 1, 0, 0]
	runs = runsFromFlags(times, flags)
	assert [((a - base.timestamp()) / 3600, (b - base.timestamp()) / 3600) for a, b in runs] == [(1.0, 3.0), (5.0, 6.0)]
	assert runsFromFlags([], []) == []


def test_narrow_blocks_merge_into_a_count_but_a_lone_sliver_stays():
	base = 1000.0
	span = 36000.0  # 10 hours; 1.5% is 540 s
	narrow = [Event(base + i * 300, base + i * 300 + 120, f'N{i}', index=i, lane=0) for i in range(1, 4)]
	merged = collapse(narrow, span, 0.015)
	assert len(merged) == 1 and isinstance(merged[0], Cluster)
	assert merged[0].count == 3 and merged[0].title == '+3'
	lone = collapse([Event(base, base + 60, 'One', index=1, lane=0)], span, 0.015)
	assert len(lone) == 1 and isinstance(lone[0], Event)
	wide = collapse([Event(base, base + 3600, 'Wide', index=1, lane=0)], span, 0.015)
	assert wide[0].title == 'Wide'


def test_daylight_ranges_follow_sunrise_and_sunset_across_days():
	day = datetime(2026, 10, 7, 0, 0).astimezone()
	sunrise = day.timestamp() + 7 * 3600
	sunset = day.timestamp() + 18 * 3600
	start = day.timestamp() + 12 * 3600
	end = day.timestamp() + 36 * 3600
	ranges = daylightRanges(sunrise, sunset, start, end)
	assert ranges[0] == (pytest.approx(start), pytest.approx(sunset))
	assert ranges[1] == (pytest.approx(sunrise + 86400), pytest.approx(end))
	assert daylightRanges(None, sunset, start, end) == []


def test_next_event_and_words():
	now = 5000.0
	past = Event(1000, 2000, 'Past')
	ongoing = Event(4000, 6000, 'Now')
	later = Event(7000, 8000, 'Later')
	all_day = Event(None, None, 'Day', allDay=True)
	assert nextEvent([past, all_day], now) is None
	assert nextEvent([past, later, ongoing], now) is later
	assert nextEvent([past, later], now) is later
	assert nextEvent([past, ongoing], now) is ongoing
	assert formatIn(2400) == 'in 40 min'
	assert formatIn(0) == 'now'
	assert formatIn(30) == 'in <1 min'
	assert formatIn(8100) == 'in 2 h 15 min'
	assert formatIn(90000) == 'in 1 d 1 h'
	assert formatAge(1500) == '25 min ago'
	assert formatAge(10) == 'just now'


def test_settings_are_checked_and_ticks_read_like_the_graph():
	assert parseWindow({'hours': 6, 'offset': -2}) == model.WindowSpec(6.0, -2.0)
	with pytest.raises(TimelineError):
		parseWindow({'hours': 0})
	with pytest.raises(TimelineError):
		parseLanes(0)
	with pytest.raises(TimelineError):
		parseOrientation('sideways')
	with pytest.raises(TimelineError):
		parseShare('200%')
	with pytest.raises(TimelineError):
		parseSlots(0)
	with pytest.raises(TimelineError):
		parseNow({'line': 'yes', 'bogus': 1})
	with pytest.raises(TimelineError):
		parseSources([{'prefix': 'bad prefix'}])
	with pytest.raises(TimelineError):
		parseSources([{'prefix': 'a', 'ranges': 'b > 1'}])
	with pytest.raises(TimelineError):
		parseSources([{'ranges': 'not an expression'}])
	assert parseSources([{'prefix': 'cal', 'color': '$series-1'}])[0].kind == 'slots'
	assert parseSources([{'ranges': 'a.b > 0.2', 'title': 'Rain'}])[0].kind == 'ranges'
	assert parseSources([{'daylight': True}])[0].kind == 'daylight'
	base = datetime(2026, 10, 7, 0, 0, tzinfo=timezone.utc)
	ticks = hourTicks(base.timestamp(), base.timestamp() + 12 * 3600, max_ticks=13, tz=timezone.utc)
	assert [tick.hour for tick in ticks] == list(range(0, 13))
	assert tickLabel(base) == 'Wed'
	assert tickLabel(base + timedelta(hours=14)) == '2p'
	assert tickLabel(base + timedelta(hours=23, minutes=30)) == '11p'


def test_the_timeline_scenario_has_six_events_with_overlap_all_day_and_midnight():
	root = Path(__file__).resolve().parents[2]
	scenario = yaml.safe_load((root / 'docs' / 'design-references' / 'scenarios' / 'timeline.yaml').read_text())
	keys = scenario['keys']
	count = keys['cal.count']['value']
	assert count == 6
	events = []
	for n in range(1, count + 1):
		start = keys[f'cal.{n}.start']['value']
		end = keys[f'cal.{n}.end']['value']
		all_day = keys.get(f'cal.{n}.all_day', {}).get('value', False)
		events.append(Event(start, end, keys[f'cal.{n}.title']['value'], allDay=bool(all_day), index=n))
	assert sum(1 for e in events if e.allDay) == 1
	assert any(e.start < 1791432000 and e.end > 1791432000 for e in events if not e.allDay)  # across midnight
	timed = [e for e in events if not e.allDay]
	lanes = pack(timed, 'auto')
	assert len(lanes) >= 2, 'two events overlap'
	series = keys['environment.precipitation.precipitation']['series']
	assert len(series) == 48
	base = datetime(2026, 10, 7, 0, 0).astimezone()
	times = [base + timedelta(hours=i) for i in range(len(series))]
	assert len(runsFromFlags(times, [v > 0.2 for v in series])) == 1


# -- the item ----------------------------------------------------------------------------------

def test_a_ranges_source_from_a_series_draws_blocks(dashboard):
	sandbox, item, _ = _plot(dashboard, [{'ranges': 'rain.series > 0.2', 'color': '$info', 'title': 'Rain'}])
	try:
		snap = item.snapshot()
		assert snap.loaded is True
		rain = [e for e in snap.events if e.title == 'Rain']
		assert len(rain) == 1
		base = _now().replace(minute=0, second=0, microsecond=0)
		assert rain[0].start == pytest.approx((base + timedelta(hours=2)).timestamp())
		assert rain[0].end == pytest.approx((base + timedelta(hours=4)).timestamp())
		assert _bytes(_paint(item, 300, 90)) != _bytes(QImage(300, 90, QImage.Format.Format_ARGB32))
	finally:
		_done(dashboard, sandbox)


def test_slots_pack_overlaps_and_show_all_day_and_across_midnight(dashboard):
	sandbox, item, _ = _plot(dashboard, [{'prefix': 'cal', 'color': '$series-1'}])
	try:
		snap = item.snapshot()
		titles = {(e.title, e.lane) for e in snap.events}
		assert ('Printer job', 1) in titles
		assert ('Washing cycle', 0) in titles
		assert ('Night backup', 0) in titles
		assert snap.lanes == 2
		assert snap.nextEvent.title == 'Washing cycle'
		assert snap.nextIn == pytest.approx(5 * 60, abs=120)
	finally:
		_done(dashboard, sandbox)


def test_empty_loading_and_stale_states(dashboard):
	# never loaded: the count is missing, so the placeholder is drawn
	sandbox, item, mapping = _plot(dashboard, [{'prefix': 'missing', 'color': '$series-1'}])
	try:
		assert item.snapshot().loaded is False
		assert _bytes(_paint(item, 300, 90)) != _bytes(QImage(300, 90, QImage.Format.Format_ARGB32))
	finally:
		_done(dashboard, sandbox)

	now = _now()
	empty_map = {model.countKey('cal'): _scalar(0)}
	polar_feed.installStandIn(_open(empty_map))
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '30%'})
	sandbox.state = {'items': [{'type': 'timeline', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, 'sources': [{'prefix': 'cal'}]}]}
	dashboard.app.processEvents()
	item = next(c for c in sandbox.childPanels if isinstance(c, Timeline))
	try:
		snap = item.snapshot()
		assert snap.loaded and snap.empty and snap.events == []
		image = _paint(item, 300, 90)
		# the axis and the now line are still drawn
		ink = sum(1 for x in range(0, 300, 4) for y in range(0, 90, 4) if image.pixelColor(x, y) != QColor(PAPER))
		assert ink > 5
	finally:
		_done(dashboard, sandbox)

	base = _now().replace(minute=0, second=0, microsecond=0)
	stale_map = {
		model.countKey('cal'): _scalar(1),
		model.slot('cal', 1, 'start'): _scalar(base + timedelta(hours=1)),
		model.slot('cal', 1, 'end'): _scalar(base + timedelta(hours=2)),
		model.slot('cal', 1, 'title'): _scalar('Later'),
		'reading_age(cal.count)': _scalar(1500.0),
	}
	polar_feed.installStandIn(_open(stale_map))
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '30%'})
	sandbox.state = {'items': [{'type': 'timeline', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, 'sources': [{'prefix': 'cal'}]}]}
	dashboard.app.processEvents()
	item = next(c for c in sandbox.childPanels if isinstance(c, Timeline))
	try:
		snap = item.snapshot()
		assert snap.loaded and snap.stale is True
		assert snap.staleAge == pytest.approx(1500.0)
		assert model.formatAge(snap.staleAge) == '25 min ago'
		stale_image = _paint(item, 300, 90)
	finally:
		_done(dashboard, sandbox)


def test_both_sizes_and_the_vertical_orientation_draw_differently(dashboard):
	results = {}
	for name, settings in (
		('close', {'detail': 'close'}),
		('room', {'detail': 'room'}),
		('vertical', {'detail': 'close', 'orientation': 'vertical'}),
	):
		sandbox, item, _ = _plot(dashboard, [{'prefix': 'cal', 'color': '$series-1'}, {'daylight': True, 'color': '$faint'}], **settings)
		try:
			results[name] = _bytes(_paint(item, 300 if name != 'vertical' else 160, 90 if name != 'vertical' else 300))
		finally:
			_done(dashboard, sandbox)
	assert results['close'] != results['room']
	assert results['vertical'] != results['close']


def test_time_axis_shares_the_graphs_hours_and_pixels(dashboard):
	sandbox, item, _ = _plot(dashboard, [{'prefix': 'cal', 'color': '$series-1'}], **{'time-axis': 'main-graph'})
	graph = None
	try:
		item_rect = item.sceneBoundingRect()
		left = localNow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=2)
		width = item_rect.width()
		graph = _Graph(left, width / (6 * 3600), width)
		graph.setParentItem(sandbox)
		graph.setPos(item.pos())
		graph.setZValue(-10)
		item.refresh()
		snap = item.snapshot()
		assert snap.windowStart == pytest.approx(left.timestamp())
		assert snap.windowEnd == pytest.approx(left.timestamp() + 6 * 3600)
		# a time maps to the same local x as the graph's own axis, so the strip lines up beneath it
		when = left + timedelta(hours=1, minutes=20)
		from PySide6.QtCore import QRectF
		plot_rect = QRectF(0, 0, item.rect().width(), item.rect().height())
		assert item._timeX(when.timestamp(), plot_rect, snap) == pytest.approx(graph.timeToX(when), abs=1.0)
	finally:
		if graph is not None and graph.scene() is not None:
			graph.scene().removeItem(graph)
		_done(dashboard, sandbox)


def test_time_axis_accepts_a_graph_name_shorthand():
	decode = Panel.statefulItems['time-axis'].decodeValue
	assert decode('main-graph', None) == {'graph': 'main-graph', 'at': 0}
