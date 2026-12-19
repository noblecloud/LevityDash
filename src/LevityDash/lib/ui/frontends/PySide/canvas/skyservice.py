"""The cloud sky as a service: a headless process that holds the render engine (`skythread.py`'s `rhi` or `gl` worker) and its
accumulated sky, and draws for whichever frontend asks (`[Sky] cloud-gpu-host = service`, `skyclient.py`).

Why a process of its own: the engine's shader compile, the GPU frames and the read-backs then cost the display's process nothing,
not even the GIL; a frontend restart (frequent while working, rare otherwise) reconnects to an engine that is already compiled and
gets the last picture at once; and a driver that hangs takes down only this process (the display keeps its last picture and the
client reconnects).

    python -P skyservice.py [--backend rhi|gl] [--idle-exit SECONDS]

It is run as a script on purpose: the first lines set the environment (a throwaway LevityDash config, plain logging, no Dock icon)
*before* LevityDash is imported, since the package builds the QApplication and the config at import time. The service reads none of
your config and writes none. Importing this module (the tests do) changes nothing.

Sessions: every window (`session` in the client's hello: the user and the dashboard file) has a session of its own in the engine, with
its ground, its accumulated sky (the canvases, or the GL target), its trail canvas and its last picture. The compiled engine, the
painter and the shader are shared. Before sessions the engine kept one accumulated sky and one ground for everyone, so two displays of
the same size (the board and a whole-screen map) lerped each other's sky and ground into the picture (the board went dim). A client that
comes back under the same key gets its session, picture included, back warm; one that stays away `SESSION_IDLE` seconds
(`LEVITY_SKY_SESSION_IDLE`, default 600) is freed.

One service per user: a lock file (`skywire.lockPath`) keeps a second one from starting, and the socket is `skywire.socketName()`
(`<user cache dir>/sky/sky.sock`, or `LEVITY_SKY_SERVICE_DIR`). The message set and the shared memory ring of frames are described
in `skywire.py`. Under `LevityDash-run` the supervisor starts it (`devtools/supervisor.py`), otherwise the first frontend that finds
nobody listening does, detached, with `--idle-exit` (default 30 minutes with no client, `LEVITY_SKY_SERVICE_IDLE`).

Logging, at WARNING so a display that logs only warnings shows it: the socket, each engine's driver strings and set-up and compile
time, the first frame, each client that connects (warm or cold) and leaves, and with `LEVITY_CLOUD_GPU_LOG=1` once a minute the
average render, read-back and ring-write ms and the request-to-notice time of both streams.
"""
from __future__ import annotations

import os
import sys
import time

if __name__ == '__main__':
	_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]  # the app's option parser reads sys.argv at import
	os.environ['LEVITYDASH_CONFIG_DEBUG'] = '1'  # a temp config: this process reads and writes none of yours
	os.environ.pop('LEVITYDASH_CONFIG_SEED', None)
	os.environ.setdefault('LEVITY_LOG_PLAIN', '1')
	os.environ.setdefault('QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM', '1')  # no Dock icon for a helper
	os.environ.pop('LEVITY_CLOUD_GPU_HOST', None)
	_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), *(['..'] * 6)))
	if os.path.isdir(os.path.join(_SRC, 'LevityDash')) and _SRC not in sys.path:
		sys.path.append(_SRC)

import argparse
import signal
from collections import deque

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QImage
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from LevityDash.lib.ui.frontends.PySide.canvas import skythread, skywire

log = skythread.log
PREMULTIPLIED = QImage.Format.Format_RGBA8888_Premultiplied


def _flag(name: str) -> bool:
	return os.environ.get(name, '').lower() in ('1', 'true', 'yes', 'on')


class Client:
	"""One connected frontend."""

	def __init__(self, socket: QLocalSocket):
		self.socket = socket
		self.reader = skywire.Reader()
		self.engine = None
		self.session = None
		self.pid = 0
		self.since = time.monotonic()
		self.waiting = False  # told the engine was not up yet: owed a `started`

	def send(self, header: dict, payload=b'') -> None:
		if self.socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
			self.socket.write(skywire.pack(header, payload))


