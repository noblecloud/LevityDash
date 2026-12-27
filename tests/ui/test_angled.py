"""`view: angled` on a group: the turn, the thickness of ceramic tiles and wells, and that a flat view is left alone."""
from pathlib import Path

import pytest
import yaml
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QTransform
from PySide6.QtWidgets import QStyleOptionGraphicsItem

from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui import raised
from LevityDash.lib.ui.frontends.PySide.Modules import Panel, angled
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import VIEW_MARGIN
from tests.conftest import pump

TEMPLATE = Path(__file__).resolve().parents[2] / 'src/LevityDash/resources/example-config/templates/dashboards/Ceramic.levity'
FULL = {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}
TILE = {'enabled': True, 'radius': '10%', 'weight': 0, 'fill': '#e0e0e0', 'raised': 'ceramic'}
WELL = {'enabled': True, 'radius': '10%', 'weight': 0, 'fill': '#e0e0e0', 'sunken': True}


@pytest.fixture
def board(dashboard, monkeypatch):
	monkeypatch.setattr('LevityDash.lib.ui.raised.lampKey', lambda light=None, facing=None: (raised.LAMP_ANGLE, raised.LAMP_REACH, 1.0))
	group = Panel(parent=dashboard.scene.base, geometry=FULL)
	tile = Panel(parent=group, geometry={'x': '20%', 'y': '20%', 'width': '30%', 'height': '40%'}, border=dict(TILE))
	well = Panel(parent=group, geometry={'x': '60%', 'y': '20%', 'width': '30%', 'height': '40%'}, border=dict(WELL))
	pump(dashboard.app, 0.3)
	yield group, tile, well
	group.scene().removeItem(group)


