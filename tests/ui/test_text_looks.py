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
from LevityDash.lib.ui.frontends.PySide import gooicon

NAME = 'LevityDash.lib.ui.textlooks.cloud'


@pytest.fixture
def fake(monkeypatch):
	"""The fake look; `calls` lists what each render was given, and `broken` makes it raise."""
	module = types.ModuleType(NAME)
	module.REACH = (0.1, 0.2, 0.1, 0.1)
	module.SETTINGS = {'puff': (0.3, 0.0, 1.0, 'how puffy'), 'tint': ('', None, None, 'a colour')}
	module.ORBIT = True
	module.ICON = True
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


def test_parse_icon_on_a_look(fake):
	effect = text_effect.parse({'style': 'cloud', 'icon': True})
	assert effect.icon is not None and effect.icon.key == text_effect.ICON_KEY and effect.icon.kind is None
	fixed = text_effect.parse({'style': 'cloud', 'icon': {'kind': 'snow', 'size': 0.5}})
	assert fixed.icon.kind == 'snow' and fixed.icon.size == 0.5
	assert text_effect.parse(effect.encode()) == effect and text_effect.parse(fixed.encode()) == fixed
	assert text_effect.parse('cloud').icon is None


def test_parse_rejects_icon_on_a_look_without_one(fake, monkeypatch):
	monkeypatch.delattr(fake, 'ICON')
	with pytest.raises(ValueError, match='not icon'):
		text_effect.parse({'style': 'cloud', 'icon': True})


def test_the_cloud_look_takes_the_icon():
	assert getattr(textlooks.load('cloud'), 'ICON', False)
	effect = text_effect.parse({'style': 'cloud', 'icon': 'rain'})
	assert effect.icon.kind == 'rain'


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
def test_a_roll_keeps_the_look_and_ends_with_a_picture_of_the_whole_number(looks, monkeypatch, new):
	"""A look is a picture, not letters to roll: a value change keeps the old picture up (no plain letters, no roll)
	and swaps in a picture of the whole new number once it lands."""
	from LevityDash.lib.ui.frontends.PySide import valuechange
	monkeypatch.setattr(valuechange, 'enabled', lambda: True)
	text = labelIn(looks, '71', **{'text-effect': 'cloud', 'change-animation': 'roll 200ms'})
	land(looks)
	layer = text._effectLayers[0]
	before = layer._lookItem.pixmap().cacheKey()
	text.value = new   # starts the change: a look must not roll to plain letters or drop its picture
	assert not (text._changeAnimator and text._changeAnimator.running)
	assert text._lookInk and layer._lookItem.pixmap().cacheKey() == before
	land(looks)
	assert text._lookInk and layer._lookItem.scene() is not None
	shown = layer._lookItem.mapRectToParent(layer._lookItem.boundingRect())
	assert shown.contains(text.path().boundingRect())




def test_the_cloud_icon_takes_its_parts_colours(looks):
	"""The joined weather icon is coloured by part through the cloud picture; the digits keep the label's ink."""
	from PySide6.QtGui import QImage
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'icon': 'rain'}})
	land(looks)
	layer = text._effectLayers[0]
	made = layer._iconOf(layer.silhouette(text.path()))
	assert made is not None and [colour for _, colour in made.parts] == [gooicon.DARK, gooicon.RAIN]
	job = lookpicture._job(layer)
	assert job is not None and [colour for _, colour in job.parts] == [gooicon.DARK, gooicon.RAIN]
	# the picture stays the same box as the joined outline, icon included
	shown = layer._lookItem.mapRectToParent(layer._lookItem.boundingRect())
	assert shown.contains(made.path.boundingRect())
	picture = lookpicture._render(job)
	plainJob = types.SimpleNamespace(**{**job.__dict__, 'parts': None})
	plain = lookpicture._render(plainJob)
	image = picture.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
	base = plain.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
	got = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(image.height(), image.width(), 4).astype(np.float32) / 255
	was = np.frombuffer(base.constBits(), np.uint8).reshape(base.height(), base.bytesPerLine())[:, :base.width() * 4].reshape(base.height(), base.width(), 4).astype(np.float32) / 255
	assert got.shape == (job.h, job.w, 4) and np.allclose(got[..., 3], was[..., 3], atol=1e-3)
	for path, colour in job.parts:
		mask = lookpicture._raster(path, job)
		assert mask.max() > 0.9
	claim = [((got[..., :3] / np.maximum(got[..., 3:], 1e-6)) - (was[..., :3] / np.maximum(was[..., 3:], 1e-6)))[lookpicture._raster(p, job) > 0.5].mean(axis=0) for p, _ in job.parts]
	assert np.linalg.norm(claim[0]) > 0.02 and np.linalg.norm(claim[1]) > 0.02   # every part's colour changed its pixels
	# a digit's centre far from the icon keeps the renderer's own pixels
	from scipy import ndimage as nd
	dist = nd.distance_transform_edt(~np.stack([lookpicture._raster(p, job) > 0.5 for p, _ in job.parts]).any(axis=0))
	inside = lookpicture._raster(job.plain, job) > 0.9
	y, x = np.unravel_index(np.argmax(np.where(inside, dist, 0)), dist.shape)
	assert dist[y, x] > 0.2 * job.px
	assert np.allclose(got[y, x], was[y, x], atol=2 / 255)


