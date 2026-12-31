"""Task 71 tube gauges: dekatron, magic eye and edge-lit acrylic."""
import pytest
import yaml
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import light as lightlib
from LevityDash.lib import valuesource
from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import registry
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.atlas import atlas as sharedAtlas
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.flipbook import flipbooks
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import RetroError
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.dekatron import DEKATRON, positionFor
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.edge_lit import EDGE_LIT
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.eye import (
	EYE, FAN_ANGLES, closedFraction, fanAngle,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.model import prepare
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.ticker import sharedClock
from qolkit import Unset

BG = QColor('#f4f2ed')
DIGITS = '0123456789'


# -- helpers ------------------------------------------------------------------------------------

def _style(kind, upClose=True, **look):
	table = kind.table()
	style = kind.resolveStyle(kind.normalizeLook(look, table), table, upClose)
	style['daylight'] = 1.0
	style['night'] = 0.0
	style['tint'] = [1.0, 1.0, 1.0]
	return table, style


def _luma(color: QColor) -> float:
	return 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()


def _ink(image: QImage, background=BG) -> int:
	return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
	           if image.pixelColor(x, y) != background)


def _darkness(image: QImage, background=BG) -> int:
	total = 0
	for x in range(0, image.width(), 2):
		for y in range(0, image.height(), 2):
			c = image.pixelColor(x, y)
			total += abs(c.red() - background.red()) + abs(c.green() - background.green()) + abs(c.blue() - background.blue())
	return total


def _pixelsDiffer(a: QImage, b: QImage) -> int:
	return sum(1 for x in range(0, a.width(), 2) for y in range(0, a.height(), 2)
	           if a.pixelColor(x, y) != b.pixelColor(x, y))


def _canvas(width=260, height=260, background=BG):
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(background)
	return image, QPainter(image)


def _eyeImage(closed=0.0, mode='normal', upClose=True, flaws=None, width=260, height=260, **look) -> QImage:
	table, style = _style(EYE, upClose, **look)
	image, painter = _canvas(width, height)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	EYE._paintFace(painter, QRectF(0, 0, width, height), closed, style,
	               flaws if flaws is not None else {'flicker': 0.0, 'ghost': 0.5}, upClose, mode)
	painter.end()
	return image


def _dekatronImage(steps=10, pos=0, upClose=True, flaws=None, width=220, height=220, glow=True, **look) -> QImage:
	table, style = _style(DEKATRON, upClose, **look)
	image, painter = _canvas(width, height)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	problems = flaws if flaws is not None else {'ghost': 0.5, 'flicker': 0.0}
	DEKATRON._paintBase(painter, QRectF(0, 0, width, height), steps, style, problems, upClose)
	if glow:
		DEKATRON._paintGlow(painter, QRectF(0, 0, width, height), steps, pos, style, problems, upClose)
	painter.end()
	return image


def _edgeImage(glyph='7', state='lit', upClose=True, flaws=None, width=120, height=220, **look) -> QImage:
	table, style = _style(EDGE_LIT, upClose, **look)
	image, painter = _canvas(width, height)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	EDGE_LIT.drawCell(painter, QRectF(0, 0, width, height), glyph, state, style,
	                  flaws if flaws is not None else {'ghost': 0.5, 'flicker': 0.0}, table, upClose)
	painter.end()
	return image


def _sampleStrokes(image: QImage, rect: QRectF, table, style, glyph) -> float:
	"""Mean brightness along a glyph's engraved strokes, at the cell it was painted into."""
	inner = EDGE_LIT._inner(rect)
	values = []
	for stroke in EDGE_LIT._strokes(table, glyph) or []:
		for i in range(len(stroke) - 1):
			x0, y0 = stroke[i]
			x1, y1 = stroke[i + 1]
			for t in (0.25, 0.5, 0.75):
				x = x0 + (x1 - x0) * t
				y = y0 + (y1 - y0) * t
				px = min(max(int(inner.left() + x * inner.width()), 0), image.width() - 1)
				py = min(max(int(inner.top() + y * inner.height()), 0), image.height() - 1)
				values.append(_luma(image.pixelColor(px, py)))
	return sum(values) / len(values) if values else 0.0


class _Source:
	def __init__(self, value=Unset):
		self.value = value
		self.callbacks = []
		self.released = False

	def get(self):
		return self.value

	def subscribe(self, callback):
		self.callbacks.append(callback)
		return lambda: self.callbacks.remove(callback) if callback in self.callbacks else None

	def push(self, value):
		self.value = value
		for callback in list(self.callbacks):
			callback(value)

	def release(self):
		self.released = True


