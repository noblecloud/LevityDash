"""`kind: nixie`: three wire-digit tables, tube drawing, ghost contrast, states, cross-fade and light."""
import math
import time

import pytest
import yaml
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import light as lightlib
from LevityDash.lib import valuesource
from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import registry
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.flipbook import flipbooks
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import RetroError, loadTable
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.nixie import NIXIE, NixieKind, _lastLit
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.model import prepare
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.ticker import sharedClock
from qolkit import Unset

BG = QColor('#f4f2ed')
TUBES = ('tall', 'round', 'flat')
DIGITS = '0123456789'


# -- helpers ------------------------------------------------------------------------------------

def _style(tube='tall', upClose=True, **look):
	spec = {'tube': tube}
	spec.update(look)
	table = NIXIE.table(tube)
	style = NIXIE.resolveStyle(NIXIE.normalizeLook(spec, table), table, upClose)
	style['daylight'] = 1.0
	style['night'] = 0.0
	style['tint'] = [1.0, 1.0, 1.0]
	return table, style


def _cellImage(tube='tall', glyph='7', state='lit', upClose=True, flaws=None, width=160, height=320, **look) -> QImage:
	table, style = _style(tube, upClose, **look)
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(BG)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	NIXIE.drawCell(painter, QRectF(0, 0, width, height), glyph, state, style,
	               flaws if flaws is not None else {'ghost': 0.0, 'uneven': 0.0}, table, upClose)
	painter.end()
	return image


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


def _sampleGlyph(image: QImage, table, style, glyph, width=160, height=320) -> float:
	"""Mean brightness of the pixels along a glyph's wire, at the cell it was painted into."""
	rect = QRectF(0, 0, width, height)
	geo = NIXIE._geometry(rect, style)
	inner = geo['inner']
	offset = NIXIE._depthOffset(NIXIE._digitDepth(style, glyph), geo)
	values = []
	for stroke in NIXIE._strokes(table, glyph) or []:
		for i in range(len(stroke) - 1):
			x0, y0 = stroke[i]
			x1, y1 = stroke[i + 1]
			for t in (0.25, 0.5, 0.75):
				x = x0 + (x1 - x0) * t
				y = y0 + (y1 - y0) * t
				px = min(max(int(inner.left() + x * inner.width() + offset[0]), 0), width - 1)
				py = min(max(int(inner.top() + y * inner.height() + offset[1]), 0), height - 1)
				values.append(_luma(image.pixelColor(px, py)))
	return sum(values) / len(values) if values else 0.0


def _pixelsDiffer(a: QImage, b: QImage) -> int:
	return sum(1 for x in range(0, a.width(), 2) for y in range(0, a.height(), 2)
	           if a.pixelColor(x, y) != b.pixelColor(x, y))


# -- tables and look ----------------------------------------------------------------------------

def test_three_tube_styles_ship_ten_wire_digits_each():
	assert NIXIE.table().id == 'nixie/tall'
	assert NIXIE.tableLayout({}) == 'tall' and NIXIE.tableLayout({'tube': 'round'}) == 'round'
	seen = {}
	for tube in TUBES:
		table = NIXIE.table(tube)
		assert table.id == f'nixie/{tube}' and table.aspect > 0
		assert isinstance(table.data.get('wire'), (int, float)) and table.data['wire'] > 0
		assert 0 <= table.gap <= 0.5
		assert all(ch in table.coverage for ch in DIGITS + '.,+- ')
		for char in DIGITS + '+-':
			strokes = NIXIE._strokes(table, char)
			assert strokes and all(len(stroke) >= 2 for stroke in strokes), (tube, char)
		seen[tube] = table.dataFor('0')
	assert seen['tall'] != seen['round'] and seen['round'] != seen['flat'] and seen['tall'] != seen['flat']
	with pytest.raises(RetroError):
		NIXIE.tableLayout({'tube': 'wide'})
	with pytest.raises(RetroError):
		NIXIE.table('wide')


def test_nixie_look_defaults_validate_and_resolve():
	look = NIXIE.normalizeLook({})
	assert look['tube'] == 'tall' and look['stack'] == 'standard'
	assert look['colour'] == '#ff8a3a' and look['glow'] == 0.6 and look['mesh'] == 0.4
	assert look['base'] is True and look['neon-dots'] is True and look['speed'] == 0.08
	custom = NIXIE.normalizeLook({'tube': 'flat', 'colour': '#ff0000', 'glow': 0.2, 'mesh': 0,
	                              'base': False, 'neon-dots': False, 'stack': 'reverse',
	                              'reflection': False, 'speed': 0.03})
	assert custom['tube'] == 'flat' and custom['stack'] == 'reverse' and custom['base'] is False
	for bad in ({'tube': 'wide'}, {'stack': 'sideways'}, {'glow': 1.5}, {'mesh': -0.1},
	            {'base': 'yes'}, {'neon-dots': 1}, {'reflection': 'no'}, {'speed': 0},
	            {'colour': 5}, {'off': []}, {'background': 3}, {'nope': 1}):
		with pytest.raises(RetroError, match='nixie look'):
			NIXIE.normalizeLook(bad)
	table, style = _style('round', colour='#00ff00', background='none')
	assert style['colour'].endswith('00ff00') or style['colour'] == '#ff00ff00'
	assert style['background'] == '#00000000'
	assert style['daylight'] == 1.0 and style['night'] == 0.0 and style['tint'] == [1.0, 1.0, 1.0]


