"""A still goo made on a worker while a change animation runs lands on the GUI thread."""
from PySide6.QtTest import QTest

from LevityDash import LevityDashboard
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import DateTime as DT
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text


def test_the_still_goo_lands_after_a_change(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	item = ClockComponent(box, format='%-I:%M', **{'change-animation': 'blob 300ms', 'text-effect': [{'style': 'goo', 'spread': 0.012}]})
	text = item.textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	original = DT.strftime
	try:
		for now in ('10:45', '10:46'):
			DT.strftime = lambda fmt, now=now: now
			LevityDashboard.clock.minute.emit(0)
			for _ in range(500):  # the picture is made on a worker: wait for it, up to 5 s
				QTest.qWait(10)
				if text._effectLayers[0].children and not (text._changeAnimator and text._changeAnimator.running):
					break
			layer = text._effectLayers[0]
			assert layer.children, 'the still goo never landed'
	finally:
		DT.strftime = original


def test_a_host_that_asks_gets_the_new_goo_on_a_worker_and_keeps_the_old_picture_up(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	item = ClockComponent(box, format='%-I:%M', **{'text-effect': [{'style': 'goo', 'spread': 0.012}]})
	text = item.textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	layer = text._effectLayers[0]
	assert layer.children
	text._effectAsync = True
	old = list(layer.children)
	layer.rebuild()
	assert layer.children == [] and all(c in layer._stale for c in old)   # nothing new yet, the old one still up
	for _ in range(500):
		QTest.qWait(10)
		if layer.children:
			break
	assert layer.children, 'the goo never landed'
	assert not layer.__dict__.get('_stale')   # the old picture went when the new one came
