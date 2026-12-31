"""Task 72: dot matrix, flip dots and the word clock.

Model tests are Qt-free: the fonts, the five-minute phrase rules over a day, and the grid layout.
UI tests load `kind: dots` and `kind: wordclock` through the retro item, paint them, and check the
scroll, the flip wave, the word clock's fade and the settings that save and refuse.
"""
from datetime import datetime

import pytest
import yaml
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import wordclock
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import loadTable, resetMissingLog
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds import wordclock as wordclock_kind
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.dots import (
	glyphShape, glyphRows, blitCache,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.model import gridLayout
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.ticker import sharedClock
from qolkit import Unset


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
			value = values(text) if callable(values) else values.get(text, Unset)
			sources[text] = _Source(value)
		return sources[text]
	opener.sources = sources
	return opener


def _retro(dashboard, opener=None, **spec):
	if opener is not None:
		valuesource.installStandIn(opener)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '30%'})
	item = {
		'type': 'retro', 'name': 'r', 'kind': 'dots',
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


def _inked(image, background=0xFFF4F2ED):
	paper = QColor(background)
	return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
	           if image.pixelColor(x, y) != paper)


def _error(dashboard, item: dict):
	from LevityDash.lib.ui.frontends.PySide.Modules.ErrorTile import ErrorTile
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '20%'})
	item = {'type': 'retro', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **item}
	sandbox.state = {'items': [item]}
	for _ in range(4):
		dashboard.app.processEvents()
	try:
		tiles = [c for c in sandbox.childItems() if isinstance(c, ErrorTile)]
		return [t.message for t in tiles]
	finally:
		for child in list(sandbox.childPanels):
			child.delete()
		if sandbox.scene() is not None:
			sandbox.scene().removeItem(sandbox)


# -- model: fonts ------------------------------------------------------------------------------

LATIN1_LETTERS = ('ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõöøùúûüýþÿ')


