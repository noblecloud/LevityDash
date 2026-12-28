"""A key that loses its reading (its plugin published None) leaves the board: no old number, needle, fill, marker or
condition stays up, and everything comes back with the next reading."""
import pytest

from LevityDash import LevityDashboard
from LevityDash.lib import valuesource
from LevityDash.lib.stateful import Unset
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime
from LevityDash.lib.valuesource import installStandIn, openValueSource

KEY = 'ev.charge.level'
FULL = {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}


@pytest.fixture
def mock(dashboard):
	saved = valuesource._standIn
	installStandIn(None)
	plugin = LevityDashboard.plugins.get('Mock')
	plugin.publish({KEY: 65.0})
	try:
		yield plugin
	finally:
		plugin.publish({KEY: 65.0})
		installStandIn(saved)


def _display(dashboard, item):
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	sandbox.state = {'items': [{'name': 'it', 'key': KEY, 'geometry': FULL, **item}]}
	dashboard.app.processEvents()
	return sandbox, next(c for c in sandbox.childPanels if isinstance(c, Realtime)).display


def _wait(dashboard, test, message):
	dashboard.wait_until(test, message=message)


def test_text(dashboard, mock):
	sandbox, display = _display(dashboard, {'type': 'realtime.text'})
	text = display.valueTextBox.textBox
	_wait(dashboard, lambda: text.text.startswith('65'), 'the reading shows')
	mock.publish({KEY: None})
	_wait(dashboard, lambda: text.text == '-', 'the text empties')
	mock.publish({KEY: 40.0})
	_wait(dashboard, lambda: text.text.startswith('40'), 'the text comes back')


def test_gauge(dashboard, mock):
	sandbox, gauge = _display(dashboard, {'type': 'realtime.gauge', 'display': {
		'range': {'min': 0, 'max': 100}, 'fill': {'color': '#ffffff'},
		'markers': [{'value': KEY, 'type': 'dot'}], 'sub-label': {'value': KEY}}})
	text = gauge.valueLabel.textBox
	marker, = gauge._markerItems
	_wait(dashboard, lambda: text.text.startswith('65') and gauge._subItem._hasValue, 'the reading shows')
	assert gauge.needle.isVisible() and gauge._fillItem.isVisible() and marker.isVisible()
	mock.publish({KEY: None})
	_wait(dashboard, lambda: text.text == '-' and gauge._subItem._text == '', 'the number empties')
	assert not gauge.needle.isVisible() and not gauge._fillItem.isVisible() and not marker.isVisible()
	# The very same number again is a change: it was gone.
	mock.publish({KEY: 65.0})
	_wait(dashboard, lambda: text.text.startswith('65'), 'the number comes back')
	assert gauge.needle.isVisible() and gauge._fillItem.isVisible() and marker.isVisible()


@pytest.mark.parametrize('style', ['bar', 'battery', 'thermometer', 'pips'])
def test_bar(dashboard, mock, style):
	from PySide6.QtGui import QImage, QPainter
	sandbox, bar = _display(dashboard, {'type': 'realtime.bar', 'display': {
		'range': {'min': 0, 'max': 100}, 'style': style, 'fill': {'color': '#ff0000'}, 'pointer': {'type': 'dot', 'color': '#ff0000'},
		'track': {'color': '#0000ff'}, 'value': {'color': '#ffffff'}}})

	def red() -> int:
		image = QImage(200, 100, QImage.Format.Format_ARGB32)
		image.fill(0)
		painter = QPainter(image)
		rect = bar.rect()
		painter.scale(200 / rect.width(), 100 / rect.height())
		bar.paintBar(painter)
		painter.end()
		return sum(1 for x in range(0, 200, 4) for y in range(0, 100, 4) if (c := image.pixelColor(x, y)).red() > 200 and c.green() < 60 and c.alpha() > 200)

	_wait(dashboard, lambda: bar.hasReading and round(float(bar.value) * 100) == 65, 'the reading arrives')
	assert red() > 5
	mock.publish({KEY: None})
	_wait(dashboard, lambda: not bar.hasReading, 'the bar hears that it is gone')
	assert red() == 0
	mock.publish({KEY: 65.0})
	_wait(dashboard, lambda: bar.hasReading, 'the reading is back')
	assert red() > 5


def test_value_source_and_condition(dashboard, mock):
	source = openValueSource(f'{KEY}')
	got = []
	source.subscribe(got.append)
	_wait(dashboard, lambda: got, 'the reading arrives')
	mock.publish({KEY: None})
	_wait(dashboard, lambda: got[-1] is None, 'the subscriber hears None')
	assert source.get() is Unset
	source.release()

	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	sandbox.state = {'items': [{'type': 'group', 'name': 'only', 'when': KEY, 'geometry': FULL, 'items': []}]}
	card = sandbox.childPanels[0]
	mock.publish({KEY: 65.0})
	_wait(dashboard, card.isVisible, 'the condition holds')
	mock.publish({KEY: None})
	_wait(dashboard, lambda: not card.isVisible(), 'the condition falls with its reading')
