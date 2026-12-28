"""The bar meter: loading, placing values on the track, saving, and releasing value sources."""
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from LevityDash.lib.plugins.computed import computedEngine
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.bar import Bar, _niceStep
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.track import LineTrack

KEY = 'environment.temperature.temperature'
EXPR = 'max(environment.temperature.temperature, today)'


def _bar(dashboard, display, key=KEY, width='60%', height='20%'):
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': width, 'height': height})
	sandbox.state = {'items': [{
		'type': 'realtime.bar', 'name': 'b', 'key': key,
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'display': {'range': {'min': 0, 'max': 100}, **display},
	}]}
	dashboard.app.processEvents()
	panel = next(c for c in sandbox.childPanels if isinstance(c, Realtime))
	return sandbox, panel, panel.display


def _paint(bar) -> QImage:
	"""The bar's own paint pass on a blank image, so a test can look at pixels without a scene render."""
	rect = bar.rect()
	image = QImage(int(rect.width()) + 4, int(rect.height()) + 4, QImage.Format.Format_ARGB32)
	image.fill(0)
	painter = QPainter(image)
	painter.translate(2 - rect.left(), 2 - rect.top())
	bar.paintBar(painter)
	painter.end()
	return image


def _red(image: QImage) -> int:
	return sum(1 for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)
		if (c := image.pixelColor(x, y)).red() > 200 and c.green() < 60 and c.alpha() > 200)


def _ink(image: QImage) -> int:
	return sum(1 for x in range(0, image.width(), 3) for y in range(0, image.height(), 3) if image.pixelColor(x, y).alpha())


def test_nice_step():
	assert _niceStep(100) == 20
	assert _niceStep(12) == 2
	assert _niceStep(1) == 0.2
	assert _niceStep(0) == 1


def test_line_track_runs_both_ways():
	from PySide6.QtCore import QPointF
	up = LineTrack(QPointF(10, 100), QPointF(10, 0))
	assert up.pointAt(0.25) == QPointF(10, 75)
	assert up.normalAt(0.5) == QPointF(1, 0), 'a standing bar has its `after` side on the right'
	across = LineTrack(QPointF(0, 5), QPointF(100, 5))
	assert across.normalAt(0.5) == QPointF(0, 1), 'a lying bar has its `after` side below'


def test_bar_loads_and_draws(dashboard):
	sandbox, panel, bar = _bar(dashboard, {'caption': 'Test', 'fill': {'color': '#ff8a3d'}, 'value-label': {'position': 'end'}})
	assert isinstance(bar, Bar) and panel.subtag == 'bar'
	bar.value = 40.0
	assert _ink(_paint(bar)) > 50
	sandbox.scene().removeItem(sandbox)


def test_a_bar_with_no_range_in_the_file_still_draws(dashboard):
	"""`range` is a saved property: a percentage bar uses the default one, so a save writes no range at all and
	nothing is decoded on load. Every reader of `_range` then raised, and the bar drew nothing - warning `Bar ...
	not drawn: AttributeError("'Bar' object has no attribute '_range'")` on every repaint."""
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '20%'})
	sandbox.state = {'items': [{
		'type': 'realtime.bar', 'name': 'b', 'key': 'environment.clouds.cover.low',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'display': {'fill': {'color': '#ff8a3d', 'weight': '100%'}, 'value-label': {'visible': False}},
	}]}
	dashboard.app.processEvents()
	panel = next(c for c in sandbox.childPanels if isinstance(c, Realtime))
	bar = panel.display
	assert bar._range is not None
	bar.value = 0.5
	assert _ink(_paint(bar)) > 50
	sandbox.scene().removeItem(sandbox)


def test_fill_end_follows_the_value(dashboard):
	sandbox, panel, bar = _bar(dashboard, {'fill': {'color': '#ff0000'}, 'value-label': {'visible': False}})
	bar.value = 25.0
	narrow = _red(_paint(bar))
	bar.value = 75.0
	wide = _red(_paint(bar))
	assert wide > narrow, 'more of the track is filled at 75 than at 25'
	sandbox.scene().removeItem(sandbox)


def test_every_style_and_orientation_paints(dashboard):
	for display in ({'style': 'battery'}, {'style': 'thermometer'}, {'orientation': 'vertical'},
					{'fill': {'color': '#fff', 'segments': 8, 'gap': '4%'}}, {'pointer': {'type': 'dot'}},
					{'major': {'interval': 25, 'labels': True}, 'minor': {'count': 5}},
					{'value-label': {'position': 'inside'}}, {'value-label': {'position': 'above'}}):
		sandbox, panel, bar = _bar(dashboard, display, height='40%')
		bar.value = 60.0
		assert _ink(_paint(bar)) > 20, f'{display} drew nothing'
		sandbox.scene().removeItem(sandbox)


