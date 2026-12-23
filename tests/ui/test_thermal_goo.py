"""The thermal goo on a dashboard: no `thermal` key is the goo as it was, a comfortable temperature is too, and heat or
cold draws something else."""
import numpy as np
import pytest

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect, thermal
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


def test_a_hot_goo_has_a_gradient_and_no_frost(dashboard, sandbox):
	picture(sandbox, temperature=40, **COMFORT)
	layer = picture.layer
	assert layer.effect.style == 'goo' and layer.effect.thermal is not None
	assert layer._thermal.overlay['gradient'] and 'frost' not in layer._thermal.overlay and layer._thermal.solid is None


def test_a_comfortable_goo_keeps_the_effect_as_written(dashboard, sandbox):
	picture(sandbox, temperature=17, **COMFORT)
	layer = picture.layer
	assert layer._thermal is None and layer.effect is layer._base and layer.effect.core is None
	assert layer.item._thermalAxes is None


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


def _hexes(image):
	"""The colours of the opaque pixels of a picture as a float array (n, 3), 0..1."""
	from PySide6.QtGui import QImage
	image = image.convertToFormat(QImage.Format.Format_RGBA8888)
	rgba = np.frombuffer(bytes(image.constBits()), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width()]
	rgba = rgba[rgba[..., 3] > 250][:, :3].astype(np.float32) / 255
	return rgba


def test_a_hot_goo_carries_a_lava_gradient_across_the_glyphs(dashboard, sandbox):
	image, _ = picture(sandbox, temperature=45, **COMFORT)
	px = _hexes(image)
	assert len(px) > 500
	lum = px @ np.array([0.2126, 0.7152, 0.0722], np.float32)
	assert lum.max() - lum.min() > 0.3 and px.std(axis=0).max() > 0.1          # a gradient, not a flat fill
	assert (px[:, 0] >= px[:, 2] - 0.02).mean() > 0.97                           # red-orange-yellow: never blue or purple


def test_the_roundness_changes_the_outline_the_effect_is_built_from(dashboard, sandbox):
	lightlib.override(lightlib.Light(135, 35, 1, 'sun'))

	def build(temperature):
		effect = {**GOO, 'thermal': {'temperature': temperature, **COMFORT}}
		label = labelIn(sandbox, '88', **{'text-effect': effect, 'font': 'Allo Variable', 'font-axes': {'wght': 800, 'ROND': 100}})
		label.textBox._thermalStill = True
		label.textBox.textEffect = (text_effect.parse(effect),)
		return label.textBox, label.textBox._effectLayers[0]

	comfy, _ = build(17)
	own = comfy.path()
	cold, layer = build(-20)
	assert cold._thermalAxes['ROND'] == 0.0 and layer._thermal.rond == 0.0 and cold._thermalAxes['wght'] == 560.0
	assert cold.path() != own and cold._axisSettings()['ROND'] == 0.0 and cold._axisSettings(own=True)['ROND'] == 100 and cold._axisSettings()['wght'] == 560.0 and cold._axisSettings(own=True)['wght'] == 800
	back, layer = build(17)
	assert back._thermalAxes is None and back.path() == own and layer._thermal is None     # back at comfort the outline is the label's own


def test_thermal_without_a_temperature_follows_the_label():
	setting = thermal.parse({})
	assert setting.follow and thermal.parse({'temperature': 'value'}).follow
	assert not thermal.parse({'temperature': 31}).follow
	assert thermal.parse(setting.encode()).follow


def test_thermal_follow_reads_the_items_own_reading():
	from types import SimpleNamespace
	from unitcorn import Temperature
	from LevityDash.lib.ui.frontends.PySide.texteffect import TextEffectLayer
	setting = thermal.parse({})
	layer = TextEffectLayer.__new__(TextEffectLayer)
	for value, expected in ((Temperature.Fahrenheit(86), 30.0), (21.5, 21.5), (None, None), ('--', None), (float('nan'), None)):
		layer.item = SimpleNamespace(value=value)
		got = layer._thermalTemperature(setting)
		assert got == expected if expected is None else abs(got - expected) < 0.01
