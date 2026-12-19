"""Run the backend and the frontend together, and keep them running.

``backend_watch`` supervises the backend alone and gates every restart on the
test suite, which is what you want while editing code. This is the deployed
counterpart: the room display wants *both* processes up, restarted when either
one dies and when the source changes, with no test gate - the tests already ran
before the code was pushed.

Ordering matters. In ``mode=remote`` the frontend is useless without a backend
to connect to, so the backend starts first and the frontend waits until its
port actually accepts a connection. In ``mode=live`` there is no separate
backend at all (the frontend runs the plugins itself), and starting one anyway
would run every plugin twice - so the mode is read from the config and the
backend is skipped.

⚠️ The frontend is a GUI process and inherits this process's GUI session, so
this must be launched from a terminal *on the machine with the display* (or
from a LaunchAgent). Started over plain SSH it will supervise a frontend that
can never open a window.

Sky service: with `[Sky] clouds` and `cloud-gpu` on (and `cloud-gpu-host` not `thread`) it also keeps the sky service
(`canvas/skyservice.py`) up, as the history database is: not restarted by a change to the app, only to its own files.

Launch: ``LevityDash-run`` (or ``python -m LevityDash.devtools.supervisor``).
Status API on ``http://127.0.0.1:8668`` by default
(``LEVITYDASH_SUPERVISOR_HOST``/``_PORT``, or ``--host``/``--port``) -
``GET /health`` (plain 200/503) and ``GET /status`` (full JSON state).

Pure asyncio, no Qt: the children host their own event loops, this process only
starts, watches and reaps them.
"""
import argparse
import asyncio
import configparser
import tomllib
import os
import signal
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import watchfiles
from aiohttp import web

from qolkit.hotkeys import CTRL_R, HotkeyListener

from LevityDash.devtools.history_server import readHistoryConfig, serverCommand

__all__ = ['cli']

DEFAULT_DEBOUNCE_MS = 2000
DEFAULT_STATUS_HOST = '127.0.0.1'
DEFAULT_STATUS_PORT = 8668
DEFAULT_BACKEND_HOST = '127.0.0.1'
DEFAULT_BACKEND_PORT = 8667

#: A child that dies sooner than this after starting is treated as crash-looping
#: rather than as a one-off failure, and its restart is backed off.
HEALTHY_RUN_S = 20.0

#: Consecutive short-run failures after which a child is left down for a human.
#: A crash loop should not restart all night: it fills the log, heats the box and
#: buries the one line that explains it. ``POST /retry`` (or Ctrl+R) tries again.
MAX_FAILURES = 5

#: A child's .out file rolls over at this size, keeping this many older files.
#: Before 2026-10 it never rolled: lambda's backend.out reached 318 MB.
LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_BACKUPS = 3
BACKOFF_S = (1.0, 2.0, 5.0, 15.0, 30.0)

# src/LevityDash/devtools/supervisor.py -> repo root is 3 parents up.
REPO_ROOT = Path(__file__).resolve().parents[3]


def readBackendConfig() -> Dict[str, str]:
	"""``[Backend]`` from the real config, without importing LevityDash.

	Importing the package pulls in Qt and pins the config directory at import
	time; this tool only needs three strings, so it reads them the same way the
	app resolves the path (appdirs with the same appname/appauthor) and falls
	back to remote-mode defaults when there is no config yet.
	"""
	mode = os.environ.get('LEVITYDASH_BACKEND_MODE')
	found = {'mode': mode or 'remote', 'host': DEFAULT_BACKEND_HOST, 'port': str(DEFAULT_BACKEND_PORT)}
	try:
		from appdirs import AppDirs
		configDir = Path(AppDirs(appname='LevityDash', appauthor='LevityDash.app').user_config_dir)
		if (configDir / 'config.toml').is_file():
			with open(configDir / 'config.toml', 'rb') as file:
				backend = tomllib.load(file).get('Backend', {})
		else:  # a config from before TOML that has not been opened since
			parser = configparser.ConfigParser()
			parser.read(configDir / 'config.ini')
			backend = dict(parser['Backend']) if parser.has_section('Backend') else {}
		for key in ('mode', 'host', 'port'):
			if key in backend:
				found[key] = str(backend[key])
	except Exception as e:  # noqa: BLE001 - a missing/damaged config must not stop the launcher
		print(f'[run] could not read config ({e}); assuming mode=remote on {found["host"]}:{found["port"]}')
	# An explicit environment override outranks the file, as it does in the app.
	if mode:
		found['mode'] = mode
	return found


