"""`type: retro`, `kind: segments`: the layouts, glyph tables, options and paintings (task 68)."""
import logging
from datetime import datetime

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.atlas import renderPicture, atlas as sharedAtlas
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import RetroError, resetMissingLog, resolveText
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.segments import SEGMENTS
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.model import prepare

LAYOUTS = ('7', '9', '14', '16', 'battery', 'weather')
TEXT_LAYOUTS = ('7', '9', '14', '16')
REQUIRED = '0123456789-_°%+/.,:'
SAMPLE_WORD = 'RETRO'


class _Source:
	def __init__(self, value=None):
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
			sources[text] = _Source(values.get(text))
		return sources[text]
	opener.sources = sources
	return opener


def _retro(dashboard, opener=None, **spec):
	if opener is not None:
		valuesource.installStandIn(opener)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '30%'})
	item = {
		'type': 'retro', 'name': 'r', 'kind': 'segments',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
	}
	item.update(spec)
	sandbox.state = {'items': [item]}
	for _ in range(3):
		dashboard.app.processEvents()
	retro = next(c for c in sandbox.childPanels if isinstance(c, Retro))
	return sandbox, retro


def _paint(retro, width=480, height=240, background=0xFFF4F2ED) -> QImage:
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


def _different(a, b):
	return sum(1 for x in range(0, a.width(), 2) for y in range(0, a.height(), 2)
	           if a.pixelColor(x, y) != b.pixelColor(x, y))


def _inked(image, background=0xFFF4F2ED):
	paper = QColor(background)
	return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
	           if image.pixelColor(x, y) != paper)


def _alphaPixels(image):
	return sum(1 for x in range(image.width()) for y in range(image.height()) if image.pixelColor(x, y).alpha() > 0)


# -- Qt-free: tables and geometry ----------------------------------------------------------------

@pytest.mark.parametrize('layout', LAYOUTS)
def test_every_segment_layout_loads_and_validates(layout):
	table = SEGMENTS.table(layout)
	assert table.aspect > 0 and table.gap >= 0
	assert table.data['segments'] and table.glyphs
	for key, parts in table.glyphs.items():
		assert isinstance(parts, (list, tuple)), (layout, key)
		for part in parts:
			assert part in table.data['segments'], (layout, key, part)
	for key in (table.ghostKey, table.boxKey, table.placeholderKey):
		assert key in table.glyphs, (layout, key)
	assert table.canShow(table.ghostKey)


def test_an_unknown_segment_layout_lists_the_ones_that_exist():
	with pytest.raises(RetroError) as error:
		SEGMENTS.table('17')
	message = str(error.value)
	for name in LAYOUTS:
		assert name in message


def test_the_default_layout_is_seven():
	assert SEGMENTS.defaultLayout() == '7'
	assert SEGMENTS.table(None).id == 'segments/7'


def test_the_text_layouts_cover_digits_letters_and_symbols():
	seven = SEGMENTS.table('7')
	assert set(SAMPLE_WORD) <= set(seven.coverage)
	for char in 'ABCDEFGHIJLNOPQRSTUVYZ':
		assert seven.canShow(char), char
	for layout in TEXT_LAYOUTS:
		table = SEGMENTS.table(layout)
		letters = 'ABCDEFGHIJLNOPQRSTUVYZ' if layout == '7' else 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
		for char in '0123456789' + letters + '-+_.,:/%° ':
			assert table.canShow(char), (layout, char)
		for char in REQUIRED:
			assert table.canShow(char), (layout, char)


def test_seven_segment_leaves_k_m_w_x_missing_instead_of_guessing():
	table = SEGMENTS.table('7')
	for char in 'KMWX':
		assert char not in table.coverage
		assert not table.canShow(char)
		use = table.resolveChar(char, 'blank')
		assert use.status == 'missing-blank', (char, use)
		# a lowercase M is not folded onto a guessed glyph either
		assert table.resolveChar(char.lower(), 'blank').status == 'missing-blank'
		# the usual 'M' as two n-shapes is deliberately not an approximation
		assert char not in table.approximations
	for layout in ('9', '14', '16'):
		table = SEGMENTS.table(layout)
		for char in 'KMWX':
			assert table.canShow(char), (layout, char)


