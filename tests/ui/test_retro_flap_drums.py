"""Task 73: split-flap boards (`kind: flap`) and rolling drums (`kind: drum`).

Model tests check the card sequences and the drum carry timing. UI tests load both kinds through the
retro item: the paint, the exact flip counts, the flipbook pairs, `max-active` and `lag`, the drum
carry across 199 to 200, the flap's stale lamp, the sound cues and the error tiles.
"""
import pytest
import yaml
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.flipbook import MAX_FLIPBOOK_BYTES, flipbooks
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import (
	RESOURCES, RetroError, loadTable, resetMissingLog,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.drum import DRUM
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.flap import FLAP
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.sound import CUES, SoundSpec, inQuietHours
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
		'type': 'retro', 'name': 'r', 'kind': 'flap',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
	}
	item.update(spec)
	sandbox.state = {'items': [item]}
	for _ in range(3):
		dashboard.app.processEvents()
	retro = next(c for c in sandbox.childPanels if isinstance(c, Retro))
	return sandbox, retro


def _paint(retro, width=420, height=240, background=0xFFF4F2ED) -> QImage:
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


def _darkness(image, background=0xFFF4F2ED):
	paper = QColor(background)
	total = 0
	for x in range(0, image.width(), 2):
		for y in range(0, image.height(), 2):
			c = image.pixelColor(x, y)
			total += abs(c.red() - paper.red()) + abs(c.green() - paper.green()) + abs(c.blue() - paper.blue())
	return total


def _uses(text):
	return tuple((ch, 'lit', None) for ch in text)


def _errors(dashboard, item: dict):
	from LevityDash.lib.ui.frontends.PySide.Modules.ErrorTile import ErrorTile
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '20%'})
	item = {'type': 'retro', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **item}
	sandbox.state = {'items': [item]}
	for _ in range(4):
		dashboard.app.processEvents()
	try:
		return [c.message for c in sandbox.childItems() if isinstance(c, ErrorTile)]
	finally:
		for child in list(sandbox.childPanels):
			child.delete()
		if sandbox.scene() is not None:
			sandbox.scene().removeItem(sandbox)


# -- model ------------------------------------------------------------------------------------

def test_flap_sequence_distances_are_exact():
	table = loadTable('flap')
	assert table.has('A') and table.has(' ') and table.placeholderKey == 'placeholder'
	# Lowercase folds to upper through the shared fallback chain.
	assert table.resolveChar('a').glyph == 'A' and table.resolveChar('a').status == 'folded'
	# Alphabet order: A to F is five flips, F back to A wraps round for twenty-one.
	look = FLAP.normalizeLook({'sequence': 'alphabet'}, table)
	assert len(FLAP.transitionPath(look, table, 'A', 'F')) - 1 == 5
	assert len(FLAP.transitionPath(look, table, 'F', 'A')) - 1 == 21
	assert FLAP.transitionPath(look, table, 'A', 'F') == ['A', 'B', 'C', 'D', 'E', 'F']
	# Digits are one-flip neighbours on the digit cards.
	digits = FLAP.normalizeLook({'sequence': 'digits'}, table)
	assert FLAP.transitionPath(digits, table, '9', '0') == ['9', '0']
	# A named or explicit card order that is not in the table is refused.
	with pytest.raises(RetroError):
		FLAP.normalizeLook({'sequence': 'no-such-order'}, table)
	with pytest.raises(RetroError):
		FLAP.normalizeLook({'sequence': ['A', 'A']}, table)
	resetMissingLog()
	assert table.resolveChar('☃', 'blank').status == 'missing-blank'


def test_flap_flipbook_for_one_look_stays_under_the_shared_memory_cap():
	# A full look's consecutive pairs only (not every old x new pair): 44 cards x 5 frames.
	cards = len(FLAP._sequence(loadTable('flap'), FLAP.DEFAULT_LOOK))
	frames = FLAP.DEFAULT_LOOK['frames']
	core_bytes = 96 * 160 * 4
	assert cards * frames * core_bytes < MAX_FLIPBOOK_BYTES, (cards, frames, cards * frames * core_bytes)
	# And the shared pair flipbook itself caps its cache at 16 MB.
	assert MAX_FLIPBOOK_BYTES == 16 * 1024 * 1024


