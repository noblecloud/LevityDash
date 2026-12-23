"""The frontend's side of the sky service (`skyservice.py`): `SkyServiceClient` has the interface of `SkyThread` (`begin`,
`requestSky`, `requestTrails`, `setGroundOnCpu`, `stop`, the `started`/`sky`/`trails`/`failed` signals, `ready`, `skyBusy`,
`trailsBusy`, `dead`), so `CloudSkyDriver` uses either. What differs:

* Nothing here ever waits. The socket is non-blocking (`QLocalSocket`, signals only), a request is dropped while one of its kind
  is in flight, and a picture is copied out of the shared memory ring (`skywire.FrameReader`) into a `QImage` with one copy.
* The ground image travels only when its key changes (the key carries a per-client nonce, so another process's picture of the
  same version number is never taken for ours). After a reconnect the service says which ground it still holds.
* A service that is gone is not a failure. `ready` goes False, `disconnected(reason)` fires once (a WARNING), the driver keeps the
  last picture, and the client reconnects with a backoff (0.25 s up to 15 s) without logging again until it succeeds. On connect it
  logs once (service pid, backend, warm or cold). A warm reconnect hands over the service's last picture at once as
  `restored(image, timings)`, before any request; the driver shows it and, the engine being compiled already, asks for the next
  frame without a fresh start.
* Nobody listening: unless the supervisor owns the service (`LEVITY_SKY_SERVICE_SUPERVISED=1`, set by `LevityDash-run`), the client
  starts one, detached (`start_new_session`, output to `sky-service.log` in the service folder) so it outlives this process. If it
  cannot be started, or nothing answers in `START_WAIT` seconds, `unreachable(reason)` fires and the driver falls back to the
  render thread. `failed(reason)` is the engine itself not working (the driver gives the cloud sky up, as with a thread).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtNetwork import QLocalSocket

from . import skywire
from .skythread import backendChoice, log

__all__ = ['SkyServiceClient', 'hostChoice']

HOSTS = ('thread', 'service')
BACKOFF = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 15.0)
START_WAIT = 60.0  # seconds after starting a service of our own that it may take to listen (it imports the app first)
STUCK = 60.0  # a request this long unanswered on an open connection: the service is hung, reconnect
IDLE_EXIT = 1800.0  # a service we start leaves after this long with no client (`LEVITY_SKY_SERVICE_IDLE`)
PREMULTIPLIED = QImage.Format.Format_RGBA8888_Premultiplied
_graveyard: list = []  # sockets let go of inside their own signals, until the next turn of the event loop


def hostChoice(value) -> str:
	"""`thread` or `service` from a setting (anything else warns once and is `service`)."""
	text = str(value or 'service').strip().lower()
	if text not in HOSTS:
		log.warning(f'[Sky] cloud-gpu-host = {value!r} is not one of {", ".join(HOSTS)}; using service')
		return 'service'
	return text


def supervised() -> bool:
	return os.environ.get('LEVITY_SKY_SERVICE_SUPERVISED', '').lower() in ('1', 'true', 'yes', 'on')


class SkyServiceClient(QObject):
	started = Signal(object)  # info dict: the engine is up (warm: at once after connecting)
	sky = Signal(object, object)
	trails = Signal(object, object)
	failed = Signal(str)
	restored = Signal(object, object)  # the service's last picture, handed over on a warm connect
	connected = Signal(object)  # the hello answer
	disconnected = Signal(str)
	unreachable = Signal(str)

	def __init__(self, backend: str = 'rhi', parent=None, spawn: bool | None = None, session=None):
		"""`session`: the window's stable name for the service (a string, or a callable asked at each connect, since the dashboard may load
		after the client is made); None is a name of this process's own."""
		super().__init__(parent)
		self.sessionName = session
		self.session = ''
		self.backend = backendChoice(backend)
		self.info: dict = {}
		self.ready = False
		self.dead = False
		self.skyBusy = False
		self.trailsBusy = False
		self.servicePid = 0
		self.warm = False
		self.connectedAt = 0.0
		self.process = None  # the service this client started, if it did
		self._spawn = (not supervised()) if spawn is None else spawn
		self._spawned = 0
		self._firstSpawn = 0.0
		self._waitSince = 0.0
		self._everConnected = False
		self._socket = None
		self._reader = skywire.Reader()
		self._frames = skywire.FrameReader()
		self._nonce = uuid.uuid4().hex[:8]
		self._serverGround = None
		self._groundCpu = False
		self._counter = 0
		self._sent = {'sky': 0.0, 'trails': 0.0}
		self._attempt = 0
		self._stopped = False
		self._announcedLoss = False
		self._announcedWait = False
		self._began = False
		self._connecting = False
		self._retry = QTimer(self)
		self._retry.setSingleShot(True)
		self._retry.timeout.connect(self._connect)
		self._watchdog = QTimer(self)
		self._watchdog.setInterval(5000)
		self._watchdog.timeout.connect(self._stuck)

	# -- the connection -------------------------------------------------------------------------------------------

	def begin(self) -> None:
		if self._began:
			return
		self._began = True
		self._watchdog.start()
		self._connect()

	def _connect(self) -> None:
		if self._stopped or self.dead or self._connecting or self._socket is not None:
			return
		self._connecting = True
		socket = QLocalSocket(self)
		self._socket = socket
		self._reader = skywire.Reader()
		socket.connected.connect(self._onConnected)
		socket.readyRead.connect(self._onRead)
		socket.disconnected.connect(lambda s=socket: self._lost(s, 'the service closed the connection'))
		socket.errorOccurred.connect(lambda error, s=socket: self._error(s, error))
		socket.connectToServer(skywire.socketName())

	def _drop(self, socket) -> None:
		"""Let go of a socket. This may run inside that socket's own signal (`readyRead` -> a picture -> the driver stops us), so it
		is not deleted here: it leaves its parent, waits in `_graveyard` and goes on the next turn of the event loop."""
		if socket is self._socket:
			self._socket = None
		try:
			socket.blockSignals(True)
			socket.abort()
			socket.setParent(None)
		except RuntimeError:  # already deleted
			return
		_graveyard.append(socket)
		QTimer.singleShot(0, lambda: _graveyard.remove(socket) if socket in _graveyard else None)

	def _error(self, socket, error) -> None:
		if socket is not self._socket:
			return
		if self._connecting:  # nobody there (or refusing)
			self._connecting = False
			self._drop(socket)
			self._nobody()
		else:
			self._lost(socket, f'the connection failed ({socket.errorString()})')

	def _nobody(self) -> None:
		now = time.monotonic()
		if self._waitSince == 0.0:
			self._waitSince = now
		if self.process is not None and self.process.poll() is not None:
			code, self.process = self.process.returncode, None
			log.warning(f'cloud sky service: the one this display started has exited ({code}); see sky-service.log in {skywire.serviceDir()}')
		if self._spawn:
			if self.process is None:
				if self._spawned >= (6 if self._everConnected else 3):
					if not self._everConnected:
						self._unreachable('the sky service did not stay up')
						return
				else:
					self._start()
			elif not self._everConnected and now - self._firstSpawn > START_WAIT:
				self._unreachable(f'the sky service did not listen within {START_WAIT:.0f} s')
				return
		elif not self._announcedWait and now - self._waitSince > START_WAIT:
			self._announcedWait = True
			log.warning('cloud sky service: nobody is listening yet; the supervisor starts it. The sky is the plain ground until then')
		self._schedule()

	def _schedule(self) -> None:
		delay = BACKOFF[min(self._attempt, len(BACKOFF) - 1)]
		self._attempt += 1
		try:
			self._retry.start(round(delay * 1000))
		except RuntimeError:
			pass  # the client is being deleted

	def _start(self) -> None:
		"""Start the service detached, so it outlives this process."""
		self._spawned += 1
		self._firstSpawn = time.monotonic()
		try:
			folder = skywire.serviceDir()
			logPath = folder / 'sky-service.log'
			if logPath.exists() and logPath.stat().st_size > 5 * 1024 * 1024:
				logPath.replace(logPath.with_suffix('.log.1'))
			output = open(logPath, 'ab')
			idle = float(os.environ.get('LEVITY_SKY_SERVICE_IDLE', IDLE_EXIT))
			env = dict(os.environ)
			for name in ('LEVITYDASH_CONFIG_DEBUG', 'LEVITYDASH_CONFIG_SEED'):
				env.pop(name, None)
			sky = skywire.skySection()  # the engine settings of [Sky] (the environment outranks them): a service started here is configured as the supervisor's is
			env.update(skywire.engineEnv(sky))
			self.process = subprocess.Popen(skywire.serviceCommand(self.backend, idle, skywire.engineName(sky)), stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
			                                start_new_session=True, env=env, close_fds=True)
			output.close()
			log.warning(f'cloud sky service: nobody was listening; started one (pid {self.process.pid}, output {logPath}). It outlives this display '
			            f'and leaves after {idle / 60:.0f} minutes with no client')
		except Exception as error:  # noqa: BLE001
			self._unreachable(f'the sky service could not be started: {error!r}')

	def _unreachable(self, reason: str) -> None:
		if self._stopped or self.dead:
			return
		self.dead = True
		self._retry.stop()
		self._watchdog.stop()
		self.unreachable.emit(reason)

	def _onConnected(self) -> None:
		self._connecting = False
		name = self.sessionName() if callable(self.sessionName) else self.sessionName
		self._send({'type': 'hello', 'protocol': skywire.PROTOCOL, 'backend': self.backend, 'pid': os.getpid(), 'session': str(name) if name else f'pid-{os.getpid()}'})

	def _lost(self, socket, reason: str) -> None:
		if socket is not self._socket:
			return
		was = self.ready or self.servicePid
		self._drop(socket)
		self._connecting = False
		self.ready = False
		self.skyBusy = self.trailsBusy = False
		self._serverGround = None
		self._frames.close()
		self._waitSince = 0.0
		if self._stopped or self.dead:
			return
		if was and not self._announcedLoss:
			self._announcedLoss = True
			log.warning(f'cloud sky service (pid {self.servicePid}): {reason}; the sky keeps its last picture and reconnects')
			try:
				self.disconnected.emit(reason)
			except RuntimeError:
				pass  # the client is being deleted
		self.servicePid = 0
		self._attempt = 0
		self._schedule()

	def _stuck(self) -> None:
		now = time.monotonic()
		for kind in ('sky', 'trails'):
			busy = self.skyBusy if kind == 'sky' else self.trailsBusy
			if busy and now - self._sent[kind] > STUCK and self._socket is not None:
				self._lost(self._socket, f'no answer to a {kind} request in {STUCK:.0f} s (the service is hung)')
				return

	# -- messages in ----------------------------------------------------------------------------------------------

	def _onRead(self) -> None:
		socket = self._socket
		if socket is None:
			return
		for header, payload in self._reader.feed(bytes(socket.readAll())):
			if self._socket is not socket:
				return
			self._handle(header, payload)

	def _handle(self, header: dict, payload: bytes) -> None:
		kind = header.get('type')
		if kind == 'hello':
			self._hello(header)
		elif kind == 'started':
			self.info = dict(header.get('info') or {})
			self.ready = True
			self.started.emit(self.info)
		elif kind == 'frame':
			self._frame(header)
		elif kind == 'need-ground':
			self._serverGround = None
			self.skyBusy = False
		elif kind == 'busy':
			if header.get('kind') == 'trails':
				self.trailsBusy = False
			else:
				self.skyBusy = False
		elif kind == 'failed':
			self.dead = True
			self.ready = False
			self.skyBusy = self.trailsBusy = False
			self._retry.stop()
			self.failed.emit(str(header.get('reason', '?')))

	def _hello(self, header: dict) -> None:
		if header.get('error'):
			self._unreachable(f'the sky service speaks protocol {header.get("protocol")}, this display {skywire.PROTOCOL}; restart the service')
			return
		self.servicePid = int(header.get('pid', 0))
		self.session = str(header.get('session') or '')
		self.warm = bool(header.get('warm'))
		self.info = dict(header.get('info') or {})
		self.connectedAt = time.perf_counter()
		self._everConnected = True
		self._attempt = 0
		self._announcedLoss = False
		self._serverGround = header.get('groundKey')
		log.warning(f'cloud sky service: connected to pid {self.servicePid}, backend {header.get("backend")}, session {self.session!r}, '
		            f'{"warm session (picture and sky kept)" if self.warm else "new session, engine up" if header.get("ready") else "engine starting"}, ground held: {"yes" if self._serverGround else "no"}'
		            + (f', last picture {header["last"]["w"]}x{header["last"]["h"]}' if header.get('last') else ''))
		self.connected.emit(header)
		if self._groundCpu:
			self._send({'type': 'ground-cpu', 'on': True})
		last = header.get('last')
		if last:
			image, timings = self._read(last)
			if image is not None:
				self.restored.emit(image, timings)
		if header.get('ready'):
			self.ready = True
			self.started.emit(dict(self.info, warm=self.warm))

	def _read(self, notice: dict):
		started = time.perf_counter()
		try:
			image = self._frames.read(notice['path'], notice['slot'], notice['frameId'], notice['nbytes'],
			                          lambda view: QImage(view, notice['w'], notice['h'], notice['w'] * 4, PREMULTIPLIED).copy())
			self._frames.release(notice['path'])
		except Exception as error:  # noqa: BLE001 - a file already gone: the next frame is a new one
			log.debug(f'cloud sky service: could not read a frame: {error!r}')
			image = None
		timings = dict(notice.get('timings') or {})
		timings['transport'] = (time.perf_counter() - started) * 1000
		if 'origin' in timings:
			timings['origin'] = tuple(timings['origin'])
		timings.setdefault('record', 0.0)
		if image is not None and timings.get('openSky'):
			# The side view's alpha channel is not opacity but how much open sky each pixel has left (255: no cloud). Take it off as the stars' mask;
			# the picture itself is opaque.
			timings['openSky'] = image.convertToFormat(QImage.Format.Format_Alpha8)
			image.reinterpretAsFormat(QImage.Format.Format_RGBA8888)
			image = image.convertToFormat(QImage.Format.Format_RGBX8888)  # (sets every alpha to 255 and leaves the colours alone)
			image.reinterpretAsFormat(PREMULTIPLIED)
		return image, timings

	def _frame(self, notice: dict) -> None:
		kind = notice.get('kind')
		image, timings = self._read(notice)
		if kind == 'trails':
			self.trailsBusy = False
			if image is not None:
				self.trails.emit(image, timings)
		else:
			self.skyBusy = False
			if image is not None:
				self.sky.emit(image, timings)

	# -- messages out ---------------------------------------------------------------------------------------------

	def _send(self, header: dict, payload=b'') -> bool:
		socket = self._socket
		if socket is None or socket.state() != QLocalSocket.LocalSocketState.ConnectedState:
			return False
		socket.write(skywire.pack(header, payload))
		return True

	def _id(self) -> int:
		self._counter += 1
		return self._counter

	def requestSky(self, pixels, data, ground, groundKey, alpha, debug=0) -> bool:
		"""Ask for a cloud frame; False (nothing sent) while not connected or a frame is still in flight."""
		if not self.ready or self.dead or self.skyBusy:
			return False
		key = f'{self._nonce}:{groundKey}'
		header = {'type': 'sky', 'id': self._id(), 'pixels': list(pixels), 'data': [list(v) for v in data], 'alpha': float(alpha), 'groundKey': key,
		          'debug': debug, 'ground': key != self._serverGround}
		payload = b''
		if header['ground']:
			if ground.format() != PREMULTIPLIED:
				ground = ground.convertToFormat(PREMULTIPLIED)
			header['groundSize'] = [ground.width(), ground.height()]
			payload = memoryview(ground.constBits())[:ground.sizeInBytes()]
		if not self._send(header, payload):
			return False
		if header['ground']:
			self._serverGround = key
		self.skyBusy = True
		self._sent['sky'] = time.monotonic()
		return True

	def requestTrails(self, window, scale, segments, box) -> bool:
		if not self.ready or self.dead or self.trailsBusy:
			return False
		header = {'type': 'trails', 'id': self._id(), 'window': list(window), 'scale': float(scale), 'box': list(box), 'segments': [list(s) for s in segments]}
		if not self._send(header):
			return False
		self.trailsBusy = True
		self._sent['trails'] = time.monotonic()
		return True

	def setGroundOnCpu(self, on: bool) -> None:
		self._groundCpu = bool(on)
		self._send({'type': 'ground-cpu', 'on': bool(on)})

	def quitService(self) -> None:
		"""Ask the service to leave (a probe or a test that started its own)."""
		self._send({'type': 'quit'})

	def stop(self, wait_ms: int = 0) -> bool:
		"""Leave the service running; this client is done."""
		self._stopped = True
		self.dead = True
		self.ready = False
		self._retry.stop()
		self._watchdog.stop()
		if self._socket is not None:
			socket = self._socket
			self._drop(socket)
		self._frames.close()
		return True