def test_the_fallback_chain_folds_case_approximates_and_handles_percent():
	resetMissingLog()
	for layout in TEXT_LAYOUTS:
		table = SEGMENTS.table(layout)
		assert table.resolveChar('é').status == 'approximated' and table.resolveChar('é').glyph == 'E'
		assert table.resolveChar('µ').status == 'approximated' and table.resolveChar('µ').glyph == 'U'
		assert table.resolveChar('%').status == 'exact' and table.resolveChar('%').glyph == '%'
		uses = resolveText('hello', table)
		assert [u.glyph for u in uses] == list('HELLO')
		assert all(u.status == 'folded' for u in uses)
		assert all(not u.missing for u in uses)


def test_a_missing_character_logs_once_per_kind_and_layout(caplog):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import glyphs
	resetMissingLog()
	table = SEGMENTS.table('7')
	with caplog.at_level(logging.INFO, logger=glyphs.log.name):
		for _ in range(5):
			resolveText('K', table)
	assert len([r for r in caplog.records if 'K' in r.getMessage()]) == 1


def test_overflow_dashes_on_a_three_cell_segment_display():
	table = SEGMENTS.table('7')
	p = prepare(1234, None, '{:.0f}', 3, onOverflow='precision', table=table, shrinkable=SEGMENTS.shrinkable)
	assert p.text == '---' and p.overflow == 'dashes'
	p = prepare(1234, None, '{:.0f}', 3, onOverflow='dashes', table=table)
	assert p.text == '---' and p.overflow == 'dashes'
	# fixed hardware looks cannot shrink; shed stays disabled
	assert SEGMENTS.shrinkable is False
	p = prepare(1234, None, '{:.0f}', 3, onOverflow='shrink', table=table, shrinkable=SEGMENTS.shrinkable)
	assert p.text == '---' and not p.shrunk


def test_a_clock_format_gives_the_time_characters():
	table = SEGMENTS.table('7')
	p = prepare(datetime(2026, 10, 7, 15, 40), None, '%H:%M', 5, table=table)
	assert p.text == '15:40' and len(p.uses) == 5


def test_geometry_is_data_and_options_change_the_polygons():
	table = SEGMENTS.table('7')
	base = SEGMENTS.resolveStyle(SEGMENTS.normalizeLook({}, table), table, True)
	geom = SEGMENTS._geometry(table, base)
	aspect = table.aspect
	for points in geom.values():
		for x, y in points:
			assert -0.001 <= x <= aspect + 0.001 and -0.001 <= y <= 1.001

	def span(points, axis):
		vals = [p[axis] for p in points]
		return max(vals) - min(vals)

	# thickness scales the bar across its axis
	thick = dict(base, thickness=0.20)
	geomThick = SEGMENTS._geometry(table, thick)
	assert span(geomThick['a'], 1) > span(geom['a'], 1) * 1.4
	# gap shortens the bar along its length
	gappy = dict(base, gap=0.15)
	geomGap = SEGMENTS._geometry(table, gappy)
	assert span(geomGap['a'], 0) < span(geom['a'], 0) - 0.08
	# slant shears it: the left and right of a vertical bar move by different amounts
	slanted = dict(base, slant=12)
	geomSlant = SEGMENTS._geometry(table, slanted)
	ys = [p[1] for p in geomSlant['f']]
	xs = [p[0] for p in geomSlant['f']]
	assert span(geomSlant['f'], 0) > span(geom['f'], 0) + 0.015
	assert max(xs) > max(p[0] for p in geom['f'])
	assert min(ys) <= min(p[1] for p in geom['f']) + 0.001


@pytest.mark.parametrize('bad', [
	{'nope': 1}, {'thickness': 0.6}, {'gap': -0.1}, {'glow': 2}, {'slant': 'sideways'},
	{'slant': 90}, {'dp': 'yes'}, {'colon': 1}, {'color': 3},
])
def test_bad_segment_look_settings_are_refused(bad):
	with pytest.raises(RetroError):
		SEGMENTS.normalizeLook(bad)


