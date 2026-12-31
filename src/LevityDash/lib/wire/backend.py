"""RemoteBackend — the send-side brain of the standalone backend (Phase 4.2 step 4).

The mirror of ``RemoteFrontend``: attaches to each plugin's real ``Publisher``
(exactly like ``LoopbackBridge.attach``), and on publish encodes every changed
container (``encode_container``), wraps the batch in an update envelope
(``encode_update_message``), and hands the message to a sender callback — in the
real backend process, ``lambda msg: run_coroutine_threadsafe(server.broadcast(msg),
server_loop)``.

Decoupled from the socket via that callback for the same reason RemoteFrontend
is: the encode logic stays testable without aiohttp or a running event loop.

Threading: publisher signals are delivered on the thread that owns the
Publisher (the queued hop in ``Publisher._emit``) — the backend's main/Qt
thread. Encoding happens there, synchronously, reading live containers exactly
like LoopbackBridge does today; only the finished JSON-safe message crosses to
the server's asyncio thread.

Also the receive side of the timeseries-over-wire milestone:
``handle_ts_request`` answers a 'ts_request' (arrives on WireServer's asyncio
thread, see server.py's ``on_request`` hook). Resolving ``Plugin``/
``Container`` must happen on the Qt main thread, and the potentially-slow
``Container.backfill`` + ``MeasurementTimeSeries.update()`` (a history read
plus a full rebuild) must not block either the Qt thread or the asyncio thread
— so this mirrors ``Container.prepare_for_ts_connection``'s own thread-pool
pattern (observation.py) exactly, adding one hop each direction:
asyncio thread -> Qt thread (via ``_QtInvoker``, same queued-signal idiom as
remote.py's ``_GuiMarshal``) to do the lookup and submit the thread-pool
worker, then worker thread -> asyncio thread (via
``loop.call_soon_threadsafe``, safe to call from any foreign thread) once the
rebuild finishes.

The backfill is what makes a mode=remote graph show the past: a
``MeasurementTimeSeries`` over a plugin is empty after a restart until its
stored history is read into it, and the frontend's series is a copy of what
this backend answers (see ``RemoteContainer.prepare_for_ts_connection``). The
live path seeds the same way through ``Container.backfillInBackground``
(Graph.connectTimeseries).
"""
import asyncio
from datetime import datetime, timedelta
from time import monotonic
from typing import Any, Awaitable, Callable, Dict, Optional, TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, Signal, Slot

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.utils.data import KeyData
from LevityDash.lib.utils.shared import now
from LevityDash.lib.wire.messages import encode_computed_sync_response, encode_container, encode_heartbeat, encode_plugin_command_response, encode_plugin_status, encode_ts_response, encode_update_message

if TYPE_CHECKING:
	from LevityDash.lib.plugins.computed import ComputedEngine
	from LevityDash.lib.plugins.expressions import Expression
	from LevityDash.lib.plugins.plugin import Plugin

log = LevityPluginLog.getChild('Wire').getChild('Backend')

__all__ = ['RemoteBackend']

_DEFAULT_MIN_PERIOD = timedelta(hours=-3)
_DEFAULT_MAX_PERIOD = timedelta(hours=3)


class _QtInvoker(QObject):
	"""Marshals a callable onto the thread this object was created on (the
	backend's Qt main thread) via a queued signal - same shape as remote.py's
	_GuiMarshal, kept local to this module rather than shared since it's ~10
	lines of Qt boilerplate and each wire module already owns its own small
	stand-ins (see containers.py's ContainerFlags)."""

	_invoke = Signal(object)

	def __init__(self):
		super().__init__()
		self._invoke.connect(self._run, Qt.ConnectionType.QueuedConnection)

	@Slot(object)
	def _run(self, fn: Callable):
		fn()

	def invoke(self, fn: Callable):
		self._invoke.emit(fn)


def _bucketStep(series: Any) -> Optional[timedelta]:
	"""The series' own cadence as a positive timedelta, or None.

	A multi-source `MeasurementTimeSeries.period` is the forecast endpoint's period (the hourly one), which is
	the spacing a graph draws: slicing with it averages the dense stored snapshots into the same uniform grid
	the forecast rows already sit on. The period arrives as a unitcorn `Time` measurement (`Hour(1)`), which
	carries its own `timedelta`.
	"""
	try:
		period = series.period
	except Exception:
		return None
	step = None
	if isinstance(period, timedelta):
		step = period
	else:
		carried = getattr(period, 'timedelta', None)
		if isinstance(carried, timedelta):
			step = carried
		elif callable(getattr(period, 'total_seconds', None)):
			try:
				step = timedelta(seconds=float(period.total_seconds()))
			except Exception:
				step = None
		elif isinstance(period, (int, float)) and not isinstance(period, bool):
			step = timedelta(seconds=float(period))
	if step is None:
		return None
	step = abs(step)
	return step or None


