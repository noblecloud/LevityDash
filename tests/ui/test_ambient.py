"""`type: ambient`: mood from zones/expressions, easing, states, captions, night, the five styles and the hook."""
from __future__ import annotations

from datetime import datetime

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import light as lightlib, valuesource
from LevityDash.lib.ui import ambient
from LevityDash.lib.ui.ambient import View
from LevityDash.lib.ui.ambient.tuning import RESTING_MOOD
from LevityDash.lib.ui.colors import Gradient, theme
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.ambient import item as ambient_item, model
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.ambient.item import Ambient, parseStyle
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.ambient.model import (
	MoodError, approach, captionFor, combineScores, parseMood, restTarget, scoreZones, staleFade, zoneScore,
)

BG = '#101014'
TOKENS = ('background', 'surface', 'text', 'muted', 'faint', 'rule', 'accent', 'good', 'warn', 'bad')


@pytest.fixture(autouse=True)
def _clean_theme_and_light():
	theme.reset()
	lightlib.override(None)
	yield
	lightlib.override(None)
	theme.reset()


class _Source:
	def __init__(self, text):
		self.text = text
		self.value = _VALUES.get(text)
		self.callbacks = []
		self.released = False
		_SOURCES.append(self)

	def get(self):
		return self.value

	def subscribe(self, callback):
		self.callbacks.append(callback)

		def unsubscribe():
			if callback in self.callbacks:
				self.callbacks.remove(callback)
		return unsubscribe

	def release(self):
		self.released = True
		self.callbacks.clear()

	def push(self, value):
		self.value = value
		for callback in list(self.callbacks):
			callback(value)


_VALUES: dict = {}
_SOURCES: list = []


def _stand_in(text, label='', effect=''):
	return _Source(text)


def _push(text, value):
	_VALUES[text] = value
	for source in list(_SOURCES):
		if source.text == text and not source.released:
			source.push(value)


def _ambient(dashboard, mode='breath', values=None, **extra):
	_SOURCES.clear()
	_VALUES.clear()
	_VALUES.update(values or {})
	valuesource.installStandIn(_stand_in)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '40%'})
	state = {
		'type': 'ambient', 'name': 'amb', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'style': mode, **extra,
	}
	sandbox.state = {'items': [state]}
	dashboard.app.processEvents()
	item = next(c for c in sandbox.childPanels if isinstance(c, Ambient))
	return sandbox, item


def _done(dashboard, sandbox):
	for child in list(sandbox.childPanels):
		child.delete()
	sandbox.scene().removeItem(sandbox)
	valuesource.installStandIn(None)
	_SOURCES.clear()


def _paint(item, width=None, height=None, bg=BG) -> QImage:
	rect = item.rect()
	width = int(width or max(1, rect.width()))
	height = int(height or max(1, rect.height()))
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(QColor(bg))
	painter = QPainter(image)
	painter.scale(width / max(1.0, rect.width()), height / max(1.0, rect.height()))
	item.paint(painter, None, None)
	painter.end()
	return image


def _bytes(image: QImage) -> bytes:
	return image.constBits().tobytes()


def _diff(a: QImage, b: QImage) -> int:
	total = 0
	for x in range(0, min(a.width(), b.width()), 3):
		for y in range(0, min(a.height(), b.height()), 3):
			one, two = a.pixelColor(x, y), b.pixelColor(x, y)
			total += abs(one.red() - two.red()) + abs(one.green() - two.green()) + abs(one.blue() - two.blue())
	return total


def _ink_luma(image: QImage, bg=BG) -> float:
	background = QColor(bg)
	bg_luma = 0.2126 * background.redF() + 0.7152 * background.greenF() + 0.0722 * background.blueF()
	total = 0.0
	for x in range(0, image.width(), 2):
		for y in range(0, image.height(), 2):
			color = image.pixelColor(x, y)
			luma = 0.2126 * color.redF() + 0.7152 * color.greenF() + 0.0722 * color.blueF()
			total += max(0.0, luma - bg_luma)
	return total


