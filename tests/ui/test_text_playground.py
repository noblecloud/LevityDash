"""The text playground: every style and look is pickable and renders, every look's controls follow its module's
SETTINGS, the settings YAML round-trips `TextEffect.parse`, and the live controls (text, font, ink, light,
ground, reset, animation) reach the real label.

It runs the same window a person does, offscreen, with a smaller stage so the looks build quickly.
"""
import os
import time

import pytest

pytest.importorskip('PySide6')

import LevityDash  # noqa: F401  builds the QApplication
import yaml
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication  # noqa: E402

from LevityDash.devtools import text_playground as tp  # noqa: E402
from LevityDash.lib.ui import text_effect, textlooks  # noqa: E402
from LevityDash.lib.ui.frontends.PySide import fireflies  # noqa: E402

STAGE = (440, 260)


def _pump(seconds: float = 0.1) -> None:
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		QApplication.processEvents()
		time.sleep(0.005)


@pytest.fixture
def window():
	window = tp.Playground(stage=STAGE)
	window.show()
	assert window.settle(30)
	yield window
	window.shutdown()
	window.close()
	_pump(0.05)


def _pixels(image: QImage) -> bytes:
	return bytes(image.constBits())


def _parsed(block) -> tuple:
	return text_effect.parseAll(block) or ()


# -- the picker --

def test_the_picker_covers_every_style_look_alias_and_stacked_case(window):
	labels = window.effectLabels()
	assert 'none' in labels
	for style in text_effect.STYLES:
		assert style in labels, style
	for look in textlooks.LOOKS:
		assert look in labels, look
	for alias in textlooks.ALIASES:
		assert alias in labels, alias
	for stacked in tp.STACKED:
		assert stacked[0] in labels
	# every catalogue entry is selectable by its own label
	for index, label in enumerate(labels):
		assert window.effectIndex(label) == index
	with pytest.raises(KeyError):
		window.effectIndex('not an effect')


def test_the_listing_names_every_effect_and_look_setting():
	text = tp.listText()
	for label, _ in tp.EFFECTS:
		assert label in text
	for look in textlooks.LOOKS:
		module = textlooks.load(look)
		for key in module.SETTINGS:
			assert key in text


# -- every entry renders through the real pipeline --

def test_every_effect_selects_renders_is_visible_and_round_trips(window):
	for label, spec in tp.EFFECTS:
		window.selectEffect(label)
		assert window.settle(90.0), f'{label}: did not settle'
		expected = text_effect.parseAll(spec) or ()
		assert tuple(window.label.textEffect or ()) == expected, label
		assert window.hasVisibleEffect(), f'{label}: rendered nothing'
		block = yaml.safe_load(window.settingsYaml())['text-effect']
		assert _parsed(block) == expected, f'{label}: settings YAML does not round-trip'
		# the effect has a real render label: a time and a GPU/CPU note
		text = window.renderLabel.text()
		assert text.startswith('render:') and ' ms · ' in text
		if any(effect.isLook for effect in expected):
			# a look replaces the letters with its picture (an overlay stacks over them instead)
			layers = list(window.label.textBox._effectLayers)
			for effect, layer in zip(expected, layers):
				if effect.isLook and not effect.isOverlay:
					item = layer.__dict__.get('_lookItem')
					assert item is not None and not item.pixmap().isNull(), f'{label}: no look picture'
					assert window.label.textBox._lookInk, f'{label}: the letters still paint over the look'
			if any(effect.isOverlay for effect in expected):
				fields = [field for field in window._liveFields() if field.scene() is not None]
				assert fields and all(field._dots for field in fields), f'{label}: no fireflies field'
		assert not window.status.text().startswith('error'), f'{label}: {window.status.text()}'


def test_stacked_overlays_are_whisked_to_the_end(window):
	# [fireflies, moss] and [moss, fireflies] are the same stack on the board; the overlay is always last.
	window.selectEffect('moss + fairy (count 8)')
	assert window.settle(60.0)
	effects = tuple(window.label.textEffect)
	assert [effect.style for effect in effects] == ['moss', 'fireflies']
	assert effects[-1].isOverlay and not effects[0].isOverlay
	window.selectEffect('shadow + fireflies (count 8)')
	assert window.settle(60.0)
	effects = tuple(window.label.textEffect)
	assert [effect.style for effect in effects] == ['shadow', 'fireflies']
	assert effects[-1].isOverlay


# -- parameters come from the module SETTINGS --

