"""LevityDash's glass faces use the optional `borosilicate` package when it can build the same face, and its own copy
when it is absent (or the package model has not caught up with a field)."""
import dataclasses
import sys

import numpy as np
import pytest

from LevityDash.lib.ui import glass


@pytest.fixture(autouse=True)
def _freshPackageLookup(monkeypatch):
	"""Every test starts with the package lookup untried, so an env var or a stubbed model is not masked by a cache."""
	monkeypatch.setattr(glass, '_PACKAGE', False)


def _package():
	model = glass._packageModel()
	if model is None:
		pytest.skip('borosilicate is not installed (the optional glass extra)')
	return model


def test_without_the_package_the_local_copy_paints(monkeypatch):
	ground = np.random.default_rng(1).random((160, 220, 3), dtype=np.float32)
	monkeypatch.setattr(glass, '_PACKAGE', None)
	assert glass.backend() == 'local'
	face = glass.render(ground, 20, 20, 100, 70, 10, glass.decode('liquid'))
	assert np.array_equal(face, glass._renderLocal(ground, 20, 20, 100, 70, 10, glass.decode('liquid')))


def test_switch_turns_the_package_off(monkeypatch):
	monkeypatch.setenv('LEVITY_GLASS_PACKAGE', '0')
	assert glass.backend() == 'local'


def test_a_missing_package_falls_back_to_the_local_copy(monkeypatch):
	monkeypatch.setitem(sys.modules, 'borosilicate', None)
	assert glass.backend() == 'local'
	ground = np.random.default_rng(5).random((100, 140, 3), dtype=np.float32)
	face = glass.render(ground, 10, 10, 70, 50, 8, glass.decode('frost'))
	assert face.shape == (50, 70, 4)


def test_decode_keeps_apple_alias():
	apple = glass.decode({'style': 'liquid', 'look': 'apple'})
	assert apple.style == 'liquid' and apple.depth == pytest.approx(0.12) and apple.bend == 1.0
	assert apple == dataclasses.replace(glass.decode('liquid'), **glass.APPLE)


def test_rain_and_ice_stay_on_the_glass():
	g = glass.decode({'style': 'liquid', 'rain': 'auto', 'ice': 0.4})
	assert g.rain == 'auto' and g.ice == pytest.approx(0.4)
	assert g.key() == glass.decode({'style': 'liquid', 'rain': 0.9, 'ice': 0.8}).key()


def test_package_backend_is_reported_when_installed(monkeypatch):
	_package()
	monkeypatch.delenv('LEVITY_GLASS_PACKAGE', raising=False)
	assert glass.backend() == 'borosilicate'


@pytest.mark.parametrize('style', ['frost', 'liquid'])
@pytest.mark.parametrize('squircle', [False, True])
@pytest.mark.parametrize('card', [(20, 20, 100, 70, 10), (5, 5, 60, 60, 8), (200, 20, 80, 120, 20)])
def test_package_face_matches_the_local_copy(style, squircle, card, monkeypatch):
	"""When the package paints, its face is the local face (within 1/255, the CPU tiers' parity bar)."""
	_package()
	monkeypatch.delenv('LEVITY_GLASS_PACKAGE', raising=False)
	ground = np.random.default_rng(2).random((260, 320, 3), dtype=np.float32)
	g = glass.decode({'style': style, 'edge': 'squircle', 'haze': 0.3})
	x, y, w, h, r = card
	package = glass.render(ground, x, y, w, h, r, g, squircle)
	local = glass._renderLocal(ground, x, y, w, h, r, g, squircle)
	assert np.abs(package - local).max() <= 1 / 255 + 1e-6


def test_package_is_actually_called(monkeypatch):
	model = _package()
	monkeypatch.delenv('LEVITY_GLASS_PACKAGE', raising=False)
	calls = []
	real = model.render
	monkeypatch.setattr(model, 'render', lambda *a, **k: calls.append(1) or real(*a, **k))
	ground = np.random.default_rng(3).random((120, 160, 3), dtype=np.float32)
	glass.render(ground, 10, 10, 90, 60, 8, glass.decode('liquid'))
	assert calls == [1]


def test_even_rim_stays_on_the_local_copy(monkeypatch):
	"""A package model without `even` cannot draw the rim evenness under haze and cloud; that face stays local."""
	model = _package()
	if hasattr(model.Glass, 'even'):
		pytest.skip('this package model carries `even`')
	monkeypatch.delenv('LEVITY_GLASS_PACKAGE', raising=False)
	g = dataclasses.replace(glass.decode('liquid'), even=0.6)
	ground = np.random.default_rng(4).random((120, 160, 3), dtype=np.float32)
	assert glass._renderPackage(ground, 10, 10, 90, 60, 8, g) is None
	assert glass.render(ground, 10, 10, 90, 60, 8, g).shape == (60, 90, 4)
