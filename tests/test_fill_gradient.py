"""`fill-gradient`: a text fill that is a scale's gradient around a followed value."""
import pytest
from PySide6.QtGui import QBrush, QColor, QGradient
from unitcorn.temperature import Temperature

from LevityDash.lib.ui.fill_gradient import Fade, FillGradient, decodeFillGradient

SPEC = {'scale': 'TemperatureGradient', 'of': 'environment.temperature.temperature', 'spread': '8°F'}


def stops(brush):
	g = brush.gradient()
	return [s[1] for s in g.stops()]


def test_top_is_warmer_than_foot():
	brush = FillGradient(SPEC).brushFor(Temperature.Fahrenheit(70))
	g = brush.gradient()
	assert g.coordinateMode() == QGradient.CoordinateMode.ObjectBoundingMode
	assert (g.start().x(), g.start().y()) == pytest.approx((0.5, 0.0))
	assert (g.finalStop().x(), g.finalStop().y()) == pytest.approx((0.5, 1.0))
	top, foot = stops(brush)[0], stops(brush)[-1]
	assert top != foot
	assert top.red() > foot.red()  # the warm end of the scale is above


def test_spread_is_a_distance_in_any_unit():
	f = FillGradient(SPEC)
	assert f._delta(Temperature.Celsius(20)) == pytest.approx(8 * 5 / 9)
	assert f._delta(Temperature.Fahrenheit(70)) == pytest.approx(8)
	assert FillGradient({**SPEC, 'spread': 3})._delta(Temperature.Celsius(20)) == 3


def test_zero_spread_is_one_colour():
	brush = FillGradient({**SPEC, 'spread': 0}).brushFor(Temperature.Fahrenheit(70))
	assert len({c.name() for c in stops(brush)}) == 1


def test_angle():
	g = FillGradient({**SPEC, 'angle': 90}).brushFor(Temperature.Fahrenheit(70)).gradient()
	assert (g.start().x(), g.start().y()) == pytest.approx((0.0, 0.5))


def test_no_number_no_brush():
	assert FillGradient(SPEC).brushFor('n/a') is None
	assert FillGradient(SPEC).brushFor(None) is None


@pytest.mark.parametrize('spec', [{'scale': 'x'}, {**SPEC, 'bogus': 1}, {**SPEC, 'spread': 'wide'}, {**SPEC, 'angle': 'up'}, {**SPEC, 'stops': 1}, 'red'])
def test_bad_specs(spec):
	with pytest.raises((ValueError, TypeError)):
		decodeFillGradient(spec)


def test_fade_keeps_the_colour_and_weakens_the_foot():
	fade = decodeFillGradient({'fade': 0.6})
	assert isinstance(fade, Fade) and decodeFillGradient(fade) is fade
	assert fade.spec == {'fade': 0.6}
	g = fade.brush(QBrush(QColor(10, 200, 30, 200))).gradient()
	assert g.coordinateMode() == QGradient.CoordinateMode.ObjectBoundingMode
	assert (g.start().y(), g.finalStop().y()) == pytest.approx((0.0, 1.0))
	(_, top), (_, foot) = g.stops()
	assert top.rgba() == QColor(10, 200, 30, 200).rgba()
	assert foot.name() == top.name()
	assert foot.alphaF() == pytest.approx(top.alphaF() * 0.6, abs=1 / 255)


def test_fade_angle():
	g = Fade({'fade': 0, 'angle': 90}).brush(QBrush(QColor('white'))).gradient()
	assert (g.start().x(), g.finalStop().x()) == pytest.approx((0.0, 1.0))
	assert g.stops()[-1][1].alpha() == 0


@pytest.mark.parametrize('spec', [{'fade': 2}, {'fade': -0.1}, {'fade': 'half'}, {'fade': True}, {'fade': 0.5, 'angle': 'up'}, {'fade': 0.5, 'of': 'x'}])
def test_bad_fades(spec):
	with pytest.raises((ValueError, TypeError)):
		decodeFillGradient(spec)
