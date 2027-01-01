"""The Quick board's bare-card scan stops repainting an unchanged card every 3 s (canvas/quickboard.py: _scanBare)."""
import time
from types import SimpleNamespace

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor

from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.canvas import quickboard

QB = quickboard.QuickBoard


def _board():
	board = SimpleNamespace(_bare=[], _bareHealed=time.monotonic(), _bareCache={})
	board._bareSignature = lambda item: QB._bareSignature(item)
	return board


class _Filled(Panel):
	@property
	def isEmpty(self):
		return False


def _scene_with_panel(dashboard):
	dashboard.scene.setSceneRect(QRectF(0, 0, 400, 300))
	panel = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'})
	panel.setRect(QRectF(0, 0, 400, 300))
	panel.setPen(QColor(0, 0, 0, 0))
	panel.setBrush(QColor(0, 0, 0, 0))
	_Filled(parent=panel, geometry={'x': '0%', 'y': '0%', 'width': '5%', 'height': '5%'})
	return panel


def _cleanup(panel):
	if panel.scene() is not None:
		panel.scene().removeItem(panel)


def test_a_blank_card_is_found_without_painting_it(dashboard):
	panel = _scene_with_panel(dashboard)
	try:
		called = []

		def boom(*args, **kwargs):
			called.append(1)

		panel.paint = boom
		board = _board()
		QB._scanBare(board, dashboard.scene)
		assert panel in [b[0] for b in board._bare]
		assert not called, 'a plain blank card was painted to find out it paints nothing'
	finally:
		_cleanup(panel)


def test_a_changed_card_is_painted_again_and_an_unchanged_one_is_not(dashboard):
	panel = _scene_with_panel(dashboard)
	try:
		calls = []

		def painted(*args, **kwargs):
			calls.append(1)

		panel.paint = painted
		board = _board()
		QB._scanBare(board, dashboard.scene)
		QB._scanBare(board, dashboard.scene)
		QB._scanBare(board, dashboard.scene)
		assert not calls, 'unchanged cards were painted again on the next scan'
		panel.setBrush(QColor(9, 9, 9))          # now it paints a fill: its own paint has to run to see that
		QB._scanBare(board, dashboard.scene)
		assert len(calls) == 1, 'a changed card was not painted again'
	finally:
		_cleanup(panel)
