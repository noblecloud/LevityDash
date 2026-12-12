"""The sky service (`canvas/skyservice.py`) and its client (`skyclient.py`): the frame ring and the wire framing, a real service
process answering a client, a second client (a restarted frontend) finding it warm, the service dying and coming back, and the
driver keeping its picture meanwhile. GPU-dependent parts skip where there is no GL / window system."""
import os
import signal
import subprocess
import sys
import tempfile
import time

import pytest

from LevityDash.lib.ui.frontends.PySide.canvas import skywire
from tests.ui.test_cloud_gpu import _have_gl, _pixels, _sky
from tests.ui.test_sky_driver import _rhi_here, _settle


def _clear(w, h):
	d = _sky(w, h, low=0.0)
	return d[0], d[1], (0.0, 0.0, 0.0, 0.0), d[3]


def _ground(w, h, colour):
	from PySide6.QtGui import QImage
	ground = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
	ground.fill(colour)
	return ground


# -- no Qt, no GPU ----------------------------------------------------------------------------------------------------------


def test_messages_survive_arriving_in_pieces():
	reader = skywire.Reader()
	data = skywire.pack({'type': 'a'}, b'\x01' * 100) + skywire.pack({'type': 'b'}) + skywire.pack({'type': 'c'}, b'xyz')
	out = []
	for i in range(0, len(data), 7):
		out += reader.feed(data[i:i + 7])
	assert [h['type'] for h, _ in out] == ['a', 'b', 'c'] and out[0][1] == b'\x01' * 100 and out[2][1] == b'xyz'


def test_the_ring_hands_a_frame_over_once_and_drops_an_overwritten_one(tmp_path):
	ring = skywire.FrameRing('t-sky', tmp_path, slots=3)
	reader = skywire.FrameReader()
	first = ring.write(b'\x07' * 4096)
	assert bytes(reader.read(first['path'], first['slot'], first['frameId'], first['nbytes'], bytes)) == b'\x07' * 4096
	for _ in range(3):  # the slot comes round again
		ring.write(b'\x08' * 4096)
	assert reader.read(first['path'], first['slot'], first['frameId'], first['nbytes'], bytes) is None, 'a slot that holds another frame is not read'
	big = ring.write(b'\x09' * (3 << 20))
	assert big['path'] != first['path'] and not os.path.exists(first['path']), 'a bigger frame is a new, larger file; the old one is unlinked'
	assert bytes(reader.read(big['path'], big['slot'], big['frameId'], big['nbytes'], bytes))[:4] == b'\x09' * 4
	reader.release(big['path'])
	reader.close()
	ring.close()


def test_the_socket_is_per_user_and_in_the_chosen_folder(monkeypatch):
	folder = tempfile.mkdtemp(prefix='sk')
	monkeypatch.setenv('LEVITY_SKY_SERVICE_DIR', folder)
	assert skywire.socketName() == os.path.join(folder, 'sky.sock')
	assert skywire.serviceCommand('gl', 90)[-4:] == ['--backend', 'gl', '--idle-exit', '90']


def test_host_choice(caplog):
	from LevityDash.lib.ui.frontends.PySide.canvas.skyclient import hostChoice
	assert hostChoice('Thread') == 'thread' and hostChoice(None) == 'service' and hostChoice('cloud') == 'service'


def test_nobody_listening_and_no_spawn_keeps_trying_quietly(monkeypatch):
	from LevityDash.lib.ui.frontends.PySide.canvas.skyclient import SkyServiceClient
	monkeypatch.setenv('LEVITY_SKY_SERVICE_DIR', tempfile.mkdtemp(prefix='sk'))
	client = SkyServiceClient('rhi', spawn=False)
	seen = []
	client.unreachable.connect(seen.append)
	client.disconnected.connect(seen.append)
	client.begin()
	_settle(lambda: False, 1.5)
	assert not client.ready and not seen and client._attempt >= 2, 'it retries with a backoff and says nothing'
	assert not client.requestSky((8, 8), _clear(8, 8), _ground(8, 8, 0), 'k', 1.0)
	client.stop()


def test_a_service_that_cannot_be_started_hands_back_to_the_thread(monkeypatch):
	from LevityDash.lib.ui.frontends.PySide.canvas import skyclient
	monkeypatch.setenv('LEVITY_SKY_SERVICE_DIR', tempfile.mkdtemp(prefix='sk'))
	monkeypatch.setattr(skyclient.subprocess, 'Popen', lambda *a, **k: (_ for _ in ()).throw(OSError('no such python')))
	client = skyclient.SkyServiceClient('rhi', spawn=True)
	seen = []
	client.unreachable.connect(seen.append)
	client.begin()
	assert _settle(lambda: seen, 10.0) and 'could not be started' in seen[0]
	client.stop()


