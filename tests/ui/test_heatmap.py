"""`type: heatmap`: day grids, daily/hourly aggregates, states, both sizes, the scenario and the history store."""
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import history
from LevityDash.lib.plugins import history as plugin_history
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.heatmap import item as heatmap_item, model
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.heatmap.item import Heatmap
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.heatmap.model import (
	HeatmapError, aggregateByDay, calendarGrid, formatDays, formatValue, hourGrid, monthLabels, parseDays,
	parseEmpty, parseLayout, parseScale, parseToday, parseValue, parseWeekStart, streaks, streaksFromDates,
	weekdayIndex, weekdayLetters, windowStart,
)
from LevityDash.lib.utils import shared

NY = ZoneInfo('America/New_York')
PAPER = '#f4f2ed'


@pytest.fixture(autouse=True)
def _clean_theme():
	theme.reset()
	yield
	theme.reset()


class _Live:
	def __init__(self):
		self.callbacks = []
		self.closed = False

	def push(self, value):
		for callback in list(self.callbacks):
			callback(value)

	def close(self):
		self.closed = True


def _future(value):
	future = Future()
	future.set_result(value)
	return future


def _at(year, month, day, hour=0, minute=0, zone=NY):
	return datetime(year, month, day, hour, minute, tzinfo=zone)


def _rows(values, end: datetime, zone=NY):
	"""Daily `(bucket start, value)` rows ending on `end`'s day; the last value is today, None is missing."""
	out = []
	count = len(values)
	for index, value in enumerate(values):
		if value is None:
			continue
		day = end.date() - timedelta(days=count - 1 - index)
		out.append((_at(day.year, day.month, day.day, zone=zone), value))
	return out


def _heatmap(dashboard, monkeypatch, rows=(), *, at=None, live=None, query=None, **settings):
	at = at or _at(2026, 10, 7, 15, 40)
	monkeypatch.setattr(shared, 'now', lambda: at)
	monkeypatch.setattr(Heatmap, '_zone', lambda self: NY)
	monkeypatch.setattr(heatmap_item, 'aggregateInBackground', query if query is not None else (lambda *args, **kwargs: _future(list(rows))))
	feed = _Live()
	monkeypatch.setattr(heatmap_item, 'openCurrent', lambda key, callback: (feed.callbacks.append(callback) or feed))
	if live is not None:
		pass
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '40%'})
	state = {
		'type': 'heatmap', 'name': 'heat', 'key': 'garden.watered',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		**settings,
	}
	sandbox.state = {'items': [state]}
	dashboard.app.processEvents()
	pump(dashboard.app, 0.2)
	item = next(c for c in sandbox.childPanels if isinstance(c, Heatmap))
	if live is not None:
		feed.push(live)
	item._snap = None
	return sandbox, item, feed, at


def pump(app, seconds):
	import time
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		app.processEvents()
		time.sleep(0.005)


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


def _distance_to_bg(colour: QColor, bg=PAPER) -> float:
	background = QColor(bg)
	return abs(colour.red() - background.red()) + abs(colour.green() - background.green()) + abs(colour.blue() - background.blue())


# -- the maths ---------------------------------------------------------------------------------


def test_parse_heatmap_settings():
	assert parseDays(180) == 180
	assert parseDays('30') == 30
	with pytest.raises(HeatmapError):
		parseDays(0)
	with pytest.raises(HeatmapError):
		parseDays(True)
	assert parseValue('AVERAGE') == 'avg'
	assert parseValue(None) == 'max'
	with pytest.raises(HeatmapError, match='sum'):
		parseValue('mode')
	assert parseLayout('hour_by_day') == 'hour-by-day'
	assert parseLayout(None) == 'calendar'
	with pytest.raises(HeatmapError):
		parseLayout('weeks')
	assert parseWeekStart('sunday') == 6 and parseWeekStart('Monday') == 0
	with pytest.raises(HeatmapError):
		parseWeekStart('funday')
	assert parseToday('outline') is True and parseToday('none') is False and parseToday(False) is False
	assert parseEmpty(None) == 'hollow' and parseEmpty('blank') == 'blank'
	with pytest.raises(HeatmapError):
		parseEmpty('dots')
	assert parseScale('comfort') == 'comfort'
	assert parseScale(None) == '$series-1'
	assert parseScale({'0': '#000', '1': '#fff'}) == {'0': '#000', '1': '#fff'}
	with pytest.raises(HeatmapError):
		parseScale(42)