#: The sky service's own files: a change to one of these (and to nothing else) restarts it and leaves the frontend alone; a change to
#: any other `.py` restarts the frontend and the backend as before and leaves the service alone unless the file is also one it runs.
SKY_DIR = REPO_ROOT / 'src' / 'LevityDash' / 'lib' / 'ui' / 'frontends' / 'PySide'
SKY_SERVICE_ONLY = (SKY_DIR / 'canvas' / 'skyservice.py',)
SKY_SERVICE_SHARED = (SKY_DIR / 'canvas' / 'skywire.py', SKY_DIR / 'canvas' / 'skythread.py', SKY_DIR / 'canvas' / 'skydraw.py', SKY_DIR / 'cloudgpu.py')
SKY_SHADERS = SKY_DIR / 'canvas' / 'shaders'


def _skywire():
	"""`canvas/skywire.py` loaded from its file: it has no Qt and no LevityDash import, so the launcher parses the engine settings with the very code the app uses."""
	import importlib.util
	spec = importlib.util.spec_from_file_location('_levity_skywire', SKY_DIR / 'canvas' / 'skywire.py')
	module = importlib.util.module_from_spec(spec)
	sys.modules.setdefault('_levity_skywire', module)
	spec.loader.exec_module(module)
	return module


def skyServiceCommand(backend: str, engine: Optional[str] = None) -> list:
	"""The sky child's command: the Python service, or with `[Sky] sky-engine = wgpu` (`LEVITY_SKY_ENGINE`, or the older `LEVITY_SKY_BACKEND=wgpu`) the Rust one
	(`tools/skyrender`, `skyserve`; binary `LEVITY_SKYRENDER_BIN` or the release build in the repository). A missing binary falls back to the Python
	service with a warning, so a board never starts without a sky because of it."""
	if engine is None:
		engine = _skywire().engineName()
	if engine == 'wgpu':
		binary = Path(os.environ.get('LEVITY_SKYRENDER_BIN') or REPO_ROOT / 'tools' / 'skyrender' / 'target' / 'release' / 'skyserve').expanduser()
		if binary.exists():
			return [str(binary)]
		print(f'[run] sky-engine = wgpu but {binary} does not exist (cargo build --release in tools/skyrender); using the Python sky service')
	return [sys.executable, '-P', str(SKY_SERVICE_ONLY[0]), '--backend', backend]


def _truthy(value) -> bool:
	return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def readSkyConfig(configDir: Optional[Path] = None) -> Dict[str, object]:
	"""``[Sky]`` from the real config, without importing LevityDash: whether the cloud sky runs in the sky service process.

	`wanted` is true only with ``clouds = true``, ``cloud-gpu = true`` and ``cloud-gpu-host`` not ``thread`` (default ``service``);
	the environment (`LEVITY_CLOUDS`, `LEVITY_CLOUD_GPU`, `LEVITY_CLOUD_GPU_HOST`, `LEVITY_CLOUD_GPU_BACKEND`) outranks the file, as in the app.

	`engine`, `options` and `env` are the engine settings (`skywire.ENGINE_OPTIONS`: `sky-engine`, `engine-nice`, `engine-reproject`, ...): `env` is what the
	file adds to the sky child's environment (the child inherits the real environment, which outranks it)."""
	sky: dict = {}
	try:
		if configDir is None:
			from appdirs import AppDirs
			configDir = Path(AppDirs(appname='LevityDash', appauthor='LevityDash.app').user_config_dir)
		if (configDir / 'config.toml').is_file():
			with open(configDir / 'config.toml', 'rb') as file:
				sky = dict(tomllib.load(file).get('Sky', {}))
	except Exception as e:  # noqa: BLE001 - a missing/damaged config must not stop the launcher
		print(f'[run] could not read [Sky] from the config ({e}); no sky service')
	clouds = os.environ.get('LEVITY_CLOUDS') or sky.get('clouds', False)
	gpu = os.environ.get('LEVITY_CLOUD_GPU') or sky.get('cloud-gpu', False)
	host = str(os.environ.get('LEVITY_CLOUD_GPU_HOST') or sky.get('cloud-gpu-host') or 'service').strip().lower()
	backend = str(os.environ.get('LEVITY_CLOUD_GPU_BACKEND') or sky.get('cloud-gpu-backend') or 'rhi').strip().lower()
	draw = os.environ.get('LEVITY_CLOUD_DRAW') or sky.get('cloud-draw', True)
	wire = _skywire()
	return {'wanted': _truthy(clouds) and _truthy(gpu) and host != 'thread' and _truthy(draw), 'host': host, 'backend': backend,
	        'engine': wire.engineName(sky), 'options': wire.engineOptions(sky), 'env': wire.engineEnv(sky)}


