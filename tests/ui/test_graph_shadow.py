"""The shadows on a graph are the sun's, and only the marks throw one: a line, an icon, a bar. They are sized by the mark.
Once the whole picture threw it, sized by the plot's height: the fill shaded itself, a dark smear under every curve, and
each weather icon had a dark copy well below it."""
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QSize, Qt  # noqa: E402
from PySide6.QtGui import QColor, QPainterPath, QPen  # noqa: E402

from LevityDash.lib import light as lightlib  # noqa: E402
from LevityDash.lib.ui import shadows  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import Graph  # noqa: E402

WEIGHT = 8.0


@pytest.fixture(autouse=True)
def _noon():
	lightlib.override(lightlib.Light(180, 45, 1.0, 'sun'))
	yield
	lightlib.override(None)


def _line(y=60.0):
	path = QPainterPath()
	path.moveTo(0, y)
	path.lineTo(300, y)
	return path


def _paint(plot=Graph.LinePlot, path=None, width=WEIGHT, **extras):
	pen = QPen(QColor(255, 255, 255), width)
	drawsLine = getattr(plot, '_drawsLine', True)
	return plot._render_paint(SimpleNamespace(_drawsLine=drawsLine), QSize(300, 200), 1.0, pen, path or _line(), None, extras)


def _far(cast):
	return cast.layers[-1]


def test_a_shadow_falls_away_from_the_sun_and_a_low_one_throws_it_longer():
	lightlib.override(lightlib.Light(90, 45, 1.0, 'sun'))
	east = _far(shadows.sunCast(WEIGHT, *Graph.LINE_SHADOW))
	lightlib.override(lightlib.Light(270, 45, 1.0, 'sun'))
	west = _far(shadows.sunCast(WEIGHT, *Graph.LINE_SHADOW))
	assert east.dx > 0 and west.dx == pytest.approx(-east.dx, rel=0.05)
	lightlib.override(lightlib.Light(90, 5, 1.0, 'sun'))
	assert _far(shadows.sunCast(WEIGHT, *Graph.LINE_SHADOW)).dx > east.dx


def test_the_shadow_goes_with_the_light():
	full = shadows.sunCast(WEIGHT, *Graph.LINE_SHADOW).strength
	lightlib.override(lightlib.Light(180, 45, 0.5, 'sun'))
	assert shadows.sunCast(WEIGHT, *Graph.LINE_SHADOW).strength == pytest.approx(full / 2)
	lightlib.override(lightlib.Light(0, 0, 0.0, 'none'))
	assert shadows.sunCast(WEIGHT, *Graph.LINE_SHADOW) is None


@pytest.mark.parametrize('altitude', [2, 30, 85])
def test_a_shadow_fits_in_the_room_the_picture_leaves_for_it(altitude):
	for look in (Graph.LINE_SHADOW, Graph.MARK_SHADOW, Graph.BAR_SHADOW):
		lightlib.override(lightlib.Light(120, altitude, 1.0, 'sun'))
		cast = shadows.sunCast(20.0, *look)
		room = shadows.castRoom(20.0, *look[:2])
		assert all(max(abs(l.dx), abs(l.dy)) + l.blur * 3 <= room + 1e-6 for l in cast.layers)


def test_a_line_shades_only_what_is_next_to_it():
	image = _paint(cast=shadows.sunCast(WEIGHT, *Graph.LINE_SHADOW))
	assert image.pixelColor(150, 60) == QColor(255, 255, 255)
	below = image.pixelColor(150, int(60 + WEIGHT / 2 + 2))
	assert below.alpha() > 15 and below.lightness() < 30
	assert all(image.pixelColor(150, y).alpha() == 0 for y in range(int(60 + 4 * WEIGHT), 200))


def test_a_fill_throws_no_shadow():
	fill = _line()
	fill.lineTo(300, 200)
	fill.lineTo(0, 200)
	fill.closeSubpath()
	plain = _paint(fill=fill, fillOpacity=0.3)
	shaded = _paint(fill=fill, fillOpacity=0.3, cast=shadows.sunCast(WEIGHT, *Graph.LINE_SHADOW))
	assert plain.pixelColor(150, 68) != shaded.pixelColor(150, 68)
	assert all(plain.pixelColor(150, y) == shaded.pixelColor(150, y) for y in range(int(60 + 4 * WEIGHT), 200))


def test_a_dashed_line_throws_a_dashed_shadow():
	pen = QPen(QColor(255, 255, 255), WEIGHT, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.FlatCap)
	pen.setDashPattern([5, 5])
	outline = Graph._strokeOutline(_line(), pen)
	assert outline.contains(_line().pointAtPercent(20 / 300)) and not outline.contains(_line().pointAtPercent(60 / 300))


def test_an_icons_shadow_stays_by_the_icon():
	pins = QPainterPath()
	pins.addEllipse(135, 45, 30, 30)
	image = _paint(Graph.StripPlot, pins=pins, pinCast=shadows.sunCast(30.0, *Graph.MARK_SHADOW))
	assert image.pixelColor(150, 77).alpha() > 10
	assert all(image.pixelColor(150, y).alpha() == 0 for y in range(75 + 15, 200))


def test_a_bar_is_not_darkened_by_its_own_shadow():
	bar = QPainterPath()
	bar.addRect(100, 60, 30, 100)
	pen = QPen(QColor(255, 255, 255, 100), 30)
	plain, shaded = (Graph.BarPlot._render_paint(None, QSize(300, 200), 1.0, pen, bar, None, {'cast': cast})
	                 for cast in (None, shadows.sunCast(30.0, *Graph.BAR_SHADOW)))
	assert plain.pixelColor(115, 110) == shaded.pixelColor(115, 110)
	assert shaded.pixelColor(115, 163).alpha() > 10
