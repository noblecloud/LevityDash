"""Task 75: the green CRT and oscilloscope (`kind: crt`).

Model tests are Qt-free: the stroke font table, durations, phosphor names and the trace window
geometry. UI tests load `kind: crt` through the retro item and paint all three modes (scope trace,
vector stroke text, pixel text), the phosphor colours, persistence flipbook, empty and stale
states, the cached bezel picture, look validation and saving.
"""
import math
import time
from datetime import datetime, timedelta

import pytest
import yaml
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed as polar_feed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import crt as crtModel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.atlas import atlas as sharedAtlas
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import RetroError, loadTable, resetMissingLog
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.crt import CRT, screenPath
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.ticker import sharedClock
from LevityDash.lib.utils.shared import now as localNow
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


class _Feed:
	"""A stand-in for `polar.feed.openFeed`: a Series and a changed callback."""

	def __init__(self, series=None, on_change=None):
		self.series = series if isinstance(series, Series) else Series()
		self._onChange = on_change
		self.closed = False

	def push(self, series):
		self.series = series if isinstance(series, Series) else Series()
		if self._onChange is not None:
			self._onChange()

	def close(self):
		self.closed = True


def _stand_in(values):
	sources = {}

	def opener(text, label='', effect=''):
		if text not in sources:
			value = values(text) if callable(values) else values.get(text, Unset)
			sources[text] = _Source(value)
		return sources[text]
	opener.sources = sources
	return opener


def _pressure_series(count=48, start_hours=-48, base=1013.0, swing=7.0, phase=0.0):
	now = localNow()
	times, values = [], []
	for i in range(count):
		hours = start_hours + i
		times.append(now + timedelta(hours=hours))
		values.append(round(base + swing * math.sin((i + phase) / 5.0), 2))
	return Series(times, values)


def _crt(dashboard, values=None, series_map=None, **spec):
	values = values or {}
	series_map = series_map or {}
	if callable(values):
		opener = values
	else:
		opener = _stand_in(values)
	valuesource.installStandIn(opener)
	feeds = {}

	def open_feed(text, changed=None):
		entry = series_map.get(text)
		if callable(entry):
			entry = entry()
		series = entry if isinstance(entry, Series) else (entry.get('series') if isinstance(entry, dict) else None)
		feed = _Feed(series, changed)
		feeds[text] = feed
		return feed

	polar_feed.installStandIn(open_feed)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '30%'})
	item = {
		'type': 'retro', 'name': 'c', 'kind': 'crt',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
	}
	item.update(spec)
	sandbox.state = {'items': [item]}
	for _ in range(3):
		dashboard.app.processEvents()
	retro = next(c for c in sandbox.childPanels if isinstance(c, Retro))
	return sandbox, retro, feeds


def _paint(retro, width=360, height=220, background=0xFF0D0C0B) -> QImage:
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
	polar_feed.installStandIn(None)
	dashboard.app.processEvents()


def _lit(image, threshold=100):
	"""Sampled pixels brighter than `threshold` in any channel (the phosphor, not the dark glass)."""
	count = 0
	for x in range(0, image.width(), 2):
		for y in range(0, image.height(), 2):
			c = image.pixelColor(x, y)
			if max(c.red(), c.green(), c.blue()) > threshold:
				count += 1
	return count


def _painted_bytes(image: QImage) -> bytes:
	return bytes(image.constBits())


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


# -- model: tables, durations, trace geometry -------------------------------------------------

def test_the_crt_vector_table_is_a_stroke_font_covering_letters_digits_and_signs():
	table = loadTable('crt', 'vector')
	CRT._validateVector(table)
	for ch in '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-+_.:,/%°':
		assert ch in table.glyphs, ch
		assert ch in table.coverage, ch
	use = table.resolveChar('é')
	assert use.status == 'approximated' and use.glyph == 'E'
	assert table.resolveChar('h').glyph == 'H' and table.resolveChar('h').status == 'folded'
	assert table.resolveChar('☃', 'blank').status == 'missing-blank'
	assert table.resolveChar('☃', 'box').glyph == 'box'
	# strokes are lists of points in 0..1, and at least two points each
	for key, strokes in table.glyphs.items():
		for stroke in strokes:
			assert len(stroke) >= 2, key
			for x, y in stroke:
				assert 0 <= x <= 1 and 0 <= y <= 1, (key, x, y)
	assert table.glyphs[' '] == []