def test_calendar_weeks_align_to_week_start_and_place_days():
	# 2026-10-07 is a Wednesday.
	today = datetime(2026, 10, 7).date()
	grid = calendarGrid([], today, 14, NY, 0)
	assert grid.start == datetime(2026, 9, 24).date()
	assert grid.firstColumnOffset == weekdayIndex(grid.start, 0) == 3  # Thursday
	assert (grid.position(today)) == (2, 2)  # third column, Wednesday row (Monday-first)
	sunday = calendarGrid([], today, 14, NY, 6)
	assert sunday.firstColumnOffset == 4  # Thursday is row 5 when weeks start on Sunday
	assert sunday.position(today) == (2, 3)  # Wednesday is row 3 (Sun=0, Wed=3)
	assert weekdayLetters(0) == ['M', 'T', 'W', 'T', 'F', 'S', 'S']
	assert weekdayLetters(6) == ['S', 'M', 'T', 'W', 'T', 'F', 'S']


def test_a_key_with_fewer_days_than_asked_draws_only_the_days_it_has():
	today = datetime(2026, 10, 7).date()
	rows = _rows([1, 0, 2, 3, 4], _at(2026, 10, 7, 12))
	grid = calendarGrid(rows, today, 30, NY, 0)
	assert len(grid.cells) == 5
	assert grid.start == datetime(2026, 10, 3).date()
	assert grid.end == today
	assert [cell.value for cell in grid.cells] == [1, 0, 2, 3, 4]


def test_missing_and_zero_are_different_cells_and_streak_breaks_on_missing():
	today = datetime(2026, 10, 7).date()
	rows = [
		(_at(2026, 10, 3, 0), 1.0),
		(_at(2026, 10, 4, 0), 0.0),  # a zero day has data
		(_at(2026, 10, 6, 0), 2.0),
		(_at(2026, 10, 7, 0), 1.0),
	]
	grid = calendarGrid(rows, today, 5, NY, 0)
	assert [cell.day for cell in grid.cells] == [datetime(2026, 10, day).date() for day in (3, 4, 5, 6, 7)]
	by_day = {cell.day.day: cell for cell in grid.cells}
	assert by_day[4].value == 0.0 and by_day[4].present
	assert by_day[5].value is None and not by_day[5].present
	assert streaks(grid) == (2, 2)  # today and yesterday; the 5th breaks the run
	assert streaksFromDates([datetime(2026, 10, 5).date(), datetime(2026, 10, 6).date()], today) == (0, 2)


def test_longest_streak_spans_the_whole_date_list():
	today = datetime(2026, 10, 7).date()
	dates = [today - timedelta(days=day) for day in (0, 1, 2, 5, 6, 7, 8, 9, 20)]
	current, longest = streaksFromDates(dates, today)
	assert (current, longest) == (3, 5)


def test_month_labels_mark_the_first_column_of_each_month_and_are_thinned():
	today = datetime(2026, 10, 7).date()
	grid = calendarGrid([], today, 365, NY, 0)
	labels = monthLabels(grid)
	assert labels[0][1] == 'Oct'  # October 2025, the start of the range
	assert all(label != '' for _, label in labels)
	months = [label for _, label in labels]
	assert 'Nov' in months and 'Jan' in months and 'Oct' in months
	assert len(labels) >= 10 and len(labels) <= 13
	columns = [column for column, _ in labels]
	assert all(b - a >= 3 for a, b in zip(columns, columns[1:]))


def test_dst_days_bucket_into_two_distinct_local_days():
	# America/New_York: 2026-11-01 is 25 hours and 2026-03-08 is 23 hours.
	for day, value in ((datetime(2026, 11, 1).date(), 3.0), (datetime(2026, 11, 2).date(), 5.0), (datetime(2026, 3, 8).date(), 7.0)):
		moment = _at(day.year, day.month, day.day, 0)
		assert aggregateByDay([(moment, value)], NY)[day] == (value, value)
	grid = calendarGrid([(_at(2026, 11, 1, 0), 3.0), (_at(2026, 11, 2, 0), 5.0)], datetime(2026, 11, 2).date(), 3, NY, 6)
	assert [(cell.day.day, cell.value) for cell in grid.cells] == [(1, 3.0), (2, 5.0)]
	window = windowStart(datetime(2026, 11, 1).date(), 1, NY)
	assert window.hour == 0 and window.utcoffset().total_seconds() == -4 * 3600  # still EDT at midnight before the change


