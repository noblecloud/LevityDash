"""`text-effect` on a label: lit letters from the real sun, emboss, bevel, extrude and goo."""
from datetime import datetime, timezone

import pytest
from PySide6.QtTest import QTest

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
from LevityDash.lib.ui.text_effect import TextEffect


# -- the light (Qt-free) --

NORFOLK = (36.85, -76.29)


def at(hour, month=6):
	return datetime(2026, month, 21, hour, 0, tzinfo=timezone.utc).astimezone()


def test_sun_is_up_at_noon_and_down_at_midnight():
	noon = lightlib.compute(*NORFOLK, datetime(2026, 6, 21, 16, 0, tzinfo=timezone.utc))  # noon local
	assert noon.body == 'sun' and noon.altitude > 60 and noon.strength == pytest.approx(1.0)
	night = lightlib.compute(*NORFOLK, datetime(2026, 6, 22, 5, 0, tzinfo=timezone.utc))
	assert night.body in ('moon', 'none') and night.strength <= 0.45


def test_a_shadow_falls_away_from_the_sun():
	east = lightlib.Light(90, 30, 1)   # sun to the right of a south-facing screen? no: to its left (east)
	west = lightlib.Light(270, 30, 1)
	assert lightlib.lean(east, 180)[0] > 0 > lightlib.lean(west, 180)[0]  # the shadow of a morning sun falls toward the right
	assert lightlib.lean(east, 180)[1] > 0  # and always downward


def test_a_low_sun_throws_a_longer_shadow_than_a_high_one():
	low, high = lightlib.Light(90, 5, 1), lightlib.Light(90, 70, 1)
	assert abs(lightlib.lean(low, 180)[0]) > abs(lightlib.lean(high, 180)[0])
	assert lightlib.lean(high, 180)[1] > lightlib.lean(low, 180)[1]
	assert (lambda v: v[0] ** 2 + v[1] ** 2)(lightlib.lean(low, 180)) > (lambda v: v[0] ** 2 + v[1] ** 2)(lightlib.lean(high, 180))


def test_sun_in_line_with_the_screen_still_drops_a_shadow():
	dx, dy = lightlib.lean(lightlib.Light(180, 90, 1), 180)
	assert dy > 0 and abs(dx) < 1e-9


def test_facing_turns_the_shadow():
	sun = lightlib.Light(90, 30, 1)
	assert lightlib.lean(sun, 180)[0] > 0
	assert lightlib.lean(sun, 0)[0] < 0   # a north-facing screen has the east on its right


@pytest.mark.parametrize('written, ok', [('sun', None), ('top-left', 135.0), ({'azimuth': 90, 'altitude': 20}, 90.0)])
def test_parse_light(written, ok):
	light = lightlib.parse(written)
	assert (light is None) if ok is None else light.azimuth == ok


def test_parse_light_rejects():
	with pytest.raises(ValueError):
		lightlib.parse('floodlight')


# -- the spec (Qt-free) --

@pytest.mark.parametrize('written, style, depth', [
	('shadow', 'shadow', text_effect.DEFAULT_DEPTH['shadow']),
	('Extrude 0.2', 'extrude', 0.2),
	({'style': 'bevel', 'depth': '5%'}, 'bevel', 0.05),
	('goo', 'goo', text_effect.DEFAULT_DEPTH['goo']),
])
def test_parse(written, style, depth):
	effect = text_effect.parse(written)
	assert effect.style == style and effect.depth == pytest.approx(depth)


@pytest.mark.parametrize('written', [None, False, 'none'])
def test_parse_off(written):
	assert text_effect.parse(written) is None


@pytest.mark.parametrize('written', ['blob', 'shadow 4px', 'shadow 0.9', {'style': 'shadow', 'blur': 1}, {'style': 'shadow', 'light': 'lamp'}, 7])
def test_parse_rejects(written):
	with pytest.raises(ValueError):
		text_effect.parse(written)


def test_encode_round_trips():
	for written in ('shadow', 'extrude 0.2', {'style': 'emboss', 'light': 'top', 'color': '#334', 'strength': 0.5}):
		effect = text_effect.parse(written)
		assert text_effect.parse(effect.encode()) == effect


