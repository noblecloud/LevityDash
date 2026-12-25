"""A change animation's frames lit from their normal map match the same frames lit pixel by pixel."""
import numpy as np
from PySide6.QtGui import QTransform

from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text


def _layer(dashboard, effects):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	item = ClockComponent(box, format='%-I:%M', **{'text-effect': effects})
	text = item.textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	return text, next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')


def test_lut_matches_per_pixel_lighting(dashboard):
	text, layer = _layer(dashboard, [{'style': 'goo', 'spread': 0.012, 'gloss': 0.4}, {'style': 'bevel'}, {'style': 'shadow'}])
	old = layer.silhouette(text.path())
	new = layer.silhouette(QTransform().translate(old.boundingRect().width() * 0.2, 0).map(text.path()))
	built = layer.gooTransition(old, new, 8, 0.09, 'goo')
	assert built is not None
	picture, ctx = built
	for i in (0, 3, 7):
		frame = picture.bake(i)
		if isinstance(frame, np.ndarray):
			return  # this look is not lit from normals; nothing to compare
		fast, _ = picture.arrays(i)
		slow, _ = layer._gooArrays(ctx, frame.blob)
		diff = np.abs(fast - slow)
		assert diff.mean() < 0.01, f'frame {i}: mean {diff.mean():.4f}'
		assert diff.max() < 0.25, f'frame {i}: max {diff.max():.4f}'


def test_the_change_is_made_ahead_and_found_by_the_tick(dashboard):
	from PySide6.QtTest import QTest
	from LevityDash import LevityDashboard
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays import DateTime as DT
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	item = ClockComponent(box, format='%-I:%M', **{'change-animation': 'blob 300ms', 'text-effect': [{'style': 'goo', 'spread': 0.012}, {'style': 'bevel'}]})
	text = item.textBox
	original = DT.strftime
	try:
		DT.strftime = lambda fmt: '10:45'
		LevityDashboard.clock.minute.emit(0)
		QTest.qWait(300)
		shown = text.path().boundingRect()
		assert text.prebakeChange('10:46')
		assert text.path().boundingRect() == shown, 'the dry run changed the item'
		assert text._specText is None
		melt = text._melt
		melt.built[0].bake(melt.frames - 1)   # the worker is making these; either way it is made by now
		DT.strftime = lambda fmt: '10:46'
		LevityDashboard.clock.minute.emit(0)
		QTest.qWait(200)
		animator = text._changeAnimator
		assert animator is not None and animator.effect is not None, 'no change ran'
		assert animator.effect._melt is melt, 'the tick did not take the baked change'
	finally:
		DT.strftime = original


def test_a_colon_gets_its_orbiting_picture(dashboard):
	from PySide6.QtTest import QTest
	from LevityDash.lib.ui.frontends.PySide import texteffect
	texteffect.ORBIT_START_AFTER = 0.0   # the bake waits for the start-up to settle; not here
	text, layer = _layer(dashboard, [{'style': 'goo', 'spread': 0.012, 'orbit': 0.5}, {'style': 'bevel'}])
	h = text.path().boundingRect().height()
	dots = texteffect._colonDots(layer.silhouette(text.path()), h)
	assert dots is not None, 'the colon was not found'
	assert dots[0].center().y() < dots[1].center().y()
	assert layer.__dict__.get('_orbit') is not None
	import time
	stop = time.time() + 60   # made and lit on workers: the first picture comes in a moment
	while layer._orbit.shown.pixmap().width() <= 1 and time.time() < stop:
		QTest.qWait(100)
		layer._orbit.tick()
	assert layer._orbit.shown.pixmap().width() > 1
	for p in layer._orbitBake.patches:   # the bake holds the one worker: let the next test have it
		p.stop.set()
	# no orbit asked for: the colon stays part of the one picture
	_, plain = _layer(dashboard, [{'style': 'goo', 'spread': 0.012}])
	assert plain.__dict__.get('_orbit') is None


