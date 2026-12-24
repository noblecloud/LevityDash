"""Every shadow is three layers (lib/shadowstack.py): ratios, sun direction, soft edges and the card's cached picture."""

import dataclasses

import numpy as np
import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QImage, QPainterPath  # noqa: E402

from LevityDash.lib import light as lightlib, shadowstack  # noqa: E402


@pytest.fixture(autouse=True)
def _light_afterwards():
	yield
	lightlib.override(None)


def test_layers_are_one_sixteenth_a_quarter_and_the_whole():
	layers = shadowstack.stack(16.0, 32.0, 48.0)
	assert [(l.dx, l.dy, l.blur) for l in layers] == [(1, 2, 3), (4, 8, 12), (16, 32, 48)]


def test_shift_leaves_nothing_behind_and_never_wraps():
	a = np.arange(1, 13, dtype=np.float32).reshape(3, 4)
	assert shadowstack.shift(a, 1, 1).tolist() == [[0, 0, 0, 0], [0, 1, 2, 3], [0, 5, 6, 7]]
	assert shadowstack.shift(a, -1, 0)[:, -1].tolist() == [0, 0, 0]
	assert not shadowstack.shift(a, 9, 0).any()


def _alpha(image):
	image = image.convertToFormat(QImage.Format.Format_Alpha8)
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width()].astype(int)


def test_a_shadow_fades_smoothly_to_nothing():
	"""The old one was a stack of strokes: it had bands, and ended in an edge."""
	from LevityDash.lib.ui import shadows
	path = QPainterPath()
	path.addRect(QRectF(0, 0, 200, 200))
	image, box = shadows.stackImage(path, shadowstack.stack(0, 20, 15), 2.0)
	a = _alpha(image)
	assert a[0].max() <= 1 and a[-1].max() <= 1 and a[:, 0].max() <= 1 and a[:, -1].max() <= 1
	middle = a[:, int((100 - box.left()) * 2)]
	below = middle[int((202 - box.top()) * 2):]
	assert below[0] > 60 and np.diff(below).max() <= 1 and np.diff(below[8:]).min() > -12


def test_a_card_shadow_follows_the_light():
	from LevityDash.lib.ui import raised
	style = raised.PRESETS['soft']
	east = raised.shadowKey(lightlib.Light(90, 30, 1.0, 'sun'), 180)
	west = raised.shadowKey(lightlib.Light(270, 30, 1.0, 'sun'), 180)
	_, a = raised.shadowImage(200, 100, 12, style, 1.0, 'squircle', east)
	_, b = raised.shadowImage(200, 100, 12, style, 1.0, 'squircle', west)
	assert a.center().x() > 100 > b.center().x()
	straight = raised.shadowImage(200, 100, 12, style)[1].center()
	assert abs(straight.x() - 100) < 1 and straight.y() > 50


@pytest.mark.parametrize('preset', ['soft', 'classic'])
def test_a_card_shadow_stays_within_the_margin(preset):
	from LevityDash.lib.ui import raised
	style = raised.PRESETS[preset]
	margin = raised.shadowMargin(200, 100, style)
	room = QRectF(0, 0, 200, 100).adjusted(-margin - 1, -margin - 1, margin + 1, margin + 1)
	for azimuth in range(0, 360, 45):
		key = raised.shadowKey(lightlib.Light(azimuth, 3, 1.0, 'sun'), 180)
		assert room.contains(raised.shadowImage(200, 100, 12, style, 1.0, 'squircle', key)[1])


def test_a_card_is_not_darkened_by_its_own_shadow_and_strength_counts():
	from LevityDash.lib.ui import raised
	style = raised.PRESETS['soft']
	image, box = raised.shadowImage(200, 100, 12, style)
	a = _alpha(image)
	row, column = int(50 - box.top()), int(100 - box.left())
	assert a[row, column] == 0 and a[int(103 - box.top()), column] > 30
	lighter = _alpha(raised.shadowImage(200, 100, 12, dataclasses.replace(style, shadow=style.shadow / 2))[0])
	assert lighter.max() < 0.65 * a.max()


def test_a_blank_nodule_stand_in_is_transparent():
	"""`QPixmap(1, 1)` holds whatever the memory had; the orbit's stand-in showed it as a stray pixel on the clock."""
	from LevityDash.lib.ui.frontends.PySide.texteffect import _blankPixmap
	assert _blankPixmap().toImage().pixelColor(0, 0).alpha() == 0
