"""An image as the ground: fit, blur, dim and tint, and what happens when the file is missing."""
import pytest
from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

from LevityDash.lib.ui.colors import backdrop, theme, wallpaper


@pytest.fixture(autouse=True)
def clean():
	theme.reset()
	wallpaper.searchFolders.clear()
	wallpaper._warned.clear()
	yield
	theme.reset()
	wallpaper.searchFolders.clear()


@pytest.fixture
def photo(tmp_path):
	"""Left half red, right half blue, 40x20."""
	image = QImage(40, 20, QImage.Format.Format_RGB32)
	image.fill(QColor('#ff0000'))
	painter = QPainter(image)
	painter.fillRect(20, 0, 20, 20, QColor('#0000ff'))
	painter.end()
	path = tmp_path / 'photo.png'
	image.save(str(path))
	return path


def pixel(image, x, y):
	c = QColor(image.pixel(x, y))
	return c.red(), c.green(), c.blue()


def ground(photo, **extra):
	return backdrop.decode({'image': str(photo), **extra}).wallpaper


def test_cover_fills_the_box_and_keeps_the_halves(photo):
	image = ground(photo).render(QSize(80, 80))
	assert image.size() == QSize(80, 80)
	assert pixel(image, 5, 40)[0] > 200 and pixel(image, 75, 40)[2] > 200


def test_contain_leaves_the_fallback_above_and_below(photo):
	image = ground(photo, fit='contain', fallback='#00ff00').render(QSize(80, 80))
	assert pixel(image, 40, 2) == (0, 255, 0)
	assert pixel(image, 5, 40)[0] > 200


def test_dim_and_tint_change_the_picture(photo):
	plain = pixel(ground(photo).render(QSize(40, 20)), 5, 10)
	dimmed = pixel(ground(photo, dim=0.5).render(QSize(40, 20)), 5, 10)
	tinted = pixel(ground(photo, tint='#00ff00', **{'tint-amount': 0.5}).render(QSize(40, 20)), 5, 10)
	assert dimmed[0] == pytest.approx(plain[0] / 2, abs=3)
	assert tinted[1] > plain[1] + 80


def test_blur_softens_the_seam(photo):
	sharp = ground(photo).render(QSize(80, 40))
	soft = ground(photo, blur=0.2).render(QSize(80, 40))
	assert pixel(sharp, 36, 20)[0] > 240
	assert 40 < pixel(soft, 40, 20)[0] < 215


def test_a_missing_file_is_the_fallback_colour(tmp_path, caplog):
	spec = backdrop.decode({'image': 'nope.png', 'fallback': '#112233'})
	assert pixel(spec.wallpaper.render(QSize(10, 10)), 5, 5) == (0x11, 0x22, 0x33)


def test_a_relative_name_is_found_in_the_dashboards_folder(photo):
	wallpaper.searchFolders.append(photo.parent)
	assert backdrop.decode({'image': photo.name}).wallpaper.path == photo


def test_bad_keys_and_fits_say_so(photo):
	with pytest.raises(theme.ThemeError):
		backdrop.decode({'image': str(photo), 'blurr': 1})
	with pytest.raises(theme.ThemeError):
		backdrop.decode({'image': str(photo), 'fit': 'zoom'})


def test_grounds_compare_by_their_settings(photo):
	assert backdrop.decode({'image': str(photo), 'dim': 0.2}) == backdrop.decode({'image': str(photo), 'dim': 0.2})
	assert backdrop.decode({'image': str(photo), 'dim': 0.2}) != backdrop.decode({'image': str(photo), 'dim': 0.3})


def test_the_brush_paints_the_picture():
	brush = backdrop.Backdrop(color=QColor('#000')).brush(QRectF(0, 0, 4, 4))
	assert brush.color() == QColor('#000')