def _view(mood, rect=None, rest=0.0, pace=1.0, time=0.0, motion='calm', light=1.0):
	rect = rect or QRectF(0, 0, 300, 200)
	active = theme.active()
	colors = {name: QColor(active.color(name).QColor) for name in TOKENS}
	gradient = Gradient.decode('$good-to-bad')
	color = QColor(gradient.get_color_for_value(max(0.0, min(1.0, mood))).QColor)
	return View(rect=rect, mood=mood, rest=rest, pace=pace, time=time, motion=motion, light=light, tone=(1.0, 1.0, 1.0),
	            colors=colors, color=color)


def _sheet(style: str, moods=(0.0, 0.5, 1.0), width=240, height=160) -> list[QImage]:
	effect = ambient.load(style)
	images = []
	for mood in moods:
		image = QImage(width, height, QImage.Format.Format_ARGB32)
		image.fill(QColor(BG))
		painter = QPainter(image)
		rect = QRectF(0, 0, width, height)
		effect.draw(painter, _view(mood, rect))
		painter.end()
		images.append(image)
	return images


# -- the maths ---------------------------------------------------------------------------------


def test_zones_score_inside_one_and_ease_to_zero_past_the_edge():
	assert zoneScore(22.0, (20.0, 26.0)) == 1.0
	assert zoneScore(20.0, (20.0, 26.0)) == 1.0
	assert zoneScore(26.0, (20.0, 26.0)) == 1.0
	near = zoneScore(27.0, (20.0, 26.0))
	far = zoneScore(28.0, (20.0, 26.0))
	gone = zoneScore(29.5, (20.0, 26.0))
	assert 1.0 > near > far > gone == 0.0
	assert zoneScore(19.0, (20.0, 26.0)) == pytest.approx(zoneScore(27.0, (20.0, 26.0)))


def test_combine_worst_pulls_the_mood_down_and_mean_averages():
	pairs = [
		(model.KeySpec('tank.temperature', (20, 26), 'temperature'), 22.0),
		(model.KeySpec('tank.ph', (6.8, 7.4), 'ph'), 7.1),
		(model.KeySpec('tank.oxygen', (6, 9), 'oxygen'), 10.5),   # well above its zone
	]
	worst = scoreZones(pairs, 'worst')
	mean = scoreZones(pairs, 'mean')
	assert worst.mood == pytest.approx(0.0)
	assert mean.mood == pytest.approx(2 / 3)
	assert worst.missing == ()
	assert worst.causes[0][:2] == ('oxygen', 'high')
	assert combineScores([1.0, 0.2], 'worst') == 0.2
	assert combineScores([1.0, 0.2], 'mean') == pytest.approx(0.6)


def test_a_missing_or_unknown_key_leaves_the_mood_unknown_not_bad_or_good():
	pairs = [
		(model.KeySpec('tank.temperature', (20, 26), 'temperature'), 22.0),
		(model.KeySpec('tank.humidity', (30, 60), 'humidity'), None),
	]
	reading = scoreZones(pairs)
	assert reading.mood is None
	assert reading.missingKeys == ('tank.humidity',)
	assert captionFor(reading) == 'no humidity'
	assert captionFor(model.Reading(mood=None)) == 'no data'


def test_caption_names_the_strongest_cause_and_stays_quiet_when_well():
	pairs = [
		(model.KeySpec('tank.temperature', (20, 26), 'temperature'), 27.0),
		(model.KeySpec('tank.humidity', (30, 60), 'humidity'), 18.0),
	]
	reading = scoreZones(pairs)
	assert reading.mood < 1.0
	assert captionFor(reading) == 'humidity low'
	assert captionFor(reading, stale=True, staleAge=1230) == 'stale 20m'
	well = scoreZones([(model.KeySpec('tank.humidity', (30, 60), 'humidity'), 45.0)])
	assert well.mood == 1.0 and captionFor(well) == ''


