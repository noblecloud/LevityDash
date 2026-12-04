import pytest

pytest.importorskip('PySide6.QtCanvasPainter')

from LevityDash.lib.ui.frontends.PySide.canvas.cloudsky import coverShare


@pytest.mark.parametrize('given, share', [
	(0.33, 0.33),      # the wire keeps the unit's own value: 33% arrives as a share
	(1.0, 1.0),
	(33, 0.33),        # a hand-written percentage
	(100, 1.0),
	(0, 0.0),
	(None, 0.0),
	(-1, 0.0),
	(150, 1.0),
])
def test_cover_share(given, share):
	assert coverShare(given) == pytest.approx(share)
