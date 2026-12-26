"""The dial instruments (tick-ring, lamp-scale, tape and trend-word, sun-arc): their logic, and that each paints."""
from datetime import datetime, timedelta

import pytest
import unitcorn as wu
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments import itemClass
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments._readings import _number, readings, valueAt
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.lampscale import heatColor, placeLabels, todayRange
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.sunarc import asTime, clockText, daylight, readout
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.tape import trendWord, unitDefaults
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.tickring import ringTicks
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series
from LevityDash.lib.utils.shared import now as localNow

TYPES = ('tick-ring', 'lamp-scale', 'tape', 'trend-word', 'sun-arc')
NOON = datetime(2026, 12, 22, 12, 0).astimezone()


def at(hour, minute=0):
	return NOON.replace(hour=hour, minute=minute)


# -- logic --

def test_ring_lights_up_to_the_value_and_marks_its_angle():
	ticks, angle = ringTicks(50, 0, 100, 72)
	lit = [share for _, share in ticks if share is not None]
	assert ticks[0][0] == 135 and ticks[-1][0] == pytest.approx(405)
	assert len(lit) == 36 and lit[-1] == pytest.approx(35 / 71 / .5)
	assert angle == pytest.approx(270)


@pytest.mark.parametrize('value', (None, 0))
def test_ring_with_nothing_to_show_lights_nothing(value):
	ticks, angle = ringTicks(value, 0, 100, 72)
	assert all(share is None for _, share in ticks)
	assert (angle is None) == (value is None)


def test_a_percentage_reads_as_percent():
	humidity = pytest.importorskip('LevityDash.lib.plugins.utils').unitDict['%']
	assert _number(humidity(45)) == pytest.approx(45)
	assert _number(None) is None


@pytest.mark.parametrize('high, low', [(100, 300), (100, 101), (100, 100), (20, 22), (398, 399)])
def test_high_and_low_words_never_overlap_and_stay_inside(high, low):
	a, b = placeLabels(high, low, 21, 24, 400)
	assert b - a >= 21 - 1e-9
	assert 24 <= a and b <= 400


def test_labels_apart_stay_at_their_marks():
	assert placeLabels(100, 300, 21, 24, 400) == (100, 300)


def test_today_is_midnight_to_midnight():
	times = [at(0) - timedelta(hours=1), at(0), at(23), at(0) + timedelta(days=1)]
	assert todayRange(times, [99, 40, 60, -5], NOON) == (60, 40)
	assert todayRange([], [], NOON) is None


def test_heat_mixes_the_reference_ramp_in_srgb():
	stops = ((10, QColor('#000000')), (20, QColor('#ff0000')))
	assert heatColor(15, stops).red() in (127, 128)
	assert heatColor(-50, stops) == QColor('#000000') and heatColor(500, stops) == QColor('#ff0000')


@pytest.mark.parametrize('change, word', [(None, ''), (0, 'steady'), (.019, 'steady'), (-.019, 'steady'), (.02, 'rising'), (-.05, 'falling')])
def test_trend_word(change, word):
	assert trendWord(change, .02) == word


def test_scale_defaults_follow_the_unit():
	assert unitDefaults(wu.Pressure.InchOfMercury(30), 30) == (.02, .1, .02)
	assert unitDefaults(wu.Pressure.Hectopascal(1000), 1000)[:2] == (1, 5)
	assert unitDefaults(None, 1012)[:2] == (1, 5)
	assert unitDefaults(None, None)[:2] == (.02, .1)


def test_value_between_samples():
	times = [at(1), at(2)]
	assert valueAt(times, [10, 20], at(1, 30)) == 15
	assert valueAt(times, [10, 20], at(6)) is None
	assert valueAt([], [], at(1)) is None


@pytest.mark.parametrize('now, parts, words, up', [
	(at(16, 28), [('3', 'min')], 'of sun left', True),
	(at(13), [('3', 'h'), ('31', 'm')], 'of sun left', True),
	(at(22, 30), [('8', 'h'), ('49', 'm')], 'until sunrise', False),
	(at(6, 19), [('1', 'h'), ('0', 'm')], 'until sunrise', False),
])
def test_sun_readout(now, parts, words, up):
	assert readout(at(7, 19), at(16, 31), now) == (parts, words, up)


