"""Free placement, times and the change report for pieces moved by hand. No dashboard is booted."""
import pytest

pytest.importorskip('PySide6')

import LevityDash  # noqa: F401
from LevityDash.devtools import _studio_pieces as pieces  # noqa: E402
from LevityDash.devtools import _studio_preset as m  # noqa: E402


def board():
	return m.Piece.fromDashboard('b', [{'type': 'group', 'name': 'clock', 'items': [
		{'type': 'stack', 'direction': 'horizontal', 'spacing': '7%', 'items': [
			{'format': '%-I:%M', 'name': 'time', 'flex': {'grow': 0}},
			{'type': 'stack', 'items': [{'type': 'moon', 'align-to': {'to': 'time'}}]},
		]},
	]}])


def test_flatten_places_the_leaves_in_the_outer_box():
	piece = board()
	rects = {(0, 0): (0, 0, 200, 100), (0, 0, 0): (50, 0, 100, 100), (0, 0, 1, 0): (160, 10, 40, 30)}
	moved = pieces.flatten(piece, (0, 0), rects)
	assert moved == {(0, 0, 0): (0, 0, 0), (0, 0, 1, 0): (0, 0, 1)}
	group = piece.node((0, 0))
	assert group['type'] == 'group' and 'spacing' not in group and 'direction' not in group
	assert group['items'][1] == {'type': 'moon', 'geometry': {'x': '80.0%', 'y': '10.0%', 'width': '20.0%', 'height': '30.0%'}}


@pytest.mark.parametrize('text, hm', [('2:47 pm', (14, 47)), ('12:58 pm', (12, 58)), ('10:00 am', (10, 0)), ('12:05 am', (0, 5)), ('23:10', (23, 10))])
def test_parse_time(text, hm):
	when = pieces.parseTime(text)
	assert (when.hour, when.minute) == hm
	assert when.date().isoformat() == '2026-12-24'


def test_only_changes_are_reported():
	old, new = board(), board()
	assert pieces.changes(old, new, {}) == 'Nothing changed.'
	new.node((0, 0, 0))['tracking'] = 0.1
	text = pieces.changes(old, new, {})
	assert 'tracking: (unset) -> 0.1' in text and 'moon' not in text


def test_a_clocks_stack_gives_its_pieces_to_the_clock():
	"""Only a clock, or a stack in one, can hold a bare `format:` item: in a group the time was not drawn at all."""
	piece = board()
	piece.node((0,))['type'] = 'clock'
	found = pieces.leaves(piece, (0, 0))
	rects = {(0,): (0, 0, 200, 100), (0, 0): (0, 0, 200, 100), **{p: (10 * i, 0, 50, 50) for i, p in enumerate(found)}}
	moved = pieces.flatten(piece, (0, 0), rects)
	assert [moved[p] for p in found] == [(0, i) for i in range(len(found))]
	assert piece.node((0, 1))['geometry']['x'] == '5.0%'
	boxes = pieces.carried({(0,): 'clock', (0, 0): 'stack', (0, 1): 'after', **{p: p for p in found}}, (0, 0), moved)
	assert boxes[(0, len(found))] == 'after' and boxes[(0, 0)] == found[0]


def test_only_a_move_or_a_live_setting_is_made_in_place():
	before = [{'name': 'a', 'type': 'moon', 'geometry': {'x': '1%'}, 'items': []}]
	def after(**change): return [{**before[0], **change}]
	assert pieces.liveOnly(before, before) == {}
	assert pieces.liveOnly(before, after(geometry={'x': '2%'}, warmth=.5)) == {'a': {'geometry': {'x': '2%'}, 'warmth': .5}}
	assert pieces.liveOnly(before, after(look='realistic')) is None
	assert pieces.liveOnly(before, after(geometry={'x': '2%', 'y': '1%'})) is None


def test_align_to_follows_the_nearest_of_two_items_with_one_name():
	root = {'name': 'r', 'items': [{'name': 'x'}, {'name': 'g', 'items': [{'name': 'y'}, {'name': 'z', 'align-to': {'to': 'time', 'y': 'baseline'}}]}]}
	pieces.followNames(root, {'time': [(0,), (1, 0)]}, {'x': (0,), 'y': (1, 0)})
	assert root['items'][1]['items'][1]['align-to'] == {'to': 'y', 'y': 'baseline'}


def test_an_item_whose_opacity_is_a_setting_can_be_pictured():
	"""A map has an `opacity` setting, which hides Qt's method of that name: dragging the radar card raised."""
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QBrush, QColor
	from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsRectItem, QGraphicsScene
	from LevityDash.devtools import _studio_layers as layers

	app = QApplication.instance() or QApplication([])  # noqa: F841 - pictures need one

	class Map(QGraphicsRectItem):
		opacity = None

	scene = QGraphicsScene(QRectF(0, 0, 40, 20))
	items = [Map(0, 0, 20, 20), Map(20, 0, 20, 20)]
	for item in items:
		item.setBrush(QBrush(QColor('red')))
		scene.addItem(item)
	left = layers.without(scene, items[0], 1.0)
	assert left.pixelColor(10, 10).alpha() == 0 and left.pixelColor(30, 10).alpha() == 255
	picture, source = layers.alone(scene, items[0], 1.0)
	assert picture.pixelColor(int(10 - source.x()), 10 - int(source.y())).alpha() == 255
	assert picture.pixelColor(int(30 - source.x()), 10 - int(source.y())).alpha() == 0
	assert [QGraphicsItem.opacity(i) for i in items] == [1.0, 1.0]


def test_no_icon_reaches_macos_with_a_colour_profile(monkeypatch):
	"""Studio died at start on a Mac: Qt made the Dock icon from a PNG that carried a colour profile."""
	from pathlib import Path
	from PySide6.QtGui import QImage
	from PySide6.QtWidgets import QApplication
	from LevityDash.lib.ui.frontends.PySide import plainIcon

	app = QApplication.instance() or QApplication([])  # noqa: F841
	art = Path(LevityDash.__file__).parent / 'resources' / 'ui-elements'
	assert not QImage(str(art / 'icon-studio.png')).colorSpace().isValid()
	icon = plainIcon(str(art / 'icon.icns'))
	assert icon.availableSizes()
	for size in icon.availableSizes():
		image = icon.pixmap(size, 1.0).toImage()
		assert not image.colorSpace().isValid() and image.pixelColor(size.width() // 2, size.height() // 2).alpha()


def test_studio_on_a_mac_does_not_set_its_icon_through_qt(monkeypatch):
	import sys
	from LevityDash.devtools import studio

	calls = []
	class App:
		def __getattr__(self, name): return lambda *a: calls.append((name, *a))
	monkeypatch.setattr(sys, 'platform', 'darwin')
	monkeypatch.setattr(studio._identity, 'apply', lambda art: calls.append(('native', art.name)))
	studio.identify(App())
	assert ('native', 'icon-studio.png') in calls and ('setProperty', 'ownIcon', True) in calls
	assert not any(c[0] == 'setWindowIcon' for c in calls)
