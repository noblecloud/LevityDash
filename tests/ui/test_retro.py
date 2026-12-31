"""`type: retro`: the shared item loads, paints, keeps states and uses the atlas, timer and flipbook."""
import time

import pytest
import yaml
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import registry
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.atlas import GlyphAtlas, atlas as sharedAtlas, renderPicture
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.flipbook import flipbooks
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import loadTable
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.base import RetroKind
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
	"""`values`: a dict key -> value/Unset, or a callable. Records the sources so a test can push."""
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
		'type': 'retro', 'name': 'r', 'kind': 'blocks',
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


def _done(dashboard, sandbox, opener=None):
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


def _inkInRect(image, rect: QRectF):
	x0, y0, x1, y1 = int(rect.x()), int(rect.y()), int(rect.x() + rect.width()), int(rect.y() + rect.height())
	paper = image.pixelColor(1, 1)
	return sum(1 for x in range(max(0, x0), min(image.width(), x1), 2) for y in range(max(0, y0), min(image.height(), y1), 2)
	           if image.pixelColor(x, y) != paper)


def test_a_retro_item_loads_its_settings_and_paints(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 72.4}), key='a.t', format='{:.1f}', cells=4,
	                        align='left', flaws=0, look={'color': '#00ff00', 'shape': 'round'})
	try:
		assert isinstance(retro, Retro)
		assert retro.kind == 'blocks' and retro.key == 'a.t' and retro.format == '{:.1f}'
		assert retro.cells == 4 and retro.align == 'left' and retro.flaws == 0
		assert retro.look['color'] == '#00ff00' and retro.look['shape'] == 'round'
		image = _paint(retro)
		assert _inked(image) > 500
	finally:
		_done(dashboard, sandbox)


def test_text_and_key_both_work(dashboard):
	sandbox, retro = _retro(dashboard, None, text='HELLO')
	try:
		assert retro.text == 'HELLO'
		assert _inked(_paint(retro)) > 200
	finally:
		_done(dashboard, sandbox)


def test_an_unknown_kind_is_an_error_tile_naming_it(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.ErrorTile import ErrorTile
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '20%'})
	sandbox.state = {'items': [{'type': 'retro', 'kind': 'nope', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}}]}
	for _ in range(4):
		dashboard.app.processEvents()
	try:
		tiles = [c for c in sandbox.childItems() if isinstance(c, ErrorTile)]
		assert tiles, 'unknown kind did not become an error tile'
		assert 'nope' in tiles[0].message and 'blocks' in tiles[0].message
	finally:
		for item in list(sandbox.childPanels):
			item.delete()
		if sandbox.scene() is not None:
			sandbox.scene().removeItem(sandbox)


@pytest.mark.parametrize('bad', [
	{'align': 'sideways'}, {'missing': 'huge'}, {'on-overflow': 'wrap'}, {'flaws': 1.5},
	{'flaws': {'ghost': -1}}, {'cells': 0}, {'cells': 'many'}, {'look': {'colour': '#fff'}},
	{'sound': {'volume': 3}}, {'stale-after': 'soon'}, {'kind': 'squiggle'},
])
def test_a_bad_setting_becomes_an_error_tile(dashboard, bad):
	from LevityDash.lib.ui.frontends.PySide.Modules.ErrorTile import ErrorTile
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '20%'})
	item = {'type': 'retro', 'text': 'OK', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **bad}
	sandbox.state = {'items': [item]}
	for _ in range(4):
		dashboard.app.processEvents()
	try:
		tiles = [c for c in sandbox.childItems() if isinstance(c, ErrorTile)]
		assert tiles, f'{bad!r} was not refused'
	finally:
		for item in list(sandbox.childPanels):
			item.delete()
		if sandbox.scene() is not None:
			sandbox.scene().removeItem(sandbox)


def test_overflow_dashes_on_a_short_display(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 1234}), key='a.t', format='{:.0f}', cells=3,
	                        **{'on-overflow': 'dashes'}, flaws=0)
	try:
		mode, value, prepared, caption = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'normal' and prepared.text == '---' and prepared.overflow == 'dashes'
		assert _inked(_paint(retro)) > 200
	finally:
		_done(dashboard, sandbox)


