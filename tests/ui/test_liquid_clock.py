"""`type: liquid-clock` on a booted dashboard: it shows the time, bakes the change ahead, plays it, and cross-fades when
there is nothing baked."""
import time
from datetime import datetime

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui import ferrofluid
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import liquidclock


@pytest.fixture
def clock_at(monkeypatch):
	moment = [datetime(2026, 12, 22, 10, 47, 30).astimezone()]
	monkeypatch.setattr(liquidclock, 'localNow', lambda: moment[0])
	monkeypatch.setattr(liquidclock, 'BAKE_AFTER', 1000.0)

	def at(hour, minute, second=0):
		moment[0] = moment[0].replace(hour=hour, minute=minute, second=second)
	return at


@pytest.fixture
def made(dashboard, clock_at):
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '10%', 'height': '10%'})
	items = []

	def make(width=408, height=136, **settings):
		sandbox.state = {'items': [{'type': 'liquid-clock', 'light': 235, **settings,
			'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}}]}
		dashboard.app.processEvents()
		item = next(c for c in sandbox.childPanels if isinstance(c, liquidclock.LiquidClock))
		item.setRect(QRectF(0, 0, width, height))
		items.append(item)
		assert liquidclock.wait(dashboard.app)
		return item

	yield make
	for child in list(sandbox.childPanels):
		child.delete()
	sandbox.scene().removeItem(sandbox)


def until(app, condition, timeout: float = 30.0) -> None:
	end = time.monotonic() + timeout
	while not condition():
		assert time.monotonic() < end, 'timed out'
		app.processEvents()
		time.sleep(.005)


def pixels(image: QImage) -> np.ndarray:
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).copy()


def still(item, text: str) -> np.ndarray:
	look = item._look
	return ferrofluid.toBytes(ferrofluid.Renderer(look.scale, look.style).still(text))


def test_loads_and_paints_the_time(made):
	item = made()
	assert item._shown == '10:47' and np.array_equal(pixels(item._image), still(item, '10:47'))
	target = QImage(408, 136, QImage.Format.Format_ARGB32_Premultiplied)
	target.fill(QColor(0, 0, 0, 0))
	painter = QPainter(target)
	item.paint(painter, None)
	painter.end()
	assert item._paintError is None and pixels(target)[:, :, 3].max() == 255


def test_bakes_then_plays_to_the_next_still(dashboard, made, clock_at):
	item = made(duration=.5)
	item.bakeNext()
	until(dashboard.app, lambda: item._baked is not None)
	assert (item._baked.a, item._baked.b) == ('10:47', '10:48')
	clock_at(10, 48)
	item._ticked()
	assert item._play[1] == 'frames' and item._baked is None
	until(dashboard.app, lambda: item._play is None)
	assert item._shown == '10:48' and np.array_equal(pixels(item._image), still(item, '10:48'))


def test_not_baked_in_time_cross_fades(dashboard, made, clock_at):
	item = made(duration=.5)
	old = pixels(item._image)
	clock_at(10, 48)
	item._ticked()
	assert np.array_equal(pixels(item._image), old)  # the old time stays up while the new one is made
	until(dashboard.app, lambda: item._play is not None)
	assert item._play[1] == 'fade'
	until(dashboard.app, lambda: item._play is None)
	assert np.array_equal(pixels(item._image), still(item, '10:48'))


def test_change_off_switches_without_playing(dashboard, made, clock_at):
	item = made(change=False)
	item.bakeNext()
	assert not item._baking
	clock_at(10, 48)
	item._ticked()
	until(dashboard.app, lambda: item._shown == '10:48')
	assert item._play is None


def test_resize_draws_again_at_the_new_size(dashboard, made):
	item = made()
	item.setRect(QRectF(0, 0, 612, 204))
	assert liquidclock.wait(dashboard.app)
	# the mockup's 408 x 136 box is fitted to the item; the canvas is wider by the shadow's room on both sides
	assert item._look.scale == pytest.approx(1.5, abs=.01)
	assert item._image.width() == round(ferrofluid.VW * item._look.scale)
	assert item.boundingRect().contains(QRectF(*item._canvasSize()))


def test_the_light_is_the_cards_lamp_kept_above_the_horizontal(made, monkeypatch):
	item = made(light='sun')
	for angle, screen in ((235 - 180, 240), (90, 270), (170, 320), (0, 220)):
		monkeypatch.setattr(liquidclock.raised, 'currentLamp', lambda angle=angle: (angle, 1.0, 1.0))
		azimuth, _ = item._lighting()
		assert liquidclock.LIGHT_LEAST - 5 <= azimuth <= liquidclock.LIGHT_MOST + 5, (angle, screen, azimuth)


def test_settings_save_and_load(made):
	item = made(fluid='orange', ground='#14171e', format='%H:%M', duration=1.5, change=False)
	state = item.state
	assert state['type'] == 'liquid-clock'
	assert {k: state[k] for k in ('fluid', 'ground', 'format', 'duration', 'change', 'light')} == \
		{'fluid': 'orange', 'ground': '#14171e', 'format': '%H:%M', 'duration': 1.5, 'change': False, 'light': 235}
	plain = made(light='sun')
	assert not {'fluid', 'ground', 'format', 'duration', 'change', 'light'} & set(plain.state)


def test_bad_settings_are_refused(made):
	item = made()
	with pytest.raises(ValueError):
		item.format = '%H:%M:%S'
	with pytest.raises(ValueError):
		item.fluid = 'not-a-colour'
