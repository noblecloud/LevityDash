"""A graph's window keeps its offset and lookback through a save: both are negative, and the export used to drop them."""
from datetime import datetime, timedelta

from LevityDash.lib.utils.data import TimeFrameWindow


def test_negative_offset_and_lookback_survive_a_round_trip():
	window = TimeFrameWindow(hours=24)
	window.state = {'hours': 24, 'offset': {'hours': -24}, 'lookback': {'hours': 48}}
	saved = window.state

	again = TimeFrameWindow(hours=24)
	again.state = dict(saved)
	assert again.offset == timedelta(hours=-24)
	assert again.lookback == timedelta(hours=-48)
	assert again.range == timedelta(hours=24)


def test_mixed_units_keep_their_sign():
	window = TimeFrameWindow(hours=6)
	window.state = {'hours': 6, 'offset': {'hours': -1, 'minutes': -30}}
	again = TimeFrameWindow(hours=6)
	again.state = dict(window.state)
	assert again.offset == timedelta(hours=-1, minutes=-30)


def test_whole_hours_steps_the_window_by_the_hour(monkeypatch):
	window = TimeFrameWindow(hours=12, offset=timedelta(0))
	window.state = {'hours': 12, 'offset': {'hours': 0}, 'lookback': {'hours': 2}, 'whole-hours': True}
	again = TimeFrameWindow(hours=12, offset=timedelta(0))
	again.state = dict(window.state)
	assert again.wholeHours
	for clock, edge in (('22:00', '21:30'), ('22:29', '21:30'), ('22:30', '22:30'), ('23:29', '22:30'), ('00:10', '23:30')):
		at = datetime.fromisoformat(f'2026-12-23T{clock}')
		monkeypatch.setattr(TimeFrameWindow, 'start', property(lambda self: at))
		assert again.displayPosition.strftime('%H:%M') == edge


def test_the_window_slides_without_whole_hours():
	window = TimeFrameWindow(hours=12, offset=timedelta(minutes=-7))
	assert 'whole-hours' not in window.state
	assert window.displayPosition - window.start == timedelta(minutes=-7)