def test_zone_colours_the_fill_by_position(dashboard):
	zones = [{'to': 50, 'color': '#ff0000'}, {'from': 50, 'color': '#00ff00'}]
	sandbox, panel, bar = _bar(dashboard, {'zones': zones, 'fill': {'color': 'zone'}})
	assert bar._zoneColorAt(0.25).name() == '#ff0000'
	assert bar._zoneColorAt(0.75).name() == '#00ff00'
	sandbox.scene().removeItem(sandbox)


def test_round_trip(dashboard):
	display = {
		'orientation': 'vertical', 'style': 'battery', 'track': {'weight': '20%', 'cap': 'flat'},
		'fill': {'to': 50, 'color': '#ff8a3d', 'segments': 5},
		'zones': [{'to': 50, 'color': '#ff0000'}], 'markers': [{'value': 20, 'type': 'dot'}],
		'pointer': {'type': 'triangle'}, 'major': {'interval': 25, 'labels': True},
		'value-label': {'position': 'end'}, 'caption': 'Charge',
	}
	sandbox, panel, bar = _bar(dashboard, display)
	state = bar.state
	for key, value in display.items():
		assert state[key] == value, key
	assert panel.subtag == 'bar'
	sandbox.scene().removeItem(sandbox)


def test_bad_specs_never_raise(dashboard):
	sandbox, panel, bar = _bar(dashboard, {
		'zones': [{'to': 'x', 'color': '#fff'}, {'color': None}, 'junk'],
		'fill': {'cap': 'pointy'},
		'markers': [{'value': True}, {'value': 5, 'type': 'star'}, 'junk'],
		'major': {'side': 'sideways'}, 'caption': 7,
	})
	bar.value = 10.0
	_paint(bar)
	assert not bar._zones and bar._fill is None and not bar._markers
	sandbox.scene().removeItem(sandbox)


def test_fill_follows_source_and_releases(dashboard):
	engine = computedEngine()
	sandbox, panel, bar = _bar(dashboard, {'range': {'min': -20, 'max': 120}, 'fill': {'from': 0, 'to': EXPR}})
	assert bar._pending == {('fill', 'to')}, 'no value yet: the fill is hidden'
	key = bar._bindings[0][1].source.key
	assert engine.refcount(key) >= 1
	before = engine.refcount(key)
	bar.fill = None
	assert engine.refcount(key) == before - 1, 'dropping the fill releases its source'
	assert not bar._bindings
	sandbox.scene().removeItem(sandbox)


def _layoutWeight(bar) -> float:
	image = QImage(10, 10, QImage.Format.Format_ARGB32)
	painter = QPainter(image)
	try:
		return bar._layout(painter)['weight']
	finally:
		painter.end()


def test_a_bound_track_zone_fill_and_pointer_size_follow_a_value_and_save_their_specs(dashboard):
	from LevityDash.lib import valuesource
	from LevityDash.lib.valuesource import installStandIn
	from statekit.binding import Constant
	bound = lambda a, b: {'of': 'a.b', 'from': [0, 100], 'to': [a, b]}
	saved = valuesource._standIn
	installStandIn(lambda value, label='', effect='': Constant(50))
	try:
		display = {'track': {'weight': bound(0.1, 0.5)},
			'zones': [{'from': 0, 'to': 50, 'color': '#f00', 'weight': bound(0.1, 0.3)}],
			'fill': {'weight': bound(0.2, 0.4)}, 'pointer': {'type': 'dot', 'size': bound(0.2, 0.6)}}
		sandbox, panel, bar = _bar(dashboard, display)
		plain = None
		try:
			state = bar.encodedState()
			assert state['track']['weight'] == display['track']['weight']
			assert state['zones'][0]['weight'] == display['zones'][0]['weight']
			assert state['fill']['weight'] == display['fill']['weight']
			assert state['pointer']['size'] == display['pointer']['size']
			_paint(bar)
			width = _layoutWeight(bar)
			sandbox2, panel2, plain = _bar(dashboard, {'track': {'weight': 0.3}})
			assert width == pytest.approx(_layoutWeight(plain))
		finally:
			sandbox.scene().removeItem(sandbox)
			if plain is not None:
				sandbox2.scene().removeItem(sandbox2)
	finally:
		installStandIn(saved)


