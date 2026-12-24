"""`lava-ice`: what a label asks for, and where the Quick board puts the baked number. Drawing it needs a GPU or llvmpipe (devtools/quick_board.py)."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRectF
from unitcorn.temperature import Celsius, Fahrenheit

from LevityDash.lib.ui import lava_ice
from LevityDash.lib.ui.frontends.PySide.canvas import quickthermal


def test_off_unless_asked_for():
	assert lava_ice.decode(None) is None and lava_ice.decode(False) is None
	made = lava_ice.decode(True)
	assert (made.lavaFrom, made.iceUntil) == (30.0, 1.0) and made.encode() is True


def test_limits_take_any_unit_and_come_back_as_written():
	written = {'lava-from': '95°F', 'ice-until': -2}
	made = lava_ice.decode(written)
	assert made.lavaFrom == pytest.approx(35) and made.iceUntil == -2 and made.encode() == written


@pytest.mark.parametrize('wrong', [{'lava': 3}, 'hot', {'lava-from': 0, 'ice-until': 5}, {'lava-from': 'warm'}])
def test_mistakes_are_named(wrong):
	with pytest.raises(ValueError, match='lava-ice|thermal'):
		lava_ice.decode(wrong)


def test_celsius_is_found_inside_an_observation_and_never_guessed():
	wrapped = SimpleNamespace(value=SimpleNamespace(value=Fahrenheit(98.0)))
	assert lava_ice.celsiusOf(wrapped) == pytest.approx(36.67, abs=0.01)
	assert lava_ice.celsiusOf(Celsius(-3.0)) == pytest.approx(-3)
	assert lava_ice.celsiusOf(98.0) is None and lava_ice.celsiusOf('98') is None and lava_ice.celsiusOf(None) is None


def test_reading_picks_the_look_and_the_unit():
	spec = lava_ice.decode(True)
	assert lava_ice.read('98°', 36.7, spec) == (98, 'f', '°', 'lava')
	assert lava_ice.read('37', 36.7, spec) == (37, 'c', '', 'lava')
	assert lava_ice.read('−4°', -20.0, spec) == (-4, 'f', '°', 'ice')
	assert lava_ice.read('72°', 22.2, spec) is None
	assert lava_ice.read('98.4°', 36.9, spec) is None and lava_ice.read('...', 36.9, spec) is None and lava_ice.read('98°', None, spec) is None


def test_digits_stand_on_the_labels_line_as_tall_as_it():
	ink = QRectF(100, 50, 400, 100)
	box = quickthermal.place(ink, (0.6, 2.0))
	unit = box.height() / quickthermal.FIELD_H
	assert unit * quickthermal.TALL == pytest.approx(100)
	assert box.y() + quickthermal.BASELINE * unit == pytest.approx(ink.bottom())
	assert box.x() + 1.3 * unit == pytest.approx(ink.center().x())


def test_wide_digits_shrink_to_the_labels_width_and_keep_the_aligned_end():
	ink = QRectF(100, 50, 120, 100)
	box = quickthermal.place(ink, (0.6, 2.0), align=0.0)
	unit = box.width() / quickthermal.FIELD_W
	assert 1.4 * unit == pytest.approx(120 * quickthermal.SPARE)
	assert box.x() + 0.6 * unit == pytest.approx(100)
	box = quickthermal.place(ink, (0.6, 2.0), align=1.0)
	assert box.x() + 2.0 * unit == pytest.approx(220)


def test_three_digits_stay_inside_the_labels_box():
	box = quickthermal.place(QRectF(0, 0, 400, 100), (0.2, 2.2), align=0.0, room=150)
	assert 2.0 * box.width() / quickthermal.FIELD_W == pytest.approx(150)


def test_one_digit_is_as_tall_as_the_label_when_its_box_has_room():
	box = quickthermal.place(QRectF(0, 0, 60, 100), (0.8, 1.7), align=0.5, room=300)
	assert box.height() / quickthermal.FIELD_H * quickthermal.TALL == pytest.approx(100)


def test_labels_take_the_key(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '30%'})
	place = {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}
	box.state = {'items': [{'type': 'text', 'text': '98°', 'geometry': place, 'lava-ice': {'lava-from': '90°F'}}, {'type': 'text', 'text': '98°', 'geometry': place}]}
	asked, plain = [item for item in box.childItems() if isinstance(item, Label)]
	assert asked.textBox._lavaIce.lavaFrom == pytest.approx(32.2, abs=0.1) and plain.textBox._lavaIce is None
	assert asked.state['lava-ice'] == {'lava-from': '90°F'} and 'lava-ice' not in plain.state
	dashboard.scene.removeItem(box)


def _values(item, **asked):
	"""A `ThermalValues` without a board: only what it knows about ``item``."""
	values = quickthermal.ThermalValues.__new__(quickthermal.ThermalValues)
	values.spots, values.asked = {}, {'a': lava_ice.Reading(**asked)}
	return values


def test_a_number_keeps_its_place_until_the_next_one_is_baked():
	from PySide6.QtGui import QPainterPath
	from PySide6.QtWidgets import QGraphicsPathItem

	class Label(QGraphicsPathItem):
		_changeAnimator = None
		align = SimpleNamespace(asQtAlignment=quickthermal.Qt.AlignmentFlag.AlignCenter)

	def outline(width):
		path = QPainterPath()
		path.addRect(QRectF(0, 0, width, 100))
		return path
	label = Label(outline(200))
	made = {'look': 'ice', 'text': '31°', 'ink': [0.6, 2.0]}
	values = _values(label, number=31, unit='f', sign='°', look='ice')
	at = values._spot('a', label, made)[0]
	label.setPath(outline(60))                    # the label already says 8°
	values.asked['a'] = lava_ice.Reading(8, 'f', '°', 'ice')
	assert values._spot('a', label, made)[0] == at
	label._changeAnimator = SimpleNamespace(running=True)
	values.asked['a'] = lava_ice.Reading(31, 'f', '°', 'ice')
	assert values._spot('a', label, made)[0] == at   # a piece of a change animation is not the number either


def test_the_text_does_not_animate_under_a_number_that_is_up(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	label = Text(dashboard.scene.base, '98°')
	label._builtText, label._lavaIceUp = '98°', True
	assert label._changeBefore() is None
