"""The text effect lab: a control changes the picture, the effects stack and reorder, a style shows only the
controls it reads, the exported YAML reads back to the same look, and Save PNG is 2x full colour.

The lab draws a real `Label` on its own stage (no dashboard, no plugin, no user config), so these run the same
window a person does, offscreen.
"""
import os
import time

import pytest

pytest.importorskip('PySide6')

import LevityDash  # noqa: F401  builds the QApplication
import yaml
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication  # noqa: E402

from LevityDash.devtools import text_effect_lab as lab  # noqa: E402
from LevityDash.lib.ui import text_effect  # noqa: E402
from LevityDash.lib.ui.font_axes import FontAxes  # noqa: E402


def _pump(seconds: float = 0.4) -> None:
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		QApplication.processEvents()
		time.sleep(0.005)


def _pumpUntil(condition, timeout: float = 30.0) -> None:
	"""A goo built on the CPU (no GPU) takes a few seconds, so wait for the result, not for a fixed time."""
	end = time.monotonic() + timeout
	while not condition() and time.monotonic() < end:
		_pump(0.1)


@pytest.fixture
def window():
	window = lab.TextEffectLab()
	window.show()
	_pump()
	yield window
	window.shutdown()
	window.close()


def _pixels(image: QImage) -> bytes:
	return bytes(image.constBits())


def test_typing_in_the_text_control_changes_the_picture(window):
	before = _pixels(window.grabPreview())
	window.textEdit.selectAll()
	QTest.keyClicks(window.textEdit, '72')
	_pump()
	assert window.state['text'] == '72'
	assert _pixels(window.grabPreview()) != before


def test_the_effects_list_stacks_reorders_and_shows_only_the_controls_a_style_reads(window):
	window.loadPreset('Milk clock')
	_pump()
	assert [row.spec['style'] for row in window.effectRows] == ['goo']   # the goo carries its own light and shadow
	window.addEffect('bevel')
	_pump()
	window.addEffect('shadow')
	_pump()
	assert [row.spec['style'] for row in window.effectRows] == ['goo', 'bevel', 'shadow']
	goo = window.effectRows[0].fields
	# every goo setting has a control; the field model's, not the ramp's
	assert set(goo) == {'model', 'spread', 'liquidity', 'viscosity', 'merge', 'round', 'erode', 'blur', 'blurShape', 'blurAspect',
	                    'finishCut', 'finishRange', 'smooth', 'supersample', 'shading', 'light', 'dome', 'relief', 'gloss', 'shine',
	                    'rim', 'ambient', 'strength', 'wobble', 'wobbleSize', 'wobbleSpeed', 'wobbleFrames', 'hover', 'hoverPeriod', 'core', 'coreDepth', 'coreAmount',
	                    'orbit', 'orbitRadius', 'orbitTop', 'orbitBottom',
	                    'tone', 'shade', 'cast', 'castSoftness', 'castColor', 'castStrength'}   # the goo's own lighting
	assert 'color' not in goo   # the ink is the label's own colour
	assert 'wobble' in window.effectRows[0].fields and 'softness' not in window.effectRows[0].fields
	window.effectRows[0].fields['model'].setCurrentText('ramp')   # the controls follow the model
	_pump()
	goo = window.effectRows[0].fields
	assert {'edge', 'cut', 'range'} <= set(goo) and not {'merge', 'round', 'finishCut', 'finishRange'} & set(goo)
	assert window.label.textEffect[0].model == 'ramp'
	bevel = window.effectRows[1].fields
	assert 'spread' in bevel and 'light' in bevel and 'wobble' not in bevel
	assert 'softness' in window.effectRows[2].fields and 'wobble' not in window.effectRows[2].fields

	window.effectRows[2]._up()  # the shadow above the bevel
	_pump()
	assert [row.spec['style'] for row in window.effectRows] == ['goo', 'shadow', 'bevel']
	assert [effect.style for effect in window.label.textEffect] == ['goo', 'shadow', 'bevel']

	window.effectRows[1].styleBox.setCurrentText('emboss')
	_pump()
	assert 'softness' not in window.effectRows[1].fields
	assert [effect.style for effect in window.label.textEffect] == ['goo', 'emboss', 'bevel']

	window.addEffect('extrude')
	_pump()
	assert [effect.style for effect in window.label.textEffect] == ['goo', 'emboss', 'bevel', 'extrude']
	window.removeEffect(1)
	_pump()
	assert [effect.style for effect in window.label.textEffect] == ['goo', 'bevel', 'extrude']


def test_the_fake_sun_moves_the_shadow(window):
	window.loadPreset('Shadow (sun)')   # a plain shadow: nothing but the sun can move this picture
	_pumpUntil(lambda: window.status.text().startswith('Ready') and not window._rendering)
	_pump()
	before = _pixels(window.grabPreview())
	window.hour.setValue(int(18 / 24 * window.hour.maximum()))
	_pumpUntil(lambda: _pixels(window.grabPreview()) != before)
	assert _pixels(window.grabPreview()) != before
	assert window.lightReadout.text().startswith('light: sun')


def test_a_ground_choice_repaints_the_stage(window):
	before = _pixels(window.grabPreview())
	window.setGround('light')
	_pump()
	assert window.state['ground'] == 'light'
	assert _pixels(window.grabPreview()) != before


