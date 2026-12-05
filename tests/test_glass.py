"""Glass card faces (`lib/ui/glass.py`, Qt-free)."""
import numpy as np
import pytest

from LevityDash.lib.ui import glass


def test_decode_forms():
	assert glass.decode(None) is None and glass.decode('off') is None and glass.decode(False) is None
	assert glass.decode('frost').style == 'frost' and glass.decode(True).style == 'frost'
	g = glass.decode({'style': 'liquid', 'tint': '#102030', 'tint-amount': 0.5, 'blur': 0.1})
	assert g.style == 'liquid' and g.tintAmount == 0.5 and g.blur == 0.1
	assert g.tint == pytest.approx((16/255, 32/255, 48/255))


@pytest.mark.parametrize('bad', ['milk', {'style': 'frost', 'blur': -1}, 3.5, ['frost']])
def test_decode_rejects(bad):
	with pytest.raises((ValueError, TypeError)):
		glass.decode(bad)


@pytest.mark.parametrize('style', glass.STYLES)
def test_render_shape_alpha_and_edges(style):
	ground = np.random.default_rng(1).random((200, 300, 3), dtype=np.float32)
	face = glass.render(ground, 20, 30, 120, 80, 12, glass.decode(style))
	assert face.shape == (80, 120, 4) and face.dtype == np.float32
	assert 0 <= face.min() and face.max() <= 1
	assert face[0, 0, 3] == 0 and face[40, 60, 3] == 1      # corner cut away, middle solid


@pytest.mark.parametrize('style', glass.STYLES)
def test_card_past_the_scene_edge(style):
	ground = np.random.default_rng(2).random((100, 100, 3), dtype=np.float32)
	assert glass.render(ground, 70, 70, 60, 60, 8, glass.decode(style)).shape == (60, 60, 4)
	assert glass.render(ground, -10, -10, 60, 60, 8, glass.decode(style)).shape == (60, 60, 4)


def test_frost_is_blurrier_than_the_ground():
	ground = np.zeros((100, 100, 3), np.float32)
	ground[:, ::2] = 1
	face = glass.render(ground, 20, 20, 60, 60, 6, glass.Glass(tintAmount=0))
	assert face[20:40, 20:40, 0].std() < ground[20:40, 20:40, 0].std()


def test_size_is_a_share_of_the_short_side():
	"""The same card at twice the size gives the same picture (to rounding), so a display's pixel density does not change the look."""
	small = np.tile(np.linspace(0, 1, 100, dtype=np.float32)[None, :, None], (60, 1, 3))
	large = np.repeat(np.repeat(small, 2, 0), 2, 1)
	a = glass.render(small, 10, 10, 60, 40, 6, glass.decode('liquid'))
	b = glass.render(large, 20, 20, 120, 80, 12, glass.decode('liquid'))
	assert np.abs(b[::2, ::2] - a).mean() < 0.03


def test_raised_decode_and_round_trip():
	pytest.importorskip('PySide6')
	from LevityDash.lib.ui import raised
	assert raised.decode(None) is None and raised.decode('off') is None
	assert raised.decode('classic') == raised.PRESETS['classic']
	custom = raised.decode({'shadow': 0.3, 'edge': 0.2})
	assert custom.shadow == 0.3 and custom.edge == 0.2 and custom.highlight == 0
	assert raised.decode(raised.encode(custom)) == custom and raised.encode(raised.PRESETS['soft']) == 'soft'
	for bad in ('shiny', {'glow': 1}, {'edge': -1}, 4):
		with pytest.raises((ValueError, TypeError)):
			raised.decode(bad)


def test_corner_shapes_decode_and_squircle_mask_differs_from_round():
	from LevityDash.lib.ui import corners
	import numpy as np
	assert corners.decode('Squircle') == 'squircle' and corners.decode('rounded') == 'round'
	with pytest.raises(ValueError):
		corners.decode('blob')
	a, b = glass.roundedRectDistance(100, 80, 20), glass.roundedRectDistance(100, 80, 20, True)
	assert a.shape == b.shape and not np.allclose(a, b)
	assert a[40, 50] == pytest.approx(b[40, 50])        # the middle is the same


def test_liquid_middle_is_clear_and_the_rim_bends():
	"""Liquid glass shows the ground as it is in the flat middle and bends it only in the bevel at the rim."""
	ground = np.tile(np.linspace(0, 1, 200, dtype=np.float32)[None, :, None], (200, 1, 3))
	spec = glass.Glass(style='liquid', tintAmount=0, saturate=1, shine=0, blur=0.001, dispersion=0)
	face = glass.render(ground, 50, 50, 100, 100, 10, spec)
	assert np.abs(face[50, 40:60, 0] - ground[100, 90:110, 0]).max() < 0.02
	# At the left rim the ground is read from further in (to the right), so it is brighter than the ground there.
	assert face[50, 1, 0] > ground[100, 51, 0] + 0.01


def test_old_refraction_becomes_bend():
	assert glass.decode({'style': 'liquid', 'refraction': 0.32}).bend == pytest.approx(0.32 / glass.Glass.depth)
