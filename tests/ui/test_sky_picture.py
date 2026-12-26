"""`type: sky-picture`: it builds, paints its sky off the GUI thread, and survives having no readings."""
import time

import pytest
import unitcorn as wu
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments import itemClass
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series


class Feed:
	def __init__(self, series):
		self.series = series

	def close(self):
		pass


def answers(sun=None, cover=None):
	def opener(key, onChange):
		value = sun if 'sun' in key else cover
		return Feed(Series(now=value))
	return opener


@pytest.fixture
def built(dashboard):
	made = []

	def build(opener, **settings):
		feed.installStandIn(opener)
		sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '10%', 'height': '10%'})
		made.append(sandbox)
		sandbox.state = {'items': [{'type': 'sky-picture', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **settings}]}
		dashboard.app.processEvents()
		item = next(c for c in sandbox.childPanels if isinstance(c, itemClass('sky-picture')))
		item.setRect(QRectF(0, 0, 240, 230))
		return item

	yield build
	for sandbox in made:
		for child in list(sandbox.childPanels):
			child.delete()
		sandbox.scene().removeItem(sandbox)


def ready(dashboard, item):
	end = time.monotonic() + 10
	while item._shown is None or item._shown['job'] != item._job():
		assert time.monotonic() < end, 'the sky was never painted'
		dashboard.app.processEvents()
		time.sleep(.005)
	return item._shown


def painted(item):
	image = QImage(240, 230, QImage.Format.Format_ARGB32)
	image.fill(QColor(0, 0, 0, 0))
	painter = QPainter(image)
	try:
		item.paint(painter, None)
	finally:
		painter.end()
	assert item._paintError is None
	return image


@pytest.mark.parametrize('sun', (None, -30, 0, 30))
def test_it_paints_with_or_without_readings(dashboard, built, sun):
	item = built(answers(sun=sun))
	ready(dashboard, item)
	assert painted(item).pixelColor(120, 20).alpha() > 150


def test_a_percentage_cover_is_read_as_percent(dashboard, built):
	item = built(answers(sun=30, cover=wu.Percentage(100, True)))
	assert item.reading('cover') == pytest.approx(100)
	assert ready(dashboard, item)['job'][4] == 100


def test_no_sun_at_night_and_no_moon_when_turned_off(dashboard, built):
	night = built(answers(sun=-30, cover=0), moon=False)
	assert ready(dashboard, night)['moon'] is None and ready(dashboard, night)['sun'] == 0


def test_small_steps_keep_the_same_picture(dashboard, built):
	item = built(answers(sun=30, cover=51))
	ready(dashboard, item)
	job = item._job()
	item._connected.clear()
	feed.installStandIn(answers(sun=31, cover=49))
	item.connectReadings()
	assert item._job() == job


def test_a_bad_key_is_only_a_warning(dashboard, built):
	def broken(key, onChange):
		raise ValueError(key)

	item = built(broken)
	ready(dashboard, item)
	painted(item)