def test_parse_mood_reads_zones_percentile_and_expression_forms():
	zones = parseMood({'from': 'zones', 'keys': ['tank.temperature', 'tank.ph'], 'zones': {'tank.temperature': [26, 20], 'tank.ph': [6.8, 7.4]}, 'combine': 'mean', 'scale': '$good-to-bad'})
	assert zones.source == 'zones' and zones.combine == 'mean'
	assert zones.keys[0].zone == (20, 26) and zones.keys[0].title == 'temperature'
	assert zones.scale == '$good-to-bad'
	inline = parseMood({'from': 'zones', 'keys': [{'key': 'tank.ph', 'zone': [6.8, 7.4], 'title': 'pH'}], 'combine': 'worst'})
	assert inline.keys[0].zone == (6.8, 7.4) and inline.keys[0].title == 'pH'
	expr = parseMood('tank.ph / 7.4')
	assert expr.source == 'expression' and expr.expression == 'tank.ph / 7.4'
	expr2 = parseMood({'from': 'expression', 'expression': 'max(tank.ph, 0)'})
	assert expr2.source == 'expression' and expr2.expression == 'max(tank.ph, 0)'
	percentile = parseMood({'from': 'percentile', 'keys': ['tank.ph'], 'scope': 'hour', 'combine': 'mean'})
	assert percentile.source == 'percentile' and percentile.scope == 'hour' and percentile.keys[0].key == 'tank.ph'
	assert parseMood(None) is None


def test_parse_mood_rejects_bad_settings_with_a_clear_word():
	with pytest.raises(MoodError, match='has no zone'):
		parseMood({'from': 'zones', 'keys': ['tank.ph']})
	with pytest.raises(MoodError, match='worst'):
		parseMood({'from': 'zones', 'keys': ['tank.ph'], 'zones': {'tank.ph': [6, 8]}, 'combine': 'best'})
	with pytest.raises(MoodError, match='zones, percentile or expression'):
		parseMood({'from': 'magic', 'keys': ['a.b']})
	with pytest.raises(MoodError):
		parseMood({'from': 'zones', 'keys': [{'key': 'tank.ph', 'zone': [8, 8]}]})
	with pytest.raises(MoodError):
		parseMood('nope(')
	with pytest.raises(MoodError, match='scope'):
		parseMood({'from': 'percentile', 'keys': ['a.b'], 'scope': 'year'})


def test_mood_changes_approach_over_minutes_and_lively_is_faster():
	cur = 0.0
	deltas = []
	for _ in range(60):
		nxt = approach(cur, 1.0, 1.0, 'calm')
		deltas.append(nxt - cur)
		assert nxt >= cur and nxt <= 1.0
		cur = nxt
	assert all(0 < d <= 0.012 for d in deltas), 'no single second jumps more than about 1/90 of the way'
	assert deltas[0] > deltas[-1], 'the change slows as it settles'
	assert approach(0.0, 1.0, 1.0, 'calm') < approach(0.0, 1.0, 1.0, 'lively')
	assert approach(0.0, 1.0, 300.0, 'calm') > 0.96
	assert approach(0.5, 0.5, 10.0, 'calm') == 0.5


def test_stale_fade_spans_the_stale_window_and_rests_are_neutral():
	assert staleFade(0.0, 600.0) == 0.0
	assert staleFade(600.0, 600.0) == 0.0
	mid = staleFade(900.0, 600.0)
	assert 0.2 < mid < 0.8
	assert staleFade(1200.0, 600.0) == 1.0
	assert staleFade(5000.0, None) == 0.0
	assert restTarget(None, 0.0, 600.0) == 1.0
	assert restTarget(0.9, 900.0, 600.0, stale=True) == pytest.approx(mid)
	assert restTarget(0.9, 100.0, 600.0, stale=False) == 0.0
	assert RESTING_MOOD == pytest.approx(0.45)


# -- the styles and the mood-to-look mapping --------------------------------------------------


