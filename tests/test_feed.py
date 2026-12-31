"""`preset: feed`: numbered slots 1..rows as aligned rows, with empty, loading, more and cycle."""
import pytest

from LevityDash.lib import feed, presets


def _props(**kwargs):
	return {name: default for name, (default, _) in feed.PROPS.items()} | kwargs


def _expand(**kwargs):
	return presets.expand([{'preset': 'feed', 'props': kwargs}])[0]


def _walk(node):
	if isinstance(node, dict):
		yield node
		for value in node.values():
			yield from _walk(value)
	elif isinstance(node, list):
		for value in node:
			yield from _walk(value)


def _grids(item, prefix='queue'):
	return [node for node in _walk(item) if node.get('type') == 'grid' and str(node.get('when', '')).startswith(f'{prefix}.count')]


def _rows(item, prefix='queue'):
	return [grid for grid in _grids(item, prefix) if '>= ' in grid['when']]


def _more(item, prefix='queue'):
	found = [grid for grid in _grids(item, prefix) if '> ' in grid['when']]
	return found[0] if found else None


def _branches(item):
	"""The three switch branches: loaded, empty, loading."""
	switch = next(node for node in _walk(item) if node.get('type') == 'switch')
	return switch['items']


def _keys(node):
	return [n['key'] for n in _walk(node) if isinstance(n, dict) and 'key' in n]


def test_feed_is_a_built_preset_that_expands_to_a_stack_with_a_switch():
	assert 'feed' in presets.available()
	item = presets.expand([{'preset': 'feed'}])[0]
	assert item['type'] == 'stack' and item['direction'] == 'Vertical'
	switch = item['items'][0]
	assert switch['type'] == 'switch' and len(switch['items']) == 3


def test_rows_expand_from_the_slot_prefix():
	item = feed.build(_props(prefix='queue', rows=3, title='Build queue'))
	rows = _rows(item)
	assert len(rows) == 3
	for n, row in enumerate(rows, start=1):
		assert row['when'] == f'queue.count >= {n} and queue.{n}.title'
		keys = _keys(row)
		assert f'queue.{n}.title' in keys and f'queue.{n}.detail' in keys and f'queue.{n}.time' in keys
		title = next(node for node in _walk(row) if node.get('key') == f'queue.{n}.title')
		assert title['type'] == 'realtime.text' and title['title'] is False
		assert title['display']['unitPosition'] == 'Hidden'


def test_rows_past_the_count_are_hidden_not_blank():
	item = feed.build(_props(prefix='queue', rows=4))
	rows = _rows(item)
	assert [row['when'] for row in rows] == [f'queue.count >= {n} and queue.{n}.title' for n in range(1, 5)]
	assert not any('queue.5' in str(row) for row in rows), 'row 5 is not built at all'


def test_slot_reading_lives_in_one_function(monkeypatch):
	original = feed.slot
	monkeypatch.setattr(feed, 'slot', lambda prefix, n, field: f'{prefix}.items[{n}].{field}')
	item = feed.build(_props(prefix='queue', rows=2))
	keys = _keys(item)
	assert 'queue.items[1].title' in keys and 'queue.items[2].detail' in keys
	assert 'queue.1.title' not in keys
	assert any(node.get('when') == 'queue.items[1].kind' for node in _walk(item) if isinstance(node, dict))
	monkeypatch.setattr(feed, 'slot', original)


def test_a_row_hides_when_its_title_slot_is_cleared_in_the_when_expression():
	item = feed.build(_props(prefix='queue', rows=2))
	for row in _rows(item):
		assert row['when'].endswith('.title'), 'a cleared slot hides its row even if the count lags'


def test_empty_and_never_loaded_are_different_states():
	item = feed.build(_props(prefix='queue', rows=3, empty='Nothing queued'))
	loaded, empty, loading = _branches(item)
	assert loaded['when'] == 'queue.count > 0'
	assert empty['when'] == 'queue.count == 0'
	empty_text = next(node for node in _walk(empty) if node.get('type') == 'text' and node.get('text') == 'Nothing queued')
	assert 'color' in empty_text
	loading_keys = _keys(loading)
	assert loading_keys == ['queue.count'], 'the placeholder shows the missing count reading'
	assert 'when' not in loading, 'the last branch has no when and is the switch default'
	assert not any(node.get('type') == 'text' and node.get('text') == 'Nothing queued' for node in _walk(loading))


def test_hide_when_empty_leaves_the_empty_branch_nothing():
	item = feed.build(_props(prefix='queue', title='Build queue', **{'hide-when-empty': True}))
	_, empty, loading = _branches(item)
	assert empty == {'type': 'group', 'when': 'queue.count == 0', 'items': []}
	assert _keys(loading) == ['queue.count'], 'a never-loaded card still shows its placeholder'


def test_the_card_title_is_a_header_when_set_and_absent_when_null():
	with_title = feed.build(_props(prefix='queue', title='Build queue'))
	assert any(node.get('type') == 'text' and node.get('text') == 'Build queue' for node in _walk(with_title))
	without = feed.build(_props(prefix='queue', title=None))
	assert not any(node.get('type') == 'text' and node.get('text') == 'Build queue' for node in _walk(without))