def test_characters_the_table_can_and_cannot_show():
	table = NIXIE.table('tall')
	for char in DIGITS + '.,+- ':
		use = table.resolveChar(char)
		assert use.status == 'exact' and use.glyph == char, (char, use)
	minus = table.resolveChar('−')
	assert minus.status == 'approximated' and minus.glyph == '-'
	for missing in ('A', 'Z', '°', ':'):
		assert table.resolveChar(missing).status == 'missing-blank'
		assert table.resolveChar(missing, 'box').status == 'missing-box'
		assert table.resolveChar(missing, 'dim').status == 'missing-dim'
	assert not any(ch.isalpha() for ch in table.coverage), 'nixies do not show letters'
	# Overflow follows the shared rules: dashes fit because the tube has a dash wire.
	dashes = prepare(1234, None, '{:.0f}', 3, onOverflow='dashes', table=table)
	assert dashes.text == '---' and dashes.overflow == 'dashes'
	precision = prepare(123.45, None, '{:.1f}', 3, onOverflow='precision', table=table)
	assert precision.text == '123' and precision.overflow == 'precision'
	assert prepare(None, '72', None, 3, align='right', table=table).text == ' 72'


# -- drawing ------------------------------------------------------------------------------------

def test_all_digits_render_in_each_style_and_states_differ():
	for tube in TUBES:
		images = []
		for digit in DIGITS:
			image = _cellImage(tube, digit, flaws={'ghost': 0.6, 'uneven': 0.35})
			assert _ink(image) > 500, (tube, digit)
			images.append(image)
		# every digit is its own picture
		assert len({bytes(i.constBits()) for i in images}) == 10
		lit = images[0]
		lit8 = images[8]
		ghost = _cellImage(tube, '8', state='ghost', flaws={'ghost': 0.6, 'uneven': 0.35})
		blank = _cellImage(tube, None, state='blank', flaws={'ghost': 0.6})
		missing = _cellImage(tube, 'A', state='missing-blank')
		box = _cellImage(tube, 'box', state='box')
		placeholder = _cellImage(tube, '8', state='placeholder')
		assert _ink(ghost) > 200 and _darkness(ghost) > _darkness(lit8)
		assert _darkness(blank) > _darkness(ghost)
		assert _ink(missing) == 0 and _ink(box) > 100 and _ink(placeholder) > 100
		assert _darkness(placeholder) > _darkness(lit8)


def test_ghost_digits_never_outshine_the_lit_digit_at_both_sizes():
	flaws = {'ghost': 1.0, 'uneven': 0.35, 'wear': 0.0, 'flicker': 0.0}
	for tube in TUBES:
		for upClose in (True, False):
			for digit in DIGITS:
				table, style = _style(tube, upClose)
				lit = QImage(160, 320, QImage.Format.Format_ARGB32)
				lit.fill(BG)
				painter = QPainter(lit)
				NIXIE.drawCell(painter, QRectF(0, 0, 160, 320), digit, 'lit', style, flaws, table, upClose)
				painter.end()
				ghost = QImage(160, 320, QImage.Format.Format_ARGB32)
				ghost.fill(BG)
				painter = QPainter(ghost)
				NIXIE.drawCell(painter, QRectF(0, 0, 160, 320), digit, 'ghost', style, flaws, table, upClose)
				painter.end()
				litMean = _sampleGlyph(lit, table, style, digit)
				ghostMean = _sampleGlyph(ghost, table, style, digit)
				assert litMean > ghostMean * 2.5, (tube, upClose, digit, litMean, ghostMean)


def test_stack_order_changes_the_depth_stack_but_not_the_reading():
	assert NIXIE._stackOrder({'stack': 'standard'}) == list(DIGITS)
	assert NIXIE._stackOrder({'stack': 'reverse'}) == list(DIGITS)[::-1]
	for tube in TUBES:
		standard = _cellImage(tube, '7', flaws={'ghost': 0.7, 'uneven': 0.0}, stack='standard')
		reverse = _cellImage(tube, '7', flaws={'ghost': 0.7, 'uneven': 0.0}, stack='reverse')
		assert _pixelsDiffer(standard, reverse) > 100
		assert _pixelsDiffer(standard, standard) == 0