def test_overflow_shrink_makes_room_for_the_whole_number(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 1234}), key='a.t', format='{:.0f}', cells=3,
	                        **{'on-overflow': 'shrink'}, flaws=0)
	try:
		_, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert prepared.cells == 4 and prepared.text == '1234' and prepared.shrunk
		image = _paint(retro)
		assert _inked(image) > 300
	finally:
		_done(dashboard, sandbox)


def test_loading_shows_the_placeholder_in_the_first_cell(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': Unset}), key='a.t', cells=4, flaws=0)
	try:
		mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'loading' and prepared is None
		image = _paint(retro)
		# the first cell carries the placeholder; the rest of a clean display is dark glass
		layout = retro._usesFor('loading', None, retro._table, retro._kindObj)
		assert len(layout) == 4 and layout[0][1] == 'placeholder' and layout[1][1] == 'blank'
		assert _inked(image) > 0
	finally:
		_done(dashboard, sandbox)


def test_empty_is_powered_blank_with_ghost_glyphs_never_zero(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': None}), key='a.t', cells=4, flaws=0)
	try:
		mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'empty' and prepared is None
		uses = retro._usesFor('empty', None, retro._table, retro._kindObj)
		assert all(state == 'ghost' and glyph == '8' for glyph, state, _ in uses)
		image = _paint(retro)
		assert _inked(image) > 100
	finally:
		_done(dashboard, sandbox)


def test_stale_dims_the_lit_cells_to_about_forty_percent(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 72}), key='a.t', format='{:.0f}', cells=2, flaws=0)
	try:
		fresh = _paint(retro)
		assert not retro._stale
		retro._lastSeen = retro._clockNow() - 1000
		retro._checkStale()
		assert retro._stale
		stale = _paint(retro)
		ratio = _darkness(stale) / max(1, _darkness(fresh))
		assert 0.25 < ratio < 0.55, ratio
		assert _inked(stale) > 0
	finally:
		_done(dashboard, sandbox)


def test_a_clean_display_has_no_ghost_and_an_old_one_does(dashboard):
	# at the across-the-room size flaws go to 0, so the ghost behind the lit cells disappears
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 7}), key='a.t', format='{:.0f}', cells=3, flaws=1.0, detail='room')
	try:
		assert all(v == 0 for v in retro._flawValues().values())
		room = _paint(retro)
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 7}), key='a.t', format='{:.0f}', cells=3, flaws=1.0, detail='close')
	try:
		values = retro._flawValues()
		assert values['ghost'] > 0
		close = _paint(retro)
		diff = sum(1 for x in range(0, close.width(), 2) for y in range(0, close.height(), 2)
		           if close.pixelColor(x, y) != room.pixelColor(x, y))
		assert diff > 100
	finally:
		_done(dashboard, sandbox)


def test_missing_modes_draw_something_or_nothing(dashboard):
	for missing, expected_state in (('blank', 'missing-blank'), ('dim', 'ghost'), ('box', 'box')):
		sandbox, retro = _retro(dashboard, None, text='A☃B', missing=missing, flaws=0)
		try:
			mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
			assert mode == 'normal' and prepared.text == 'A☃B'
			uses = retro._usesFor(mode, prepared, retro._table, retro._kindObj)
			assert uses[1][1] == expected_state, (missing, uses)
			assert _inked(_paint(retro)) > 0
		finally:
			_done(dashboard, sandbox)


def test_align_puts_the_characters_on_their_side(dashboard):
	images = {}
	for align in ('left', 'right', 'center'):
		sandbox, retro = _retro(dashboard, None, text='AB', cells=4, align=align, flaws=0)
		try:
			images[align] = _paint(retro)
		finally:
			_done(dashboard, sandbox)
	assert _inked(images['left']) > 0
	assert images['left'] != images['right'] and images['right'] != images['center']