def test_crt_durations_phosphor_names_and_bad_values():
	assert crtModel.parseDuration('1.2s', 'p') == pytest.approx(1.2)
	assert crtModel.parseDuration('500ms', 'p') == pytest.approx(0.5)
	assert crtModel.parseDuration('24h', 'w') == pytest.approx(86400)
	assert crtModel.parseDuration(0, 'p', allowZero=True) == 0
	assert crtModel.parseDuration('0s', 'p', allowZero=True) == 0
	for bad in (-1, 'nope', True, None, '2d'):
		with pytest.raises(RetroError):
			crtModel.parseDuration(bad, 'persistence')
	assert crtModel.durationText(1.2) == '1.2s' and crtModel.durationText(3600) == '1h'
	assert crtModel.phosphorName('Green') == 'green' and crtModel.phosphorName('amber') == 'amber'
	assert crtModel.phosphorName('#ff00aa') == '#ff00aa'
	with pytest.raises(RetroError):
		crtModel.phosphorName(3)


def test_trace_points_crop_to_the_window_scale_and_flatten_empty_data():
	now = datetime(2026, 12, 31, 12, 0).astimezone()
	times = [now + timedelta(hours=h) for h in range(-48, 25)]
	values = [1000 + h for h in range(-48, 25)]
	points = crtModel.tracePoints(times, values, now, 24 * 3600)
	assert points
	xs = [x for x, _ in points]
	ys = [y for _, y in points]
	assert min(xs) == pytest.approx(0.0) and max(xs) == pytest.approx(1.0)
	# higher values are higher on the screen (smaller y); the range covers 1000..1024
	assert ys[0] > ys[-1]
	assert 0 < min(ys) and max(ys) < 1
	# only the last 24 hours are on screen (plus at most the sample before the edge)
	assert len(points) <= 26
	# no samples: empty list, so the scope draws its baseline
	assert crtModel.tracePoints([], [], now, 24 * 3600) == []
	# one flat value gets padding rather than a zero-range division
	flat = crtModel.tracePoints([now - timedelta(hours=1), now], [1013, 1013], now, 24 * 3600)
	assert flat and all(y == pytest.approx(0.5) for _, y in flat)
	# fade to baseline moves y towards 0.5 and keeps x
	faded = crtModel.baselineFade([(0.2, 0.1), (0.8, 0.9)], 1.0)
	assert faded == [(pytest.approx(0.2), pytest.approx(0.5)), (pytest.approx(0.8), pytest.approx(0.5))]


def test_the_curved_screen_path_stays_inside_its_rect_and_changes_with_curvature():
	rect = QRectF(0, 0, 400, 260)
	flat = screenPath(rect, 0.0)
	curved = screenPath(rect, 0.1)
	assert not flat.isEmpty() and not curved.isEmpty()
	for path in (flat, curved):
		bounds = path.boundingRect()
		assert bounds.left() >= rect.left() - 1 and bounds.right() <= rect.right() + 1
		assert bounds.top() >= rect.top() - 1 and bounds.bottom() <= rect.bottom() + 1
	assert flat != curved


# -- UI: the three modes ----------------------------------------------------------------------

def test_crt_three_modes_render_their_own_faces(dashboard):
	series = _pressure_series()
	images = {}
	for mode, spec in (
		('scope', {'key': 'p.t', 'format': '{:.0f}', 'values': {'p.t': 1013.2}, 'series': {'p.t': series}}),
		('vector', {'text': 'HELLO'}),
		('text', {'text': 'HELLO'}),
	):
		values = spec.pop('values', {})
		series_map = spec.pop('series', {})
		sandbox, retro, feeds = _crt(dashboard, values, series_map, look={'mode': mode}, detail='close',
		                              caption=False, flaws=0, **spec)
		try:
			assert retro.kind == 'crt' and retro._kindObj.name == 'crt'
			if mode == 'vector':
				assert retro._table.id == 'crt/vector'
			else:
				assert retro._table.id == 'dots/5x7'
			image = _paint(retro)
			images[mode] = image
			assert _lit(image) > 60, mode
		finally:
			_done(dashboard, sandbox)
	assert _painted_bytes(images['scope']) != _painted_bytes(images['vector'])
	assert _painted_bytes(images['vector']) != _painted_bytes(images['text'])
	assert _painted_bytes(images['scope']) != _painted_bytes(images['text'])


def test_crt_text_and_vector_show_fixed_text_and_values(dashboard):
	for mode in ('text', 'vector'):
		sandbox, retro, feeds = _crt(dashboard, text='RETRO', look={'mode': mode}, detail='close',
		                             caption=False, flaws=0)
		try:
			image = _paint(retro)
			assert _lit(image) > 60, mode
		finally:
			_done(dashboard, sandbox)
	# a formatted value with its caption goes through the shared formatting and fallback
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, key='p.t', format='{:.0f}', look={'mode': 'text'},
	                             detail='close', caption='auto', flaws=0)
	try:
		mode, value, raw, caption = retro._resolvedRaw(retro._table, retro._kindObj)
		assert mode == 'normal' and raw == '1013'
		assert _lit(_paint(retro)) > 60
	finally:
		_done(dashboard, sandbox)


