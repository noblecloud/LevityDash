"""A goo lights and shadows itself (`tone`, `shade`, `cast`...): the same picture as the old `[goo, bevel, shadow]` stack."""
import numpy as np
import pytest

from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect
from LevityDash.lib.ui.frontends.PySide import texteffect as te
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text

NEW = {'tone': '#1f4f8a', 'shade': 0.9, 'cast': 0.2, 'cast-softness': 0.09, 'cast-color': '#0c1424', 'cast-strength': 0.8}


def test_the_new_keys_round_trip():
	effect = text_effect.parse({'style': 'goo', 'dome': 0.07, **NEW})
	assert (effect.tone, effect.shade, effect.cast, effect.castSoftness, effect.castColor, effect.castStrength) == ('#1f4f8a', 0.9, 0.2, 0.09, '#0c1424', 0.8)
	assert text_effect.parse(effect.encode()) == effect
	bare = text_effect.parse({'style': 'goo'})
	assert (bare.tone, bare.shade, bare.cast, bare.castSoftness, bare.castColor, bare.castStrength) == (None, None, 0.0, 0.08, None, 1.0)
	assert bare.encode() == 'goo'
	with pytest.raises(ValueError):
		text_effect.parse({'style': 'goo', 'cast': '12px'})
	with pytest.raises(ValueError):
		text_effect.parse({'style': 'goo', 'shade': 4})


def _render(dashboard, effects, native: bool):
	from LevityDash.lib.ui import goonative
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	text = ClockComponent(box, format='%-I:%M', **{'text-effect': effects}).textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	layer = next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')
	path = layer.silhouette(text.path())
	ctx = layer._gooContext(path, path.boundingRect().height())
	saved = goonative._lib, goonative._tried
	if not native:
		goonative._lib, goonative._tried = None, True
	try:
		blob, core = te._gooField(ctx.mask(path), layer.effect, ctx.px)(0.0)
		blob = layer._gooFinish(ctx, blob, core)
		return layer._gooArrays(ctx, blob, False)[0]
	finally:
		goonative._lib, goonative._tried = saved


@pytest.mark.parametrize('native', [False, True])
def test_goo_fields_equal_the_old_stack(dashboard, native):
	lightlib.override(lightlib.Light(150.0, 40.0, 1.0, 'sun', 40.0))
	try:
		old = [{'style': 'goo', 'spread': 0.012, 'gloss': 0.4, 'rim': 0.3, 'dome': 0.068},
		       {'style': 'bevel', 'depth': 0.04, 'color': '#1f4f8a', 'strength': 0.9},
		       {'style': 'shadow', 'depth': 0.2, 'softness': 0.09, 'color': '#0c1424', 'strength': 0.8}]
		new = [{'style': 'goo', 'spread': 0.012, 'gloss': 0.4, 'rim': 0.3, 'dome': 0.068, **NEW}]
		a, b = _render(dashboard, old, native), _render(dashboard, new, native)
		assert a.shape == b.shape
		assert np.abs(a - b).max() <= 1 / 255
		assert a[..., 3].max() > 0 and (a[..., 3] > 0).sum() > 100
	finally:
		lightlib.override(None)


def test_a_bare_goo_has_no_bevel_or_shadow_and_a_stacked_one_wins(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	text = ClockComponent(box, format='%-I:%M', **{'text-effect': [{'style': 'goo', 'spread': 0.012}]}).textBox
	layer = next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')
	assert layer._gooParts(layer.effect) == (None, None)
	own = text_effect.parse({'style': 'goo', **NEW})
	bevel, shadow = layer._gooParts(own)
	assert (bevel.color, bevel.strength, shadow.depth, shadow.softness, shadow.color, shadow.strength) == ('#1f4f8a', 0.9, 0.2, 0.09, '#0c1424', 0.8)
	stacked = text_effect.parse({'style': 'bevel', 'color': '#ff0000'})
	layer.stack = (own, stacked)
	assert layer._gooParts(own)[0] is stacked


def test_overcast_fades_the_gloss_and_lifts_the_shade(dashboard):
	lightlib.override(lightlib.Light(150.0, 40.0, 1.0, 'sun', 40.0))
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	text = ClockComponent(box, format='%-I:%M', **{'text-effect': [{'style': 'goo', 'gloss': 1.0, 'rim': 1.0, 'tone': '#204080'}]}).textBox
	layer = next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')
	goo = layer.effect
	bevel, _ = layer._gooParts(goo)
	try:
		lightlib.setSky(cover=0.0)
		clear = layer._gooLook(goo, bevel)
		lightlib.setSky(cover=1.0)
		cloudy = layer._gooLook(goo, bevel)
		assert cloudy.gloss < clear.gloss * 0.3
		assert cloudy.dark < clear.dark and cloudy.rim < clear.rim
		assert layer._lookKey(layer._lightFor(goo))[4] > 0.9
	finally:
		lightlib.setSky(None, None, None)
		lightlib.override(None)