def test_the_dots_tables_are_our_5x7_and_7x9_bitmaps_covering_ascii_and_latin1():
	five = loadTable('dots', '5x7')
	seven = loadTable('dots', '7x9')
	assert glyphShape(five) == (5, 7) and glyphShape(seven) == (7, 9)
	ascii_printable = ''.join(chr(c) for c in range(32, 127))
	assert set(ascii_printable) <= set(five.coverage) and set(ascii_printable) <= set(seven.coverage)
	for table in (five, seven):
		resetMissingLog()
		for ch in ascii_printable:
			use = table.resolveChar(ch)
			assert use.status == 'exact' and use.glyph == ch, (table.id, ch, use)
		for ch in LATIN1_LETTERS:
			use = table.resolveChar(ch)
			assert use.status in ('exact', 'folded', 'approximated'), (table.id, ch, use)
		assert table.resolveChar('☃', 'blank').status == 'missing-blank'
		assert table.canShow('°') and table.canShow('-')
		# the box glyph is a hollow box, the placeholder a small diamond
		box = glyphRows(table.dataFor('box'))
		assert box[0] == '1' * len(box[0]) and box[len(box) // 2][len(box[0]) // 2] == '0'
	assert five.dataFor('A')[0] == '01110'
	assert seven.dataFor('A')[0] == '0110110' or set(seven.dataFor('A')[0]) <= {'0', '1'}
	assert len(five.dataFor('8')) == 7 and len(seven.dataFor('8')) == 9


def test_grid_layout_places_cells_row_by_row():
	lay = gridLayout((0, 0, 400, 200), 5, 2, aspect=1.0, gap=0.1)
	assert lay.cols == 5 and lay.rows == 2
	assert lay.cellWidth == pytest.approx(lay.cellHeight)
	assert lay.gap == pytest.approx(lay.cellHeight * 0.1)
	# the 5-wide row is the limit here: 5 cells + 4 gaps of 0.1 = 5.4 cells across 400
	assert lay.cellHeight == pytest.approx(400 / 5.4)
	assert lay.width == pytest.approx(400)
	assert lay.height == pytest.approx(2 * lay.cellHeight + lay.gap)
	x0, y0, w, h = lay.rect(0)
	x1, y1, _, _ = lay.rect(1)
	x2, y2, _, _ = lay.rect(5)
	assert x1 == pytest.approx(x0 + w + lay.gap) and y1 == y0
	assert x2 == pytest.approx(x0) and y2 == pytest.approx(y0 + h + lay.gap)
	# tall box: the row of cells follows the width
	tall = gridLayout((0, 0, 200, 800), 2, 2, aspect=1.0, gap=0.0)
	assert tall.cellWidth == pytest.approx(100) and tall.top == pytest.approx((800 - 200) / 2)


# -- model: word clock -------------------------------------------------------------------------

RULE = wordclock.loadRule('english-five-minute')

EXPECTED_STEPS = {
	0: 'IT IS {H} OCLOCK', 5: 'IT IS FIVE PAST {H}', 10: 'IT IS TEN PAST {H}',
	15: 'IT IS A QUARTER PAST {H}', 20: 'IT IS TWENTY PAST {H}', 25: 'IT IS TWENTY FIVE PAST {H}',
	30: 'IT IS HALF PAST {H}', 35: 'IT IS TWENTY FIVE TO {N}', 40: 'IT IS TWENTY TO {N}',
	45: 'IT IS A QUARTER TO {N}', 50: 'IT IS TEN TO {N}', 55: 'IT IS FIVE TO {N}',
}
HOUR_NAMES = ['TWELVE', 'ONE', 'TWO', 'THREE', 'FOUR', 'FIVE', 'SIX', 'SEVEN', 'EIGHT', 'NINE', 'TEN', 'ELEVEN']


def _expected(hour, step):
	hourName = HOUR_NAMES[hour % 12]
	nextName = HOUR_NAMES[(hour + 1) % 12]
	return EXPECTED_STEPS[step].format(H=hourName, N=nextName)


def test_the_wordclock_gives_the_right_phrase_at_every_five_minutes_over_a_day():
	for hour in range(24):
		for step in range(0, 60, 5):
			expected = _expected(hour, step)
			assert wordclock.phrase(RULE, hour, step) == expected
			words = wordclock.phraseWords(RULE, hour, step)
			cells = wordclock.litCells(RULE['grid'], RULE, words)
			# every letter of the phrase lights a cell of its own, and nothing else is lit
			assert len(cells) == sum(len(w) for w in words), (hour, step, expected)
			lit = sorted(RULE['grid'][r][c] for r, c in cells)
			assert lit == sorted(''.join(words)), (hour, step, expected)
			assert len(wordclock.litIndices(RULE['grid'], cells)) == len(cells)
	# the minute TEN and the hour TEN are different cells; FIVE too
	halfTen = wordclock.litCells(RULE['grid'], RULE, wordclock.phraseWords(RULE, 10, 30))
	assert {(8, 0), (8, 1), (8, 2)} <= halfTen          # the hour TEN on the bottom rows
	assert (3, 5) not in halfTen                       # not the minute TEN in HALF TEN
	tenPastTen = wordclock.litCells(RULE['grid'], RULE, wordclock.phraseWords(RULE, 10, 10))
	assert {(3, 5), (3, 6), (3, 7)} <= tenPastTen and {(8, 0), (8, 1), (8, 2)} <= tenPastTen
	fivePastFive = wordclock.litCells(RULE['grid'], RULE, wordclock.phraseWords(RULE, 5, 5))
	assert {(2, 6), (2, 7), (2, 8), (2, 9)} <= fivePastFive
	assert {(8, 3), (8, 4), (8, 5), (8, 6)} <= fivePastFive


def test_the_wordclock_handles_noon_midnight_and_rounding():
	assert wordclock.phrase(RULE, 0, 0) == 'IT IS TWELVE OCLOCK'
	assert wordclock.phrase(RULE, 12, 0) == 'IT IS TWELVE OCLOCK'
	assert wordclock.phrase(RULE, 23, 55) == 'IT IS FIVE TO TWELVE'
	assert wordclock.phrase(RULE, 23, 50) == 'IT IS TEN TO TWELVE'
	assert wordclock.phrase(RULE, 0, 5) == 'IT IS FIVE PAST TWELVE'
	assert wordclock.phrase(RULE, 0, 30) == 'IT IS HALF PAST TWELVE'
	assert wordclock.phrase(RULE, 9, 45) == 'IT IS A QUARTER TO TEN'
	assert wordclock.phrase(RULE, 15, 40) == 'IT IS TWENTY TO FOUR'
	assert wordclock.phrase(RULE, 18, 35) == 'IT IS TWENTY FIVE TO SEVEN'
	assert wordclock.phrase(RULE, 13, 25) == 'IT IS TWENTY FIVE PAST ONE'
	# rounds to the nearest five minutes, ties up
	assert wordclock.phrase(RULE, 12, 2) == 'IT IS TWELVE OCLOCK'
	assert wordclock.phrase(RULE, 12, 3) == 'IT IS FIVE PAST TWELVE'
	assert wordclock.phrase(RULE, 12, 58) == 'IT IS ONE OCLOCK'
	assert wordclock.minuteKey(datetime(2026, 12, 31, 23, 58)) == (0, 0)
	assert wordclock.minuteKey(datetime(2026, 12, 31, 23, 59)) == (0, 0)
	assert wordclock.minuteKey(datetime(2026, 1, 1, 0, 3)) == (0, 5)


def test_wordclock_rules_are_files_and_bad_ones_say_why():
	assert 'english-five-minute' in wordclock.ruleNames()
	with pytest.raises(wordclock.WordclockError) as error:
		wordclock.loadRule('klingon')
	assert 'english-five-minute' in str(error.value)
	grid = list(RULE['grid'])
	# a grid missing a word names it
	with pytest.raises(wordclock.WordclockError) as error:
		wordclock.validateGrid(['ITLISASTIME', 'ACQUARTERDC'], RULE)
	assert 'TWENTY' in str(error.value) or 'OCLOCK' in str(error.value)
	with pytest.raises(wordclock.WordclockError):
		wordclock.findWord(['ABC'], 'QUARTER')
	# a rule set missing the zero step is refused
	bad = {
		'name': 'bad', 'grid': list(RULE['grid']), 'hours': list(RULE['hours']),
		'minutes': {'5': {'before': ['FIVE', 'PAST']}},
	}
	with pytest.raises(wordclock.WordclockError):
		wordclock.validateRule(bad, 'bad')
	bad2 = dict(bad, minutes={'0': {'before': [], 'after': ['OCLOCK']}, '7': {'before': ['X']}})
	with pytest.raises(wordclock.WordclockError):
		wordclock.validateRule(bad2, 'bad2')
	with pytest.raises(wordclock.WordclockError):
		wordclock.validateGrid(['ABCDE', 'ABC'], RULE)


# -- UI: dots ----------------------------------------------------------------------------------

def _dots(dashboard, opener=None, **spec):
	spec.setdefault('grid', {'cols': 40, 'rows': 9})
	return _retro(dashboard, opener, **spec)


def test_dots_paints_in_led_flip_and_lcd(dashboard):
	blitCache().clear()
	images = {}
	for mode in ('led', 'flip', 'lcd'):
		look = {'mode': mode}
		if mode == 'lcd':
			look.update({'on': '#26361c', 'off': '#44543a', 'background': '#b6c3a0', 'glow': 0})
		sandbox, retro = _dots(dashboard, text='HELLO', look=look, flaws=0.5, detail='close', caption=False)
		try:
			assert retro.kind == 'dots' and retro._kindObj.name == 'dots'
			image = _paint(retro)
			images[mode] = image
			assert _inked(image) > 150, mode
			assert retro._resolvedRaw(retro._table, retro._kindObj)[0] == 'normal'
		finally:
			_done(dashboard, sandbox)
	assert images['led'] != images['flip'] and images['lcd'] != images['led']
	# two renders of the same board agree
	sandbox, retro = _dots(dashboard, text='HELLO', look={'mode': 'flip'}, flaws=0.5, detail='close', caption=False)
	try:
		assert _painted_bytes(_paint(retro)) == _painted_bytes(images['flip'])
	finally:
		_done(dashboard, sandbox)


def _painted_bytes(image: QImage) -> bytes:
	bits = image.constBits()
	return bytes(bits)


def test_bare_on_and_off_look_keys_from_yaml_are_read_as_words(dashboard):
	# YAML reads bare `on:` / `off:` keys as booleans; the look's keys are their words.
	raw = yaml.safe_load("{on: '#ff0000', off: '#220000'}")
	assert raw == {True: '#ff0000', False: '#220000'}
	sandbox, retro = _dots(dashboard, text='HI', look=raw, flaws=0, detail='close', caption=False)
	try:
		assert retro.look.get('on') == '#ff0000' and retro.look.get('off') == '#220000'
		assert retro._effectiveAlign() == 'center'      # dots centre a static message by default
		assert _inked(_paint(retro, background=0xFFFFFFFF)) > 0
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['look'] == {'on': '#ff0000', 'off': '#220000'}
	finally:
		_done(dashboard, sandbox)


def test_dots_shows_unlit_dots_up_close_and_not_across_the_room(dashboard):
	sandbox, retro = _dots(dashboard, text='HELLO', flaws=1.0, detail='close', look={'background': 'none'})
	try:
		close = _paint(retro)
		assert _inked(close) > 100
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _dots(dashboard, text='HELLO', flaws=1.0, detail='room', look={'background': 'none'})
	try:
		room = _paint(retro)
		assert _inked(room) > 20
		assert _inked(room) < _inked(close) * 0.6
	finally:
		_done(dashboard, sandbox)


def test_dots_empty_and_loading_follow_the_shared_states(dashboard):
	sandbox, retro = _dots(dashboard, _stand_in({'a.t': None}), key='a.t', flaws=0.5, detail='close',
	                       look={'background': 'none'})
	try:
		mode, _, raw, _ = retro._resolvedRaw(retro._table, retro._kindObj)
		assert mode == 'empty' and raw is None
		empty = _paint(retro)
		assert _inked(empty) > 0      # unlit dots (powered but blank)
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _dots(dashboard, _stand_in({'a.t': Unset}), key='a.t', flaws=0.5, detail='close',
	                       look={'background': 'none'})
	try:
		mode, _, raw, _ = retro._resolvedRaw(retro._table, retro._kindObj)
		assert mode == 'loading'
		loading = _paint(retro)
		assert _inked(loading) > _inked(empty)
	finally:
		_done(dashboard, sandbox)


def test_dots_a_long_message_scrolls_a_dot_at_a_time_and_stops_when_stale(dashboard):
	blitCache().clear()
	clock = sharedClock()
	sandbox, retro = _dots(dashboard, _stand_in({'a.t': 'SCROLLING MESSAGE'}), key='a.t', grid={'cols': 24, 'rows': 7},
	                       flaws=0.2, detail='close', caption=False, look={'mode': 'led'})
	try:
		retro._tickTime = 100.0
		first = _paint(retro)
		state = retro._kindState['dots']
		assert state['scrolling'] and not state['wave']
		assert state['offset'] == pytest.approx(0.0)
		assert state['block']['text'] == 'SCROLLING MESSAGE'
		assert clock.subscribers > 0
		# one second at the default 6 dots per second: six dots
		retro._tickTime = 101.0
		second = _paint(retro)
		assert state['offset'] == pytest.approx(6.0)
		assert _painted_bytes(second) != _painted_bytes(first)
		# it wraps instead of running off
		retro._tickTime = 1101.0
		_paint(retro)
		assert 0.0 <= state['offset'] < state['block']['wrap']
		# stale: the sign stops (offset frozen, timer let go)
		retro._lastSeen = retro._clockNow() - 10_000
		retro._checkStale()
		assert retro._stale
		frozen = state['offset']
		retro._tickTime = 1102.0
		_paint(retro)
		assert state['offset'] == pytest.approx(frozen)
		assert not state['scrolling']
		assert not retro._needsTick()
	finally:
		_done(dashboard, sandbox)


def test_dots_scroll_off_follows_overflow_and_scroll_never_falls_back(dashboard):
	sandbox, retro = _dots(dashboard, text='1234', grid={'cols': 17, 'rows': 7}, flaws=0, caption=False,
	                       **{'on-overflow': 'dashes'})
	try:
		_paint(retro)
		state = retro._kindState['dots']
		assert not state['scrolling']
		assert state['block']['text'] == '---', state['block']
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _dots(dashboard, text='1234', grid={'cols': 17, 'rows': 7}, flaws=0, caption=False,
	                       scroll={'when': 'never'})
	try:
		_paint(retro)
		state = retro._kindState['dots']
		assert not state['scrolling']
		assert state['block']['text'] == '---'
	finally:
		_done(dashboard, sandbox)


def test_dots_fits_a_number_and_its_unit_caption(dashboard):
	import unitcorn as wu
	sandbox, retro = _dots(dashboard, _stand_in({'a.t': wu.temperature.Fahrenheit(72.4)}), key='a.t',
	                       format='{:.0f}', grid={'cols': 60, 'rows': 9}, flaws=0.3, detail='close', caption='auto')
	try:
		mode, value, raw, caption = retro._resolvedRaw(retro._table, retro._kindObj)
		assert mode == 'normal' and raw == '72°' and caption is None
		image = _paint(retro)
		assert _inked(image) > 50
	finally:
		_done(dashboard, sandbox)


def test_dots_the_7x9_layout_is_a_bigger_font(dashboard):
	image = {}
	for layout in ('5x7', '7x9'):
		sandbox, retro = _dots(dashboard, text='87', layout=layout, grid={'cols': 30, 'rows': 12}, flaws=0,
		                       detail='close', caption=False, look={'mode': 'led', 'background': 'none'})
		try:
			assert retro._table.id == f'dots/{layout}'
			image[layout] = _paint(retro)
			assert _inked(image[layout]) > 50
		finally:
			_done(dashboard, sandbox)
	assert _inked(image['7x9']) > _inked(image['5x7'])


def test_a_flip_dot_change_is_a_row_by_row_wave_of_only_the_changed_dots(dashboard):
	blitCache().clear()
	clock = sharedClock()
	sandbox, retro = _dots(dashboard, _stand_in({'a.t': 11}), key='a.t', format='{:.0f}', align='left',
	                       grid={'cols': 40, 'rows': 9}, flaws=0, detail='close', caption=False,
	                       look={'mode': 'flip', 'wave': 0.45})
	try:
		retro._tickTime = 50.0
		_paint(retro)
		state = retro._kindState['dots']
		assert state['wave'] is None and state['bits'] is not None
		oldBits = set(state['bits'])
		# a new reading: only the discs whose state changed join the wave
		retro._source.push(17)
		retro._tickTime = 51.0
		_paint(retro)
		wave = state['wave']
		assert wave is not None, 'a changed value did not start the flip wave'
		changed = oldBits ^ state['bits']
		assert len(wave['changes']) == len(changed) > 0
		assert len(wave['changes']) < 40 * 9 * 0.5      # bounded by the changed dots, not the grid
		# row by row: delays grow with the row of the dot
		delays = {y: d for x, y, old, new, d in wave['changes']}
		assert max(delays) > min(delays)
		rows = sorted(delays)
		assert delays[rows[-1]] >= delays[rows[0]]
		# the wave only runs whose dots changed, and the timer is shared
		assert clock.active or clock.subscribers > 0
		# paint a mid-frame: it draws (no error) and differs from the settled frame
		retro._tickTime = 51.0 + wave['start'] - 51.0 + 0.25
		mid = _paint(retro)
		assert state['wave'] is not None
		# past the end the wave lands and the timer stops
		end = wave['start'] + wave['wave'] + wave['frame'] + 0.02
		retro._tickTime = end
		settled = _paint(retro)
		assert state['wave'] is None
		assert _painted_bytes(mid) != _painted_bytes(settled)
		# the timer is released once nothing moves
		clock._tick()
		_paint(retro)
		assert not retro._needsTick()
	finally:
		_done(dashboard, sandbox)


def test_a_flip_dot_board_without_a_change_is_static(dashboard):
	sandbox, retro = _dots(dashboard, text='OK', grid={'cols': 40, 'rows': 9}, flaws=0, caption=False,
	                       look={'mode': 'led'})
	try:
		_paint(retro)
		assert not retro._needsTick()
	finally:
		_done(dashboard, sandbox)


# -- UI: word clock ----------------------------------------------------------------------------

def _freeze(monkeypatch, moment):
	monkeypatch.setattr(wordclock_kind, 'localNow', lambda: moment)


def test_wordclock_lights_the_phrase_and_fades_to_the_next(dashboard, monkeypatch):
	blitCache().clear()
	monkeypatch.setattr(wordclock_kind, 'localNow', lambda: datetime(2026, 10, 7, 15, 40))
	sandbox, retro = _retro(dashboard, kind='wordclock', flaws=0, detail='close', caption=False)
	real_update = retro.update
	try:
		assert retro.kind == 'wordclock'
		assert retro._wordclockGrid == wordclock.loadRule('english-five-minute')['grid']
		assert retro.isEmpty is False
		retro._tickTime = 10.0
		first = _paint(retro)
		assert _inked(first) > 400
		rule = retro._wordclockRule
		want = wordclock.litIndices(retro._wordclockGrid, wordclock.litCells(
			retro._wordclockGrid, rule, wordclock.phraseWords(rule, 15, 40)))
		state = retro._kindState['wordclock']
		assert state['lit'] == want and len(want) == 16      # IT IS TWENTY TO FOUR
		assert retro._tickVisibleLook()
		assert sharedClock().subscribers > 0
		# one tick at the same minute does not repaint
		calls = []
		retro.update = lambda *a, **k: calls.append(1) or real_update(*a, **k)
		assert wordclock_kind.WORDCLOCK.tick(retro, 10.0) is False
		assert not calls
		# time moves to the next phrase: 15:45 is a quarter to four; the fade starts at t=0
		monkeypatch.setattr(wordclock_kind, 'localNow', lambda: datetime(2026, 10, 7, 15, 45))
		retro._tickTime = 11.0
		start = _paint(retro)
		state = retro._kindState['wordclock']
		assert state['minuteKey'] == (15, 45)
		want2 = wordclock.litIndices(retro._wordclockGrid, wordclock.litCells(
			retro._wordclockGrid, rule, wordclock.phraseWords(rule, 15, 45)))
		assert state['lit'] == want2 and len(want2) == 18    # IT IS A QUARTER TO FOUR
		assert state['fadeStart'] is not None
		assert state['prevLit'] == want
		# mid-fade is a mix of the two sets, and the shared timer keeps painting
		retro._tickTime = 11.1
		second = _paint(retro)
		assert state['fadeStart'] is not None
		assert _painted_bytes(second) != _painted_bytes(first)
		mid = _paint(retro)
		assert wordclock_kind.WORDCLOCK.tick(retro, 11.20) is True
		assert _painted_bytes(mid) == _painted_bytes(second)
		# past the fade the set settles and the tick stops repainting
		retro._tickTime = 11.4
		final = _paint(retro)
		assert state['fadeStart'] is None
		assert _painted_bytes(final) != _painted_bytes(second)
		assert wordclock_kind.WORDCLOCK.tick(retro, 11.45) is False
	finally:
		retro.update = real_update
		_done(dashboard, sandbox)


def test_wordclock_accepts_a_custom_grid_and_refuses_bad_ones(dashboard, monkeypatch):
	monkeypatch.setattr(wordclock_kind, 'localNow', lambda: datetime(2026, 10, 7, 9, 15))
	grid = list(wordclock.loadRule('english-five-minute')['grid'])
	sandbox, retro = _retro(dashboard, kind='wordclock', grid=grid, phrase='english-five-minute',
	                        flaws=0, detail='close', caption=False)
	try:
		assert retro._wordclockGrid == grid and retro.phrase == 'english-five-minute'
		image = _paint(retro)
		assert _inked(image) > 300
	finally:
		_done(dashboard, sandbox)
	# a grid that cannot spell the phrase is an error tile naming the problem
	messages = _error(dashboard, {'kind': 'wordclock', 'grid': ['HELLO', 'WORLD']})
	assert messages and any('wordclock grid' in m for m in messages), messages


@pytest.mark.parametrize('bad', [
	{'kind': 'wordclock', 'phrase': 'nope'},
	{'kind': 'wordclock', 'grid': {'cols': 10, 'rows': 10}},
	{'kind': 'wordclock', 'grid': ['ABCDE', 'ABCD']},
	{'kind': 'wordclock', 'grid': ['ITLISASTIME', 'ACQUARTERDC']},
	{'kind': 'dots', 'grid': ['AB', 'CD']},
	{'kind': 'dots', 'grid': {'cols': 0, 'rows': 7}},
	{'kind': 'dots', 'grid': {'cols': 20}},
	{'kind': 'dots', 'look': {'mode': 'plasma'}},
	{'kind': 'dots', 'look': {'mode': 'flip', 'shape': 'square'}},
	{'kind': 'dots', 'look': {'pitch': 2}},
	{'kind': 'dots', 'look': {'colour': '#fff'}},
	{'kind': 'dots', 'scroll': {'when': 'sometime'}},
	{'kind': 'dots', 'scroll': {'speed': 0}},
	{'kind': 'dots', 'layout': '9x9'},
	{'kind': 'wordclock', 'look': {'fade': 9}},
])
def test_bad_dots_or_wordclock_settings_become_error_tiles(dashboard, bad):
	messages = _error(dashboard, {'text': 'OK', **bad})
	assert messages, f'{bad!r} was not refused'


def test_dots_and_wordclock_save_only_what_they_set(dashboard):
	sandbox, retro = _dots(dashboard, text='HI', grid={'cols': 32, 'rows': 8}, layout='7x9',
	                       look={'mode': 'flip', 'pitch': 0.8}, scroll={'when': 'always', 'speed': 8},
	                       phrase=None)
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'dots'
		assert saved['grid'] == {'cols': 32, 'rows': 8}
		assert saved['layout'] == '7x9'
		assert saved['look'] == {'mode': 'flip', 'pitch': 0.8}
		assert saved['scroll'] == {'when': 'always', 'speed': 8}
		for defaulted in ('on-overflow', 'phrase', 'align', 'detail', 'caption', 'stale-after'):
			assert defaulted not in saved, saved
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, kind='wordclock', phrase='english-five-minute',
	                        grid=list(wordclock.loadRule('english-five-minute')['grid']),
	                        look={'fade': 1.0, 'on': '#00ff00'})
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'wordclock'
		assert saved['phrase'] == 'english-five-minute'
		assert saved['grid'] == list(wordclock.loadRule('english-five-minute')['grid'])
		assert saved['look'] == {'fade': 1.0, 'on': '#00ff00'}
	finally:
		_done(dashboard, sandbox)
