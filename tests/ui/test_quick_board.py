"""The Quick board's pure parts (the window itself needs a GPU or llvmpipe and is exercised by devtools/quick_board.py)."""
import pytest
from PySide6.QtGui import QPainterPath
from PySide6.QtCore import QPointF

from LevityDash.lib.ui.frontends.PySide.canvas import quickboard


def test_disabled_by_default(monkeypatch):
	monkeypatch.delenv('LEVITY_QUICK_BOARD', raising=False)
	assert not quickboard.enabled()
	monkeypatch.setenv('LEVITY_QUICK_BOARD', '1')
	assert quickboard.enabled()
	monkeypatch.setenv('LEVITY_QUICK_BOARD', '0')
	assert not quickboard.enabled()


def test_native_text_is_opt_in(monkeypatch):
	monkeypatch.delenv('LEVITY_QUICK_BOARD_TEXT', raising=False)
	assert not quickboard.nativeText()
	monkeypatch.setenv('LEVITY_QUICK_BOARD_TEXT', '1')
	assert quickboard.nativeText()


def test_path_to_svg_closes_each_subpath_and_keeps_curves():
	path = QPainterPath()
	path.moveTo(0, 0)
	path.lineTo(10, 0)
	path.cubicTo(QPointF(12, 2), QPointF(12, 8), QPointF(10, 10))
	path.moveTo(20, 20)
	path.lineTo(30, 20)
	svg = quickboard.pathToSvg(path)
	assert svg == 'M0.000,0.000L10.000,0.000C12.000,2.000 12.000,8.000 10.000,10.000ZM20.000,20.000L30.000,20.000Z'


def test_path_to_svg_empty():
	assert quickboard.pathToSvg(QPainterPath()) == ''


def test_clusters_group_touching_tiles_only():
	groups = quickboard.QuickBoard._clusters([(0, 0), (1, 0), (1, 1), (5, 5), (6, 6)])
	sizes = sorted(len(g) for g in groups)
	assert sizes == [2, 3]


def test_host_window_runs_the_action_for_a_shortcut():
	"""The menus sit on the hidden window, so a key pressed in the Quick window runs the matching action itself."""
	from types import SimpleNamespace
	from PySide6.QtCore import QEvent, Qt
	from PySide6.QtGui import QAction, QKeyEvent, QKeySequence
	from PySide6.QtWidgets import QApplication, QMainWindow
	from LevityDash.lib.ui.frontends.PySide.canvas.quickboard import _HostView
	QApplication.instance() or QApplication([])
	window = QMainWindow()
	hits = []
	action = QAction('reload', window)
	action.setShortcut(QKeySequence('Ctrl+R'))
	action.triggered.connect(lambda: hits.append(1))
	window.addAction(action)
	me = SimpleNamespace(host=SimpleNamespace(window=window))
	press = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier, 'r')
	assert _HostView._shortcut(me, press) is True and hits == [1]
	plain = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_R, Qt.KeyboardModifier.NoModifier, 'r')
	assert _HostView._shortcut(me, plain) is False