# -- the clock's colon on a look --

def test_the_orbit_bulges_move_and_leave_the_dots_whole(looks):
	"""The colon's two dots each get a loop of the look's own cloud bent outward: the top one four times as fast as
	the bottom, frames made once off the screen thread, and the pictures only add ink (never an opaque black bite)."""
	from PySide6.QtCore import QPointF
	from PySide6.QtGui import QImage
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'orbit': 0.5, 'orbit-radius': 0.9}})
	land(looks)
	layer = text._effectLayers[0]
	state = layer.__dict__.get('_lookOrbit')
	assert state is not None and len(state.items) == 2 and state.frames is not None
	top, bottom = state.frames
	assert top[0] == 10 and bottom[0] == 3      # a 15 s top loop at 10 pictures a second, a 60 s bottom at 3
	assert len(top[1]) == 150 and len(bottom[1]) == 180
	state.tick(now=1000.0)
	before = [QPointF(item.pos()) for item in state.items]
	framesBefore = [item.pixmap().cacheKey() for item in state.items]
	state.tick(now=1000.0 + 15 / 4)   # a quarter of the top's 15 s, a sixteenth of the bottom's 60 s
	after = [item.pos() for item in state.items]
	assert all(item.pixmap().width() > 1 for item in state.items)
	assert (after[0] - before[0]).manhattanLength() > 2 and after[1] != before[1]
	assert (after[1] - before[1]).manhattanLength() < (after[0] - before[0]).manhattanLength()
	assert all(item.pixmap().cacheKey() != was for item, was in zip(state.items, framesBefore))
	for item in state.items:
		image = item.pixmap().toImage().convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
		px = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4]
		px = px.reshape(image.height(), image.width(), 4).astype(np.float32) / 255
		assert (px[..., 3] > 0.2).sum() > 30
		assert not ((px[..., 3] > 0.5) & (px[..., :3].max(axis=-1) < 0.1)).any()
		assert (px[..., :3] <= px[..., 3:] + 0.02).all()
	text.setTextEffect(None)


def test_the_orbit_keeps_its_dots_with_the_weather_icon(looks):
	"""`icon` joins the first digit; the colon's dots are still found on the letters alone, so the orbit stays."""
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'orbit': 0.5, 'icon': 'clear'}})
	land(looks)
	layer = text._effectLayers[0]
	assert layer.iconKind() == 'clear'
	state = layer.__dict__.get('_lookOrbit')
	assert state is not None and len(state.items) == 2 and state.frames is not None
	text.setTextEffect(None)


def test_the_orbit_is_dropped_with_its_look(looks):
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'orbit': 0.5}})
	land(looks)
	layer = text._effectLayers[0]
	state = layer.__dict__.get('_lookOrbit')
	assert state is not None and state.timer.isActive() and state.frames is not None
	text.setTextEffect(None)
	assert '_lookOrbit' not in layer.__dict__ and not state.timer.isActive() and state.stop.is_set()
	assert state.frames is None


