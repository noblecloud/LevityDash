from types import SimpleNamespace

from PySide6.QtCore import QRectF
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene

from LevityDash.lib.ui.frontends.PySide.canvas import quickboard

QB = quickboard.QuickBoard


def _setup():
	scene = QGraphicsScene(0, 0, 400, 300)
	board = QGraphicsRectItem(0, 0, 400, 300)      # a container: no fill, no line
	board.setPen(QColor(0, 0, 0, 0))
	board.setBrush(QBrush())
	scene.addItem(board)
	child = QGraphicsRectItem(20, 20, 80, 60, board)
	child.setBrush(QColor(200, 50, 50))
	fake = SimpleNamespace(_bare=[], _bareHealed=__import__("time").monotonic(), _bareSignature=QB._bareSignature, _isBare=None)
	fake._isBare = lambda rect: QB._isBare(fake, rect)
	QB._scanBare(fake, scene, (QGraphicsRectItem,))
	return scene, board, child, fake


def test_a_container_that_paints_nothing_is_found_and_its_whole_rect_is_skipped(qapp):
	scene, board, child, fake = _setup()
	assert [b[0] for b in fake._bare] == [board]
	assert fake._isBare(QRectF(0, 0, 400, 300))
	assert not fake._isBare(QRectF(20, 20, 80, 60))             # the child's own area is never skipped


def test_a_change_to_the_container_is_not_skipped(qapp):
	scene, board, child, fake = _setup()
	board.setOpacity(0.5)
	assert not fake._isBare(QRectF(0, 0, 400, 300))
	board.setOpacity(1.0)
	assert fake._isBare(QRectF(0, 0, 400, 300))
	extra = QGraphicsRectItem(0, 0, 10, 10, board)                      # a child added
	assert not fake._isBare(QRectF(0, 0, 400, 300))
	scene2, board2, child2, fake2 = _setup()
	board2.setBrush(QColor(1, 2, 3))                            # now it paints
	assert not fake2._isBare(QRectF(0, 0, 400, 300))


def test_a_container_with_a_fill_is_not_bare_and_one_rect_a_minute_goes_through(qapp, monkeypatch):
	scene = QGraphicsScene(0, 0, 400, 300)
	filled = QGraphicsRectItem(0, 0, 400, 300)
	filled.setBrush(QColor(9, 9, 9))
	scene.addItem(filled)
	fake = SimpleNamespace(_bare=[], _bareHealed=0.0)
	QB._scanBare(fake, scene, (QGraphicsRectItem,))
	assert fake._bare == []
	scene, board, child, fake = _setup()
	monkeypatch.setattr(quickboard, '_BARE_HEAL', 0.0)
	assert not fake._isBare(QRectF(0, 0, 400, 300))             # the healing pass: repainted anyway