def test_more_row_shows_how_many_are_hidden():
	item = feed.build(_props(prefix='queue', rows=6, more=True))
	more = _more(item)
	assert more['when'] == 'queue.count > 6'
	value = next(node for node in _walk(more) if node.get('type') == 'realtime.text')
	assert value['key'] == 'queue.count - 6'
	assert value['display']['format'] == '+'
	assert value['display']['unit-string'] == ' more'


def test_more_row_can_be_turned_off():
	item = feed.build(_props(prefix='queue', rows=6, more=False))
	assert _more(item) is None


def test_cycle_pages_with_a_band_only_when_asked():
	plain = feed.build(_props(prefix='queue', rows=6))
	assert not any(node.get('type') == 'band' for node in _walk(plain))
	cycled = feed.build(_props(prefix='queue', rows=6, cycle='8s'))
	band = next(node for node in _walk(cycled) if node.get('type') == 'band')
	assert band['when'] == 'queue.count > 6'
	assert (band['mode'], band['direction'], band['visible'], band['dwell'], band['step']) == ('step', 'up', 6, '8s', 'page')
	assert len([node for node in band['items'] if node.get('type') == 'grid' and '> ' in node.get('when', '')]) == 1
	# The band only runs when the list is longer than one page; a short list uses the stack branch.
	loaded = _branches(cycled)[0]
	inner = next(node for node in _walk(loaded) if node.get('type') == 'switch')
	assert inner['items'][0]['type'] == 'band' and inner['items'][1]['type'] == 'stack'


@pytest.mark.parametrize('time, fmt', [('ago', 'ago'), ('until', 'until'), ('clock', '%-I:%M')])
def test_the_time_column_can_be_relative_or_a_clock(time, fmt):
	item = feed.build(_props(prefix='queue', rows=2, time=time))
	row = _rows(item)[0]
	time_node = next(node for node in _walk(row) if node.get('key') == 'queue.1.time')
	assert time_node['display']['format'] == fmt


def test_time_none_leaves_the_time_column_out():
	item = feed.build(_props(prefix='queue', rows=2, time='none'))
	assert not any(key.endswith('.time') for key in _keys(item))
	assert all(grid['grid']['columns'] == ['3.5%', '1fr'] for grid in _rows(item))


def test_mark_kind_puts_a_dot_only_where_kind_is_set():
	item = feed.build(_props(prefix='queue', rows=2, mark='kind'))
	row = _rows(item)[0]
	dot = next(node for node in _walk(row) if node.get('type') == 'text' and node.get('text') == '•')
	assert dot['when'] == 'queue.1.kind'
	assert row['grid']['columns'] == ['3.5%', '1fr', 'auto']
	no_mark = feed.build(_props(prefix='queue', rows=2, mark='none'))
	assert not any(node.get('type') == 'text' and node.get('text') == '•' for node in _walk(no_mark))
	assert _rows(no_mark)[0]['grid']['columns'] == ['1fr', 'auto']


def test_two_sizes():
	close = feed.build(_props(prefix='queue'))
	assert len(_rows(close)) == 6
	close_row = _rows(close)[0]
	assert close_row['grid']['rows'] == ['1.35fr', '1fr']
	assert not any('matchingGroup' in node for node in _walk(close) if node.get('type') == 'realtime.text')
	room = feed.build(_props(prefix='queue', size='room'))
	assert len(_rows(room)) == 4
	room_row = _rows(room)[0]
	assert room_row['grid']['rows'] == ['1fr'] and room_row['grid']['columns'] == ['3.5%', '1fr']
	assert not any(key.endswith('.detail') or key.endswith('.time') for key in _keys(room))
	title = next(node for node in _walk(room_row) if node.get('key') == 'queue.1.title')
	assert title['display']['valueLabel']['matchingGroup'] == {'group': 'global.title', 'matchAll': True}


def test_room_size_with_more_than_four_rows_is_refused():
	with pytest.raises(ValueError, match='at most 4 rows'):
		feed.build(_props(prefix='queue', size='room', rows=5))


@pytest.mark.parametrize('props, words', [
	({'prefix': 'bad prefix'}, 'prefix'),
	({'rows': 0}, 'rows'),
	({'rows': 21}, 'rows'),
	({'time': 'soon'}, 'time is'),
	({'mark': 'star'}, 'mark is'),
	({'size': 'tiny'}, 'size is'),
	({'more': 'yes'}, 'more must be'),
	({'hide-when-empty': 'yes'}, 'hide-when-empty must be'),
	({'cycle': 'often'}, 'cycle is'),
	({'stale-after': 'soon'}, 'stale-after is'),
	({'empty': 3}, 'empty must be'),
])
def test_a_wrong_feed_is_an_error_that_says_why(props, words):
	with pytest.raises(ValueError, match=words):
		feed.build(_props(**props))


def test_a_bad_instance_does_not_break_the_dashboard():
	item = _expand(prefix='queue', rows=0)
	assert item['type'] == presets.FAILED and 'rows' in item['message']
