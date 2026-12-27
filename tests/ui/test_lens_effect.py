"""`sunken.lens` on a card: it draws the well through glass, only there, and comes off again."""
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui import raised
from LevityDash.lib.ui.frontends.PySide.lenseffect import LensEffect
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from tests.conftest import pump

FULL = {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}
WELL = {'enabled': True, 'radius': '10%', 'weight': 0, 'fill': '#d0d0d0', 'sunken': True}
STRIPE = {'enabled': True, 'radius': '0%', 'weight': 0, 'fill': '#202020'}


def withLens(lens):
	return {**WELL, 'sunken': {'lens': lens}}


@pytest.fixture
def board(dashboard, monkeypatch):
	monkeypatch.setattr('LevityDash.lib.ui.raised.lampKey', lambda light=None, facing=None: (raised.LAMP_ANGLE, raised.LAMP_REACH, 1.0))
	group = Panel(parent=dashboard.scene.base, geometry=FULL)
	well = Panel(parent=group, geometry={'x': '20%', 'y': '20%', 'width': '40%', 'height': '40%'}, border=dict(WELL))
	# a dark bar running into the left edge of the well, for the glass to bend
	Panel(parent=well, geometry={'x': '0%', 'y': '20%', 'width': '60%', 'height': '10%'}, border=dict(STRIPE))
	pump(dashboard.app, 0.3)
	yield group, well
	group.scene().removeItem(group)


def grab(well, ratio: float = 1.0) -> np.ndarray:
	"""The well and a margin round it, as the scene draws them."""
	source = well.sceneBoundingRect().adjusted(-20, -20, 20, 20).toAlignedRect()
	image = QImage(int(source.width() * ratio), int(source.height() * ratio), QImage.Format.Format_ARGB32_Premultiplied)
	image.setDevicePixelRatio(ratio)
	image.fill(QColor('#e0e0e0'))
	painter = QPainter(image)
	painter.setRenderHints(QPainter.RenderHint.Antialiasing)
	well.scene().render(painter, QRectF(0, 0, source.width(), source.height()), QRectF(source), Qt.AspectRatioMode.IgnoreAspectRatio)
	painter.end()
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).astype(int)


@pytest.mark.parametrize('ratio', [1.0, 2.0])
@pytest.mark.parametrize('lens', [True, 'dome'])
def test_the_glass_changes_the_well_and_nothing_else(dashboard, board, lens, ratio):
	group, well = board
	plain = grab(well, ratio)
	well.state = {'border': withLens(lens)}
	pump(dashboard.app, 0.2)
	assert isinstance(well.graphicsEffect(), LensEffect)
	seen = grab(well, ratio)
	changed = np.abs(seen - plain).max(axis=2) > 2
	assert changed.any() and well.graphicsEffect().renders >= 1
	margin = int(19 * ratio)
	outside = changed.copy()
	outside[margin:-margin, margin:-margin] = False
	assert not outside.any()


def test_a_second_paint_reuses_the_picture(dashboard, board):
	group, well = board
	well.state = {'border': withLens(True)}
	pump(dashboard.app, 0.2)
	first = grab(well)
	bent = well.graphicsEffect().renders
	assert np.array_equal(grab(well), first) and well.graphicsEffect().renders == bent


@pytest.mark.parametrize('off', [{'enabled': False, 'shape': 'dome'}, False])
def test_off_is_the_well_as_before(dashboard, board, off):
	group, well = board
	plain = grab(well)
	well.state = {'border': withLens(True)}
	pump(dashboard.app, 0.2)
	well.state = {'border': withLens(off)}
	pump(dashboard.app, 0.2)
	assert well.graphicsEffect() is None
	assert np.array_equal(grab(well), plain)


def test_a_turned_board_has_its_glass_too(dashboard, board):
	group, well = board
	group.state = {'view': 'angled', 'turn': 12}
	pump(dashboard.app, 0.2)
	plain = grab(well)
	well.state = {'border': withLens(True)}
	pump(dashboard.app, 0.2)
	assert (np.abs(grab(well) - plain).max(axis=2) > 2).any()
	assert well.graphicsEffect().renders >= 1


TEMPLATE = Path(__file__).resolve().parents[2] / 'src/LevityDash/resources/example-config/templates/dashboards/Ceramic.levity'


def test_a_save_of_the_template_keeps_the_lenses(dashboard, tmp_path):
	central = dashboard.scene.base
	before = central.filePath
	try:
		central._load(TEMPLATE, interactive=False)
		pump(dashboard.app, 1.0)
		assert not any(isinstance(item.graphicsEffect(), LensEffect) for item in dashboard.scene.items())
		saved = tmp_path / 'saved.levity'
		assert central._save(saved.parent, saved.name)
		text = saved.read_text()
		# `$lens` itself is only restored where a save keeps the items' order (the same limit as every `$var` in a list)
		assert (text.count('shape: dome'), text.count('shape: pane'), 'enabled: $lens' in text) == (2, 1, True)
	finally:
		for child in list(central.childPanels):
			child.delete()
		central.clear()
		central.filePath = before
