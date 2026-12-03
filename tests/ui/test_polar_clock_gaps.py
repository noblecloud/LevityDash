"""The round-the-clock card with missing hours: a hole, not an invented value.

`polar.series.runs` decides what counts as a hole; `polar.draw.drawClock` draws each run on its own and only closes
the ring around a day it actually has. The reference is a day after a restart, where the card had data only from the
moment the app came back.
"""
from datetime import datetime, timedelta, timezone

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import draw
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.geometry import clockAngle, polarPoint
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import MIN_GAP, Series, gapSize, runs

START = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)


def _five_minutes(start_hour: float, end_hour: float, step: timedelta = timedelta(minutes=5)):
	times, when, end = [], START + timedelta(hours=start_hour), START + timedelta(hours=end_hour)
	while when <= end:
		times.append(when)
		when += step
	return times


def test_five_minute_samples_are_one_run():
	times = _five_minutes(0, 6)
	assert gapSize(times) == MIN_GAP  # 5 minutes x 1.75 is below the floor
	assert runs(times) == [(0, len(times) - 1)]


def test_hourly_samples_still_join():
	times = _five_minutes(0, 12, timedelta(hours=1))
	assert gapSize(times) == timedelta(minutes=105)
	assert runs(times) == [(0, len(times) - 1)]


def test_a_missing_morning_splits_the_line_in_two():
	times = _five_minutes(0, 6) + _five_minutes(9, 12)
	spans = runs(times)
	assert len(spans) == 2
	assert spans[0][1] == len(_five_minutes(0, 6)) - 1
	assert spans[1][0] == spans[0][1] + 1


def test_three_missing_hours_are_not_bridged_by_smoothing(monkeypatch):
	"""With cubic smoothing a single path would bow through the hole; two runs cannot."""
	times = _five_minutes(0, 6) + _five_minutes(9, 12)
	values = [50 + 10 * (i % 2) for i in range(len(times))]  # never flat, so a chord would be visible
	image = _paint(times, values, smooth=True)
	# 07:30 sits in the middle of the hole, halfway out from the hub.
	cx, cy, radius = draw.plotCircle(QRectF(0, 0, 200, 200), 20)
	x, y = polarPoint(cx, cy, radius * 0.7, clockAngle(7.5))
	assert not _accent_near(image, x, y), 'a line was drawn through the missing hours'
	# The assertion is sensitive: one joined path (what the card drew before) does cross the hole.
	monkeypatch.setattr(draw, 'runs', lambda times: [(0, len(times) - 1)])
	assert _accent_near(_paint(times, values, smooth=True), x, y)


def test_a_full_day_is_a_closed_ring():
	times = _five_minutes(0, 24)
	values = [50 + 10 * (i % 3) for i in range(len(times))]
	image = _paint(times, values, smooth=True)
	# Midnight is where the day wraps; the line passes through it only when the ring is closed.
	cx, cy, radius = draw.plotCircle(QRectF(0, 0, 200, 200), 20)
	x, y = polarPoint(cx, cy, radius * 0.7, clockAngle(0))
	assert _accent_near(image, x, y)


def test_a_day_without_data_still_draws_the_face():
	image = _paint([], [])
	assert _ink(image) > 0  # the spokes, numbers and hub, not a blank card


def _look() -> draw.Look:
	return draw.Look(
		text=QColor('#ffffff'), muted=QColor('#bbbbbb'), faint=QColor('#888888'), rule=QColor('#555555'),
		accent=QColor('#ff00ff'), display='Helvetica', mono='Menlo',
	)


def _paint(times, values, smooth: bool = False) -> QImage:
	image = QImage(200, 200, QImage.Format.Format_ARGB32)
	image.fill(QColor(0, 0, 0, 0))
	painter = QPainter(image)
	try:
		draw.drawClock(
			painter, _look(), QRectF(0, 0, 200, 200), times, values, 'f', 24, 'noon',
			40.0, 60.0, 4, None, None, 50.0, smooth, False,
		)
	finally:
		painter.end()
	return image


def _accent_near(image: QImage, x: float, y: float, reach: int = 4) -> bool:
	"""Whether any pixel near (x, y) is the accent colour (the data line), rather than a ring or a spoke."""
	accent = _look().accent
	for dx in range(-reach, reach + 1):
		for dy in range(-reach, reach + 1):
			px, py = int(x) + dx, int(y) + dy
			if not (0 <= px < image.width() and 0 <= py < image.height()):
				continue
			color = QColor(image.pixel(px, py))
			if color.alpha() > 60 and abs(color.red() - accent.red()) < 30 \
					and abs(color.green() - accent.green()) < 30 and abs(color.blue() - accent.blue()) < 30:
				return True
	return False


def _ink(image: QImage) -> int:
	return sum(1 for px in range(image.width()) for py in range(image.height()) if QColor(image.pixel(px, py)).alpha() > 20)