def test_drum_table_and_carry_delays_across_199_to_200():
	table = loadTable('drum')
	assert set('0123456789') <= set(table.coverage)
	look = DRUM.normalizeLook({'carry': True, 'speed': 0.2}, table)
	delays = DRUM.transitionDelays(look, table, _uses('199'), _uses('200'))
	assert delays[2] == 0.0                       # ones starts at once
	assert delays[1] == pytest.approx(0.2 * 0.72) # tens nudges before ones clicks over
	assert delays[0] == pytest.approx(2 * 0.2 * 0.72)
	assert delays[0] > delays[1] > delays[2]
	# With carry off every drum starts together.
	assert DRUM.transitionDelays(DRUM.normalizeLook({'carry': False}, table), table, _uses('199'), _uses('200')) == {}
	# Bad drum looks are refused.
	for bad in ({'digits': 8}, {'window': 'wood'}, {'motion': 'bounce'}, {'blur': 2}, {'carry': 'yes'}):
		with pytest.raises(RetroError):
			DRUM.normalizeLook(bad, table)


# -- UI: flap ---------------------------------------------------------------------------------

def test_flap_paints_cards_and_clips_into_halves(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 'DELAYED'}), key='a.t', look={'sequence': 'alphabet'},
	                        flaws=0.5, detail='close')
	try:
		assert retro._kindObj.name == 'flap'
		image = _paint(retro)
		assert _inked(image) > 2000
		# Across the room there is no hinge / fold detail: the pictures differ.
		retro.detail = 'room'
		room = _paint(retro)
		assert room != image
		# An empty board is blank cards, never a zero.
		retro._source.push(None)
		dashboard.app.processEvents()
		mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'empty' and prepared is None
		assert _inked(_paint(retro)) > 500
	finally:
		_done(dashboard, sandbox)


def test_flap_change_flips_through_every_card_and_stops(dashboard):
	book = flipbooks()
	book.clear()
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 'AF'}), key='a.t', cells=2,
	                        look={'sequence': 'alphabet', 'speed': 0.07, 'frames': 5}, flaws=0, detail='close')
	try:
		_paint(retro)
		assert not retro._transitions
		# A to F at cell 0: five pair flips, not one; cell 1 (F) is unchanged.
		retro._tickTime = 100.0
		source = retro._source
		source.push('FF')
		_paint(retro)
		assert list(retro._transitions) == [0]
		transition = retro._transitions[0]
		assert transition['steps'] == 5
		assert transition['path'] == ['A', 'B', 'C', 'D', 'E', 'F']
		assert transition['duration'] == pytest.approx(5 * 0.07)
		assert retro._transitionStep(transition, 100.1) == (1, pytest.approx(3 / 7.0))
		assert retro._transitionStep(transition, 100.34) == (4, pytest.approx(6 / 7.0))
		# Paint a mid-flip frame; it differs from the resting old card.
		old = _paint(retro)
		retro._tickTime = 100.015
		mid = _paint(retro)
		assert mid != old
		# The cells are independent: only the four consecutive pairs bake, not 26 x 26.
		dashboard.wait_until(lambda: book.pending == 0 and book.count >= 4, message='flap flipbook did not bake')
		assert book.count >= 4
		# Tick past the end: the transition lands and the shared timer lets go.
		retro._tick(100.0 + 5 * 0.07 + 0.01)
		assert not retro._transitions and not retro._pendingTransitions
		assert not retro._subscribed
	finally:
		_done(dashboard, sandbox)


def test_flap_whole_board_respects_max_active(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': '11111111'}), key='a.t', cells=8,
	                        look={'sequence': 'digits', 'speed': 0.1, 'frames': 4, 'max-active': 2},
	                        flaws=0, detail='close')
	try:
		_paint(retro)
		retro._tickTime = 1000.0
		retro._source.push('22222222')
		_paint(retro)
		assert len(retro._transitions) <= 2
		assert len(retro._transitions) + len(retro._pendingTransitions) == 8
		maxSeen = 0
		for step in range(1, 200):
			retro._tick(1000.0 + step * 0.02)
			maxSeen = max(maxSeen, len(retro._transitions))
			assert len(retro._transitions) <= 2, f'max-active 2 exceeded: {len(retro._transitions)}'
			if not retro._transitions and not retro._pendingTransitions:
				break
		assert maxSeen <= 2
		assert not retro._transitions and not retro._pendingTransitions
	finally:
		_done(dashboard, sandbox)


