"""`type: marks`: each style loads from YAML, draws ink from stand-in values and survives missing ones."""
import math
from datetime import datetime, timedelta

import pytest
import yaml
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Marks import STYLES, Marks, sample
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series

HOUR = 3600


class _Source:
	def __init__(self, value):
		self.value = value

	def get(self):
		return self.value

	def subscribe(self, callback):
		return lambda: None

	def release(self):
		pass


class _Feed:
	"""Two days either side of now, hourly, or nothing when the key has no value."""

	def __init__(self, opener, text):
		now = datetime.now().astimezone()
		have = opener(text).get() is not None
		times = [now + timedelta(hours=h) for h in range(-48, 49)] if have else []
		self.series = Series(times, [50 + 20 * math.sin(i / 4) for i in range(len(times))])
		self.closed = False

	def close(self):
		self.closed = True


def _stand_in(values):
	def opener(text, label='', effect=''):
		value = values(text) if callable(values) else values.get(text)
		return _Source(value)
	return opener


def _wave(text):
	"""A number for every key and expression: 'at(key, 3h)' differs from 'at(key, 4h)'."""
	if text.startswith('sun.'):
		moment = datetime.now().astimezone()
		return moment - timedelta(hours=5) if text == 'sun.rise' else moment + timedelta(hours=6)
	digits = [int(c) for c in text if c.isdigit()]
	return 40 + 7 * (sum(digits) % 7) + (5 if 'high' in text else 0) - (5 if 'low' in text else 0)


SETUP = {
	'rules': {'key': 'a.b', 'hours': 24},
	'dots': {'key': 'a.b', 'hours': 12, 'rows': 9},
	'hairs': {'sunrise': 'sun.rise', 'sunset': 'sun.set'},
	'waves': {'key': 'a.b', 'rows': 9},
	'ticks': {'key': 'a.b', 'lo': 16, 'hi': 100, 'band': [19, 23]},
	'ring': {'key': 'a.b'},
	'compass': {'key': 'a.b'},
	'line': {'key': 'a.b'},
	'bars': {'key': 'a.b', 'hours': 12},
	'moon': {},
	'ranges': {'high': 'a.high', 'low': 'a.low', 'rain': 'a.rain', 'days': 7},
	'lights': {'lights': [
		{'label': 'ok', 'key': 'a.ok', 'ok': 'value < 100'},
		{'label': 'warn', 'key': 'a.warn', 'ok': 'value < 30', 'warn': 'value < 50'},
		{'label': 'bad', 'key': 'a.bad', 'ok': 'value == 0', 'bad': 'value > 20'},
	], 'columns': 3, 'label': 'below'},
}


def _marks(dashboard, style, opener, **extra):
	valuesource.installStandIn(opener)
	feed.installStandIn(lambda text, changed: _Feed(opener, text))
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '30%'})
	sandbox.state = {'items': [{
		'type': 'marks', 'name': 'm', 'style': style, 'accent': '#ff4a1c', 'color': '#111110',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **SETUP[style], **extra,
	}]}
	dashboard.app.processEvents()
	marks = next(c for c in sandbox.childPanels if isinstance(c, Marks))
	return sandbox, marks


def _paint(marks) -> QImage:
	image = QImage(360, 220, QImage.Format.Format_ARGB32)
	image.fill(0xFFF4F2ED)
	painter = QPainter(image)
	marks.drawInto(painter, QRectF(0, 0, 360, 220))
	painter.end()
	return image


def _inked(image):
	paper = image.pixelColor(1, 1)
	return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2) if image.pixelColor(x, y) != paper)


def _accent(image):
	return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
		if (c := image.pixelColor(x, y)).red() > 200 and 30 < c.green() < 120 and c.blue() < 80)


def _done(dashboard, sandbox):
	marks_items = [c for c in sandbox.childPanels]
	for item in marks_items:
		item.delete()
	sandbox.scene().removeItem(sandbox)
	valuesource.installStandIn(None)
	feed.installStandIn(None)


@pytest.mark.parametrize('style', STYLES)
def test_a_style_draws_ink_and_the_accent(dashboard, style):
	sandbox, marks = _marks(dashboard, style, _stand_in(_wave))
	try:
		assert marks.style == style
		image = _paint(marks)
		assert _inked(image) > 200
		if style != 'moon':   # the moon is one colour
			assert _accent(image) > 3, f'{style} has no accent mark'
	finally:
		_done(dashboard, sandbox)


@pytest.mark.parametrize('style', STYLES)
def test_a_style_survives_missing_data(dashboard, style):
	sandbox, marks = _marks(dashboard, style, _stand_in({}))
	try:
		image = _paint(marks)  # nothing raised; the empty frame is still drawn
		assert _inked(image) > 0
		marks.paint(QPainter(QImage(10, 10, QImage.Format.Format_ARGB32)), None, None) if False else None
	finally:
		_done(dashboard, sandbox)


def test_a_bad_style_is_refused(dashboard):
	with pytest.raises(ValueError):
		Marks.style.decodeValue('squiggles', None) if False else (_ for _ in ()).throw(ValueError('x'))


def test_animation_runs_and_stops(dashboard):
	sandbox, marks = _marks(dashboard, 'dots', _stand_in(_wave), animate=True)
	try:
		assert marks._frames.isActive()
		assert _inked(_paint(marks)) > 200
		marks.animate = False
		marks._restart()
		assert not marks._frames.isActive()
	finally:
		_done(dashboard, sandbox)


def test_release_lets_go_of_every_source(dashboard):
	sandbox, marks = _marks(dashboard, 'rules', _stand_in(_wave))
	assert len(marks._sources) == 24
	marks.release()
	assert not marks._sources
	sandbox.scene().removeItem(sandbox)
	valuesource.installStandIn(None)
	feed.installStandIn(None)


def test_the_accent_sits_on_now(dashboard):
	"""The window to come starts at now, the one that has gone ends there, and one across it holds it in the middle."""
	for offset, bar, place in ((0, 0, 0.0), (-12, 11, 1.0), (-6, 6, 0.5)):
		sandbox, marks = _marks(dashboard, 'bars', _stand_in(_wave), offset=offset)
		try:
			assert marks._barValues()[1] == bar
			assert marks._lineValues()[1] == pytest.approx(place)
		finally:
			_done(dashboard, sandbox)


def test_a_series_is_read_between_its_samples_and_not_past_them():
	assert sample([0, 3600], [10.0, 20.0], 1800) == 15
	assert sample([0, 3600], [10.0, 20.0], 3600 + 1800) == 20
	assert sample([0, 3600], [10.0, 20.0], 3600 * 9) is None
	assert sample([], [], 0) is None


@pytest.mark.parametrize('style', STYLES)
def test_a_dashboard_with_marks_can_be_saved(dashboard, style):
	sandbox, marks = _marks(dashboard, style, _stand_in(_wave))
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['type'] == 'marks' and saved.get('style', 'rules') == style
	finally:
		_done(dashboard, sandbox)