def draw(edge) -> QImage:
	bounds = edge.boundingRect()
	image = QImage(bounds.size().toSize(), QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(QColor('#e0e0e0'))
	painter = QPainter(image)
	painter.translate(-bounds.topLeft())
	edge.paint(painter, QStyleOptionGraphicsItem())
	painter.end()
	return image


def test_a_flat_view_is_not_turned_and_saves_nothing(board):
	group, tile, well = board
	assert group.transform() == QTransform()
	assert 'view' not in group.state and 'turn' not in group.state
	edge = tile.borderProp
	assert edge._sideGeometry(16.0) is None and well.borderProp._sideGeometry(10.0) is None
	draw(edge)
	assert getattr(edge, '_side', None) is None


def test_angled_is_read_turned_and_saved(dashboard, board):
	group, tile, well = board
	group.state = {'view': 'angled', 'turn': -12}
	pump(dashboard.app, 0.2)
	assert group.transform() != QTransform() and not group.transform().isAffine()
	assert (group.state['view'], group.state['turn']) == ('angled', -12.0)
	assert 'view: angled' in yaml.dump(group.state, Dumper=StatefulDumper)
	group.turn = 90
	assert group.turn == 35.0
	group.state = {'view': 'flat', 'turn': 10}
	pump(dashboard.app, 0.2)
	assert group.transform() == QTransform()
	assert (group.state['view'], group.state['turn']) == ('flat', 10.0)     # as written, so a `$view` survives a save


def test_a_wrong_view_is_flat(dashboard, board):
	group = board[0]
	group.view = 'sideways'
	assert group.view == 'flat'


def test_thickness_shows_only_when_angled(dashboard, board):
	group, tile, well = board
	flat = tile.borderProp.boundingRect()
	group.state = {'view': 'angled'}
	pump(dashboard.app, 0.2)
	edge = tile.borderProp
	rect = edge.path().boundingRect()
	back = edge._backShift(16.0)
	assert back.x() < -0.5 and back.y() > 0.1       # a camera to the left and below sees the left and lower sides
	assert edge.boundingRect().width() > flat.width()
	draw(edge)
	assert edge._side[2].left() < 0 and edge._side[2].bottom() > rect.height()
	first = edge._side
	draw(edge)
	assert edge._side is first                      # a repaint is a blit
	draw(well.borderProp)
	angledWell = well.borderProp._faceShade[1]
	group.state = {'view': 'flat'}
	pump(dashboard.app, 0.2)
	draw(well.borderProp)
	assert well.borderProp._faceShade[1] != angledWell


def test_thickness_is_a_setting_of_ceramic(board):
	assert raised.decode({'style': 'ceramic', 'thickness': 40}).thickness == 40
	assert raised.encode(raised.Ceramic(thickness=40)) == {'style': 'ceramic', 'thickness': 40}
	with pytest.raises(ValueError):
		raised.decode({'style': 'ceramic', 'thickness': -1})


def test_edge_is_flared_unless_told(board):
	assert raised.decode({'style': 'ceramic'}).edge == 'flared' and raised.decodeSunken(True).edge == 'flared'
	assert raised.encode(raised.Ceramic(edge='curved')) == {'style': 'ceramic', 'edge': 'curved'}
	assert raised.encode(raised.Ceramic(edge='crisp')) == {'style': 'ceramic', 'edge': 'crisp'}
	assert raised.encodeSunken(raised.decodeSunken({'edge': 'crisp'})) == {'edge': 'crisp'}
	with pytest.raises(ValueError):
		raised.decode({'style': 'ceramic', 'edge': 'round'})


def test_a_curved_tile_has_no_hard_line():
	from PySide6.QtGui import QColor
	args = (300.0, 200.0, 30.0, (-14.0, 7.0, 300.0, 200.0), QColor('#f5f7fa'), QColor(44, 54, 80, 43))
	lip, glaze = QColor(255, 255, 255, 242), QColor(255, 255, 255, 191)
	def steepest(image, box):
		row = round(100 - box.top())
		greys = [image.pixelColor(x, row) for x in range(image.width())]
		return max(abs(a.lightness() - b.lightness()) for a, b in zip(greys, greys[1:]) if a.alpha() == b.alpha() == 255)
	curved, crisp = raised.plateau(*args, lip, glaze, 1.0), raised.ceramicSide(*args, lip)
	assert steepest(*curved) <= 8 < steepest(*crisp)
	middle = curved[0].pixelColor(round(150 - curved[1].left()), round(100 - curved[1].top()))
	assert middle.alpha() == 255 and middle.lightness() >= 246          # the face is in the picture


def test_a_flared_tile_has_a_hard_edge_and_a_foot_that_melts_away():
	from PySide6.QtGui import QColor
	args = (300.0, 200.0, 30.0, (-14.0, 7.0, 300.0, 200.0), QColor('#f5f7fa'), QColor(44, 54, 80, 43), QColor(255, 255, 255, 242), QColor(255, 255, 255, 191), 1.0)
	key = (0.7, 1.0, 1.0)
	image, box = raised.plateau(*args, key=key, edge='flared', coat=0.0)
	column = [image.pixelColor(round(150 - box.left()), y) for y in range(round(200 - box.top()) - 20, image.height())]
	greys, alphas = [c.lightness() for c in column], [c.alpha() for c in column]
	assert max(greys[:18]) - min(greys[:18]) <= 3 and min(greys[19:24]) < min(greys[:18]) - 15          # flat, then a sharp turn
	assert all(b <= a for a, b in zip(alphas, alphas[1:])) and max(a - b for a, b in zip(alphas, alphas[1:])) < 40 and alphas[-1] == 0


def test_the_glaze_shows_the_edge_of_the_body_through_it():
	from PySide6.QtGui import QColor
	args = (300.0, 200.0, 30.0, (-14.0, 7.0, 300.0, 200.0), QColor('#f8f8f9'), QColor(104, 114, 156, 51), QColor(255, 255, 255, 242), QColor(255, 255, 255, 230), 1.0)
	key = (90.0, 1.0, 1.0)      # the light comes from the top
	image, box = raised.plateau(*args, key=key, edge='flared', coat=1.0)
	x, bottom, top = round(150 - box.left()), round(200 - box.top()), round(-box.top())
	rim, body, face = (image.pixelColor(x, bottom - way) for way in (3, 14, 60))
	assert rim.red() > rim.blue() + 5 and body.lightness() < face.lightness() - 2      # warm where the light leaves, the body's shoulder behind it
	assert image.pixelColor(x, top + 3).blue() >= image.pixelColor(x, top + 3).red()      # cool where it goes in


def test_a_press_lands_on_the_turned_tile(dashboard, board):
	group, tile, well = board
	group.state = {'view': 'angled', 'turn': 20}
	pump(dashboard.app, 0.2)
	for panel in (tile, well):
		for share in ((0.5, 0.5), (0.04, 0.5), (0.96, 0.5)):
			at = panel.mapToScene(QPointF(share[0] * panel.rect().width(), share[1] * panel.rect().height()))
			hits = panel.scene().items(at)
			assert panel in hits
			assert abs(panel.mapFromScene(at).x() - share[0] * panel.rect().width()) < 1e-6


def tiles():
	"""The template's tiles as shares of the board."""
	items = yaml.safe_load(TEMPLATE.read_text())['items'][0]['items']
	share = lambda v: float(str(v).rstrip('%')) / 100
	return [tuple(share(item['geometry'][k]) for k in ('x', 'y', 'width', 'height')) for item in items]


@pytest.mark.parametrize('size', [(1440, 900), (1600, 900), (1200, 900)], ids=['16:10', '16:9', '4:3'])
def test_every_tile_stays_in_the_window(dashboard, size):
	width, height = size
	for turn in range(-35, 36, 5):
		camera = angled.camera(width, height, turn, margin=VIEW_MARGIN)
		face = angled.turnTransform(camera, height)
		behind = angled.depthTransform(camera, height, raised.Ceramic().thickness * min(width / 1440, height / 900))
		for x, y, w, h in tiles():
			rect = QRectF(x * width, y * height, w * width, h * height)
			for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
				for seen in (face.map(corner), face.map(behind.map(corner))):
					assert 0 <= seen.x() <= width and 0 <= seen.y() <= height, (turn, size, corner, seen)


def test_the_template_is_flat_and_switches_with_one_word():
	board = yaml.safe_load(TEMPLATE.read_text())
	assert board['vars'] == {'view': 'flat', 'turn': 10, 'edge': 'flared', 'lens': False}
	assert (board['items'][0]['view'], board['items'][0]['turn']) == ('$view', '$turn')