@dataclass
class SupervisorState:
	state: str = 'starting'  # starting | running | restarting | degraded | stopped
	mode: str = 'remote'
	started_at: Optional[str] = None
	last_restart_at: Optional[str] = None
	last_restart_reason: Optional[str] = None
	debounce_ms: int = DEFAULT_DEBOUNCE_MS
	watch_paths: List[str] = field(default_factory=list)

	def to_dict(self) -> dict:
		return asdict(self)


class RotatingLog:
	"""An append-only text log that rolls over at a size, like `RotatingFileHandler`.

	`name.out` becomes `name.out.1`, that `.2`, and so on up to `backups`; the oldest
	is dropped. A file already over the limit when opened (left by an older
	supervisor, which never rotated) is rolled over first. `maxBytes` of 0 turns
	rotation off.
	"""

	def __init__(self, path: Path, maxBytes: int = 10 * 1024 * 1024, backups: int = 3):
		self.path = path
		self.maxBytes = maxBytes
		self.backups = max(backups, 1)
		self._fh = None
		self._size = 0

	def open(self) -> None:
		self.path.parent.mkdir(parents=True, exist_ok=True)
		if self.maxBytes and self.path.exists() and self.path.stat().st_size >= self.maxBytes:
			self._roll()
		self._fh = self.path.open('a', buffering=1, errors='replace')
		self._size = self._fh.tell()

	def write(self, text: str) -> None:
		if self.maxBytes and self._size >= self.maxBytes:
			self._fh.close()
			self._roll()
			self._fh = self.path.open('a', buffering=1, errors='replace')
			self._size = 0
		self._fh.write(text)
		self._size += len(text.encode(errors='replace'))

	def close(self) -> None:
		if self._fh is not None:
			self._fh.close()
			self._fh = None

	def _roll(self) -> None:
		for n in range(self.backups, 0, -1):
			older = self.path.with_name(f'{self.path.name}.{n}')
			newer = self.path if n == 1 else self.path.with_name(f'{self.path.name}.{n - 1}')
			if newer.exists():
				newer.replace(older)


