"""Standalone LevityDash backend (Phase 4.2).

Runs the full plugin/observation/schema stack headless and serves encoded
container updates to frontends over a WebSocket (see ``lib/wire/``).

Process anatomy — every piece mirrors a pattern the GUI app already uses:

- The **Qt event loop runs on the main thread** (offscreen platform, no
  windows), exactly like the test suite boots — the ``Publisher``'s queued
  signal hop depends on a Qt loop existing, so plugins publish here unchanged.
- The **aiohttp server gets its own thread + asyncio loop**, mirroring how
  every plugin already runs its own loop in its own thread. Only finished
  JSON-safe messages cross between the two (``run_coroutine_threadsafe``).
- ``RemoteBackend`` (lib/wire/backend.py) attaches to each plugin's real
  ``Publisher`` — the send-side mirror of what ``LoopbackBridge`` proves
  in-process.

This process always ingests **live** internally (the in-process dispatcher
idles alongside, holding containers nobody renders — harmless). ``mode=remote``
is a *frontend* setting that can leak in through the shared config file or the
environment, making this process's dispatcher a remote frontend of itself; it
is pinned to live in ``LevityDash.backend`` (the package-level entry module),
which is the only spot early enough in the import order — see its docstring.

Launch: ``LevityDash-backend`` (or ``python -m LevityDash.backend``).
Bind host/port: ``[Backend] host/port`` in config, or the
``LEVITYDASH_BACKEND_HOST``/``LEVITYDASH_BACKEND_PORT`` env overrides.
Frontends connect with ``[Backend] mode = remote`` (see dispatcher.py).
"""
import asyncio
import os
import signal
import threading

__all__ = ['main']

DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8667


#: Seconds between control-plane beats. Paired with remote.py's
#: _HEARTBEAT_STALE_AFTER, which allows two missed beats before reporting a
#: fault - keep them in step if either changes.
_HEARTBEAT_INTERVAL = 5.0


_MEMLOG: list = []


def _installMemLog(server) -> None:
	"""`LEVITY_BACKEND_MEMLOG=/path/file.jsonl` (backend only; the frontends ignore it): the same memory log as the frontend's (`<root>-<pid>.jsonl`, a cheap line a minute, and a deep one every
	`LEVITY_MEMLOG_DEEP` s, only if that is set), plus what only the backend holds: entries of each plugin's log, its realtime values, the history queue and the clients.
	Loaded by path: the frontend package is not imported here. Off unless the variable is set."""
	path = os.environ.get('LEVITY_BACKEND_MEMLOG')
	if not path:
		return
	os.environ.setdefault('LEVITY_MEMLOG_WHO', '_NSInlineData')   # the type that grew in run 9: who holds the newest two
	os.environ['LEVITY_MEMLOG'] = path   # memlog reads this name; set here so no other process sees it
	from LevityDash.lib.log import LevityPluginLog
	from LevityDash.lib.utils import LevityDashboard
	try:
		import importlib.util
		from pathlib import Path
		path = Path(__file__).parent / 'ui' / 'frontends' / 'PySide' / 'memlog.py'
		spec = importlib.util.spec_from_file_location('levity_memlog', path)
		memlog = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(memlog)

		def extra() -> dict:
			out: dict = {'window': 'backend', 'clients': len(getattr(server, '_clients', ()))}
			logs, realtime = {}, {}
			for plugin in list(LevityDashboard.plugins):
				try:
					logs[plugin.name] = len(plugin.observations.log.__timeseries__)
				except Exception:   # noqa: BLE001 - a plugin with no log
					pass
				try:
					realtime[plugin.name] = len(plugin.observations.realtime)
				except Exception:   # noqa: BLE001
					pass
			try:
				from LevityDash.lib.plugins.ble import shared_scanner
				from LevityDash.lib.plugins.ble import PLAIN_STATS, POOL_STATS
				out['ble_plain'] = dict(PLAIN_STATS)
				out['ble_pool'] = dict(POOL_STATS)
				out['ble_advertisements'] = shared_scanner.advertisements
				out['ble_delivered'] = shared_scanner.delivered
				out['ble_seen_devices'] = None if shared_scanner._scanner is None else shared_scanner.seenCount(shared_scanner._scanner)
			except Exception:   # noqa: BLE001
				pass
			out['log_entries'] = logs
			out['realtime_values'] = realtime
			try:
				from LevityDash.lib.plugins import history
				store = history._store
				queue = getattr(getattr(store, 'backend', None), '_queue', None)
				out['history_queue'] = None if queue is None else len(queue)
			except Exception:   # noqa: BLE001
				pass
			return out
		_MEMLOG[:] = [memlog.install(None, extra=extra)]   # the timer lives as long as this list does
	except Exception:   # noqa: BLE001 - a diagnostic must never stop the backend
		LevityPluginLog.getChild('Backend').exception('LEVITY_MEMLOG could not start')


