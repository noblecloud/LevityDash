"""`lib/ui/lens.py`: what a glass lens in a well bends, and how it is written."""
import numpy as np
import pytest

from LevityDash.lib.ui import lens as lenses
from LevityDash.lib.ui import raised

LIGHT = (55.0, 0.8, 1.0)


def picture(w, h) -> np.ndarray:
	"""A premultiplied picture with detail everywhere."""
	out = np.random.default_rng(1).integers(0, 200, (h, w, 4), np.uint8)
	out[..., 3] = 255
	return out


def test_the_middle_of_a_pane_is_left_as_it_is():
	m = lenses.lensMap(320, 200, 30, lenses.Lens(), 1.0, 2.0, LIGHT)
	image = picture(320, 200)
	seen = lenses.refract(image, m)
	edge = m.margin
	assert np.array_equal(seen[edge:-edge, edge:-edge], image[edge:-edge, edge:-edge])
	assert not np.array_equal(seen[:, :30], image[:, :30])
	assert np.hypot(m.dx, m.dy).max() > 3


@pytest.mark.parametrize('shape', lenses.SHAPES)
def test_no_bend_moves_nothing(shape):
	m = lenses.lensMap(200, 200, 100, lenses.Lens(shape, bend=0.0, shine=0.0), 1.0, 2.0, LIGHT)
	assert not m.dx.any() and not m.dy.any() and not m.gloss.any()
	image = picture(200, 200)
	assert np.array_equal(lenses.refract(image, m), image)


@pytest.mark.parametrize('shape', lenses.SHAPES)
def test_nothing_folds(shape):
	m = lenses.lensMap(256, 256, 128, lenses.Lens(shape, bend=1.5), 1.0, 2.0, LIGHT)
	inside = m.mask[128] > 0.99
	read = np.arange(256) + m.dx[128]
	assert (np.diff(read[inside]) > 0).all()


@pytest.mark.parametrize('w, h', [(320, 160), (320, 161), (250, 200), (251, 177)])
def test_a_sliced_map_is_the_map_of_that_size(w, h):
	lens = lenses.Lens()
	sliced = lenses.lensMap(320, 300, 30, lens, 1.0, 2.0, LIGHT).sliced(h, w)
	made = lenses.lensMap(w, h, 30, lens, 1.0, 2.0, LIGHT)
	for name in ('dx', 'dy', 'fx', 'fy', 'gloss', 'mask'):
		assert np.array_equal(getattr(sliced, name), getattr(made, name)), name


def test_too_short_to_slice_is_built():
	m = lenses.lensMap(320, 300, 30, lenses.Lens(), 1.0, 2.0, LIGHT).sliced(40)
	assert m.dx.shape == (40, 320)


def test_an_identity_warp_is_the_map():
	m = lenses.lensMap(120, 90, 20, lenses.Lens(), 1.0, 2.0, LIGHT)
	warped = m.warped(np.eye(3), 120, 90)
	inside = m.mask == 1
	assert np.allclose(warped.dx[inside], m.dx[inside], atol=1e-3)
	assert np.abs(warped.gloss.astype(int) - m.gloss)[inside].max() <= 1


@pytest.mark.parametrize('written', [True, 'dome', {'bend': 0.5}, {'shape': 'dome', 'depth': 0.3, 'shine': 0.5},
                                     {'enabled': False, 'shape': 'dome'}, {'enabled': True, 'shape': 'pane'}])
def test_written_and_read_back(written):
	lens = lenses.decode(written)
	assert lenses.encode(lens) == written
	style = raised.decodeSunken({'lens': written})
	assert raised.decodeSunken(raised.encodeSunken(style)) == style


@pytest.mark.parametrize('off', [None, False, 'off', 'false', 'none'])
def test_off_is_no_lens(off):
	assert lenses.decode(off) is None
	assert raised.decodeSunken({'lens': off}).lens is None


@pytest.mark.parametrize('bad', ['ball', 7, {'shape': 'cube'}, {'bend': 2}, {'depth': -1}, {'colour': 'red'}])
def test_a_bad_lens_is_an_error(bad):
	with pytest.raises((ValueError, TypeError)):
		raised.decodeSunken({'lens': bad})
