"""The `fireflies` look and its moving field: the still sprites and homes, the shared timer, stacking and bounds."""
import importlib
import logging
import time
import types

import numpy as np
import pytest

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect, textlooks
from LevityDash.lib.ui.frontends.PySide import fireflies, lookpicture
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
from tests.conftest import pump
from tests.ui.test_bar import _bar

LOOK = importlib.import_module('LevityDash.lib.ui.textlooks.fireflies')
NIGHT = lightlib.Light(180.0, 10.0, 0.3, 'moon', -18.0)


# -- the spec (Qt-free) --

def test_fireflies_is_an_overlay_and_its_stack_goes_last():
	effect = text_effect.parse('fireflies')
	assert effect.style == 'fireflies' and effect.isLook and effect.isOverlay and effect.usesSun
	assert not text_effect.parse('moss').isOverlay and not text_effect.parse('goo').isOverlay
	assert [e.style for e in text_effect.parseAll(['fireflies', 'moss'])] == ['moss', 'fireflies']
	assert [e.style for e in text_effect.parseAll(['moss', 'fireflies'])] == ['moss', 'fireflies']
	assert [e.style for e in text_effect.parseAll(['fireflies', 'goo', 'shadow'])] == ['goo', 'shadow', 'fireflies']
	assert text_effect.parse(effect.encode()) == effect
	fairy = text_effect.parse('fairy')
	assert fairy.style == 'fireflies' and fairy.isOverlay and fairy.look == (('style', 'fairy'),)
	assert text_effect.parse(fairy.encode()) == fairy
	assert text_effect.parse('firefly') == effect
	assert text_effect.parse({'style': 'fairy', 'count': 8}).look == (('count', 8), ('style', 'fairy'))
	assert hash(fairy) == hash(text_effect.parse(fairy.encode()))
	with pytest.raises(ValueError, match='takes style, light'):
		text_effect.parse({'style': 'fairy', 'kind': 1})
	with pytest.raises(ValueError, match='between 0 and 20'):
		text_effect.parse({'style': 'fireflies', 'count': 21})


def _canvas(seed=1, px=48.0):
	left, top, right, bottom = (round(r * px) + 2 for r in LOOK.REACH)
	mask = np.zeros((48 + top + bottom, 200 + left + right), np.float32)
	mask[top:top + 48, left + 20:left + 160] = 1
	return textlooks.Canvas(mask, px, (1.0, 1.0, 1.0), textlooks.Lit(), seed), mask


def _defaults(**extra):
	return {**{key: value[0] for key, value in LOOK.SETTINGS.items()}, **extra}


def test_the_sprites_and_homes_render_on_a_seed():
	canvas, mask = _canvas()
	out, extras = LOOK.render(canvas, **_defaults())
	assert out.shape == (*mask.shape, 4) and np.isfinite(out).all()
	assert (out[..., :3] <= out[..., 3:] + 0.02).all()
	cell = extras['cell']
	assert cell >= 3 and out[:cell, :cell, 3].max() > 0.1   # a bright core in the first sprite (by day it is faint)
	assert extras['style'] == 'firefly' and extras['frames'] == 4 and extras['count'] > 0
	homes = extras['homes']
	assert homes and all(0 <= x < mask.shape[1] and 0 <= y < mask.shape[0] for x, y in homes)
	# the homes hug the letters: inside the band round the block, not scattered over the picture
	top = round(LOOK.REACH[1] * 48.0) + 2
	assert all(top - 8 <= y <= top + 48 + 8 for _, y in homes)
	again_out, again = LOOK.render(_canvas()[0], **_defaults())
	assert np.array_equal(out, again_out) and extras == again
	assert LOOK.render(_canvas(seed=7)[0], **_defaults())[1]['homes'] != homes

	night = LOOK.render(textlooks.Canvas(mask, 48.0, (1.0, 1.0, 1.0), textlooks.Lit(level=0.0), 1), **_defaults())[0]
	day = LOOK.render(textlooks.Canvas(mask, 48.0, (1.0, 1.0, 1.0), textlooks.Lit(level=1.0), 1), **_defaults())[0]
	assert night[:cell, :cell, 3].max() > 0.5 and night[:cell, :cell, 3].max() > day[:cell, :cell, 3].max()   # nearly nothing by day, bright at night

	fairy, fx = LOOK.render(canvas, **_defaults(style='fairy'))
	assert fx['style'] == 'fairy' and fx['frames'] == 3 and fx['homes'] == homes
	frames = [fairy[:cell, i * cell:(i + 1) * cell] for i in range(3)]
	assert not np.array_equal(frames[0], frames[1]) and not np.array_equal(frames[1], frames[2])
	with pytest.raises(ValueError, match='firefly or fairy'):
		LOOK.render(canvas, **_defaults(style='wasp'))