def test_look_switches_and_flaws_change_the_picture():
	base = dict(ghost=0.7, uneven=0.0)
	variants = {
		'ghost': (_cellImage(flaws={'ghost': 0.0}), _cellImage(flaws={'ghost': 0.8})),
		'uneven': (_cellImage(flaws={'ghost': 0.0, 'uneven': 0.0}), _cellImage(flaws={'ghost': 0.0, 'uneven': 1.0})),
		'mesh': (_cellImage(mesh=0.0), _cellImage(mesh=0.8)),
		'base': (_cellImage(base=False), _cellImage(base=True)),
		'glow': (_cellImage(glow=0.0), _cellImage(glow=1.0)),
		'reflection': (_cellImage(reflection=False), _cellImage(reflection=True)),
		'colour': (_cellImage(colour='#ff8a3a'), _cellImage(colour='#33dd66')),
		'background': (_cellImage(background='none'), _cellImage(background='#101820')),
	}
	for name, (left, right) in variants.items():
		assert _pixelsDiffer(left, right) > 100, name
	dotsOff = _cellImage('tall', '.', 'lit', **{'neon-dots': False})
	dotsOn = _cellImage('tall', '.', 'lit', **{'neon-dots': True})
	assert _pixelsDiffer(dotsOff, dotsOn) > 2, 'neon-dots changes how a dot burns'
	# the same digit in each tube style is a different picture
	pictures = {tube: _cellImage(tube, '8') for tube in TUBES}
	assert len({bytes(i.constBits()) for i in pictures.values()}) == 3


def test_wear_dims_a_cathode_that_has_not_burned_for_a_while(monkeypatch):
	table = NIXIE.table('tall')
	_lastLit.clear()
	try:
		now = [100_000.0]
		monkeypatch.setattr('LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.nixie._now', lambda: now[0])
		assert NIXIE._wearFactor(table, '1', 1.0) == 1.0      # never lit: no poisoning yet
		NIXIE._markLit(table, '1', {'wear': 1.0})
		assert NIXIE._wearFactor(table, '1', 1.0) == 1.0      # just lit
		now[0] += 3600.0 + 3650.0
		aged = NIXIE._wearFactor(table, '1', 1.0)
		assert 0.25 <= aged < 0.9
		assert NIXIE._wearFactor(table, '1', 0.0) == 1.0      # off by default
		NIXIE._markLit(table, '1', {'wear': 0.0})
	finally:
		_lastLit.clear()


# -- motion ------------------------------------------------------------------------------------

def _transition(t, old='1'):
	table, style = _style('tall', True)
	image = QImage(160, 320, QImage.Format.Format_ARGB32)
	image.fill(BG)
	painter = QPainter(image)
	NIXIE.drawTransitionFrame(painter, QRectF(0, 0, 160, 320), old, '7', t, style,
	                          {'ghost': 0.6, 'uneven': 0.0, 'wear': 0.0}, table, True)
	painter.end()
	return image, table, style


def test_the_cross_fade_overlaps_the_old_and_new_cathodes():
	assert NIXIE.TRANSITION is True
	assert NIXIE.transitionFrames({}) == 5
	assert NIXIE.transitionDuration({}) == pytest.approx(0.08)
	assert NIXIE.transitionDuration({'speed': 0.2}) == pytest.approx(0.2)
	oldAt = {}
	newAt = {}
	for t in (0.0, 0.5, 1.0):
		image, table, style = _transition(t)
		oldAt[t] = _sampleGlyph(image, table, style, '1')
		newAt[t] = _sampleGlyph(image, table, style, '7')
	assert oldAt[0.0] > oldAt[0.5] > oldAt[1.0]
	assert newAt[0.0] < newAt[0.5] < newAt[1.0]
	assert oldAt[0.5] > oldAt[1.0] * 1.2 and newAt[0.5] > newAt[0.0] * 1.2  # a real overlap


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
			value = values.get(text, Unset)
			sources[text] = _Source(value)
		return sources[text]
	opener.sources = sources
	return opener


def _nixie(dashboard, opener=None, **spec):
	if opener is not None:
		valuesource.installStandIn(opener)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '30%'})
	item = {
		'type': 'retro', 'name': 'n', 'kind': 'nixie',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
	}
	item.update(spec)
	sandbox.state = {'items': [item]}
	for _ in range(3):
		dashboard.app.processEvents()
	retro = next(c for c in sandbox.childPanels if isinstance(c, Retro))
	return sandbox, retro


