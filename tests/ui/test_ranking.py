"""The `sorted-stack` container and the `ranking` preset on screen: order, ties, limit, Others, stale, scale and motion."""
import pytest

from tests.conftest import pump
from LevityDash.lib import presets, valuesource
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.SortedStack import SortedStack, STALE_OPACITY


class _Source:
	def __init__(self, value=None):
		self.value = value
		self.listeners = []

	def get(self):
		return self.value

	def subscribe(self, callback):
		self.listeners.append(callback)
		if self.value is not None:
			callback(self.value)
		return lambda: self.listeners.remove(callback) if callback in self.listeners else None

	def release(self):
		pass

	def publish(self, value):
		self.value = value
		for callback in list(self.listeners):
			callback(value)


class _World:
	def __init__(self, **values):
		self.sources = {key: _Source(value) for key, value in values.items()}
		valuesource.installStandIn(lambda text, label='', effect='': self.sources.setdefault(str(text), _Source()))

	def publish(self, **values):
		for key, value in values.items():
			self.sources.setdefault(key, _Source()).publish(value)

	def close(self):
		valuesource.installStandIn(None)


@pytest.fixture
def world():
	w = _World()
	yield w
	w.close()


@pytest.fixture
def sandbox(dashboard, world):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '60%'})
	yield box
	for item in list(box.childPanels):
		item.delete()
	if box.scene() is not None:
		box.scene().removeItem(box)
	world.close()


def _mount(dashboard, sandbox, state):
	sandbox.state = {'items': [state]}
	dashboard.app.processEvents()
	stack = next(c for c in sandbox.childPanels if isinstance(c, SortedStack))
	return stack


def _rows(keys, **stack):
	return {
		'type': 'sorted-stack', 'name': 's', 'transition': 0, 'stale-after': None, **stack,
		'items': [{'type': 'group', 'name': key, 'sort-key': key} for key in keys],
	}


def _order(stack):
	return [getattr(child, 'stateName', None) for child in stack.displayed]


def _publish(world, dashboard, **values):
	world.publish(**values)
	dashboard.app.processEvents()


def test_sorted_desc_ties_stable_and_missing_last(dashboard, sandbox, world):
	world.publish(**{'k.a': 5, 'k.b': 5, 'k.c': 3})
	stack = _mount(dashboard, sandbox, _rows(['k.a', 'k.b', 'k.c']))
	assert _order(stack) == ['k.a', 'k.b', 'k.c']  # first sort keeps the file order within a tie
	_publish(world, dashboard, **{'k.a': 4, 'k.b': 5})
	assert _order(stack) == ['k.b', 'k.a', 'k.c']  # ties keep the order they had before
	_publish(world, dashboard, **{'k.c': None})
	assert _order(stack) == ['k.b', 'k.a', 'k.c']  # a key with no value sorts last
	_publish(world, dashboard, **{'k.c': 9})
	assert _order(stack)[0] == 'k.c'


def test_ascending_order(dashboard, sandbox, world):
	world.publish(**{'k.a': 5, 'k.b': 2, 'k.c': 4})
	stack = _mount(dashboard, sandbox, _rows(['k.a', 'k.b', 'k.c'], order='asc'))
	assert _order(stack) == ['k.b', 'k.c', 'k.a']


def test_only_limit_rows_are_drawn(dashboard, sandbox, world):
	values = {f'slot.{n}.cpu': 100 - n for n in range(1, 31)}
	values.update({f'slot.{n}.name': f'job {n}' for n in range(1, 31)})
	world.publish(**values)
	item = presets.expand([{'preset': 'ranking', 'props': {'prefix': 'slot', 'slots': 30, 'limit': 5, 'other': False, 'change': False}}])[0]
	# A bare sandbox does not run the dashboard loader's theme-token pass; the padding token is covered by the board render.
	item['padding'] = 0
	sandbox.state = {'items': [item]}
	dashboard.app.processEvents()
	stack = next(c for c in sandbox.childPanels if isinstance(c, SortedStack))
	assert len(stack.displayed) == 5
	assert getattr(stack.displayed[0], 'sortKey', None) == 'slot.1.cpu'