def test_the_orbit_bulge_is_one_sprite_per_dot_on_the_quick_board(looks, dashboard, monkeypatch):
	"""On a Quick board with sprites the baked bulge loops are two atlases (150 frames at 10 fps, 180 at 3) that Quick plays,
	no scene item swaps a picture, and the sprites are dropped with the look."""
	from tests.ui.sprite_board import FakeSpriteBoard
	board = FakeSpriteBoard(dashboard.view)
	monkeypatch.setattr(dashboard.scene, 'quickBoard', board, raising=False)
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'orbit': 0.5, 'orbit-radius': 0.9}})
	land(looks)
	layer = text._effectLayers[0]
	state = layer.__dict__.get('_lookOrbit')
	assert state is not None and state.board is board and state.items == [] and state.frames is not None
	assert len(state.atlases) == 2 and all(atlas is not None for atlas in state.atlases)
	assert [atlas.frames for atlas in state.atlases] == [150, 180]
	assert [atlas.fps for atlas in state.atlases] == [10, 3]
	assert [atlas.cols * atlas.rows >= atlas.frames for atlas in state.atlases] == [True, True]
	keys = sorted(state.keys.values())
	assert len(keys) == 2
	for key, expected, fps in zip(keys, (150, 180), (10, 3)):
		call = board.latest(key)
		assert call is not None and call.frames == expected and call.fps == fps and call.shown
		assert call.cell[0] > 0 and call.cell[1] > 0 and call.rect.width() > 0 and call.rect.height() > 0
		assert len(call.offsets) == 2 * expected
		atlas = state.atlases[keys.index(key)]
		assert atlas.atlas.width() == atlas.cols * atlas.size[0] and atlas.atlas.height() == atlas.rows * atlas.size[1]
		assert not (atlas.cell.width() <= 0 or atlas.cell.height() <= 0)
		# the atlas is uploaded once; ticks after it only update where the picture is
		assert len(board.uploads(key)) == 1
		tick_count = len(board.calls)
		state.tick(now=1000.0)
		assert len(board.calls) > tick_count and all(call.atlas is None for call in board.calls[tick_count:])
	text.setTextEffect(None)
	assert sorted(board.dropped) == sorted(keys)
	assert '_lookOrbit' not in layer.__dict__


def test_the_orbit_sprite_is_dropped_when_the_look_changes(looks, dashboard, monkeypatch):
	from tests.ui.sprite_board import FakeSpriteBoard
	board = FakeSpriteBoard(dashboard.view)
	monkeypatch.setattr(dashboard.scene, 'quickBoard', board, raising=False)
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'orbit': 0.5}})
	land(looks)
	layer = text._effectLayers[0]
	keys = list(layer.__dict__['_lookOrbit'].keys.values())
	text.setTextEffect(text_effect.parse({'style': 'cloud', 'puff': 0.5}))
	land(looks)
	assert sorted(board.dropped) == sorted(keys)
	assert '_lookOrbit' not in layer.__dict__


def test_the_orbit_keeps_scene_items_when_the_board_has_no_sprites(looks, dashboard, monkeypatch):
	from tests.ui.sprite_board import FakeSpriteBoard
	board = FakeSpriteBoard(dashboard.view)
	board.sprites = False
	monkeypatch.setattr(dashboard.scene, 'quickBoard', board, raising=False)
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'orbit': 0.5}})
	land(looks)
	state = text._effectLayers[0].__dict__['_lookOrbit']
	assert state.board is None and len(state.items) == 2 and state.frames is not None
	assert board.calls == [] and board.dropped == []
	text.setTextEffect(None)


def test_the_orbit_bulge_is_the_dot_cloud_and_has_no_opaque_black_bite(dashboard):
	"""The real cloud look on a dot: the bulge delta is clean premultiplied ink, it adds a bulge on the side the
	nodule is on and none on the other, and it follows the light because the picture it is made from does."""
	from PySide6.QtGui import QImage, QPainter, QColor
	from PySide6.QtCore import QPointF, Qt
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	look = textlooks.load('cloud')
	w = h = 150
	image = QImage(w, h, QImage.Format.Format_Alpha8)
	image.fill(0)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.setBrush(QColor(255, 255, 255))
	painter.setPen(Qt.PenStyle.NoPen)
	painter.drawEllipse(QPointF(w / 2, h / 2), 22.0, 22.0)
	painter.end()
	mask = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w].astype(np.float32) / 255
	canvas = textlooks.Canvas(mask, 150.0, (0.98, 0.96, 0.92), textlooks.Lit(toward=(-0.6, -0.6, 0.5)), 1)
	picture = look.render(canvas).astype(np.float32)
	R, rn, D = 22.0, 9.9, 19.8
	right, pos = lookpicture._warpOrbit(picture, 0.0, w / 2, h / 2, R, rn, D)
	left, _ = lookpicture._warpOrbit(picture, 3.14159265, w / 2, h / 2, R, rn, D)
	assert right is not None and left is not None
	for delta in (right, left):
		assert (delta[..., 3] > 0.2).sum() > 50
		assert not ((delta[..., 3] > 0.5) & (delta[..., :3].max(axis=-1) < 0.1)).any()
		assert (delta[..., :3] <= delta[..., 3:] + 0.02).all()
		assert (delta[..., :3] >= -1e-5).all()
	x0, y0 = pos
	xs = np.nonzero(right[..., 3] > 0.2)[1] + x0
	assert xs.mean() > w / 2 + R * 0.6   # outside the rim, on the nodule's side
	lines, _ = lookpicture._warpOrbit(picture, 0.0, w / 2, h / 2, R, rn, D)
	assert lines is not None and np.array_equal(lines, right)   # the same picture and angle give the same frames


