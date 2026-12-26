"""The slab wall renderer: the GPU and numpy draw the same picture, and it is lit as it should be.

    poetry run pytest -q tests/test_slabs.py
"""
import numpy as np
import pytest

from LevityDash.lib.ui import slabs as wall
from LevityDash.lib.ui.slabs import Camera, Look, Slab, cpu

WIDTH, HEIGHT = 480, 300
UNIT = WIDTH / 1440
# two slabs side by side with a narrow gap, and a round one below
SLABS = [Slab(20, 20, 210, 180, 12), Slab(240, 20, 220, 180, 12, smoke=1.3), Slab(60, 214, 70, 70, 35)]


def ground() -> np.ndarray:
	y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
	return np.dstack([20 + x * 60 // WIDTH, 30 + y * 50 // HEIGHT, 50 + (x + y) * 40 // (WIDTH + HEIGHT)]).astype(np.uint8)


def light(lit: bool = True) -> np.ndarray:
	"""Premultiplied marks: a warm line close to the first slab's right edge and a half-clear patch on the round one."""
	picture = np.zeros((HEIGHT, WIDTH, 4), np.uint8)
	if lit:
		picture[60:160, 218:224] = (255, 200, 120, 255)
		picture[240:256, 80:110] = (60, 110, 100, 128)
	return picture


def look(angled: bool, day: float) -> Look:
	camera = Camera.frame(1440, 900) if angled else None
	return Look(unit=UNIT, day=day, camera=camera)


@pytest.fixture(scope='module')
def engine():
	pytest.importorskip('wgpu')
	from LevityDash.lib.ui.slabs.gpu import SlabEngine
	try:
		return SlabEngine()
	except Exception as error:  # noqa: BLE001 - no adapter or no device on this machine
		pytest.skip(f'no GPU adapter: {error}')


@pytest.mark.parametrize('day', [0.0, 1.0], ids=['night', 'day'])
@pytest.mark.parametrize('angled', [False, True], ids=['flat', 'angled'])
def test_gpu_and_cpu_draw_the_same_picture(engine, angled, day):
	g, e, how = ground(), light(), look(angled, day)
	a = engine.render(g, e, SLABS, how)
	b = cpu.render(g, e, SLABS, how)
	difference = np.abs(a.astype(int) - b.astype(int))
	assert difference.mean() < 0.3
	assert difference.max() <= 4


def test_engine_follows_a_new_ground_and_a_new_size(engine):
	g, e, how = ground(), light(), look(False, 0)
	first = engine.render(g, e, SLABS, how)
	other = engine.render(255 - g, e, SLABS, how)
	assert np.abs(first.astype(int) - other.astype(int)).mean() > 10
	assert np.array_equal(engine.render(g, e, SLABS, how), first)
	small = engine.render(g[:150, :240], e[:150, :240], SLABS[:1], how)
	assert small.shape == (150, 240, 4)
	assert np.array_equal(engine.render(g, e, SLABS, how), first)


@pytest.mark.parametrize('angled', [False, True], ids=['flat', 'angled'])
def test_result_is_opaque_and_the_size_of_the_ground(angled):
	for slabs in (SLABS, []):
		picture = cpu.render(ground(), light(), slabs, look(angled, 0))
		assert picture.shape == (HEIGHT, WIDTH, 4) and picture.dtype == np.uint8
		assert (picture[..., 3] == 255).all()


@pytest.mark.parametrize('angled', [False, True], ids=['flat', 'angled'])
def test_a_lit_mark_brightens_the_neighbours_edge(angled):
	how = look(angled, 0)
	lit = cpu.render(ground(), light(), SLABS, how).astype(float)
	dark = cpu.render(ground(), light(False), SLABS, how).astype(float)
	edge = (slice(70, 150), slice(242, 250))  # just inside the second slab's left edge
	far = (slice(70, 150), slice(430, 450))
	assert (lit[edge] - dark[edge])[..., :3].mean() > 4
	assert (lit[edge] - dark[edge]).mean() > 3 * (lit[far] - dark[far]).mean()


def test_more_than_32_slabs_raises():
	many = [Slab(i * 4, 10, 3, 3, 1) for i in range(33)]
	before = wall.backend()
	for draw in (cpu.render, wall.render):
		with pytest.raises(ValueError):
			draw(ground(), light(), many, Look(unit=UNIT))
	assert wall.backend() == before  # the mistake must not switch the GPU off


def test_gpu_refuses_more_than_32_slabs(engine):
	with pytest.raises(ValueError):
		engine.render(ground(), light(), [Slab(0, 0, 3, 3, 1)] * 33, Look(unit=UNIT))
