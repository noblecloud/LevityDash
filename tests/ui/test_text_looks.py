"""The text looks on a label (`text-effect: cloud`...): parsing, the worker's picture, its cache and the light.

A small fake stands in for the `cloud` module, so no test waits on a real look."""
import importlib
import sys
import types

import numpy as np
import pytest
from PySide6.QtTest import QTest

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect, textlooks
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text

NAME = 'LevityDash.lib.ui.textlooks.cloud'


@pytest.fixture
def fake(monkeypatch):
	"""The fake look; `calls` lists what each render was given, and `broken` makes it raise."""
	module = types.ModuleType(NAME)
	module.REACH = (0.1, 0.2, 0.1, 0.1)
	module.SETTINGS = {'puff': (0.3, 0.0, 1.0, 'how puffy'), 'tint': ('', None, None, 'a colour')}
	module.calls, module.broken = [], False

	def render(canvas, puff, tint):
		module.calls.append((canvas.shape, puff, tint, canvas.light))
		if module.broken:
			raise RuntimeError('broken on purpose')
		out = np.zeros((*canvas.shape, 4), np.float32)
		out[..., :] = canvas.mask[..., None]
		return out

	module.render = render
	import LevityDash.lib.ui.textlooks as package
	monkeypatch.setitem(sys.modules, NAME, module)
	monkeypatch.setattr(package, 'cloud', module, raising=False)
	return module


# -- the spec (Qt-free) --

def test_parse_and_encode(fake):
	effect = text_effect.parse({'style': 'cloud', 'puff': 0.4, 'light': 'top', 'tint': '#19e3ff'})
	assert effect.isLook and effect.look == (('puff', 0.4), ('tint', '#19e3ff')) and effect.light == 'top'
	assert not effect.usesSun
	assert text_effect.parse(effect.encode()) == effect
	assert hash(effect) == hash(text_effect.parse(effect.encode()))
	plain = text_effect.parse('cloud')
	assert plain.encode() == 'cloud' and plain.usesSun
	assert [e.style for e in text_effect.parseAll(['shadow', 'cloud'])] == ['shadow', 'cloud']


@pytest.mark.parametrize('written, says', [
	({'style': 'cloud', 'depth': 0.1}, 'takes style, light, puff, tint'),
	({'style': 'cloud', 'fluff': 1}, 'takes style, light, puff, tint'),
	({'style': 'cloud', 'puff': 2}, 'between 0 and 1'),
	({'style': 'cloud', 'puff': 'lots'}, 'must be a number'),
	({'style': 'cloud', 'tint': 3}, 'is text'),
	({'style': 'cloud', 'light': 'lamp'}, 'light must be'),
	('cloud 0.1', 'has no depth'),
	('fog', 'cloud'),
])
def test_parse_rejects(fake, written, says):
	with pytest.raises(ValueError, match=says):
		text_effect.parse(written)


# -- on a dashboard --

@pytest.fixture
def looks(dashboard, fake):
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	lookpicture._cache.clear()
	lookpicture._cacheSize = 0
	lookpicture._failed.clear()
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '30%'})
	yield types.SimpleNamespace(box=box, module=lookpicture, fake=fake, app=dashboard.app)
	lookpicture.wait(dashboard.app, 5)
	if box.scene() is not None:
		box.scene().removeItem(box)
	lightlib.override(None)