def test_hour_grid_averages_weekday_hours_and_respects_week_start():
	# Monday 2026-10-05 08:00 and the next Monday 2026-10-12 08:00 average to 5; a Tuesday 08:00 is its own row.
	rows = [
		(_at(2026, 10, 5, 8), 2.0),
		(_at(2026, 10, 12, 8), 8.0),
		(_at(2026, 10, 6, 8), 4.0),
		(_at(2026, 10, 5, 8), 100.0),
	]
	grid = hourGrid(rows, 0, NY)
	assert grid.values[0][8] == pytest.approx((2.0 + 8.0 + 100.0) / 3)  # Monday row
	assert grid.values[1][8] == pytest.approx(4.0)  # Tuesday row
	assert grid.values[0][9] is None
	assert weekdayIndex(datetime(2026, 10, 5).date(), 6) == 1  # Monday is second row on a Sunday-first grid
	assert len(grid.presentDays) == 3


def test_a_colour_ramp_runs_dark_to_bright_and_comfort_resolves_measurement_units():
	from LevityDash.lib.ui.colors import Gradient
	import unitcorn as wu
	ramp = heatmap_item._Scale.ramp('$series-3')
	low = ramp.colour(None, 0.0, 0.0, 10.0)
	high = ramp.colour(None, 10.0, 0.0, 10.0)
	def luma(colour):
		return 0.2126 * colour.redF() + 0.7152 * colour.greenF() + 0.0722 * colour.blueF()
	assert luma(low) < luma(high), 'a higher value is brighter'
	assert low != high
	comfort = heatmap_item._Scale.fromGradient(Gradient.decode('$temperature'))
	celsius = wu.temperature.Celsius(16)
	fahrenheit = wu.temperature.Fahrenheit(60.8)
	assert comfort.colour(celsius, 16.0, 0, 1).name() == comfort.colour(fahrenheit, 60.8, 0, 1).name()


def test_formatting_values_and_days():
	assert formatDays(1) == '1 day' and formatDays(12) == '12 days'
	assert formatValue(3.0, 3) == '3'
	assert formatValue(None, None) == '—'
	import unitcorn as wu
	temp = wu.temperature.Fahrenheit(53.6)
	assert formatValue(temp, 53.6) == '53.6°'
	inches = wu.Length.Inch(0.4)
	assert 'in' in formatValue(inches, 0.4)


# -- the item and its states -------------------------------------------------------------------


def test_the_item_reads_daily_history_and_draws_both_sizes(dashboard, monkeypatch):
	at = _at(2026, 10, 7, 15, 40)
	values = [1, 1, 0, 1, 1, None, 1, 2, 0, 1, 1, 1, 1]  # 13 days ending today
	rows = _rows(values, at)
	sandbox, item, _feed, _ = _heatmap(dashboard, monkeypatch, rows, at=at, live=1, days=13, detail='close')
	try:
		snap = item.snapshot()
		assert snap.loaded and not snap.collecting
		assert snap.calendar.end == at.date()
		assert len(snap.calendar.cells) == 13
		assert snap.todayNumber == 1  # the live reading
		assert snap.current == 7
		assert snap.longest == 7
		assert item._upClose()
		close_image = _paint(item)
		assert _non_bg(close_image) > 100

		# A new live reading updates today's value without another history query.
		_feed.push(2)
		assert item.snapshot().todayNumber == 2

		item.detailMode = 'room'
		assert not item._upClose()
		room_image = _paint(item)
		assert _non_bg(room_image) > 50
		assert _bytes(room_image) != _bytes(close_image)
	finally:
		_done(dashboard, sandbox)


def test_a_day_with_no_data_is_hollow_and_a_zero_day_is_filled(dashboard, monkeypatch):
	at = _at(2026, 10, 7, 15, 40)
	# 4 days: 4th present, 5th missing, 6th zero, 7th one
	rows = [(_at(2026, 10, 4, 0), 1.0), (_at(2026, 10, 6, 0), 0.0), (_at(2026, 10, 7, 0), 1.0)]
	sandbox, item, _feed, _ = _heatmap(dashboard, monkeypatch, rows, at=at, live=1, days=4, detail='close')
	try:
		snap = item.snapshot()
		grid = snap.calendar
		assert grid.position(datetime(2026, 10, 5).date()) is not None
		missing = grid.cellAt(datetime(2026, 10, 5).date())
		zero = grid.cellAt(datetime(2026, 10, 6).date())
		assert not missing.present and zero.present and zero.value == 0.0
		image = _paint(item, width=400, height=200)
		frame = item._frame(item.rect(), grid.columns, grid.rows, True)
		# sample the centre of each cell in the 400x200 painted image
		def centre(cell):
			column, row = grid.position(cell.day)
			box = item._cellRect(frame, column, row)
			x = int(box.center().x() * 400 / item.rect().width())
			y = int(box.center().y() * 200 / item.rect().height())
			return image.pixelColor(x, y)
		assert _distance_to_bg(centre(missing)) < 5, 'a missing day stays hollow'
		assert _distance_to_bg(centre(zero)) > 5, 'a zero day is filled with the lowest colour'
	finally:
		_done(dashboard, sandbox)