class Child:
	"""One supervised subprocess, restarted whenever it is not running."""

	def __init__(self, name: str, argv: List[str], cwd: Path, env: Optional[dict] = None,
	             logDir: Optional[Path] = None, logMaxBytes: int = LOG_MAX_BYTES, logBackups: int = LOG_BACKUPS):
		self.name = name
		self.argv = argv
		self.cwd = cwd
		self.env = env if env is not None else os.environ.copy()
		self.proc: Optional[asyncio.subprocess.Process] = None
		self.started_at: float = 0.0
		self.restarts: int = 0
		#: Consecutive restarts where the child died before HEALTHY_RUN_S.
		self.failures: int = 0
		#: Set when `failures` reached the limit: the supervisor stops trying until a human asks again.
		self.gave_up: bool = False
		#: Where this child's own stdout/stderr is kept. Without it a child's
		#: output only ever reaches the terminal the supervisor was started
		#: from, which is how a dashboard that fails to build has stayed
		#: unexplained: the app's log file records a clean startup while the
		#: traceback goes to a terminal nobody is reading. See
		#: docs/tasks/dashboard-wont-load.md - "the traceback never reached a
		#: log file ... it was terminal-only".
		self.logPath: Optional[Path] = (logDir / f'{name}.out') if logDir else None
		self.logMaxBytes = logMaxBytes
		self.logBackups = logBackups
		self._pump: Optional[asyncio.Task] = None
		#: The process group this child leads. The frontend of a workspace starts one process per extra window; they
		#: belong to the same group, so a crash of the first window can be cleaned up as a unit instead of leaving the
		#: others running to be duplicated by the restart.
		self.pgid: Optional[int] = None

	@property
	def is_alive(self) -> bool:
		return self.proc is not None and self.proc.returncode is None

	@property
	def pid(self) -> Optional[int]:
		return self.proc.pid if self.is_alive else None

	async def start(self) -> None:
		# Anything left over from the last run (a workspace's other windows) goes before a new run starts.
		await self.reapGroup()
		group = {'start_new_session': True} if os.name == 'posix' else {}
		if self.logPath is None:
			self.proc = await asyncio.create_subprocess_exec(*self.argv, cwd=str(self.cwd), env=self.env, **group)
		else:
			self.proc = await asyncio.create_subprocess_exec(
				*self.argv, cwd=str(self.cwd), env=self.env,
				stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **group,
			)
			self._pump = asyncio.create_task(self._pumpOutput(self.proc))
		self.pgid = self.proc.pid if group else None
		self.started_at = time.monotonic()
		print(f'[run] {self.name} started (pid={self.proc.pid})'
		      + (f' -> {self.logPath}' if self.logPath else ''))

	async def _pumpOutput(self, proc: asyncio.subprocess.Process) -> None:
		"""Copy the child's output to its log file *and* to our own stdout.

		Both, deliberately: watching the terminal is how you use this tool
		interactively, and the file is what is still there tomorrow when the
		display did something odd overnight.
		"""
		log = RotatingLog(self.logPath, self.logMaxBytes, self.logBackups)
		try:
			log.open()
			log.write(f'\n===== {self.name} started {datetime.now(timezone.utc).isoformat()} =====\n')
			while True:
				line = await proc.stdout.readline()
				if not line:
					break
				text = line.decode(errors='replace')
				log.write(text)
				sys.stdout.write(f'[{self.name}] {text}')
				sys.stdout.flush()
		except asyncio.CancelledError:
			raise
		except Exception as e:  # noqa: BLE001 - losing the log must not kill the child
			print(f'[run] {self.name}: output capture stopped ({e})')
		finally:
			log.close()

	def _groupAlive(self) -> bool:
		if self.pgid is None:
			return False
		try:
			os.killpg(self.pgid, 0)
		except (ProcessLookupError, PermissionError):
			return False
		return True

	async def reapGroup(self, grace: float = 3.0) -> None:
		"""End whatever is still running in this child's process group.

		A workspace's extra windows are processes of their own that the first window started. When that first
		window dies they are orphaned, and restarting it would open a second copy of each. The group is asked to
		stop, then killed after `grace` seconds.
		"""
		if not self._groupAlive():
			return
		print(f'[run] {self.name}: ending leftover processes of its group')
		try:
			os.killpg(self.pgid, signal.SIGTERM)
		except ProcessLookupError:
			return
		deadline = time.monotonic() + grace
		while self._groupAlive() and time.monotonic() < deadline:
			await asyncio.sleep(0.1)
		if self._groupAlive():
			try:
				os.killpg(self.pgid, signal.SIGKILL)
			except ProcessLookupError:
				pass
		self.pgid = None

	async def stop(self, timeout: float = 10.0) -> None:
		if not self.is_alive:
			await self.reapGroup()
			return
		# The backend's SIGTERM handler needs ~500ms to notice plus a further
		# teardown budget for plugins and the wire server; the frontend has to
		# unwind a Qt event loop. Generous here only delays a restart.
		self.proc.terminate()
		try:
			await asyncio.wait_for(self.proc.wait(), timeout=timeout)
		except asyncio.TimeoutError:
			print(f'[run] {self.name} ignored SIGTERM after {timeout:.0f}s - killing')
			self.proc.kill()
			await self.proc.wait()
		# The first window asks its own children to close on the way out; this takes what did not.
		await self.reapGroup()

	async def restart(self) -> None:
		await self.stop()
		await self.start()
		self.restarts += 1

	def reset(self) -> None:
		"""Forget a crash loop, so the next start is a fresh attempt."""
		self.failures = 0
		self.gave_up = False

	def noteExit(self) -> float:
		"""Record an unexpected exit and return how long to wait before retrying."""
		if time.monotonic() - self.started_at >= HEALTHY_RUN_S:
			# It ran long enough to count as working, so this is a fresh
			# failure rather than a crash loop - retry immediately.
			self.failures = 0
			return 0.0
		self.failures += 1
		return BACKOFF_S[min(self.failures - 1, len(BACKOFF_S) - 1)]


