"""The widget-free cloud sky (`canvas/skydriver.py`, `[Sky] clouds` with `cloud-gpu`)."""
import math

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


@pytest.fixture
def driver(gpu, qtbot=None):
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
	yield sky, scene
	sky._timer.stop()
	sky._soon.stop()
	view.close()


def test_a_frame_becomes_the_background_and_stays_one_widget_free(driver):
	from PySide6.QtGui import QImage, QPainter
	from PySide6.QtCore import QRectF
	sky, scene = driver
	assert sky.paintsBackground and not sky.drawsGlass(None)
	tiny = QImage(4, 4, QImage.Format.Format_ARGB32)
	painter = QPainter(tiny)
	assert not sky.paintSky(painter, QRectF(0, 0, 4, 4)), 'no picture yet: the scene draws the plain ground'
	painter.end()
	sky.renderFrame()
	assert sky.frameId == 1 and sky._picture is not None and sky._fresh is False
	assert sky._picture.width() < 200  # clouds-scale of the window, not the window
	image = QImage(200, 120, QImage.Format.Format_ARGB32)
	painter = QPainter(image)
	assert sky.paintSky(painter, QRectF(0, 0, 200, 120))
	painter.end()
	pixels = _pixels(image.convertToFormat(QImage.Format.Format_RGBA8888))
	assert pixels[..., 0].max() > 100, 'cloud white over a blue ground'
	snap = sky.snapshot(100, 60)
	assert snap is not None and (snap.width(), snap.height()) == (100, 60)


def test_a_failed_frame_leaves_the_plain_ground(driver, monkeypatch, caplog):
	sky, scene = driver
	monkeypatch.setattr(cloudgpu, 'renderSky', lambda *a, **k: None)
	sky.renderFrame()
	sky.renderFrame()
	assert scene.skyLayer is None and scene.refreshed == 1, 'unregistered once; glass pacing and drawBackground go back to the plain sky'
	assert sum('cloud sky on the GPU' in r.getMessage() for r in caplog.records) <= 1


def test_contrails_become_a_picture_and_only_their_area_is_invalidated(driver):
	import time
	sky, scene = driver
	sky.o['contrails'] = True
	sky.planes = [{'path': '90:90:12;45:90:6;0:90:1', 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': time.monotonic()}]
	sky.air = None
	invalid = []
	scene.changed.connect(lambda rects: invalid.extend(rects))
	sky._makeTrails()
	assert sky._trailPixmap is not None and not sky._trailRect.isEmpty()
	assert sky._trailRect.height() < sky.height() * 0.9, 'the trails cover a band, not the window'
	alpha = _pixels(sky._trailFrame)[..., 3]
	assert alpha.max() > 0
	sky._trailsEnded()
	assert sky._trailPixmap is None and sky._trailRect.isEmpty()