def _stand_in(values):
	sources = {}

	def opener(text, label='', effect=''):
		if text not in sources:
			sources[text] = _Source(values.get(text, Unset))
		return sources[text]
	opener.sources = sources
	return opener


def _retro(dashboard, opener=None, kind='dekatron', **spec):
	if opener is not None:
		valuesource.installStandIn(opener)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '30%'})
	item = {
		'type': 'retro', 'name': 'r', 'kind': kind,
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
	}
	item.update(spec)
	sandbox.state = {'items': [item]}
	for _ in range(3):
		dashboard.app.processEvents()
	retro = next(c for c in sandbox.childPanels if isinstance(c, Retro))
	return sandbox, retro


def _paint(retro, width=340, height=240) -> QImage:
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(0xFFF4F2ED)
	painter = QPainter(image)
	retro.drawInto(painter, QRectF(0, 0, width, height))
	painter.end()
	return image


def _done(dashboard, sandbox):
	for item in list(sandbox.childPanels):
		item.delete()
	if sandbox.scene() is not None:
		sandbox.scene().removeItem(sandbox)
	valuesource.installStandIn(None)
	dashboard.app.processEvents()


# -- registry, tables and look -----------------------------------------------------------------

def test_the_three_tube_gauge_kinds_register_and_are_listed():
	assert registry.getKind('dekatron') is DEKATRON
	assert registry.getKind('eye') is EYE
	assert registry.getKind('edge-lit') is EDGE_LIT
	with pytest.raises(RetroError, match='known kinds'):
		registry.getKind('magic-eye')
	assert 'eye' in registry.kindNames() and 'dekatron' in registry.kindNames() and 'edge-lit' in registry.kindNames()


def test_tables_have_the_expected_coverage_and_shapes():
	for kind, name in ((EYE, 'eye'), (DEKATRON, 'dekatron')):
		table = kind.table()
		assert table.id == name
		assert table.coverage == frozenset(DIGITS)
		assert all(table.resolveChar(ch).status == 'exact' for ch in DIGITS)
		assert table.resolveChar('A').status == 'missing-blank'
		assert table.resolveChar('A', 'box').status == 'missing-box'
		assert table.aspect > 0 and table.defaultCells == 1

	table = EDGE_LIT.table()
	assert table.id == 'edge-lit'
	for ch in '0123456789+-.,:/%°':
		assert ch in table.coverage and EDGE_LIT._strokes(table, ch), ch
	strokes = EDGE_LIT._strokes(table, '8')
	assert len(strokes) >= 2
	for stroke in strokes:
		assert all(len(point) == 2 and all(0.0 <= v <= 1.0 for v in point) for point in stroke)
	assert table.resolveChar('−').status == 'approximated'
	assert table.resolveChar('−').glyph == '-'
	assert table.resolveChar('A').status == 'missing-blank'
	assert table.resolveChar('A', 'box').status == 'missing-box'
	assert table.resolveChar('A', 'dim').status == 'missing-dim'
	assert table.ghostKey == '8' and table.placeholderKey == '8'


def test_checker_values_overflow_and_symbols():
	dashes = prepare(12345, None, '{:.0f}', 4, onOverflow='dashes', table=EDGE_LIT.table())
	assert dashes.text == '----' and dashes.overflow == 'dashes'
	assert all(use.status == 'exact' for use in dashes.uses)
	precision = prepare(123.45, None, '{:.1f}', 3, onOverflow='precision', table=EDGE_LIT.table())
	assert precision.text == '123'
	refused = prepare(12345, None, '{:.0f}', 4, onOverflow='shrink', table=EDGE_LIT.table(), shrinkable=EDGE_LIT.shrinkable)
	assert not EDGE_LIT.shrinkable and not refused.shrunk and refused.text == '----'
	fixed = prepare(None, '−', None, 1, table=EDGE_LIT.table())
	assert fixed.uses[0].status == 'approximated' and fixed.uses[0].glyph == '-'


