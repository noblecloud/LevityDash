"""The ceramic look on a dashboard: cards paint their layers, wells are inset, the shipped template builds, a save keeps it."""
from pathlib import Path

import pytest
import yaml
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QStyleOptionGraphicsItem

from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui import raised
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from tests.conftest import pump

TEMPLATE = Path(__file__).resolve().parents[2] / 'src/LevityDash/resources/example-config/templates/dashboards/Ceramic.levity'
RAISED = {'enabled': True, 'radius': '10%', 'weight': 0, 'fill': '#e0e0e0', 'raised': {'style': 'ceramic', 'shade': '#00000080', 'glaze': '#ffffff00', 'lip': '#ffffff00'}}
SUNKEN = {'enabled': True, 'radius': '10%', 'weight': 0, 'fill': '#e0e0e0', 'sunken': {'shade': '#00000080', 'shine': '#ffffffff'}}


@pytest.fixture
def card(dashboard, monkeypatch):
	panel = Panel(parent=dashboard.scene.base, geometry={'x': '20%', 'y': '20%', 'width': '30%', 'height': '40%'})
	# the lamp from the top left, whatever the sun and the way the board faces say
	monkeypatch.setattr('LevityDash.lib.ui.raised.lampKey', lambda light=None, facing=None: (raised.LAMP_ANGLE, raised.LAMP_REACH, 1.0))
	yield panel
	panel.scene().removeItem(panel)


def paint(edge):
	"""The border alone on mid grey, and how light it is at a place in the card, as shares of its size."""
	bounds = edge.boundingRect()
	image = QImage(bounds.size().toSize(), QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(QColor('#e0e0e0'))
	painter = QPainter(image)
	painter.translate(-bounds.topLeft())
	edge.paint(painter, QStyleOptionGraphicsItem())
	painter.end()
	rect = edge.path().boundingRect()

	def at(x, y):
		where = QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height()) - bounds.topLeft()
		return image.pixelColor(where.toPoint()).lightness()
	return at


def test_a_ceramic_card_has_dark_below_and_light_above(dashboard, card):
	card.state = {'border': dict(RAISED)}
	pump(dashboard.app, 0.2)
	edge = card.borderProp
	at = paint(edge)
	assert at(0.5, 1.02) < 224 and at(0.5, -0.02) > at(0.5, 1.02) + 10
	assert at(0.5, 0.5) == 224                  # nothing of the shadow falls on the face itself
	first = edge._shadow
	paint(edge)
	assert edge._shadow is first                # a repaint is a blit
	assert edge.boundingRect().height() > edge.path().boundingRect().height() * 1.1


def test_a_well_is_dark_on_the_lit_side_and_bright_opposite(dashboard, card):
	card.state = {'border': dict(SUNKEN)}
	pump(dashboard.app, 0.2)
	edge = card.borderProp
	at = paint(edge)
	assert at(0.5, 0.012) < 210 and at(0.5, 0.988) > at(0.5, 0.012) + 10
	assert at(0.5, 0.5) == 224
	assert edge.boundingRect().height() < edge.path().boundingRect().height() * 1.05   # a well casts nothing outside
	first = edge._faceShade
	paint(edge)
	assert edge._faceShade is first


def test_a_round_channel_takes_both(dashboard):
	panel = Panel(parent=dashboard.scene.base, geometry={'x': '10%', 'y': '10%', 'width': '40%', 'height': '4%'})
	try:
		for border in (RAISED, SUNKEN):
			panel.state = {'border': {**border, 'radius': '50%', 'corners': 'round'}}
			pump(dashboard.app, 0.2)
			paint(panel.borderProp)
	finally:
		panel.scene().removeItem(panel)


def test_the_border_saves_what_was_read(dashboard, card):
	card.state = {'border': dict(SUNKEN)}
	pump(dashboard.app, 0.1)
	saved = card.borderProp.state
	assert saved['sunken'] == {'shade': '#00000080', 'shine': '#ffffffff'}
	card.state = {'border': dict(RAISED)}
	pump(dashboard.app, 0.1)
	assert card.borderProp.state['raised']['style'] == 'ceramic'


@pytest.fixture
def central(dashboard):
	panel = dashboard.scene.base
	saved = panel.filePath
	yield panel
	theme.reset()
	for child in list(panel.childPanels):
		child.delete()
	panel.clear()
	if saved is not None:
		panel._load(saved.path if hasattr(saved, 'path') else saved, interactive=False)
		pump(dashboard.app, 0.3)


@pytest.mark.parametrize('override', [None, 'ceramic-night'])
def test_the_template_builds_with_no_error_tiles(central, dashboard, override):
	theme.set_override(override) if override else None
	try:
		central._load(TEMPLATE, interactive=False)
		pump(dashboard.app, 1.0)
		assert central._errorTiles() == 0
		assert theme.active().name == (override or 'ceramic')
	finally:
		theme.set_override(None)


