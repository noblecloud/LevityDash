"""`preset: countdown`: until() steps, states, two sizes, beam, sticky and stale."""
from datetime import datetime, timedelta, timezone

import pytest

from LevityDash.lib import countdown, presets
from LevityDash.lib.plugins.expressions import Expression, Missing

NOW = datetime(2026, 10, 7, 15, 40, tzinfo=timezone(timedelta(hours=-4)))
# A fixed instant five hours ahead of NOW, written as local wall-clock text.
TARGET_TIME = '2026-10-07T20:40:00'
TARGET_EXPR = f"'{TARGET_TIME}'"


def _props(**kwargs):
	return {name: default for name, (default, _) in countdown.PROPS.items()} | kwargs


def _build(**kwargs):
	return countdown.build({**_props(), **kwargs})


def _expand(**kwargs):
	return presets.expand([{'preset': 'countdown', 'props': kwargs}])[0]


def _walk(node):
	if isinstance(node, dict):
		yield node
		for value in node.values():
			yield from _walk(value)
	elif isinstance(node, list):
		for value in node:
			yield from _walk(value)


def _switch(item):
	return next(node for node in _walk(item) if node.get('type') == 'switch' and isinstance(node.get('items'), list))


def _branches(item):
	return _switch(item)['items']


def _counting(item):
	return _branches(item)[0]


def _finished(item):
	return _branches(item)[1]


def _values(item):
	"""The countdown value items: the base and one per escalation step."""
	return [node for node in _counting(item)['items']
	        if node.get('type') == 'realtime.text' and str(node.get('key', '')).startswith('until(')]


def _condition(node):
	return node['when']


class _Resolver:
	def __init__(self, current=None):
		self._current = current or {}

	def current(self, key):
		return self._current.get(str(key))


def _holds(condition, now):
	"""A `when:` condition at `now`: Missing counts as false."""
	result = Expression.parse(condition).evaluate(_Resolver(), now)
	return result is not Missing and bool(result)


def test_countdown_is_a_built_preset_with_a_title_and_three_switch_states():
	assert 'countdown' in presets.available()
	item = presets.expand([{'preset': 'countdown', 'props': {'title': 'Parcel arrives', 'target': 'parcel.eta'}}])[0]
	assert item['type'] == 'stack' and item['direction'] == 'Vertical'
	title = next(node for node in _walk(item) if node.get('type') == 'text' and node.get('text') == 'Parcel arrives')
	assert title['alignment'] == 'CenterLeft'
	branches = _branches(item)
	assert len(branches) == 3, 'counting, done and the default empty branch'
	assert branches[0]['when'].startswith('until(parcel.eta) > 0')
	assert branches[1]['when'] == 'until(parcel.eta) <= 0'
	assert 'when' not in branches[2], 'the last branch is the switch default'


def test_a_key_target_reads_until_and_since_and_binds_the_clock_time():
	item = _build(target='parcel.eta', title=None)
	keys = [node['key'] for node in _walk(item) if isinstance(node, dict) and 'key' in node]
	assert 'until(parcel.eta)' in keys and 'parcel.eta' in keys
	assert item['when'] == 'until(parcel.eta) > 0 or (until(parcel.eta) <= 0 and since(parcel.eta) < 5m)'
	clock = next(node for node in _walk(item) if node.get('type') == 'realtime.text' and node.get('key') == 'parcel.eta')
	assert clock['display']['format'] == '%-I:%M %p'
	at = next(node for node in _walk(item) if node.get('type') == 'text' and node.get('text') == 'at')
	assert at['color'] == '$muted'
	# No header when title is null.
	assert not any(node.get('type') == 'text' and node.get('size') == '0.55cm' for node in _walk(item))


def test_a_fixed_iso_time_and_a_datetime_are_quoted_literals_with_a_static_clock():
	item = _build(target='2027-01-09T12:00')
	assert _values(item)[0]['key'] == "until('2027-01-09T12:00')"
	assert _finished(item)['when'] == "until('2027-01-09T12:00') <= 0"
	clock = next(node for node in _walk(item) if node.get('type') == 'text' and node.get('text') == 'at 12:00 pm')
	assert not any('reading_age' in str(node) for node in _walk(item))
	as_datetime = _build(target=datetime(2027, 1, 9, 12, 0))
	assert _values(as_datetime)[0]['key'] == "until('2027-01-09T12:00:00')"