def test_eye_look_defaults_validate_and_resolve():
	look = EYE.normalizeLook({})
	assert look['range'] == [0.0, 100.0] and look['close-on'] == 'rise'
	assert look['colour'] == '#86ff6a' and look['bezel'] == 'brass'
	assert look['glow'] == 0.55 and look['fan-angle'] == 300.0 and look['fade'] == 0.10
	assert look['glass'] is True and look['scale'] is True
	custom = EYE.normalizeLook({'range': [0, 50], 'close-on': 'fall', 'colour': '#00ff00', 'bezel': 'steel',
	                             'glow': 0.2, 'fan-angle': 200, 'fade': 0.3, 'glass': False, 'scale': False})
	assert custom['range'] == [0.0, 50.0] and custom['close-on'] == 'fall' and custom['bezel'] == 'steel'
	for bad in ({'range': [100, 0]}, {'range': [0, 0]}, {'range': [0]}, {'range': 'wide'},
	            {'close-on': 'up'}, {'fan-angle': 10}, {'fan-angle': 400}, {'bezel': 'gold'},
	            {'glow': 1.5}, {'fade': -0.1}, {'glass': 'yes'}, {'scale': 1},
	            {'colour': 5}, {'off': []}, {'background': 3}, {'nope': 1}):
		with pytest.raises(RetroError, match='eye look'):
			EYE.normalizeLook(bad)
	table, style = _style(EYE, colour='#00ff00', background='none')
	assert style['colour'].endswith('00ff00') and style['background'] == '#00000000'
	assert style['daylight'] == 1.0 and style['night'] == 0.0


def test_eye_angle_mapping_closes_a_quarter_at_25_and_honours_close_on():
	assert closedFraction(0) == pytest.approx(0.0)
	assert closedFraction(25) == pytest.approx(0.25)
	assert closedFraction(50) == pytest.approx(0.5)
	assert closedFraction(100) == pytest.approx(1.0)
	assert closedFraction(25, closeOn='fall') == pytest.approx(0.75)
	# A value of 25 closes the fan a quarter: 300 * 0.75 = 225 degrees.
	assert fanAngle(0) == pytest.approx(300.0)
	assert fanAngle(25) == pytest.approx(225.0)
	assert fanAngle(50) == pytest.approx(150.0)
	assert fanAngle(75) == pytest.approx(75.0)
	assert fanAngle(100) == pytest.approx(0.0)
	# Out of range clamps; close-on: fall opens as the value rises.
	assert fanAngle(-25) == pytest.approx(300.0)
	assert fanAngle(150) == pytest.approx(0.0)
	assert fanAngle(0, closeOn='fall') == pytest.approx(0.0)
	assert fanAngle(25, closeOn='fall') == pytest.approx(75.0)
	assert fanAngle(100, closeOn='fall') == pytest.approx(300.0)
	assert fanAngle(50, rng=(0, 200)) == pytest.approx(225.0)
	assert fanAngle(25, maxFan=200.0) == pytest.approx(150.0)


def test_dekatron_look_and_steps_validate():
	look = DEKATRON.normalizeLook({})
	assert look['colour'] == '#ff7a3d' and look['trail'] == 0.15 and look['dot'] == 0.55
	assert look['bezel'] == 'none' and look['glass'] is True and look['reflection'] is True
	custom = DEKATRON.normalizeLook({'colour': '#ff0000', 'glow': 0.2, 'trail': 0.4, 'dot': 0.9,
	                                 'bezel': 'brass', 'glass': False, 'reflection': False})
	assert custom['trail'] == 0.4 and custom['bezel'] == 'brass' and custom['glass'] is False
	for bad in ({'trail': 3}, {'trail': -0.1}, {'dot': 0.1}, {'dot': 1.5}, {'glow': 1.2},
	            {'bezel': 'gold'}, {'glass': 1}, {'reflection': 'no'}, {'colour': 4}, {'nope': 1}):
		with pytest.raises(RetroError, match='dekatron look'):
			DEKATRON.normalizeLook(bad)
	for steps in (10, 30, 60):
		DEKATRON.validateSteps(steps)
	for bad in (5, 20, 59, 90, 'ten'):
		with pytest.raises(RetroError, match='steps'):
			DEKATRON.validateSteps(bad)
	table, style = _style(DEKATRON, colour='#33dd66')
	assert style['colour'].endswith('33dd66') and style['daylight'] == 1.0


