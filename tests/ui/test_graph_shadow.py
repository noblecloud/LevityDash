"""The plot's drop shadow is the sun's: its offset points away from the real light, and a low sun throws it longer
than a high one. The graph items are found by their `followSun` hook rather than by class, so the test keeps
working if the plot item moves."""

import pytest

pytest.importorskip('PySide6')

from LevityDash.lib import light as lightlib  # noqa: E402


def _shadow():
	"""A SunShadow on a stand-in owner the size of a plot pixmap."""
	from PySide6.QtGui import QPixmap
	from PySide6.QtWidgets import QGraphicsPixmapItem
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import SunShadow
	return SunShadow(owner=QGraphicsPixmapItem(QPixmap(600, 400)))


@pytest.fixture(autouse=True)
def _sky_afterwards():
	yield
	lightlib.override(None)


def test_plot_shadow_follows_the_sun():
	reach = 400 * 0.03
	lightlib.override(lightlib.Light(90, 45, 1.0, 'sun'))   # sun in the east, halfway up
	east = _shadow().offset()
	assert east.x() > 0 and 0 < abs(east.x()) <= reach  # the lean carries its own length, up to the reach
	lightlib.override(lightlib.Light(270, 45, 1.0, 'sun'))  # sun in the west
	west = _shadow().offset()
	assert west.x() < 0 and west.x() == pytest.approx(-east.x(), rel=0.05)


def test_a_low_sun_throws_a_longer_shadow():
	lightlib.override(lightlib.Light(90, 5, 1.0, 'sun'))
	low = _shadow().offset()
	lightlib.override(lightlib.Light(90, 80, 1.0, 'sun'))
	high = _shadow().offset()
	assert abs(low.x()) > abs(high.x())


def test_the_shadow_fades_with_the_light():
	lightlib.override(lightlib.Light(90, 45, 1.0, 'sun'))
	assert _shadow().color().alpha() > 90
	lightlib.override(lightlib.Light(90, 45, 0.0, 'none'))
	assert _shadow().color().alpha() < 90


def test_the_stacked_shadow_bakes_under_the_plot():
	"""The effect's own draw: a plot with a hard edge gets a soft shadow below it and keeps its own pixels."""
	from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
	from PySide6.QtWidgets import QGraphicsPixmapItem
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import SunShadow
	lightlib.override(lightlib.Light(180, 30, 1.0, 'sun'))
	source = QPixmap(300, 200)
	source.fill(QColor(0, 0, 0, 0))
	painter = QPainter(source)
	painter.fillRect(100, 60, 100, 40, QColor(255, 255, 255))
	painter.end()
	item = QGraphicsPixmapItem(source)
	from LevityDash.lib.ui.frontends.PySide.utils import RendererScene
	scene = RendererScene()
	scene.addItem(item)
	item.setGraphicsEffect(SunShadow(owner=item))
	out = scene.renderItem(item, dispose=True).toImage()
	assert out.pixelColor(150, 80) == QColor(255, 255, 255)
	assert out.pixelColor(150, 108).alpha() > 0          # soft shadow just below the plot's bottom edge
