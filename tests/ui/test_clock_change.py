"""The clock's minute tick: one listener, and a change that actually animates.

A clock is wired to its clock signal by the `format` property's setter, which runs during construction. The
component used to connect itself again in `__init__`, so each minute rebuilt its text twice; the second rebuild
called `_changeBefore`, which stops a running change, and dropped the new one because the text had not changed,
so `change-animation` never showed on a clock.
"""
import time

import pytest
from PySide6.QtTest import QTest

from LevityDash import LevityDashboard
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import DateTime as DateTimeModule
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text


@pytest.fixture
def clock(dashboard):
	"""A clock in a sandbox panel, its text built once as a loaded dashboard's would be."""
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '30%'})
	item = ClockComponent(box, format='%-I:%M', **{'change-animation': 'slide 900ms'})
	Text.updateTransform.__wrapped__(item.textBox, updatePath=True, reason='test')
	yield item
	if box.scene() is not None:
		box.scene().removeItem(box)


def settle(rounds=4):
	for _ in range(rounds):
		QTest.qWait(20)


def tick(dashboard, now: str) -> None:
	original = DateTimeModule.strftime
	DateTimeModule.strftime = lambda fmt: now
	try:
		LevityDashboard.clock.minute.emit(0)
		settle()
		dashboard.app.processEvents()
	finally:
		DateTimeModule.strftime = original


def test_a_minute_tick_reaches_the_clock_once(dashboard, clock):
	calls = []
	original = clock.textBox.updateText
	clock.textBox.updateText = lambda *args, **kwargs: calls.append(clock.format) or original(*args, **kwargs)
	try:
		tick(dashboard, '10:45')
	finally:
		del clock.textBox.updateText
	assert calls == ['%-I:%M'], 'a clock must listen to its clock signal once, not once per construction path'


def test_a_minute_change_starts_the_animation(dashboard, clock):
	tick(dashboard, '10:45')
	original = DateTimeModule.strftime
	DateTimeModule.strftime = lambda fmt: '10:46'
	try:
		LevityDashboard.clock.minute.emit(1)
		animator = clock.textBox._changeAnimator
		assert animator is not None, 'the minute change started no change animation'
		assert animator.running, 'the animation was started and then stopped by a second rebuild of the same text'
		assert animator.spec.style == 'slide'
	finally:
		DateTimeModule.strftime = original
	for _ in range(60):
		time.sleep(0.02)
		dashboard.app.processEvents()
	assert not clock.textBox._changeAnimator.running
	assert clock.textBox._builtText == '10:46'


def test_a_tick_that_leaves_the_text_alone_does_not_rebuild_it(dashboard, clock):
	tick(dashboard, '10:45')
	calls = []
	original = clock.textBox.updateText
	clock.textBox.updateText = lambda *args, **kwargs: calls.append(1) or original(*args, **kwargs)
	try:
		tick(dashboard, '10:45')
		assert calls == [], 'the same text must not be rebuilt, refit and repainted'
		tick(dashboard, '10:46')
		assert calls == [1]
	finally:
		del clock.textBox.updateText