# -- a real service process -------------------------------------------------------------------------------------------------


class Service:
	"""A service started as its own process in a folder of its own."""

	def __init__(self, monkeypatch, backend):
		self.folder = tempfile.mkdtemp(prefix='sk')
		monkeypatch.setenv('LEVITY_SKY_SERVICE_DIR', self.folder)
		self.backend = backend
		self.process = None
		self.log = os.path.join(self.folder, 'service.log')

	def start(self):
		env = dict(os.environ, LEVITY_SKY_SERVICE_DIR=self.folder, LEVITY_CLOUD_GPU_LOG='1')
		for name in ('LEVITYDASH_CONFIG_DEBUG', 'LEVITYDASH_CONFIG_SEED'):
			env.pop(name, None)
		with open(self.log, 'ab') as out:
			self.process = subprocess.Popen(skywire.serviceCommand(self.backend), stdout=out, stderr=subprocess.STDOUT, env=env, stdin=subprocess.DEVNULL)
		return self

	def kill(self):
		if self.process is not None and self.process.poll() is None:
			self.process.send_signal(signal.SIGKILL)
			self.process.wait(10)

	def text(self):
		return open(self.log, errors='replace').read()


@pytest.fixture(params=['rhi', 'gl'])
def service(request, monkeypatch):
	if not _have_gl():
		pytest.skip('no OpenGL 4.1 context here')
	if request.param == 'rhi' and not _rhi_here():
		pytest.skip('no window system for a QRhi here')
	svc = Service(monkeypatch, request.param)
	yield svc
	svc.kill()


def _client(backend, got):
	from LevityDash.lib.ui.frontends.PySide.canvas.skyclient import SkyServiceClient
	client = SkyServiceClient(backend, spawn=False)
	client.restored.connect(lambda image, t: got.setdefault('restored', []).append((time.perf_counter(), image)))
	client.sky.connect(lambda image, t: got.setdefault('sky', []).append((image, t)))
	client.trails.connect(lambda image, t: got.setdefault('trails', []).append((image, t)))
	client.failed.connect(lambda reason: got.setdefault('failed', []).append(reason))
	client.disconnected.connect(lambda reason: got.setdefault('lost', []).append(reason))
	client.unreachable.connect(lambda reason: got.setdefault('unreachable', []).append(reason))
	return client


def _ask(client, got, colour, key='a', alpha=1.0, size=(48, 27)):
	before = len(got.get('sky', []))
	assert client.requestSky(size, _clear(*size), _ground(*size, colour), key, alpha)
	assert not client.requestSky(size, _clear(*size), _ground(*size, colour), key, alpha), 'one frame in flight at a time'
	assert _settle(lambda: len(got.get('sky', [])) > before or got.get('failed'), 90.0) and not got.get('failed')
	return got['sky'][-1]


def test_a_service_draws_a_frame_and_a_restarted_frontend_finds_it_warm(service):
	from PySide6.QtGui import QColor
	service.start()
	got = {}
	a = _client(service.backend, got)
	a.begin()
	assert _settle(lambda: a.ready or got.get('failed'), 90.0), 'the service starts and its engine comes up\n' + service.text()
	if got.get('failed'):
		pytest.skip(f'the {service.backend} engine did not come up here: {got["failed"]}')
	assert not a.warm and a.servicePid == service.process.pid, 'no frame drawn yet: the shader is not compiled'
	image, timings = _ask(a, got, QColor(10, 80, 200))
	assert (image.width(), image.height()) == (48, 27) and 'render' in timings and timings['transport'] < 200
	pixels = _pixels(image)
	assert abs(pixels[..., :3].astype(int) - (10, 80, 200)).max() <= 3 and (pixels[..., 3] == 255).all(), 'a clear sky is the ground, opaque'
	_ask(a, got, QColor(10, 80, 200))  # the ground is not sent again: the key is the same
	assert a._serverGround is not None
	a.stop()  # the frontend goes away; the service does not
	assert service.process.poll() is None
	got2 = {}
	started = time.perf_counter()
	b = _client(service.backend, got2)
	b.begin()
	assert _settle(lambda: got2.get('restored'), 10.0), 'the last picture arrives with no request'
	elapsed = (got2['restored'][0][0] - started) * 1000
	assert b.warm and b.ready and elapsed < 1000, f'a reconnect is quick, not a compile ({elapsed:.0f} ms)'
	assert (_pixels(got2['restored'][0][1])[..., :3].astype(int) - (10, 80, 200)).__abs__().max() <= 3
	image, _ = _ask(b, got2, QColor(200, 30, 30), 'r')
	assert abs(int(_pixels(image)[5, 5, 0]) - 200) <= 3, 'the new client\'s own ground is sent and drawn'
	assert 'warm' in service.text() and 'first frame' in service.text()
	b.stop()


