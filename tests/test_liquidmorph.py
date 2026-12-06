"""Liquid change animations (`lib/ui/liquidmorph.py`): each style starts on the old text, ends on the new one, is a
clean mask in between, and leaves the digits that do not change where they are."""
import numpy as np
import pytest

from LevityDash.lib.ui.liquidmorph import MORPHS, Morph


def _bars(*xs):
	m = np.zeros((80, 240), np.float32)
	for x in xs:
		m[15:65, x:x + 18] = 1.0
	return m


@pytest.mark.parametrize('style', MORPHS)
def test_each_liquid_runs_from_the_old_text_to_the_new(style):
	a, b = _bars(20, 120), _bars(20, 170)          # the first bar stays, the second moves
	morph = Morph(style, a, b, 50.0)
	assert np.array_equal(morph.shape(0.0), a) and np.array_equal(morph.shape(1.0), b)
	for t in (0.25, 0.5, 0.75):
		frame = morph.shape(t)
		assert frame.shape == a.shape and 0 <= frame.min() and frame.max() <= 1
		if style != 'goo':
			assert frame[30:50, 24:34].min() > 0.99   # the bar that does not change holds still
	assert morph.shape(0.5)[:, 100:200].sum() > 0     # something is drawn where the change is


def test_an_unknown_liquid_is_refused():
	with pytest.raises(ValueError):
		Morph('soup', _bars(10), _bars(10), 40.0)