def test_today_is_dimmed_while_in_progress_and_when_stale(dashboard, monkeypatch):
	at = _at(2026, 10, 7, 15, 40)
	values = [1, 1, 1, 1, 1, 1, 1]
	rows = _rows(values, at)
	sandbox, item, feed, _ = _heatmap(dashboard, monkeypatch, rows, at=at, live=1, days=7, detail='close')
	try:
		image = _paint(item, width=500, height=220)
		snap = item.snapshot()
		grid = snap.calendar
		frame = item._frame(item.rect(), grid.columns, grid.rows, True)
		def centre(day):
			box = item._cellRect(frame, *grid.position(day))
			return image.pixelColor(int(box.center().x() * 500 / item.rect().width()), int(box.center().y() * 220 / item.rect().height()))
		today = centre(at.date())
		past = centre(at.date() - timedelta(days=1))
		assert _distance_to_bg(today) < _distance_to_bg(past), 'today is drawn at reduced opacity'

		# A live reading older than stale-after dims today's square further.
		feed.push(1)
		old = at - timedelta(minutes=30)
		item._liveSeen = old
		monkeypatch.setattr(shared, 'now', lambda: at)
		item._snap = None
		stale = item.snapshot()
		assert stale.stale and stale.staleAge >= 30 * 60
		stale_image = _paint(item, width=500, height=220)
		box = item._cellRect(frame, *grid.position(at.date()))
		x = int(box.center().x() * 500 / item.rect().width())
		y = int(box.center().y() * 220 / item.rect().height())
		assert _distance_to_bg(stale_image.pixelColor(x, y)) < _distance_to_bg(image.pixelColor(x, y))
	finally:
		_done(dashboard, sandbox)


def test_no_history_draws_an_empty_grid_with_collecting(dashboard, monkeypatch):
	at = _at(2026, 10, 7, 15, 40)
	sandbox, item, _feed, _ = _heatmap(dashboard, monkeypatch, [], at=at, days=30, detail='close')
	try:
		snap = item.snapshot()
		assert snap.collecting and not snap.loaded
		assert snap.calendar is not None and len(snap.calendar.cells) == 30
		image = _paint(item, width=400, height=200)
		assert _non_bg(image) > 50
	finally:
		_done(dashboard, sandbox)


def test_the_hour_by_day_layout_uses_hourly_buckets_and_live_today(dashboard, monkeypatch):
	at = _at(2026, 10, 7, 15, 40)
	rows = [
		(_at(2026, 10, 5, 8), 2.0),
		(_at(2026, 10, 12, 8), 8.0),
		(_at(2026, 10, 6, 18), 5.0),
	]
	sandbox, item, _feed, _ = _heatmap(
		dashboard, monkeypatch, rows, at=at, live=18, layout='hour-by-day', days=56, detail='close', scale='$series-5',
	)
	try:
		snap = item.snapshot()
		assert snap.layout == 'hour-by-day' and snap.hour is not None
		assert snap.hour.values[0][8] == pytest.approx(5.0)
		assert snap.hour.values[1][18] == pytest.approx(5.0)
		assert snap.todayNumber == 18
		image = _paint(item, width=520, height=280)
		assert _non_bg(image) > 100
	finally:
		_done(dashboard, sandbox)


