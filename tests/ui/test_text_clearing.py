"""`[Sky] cloud-clear-text`: cloud is brought down behind labels, and nothing else changes (`canvas/textclearing.py`)."""
import sys

import LevityDash  # noqa: F401  builds the QApplication
import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QBrush, QColor, QImage, QPainterPath
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene

from LevityDash.lib.ui.frontends.PySide.canvas import skysource, textclearing

FORMAT = QImage.Format.Format_RGBA8888_Premultiplied
SKY, CLOUD = (24, 50, 100), (225, 228, 232)


def _picture(color) -> QImage:
	image = QImage(300, 200, FORMAT)
	image.fill(QColor(*color))
	return image


def _pixels(image) -> np.ndarray:
	return np.frombuffer(image.constBits(), np.uint8).reshape(200, 300, 4)[..., :3].astype(int)


class _Label(QGraphicsPathItem):
	def __init__(self, rect, color='white', parent=None):
		path = QPainterPath()
		path.addRect(rect)
		super().__init__(path, parent)
		self.setBrush(QBrush(QColor(color)))


@pytest.fixture
def scene(monkeypatch):
	monkeypatch.setattr(sys.modules['LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text'], 'Text', _Label)
	scene = QGraphicsScene(QRectF(0, 0, 1500, 1000))
	yield scene
	scene.clear()


def test_off_by_default():
	assert skysource.DEFAULTS['cloud-clear-text'] == 0.0


def test_cloud_goes_down_behind_a_label_and_stays_elsewhere(scene):
	scene.addItem(_Label(QRectF(100, 100, 200, 30)))
	# half blue sky, so the sky is not a closed one
	picture = _picture(SKY)
	from PySide6.QtGui import QPainter
	p = QPainter(picture)
	p.fillRect(0, 0, 300, 40, QColor(*CLOUD))
	p.end()
	before = _pixels(picture).copy()
	textclearing.clearText(scene, picture, _picture(SKY), 1.0)
	after = _pixels(picture)
	assert after[23, 40].mean() < before[23, 40].mean() * 0.7, 'the cloud behind the label gives way'
	assert np.array_equal(after[:38, 200:], before[:38, 200:]), 'cloud away from it is left alone'
	assert np.abs(after[70:] - before[70:]).max() <= 1, 'open sky is left alone'
	assert (_pixels(picture) <= before).all(), 'nothing gets brighter'


def test_open_sky_and_night_cloud_do_not_change(scene):
	scene.addItem(_Label(QRectF(100, 100, 600, 200)))
	for ground, cloud in ((SKY, SKY), ((4, 6, 12), (18, 21, 28))):
		picture = _picture(cloud)
		before = _pixels(picture).copy()
		textclearing.clearText(scene, picture, _picture(ground), 1.0)
		assert np.abs(_pixels(picture) - before).max() <= 1  # (rounding)


def test_a_closed_bright_sky_is_dimmed_all_over(scene):
	scene.addItem(_Label(QRectF(100, 100, 200, 30)))
	picture = _picture(CLOUD)
	textclearing.clearText(scene, picture, _picture((150, 155, 165)), 1.0)
	luma = _pixels(picture) @ textclearing.LUMA / 255
	assert luma[23, 40] < luma[150, 250] < 0.75


def test_small_labels_get_more_than_big_ones_and_cards_and_dark_ink_are_left_out(scene):
	from types import SimpleNamespace

	class Card(QGraphicsRectItem):
		border = SimpleNamespace(_fill=SimpleNamespace(alpha=0.6), _glassed=lambda: False)

	class Bare(QGraphicsRectItem):
		border = SimpleNamespace(_fill=None, _glassed=lambda: False)

	card, bare = Card(0, 0, 10, 10), Bare(0, 0, 10, 10)
	scene.addItem(card)
	scene.addItem(bare)
	_Label(QRectF(0, 0, 100, 20), parent=card)
	_Label(QRectF(200, 0, 100, 20), parent=bare)
	scene.addItem(_Label(QRectF(400, 0, 300, 200)))
	scene.addItem(_Label(QRectF(800, 0, 100, 20), 'black'))
	hidden = _Label(QRectF(1000, 0, 100, 20))
	hidden.setVisible(False)
	scene.addItem(hidden)
	boxes = {round(b.x()): share for b, share in textclearing.textBoxes(scene)}
	assert set(boxes) == {200, 400}
	assert boxes[200] == 1.0 and boxes[400] == pytest.approx(textclearing.BIG_SHARE)