def test_flap_lag_spreads_cell_starts_seeded(dashboard):
	def starts(lag):
		sandbox, retro = _retro(dashboard, _stand_in({'a.t': '11111111'}), key='a.t', cells=8,
		                        look={'sequence': 'digits', 'speed': 0.1, 'frames': 4, 'max-active': 8},
		                        flaws={'lag': lag}, detail='close')
		try:
			_paint(retro)
			retro._tickTime = 500.0
			retro._source.push('22222222')
			_paint(retro)
			ready = {d['index']: d['ready'] - 500.0 for d in retro._pendingTransitions}
			for index, tr in retro._transitions.items():
				ready[index] = tr['start'] - 500.0
			return ready
		finally:
			_done(dashboard, sandbox)
	zero = starts(0.0)
	assert all(v == 0.0 for v in zero.values())
	spread = starts(0.4)
	assert all(0.0 <= v <= 0.4 + 1e-9 for v in spread.values())
	assert spread != zero
	assert max(spread.values()) > 0.05
	# The same board with the same name gives the same delays (seeded per-cell random).
	assert spread == starts(0.4)


def test_flap_stale_keeps_the_board_and_turns_the_lamp_off(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': '12'}), key='a.t', cells=2, flaws=0, detail='close',
	                        look={'sequence': 'digits'})
	try:
		fresh = _paint(retro)
		retro._lastSeen = retro._clockNow() - 10000
		retro._checkStale()
		assert retro._stale
		stale = _paint(retro)
		ratio = _darkness(stale) / max(1, _darkness(fresh))
		# A flap board cannot dim: the cards stay as bright as before.
		assert 0.85 < ratio < 1.15, ratio
		assert stale != fresh, 'the stale lamp did not change'
		assert not retro._transitions and not retro._pendingTransitions
	finally:
		_done(dashboard, sandbox)


def test_flap_cues_flap_per_card_and_board_once(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 'AF'}), key='a.t', cells=2,
	                        look={'sequence': 'alphabet', 'speed': 0.07, 'frames': 4},
	                        flaws=0, detail='close', sound={'on': True, 'volume': 0.5, 'quiet-hours': 'never', 'cue': 'flap'})
	try:
		_paint(retro)
		played = []
		retro._playSound = lambda cue, volume, cell: played.append((cue, volume, cell)) or True
		retro._tickTime = 200.0
		# Change one cell A -> F: five flips play five flap cues, one per card.
		retro._source.push('FF')
		_paint(retro)
		assert played and played[0][0] == 'flap' and played[0][2] == 0
		for step in range(1, 6):
			retro._tick(200.0 + step * 0.07)
		cues = [p for p in played if p[0] == 'flap']
		assert len(cues) == 5, played
	finally:
		_done(dashboard, sandbox)
	# `board` is a known cue and plays once for a multi-cell change instead of the per-card flaps.
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': '11'}), key='a.t', cells=2,
	                        look={'sequence': 'digits', 'speed': 0.05, 'frames': 4},
	                        flaws=0, detail='close', sound={'on': True, 'volume': 0.5, 'quiet-hours': 'never', 'cue': 'board'})
	try:
		_paint(retro)
		played = []
		retro._playSound = lambda cue, volume, cell: played.append((cue, volume, cell)) or True
		retro._tickTime = 300.0
		retro._source.push('22')
		_paint(retro)
		assert [p[0] for p in played] == ['board']
	except Exception:
		raise
	finally:
		_done(dashboard, sandbox)


# -- UI: drum ---------------------------------------------------------------------------------