@pytest.mark.parametrize('name', ambient.STYLES)
def test_every_style_declares_a_frame_rate_and_a_monotonic_mood_look(name):
	effect = ambient.load(name)
	assert isinstance(effect.FPS, (int, float)) and 0 < effect.FPS <= 30
	assert callable(effect.draw) and callable(effect.look)
	low, mid, high = (effect.look(m) for m in (0.0, 0.5, 1.0))
	assert low['bright'] < mid['bright'] < high['bright'], 'brightness carries mood even without hue'
	growing = ('radius', 'size', 'height', 'cap', 'glow', 'bands', 'count', 'blades', 'sway', 'amp', 'spread')
	assert any(low.get(k, 0) <= mid.get(k, 0) <= high.get(k, 0) for k in growing)
	assert any(low.get(k, 0) < high.get(k, 0) for k in growing), 'size or posture changes with mood too'
	if 'droop' in low:
		assert low['droop'] > mid['droop'] > high['droop'] >= 0.0, 'a bad mood droops more'


@pytest.mark.parametrize('name', ambient.STYLES)
def test_every_style_renders_three_distinct_moods_brighter_as_it_improves(name):
	images = _sheet(name)
	ink = [_ink_luma(image) for image in images]
	assert ink[0] < ink[1] < ink[2], (name, ink)
	assert len({_bytes(image) for image in images}) == 3
	assert ink[0] > 0.0, 'a bad mood is still drawn, only dim'


def test_the_default_theme_ships_good_to_bad_and_the_mono_theme_makes_it_grey():
	from LevityDash.lib.ui.colors import Gradient as _Gradient
	assert _Gradient.decode('$good-to-bad') is not None
	theme.activate('mono')
	gradient = Gradient.decode('$good-to-bad')
	for mood in (0.0, 0.5, 1.0):
		color = gradient.get_color_for_value(mood)
		assert max(color.red, color.green, color.blue) - min(color.red, color.green, color.blue) <= 2, 'mono is grey'
		# brightness still tells the moods apart with no hue at all
	assert _ink_luma(_sheet('breath')[0]) < _ink_luma(_sheet('breath')[2])


def test_a_style_is_rendered_by_the_item_at_three_moods(dashboard):
	values = {'ambient.mood.low': 0.0, 'ambient.mood.mid': 0.5, 'ambient.mood.good': 1.0}
	moods = {'low': 0.0, 'mid': 0.5, 'good': 1.0}
	for name in ('breath', 'mushrooms'):
		images = {}
		for label, mood in moods.items():
			sandbox, item = _ambient(
				dashboard, name, values,
				mood={'from': 'expression', 'expression': f'ambient.mood.{label}', 'scale': '$good-to-bad'},
				detail='room',
			)
			try:
				assert item.snapshot().mood == pytest.approx(mood, abs=1e-6)
				images[label] = _bytes(_paint(item, 240, 160))
			finally:
				_done(dashboard, sandbox)
		assert len(set(images.values())) == 3


# -- the item: states, caption, sizes, night, hidden -------------------------------------------


def _zones(combine='worst'):
	return {
		'from': 'zones', 'keys': ['tank.temperature', 'tank.humidity'],
		'zones': {'tank.temperature': [20, 26], 'tank.humidity': [30, 60]},
		'combine': combine, 'scale': '$good-to-bad',
	}


def test_the_item_reads_zones_and_a_missing_key_is_unknown_not_green(dashboard):
	values = {'tank.temperature': 22.0, 'tank.humidity': 45.0}
	sandbox, item = _ambient(dashboard, 'mushrooms', values, mood=_zones(), detail='room')
	try:
		snap = item.snapshot()
		assert snap.mood == pytest.approx(1.0) and snap.state == 'good' and snap.missing == ()
		assert snap.rest == 0.0
		live = _paint(item, 240, 160)
		_push('tank.humidity', None)
		snap = item.snapshot()
		assert snap.mood is None and snap.state == 'unknown'
		assert snap.missing == ('tank.humidity',)
		assert snap.caption == 'no humidity'
		assert snap.rest == 1.0 and snap.shown == pytest.approx(RESTING_MOOD), 'unknown rests at once, never the last good colour'
		resting = _paint(item, 240, 160)
		assert _ink_luma(resting) < _ink_luma(live)
		green = 0
		for x in range(0, 240, 3):
			for y in range(0, 160, 3):
				color = resting.pixelColor(x, y)
				if color.green() - color.red() > 50 and color.green() - color.blue() > 30 and color.green() > 140:
					green += 1
		assert green == 0, 'an unknown reading is never drawn as a good green'
	finally:
		_done(dashboard, sandbox)