def test_edge_lit_look_defaults_validate_and_resolve():
	look = EDGE_LIT.normalizeLook({})
	assert look['colour'] == '#d8efff' and look['edge'] == '#7fd8ff'
	assert look['glow'] == 0.55 and look['thickness'] == 0.028 and look['speed'] == 0.25
	assert look['stack'] is True and look['reflection'] is True
	custom = EDGE_LIT.normalizeLook({'colour': '#ffffff', 'off': '#111111', 'background': 'none',
	                                  'edge': '#00aaff', 'glow': 0.2, 'thickness': 0.05, 'speed': 0.4,
	                                  'stack': False, 'reflection': False})
	assert custom['background'] == 'none' and custom['thickness'] == 0.05 and custom['stack'] is False
	for bad in ({'thickness': 0.2}, {'thickness': 0.0}, {'speed': 0}, {'speed': 2}, {'glow': 2},
	            {'stack': 'yes'}, {'reflection': 1}, {'colour': 5}, {'off': []}, {'edge': {}},
	            {'background': 3}, {'nope': 1}):
		with pytest.raises(RetroError, match='edge-lit look'):
			EDGE_LIT.normalizeLook(bad)
	table, style = _style(EDGE_LIT, colour='#ffffff', background='none')
	assert style['colour'].endswith('ffffff') and style['background'] == '#00000000'
	assert style['daylight'] == 1.0 and style['night'] == 0.0


# -- drawing: eye -------------------------------------------------------------------------------

def test_eye_draws_distinct_fans_across_its_range_and_states():
	images = {value: _eyeImage(closedFraction(value)) for value in (0, 25, 50, 75, 100)}
	assert len({bytes(img.constBits()) for img in images.values()}) == 5
	for value, image in images.items():
		assert _ink(image) > 1000, value
	# Every fan angle picture is its own bake, and a full fan differs from a closed one.
	assert FAN_ANGLES == 64
	assert _pixelsDiffer(images[0], images[100]) > 1000
	assert _pixelsDiffer(images[25], images[50]) > 100
	empty = _eyeImage(0.0, 'empty')
	loading = _eyeImage(0.0, 'loading')
	box = _eyeImage(0.0, 'box')
	assert _darkness(empty) > 500
	assert _pixelsDiffer(empty, images[0]) > 1000
	assert _pixelsDiffer(loading, empty) > 20
	assert _pixelsDiffer(box, images[0]) > 100
	assert _pixelsDiffer(box, empty) > 100


def test_eye_look_switches_change_the_picture():
	base = _eyeImage(closedFraction(50))
	variants = {
		'colour': (_eyeImage(closedFraction(50), colour='#86ff6a'), _eyeImage(closedFraction(50), colour='#33dd66')),
		'background': (_eyeImage(closedFraction(50), background='none'), _eyeImage(closedFraction(50), background='#101820')),
		'glow': (_eyeImage(closedFraction(50), glow=0.0), _eyeImage(closedFraction(50), glow=1.0)),
		'fan-angle': (_eyeImage(closedFraction(50), **{'fan-angle': 200}), _eyeImage(closedFraction(50), **{'fan-angle': 300})),
		'bezel': (_eyeImage(closedFraction(50), bezel='black'), _eyeImage(closedFraction(50), bezel='brass')),
		'glass': (_eyeImage(closedFraction(50), glass=False), _eyeImage(closedFraction(50), glass=True)),
		'scale': (_eyeImage(closedFraction(50), scale=False), _eyeImage(closedFraction(50), scale=True)),
		'size': (_eyeImage(closedFraction(50), upClose=False), base),
	}
	for name, (left, right) in variants.items():
		assert _pixelsDiffer(left, right) > 20, name
	# close-on: fall swaps the fan at the same value.
	assert _pixelsDiffer(_eyeImage(closedFraction(25, closeOn='fall')), _eyeImage(closedFraction(25))) > 500


# -- drawing: dekatron --------------------------------------------------------------------------

def test_dekatron_position_mapping_and_ring_geometry():
	assert positionFor(7, 10) == 7
	assert positionFor(59, 60) == 59
	assert positionFor(60, 60) == 0
	assert positionFor(65, 60) == 5
	assert positionFor(31, 30) == 1
	table, style = _style(DEKATRON)
	geo = DEKATRON._metrics(QRectF(0, 0, 220, 220), 10, style, True)
	top = DEKATRON._point(geo, 0)
	bottom = DEKATRON._point(geo, 5)
	assert top.x() == pytest.approx(geo['cx'], abs=0.5) and top.y() < geo['cy']
	assert bottom.x() == pytest.approx(geo['cx'], abs=0.5) and bottom.y() > geo['cy']
	points = {(round(DEKATRON._point(geo, i).x(), 1), round(DEKATRON._point(geo, i).y(), 1)) for i in range(10)}
	assert len(points) == 10
	geo60 = DEKATRON._metrics(QRectF(0, 0, 220, 220), 60, style, True)
	assert geo60['dotR'] < geo['dotR']
	assert len({(round(DEKATRON._point(geo60, i).x(), 2), round(DEKATRON._point(geo60, i).y(), 2))
	            for i in range(60)}) == 60


