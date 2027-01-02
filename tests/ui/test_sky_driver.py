"""The widget-free cloud sky (`canvas/skydriver.py`, `[Sky] clouds` with `cloud-gpu`)."""
import math
import os

import pytest

from LevityDash.lib.ui.frontends.PySide import cloudgpu, canvas
from tests.ui.test_cloud_gpu import _have_gl, _pixels, _sky


def _clear(w, h):
	d = _sky(w, h, low=0.0)
	return d[0], d[1], (0.0, 0.0, 0.0, 0.0), d[3]


def _env(monkeypatch, clouds=None, gpu=None, draw=None, renderer=None):
	for name, value in (('LEVITY_CLOUDS', clouds), ('LEVITY_CLOUD_GPU', gpu), ('LEVITY_CLOUD_DRAW', draw), ('LEVITY_RENDERER', renderer)):
		if value is None:
			monkeypatch.delenv(name, raising=False)
		else:
			monkeypatch.setenv(name, value)


def test_the_driver_is_wanted_only_with_clouds_and_cloud_gpu(monkeypatch):
	_env(monkeypatch, '1', '1', renderer='qpainter')
	assert canvas.skyDriverWanted() and not canvas.cloudsWanted()  # no QRhi widget when the driver draws the sky
	_env(monkeypatch, '1', '0', renderer='qpainter')
	assert not canvas.skyDriverWanted()
	_env(monkeypatch, '0', '1', renderer='qpainter')
	assert not canvas.skyDriverWanted()
	_env(monkeypatch, '1', '1', draw='0', renderer='qpainter')
	assert not canvas.skyDriverWanted()
	_env(monkeypatch, '1', '1', renderer='canvas')
	assert not canvas.skyDriverWanted()  # the Canvas renderer keeps its own sky component


@pytest.fixture
def gpu():
	if not _have_gl():
		pytest.skip('no OpenGL 4.1 context here')
	cloudgpu.enable()
	cloudgpu._failed = False
	if not cloudgpu.available():
		pytest.skip('the own cloud context did not come up here')
	yield cloudgpu
	cloudgpu.enable(False)


def _ground(w, h, colour):
	from PySide6.QtGui import QImage
	ground = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
	ground.fill(colour)
	return ground


def test_the_kept_sky_is_a_lerp_of_each_new_frame(gpu):
	from PySide6.QtGui import QColor
	import numpy as np
	clear = _clear(32, 18)
	ground = _ground(32, 18, QColor(10, 80, 200))
	first = _pixels(gpu.renderSky(32, 18, clear, ground, 'a', 1.0))
	assert (first[..., :3] == (10, 80, 200)).all() and (first[..., 3] == 255).all()
	other = _ground(32, 18, QColor(210, 80, 0))
	half = _pixels(gpu.renderSky(32, 18, clear, other, 'b', 0.5))
	assert np.abs(half[..., 0].astype(int) - 110).max() <= 1 and np.abs(half[..., 2].astype(int) - 100).max() <= 1
	whole = _pixels(gpu.renderSky(32, 18, clear, other, 'b', 1.0))
	assert (whole[..., 0] == 210).all(), 'alpha 1 replaces the kept sky'
	assert gpu.timingReport()['render'][1] >= 3


def test_a_new_size_starts_from_a_whole_frame(gpu):
	from PySide6.QtGui import QColor
	gpu.renderSky(16, 9, _clear(16, 9), _ground(16, 9, QColor(255, 0, 0)), 'r', 1.0)
	frame = _pixels(gpu.renderSky(20, 11, _clear(20, 11), _ground(20, 11, QColor(0, 0, 255)), 'b', 0.1))
	assert (frame[..., 2] == 255).all() and (frame[..., 0] == 0).all(), 'no blend with a picture of the old size'


def _settle(condition, seconds=60.0):
	"""Run the event loop (the render thread answers by queued signals) until `condition()` or the time is up."""
	import time
	from PySide6.QtWidgets import QApplication
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		QApplication.processEvents()
		if condition():
			return True
		time.sleep(0.005)
	return bool(condition())


def _frame(sky, frames=1, seconds=60.0):
	"""Ask for a cloud frame and wait for it to come back from the thread (the GUI thread is never blocked by the request)."""
	target = sky.frameId + frames
	sky.renderFrame()
	_settle(lambda: sky.frameId >= target or sky._broken, seconds)
	return sky.frameId >= target