def test_segment_look_accepts_the_documented_forms():
	table = SEGMENTS.table('7')
	look = SEGMENTS.normalizeLook({'slant': '6deg', 'thickness': 0.14, 'gap': 0.06, 'dp': True,
	                               'colon': True}, table)
	assert look['slant'] == pytest.approx(6.0)
	assert look['thickness'] == pytest.approx(0.14) and look['gap'] == pytest.approx(0.06)
	assert SEGMENTS.normalizeLook({'slant': 6}).get('slant') == 6.0
	assert SEGMENTS.normalizeLook({'slant': '6°'}).get('slant') == 6.0


def test_battery_layout_levels_and_weather_glyphs():
	battery = SEGMENTS.table('battery')
	assert battery.ghostKey == '8'
	counts = {digit: len(battery.glyphs[digit]) for digit in '0123456789'}
	assert counts['0'] < counts['5'] < counts['9']
	assert len(battery.glyphs['%']) >= counts['9']
	weather = SEGMENTS.table('weather')
	for char in 'SCRTNFWMP':
		assert weather.canShow(char)
		assert weather.glyphs[char]
	assert set(weather.glyphs['C']) < set(weather.glyphs['R'])
	assert set(weather.glyphs['S']) & set(weather.glyphs['P'])
	assert set(weather.glyphs['C']) & set(weather.glyphs['P'])


# -- Qt: the item, contact sheet, options, atlas -------------------------------------------------

def test_a_segments_item_loads_its_layout_and_look(dashboard):
	sandbox, retro = _retro(dashboard, None, layout=16, text='HELLO', flaws=0,
	                        look={'slant': '6deg', 'thickness': 0.16, 'gap': 0.06, 'dp': True, 'colon': False})
	try:
		assert retro.kind == 'segments' and retro.layout == '16'
		assert retro._table.id == 'segments/16'
		assert _inked(_paint(retro)) > 400
	finally:
		_done(dashboard, sandbox)


def test_a_segments_item_defaults_to_seven_segment(dashboard):
	sandbox, retro = _retro(dashboard, None, text='123', flaws=0)
	try:
		assert retro.layout is None and retro._table.id == 'segments/7'
		assert _inked(_paint(retro)) > 300
	finally:
		_done(dashboard, sandbox)


