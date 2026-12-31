"""The `ranking` preset and the expression helper its change ticks rely on."""
from datetime import datetime, timezone

import pytest

from LevityDash.lib import presets, ranking
from LevityDash.lib.plugins.expressions import Expression


def _props(**kwargs):
	return {name: default for name, (default, _) in ranking.PROPS.items()} | kwargs


def _expand(**kwargs):
	return presets.expand([{'preset': 'ranking', 'props': kwargs}])[0]


def _build(**kwargs):
	return ranking.build(_props(**kwargs))


def _walk(item):
	yield item
	for child in item.get('items', []):
		yield from _walk(child)


def test_ranking_is_a_shipped_preset():
	assert 'ranking' in presets.available()
	item = _expand(rows=[{'label': 'A', 'key': 'a'}], change=False)
	assert item['type'] == 'sorted-stack'
	assert item['order'] == 'desc' and item['limit'] == 5 and item['scale'] == 'shared'


def test_fixed_rows_sort_by_their_keys_and_carry_a_bar():
	item = _build(rows=[{'label': 'A', 'key': 'a.w'}, {'label': 'B', 'key': 'b.w'}], change=False)
	rows = item['items']
	assert [row['sort-key'] for row in rows] == ['a.w', 'b.w']
	bars = [i for i in _walk(rows[0]) if i['type'] == 'realtime.bar']
	assert [bar['key'] for bar in bars] == ['a.w']
	values = [i for i in _walk(rows[0]) if i['type'] == 'realtime.text']
	assert [value['key'] for value in values] == ['a.w']


def test_close_rows_have_a_change_reading_and_a_tick():
	item = _build(rows=[{'label': 'A', 'key': 'a.w'}], change=True)
	items = list(_walk(item))
	changes = [i for i in items if i.get('key') == '(a.w) - at(a.w, -1m)']
	assert len(changes) == 1
	tick = next(i for i in items if i.get('text') == '▲')
	assert tick['opacity']['of'] == 'sign((a.w) - at(a.w, -1m))'


def test_room_size_is_label_and_bar_only():
	item = _build(rows=[{'label': 'A', 'key': 'a.w'}], size='room')
	types = {i['type'] for i in _walk(item)}
	assert 'realtime.bar' in types
	assert not any(i.get('key') == 'a.w' for i in _walk(item) if i['type'] == 'realtime.text')
	assert item['limit'] == 3


def test_other_folds_the_rows_past_limit():
	item = _build(
		limit=2, other=True, change=False,
		rows=[{'label': 'A', 'key': 'a'}, {'label': 'B', 'key': 'b'}, {'label': 'C', 'key': 'c'}, {'label': 'D', 'key': 'd'}],
	)
	assert len(item['items']) == 5
	other = item['items'][-1]
	assert other['sort-other'] is True and 'sort-key' not in other
	label = next(i for i in _walk(other) if i['type'] == 'text')
	assert label['text'] == 'Others'
	values = [i['key'] for i in _walk(other) if i['type'] == 'realtime.text']
	assert values == ['(c) + (d)']


def test_prefix_reads_numbered_slots_through_the_slot_reader(monkeypatch):
	monkeypatch.setattr(ranking, 'slot', lambda prefix, n, field: f'{prefix}/x{n}.{field}')
	item = _build(prefix='jobs', slots=3, limit=2, change=False)
	rows = item['items']
	assert len(rows) == 3  # two ranked rows and the folded total
	assert [row['sort-key'] for row in rows[:2]] == ['jobs/x1.cpu', 'jobs/x2.cpu']
	labels = [next(i for i in _walk(row) if i['type'] == 'realtime.text' and i['key'].endswith('.name'))['key'] for row in rows[:2]]
	assert labels == ['jobs/x1.name', 'jobs/x2.name']


def test_scale_fixed_sets_the_range_and_each_leaves_bars_alone():
	fixed = _build(rows=[{'label': 'A', 'key': 'a'}], scale='fixed', min=2, max=9, change=False)
	bar = next(i for i in _walk(fixed) if i['type'] == 'realtime.bar')
	assert bar['display']['range'] == {'min': 2, 'max': 9}
	each = _build(rows=[{'label': 'A', 'key': 'a'}], scale='each', change=False)
	bar = next(i for i in _walk(each) if i['type'] == 'realtime.bar')
	assert 'range' not in bar['display']


def test_title_wraps_the_stack_and_null_keeps_it_plain():
	item = _build(title='Power now', rows=[{'label': 'A', 'key': 'a'}], change=False)
	assert item['type'] == 'stack'
	body = item['items'][1]
	assert body['type'] == 'sorted-stack' and body['flex'] == {'grow': 1}


@pytest.mark.parametrize('props, message', [
	({'rows': [{'label': 'A', 'key': 'a'}], 'prefix': 'jobs'}, 'not both'),
	({'prefix': 'jobs', 'slots': 0}, 'slots'),
	({'prefix': 'jobs', 'limit': 0}, 'limit'),
	({'rows': [{'label': 'A', 'key': 'a'}], 'order': 'up'}, 'order'),
	({'rows': [{'label': 'A', 'key': 'a'}], 'scale': 'linear'}, 'scale'),
	({'rows': [{'label': 'A', 'key': 'a'}], 'min': 4, 'max': 2}, 'min'),
	({'rows': [{'label': 'A', 'key': 'a'}], 'changeWindow': 'soon'}, 'changeWindow'),
	({'rows': [{'label': 'A', 'key': 'a'}], 'transition': 'fast'}, 'transition'),
])
def test_props_reject_bad_values(props, message):
	with pytest.raises(ValueError, match=message):
		_build(**props)


def test_a_bad_instance_does_not_break_the_dashboard():
	item = _expand(rows=0)
	assert item['type'] == presets.FAILED and 'rows' in item['message']


class _NumberResolver:
	def current(self, key):
		return getattr(self, 'value', 0)

	def series(self, key, start, end):
		return None

	def at(self, key, when):
		return None

	def members(self, placed):
		return []


@pytest.mark.parametrize('value, expected', [(-4.0, -1.0), (0.0, 0.0), (12.0, 1.0)])
def test_sign_expression(value, expected):
	resolver = _NumberResolver()
	resolver.value = value
	assert Expression.parse('sign(a.x)').evaluate(resolver, datetime.now(timezone.utc)) == expected
