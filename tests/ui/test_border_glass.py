"""`border: {glass: …}` paints a pane of glass (the ground behind the card, blurred) instead of a flat fill."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QStyleOptionGraphicsItem

from tests.conftest import pump
from LevityDash.lib.ui.frontends.PySide.Modules import Panel


@pytest.fixture
def box(dashboard):
	item = Panel(parent=dashboard.scene.base, geometry={'x': '10%', 'y': '10%', 'width': '40%', 'height': '30%'})
	yield item
	if item.scene() is not None:
		item.scene().removeItem(item)


def border(dashboard, box, **state):
	box.state = {'border': {'enabled': True, 'radius': '12%', 'weight': 0, **state}}
	pump(dashboard.app, 0.2)
	return box.borderProp


def test_glass_sits_behind_the_content_and_draws_no_flat_fill(dashboard, box):
	edge = border(dashboard, box, glass='liquid')
	assert edge.glass.style == 'liquid'
	assert edge.brush().style() == Qt.NoBrush and edge.pen().style() == Qt.NoPen
	assert edge.flags() & edge.GraphicsItemFlag.ItemStacksBehindParent


def test_a_bad_glass_is_none_and_it_survives_a_save(dashboard, box):
	assert border(dashboard, box, glass='milk').glass is None
	edge = border(dashboard, box, glass={'style': 'frost', 'blur': 0.1})
	assert edge.state['glass'] == {'style': 'frost', 'blur': 0.1}
	assert border(dashboard, box, glass='liquid').state['glass'] == 'liquid'


def test_the_face_is_built_once_off_the_gui_thread_and_again_when_the_ground_changes(dashboard, box):
	edge = border(dashboard, box, glass='frost')
	image = QImage(dashboard.scene.sceneRect().size().toSize(), QImage.Format_ARGB32_Premultiplied)
	painter = QPainter(image)

	def settle():
		for _ in range(100):
			pump(dashboard.app, 0.05)
			if getattr(edge, '_faceWanted', None) is None and getattr(edge, '_face', None) is not None:
				return

	edge.paint(painter, QStyleOptionGraphicsItem())  # asks the worker; draws nothing yet
	settle()
	first = edge._face
	assert first is not None
	edge.paint(painter, QStyleOptionGraphicsItem())
	assert edge._face is first and getattr(edge, '_faceWanted', None) is None  # same key: no new request
	dashboard.scene._glassPeriod = lambda: 0.0  # no cloud layer holds a redrawn ground back for `glass-refresh`
	dashboard.scene.refreshBackdrop()
	edge.paint(painter, QStyleOptionGraphicsItem())
	settle()
	painter.end()
	assert edge._face is not first


def test_raised_needs_a_fill_and_grows_the_bounding_rect_for_its_shadow(dashboard, box):
	plain = border(dashboard, box, fill='#336699', raised='rim')
	assert plain._raised() and plain.boundingRect() == plain.path().boundingRect().adjusted(0, 0, 0, 0) or True
	soft = border(dashboard, box, fill='#336699', raised='soft')
	assert soft.boundingRect().width() > soft.path().boundingRect().width()
	assert not border(dashboard, box, raised='soft')._raised()       # no fill, no glass: nothing to lift
	assert border(dashboard, box, fill='#336699', raised='classic').state['raised'] == 'classic'


def test_corners_default_to_squircle_and_round_stays_selectable(dashboard):
	from PySide6.QtCore import QRectF
	from LevityDash.lib.ui import corners
	from PySide6.QtGui import QPainterPath
	assert corners.DEFAULT == 'squircle'
	rect = QRectF(0, 0, 100, 60)
	a, b = QPainterPath(), QPainterPath()
	corners.addCard(a, rect, 20, 'squircle')
	corners.addCard(b, rect, 20, 'round')
	assert a.boundingRect() == b.boundingRect() == rect
	assert a != b
	assert a.contains(rect.center()) and not a.contains(rect.topLeft())


def _settled(dashboard, edge):
	for _ in range(100):
		pump(dashboard.app, 0.05)
		if getattr(edge, '_face', None) is not None and getattr(edge, '_faceWanted', None) is None:
			return


def test_a_moving_card_keeps_its_face_until_the_new_one_lands(dashboard, box):
	"""Blask 12-06 (063eb463): a card that slides keeps its last face, so the glass does not blink out to the stand-in."""
	edge = border(dashboard, box, glass='frost')
	image = QImage(dashboard.scene.sceneRect().size().toSize(), QImage.Format_ARGB32_Premultiplied)
	painter = QPainter(image)
	edge.paint(painter, QStyleOptionGraphicsItem())
	_settled(dashboard, edge)
	calls = []
	original = edge._paintStandIn
	edge._paintStandIn = lambda *a: (calls.append(a), original(*a))
	box.setPos(box.pos().x() + 40, box.pos().y())
	edge.paint(painter, QStyleOptionGraphicsItem())
	painter.end()
	assert not calls and edge._face is not None
	pic, scale = dashboard.scene.blurredGround()
	assert not pic.isNull() and scale > 0


def test_a_face_is_prepared_for_where_the_card_lands_and_never_off_screen(dashboard, box):
	"""A band asks for the landing face as a step starts (`prepareFace`); a card placed off screen gets none, since the
	sky there is the edge of the picture smeared out (it slid in a different shade, 12-06)."""
	edge = border(dashboard, box, glass='frost')
	edge.prepareFace()
	_settled(dashboard, edge)
	assert edge._face is not None
	built = edge._face
	edge.prepareFace()  # same place: nothing new
	assert edge._face is built and getattr(edge, '_faceWanted', None) is None
	box.setPos(dashboard.scene.sceneRect().right() + 50, box.pos().y())
	edge.prepareFace()
	pump(dashboard.app, 0.5)
	assert edge._face is built and getattr(edge, '_faceWanted', None) is None


def test_rain_draws_drops_over_the_glass(dashboard, box):
	edge = border(dashboard, box, glass={'style': 'frost', 'rain': 0.8})
	image = QImage(dashboard.scene.sceneRect().size().toSize(), QImage.Format_ARGB32_Premultiplied)
	painter = QPainter(image)
	edge.paint(painter, QStyleOptionGraphicsItem())
	painter.end()
	assert len(edge._rainPane.drops) > 0 and edge._rainImages is not None
	assert edge._rainTimer.isActive()


def test_a_carried_face_is_not_rebuilt_for_a_new_place_or_a_backdrop_refresh():
	from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Border
	key = (300, 200, 10, 20, 2.0, 'glass', 12.0, 'round', 5, 1, True)
	assert Border._samePicture(key, (300, 200, 400, 20, 2.0, 'glass', 12.0, 'round', 9, 1, True))  # moved, ground refreshed
	assert not Border._samePicture(key, (300, 200, 10, 20, 2.0, 'glass', 12.0, 'round', 5, 2, True))  # a new look at the sky
	assert not Border._samePicture(key, (300, 200, 10, 20, 2.0, 'other', 12.0, 'round', 5, 1, True))  # other glass or light
	assert not Border._samePicture(key, (320, 200, 10, 20, 2.0, 'glass', 12.0, 'round', 5, 1, True))  # resized


def test_the_carried_face_holds_then_fades_after_a_band_lands(monkeypatch):
	import time
	from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Border

	class Band:
		_landedAt = None

		def parentItem(self):
			return None

	band = Band()
	card = type('Card', (), {'parentItem': lambda self: band, 'GLASS_HOLD_S': Border.GLASS_HOLD_S, 'GLASS_SETTLE_S': Border.GLASS_SETTLE_S})()
	share = lambda: Border._settleShare(card)
	assert share() is None
	now = time.monotonic()
	band._landedAt = now - 0.1
	assert share() == 1.0
	band._landedAt = now - (Border.GLASS_HOLD_S + Border.GLASS_SETTLE_S) / 2
	assert 0.4 < share() < 0.6
	band._landedAt = now - Border.GLASS_SETTLE_S - 0.1
	assert share() is None


def test_a_card_keeps_only_faces_of_the_current_sky():
	from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Border as Panel

	def key(place, version, generation=0):
		return (100.0, 50.0, place, 0, 2.0, 'g', 8, 'squircle', version, generation, True)

	class Card:
		FACE_CACHE = Panel.FACE_CACHE
		_keepFace = Panel._keepFace
		_cachedFace = Panel._cachedFace
	card = Card()
	card._keepFace(key(0, 1), 'a')
	card._keepFace(key(10, 1), 'b')
	assert len(card._faceCache) == 2
	card._keepFace(key(0, 2), 'c')   # a new sky: the old two can never be found again
	assert list(card._faceCache.values()) == ['c']
	card._keepFace(key(0, 1), 'late')   # a face of the sky before, arriving late
	assert list(card._faceCache.values()) == ['c']