def test_no_data_draws_the_dim_still_resting_state(dashboard):
	sandbox, item = _ambient(dashboard, 'breath', {}, mood=_zones(), detail='room')
	try:
		snap = item.snapshot()
		assert snap.mood is None and snap.state == 'unknown' and snap.rest == 1.0
		assert snap.shown == pytest.approx(RESTING_MOOD)
		assert snap.caption == 'no data'
		resting = _paint(item, 240, 160)
		assert item._needsFrames() is False, 'a resting style does not tick'
	finally:
		_done(dashboard, sandbox)
	values = {'tank.temperature': 22.0, 'tank.humidity': 45.0}
	sandbox, item = _ambient(dashboard, 'breath', values, mood=_zones(), detail='room')
	try:
		living = _paint(item, 240, 160)
		assert _ink_luma(resting) < _ink_luma(living), 'no data is dim and still, not a bad or good picture'
	finally:
		_done(dashboard, sandbox)


def test_stale_fades_to_rest_across_the_stale_window(dashboard, monkeypatch):
	now = [1_700_000_000.0]
	monkeypatch.setattr(ambient_item, 'localNow', lambda: datetime.fromtimestamp(now[0]).astimezone())
	values = {'tank.temperature': 22.0, 'tank.humidity': 45.0}
	sandbox, item = _ambient(dashboard, 'mushrooms', values, mood=_zones(), detail='room', **{'stale-after': '10m'})
	try:
		assert item.snapshot().stale is False and item.snapshot().rest == 0.0
		fresh = _paint(item, 240, 160)
		now[0] += 5 * 60
		mid_fresh = item.snapshot()
		assert mid_fresh.stale is False and mid_fresh.rest == 0.0
		now[0] = 1_700_000_000.0 + 10 * 60 + 1
		start = item.snapshot()
		assert start.stale is True and start.state == 'stale' and start.staleAge >= 600
		assert 0 < start.rest < 1
		now[0] = 1_700_000_000.0 + 15 * 60
		mid = item.snapshot()
		assert mid.rest > start.rest
		mid_image = _paint(item, 240, 160)
		now[0] = 1_700_000_000.0 + 25 * 60
		end = item.snapshot()
		assert end.rest > 0.97 and end.shown == pytest.approx(RESTING_MOOD, abs=0.1)
		end_image = _paint(item, 240, 160)
		assert _ink_luma(fresh) > _ink_luma(mid_image) > _ink_luma(end_image)
		assert end.caption.startswith('stale ')
	finally:
		_done(dashboard, sandbox)


def test_caption_is_only_up_close_and_only_on_request(dashboard):
	values = {'tank.temperature': 22.0, 'tank.humidity': 20.0}
	sandbox, item = _ambient(dashboard, 'grass', values, mood=_zones(), detail='close', caption=True, motion='still')
	try:
		snap = item.snapshot()
		assert snap.caption == 'humidity low'
		assert not any(ch.isdigit() for ch in snap.caption), 'the caption never puts a reading in the picture'
		close_caption = _paint(item, 240, 160)
	finally:
		_done(dashboard, sandbox)
	sandbox, item = _ambient(dashboard, 'grass', values, mood=_zones(), detail='close', caption=False, motion='still')
	try:
		close_plain = _paint(item, 240, 160)
	finally:
		_done(dashboard, sandbox)
	sandbox, item = _ambient(dashboard, 'grass', values, mood=_zones(), detail='room', caption=True, motion='still')
	try:
		room = _paint(item, 240, 160)
	finally:
		_done(dashboard, sandbox)
	assert _bytes(close_caption) != _bytes(close_plain)
	assert _bytes(room) == _bytes(close_plain), 'up close adds nothing but the caption on request'