SESSION_IDLE = float(os.environ.get('LEVITY_SKY_SESSION_IDLE', 600.0))


class Session:
	"""One window's state in an engine: see the module docstring."""

	def __init__(self, key: str):
		self.key = key
		self.ground = None  # (key, QImage)
		self.last = None  # the newest cloud frame, a QImage (premultiplied), kept to hand over to a client that comes back
		self.client = None
		self.frames = 0
		self.idleSince = time.monotonic()


class Engine(QObject):
	"""One backend's render thread, its kept ground, its two frame rings and the last picture; shared by every client."""

	def __init__(self, service: 'Service', backend: str):
		super().__init__(service)
		self.service = service
		self.backend = backend
		self.thread = skythread.SkyThread(backend, self)
		self.thread.started.connect(self._started)
		self.thread.sky.connect(self._sky)
		self.thread.trails.connect(self._trails)
		self.thread.failed.connect(self._failed)
		self.rings = {'sky': skywire.FrameRing(f'{backend}-sky'), 'trails': skywire.FrameRing(f'{backend}-trails')}
		self.sessions: dict[str, Session] = {}
		self.info: dict = {}
		self.ready = False
		self.dead = False
		self.reason = ''
		self.pending = {'sky': {}, 'trails': {}}  # kind -> {session key: (client, message)}: each window's newest request, oldest first
		self.inflight = {'sky': None, 'trails': None}  # (client, id, started, session key)
		self.frames = 0
		self.beganAt = time.perf_counter()
		self.sums: dict = {}
		self.thread.begin()

	# -- the engine's answers -----------------------------------------------------------------------------------

	def _started(self, info):
		self.ready = True
		self.info = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in info.items() if isinstance(v, (str, int, float, bool))}
		log.warning(f'cloud sky service: {self.backend} engine up after {(time.perf_counter() - self.beganAt) * 1000:.0f} ms: '
		            + ', '.join(f'{k} {v}' for k, v in self.info.items()))
		for client in list(self.service.clients):
			if client.engine is self and client.waiting:
				client.waiting = False
				client.send({'type': 'started', 'info': self.info})
		self.pump()

	def _failed(self, reason):
		self.dead = True
		self.reason = reason
		log.warning(f'cloud sky service: the {self.backend} engine failed: {reason}')
		for client in list(self.service.clients):
			if client.engine is self:
				client.send({'type': 'failed', 'reason': reason})
		self.pending = {'sky': {}, 'trails': {}}
		self.inflight = {'sky': None, 'trails': None}

	def _note(self, kind: str, timings: dict, written: float, started: float) -> None:
		# 'light' is present only on a frame that rebaked the light cache, so its count in the report is the rebake count.
		for name, value in (('render', timings.get('render', 0.0)), ('readback', timings.get('readback', 0.0)), ('ring', written),
		                    ('request-to-notice', (time.perf_counter() - started) * 1000), *((('light', timings['light']),) if 'light' in timings else ())):
			total, count = self.sums.get(f'{kind}-{name}', (0.0, 0))
			self.sums[f'{kind}-{name}'] = (total + value, count + 1)

	def _deliver(self, kind: str, image: QImage, timings: dict) -> None:
		inflight, self.inflight[kind] = self.inflight[kind], None
		started = inflight[2] if inflight else time.perf_counter()
		if image.format() != PREMULTIPLIED:
			image = image.convertToFormat(PREMULTIPLIED)
		before = time.perf_counter()
		pixels = memoryview(image.constBits())[:image.sizeInBytes()]
		try:
			slot = self.rings[kind].write(pixels)
		finally:
			pixels.release()
		written = (time.perf_counter() - before) * 1000
		notice = dict(slot, type='frame', kind=kind, id=inflight[1] if inflight else None, w=image.width(), h=image.height(),
		              timings={k: v for k, v in timings.items() if isinstance(v, (int, float)) or k == 'origin'})
		notice['timings']['ring'] = written
		if kind == 'sky':
			session = self.sessions.get(inflight[3]) if inflight else None
			if session is not None:
				session.last = image
				session.frames += 1
			if self.frames == 0:
				log.warning(f'cloud sky service: {self.backend} first frame {image.width()}x{image.height()}: render {timings.get("render", 0):.0f} ms '
				            f'(the shader compiles here), readback {timings.get("readback", 0):.0f} ms, request to notice {(time.perf_counter() - started) * 1000:.0f} ms')
			self.frames += 1
		self._note(kind, timings, written, started)
		if inflight is not None and inflight[0] in self.service.clients:
			inflight[0].send(notice)
		self.pump()

	def _sky(self, image, timings):
		self._deliver('sky', image, timings)

	def _trails(self, image, timings):
		self._deliver('trails', image, timings)

	# -- the requests ---------------------------------------------------------------------------------------------

	def session(self, key: str) -> Session:
		session = self.sessions.get(key)
		if session is None:
			session = self.sessions[key] = Session(key)
		return session

	def submit(self, kind: str, client: Client, message: dict, payload: bytes) -> None:
		if self.dead:
			client.send({'type': 'failed', 'reason': self.reason})
			return
		session = self.session(client.session)
		if kind == 'sky':
			w, h = message['pixels']
			if message.get('ground'):
				gw, gh = message.get('groundSize', (w, h))
				image = QImage(payload, gw, gh, gw * 4, PREMULTIPLIED).copy()
				session.ground = (message['groundKey'], image)
			elif session.ground is None or session.ground[0] != message['groundKey']:
				client.send({'type': 'need-ground', 'id': message['id']})
				return
		queue = self.pending[kind]
		old = queue.pop(session.key, None)  # a newer request of this window replaces its older one, and goes to the back of the line
		if old is not None and old[0] is not client:
			old[0].send({'type': 'busy', 'kind': kind, 'id': old[1]['id']})
		queue[session.key] = (client, message)
		self.pump()

	def pump(self) -> None:
		if not self.ready or self.dead:
			return
		for kind in ('sky', 'trails'):
			queue = self.pending[kind]
			while self.inflight[kind] is None and queue:
				key = next(iter(queue))
				client, message = queue.pop(key)
				session = self.sessions.get(key)
				if client not in self.service.clients or session is None:
					continue
				if kind == 'sky':
					data = tuple(tuple(v) for v in message['data'])
					sent = self.thread.requestSky(tuple(message['pixels']), data, session.ground[1], session.ground[0], message['alpha'], message.get('debug', 0), key)
				else:
					segments = [(tuple(d1), tuple(d2), tuple(d3), tuple(d4), lineWidth, tuple(a), tuple(b)) for d1, d2, d3, d4, lineWidth, a, b in message['segments']]
					sent = self.thread.requestTrails(tuple(message['window']), message['scale'], segments, tuple(message['box']), key)
				if sent:
					self.inflight[kind] = (client, message['id'], time.perf_counter(), key)
				else:
					client.send({'type': 'busy', 'kind': kind, 'id': message['id']})

	def forget(self, client: Client) -> None:
		for kind in ('sky', 'trails'):
			for key in [k for k, (c, _m) in self.pending[kind].items() if c is client]:
				del self.pending[kind][key]

	def freeIdle(self, now: float, idle: float) -> None:
		"""Drop the sessions nobody has come back to in `idle` seconds."""
		for key, session in list(self.sessions.items()):
			if session.client is None and now - session.idleSince > idle:
				del self.sessions[key]
				self.thread.dropSession(key)
				log.warning(f'cloud sky service: session {key!r} idle for {idle:.0f} s; freed ({len(self.sessions)} left)')

	def handOver(self, session: Session):
		"""This session's last picture written into the ring again, as a notice a reconnecting client reads; None without one."""
		image = session.last
		if image is None or image.isNull():
			return None
		pixels = memoryview(image.constBits())[:image.sizeInBytes()]
		try:
			slot = self.rings['sky'].write(pixels)
		finally:
			pixels.release()
		return dict(slot, type='frame', kind='sky', id=None, w=image.width(), h=image.height(), timings={'restored': 1})

	def report(self) -> str:
		line = ', '.join(f'{name} {total / count:.1f} ms avg over {count}' for name, (total, count) in sorted(self.sums.items()) if count)
		self.sums.clear()
		return line

	def stop(self) -> None:
		self.thread.stop(2000)
		for ring in self.rings.values():
			ring.close()


