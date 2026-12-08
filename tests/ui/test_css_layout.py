"""`flex:` and `type: grid` on a stack hand its layout to `lib/layout`; a stack without them is untouched."""
import pytest

from tests.conftest import pump
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Stacks import GridStack, Stack, _checkedKeys


@pytest.fixture
def slot(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '50%'})
	yield box
	if box.scene() is not None:
		box.scene().removeItem(box)


def build(dashboard, slot, kind, **state):
	slot.state = {'items': [{'type': kind, 'spacing': '0px', **state}]}
	stack = next(c for c in slot.childItems() if isinstance(c, Stack))
	pump(dashboard.app, 0.3)
	return stack


def rects(stack):
	"""Child scene rects in layout order, as shares of the stack's own rect."""
	whole = stack.sceneBoundingRect()
	return [
		((r.x() - whole.x()) / whole.width(), (r.y() - whole.y()) / whole.height(), r.width() / whole.width(), r.height() / whole.height())
		for r in sorted((c.sceneBoundingRect() for c in stack.childPanels), key=lambda r: (round(r.y()), r.x()))
	]


def test_grow_shares_what_the_fixed_item_leaves(dashboard, slot):
	stack = build(dashboard, slot, 'stack', direction='Horizontal', flex={}, items=[
		{'type': 'group', 'size': '20%'},
		{'type': 'group', 'flex': {'grow': 1}},
		{'type': 'group', 'flex': {'grow': 3}},
	])
	assert [r[2] for r in rects(stack)] == pytest.approx([0.2, 0.2, 0.6], abs=0.01)


def test_shrink_takes_back_in_proportion_to_shrink_times_basis(dashboard, slot):
	stack = build(dashboard, slot, 'stack', direction='Horizontal', items=[
		{'type': 'group', 'flex': {'basis': '80%', 'shrink': 1}},
		{'type': 'group', 'flex': {'basis': '80%', 'shrink': 3}},
	])
	assert [r[2] for r in rects(stack)] == pytest.approx([0.65, 0.35], abs=0.01)


def test_justify_space_between_spreads_fixed_items(dashboard, slot):
	stack = build(dashboard, slot, 'stack', direction='Horizontal', flex={'justify': 'space-between'}, items=[
		{'type': 'group', 'size': '20%'}, {'type': 'group', 'size': '20%'}, {'type': 'group', 'size': '20%'},
	])
	assert [r[0] for r in rects(stack)] == pytest.approx([0.0, 0.4, 0.8], abs=0.01)


def test_order_and_align_items(dashboard, slot):
	stack = build(dashboard, slot, 'stack', direction='Horizontal', flex={'align-items': 'center'}, items=[
		{'type': 'group', 'size': '30%', 'flex': {'cross': '50%'}},
		{'type': 'group', 'size': '30%', 'flex': {'cross': '50%', 'order': -1}},
	])
	found = rects(stack)
	assert [r[0] for r in found] == pytest.approx([0.0, 0.3], abs=0.01)
	assert all(r[1] == pytest.approx(0.25, abs=0.01) and r[3] == pytest.approx(0.5, abs=0.01) for r in found)


def test_a_plain_stack_still_shares_equally(dashboard, slot):
	stack = build(dashboard, slot, 'stack', direction='Horizontal', items=[
		{'type': 'group', 'size': '25%'}, {'type': 'group'}, {'type': 'group'},
	])
	assert [r[2] for r in rects(stack)] == pytest.approx([0.25, 0.375, 0.375], abs=0.01)


def test_grid_places_by_line_and_span(dashboard, slot):
	stack = build(dashboard, slot, 'grid', grid={'columns': ['1fr', '3fr'], 'rows': ['1fr', '1fr']}, items=[
		{'type': 'group', 'grid': {'column': 1, 'row': 1, 'row-span': 2}},
		{'type': 'group', 'grid': {'column': 2, 'row': 1}},
		{'type': 'group', 'grid': {'column': 2, 'row': 2}},
	])
	assert isinstance(stack, GridStack)
	found = rects(stack)
	assert found[0] == pytest.approx((0.0, 0.0, 0.25, 1.0), abs=0.01)
	assert found[1] == pytest.approx((0.25, 0.0, 0.75, 0.5), abs=0.01)
	assert found[2] == pytest.approx((0.25, 0.5, 0.75, 0.5), abs=0.01)


def test_grid_padding_moves_the_items_in_not_only_shrinks_them(dashboard, slot):
	"""An item's own `margin` used the names of the grid's padding, so every item kept the padded size but sat at the
	grid's top-left corner."""
	stack = build(dashboard, slot, 'grid', padding='10%', grid={'columns': ['1fr'], 'rows': ['1fr']}, items=[
		{'type': 'group'},
	])
	(found,) = rects(stack)
	assert found == pytest.approx((0.1, 0.1, 0.8, 0.8), abs=0.01)