def test_night_dims_the_picture_and_the_theme_still_carries_mood(dashboard):
	values = {'tank.temperature': 22.0, 'tank.humidity': 45.0}
	sandbox, item = _ambient(dashboard, 'glow-orbs', values, mood=_zones(), detail='room', motion='still')
	try:
		lightlib.override(lightlib.fixed('top'))
		day = _paint(item, 240, 160)
		lightlib.override(lightlib.Light(180.0, -12.0, 0.0, 'none', -12.0))
		night = _paint(item, 240, 160)
		assert _ink_luma(day) > _ink_luma(night) * 1.25, 'at night the picture dims'
		theme.activate('mono')
		item._refreshGradient()
		view = item._view(item.snapshot(), QRectF(0, 0, 200, 140), item._clock())
		assert max(view.color.red(), view.color.green(), view.color.blue()) - min(view.color.red(), view.color.green(), view.color.blue()) <= 2
	finally:
		_done(dashboard, sandbox)


def test_still_motion_has_no_sway_and_stops_its_timer_when_hidden(dashboard, monkeypatch):
	now = [1_700_000_000.0]
	monkeypatch.setattr(ambient_item, 'localNow', lambda: datetime.fromtimestamp(now[0]).astimezone())
	values = {'tank.temperature': 22.0, 'tank.humidity': 45.0}
	sandbox, item = _ambient(dashboard, 'grass', values, mood=_zones(), detail='room', motion='still')
	try:
		snap = item.snapshot()
		first = _paint(item, 240, 160)
		now[0] += 4.0
		item._evaluate(now[0])
		second = _paint(item, 240, 160)
		view = item._view(item.snapshot(), QRectF(0, 0, 200, 140), now[0])
		assert view.pace == 0.0
		assert _bytes(first) == _bytes(second), 'still means still'
		assert item._timer.interval() == 100
	finally:
		_done(dashboard, sandbox)
	sandbox, item = _ambient(dashboard, 'breath', values, mood=_zones(), detail='room', motion='calm')
	try:
		item._wake()
		assert item._runs() is True and item._timer.isActive()
		item.setVisible(False)
		dashboard.app.processEvents()
		assert item._runs() is False
		assert item._timer.isActive() is False, 'the timer is off when the item is hidden'
		item.setVisible(True)
		item._wake()
		assert item._timer.isActive()
	finally:
		_done(dashboard, sandbox)


def test_a_mood_change_in_frames_never_jumps(dashboard, monkeypatch):
	now = [1_700_000_000.0]
	monkeypatch.setattr(ambient_item, 'localNow', lambda: datetime.fromtimestamp(now[0]).astimezone())
	values = {'ambient.mood': 0.0}
	sandbox, item = _ambient(
		dashboard, 'breath', values,
		mood={'from': 'expression', 'expression': 'ambient.mood', 'scale': '$good-to-bad'}, detail='room', motion='still',
	)
	try:
		start = item.snapshot()
		assert start.mood == pytest.approx(0.0)
		frames = [_paint(item, 160, 120)]
		_push('ambient.mood', 1.0)
		for _ in range(30):
			now[0] += 1.0
			item._evaluate(now[0])
			frames.append(_paint(item, 160, 120))
		end = item.snapshot()
		assert end.mood == pytest.approx(1.0)
		assert end.shown > start.shown
		# each second changes the picture in proportion to how far the mood has moved: no jump in one frame
		total = _diff(frames[0], frames[-1])
		steps = [_diff(a, b) for a, b in zip(frames, frames[1:])]
		assert total > 0 and max(steps) < total * 0.16
		assert max(steps) > 0
	finally:
		_done(dashboard, sandbox)


# -- the style hook -----------------------------------------------------------------------------


