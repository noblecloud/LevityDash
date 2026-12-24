"""Every shadow is three layers (lib/shadowstack.py): ratios, sun direction, and the card's cached image."""

import pytest

pytest.importorskip('PySide6')

from LevityDash.lib import light as lightlib, shadowstack  # noqa: E402


@pytest.fixture(autouse=True)
def _light_afterwards():
	yield
	lightlib.override(None)


def test_layers_are_one_sixteenth_a_quarter_and_the_whole():
	assert [l.scale for l in shadowstack.LAYERS] == [1 / 16, 1 / 4, 1.0]
	assert sum(l.weight for l in shadowstack.LAYERS) == pytest.approx(1.0)


def test_every_layer_leans_the_same_way_and_the_far_one_reaches_most():
	light = lightlib.Light(100, 20, 1.0, 'sun')
	stack = shadowstack.layers(light, 100.0, 0.1, 0.08, (0.6, 0.8))
	assert [round(x[0] / x[1], 3) for x in stack] == [0.75] * 3
	assert stack[0][1] < stack[1][1] < stack[2][1]
	assert stack[0][2] < stack[1][2] < stack[2][2]


def test_a_low_sun_stretches_and_softens_the_stack():
	low = shadowstack.layers(lightlib.Light(100, 3, 1.0, 'sun'), 100, 0.1, 0.08, (0, 1))[-1]
	high = shadowstack.layers(lightlib.Light(100, 80, 1.0, 'sun'), 100, 0.1, 0.08, (0, 1))[-1]
	assert low[1] > high[1] and low[2] > high[2]


def test_a_card_shadow_follows_the_light_key():
	from LevityDash.lib.ui import raised
	style = raised.PRESETS['soft']
	east = raised.shadowKey(lightlib.Light(90, 30, 1.0, 'sun'), 180)
	west = raised.shadowKey(lightlib.Light(270, 30, 1.0, 'sun'), 180)
	assert east != west
	a, margin = raised.shadowImage(200, 100, 12, style, 1.0, 'squircle', east)
	b, _ = raised.shadowImage(200, 100, 12, style, 1.0, 'squircle', west)
	assert a.width() == b.width() == round(200 + 2 * margin) and a != b
	assert margin == raised.shadowMargin(200, 100, style)


def test_a_blank_nodule_stand_in_is_transparent():
	"""`QPixmap(1, 1)` holds whatever the memory had; the orbit's stand-in showed it as a stray pixel on the clock."""
	from LevityDash.lib.ui.frontends.PySide.texteffect import _blankPixmap
	assert _blankPixmap().toImage().pixelColor(0, 0).alpha() == 0
