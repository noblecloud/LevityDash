"""The weather icon of a gooey clock (`text-effect: {style: goo, icon: ...}`, gooicon.py) and hints by the length of the time."""
import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QPainterPath
from PySide6.QtTest import QTest

from LevityDash import LevityDashboard
from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect
from LevityDash.lib.ui.frontends.PySide import gooicon
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import DateTime as DT
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed

GOO = {'style': 'goo', 'spread': 0.015, 'dome': 0.155, 'rim': 0.11}


@pytest.fixture(autouse=True)
def _day():
	saved = lightlib._pinned
	lightlib.override(lightlib.Light(azimuth=150, altitude=38, strength=1.0, sun=38.0))
	yield
	lightlib.override(saved)


@pytest.fixture
def clock(dashboard, monkeypatch):
	def make(now, icon, **settings):
		monkeypatch.setattr(DT, 'strftime', lambda fmt: now)
		box = Panel(parent=dashboard.scene.base, geometry={'x': '20%', 'y': '0%', 'width': '70%', 'height': '50%'})
		item = ClockComponent(box, format='%-I:%M', **{'text-effect': {**GOO, **({} if icon is None else {'icon': icon})}, **settings})
		Text.updateTransform.__wrapped__(item.textBox, updatePath=True, reason='test')
		return item, item.textBox._effectLayers[0]
	return make


@pytest.mark.parametrize('value, night, kind', [
	(0, False, 'clear'), (1, True, 'clear-night'), (2, False, 'partly'), (2.0, True, 'partly-night'), (3, True, 'cloud'), (45, False, 'fog'),
	(51, False, 'rain'), (65, False, 'rain'), (82, False, 'rain'), (75, False, 'snow'), (86, False, 'snow'), (95, False, 'storm'), (99, True, 'storm'),
	('clear-night', False, 'clear-night'), ('partly-cloudy-day', False, 'partly'), ('possibly-thunderstorm-day', False, 'storm'),
	(None, False, None), (12, False, None), ('', False, None), (float('nan'), False, None)])
def test_a_condition_is_an_icon(value, night, kind):
	assert gooicon.kindOf(value, night) == kind


@pytest.mark.parametrize('written', [True, 'environment.condition.icon', 'rain', {'kind': 'snow', 'size': 0.5}, {'gap': 0.1}])
def test_what_is_written_is_what_is_saved(written):
	effect = text_effect.parse({'style': 'goo', 'icon': written})
	assert text_effect.parse(effect.encode()) == effect


@pytest.mark.parametrize('wrong', [{'style': 'goo', 'icon': 3}, {'style': 'goo', 'icon': {'kind': 'frogs'}}, {'style': 'goo', 'icon': {'colour': 'red'}},
                                   {'style': 'goo', 'icon': {'size': 0}}, {'style': 'shadow', 'icon': True}])
def test_a_mistake_is_named(wrong):
	with pytest.raises(ValueError):
		text_effect.parse(wrong)


@pytest.mark.parametrize('kind', gooicon.KINDS)
def test_the_icon_joins_the_first_letter_and_stays_within_its_height(kind):
	text = QPainterPath()
	text.addRoundedRect(QRectF(500, 100, 60, 200), 30, 30)
	made = gooicon.join(kind, text, 0.64, 0.075, 0.10)
	whole = QPainterPath()
	for path, _ in made.parts:
		whole = whole.united(path)
	rect = whole.boundingRect()
	assert 0.7 * 128 < rect.height() < 1.12 * 128   # each shape is drawn for its look: a cloud alone is lower, one with rain taller
	assert rect.center().y() == pytest.approx(200, abs=1)
	assert rect.right() < 500
	assert made.path.boundingRect().height() == pytest.approx(200, abs=0.5)
	assert len([p for p in made.path.toSubpathPolygons() if p.boundingRect().right() > 555 and p.boundingRect().left() < 480]) == 1   # one body


def test_the_icon_follows_the_weather_and_keeps_the_old_one_up_until_the_new_lands(clock, monkeypatch):
	class Feed:
		value, closed = 0, False
		def __init__(self, key, changed): self.key, self.changed = key, changed
		def get(self): return Feed.value
		def close(self): Feed.closed = True
	made = []
	monkeypatch.setattr(feed, 'openCurrent', lambda key, changed: made.append(Feed(key, changed)) or made[-1])
	item, layer = clock('2:47', True)
	assert made[0].key == 'environment.condition.weatherCode'
	assert layer._iconShown == 'clear'
	old = list(layer.children)
	made[0].changed(0)
	assert layer.children == old   # the same weather builds nothing
	Feed.value = 63
	made[0].changed(63)
	assert layer._iconShown == 'rain' and all(c in layer._stale for c in old)
	for _ in range(500):
		QTest.qWait(10)
		if layer.children:
			break
	assert layer.children and not layer.__dict__.get('_stale')
	item.textBox.setTextEffect(text_effect.parseAll(GOO))
	assert Feed.closed


