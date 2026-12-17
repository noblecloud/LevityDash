"""The cloud frame in a render thread (`canvas/skythread.py`): both engines, and that asking never waits for the GPU."""
import time

import pytest

from LevityDash.lib.ui.frontends.PySide import cloudgpu
from LevityDash.lib.ui.frontends.PySide.canvas import skythread
from tests.ui.test_cloud_gpu import _have_gl, _pixels, _sky
from tests.ui.test_sky_driver import _rhi_here, _settle


def _clear(w, h):
	d = _sky(w, h, low=0.0)
	return d[0], d[1], (0.0, 0.0, 0.0, 0.0), d[3]


@pytest.fixture(params=['gl', 'rhi'])
def thread(request):
	if not _have_gl():
		pytest.skip('no OpenGL 4.1 context here')
	if request.param == 'rhi' and not _rhi_here():
		pytest.skip('no window system for a QRhi here')
	cloudgpu.shutdown()
	cloudgpu.enable()
	cloudgpu.reset()
	t = skythread.SkyThread(request.param)
	got = {'sky': [], 'trails': [], 'failed': [], 'started': []}
	t.started.connect(got['started'].append)
	t.sky.connect(lambda image, timings: got['sky'].append((image, timings)))
	t.trails.connect(lambda image, timings: got['trails'].append((image, timings)))
	t.failed.connect(got['failed'].append)
	t.begin()
	if not _settle(lambda: got['started'] or got['failed'], 30.0) or got['failed']:
		t.stop()
		pytest.skip(f'the {request.param} engine did not come up here: {got["failed"]}')
	yield t, got
	t.stop()
	cloudgpu.shutdown()
	cloudgpu.enable(False)


def _ground(w, h, colour):
	from PySide6.QtGui import QImage
	ground = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
	ground.fill(colour)
	return ground


def test_backend_choice():
	assert skythread.backendChoice('GL') == 'gl' and skythread.backendChoice(None) == 'rhi' and skythread.backendChoice('vulkan') == 'rhi'


def test_a_request_returns_at_once_and_the_picture_comes_back_by_signal(thread):
	from PySide6.QtGui import QColor
	t, got = thread
	assert t.info['backend'] == t.backend
	started = time.perf_counter()
	assert t.requestSky((48, 27), _clear(48, 27), _ground(48, 27, QColor(10, 80, 200)), 'a', 1.0)
	assert time.perf_counter() - started < 0.05, 'asking is not drawing'
	assert not t.requestSky((48, 27), _clear(48, 27), _ground(48, 27, QColor(10, 80, 200)), 'a', 1.0), 'one frame in flight at a time: the second is dropped'
	assert _settle(lambda: got['sky'] or got['failed'], 60.0) and not got['failed']
	image, timings = got['sky'][0]
	assert (image.width(), image.height()) == (48, 27) and 'render' in timings
	pixels = _pixels(image)
	assert (abs(pixels[..., :3].astype(int) - (10, 80, 200)).max() <= 3) and (pixels[..., 3] == 255).all(), 'a clear sky is the ground, opaque'
	assert not t.skyBusy


def test_the_kept_sky_blends_each_new_frame(thread):
	from PySide6.QtGui import QColor
	t, got = thread
	for alpha, colour, key in ((1.0, QColor(0, 0, 200), 'b'), (0.5, QColor(200, 0, 0), 'r')):
		assert _settle(lambda: not t.skyBusy)
		assert t.requestSky((32, 18), _clear(32, 18), _ground(32, 18, colour), key, alpha)
		assert _settle(lambda: len(got['sky']) == (1 if alpha == 1.0 else 2), 60.0)
	mixed = _pixels(got['sky'][1][0])
	assert abs(int(mixed[9, 16, 0]) - 100) <= 4 and abs(int(mixed[9, 16, 2]) - 100) <= 4, 'half the new ground over half the old'