def test_unknown_keys_are_an_error_not_silence():
	assert _checkedKeys({'Grow': 1}, {'grow'}, 'flex') == {'grow': 1}
	with pytest.raises(ValueError, match='nope'):
		_checkedKeys({'grow': 1, 'nope': 2}, {'grow'}, 'flex')


def test_flex_stack_draws_dividers_between_items(dashboard, slot):
	stack = build(dashboard, slot, 'stack', direction='Horizontal', flex={'justify': 'flex-start'}, dividers={'enabled': True}, items=[
		{'type': 'group', 'size': '20%'}, {'type': 'group', 'size': '30%'}, {'type': 'group', 'size': '10%'},
	])
	xs = [first.x.value if hasattr(first.x, "value") else float(first.x) for first, _ in stack._dividers]
	assert len(stack._dividers) == 2
	assert [round(x, 2) for x in xs] == pytest.approx([0.2, 0.5], abs=0.01)


def test_grid_stack_draws_dividers_between_tracks(dashboard, slot):
	stack = build(dashboard, slot, 'grid', grid={'columns': ['1fr', '1fr'], 'rows': ['1fr', '1fr']}, dividers={'enabled': True}, items=[
		{'type': 'group'}, {'type': 'group'}, {'type': 'group'}, {'type': 'group'},
	])
	assert len(stack._dividers) == 2  # one between columns, one between rows


def test_basis_auto_sizes_a_value_by_its_format_hint_not_its_value(dashboard, slot):
	items = [
		{'type': 'realtime.text', 'key': 'environment.humidity.humidity', 'flex': {'basis': 'auto'}},
		{'type': 'realtime.text', 'key': 'environment.humidity.humidity', 'flex': {'basis': 'auto'}},
		{'type': 'group', 'flex': {'grow': 1}},
	]
	stack = build(dashboard, slot, 'stack', direction='Horizontal', flex={}, items=items)
	for child in stack.childPanels:
		if hasattr(child, 'display'):
			child.display.valueTextBox.textBox._formatHint = '100%'  # no data in this test, so give it a hint to size against
	stack.setGeometries()
	widths = [r[2] for r in rects(stack)]
	assert widths[0] == pytest.approx(widths[1], abs=0.001)
	assert widths[0] > 0.1  # a hinted value has a width to start from; without one it would start at 0


def test_basis_auto_is_measured_again_when_the_view_settles(dashboard, slot):
	"""At load a value has no font, so `basis: auto` measured 0 and nothing laid the stack out again."""
	items = [
		{'type': 'realtime.text', 'key': 'environment.humidity.humidity', 'flex': {'basis': 'auto'}},
		{'type': 'group', 'flex': {'grow': 1}},
	]
	stack = build(dashboard, slot, 'stack', direction='Horizontal', flex={}, items=items)
	for child in stack.childPanels:
		if hasattr(child, 'display'):
			child.display.valueTextBox.textBox._formatHint = '100%'
	assert stack.cssContentSized
	dashboard.view._refitAllText()
	assert rects(stack)[0][2] > 0.1


def test_a_stack_with_no_content_sized_item_is_not_laid_out_again(dashboard, slot):
	stack = build(dashboard, slot, 'stack', direction='Horizontal', flex={}, items=[{'type': 'group', 'size': '20%'}, {'type': 'group'}])
	assert not stack.cssContentSized


def test_a_moon_with_basis_auto_is_a_square_of_its_cross(dashboard, slot):
	"""A moon is a disc: `basis: auto` makes it as wide as its `cross:` is tall (it used to measure 0 wide and vanish)."""
	stack = build(dashboard, slot, 'stack', direction='Horizontal', flex={'align-items': 'flex-start'}, items=[
		{'type': 'moon', 'glow': False, 'flex': {'basis': 'auto', 'cross': '50%'}},
		{'type': 'group'},
	])
	moon = next(c for c in stack.childPanels if type(c).__name__.endswith('Moon'))
	rect = moon.sceneBoundingRect() if not hasattr(moon, 'rect') else moon.mapRectToScene(moon.rect())
	assert rect.height() == pytest.approx(stack.sceneBoundingRect().height() / 2, rel=0.02)
	assert rect.width() == pytest.approx(rect.height(), rel=0.02)