def test_no_reading_is_no_icon(clock):
	_, plain = clock('2:47', None)
	_, waiting = clock('2:47', 'nothing.publishes.this')
	assert waiting.iconKind() is None
	assert waiting.silhouette(waiting.item.path()) == plain.silhouette(plain.item.path())


def test_the_digits_keep_their_colour_and_the_cloud_has_its_own(clock):
	item, layer = clock('2:47', 'rain', color='#fbf7ec')
	path = layer.silhouette(item.textBox.path())
	made = layer._iconOf(path)
	ctx = layer._gooContext(path, path.boundingRect().height())
	ink = ctx.paint()
	assert ink.shape == (ctx.H, ctx.W, 3)

	def at(rect):
		x, y = rect.center().x() - ctx.box.left(), rect.center().y() - ctx.box.top()
		return ink[int(y * ctx.scale * ctx.ss), int(x * ctx.scale * ctx.ss)]
	right = made.text.boundingRect()
	right.setLeft(right.left() + 0.6 * right.width())
	assert np.allclose(at(right), QColor('#fbf7ec').getRgbF()[:3], atol=0.02)
	assert np.allclose(at(made.parts[0][0].boundingRect()), QColor(gooicon.DARK).getRgbF()[:3], atol=0.04)


def test_a_frame_lit_from_the_tables_is_the_one_lit_pixel_by_pixel(clock):
	item, layer = clock('2:47', 'storm')
	path = layer.silhouette(item.textBox.path())
	picture, ctx = layer.gooTransition(path, path, 8, 0.09, 'morph')
	baked = picture.bake(7)
	assert not isinstance(baked, np.ndarray)
	direct, table = layer._gooArrays(ctx, baked.blob, False)[0], layer._gooArrays(ctx, baked, False)[0]
	assert np.abs(direct - table).mean() < 0.004


def test_the_colon_keeps_its_nodules_and_the_rain_gets_none(clock):
	item, layer = clock('2:47', 'rain')
	from LevityDash.lib.ui.frontends.PySide.texteffect import _colonDots
	made = layer._iconOf(layer.silhouette(item.textBox.path()))
	dots = _colonDots(made.text, made.text.boundingRect().height())
	assert dots[0].left() > made.parts[-1][0].boundingRect().right()


def test_the_minute_melts_with_its_icon(clock, monkeypatch):
	item, layer = clock('2:47', 'rain', **{'change-animation': 'morph 300ms'})
	monkeypatch.setattr(DT, 'strftime', lambda fmt: '2:48')
	LevityDashboard.clock.minute.emit(0)
	animator = item.textBox._changeAnimator
	assert animator is not None and animator.running
	for _ in range(500):
		QTest.qWait(10)
		if not animator.running and layer.children:
			break
	assert not animator.running and layer.children
	assert layer._iconOf(layer.silhouette(item.textBox.path())) is not None


def test_a_look_fuses_only_the_suns_rays():
	"""A look is solid: the sun's rays meet its disc (and the disc is not a hollow ring), but the icons whose gaps
	are their meaning keep their drops, bars and bolt as they are."""
	text = QPainterPath()
	text.addRoundedRect(QRectF(500, 100, 60, 200), 30, 30)
	plain = gooicon.join('clear', text, 0.64, 0.075, 0.10)
	fused = gooicon.join('clear', text, 0.64, 0.075, 0.10, fuse=0.06)
	assert len(fused.path.toSubpathPolygons()) < len(plain.path.toSubpathPolygons())
	center = fused.parts[0][0].boundingRect().center()
	assert fused.path.contains(center) and plain.path.contains(center)
	rain = gooicon.join('rain', text, 0.64, 0.075, 0.10)
	rain_fused = gooicon.join('rain', text, 0.64, 0.075, 0.10, fuse=0.06)
	assert len(rain_fused.path.toSubpathPolygons()) == len(rain.path.toSubpathPolygons())
	assert rain_fused.parts == rain.parts


def test_a_hint_for_each_length_sizes_one_digit_hours_larger(clock):
	hints = ['0:00', '10:00']
	short, _ = clock('2:47', None, **{'format-hint': hints})
	assert short.textBox._formatHint == '0:00'
	assert short.formatHint == hints   # saved as written
	narrow = short.textBox.contentAspect()
	long, _ = clock('12:58', None, **{'format-hint': hints})
	assert long.textBox._formatHint == '10:00'
	assert narrow < long.textBox.contentAspect()
	fixed, _ = clock('2:47', None, **{'format-hint': '10:00'})
	assert fixed.textBox._formatHint == '10:00'


def test_another_icon_size_is_drawn_at_once(clock):
	"""The joined outlines are kept by weather and text; a new size on a clock already drawn used to keep the old one."""
	item, layer = clock('2:47', {'kind': 'cloud', 'size': .5})
	small = layer.silhouette(item.textBox.path()).boundingRect().width()
	item.textEffect = {'style': 'goo', 'icon': {'kind': 'cloud', 'size': .9}}
	layer = item.textBox._effectLayers[0]
	assert layer.silhouette(item.textBox.path()).boundingRect().width() > small * 1.05
