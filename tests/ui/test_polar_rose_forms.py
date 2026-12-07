"""The wind rose forms (spokes, petals, dial): bold compass sized from the radius, and each form paints."""
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import labels
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.draw import ROSE_FORMS, drawRose, roseSpread
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.geometry import roseBins
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.draw import Look

def _look() -> Look:
	return Look(
		text=QColor('#ffffff'), muted=QColor('#eeeeee'), faint=QColor('#8d8d96'), rule=QColor('#3a3a42'),
		accent=QColor('#ff8a3d'), display='Helvetica', mono='Menlo', background=QColor('#000000'),
	)


COLORS = [QColor(c) for c in ('#19d9ff', '#2cf5b4', '#ffe14d', '#ff9f43', '#ff3d7f')]
RADII = (40, 80, 160, 320)


@pytest.mark.parametrize('radius', RADII)
def test_bold_letters_are_a_fixed_share_of_the_radius(radius):
	marks = labels.boldCompassLabels(0, 0, radius)
	assert [m.text for m in marks] == list('NESW')
	for mark in marks:
		assert mark.size == pytest.approx(radius * labels.BOLD_CARDINAL)
		assert (mark.x ** 2 + mark.y ** 2) ** 0.5 == pytest.approx(radius * (1 + labels.BOLD_GAP))


@pytest.mark.parametrize('side', (120, 245, 490, 1000))
def test_bold_letters_stay_inside_the_box(side):
	radius = labels.boldPlotRadius(side, side)
	reach = radius * (1 + labels.BOLD_GAP + labels.BOLD_CARDINAL / 2)
	assert reach <= side / 2 + 1e-6


def test_facing_turns_the_letters_not_their_text():
	north = labels.boldCompassLabels(0, 0, 100, facing=0)[0]
	turned = labels.boldCompassLabels(0, 0, 100, facing=90)[0]
	assert turned.text == 'N' and (turned.x, turned.y) != (north.x, north.y)


def _rose():
	return roseBins([0, 0, 45, 90, 90, 135, 180, 180, 225, 270, 315], [3, 12, 7, 20, 25, 5, 18, 9, 2, 22, 14], 16)


@pytest.mark.parametrize('form', ROSE_FORMS)
@pytest.mark.parametrize('size', (120, 245, 490))
def test_every_form_paints_at_every_size(form, size):
	image = QImage(size, size, QImage.Format.Format_ARGB32)
	image.fill(QColor('black'))
	painter = QPainter(image)
	try:
		drawRose(painter, _look(), QRectF(0, 0, size, size), _rose(), COLORS, 'mph', None, 4, 16, 188.0, False,
		         currentSpeed=9.0, form=form)
	finally:
		painter.end()
	assert any(image.pixelColor(x, y) != QColor('black') for x in range(0, size, 3) for y in range(0, size, 3))


@pytest.mark.parametrize('form', ('spokes', 'petals', 'dial'))
def test_empty_rose_and_no_wind_do_not_raise(form):
	image = QImage(200, 200, QImage.Format.Format_ARGB32)
	painter = QPainter(image)
	try:
		drawRose(painter, _look(), QRectF(0, 0, 200, 200), roseBins([], []), [], 'mph', None, 4, 16, None, False, form=form)
	finally:
		painter.end()


def test_spread_is_bounded_and_widens_with_scatter():
	steady = roseBins([180] * 20, [5] * 20, 16)
	wandering = roseBins([120, 150, 180, 210, 240] * 4, [5] * 20, 16)
	assert roseSpread(steady, 180) == 12.0
	assert 12.0 < roseSpread(wandering, 180) <= 70.0
	assert roseSpread(wandering, None) == 12.0