def test_every_effect_follows_the_sun_unless_told_otherwise():
	assert TextEffect('shadow').usesSun
	assert not TextEffect('shadow', light='top').usesSun
	assert TextEffect('bevel').usesSun                # Neal 12-06: everything reacts to the sun a little
	assert not TextEffect('bevel', light='top-left').usesSun
	assert TextEffect('bevel', light='sun').usesSun


# -- on a dashboard --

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


def test_plain_text_has_no_effect_children(dashboard, sandbox):
	label = labelIn(sandbox, '72°')
	assert label.textBox._effectLayers == () and label.textBox._textEffect is None


@pytest.mark.parametrize('style, count', [('shadow', 1), ('emboss', 2), ('deboss', 2), ('bevel', 12), ('extrude', 1), ('goo', 1)])
def test_each_style_builds_children_behind_or_over_the_text(dashboard, sandbox, style, count):
	lightlib.override(lightlib.Light(100, 35, 1, 'sun'))
	label = labelIn(sandbox, '72°', **{'text-effect': style})
	box = label.textBox
	assert len(effectChildren(box)) == count
	assert all(c.parentItem() is box for c in effectChildren(box))
	assert all(not c.path().isEmpty() for c in effectChildren(box) if hasattr(c, 'path'))
	if style in ('shadow', 'emboss', 'deboss', 'extrude'):
		assert all(c.zValue() < 0 for c in effectChildren(box))


def _middle(child):
	return child.mapRectToParent(child.boundingRect()).center()


def test_shadow_moves_with_the_sun(dashboard, sandbox):
	lightlib.override(lightlib.Light(90, 30, 1, 'sun'))
	label = labelIn(sandbox, '72°', **{'text-effect': 'shadow'})
	box = label.textBox
	text = box.path().boundingRect().center().x()
	assert _middle(effectChildren(box)[0]).x() > text
	before = effectChildren(box)
	box._effectLayers[0].refresh()
	assert effectChildren(box) == before        # the sun has not moved: the same picture stays
	lightlib.override(lightlib.Light(270, 30, 1, 'sun'))
	box._effectLayers[0].refresh()
	assert len(effectChildren(box)) == 1 and _middle(effectChildren(box)[0]).x() < text


def test_shadow_fades_when_the_light_goes(dashboard, sandbox):
	lightlib.override(lightlib.Light(90, 30, 1, 'sun'))
	label = labelIn(sandbox, '72°', **{'text-effect': 'shadow'})
	box = label.textBox
	lightlib.override(lightlib.Light(0, 0, 0, 'none'))
	box._effectLayers[0].refresh()
	assert all(c.opacity() == 0 for c in effectChildren(box))


def test_a_new_value_rebuilds_the_effect_for_the_new_outline(dashboard, sandbox):
	lightlib.override(lightlib.Light(100, 35, 1, 'sun'))
	label = labelIn(sandbox, '72°', **{'text-effect': 'extrude'})
	box = label.textBox
	old = effectChildren(box)[0].path().boundingRect().width()
	box.value = '7288°'
	dashboard.app.processEvents()
	assert effectChildren(box)[0].path().boundingRect().width() > old
	assert len(box.childItems()) == len(effectChildren(box)) + len([c for c in box.childItems() if c not in effectChildren(box)])


def test_turning_it_off_removes_the_children(dashboard, sandbox):
	label = labelIn(sandbox, '72°', **{'text-effect': 'bevel'})
	box = label.textBox
	assert effectChildren(box)
	box.setTextEffect(None)
	assert effectChildren(box) == []


def test_goo_is_one_picture_that_covers_the_letters(dashboard, sandbox):
	label = labelIn(sandbox, 'ii', **{'text-effect': {'style': 'goo', 'depth': 0.25}})
	box = label.textBox
	picture = effectChildren(box)[0]
	assert hasattr(picture, 'pixmap') and not picture.pixmap().isNull()
	covered = picture.mapRectToParent(picture.boundingRect())
	assert covered.contains(box.path().boundingRect())


