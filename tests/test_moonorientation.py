from datetime import datetime, timezone

import numpy as np
import pytest

from LevityDash.lib.moonorientation import _sunMoon, brightLimbFromZenith, moonPhaseAngle

PLACES = [(40.7, -74.0), (-33.9, 151.2), (51.5, 0.0), (64.1, -21.9), (-1.3, 36.8)]
TIMES = [datetime(2026, 10, d, h, tzinfo=timezone.utc) for d, h in ((2, 18), (6, 2), (19, 0), (26, 5))]


def _unit(az, alt):
	return np.array([np.sin(az)*np.cos(alt), np.cos(az)*np.cos(alt), np.sin(alt)])


def _fromHorizon(lat, lon, when):
	"""Same angle from alt/az vectors alone: the Sun's direction in the Moon's tangent plane against zenith."""
	_, moon, sun = _sunMoon(lat, lon, when)
	m, s = _unit(float(moon.az), float(moon.alt)), _unit(float(sun.az), float(sun.alt))
	up = np.array([0, 0, 1.0])
	up = up - up.dot(m)*m
	up /= np.linalg.norm(up)
	left = np.cross(up, m)
	toSun = s - s.dot(m)*m
	return float(np.degrees(np.arctan2(toSun.dot(left), toSun.dot(up))))%360


@pytest.mark.parametrize('lat,lon', PLACES)
@pytest.mark.parametrize('when', TIMES)
def test_matches_horizon_geometry(lat, lon, when):
	diff = (brightLimbFromZenith(lat, lon, when) - _fromHorizon(lat, lon, when) + 180)%360 - 180
	assert abs(diff) < 0.01


def test_waxing_crescent_in_the_evening_is_lit_on_the_right():
	# 2026-10-19 00:00 UTC, New York: waxing crescent, Moon in the south-west, Sun below the western horizon
	angle = brightLimbFromZenith(40.7, -74.0, datetime(2026, 10, 19, 0, tzinfo=timezone.utc))
	assert 225 < angle < 270


def _lit(when):
	import math
	return (1 - math.cos(math.radians(moonPhaseAngle(when))))/2


def _ephemTime(find, after):
	import ephem
	return find(after).datetime().replace(tzinfo=timezone.utc)


@pytest.mark.parametrize('find,angle', [
	('next_new_moon', 0), ('next_first_quarter_moon', 90), ('next_full_moon', 180), ('next_last_quarter_moon', 270),
])
def test_phase_angle_at_the_named_phases(find, angle):
	import ephem
	# ephem finds each by its own ecliptic-longitude geometry, December 2026 (full 12-24, last quarter 12-30)
	when = _ephemTime(getattr(ephem, find), '2026/12/10')
	diff = (moonPhaseAngle(when) - angle + 180)%360 - 180
	assert abs(diff) < 0.2


def test_known_dates_in_december_2026():
	assert datetime(2026, 12, 24, tzinfo=timezone.utc) <= _ephemTime(__import__('ephem').next_full_moon, '2026/12/20') < datetime(2026, 12, 25, tzinfo=timezone.utc)
	assert datetime(2026, 12, 30, tzinfo=timezone.utc) <= _ephemTime(__import__('ephem').next_last_quarter_moon, '2026/12/25') < datetime(2026, 12, 31, tzinfo=timezone.utc)


def test_lit_share_matches_ephem_on_dec_30_and_jan_1():
	# the age as a share of the month gave 38% on 2027-01-01; the real lit share is 31%
	for when in (datetime(2026, 12, 30, 18, 0, tzinfo=timezone.utc), datetime(2027, 1, 1, 18, 0, tzinfo=timezone.utc)):
		_, moon, _ = _sunMoon(40.7, -74.0, when)
		assert abs(_lit(when) - float(moon.phase)/100) < 0.01
	assert 0.29 < _lit(datetime(2027, 1, 1, 18, 0, tzinfo=timezone.utc)) < 0.33
