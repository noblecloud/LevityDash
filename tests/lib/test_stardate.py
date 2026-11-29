from datetime import datetime

from LevityDash.lib.utils.stardate import formatTime, stardate


def test_year_start_and_mid():
	assert stardate(datetime(2026, 1, 1)) == '80000.0'
	assert stardate(datetime(2026, 7, 2, 12), 0) == '80500'  # day 183.5 of 365


def test_precision_and_leap():
	assert stardate(datetime(2024, 1, 1), 2) == '78000.00'
	assert stardate(datetime(2024, 7, 2), 1) == '78500.0'  # 183/366 = .5


def test_format_tokens():
	when = datetime(2026, 11, 29, 12)
	assert formatTime('SD %{stardate}', when) == 'SD 80911.0'
	assert formatTime('%{stardate:0}', when) == '80911'
	assert formatTime('W%V D%j', when) == 'W48 D333'
	assert formatTime('%%{stardate}', when) == '%{stardate}'
	assert formatTime('%-I:%M', when) == '12:00'


def test_styles():
	when = datetime(2026, 11, 29, 12)
	assert formatTime('%{stardate:canon}', when) == '-296089.0'
	assert formatTime('%{stardate:canon:0}', when) == '-296089'
	assert formatTime('%{stardate:kelvin}', when) == '2026.333'
	assert formatTime('%{stardate:iso}', when) == '2611.29'
	assert formatTime('%{stardate:TNG:2}', when) == '80910.96'