def test_the_veil_is_kept_until_a_label_moves(scene):
	label = _Label(QRectF(100, 100, 200, 30))
	scene.addItem(label)
	ground = _picture(SKY)
	first = textclearing.clearText(scene, _picture(CLOUD), ground, 1.0)
	assert textclearing.clearText(scene, _picture(CLOUD), ground, 1.0, first) is first
	label.setPos(0, 300)
	assert textclearing.clearText(scene, _picture(CLOUD), ground, 1.0, first) is not first


def test_a_day_name_is_left_alone(scene, monkeypatch):
	# it is a hole cut in the board; clearing cloud behind it makes a second, bigger hole
	class Day(_Label):
		pass

	monkeypatch.setattr(sys.modules['LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph'], 'DayLabel', Day)
	scene.addItem(_Label(QRectF(200, 0, 100, 20)))
	scene.addItem(Day(QRectF(600, 0, 300, 200)))
	assert [round(b.x()) for b, _ in textclearing.textBoxes(scene)] == [200]


def _broken(picture, ground=SKY):
	"""A cloud with a thick core and thin, bright fringe in the top 40 rows, over open sky, to see what thinning keeps."""
	from PySide6.QtGui import QPainter
	p = QPainter(picture)
	p.fillRect(0, 0, 300, 40, QColor(*CLOUD))
	p.end()
	pixels = np.frombuffer(picture.bits(), np.uint8).reshape(200, 300, 4)
	# fringe: the left half of the cloud is thin (half way to the sky), the right half is body
	pixels[:40, :150, :3] = (np.array(SKY) * 0.55 + np.array(CLOUD) * 0.45).astype(np.uint8)
	return picture


@pytest.mark.parametrize('style', sorted(textclearing.STYLES))
def test_thinning_takes_the_thin_cloud_first_and_leaves_the_rest(scene, style):
	scene.addItem(_Label(QRectF(100, 100, 600, 30)))
	picture = _broken(_picture(SKY))
	before = _pixels(picture).copy()
	textclearing.thinCloud(scene, picture, _picture(SKY), 1.0, style)
	after = _pixels(picture)
	assert (after[:40, :150].mean() < before[:40, :150].mean() - 5) or style == 'thin-dim', 'the thin part gives way (thin-dim only darkens it)'
	assert after[:38, 150:].mean() <= before[:38, 150:].mean(), 'the body does not get brighter'
	assert np.abs(after[100:] - before[100:]).max() <= 1, 'open sky far from the label is left alone'


@pytest.mark.parametrize('style', sorted(textclearing.STYLES))
def test_thinning_far_from_labels_changes_nothing(scene, style):
	scene.addItem(_Label(QRectF(1000, 800, 100, 30)))
	picture = _broken(_picture(SKY))
	before = _pixels(picture).copy()
	textclearing.thinCloud(scene, picture, _picture(SKY), 1.0, style)
	assert np.abs(_pixels(picture)[:60] - before[:60]).max() <= 1, 'cloud away from every label is left alone'


def test_thinning_keeps_its_mask_until_a_label_moves(scene):
	label = _Label(QRectF(100, 100, 200, 30))
	scene.addItem(label)
	ground = _picture(SKY)
	first = textclearing.thinCloud(scene, _picture(CLOUD), ground, 1.0, 'drift')
	assert textclearing.thinCloud(scene, _picture(CLOUD), ground, 1.0, 'drift', first) is first
	label.setPos(0, 300)
	assert textclearing.thinCloud(scene, _picture(CLOUD), ground, 1.0, 'drift', first) is not first


def test_the_style_defaults_to_the_patch():
	assert skysource.DEFAULTS['cloud-clear-style'] == 'patch'