def labelIn(looks, text='72', **extra):
	looks.box.state = {'items': [{'type': 'text', 'text': text, 'margins': '0px', 'alignment': 'Center',
	                              'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **extra}]}
	label = next(item for item in looks.box.childItems() if isinstance(item, Label))
	Text.updateTransform.__wrapped__(label.textBox, updatePath=True, reason='test')
	return label.textBox


def land(looks):
	assert looks.module.wait(looks.app, 10), 'the picture never landed'


def show(looks, text, string):
	text.value = string
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	land(looks)
	return text._effectLayers[0]._lookItem.pixmap().toImage()


def test_the_picture_lands_and_the_letters_stop_painting(looks):
	from PySide6.QtCore import Qt
	text = labelIn(looks, **{'text-effect': {'style': 'cloud', 'puff': 0.5}})
	assert text.brush().style() != Qt.BrushStyle.NoBrush   # plain letters until then
	land(looks)
	layer = text._effectLayers[0]
	assert layer.children == [layer._lookItem] and text._lookInk
	assert text.brush().style() == Qt.BrushStyle.NoBrush
	assert looks.fake.calls[-1][1] == 0.5
	# the picture holds the outline: it sits around the letters' own box
	shown = layer._lookItem.mapRectToParent(layer._lookItem.boundingRect())
	assert shown.contains(text.path().boundingRect())


def test_the_picture_has_the_pixels_of_the_screen(looks, monkeypatch):
	"""On a 2x screen a look is made at twice the size, or its fine detail is lost."""
	monkeypatch.setattr(looks.module, 'MAX_LOOK_PIXELS', 100_000_000)
	text = labelIn(looks, **{'text-effect': 'cloud'})
	land(looks)
	layer = text._effectLayers[0]
	monkeypatch.setenv('LEVITY_RENDER_SCALE', '1')
	one = looks.module._job(layer)
	monkeypatch.setenv('LEVITY_RENDER_SCALE', '2')
	two = looks.module._job(layer)
	assert two.scale == pytest.approx(2 * one.scale)
	assert two.w == pytest.approx(2 * one.w, abs=6)


def test_the_pixel_budget(looks, monkeypatch):
	monkeypatch.setattr(looks.module, 'MAX_LOOK_PIXELS', 2000)
	text = labelIn(looks, **{'text-effect': 'cloud'})
	land(looks)
	h, w = looks.fake.calls[-1][0]
	assert w * h <= 2000 and text._lookInk


def test_going_back_to_a_value_makes_nothing_new(looks):
	text = labelIn(looks, '71', **{'text-effect': 'cloud'})
	land(looks)
	show(looks, text, '72')
	made = len(looks.fake.calls)
	show(looks, text, '71')
	assert len(looks.fake.calls) == made


def test_a_look_that_raises_leaves_plain_letters(looks):
	from PySide6.QtCore import Qt
	looks.fake.broken = True
	text = labelIn(looks, **{'text-effect': 'cloud'})
	land(looks)
	assert not text._lookInk and text.brush().style() != Qt.BrushStyle.NoBrush
	assert not text._effectLayers[0].children


def test_taking_the_look_away_gives_the_letters_back(looks):
	from PySide6.QtCore import Qt
	text = labelIn(looks, **{'text-effect': 'cloud'})
	land(looks)
	text.setTextEffect(None)
	assert not text._lookInk and text.brush().style() != Qt.BrushStyle.NoBrush


def test_the_light_rebuilds_only_past_a_step(looks):
	lightlib.override(lightlib.Light(120.0, 40.0, 1.0, 'sun', 40.0))
	text = labelIn(looks, **{'text-effect': 'cloud'})
	land(looks)
	layer = text._effectLayers[0]
	made = len(looks.fake.calls)
	lightlib.override(lightlib.Light(120.1, 40.0, 1.0, 'sun', 40.0))
	layer.refresh()
	assert not looks.module.busy() and len(looks.fake.calls) == made
	lightlib.override(lightlib.Light(240.0, 8.0, 1.0, 'sun', 8.0))
	layer.refresh()
	land(looks)
	assert len(looks.fake.calls) == made + 1


@pytest.mark.parametrize('how', ['fade', 'roll', 'typewriter', 'blob'])
def test_a_change_animation_with_a_look(looks, how):
	text = labelIn(looks, '71', **{'text-effect': 'cloud', 'change-animation': f'{how} 200ms'})
	land(looks)
	text.value = '82'
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	for _ in range(100):
		QTest.qWait(10)
		if not looks.module.busy() and not (text._changeAnimator and text._changeAnimator.running):
			break
	assert text._lookInk and text._effectLayers[0]._lookItem.scene() is not None


@pytest.mark.parametrize('new', ['82', '72'])
def test_a_roll_ends_with_a_picture_of_the_whole_number(looks, monkeypatch, new):
	"""A roll takes the digits it moves out of the outline. The picture was asked for in that moment: none came when
	every digit changed (a cloud cover from 100 to 47 stayed plain), and one of the digits that stayed otherwise."""
	from LevityDash.lib.ui.frontends.PySide import valuechange
	monkeypatch.setattr(valuechange, 'enabled', lambda: True)
	text = labelIn(looks, '71', **{'text-effect': 'cloud', 'change-animation': 'roll 200ms'})
	land(looks)
	text.value = new   # starts the roll; another updateTransform would end it
	assert text._changeAnimator.running
	land(looks)
	assert not text._changeAnimator.running and text._lookInk
	layer = text._effectLayers[0]
	shown = layer._lookItem.mapRectToParent(layer._lookItem.boundingRect())
	assert shown.contains(text.path().boundingRect())


def test_fireflies_renders_sprites_and_a_non_empty_habitat():
	from LevityDash.lib.ui.textlooks import fireflies
	px = 48.0
	left, top, right, bottom = (round(r * px) + 2 for r in fireflies.REACH)
	mask = np.zeros((48 + top + bottom, 120 + left + right), np.float32)
	mask[top:top + 48, left + 20:left + 100] = 1
	settings = {key: value[0] for key, value in fireflies.SETTINGS.items()}
	first, extras = fireflies.render(textlooks.Canvas(mask, px), **settings)
	cell = extras['cell']
	assert first.shape == (*mask.shape, 4) and extras['homes'] and cell >= 3 and extras['count'] > 0
	assert np.isfinite(first).all() and first[:cell, :cell, 3].max() > 0.1
	again, other = fireflies.render(textlooks.Canvas(mask, px), **settings)
	assert np.array_equal(first, again) and extras == other


@pytest.mark.parametrize('name', textlooks.LOOKS)
def test_every_look_draws_its_letters_and_ends_inside_its_picture(name):
	"""The real looks: finite, premultiplied, solid enough to read, the same twice, and faded out by the edge of `REACH`."""
	import numpy as np
	look = importlib.import_module(f'LevityDash.lib.ui.textlooks.{name}')
	if getattr(look, 'overlay', False):
		pytest.skip(f'{name} is an overlay: it does not draw the letters (see test_fireflies.py)')
	px = 48.0
	left, top, right, bottom = (round(r * px) + 2 for r in look.REACH)
	mask = np.zeros((48 + top + bottom, 40 + left + right), np.float32)
	mask[top:top + 48, left + 14:left + 26] = 1
	settings = {key: value[0] for key, value in look.SETTINGS.items()}
	first, again = (look.render(textlooks.Canvas(mask, px), **settings) for _ in range(2))
	assert first.shape == (*mask.shape, 4) and np.isfinite(first).all()
	assert (first[..., :3] <= first[..., 3:] + 0.02).all()
	assert np.array_equal(first, again)
	assert first[mask > 0.5][:, 3].mean() > 0.3
	edge = np.concatenate([first[0, :, 3], first[-1, :, 3], first[:, 0, 3], first[:, -1, 3]])
	assert edge.max() < 0.03
	for key, (default, low, high, *_) in look.SETTINGS.items():
		assert isinstance(default, str) or low <= default <= high, key