async def waitForPort(host: str, port: int, timeout: float = 30.0) -> bool:
	"""Block until something accepts on ``host:port``, or give up.

	The frontend in ``mode=remote`` connects on startup; starting it before the
	backend is listening just makes it fail its first connection and sit in
	retry, which looks like a broken display for as long as the retry takes.
	"""
	deadline = time.monotonic() + timeout
	while time.monotonic() < deadline:
		try:
			reader, writer = await asyncio.open_connection(host, port)
			writer.close()
			await writer.wait_closed()
			return True
		except (ConnectionRefusedError, OSError):
			await asyncio.sleep(0.25)
	return False


def _make_status_app(state: SupervisorState, children: List[Child], retry=None) -> web.Application:
	app = web.Application()

	async def health(_request: web.Request) -> web.Response:
		# Healthy means every child this run is supposed to have is up. A
		# frontend that died is a blank display, so it counts.
		if children and all(c.is_alive for c in children):
			return web.json_response({'status': 'ok'}, status=200)
		down = [c.name for c in children if not c.is_alive]
		return web.json_response({'status': 'down', 'down': down, 'state': state.state}, status=503)

	async def status(_request: web.Request) -> web.Response:
		payload = state.to_dict()
		payload['children'] = {
			c.name: {
				'pid': c.pid, 'alive': c.is_alive, 'restarts': c.restarts,
				'failures': c.failures, 'gave_up': c.gave_up, 'log': str(c.logPath) if c.logPath else None,
			}
			for c in children
		}
		return web.json_response(payload)

	async def retryNow(_request: web.Request) -> web.Response:
		"""A human asking a child the supervisor gave up on to try once more."""
		if retry is None:
			return web.json_response({'status': 'no retry available'}, status=503)
		for child in children:
			child.reset()
		job = retry()
		if job is not None:
			asyncio.create_task(job)
		return web.json_response({'status': 'retrying', 'children': [c.name for c in children]}, status=202)

	app.router.add_get('/health', health)
	app.router.add_get('/status', status)
	app.router.add_post('/retry', retryNow)
	return app


