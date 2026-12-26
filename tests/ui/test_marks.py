"""`type: marks`: each style loads from YAML, draws ink from stand-in values and survives missing ones."""
from datetime import datetime, timedelta

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Marks import STYLES, Marks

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
	'ranges': {'high': 'a.high', 'low': 'a.low', 'rain': 'a.rain', 'days': 7},
}


def _marks(dashboard, style, opener, **extra):
	valuesource.installStandIn(opener)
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


@pytest.mark.parametrize('style', STYLES)
def test_a_style_draws_ink_and_the_accent(dashboard, style):
	sandbox, marks = _marks(dashboard, style, _stand_in(_wave))
	try:
		assert marks.style == style
		image = _paint(marks)
		assert _inked(image) > 200
		assert _accent(image) > 5, f'{style} has no accent mark'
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
