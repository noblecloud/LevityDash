"""Day labels: one per local day, centred on the part of the day the graph shows, today named as such.

The label's `value` stays at local midnight; placement uses the visible day span, so the old noon stand-in
(`TimestampLabel` added 12 hours) is gone and a partly visible first or last day keeps its label inside the
graph. A day squeezed to a sliver is left without a label.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from LevityDash.lib.ui.Geometry import AlignmentFlag
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import (
	DayLabels, dayCaption, dayLabelX, daySpans,
)


def _at(*args, tz=None):
	return datetime(*args, tzinfo=tz) if tz else datetime(*args)


def test_a_window_is_split_into_local_days_with_what_is_shown():
	"""A 30-hour window from 09:10 Thursday touches two days; both labels sit at the middle of their shown part."""
	start = _at(2026, 10, 15, 9, 10)
	end = start + timedelta(hours=30)
	spans = daySpans(start, end)
	assert [(first, last) for _, _, first, last in spans] == [
		(_at(2026, 10, 15, 9, 10), _at(2026, 10, 16, 0, 0)),
		(_at(2026, 10, 16, 0, 0), _at(2026, 10, 16, 15, 10)),
	]
	# Midpoints: Thursday's shown part ends at midnight (14h50m shown), Friday's starts at midnight and ends 15:10.
	assert spans[0][2] + (spans[0][3] - spans[0][2]) / 2 == _at(2026, 10, 15, 16, 35)
	assert spans[1][2] + (spans[1][3] - spans[1][2]) / 2 == _at(2026, 10, 16, 7, 35)


@pytest.mark.parametrize('days', [5, 7, 10])
def test_windows_of_five_to_ten_days_get_one_label_per_day(days):
	start = _at(2026, 10, 15, 9, 10)
	end = start + timedelta(days=days)
	spans = daySpans(start, end)
	# Both ends are mid-day, so the window touches one partial day at each end plus the full days between.
	assert len(spans) == days + 1
	assert spans[0][0] == _at(2026, 10, 15)
	assert spans[0][2] == start
	assert spans[-1][1] == _at(2026, 10, 15 + days + 1)
	assert spans[-1][3] == end
	for previous, following in zip(spans, spans[1:]):
		assert previous[1] == following[0], 'days must meet at midnight, with no gap or overlap'
		assert previous[2] >= start and previous[3] <= end
	assert len({dayCaption(span[0], end) for span in spans}) == len(spans)


def test_midnight_follows_the_calendar_across_dst():
	"""The day after a 25-hour fall-back day starts at midnight by the calendar, not 24 hours later."""
	new_york = ZoneInfo('America/New_York')
	day = _at(2026, 11, 1, 0, 0, tz=new_york)
	(span,) = daySpans(day, _at(2026, 11, 2, 0, 0, tz=new_york))
	day_start, day_end, _, _ = span
	assert day_start == day
	assert day_end == _at(2026, 11, 2, 0, 0, tz=new_york)
	assert day_end.timestamp() - day_start.timestamp() == 25 * 3600


def test_today_is_named_today_and_other_days_carry_the_date():
	today = _at(2026, 10, 15, 9, 10)
	assert dayCaption(_at(2026, 10, 15), today) == 'Today'
	assert dayCaption(_at(2026, 10, 16), today) == 'Fri 16'
	assert dayCaption(_at(2026, 10, 22), today) == 'Thu 22'
	assert dayCaption(_at(2026, 10, 16), today, fmt='%a') == 'Fri'
	assert dayCaption(_at(2026, 10, 15), today, todayText=None) == 'Thu 15'


def test_a_partial_day_label_is_held_inside_the_visible_window():
	start = _at(2026, 10, 15, 0, 0)
	end = start + timedelta(days=1)
	current = start
	pps = 1.0 / 600  # one pixel a minute: a day is 144 pixels wide
	full_day = 144
	# A label centred just inside the left edge is pushed right by half its width (centre alignment).
	x = dayLabelX(start + timedelta(minutes=30), start, end, pps, current, width=100)
	assert x == pytest.approx(50)
	# Left alignment keeps its left edge at the window edge; right alignment its right edge at the far edge.
	assert dayLabelX(start - timedelta(minutes=30), start, end, pps, current, width=100, horizontal=AlignmentFlag.Left) == pytest.approx(0)
	assert dayLabelX(end + timedelta(minutes=30), start, end, pps, current, width=100, horizontal=AlignmentFlag.Right) == pytest.approx(full_day)
	# A label that fits the whole window is not nudged.
	assert dayLabelX(start + timedelta(hours=12), start, end, pps, current, width=120) == pytest.approx(72)
	# A word wider than the window is left where it was (nothing sensible to clamp to).
	assert dayLabelX(start + timedelta(hours=1), start, end, pps, current, width=200) == pytest.approx(6)


def test_day_label_defaults_are_relative_not_physical():
	height = DayLabels.__defaults__['height']
	offset = DayLabels.__defaults__['offset']
	assert height.absolute is False and height.value > 0
	assert offset.absolute is False
	assert DayLabels.__defaults__['format'] == '%a %-d'
	assert DayLabels.__defaults__['today'] == 'Today'
	# The old faint default is gone: opacity now follows the normal 100% default.
	assert 'opacity' not in DayLabels.__defaults__


def test_the_default_dashboard_marks_today_and_centres_each_label(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import DayLabel, GraphPanel
	from LevityDash.lib.utils.shared import now

	graphs = [item for item in dashboard.scene.items()
	          if isinstance(item, GraphPanel) and getattr(item, 'annotations', None)
	          and item.annotations.dayLabels.enabled and len(item.annotations.dayLabels)]
	if not graphs:
		pytest.skip('the fixture dashboard has no graph with day labels')
	graph = graphs[0]
	labels = graph.annotations.dayLabels
	if not len(labels):
		pytest.skip('the fixture dashboard has no day labels in view')
	# The first and last labels hold the window's edges (the first/last day may be partial); the days between
	# meet at midnight.
	spans = daySpans(labels[0].visibleStart, labels[-1].visibleEnd)
	assert len(labels) == len(spans)
	for label, (dayStart, _dayEnd, shownStart, shownEnd) in zip(labels, spans):
		assert isinstance(label, DayLabel)
		assert label.value == dayStart, 'the label keeps its midnight'
		assert label.visibleStart == shownStart and label.visibleEnd == shownEnd
		assert label.spanTime == shownStart + (shownEnd - shownStart) / 2
		assert label.text == dayCaption(dayStart, now(), labels.format_spec, labels.today)
		assert labels.today and any(other.text == labels.today for other in labels)

	# Each label is placed at the centred, clamped place from the helper (in the graph's pixels).
	for label in labels:
		pps = graph.pixelsPerSecond
		width = label.boundingRect().width() * label.getTextScale()
		expected = dayLabelX(label.spanTime, label.visibleStart, label.visibleEnd, pps, now(), width, label.alignment.horizontal)
		assert label.x == pytest.approx(expected, abs=0.01)
		assert label.pos().x() == pytest.approx(expected, abs=1.0)
