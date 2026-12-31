"""`format: escalate` and `escalate-short`: stepped countdown durations and `until()` results."""
import importlib
from types import SimpleNamespace

import pytest
import unitcorn as wu

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.scale import formatEscalate

realtime = importlib.import_module('LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime')

# LevityDash swaps in its own `datetime` module on import, so this comes after it.
from datetime import datetime, timedelta, timezone


def _text(value, fmt, now):
	holder = SimpleNamespace(formatString=fmt, precision=realtime.Unset, unitPosition=None)
	previous_config, previous_now = realtime.userConfig, realtime.Now
	realtime.userConfig, realtime.Now = SimpleNamespace(tz=None), SimpleNamespace(now=lambda: now)
	try:
		return realtime.MeasurementDisplayProperties._textFor(holder, value)
	finally:
		realtime.userConfig, realtime.Now = previous_config, previous_now


NOW = datetime(2026, 10, 7, 19, 40, tzinfo=timezone.utc)


def test_escalate_steps_down_from_days_to_hours_to_minutes():
	assert formatEscalate(5 * 86400) == '5 days'
	assert formatEscalate(4 * 86400 + 23 * 3600) == '4 days'
	assert formatEscalate(2 * 86400) == '2 days'
	assert formatEscalate(3 * 3600 + 20 * 60) == '3 h 20 min'
	assert formatEscalate(3 * 3600) == '3 h'
	assert formatEscalate(42 * 60 + 10) == '42:10'
	assert formatEscalate(9) == '0:09'


def test_escalate_boundaries_do_not_show_zero_units():
	assert formatEscalate(2 * 86400 - 1) == '47 h 59 min'
	assert formatEscalate(3600 - 1) == '59:59'
	assert formatEscalate(3 * 3600 + 20 * 60 + 59) == '3 h 20 min'
	assert '0 days' not in formatEscalate(2 * 86400 - 1)
	assert '0 h' not in formatEscalate(3 * 3600)


def test_escalate_never_shows_a_negative_count():
	assert formatEscalate(0) == '0:00'
	assert formatEscalate(0.9) == '0:00'
	assert formatEscalate(-5) == '0:00'
	assert formatEscalate(None) == '⋯'
	assert formatEscalate('nonsense') == '⋯'


def test_escalate_short_is_one_unit_until_the_last_hour():
	assert formatEscalate(5 * 86400, short=True) == '5 days'
	assert formatEscalate(3 * 3600 + 20 * 60, short=True) == '3 h'
	assert formatEscalate(59 * 60 + 59, short=True) == '59:59'
	assert formatEscalate(9, short=True) == '0:09'


def test_realtime_text_formats_a_time_measurement_with_escalate():
	assert _text(wu.Time.Second(3 * 3600 + 20 * 60), 'escalate', NOW) == '3 h 20 min'
	assert _text(wu.Time.Second(42 * 60 + 10), 'escalate', NOW) == '42:10'
	assert _text(wu.Time.Second(9), 'escalate', NOW) == '0:09'
	assert _text(wu.Time.Minute(42), 'escalate', NOW) == '42:00'
	assert _text(wu.Time.Hour(3), 'escalate-short', NOW) == '3 h'
	assert _text(wu.Time.Second(5 * 86400), 'escalate-short', NOW) == '5 days'
	assert _text(wu.Time.Second(-30), 'escalate', NOW) == '0:00'


def test_realtime_text_counts_down_to_a_time_key_with_escalate():
	assert _text(NOW + timedelta(hours=3, minutes=20), 'escalate', NOW) == '3 h 20 min'
	assert _text(NOW + timedelta(minutes=42, seconds=10), 'escalate-short', NOW) == '42:10'
	assert _text(NOW + timedelta(seconds=9), 'escalate', NOW) == '0:09'
	assert _text(NOW - timedelta(minutes=2), 'escalate', NOW) == '0:00'


def test_escalate_on_a_measurement_that_is_not_a_time_shows_it_plainly():
	from unitcorn.temperature import Fahrenheit

	assert _text(Fahrenheit(70), 'escalate', NOW) == '70°'
