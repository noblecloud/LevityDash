"""Tiles that trade places: the styles of a `switch`, the `spotlight`, a springy `band`, and a graph told where to begin."""
from datetime import timedelta

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui import motion
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Band import Band
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Spotlight import Spotlight
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Switch import Switch, _oneOf
from LevityDash.lib.ui.frontends.PySide.tileturn import SECONDS, STYLES


@pytest.fixture
def slot(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '10%', 'y': '10%', 'width': '40%', 'height': '40%'})
	yield box
	if box.scene() is not None:
		box.scene().removeItem(box)


def card(name, color, **kw):
	return {'type': 'group', 'name': name, 'border': {'enabled': True, 'weight': 0, 'fill': color}, 'items': [{'type': 'text', 'text': name}], **kw}


def make(slot, kind, **settings):
	slot.state = {'items': [settings]}
	return next(c for c in slot.childItems() if isinstance(c, kind))


def switchOf(slot, **settings):
	return make(slot, Switch, **{'type': 'switch', 'name': 'slot', 'hold': 0, 'cycle': '60s', 'items': [card('one', '#ff0000'), card('two', '#0000ff')], **settings})


def picture(item):
	scene, rect = item.scene(), item.sceneBoundingRect()
	image = QImage(int(rect.width()), int(rect.height()), QImage.Format.Format_RGB32)
	image.fill(QColor(0, 0, 0))
	painter = QPainter(image)
	scene.render(painter, QRectF(image.rect()), rect)
	painter.end()
	return image


def test_a_spring_runs_a_touch_past_and_settles_at_once():
	for bounce, most in ((0.35, 0.01), (0.5, 0.015), (1, 0.05)):
		path = [motion.spring(i / 200, bounce) for i in range(201)]
		assert path[0] == 0 and path[-1] == 1
		assert min(path) >= 0, 'no pull back'
		assert 1 < max(path) <= 1 + most
		assert min(path[path.index(max(path)):]) > 0.997, 'no second swing'
		assert path[90] > 0.88, 'and it is quick'
	calm = [motion.spring(i / 200, 0) for i in range(201)]
	assert min(calm) >= 0 and max(calm) < 1.005
	assert all(0 <= motion.drop(i / 100, 1) <= 1 for i in range(101))


@pytest.mark.parametrize('style', [s for s in STYLES if s != 'fade'])
@pytest.mark.parametrize('direction', ['up', 'left'])
def test_every_style_goes_from_one_tile_to_the_other(slot, style, direction):
	switch = switchOf(slot, style=style, direction=direction)
	one, two = switch.choices
	assert switch.active is one
	red, blue = QColor('#ff0000'), QColor('#0000ff')
	corner = lambda: picture(switch).pixelColor(8, 8)
	assert corner() == red
	switch._advance()
	assert switch._turn is not None and switch.active is two
	switch._turn.animation.stop()
	for t in (0.0, 0.1, 0.3, 0.5, 0.75, 1.0):
		switch._turn.setProgress(t)
		picture(switch)
		if t in (0.0, 1.0):
			got = corner()
			assert (got.red() > 180) if t == 0 else (got.blue() > 180), (style, t, got.name())
	switch._endTurn()
	assert two.isVisible() and two.opacity() == 1 and not one.isVisible() and one.opacity() == 1
	assert corner() == blue


def test_a_change_that_is_cut_short_leaves_the_tiles_as_they_were(slot):
	switch = switchOf(slot, style='spring')
	one, two = switch.choices
	switch._advance()
	assert switch.opacityToSave(two) == 1 and two.opacity() == 0
	switch._advance()
	assert switch.active is one and switch.opacityToSave(one) == 1
	switch._endTurn()
	assert one.isVisible() and not two.isVisible() and one.opacity() == two.opacity() == 1


def test_no_transition_is_the_old_swap_and_a_wrong_style_says_so(slot):
	switch = switchOf(slot, style='flap', transition=0, fade=0)
	switch._advance()
	assert switch._turn is None and switch.active.isVisible()
	with pytest.raises(ValueError, match='flap'):
		_oneOf('style', 'origami', STYLES)
	assert set(SECONDS) == set(STYLES)


def test_cycle_offset_keeps_two_switches_apart(slot, monkeypatch):
	from LevityDash.lib.ui.frontends.PySide.Modules.Containers import Switch as module
	switch = switchOf(slot, cycle='12s', **{'cycle-offset': '4s'})
	monkeypatch.setattr(module.time if hasattr(module, 'time') else __import__('time'), 'time', lambda: 1200.0)
	assert switch._untilTurn() == 4000
	switch._cycleOffset = 8.0
	assert switch._untilTurn() == 8000
	switch._cycleOffset = None
	assert switch._untilTurn() == 12000


def subject(name, **kw):
	return {'type': 'group', 'name': name, 'items': [card('big', '#ff0000'), card('small', '#00ff00')], **kw}


def spotlightOf(slot, count=4, **settings):
	return make(slot, Spotlight, **{'type': 'spotlight', 'name': 'light', 'share': '70%', 'gap': '2%', 'slots': 2, 'cycle': '60s', 'hold': 0,
	                                'items': [subject(f's{i}') for i in range(count)], **settings})


def shown(light):
	return {child.stateName: next((face.stateName for face in child.childItems() if isinstance(face, Panel) and face.isVisible()), None)
	        for child in light.choices if child.isVisible()}