def test_dekatron_draws_distinct_positions_across_its_range_and_states():
	for steps in (10, 60):
		sample = list(range(10)) if steps == 10 else list(range(0, 60, 6))
		images = [_dekatronImage(steps, pos) for pos in sample]
		assert len({bytes(img.constBits()) for img in images}) == len(sample), steps
		for image in images:
			assert _ink(image) > 300, (steps, sample)
	base = _dekatronImage(10, glow=False)
	lit = _dekatronImage(10, 4)
	ghost = _dekatronImage(10, glow=False, flaws={'ghost': 0.0, 'flicker': 0.0})
	assert _pixelsDiffer(base, ghost) > 20
	assert _darkness(lit) > _darkness(ghost) or _ink(lit) > _ink(ghost)
	box = QImage(220, 220, QImage.Format.Format_ARGB32)
	box.fill(BG)
	painter = QPainter(box)
	table, style = _style(DEKATRON)
	DEKATRON._paintBase(painter, QRectF(0, 0, 220, 220), 10, style, {'ghost': 0.5}, True)
	DEKATRON._paintBox(painter, QRectF(0, 0, 220, 220), 10, style, {'ghost': 0.5}, True)
	painter.end()
	assert _pixelsDiffer(box, _dekatronImage(10, glow=False)) > 20


def test_dekatron_look_switches_change_the_picture():
	variants = {
		'colour': (_dekatronImage(10, 4, colour='#ff7a3d'), _dekatronImage(10, 4, colour='#33dd66')),
		'glow': (_dekatronImage(10, 4, glow=0.0), _dekatronImage(10, 4, glow=1.0)),
		'dot': (_dekatronImage(10, 4, dot=0.3), _dekatronImage(10, 4, dot=0.9)),
		'background': (_dekatronImage(10, 4, background='none'), _dekatronImage(10, 4, background='#101820')),
		'bezel': (_dekatronImage(10, 4, bezel='brass'), _dekatronImage(10, 4, bezel='steel')),
		'room': (_dekatronImage(10, 4, upClose=False), _dekatronImage(10, 4)),
	}
	for name, (left, right) in variants.items():
		assert _pixelsDiffer(left, right) > 20, name


# -- drawing: edge-lit --------------------------------------------------------------------------

def test_edge_lit_draws_every_digit_and_symbol_and_states_differ():
	images = []
	for digit in DIGITS:
		image = _edgeImage(digit)
		assert _ink(image) > 300, digit
		images.append(image)
	assert len({bytes(img.constBits()) for img in images}) == 10
	for symbol in '+-.,:/%°':
		assert EDGE_LIT._strokes(EDGE_LIT.table(), symbol)
		assert _ink(_edgeImage(symbol)) > 20, symbol
	lit = images[3]
	ghost = _edgeImage('8', 'ghost', flaws={'ghost': 0.6, 'flicker': 0.0})
	blank = _edgeImage(None, 'blank', flaws={'ghost': 0.6})
	ghost8 = _edgeImage('8', 'ghost', flaws={'ghost': 0.6})
	missing = _edgeImage(None, 'missing-blank')
	box = _edgeImage('box', 'box')
	placeholder = _edgeImage('8', 'placeholder')
	assert _pixelsDiffer(ghost, ghost8) == 0
	rect = QRectF(0, 0, 120, 220)
	table, style = _style(EDGE_LIT)
	ghostLuma = _sampleStrokes(ghost, rect, table, style, '8')
	missingLuma = _sampleStrokes(missing, rect, table, style, '8')
	blankLuma = _sampleStrokes(blank, rect, table, style, '8')
	assert ghostLuma > missingLuma and ghostLuma > blankLuma
	assert _ink(missing) > 100 and _ink(box) > 100 and _ink(placeholder) > 100
	assert _pixelsDiffer(box, placeholder) > 50 and _pixelsDiffer(placeholder, lit) > 100


def test_edge_lit_look_switches_change_the_picture():
	variants = {
		'colour': (_edgeImage(colour='#d8efff'), _edgeImage(colour='#ffcc88')),
		'background': (_edgeImage(background='none'), _edgeImage(background='#101820')),
		'edge': (_edgeImage(edge='#7fd8ff'), _edgeImage(edge='#ff7fbf')),
		'glow': (_edgeImage(glow=0.0), _edgeImage(glow=1.0)),
		'thickness': (_edgeImage(thickness=0.012), _edgeImage(thickness=0.06)),
		'stack': (_edgeImage(stack=False), _edgeImage(stack=True)),
		'reflection': (_edgeImage(reflection=False), _edgeImage(reflection=True)),
		'room': (_edgeImage(upClose=False), _edgeImage(upClose=True)),
	}
	for name, (left, right) in variants.items():
		assert _pixelsDiffer(left, right) > 20, name


