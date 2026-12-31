"""`lava-ice`: what a label asks for, and where the baked number goes. Drawing it: `test_lava_ice_picture.py`."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRectF
from unitcorn.temperature import Celsius, Fahrenheit

from LevityDash.lib.ui import lava_ice
from LevityDash.lib.ui.frontends.PySide import thermalpicture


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


def test_stone_is_opt_in_and_keeps_the_anchors():
	assert lava_ice.decode(True).stone is False
	assert lava_ice.decode({'stone': True}).stone is True
	spec = lava_ice.decode({'stone': True})
	assert (spec.lavaFrom, spec.iceUntil) == (30.0, 1.0)
	written = {'lava-from': '90°F', 'ice-until': '28°F', 'stone': True}
	made = lava_ice.decode(written)
	assert made.stone is True and made.lavaFrom == pytest.approx(32.2, abs=0.1) and made.iceUntil == pytest.approx(-2.2, abs=0.1)
	assert made.encode() == written


@pytest.mark.parametrize('wrong', [{'stone': 1}, {'stone': 'yes'}, {'stone': None}])
def test_stone_takes_a_bool_only(wrong):
	with pytest.raises(ValueError, match='lava-ice stone is true or false'):
		lava_ice.decode(wrong)


def test_stone_look_covers_the_mild_range_only_when_asked():
	plain = lava_ice.decode(True)
	assert lava_ice.read('72°', 22.2, plain) is None
	stone = lava_ice.decode({'stone': True})
	assert lava_ice.read('72°', 22.2, stone) == (72, 'f', '°', 'rock')
	assert lava_ice.read('62°', 16.7, stone)[3] == 'rock'
	assert lava_ice.read('84°', 28.9, stone)[3] == 'rock'      # 68-86 draws the same rock, its cracks glowing
	assert lava_ice.read('44°', 6.7, stone)[3] == 'rock'
	assert lava_ice.read('43°', 6.1, stone)[3] == 'rock'      # one block all the way down to clear ice
	assert lava_ice.read('40°', 4.4, stone)[3] == 'rock'
	assert lava_ice.read('26°', -3.3, stone)[3] == 'rock'
	assert lava_ice.read('90°', 32.2, stone)[3] == 'lava'
	assert lava_ice.read('98°', 36.7, stone)[3] == 'lava'
	assert lava_ice.read('12°', -11.1, stone)[3] == 'ice'
	assert lava_ice.read('2°', -16.7, stone)[3] == 'ice'
	assert lava_ice.read('72.5°', 22.5, stone) is None
	custom = lava_ice.decode({'lava-from': '90°F', 'ice-until': '28°F', 'stone': True})
	assert lava_ice.read('90°', 32.3, custom)[3] == 'lava'
	assert lava_ice.read('80°', 26.7, custom)[3] == 'rock'
	assert lava_ice.read('60°', 15.6, custom)[3] == 'rock'
	assert lava_ice.read('36°', 2.2, custom)[3] == 'rock'
	assert lava_ice.read('28°', -2.2, custom)[3] == 'rock'
	assert lava_ice.read('20°', -6.7, custom)[3] == 'rock'
	assert lava_ice.read('2°', -16.7, custom)[3] == 'ice'


def test_digits_stand_on_the_labels_line_as_tall_as_it():
	ink = QRectF(100, 50, 400, 100)
	box = thermalpicture.place(ink, (0.6, 2.0))
	unit = box.height() / thermalpicture.FIELD_H
	assert unit * thermalpicture.TALL == pytest.approx(100)
	assert box.y() + thermalpicture.BASELINE * unit == pytest.approx(ink.bottom())
	assert box.x() + 1.3 * unit == pytest.approx(ink.center().x())


def test_wide_digits_shrink_to_the_labels_width_and_keep_the_aligned_end():
	ink = QRectF(100, 50, 120, 100)
	box = thermalpicture.place(ink, (0.6, 2.0), align=0.0)
	unit = box.width() / thermalpicture.FIELD_W
	assert 1.4 * unit == pytest.approx(120 * thermalpicture.SPARE)
	assert box.x() + 0.6 * unit == pytest.approx(100)
	box = thermalpicture.place(ink, (0.6, 2.0), align=1.0)
	assert box.x() + 2.0 * unit == pytest.approx(220)


def test_three_digits_stay_inside_the_labels_box():
	box = thermalpicture.place(QRectF(0, 0, 400, 100), (0.2, 2.2), align=0.0, room=150)
	assert 2.0 * box.width() / thermalpicture.FIELD_W == pytest.approx(150)


def test_one_digit_is_as_tall_as_the_label_when_its_box_has_room():
	box = thermalpicture.place(QRectF(0, 0, 60, 100), (0.8, 1.7), align=0.5, room=300)
	assert box.height() / thermalpicture.FIELD_H * thermalpicture.TALL == pytest.approx(100)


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


def test_the_text_does_not_animate_under_a_number_that_is_up(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	label = Text(dashboard.scene.base, '98°')
	label._builtText, label._lavaIceUp = '98°', True
	assert label._changeBefore() is None