class Runner:
	"""Owns the children and the two things that restart them."""

	def __init__(self, args: argparse.Namespace, backend: Dict[str, str]):
		self.args = args
		self.backend = backend
		self.mode = backend['mode'].strip().lower()
		self.host = backend['host']
		try:
			self.port = int(backend['port'])
		except (TypeError, ValueError):
			self.port = DEFAULT_BACKEND_PORT

		self.children: List[Child] = []
		self.backendChild: Optional[Child] = None
		self.frontendChild: Optional[Child] = None
		#: The history database. Started first, left alone by a restart (a file change must not stop it) and stopped last.
		self.historyChild: Optional[Child] = None
		self.historyServer = None
		#: The sky service (`canvas/skyservice.py`), only with `[Sky] clouds` and `cloud-gpu` on and the host `service`. Like the history
		#: database: started before the frontend, left alone by a restart of it, stopped last. Only its own files restart it.
		self.skyChild: Optional[Child] = None
		self.sky = readSkyConfig() if not getattr(args, 'no_sky', False) else {'wanted': False}
		#: Held for the length of a deliberate restart. Without it the
		#: supervise loop sees the frontend stopped mid-restart, calls it a
		#: crash, and starts it again before the backend is back - so a single
		#: file change produced two frontend starts and the wrong reason in
		#: /status.
		self._restartLock = asyncio.Lock()

		wantBackend = self.mode == 'remote' and not args.no_backend
		if self.mode != 'remote' and not args.no_backend:
			print(f'[run] mode={self.mode}: the frontend runs plugins itself, so no separate backend')
		logDir = None if args.no_capture else Path(args.log_dir).expanduser()
		maxBytes = int(args.log_max_mb * 1024 * 1024)
		if not args.no_history:
			server, why = serverCommand(readHistoryConfig())
			if server is None:
				print(f'[run] no history database to start: {why}')
			else:
				self.historyServer = server
				self.historyChild = Child('history', server.argv, REPO_ROOT, logDir=logDir, logMaxBytes=maxBytes, logBackups=args.log_backups)
				self.children.append(self.historyChild)
		if self.sky['wanted']:
			skyEnv = os.environ.copy()
			skyEnv.update(self.sky.get('env') or {})  # [Sky] engine settings the environment does not set itself
			self.skyChild = Child('sky', skyServiceCommand(self.sky['backend'], self.sky.get('engine')), REPO_ROOT, env=skyEnv,
			                       logDir=logDir, logMaxBytes=maxBytes, logBackups=args.log_backups)
			self.children.append(self.skyChild)
		if wantBackend:
			self.backendChild = Child('backend', [sys.executable, '-m', 'LevityDash.backend'],
			                          REPO_ROOT, logDir=logDir, logMaxBytes=maxBytes, logBackups=args.log_backups)
			self.children.append(self.backendChild)
		if not args.no_frontend:
			env = os.environ.copy()
			if self.skyChild is not None:
				env['LEVITY_SKY_SERVICE_SUPERVISED'] = '1'  # the frontend connects and waits; it does not start a service of its own
			self.frontendChild = Child('frontend', [sys.executable, '-m', 'LevityDash'],
			                           REPO_ROOT, env=env, logDir=logDir, logMaxBytes=maxBytes, logBackups=args.log_backups)
			self.children.append(self.frontendChild)

	async def startHistory(self) -> None:
		"""Start the database and wait for it, so the plugins' first read of saved history finds it."""
		if self.historyChild is None:
			return
		await self.historyChild.start()
		server = self.historyServer
		if not await waitForPort(server.host, server.port, timeout=self.args.backend_timeout):
			print(f'[run] the history database never listened on {server.host}:{server.port} - the app falls back to its file')

	#: Seconds the sky service's *start* (the fork, not its listening) may take before the rest starts without it.
	SKY_START_TIMEOUT = 10.0

	async def startSky(self) -> None:
		"""Start the sky service and go on. Nothing after this waits for it to listen (it imports the app and compiles a shader, which takes
		seconds, and on a bad driver may never finish): the frontend starts regardless, its client reconnects with a backoff and the sky
		is the plain ground until the service answers. Even a start that fails or hangs only costs a line here."""
		if self.skyChild is None:
			return
		try:
			await asyncio.wait_for(self.skyChild.start(), timeout=self.SKY_START_TIMEOUT)
		except asyncio.TimeoutError:
			print(f'[run] the sky service did not start within {self.SKY_START_TIMEOUT:.0f}s - starting the rest without it')
		except Exception as e:  # noqa: BLE001 - the sky is a nicety; the display must come up
			print(f'[run] the sky service could not be started ({e!r}) - starting the rest without it')

	async def startAll(self) -> None:
		await self.startSky()  # first, and never waited on: it compiles while the history database, the backend and the frontend start
		await self.startHistory()
		if self.backendChild is not None:
			await self.backendChild.start()
			if not await waitForPort(self.host, self.port, timeout=self.args.backend_timeout):
				print(f'[run] backend never listened on {self.host}:{self.port} - starting the frontend anyway')
		if self.frontendChild is not None:
			await self.frontendChild.start()

	async def restartAll(self, reason: str, state: SupervisorState) -> None:
		async with self._restartLock:
			await self._restartAll(reason, state)

	async def _restartAll(self, reason: str, state: SupervisorState) -> None:
		print(f'[run] restarting everything ({reason})')
		state.state = 'restarting'
		# Frontend first: it holds a connection to the backend, and tearing it
		# down before the backend goes away avoids a burst of reconnect noise.
		if self.frontendChild is not None:
			await self.frontendChild.stop()
		if self.backendChild is not None:
			await self.backendChild.restart()
			if not await waitForPort(self.host, self.port, timeout=self.args.backend_timeout):
				print(f'[run] backend never listened on {self.host}:{self.port} - starting the frontend anyway')
		if self.frontendChild is not None:
			await self.frontendChild.start()
			self.frontendChild.restarts += 1
		state.last_restart_at = datetime.now(timezone.utc).isoformat()
		state.last_restart_reason = reason
		state.state = 'running'

	async def superviseLoop(self, state: SupervisorState, stop_event: asyncio.Event) -> None:
		"""Restart any child that exits on its own.

		This is the half that makes the display self-healing: a crash, an OOM
		kill, or someone closing the window brings the process back rather than
		leaving a black screen until a human notices.
		"""
		while not stop_event.is_set():
			await asyncio.sleep(1.0)
			for child in self.children:
				if child.is_alive or stop_event.is_set() or child.gave_up:
					continue
				if self._restartLock.locked():
					# A deliberate restart is mid-flight; this child is meant
					# to be down right now.
					continue
				code = child.proc.returncode if child.proc is not None else None
				delay = child.noteExit()
				if child.failures >= getattr(self.args, 'max_restarts', MAX_FAILURES):
					child.gave_up = True
					state.state = 'failed'
					print(f'[run] {child.name} failed {child.failures} times in a row - not restarting it. '
					      f'POST /retry or press Ctrl+R to try again')
					continue
				if delay:
					print(f'[run] {child.name} exited ({code}) after a short run - retrying in {delay:.0f}s')
					state.state = 'degraded'
					await asyncio.sleep(delay)
					if stop_event.is_set():
						return
				else:
					print(f'[run] {child.name} exited ({code}) - restarting')
				async with self._restartLock:
					if child.is_alive:
						# restartAll got to it while we waited for the lock.
						continue
					# A frontend in remote mode is pointless until the backend
					# is back, so wait for the port on its behalf too.
					if child is self.frontendChild and self.backendChild is not None:
						await waitForPort(self.host, self.port, timeout=self.args.backend_timeout)
					await child.start()
					child.restarts += 1
					state.last_restart_at = datetime.now(timezone.utc).isoformat()
					state.last_restart_reason = f'{child.name} exited ({code})'
					if all(c.is_alive for c in self.children):
						state.state = 'running'

	async def watchLoop(self, state: SupervisorState, stop_event: asyncio.Event) -> None:
		async for changes in watchfiles.awatch(
			*state.watch_paths, debounce=state.debounce_ms,
			watch_filter=watchfiles.PythonFilter(), stop_event=stop_event,
		):
			if stop_event.is_set():
				break
			# No test gate on purpose: whatever is deployed here was tested
			# before it was pushed, and a room display that refuses to pick up
			# a fix because of an unrelated failing test is worse than one that
			# restarts into it.
			sky = self.skyChange(changes)
			if sky == 'only' and all(Path(p).resolve() in SKY_SERVICE_ONLY for _k, p in changes):
				await self.restartSky(f'{len(changes)} file(s) changed', state)
				continue
			if sky == 'shared':
				await self.restartSky(f'{len(changes)} file(s) changed', state)
			await self.restartAll(f'{len(changes)} file(s) changed', state)

	def skyChange(self, changes) -> str:
		"""What a set of file changes means for the sky service: `only` (its own file: restart it, not the frontend), `shared` (a file
		it also runs: restart it with everything else), `none`."""
		paths = {Path(path).resolve() for _kind, path in changes}
		if any(Path(p).suffix == '.py' and Path(p).resolve() in SKY_SERVICE_SHARED for p in paths) or any(SKY_SHADERS in Path(p).parents for p in paths):
			return 'shared'
		return 'only' if paths & set(SKY_SERVICE_ONLY) else 'none'

	async def restartSky(self, reason: str, state: SupervisorState) -> None:
		if self.skyChild is None:
			return
		async with self._restartLock:
			print(f'[run] restarting the sky service ({reason})')
			await self.skyChild.restart()

	async def stopAll(self) -> None:
		# Frontend first, for the same reason as a restart; the database and the sky service, which a restart never touches, last.
		for child in (self.frontendChild, self.backendChild, self.historyChild, self.skyChild):
			if child is not None:
				await child.stop()