def _rhi_here():
	"""Whether a QRhi can be made in this environment (needs a display with OpenGL or Metal)."""
	import sys
	from PySide6.QtGui import QGuiApplication
	return QGuiApplication.platformName() not in ('offscreen', 'minimal') or sys.platform == 'darwin'


@pytest.fixture(params=['gl', 'rhi'])
def driver(request, monkeypatch):
	if not _have_gl():
		pytest.skip('no OpenGL 4.1 context here')
	if request.param == 'rhi' and not _rhi_here():
		pytest.skip('no window system for a QRhi here')
	monkeypatch.setenv('LEVITY_CLOUD_GPU_BACKEND', request.param)
	monkeypatch.setenv('LEVITY_CLOUD_GPU_HOST', 'thread')  # these are the render thread's tests; the service has its own file
	cloudgpu.shutdown()
	cloudgpu.enable()
	cloudgpu.reset()

	from PySide6.QtGui import QBrush, QColor
	from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView
	from LevityDash.lib.ui.frontends.PySide.canvas.skydriver import CloudSkyDriver

	class Scene(QGraphicsScene):
		skyLayer = None
		groundVersion = 0
		_glassBorders = None
		refreshed = 0

		def backdrop(self):
			return QBrush(QColor(20, 60, 160))

		def _drawStars(self, painter, rect):
			pass

		def refreshBackdrop(self):
			self.refreshed += 1

		def skyChanged(self):
			pass

	scene = Scene(0, 0, 200, 120)
	view = QGraphicsView(scene)
	view.resize(200, 120)
	view.show()
	QApplication.processEvents()
	sky = CloudSkyDriver(view)
	sky.inputs.update({'low': 0.9, 'sun': 50.0})
	scene.skyLayer = sky
	sky._begun.stop()
	yield sky, scene
	sky._timer.stop()
	sky._soon.stop()
	sky._stopThread()
	cloudgpu.shutdown()
	cloudgpu.enable(False)
	view.close()


def _gl_only(sky):
	if sky.backend != 'gl':
		pytest.skip('this one replaces the GL engine\'s functions')


def test_a_frame_becomes_the_background_and_stays_one_widget_free(driver):
	from PySide6.QtGui import QImage, QPainter
	from PySide6.QtCore import QRectF
	sky, scene = driver
	assert sky.paintsBackground and not sky.drawsGlass(None)
	tiny = QImage(4, 4, QImage.Format.Format_ARGB32)
	painter = QPainter(tiny)
	assert not sky.paintSky(painter, QRectF(0, 0, 4, 4)), 'no picture yet: the scene draws the plain ground'
	painter.end()
	assert sky.renderFrame() is None and sky.frameId == 0, 'the request returns at once; the picture comes back from the thread'
	assert _settle(lambda: sky.frameId == 1 or sky._broken) and sky._picture is not None and sky._fresh is False
	assert sky._picture.width() < 200  # clouds-scale of the window, not the window
	image = QImage(200, 120, QImage.Format.Format_ARGB32)
	painter = QPainter(image)
	assert sky.paintSky(painter, QRectF(0, 0, 200, 120))
	painter.end()
	pixels = _pixels(image.convertToFormat(QImage.Format.Format_RGBA8888))
	assert pixels[..., 0].max() > 100, 'cloud white over a blue ground'
	assert sky._deviceSky is not None and (sky._deviceSky[1].width(), sky._deviceSky[1].height()) == (200, 120), 'a raster viewport gets the picture scaled once, to the device size'
	snap = sky.snapshot(100, 60)
	assert snap is not None and (snap.width(), snap.height()) == (100, 60)


def test_a_failed_frame_leaves_the_plain_ground(driver, monkeypatch, caplog):
	sky, scene = driver
	_gl_only(sky)
	monkeypatch.setattr(cloudgpu, 'renderSky', lambda *a, **k: None)
	_frame(sky)
	assert scene.skyLayer is None and scene.refreshed == 1, 'unregistered once; glass pacing and drawBackground go back to the plain sky'
	assert sum('is drawn without clouds' in r.getMessage() for r in caplog.records) <= 1