def test_edge_lit_transition_fades_the_old_engraving_out_and_the_new_in():
	assert EDGE_LIT.TRANSITION is True
	assert EDGE_LIT.transitionFrames({}) == 6
	assert EDGE_LIT.transitionDuration({}) == pytest.approx(0.25)
	assert EDGE_LIT.transitionDuration({'speed': 0.5}) == pytest.approx(0.5)
	table, style = _style(EDGE_LIT)
	rect = QRectF(0, 0, 120, 220)
	oldAt, newAt = {}, {}
	for t in (0.0, 0.25, 0.5, 0.75, 1.0):
		image = QImage(120, 220, QImage.Format.Format_ARGB32)
		image.fill(BG)
		painter = QPainter(image)
		EDGE_LIT.drawTransitionFrame(painter, rect, '1', '7', t, style, {'ghost': 0.5, 'flicker': 0.0}, table, True)
		painter.end()
		oldAt[t] = _sampleStrokes(image, rect, table, style, '1')
		newAt[t] = _sampleStrokes(image, rect, table, style, '7')
	assert oldAt[0.0] > oldAt[0.25] > oldAt[0.5] > oldAt[0.75] > oldAt[1.0]
	assert newAt[0.0] < newAt[0.25] < newAt[0.5] < newAt[0.75] < newAt[1.0]
	assert oldAt[0.5] > oldAt[1.0] * 1.1 and newAt[0.5] > newAt[0.0] * 1.1


# -- item integration ---------------------------------------------------------------------------

def test_eye_item_bakes_fan_pictures_crossfades_and_saves_its_look(dashboard):
	sharedAtlas().clear()
	sandbox, retro = _retro(dashboard, _stand_in({'a.h': 25}), kind='eye', key='a.h', format='{:.0f}',
	                        flaws=0, detail='close', look={'range': [0, 100], 'close-on': 'rise', 'bezel': 'brass'})
	try:
		retro._tickTime = 1000.0
		assert retro._table.id == 'eye'
		first = _paint(retro)
		assert _ink(first) > 500
		book = sharedAtlas()
		dashboard.wait_until(lambda: book.pending == 0 and book.builds > 0, message='eye fan pictures did not bake')
		hits = book.hits
		_paint(retro)
		assert book.hits > hits, 'a second paint did not blit the baked fan picture'
		assert retro._kindState['eye']['index'] == round(closedFraction(25) * (FAN_ANGLES - 1))
		source = retro._source
		source.push(75)
		_paint(retro)
		state = retro._kindState['eye']
		assert state['from'] is not None
		assert state['index'] == round(closedFraction(75) * (FAN_ANGLES - 1))
		assert sharedClock().active or sharedClock().subscribers > 0
		mid = _paint(retro)
		retro._tickTime = 1001.0
		done = _paint(retro)
		assert retro._kindState['eye']['from'] is None
		assert _pixelsDiffer(mid, done) > 100
		assert not sharedClock().active
	finally:
		_done(dashboard, sandbox)


def test_eye_item_empty_missing_and_stale(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.h': None}), kind='eye', key='a.h', format='{:.0f}',
	                        flaws=0.4, detail='close')
	try:
		mode, _, _, _ = retro._resolvedRaw(retro._table, retro._kindObj)
		assert mode == 'empty'
		empty = _paint(retro)
		assert _darkness(empty) > 100
	finally:
		_done(dashboard, sandbox)
	for missing in ('blank', 'dim', 'box'):
		sandbox, retro = _retro(dashboard, None, kind='eye', text='ABC', missing=missing, flaws=0, detail='close')
		try:
			image = _paint(retro)
			assert _ink(image) > 0
			if missing == 'box':
				box = image
		finally:
			_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, _stand_in({'a.h': 50}), kind='eye', key='a.h', format='{:.0f}',
	                        flaws=0, detail='close')
	try:
		fresh = _paint(retro)
		retro._lastSeen = retro._clockNow() - 1000
		retro._checkStale()
		assert retro._stale
		stale = _paint(retro)
		ratio = _darkness(stale) / max(1, _darkness(fresh))
		assert 0.25 < ratio < 0.55, ratio
		assert _ink(stale) > 0
	finally:
		_done(dashboard, sandbox)


