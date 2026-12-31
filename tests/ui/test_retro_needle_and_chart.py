"""Retro needle meters and the paper chart recorder (task 74).

Needles swing with moving-coil ballistics (separate rise and fall times); a face is
one cached picture (no new retro kind); graph paper is one cached picture moved by
a blit, with a pen at the line's right end.
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene

from LevityDash.lib.ui import motion


@pytest.mark.parametrize('time_to_90', [0.05, 0.2, 0.3, 0.9])
def test_ballistics_reaches_ninety_percent_at_the_set_time(time_to_90):
	t = time_to_90
	assert motion.ballisticsStep(t, time_to_90) == pytest.approx(0.9, abs=1e-6)
	# It swings past the mark (a moving-coil overshoot), then settles exactly on it.
	peak = max(motion.ballisticsStep((i / 500) * time_to_90 * 4, time_to_90) for i in range(501))
	assert 1.01 < peak < 1.15
	settle = motion.ballisticsDuration(time_to_90)
	assert settle > time_to_90
	assert motion.ballisticsStep(settle, time_to_90) == 1.0
	assert motion.ballisticsStep(settle * 2, time_to_90) == 1.0


def test_ballistics_duration_scales_with_the_time_to_90():
	assert motion.ballisticsDuration(0.6) == pytest.approx(2 * motion.ballisticsDuration(0.3))
	assert motion.ballisticsDuration(0) == 0.0


def test_ballistics_decode_options(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime

	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '40%'})
	sandbox.state = {'items': [{
		'type': 'realtime.gauge', 'name': 'g', 'key': 'environment.temperature.temperature',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'display': {'needle': {'ballistics': {'rise': '300ms', 'fall': 0.6}}},
	}]}
	dashboard.app.processEvents()
	try:
		gauge = next(c for c in sandbox.childPanels if isinstance(c, Realtime)).display
		assert gauge.needle.ballistics == {'rise': pytest.approx(0.3), 'fall': 0.6}
	finally:
		sandbox.scene().removeItem(sandbox)


def test_needle_uses_rise_and_fall_times_by_direction(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime

	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '40%'})
	sandbox.state = {'items': [{
		'type': 'realtime.gauge', 'name': 'g', 'key': 'environment.temperature.temperature',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'display': {'range': {'min': 0, 'max': 100}, 'needle': {'animate': 0, 'ballistics': {'rise': 0.2, 'fall': 0.8}}},
	}]}
	dashboard.app.processEvents()
	try:
		needle = next(c for c in sandbox.childPanels if isinstance(c, Realtime)).display.needle
		needle._shown = needle._lastTarget = 0.0
		needle._applyAngle(40.0)
		up = needle._anim
		assert up is not None
		assert up.duration() == round(motion.ballisticsDuration(0.2) * 1000)
		needle._stopAnimation()
		needle._shown = needle._lastTarget = 40.0
		needle._applyAngle(0.0)
		down = needle._anim
		assert down is not None
		assert down.duration() == round(motion.ballisticsDuration(0.8) * 1000)
		needle._stopAnimation()
	finally:
		sandbox.scene().removeItem(sandbox)


def test_face_decode_encode_and_errors():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.face import decodeFace, encodeFace

	assert decodeFace('cream')['style'] == 'cream'
	assert encodeFace(decodeFace('cream')) == 'cream'
	black = decodeFace({'style': 'black', 'mirror': True, 'scale': 'vu', 'glass': False})
	assert black['style'] == 'black' and black['mirror'] is True and black['glass'] is False and black['scale'] == 'vu'
	assert encodeFace(black) == {'style': 'black', 'glass': False, 'mirror': True, 'scale': 'vu'}
	assert decodeFace(None) is None
	with pytest.raises(ValueError, match='face style'):
		decodeFace('teal')
	with pytest.raises(ValueError, match='face has no'):
		decodeFace({'style': 'cream', 'nope': 1})


def test_vu_scale_is_nonlinear_and_matches_the_printed_marks():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.face import scaleFraction

	config = {'scale': 'vu'}
	lo, hi = -20.0, 3.0
	at_min = scaleFraction(config, lo, lo, hi)
	at_zero = scaleFraction(config, 0.0, lo, hi)
	at_full = scaleFraction(config, hi, lo, hi)
	assert at_min == 0.0 and at_full == 1.0
	# A real VU movement puts 0 VU about two-thirds of the way along the scale.
	assert 0.65 < at_zero < 0.72
	# The marks below zero crowd; those above open out.
	lower = scaleFraction(config, -10.0, lo, hi) - scaleFraction(config, -7.0, lo, hi)
	upper = scaleFraction(config, 3.0, lo, hi) - scaleFraction(config, 2.0, lo, hi)
	assert upper > lower * 1.2
	assert scaleFraction({'scale': 'auto'}, 0.0, -10, 10) == pytest.approx(0.5)


def test_gauge_face_caches_one_picture_and_hides_the_native_scale(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime

	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '40%'})
	sandbox.state = {'items': [{
		'type': 'realtime.gauge', 'name': 'g', 'key': 'environment.temperature.temperature',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'display': {
			'radius': '94%', 'arc': {'start-angle': -55, 'end-angle': 55, 'weight': 0},
			'range': {'min': -20, 'max': 3}, 'face': {'style': 'cream', 'scale': 'vu'},
			'major': {'enabled': False}, 'minor': {'enabled': False}, 'micro': {'enabled': False},
			'needle': {'type': 'needle', 'length': '76%', 'width': '1.5%',
			           'ballistics': {'rise': 0.3, 'fall': 0.3}},
			'value-label': {'visible': False}, 'unit-label': {'visible': False},
		},
	}]}
	dashboard.app.processEvents()
	try:
		gauge = next(c for c in sandbox.childPanels if isinstance(c, Realtime)).display
		face = gauge._faceItem
		assert face is not None and face.isVisible()
		# The face prints the scale, so the built-in arc and tick surfaces are hidden.
		assert not gauge.arc.isVisible()
		assert not gauge.major_ticks_surface.isVisible()

		def paint_once() -> QImage:
			box = face.boundingRect()
			image = QImage(int(box.width()) + 20, int(box.height()) + 20, QImage.Format.Format_ARGB32_Premultiplied)
			image.fill(Qt.GlobalColor.transparent)
			painter = QPainter(image)
			try:
				painter.translate(10 - box.x(), 10 - box.y())
				face.paint(painter, None)
			finally:
				painter.end()
			return image

		first = paint_once()
		cached = face._image
		key = face._key
		assert cached is not None and not first.isNull()
		# The second paint is a blit of the same picture: no re-bake.
		second = paint_once()
		assert face._image is cached and face._key == key
		assert first == second
		assert any(bytes(first.constBits()))  # the face actually drew something
		# Going stale switches the small face lamp off: one re-bake, one new picture.
		realtime = next(c for c in sandbox.childPanels if isinstance(c, Realtime))
		realtime.contentStaled()
		assert gauge._stale and face.stale
		third = paint_once()
		assert face._key != key and face._image is not cached
		assert bytes(third.constBits()) != bytes(first.constBits())
	finally:
		sandbox.scene().removeItem(sandbox)


def test_pen_knows_when_its_source_is_stale():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.graph_paper import _plotIsStale

	fresh = SimpleNamespace(container=None, lastUpdate=datetime.now().astimezone())
	stale = SimpleNamespace(container=None, lastUpdate=datetime.now().astimezone() - timedelta(minutes=20))
	assert _plotIsStale(fresh) is False
	assert _plotIsStale(stale) is True


def test_paper_decode_speed_and_encode():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.graph_paper import (
		decodePaper, encodePaper, ruleSeconds,
	)

	default = decodePaper(True)
	assert default['colour'] == '#efe6c8' and default['grid'] == '#b23a2a' and default['speed'] == 'auto'
	none = decodePaper({'grid': 'none', 'speed': '30m', 'holes': True, 'drum': True})
	assert none['grid'] is None and none['speed'] == 1800.0 and none['holes'] and none['drum']
	assert decodePaper(None) is None
	assert encodePaper(none) == {'grid': None, 'speed': 1800.0, 'holes': True, 'drum': True}
	with pytest.raises(ValueError, match='paper has no'):
		decodePaper({'nope': 1})
	with pytest.raises(ValueError, match='paper speed'):
		decodePaper({'speed': 'soon'})
	graph = SimpleNamespace(timeframe=SimpleNamespace(seconds=86400))
	assert ruleSeconds(graph, 'auto') == 3600.0
	graph.timeframe.seconds = 43200
	assert ruleSeconds(graph, 'auto') == 3600.0
	graph.timeframe.seconds = 10800
	assert ruleSeconds(graph, 'auto') == 1800.0
	graph.timeframe.seconds = 7200
	assert ruleSeconds(graph, 'auto') == 600.0
	graph.timeframe.seconds = 1800
	assert ruleSeconds(graph, 'auto') == 300.0
	graph.timeframe.seconds = 600
	assert ruleSeconds(graph, 'auto') == 300.0
	assert ruleSeconds(graph, 120) == 120.0


class _FakeGraph(QGraphicsRectItem):
	"""Just enough of GraphPanel for RecorderPaper: a box, a time axis and pixels/s."""

	def __init__(self, width: float, height: float):
		super().__init__(0, 0, width, height)
		self.timeframe = SimpleNamespace(seconds=86400.0, start=datetime(2026, 12, 23, 13))
		self.leftTime = datetime(2026, 12, 23, 13)
		start = datetime(2026, 12, 23, 13)
		self.timeframe = SimpleNamespace(seconds=86400.0, start=start, end=start + timedelta(days=1))
		self.pixelsPerSecond = width / 86400.0

	def width(self) -> float:
		return self.rect().width()

	def height(self) -> float:
		return self.rect().height()


def test_recorder_paper_is_one_cached_picture_moved_by_blits():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.graph_paper import RecorderPaper, decodePaper

	scene = QGraphicsScene()
	graph = _FakeGraph(1000, 400)
	scene.addItem(graph)
	paper = RecorderPaper(graph)
	paper.setParentItem(graph)
	paper.config = decodePaper({'holes': False})
	paper.refresh()

	def frame() -> QImage:
		image = QImage(1000, 400, QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(Qt.GlobalColor.transparent)
		painter = QPainter(image)
		try:
			paper.paint(painter, None)
		finally:
			painter.end()
		return image

	first = frame()
	cached = paper._image
	key = paper._cache_key
	assert cached is not None and not first.isNull()
	assert cached.width() >= 1000  # wider than the panel by one feed period
	# An hour later the paper picture is still the same object; only the blit offset moved.
	graph.leftTime = graph.leftTime + timedelta(minutes=37)
	second = frame()
	assert paper._image is cached and paper._cache_key == key
	assert first != second, 'the grid did not move when the time axis advanced'
	# A new width re-bakes once.
	graph.setRect(0, 0, 900, 400)
	paper.refresh()
	frame()
	assert paper._image is not cached
	scene.removeItem(graph)