def test_the_orbit_bake_is_released_when_the_colon_stops_orbiting_or_the_item_goes(dashboard):
	from LevityDash.lib.ui.frontends.PySide import texteffect
	texteffect.ORBIT_START_AFTER = 10_000.0   # the workers wait; only their lifetime is under test
	text, layer = _layer(dashboard, [{'style': 'goo', 'spread': 0.012, 'orbit': 0.5}, {'style': 'bevel'}])
	made = layer.__dict__.get('_orbitBake')
	patches = [p for p in made.patches if p is not None]
	assert patches and not any(p.stop.is_set() for p in patches)
	layer.stopOrbit()
	assert layer.__dict__.get('_orbitBake') is None
	assert all(p.stop.is_set() for p in patches)
	assert all(not any(b is not None for b in p.baked) for p in patches)
	# the orbit asked for again, then switched off by a new look: the same
	layer.rebuild()
	patches = [p for p in layer._orbitBake.patches if p is not None]
	assert patches
	layer.set(None)
	assert layer.__dict__.get('_orbitBake') is None
	assert all(p.stop.is_set() for p in patches)


def test_a_flat_colon_orbits_too(dashboard):
	"""No bevel, no shadow (a flat goo): there is no normal map to bake, the plain shapes are what is kept and shown."""
	from PySide6.QtTest import QTest
	import time
	from LevityDash.lib.ui.frontends.PySide import texteffect
	texteffect.ORBIT_START_AFTER = 0.0
	text, layer = _layer(dashboard, [{'style': 'goo', 'spread': 0.012, 'orbit': 0.8}])
	stop = time.time() + 60
	while layer._orbit.shown.pixmap().width() <= 1 and time.time() < stop:
		QTest.qWait(100)
		layer._orbit.tick()
	assert layer._orbit.shown.pixmap().width() > 1
	for p in layer._orbitBake.patches:
		p.stop.set()


def test_the_orbit_delta_lays_nothing_where_the_frame_lost_the_ink():
	"""A frame can lose ink the base had (the field reflows): the still shows it, so the delta is empty there,
	not an opaque black patch (the black bulge the orbit painted when a hole was cut in the dot)."""
	import numpy as np
	from LevityDash.lib.ui.frontends.PySide import texteffect
	base = np.zeros((4, 4, 4), np.float32)
	base[..., :3] = (0.9, 0.8, 0.7)
	base[..., 3] = 1.0
	body = np.zeros_like(base)
	delta = texteffect._orbitDelta(body, base)
	assert float(delta[..., 3].max()) == 0.0


def test_the_orbit_letters_take_the_nodule_as_a_union_not_as_an_outline_hole():
	"""A joined icon's path is odd-even filled: an ellipse added to that outline is a hole where it overlaps a dot.
	The nodule goes into the mask as a union instead, so the overlap is ink."""
	import numpy as np
	from PySide6.QtCore import QRectF, Qt
	from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
	from LevityDash.lib.ui.frontends.PySide import texteffect

	def mask(path):
		image = QImage(64, 64, QImage.Format.Format_ARGB32)
		image.fill(0)
		painter = QPainter(image)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QColor(255, 255, 255))
		painter.drawPath(path)
		painter.end()
		buf = np.frombuffer(image.constBits(), np.uint8).reshape(64, image.bytesPerLine())
		return buf[:, 3:64 * 4:4].astype(np.float32) / 255

	dot = QPainterPath()
	dot.setFillRule(Qt.FillRule.OddEvenFill)
	dot.addEllipse(QRectF(20, 20, 24, 24))
	nodule = QPainterPath()
	nodule.addEllipse(QRectF(36, 14, 14, 14))   # overlaps the dot's upper right
	combined = QPainterPath(dot)
	combined.addEllipse(QRectF(36, 14, 14, 14))
	assert mask(combined)[21, 36] == 0.0        # the outline route holes the overlap
	letters = texteffect._orbitLetters(mask, dot, nodule)
	assert letters[21, 36] > 0.5                # the union does not