def test_eye_flicker_runs_only_when_flaws_are_set(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.h': 50}), kind='eye', key='a.h', format='{:.0f}',
	                        flaws=0, detail='close')
	try:
		_paint(retro)
		assert not retro._needsTick()
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, _stand_in({'a.h': 50}), kind='eye', key='a.h', format='{:.0f}',
	                        flaws=0.5, detail='close')
	try:
		_paint(retro)
		assert retro._needsTick()
	finally:
		_done(dashboard, sandbox)


def test_dekatron_item_shows_a_digit_ring_per_place_and_a_seconds_ring(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.n': 42}), kind='dekatron', key='a.n', format='{:.0f}',
	                        cells=2, steps=10, flaws=0, detail='close', look={'trail': 0.4})
	try:
		assert retro._steps == 10
		image = _paint(retro)
		assert _ink(image) > 400
		rings = retro._kindState['dekatron']['rings']
		assert rings['0']['pos'] == 4 and rings['1']['pos'] == 2, rings
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, _stand_in({'a.sec': 42}), kind='dekatron', key='a.sec', format='{:.0f}',
	                        cells=1, steps=60, flaws=0, detail='close')
	try:
		_paint(retro)
		assert retro._kindState['dekatron']['rings']['ring']['pos'] == 42
	finally:
		_done(dashboard, sandbox)


def test_dekatron_hop_leaves_a_trail_then_goes_idle_and_saves_steps(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.sec': 42}), kind='dekatron', key='a.sec', format='{:.0f}',
	                        cells=1, steps=60, flaws=0, detail='close',
	                        look={'colour': '#ff7a3d', 'trail': 0.15, 'bezel': 'none'})
	try:
		retro._tickTime = 1000.0
		_paint(retro)
		rec = retro._kindState['dekatron']['rings']['ring']
		assert rec['pos'] == 42 and rec['prev'] is None
		retro._source.push(65)
		_paint(retro)
		rec = retro._kindState['dekatron']['rings']['ring']
		assert rec['pos'] == 5 and rec['prev'] == 42 and rec['start'] == 1000.0
		assert DEKATRON.wantsTick(retro)
		assert sharedClock().subscribers > 0
		retro._tick(1000.05)
		mid = _paint(retro)
		assert retro._kindState['dekatron']['rings']['ring']['prev'] == 42
		retro._tick(1000.2)
		done = _paint(retro)
		assert retro._kindState['dekatron']['rings']['ring']['prev'] is None
		assert _pixelsDiffer(mid, done) > 20
		assert not sharedClock().active
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'dekatron' and saved['steps'] == 60 and saved['cells'] == 1
		assert saved['look'] == {'colour': '#ff7a3d', 'trail': 0.15, 'bezel': 'none'}
	finally:
		_done(dashboard, sandbox)


def test_dekatron_empty_missing_and_stale(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.n': None}), kind='dekatron', key='a.n', format='{:.0f}',
	                        cells=2, flaws=0.4, detail='close')
	try:
		mode, _, _, _ = retro._resolvedRaw(retro._table, retro._kindObj)
		assert mode == 'empty'
		empty = _paint(retro)
		assert _ink(empty) > 100
	finally:
		_done(dashboard, sandbox)
	images = {}
	for missing in ('blank', 'dim', 'box'):
		sandbox, retro = _retro(dashboard, None, kind='dekatron', text='1A2', missing=missing, cells=3,
		                        flaws=0, detail='close')
		try:
			images[missing] = _paint(retro)
			assert _ink(images[missing]) > 0
		finally:
			_done(dashboard, sandbox)
	assert _pixelsDiffer(images['box'], images['blank']) > 20
	sandbox, retro = _retro(dashboard, _stand_in({'a.n': 42}), kind='dekatron', key='a.n', format='{:.0f}',
	                        cells=2, steps=10, flaws=0, detail='close')
	try:
		fresh = _paint(retro)
		retro._lastSeen = retro._clockNow() - 1000
		retro._checkStale()
		assert retro._stale
		stale = _paint(retro)
		ratio = _darkness(stale) / max(1, _darkness(fresh))
		assert 0.25 < ratio < 0.55, ratio
		assert _ink(stale) > 0
	finally:
		_done(dashboard, sandbox)


