"""The liquid clock's renderer (`lib/ui/ferrofluid.py`): what it draws and how a change ends. No Qt."""
import numpy as np
import pytest
from scipy import ndimage

from LevityDash.lib.ui import ferrofluid as F

SCALE = 2.0
HOLES = {'0': 1, '1': 0, '2': 0, '3': 0, '4': 0, '5': 0, '6': 1, '7': 0, '8': 2, '9': 1}


@pytest.fixture(scope='module')
def renderer():
	return F.Renderer(SCALE, F.Style(), cache=12)


def liquid(picture: np.ndarray) -> np.ndarray:
	"""Where the fluid is: it is opaque, its shadow never is."""
	return picture[:, :, 3] > .95


@pytest.mark.parametrize('digit', HOLES)
def test_each_digit_is_one_drop_with_its_holes(renderer, digit):
	mask = liquid(renderer.still(digit))
	assert ndimage.label(mask)[1] == 1
	assert ndimage.label(~mask)[1] - 1 == HOLES[digit]


def test_colon_is_two_drops(renderer):
	assert ndimage.label(liquid(renderer.still(':')))[1] == 2


@pytest.mark.parametrize('text', ('88:88', '10:00', '9:59'))
def test_fluid_stays_off_the_canvas_edge(renderer, text):
	mask = liquid(renderer.still(text))
	assert not (mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any())


def test_the_same_picture_twice():
	style = F.Style('orange', azimuth=240)
	a, b = (F.Renderer(1.5, style).still('10:47') for _ in range(2))
	assert np.array_equal(a, b)


@pytest.mark.parametrize('fluid', ('black', 'white', 'orange', (.2, .5, .8)))
def test_every_fluid_draws_premultiplied(fluid):
	picture = F.Renderer(1.2, F.Style(fluid, ground=(.08, .09, .12))).still('1:2')
	assert picture.min() >= 0 and (picture[:, :, :3] <= picture[:, :, 3:] + 1e-4).all()
	assert liquid(picture).any()


@pytest.mark.parametrize('a, b', (('10:47', '10:48'), ('9:59', '10:00'), ('12:59', '1:00')))
def test_change_ends_exactly_on_the_still(a, b):
	renderer = F.Renderer(1.0, F.Style())
	x0, frames = renderer.change(a, b, 6)
	assert len(frames) == 6
	before, after = F.toBytes(renderer.still(a)), F.toBytes(renderer.still(b))
	x1 = x0 + frames[-1].shape[1]
	assert np.array_equal(frames[-1], after[:, x0:x1])
	# outside the strip nothing moves
	assert np.array_equal(before[:, :x0], after[:, :x0]) and np.array_equal(before[:, x1:], after[:, x1:])
	assert frames[2].flags['C_CONTIGUOUS'] and not np.array_equal(frames[2], frames[-1])


def test_one_digit_changing_draws_only_its_strip():
	renderer = F.Renderer(1.0, F.Style())
	x0, x1 = renderer.strip('10:47', '10:48')
	assert x0 > renderer.pixels[0] / 2 and x1 - x0 < renderer.pixels[0] / 2
	assert renderer.change('10:47', '10:47', 6) == (0, [])


def test_a_cancelled_picture_is_nothing():
	renderer = F.Renderer(1.0, F.Style())
	assert renderer.still('10:47', lambda: True) is None
	assert renderer.change('10:47', '10:48', 4, lambda: True) is None


def test_balls_start_and_end_on_the_digits():
	for a, b in (('1', '2'), (None, '1'), ('1', None)):
		start, end = F.balls(a, b, 0), F.balls(a, b, 1)
		assert len(start) == (F.N if a else 0) and len(end) == (F.N if b else 0)
	assert np.allclose(F.balls('3', '8', 1)[:, :3], F._digit('8'))
	assert F.balls(None, '1', .02)[:, 2].max() == pytest.approx(0)  # a new digit grows out of nothing
	assert sorted(F._match('3', 'p')) == list(range(F.N))