class Service(QObject):
	def __init__(self, idleExit: float = 0.0, parent=None):
		super().__init__(parent)
		self.idleExit = idleExit
		self.clients: list[Client] = []
		self.engines: dict[str, Engine] = {}
		self.quitting = False
		self.lastClient = time.monotonic()
		self.server = QLocalServer(self)
		self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
		self.server.newConnection.connect(self._accept)
		self._watch = QTimer(self)
		self._watch.setInterval(250)
		self._watch.timeout.connect(self._tick)
		self._minute = QTimer(self)
		self._minute.setInterval(60_000)
		self._minute.timeout.connect(self._logTimings)

	def listen(self) -> bool:
		name = skywire.socketName()
		QLocalServer.removeServer(name)  # a stale socket file of a dead service (the lock says nobody else holds it)
		if not self.server.listen(name):
			log.warning(f'cloud sky service: cannot listen on {name}: {self.server.errorString()}')
			return False
		self._watch.start()
		if _flag('LEVITY_CLOUD_GPU_LOG'):
			self._minute.start()
		return True

	def _tick(self) -> None:  # also gives Python a chance to run a signal handler
		if self.quitting:
			return
		for engine in self.engines.values():
			engine.freeIdle(time.monotonic(), SESSION_IDLE)
		if self.clients:
			self.lastClient = time.monotonic()
		elif self.idleExit > 0 and time.monotonic() - self.lastClient > self.idleExit:
			log.warning(f'cloud sky service: no client for {self.idleExit:.0f} s; leaving')
			self.quit()

	def _logTimings(self) -> None:
		for engine in self.engines.values():
			line = engine.report()
			if line:
				log.warning(f'cloud sky service {engine.backend}, last minute: {line}')

	def _accept(self) -> None:
		while self.server.hasPendingConnections():
			socket = self.server.nextPendingConnection()
			client = Client(socket)
			self.clients.append(client)
			socket.readyRead.connect(lambda c=client: self._read(c))
			socket.disconnected.connect(lambda c=client: self._gone(c))

	def _gone(self, client: Client) -> None:
		if client not in self.clients:
			return
		self.clients.remove(client)
		self.lastClient = time.monotonic()
		if client.engine is not None:
			client.engine.forget(client)
			session = client.engine.sessions.get(client.session)
			if session is not None and session.client is client:
				session.client = None
				session.idleSince = time.monotonic()
			log.warning(f'cloud sky service: client {client.pid or "?"} (session {client.session!r}) left after {time.monotonic() - client.since:.0f} s ({len(self.clients)} left)')
		client.socket.deleteLater()

	def _read(self, client: Client) -> None:
		try:
			for header, payload in client.reader.feed(bytes(client.socket.readAll())):
				self._handle(client, header, payload)
		except Exception as error:  # noqa: BLE001 - a bad client never takes the service down
			log.warning(f'cloud sky service: dropping a client after a bad message: {error!r}')
			client.socket.abort()

	def _handle(self, client: Client, header: dict, payload: bytes) -> None:
		kind = header.get('type')
		if kind == 'hello':
			self._hello(client, header)
		elif client.engine is None:
			return
		elif kind in ('sky', 'trails'):
			client.engine.submit(kind, client, header, payload)
		elif kind == 'ground-cpu':
			client.engine.thread.setGroundOnCpu(bool(header.get('on')))
		elif kind == 'quit':
			log.warning(f'cloud sky service: asked to quit by client {client.pid}')
			QTimer.singleShot(50, self.quit)

	def _hello(self, client: Client, header: dict) -> None:
		client.pid = int(header.get('pid', 0))
		if header.get('protocol') != skywire.PROTOCOL:
			client.send({'type': 'hello', 'protocol': skywire.PROTOCOL, 'pid': os.getpid(), 'error': 'protocol'})
			return
		backend = skythread.backendChoice(header.get('backend'))
		engine = self.engines.get(backend)
		if engine is not None and engine.dead:
			engine.stop()
			engine = None  # a client that comes back after a failure gets another try
		if engine is None:
			engine = self.engines[backend] = Engine(self, backend)
		client.engine = engine
		key = str(header.get('session') or f'pid-{client.pid}')
		holder = engine.sessions.get(key)
		if holder is not None and holder.client is not None and holder.client is not client and holder.client.pid != client.pid:
			key = f'{key}#{client.pid}'  # another live process already shows this window's key: its own session, not a shared one
		session = engine.session(key)
		session.client = client
		client.session = key
		warm = session.last is not None  # this window has a picture and a sky kept: a reconnect, not a fresh start
		client.waiting = not engine.ready
		last = engine.handOver(session) if engine.ready else None
		log.warning(f'cloud sky service: client {client.pid} connected for {backend}, session {key!r}: engine {"up" if engine.ready else "starting"}, '
		            f'session {"warm" if warm else "new"}' + (f', last picture {last["w"]}x{last["h"]} handed over' if last else '')
		            + f' ({len(self.clients)} client(s), {len(engine.sessions)} session(s))')
		client.send({'type': 'hello', 'protocol': skywire.PROTOCOL, 'pid': os.getpid(), 'backend': backend, 'ready': engine.ready, 'warm': warm, 'info': engine.info,
		             'groundKey': session.ground[0] if session.ground else None, 'last': last, 'session': key})
		if engine.dead:
			client.send({'type': 'failed', 'reason': engine.reason})

	def quit(self) -> None:
		if self.quitting:
			return
		self.quitting = True
		for engine in self.engines.values():
			engine.stop()
		self.server.close()
		from PySide6.QtCore import QCoreApplication
		QCoreApplication.quit()


