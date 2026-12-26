"""The ceramic look without a dashboard: `raised: ceramic` and `sunken` decode and round-trip, the two themes read."""
import time
from datetime import datetime, timedelta, timezone

import pytest

from LevityDash.lib.plugins.builtin.Astronomy import moonValues, sunProgress
from LevityDash.lib.ui import raised
from LevityDash.lib.ui.colors import contrast, theme

NEW_YORK = (40.71, -74.0)


def test_ceramic_decodes_and_writes_back_what_was_read():
	assert raised.decode('ceramic') == raised.Ceramic()
	assert raised.encode(raised.Ceramic()) == 'ceramic'
	spec = {'style': 'ceramic', 'shade': '$shade', 'shine': '$shine', 'lift': 0.38}
	read = raised.decode(spec)
	assert (read.shade, read.lift) == ('$shade', 0.38)
	assert raised.encode(read) == spec
	assert raised.decode(raised.encode(read)) == read
	assert raised.decode('soft') == raised.PRESETS['soft']


@pytest.mark.parametrize('bad', [{'style': 'ceramic', 'gradient': 1}, {'style': 'glass'}, {'style': 'ceramic', 'lift': -1},
	{'style': 'ceramic', 'shade': 3}, 'porcelain'])
def test_a_wrong_ceramic_setting_is_refused(bad):
	with pytest.raises(ValueError):
		raised.decode(bad)


def test_sunken_round_trips():
	assert raised.decodeSunken(True) == raised.Sunken()
	assert raised.decodeSunken(False) is None and raised.decodeSunken(None) is None
	assert raised.encodeSunken(raised.Sunken()) is True
	spec = {'shade': '$shade', 'depth': 0.38}
	assert raised.encodeSunken(raised.decodeSunken(spec)) == spec
	with pytest.raises(ValueError):
		raised.decodeSunken({'blur': 1})


def test_without_the_sun_the_lamp_is_fixed():
	assert raised.lampKey(None) == (raised.LAMP_ANGLE, raised.LAMP_REACH, 1.0)


@pytest.mark.parametrize('name, mode', [('ceramic', 'light'), ('ceramic-night', 'dark')])
def test_the_themes_pass_the_contrast_check(name, mode):
	chosen = theme.load(name)
	assert contrast.audit(chosen) == []
	assert chosen.mode == mode
	assert {'card', 'card_well'} <= set(chosen.cards())


def test_day_and_night_are_one_theme_in_the_menu():
	assert theme.families()['ceramic'] == [('ceramic', 'Day'), ('ceramic-night', 'Night')]


def test_the_daylight_and_moon_values(monkeypatch):
	monkeypatch.setenv('TZ', 'America/New_York')   # sun times are of the local day, as for a board that stands there
	time.tzset()
	def at(hour):   # UTC; New York is five hours behind in December
		return datetime(2026, 12, 22, hour, 0, tzinfo=timezone.utc)
	noon = at(17)
	assert sunProgress(*NEW_YORK, at(8)) == 0
	assert 30 < sunProgress(*NEW_YORK, noon) < 70
	assert sunProgress(*NEW_YORK, at(23)) == 100
	seen = [moonValues(noon + timedelta(days=d)) for d in range(30)]
	names = {name for name, _ in seen}
	assert {'New moon', 'Full moon'} <= names and any(n.startswith('Waxing') for n in names) and any(n.startswith('Waning') for n in names)
	assert all(0 <= lit <= 100 for _, lit in seen)
	monkeypatch.undo()
	time.tzset()