def test_crt_a_character_the_table_cannot_show_follows_missing(dashboard):
	resetMissingLog()
	for missing, minimum in (('blank', 0), ('box', 20), ('dim', 10)):
		sandbox, retro, feeds = _crt(dashboard, text='☃', look={'mode': 'vector'}, missing=missing,
		                             detail='close', caption=False, flaws=0)
		try:
			image = _paint(retro)
			assert _lit(image, 35) >= minimum, missing
		finally:
			_done(dashboard, sandbox)


def test_crt_series_feed_opens_for_the_scope_and_closes_with_the_item(dashboard):
	series = _pressure_series()
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope'}, detail='close', caption=False, flaws=0)
	feed = feeds['p.t']
	assert retro._seriesFeed is feed and not feed.closed
	_done(dashboard, sandbox)
	assert feed.closed
	# a text CRT with a plain value key paints its letters through the shared row rules
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
	                             look={'mode': 'text'}, detail='close', caption=False, flaws=0)
	try:
		assert retro._kindObj.name == 'crt'
		assert _lit(_paint(retro)) > 30
	finally:
		_done(dashboard, sandbox)


# -- UI: scope, states, persistence -----------------------------------------------------------

def test_crt_scope_paints_the_trace_and_the_corner_readout(dashboard):
	series = _pressure_series()
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope'}, detail='close', caption=False, flaws=0)
	try:
		assert retro._seriesFeed is not None and feeds.get('p.t') is retro._seriesFeed
		image = _paint(retro)
		state = retro._kindState['crt']
		assert state['current'] is not None and state['snapshots'] == []
		assert _lit(image) > 80
		# the readout is text in the corner; hiding it changes the picture
		sandbox2, retro2, _ = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
		                           look={'mode': 'scope', 'readout': False}, detail='close', caption=False, flaws=0)
		try:
			without = _paint(retro2)
			assert _lit(without) > 60
			assert _painted_bytes(image) != _painted_bytes(without)
		finally:
			_done(dashboard, sandbox2)
		# a scope with no series is a dim flat baseline, much emptier than a trace
		sandbox2, retro2, _ = _crt(dashboard, {'p.t': 1013.2}, {'p.t': Series()}, key='p.t', format='{:.0f}',
		                           look={'mode': 'scope'}, detail='close', caption=False, flaws=0)
		try:
			baseline = _paint(retro2)
			assert _lit(baseline, 35) > 0
			assert _lit(baseline, 35) < _lit(image, 35) * 0.6
		finally:
			_done(dashboard, sandbox2)
	finally:
		_done(dashboard, sandbox)


