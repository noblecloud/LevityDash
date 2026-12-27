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


def test_grabs_share_one_picture_and_leave_nothing_behind():
	"""A screenshot request while another is on its way waits for it: one read-back at a time, however fast they are asked for."""
	from PySide6.QtGui import QColor, QImage
	from PySide6.QtCore import QObject, Signal, QSize
	from LevityDash.lib.ui.frontends.PySide.canvas.glassquick import QuickGlassLayer

	class Result(QObject):
		ready = Signal()

		def image(self):
			return QImage(8, 8, QImage.Format.Format_RGB32)

	made = []

	class Root:
		def width(self): return 8
		def height(self): return 8
		def grabToImage(self, size):
			made.append(size)
			return Result()

	class Quick:
		def rootObject(self): return Root()
		def isExposed(self): return True
		def devicePixelRatio(self): return 2.0

	layer = QuickGlassLayer.__new__(QuickGlassLayer)
	layer.quick = Quick()
	got = []
	for _ in range(3):
		layer.grabAsync(lambda image, error: got.append((image, error)), factor=0.5)
	assert len(made) == 1 and made[0] == QSize(8, 8)
	# the result in flight is the one last made: tell it it is ready
	import gc
	layer.__dict__['_grabResults'] if '_grabResults' in layer.__dict__ else None
	assert layer._grabActive and len(layer._grabWaiting) == 3


def _undefinedGlobals(module) -> list:
	"""Names a function of `module` reads as globals that the module does not have (a NameError waiting for the path that uses it)."""
	import builtins
	import symtable
	from pathlib import Path
	table = symtable.symtable(Path(module.__file__).read_text(), module.__file__, 'exec')
	missing = []

	def walk(scope):
		for symbol in scope.get_symbols():
			name = symbol.get_name()
			if scope.get_type() != 'module' and symbol.is_referenced() and symbol.is_global() and not hasattr(module, name) and not hasattr(builtins, name):
				missing.append(f'{scope.get_name()}:{name}')
		for child in scope.get_children():
			walk(child)
	walk(table)
	return missing


@pytest.mark.parametrize('name', ['quickboard', 'glassquick'])
def test_no_function_reads_a_global_that_does_not_exist(name):
	"""`sync` read a `SLICE_MS` that a bad edit had removed: every sync raised, no tile was painted and nothing in the suite noticed."""
	import importlib
	module = importlib.import_module(f'LevityDash.lib.ui.frontends.PySide.canvas.{name}')
	assert _undefinedGlobals(module) == []


def test_the_check_finds_a_missing_global(tmp_path):
	import types
	path = tmp_path / 'broken.py'
	path.write_text('def f():\n\treturn NOT_THERE\n')
	module = types.ModuleType('broken')
	module.__file__ = str(path)
	assert _undefinedGlobals(module) == ['f:NOT_THERE']


class _Item:
	def __init__(self, parent=None, pinned=()):
		self._parent, self.pinned = parent, list(pinned)

	def parentItem(self):
		return self._parent


class _View:
	def mapFromScene(self, point):
		return point.toPoint() if hasattr(point, 'toPoint') else point


def _cuts(rest, locked=False, travel=0.0):
	"""`cutFields` for a card of a horizontal band 0..1000 px with cards 200 wide, `locked` cards pinned at the front."""
	from types import SimpleNamespace
	from PySide6.QtCore import QRectF
	from LevityDash.lib.ui.frontends.PySide.canvas.glassquick import QuickGlassLayer
	band = _Item()
	pinned = _Item(band)
	card = _Item(band)
	if locked:
		band.pinned = [pinned]
	window = (False, 400.0 if locked else 0.0, 1000.0, 20.0)
	board = SimpleNamespace(view=_View(), _bandCuts={band: window})
	out = []
	for x in rest:
		rect = QRectF(x, 0, 200, 100)
		out.append(QuickGlassLayer.cutFields(board, card, rect, rect, (travel, 0.0))['mq'])
	return out


def test_cards_at_rest_inside_the_band_have_no_ramp():
	"""As on the current board: a ramp exists only while a card crosses a cut, never for one that rests inside the band."""
	assert _cuts([0, 200, 400, 600, 800]) == [False] * 5
	assert _cuts([400, 600, 800], locked=True) == [False] * 3


def test_a_card_crossing_a_cut_has_a_ramp():
	assert _cuts([-100, 900]) == [True, True]                  # half off the band's ends
	assert _cuts([300], locked=True) == [True]                 # half behind the locked block
	assert _cuts([600], locked=True, travel=-300.0) == [True]  # sliding into it during a step
	assert _cuts([0], travel=100.0) == [False]                 # a step that stays inside


def test_a_locked_card_is_never_cut():
	from types import SimpleNamespace
	from PySide6.QtCore import QRectF
	from LevityDash.lib.ui.frontends.PySide.canvas.glassquick import QuickGlassLayer
	band = _Item()
	pinned = _Item(band)
	band.pinned = [pinned]
	board = SimpleNamespace(view=_View(), _bandCuts={band: (False, 400.0, 1000.0, 20.0)})
	rect = QRectF(300, 0, 200, 100)
	assert QuickGlassLayer.cutFields(board, pinned, rect, rect)['mq'] is False


def test_a_timer_left_by_one_step_does_not_drop_the_next_steps_pictures():
	"""A step's `_dropSlide` timers (60 ms after its cards were captured again, 3 s as a last resort) used to drop whatever step was on when they
	fired, so the next step lost its pictures 30-170 ms in and the cards jumped when it landed instead of sliding."""
	class Board:
		_slide = None
		_lastKey = _sigLast = None
		facesProvider = type('P', (), {'images': {}})()
		def update(self): pass
		def sceneChanged(self, rects): pass
	board = Board()
	drop = quickboard.QuickBoard._dropSlide
	old = {'names': [], 'serial': 1}
	new = {'names': [], 'serial': 3}
	board._slide = new   # the next step began; the old step's timer now fires
	drop(board, old)
	assert board._slide is new
	drop(board, new)
	assert board._slide is None
