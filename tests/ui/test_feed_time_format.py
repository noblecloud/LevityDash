"""`format: ago` and `format: until` on a realtime text bound to a time key."""
import importlib
from types import SimpleNamespace

realtime = importlib.import_module('LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime')

# LevityDash swaps in its own `datetime` module on import, so this comes after it.
from datetime import datetime, timedelta, timezone


def _text(value, fmt, now):
	monkeypatch_now = SimpleNamespace(now=lambda: now)
	holder = SimpleNamespace(formatString=fmt)
	previous_config, previous_now = realtime.userConfig, realtime.Now
	realtime.userConfig, realtime.Now = SimpleNamespace(tz=None), monkeypatch_now
	try:
		return realtime.MeasurementDisplayProperties._textFor(holder, value)
	finally:
		realtime.userConfig, realtime.Now = previous_config, previous_now


NOW = datetime(2026, 10, 7, 19, 40, tzinfo=timezone.utc)


def test_ago_writes_a_past_time_in_words():
	assert _text(NOW - timedelta(minutes=12), 'ago', NOW) == '12 mins ago'


def test_ago_writes_a_future_time_as_in():
	assert _text(NOW + timedelta(minutes=12), 'ago', NOW) == 'in 12 mins'


def test_until_reads_the_same_way():
	assert _text(NOW + timedelta(minutes=45), 'until', NOW) == 'in 45 mins'
	assert _text(NOW - timedelta(hours=2), 'until', NOW) == '2 hrs ago'


def test_clock_format_is_still_strftime():
	assert _text(NOW, '%-I:%M', NOW) == '7:40'