def test_the_caption_line_appears_up_close_only(dashboard):
	sandbox, retro = _retro(dashboard, None, text='AB', caption='outside', detail='close', flaws=0)
	try:
		mode, _, _, caption = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'normal' and caption == 'outside'
		close = _paint(retro)
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, None, text='AB', caption='outside', detail='room', flaws=0)
	try:
		_, _, _, caption = retro._resolved(retro._table, retro._kindObj)
		assert caption is None
		room = _paint(retro)
	finally:
		_done(dashboard, sandbox)
	assert close != room


def test_a_retro_item_saves_only_what_it_sets(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 72}), key='a.t', format='{:.0f}', cells=2,
	                        flaws={'ghost': 0.2, 'dust': 0}, **{'on-overflow': 'dashes'}, missing='box',
	                        sound={'on': True, 'cue': 'click'})
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['type'] == 'retro'
		assert saved.get('kind', 'blocks') == 'blocks' and saved['key'] == 'a.t' and saved['format'] == '{:.0f}'
		assert saved['cells'] == 2 and saved['flaws'] == {'ghost': 0.2, 'dust': 0}
		assert saved['on-overflow'] == 'dashes' and saved['missing'] == 'box'
		assert saved['sound'] == {'on': True, 'cue': 'click'}
		# defaults are left out
		for defaulted in ('align', 'look', 'detail', 'caption', 'stale-after'):
			assert defaulted not in saved, saved
	finally:
		_done(dashboard, sandbox)


def test_the_atlas_bakes_pictures_once_and_blits_them(dashboard):
	shared = sharedAtlas()
	shared.clear()
	shared.hits = shared.builds = shared.misses = 0
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 7}), key='a.t', format='{:.0f}', cells=1, flaws=0)
	try:
		first = _paint(retro)
		dashboard.wait_until(lambda: shared.pending == 0 and shared.count > 0, message='atlas did not bake')
		builds = shared.builds
		hits = shared.hits
		second = _paint(retro)
		assert shared.builds == builds, 'the second paint rebuilt instead of blitting'
		assert shared.hits > hits
		assert first.size() == second.size()
		# a look change is a new key and a new picture
		retro.look = {'color': '#00ff00'}
		_paint(retro)
		dashboard.wait_until(lambda: shared.pending == 0, message='new look did not bake')
		assert shared.builds > builds
	finally:
		_done(dashboard, sandbox)


def test_the_atlas_cache_is_lru_by_bytes(dashboard):
	book = GlyphAtlas(maxBytes=300)
	book.clear()
	keyA = book.keyFor('blocks', 'blocks', 'A', 'lit', 8, 8, {}, {}, True, 'default')
	keyB = book.keyFor('blocks', 'blocks', 'B', 'lit', 8, 8, {}, {}, True, 'default')
	book.request(keyA, 8, 8, lambda p, r: p.fillRect(r, QColor('#ff0000')))
	dashboard.wait_until(lambda: book.pending == 0 and book.count == 1)
	book.request(keyB, 8, 8, lambda p, r: p.fillRect(r, QColor('#00ff00')))
	dashboard.wait_until(lambda: book.pending == 0 and book.count == 1)
	assert book.get(keyA) is None and book.get(keyB) is not None
	assert book.bytes <= 300


class _MotionKind(RetroKind):
	"""A tiny kind with a fade frame, to exercise the shared flipbook and timer."""
	name = 'motion-test'
	DEFAULT_LOOK = {'speed': 0.1}
	TRANSITION = True

	def table(self, layout=None):
		return loadTable('blocks')

	def resolveStyle(self, look, table, upClose):
		return dict(look)

	def drawCell(self, painter, rect, glyph, state, style, flaws, table, upClose):
		painter.fillRect(rect, QColor('#2a1c08'))
		if state in ('lit', 'box', 'placeholder'):
			painter.fillRect(rect.adjusted(rect.width() * 0.2, rect.height() * 0.2, -rect.width() * 0.2, -rect.height() * 0.2), QColor('#ffb000'))

	def drawTransitionFrame(self, painter, rect, oldGlyph, newGlyph, t, style, flaws, table, upClose):
		color = QColor('#ffb000')
		color.setAlphaF(0.2 + 0.8 * max(0.0, min(1.0, t)))
		painter.fillRect(rect, color)