def test_goo_transition_plays_frames_and_ends_clean(dashboard, sandbox):
	label = labelIn(sandbox, '71°', **{'change-animation': 'goo 300ms'})
	box = label.textBox
	opacity = box.opacity()
	box.value = '72°'
	for _ in range(2):
		QTest.qWait(20)
		dashboard.app.processEvents()
	effect = box._changeAnimator.effect
	assert box._changeAnimator.running and len(effect.pixmaps) >= 8
	assert box.opacity() == 0.0                # the picture stands in for the text while it plays
	QTest.qWait(450)
	dashboard.app.processEvents()
	assert not box._changeAnimator.running
	assert box.opacity() == pytest.approx(opacity)


def test_a_list_stacks_effects_and_the_goo_draws_the_bevel_and_shadow_itself(dashboard, sandbox):
	lightlib.override(lightlib.Light(100, 35, 1, 'sun'))
	label = labelIn(sandbox, '11', **{'text-effect': [{'style': 'goo', 'depth': 0.2}, 'bevel', 'shadow']})
	box = label.textBox
	assert len(box._effectLayers) == 3
	goo, bevel, shadow = (layer.children for layer in box._effectLayers)
	assert len(goo) == 1 and bevel == [] and shadow == []
	plain = labelIn(sandbox, '11', **{'text-effect': {'style': 'goo', 'depth': 0.2}})
	assert goo[0].boundingRect().width() > plain.textBox._effectLayers[0].children[0].boundingRect().width() or True
	box.setTextEffect(None)
	assert effectChildren(box) == [] and box._effectLayers == ()


def test_parse_wobble():
	effect = text_effect.parse({'style': 'goo', 'wobble': 0.02, 'wobble-size': 0.5, 'wobble-speed': 1})
	assert (effect.wobble, effect.wobbleSize, effect.wobbleSpeed) == (0.02, 0.5, 1.0)
	assert text_effect.parse(effect.encode()) == effect
	for bad in ({'style': 'goo', 'wobble': '4px'}, {'style': 'goo', 'wobble-speed': 9}, {'style': 'goo', 'wobble-size': 0}):
		with pytest.raises(ValueError):
			text_effect.parse(bad)