def test_a_clock_time_with_basis_auto_holds_its_ink(dashboard, slot):
	"""A `fill` clock text sized by `basis: auto` gets the width of its hint's ink, so the next item does not sit on it.

	Before, the stack measured the font's advance over its line height (no axes, tracking or goo), which was
	narrower than the filled digits: the time ran into the am/pm beside it."""
	slot.state = {'items': [{'type': 'clock', 'items': [{
		'type': 'stack', 'direction': 'horizontal', 'spacing': '0px', 'flex': {'justify': 'center'},
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'items': [
			{'format': '%-I:%M', 'format-hint': '10:00', 'alignment': 'Top', 'text-effect': {'style': 'goo', 'spread': 0.04},
			 'flex': {'basis': 'auto', 'grow': 0, 'shrink': 0}},
			{'type': 'group', 'flex': {'basis': '10%', 'grow': 0}},
		]}]}]}
	pump(dashboard.app, 0.5)
	clock = next(c for c in slot.childItems() if type(c).__name__ == 'Clock')
	stack = next(c for c in clock.childItems() if isinstance(c, Stack))
	time = next(c for c in stack.childPanels if hasattr(c, 'textBox'))
	box = time.sceneBoundingRect()
	ink = time.textBox.sceneBoundingRect()
	outset = 0.04 * ink.height()
	assert box.left() - 1 <= ink.left() - outset and ink.right() + outset <= box.right() + 1
	assert box.top() - 1 <= ink.top() - outset and ink.bottom() + outset <= box.bottom() + 1
	# and the pair is centred
	whole = stack.sceneBoundingRect()
	used = sum(c.sceneBoundingRect().width() for c in stack.childPanels)
	assert box.left() - whole.left() == pytest.approx((whole.width() - used) / 2, abs=2)


def test_align_to_ink_top_puts_a_moon_on_the_digits_top_across_containers(dashboard, slot):
	"""`align-to: {to: time, y: ink-top}` lines the moon's top up with the drawn top of the time (letters plus the goo's
	reach), though the moon sits in a column of the stack and the time beside it, not in the same group."""
	slot.state = {'items': [{'type': 'clock', 'items': [{
		'type': 'stack', 'direction': 'horizontal', 'spacing': '0px', 'flex': {'justify': 'center'},
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'items': [
			{'format': '%-I:%M', 'name': 'time', 'format-hint': '10:00', 'alignment': 'Top',
			 'text-effect': {'style': 'goo', 'spread': 0.04}, 'flex': {'basis': 'auto', 'grow': 0, 'shrink': 0}},
			{'type': 'stack', 'direction': 'vertical', 'flex': {'basis': '15%', 'grow': 0}, 'items': [
				{'type': 'moon', 'glow': False, 'flex': {'basis': 'auto', 'cross': '60%'}, 'align-to': {'to': 'time', 'y': 'ink-top'}},
				{'type': 'group'},
			]},
		]}]}]}
	pump(dashboard.app, 0.5)
	moon = next(i for i in slot.scene().items() if type(i).__name__.endswith('Moon') and i.topLevelItem() is slot.topLevelItem())
	named = [i for i in slot.scene().items() if getattr(i, 'stateName', None) == 'time']
	time = next(i for i in named if i.inkSceneRect() is not None)
	assert moon.mapRectToScene(moon.rect()).top() == pytest.approx(time.inkSceneRect().top(), abs=0.5)


def test_a_clock_time_in_a_flex_row_resizes_when_it_loses_a_digit(dashboard, slot):
	"""12:59 to 1:00 drops a digit: the minute tick shares the row again, so the time's box shrinks with it and the
	items beside it close up (on the display the moon and pm stayed where 12:52 would have ended)."""
	from datetime import datetime
	slot.state = {'items': [{'type': 'clock', 'items': [{
		'type': 'stack', 'direction': 'horizontal', 'spacing': '0px', 'flex': {'justify': 'center'},
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '10%'},
		'items': [
			{'format': '%-I:%M', 'alignment': 'Top', 'flex': {'basis': 'auto', 'grow': 0, 'shrink': 1}},
			{'type': 'group', 'flex': {'basis': '10%', 'grow': 0}},
		]}]}]}
	pump(dashboard.app, 0.5)
	clock = next(c for c in slot.childItems() if type(c).__name__ == 'Clock')
	stack = next(c for c in clock.childItems() if isinstance(c, Stack))
	time = next(c for c in stack.childPanels if hasattr(c, 'textBox'))
	now = datetime.now()
	toTen = (10 - now.hour % 12) % 12  # hours until the hour hand shows two digits
	toOne = (1 - now.hour % 12) % 12
	time.offset = toTen
	time.setTime()
	pump(dashboard.app, 0.2)
	wide = time.sceneBoundingRect().width()
	time.offset = toOne
	time.setTime()
	pump(dashboard.app, 0.2)
	assert time.sceneBoundingRect().width() < wide * 0.9