def test_the_count_is_capped_and_follows_the_texts_area():
	canvas, _ = _canvas()
	_, extras = LOOK.render(canvas, **_defaults(count=20.0))
	assert 1 <= extras['count'] <= LOOK.MAX_DOTS
	_, none = LOOK.render(canvas, **_defaults(count=0.0))
	assert none['count'] == 0
	wide = np.zeros((96, 760), np.float32)
	wide[24:72, 40:700] = 1.0
	_, extras = LOOK.render(textlooks.Canvas(wide, 48.0), **_defaults(count=20.0))
	assert extras['count'] == LOOK.MAX_DOTS
	for key, (default, low, high, *_) in LOOK.SETTINGS.items():
		assert isinstance(default, str) or low <= default <= high, key


# -- on a dashboard --

@pytest.fixture
def labels(dashboard, monkeypatch):
	lookpicture._cache.clear()
	lookpicture._cacheSize = 0
	lookpicture._failed.clear()
	rendered = []
	real = lookpicture._render

	def counted(job):
		rendered.append(job.name)
		return real(job)

	monkeypatch.setattr(lookpicture, '_render', counted)
	monkeypatch.setattr(fireflies, '_warnedCap', False)
	lightlib.setSky(direct=None, diffuse=None, cover=None)
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '30%'})
	yield types.SimpleNamespace(box=box, rendered=rendered, app=dashboard.app)
	lookpicture.wait(dashboard.app, 5)
	if box.scene() is not None:
		box.scene().removeItem(box)
	lightlib.override(None)
	lightlib.setSky(direct=None, diffuse=None, cover=None)
	pump(dashboard.app, 0.25)   # let the shared timer notice there is nothing left to tick
	if fireflies._timer is not None and not any(True for _ in fireflies._fields):
		fireflies._timer.stop()