def test_a_look_with_an_icon_joins_it_to_the_first_digit(looks):
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'icon': 'rain'}})
	land(looks)
	layer = text._effectLayers[0]
	plain = text.path()
	joined = layer.silhouette(plain)
	assert layer._iconShown == 'rain'
	assert joined.boundingRect().left() < plain.boundingRect().left() - 0.1 * plain.boundingRect().height()
	shown = layer._lookItem.mapRectToParent(layer._lookItem.boundingRect())
	assert shown.left() < plain.boundingRect().left()   # the picture holds the icon left of the text's box


def test_a_looks_icon_follows_the_weather_and_rebuilds(looks, monkeypatch):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed

	class Feed:
		value, closed = 45, False
		def __init__(self, key, changed): self.key, self.changed = key, changed
		def get(self): return Feed.value
		def close(self): Feed.closed = True

	made = []
	monkeypatch.setattr(feed, 'openCurrent', lambda key, changed: made.append(Feed(key, changed)) or made[-1])
	text = labelIn(looks, '12:34', **{'text-effect': {'style': 'cloud', 'icon': True}})
	land(looks)
	layer = text._effectLayers[0]
	assert made and made[0].key == 'environment.condition.weatherCode'
	assert layer._iconShown == 'fog'
	first = layer._lookItem.pixmap().cacheKey()
	before = layer._lookItem.pixmap().toImage()
	Feed.value = 63   # rain
	made[0].changed(63)
	land(looks)
	assert layer._iconShown == 'rain' and layer.iconKind() == 'rain'
	assert layer._lookItem.pixmap().cacheKey() != first
	after = layer._lookItem.pixmap().toImage()
	assert after.size() != before.size() or after != before
	text.setTextEffect(None)
	assert Feed.closed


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


def test_moss_spreads_over_the_dirt_and_never_moves():
	"""`dirt` with a rising `grow`: greener at every step, and two close values are nearly the same picture (also just before 1)."""
	from LevityDash.lib.ui.textlooks import dirt
	px = 64.0
	left, top, right, bottom = (round(r * px) + 2 for r in dirt.REACH)
	mask = np.zeros((64 + top + bottom, 60 + left + right), np.float32)
	mask[top:top + 64, left + 20:left + 40] = 1
	drawn = {grow: dirt.render(textlooks.Canvas(mask, px), grow=grow) for grow in (0.0, 0.3, 0.6, 0.98, 1.0)}
	inside = mask > 0.5
	green = [float((picture[inside][:, 1] - picture[inside][:, 0]).mean()) for picture in drawn.values()]
	assert green[0] < 0 < green[-1]
	assert green[:4] == sorted(green[:4]) and abs(green[4] - green[3]) < 0.002   # covered by then, only the last tips still grow
	step = np.abs(drawn[1.0] - drawn[0.98])[inside].mean()
	assert step < 0.25 * np.abs(drawn[1.0] - drawn[0.0])[inside].mean()


def _woodInk(shape, draw):
	mask = np.zeros(shape, np.float32)
	draw(mask)
	return mask