def test_edge_lit_item_fades_a_digit_change_with_a_cached_pair(dashboard):
	book = flipbooks()
	book.clear()
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 12}), kind='edge-lit', key='a.t', format='{:.0f}',
	                        cells=2, flaws=0, detail='close')
	try:
		assert retro._table.id == 'edge-lit'
		assert _ink(_paint(retro)) > 400
		assert not retro._transitions
		retro._source.push(13)
		_paint(retro)
		assert retro._transitions, 'a changed engraving did not start a fade'
		assert sharedClock().active or sharedClock().subscribers > 0
		dashboard.wait_until(lambda: book.pending == 0 and book.count > 0, message='flipbook did not bake')
		_paint(retro)
		for transition in retro._transitions.values():
			transition['start'] -= 10
		sharedClock()._tick()
		assert not retro._transitions
		assert not sharedClock().active
		hits = book.hits
		retro._source.push(12)
		_paint(retro)
		retro._source.push(13)
		_paint(retro)
		dashboard.wait_until(lambda: book.pending == 0)
		assert book.hits > hits, 'the same digit pair was not a cache hit'
	finally:
		_done(dashboard, sandbox)


def test_edge_lit_item_symbols_overflow_save_and_states(dashboard):
	sandbox, retro = _retro(dashboard, None, kind='edge-lit', text='+-.:/%°', cells=7, flaws=0, detail='close')
	try:
		assert _ink(_paint(retro)) > 200
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, None, kind='edge-lit', text='12345', cells=4, onOverflow='shrink',
	                        flaws=0, detail='close')
	try:
		mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert not prepared.shrunk and prepared.text == '----'
		assert _ink(_paint(retro)) > 0
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 72}), kind='edge-lit', key='a.t', format='{:.0f}',
	                        cells=2, flaws={'ghost': 0.2, 'dust': 0}, detail='close',
	                        look={'colour': '#d8efff', 'edge': '#7fd8ff', 'stack': False, 'speed': 0.4})
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'edge-lit' and saved['key'] == 'a.t' and saved['cells'] == 2
		assert saved['look'] == {'colour': '#d8efff', 'edge': '#7fd8ff', 'stack': False, 'speed': 0.4}
		assert saved['flaws'] == {'ghost': 0.2, 'dust': 0}
		assert retro._kindObj.transitionDuration(retro._look) == pytest.approx(0.4)
	finally:
		_done(dashboard, sandbox)
	for missing, expected in (('blank', 'missing-blank'), ('dim', 'ghost'), ('box', 'box')):
		sandbox, retro = _retro(dashboard, None, kind='edge-lit', text='1A2', missing=missing, flaws=0, detail='close')
		try:
			mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
			uses = retro._usesFor(mode, prepared, retro._table, retro._kindObj)
			assert uses[1][1] == expected, (missing, uses)
			assert _ink(_paint(retro)) > 0
		finally:
			_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': None}), kind='edge-lit', key='a.t', cells=3, flaws=0.4,
	                        detail='close')
	try:
		mode, _, _, _ = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'empty'
		assert _ink(_paint(retro)) > 100
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 72}), kind='edge-lit', key='a.t', format='{:.0f}',
	                        cells=2, flaws=0, detail='close')
	try:
		fresh = _paint(retro)
		dashboard.wait_until(lambda: sharedAtlas().pending == 0, message='edge-lit pictures did not bake')
		retro._lastSeen = retro._clockNow() - 1000
		retro._checkStale()
		assert retro._stale
		stale = _paint(retro)
		ratio = _darkness(stale) / max(1, _darkness(fresh))
		assert 0.25 < ratio < 0.55, ratio
		assert _ink(stale) > 0
	finally:
		_done(dashboard, sandbox)


def test_night_and_day_change_the_pictures_from_the_light(dashboard):
	cases = (
		('eye', 'a.h', 50, {'format': '{:.0f}', 'look': {'range': [0, 100]}}),
		('dekatron', 'a.n', 72, {'format': '{:.0f}', 'cells': 1}),
		('edge-lit', 'a.t', 72, {'format': '{:.0f}', 'cells': 2}),
	)
	for kind, key, value, spec in cases:
		sandbox, retro = _retro(dashboard, _stand_in({key: value}), kind=kind, key=key,
		                        flaws=0, detail='close', **spec)
		try:
			lightlib.override(lightlib.fixed('top'))
			day = _paint(retro)
			styleDay = retro._styleFor(retro._kindObj, retro._table, True)
			lightlib.override(lightlib.Light(180.0, -12.0, 0.0, 'none', -12.0))
			night = _paint(retro)
			styleNight = retro._styleFor(retro._kindObj, retro._table, True)
			assert styleDay['daylight'] > 0.9 and styleDay['night'] < 0.1
			assert styleNight['night'] > 0.9 and styleNight['daylight'] < 0.1
			assert _pixelsDiffer(day, night) > 20, kind
		finally:
			lightlib.override(None)
			_done(dashboard, sandbox)
