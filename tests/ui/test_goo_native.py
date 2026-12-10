"""The compiled goo kernels give what their numpy and scipy twins give."""
import numpy as np
import pytest
from scipy.ndimage import convolve1d, distance_transform_edt, gaussian_filter

from LevityDash.lib.ui import goonative
from LevityDash.lib.ui.raised import _blurNumpy

pytestmark = pytest.mark.skipif(not goonative.available(), reason='no C compiler here: the numpy twins run')


def _masks(rng, shape):
	boxes = np.zeros(shape, bool)
	for _ in range(4):
		y, x = rng.integers(0, shape[0]), rng.integers(0, shape[1])
		boxes[y:y + rng.integers(1, shape[0] // 2 + 2), x:x + rng.integers(1, shape[1] // 2 + 2)] = True
	return [boxes, ~boxes, rng.random(shape) > 0.9, rng.random(shape) < 0.9]


@pytest.mark.parametrize('shape', [(120, 200), (37, 91), (1, 40), (30, 1)])
def test_edt_matches_scipy(shape):
	for mask in _masks(np.random.default_rng(3), shape):
		if mask.all():
			continue
		assert np.abs(goonative.edt(mask) - distance_transform_edt(mask)).max() < 1e-3


def test_edt_of_a_full_mask_falls_back_to_scipy():
	full = np.ones((8, 9), bool)
	assert np.array_equal(goonative.edt(full), distance_transform_edt(full).astype(np.float32))


@pytest.mark.parametrize('sigma', [0.8, 3.0, 11.5])
def test_gaussian_matches_scipy(sigma):
	a = np.random.default_rng(4).random((90, 150)).astype(np.float32)
	assert np.abs(goonative.gaussian(a, sigma) - gaussian_filter(a, sigma)).max() < 1e-5


@pytest.mark.parametrize('axis', [0, 1])
@pytest.mark.parametrize('mode', ['reflect', 'constant'])
def test_convolve_matches_scipy(axis, mode):
	a = np.random.default_rng(5).random((60, 80)).astype(np.float32)
	k = np.exp(-np.abs(np.arange(-9, 10)) / 3.0)
	k /= k.sum()
	assert np.abs(goonative.convolve(a, k, axis, mode) - convolve1d(a, k, axis=axis, mode=mode)).max() < 1e-5


@pytest.mark.parametrize('radius', [1, 2.7, 9])
def test_box_blur_matches_numpy(radius):
	a = np.random.default_rng(6).random((70, 110)).astype(np.float32)
	assert np.abs(goonative.boxBlur(a, radius) - _blurNumpy(a, radius)).max() < 1e-5


def test_pixmap_averages_and_quantises():
	rng = np.random.default_rng(7)
	out = rng.random((40, 60, 4)).astype(np.float32) * 1.2 - 0.1
	for ss in (1, 2, 4):
		small = out[:40 // ss * ss, :60 // ss * ss]
		hh, w = small.shape[0] // ss, small.shape[1] // ss
		mean = small.reshape(hh, ss, w, ss, 4).mean(axis=(1, 3)) if ss > 1 else small
		want = (np.clip(mean, 0, 1) * 255 + .5).astype(np.uint8)
		assert np.abs(goonative.pixmap(small, ss).astype(int) - want).max() <= 1


def test_compose_matches_the_numpy_way():
	rng = np.random.default_rng(8)
	blob = rng.random((20, 30)).astype(np.float32)
	cast = rng.random((20, 30)).astype(np.float32)
	rgb = rng.random((20, 30, 3)).astype(np.float32)
	colour = (0.1, 0.2, 0.3)
	for split in (False, True):
		body, ground = goonative.compose(blob, cast, rgb, None, None, 0.6, colour, 0.8, split)
		shadow = np.zeros((20, 30, 4), np.float32)
		c = cast * 0.6
		shadow[..., :3] = np.array(colour, np.float32) * c[..., None]
		shadow[..., 3] = c
		want = np.zeros_like(shadow) if split else shadow.copy()
		inv = 1.0 - blob
		want[..., :3] = rgb * blob[..., None] + want[..., :3] * inv[..., None]
		want[..., 3] = blob + want[..., 3] * inv
		want *= 0.8
		assert np.abs(body - want).max() < 1e-5
		if split:
			assert np.abs(ground - shadow).max() < 1e-5


def test_a_whole_goo_picture_is_the_same_either_way(dashboard):
	"""The milk clock, made with the kernels and with the twins, differs by rounding only."""
	from LevityDash.lib.ui.frontends.PySide import texteffect as te
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	effects = [{'style': 'goo', 'spread': 0.012, 'gloss': 0.4}, {'style': 'bevel', 'depth': 0.04}, {'style': 'shadow', 'depth': 0.2, 'softness': 0.09}]
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	text = ClockComponent(box, format='%-I:%M', **{'text-effect': effects}).textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	layer = next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')
	path = layer.silhouette(text.path())
	ctx = layer._gooContext(path, path.boundingRect().height())

	def make():
		blob, core = te._gooField(ctx.mask(path), layer.effect, ctx.px)(0.0)
		blob = layer._gooFinish(ctx, blob, core)
		still = layer._gooPixmap(ctx, layer._gooArrays(ctx, blob, False)[0]).toImage()
		baked = layer._gooBake(ctx, blob)
		lit = layer._gooPixmap(ctx, layer._gooArrays(ctx, baked, False)[0]).toImage() if baked is not None else still
		return [np.frombuffer(i.constBits(), np.uint8).astype(int) for i in (still, lit)]

	fast = make()
	saved = goonative._lib, goonative._tried
	goonative._lib, goonative._tried = None, True   # the twins
	try:
		slow = make()
	finally:
		goonative._lib, goonative._tried = saved
	for a, b in zip(fast, slow):
		assert a.shape == b.shape
		assert np.abs(a - b).max() <= 2
		assert np.abs(a - b).mean() < 0.01