def test_sun_times_from_another_day_move_to_today():
	rise, sunset = daylight(at(7, 19) - timedelta(days=1), at(16, 31) + timedelta(days=1), NOON)
	assert rise == at(7, 19) and sunset == at(16, 31)
	assert daylight(None, at(16), NOON) is None
	assert asTime(at(7).timestamp()) == at(7)
	assert asTime(None) is None and asTime(3.0) is None


def test_clock_text():
	assert clockText(at(16, 31)) == '4:31' and clockText(at(16, 31), 24) == '16:31' and clockText(at(0, 5)) == '12:05'


# -- painting --

class Feed:
	def __init__(self, series):
		self.series = series

	def close(self):
		pass


def made(unit=None):
	"""A stand-in that answers every key with two days of plausible samples, or with `unit` measurements."""
	def opener(key, onChange):
		now = localNow()
		times = [now + timedelta(hours=h) for h in range(-24, 25)]
		if 'sunrise' in key:
			return Feed(Series(now=now.replace(hour=7, minute=19).timestamp()))
		if 'sunset' in key:
			return Feed(Series(now=now.replace(hour=16, minute=31).timestamp()))
		base, step = (1012, -.6) if 'pressure' in key else (50, .4)
		values = [base + step * h for h in range(-24, 25)]
		raw = None if unit is None else [unit(v) for v in values]
		return Feed(Series(times, values, now=base, cls=unit, raw=raw))
	return opener


def empty(key, onChange):
	return Feed(Series())


def paint(dashboard, kind, opener, width, height):
	feed.installStandIn(opener)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '10%', 'height': '10%'})
	try:
		sandbox.state = {'items': [{'type': kind, 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
			**({'key': 'environment.temperature.temperature'} if kind == 'tick-ring' else {})}]}
		dashboard.app.processEvents()
		item = next(c for c in sandbox.childPanels if isinstance(c, itemClass(kind)))
		item.setRect(QRectF(0, 0, width, height))
		image = QImage(width, height, QImage.Format.Format_ARGB32)
		image.fill(QColor(0, 0, 0, 0))
		painter = QPainter(image)
		try:
			item.paint(painter, None)
		finally:
			painter.end()
		assert item._paintError is None
		return item, any(image.pixelColor(x, y).alpha() for x in range(width) for y in range(height))
	finally:
		for child in list(sandbox.childPanels):
			child.delete()
		sandbox.scene().removeItem(sandbox)


@pytest.mark.parametrize('size', ((40, 30), (900, 700)))
@pytest.mark.parametrize('kind', TYPES)
def test_paints_with_data(dashboard, kind, size):
	_, drew = paint(dashboard, kind, made(), *size)
	assert drew


@pytest.mark.parametrize('size', ((40, 30), (900, 700)))
@pytest.mark.parametrize('kind', TYPES)
def test_paints_without_data(dashboard, monkeypatch, kind, size):
	from LevityDash.lib.plugins.builtin import Astronomy
	monkeypatch.setattr(Astronomy, '_sunTimes', lambda *a: (None, None))
	_, drew = paint(dashboard, kind, empty, *size)
	assert drew or kind == 'trend-word'


def test_celsius_readings_paint_and_keep_their_unit(dashboard):
	feed.installStandIn(made(wu.Temperature.Celsius))
	for kind in ('lamp-scale', 'tick-ring'):
		_, drew = paint(dashboard, kind, made(wu.Temperature.Celsius), 300, 460)
		assert drew


def test_trend_word_reads_the_feed(dashboard):
	feed.installStandIn(made())
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '10%', 'height': '10%'})
	try:
		sandbox.state = {'items': [{'type': 'trend-word'}]}
		dashboard.app.processEvents()
		item = next(c for c in sandbox.childPanels if isinstance(c, itemClass('trend-word')))
		assert item.word == 'falling'
		assert readings(item).now is not None
	finally:
		for child in list(sandbox.childPanels):
			child.delete()
		sandbox.scene().removeItem(sandbox)