def test_every_card_of_the_template_saves_its_look(central, dashboard):
	central._load(TEMPLATE, interactive=False)
	pump(dashboard.app, 1.0)
	borders = [item.borderProp for item in dashboard.scene.items() if isinstance(item, Panel) and getattr(item, '_border', None) is not None]
	looks = [b for b in borders if b.raised is not None or b.sunken is not None]
	assert looks
	for border in looks:
		text = yaml.dump(border.state, Dumper=StatefulDumper)
		saved = yaml.safe_load(text)
		assert raised.decode(saved.get('raised')) == border.raised
		assert raised.decodeSunken(saved.get('sunken')) == border.sunken


@pytest.mark.parametrize('name', ['Ceramic', 'Household'])
def test_a_whole_board_saves_and_loads_again(central, dashboard, tmp_path, name):
	"""Picking a theme in the menu saves the board: every item, clocks included, has to dump and load back."""
	central._load(TEMPLATE.with_name(f'{name}.levity'), interactive=False)
	pump(dashboard.app, 1.0)
	first = yaml.dump(central.state, Dumper=StatefulDumper)
	saved = tmp_path / f'{name}.levity'
	saved.write_text(first)
	for child in list(central.childPanels):
		child.delete()
	central.clear()
	central._load(saved, interactive=False)
	pump(dashboard.app, 1.0)
	assert central._errorTiles() == 0
	assert yaml.safe_load(yaml.dump(central.state, Dumper=StatefulDumper)).keys() == yaml.safe_load(first).keys()
	assert first.count('type: liquid-clock') == (1 if name == 'Ceramic' else 0)


def test_the_template_keeps_the_clock_by_its_name():
	assert 'name: clock-face' in TEMPLATE.read_text()
	assert yaml.safe_load(TEMPLATE.read_text())['night']['theme'] == 'ceramic-night'


def test_grid_lines_can_be_solid(central, dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import TimeMarkers
	central._load(TEMPLATE, interactive=False)
	pump(dashboard.app, 1.0)
	lines = [item for item in dashboard.scene.items() if isinstance(item, TimeMarkers) and item.lineStyle == 'solid']
	assert lines
	for markers in lines:
		assert markers.pen().style() == Qt.PenStyle.NoPen      # no frame round the plot
		assert {pen.style() for pen in markers.pens.values()} == {Qt.PenStyle.SolidLine}
		with pytest.raises(ValueError):
			markers.lineStyle = 'wavy'


def test_a_paint_for_a_window_makes_the_picture_on_a_worker_and_keeps_the_old_one(dashboard, card, monkeypatch):
	card.state = {'border': dict(RAISED)}
	pump(dashboard.app, 0.2)
	edge = card.borderProp

	def show():
		image = QImage(edge.boundingRect().size().toSize(), QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(0)
		painter = QPainter(image)
		painter.translate(-edge.boundingRect().topLeft())
		edge.paint(painter, QStyleOptionGraphicsItem(), dashboard.view.viewport())
		painter.end()

	edge._shadow = None
	show()
	assert edge._shadow is None                       # asked for, not made on the window's thread
	pump(dashboard.app, 1.0)
	first = edge._shadow
	assert first is not None
	monkeypatch.setattr('LevityDash.lib.ui.raised.lampKey', lambda light=None, facing=None: (100.0, 1.2, 1.0))
	show()
	assert edge._shadow is first                      # the old picture until the new one lands
	pump(dashboard.app, 1.0)
	assert edge._shadow is not first and edge._shadow[0] != first[0]


def test_an_angled_board_loads_turned_and_saves_the_variables(central, dashboard, tmp_path):
	board = tmp_path / 'angled.levity'
	board.write_text(TEMPLATE.read_text().replace('  view: flat', '  view: angled'))
	central._load(board, interactive=False)
	pump(dashboard.app, 1.0)
	group = next(p for p in central.childPanels if p.view == 'angled')
	assert not group.transform().isAffine() and group.turn == 10.0
	assert central._save(tmp_path, 'saved.levity')
	saved = yaml.safe_load((tmp_path / 'saved.levity').read_text())
	assert saved['vars']['view'] == 'angled'
	assert saved['items'][0]['view'] == '$view' and saved['items'][0]['turn'] == '$turn'


def _wells(node, found):
	"""Every `sunken` and `raised` mapping in a saved file."""
	if isinstance(node, dict):
		for key, value in node.items():
			if key in ('sunken', 'raised') and isinstance(value, dict):
				found.append((key, value))
			_wells(value, found)
	elif isinstance(node, list):
		for value in node:
			_wells(value, found)
	return found


@pytest.mark.parametrize('lens', ['false', 'true'])
def test_a_save_keeps_the_lens_and_edge_variables(central, dashboard, tmp_path, lens):
	board = tmp_path / 'lens.levity'
	board.write_text(TEMPLATE.read_text().replace('  lens: false', f'  lens: {lens}'))
	central._load(board, interactive=False)
	pump(dashboard.app, 1.0)
	assert central._save(tmp_path, 'saved.levity')
	written = _wells(yaml.safe_load(board.read_text())['items'], [])
	saved = _wells(yaml.safe_load((tmp_path / 'saved.levity').read_text())['items'], [])
	for field in ('lens', 'edge'):
		# (a save may add or reorder items, so the wells are compared as a collection)
		def seen(found):
			return sorted(repr(v[field]) for _, v in found if field in v)
		assert seen(saved) == seen(written), field