def test_look_parameters_default_to_module_settings_with_ranges(window):
	for look in textlooks.LOOKS:
		window.selectEffect(look, apply=False)
		controls = window._paramControls[0]
		module = textlooks.load(look)
		assert set(module.SETTINGS) <= set(controls), f'{look}: missing controls'
		assert 'light' in controls
		for key, setting in module.SETTINGS.items():
			default, low, high = setting[0], setting[1], setting[2]
			control = controls[key]
			assert control.default == (str(default) if isinstance(default, str) else float(default)), f'{look}.{key} default'
			assert control.value == control.default, f'{look}.{key} value'
			if isinstance(default, (int, float)) and not isinstance(default, bool) and isinstance(low, (int, float)) and isinstance(high, (int, float)):
				assert control.low <= float(default) <= control.high, f'{look}.{key} outside its range'
				assert control.low <= low and control.high >= high, f'{look}.{key} range clipped'
		if getattr(module, 'ORBIT', False):
			for key, *_ in tp.ORBIT_FIELDS:
				assert key in controls, f'{look}: missing {key}'
	# the aliases name the variant, and the rest of the controls are the fireflies module's
	for alias, (look, preset) in textlooks.ALIASES.items():
		window.selectEffect(alias, apply=False)
		controls = window._paramControls[0]
		assert controls['style'].value == preset['style']
		assert set(textlooks.load(look).SETTINGS) <= set(controls)


def test_style_parameters_and_goo_controls_are_built_from_their_defaults(window):
	window.selectEffect('shadow')
	controls = window._paramControls[0]
	assert {'depth', 'softness', 'strength', 'color', 'light'} <= set(controls)
	assert controls['depth'].default == pytest.approx(text_effect.DEFAULT_DEPTH['shadow'])
	assert controls['softness'].default == pytest.approx(text_effect.DEFAULT_SOFTNESS)
	window.selectEffect('bevel')
	assert 'spread' in window._paramControls[0] and 'softness' not in window._paramControls[0]
	window.selectEffect('goo')
	goo = window._paramControls[0]
	for key in ('model', 'spread', 'liquidity', 'viscosity', 'blur', 'blur-shape', 'finish-cut', 'shading', 'gloss',
	            'shine', 'rim', 'ambient', 'relief', 'wobble', 'wobble-speed', 'wobble-frames', 'cast', 'orbit'):
		assert key in goo, key


def test_a_parameter_change_reaches_the_effect_and_the_yaml(window):
	window.selectEffect('shadow')
	assert window.settle(30.0)
	window.setParam('depth', 0.12)
	window.setParam('strength', 1.5)
	window.setParam('color', '#223344')
	assert window.settle(30.0)
	effect = window.label.textEffect[0]
	assert effect.depth == pytest.approx(0.12) and effect.strength == pytest.approx(1.5) and effect.color == '#223344'
	block = yaml.safe_load(window.settingsYaml())['text-effect']
	assert _parsed(block) == (effect,)
	# a colour that is not one is refused and keeps the last good effect
	bad = window._paramControls[0]['color']
	bad.setValue('not-a-colour', emit=True)
	assert window.label.textEffect[0].color == '#223344'
	bad.setValue('#445566', emit=True)
	assert window.settle(30.0) and window.label.textEffect[0].color == '#445566'
	assert not window.status.text().startswith('error')


def test_look_parameters_change_the_picture(window):
	window.selectEffect('wood')
	assert window.settle(60.0)
	before = _pixels(window.previewImage(0.5))
	assert window._paramControls[0]['build'].value == 'logs'
	window.setParam('build', 'lumber')
	window.setParam('knots', 1.0)
	assert window.settle(60.0)
	effect = window.label.textEffect[0]
	assert dict(effect.look)['build'] == 'lumber' and dict(effect.look)['knots'] == 1.0
	assert _pixels(window.previewImage(0.5)) != before


# -- text, font, ink, light, ground --

def test_text_font_ink_light_and_ground_reach_the_label_and_redraw(window):
	window.selectEffect('shadow')
	assert window.settle(30.0)
	before = _pixels(window.previewImage(0.5))

	window.set_text('12:45')
	assert window.settle(30.0)
	assert window.label.textBox.text == '12:45'
	after_text = _pixels(window.previewImage(0.5))
	assert after_text != before

	window.set_font(wght=900, rond=40, size=50)
	assert window.settle(30.0)
	assert window.wghtValue == 900 and window.rondValue == 40 and window.sizeValue == 50
	data = yaml.safe_load(window.settingsYaml())
	assert data['font-axes']['wght'] == 900 and data['font-axes']['ROND'] == 40
	after_font = _pixels(window.previewImage(0.5))
	assert after_font != after_text

	window.set_ink('#ffcc00')
	assert window.settle(30.0)
	assert yaml.safe_load(window.settingsYaml())['color'] == '#ffcc00'
	after_ink = _pixels(window.previewImage(0.5))
	assert after_ink != after_font

	window.set_light('night')
	assert window.settle(30.0)
	assert window.lightName == 'night' and 'light=night' in window.settingsYaml()
	after_light = _pixels(window.previewImage(0.5))
	assert after_light != after_ink

	window.set_ground('grid')
	assert window.groundName == 'grid' and 'ground=grid' in window.settingsYaml()
	assert _pixels(window.previewImage(0.5)) != after_light
	assert window.settle(10.0)