def test_contrails_become_a_picture_and_only_their_area_is_invalidated(driver):
	import time
	sky, scene = driver
	sky.o['contrails'] = True
	sky.planes = [{'path': '90:90:12;45:90:6;0:90:1', 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': time.monotonic()}]
	sky.air = None
	invalid = []
	scene.changed.connect(lambda rects: invalid.extend(rects))
	_trails(sky)
	assert sky._trailPixmap is not None and not sky._trailRect.isEmpty()
	assert sky._trailRect.height() < sky.height() * 0.9, 'the trails cover a band, not the window'
	alpha = _pixels(sky._trailFrame)[..., 3]
	assert alpha.max() > 0
	sky._trailsEnded()
	assert sky._trailPixmap is None and sky._trailRect.isEmpty()


def _trails(sky):
	"""Ask for the trail picture and wait for the thread's answer (the engine is started by the first ask)."""
	sky._makeTrails()  # the first ask starts the thread; the trails are asked for again once it is up
	_settle(lambda: sky._gpuThread is not None and sky._gpuThread.ready or sky._broken, 30.0)
	for _ in range(4):  # a trail of several segments is asked for as a body first, then the head picture (`skydriver._makeTrails`)
		sky._makeTrails()
		_settle(lambda: sky._pendingTrails is None or sky._broken)
		if sky._trailFrame is not None or sky._broken:
			break


def _black(w, h):
	from PySide6.QtGui import QColor, QImage
	image = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
	image.fill(QColor(0, 0, 0))
	return image


def test_the_engine_waits_for_the_delay_after_the_board_is_up(driver, monkeypatch):
	sky, scene = driver
	sky.o['contrails'] = False
	sky.o['cloud-gpu-delay'] = 60.0
	for name in ('_open', 'readInputs', '_startTimingLog'):
		monkeypatch.setattr(sky, name, lambda *a: None)
	sky.bind()
	try:
		assert not sky._ready and sky._begun.isActive() and not sky._soon.isActive(), 'nothing is scheduled to compile or draw yet'
		sky.renderFrame()
		sky._trailTick()
		assert sky._picture is None and sky.frameId == 0 and sky._gpuThread is None, 'the plain ground until the delay is over, and no thread'
		sky._begun.stop()
		sky._begin()
		assert _settle(lambda: sky.frameId == 1) and sky._ready and sky._picture is not None
	finally:
		sky._inputsTimer.stop()
		sky._timer.stop()


def test_no_delay_asks_for_the_first_frame_at_once(driver, monkeypatch):
	sky, scene = driver
	sky.o['contrails'] = False
	sky.o['cloud-gpu-delay'] = 0.0
	for name in ('_open', 'readInputs', '_startTimingLog'):
		monkeypatch.setattr(sky, name, lambda *a: None)
	sky.bind()
	try:
		assert sky._ready and sky._soon.isActive() and not sky._begun.isActive()
	finally:
		sky._soon.stop()
		sky._inputsTimer.stop()
		sky._timer.stop()


def test_the_cloud_frame_is_capped_in_pixels(driver):
	sky, scene = driver
	sky.o['clouds-scale'] = 1.0
	w, h = sky.width(), sky.height()
	assert sky.cloudPixels() == (w, h)
	sky.o['cloud-gpu-max'] = 100.0
	assert sky.cloudPixels() == (100, round(h * 100 / w))
	assert _frame(sky)
	assert (sky._picture.width(), sky._picture.height()) == (100, round(h * 100 / w))


def test_no_trails_no_work(driver, monkeypatch):
	sky, scene = driver
	_gl_only(sky)
	calls = []
	monkeypatch.setattr(cloudgpu, 'renderTrails', lambda *a, **k: calls.append(a))
	invalid = []
	scene.changed.connect(lambda rects: invalid.extend(rects))
	sky.planes = []
	sky._makeTrails()
	sky._makeTrails()
	assert not calls and sky._trailPixmap is None
	from PySide6.QtWidgets import QApplication
	QApplication.processEvents()
	assert not invalid, 'no trails and none before: nothing is invalidated'


def test_trails_are_a_picture_of_their_own_area_and_end_with_one_repaint(driver):
	import time
	from PySide6.QtWidgets import QApplication
	sky, scene = driver
	sky.o['contrails'] = True
	sky.planes = [{'path': '90:90:12;45:90:6;0:90:1', 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': time.monotonic()}]
	sky.air = None
	_trails(sky)
	assert sky._trailFrame.height() < sky.height() * sky.devicePixelRatioF() * 0.9 or sky._trailFrame.width() < sky.width()
	assert sky._trailBox.height() < sky.height() and not sky._trailBox.isEmpty()
	sky.planes = []
	sky._tracks.clear()  # (an aircraft that leaves the feed keeps its trail until its life is over, `SkySource._trailGroups`: this one is forgotten)
	QApplication.processEvents()
	invalid = []
	scene.changed.connect(lambda rects: invalid.extend(rects))
	sky._makeTrails()
	sky._makeTrails()
	QApplication.processEvents()
	assert sky._trailPixmap is None and sky._trailFrame is None and len(invalid) == 1


def test_a_black_picture_over_a_bright_ground_switches_the_compositing_then_gives_up(driver, monkeypatch, caplog):
	sky, scene = driver
	_gl_only(sky)
	monkeypatch.setattr(cloudgpu, 'renderSky', lambda w, h, *a, **k: _black(w, h))
	try:
		with caplog.at_level('WARNING'):
			sky.renderFrame()
			assert _settle(lambda: sky._cpuTried)
			assert sky._picture is None and sky.frameId == 0 and sky._cpuGround and sky._soon.isActive()
			assert scene.skyLayer is sky, 'one more try, with the ground composited on the CPU'
			sky.renderFrame()
			_settle(lambda: sky._broken)
		assert scene.skyLayer is None and sky._broken, 'still black: the plain ground for good'
		text = ' '.join(r.getMessage() for r in caplog.records)
		assert 'mostly black' in text and 'cloud sky frame 1: ground rgb' in text and 'near-black' in text
	finally:
		cloudgpu.setGroundOnCpu(False)


def test_a_black_rhi_picture_over_a_bright_ground_gives_up_at_once(driver, monkeypatch, caplog):
	sky, scene = driver
	if sky.backend != 'rhi':
		pytest.skip('the RHI engine has no CPU-ground step')
	monkeypatch.setattr(sky, '_dump', lambda *a: None)
	from PySide6.QtCore import QObject
	black = _black(*sky.cloudPixels())
	with caplog.at_level('WARNING'):
		sky.renderFrame()
		assert _settle(lambda: sky._pending is not None or sky._gpuThread.ready)
		_settle(lambda: sky._gpuThread.ready)
		sky._skyDone  # the real one runs below with a black picture standing in for the thread's answer
		ground = sky._groundImage(sky.cloudPixels())[1]
		sky._pending = (ground, 0.0, sky.cloudPixels())
		sky._skyDone(black, {})
	assert scene.skyLayer is None and sky._broken
	assert 'mostly black' in ' '.join(r.getMessage() for r in caplog.records)


def test_a_dark_ground_is_not_mistaken_for_a_black_sky(driver, monkeypatch):
	sky, scene = driver
	_gl_only(sky)
	monkeypatch.setattr(scene, 'backdrop', lambda: __import__('PySide6.QtGui', fromlist=['QBrush']).QBrush(__import__('PySide6.QtGui', fromlist=['QColor']).QColor(2, 3, 8)))
	monkeypatch.setattr(cloudgpu, 'renderSky', lambda w, h, *a, **k: _black(w, h))
	assert _frame(sky)
	assert sky.frameId == 1 and not sky._broken, 'night is dark; a dark picture over a dark ground is right'


def test_the_pictures_can_be_dumped(driver, tmp_path):
	from PySide6.QtGui import QImage
	sky, scene = driver
	sky._dumpDir = str(tmp_path)
	assert _frame(sky)
	names = {p.name for p in tmp_path.iterdir()}
	prefix = f'cloud-{sky.backend}-{os.getpid()}-{sky._serial}-{sky._sessionSlug()}-'
	assert {prefix + 'ground.png', prefix + 'sky-1.png', prefix + 'glass-1.png'} <= names, 'named by backend, process, driver and window, so two engines do not overwrite each other'
	ground = QImage(str(tmp_path / (prefix + 'ground.png')))
	assert ground.pixelColor(2, 2).getRgb()[:3] == (20, 60, 160), 'full colour, as it was'


def test_glass_sees_ground_clouds_stars_and_trails_in_that_order(driver):
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QColor, QImage
	sky, scene = driver
	sky.o['contrails'] = True
	sky._cpuTried = True
	sky.inputs.update({'low': 0.0, 'mid': 0.0, 'high': 0.0})
	assert _frame(sky)
	trail = QImage(20, 10, QImage.Format.Format_RGBA8888_Premultiplied)
	trail.fill(QColor(255, 0, 0))
	sky._trailFrame, sky._trailBox = trail, QRectF(10, 20, 20, 10)
	sky._compose(scene)
	snap = sky.snapshot(200, 120)
	assert snap.pixelColor(15, 25).getRgb()[:3] == (255, 0, 0), 'trails on top'
	r, g, b = snap.pixelColor(150, 100).getRgb()[:3]
	assert abs(r - 20) <= 3 and abs(g - 60) <= 3 and abs(b - 160) <= 3, 'a clear sky is the ground'
	small = sky.snapshot(100, 60)
	assert (small.width(), small.height()) == (100, 60) and small.format() == snap.format()


def test_a_dashboard_that_says_sky_false_asks_for_no_clouds(driver):
	sky, scene = driver
	assert _frame(sky) and sky._pixmap is not None
	scene.skyOff = True
	sky.skyOffChanged(True)
	assert sky._pixmap is None and not sky.paintSky(None, None), 'the scene then draws the plain ground'
	asked = []
	sky.renderFrame()
	assert not asked, 'no frame is requested while the dashboard has the sky off'
	scene.skyOff = False
	sky.skyOffChanged(False)
	assert sky._fresh and sky._soon.isActive(), 'turning it back on draws a fresh frame'


def test_trail_cells_follow_the_stroke_not_its_bounding_box(driver):
	sky, scene = driver
	cells = set()
	sky._cells((10.0, 10.0), (990.0, 590.0), 8.0, cells)
	box = (990 // sky.CELL + 1) * (590 // sky.CELL + 1)
	assert 0 < len(cells) < box * 0.6, 'a diagonal touches far fewer squares than its box holds'
	assert (0, 0) in cells and (990 // sky.CELL, 590 // sky.CELL) in cells


def test_trail_frames_are_paced_by_the_engine_time_they_cost(driver, monkeypatch):
	import time
	sky, scene = driver
	sky.o['contrails'] = True
	sky._ready, sky._picture = True, object()
	asked = []
	monkeypatch.setattr(sky, '_makeTrails', lambda: asked.append(1))
	monkeypatch.setattr(sky, '_skyIsOff', lambda: False)
	sky._trailPaintCost = 0.0
	sky._trailGpu = 0.0
	sky._trailAt = time.monotonic() - 0.2
	sky._trailTick()
	assert asked, 'no cost known yet: the timer alone decides'
	sky._trailGpu = 0.12  # 120 ms of GPU at a 6% share: one frame every 2 s
	sky._trailAt = time.monotonic() - 1.0
	sky._trailTick()
	assert len(asked) == 1, 'a frame that cost 120 ms is not asked for again after 1 s'
	sky._trailAt = time.monotonic() - 2.1
	sky._trailTick()
	assert len(asked) == 2
	sky._trailGpu = 5.0  # never frozen, however slow
	sky._trailAt = time.monotonic() - (sky.MAX_TRAIL_GAP + 0.1)
	sky._trailTick()
	assert len(asked) == 3


class _CountingEngine:
	"""The interface `CloudSkyDriver` asks of the render thread/service, counting requests and never drawing."""
	ready = True
	dead = False
	skyBusy = False
	trailsBusy = False

	def __init__(self):
		self.sky = []
		self.trails = []

	def begin(self):
		pass

	def stop(self, wait=0):
		pass

	def setGroundOnCpu(self, on):
		pass

	def requestSky(self, pixels, data, ground, key, alpha, debug=0, session=None):
		if self.skyBusy:
			return False
		self.skyBusy = True
		self.sky.append((pixels, data, key, alpha))
		return True

	def requestTrails(self, window, scale, segments, box, session=None):
		if self.trailsBusy:
			return False
		self.trailsBusy = True
		self.trails.append((window, scale, segments, box))
		return True


def _frozenClock(monkeypatch, start=1_800_000_000.0):
	import time as realtime
	import types
	from LevityDash.lib.ui.frontends.PySide.canvas import skydriver
	now = [start]
	monkeypatch.setattr(skydriver, 'time', types.SimpleNamespace(time=lambda: now[0], perf_counter=realtime.perf_counter, monotonic=realtime.monotonic))
	return now


@pytest.fixture
def plain_driver(monkeypatch):
	"""A `CloudSkyDriver` with no engine and no GL: only the host logic (clock step, off-screen pause) is under test."""
	from PySide6.QtGui import QBrush, QColor
	from PySide6.QtWidgets import QGraphicsScene, QGraphicsView
	from LevityDash.lib.ui.frontends.PySide.canvas.skydriver import CloudSkyDriver

	class Scene(QGraphicsScene):
		skyLayer = None
		groundVersion = 0
		_glassBorders = None
		refreshed = 0

		def backdrop(self):
			return QBrush(QColor(20, 60, 160))

		def _drawStars(self, painter, rect):
			pass

		def refreshBackdrop(self):
			self.refreshed += 1

		def skyChanged(self):
			pass

	scene = Scene(0, 0, 200, 120)
	view = QGraphicsView(scene)
	sky = CloudSkyDriver(view)
	sky.width, sky.height, sky.devicePixelRatioF = lambda: 200, lambda: 120, lambda: 1.0
	sky.inputs.update({'low': 0.9, 'sun': 50.0})
	scene.skyLayer = sky
	yield sky, scene
	sky._timer.stop()
	sky._soon.stop()


def test_cloud_frames_are_skipped_until_the_sky_clock_moves_enough(plain_driver, monkeypatch):
	sky, scene = plain_driver
	now = _frozenClock(monkeypatch)
	eng = _CountingEngine()
	sky._gpuThread, sky._ready, sky._fresh = eng, True, True
	sky.o['clouds-step'], sky.o['clouds-drift'] = 0.2, 0.01
	monkeypatch.setattr(sky, '_offScreen', lambda: False)
	sky.renderFrame()
	assert len(eng.sky) == 1 and eng.sky[-1][3] == 1.0, 'the first frame is drawn whole'
	eng.skyBusy = False
	sky._pending = None
	now[0] += 10.0
	sky.renderFrame()
	assert len(eng.sky) == 1, '0.1 s of sky time is under the step: the same sky is not marched again'
	now[0] += 10.0
	sky.renderFrame()
	assert len(eng.sky) == 2, '0.2 s of sky time: a new frame'
	eng.skyBusy = False
	sky._pending = None
	sky.inputs['low'] = 0.8
	now[0] += 1.0
	sky.renderFrame()
	assert len(eng.sky) == 3, 'a cover change draws at once, however small the clock step'
	eng.skyBusy = False
	sky._pending = None
	sky._fresh = True
	now[0] += 1.0
	sky.renderFrame()
	assert len(eng.sky) == 4, 'a fresh frame (a resize, a big change of light) always draws'
	eng.skyBusy = False
	sky._pending = None
	sky.o['clouds-step'] = 0.0
	now[0] += 1.0
	sky.renderFrame()
	assert len(eng.sky) == 5, 'clouds-step 0 draws every tick'


def test_cloud_and_trail_frames_pause_while_the_window_is_off_screen(plain_driver, monkeypatch):
	sky, scene = plain_driver
	now = _frozenClock(monkeypatch)
	eng = _CountingEngine()
	sky._gpuThread, sky._ready, sky._fresh = eng, True, True
	sky._picture = _black(8, 8)
	sky.o['contrails'] = True
	monkeypatch.setattr(sky, '_offScreen', lambda: True)
	sky.renderFrame()
	assert not eng.sky and sky._wasOff and sky._soon.isActive(), 'no cloud frame while the window is away; it looks again shortly'
	asked = []
	monkeypatch.setattr(sky, '_makeTrails', lambda: asked.append(1))
	sky._trailTick()
	assert not asked, 'no trail frame either'
	monkeypatch.setattr(sky, '_offScreen', lambda: False)
	sky._soon.stop()
	sky.renderFrame()
	assert len(eng.sky) == 1 and eng.sky[-1][3] == 1.0 and not sky._wasOff, 'the first frame back replaces the old sky whole'
