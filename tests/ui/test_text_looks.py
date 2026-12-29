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
	module.ORBIT = True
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


def test_parse_orbit_on_a_look(fake):
	effect = text_effect.parse({'style': 'cloud', 'puff': 0.4, 'orbit': 0.45, 'orbit-radius': 0.9})
	assert effect.orbit == 0.45 and effect.orbitRadius == 0.9 and effect.orbitTop == 15 and effect.orbitBottom == 60
	assert effect.look == (('puff', 0.4),)
	assert text_effect.parse(effect.encode()) == effect
	assert text_effect.parse('cloud').orbit == 0 and text_effect.parse('cloud').encode() == 'cloud'


@pytest.mark.parametrize('written, says', [
	({'style': 'cloud', 'orbit': 2.5}, 'orbit must be between 0 and 2'),
	({'style': 'cloud', 'orbit': -0.1}, 'orbit must be between 0 and 2'),
	({'style': 'cloud', 'orbit-top': 1}, 'orbit-top is seconds'),
	({'style': 'cloud', 'orbit-bottom': 301}, 'orbit-bottom is seconds'),
	({'style': 'cloud', 'orbit-radius': 7}, 'orbit-radius must be between 0 and 6'),
])
def test_parse_rejects_orbit_out_of_range_on_a_look(fake, written, says):
	with pytest.raises(ValueError, match=says):
		text_effect.parse(written)


def test_parse_rejects_orbit_on_a_look_without_one(fake, monkeypatch):
	monkeypatch.delattr(fake, 'ORBIT')
	with pytest.raises(ValueError, match='not orbit'):
		text_effect.parse({'style': 'cloud', 'orbit': 0.45})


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


# -- the clock's colon on a look --

def test_the_orbit_nubs_move_and_leave_the_dots_whole(looks):
	"""One puff circles each dot of the colon, the top one four times as fast as the bottom, and the puff only adds
	ink (never an opaque black bite out of the dot)."""
	from PySide6.QtCore import QPointF
	from PySide6.QtGui import QImage
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'orbit': 0.5, 'orbit-radius': 0.9}})
	land(looks)
	layer = text._effectLayers[0]
	state = layer.__dict__.get('_lookOrbit')
	assert state is not None and len(state.items) == 2
	assert all(item.pixmap().width() > 1 for item in state.items)
	state.tick(now=1000.0)
	before = [QPointF(item.pos()) for item in state.items]
	state.tick(now=1000.0 + 15 / 4)   # a quarter of the top's 15 s, a sixteenth of the bottom's 60 s
	after = [item.pos() for item in state.items]
	assert (after[0] - before[0]).manhattanLength() > 2 and after[1] != before[1]
	assert (after[1] - before[1]).manhattanLength() < (after[0] - before[0]).manhattanLength()
	for item in state.items:
		image = item.pixmap().toImage().convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
		px = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4]
		px = px.reshape(image.height(), image.width(), 4).astype(np.float32) / 255
		assert not ((px[..., 3] > 0.5) & (px[..., :3].max(axis=-1) < 0.1)).any()
	text.setTextEffect(None)


def test_the_orbit_is_dropped_with_its_look(looks):
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'orbit': 0.5}})
	land(looks)
	layer = text._effectLayers[0]
	state = layer.__dict__.get('_lookOrbit')
	assert state is not None and state.timer.isActive()
	text.setTextEffect(None)
	assert '_lookOrbit' not in layer.__dict__ and not state.timer.isActive()


def test_a_cloud_nub_is_a_lit_puff_and_never_an_opaque_black_bite(dashboard):
	"""The real cloud look on a nodule's disc: premultiplied, no opaque black (its soft shade is translucent), and it
	follows the light."""
	from types import SimpleNamespace
	from PySide6.QtGui import QImage
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	look = textlooks.load('cloud')
	lookpicture._cache.clear()
	lookpicture._cacheSize = 0
	try:
		job = SimpleNamespace(name='cloud', look=look, settings={}, scale=1.0, px=150.0, ink=(0.98, 0.96, 0.9, 1.0), inkKey=0xfff6e6ff,
		                      light=(225.0, 40.0, None, None, None, None),
		                      orbit=SimpleNamespace(nodule=9.5, radius=21.0, reach=19.0, top=15.0, bottom=60.0, dots=[(0.0, 0.0), (0.0, 68.0)]))
		def pixels(nub):
			image = nub.image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
			w, h = image.width(), image.height()
			data = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w * 4]
			return data.reshape(h, w, 4).astype(np.float32) / 255
		px = pixels(lookpicture._nub(job))
		assert (px[..., 3] > 0.5).sum() > 50
		assert not ((px[..., 3] > 0.5) & (px[..., :3].max(axis=-1) < 0.1)).any()
		assert (px[..., :3] <= px[..., 3:] + 0.02).all()
		job.light = (45.0, 20.0, None, None, None, None)
		assert not np.array_equal(px, pixels(lookpicture._nub(job)))
	finally:
		lookpicture._cache.clear()
		lookpicture._cacheSize = 0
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
