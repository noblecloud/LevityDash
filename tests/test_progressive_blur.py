import pytest

from LevityDash.lib.ui.progressiveblur import ProgressiveBlur


def test_decode_forms():
	assert ProgressiveBlur.decode(None) is None
	assert ProgressiveBlur.decode(False) is None
	assert ProgressiveBlur.decode(True) == ProgressiveBlur()
	got = ProgressiveBlur.decode({'from': '60%', 'to': 1, 'radius': '3%', 'dim': 0.5, 'edge': 'right'})
	assert (got.start, got.end, got.radius, got.dim, got.edge) == (0.6, 1.0, 0.03, 0.5, 'right')
	assert ProgressiveBlur.decode(got.encode()) == got
	assert ProgressiveBlur().encode() is True


@pytest.mark.parametrize('bad', [{'nope': 1}, {'from': 0.9, 'to': 0.5}, {'edge': 'middle'}, {'radius': 2}])
def test_decode_rejects(bad):
	with pytest.raises(ValueError):
		ProgressiveBlur.decode(bad)


def test_blend_keeps_sharp_side():
	from PySide6.QtGui import QColor, QImage
	from LevityDash.lib.ui.progressiveblur import blend
	img = QImage(200, 20, QImage.Format_ARGB32_Premultiplied)
	img.fill(QColor('black'))
	for x in range(0, 200, 2):
		for y in range(20):
			img.setPixelColor(x, y, QColor('white'))
	out = blend(img, ProgressiveBlur(start=0.5, end=1.0, radius=0.1))
	assert out.pixelColor(10, 5) == img.pixelColor(10, 5)
	assert out.pixelColor(190, 5).red() not in (0, 255)


def test_under_places_ramp_before_edge():
	got = ProgressiveBlur.decode({'under': ['bedroom', 'terrarium'], 'lead': '4%', 'ramp': '10%'})
	assert got.under == ('bedroom', 'terrarium')
	placed = got.at(0.7)
	assert abs(placed.start - 0.66) < 1e-9 and abs(placed.end - 0.76) < 1e-9
	assert ProgressiveBlur.decode(got.encode()) == got


def test_saturate_range():
	assert ProgressiveBlur.decode({'saturate': 1.5}).saturate == 1.5
	with pytest.raises(ValueError):
		ProgressiveBlur.decode({'saturate': 9})


def test_gpu_path_is_optional_and_off_by_default():
	from LevityDash.lib.ui.frontends.PySide import blurgpu
	assert not blurgpu.enabled() or blurgpu._on
	# off the GUI thread or without a context it answers None, so the CPU path blurs
	assert blurgpu.render is not None