def _paint(retro, width=360, height=220, background=0xFFF4F2ED) -> QImage:
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(background)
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


def test_a_nixie_item_uses_the_look_tube_table_and_cross_fades_with_a_cached_pair(dashboard):
	book = flipbooks()
	book.clear()
	sandbox, retro = _nixie(dashboard, _stand_in({'a.t': 12}), key='a.t', format='{:.0f}', cells=2,
	                        look={'tube': 'round'}, flaws=0, detail='close')
	try:
		assert retro._table.id == 'nixie/round'
		assert _ink(_paint(retro)) > 500
		assert not retro._transitions
		source = retro._source
		source.push(13)
		_paint(retro)
		assert retro._transitions, 'a changed digit did not start a cross-fade'
		assert sharedClock().active or sharedClock().subscribers > 0
		dashboard.wait_until(lambda: book.pending == 0 and book.count > 0, message='flipbook did not bake')
		_paint(retro)
		for transition in retro._transitions.values():
			transition['start'] -= 10
		sharedClock()._tick()
		assert not retro._transitions
		assert not sharedClock().active
		hits = book.hits
		source.push(12)
		_paint(retro)
		source.push(13)
		_paint(retro)
		dashboard.wait_until(lambda: book.pending == 0)
		assert book.hits > hits, 'the same digit pair was not a cache hit'
	finally:
		_done(dashboard, sandbox)


def test_the_flipbook_key_is_unique_for_every_digit_pair():
	keys = {flipbooks().keyFor('nixie', 'nixie/tall', a, 'lit', b, 'lit', 5, 40, 90, {}, {}, True, 'default')
	        for a in DIGITS for b in DIGITS}
	assert len(keys) == 100


def test_a_nixie_item_saves_its_look_and_payload(dashboard):
	sandbox, retro = _nixie(dashboard, _stand_in({'a.t': 72}), key='a.t', format='{:.0f}', cells=2,
	                        look={'tube': 'flat', 'stack': 'reverse', 'glow': 0.3},
	                        flaws={'ghost': 0.2, 'dust': 0})
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'nixie' and saved['key'] == 'a.t' and saved['cells'] == 2
		assert saved['look'] == {'tube': 'flat', 'stack': 'reverse', 'glow': 0.3}
		assert saved['flaws'] == {'ghost': 0.2, 'dust': 0}
	finally:
		_done(dashboard, sandbox)


def test_a_nixie_item_is_ghost_blank_when_empty_and_dims_when_stale(dashboard):
	sandbox, retro = _nixie(dashboard, _stand_in({'a.t': None}), key='a.t', cells=3, flaws=0.4, detail='close')
	try:
		mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'empty' and prepared is None
		uses = retro._usesFor('empty', None, retro._table, retro._kindObj)
		assert all(state == 'ghost' for _, state, _ in uses)
		empty = _paint(retro)
		assert _ink(empty) > 100
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _nixie(dashboard, _stand_in({'a.t': 72}), key='a.t', format='{:.0f}', cells=2, flaws=0, detail='close')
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


def test_a_nixie_missing_character_follows_missing_blank_dim_and_box(dashboard, caplog):
	for missing, expected in (('blank', 'missing-blank'), ('dim', 'ghost'), ('box', 'box')):
		sandbox, retro = _nixie(dashboard, None, text='1A2', missing=missing, flaws=0, detail='close',
		                        look={'tube': 'tall'})
		try:
			mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
			assert mode == 'normal' and prepared.text == '1A2'
			uses = retro._usesFor(mode, prepared, retro._table, retro._kindObj)
			assert uses[1][1] == expected, (missing, uses)
			assert _ink(_paint(retro)) > 0
		finally:
			_done(dashboard, sandbox)


def test_night_and_day_change_the_picture_from_the_light(dashboard):
	sandbox, retro = _nixie(dashboard, _stand_in({'a.t': 72}), key='a.t', format='{:.0f}', cells=2,
	                        flaws=0, detail='close', look={'tube': 'tall'})
	try:
		lightlib.override(lightlib.fixed('top'))
		day = _paint(retro)
		styleDay = retro._styleFor(retro._kindObj, retro._table, True)
		lightlib.override(lightlib.Light(180.0, -12.0, 0.0, 'none', -12.0))
		night = _paint(retro)
		styleNight = retro._styleFor(retro._kindObj, retro._table, True)
		assert styleDay['daylight'] > 0.9 and styleDay['night'] < 0.1
		assert styleNight['night'] > 0.9 and styleNight['daylight'] < 0.1
		assert _pixelsDiffer(day, night) > 100, 'the glow did not follow the light'
	finally:
		lightlib.override(None)
		_done(dashboard, sandbox)
