"""`devtools/sky_clouds/make_fluid_tile.py` (the periodic fluid tile `[Sky] cloud-fluid` reads) and the way the sky host, the shader and the Rust engine agree on it.
Pure Python (numpy): the generator is loaded by path, since importing the `LevityDash` package builds the config."""
import importlib.util
import re
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
SKY = ROOT / 'src' / 'LevityDash' / 'devtools' / 'sky_clouds'
CANVAS = ROOT / 'src' / 'LevityDash' / 'lib' / 'ui' / 'frontends' / 'PySide' / 'canvas'
TILE = CANVAS / 'shaders' / 'fluid_tile.png'


@pytest.fixture(scope='module')
def gen():
	spec = importlib.util.spec_from_file_location('make_fluid_tile', SKY / 'make_fluid_tile.py')
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


@pytest.fixture(scope='module')
def committed(gen):
	return gen.unpack(gen.read_png(TILE)).astype(float)  # [z, y, x, c]


def test_the_committed_tile_is_small_and_has_the_layout_the_shader_reads(gen):
	assert TILE.stat().st_size < 700_000
	atlas = gen.read_png(TILE)
	assert atlas.shape == (512, 512, 4) and atlas.dtype == np.uint8
	assert gen.unpack(atlas).shape == (64, 64, 64, 4)


def test_the_simulation_repeats_for_a_seed_and_differs_between_seeds(gen):
	a = gen.simulate(seed=3, steps=4)
	b = gen.simulate(seed=3, steps=4)
	c = gen.simulate(seed=4, steps=4)
	assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])
	assert not np.allclose(a[0], c[0])
	assert np.array_equal(gen.pack(*a), gen.pack(*b))


def test_the_velocity_is_incompressible(gen):
	scalar, u = gen.simulate(seed=3, steps=6)
	n = 64
	kx, ky, kz, k2 = gen._wavenumbers(n)
	uh = [np.fft.rfftn(c) for c in u]
	div = np.abs(kx * uh[0] + ky * uh[1] + kz * uh[2])
	assert div.max() < 1e-6 * np.abs(uh[0]).max() * n, 'div u = 0 to rounding (the projection removes the part along k)'
	assert 0.5 < u.std() < 1.5 * 3, 'a sane amount of motion'


def test_the_advected_scalar_stays_periodic_and_bounded(gen):
	scalar, _ = gen.simulate(seed=3, steps=6)
	assert np.isfinite(scalar).all() and abs(scalar.mean()) < 0.5 and 0.3 < scalar.std() < 3.0
	# a periodic field has no seam: the step across the wrap is no bigger than the steps inside
	for axis in range(3):
		inside = np.abs(np.diff(scalar, axis=axis)).mean()
		across = np.abs(np.take(scalar, [0], axis=axis) - np.take(scalar, [63], axis=axis)).mean()
		assert across < 1.4 * inside


def test_the_committed_tile_has_no_seams_on_any_axis(committed):
	for channel in range(4):
		vol = committed[..., channel]
		for axis in range(3):
			inside = np.abs(np.diff(vol, axis=axis)).mean()
			across = np.abs(np.take(vol, [0], axis=axis) - np.take(vol, [63], axis=axis)).mean()
			assert across < 1.5 * inside + 1.0, (channel, axis, across, inside)


def test_the_committed_tile_value_ranges(committed):
	r = committed[..., 0]
	assert r.min() == 0 and r.max() == 255
	assert abs(r.mean() - 127.5) < 2.0, 'the scalar is rank-equalised: uniform'
	hist = np.histogram(r, bins=8, range=(0, 256))[0] / r.size
	assert hist.min() > 0.11 and hist.max() < 0.14
	for channel in (1, 2, 3):
		v = committed[..., channel]
		assert abs(v.mean() - 127.5) < 8.0, 'the vector has no drift'
		assert 25.0 < v.std() < 75.0 and v.min() < 20 and v.max() > 235


def test_equalise_and_the_png_round_trip(gen, tmp_path):
	a = np.random.default_rng(1).standard_normal((4, 4, 4))
	e = gen.equalise(a)
	assert np.array_equal(np.sort(e.ravel()), (np.arange(64) + 0.5) / 64) and np.array_equal(np.argsort(e.ravel()), np.argsort(a.ravel()))
	img = np.random.default_rng(2).integers(0, 256, (16, 16, 4), dtype=np.uint8)
	gen.write_png(tmp_path / 't.png', img)
	assert np.array_equal(gen.read_png(tmp_path / 't.png'), img)


def test_host_shader_and_engine_agree_on_the_packing():
	shader = (CANVAS / 'shaders' / 'clouds.frag').read_text()
	rust = (ROOT / 'tools' / 'skyrender' / 'src' / 'sky.rs').read_text()
	assert 'FLUID = MODE == 1 ? 0.0 : floor(data2.w / 4.0) * 0.1' in shader
	assert 'mod(data2.w, 4.0)' in shader, 'the wind speed keeps its place under the units of 4'
	assert '(d[7] / 4.0).floor()' in rust and 'fluid_tile.png' in rust
	# nothing may touch data2.z (the atmosphere's whole turns of 8 pi live there)
	assert 'fluid' not in ''.join(re.findall(r'data2\.z[^\n]*', shader)).lower()