def test_bound_bar_tick_and_label_sizes_follow_a_value(dashboard):
	from LevityDash.lib import valuesource
	from LevityDash.lib.valuesource import installStandIn
	from statekit.binding import Constant
	bound = lambda a, b: {'of': 'a.b', 'from': [0, 100], 'to': [a, b]}
	saved = valuesource._standIn
	installStandIn(lambda value, label='', effect='': Constant(50))
	try:
		display = {'major': {'length': bound(0.1, 0.3), 'width': bound(0.02, 0.06), 'labels': True, 'size': bound(0.1, 0.2)},
			'value-label': {'size': bound(0.2, 0.4)}, 'markers': [{'value': 40, 'size': bound(0.1, 0.5)}]}
		sandbox, panel, bar = _bar(dashboard, display)
		try:
			assert _ink(_paint(bar)) > 0
			state = bar.encodedState()
			assert state['major']['length'] == display['major']['length']
			assert state['value-label']['size'] == display['value-label']['size']
			assert state['markers'][0]['size'] == display['markers'][0]['size']
		finally:
			sandbox.scene().removeItem(sandbox)
	finally:
		installStandIn(saved)


def test_a_bar_with_no_range_takes_the_arriving_class_limits(dashboard):
	"""A dashboard that writes no `range` (a percentage bar, the battery cards) gets one from the data's own
	class. Built while the class was still unknown it defaulted to 0 to 100, where a 0.99 charge fills one
	percent of the track; the class arrives with the first value and the range must follow it."""
	from unitcorn.others import BatteryPercentage

	sandbox, panel, bar = _bar(dashboard, {'fill': {'color': '#ff0000'}, 'value-label': {'visible': False}})
	bar._rangeValue = None  # as if the file wrote no range at all
	bar._valueClass = float
	assert float(bar._range.round_to or 0) >= 0  # the default range exists before any value
	bar.value = BatteryPercentage(0.99)
	assert bar.valueClass is BatteryPercentage
	assert float(bar._range.max) == pytest.approx(1.0)
	assert bar._t(bar.value) == pytest.approx(0.99)
	sandbox.scene().removeItem(sandbox)


def test_a_value_of_the_same_class_does_not_build_the_range_again(dashboard):
	"""`updateSlot` sets the class on every update: each one used to drop the range and make another (a range, its
	state, an ActionPool and a DeepChainMap) for the next read, +434 of each in an hour on a battery bar."""
	from unitcorn.others import BatteryPercentage

	sandbox, panel, bar = _bar(dashboard, {'fill': {'color': '#ff0000'}, 'value-label': {'visible': False}})
	bar._rangeValue = None
	bar._valueClass = float
	bar.value = BatteryPercentage(0.5)
	first = bar._range
	for i in range(5):
		bar.value = BatteryPercentage(0.5 + i / 20)
		bar.valueClass = BatteryPercentage
		assert bar._range is first
	sandbox.scene().removeItem(sandbox)


def test_a_bare_range_is_read_in_the_unit_of_the_value_class_that_arrives(dashboard):
	"""`max: 100` on a 0-1 percentage (a battery) is 100%, not 100 whole units.

	A bar whose key is not resolved when it loads reads its range with no value class, so the authored
	numbers stay bare; the first value names the class, and the range must follow it or a 71% battery
	fills 0.7% of the track."""
	from unitcorn import Measurement
	from unitcorn.others import BatteryPercentage

	sandbox, panel, bar = _bar(dashboard, {'fill': {'color': '#ff0000'}, 'value-label': {'visible': False}})
	bar._valueClass = float
	bar._range._min, bar._range._max = Measurement(0), Measurement(100)
	bar.value = BatteryPercentage(0.71)
	assert bar.valueClass is BatteryPercentage
	assert type(bar._range._max) is BatteryPercentage and float(bar._range._max) == pytest.approx(1.0)
	assert float(bar._range.max) == pytest.approx(1.0)
	assert bar._t(BatteryPercentage(0.71)) == pytest.approx(0.71)
	# A range already in a real unit is left alone.
	bar._range._max = BatteryPercentage(0.5)
	bar._range.adoptValueClass(BatteryPercentage)
	assert float(bar._range._max) == pytest.approx(0.5)
	sandbox.scene().removeItem(sandbox)