async def _run(args: argparse.Namespace) -> None:
	backend = readBackendConfig()
	runner = Runner(args, backend)
	if runner.backendChild is None and runner.frontendChild is None:
		print('[run] nothing to supervise (--no-backend and --no-frontend)')
		return

	watch_paths = args.watch or [str(REPO_ROOT / 'src' / 'LevityDash')]
	state = SupervisorState(
		debounce_ms=args.debounce_ms, watch_paths=watch_paths, mode=runner.mode,
	)

	retry_bridge: List = []
	status_app = _make_status_app(state, runner.children, lambda: retry_bridge[0]() if retry_bridge else None)
	web_runner = web.AppRunner(status_app)
	await web_runner.setup()
	site = web.TCPSite(web_runner, args.host, args.port)
	await site.start()
	print(f'[run] status API listening on http://{args.host}:{args.port}')

	state.started_at = datetime.now(timezone.utc).isoformat()
	await runner.startAll()
	state.state = 'running'
	print(f'[run] mode={runner.mode}; watching {", ".join(watch_paths)}')

	stop_event = asyncio.Event()
	# signal.signal rather than loop.add_signal_handler, matching backend_watch:
	# the latter is not available on Windows event loops.
	for sig in (signal.SIGINT, signal.SIGTERM):
		signal.signal(sig, lambda *_: stop_event.set())

	loop = asyncio.get_running_loop()

	async def manualRestart() -> None:
		for child in runner.children:
			child.reset()  # a human asking is a fresh attempt, even after a crash loop
		await runner.restartAll('Ctrl+R', state)

	retry_bridge.append(manualRestart)

	# The hotkey callback runs on the reader thread, so hop back to the loop
	# rather than touching subprocesses from off-thread.
	hotkeys = HotkeyListener()
	hotkeys.bind(CTRL_R, lambda: asyncio.run_coroutine_threadsafe(manualRestart(), loop))
	if hotkeys.start():
		print('[run] press Ctrl+R to restart everything immediately')

	tasks = [
		asyncio.create_task(runner.superviseLoop(state, stop_event)),
		asyncio.create_task(runner.watchLoop(state, stop_event)),
	]

	await stop_event.wait()
	print('[run] shutting down')
	state.state = 'stopped'
	for task in tasks:
		task.cancel()
	hotkeys.stop()
	await runner.stopAll()
	await web_runner.cleanup()