def main() -> int:
	# Must be set before LevityDashboard.init(): the QApplication instance is
	# constructed during init()'s `import LevityDash.lib` chain (the package
	# import itself is Qt-free), and the platform can't change afterwards.
	os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

	from LevityDash import LevityDashboard
	from LevityDash.lib.config import userConfig
	from LevityDash.lib.log import LevityPluginLog
	from LevityDash.lib.wire.backend import RemoteBackend
	from LevityDash.lib.wire.server import WireServer
	from LevityDash.lib.utils.shared import preventAppNap
	from PySide6.QtCore import QTimer

	log = LevityPluginLog.getChild('Backend')
	preventAppNap()

	LevityDashboard.init()
	LevityDashboard.plugins.load_all()

	host = os.environ.get('LEVITYDASH_BACKEND_HOST') or userConfig.getOrSet('Backend', 'host', DEFAULT_HOST)
	port = int(os.environ.get('LEVITYDASH_BACKEND_PORT') or userConfig.getOrSet('Backend', 'port', str(DEFAULT_PORT)))

	server = WireServer(host=host, port=port)
	server_loop = asyncio.new_event_loop()
	started = threading.Event()
	start_error: list = []

	def _serve() -> None:
		asyncio.set_event_loop(server_loop)
		try:
			server_loop.run_until_complete(server.start())
		except Exception as e:  # bind failure, bad host, ...
			start_error.append(e)
			started.set()
			return
		started.set()
		server_loop.run_forever()

	server_thread = threading.Thread(target=_serve, name='WireServer', daemon=True)
	server_thread.start()
	started.wait(timeout=10)
	if start_error:
		log.critical(f'WireServer failed to start on {host}:{port}: {start_error[0]!r}')
		return 1
	if not server_thread.is_alive() and not started.is_set():
		log.critical('WireServer thread died before starting')
		return 1
	log.info(f'Backend serving on {server.url}')

	bridge = RemoteBackend(
		send=lambda message: asyncio.run_coroutine_threadsafe(server.broadcast(message), server_loop)
	)
	for plugin in LevityDashboard.plugins:
		bridge.attach(plugin)
	# Computed keys (value-source expressions) are evaluated here, where the
	# timeseries live; frontends register the ones they need over the wire.
	from LevityDash.lib.plugins.computed import computedEngine
	bridge.attach_computed(computedEngine())
	server.on_disconnect = bridge.handle_disconnect
	# Points for maps (lib/points.py) are not values of a key: they go out as they come, and whole to who connects.
	from LevityDash.lib.points import store as pointStore
	pointStore.listen(lambda message: asyncio.run_coroutine_threadsafe(server.broadcast(message), server_loop))
	server.snapshot = pointStore.messages
	# set post-construction rather than passed to WireServer(...) above: the
	# server starts (and its thread begins reading connections) before a
	# RemoteBackend exists to answer requests. No race - a frontend can't
	# connect and send a request until well after this line runs.
	async def _on_request(message: dict) -> dict:
		# One handler for every frontend->backend request type. WireServer
		# already whitelists which types reach here (ts_request, plugin_command,
		# computed_sync).
		msg_type = message.get('type')
		if msg_type == 'plugin_command':
			return await bridge.handle_plugin_command(message)
		if msg_type == 'computed_sync':
			return await bridge.handle_computed_sync(message)
		# default / ts_request
		return await bridge.handle_ts_request(message)
	server.on_request = _on_request

	app = LevityDashboard.app

	def _shutdown(*_) -> None:
		log.info('Backend shutting down')
		app.quit()

	signal.signal(signal.SIGINT, _shutdown)
	signal.signal(signal.SIGTERM, _shutdown)
	# classic Qt-with-Unix-signals trick: wake the interpreter periodically so
	# Python-level signal handlers get a chance to run while app.exec() blocks
	wake = QTimer()
	wake.timeout.connect(lambda: None)
	wake.start(500)

	_installMemLog(server)

	# mirror the GUI's own startup ordering (PySide/__init__.py): plugins start
	# once the Qt loop is running, so their publisher hops have a loop to land on
	QTimer.singleShot(10, LevityDashboard.plugins.start)

	# Control plane. Deliberately a QTimer on the Qt main thread rather than a
	# task on the server loop: tick() reads live plugin state, which is owned
	# by this thread. It also means a wedged Qt loop stops the heartbeat -
	# which is the point, since that is exactly the failure an aiohttp-level
	# ping would keep reporting as healthy.
	control = QTimer()
	control.timeout.connect(bridge.tick)
	control.start(int(_HEARTBEAT_INTERVAL * 1000))
	QTimer.singleShot(50, bridge.tick)  # first beat without waiting a full interval

	# Watchdog: a plugin that is running but has stopped publishing is logged, and with
	# `[Backend] watchdog = restart` stopped and started again. See lib/plugins/watchdog.py.
	from LevityDash.lib.plugins.patrol import Patrol, policyFromConfig
	patrol = Patrol(LevityDashboard.plugins, policyFromConfig(userConfig, log), log, lastPublish=bridge._lastPublish)
	bridge.healthSource = patrol.health

	code = app.exec()

	try:
		LevityDashboard.plugins.stop()
	except Exception as e:
		log.warning(f'plugin shutdown: {e!r}')
	try:
		asyncio.run_coroutine_threadsafe(server.stop(), server_loop).result(timeout=5)
	except Exception as e:
		log.warning(f'server shutdown: {e!r}')
	server_loop.call_soon_threadsafe(server_loop.stop)
	server_thread.join(timeout=5)
	log.info('Backend stopped')
	return code


if __name__ == '__main__':
	raise SystemExit(main())