def test_wood_lays_one_log_per_stroke():
	"""A 7 is two logs that keep their corner, a ring is one branch, a dot is a slice; each kind and build draws them, also small."""
	from LevityDash.lib.ui.textlooks import wood
	yy, xx = np.mgrid[:150, :150]

	def seven(mask):
		mask[30:50, 30:110] = 1
		mask[(yy >= 30) & (yy < 125) & (np.abs(xx - (100 - (yy - 30) * 0.45)) < 11)] = 1

	def ring(mask):
		mask[np.abs(np.hypot(yy - 75, xx - 75) - 32) < 10] = 1

	def dot(mask):
		mask[np.hypot(yy - 75, xx - 75) < 12] = 1

	for draw, logs, dots in ((seven, 2, 0), (ring, 1, 0), (dot, 0, 1)):
		canvas = textlooks.Canvas(_woodInk((150, 150), draw), 100.0)
		strokes, slices = wood._strokes(canvas, (-canvas.distance * 100).astype(np.float32), canvas.stroke * 100, 1)
		assert (len(strokes), len(slices)) == (logs, dots), draw.__name__
		for settings in ({}, {'kind': 'birch'}, {'build': 'sticks', 'kind': 'pine', 'leaves': 1.0}, {'build': 'bark', 'kind': 'cherry'}, {'build': 'lumber', 'kind': 'drift', 'knots': 1.0}, {'build': 'cut', 'kind': 'walnut'}, {'build': 'bundle'}):
			picture = wood.render(canvas, **settings)
			assert np.isfinite(picture).all() and (picture[..., :3] <= picture[..., 3:] + 1e-4).all()
			covered = picture[..., 3] > 0.6
			least = {'logs': 0.72, 'sticks': 0.20, 'bundle': 0.60, 'bark': 0.72}.get(settings.get('build', 'logs'), 0.8)      # branches wander and there is air between sticks and bark is torn, but it still is the letter
			assert covered[canvas.mask > 0.5].mean() > least, (draw.__name__, settings)
			assert covered[canvas.distance > (0.45 if 'leaves' in settings else 0.18)].mean() < 0.01
		if draw is ring:
			assert not (wood.render(canvas, twigs=0)[65:85, 65:85, 3] > 0.6).any()
	# a log is no tube: it gets thinner from node to node and does not follow the letter's middle line
	rng = np.random.default_rng(4)
	straight = np.stack((np.linspace(0, 300, 301), np.full(301, 50.0)), -1).astype(np.float32)
	line, radii, nodes = wood._grow(straight, np.full(301, 20.0, np.float32), rng, 20.0, 0.4, False, (False, False))
	assert len(nodes) >= 3 and radii[:40].mean() > 1.25 * radii[-40:].mean() and np.ptp(line[:, 1]) > 4
	oak, birch = (wood.render(canvas, kind=kind)[canvas.mask > 0.5][:, :3].mean() for kind in ('oak', 'birch'))
	assert birch > oak
	from LevityDash.lib.ui import text_effect
	with pytest.raises(ValueError, match='one of logs, sticks, bundle, bark, lumber, cut'):
		text_effect.parse({'style': 'wood', 'build': 'plywood'})
	assert np.isfinite(wood.render(textlooks.Canvas(np.zeros((40, 40), np.float32), 30.0))).all()


# -- on the GPU (the worker picks a look's `render_gpu` when there is an adapter) --

def test_a_look_with_a_gpu_renderer_is_drawn_on_the_gpu(looks, monkeypatch):
	from LevityDash.lib.ui.textlooks import gpu as lookgpu
	drawn = []

	def render_gpu(canvas, puff, tint):
		drawn.append((canvas.shape, puff, tint))
		out = np.zeros((*canvas.shape, 4), np.float32)
		out[..., 3] = canvas.mask
		out[..., :3] = canvas.mask[..., None]
		return out

	looks.fake.render_gpu = render_gpu
	monkeypatch.setattr(lookgpu, 'available', lambda: True)
	text = labelIn(looks, '72', **{'text-effect': {'style': 'cloud', 'puff': 0.5}})
	land(looks)
	assert drawn and drawn[-1][1] == 0.5 and drawn[-1][2] == ''
	assert not looks.fake.calls
	assert text._lookInk


def test_a_gpu_renderer_that_fails_falls_back_to_the_cpu(looks, monkeypatch):
	from LevityDash.lib.ui.textlooks import gpu as lookgpu

	def broken(canvas, puff, tint):
		raise RuntimeError('the GPU is on holiday')

	looks.fake.render_gpu = broken
	monkeypatch.setattr(lookgpu, 'available', lambda: True)
	text = labelIn(looks, '72', **{'text-effect': {'style': 'cloud'}})
	land(looks)
	assert looks.fake.calls and text._lookInk


def test_without_a_gpu_a_look_stays_on_the_cpu(looks, monkeypatch):
	from LevityDash.lib.ui.textlooks import gpu as lookgpu

	def never(canvas, puff, tint):
		raise AssertionError('the GPU renderer was called without an adapter')

	looks.fake.render_gpu = never
	monkeypatch.setattr(lookgpu, 'available', lambda: False)
	text = labelIn(looks, '72', **{'text-effect': {'style': 'cloud'}})
	land(looks)
	assert looks.fake.calls and text._lookInk


def test_the_batched_rng_draws_the_same_stream():
	from LevityDash.lib.ui.textlooks import cloud as cloudmodule
	plain = np.random.default_rng((11, 7))
	batched = cloudmodule._Draws(np.random.default_rng((11, 7)))
	for low, high in [(0.8, 1.4), (-0.5, 1.0), (1.15, 1.85), (0.42, 0.78), (-0.3, 0.65)] * 100:
		assert batched.uniform(low, high) == plain.uniform(low, high)
	for _ in range(50):
		assert batched.raw() == plain.random()
	batched.finish()
	assert plain.random() == batched.rng.random()