def _build_arg_parser() -> argparse.ArgumentParser:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument(
		'--debounce-ms', type=int,
		default=int(os.environ.get('LEVITYDASH_SUPERVISOR_DEBOUNCE_MS', DEFAULT_DEBOUNCE_MS)),
		help='Quiet period after the last change before restarting (default: 2000)',
	)
	parser.add_argument(
		'--host', default=os.environ.get('LEVITYDASH_SUPERVISOR_HOST', DEFAULT_STATUS_HOST),
	)
	parser.add_argument(
		'--port', type=int,
		default=int(os.environ.get('LEVITYDASH_SUPERVISOR_PORT', DEFAULT_STATUS_PORT)),
	)
	parser.add_argument(
		'--watch', action='append', default=None,
		help='Path to watch (repeatable); defaults to src/LevityDash',
	)
	parser.add_argument(
		'--log-dir', default=os.environ.get('LEVITYDASH_SUPERVISOR_LOG_DIR',
		                                    '~/Library/Logs/LevityDash'),
		help="Where to keep each child's stdout/stderr (default: ~/Library/Logs/LevityDash)",
	)
	parser.add_argument(
		'--log-max-mb', type=float, default=float(os.environ.get('LEVITYDASH_SUPERVISOR_LOG_MAX_MB', LOG_MAX_BYTES // (1024 * 1024))),
		help="Roll a child's .out file over at this size in MB; 0 never rolls (default: 10)",
	)
	parser.add_argument(
		'--log-backups', type=int, default=LOG_BACKUPS,
		help="Rolled-over .out files to keep per child, as name.out.1 and up (default: 3)",
	)
	parser.add_argument(
		'--no-capture', action='store_true',
		help="Let children write straight to this terminal without capturing to a file",
	)
	parser.add_argument('--no-sky', action='store_true', help='Do not start the sky service ([Sky] clouds, cloud-gpu and cloud-gpu-host in the config)')
	parser.add_argument('--no-history', action='store_true', help='Do not start the history database ([History] in the config)')
	parser.add_argument(
		'--max-restarts', type=int, default=MAX_FAILURES,
		help='Consecutive short-run failures before a child is left down for POST /retry or Ctrl+R',
	)
	parser.add_argument('--no-backend', action='store_true', help='Supervise only the frontend')
	parser.add_argument('--no-frontend', action='store_true', help='Supervise only the backend')
	parser.add_argument(
		'--backend-timeout', type=float, default=30.0,
		help='Seconds to wait for the backend to accept connections before starting the frontend',
	)
	return parser


def cli() -> int:
	args = _build_arg_parser().parse_args()
	try:
		asyncio.run(_run(args))
	except KeyboardInterrupt:
		pass
	return 0


if __name__ == '__main__':
	raise SystemExit(cli())