def test_comfort_and_custom_scales_build_and_colour(dashboard, monkeypatch):
	at = _at(2026, 10, 7, 15, 40)
	rows = _rows([1, 2, 3, 4, 5], at)
	for scale in ('comfort', '$series-3', {'0': '#ff0000', '100': '#0000ff'}):
		sandbox, item, _feed, _ = _heatmap(dashboard, monkeypatch, rows, at=at, live=5, days=5, scale=scale)
		try:
			assert item._scale is not None and item._scale.stops
			assert _non_bg(_paint(item, width=360, height=180)) > 50
		finally:
			_done(dashboard, sandbox)
	# An unknown scale warns and falls back to the default ramp rather than failing the board.
	sandbox, item, _feed, _ = _heatmap(dashboard, monkeypatch, rows, at=at, live=5, days=5, scale='$nope')
	try:
		assert item._scale is not None and item._scale.stops
	finally:
		_done(dashboard, sandbox)


# -- the real history store and the scenario ---------------------------------------------------


@pytest.fixture
def db(tmp_path, monkeypatch):
	path = tmp_path / 'history.sqlite3'
	monkeypatch.setenv('LEVITYDASH_HISTORY_DB', str(path))
	monkeypatch.delenv('LEVITYDASH_HISTORY', raising=False)
	plugin_history._forget()
	yield path
	plugin_history._forget()


def test_the_scenario_has_a_year_of_daily_rows_and_hourly_visitors():
	from LevityDash.lib.plugins.builtin.Fixture import loadScenario
	scenario = loadScenario('heatmap')
	historySpec = scenario['history']
	assert historySpec['end'] == '2026-10-07'
	watered = historySpec['keys']['garden.watered']
	assert len(watered) == 365 and watered[-1] == 1 and watered[-13] is None
	assert len(historySpec['keys']['garden.rain']) == 365
	visitors = historySpec['keys']['garden.visitors']
	assert visitors['step'] == 'hour' and len(visitors['values']) == 56 * 24
	assert {'garden.watered', 'garden.rain', 'garden.visitors', 'garden.compost'} <= set(scenario['keys'])
	assert 'value' in scenario['keys']['garden.compost']


def test_the_item_reads_a_real_history_store_with_missing_and_dst_days(db, monkeypatch, dashboard):
	from LevityDash.lib.plugins.builtin import Fixture as F
	monkeypatch.setenv(F.ENV_VAR, 'heatmap')
	plugin = F.Fixture()
	plugin._publishHistory(plugin.scenario['keys'])
	at = _at(2026, 10, 7, 15, 40)

	def query(key, bucket, fn, start, end, zone, now=None):
		return _future(plugin_history.aggregate(key, bucket, fn, start, end, zone, plugin=plugin, now=now))

	sandbox, item, _feed, _ = _heatmap(dashboard, monkeypatch, at=at, live=1, query=query, days=365, detail='close')
	try:
		snap = item.snapshot()
		assert snap.loaded and not snap.collecting
		assert snap.calendar.start == datetime(2025, 10, 8).date()
		assert snap.calendar.end == at.date()
		today = snap.calendar.cellAt(at.date())
		assert today is not None and today.present and today.value == 1
		assert len(snap.calendar.presentDays) == 365 - 14  # the fixture's null days are missing cells
		assert snap.current == 12 and snap.longest == 73
	finally:
		_done(dashboard, sandbox)


def test_dst_day_boundaries_through_the_history_store(db, monkeypatch):
	from LevityDash.lib.plugins.builtin import Fixture as F
	monkeypatch.setenv(F.ENV_VAR, 'heatmap')
	plugin = F.Fixture()
	store = plugin_history.historyStore()
	# Three readings on the fall-back day (25 hours) and two on the spring-forward day (23 hours).
	for hour in (0, 12, 23):
		store.write(plugin.name, _at(2026, 11, 1, hour), {'garden.watered': 1.0}, stream=plugin_history.LOG)
	for hour in (0, 23):
		store.write(plugin.name, _at(2026, 3, 8, hour), {'garden.watered': 1.0}, stream=plugin_history.LOG)
	rows = plugin_history.aggregate('garden.watered', '1d', 'sum', _at(2026, 11, 1), _at(2026, 11, 2), NY, plugin=plugin, now=_at(2026, 11, 2))
	assert len(rows) == 1 and float(rows[0][1]) == pytest.approx(3.0)
	grid = calendarGrid(rows, datetime(2026, 11, 1).date(), 1, NY, 6)
	assert grid.cells[0].value == pytest.approx(3.0)
	spring = plugin_history.aggregate('garden.watered', '1d', 'sum', _at(2026, 3, 8), _at(2026, 3, 9), NY, plugin=plugin, now=_at(2026, 3, 9))
	assert len(spring) == 1 and float(spring[0][1]) == pytest.approx(2.0)