class RemoteBackend:
	def __init__(self, send: Callable[[dict], None]):
		# send receives a finished, JSON-safe update message. It must be
		# thread-agnostic/cheap (e.g. run_coroutine_threadsafe into the server
		# loop) - it is called from the thread publisher signals land on.
		self._send = send
		self._plugins: Dict[str, 'Plugin'] = {}
		# When each plugin was last seen publishing. Sourced here rather than
		# from Plugin because this object already observes every publish and
		# nothing on Plugin records it - see PluginState.lastPublish.
		self._lastPublish: Dict[str, datetime] = {}
		#: Where plugin health comes from (the watchdog's `health`); None sends none.
		self.healthSource: Optional[Callable[[], Dict[str, str]]] = None
		# Last plugin_status payload actually sent, so an unchanged snapshot
		# isn't rebroadcast every tick. Liveness rides on 'heartbeat' precisely
		# so this one can stay silent when nothing has changed.
		self._lastStatus: Optional[dict] = None
		self._heartbeatSeq = 0
		self._started = monotonic()
		# Constructed here rather than lazily: RemoteBackend is built on the Qt
		# main thread (lib/backend.py:main(), before app.exec()), which pins
		# this QObject's thread affinity correctly, same as remote.py's
		# _GuiMarshal.
		self._qt_invoker = _QtInvoker()
		# The computed-key engine (lib/plugins/computed.py), and the computed
		# keys each frontend connection asked for in its last computed_sync.
		# The engine refcounts expressions; this holds the counts that belong
		# to each connection, so a closed connection releases exactly its own.
		self._computed: Optional['ComputedEngine'] = None
		self._computedDemand: Dict[int, Dict[CategoryItem, 'Expression']] = {}

	def attach(self, plugin: 'Plugin') -> None:
		self._plugins[plugin.name] = plugin
		plugin.publisher.connectSlot(self._on_published)

	def attach_computed(self, engine: 'ComputedEngine') -> None:
		"""Serve computed keys. Their results go out through ``_on_published``
		like a plugin's keys; the engine is not added to ``_plugins``, so it
		never shows in plugin_status or takes plugin_commands - there is
		nothing to start or stop."""
		self._computed = engine
		engine.source.publisher.connectSlot(self._on_published)

	@Slot(KeyData)
	def _on_published(self, data: KeyData) -> None:
		plugin = data.sender
		keys = data.keys
		if isinstance(keys, dict):
			keys = set().union(*keys.values())

		updates: Dict[str, dict] = {}
		for key in keys:
			try:
				encoded = encode_container(plugin[key])
			except Exception as e:
				# same per-key resilience as LoopbackBridge: one bad value must
				# not sink the rest of the batch
				log.warning(f'{plugin.name}:{key}: failed to encode for wire push, skipping this key: {e!r}')
				continue
			if encoded is not None:
				updates[str(key)] = encoded

		if not updates:
			return

		self._lastPublish[plugin.name] = now()

		message = encode_update_message(
			name=plugin.name,
			defaultFor=set(plugin.config.defaultFor),
			enabled=plugin.enabled,
			running=plugin.running,
			priority=plugin.config.priority,
			maxAge=plugin.config.maxAge,
			updates=updates,
		)
		try:
			self._send(message)
		except Exception as e:
			log.warning(f'{plugin.name}: failed to hand off wire message to sender: {e!r}')

	# -- control plane ------------------------------------------------------

	def plugin_status_message(self) -> dict:
		"""Build a 'plugin_status' snapshot of every attached plugin.

		Reads live plugin state, so it must be called on the Qt main thread -
		which is where lib/backend.py's QTimer already runs it.
		"""
		health = self.healthSource() if self.healthSource is not None else None
		return encode_plugin_status(plugins=list(self._plugins.values()), lastPublish=self._lastPublish, health=health)

	def tick(self) -> None:
		"""One control-plane beat: always a heartbeat, plus a plugin_status if
		the snapshot changed since the last one sent.

		Driven by a QTimer on the backend's Qt main thread (lib/backend.py), so
		this reads plugin state on the thread that owns it and hands only
		finished JSON-safe dicts to ``_send``, exactly like the publish path.
		"""
		self._heartbeatSeq += 1
		try:
			self._send(encode_heartbeat(seq=self._heartbeatSeq, uptime=monotonic() - self._started))
		except Exception as e:
			log.warning(f'failed to hand off heartbeat to sender: {e!r}')

		try:
			status = self.plugin_status_message()
		except Exception as e:
			log.warning(f'failed to build plugin_status: {e!r}')
			return
		if status == self._lastStatus:
			return
		try:
			self._send(status)
		except Exception as e:
			log.warning(f'failed to hand off plugin_status to sender: {e!r}')
			return
		# Only recorded once the send actually succeeded, so a failed push is
		# retried on the next tick instead of being suppressed as "unchanged".
		self._lastStatus = status

	async def handle_ts_request(self, message: dict) -> dict:
		"""The coroutine WireServer awaits per 'ts_request' (server.py's
		on_request hook) - runs on the server's asyncio thread. Marshals the
		actual lookup onto the Qt main thread and awaits the result without
		blocking this loop; see the module docstring for the full two-hop
		shape."""
		loop = asyncio.get_running_loop()
		fut = loop.create_future()
		self._qt_invoker.invoke(lambda: self._resolve_ts_request(message, loop, fut))
		return await fut

	def _resolve_ts_request(self, message: dict, loop: asyncio.AbstractEventLoop, fut: asyncio.Future) -> None:
		"""Runs on the Qt main thread (via _qt_invoker). Resolves plugin/
		container, then hands the potentially-slow timeseries rebuild to the
		plugin's own thread pool - mirroring Container.prepare_for_ts_connection
		(observation.py) exactly, not a reinvented threading idiom."""
		request_id = message['id']
		source = message['source']
		key_str = message['key']

		def _set_result(response: dict) -> None:
			if not fut.done():
				fut.set_result(response)

		def finish(response: dict) -> None:
			loop.call_soon_threadsafe(_set_result, response)

		plugin = self._plugins.get(source)
		if plugin is None:
			finish(encode_ts_response(request_id=request_id, source=source, key=key_str, ok=False, error=f'unknown source: {source!r}'))
			return

		key = CategoryItem(key_str)
		try:
			container = plugin[key]
			timeseries = container.timeseries
		except Exception as e:
			finish(encode_ts_response(request_id=request_id, source=source, key=key_str, ok=False, error=repr(e)))
			return

		minPeriod = timedelta(seconds=message['minPeriod']) if message.get('minPeriod') is not None else _DEFAULT_MIN_PERIOD
		maxPeriod = timedelta(seconds=message['maxPeriod']) if message.get('maxPeriod') is not None else _DEFAULT_MAX_PERIOD
		start, end = now() + minPeriod, now() + maxPeriod

		def on_finish() -> None:
			# Off the Qt main thread - a thread-pool worker thread, per
			# direct=True below (confirmed against Worker.run(), shared.py).
			try:
				step = _bucketStep(timeseries)
				# One point per forecast bucket, so a backfilled series reaches the frontend uniform instead of
				# carrying minute snapshots next to hourly rows.
				items = timeseries[start:end:step] if step is not None else timeseries[start:end]
				# The series' stored history points are bare floats; without a Measurement among the live
				# points (a restart, or a window entirely in the past) the payload would go out untyped and
				# every consumer would lose its unit. The container's current reading carries the class, so
				# send it as the fallback and the frontend still gets Unitcorn values.
				fallback = None
				try:
					from unitcorn import Measurement as _Measurement
					for candidate in (getattr(container, 'value', None), getattr(container, 'now', None)):
						if isinstance(candidate, _Measurement):
							fallback = candidate
							break
						inner = getattr(candidate, 'value', None)
						if isinstance(inner, _Measurement):
							fallback = inner
							break
				except Exception:
					fallback = None
				response = encode_ts_response(request_id=request_id, source=source, key=key_str, ok=True, items=items, fallback=fallback)
			except Exception as e:
				response = encode_ts_response(request_id=request_id, source=source, key=key_str, ok=False, error=repr(e))
			finish(response)

		def rebuild() -> None:
			"""Seed the key's stored past, then rebuild its series.

			On the worker thread: ``Container.backfill`` reads the history
			backend (possibly a server across the network) and then calls
			``timeseries.update()`` itself. A series over one observation
			already *is* that observation's history, so only a whole-plugin
			series (the one a graph or polar plot draws) needs seeding - the
			same call the live path makes through
			``Container.backfillInBackground`` (Graph.connectTimeseries).
			Without it a mode=remote graph only ever held what the plugin
			still had after a restart, so it began at "now" with no past;
			the idempotent backfill is a no-op once the stored points are
			loaded.
			"""
			backfill = getattr(container, 'backfill', None)
			if backfill is None:
				timeseries.update()
				return
			try:
				count = backfill()
			except Exception:
				log.warning(f'{source}:{key_str}: the stored history could not be seeded; serving the live series only', exc_info=True)
				timeseries.update()
				return
			if count:
				log.info(f'{source}:{key_str}: seeded {count} stored points from history for the wire')

		try:
			plugin.thread_pool.run_threaded_process(rebuild, on_finish=on_finish, direct=True)
		except Exception as e:
			finish(encode_ts_response(request_id=request_id, source=source, key=key_str, ok=False, error=repr(e)))

	async def handle_computed_sync(self, message: dict) -> dict:
		"""The coroutine WireServer awaits per 'computed_sync' - runs on the
		server's asyncio thread. The engine lives on the Qt main thread, so the
		work hops there, same as handle_plugin_command."""
		loop = asyncio.get_running_loop()
		fut = loop.create_future()
		self._qt_invoker.invoke(lambda: self._resolve_computed_sync(message, loop, fut))
		return await fut

	def _resolve_computed_sync(self, message: dict, loop: asyncio.AbstractEventLoop, fut: asyncio.Future) -> None:
		"""Runs on the Qt main thread. Replaces the sending connection's set
		of expressions with the one in the message, then republishes every
		result already computed, so a frontend that just (re)connected gets its
		values without waiting for an input to change."""
		from LevityDash.lib.plugins.expressions import Expression, ExpressionError

		request_id = message.get('id')

		def finish(response: dict) -> None:
			loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(response))

		if self._computed is None:
			finish(encode_computed_sync_response(request_id=request_id, ok=False, error='this backend does not serve computed keys'))
			return

		connection = message.get('connection', 0)
		rejected: Dict[str, str] = {}
		wanted: Dict[CategoryItem, 'Expression'] = {}
		for text in message.get('expressions') or ():
			try:
				expression = Expression.parse(text)
			except ExpressionError as e:
				rejected[str(text)] = str(e)
				continue
			except Exception as e:
				rejected[str(text)] = repr(e)
				continue
			if expression.plainKey is not None or expression.usesValue or expression.usesAge:
				rejected[str(text)] = 'not a computed expression'
				continue
			wanted[expression.key] = expression
		if rejected:
			log.warning(f'computed_sync from connection {connection} rejected {rejected}')

		held = self._computedDemand.get(connection, {})
		for key, expression in wanted.items():
			if key not in held:
				self._computed.register(expression)
		for key in held.keys() - wanted.keys():
			self._computed.release(key)
		if wanted:
			self._computedDemand[connection] = wanted
		else:
			self._computedDemand.pop(connection, None)
		log.info(f'connection {connection} needs {len(wanted)} computed keys')
		self._computed.republish(wanted.keys())
		finish(encode_computed_sync_response(request_id=request_id, ok=True, rejected=rejected))

	def handle_disconnect(self, connection: int) -> None:
		"""WireServer.on_disconnect - runs on the server's asyncio thread.
		Releases what the closed connection held."""
		self._qt_invoker.invoke(lambda: self._release_connection(connection))

	def _release_connection(self, connection: int) -> None:
		held = self._computedDemand.pop(connection, None)
		if not held or self._computed is None:
			return
		for key in held:
			self._computed.release(key)
		log.info(f'connection {connection} closed, released {len(held)} computed keys')

	async def handle_plugin_command(self, message: dict) -> dict:
		"""The coroutine WireServer awaits per 'plugin_command' (server.py's
		on_request hook) - runs on the server's asyncio thread, same as
		handle_ts_request. Marshals the actual start/stop/restart onto the Qt
		main thread (where plugins live) and awaits the result without blocking
		this loop."""
		loop = asyncio.get_running_loop()
		fut = loop.create_future()
		self._qt_invoker.invoke(lambda: self._resolve_plugin_command(message, loop, fut))
		return await fut

	def _resolve_plugin_command(self, message: dict, loop: asyncio.AbstractEventLoop, fut: asyncio.Future) -> None:
		"""Runs on the Qt main thread (via _qt_invoker). Calls the target
		plugin's start()/stop()/restart() (restart composes stop()+start(),
		since Plugin defines no restart of its own) and replies ok/error."""
		request_id = message['id']
		name = message['name']
		command = message['command']

		def _set_result(response: dict) -> None:
			if not fut.done():
				fut.set_result(response)

		def finish(response: dict) -> None:
			loop.call_soon_threadsafe(_set_result, response)

		if command not in ('start', 'stop', 'restart'):
			finish(encode_plugin_command_response(request_id=request_id, name=name, ok=False, error=f'unknown command: {command!r}'))
			return

		plugin = self._plugins.get(name)
		if plugin is None:
			finish(encode_plugin_command_response(request_id=request_id, name=name, ok=False, error=f'unknown plugin: {name!r}'))
			return

		try:
			if command == 'start':
				plugin.start()
			elif command == 'stop':
				plugin.stop()
			else:  # restart
				plugin.stop()
				plugin.start()
		except Exception as e:
			finish(encode_plugin_command_response(request_id=request_id, name=name, ok=False, error=repr(e)))
			return
		finish(encode_plugin_command_response(request_id=request_id, name=name, ok=True))
