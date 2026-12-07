"""Rain on glass (`lib/ui/rainglass.py`): drops land, merge, run down; the pane dries when the rain stops."""
import numpy as np
import pytest

from LevityDash.lib.ui import glass, rainglass


def test_drops_land_merge_and_run_and_the_pane_dries():
	pane = rainglass.Pane(300, 200, seed=1)
	pane.warm(30, 0.8)
	assert len(pane.drops) > 50
	assert (pane.drops[:, 2] >= pane.slide).any() or pane.trails, 'heavy rain makes runners'
	busy = len(pane.drops)
	pane.warm(120, 0.0)
	assert len(pane.drops) < busy


def test_paint_parts_add_up_and_stay_in_range():
	pane = rainglass.Pane(120, 90, seed=2)
	pane.warm(20, 1.0)
	behind = np.random.default_rng(0).random((90, 120, 3)).astype(np.float32)
	rest = rainglass.paint(pane, behind, 1.0, 'rest')
	whole = rainglass.paint(pane, behind, 1.0, 'all')
	assert rest.shape == (90, 120, 4) and rest.dtype == np.uint8
	assert whole[..., 3].sum() >= rest[..., 3].sum()


def test_rate_and_decode():
	assert rainglass.fromRate(0) == 0 and 0 < rainglass.fromRate(1) < rainglass.fromRate(8) == 1
	assert glass.decode({'style': 'liquid', 'rain': 'auto'}).rain == 'auto'
	assert glass.decode({'style': 'liquid', 'rain': 0.4}).rain == 0.4
	assert glass.decode('liquid').rain is None
	assert glass.decode({'style': 'liquid', 'rain': 0.4}).key() == glass.decode('liquid').key()  # rain is not part of the face
	with pytest.raises(ValueError):
		glass.decode({'style': 'liquid', 'rain': 3})
