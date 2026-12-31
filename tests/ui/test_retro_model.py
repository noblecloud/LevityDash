"""The Qt-free shared retro model: tables, fallback, overflow, layout, flaws and sound."""
import logging
from pathlib import Path

import pytest

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import glyphs
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import (
	GlyphTable, RetroError, loadTable, resolveText, resetMissingLog, tableFiles, dashText, padText,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.model import (
	DEFAULT_FLAWS, cellLayout, cellRandom, effectiveFlaws, flawKey, formatValue, formatWidth,
	parseFlaws, prepare, unitCaption,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.sound import (
	SoundError, SoundSpec, inQuietHours, parseSound, quietMinutes,
)

TABLES = sorted(tableFiles())
BLOCKS = loadTable('blocks')


def _table(**over):
	data = {
		'kind': 'test', 'aspect': 0.5, 'coverage': 'AB-.', 'approximations': {'é': 'E', 'x': 'B'},
		'glyphs': {'A': ['a'], 'B': ['b'], '-': ['m'], '.': ['p'], 'E': ['e'], ' ' : ['s'], 'box': ['o']},
	}
	data.update(over)
	return GlyphTable.fromDict(data, 'test')


def test_every_shipped_table_loads_and_lists_what_it_shows():
	assert TABLES, 'no retro glyph tables in resources/retro'
	for path in TABLES:
		kind = path.relative_to(glyphs.RESOURCES).parts[0].removesuffix('.yaml')
		table = loadTable(kind, path.stem if path.parent != glyphs.RESOURCES else None)
		assert table.glyphs and table.aspect > 0
		assert 0 <= table.gap <= 0.5
		for char in table.coverage:
			use = table.resolveChar(char)
			assert use.status == 'exact' and use.glyph == char, (path, char, use)
		for char, target in table.approximations.items():
			assert table.resolveGlyphKey(target) is not None, (path, char, target)
			use = table.resolveChar(char)
			assert use.status in ('approximated', 'exact'), (path, char, use)


def test_the_fallback_chain_folds_case_then_approximates_then_missing():
	resetMissingLog()
	# lowercase folds to upper where the table is upper only
	assert BLOCKS.resolveChar('é').status == 'approximated' and BLOCKS.resolveChar('é').glyph == 'E'
	assert BLOCKS.resolveChar('h').status == 'folded' and BLOCKS.resolveChar('h').glyph == 'H'
	# approximations: µ -> U, é -> E
	assert BLOCKS.resolveChar('µ').glyph == 'U'
	# a character the table cannot show takes the item's policy
	assert BLOCKS.resolveChar('☃', 'blank').status == 'missing-blank'
	assert BLOCKS.resolveChar('☃', 'blank').glyph is None
	dim = BLOCKS.resolveChar('☃', 'dim')
	assert dim.status == 'missing-dim' and dim.glyph == 'box'
	box = BLOCKS.resolveChar('☃', 'box')
	assert box.status == 'missing-box' and box.glyph == 'box'
	# space and padding
	assert BLOCKS.resolveChar(' ').status == 'exact'


def test_a_missing_glyph_is_logged_once_per_character_and_kind(caplog):
	resetMissingLog()
	with caplog.at_level(logging.INFO, logger=glyphs.log.name):
		for _ in range(5):
			resolveText('☃☃', BLOCKS, 'blank')
	records = [r for r in caplog.records if '☃' in r.getMessage()]
	assert len(records) == 1
	resetMissingLog()
	resolveText('☃', BLOCKS, 'blank')
	assert resolveText('☃', BLOCKS, 'blank')[0].status == 'missing-blank'


def test_a_lower_case_table_does_not_fold_case():
	table = _table(coverage='aAB-.', glyphs={'a': ['a'], 'A': ['A'], 'B': ['B'], '-': ['m'], '.': ['p'], 'box': ['o']},
	               approximations={'x': 'B'})
	assert table.upperOnly is False
	assert table.resolveChar('a').status == 'exact' and table.resolveChar('a').glyph == 'a'
	assert table.resolveChar('b').status == 'missing-blank'


def test_an_approximation_can_name_a_separate_part_glyph():
	# A nixie-like table has no minus character but has a `minus` part glyph it approximates to.
	table = GlyphTable.fromDict({
		'kind': 'test', 'coverage': '07.', 'glyphs': {'0': ['0'], '7': ['7'], '.': ['dot'], 'minus': ['wire'], 'box': ['o']},
		'approximations': {'-': 'minus'},
	}, 'test')
	use = table.resolveChar('-')
	assert use.status == 'approximated' and use.glyph == 'minus'
	# A table with neither a minus nor an approximation for it falls through to `missing:`.
	plain = GlyphTable.fromDict({'kind': 'test', 'glyphs': {'0': ['0'], 'box': ['o']}}, 'test')
	assert plain.resolveChar('-', 'blank').status == 'missing-blank'
	assert plain.resolveChar('-', 'box').status == 'missing-box'


def test_bad_tables_say_why():
	with pytest.raises(RetroError):
		GlyphTable.fromDict({'kind': 'x', 'glyphs': {}}, 'x')
	with pytest.raises(RetroError):
		GlyphTable.fromDict({'kind': 'x', 'glyphs': {'A': ['a']}, 'coverage': 'AB'}, 'x')
	with pytest.raises(RetroError):
		GlyphTable.fromDict({'kind': 'x', 'glyphs': {'A': ['a']}, 'aspect': 0}, 'x')
	with pytest.raises(RetroError):
		GlyphTable.fromDict({'kind': 'x', 'glyphs': {'A': ['a']}, 'approximations': {'é': 'Q'}}, 'x')
	with pytest.raises(RetroError):
		loadTable('no-such-kind')
	with pytest.raises(RetroError):
		loadTable('blocks', 'no-such-layout')


def test_overflow_dashes_shows_a_calculator_dashes_or_ofl():
	# 1234 in three cells: no decimals to drop, the exponent is longer than 3, so dashes.
	p = prepare(1234, None, '{:.0f}', 3, onOverflow='precision', table=BLOCKS)
	assert p.text == '---' and p.overflow == 'dashes'
	assert len(p.uses) == 3
	# A table with no dash and no O/F/L falls back to dashes too, which resolve as missing glyphs.
	tiny = GlyphTable.fromDict({'kind': 't', 'glyphs': {'0': ['0'], 'box': ['o']}}, 't')
	assert dashText(3, tiny) == '---'
	# A table that can show O, F and L and no dash shows OFL instead.
	ofl = GlyphTable.fromDict({'kind': 't', 'glyphs': {'O': ['o'], 'F': ['f'], 'L': ['l'], 'box': ['b']}}, 't')
	assert dashText(4, ofl) == ' OFL'


def test_overflow_precision_drops_decimals_then_uses_an_exponent():
	# 123.45 in three cells: the decimal drops (`123` fits).
	p = prepare(123.45, None, '{:.1f}', 3, onOverflow='precision', table=BLOCKS)
	assert p.text == '123' and p.overflow == 'precision'
	# 123456 in five cells: decimals drop, then the exponent `1e+05` fits.
	p = prepare(123456, None, '{:.1f}', 5, onOverflow='precision', table=BLOCKS)
	assert p.overflow == 'precision' and p.text == '1e+05'
	# A short value is untouched and right aligned.
	p = prepare(72.4, None, '{:.1f}', 5, onOverflow='precision', table=BLOCKS)
	assert p.text == ' 72.4' and p.overflow is None
	assert p.uses[0].glyph == ' ' and p.uses[1].glyph == '7'


def test_overflow_shrink_uses_as_many_cells_as_the_text_needs():
	p = prepare(1234, None, '{:.0f}', 3, onOverflow='shrink', table=BLOCKS)
	assert p.cells == 4 and p.text == '1234' and p.shrunk and p.overflow == 'shrink'
	# A fixed-hardware kind refuses shrink and falls back to dashes.
	refused = prepare(1234, None, '{:.0f}', 3, onOverflow='shrink', table=BLOCKS, shrinkable=False)
	assert refused.text == '---' and not refused.shrunk
	# Fixed text longer than cells follows the same rules.
	text = prepare(None, 'HELLO', None, 3, onOverflow='dashes', table=BLOCKS)
	assert text.text == '---'


def test_alignment_pads_and_crops_to_the_fixed_cells():
	assert padText('AB', 5, 'left') == 'AB   '
	assert padText('AB', 5, 'right') == '   AB'
	assert padText('AB', 5, 'center') == '  AB '
	assert padText('ABCDEF', 4, 'left') == 'ABCD'
	p = prepare(None, 'AB', None, 4, align='left', table=BLOCKS)
	assert p.text == 'AB  ' and p.cells == 4 and len(p.uses) == 4


def test_cells_auto_is_what_the_format_needs():
	assert prepare(None, 'HELLO', None, None, table=BLOCKS).cells == 5
	assert prepare(None, 'A', None, 'auto', table=BLOCKS).cells == 1
	# An explicit width is respected, and a unit added by the measurement still has a place.
	assert prepare(72.4, None, '{:06.1f}', None, table=BLOCKS).cells == 6  # 0072.4 is 6 characters
	assert formatWidth('{:.1f}') is None and formatWidth('{:06.1f}') == 6


def test_measurements_format_with_their_unit_symbol():
	import unitcorn as wu
	hot = wu.temperature.Fahrenheit(72.4)
	pct = wu.Percentage(0.458)
	assert formatValue(hot, '{:.0f}') == '72°'
	assert formatValue(pct, '{:.0f}') == '46%'
	assert formatValue(72.4, '{:.1f}') == '72.4'
	assert formatValue(72.4, '.1f') == '72.4'
	assert formatValue(None) is None
	assert formatValue(42) == '42'


def test_a_measurement_in_cells_fits_its_unit_symbol():
	import unitcorn as wu
	p = prepare(wu.temperature.Fahrenheit(72.4), None, '{:.1f}', 5, table=BLOCKS)
	assert p.text == '72.4°' and p.overflow is None
	assert all(not u.missing for u in p.uses)


def test_cells_layout_letterboxes_the_table_aspect():
	layout = cellLayout((0, 0, 400, 100), 4, aspect=0.6, gap=0.08)
	assert layout.cellHeight == pytest.approx(100)
	assert layout.cellWidth == pytest.approx(60)
	assert layout.gap == pytest.approx(8)
	assert layout.width == pytest.approx(4 * 60 + 3 * 8)
	assert layout.left == pytest.approx((400 - layout.width) / 2)
	assert layout.top == pytest.approx(0)
	# Tall box: the height of the cells follows the width instead.
	tall = cellLayout((0, 0, 200, 400), 4, aspect=0.6, gap=0.08)
	assert tall.height == pytest.approx(200 / (4 * 0.6 + 3 * 0.08))
	assert tall.top == pytest.approx((400 - tall.height) / 2)
	# One cell, no gaps.
	one = cellLayout((0, 0, 100, 100), 1, aspect=0.5, gap=0.2)
	assert one.cellWidth == pytest.approx(50) and one.cellHeight == pytest.approx(100) and one.gap == 0


def test_flaws_scalar_scales_the_defaults_and_a_mapping_sets_named_ones():
	clean = effectiveFlaws(0, upClose=True)
	assert all(v == 0 for v in clean.values())
	half = effectiveFlaws(0.5, upClose=True)
	assert half['ghost'] == pytest.approx(DEFAULT_FLAWS['ghost'] * 0.5)
	assert half['flicker'] == 0
	named = effectiveFlaws({'ghost': 0.6, 'lag': 0.3, 'uneven': 0.4, 'dust': 0}, upClose=True)
	assert named['ghost'] == 0.6 and named['lag'] == 0.3 and named['uneven'] == 0.4 and named['dust'] == 0
	assert named['wear'] == DEFAULT_FLAWS['wear']
	# No dead segments by default, and every flaw is off at the across-the-room size.
	assert effectiveFlaws(None, upClose=True)['dead'] == 0
	room = effectiveFlaws(1, upClose=False)
	assert all(v == 0 for v in room.values())


def test_bad_flaws_are_refused():
	for bad in (-0.1, 1.1, True, 'old', {'ghost': 2}, {'ghost': 'lots'}, {'': 0.3}):
		with pytest.raises(RetroError):
			parseFlaws(bad)
	assert parseFlaws(None, default=0.4) == 0.4
	assert parseFlaws({}, default=0.4) == 0.4
	assert parseFlaws({'ghost': 0.2, 'own-flaw': 0.5}) == {'ghost': 0.2, 'own-flaw': 0.5}


def test_per_cell_randomness_is_seeded_and_stable():
	a = cellRandom('board', 0)
	b = cellRandom('board', 0)
	c = cellRandom('board', 1)
	assert a.random() == b.random()
	assert a.random() != c.random()
	# The same seed from a different item name differs.
	assert cellRandom('other', 0).random() != cellRandom('board', 0).random()


def test_caption_shows_the_unit_up_close_only_when_the_cells_do_not():
	import unitcorn as wu
	hot = wu.temperature.Fahrenheit(72.4)
	assert unitCaption(hot, ' 72.4°', 'auto', True) is None       # already in the cells
	assert unitCaption(hot, '72', 'auto', True) == '°'            # the cells do not carry it
	assert unitCaption(hot, '72', 'auto', False) is None          # across the room, no caption
	assert unitCaption(hot, '72', 'outside', True) == 'outside'
	assert unitCaption(hot, '72', False, True) is None


def test_sound_is_an_option_off_by_default_and_quiet_hours_parse():
	assert parseSound(None) == {} and parseSound({}) == {}
	assert SoundSpec().on is False and SoundSpec().volume == 0.4 and SoundSpec().quietHours == 'night'
	assert parseSound({'on': True, 'volume': 0.6, 'quiet-hours': '22:00-07:00', 'cue': 'click'}) == {
		'on': True, 'volume': 0.6, 'quiet-hours': '22:00-07:00', 'cue': 'click'}
	assert parseSound({'quiet-hours': 'never'}) == {'quiet-hours': 'never'}
	assert quietMinutes('22:00-07:00') == (22 * 60, 7 * 60)
	assert inQuietHours(SoundSpec(quietHours='never'), 23 * 60) is False
	assert inQuietHours(SoundSpec(quietHours='night'), 23 * 60, night=True) is True
	assert inQuietHours(SoundSpec(quietHours='night'), 12 * 60, night=False) is False
	sameDay = SoundSpec(quietHours='14:00-16:00')
	assert inQuietHours(sameDay, 15 * 60) is True and inQuietHours(sameDay, 16 * 60) is False
	overnight = SoundSpec(quietHours='22:00-07:00')
	assert inQuietHours(overnight, 23 * 60) and inQuietHours(overnight, 2 * 60)
	assert not inQuietHours(overnight, 12 * 60)
	for bad in ({'volume': 2}, {'on': 'yes'}, {'cue': 'boom'}, {'quiet-hours': 'sometime'}, {'volume': 0.3, 'extra': 1}):
		with pytest.raises(SoundError):
			parseSound(bad)