def test_one_is_big_and_the_next_ones_wait_beside_it(slot):
	light = spotlightOf(slot)
	assert shown(light) == {'s0': 'big', 's1': 'small', 's2': 'small'}
	places = {child.stateName: rect for child, (face, rect) in light._places().items()}
	w, h = light.rect().width(), light.rect().height()
	assert places['s0'].width() == pytest.approx(0.7 * w, abs=1) and places['s0'].height() == pytest.approx(h, abs=1)
	assert places['s1'].x() == pytest.approx(0.72 * w, abs=1) and places['s1'].width() == pytest.approx(0.28 * w, abs=1)
	assert places['s2'].y() - places['s1'].bottom() == pytest.approx(0.02 * w, abs=1), 'the gap is the same both ways'
	assert places['s2'].bottom() == pytest.approx(h, abs=1)


def test_they_take_turns_and_the_old_one_goes_to_the_end(slot):
	light = spotlightOf(slot)
	names = lambda: [child.stateName for child in light._order]
	light._advance()
	assert names() == ['s1', 's2', 's3', 's0']
	assert light._turn is not None, 'the change is played'
	for t in (0, 0.2, 0.5, 1):
		light._turn.setProgress(t)
		picture(light)
	light._endTurn()
	assert shown(light) == {'s1': 'big', 's2': 'small', 's3': 'small'}
	assert all(child.opacity() == 1 for child in light.choices)
	light._advance()
	light._advance()
	light._advance()
	light._endTurn()
	assert names() == ['s0', 's1', 's2', 's3']


def test_a_sticky_item_takes_the_big_place_and_keeps_it(slot):
	light = spotlightOf(slot, transition=0, items=[subject('s0'), subject('s1'), subject('s2', when=False)])
	rain = light.choices[2]
	assert 's2' not in shown(light)
	rain.sticky = True
	light._evaluate()
	assert shown(light)['s2'] == 'big'
	light._advance()
	assert shown(light)['s2'] == 'big'
	rain.sticky = None
	light._evaluate(settled=True)
	assert 's2' not in shown(light) and 'big' in shown(light).values()


def test_a_spotlight_keeps_the_names_of_its_faces(slot):
	light = spotlightOf(slot)
	assert [[f.stateName for f in child.childItems() if isinstance(f, Panel)] for child in light.choices] == [['big', 'small']] * 4


@pytest.mark.parametrize('side', ['left', 'top', 'bottom'])
def test_the_strip_can_stand_on_any_side(slot, side):
	light = spotlightOf(slot, side=side)
	places = {child.stateName: rect for child, (_, rect) in light._places().items()}
	big, small = places['s0'], places['s1']
	assert {'left': small.right() < big.left(), 'top': small.bottom() < big.top(), 'bottom': small.top() > big.bottom()}[side]


def test_a_band_can_bounce(slot, dashboard):
	band = make(slot, Band, **{'type': 'band', 'direction': 'up', 'visible': 1, 'bounce': 0.8, 'dwell': 60, 'items': [card(n, '#ff0000') for n in 'abc']})
	seen = []
	place = band.place
	band.place = lambda *a: (seen.append(a[0]) if a else None, place(*a))[1]
	band._advance()
	assert band._animation is not None
	for ms in range(0, int(band._transition * 1000), 40):
		band._animation.setCurrentTime(ms)
	steps = [p - 3 if p > 2 else p for p in seen]
	assert min(steps) >= 0 and 1 < max(steps) < 1.05, 'a touch past its stop, no pull back'
	band._stopClock()


def test_a_graph_told_to_begin_yesterday_does(dashboard, slot):
	slot.state = {'items': [{'type': 'mini-graph', 'name': 'past', 'timeframe': {'hours': 24, 'lookback': {'hours': 48}, 'offset': {'hours': -24}},
	                         'figures': [{'figure': 'pastTemperature', 'environment.temperature.temperature': {'plot': {'type': 'plot'}}}]}]}
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphPanel
	graph = next(c for c in slot.childItems() if isinstance(c, GraphPanel))
	early = graph.timeframe.start - timedelta(hours=48)
	type(graph.figures[0]).figureMinStart, kept = property(lambda self: early), type(graph.figures[0]).figureMinStart
	try:
		graph.syncDisplay()
		dashboard.wait_until(lambda: graph.leftTime is not None, message='placed')
		assert graph.timeframe.start - graph.leftTime == timedelta(hours=24)
		share = graph.proxy.pos().x() / graph.width()
		slot.setRect(QRectF(0, 0, slot.rect().width() * 1.5, slot.rect().height()))
		dashboard.wait_until(lambda: abs(graph.proxy.pos().x() - share * graph.width()) < 1, message='a new width moves the plot at once')
	finally:
		type(graph.figures[0]).figureMinStart = kept


def test_a_graph_taken_off_the_board_stays_quiet(dashboard, slot):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphPanel
	slot.state = {'items': [{'type': 'mini-graph', 'name': 'gone', 'annotations': {'enabled': True}, 'figures': [{'figure': 'goneTemperature', 'environment.temperature.temperature': {'plot': {'type': 'plot'}}}]}]}
	graph = next(c for c in slot.childItems() if isinstance(c, GraphPanel))
	slot.scene().removeItem(slot)
	graph._annotations.hourLabels.refresh()
	graph._annotations.hourLines.refresh()