def test_crt_scope_empty_and_loading_are_a_dim_baseline(dashboard):
	sandbox, retro, feeds = _crt(dashboard, {'p.t': None}, {'p.t': Series()}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope'}, detail='close', caption=False, flaws=0)
	try:
		mode, _, raw, _ = retro._resolvedRaw(retro._table, retro._kindObj)
		assert mode == 'empty' and raw is None
		empty = _paint(retro)
		assert _lit(empty, 35) > 0
	finally:
		_done(dashboard, sandbox)
	sandbox, retro, feeds = _crt(dashboard, {'p.t': Unset}, {'p.t': Series()}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope'}, detail='close', caption=False, flaws=0)
	try:
		mode, _, _, _ = retro._resolvedRaw(retro._table, retro._kindObj)
		assert mode == 'loading'
		loading = _paint(retro)
		assert _lit(loading, 35) > 0
	finally:
		_done(dashboard, sandbox)


def test_crt_persistence_is_a_flipbook_of_old_traces_that_fades(dashboard):
	clock = sharedClock()
	series = _pressure_series()
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope', 'persistence': '1.2s'}, detail='close', caption=False, flaws=0)
	try:
		retro._tickTime = 100.0
		first = _paint(retro)
		state = retro._kindState['crt']
		assert state['snapshots'] == []
		assert not retro._needsTick()          # still: no timer
		# a new series arrives: the previous path joins the flipbook, and the slow timer wakes
		changed = _pressure_series(phase=2.0)
		feeds['p.t'].push(changed)
		retro._tickTime = 101.0
		second = _paint(retro)
		assert len(state['snapshots']) == 1
		assert state['snapshots'][0]['when'] == pytest.approx(101.0)
		assert retro._needsTick() and clock.subscribers > 0
		assert _painted_bytes(second) != _painted_bytes(first)
		# halfway through the persistence time the old trace is still there, dimmer
		retro._tickTime = 101.6
		third = _paint(retro)
		assert len(state['snapshots']) == 1
		assert _painted_bytes(third) != _painted_bytes(second)
		# past the persistence time the old trace is gone and the timer stops
		retro._tickTime = 102.3
		fourth = _paint(retro)
		assert state['snapshots'] == []
		assert not retro._needsTick()
		assert _painted_bytes(fourth) != _painted_bytes(third)
	finally:
		_done(dashboard, sandbox)
	# persistence 0 keeps no old trace at all
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, {'p.t': _pressure_series()}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope', 'persistence': 0}, detail='close', caption=False, flaws=0)
	try:
		retro._tickTime = 50.0
		_paint(retro)
		feeds['p.t'].push(_pressure_series(phase=2.0))
		retro._tickTime = 51.0
		_paint(retro)
		assert retro._kindState['crt']['snapshots'] == []
		assert not retro._needsTick()
	finally:
		_done(dashboard, sandbox)


def test_crt_scope_stale_freezes_the_trace_and_fades_it_to_baseline(dashboard):
	series = _pressure_series()
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope', 'persistence': '1.2s'}, detail='close', caption=False, flaws=0)
	try:
		retro._tickTime = 40.0
		fresh = _paint(retro)
		retro._lastSeen = retro._clockNow() - 10_000
		retro._checkStale()
		assert retro._stale
		retro._tickTime = 200.0
		frozen = _paint(retro)
		state = retro._kindState['crt']
		assert state['staleStart'] == pytest.approx(200.0)
		assert state['staleFade'] and retro._needsTick()
		assert _painted_bytes(frozen) != _painted_bytes(fresh)
		# over the persistence time the trace pulls down to the flat baseline, then the timer stops
		retro._tickTime = 200.6
		half = _paint(retro)
		assert state['staleFade'] and _painted_bytes(half) != _painted_bytes(frozen)
		retro._tickTime = 201.3
		dead = _paint(retro)
		assert not state['staleFade'] and not retro._needsTick()
		assert _painted_bytes(dead) != _painted_bytes(half)
		# the settled stale picture is the dim baseline: no trace left above it
		assert _lit(dead, 35) < _lit(fresh, 35) * 0.6
	finally:
		_done(dashboard, sandbox)


# -- UI: colours, sizes, bezel cache ---------------------------------------------------------

def test_crt_phosphor_colours_and_custom_colour(dashboard):
	images, styles = {}, {}
	for name in ('green', 'amber', 'white'):
		sandbox, retro, feeds = _crt(dashboard, text='CRT', look={'mode': 'text', 'phosphor': name},
		                             detail='close', caption=False, flaws=0)
		try:
			style = retro._styleFor(retro._kindObj, retro._table, True)
			styles[name] = style['on']
			images[name] = _paint(retro)
		finally:
			_done(dashboard, sandbox)
	assert styles['green'].lower() != styles['amber'].lower() != styles['white'].lower()
	assert len({_painted_bytes(image) for image in images.values()}) == 3
	sandbox, retro, feeds = _crt(dashboard, text='CRT', look={'mode': 'text', 'phosphor': '#ff00ff'},
	                             detail='close', caption=False, flaws=0)
	try:
		style = retro._styleFor(retro._kindObj, retro._table, True)
		assert style['on'].lower().endswith('ff00ff')
		assert _lit(_paint(retro)) > 40
	finally:
		_done(dashboard, sandbox)


def test_crt_across_the_room_drops_graticule_scanlines_and_curvature(dashboard):
	series = _pressure_series()
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope'}, detail='close', caption=False, flaws=0.5)
	try:
		style = retro._styleFor(retro._kindObj, retro._table, False)
		assert style['graticule'] is False and style['scanlines'] == 0.0
		assert style['curvature'] == 0.0 and style['bezel'] is False and style['readout'] is False
		assert style['reflection'] == 0.0
		room = _paint(retro)
		sandbox2, retro2, _ = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
		                           look={'mode': 'scope'}, detail='close', caption=False, flaws=0.5)
		try:
			assert _lit(room, 35) > 20
		finally:
			_done(dashboard, sandbox2)
	finally:
		_done(dashboard, sandbox)


def test_crt_curvature_scanlines_and_reflection_are_baked_in_a_cached_bezel_picture(dashboard):
	sandbox, retro, feeds = _crt(dashboard, text='CRT', look={'mode': 'text', 'curvature': 0.08,
	                                                          'scanlines': 0.6, 'reflection': 0.3},
	                             detail='close', caption=False, flaws=0)
	try:
		style = retro._styleFor(retro._kindObj, retro._table, True)
		key, pixelW, pixelH = CRT._bezelKey(QRectF(0, 0, 360, 220), style, True)
		first = _paint(retro)
		# once baked the bezel picture is in the shared atlas and the next paint blits it
		deadline = time.monotonic() + 3.0
		while sharedAtlas().get(key) is None and time.monotonic() < deadline:
			dashboard.app.processEvents()
			time.sleep(0.005)
		bezel = sharedAtlas().get(key)
		assert bezel is not None and (bezel.width(), bezel.height()) == (pixelW, pixelH)
		hits = sharedAtlas().hits
		second = _paint(retro)
		assert sharedAtlas().hits > hits
		third = _paint(retro)
		assert _painted_bytes(third) == _painted_bytes(second)
		# curvature and scanlines are part of the key: changing either bakes a different picture
		other = dict(style, curvature=0.02)
		assert CRT._bezelKey(QRectF(0, 0, 360, 220), other, True)[0] != key
		other = dict(style, scanlines=0.1)
		assert CRT._bezelKey(QRectF(0, 0, 360, 220), other, True)[0] != key
	finally:
		_done(dashboard, sandbox)


# -- UI: look validation and saving -----------------------------------------------------------

@pytest.mark.parametrize('bad', [
	{'look': {'mode': 'radar'}},
	{'look': {'phosphor': 12}},
	{'look': {'persistence': -1}},
	{'look': {'persistence': '20s'}},
	{'look': {'window': 0}},
	{'look': {'window': '9d'}},
	{'look': {'curvature': 0.5}},
	{'look': {'curvature': -0.1}},
	{'look': {'scanlines': 1.5}},
	{'look': {'glow': -1}},
	{'look': {'reflection': 2}},
	{'look': {'graticule': 'yes'}},
	{'look': {'bezel': 1}},
	{'look': {'readout': 'no'}},
	{'look': {'background': 4}},
	{'look': {'unknown': 1}},
	{'layout': 'nope'},
])
def test_bad_crt_settings_become_error_tiles(dashboard, bad):
	messages = _error(dashboard, {'text': 'OK', **bad})
	assert messages, f'{bad!r} was not refused'


def test_crt_saves_only_what_it_sets(dashboard):
	sandbox, retro, feeds = _crt(dashboard, text='CRT', look={'mode': 'scope', 'phosphor': 'amber',
	                                                          'persistence': '1.2s', 'scanlines': 0.4,
	                                                          'window': '6h'}, layout='vector')
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'crt'
		assert saved['layout'] == 'vector'
		assert saved['look'] == {'mode': 'scope', 'phosphor': 'amber', 'persistence': '1.2s',
		                         'scanlines': 0.4, 'window': '6h'}
		for defaulted in ('align', 'detail', 'caption', 'stale-after', 'on-overflow'):
			assert defaulted not in saved, saved
	finally:
		_done(dashboard, sandbox)


def test_crt_scope_repaint_stays_within_its_budget_with_eight_fading_traces(dashboard):
	series = _pressure_series()
	sandbox, retro, feeds = _crt(dashboard, {'p.t': 1013.2}, {'p.t': series}, key='p.t', format='{:.0f}',
	                             look={'mode': 'scope', 'persistence': '5s', 'curvature': 0.06},
	                             detail='close', caption=False, flaws=0)
	try:
		retro._tickTime = 10.0
		_paint(retro)
		for step in range(1, 9):
			feeds['p.t'].push(_pressure_series(phase=step * 0.6))
			retro._tickTime = 10.0 + step * 0.5
			_paint(retro)
		state = retro._kindState['crt']
		assert len(state['snapshots']) == 8
		# warm the bezel cache, then measure the flipbook repaint (8 old traces + current)
		_paint(retro)
		samples = []
		probe = QImage(360, 220, QImage.Format.Format_ARGB32)
		for _ in range(20):
			probe.fill(0xFF0D0C0B)
			painter = QPainter(probe)
			start = time.perf_counter()
			retro.drawInto(painter, QRectF(0, 0, 360, 220))
			samples.append(time.perf_counter() - start)
			painter.end()
		average = sum(samples) / len(samples)
		# The flipbook repaint has no full-screen buffer: a 360x220 scope stays far below 50 ms
		assert average < 0.050, f'CRT flipbook repaint took {average * 1000:.1f} ms'
	finally:
		_done(dashboard, sandbox)
