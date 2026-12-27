"""`switch` with `style: unfold`: a small card that grows into a big one (`unfold.py`)."""
import numpy as np
import pytest
from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide import unfold
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Switch import Switch


@pytest.fixture
def slot(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '10%', 'y': '10%', 'width': '40%', 'height': '60%'})
	yield box
	if box.scene() is not None:
		box.scene().removeItem(box)


def face(name, height, rows):
	well = {'type': 'group', 'name': 'well', 'geometry': {'x': '10%', 'y': '10%', 'width': '80%', 'height': '80%'},
		'border': {'enabled': True, 'weight': 0, 'fill': '#808080'},
		'items': [{'type': 'group', 'name': f'row-{i}', 'geometry': {'x': '10%', 'y': f'{(20 + i * 30) // rows}px', 'width': '30%', 'height': '10px'},
			'border': {'enabled': True, 'weight': 0, 'fill': '#00ff00'}} for i in range(rows)]}
	return {'type': 'group', 'name': name, 'geometry': {'x': 0, 'y': 0, 'width': '100%', 'height': height},
		'border': {'enabled': True, 'weight': 0, 'fill': '#2040c0'}, 'items': [well]}


def make(slot, **settings):
	slot.state = {'items': [{'type': 'switch', 'name': 'week', 'hold': 0, 'style': 'unfold', 'well': 'well', 'items': [face('small', '40%', 1), face('big', '100%', 1)], **settings}]}
	return next(c for c in slot.childItems() if isinstance(c, Switch))


def picture(item):
	rect = item.sceneBoundingRect()
	image = QImage(int(rect.width()), int(rect.height()), QImage.Format.Format_RGB32)
	image.fill(QColor(255, 0, 255))
	painter = QPainter(image)
	item.scene().render(painter, QRectF(image.rect()), rect)
	painter.end()
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)[..., :3].astype(float)


def test_the_easing_ends_where_it_should_and_never_runs_past():
	path = [unfold.ease(i / 100) for i in range(101)]
	assert path[0] == 0 and path[-1] == 1 and path == sorted(path)
	assert unfold.ease(0.5) == pytest.approx(0.5)


def test_it_is_saved_as_written(slot):
	switch = make(slot, anchor='row-0')
	assert (switch.state['style'], switch.state['well'], switch.state['anchor']) == ('unfold', 'well', 'row-0')


def test_a_flip_grows_the_card_and_a_second_one_shrinks_it(slot):
	switch = make(slot)
	small, big = switch.choices
	assert switch.active is small and switch.restingFace is small
	z = switch.zValue()
	before = picture(switch)

	switch.flip()
	turn = switch._turn
	assert isinstance(turn, unfold.Unfold) and switch.active is big
	turn.animation.stop()
	turn.setProgress(0.0)
	assert np.abs(picture(switch) - before).mean() < 2, 'no jump at the start'
	turn.setProgress(1.0)
	end = picture(switch)
	switch._endTurn()
	assert big.isVisible() and not small.isVisible()
	assert np.abs(picture(switch) - end).mean() < 2, 'no jump at the end'

	switch.flip()
	switch._turn.animation.stop()
	switch._endTurn()
	assert switch.active is small and small.isVisible() and switch.zValue() == z
	assert np.abs(picture(switch) - before).mean() < 0.5


def test_midway_the_card_and_the_well_have_no_holes(slot):
	switch = make(slot)
	switch.flip()
	switch._turn.animation.stop()
	height = picture(switch).shape[0]
	for p in (0.3, 0.6, 0.9):
		switch._turn.setProgress(p)
		shot = picture(switch)
		# down a column inside the well and right of the rows: all well grey
		bottom = 0.4 + 0.6 * p
		column = shot[int(height * 0.12):int(height * (bottom - 0.12)), int(shot.shape[1] * 0.8)]
		assert np.abs(column - 128).max() < 6, p


def test_turned_round_midway_it_goes_back_from_where_it_is(slot):
	switch = make(slot)
	switch.flip()
	turn = switch._turn
	turn.animation.stop()
	turn.setProgress(0.4)
	switch.flip()
	assert switch._turn is turn and turn.towards == 0.0 and turn.progress == pytest.approx(0.4)
	assert switch.active is switch.choices[0]


def test_without_a_transition_it_changes_at_once(slot):
	switch = make(slot, transition=0, fade=0)
	switch.flip()
	assert switch._turn is None and switch.active is switch.choices[1]


def test_a_cut_of_half_the_card_still_leaves_a_middle_to_stretch():
	image = QImage(20, 10, QImage.Format.Format_RGBA8888_Premultiplied)
	image.fill(QColor(9, 9, 9))
	out = QImage(20, 30, QImage.Format.Format_RGBA8888_Premultiplied)
	out.fill(0)
	painter = QPainter(out)
	unfold._sliced(painter, unfold.Picture(image, QRect(0, 0, 20, 10)), QRect(0, 0, 20, 10), QRect(0, 0, 20, 30), 8)
	painter.end()
	assert all(out.pixelColor(10, y).alpha() == 255 for y in range(30))
