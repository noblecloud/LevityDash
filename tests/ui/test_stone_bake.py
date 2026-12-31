"""The pictures of the block of stone between lava and ice (`devtools/lava_quick/rock.py`)."""
import hashlib
import sys

import numpy as np
import pytest

from LevityDash.lib.ui.frontends.PySide import thermalgpu

QL = thermalgpu.LAVA_QUICK
if str(QL) not in sys.path:
	sys.path.append(str(QL))


@pytest.fixture(scope='module')
def app(dashboard):
	return dashboard.app


def image_array(picture):
	picture = picture.convertToFormat(picture.Format.Format_RGB888)
	return np.frombuffer(picture.constBits(), np.uint8).reshape(picture.height(), picture.bytesPerLine())[:, :picture.width() * 3].reshape(picture.height(), picture.width(), 3).copy()


def digest(picture) -> str:
	a = image_array(picture)
	return hashlib.sha1(a.tobytes()).hexdigest()


def test_the_dry_rock_block_bakes_deterministically(app):
	import rock
	from bake import FIELD
	times = {}
	first = rock.rockpictures('62°', 16.67, times=times)
	second = rock.rockpictures('62°', 16.67)
	assert set(first) == {'rock', 'seams', 'shape'}
	for name in first:
		assert digest(first[name]) == digest(second[name]), name
		assert not first[name].hasAlphaChannel(), name
		tall = 1 if name == 'shape' else 2
		assert first[name].width() == round(FIELD[0] * 400) and first[name].height() == round(FIELD[1] * 400) * tall, name
	assert times['carve'] > 0 and times['trace'] > 0 and times['pictures'] > 0
	a = image_array(first['rock']).astype(float) / 255
	h = a.shape[0] // 2
	upper, lower = a[:h], a[h:]
	cov = lower[..., 2]
	inside = cov > 0.9
	assert inside.sum() > 30000                       # the block covers a real glyph
	assert cov.min() < 0.05 and cov.max() > 0.98      # and fades to the background
	# normals lean upright and are not flat grey
	nx, ny = upper[..., 0] * 2 - 1, upper[..., 1] * 2 - 1
	assert np.abs(nx[inside]).mean() > 0.02 and np.abs(ny[inside]).mean() > 0.02
	# depth runs from the front face (1) back into the side walls
	depth = lower[..., 1]
	assert depth[inside].max() > 0.95 and depth[inside].min() < 0.55
	# albedo tone spans the stone's two colours
	tone = lower[..., 0]
	assert 0.15 < tone[inside].mean() < 0.85 and tone[inside].max() > 0.8
	# the mask reads like the other shapes (green < 127 inside) so the bakery can find the ink span
	shape = image_array(first['shape'])
	assert (shape[..., 1] < 127).mean() > 0.05 and (shape[..., 1] < 127).mean() < 0.6


def test_the_same_cracks_carry_melt_water_and_ice(app):
	import bake
	import rock
	warm, cold = rock.rockpictures('8°', (80 - 32) / 1.8), rock.rockpictures('8°', (28 - 32) / 1.8)
	assert set(warm) == {'rock', 'seams', 'shape'}
	assert set(cold) - set(warm) == {'light', 'veins', 'lens', 'breaks'}
	for pictures in (warm, cold):
		seams = image_array(pictures['seams'])
		h = seams.shape[0] // 2
		inside = image_array(pictures['rock'])[h:, :, 2] > 230
		cracks = seams[:h, :, 0][inside] < 90
		assert 0.01 < cracks.mean() < 0.35                # there are cracks, and they are lines and not areas
	assert bake.crusted((86 - 32) / 1.8) > 0.8 and bake.crusted((97 - 32) / 1.8) == 0.16


def test_a_label_with_its_own_limits_has_its_own_stone(app):
	from bakery import SPAN, job
	from LevityDash.lib.ui.lava_ice import decode
	assert 'felt' not in job(90, 'f', 'lava')                # without stone the lava keeps its few plates
	assert job(62, 'f', 'rock', span=SPAN)['felt'] == job(62, 'f', 'rock')['celsius']
	spec = decode({'lava-from': '70°F', 'ice-until': '30°F', 'stone': True})
	assert job(70, 'f', 'lava', span=spec.span)['felt'] == pytest.approx(30, abs=0.01)
	assert job(30, 'f', 'rock', span=spec.span)['felt'] == pytest.approx(1, abs=0.01)
	assert spec.iceEnd * 1.8 + 32 == pytest.approx(30 - 40 * 20 / 52)