def _cleanStale() -> None:
	"""Frame files of services that are gone (a killed one cannot unlink its own)."""
	for path in skywire.serviceDir().glob('frames-*.bin'):
		try:
			pid = int(path.name.split('-')[1])
			os.kill(pid, 0)
		except (ValueError, IndexError, ProcessLookupError):
			path.unlink(missing_ok=True)
		except PermissionError:
			pass


def main(argv=None) -> int:
	parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
	parser.add_argument('--backend', default=None, help='start this engine at once (rhi | gl) instead of at the first client')
	parser.add_argument('--idle-exit', type=float, default=0.0, help='leave after this many seconds with no client (0: never)')
	args = parser.parse_args(_ARGV if argv is None else argv)
	lock = None
	try:
		import fcntl
		lock = open(skywire.lockPath(), 'w')
		fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
	except ImportError:
		pass  # no flock on this platform: the listen below still refuses a second one
	except OSError:
		log.warning('cloud sky service: another one is running; leaving')
		return 0
	from PySide6.QtCore import QCoreApplication
	app = QCoreApplication.instance()
	_cleanStale()
	service = Service(args.idle_exit)
	from LevityDash.lib.ui.frontends.PySide import memwatch
	service.memWatch = memwatch.install(None, 'skyservice')  # LEVITY_MEMWATCH=/dir, as the display's
	if not service.listen():
		return 1
	log.warning(f'cloud sky service: pid {os.getpid()} listening on {skywire.socketName()}, '
	            f'platform {app.platformName() if hasattr(app, "platformName") else "?"}' + (f', leaves after {args.idle_exit:.0f} s without a client' if args.idle_exit else ''))
	quality = (os.environ.get('LEVITY_CLOUD_QUALITY') or '').strip().lower()
	if quality and quality != 'high':
		log.warning(f'cloud sky service: [Sky] cloud-quality = {quality} is ignored by this (Python) engine, which renders what the shader has always rendered; it applies to sky-engine = wgpu')
	if args.backend:
		service.engines[skythread.backendChoice(args.backend)] = Engine(service, skythread.backendChoice(args.backend))
	for number in (signal.SIGTERM, signal.SIGINT):
		signal.signal(number, lambda *_: service.quit())
	code = app.exec()
	service.quit()
	if lock is not None:
		lock.close()
	return code or 0


if __name__ == '__main__':
	status = main()
	sys.stdout.flush()
	sys.stderr.flush()
	os._exit(status)  # a thread stuck in a driver cannot be joined