def test_limit_and_others_sum_the_folded_rows(dashboard, sandbox, world):
	world.publish(**{'k.a': 10, 'k.b': 4, 'k.c': 2, 'k.d': 1})
	state = _rows(['k.a', 'k.b', 'k.c', 'k.d'], limit=2)
	other = {'type': 'group', 'name': 'other', 'sort-other': True, 'items': [
		{'type': 'realtime.text', 'key': 'k.c', 'title': False},
		{'type': 'realtime.bar', 'key': 'k.c', 'title': False},
	]}
	state['items'].append(other)
	stack = _mount(dashboard, sandbox, state)
	assert _order(stack) == ['k.a', 'k.b', 'other']
	assert stack._othersApplied[stack._order[-1]] == '(k.c) + (k.d)'
	_publish(world, dashboard, **{'k.c': None})
	assert stack._othersApplied[stack._order[-1]] == '(k.d)'
	# with nothing folded out the Others row is not drawn
	stack.limit = 10
	dashboard.app.processEvents()
	pump(dashboard.app, 0.1)
	assert 'other' not in _order(stack)


def test_shared_scale_uses_the_largest_selected_reading(dashboard, sandbox, world):
	world.publish(**{'k.a': 10, 'k.b': 4, 'k.c': 2})
	state = _rows(['k.a', 'k.b', 'k.c'], scale='shared', limit=2)
	for row in state['items']:
		row['items'] = [{'type': 'realtime.bar', 'key': row['sort-key'], 'title': False}]
	stack = _mount(dashboard, sandbox, state)
	for name in ('k.a', 'k.b'):
		row = next(c for c in stack._order if getattr(c, 'stateName', None) == name)
		bar = next(iter(stack._bars(row)))
		assert float(bar.range.max) == pytest.approx(10.0)


def test_stale_dims_and_never_resorts_on_frozen_numbers(dashboard, sandbox, world):
	world.publish(**{'k.a': 5, 'k.b': 3})
	stack = _mount(dashboard, sandbox, _rows(['k.a', 'k.b'], **{'stale-after': '0.15s'}))
	assert _order(stack) == ['k.a', 'k.b']
	pump(dashboard.app, 0.4)
	assert stack.stale and stack.opacity() == pytest.approx(STALE_OPACITY)
	# values move underneath a stale list: the frozen order is kept
	stack._entries[stack._order[0]]['value'] = 1
	stack._entries[stack._order[1]]['value'] = 9
	stack._refresh()
	assert _order(stack) == ['k.a', 'k.b']
	_publish(world, dashboard, **{'k.b': 10})
	assert not stack.stale and stack.opacity() == pytest.approx(1.0)
	assert _order(stack) == ['k.b', 'k.a']


def test_none_present_hides_the_stack(dashboard, sandbox, world):
	state = _rows(['k.a', 'k.b'])
	for row in state['items']:
		row['when'] = row['sort-key']
	stack = _mount(dashboard, sandbox, state)
	assert not stack.isVisible()
	_publish(world, dashboard, **{'k.a': 2})
	pump(dashboard.app, 0.1)
	assert stack.isVisible()
	assert _order(stack) == ['k.a']


def test_reorder_glides_existing_rows_without_remaking_them(dashboard, sandbox, world):
	world.publish(**{'k.a': 5, 'k.b': 3, 'k.c': 1})
	stack = _mount(dashboard, sandbox, _rows(['k.a', 'k.b', 'k.c'], transition='250ms'))
	pump(dashboard.app, 0.1)
	rows = list(stack.displayed)
	assert _order(stack) == ['k.a', 'k.b', 'k.c']
	world.publish(**{'k.a': 0.5})
	dashboard.app.processEvents()
	pump(dashboard.app, 0.05)
	assert set(stack.displayed) == set(rows), 'rows are moved, never rebuilt or duplicated'
	assert stack._animations, 'a rank change glides the moved rows'
	mid = {row: row.transform().dy() for row in rows}
	assert any(abs(dy) > 1 for dy in mid.values())
	pump(dashboard.app, 0.5)
	assert not stack._animations
	assert _order(stack) == ['k.b', 'k.c', 'k.a']
	# no two row boxes share a slot once settled
	rects = [row.sceneBoundingRect() for row in stack.displayed]
	assert len({(round(r.top(), 1), round(r.bottom(), 1)) for r in rects}) == 3
	assert all(row.transform().dy() == 0 for row in rows)


def test_too_many_children_only_limit_drawn(dashboard, sandbox, world):
	world.publish(**{f'k.{n}': n for n in range(1, 9)})
	stack = _mount(dashboard, sandbox, _rows([f'k.{n}' for n in range(1, 9)], limit=3))
	assert len(stack.displayed) == 3
	hidden = [c for c in stack._order if c not in stack._drawn]
	assert len(hidden) == 5 and all(not c.isVisible() for c in hidden)