def test_the_grounds_and_lights_are_all_offered_and_paint(window):
	assert set(window.lightBox.itemText(i) for i in range(window.lightBox.count())) == set(tp.LIGHTS)
	assert set(window.groundBox.itemText(i) for i in range(window.groundBox.count())) == set(tp.GROUNDS)
	window.selectEffect('none')
	assert window.settle(10.0)
	previous = None
	for ground in tp.GROUNDS:
		window.set_ground(ground)
		_ = QApplication.processEvents()
		image = window.previewImage(0.3)
		assert not image.isNull() and image.width() > 0
		if previous is not None and ground not in ('card',):
			assert _pixels(image) != previous, ground
		previous = _pixels(image)


# -- output, copy, reset --

def test_copy_settings_puts_the_yaml_on_the_clipboard(window):
	window.selectEffect('cloud')
	window.setParam('puff', 0.4)
	window.setParam('shade', 0.8)
	text = window.copySettings()
	assert QApplication.clipboard().text() == text
	data = yaml.safe_load(text)
	assert data['text-effect']['style'] == 'cloud' and data['text-effect']['puff'] == 0.4
	parsed = _parsed(data['text-effect'])
	assert len(parsed) == 1 and parsed[0].style == 'cloud' and dict(parsed[0].look)['puff'] == 0.4
	# the label has not finished rendering the new cloud yet; wait before comparing it to its own effect
	assert window.settle(60.0)
	assert parsed == tuple(window.label.textEffect)


def test_reset_restores_every_default(window):
	window.selectEffect('moss + fairy (count 8)')
	window.set_text('9:41')
	window.set_font(wght=400, rond=0, size=40)
	window.set_ink('#ff0000')
	window.set_light('night')
	window.set_ground('grid')
	assert window.settle(60.0)
	window.reset()
	assert window.settle(30.0)
	assert window.effectBox.currentText() == tp.DEFAULT_EFFECT
	assert window.textValue == tp.DEFAULT_TEXT and window.textEdit.text() == tp.DEFAULT_TEXT
	assert window.fontFamily == tp.DEFAULT_FONT and window.wghtValue == tp.DEFAULT_AXES['wght']
	assert window.rondValue == tp.DEFAULT_AXES['ROND'] and window.sizeValue == tp.DEFAULT_SIZE
	assert window.inkValue == tp.DEFAULT_INK
	assert window.lightName == tp.DEFAULT_LIGHT and window.groundName == tp.DEFAULT_GROUND
	assert window.playing and not window.still and window.timeSlider.value == 0
	data = window.settingsDict()
	assert data['text'] == tp.DEFAULT_TEXT
	assert data['text-effect'] == 'shadow'
	assert 'font-axes' not in data and 'font' not in data and 'color' not in data
	assert window.renderLabel.text().startswith('render:')


# -- animation --

def test_play_pause_time_and_fps_drive_the_real_fireflies_field(window):
	window.selectEffect('moss + fairy (count 8)')
	assert window.settle(60.0)
	fields = window._liveFields()
	assert fields and all(field._dots for field in fields)
	assert 'animated:' in window.animInfo.text() and 'fireflies field' in window.animInfo.text()
	timer = fireflies._timer
	assert timer is not None and timer.isActive()
	window.togglePlay()
	assert not window.playing and not timer.isActive()
	window.togglePlay()
	assert window.playing and timer.isActive()
	window.fpsSlider.setValue(6, emit=True)
	assert window.animFps == 6 and all(abs(field._fps - 6) <= 1e-6 for field in window._allFields())
	window.timeSlider.setValue(1.5, emit=True)
	assert not window.playing and window.timeSlider.value == pytest.approx(1.5)
	window.stillCheck.setChecked(True)
	assert window.still and not window.playing and window.timeSlider.value == 0
	window.stillCheck.setChecked(False)
	assert not window.still and window.playing and timer.isActive()
	window.setPlaying(True)


def test_a_still_look_says_it_is_still_and_an_overlay_says_it_animates(window):
	window.selectEffect('cloud')
	assert window.settle(90.0)
	assert 'still' in window.animInfo.text().lower()
	window.selectEffect('shadow + fireflies (count 8)')
	assert window.settle(60.0)
	assert 'animated:' in window.animInfo.text()


def test_shot_writes_a_png(window, tmp_path):
	window.selectEffect('shadow')
	assert window.settle(30.0)
	path = tmp_path / 'shot.png'
	assert window.shot(str(path))
	image = QImage(str(path))
	assert not image.isNull() and image.width() > 0 and image.height() > 0


def test_list_mode_prints_and_exits(capsys):
	assert tp.main(['--list']) == 0
	out = capsys.readouterr().out
	assert 'cloud' in out and 'puff' in out and 'shadow' in out