def test_a_change_bakes_a_pair_flipbook_and_stops_when_it_lands(dashboard):
	kind = _MotionKind()
	registry.register(kind)
	book = flipbooks()
	book.clear()
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 12}), key='a.t', format='{:.0f}', cells=2,
	                        kind='motion-test', flaws=0, detail='close')
	try:
		_paint(retro)   # first value never animates
		assert not retro._transitions
		# push a new value: the second cell changes from 2 to 3
		source = retro._source
		source.push(13)
		_paint(retro)
		assert retro._transitions, 'a changed cell did not start a transition'
		assert sharedClock().active or sharedClock().subscribers > 0
		dashboard.wait_until(lambda: book.pending == 0 and book.count > 0, message='flipbook did not bake')
		_paint(retro)
		# tick past the duration: the transition lands and the timer can stop
		for transition in retro._transitions.values():
			transition['start'] -= 10
		sharedClock()._tick()
		assert not retro._transitions
		assert not sharedClock().active
		# the same pair next time is a cache hit
		hits = book.hits
		source.push(12)
		_paint(retro)
		source.push(13)
		_paint(retro)
		dashboard.wait_until(lambda: book.pending == 0)
		assert book.hits > hits
	finally:
		registry.KINDS.pop('motion-test', None)
		valuesource.installStandIn(None)
		_done(dashboard, sandbox)


def test_flicker_shares_one_timer_and_stops_when_hidden(dashboard):
	sandbox, one = _retro(dashboard, _stand_in({'a.t': 7}), key='a.t', format='{:.0f}', cells=1,
	                      flaws={'flicker': 0.5}, detail='close')
	sandbox2, two = _retro(dashboard, _stand_in({'b.t': 8}), key='b.t', format='{:.0f}', cells=1,
	                       flaws={'flicker': 0.5}, detail='close')
	try:
		clock = sharedClock()
		assert clock.active and clock.subscribers >= 2
		one.setVisible(False)
		dashboard.app.processEvents()
		assert clock.active, 'hiding one item must not stop the other'
		two.setVisible(False)
		dashboard.app.processEvents()
		assert not clock.active, 'the shared timer kept running with every item hidden'
		one.setVisible(True)
		dashboard.app.processEvents()
		assert clock.active
		# stale stops the flicker
		one._lastSeen = one._clockNow() - 1000
		one._checkStale()
		assert not clock.active
	finally:
		one.delete()
		two.delete()
		sandbox.scene().removeItem(sandbox)
		sandbox2.scene().removeItem(sandbox2)
		valuesource.installStandIn(None)


def test_sound_is_off_by_default_and_the_hook_only_plays_when_enabled(dashboard):
	sandbox, retro = _retro(dashboard, None, text='A')
	try:
		played = []
		retro._playSound = lambda cue, volume, cell: played.append((cue, volume, cell)) or True
		assert retro.soundCue('click') is False and not played      # off by default
	finally:
		_done(dashboard, sandbox)
	sandbox, retro = _retro(dashboard, None, text='A', sound={'on': True, 'volume': 0.5, 'quiet-hours': 'never', 'cue': 'click'})
	try:
		played = []
		retro._playSound = lambda cue, volume, cell: played.append((cue, volume, cell)) or True
		assert retro.soundCue('click', cell=2, strength=0.5) is True
		assert played and played[0][0] == 'click' and played[0][2] == 2
		assert 0 < played[0][1] <= 0.25                                  # 0.5 volume × 0.5 strength × master ≤ 1
		assert retro.soundCue('flap') is False                          # the item asks for the click cue
	finally:
		_done(dashboard, sandbox)


def test_release_stops_the_source_and_the_timers(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 7}), key='a.t', format='{:.0f}', cells=1,
	                        flaws={'flicker': 0.5}, detail='close')
	source = retro._source
	try:
		assert source is not None and not source.released
		retro.release()
		assert source.released
		assert not retro._subscribed
		# a second release is harmless
		retro.release()
	finally:
		_done(dashboard, sandbox)