def _label(labels, text='72', **extra):
	labels.box.state = {'items': [{'type': 'text', 'text': text, 'margins': '0px', 'alignment': 'Center',
	                              'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **extra}]}
	label = next(item for item in labels.box.childItems() if isinstance(item, Label))
	Text.updateTransform.__wrapped__(label.textBox, updatePath=True, reason='test')
	assert lookpicture.wait(labels.app, 10), 'the picture never landed'
	return label.textBox


def test_fireflies_keeps_the_letters_and_hangs_a_field_over_them(labels):
	lightlib.override(NIGHT)
	text = _label(labels, '14:11', **{'text-effect': {'style': 'fireflies', 'count': 10}})
	layer = text._effectLayers[0]
	field = layer.__dict__.get('_lookField')
	assert isinstance(field, fireflies.FireflyField)
	assert text._lookInk is False and layer.__dict__.get('_lookItem') is None and layer.children == []
	assert text.brush().style() != lookpicture.Qt.BrushStyle.NoBrush   # the letters are still drawn under them
	assert field.parentItem() is text and field.scene() is not None
	assert field.zValue() > 0.05   # over any look beneath (a look picture sits at 0.05)
	own, bounds = text.boundingRect(), field.boundingRect()
	assert bounds.width() <= own.width() + 2 * LOOK.REACH[0] * own.height() + 8
	assert 1 <= len(field._dots) <= LOOK.MAX_DOTS
	assert field.opacity() == 1.0 and field._fade > 0.8   # night: out in force
	assert field.boundingRect() == field._rect            # set once from the picture, never from the scene


def test_moving_the_dots_makes_no_picture(labels):
	text = _label(labels, '72', **{'text-effect': {'style': 'fireflies', 'count': 10, 'speed': 1.0}})
	layer = text._effectLayers[0]
	field = layer.__dict__['_lookField']
	made = len(labels.rendered)
	asked = (layer._lookGeneration, layer._lookAsked)
	before = [(dot.x, dot.y) for dot in field._dots]
	now = time.monotonic()
	for step in range(1, 5):
		field.tick(now + step * 6.0)
	after = [(dot.x, dot.y) for dot in field._dots]
	assert any(abs(a[0] - b[0]) > 0.05 or abs(a[1] - b[1]) > 0.05 for a, b in zip(before, after))
	assert len(labels.rendered) == made and not lookpicture.busy()
	assert (layer._lookGeneration, layer._lookAsked) == asked
	assert layer.__dict__['_lookField'] is field
	assert all(field.boundingRect().contains(field._box(dot.x, dot.y)) for dot in field._dots)


def test_the_shared_timer_stops_when_the_fireflies_are_hidden(labels):
	lightlib.override(NIGHT)
	text = _label(labels, '72', **{'text-effect': 'fireflies'})
	assert fireflies._timer is not None and fireflies._timer.isActive()
	text.setVisible(False)
	pump(labels.app, 0.35)
	assert not fireflies._timer.isActive()
	text.setVisible(True)
	pump(labels.app, 0.35)
	assert fireflies._timer.isActive()


def test_taking_the_fireflies_away_drops_the_field(labels):
	lightlib.override(NIGHT)
	text = _label(labels, '72', **{'text-effect': 'fireflies'})
	field = text._effectLayers[0].__dict__['_lookField']
	text.setTextEffect(None)
	pump(labels.app, 0.1)
	assert field.scene() is None or not fireflies.isValid(field)
	assert not any(isinstance(i, fireflies.FireflyField) for i in text.childItems())


def test_the_fireflies_field_is_one_baked_sprite_atlas_on_the_quick_board(labels, dashboard, monkeypatch):
	"""On a Quick board with sprites the whole field is a 4 s loop at 12 fps in one atlas, played by Quick itself; a tick
	follows the picture without uploading a new atlas, and taking the look away drops the sprite."""
	from tests.ui.sprite_board import FakeSpriteBoard
	board = FakeSpriteBoard(dashboard.view)
	monkeypatch.setattr(dashboard.scene, 'quickBoard', board, raising=False)
	lightlib.override(NIGHT)
	text = _label(labels, '14:11', **{'text-effect': {'style': 'fireflies', 'count': 10}})
	layer = text._effectLayers[0]
	field = layer.__dict__.get('_lookField')
	assert isinstance(field, fireflies.FireflySprite)
	assert not any(isinstance(i, fireflies.FireflyField) for i in text.childItems())
	assert 1 <= len(field._dots) <= LOOK.MAX_DOTS
	call = board.latest(field._key)
	assert call is not None and call.atlas is not None and call.shown
	assert field._count == call.frames and call.frames == int(round(field._fps * fireflies.LOOP_SECONDS))
	assert call.fps == pytest.approx(call.frames / fireflies.LOOP_SECONDS)
	assert call.cell[0] > 0 and call.cell[1] > 0 and call.rect.width() > 0 and call.rect.height() > 0
	assert len(call.offsets) == 2 * call.frames and not any(call.offsets)
	assert call.atlas.sizeInBytes() <= fireflies.SPRITE_BYTES
	image = call.atlas.convertToFormat(fireflies.QImage.Format.Format_RGBA8888)
	raw = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4]
	assert raw.reshape(image.height(), image.width(), 4)[..., 3].max() > 20   # the dots are really drawn
	assert len(board.uploads(field._key)) == 1
	made = len(board.calls)
	now = time.monotonic()
	field.tick(now + 0.25)
	field.tick(now + 0.5)
	assert len(board.calls) > made and all(c.atlas is None for c in board.calls[made:])
	text.setTextEffect(None)
	pump(labels.app, 0.1)
	assert field._key in board.dropped and field._atlas is None
	assert not any(isinstance(i, fireflies.FireflyField) for i in text.childItems())


def test_the_fairy_sprite_atlas_on_the_quick_board(labels, dashboard, monkeypatch):
	"""A fairy on the Quick board bakes the winged, trailing field into its sprite atlas (the dots need the field clock)."""
	from tests.ui.sprite_board import FakeSpriteBoard
	board = FakeSpriteBoard(dashboard.view)
	monkeypatch.setattr(dashboard.scene, 'quickBoard', board, raising=False)
	lightlib.override(NIGHT)
	text = _label(labels, '14:11', **{'text-effect': {'style': 'fairy', 'count': 10}})
	field = text._effectLayers[0].__dict__.get('_lookField')
	assert isinstance(field, fireflies.FireflySprite) and field._style == 'fairy'
	assert field._dots and all(dot.trail is not None for dot in field._dots)
	call = board.latest(field._key)
	assert call is not None and call.atlas is not None and call.shown
	text.setTextEffect(None)
	pump(labels.app, 0.1)


def test_fireflies_keep_the_scene_field_when_the_board_has_no_sprites(labels, dashboard, monkeypatch):
	from tests.ui.sprite_board import FakeSpriteBoard
	board = FakeSpriteBoard(dashboard.view)
	board.sprites = False
	monkeypatch.setattr(dashboard.scene, 'quickBoard', board, raising=False)
	lightlib.override(NIGHT)
	text = _label(labels, '72', **{'text-effect': {'style': 'fireflies', 'count': 8}})
	field = text._effectLayers[0].__dict__.get('_lookField')
	assert isinstance(field, fireflies.FireflyField)
	assert board.calls == [] and board.dropped == []


def test_the_board_cap_drops_the_rest_with_one_warning(labels, monkeypatch, caplog):
	lightlib.override(NIGHT)
	monkeypatch.setattr(fireflies, 'MAX_DOTS', 6)
	monkeypatch.setattr(fireflies, '_warnedCap', False)
	item = {'type': 'text', 'margins': '0px', 'alignment': 'Center', 'text-effect': {'style': 'fireflies', 'count': 20}}
	labels.box.state = {'items': [
		{**item, 'text': '72', 'geometry': {'x': '0%', 'y': '0%', 'width': '50%', 'height': '100%'}},
		{**item, 'text': '38', 'geometry': {'x': '50%', 'y': '0%', 'width': '50%', 'height': '100%'}},
	]}
	texts = [label.textBox for label in labels.box.childItems() if isinstance(label, Label)]
	assert len(texts) == 2
	for text in texts:
		Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	with caplog.at_level(logging.WARNING):
		assert lookpicture.wait(labels.app, 10)
		fields = [text._effectLayers[0].__dict__.get('_lookField') for text in texts]
		assert sum(len(field._dots) for field in fields if field is not None) == 6   # the cap, across the board
		assert all(field is None or len(field._dots) > 0 for field in fields)
	warnings = [record.getMessage() for record in caplog.records if 'fireflies are capped' in record.getMessage()]
	assert len(warnings) == 1


def test_fireflies_stack_over_moss_on_a_label(labels):
	lightlib.override(NIGHT)
	text = _label(labels, '72', **{'text-effect': ['moss', {'style': 'fireflies', 'count': 8}]})
	layers = text._effectLayers
	assert [layer.effect.style for layer in layers] == ['moss', 'fireflies']
	assert lookpicture.wait(labels.app, 30)
	moss, flies = layers
	assert isinstance(moss.__dict__.get('_lookItem'), lookpicture.QGraphicsPixmapItem)
	assert moss.__dict__.get('_lookField') is None
	assert isinstance(flies.__dict__.get('_lookField'), fireflies.FireflyField)
	assert text._lookInk is True   # the moss replaced the letters; the fireflies did not undo that
	assert flies.__dict__['_lookField'].zValue() > moss.__dict__['_lookItem'].zValue()
	assert labels.rendered == ['moss', 'fireflies']


def _ratio(owner):
	own, children = owner.boundingRect(), owner.childrenBoundingRect()
	return max(children.width() / max(own.width(), 1e-6), children.height() / max(own.height(), 1e-6))


def test_bounds_stay_near_the_owner_on_a_label_a_bar_and_a_card(labels, dashboard):
	lightlib.override(NIGHT)
	text = _label(labels, '14:11', **{'text-effect': {'style': 'fireflies', 'count': 10}})
	assert _ratio(text) < 3.0

	sandbox, panel, bar = _bar(dashboard, {'fill': {'color': '#ff8a3d', 'effect': [{'style': 'moss', 'wet': 0.3}, {'style': 'fireflies', 'size': 0.15, 'count': 8}]}})
	bar.value = 40.0
	pump(dashboard.app, 0.2)
	assert lookpicture.wait(dashboard.app, 30)
	host = bar._shapeEffect
	assert host is not None and [layer.effect.style for layer in host.layers] == ['moss', 'fireflies']
	field = host.layers[1].__dict__.get('_lookField')
	assert isinstance(field, fireflies.FireflyField) and field.parentItem() is host.item
	assert host.clip.isAncestorOf(field)   # the reveal clip holds the field: dots outside the value are cut for free
	assert _ratio(bar) < 3.0
	made = len(labels.rendered)
	widths = []
	for value in (30.0, 60.0, 90.0):
		bar.value = value
		pump(dashboard.app, 0.1)
		widths.append(host.clip.path().boundingRect().right())
	assert widths == sorted(widths) and widths[0] < widths[-1]
	lookpicture.wait(dashboard.app, 30)
	assert len(labels.rendered) == made, 'a moving value only moves the clip'
	sandbox.scene().removeItem(sandbox)

	plain = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	plain.state = {'border': {'enabled': True, 'radius': '14%', 'fill': '#2b3a52', 'weight': 0, 'effect': {'style': 'moss', 'wet': 0.3}}}
	dashboard.app.processEvents()
	assert plain.borderProp._shapeEffect is not None and lookpicture.wait(dashboard.app, 30)
	plain_bounds = plain.childrenBoundingRect()
	plain.scene().removeItem(plain)

	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	box.state = {'border': {'enabled': True, 'radius': '14%', 'fill': '#2b3a52', 'weight': 0,
	                        'effect': [{'style': 'moss', 'wet': 0.3}, {'style': 'fireflies', 'size': 0.15, 'count': 8}]}}
	dashboard.app.processEvents()
	border = box.borderProp
	assert border._shapeEffect is not None and lookpicture.wait(dashboard.app, 30)
	card_field = border._shapeEffect.layers[1].__dict__.get('_lookField')
	assert isinstance(card_field, fireflies.FireflyField)
	own = box.rect()
	field = card_field.boundingRect()
	assert field.width() <= own.width() * 3 and field.height() <= own.height() * 3
	# the field adds nothing beyond itself: the card's bounds are its own shape plus, at most, the field's reach (an overlay's
	# habitations sit inside REACH of the letters; ShapeEffect's reveal clip is the shape plus 1.5 effect units)
	allowed = plain_bounds.united(box.mapRectFromScene(card_field.sceneBoundingRect()))
	bounds = box.childrenBoundingRect()
	assert bounds.width() <= allowed.width() + 1e-6 and bounds.height() <= allowed.height() + 1e-6
	assert bounds.width() <= plain_bounds.width() * 1.2 and bounds.height() <= plain_bounds.height() * 1.2
	box.scene().removeItem(box)
