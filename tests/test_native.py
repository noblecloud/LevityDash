"""The C kernels (`lib/native`) give the numpy results, to rounding; without a compiler everything still works."""
import dataclasses

import numpy as np
import pytest

from LevityDash.lib import native
from LevityDash.lib.ui import glass


@pytest.fixture(scope='module')
def kernels():
	native.warm()
	thread = native._state['thread']
	if thread is not None:
		thread.join(120)
	if native.lib() is None:
		pytest.skip('no C compiler here')


def test_box_blur_matches_scipy(kernels):
	from scipy.ndimage import uniform_filter1d
	a = np.random.default_rng(1).random((90, 130, 3)).astype(np.float32)
	want = a
	for axis in (0, 1):
		for _ in range(3):
			want = uniform_filter1d(want, 9, axis=axis, mode='nearest')
	assert np.abs(native.boxBlur(a, 4) - want).max() < 1e-5
	flat = a[..., 0].copy()
	assert native.boxBlur(flat, 4).shape == flat.shape


@pytest.mark.parametrize('style', ['liquid', 'frost'])
def test_glass_face_matches_numpy(kernels, monkeypatch, style):
	ground = (np.random.default_rng(2).random((300, 420, 3)) ** 2).astype(np.float32)
	g = dataclasses.replace(glass.Glass(), style=style, haze=.3)
	fast = glass.render(ground, 60, 40, 200, 130, 24, g)
	monkeypatch.setattr(native, 'lib', lambda: None)
	slow = glass.render(ground, 60, 40, 200, 130, 24, g)
	assert np.abs(fast - slow).max() < 2 / 255
