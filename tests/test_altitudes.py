"""The sun's and the moon's height across a window: pure maths on the time and the place, no history.

The bands card used to draw light level, which says little. Height says when each body is up: positive while
it is above the horizon, negative under it. Nothing is stored and no plugin runs, so a mini graph can draw a
day of it from the clock alone -- which is why `lib/altitudes.py` holds no Qt and takes the place as an
argument (task 09).
"""
from datetime import datetime, timedelta, timezone
import pytest

from LevityDash.lib.altitudes import SERIES, altitude, altitudeSeries
from LevityDash.lib.plugins.builtin.Astronomy import sunElevation

#: A made-up place: the equator on the prime meridian. No house stands there; the geometry is easy to reason about.
PLACE = (0.0, 0.0)
EQUINOX = datetime(2026, 3, 20, tzinfo=timezone.utc)
NOON = datetime(2026, 3, 20, 12, tzinfo=timezone.utc)
MIDNIGHT = datetime(2026, 3, 20, 0, tzinfo=timezone.utc)


def test_both_bodies_have_a_series():
	assert sorted(SERIES) == ['moon-altitude', 'sun-altitude']


def test_the_sun_agrees_with_the_key_the_app_publishes():
	"""`astronomy.sun.elevation` is the same measure (geometric height, no refraction), computed elsewhere."""
	for when in (NOON, MIDNIGHT, datetime(2026, 6, 21, 6, 30, tzinfo=timezone.utc)):
		assert altitude('sun-altitude', *PLACE, when) == pytest.approx(sunElevation(*PLACE, when), abs=0.02)


def test_a_sun_series_agrees_with_the_single_sample_function():
	start, end, step = EQUINOX, EQUINOX + timedelta(hours=6), timedelta(hours=1)
	series = altitudeSeries('sun-altitude', start, end, step, *PLACE)
	for when, degrees in series:
		assert degrees == pytest.approx(altitude('sun-altitude', *PLACE, when), abs=1e-9)


def test_the_sun_is_overhead_at_equatorial_noon_at_the_equinox():
	assert altitude('sun-altitude', *PLACE, NOON) == pytest.approx(90.0, abs=2.0)
	# ... and straight underfoot at midnight: it goes round the other side, it does not stop at -1.
	assert altitude('sun-altitude', *PLACE, MIDNIGHT) < -80


def test_a_day_of_sun_samples_crosses_the_horizon():
	samples = altitudeSeries('sun-altitude', MIDNIGHT, MIDNIGHT + timedelta(days=1), timedelta(minutes=15), *PLACE)
	values = [v for _, v in samples]
	assert min(values) < -80 and max(values) > 80
	assert sum(v > 0 for v in values) == pytest.approx(len(values) / 2, abs=2), 'about half the day is daylight'
	assert values.count(max(values)) == 1, 'one highest sample'


def test_the_moon_takes_its_own_path():
	"""The moon is not the sun: a day of its height is its own curve, in the same range."""
	sun = dict(altitudeSeries('sun-altitude', MIDNIGHT, MIDNIGHT + timedelta(days=1), timedelta(hours=1), *PLACE))
	moon = altitudeSeries('moon-altitude', MIDNIGHT, MIDNIGHT + timedelta(days=1), timedelta(hours=1), *PLACE)
	assert all(-90 <= v <= 90 for _, v in moon)
	assert [abs(v - sun[t]) for t, v in moon] and max(abs(v - sun[t]) for t, v in moon) > 1.0


def test_samples_run_from_start_to_end_inclusive_at_the_step():
	start, end, step = EQUINOX, EQUINOX + timedelta(hours=3), timedelta(minutes=30)
	samples = altitudeSeries('sun-altitude', start, end, step, *PLACE)
	assert [t for t, _ in samples][:2] == [start, start + step]
	assert samples[-1][0] == end
	assert len(samples) == 7
	assert all(later[0] - earlier[0] == step for earlier, later in zip(samples, samples[1:]))


def test_the_window_may_be_written_either_way_round():
	start, end = EQUINOX, EQUINOX + timedelta(hours=2)
	forward = altitudeSeries('moon-altitude', start, end, timedelta(hours=1), *PLACE)
	backward = altitudeSeries('moon-altitude', end, start, timedelta(hours=1), *PLACE)
	assert [v for _, v in forward] == pytest.approx([v for _, v in backward])


def test_a_window_before_the_epoch_still_samples():
	"""No history is a feature here: the series is as good before this run as after it."""
	early = datetime(1990, 1, 1, tzinfo=timezone.utc)
	when, degrees = altitudeSeries('sun-altitude', early, early, timedelta(hours=1), *PLACE)[0]
	assert when == early and -90 <= degrees <= 90


@pytest.mark.parametrize('step', [timedelta(0), timedelta(seconds=-60)])
def test_a_step_that_never_moves_is_refused(step):
	with pytest.raises(ValueError, match='step'):
		altitudeSeries('sun-altitude', EQUINOX, EQUINOX + timedelta(hours=1), step, *PLACE)


def test_an_unknown_series_names_the_known_ones():
	for call in (lambda: altitude('venus-altitude', *PLACE, NOON),
	             lambda: altitudeSeries('venus-altitude', EQUINOX, EQUINOX + timedelta(hours=1), timedelta(hours=1), *PLACE)):
		with pytest.raises(ValueError, match='sun-altitude'):
			call()


def test_the_declination_tilts_the_sun_towards_the_summer_side():
	"""Two made-up places either side of the equator, the same instant: the June sun favours the north."""
	june = datetime(2026, 6, 21, 12, tzinfo=timezone.utc)
	south = altitude('sun-altitude', -35.0, 0.0, june)
	north = altitude('sun-altitude', 35.0, 0.0, june)
	assert north - south > 20, 'the sun stands higher over the summer hemisphere'
	assert -90 <= south < north <= 90