def test_the_service_dying_keeps_the_client_alive_and_it_recovers(service):
	from PySide6.QtGui import QColor
	service.start()
	got = {}
	client = _client(service.backend, got)
	client.begin()
	assert _settle(lambda: client.ready or got.get('failed'), 90.0)
	if got.get('failed'):
		pytest.skip('engine did not come up here')
	_ask(client, got, QColor(10, 80, 200))
	service.kill()
	assert _settle(lambda: got.get('lost'), 10.0) and not client.ready and not client.dead
	assert not client.requestSky((8, 8), _clear(8, 8), _ground(8, 8, QColor(0, 0, 0)), 'z', 1.0), 'a request while it is down is refused, never queued or blocked'
	_settle(lambda: False, 1.0)
	assert len(got['lost']) == 1, 'one disconnect, however long it is down'
	service.start()
	assert _settle(lambda: client.ready, 90.0), 'it reconnects by itself\n' + service.text()
	assert not client.warm, 'a new process: a cold engine'
	image, _ = _ask(client, got, QColor(200, 30, 30), 'r')
	assert abs(int(_pixels(image)[5, 5, 0]) - 200) <= 3
	client.stop()


def test_trails_cross_the_ring(service):
	from PySide6.QtGui import QColor
	from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource
	service.start()
	got = {}
	client = _client(service.backend, got)
	client.begin()
	assert _settle(lambda: client.ready or got.get('failed'), 90.0)
	if got.get('failed'):
		pytest.skip('engine did not come up here')
	_ask(client, got, QColor(10, 80, 200), size=(160, 100))
	source = SkySource(None)
	source.facing = source.sunAz = 180.0
	source.clock = 99.0
	source.planes = [{'path': '90:90:12;45:90:6;0:90:1', 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': time.monotonic()}]
	source.air = None
	source.o['contrails'] = True
	segments = list(source._trailSegments(160, 100))
	assert segments
	assert client.requestTrails((160, 100), 1.0, segments, (0.0, 0.0, 160.0, 100.0))
	assert _settle(lambda: got.get('trails') or got.get('failed'), 60.0) and not got.get('failed')
	assert _pixels(got['trails'][0][0])[..., 3].max() > 0
	client.stop()


# -- the driver on a service --------------------------------------------------------------------------------------------------


@pytest.fixture
def served_driver(service, monkeypatch):
	from PySide6.QtGui import QBrush, QColor
	from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView
	from LevityDash.lib.ui.frontends.PySide.canvas.skydriver import CloudSkyDriver
	monkeypatch.setenv('LEVITY_CLOUD_GPU_BACKEND', service.backend)
	monkeypatch.setenv('LEVITY_CLOUD_GPU_HOST', 'service')
	monkeypatch.setenv('LEVITY_SKY_SERVICE_SUPERVISED', '1')  # the driver's client must not start a service of its own: the fixture does

	class Scene(QGraphicsScene):
		skyLayer = None
		groundVersion = 0
		_glassBorders = None

		def backdrop(self):
			return QBrush(QColor(20, 60, 160))

		def _drawStars(self, painter, rect):
			pass

		def refreshBackdrop(self):
			pass

		def skyChanged(self):
			pass

	scene = Scene(0, 0, 200, 120)
	view = QGraphicsView(scene)
	view.resize(200, 120)
	view.show()
	QApplication.processEvents()
	sky = CloudSkyDriver(view)
	sky.inputs.update({'low': 0.9, 'sun': 50.0})
	sky.o['contrails'] = False
	scene.skyLayer = sky
	service.start()
	yield sky, scene, service
	sky._timer.stop()
	sky._soon.stop()
	sky._stopThread()
	view.close()


def test_the_driver_keeps_its_picture_when_the_service_dies_and_gets_it_back_on_a_new_start(served_driver):
	sky, scene, service = served_driver
	assert sky.host == 'service'
	for name in ('_open', 'readInputs', '_startTimingLog'):
		setattr(sky, name, lambda *a: None)
	sky.bind()
	assert _settle(lambda: sky.frameId >= 1 or sky._broken, 120.0), service.text()
	assert not sky._broken and sky._pixmap is not None
	picture = sky._pixmap
	service.kill()
	assert _settle(lambda: not sky._gpuThread.ready, 10.0)
	sky.renderFrame()  # nothing to ask: returns at once
	assert sky._pixmap is picture and not sky._broken and scene.skyLayer is sky, 'the last picture stays; the sky is not given up'
	frames = sky.frameId
	service.start()
	assert _settle(lambda: sky.frameId > frames and sky._gpuThread.ready, 120.0), 'frames come again from the new service'
	sky._timer.stop()
