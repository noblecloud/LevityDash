"""A graph's window keeps its offset and lookback through a save: both are negative, and the export used to drop them."""
from datetime import timedelta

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