def test_a_recurring_rule_target_is_passed_through_to_next():
	item = _build(target='next(Fri 18:00)')
	assert _values(item)[0]['key'] == 'until(next(Fri 18:00))'
	assert item['when'].startswith('until(next(Fri 18:00)) > 0')
	clock = next(node for node in _walk(item) if node.get('type') == 'text' and node.get('text') == 'at Fri 18:00')
	assert clock['color'] == '$muted'


def test_a_null_or_missing_target_hides_the_card():
	assert _build(target=None) == {'type': 'group', 'when': False, 'items': []}
	item = _build(target='absent.target')
	assert _holds(item['when'], NOW) is False


def test_passed_target_shows_done_for_hold_then_hides():
	item = _build(target=TARGET_TIME, done={'text': 'Now', 'hold': '5m'})
	target = NOW + timedelta(hours=5)
	assert _holds(item['when'], target - timedelta(seconds=1)) is True
	assert _holds(item['when'], target) is True, 'at the moment it arrives the done text shows'
	assert _holds(item['when'], target + timedelta(minutes=4, seconds=59)) is True
	assert _holds(item['when'], target + timedelta(minutes=5)) is False
	done = next(node for node in _walk(_finished(item)) if node.get('type') == 'text')
	assert done['text'] == 'Now' and done['color'] == '$muted'


def test_done_null_hides_as_soon_as_the_target_passes():
	item = _build(target=TARGET_TIME, done=None)
	assert item['when'] == f'until({TARGET_EXPR}) > 0'
	assert _finished(item) == {'type': 'group', 'when': False, 'items': []}


def test_escalation_steps_partition_the_remaining_time_at_exact_boundaries():
	item = _build(target=TARGET_TIME, escalate=[
		{'under': '2d', 'color': '$text'},
		{'under': '3h', 'color': '$warn'},
		{'under': '10m', 'color': '$bad', 'size': '92%', 'weight': 'ExtraBold'},
	])
	values = _values(item)
	assert len(values) == 4, 'a base plus one item per step'
	assert _condition(values[0]) == f'until({TARGET_EXPR}) > 0 and until({TARGET_EXPR}) >= 2d'
	assert _condition(values[1]) == f'until({TARGET_EXPR}) > 0 and until({TARGET_EXPR}) < 10m'
	assert _condition(values[2]) == f'until({TARGET_EXPR}) > 0 and until({TARGET_EXPR}) < 3h and until({TARGET_EXPR}) >= 10m'
	assert _condition(values[3]) == f'until({TARGET_EXPR}) > 0 and until({TARGET_EXPR}) < 2d and until({TARGET_EXPR}) >= 3h'

	target = NOW + timedelta(hours=5)
	cases = [
		(target - timedelta(days=1), 'color', '$text'),
		(target - timedelta(hours=3), 'color', '$text'),            # at 3h the 3h step has not started
		(target - timedelta(hours=3, seconds=-1), 'color', '$warn'),
		(target - timedelta(minutes=10), 'color', '$warn'),          # at 10m the 10m step has not started
		(target - timedelta(minutes=10, seconds=-1), 'color', '$bad'),
		(target - timedelta(seconds=9), 'color', '$bad'),
	]
	for moment, field, expected in cases:
		visible = [node for node in values if _holds(_condition(node), moment)]
		assert len(visible) == 1, f'one value at {moment}'
		assert visible[0]['display']['valueLabel'][field] == expected, f'{moment}'
	assert values[1]['display']['valueLabel']['text-height'] == '92%'
	assert values[1]['display']['valueLabel']['weight'] == 'ExtraBold'


def test_beam_and_sticky_are_root_properties_following_the_urgent_step():
	item = _build(target=TARGET_TIME)
	urgent = f'until({TARGET_EXPR}) > 0 and until({TARGET_EXPR}) < 10m'
	assert item['beam'] == {'active': f'({urgent})'}
	assert item['sticky'] == f'({urgent})'
	target = NOW + timedelta(hours=5)
	# The sticky card pins for the last ten minutes only, and lets go once the target passes.
	assert _holds(item['sticky'], target - timedelta(minutes=11)) is False
	assert _holds(item['sticky'], target - timedelta(minutes=9)) is True
	assert _holds(item['sticky'], target + timedelta(minutes=1)) is False
	assert _holds(item['beam']['active'], target - timedelta(seconds=9)) is True


