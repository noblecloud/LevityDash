"""`type: slab-wall`: it builds, draws one picture only when its light changed, turns for `angled`, and saves its settings."""
from datetime import datetime

import pytest
import yaml
from PySide6.QtCore import QPointF
from PySide6.QtGui import QTransform

from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.wall import SlabPanel, SlabWall

FULL = {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}


@pytest.fixture
def box(dashboard):
	panel = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '50%'})
	yield panel
	for child in list(panel.childItems()):
		if isinstance(child, SlabWall):
			child.delete()
	if panel.scene() is not None:
		panel.scene().removeItem(panel)


def make(dashboard, box, **settings) -> SlabWall:
	slabs = [
		{'type': 'slab', 'name': 'left', 'geometry': {'x': '5%', 'y': '5%', 'width': '40%', 'height': '90%'}, 'items': [
			{'type': 'minute-ticks', 'geometry': {'x': '10%', 'y': '40%', 'width': '80%', 'height': '20%'}},
		]},
		{'type': 'slab', 'name': 'right', 'geometry': {'x': '55%', 'y': '5%', 'width': '40%', 'height': '90%'}},
	]
	box.state = {'items': [{'type': 'slab-wall', 'geometry': FULL, 'quality': 0.25, 'ground': 'night', 'items': slabs, **settings}]}
	wall = next(c for c in box.childItems() if isinstance(c, SlabWall))
	dashboard.wait_until(lambda: wall._glass.picture is not None and idle(wall), timeout=30, message='the wall drew no picture')
	return wall


def idle(wall: SlabWall) -> bool:
	return not wall.pending


def redraw(dashboard, wall: SlabWall):
	"""Ask for a picture and wait until the wall is done with it."""
	wall.lightChanged()
	dashboard.wait_until(lambda: idle(wall), timeout=30)


def slab(wall: SlabWall, name: str) -> SlabPanel:
	return next(c for c in wall.childItems() if isinstance(c, SlabPanel) and c.stateName == name)


def test_it_builds_and_draws_a_picture(dashboard, box):
	wall = make(dashboard, box)
	assert len(wall._slabItems()) == 2
	instruments = wall._instruments(slab(wall, 'left'))
	assert len(instruments) == 1 and isinstance(instruments[0], Instrument) and instruments[0].wall is wall
	assert not wall._glass.picture.isNull()


def test_nothing_new_lit_is_not_drawn_again(dashboard, box, monkeypatch):
	monkeypatch.setattr(Instrument, 'now', staticmethod(lambda: datetime(2026, 6, 21, 12, 30).astimezone()))
	wall = make(dashboard, box)
	redraw(dashboard, wall)
	before = wall._glass.picture.cacheKey()
	redraw(dashboard, wall)
	assert wall._glass.picture.cacheKey() == before
	slab(wall, 'right').smoke = 2.0
	redraw(dashboard, wall)
	assert wall._glass.picture.cacheKey() != before


def test_angled_turns_the_wall_and_the_glass_takes_the_inverse(dashboard, box):
	wall = make(dashboard, box)
	assert wall.transform().isIdentity() and wall._glass.transform().isIdentity()
	wall.view = 'angled'
	wall._place()
	turn, back = wall.transform(), wall._glass.transform()
	assert turn.type() == QTransform.TransformationType.TxProject
	for point in (QPointF(0, 0), QPointF(wall.rect().width(), wall.rect().height()), QPointF(37, 91)):
		there = back.map(turn.map(point))
		assert (there.x(), there.y()) == pytest.approx((point.x(), point.y()), abs=1e-4)


@pytest.mark.parametrize('name, value', [('view', 'sideways'), ('ground', 'noon')])
def test_unknown_words_are_rejected(dashboard, box, name, value):
	wall = make(dashboard, box)
	before = getattr(wall, name)
	with pytest.raises(ValueError, match=value):
		wall.state = {name: value}
	assert getattr(wall, name) == before


def test_settings_survive_a_save(dashboard, box):
	settings = {'view': 'angled', 'depth': 40.0, 'lean': [0.2, 0.1], 'turn': 15.0, 'quality': 0.5, 'ground': 'dusk'}
	wall = make(dashboard, box, **settings)
	state = yaml.safe_load(yaml.dump(wall, Dumper=StatefulDumper))
	for key, value in settings.items():
		assert state[key] == value, key
	left = next(s for s in state['items'] if s['name'] == 'left')
	assert left['type'] == 'slab' and left['items'][0]['type'] == 'minute-ticks'
	again = make(dashboard, box, **{k: state[k] for k in settings})
	assert (again.view, again.depth, again.lean, again.turn, again.quality, again.ground) == ('angled', 40.0, (0.2, 0.1), 15.0, 0.5, 'dusk')


def test_hidden_slabs_are_left_out(dashboard, box, monkeypatch):
	wall = make(dashboard, box)
	from LevityDash.lib.ui import slabs
	seen, render = [], slabs.render
	monkeypatch.setattr(slabs, 'render', lambda ground, light, glass, look: (seen.append(len(glass)), render(ground, light, glass, look))[1])
	slab(wall, 'left').setVisible(False)
	assert wall._slabItems() == [slab(wall, 'right')]
	redraw(dashboard, wall)
	assert seen == [1]


def test_a_picture_lands_on_the_gui_thread(dashboard, box, monkeypatch):
	"""It becomes a QPixmap and may start a timer, neither of which a worker may do."""
	import threading
	seen = []
	show = SlabWall._show
	monkeypatch.setattr(SlabWall, '_show', lambda self, *a: (seen.append(threading.current_thread()), show(self, *a)))
	wall = make(dashboard, box)
	redraw(dashboard, wall)
	assert set(seen) == {threading.main_thread()}


def test_a_slab_inside_a_switch_counts(dashboard, box):
	wall = make(dashboard, box)
	inner = {'type': 'slab', 'name': 'deep', 'geometry': FULL}
	wall.state = {'items': [{'type': 'switch', 'geometry': {'x': '10%', 'y': '10%', 'width': '50%', 'height': '50%'}, 'items': [inner]}]}
	redraw(dashboard, wall)
	assert [s.stateName for s in wall._slabItems()] == ['deep']
	assert wall._slabItems()[0].mapRectToItem(wall, wall._slabItems()[0].rect()).x() == pytest.approx(wall.rect().width() * 0.1, abs=1)


def test_ink_waits_for_the_glass_and_is_painted_even_when_the_glass_stays(dashboard, box, monkeypatch):
	monkeypatch.setattr(Instrument, 'now', staticmethod(lambda: datetime(2026, 6, 21, 12, 30).astimezone()))
	wall = make(dashboard, box)
	redraw(dashboard, wall)
	ticks = wall._instruments(slab(wall, 'left'))[0]
	painted = []
	monkeypatch.setattr(type(ticks), 'update', lambda self, *a: painted.append(wall._busy), raising=False)
	before = wall._glass.picture.cacheKey()
	ticks.changed()
	assert painted == []
	dashboard.wait_until(lambda: idle(wall), timeout=30)
	assert painted == [False] and wall._glass.picture.cacheKey() == before   # same light, same picture, fresh ink