@pytest.mark.parametrize('bad', [
	{'layout': 'nope'}, {'look': {'thickness': 0.9}}, {'look': {'slant': 'sideways'}},
	{'look': {'dp': 'yes'}}, {'look': {'colon': 1}},
])
def test_bad_segment_settings_become_error_tiles(dashboard, bad):
	from LevityDash.lib.ui.frontends.PySide.Modules.ErrorTile import ErrorTile
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '20%'})
	item = {'type': 'retro', 'kind': 'segments', 'text': 'OK',
	        'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **bad}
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


def test_a_contact_sheet_renders_every_character_in_every_layout(dashboard):
	for layout in LAYOUTS:
		table = SEGMENTS.table(layout)
		look = SEGMENTS.normalizeLook({'background': 'none', 'glow': 0, 'colon': True}, table)
		for upClose in (True, False):
			style = SEGMENTS.resolveStyle(look, table, upClose)
			flaws = {'ghost': 0.0}
			cellH = 90
			cellW = max(1, int(round(cellH * table.aspect)))
			for char in sorted(table.coverage):
				image = renderPicture(cellW, cellH,
				                      lambda p, r, c=char: SEGMENTS.drawCell(p, r, c, 'lit', style, flaws, table, upClose))
				ink = _alphaPixels(image)
				if char == ' ':
					assert ink == 0, (layout, repr(char), ink)
				else:
					assert ink > 10, (layout, repr(char), ink)
			for key in ('box', 'placeholder'):
				image = renderPicture(cellW, cellH,
				                      lambda p, r, k=key: SEGMENTS.drawCell(p, r, k, 'box' if k == 'box' else 'placeholder',
				                                                            style, flaws, table, upClose))
				assert _alphaPixels(image) > 10, (layout, key)


def test_the_contact_sheet_for_a_layout_is_a_single_image(dashboard):
	# Build one sheet from every glyph in the 16-segment table, as the brief's check asks.
	table = SEGMENTS.table('16')
	chars = sorted(c for c in table.coverage if c != ' ')
	cols, cellH, pad = 8, 80, 8
	cellW = int(round(cellH * table.aspect))
	rows = (len(chars) + cols - 1) // cols
	sheet = QImage(cols * (cellW + pad) + pad, rows * (cellH + pad) + pad, QImage.Format.Format_ARGB32)
	sheet.fill(QColor('#0d0c0b'))
	painter = QPainter(sheet)
	style = SEGMENTS.resolveStyle(SEGMENTS.normalizeLook({'background': 'none', 'glow': 0.2}, table), table, True)
	for i, char in enumerate(chars):
		r, c = divmod(i, cols)
		rect = QRectF(pad + c * (cellW + pad), pad + r * (cellH + pad), cellW, cellH)
		SEGMENTS.drawCell(painter, rect, char, 'lit', style, {'ghost': 0.1}, table, True)
	painter.end()
	assert sheet.width() > 300 and sheet.height() > 100
	assert _inked(sheet, 0xFF0D0C0B) > 500


def test_colon_and_dp_are_look_options(dashboard):
	images = {}
	for colon in (False, True):
		sandbox, retro = _retro(dashboard, None, layout=7, text='12:34', flaws=0, look={'colon': colon})
		try:
			assert retro.look['colon'] is colon
			images[colon] = _paint(retro)
		finally:
			_done(dashboard, sandbox)
	assert _different(images[True], images[False]) > 20
	for dp in (False, True):
		sandbox, retro = _retro(dashboard, None, layout=7, text='1.5', flaws=0, look={'dp': dp})
		try:
			images['dp' + str(dp)] = _paint(retro)
		finally:
			_done(dashboard, sandbox)
	assert _different(images['dpTrue'], images['dpFalse']) > 20


def test_a_clock_board_can_show_colon_and_am_pm(dashboard):
	sandbox, retro = _retro(dashboard, None, layout=16, text='PM 12:34', flaws=0,
	                        look={'colon': True, 'dp': True})
	try:
		mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'normal' and prepared.text == 'PM 12:34'
		assert all(not use.missing for use in prepared.uses)
		assert _inked(_paint(retro)) > 400
	finally:
		_done(dashboard, sandbox)


def test_slant_thickness_and_gap_change_the_picture(dashboard):
	images = {}
	for name, look in (('base', {}), ('slant', {'slant': '6deg'}), ('thick', {'thickness': 0.2}),
	                   ('gap', {'gap': 0.15})):
		sandbox, retro = _retro(dashboard, None, layout=7, text='88', flaws=0, look=look)
		try:
			images[name] = _paint(retro)
		finally:
			_done(dashboard, sandbox)
	for name in ('slant', 'thick', 'gap'):
		assert images[name] != images['base'], name


def test_the_segments_item_saves_layout_and_look(dashboard):
	import yaml
	from LevityDash.lib.stateful import StatefulDumper
	sandbox, retro = _retro(dashboard, None, layout=14, text='AB', flaws=0,
	                        look={'slant': '6deg', 'colon': True})
	try:
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['kind'] == 'segments' and str(saved['layout']) == '14'
		assert saved['look'] == {'slant': '6deg', 'colon': True}
	finally:
		_done(dashboard, sandbox)


def test_segments_use_the_shared_atlas_and_blit(dashboard):
	shared = sharedAtlas()
	shared.clear()
	shared.hits = shared.builds = shared.misses = 0
	sandbox, retro = _retro(dashboard, None, layout=7, text='7', flaws=0, detail='close')
	try:
		first = _paint(retro)
		dashboard.wait_until(lambda: shared.pending == 0 and shared.count > 0, message='atlas did not bake')
		builds, hits = shared.builds, shared.hits
		second = _paint(retro)
		assert shared.builds == builds, 'the second paint rebuilt instead of blitting'
		assert shared.hits > hits
		assert first.size() == second.size()
	finally:
		_done(dashboard, sandbox)
