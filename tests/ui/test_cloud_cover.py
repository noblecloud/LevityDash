import pytest

pytest.importorskip('PySide6.QtCanvasPainter')

from LevityDash.lib.ui.frontends.PySide.canvas.cloudsky import COVER_GAIN, coverShare, shaderCover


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


def test_shader_cover_lifts_a_partly_clouded_sky():
	assert shaderCover(0) == 0.0
	assert shaderCover(1) == pytest.approx(1.0)
	assert shaderCover(0.33) == pytest.approx(0.33 ** COVER_GAIN)
	assert shaderCover(0.33) > 0.5   # a third of the sky has to look like clouds
