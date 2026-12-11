"""The thermal goo on a dashboard: no `thermal` key is the goo as it was, a comfortable temperature is too, and heat or
cold draws something else."""
import numpy as np
import pytest

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text

@pytest.fixture
def sandbox(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '30%'})
	yield box
	if box.scene() is not None:
		box.scene().removeItem(box)
	lightlib.override(None)


def labelIn(box, text, **extra):
	box.state = {'items': [{'type': 'text', 'text': text, 'margins': '0px', 'alignment': 'Center',
	                        'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **extra}]}
	label = next(item for item in box.childItems() if isinstance(item, Label))
	Text.updateTransform.__wrapped__(label.textBox, updatePath=True, reason='test')
	return label


def effectChildren(box):
	return [c for layer in box._effectLayers for c in layer.children]


GOO = {'style': 'goo', 'spread': 0.02, 'rim': 0.1, 'dome': 0.1}


def picture(sandbox, **thermal):
	lightlib.override(lightlib.Light(135, 35, 1, 'sun'))
	effect = {**GOO, **({'thermal': thermal} if thermal else {})}
	label = labelIn(sandbox, '10:42', **{'text-effect': effect})
	label.textBox._thermalStill = True
	label.textBox.textEffect = (text_effect.parse(effect),)
	child = effectChildren(label.textBox)[0]
	image = child.pixmap().toImage()
	picture.layer = label.textBox._effectLayers[0]
	return image, child


def bytesOf(image):
	return bytes(image.constBits())


COMFORT = {'comfort-low': 12, 'comfort-high': 22}


def test_no_thermal_key_and_a_comfortable_temperature_draw_the_same_goo(dashboard, sandbox):
	plain, _ = picture(sandbox)
	comfy, _ = picture(sandbox, temperature=17, **COMFORT)
	assert plain.size() == comfy.size() and bytesOf(plain) == bytesOf(comfy)


def test_a_hot_goo_and_a_mildly_cold_one_are_drawn_differently_from_the_plain_goo(dashboard, sandbox):
	plain, _ = picture(sandbox)
	hot, _ = picture(sandbox, temperature=40, **COMFORT)
	cold, _ = picture(sandbox, temperature=2, **COMFORT)
	assert bytesOf(hot) != bytesOf(plain) and bytesOf(cold) != bytesOf(plain) and bytesOf(hot) != bytesOf(cold)
	assert picture.layer._thermal is not None and picture.layer.effect.style == 'goo'


def test_a_hot_goo_has_a_glowing_core_and_no_overlay(dashboard, sandbox):
	picture(sandbox, temperature=40, **COMFORT)
	layer = picture.layer
	assert layer.effect.style == 'goo' and layer.effect.core is not None and layer.effect.thermal is not None
	assert not layer._thermal.overlay and layer._thermal.solid is None


def test_a_comfortable_goo_keeps_the_effect_as_written(dashboard, sandbox):
	picture(sandbox, temperature=17, **COMFORT)
	layer = picture.layer
	assert layer._thermal is None and layer.effect is layer._base and layer.effect.core is None


def test_a_very_cold_goo_is_the_plain_bevel_style_with_a_frosted_sheen(dashboard, sandbox):
	lightlib.override(lightlib.Light(135, 35, 1, 'sun'))
	effect = {**GOO, 'thermal': {'temperature': -20, **COMFORT}}
	label = labelIn(sandbox, '-20', **{'text-effect': effect})
	label.textBox._thermalStill = True
	label.textBox.textEffect = (text_effect.parse(effect),)
	layer = label.textBox._effectLayers[0]
	assert layer.effect.style == 'bevel' and layer.effect.spread == 0.0 and layer._thermal.solid is not None
	assert layer.effect is not layer._base and layer._base.style == 'goo'       # the effect as written is kept
	from PySide6.QtWidgets import QGraphicsPixmapItem
	assert any(isinstance(c, QGraphicsPixmapItem) for c in layer.children)     # the frost sheen
