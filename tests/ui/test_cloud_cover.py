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


def test_a_grabbed_picture_owns_its_pixels():
	"""The sky grab points at the widget's readback buffer, which the next frame refills: a kept QImage that
	does not own its bytes goes stale and the glass face's `scaled()` reads freed memory (Qt 6.12)."""
	from PySide6.QtGui import QImage
	from LevityDash.lib.ui.frontends.PySide.canvas.cloudsky import _owned

	source = QImage(8, 4, QImage.Format.Format_RGBA8888)
	source.fill(0xFF0000FF)            # red, already the format asked for: convertToFormat alone would not copy
	kept = _owned(source)
	source.fill(0x00FF00FF)            # the widget reuses the buffer
	assert kept.format() == QImage.Format.Format_RGBA8888
	assert kept.pixelColor(0, 0).red() == 255
	assert kept.pixelColor(0, 0).green() == 0


def test_a_grabbed_picture_is_converted_to_rgba8888():
	from PySide6.QtGui import QImage
	from LevityDash.lib.ui.frontends.PySide.canvas.cloudsky import _owned

	source = QImage(4, 3, QImage.Format.Format_RGB32)
	source.fill(0x0000FF)
	kept = _owned(source)
	assert kept.format() == QImage.Format.Format_RGBA8888
	assert kept.size() == source.size()