def test_the_two_engines_draw_the_same_clouds_and_trails():
	import numpy as np
	if not _have_gl() or not _rhi_here():
		pytest.skip('needs both engines')
	from PySide6.QtGui import QColor
	from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource
	source = SkySource(None)
	source.facing = source.sunAz = 180.0
	source.clock = 99.0
	source.inputs.update({'low': 0.5, 'mid': 0.2, 'high': 0.1, 'code': 2, 'sun': 50.0})
	source.planes = [{'path': '90:90:12;45:90:6;0:90:1', 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': time.monotonic()}]
	source.air = None
	source.o['contrails'] = True
	w, h = 160, 100
	data = source._skyData(w, h, 2)
	segments = list(source._trailSegments(w, h))
	assert segments
	results = {}
	for backend in ('gl', 'rhi'):
		cloudgpu.shutdown()
		cloudgpu.enable()
		cloudgpu.reset()
		t = skythread.SkyThread(backend)
		got = {'sky': [], 'trails': [], 'ready': [], 'failed': []}
		t.started.connect(got['ready'].append)
		t.sky.connect(lambda i, tm: got['sky'].append(i))
		t.trails.connect(lambda i, tm: got['trails'].append((i, tm)))
		t.failed.connect(got['failed'].append)
		t.begin()
		try:
			if not _settle(lambda: got['ready'] or got['failed'], 30.0) or got['failed']:
				pytest.skip(f'{backend} did not come up: {got["failed"]}')
			t.requestSky((w, h), data, _ground(w, h, QColor(40, 90, 160)), 'g', 1.0)
			assert _settle(lambda: got['sky'], 60.0)
			t.requestTrails((w, h), 1.0, segments, (0.0, 0.0, float(w), float(h)))
			assert _settle(lambda: got['trails'], 60.0)
			results[backend] = (_pixels(got['sky'][0]).astype(int), _pixels(got['trails'][0][0]).astype(int))
		finally:
			t.stop()
			cloudgpu.shutdown()
			cloudgpu.enable(False)
	(skyGl, trailGl), (skyRhi, trailRhi) = results['gl'], results['rhi']
	assert np.abs(skyGl - skyRhi).mean() < 1.5, 'the same clouds, whichever engine draws them (and the same way up)'
	assert trailGl[..., 3].max() > 0 and trailRhi[..., 3].max() > 0, 'both draw the contrail'
	assert abs(trailGl[..., 3].mean() - trailRhi[..., 3].mean()) < 3.0


def test_stopping_ends_the_thread(thread):
	t, got = thread
	assert t.stop(5000) and t.dead


def test_trail_canvas_sizes_are_bounded_and_not_remade_per_frame():
	"""A trail's box changes size and place at every frame: the canvas under it must not (a texture made and freed per frame is what
	grew the sky service on a Retina display)."""
	from LevityDash.lib.ui.frontends.PySide.canvas import skydraw
	import math
	have, made = None, 0
	sizes = set()
	for i in range(2000):
		need = (int(1000 + 800 * math.sin(i / 40.0)), int(600 + 450 * math.sin(i / 55.0 + 1)))  # a trail growing and shrinking as a plane crosses
		extent = skydraw.canvasExtent(need, have)
		assert extent[0] >= need[0] and extent[1] >= need[1], 'the box must fit'
		assert extent[0] * extent[1] <= 4.0 * (-(-need[0] // 256) * 256) * (-(-need[1] // 256) * 256), 'and not be wasteful'
		if extent != have:
			made += 1
		have = extent
		sizes.add(extent)
		assert extent[0] % 256 == 0 and extent[1] % 256 == 0
	assert len(sizes) <= 8 * 5
	assert made < 120, f'{made} canvases for 2000 frames'
	assert skydraw.canvasExtent((300, 300), (512, 512)) == (512, 512), 'big enough and not wasteful: kept'
	assert skydraw.canvasExtent((600, 300), (512, 768)) == (768, 768), 'one side grows, the other is kept'
	assert skydraw.canvasExtent((100, 100), (2048, 2048)) == (256, 256), 'far too big: made snug'


def test_the_rhi_engine_keeps_one_trail_canvas_while_boxes_wander():
	if not _have_gl() or not _rhi_here():
		pytest.skip('needs the rhi engine')
	from PySide6.QtCore import QCoreApplication
	from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource
	source = SkySource(None)
	source.facing = source.sunAz = 180.0
	source.clock = 99.0
	source.inputs.update({'low': 0.2, 'sun': 50.0})
	source.planes = [{'path': '90:90:12;45:90:6;0:90:1', 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': time.monotonic()}]
	source.air = None
	source.o['contrails'] = True
	w, h = 640, 400
	segments = list(source._trailSegments(w, h))
	assert segments
	cloudgpu.shutdown()
	cloudgpu.enable()
	cloudgpu.reset()
	t = skythread.SkyThread('rhi')
	got = {'trails': [], 'ready': [], 'failed': []}
	t.started.connect(got['ready'].append)
	t.trails.connect(lambda i, tm: got['trails'].append(i))
	t.failed.connect(got['failed'].append)
	t.begin()
	try:
		if not _settle(lambda: got['ready'] or got['failed'], 30.0) or got['failed']:
			pytest.skip(f'rhi did not come up: {got["failed"]}')
		for n in range(12):
			x, y = 30 + 11 * n, 20 + 7 * n
			t.requestTrails((w, h), 2.0, segments, (float(x), float(y), float(w - x - 3 * n), float(h - y - 2 * n)))
			assert _settle(lambda: len(got['trails']) > n, 60.0)
		session = t._worker._session(None)
		assert session.trailMade <= 3, f'{session.trailMade} trail canvases for 12 frames of different boxes'
	finally:
		t.stop()
		cloudgpu.shutdown()
		cloudgpu.enable(False)