def test_drum_paints_and_windows_differ(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 199}), key='a.t', format='{:.0f}', cells=3,
	                        kind='drum', flaws=0.4, detail='close',
	                        look={'window': 'brass', 'carry': True, 'motion': 'spring'})
	try:
		assert retro._kindObj.name == 'drum'
		brass = _paint(retro)
		assert _inked(brass) > 1500
		retro.look = {'window': 'chrome', 'carry': True}
		dashboard.app.processEvents()
		chrome = _paint(retro)
		assert chrome != brass
		retro.detail = 'room'
		room = _paint(retro)
		assert room != chrome
	finally:
		_done(dashboard, sandbox)


def test_drum_carry_across_199_to_200_staggers_and_expires(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 199}), key='a.t', format='{:.0f}', cells=3,
	                        kind='drum', flaws=0, detail='close',
	                        look={'speed': 0.2, 'frames': 4, 'carry': True, 'motion': 'spring'})
	try:
		_paint(retro)
		retro._tickTime = 100.0
		retro._source.push(200)
		_paint(retro)
		# ones (index 2) starts at once; tens and hundreds are still queued for their carry nudges.
		assert 2 in retro._transitions
		tens = [d for d in retro._pendingTransitions if d['index'] == 1][0]
		hundreds = [d for d in retro._pendingTransitions if d['index'] == 0][0]
		assert tens['ready'] == pytest.approx(100.0 + 0.2 * 0.72)
		assert hundreds['ready'] == pytest.approx(100.0 + 2 * 0.2 * 0.72)
		retro._tick(100.0 + 0.2 * 0.72 + 0.001)
		assert 1 in retro._transitions and any(d['index'] == 0 for d in retro._pendingTransitions)
		retro._tick(100.0 + 2 * 0.2 * 0.72 + 0.001)
		assert 0 in retro._transitions
		retro._tick(100.0 + 3.0)
		assert not retro._transitions and not retro._pendingTransitions
	finally:
		_done(dashboard, sandbox)


def test_drum_overflow_dashes_instead_of_a_long_roll(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 12345}), key='a.t', format='{:.0f}', cells=3,
	                        kind='drum', flaws=0, detail='close', **{'on-overflow': 'dashes'})
	try:
		mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'normal' and prepared.text == '---' and prepared.overflow == 'dashes'
		assert _inked(_paint(retro)) > 500
	finally:
		_done(dashboard, sandbox)


# -- both kinds: errors, saving, samples ------------------------------------------------------

@pytest.mark.parametrize('bad', [
	{'kind': 'flap', 'look': {'sequence': 'no-such-order'}},
	{'kind': 'flap', 'look': {'frames': 2}},
	{'kind': 'flap', 'look': {'max-active': 0}},
	{'kind': 'flap', 'look': {'gap': 2}},
	{'kind': 'drum', 'look': {'window': 'wood'}},
	{'kind': 'drum', 'look': {'motion': 'bounce'}},
	{'kind': 'drum', 'look': {'digits': 8}},
	{'kind': 'drum', 'look': {'carry': 'yes'}},
	{'kind': 'drum', 'look': {'blur': 2}},
])
def test_a_bad_flap_or_drum_look_is_an_error_tile(dashboard, bad):
	assert _errors(dashboard, {'text': '12', **bad}), f'{bad!r} was not refused'


def test_flap_and_drum_save_their_look_as_written(dashboard):
	sandbox, retro = _retro(dashboard, None, kind='flap', text='DELAYED', cells=8,
	                        look={'sequence': 'alphabet', 'card': '#101010', 'ink': '#f2efe6', 'gap': 0.02, 'speed': 0.07})
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'flap' and saved['look']['sequence'] == 'alphabet'
		assert saved['look']['ink'] == '#f2efe6' and saved['look']['speed'] == 0.07
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, None, kind='drum', text='0199.0', cells=6,
	                        look={'digits': 10, 'window': 'brass', 'carry': True, 'blur': 0.3})
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'drum' and saved['look']['window'] == 'brass' and saved['look']['carry'] is True
	finally:
		_done(dashboard, sandbox)


def test_flap_drum_samples_ship_with_a_licence_note():
	sounds = RESOURCES / 'sounds'
	assert (sounds / 'flap.wav').is_file() and (sounds / 'board.wav').stat().st_size > 1000
	note = (sounds / 'README.md').read_text()
	assert 'CC0' in note and 'flap.wav' in note and 'board.wav' in note
	assert 'board' in CUES