def test_beam_settings_can_come_from_a_step_and_no_step_means_no_beam():
	item = _build(target=TARGET_TIME, escalate=[
		{'under': '3h', 'beam': {'size': 'pulse-inner', 'variant': 'sunset'}},
	])
	condition = f'(until({TARGET_EXPR}) > 0 and until({TARGET_EXPR}) < 3h)'
	assert item['beam'] == {'size': 'pulse-inner', 'variant': 'sunset', 'active': condition}
	assert 'sticky' not in item
	plain = _build(target=TARGET_TIME, escalate=[{'under': '2d', 'color': '$warn'}])
	assert 'beam' not in plain and 'sticky' not in plain


def test_beam_and_sticky_ignore_the_earlier_steps():
	item = _build(target=TARGET_TIME, escalate=[
		{'under': '10m', 'color': '$bad', 'sticky': True},
		{'under': '3h', 'color': '$warn', 'beam': True},
	])
	assert item['beam']['active'] == f'(until({TARGET_EXPR}) > 0 and until({TARGET_EXPR}) < 3h and until({TARGET_EXPR}) >= 10m)'
	assert item['sticky'] == f'(until({TARGET_EXPR}) > 0 and until({TARGET_EXPR}) < 10m)'


def test_close_size_shows_the_clock_and_room_size_is_one_unit_big():
	close = _build(target='parcel.eta', size='close')
	assert {v['display']['format'] for v in _values(close)} == {'escalate'}
	assert any(node.get('key') == 'parcel.eta' for node in _walk(close))
	assert any(node.get('type') == 'text' and node.get('text') == 'at' for node in _walk(close))
	assert _values(close)[0]['display']['valueLabel']['text-height'] == '80%'
	assert _values(close)[0]['geometry']['height'] == '64%'

	room = _build(target='parcel.eta', size='room')
	assert {v['display']['format'] for v in _values(room)} == {'escalate-short'}
	assert not any(node.get('key') == 'parcel.eta' for node in _walk(room)), 'no clock line across the room'
	assert not any(node.get('type') == 'text' and node.get('text') == 'at' for node in _walk(room))
	assert _values(room)[0]['display']['valueLabel']['text-height'] == '86%'
	assert _values(room)[0]['geometry']['height'] == '88%'


def test_stale_target_keeps_counting_with_an_unconfirmed_note():
	item = _build(target='parcel.eta')
	note = next(node for node in _walk(item) if node.get('type') == 'text' and node.get('text') == '(unconfirmed)')
	assert note['when'] == 'reading_age(parcel.eta) >= 15m'
	assert note['color'] == '$muted'
	changed = _build(target='parcel.eta', **{'stale-after': '2m', 'stale-text': 'last known'})
	note = next(node for node in _walk(changed) if node.get('type') == 'text' and node.get('text') == 'last known')
	assert note['when'] == 'reading_age(parcel.eta) >= 2m'
	without = _build(target='parcel.eta', **{'stale-after': None})
	assert not any('reading_age' in str(node) for node in _walk(without))
	iso = _build(target=TARGET_TIME)
	assert not any('reading_age' in str(node) for node in _walk(iso)), 'a fixed time has no source to be stale'


def test_room_size_also_marks_a_stale_target():
	item = _build(target='parcel.eta', size='room')
	note = next(node for node in _walk(item) if node.get('type') == 'text' and node.get('text') == '(unconfirmed)')
	assert note['when'] == 'reading_age(parcel.eta) >= 15m'
	assert note['alignment'] == 'Center'


@pytest.mark.parametrize('props, message', [
	({'target': 'not a key or time'}, 'target'),
	({'escalate': 'soon'}, 'escalate'),
	({'escalate': [{'under': '3h', 'glow': True}]}, 'unknown setting'),
	({'escalate': [{'color': '$warn'}]}, 'no under'),
	({'escalate': [{'under': '3h'}, {'under': '180m'}]}, 'repeats under'),
	({'escalate': [{'under': '0m'}]}, 'more than zero'),
	({'escalate': [{'under': '3h', 'sticky': 'yes'}]}, 'sticky'),
	({'escalate': [{'under': '3h', 'beam': 'bright'}]}, 'beam'),
	({'size': 'tiny'}, 'size'),
	({'done': 'now'}, 'done'),
	({'done': {'text': 'Now', 'hold': 'soon'}}, 'hold'),
])
def test_bad_properties_are_refused_with_a_clear_message(props, message):
	with pytest.raises(ValueError, match=message):
		_build(**props)


def test_a_preset_instance_with_bad_props_becomes_an_error_tile():
	item = presets.expand([{'preset': 'countdown', 'props': {'size': 'huge'}}])[0]
	assert item['type'] == presets.FAILED and 'size' in item['message']