def test_the_change_value_button_plays_the_goo_transition(window):
	window.loadPreset('Milk clock')
	# the lit goo takes a while to build on the CPU: let the preset settle first
	_pumpUntil(lambda: window.status.text().startswith('Ready') and not window._rendering
	           and not (window.textTimer.isActive() or window.fontTimer.isActive()))
	_pump()
	window.changeValue()
	# Apply now rather than on the queued timer: pumping events can block for longer than the whole transition while
	# the goo is built, and the animation would be over before it is looked at.
	window._applyTextNow()
	animator = window.label.textBox._changeAnimator
	assert animator is not None and animator.running
	assert window.label.text != '4:30'


def test_now_shows_a_live_clock(window):
	window.nowCheck.setChecked(True)
	_pump(0.1)
	assert not window.textEdit.isEnabled()
	assert window.label.text.strip()
	assert ':' in window.label.text
	window.nowCheck.setChecked(False)
	assert window.textEdit.isEnabled()


def test_the_export_reads_back_to_the_same_look(window):
	window.loadPreset('Milk clock')
	_pump()
	assert isinstance(yaml.safe_load(window.exportLevity())['items'][0]['text-effect'], dict)   # one effect: not a list
	window.addEffect('bevel')
	_pump()
	document = yaml.safe_load(window.exportLevity())
	item = dict(document['items'][0])
	assert item['type'] == 'text'
	effects = text_effect.parseAll(item['text-effect'])
	assert [effect.encode() for effect in effects] == [effect.encode() for effect in window.label.textEffect]
	assert FontAxes(item['font-axes']).spec == window.label.fontAxes.spec
	# only what differs from the defaults
	assert 'softness' not in item['text-effect'][0]
	assert item['text-effect'][1] == 'bevel'   # an entry that is all defaults is written as its name

	# and the same properties a dashboard reads build the same label
	from PySide6.QtCore import QRectF
	from PySide6.QtWidgets import QGraphicsView
	from LevityDash.devtools._studio_stage import DATA_PRESETS, StudioScene, StudioStage
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label

	view = QGraphicsView()
	scene = StudioScene(view)
	view.setScene(scene)
	scene.setSceneRect(QRectF(0, 0, *lab.STAGE))
	stage = StudioStage(scene, DATA_PRESETS['Generic 0-100'])
	stage.setRect(scene.sceneRect())
	item.pop('type')
	with stage.action_pool:
		other = Label(parent=stage, **item)
	_pump(0.2)
	try:
		assert other.text == '4:30'
		assert [effect.encode() for effect in other.textEffect] == [effect.encode() for effect in window.label.textEffect]
		assert other.fontAxes.spec == window.label.fontAxes.spec
	finally:
		scene.removeItem(stage)


def test_plain_text_exports_no_effect_and_no_change_animation(window):
	window.loadPreset('Plain text')
	_pump()
	item = yaml.safe_load(window.exportLevity())['items'][0]
	assert 'text-effect' not in item
	assert 'change-animation' not in item


def test_save_png_is_twice_the_stage_and_full_colour(window, tmp_path):
	image = window.grabPreview(2.0)
	assert (image.width(), image.height()) == (lab.STAGE[0] * 2, lab.STAGE[1] * 2)
	assert image.format() == QImage.Format.Format_ARGB32
	out = tmp_path / 'preview.png'
	assert image.save(str(out), 'PNG')
	back = QImage(str(out))
	assert (back.width(), back.height()) == (image.width(), image.height())
	assert back.format() != QImage.Format.Format_Indexed8


def test_a_rebuild_shows_a_busy_state_and_then_ready(window):
	# The effect stack rebuilds the label's path (a goo with wobble is ten frames), so the window has to say it is
	# working before it blocks the loop, and clear that when the picture is current.
	window.loadPreset('Milk clock')
	assert 'Rendering' in window.status.text()
	assert window.renderBar.isVisible()
	_pumpUntil(lambda: window.status.text().startswith('Ready'))
	assert window.status.text().startswith('Ready'), window.status.text()
	assert not window.renderBar.isVisible()


def test_every_preset_is_in_the_menu_and_builds_a_valid_effect():
	listed = [name for _, names in lab.PRESET_MENU for name in names]
	assert sorted(listed) == sorted(lab.PRESETS), 'every preset sits in one Presets submenu'
	assert len(listed) == len(set(listed))
	for name, preset in lab.PRESETS.items():
		for row in preset['effects']:
			effect = lab._effect(row)                      # the lab's own row -> TextEffect
			assert text_effect.parse(effect.encode()) == effect, name
		if 'ground' in preset:
			assert preset['ground'] in lab.GROUNDS, name


def test_a_preset_can_bring_its_ground(window):
	window.loadPreset('Letterpress')
	_pump(1.5)
	assert window.state['ground'] == 'light'
	assert window.state['font'] == 'Roboto'


def test_a_preset_without_a_ground_goes_back_to_the_one_picked_by_hand(window):
	window.setGround('sky')
	window.loadPreset('Letterpress')
	_pump(1.0)
	window.loadPreset('Candy')
	_pump(1.0)
	assert window.state['ground'] == 'sky'


def test_orbiter_controls_reach_the_exported_effect(window):
	window.loadPreset('Milk clock')
	_pump()
	spec = window.effectRows[0].spec
	spec.update(orbit=0.6, orbitTop=8.0, orbitBottom=0.0, orbitRadius=1.5)
	from LevityDash.devtools.text_effect_lab import _effect
	goo = _effect(spec).encode()
	assert goo['orbit'] == 0.6 and goo['orbit-top'] == 8.0 and goo['orbit-bottom'] == 0.0 and goo['orbit-radius'] == 1.5
	assert 'format: \'%-I:%M\'' in _clock_text(window)


def _clock_text(window) -> str:
	from PySide6.QtWidgets import QApplication
	window.copyClockItem()
	return QApplication.clipboard().text()