SETTINGS = {'glow': (1.0, 0.0, 2.0, 'How bright the test glow is')}


def _custom_draw(painter, view, glow=1.0):
	painter.fillRect(view.rect, QColor('#204060') if glow else QColor('#000000'))


class _CustomEffect:
	NAME = 'test-glow'
	FPS = 12
	SETTINGS = SETTINGS
	look = staticmethod(lambda mood: {'bright': 0.3 + 0.7 * mood, 'size': 0.2 + 0.4 * mood})
	draw = staticmethod(_custom_draw)


def test_an_extension_can_register_an_effect_with_its_own_fps_and_settings(dashboard):
	effect = _CustomEffect
	ambient.register('test-glow', effect)
	try:
		sandbox, item = _ambient(
			dashboard, 'test-glow', {'ambient.mood': 1.0},
			mood={'from': 'expression', 'expression': 'ambient.mood'}, detail='room',
		)
		try:
			assert item._effect is effect
			assert item._timer.interval() == round(1000 / 12), 'the style declares its own frame rate'
			image = _paint(item, 120, 80)
			assert image.pixelColor(60, 40) == QColor('#204060')
		finally:
			_done(dashboard, sandbox)
		sandbox, item = _ambient(
			dashboard, {'name': 'test-glow', 'glow': 0.0}, {'ambient.mood': 1.0},
			mood={'from': 'expression', 'expression': 'ambient.mood'}, detail='room', fps=4,
		)
		try:
			assert item._effectSettings['glow'] == 0.0
			assert item._timer.interval() == 250, 'a board fps overrides the style'
		finally:
			_done(dashboard, sandbox)
	finally:
		ambient.unregister('test-glow')


def test_style_contract_checks_and_bad_styles_are_reported():
	class _NoFps:
		draw = staticmethod(_custom_draw)

	class _NoDraw:
		FPS = 10

	with pytest.raises(ambient.EffectError, match='FPS'):
		ambient.register('test-nofps', _NoFps())
	with pytest.raises(ambient.EffectError, match='draw'):
		ambient.register('test-nodraw', _NoDraw())
	with pytest.raises(ambient.EffectError, match='style must be one of'):
		ambient.load('nonexistent-look')
	with pytest.raises(MoodError):
		parseStyle('nonexistent-look')
	with pytest.raises(MoodError, match='unknown settings'):
		parseStyle({'name': 'glow-orbs', 'sparkle': 2})
	assert parseStyle('glow-orbs') == ('glow-orbs', {'size': 1.0, 'count': 0})
	assert parseStyle({'name': 'glow-orbs', 'count': 7})[1]['count'] == 7


def test_percentile_mood_reads_the_percentile_and_stays_at_rest_without_it(dashboard):
	values = {'percentile(tank.ph, hour)': 50.0}
	sandbox, item = _ambient(
		dashboard, 'breath', values,
		mood={'from': 'percentile', 'keys': ['tank.ph'], 'scope': 'hour', 'combine': 'mean'}, detail='room',
	)
	try:
		snap = item.snapshot()
		# the stand-in answers the percentile expression; with no value the mood stays unknown
		assert snap.mood == pytest.approx(0.5)
	finally:
		_done(dashboard, sandbox)
	sandbox, item = _ambient(
		dashboard, 'breath', {}, mood={'from': 'percentile', 'keys': ['tank.ph'], 'scope': 'hour'}, detail='room',
	)
	try:
		snap = item.snapshot()
		assert snap.mood is None and snap.state == 'unknown' and snap.rest == 1.0
	finally:
		_done(dashboard, sandbox)


def test_a_custom_scale_falls_back_when_the_token_is_missing(dashboard):
	values = {'tank.temperature': 22.0, 'tank.humidity': 45.0}
	sandbox, item = _ambient(dashboard, 'breath', values, mood={**_zones(), 'scale': '$not-a-token'}, detail='room')
	try:
		image = _paint(item, 120, 80)
		assert image.width() == 120 and item._gradient is not None
	finally:
		_done(dashboard, sandbox)