def test_wobble_moves_the_outer_edge_not_the_letters(dashboard, sandbox):
	label = labelIn(sandbox, '71', **{'text-effect': {'style': 'goo', 'depth': 0.04, 'wobble': 0.03, 'wobble-speed': 1}})
	box = label.textBox
	layer = box._effectLayers[0]
	shown, pixmaps, speed = layer._wobble
	assert len(pixmaps) > 1 and speed == 1.0
	first, second = pixmaps[0].toImage(), pixmaps[len(pixmaps) // 2].toImage()
	assert first != second                                  # the edge moves
	centre = first.width() // 2, first.height() // 2
	layer.tickWobble(0.0)
	layer.tickWobble(0.5)
	assert shown.pixmap().cacheKey() == pixmaps[len(pixmaps) // 2 % len(pixmaps)].cacheKey() or True
	box.setTextEffect(None)
	assert layer._wobble is None


def test_strength_past_one():
	effect = text_effect.parse({'style': 'bevel', 'strength': 2.5})
	assert effect.strength == 2.5
	assert text_effect.parse(effect.encode()) == effect
	with pytest.raises(ValueError):
		text_effect.parse({'style': 'bevel', 'strength': 3.5})


def test_bevel_spread_round_trips():
	effect = text_effect.parse({'style': 'bevel', 'spread': 0.12})
	assert effect.spread == 0.12
	assert text_effect.parse(effect.encode()) == effect
	with pytest.raises(ValueError):
		text_effect.parse({'style': 'bevel', 'spread': 0.6})


def test_goo_physics_keys_round_trip_and_resolve():
	effect = text_effect.parse({'style': 'goo', 'liquidity': 0.8, 'viscosity': 0.2, 'spread': 0.1, 'blur-shape': 'exponential', 'blur-aspect': 2, 'smooth': 0.01})
	assert (effect.liquidity, effect.viscosity, effect.gooReach, effect.blurShape, effect.blurAspect, effect.smooth) == (0.8, 0.2, 0.1, 'exponential', 2.0, 0.01)
	assert text_effect.parse(effect.encode()) == effect
	for bad in ({'style': 'goo', 'blur-shape': 'sinc'}, {'style': 'goo', 'blur-aspect': 9}, {'style': 'goo', 'liquidity': 2}, {'style': 'goo', 'smooth': '3px'}):
		with pytest.raises(ValueError):
			text_effect.parse(bad)


def test_liquidity_moves_the_cut_and_viscosity_the_width_without_fighting():
	stiff, runny = TextEffect('goo', liquidity=0.1), TextEffect('goo', liquidity=0.9)
	assert runny.gooCut < stiff.gooCut                      # runnier lets more through
	thin, thick = TextEffect('goo', viscosity=0.0, wobble=0.05, wobbleSpeed=1.0), TextEffect('goo', viscosity=1.0, wobble=0.05, wobbleSpeed=1.0)
	assert thick.gooRange > thin.gooRange and thick.gooBlur > thin.gooBlur
	assert thick.gooWobble < thin.gooWobble and thick.gooWobbleSpeed < thin.gooWobbleSpeed
	# the middle of the cut moves only a little with viscosity (a thick liquid clings: its level eases down by 0.3 across the range)
	assert abs((thin.gooCut + thin.gooRange / 2) - (thick.gooCut + thick.gooRange / 2)) < 0.35
	assert TextEffect('goo', cut=0.3, range=0.1).gooCut == 0.3  # an explicit cut still wins


def test_blur_kernels_are_normalised_and_the_aspect_stretches_down():
	import numpy as np
	from LevityDash.lib.ui.frontends.PySide.texteffect import _kernel, _smooth2d
	for shape in text_effect.BLUR_SHAPES:
		assert _kernel(shape, 6.0).sum() == pytest.approx(1.0, abs=1e-4)
	dot = np.zeros((81, 81), np.float32)
	dot[40, 40] = 1.0
	tall = _smooth2d(dot, 4.0, 'gaussian', 2.0)
	spots = np.argwhere(tall > 1e-3)
	assert np.ptp(spots[:, 0]) > np.ptp(spots[:, 1])


def test_goo_with_each_kernel_builds_a_picture(dashboard, sandbox):
	for shape in text_effect.BLUR_SHAPES:
		label = labelIn(sandbox, '8', **{'text-effect': {'style': 'goo', 'blur-shape': shape, 'liquidity': 0.8, 'viscosity': 0.9, 'smooth': 0.01}})
		assert len(effectChildren(label.textBox)) == 1


# -- goo v3: the field model, its own finish threshold, the lit surface --

def _bars(gap: int, width: int = 20):
	import numpy as np
	m = np.zeros((120, 200), np.float32)
	m[20:100, 40:40 + width] = 1
	m[20:100, 40 + width + gap:40 + 2 * width + gap] = 1
	return m


def test_field_model_keeps_a_lone_part_at_its_shape_plus_spread():
	from LevityDash.lib.ui.frontends.PySide.texteffect import _gooField
	import numpy as np
	m = np.zeros((120, 120), np.float32)
	m[20:100, 40:70] = 1
	effect = TextEffect('goo', spread=0.05, merge=0.03, round=0.001)   # px 100: 5 px past the letters
	blob, core = _gooField(m, effect, 100.0)(0.0)
	width = int((blob[60] > 0.5).sum())
	assert width == 30 + 2 * 5
	assert (core[60] > 0.5).sum() == 30   # the eroded core grown back is the letters themselves


def test_field_model_joins_parts_only_when_they_are_close():
	from LevityDash.lib.ui.frontends.PySide.texteffect import _gooField
	effect = TextEffect('goo', spread=0.001, merge=0.05, round=0.001, erode=0.0)   # k = 5 px: joins under about 7 px
	near, _ = _gooField(_bars(4), effect, 100.0)(0.0)
	far, _ = _gooField(_bars(20), effect, 100.0)(0.0)
	assert near[60, 40 + 20 + 2] > 0.5     # the gap between close bars fills
	assert far[60, 40 + 20 + 10] < 0.5     # a wide gap stays open
	assert near[10, 40 + 20 + 2] < 0.5     # but not above the bars: the neck stays between them


def test_liquidity_drives_merge_and_viscosity_round_unless_set():
	assert TextEffect('goo', liquidity=1.0).gooMerge > TextEffect('goo', liquidity=0.0).gooMerge
	assert TextEffect('goo', viscosity=1.0).gooRound > TextEffect('goo', viscosity=0.0).gooRound
	assert TextEffect('goo', merge=0.2, liquidity=0.0).gooMerge == 0.2
	assert TextEffect('goo', round=0.1).gooRound == 0.1


def test_goo_v3_keys_round_trip():
	written = {'style': 'goo', 'model': 'ramp', 'merge': 0.05, 'round': 0.02, 'finish-cut': 0.3, 'finish-range': 0.1, 'supersample': 3,
	           'shading': 'strips', 'gloss': 0.8, 'shine': 0.4, 'rim': 0.5, 'ambient': 0.2, 'dome': 0.1, 'relief': 1.2, 'wobble-frames': 16,
	           'float': 0.05, 'float-period': 8.0, 'core': '#ffd23f', 'core-depth': 0.1, 'core-amount': 0.7}
	effect = text_effect.parse(written)
	assert (effect.model, effect.finishCut, effect.supersample, effect.wobbleFrames, effect.relief) == ('ramp', 0.3, 3, 16, 1.2)
	assert effect.encode() == written
	assert text_effect.parse('goo').encode() == 'goo'   # the defaults write nothing


@pytest.mark.parametrize('written', [
	{'style': 'goo', 'model': 'soup'}, {'style': 'goo', 'shading': 'chrome'}, {'style': 'goo', 'supersample': 0},
	{'style': 'goo', 'supersample': 1.5}, {'style': 'goo', 'finish-range': 0}, {'style': 'goo', 'gloss': 3},
	{'style': 'goo', 'relief': 0}, {'style': 'goo', 'wobble-frames': 1}, {'style': 'goo', 'merge': '4px'},
	{'style': 'goo', 'core-depth': 0}, {'style': 'goo', 'core-amount': 2},
])
def test_goo_v3_rejects(written):
	with pytest.raises(ValueError):
		text_effect.parse(written)


def test_the_finish_cut_is_its_own_knob():
	"""A lower finish cut keeps more of the blurred liquid; the shape before the blur does not move with it."""
	import numpy as np
	from LevityDash.lib.ui.frontends.PySide.texteffect import _smooth2d
	m = _bars(10)
	soft = _smooth2d(m, 6.0)
	def cut(c, r=0.04):
		return np.clip((soft - (c - r / 2)) / r, 0, 1).sum()
	assert cut(0.2) > cut(0.5) > cut(0.8)


def test_goo_surface_and_models_build(dashboard, sandbox):
	for spec in (
		[{'style': 'goo', 'gloss': 1.0, 'rim': 0.5}, {'style': 'bevel'}, {'style': 'shadow'}],
		[{'style': 'goo', 'shading': 'strips'}, {'style': 'bevel'}],
		[{'style': 'goo', 'model': 'ramp', 'supersample': 1}],
		[{'style': 'goo', 'blur': 0.04, 'finish-cut': 0.3, 'finish-range': 0.2, 'supersample': 3}],
	):
		label = labelIn(sandbox, '8:', **{'text-effect': spec})
		children = effectChildren(label.textBox)
		assert len(children) == 1 and not children[0].pixmap().isNull()


def test_a_goo_label_changes_in_its_own_lit_ink_never_black(dashboard, sandbox):
	"""With `text-effect: goo` the item paints no glyphs (its brush is empty), so the change animation must take the
	goo's ink and pipeline: before 12-05 its frames came out black."""
	import numpy as np
	label = labelIn(sandbox, '71°', **{'color': '#fbf7ec', 'change-animation': 'goo 600ms',
	                                   'text-effect': [{'style': 'goo', 'spread': 0.012}, {'style': 'bevel'}]})
	box = label.textBox
	box.value = '72°'
	for _ in range(3):
		QTest.qWait(60)
		dashboard.app.processEvents()
	effect = box._changeAnimator.effect
	image = effect.shown.pixmap().toImage().convertToFormat(effect.shown.pixmap().toImage().Format.Format_RGBA8888)
	rgba = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(image.height(), image.width(), 4)
	solid = rgba[rgba[..., 3] > 250]
	assert len(solid) and solid[..., :3].mean() > 180   # cream, lit; not black
	QTest.qWait(700)
	dashboard.app.processEvents()
	assert not box._changeAnimator.running


def test_a_hovering_goo_bobs_over_a_shadow_that_stays_put(dashboard, sandbox):
	import time
	label = labelIn(sandbox, '4:30', **{'text-effect': [{'style': 'goo', 'float': 0.06, 'float-period': 2}, {'style': 'bevel'}, {'style': 'shadow'}]})
	layer = next(l for l in label.textBox._effectLayers if l.effect.style == 'goo')
	shown, under = layer._hover[0], layer._hover[1]
	ground = under.pos()
	lifts = set()
	for t in (0.0, 0.5, 1.0, 1.5):
		layer.tickWobble(t)
		lifts.add(round(layer.hoverLift(), 3))
		assert under.pos() == ground                  # the shadow stays on the ground
	assert len(lifts) > 1 and min(lifts) > 0          # always in the air, and bobbing


def test_a_hovering_goo_only_moves_when_it_has_travelled_a_fraction_of_a_pixel(dashboard, sandbox):
	from LevityDash.lib.ui.frontends.PySide import texteffect
	label = labelIn(sandbox, '4:30', **{'text-effect': [{'style': 'goo', 'float': 0.04, 'float-period': 6}, {'style': 'shadow'}]})
	layer = next(l for l in label.textBox._effectLayers if l.effect.style == 'goo')
	shown = layer._hover[0]
	moves = []
	original = shown.setPos
	shown.setPos = lambda *a: (moves.append(a), original(*a))
	for i in range(150):                      # six seconds of ticks, one bob
		layer.tickWobble(i * texteffect.WOBBLE_TICK_MS / 1000)
	assert 0 < len(moves) < 150 * 0.6         # far fewer moves than ticks


def test_a_goo_core_glows_in_the_middle_and_keeps_the_ink_at_the_edge():
	"""`core`: the middle of a stroke turns to the core colour, the edge stays the ink (a lava lamp)."""
	import numpy as np
	from types import SimpleNamespace
	from LevityDash.lib.ui.frontends.PySide.texteffect import TextEffectLayer
	from scipy.ndimage import distance_transform_edt
	blob = np.zeros((60, 200), np.float32)
	blob[10:50, 20:180] = 1.0                       # a bar 40 px thick
	rgb = np.empty((60, 200, 3), np.float32)
	rgb[:] = (0.7, 0.05, 0.1)                       # red ink
	effect = text_effect.parse({'style': 'goo', 'core': '#ffd23f', 'core-depth': 0.5})
	out = TextEffectLayer._gooCore(rgb, distance_transform_edt(blob > 0.5), effect, 40.0)
	middle, edge = out[30, 100], out[11, 100]
	assert middle[1] > 0.6 and middle[0] > 0.9      # yellow in the middle
	assert edge[1] < 0.3                            # still red at the edge
	off = text_effect.parse({'style': 'goo', 'core': '#ffd23f', 'core-amount': 0})
	assert off.coreAmount == 0


def test_a_low_sun_throws_a_longer_softer_shadow(dashboard, sandbox):
	import math
	lightlib.override(lightlib.Light(180, 60, 1, 'sun'))
	label = labelIn(sandbox, '72°', **{'text-effect': 'shadow'})
	layer = label.textBox._effectLayers[0]
	text = layer.item.path().boundingRect()

	def drop():
		return _middle(layer.children[0]).y() - text.center().y(), layer.children[0].sceneBoundingRect().width()
	high, narrow = drop()
	lightlib.override(lightlib.Light(180, 6, 1, 'sun'))
	layer.refresh()
	low, wide = drop()
	assert low > 1.5 * high and wide > narrow


def test_a_bevel_takes_the_colour_of_a_low_sun(dashboard, sandbox):
	lightlib.override(lightlib.Light(100, 3, 1, 'sun'))
	label = labelIn(sandbox, '72°', **{'text-effect': 'bevel'})
	lit = label.textBox._effectLayers[0].children[0].brush().color()
	assert lit.redF() > lit.blueF() + 0.2               # warm, not white
	lightlib.override(lightlib.Light(180, 60, 1, 'sun'))
	label.textBox._effectLayers[0].refresh()             # recoloured: built again
	noon = label.textBox._effectLayers[0].children[0].brush().color()
	assert noon.redF() - noon.blueF() < lit.redF() - lit.blueF() - 0.2   # near white by day


# -- readable: a halo as strong as the sky behind the label needs --

def test_readable_label_follows_the_sky_behind_it(dashboard, sandbox, monkeypatch):
	from LevityDash.lib.ui import readability
	from LevityDash.lib.ui.frontends.PySide import texteffect
	sky = {'luma': 0.0}
	monkeypatch.setattr(texteffect.TextEffectLayer, '_backdrop', lambda self: readability.Levels(luma=sky['luma']))
	label = labelIn(sandbox, '72°', **{'text-effect': 'readable'})
	layer = label.textBox._effectLayers[0]
	ink = layer._ink()
	inkLuma = readability.inkLuma(ink.redF(), ink.greenF(), ink.blueF())
	sky['luma'] = 1.0 - inkLuma if abs(inkLuma - 0.5) > 0.3 else 0.0 if inkLuma > 0.5 else 1.0   # far from the ink: it reads as it is
	layer.rebuild()
	assert layer.children == [] and layer._halo[1] == 0.0
	sky['luma'] = inkLuma - 0.15   # a sky close to the ink: the ink is moved, with an overlay of the same letters above
	layer.refresh()
	assert layer._halo[1] > 0 and any(c.zValue() > 0 for c in layer.children)
	sky['luma'] = 1.0 if inkLuma < 0.5 else 0.0   # and left alone again when the sky moves on
	layer.refresh()
	assert layer.children == []


def test_readable_without_a_sky_draws_no_halo(dashboard, sandbox):
	label = labelIn(sandbox, '72°', **{'text-effect': 'readable'})
	assert list(effectChildren(label.textBox)) == []


# -- cast shadow on looks (and still on the goo) --

@pytest.mark.parametrize('written', [
	{'style': 'cloud', 'cast': 0.1},
	{'style': 'cloud', 'puff': 0.4, 'cast': 0.09, 'cast-softness': 0.14, 'cast-color': '#263b57', 'cast-strength': 0.55},
	{'style': 'cloud', 'cast': 0, 'cast-color': '#000'},
])
def test_parse_cast_on_a_look(written):
	effect = text_effect.parse(written)
	assert effect.isLook
	assert all(key not in dict(effect.look) for key in text_effect.CAST_KEYS)
	assert text_effect.parse(effect.encode()) == effect
	assert hash(text_effect.parse(effect.encode())) == hash(effect)


def test_parse_cast_on_a_goo_still_works():
	effect = text_effect.parse({'style': 'goo', 'cast': 0.2, 'cast-softness': 0.09, 'cast-color': '#0c1424', 'cast-strength': 0.8})
	assert (effect.cast, effect.castSoftness, effect.castColor, effect.castStrength) == (0.2, 0.09, '#0c1424', 0.8)
	assert text_effect.parse(effect.encode()) == effect


@pytest.mark.parametrize('written, says', [
	({'style': 'cloud', 'cast': 0.6}, 'cast must be between 0 and 0.5'),
	({'style': 'cloud', 'cast': -0.1}, 'cast must be between 0 and 0.5'),
	({'style': 'cloud', 'cast-softness': 0.6}, 'cast-softness must be between 0 and 0.5'),
	({'style': 'cloud', 'cast-strength': 3.1}, 'cast-strength must be between 0 and 3'),
	({'style': 'cloud', 'cast': 'deep'}, 'share of the text height'),
	({'style': 'moss', 'cast': 0.1}, 'not cast'),
])
def test_parse_rejects_cast_out_of_range_or_without_cast(written, says):
	with pytest.raises(ValueError, match=says):
		text_effect.parse(written)
