"""RemoteConnection — the mode=remote frontend integration (Phase 4.2 step 4).

Owns everything between the socket and the dispatcher:

- a dedicated thread running its own asyncio loop (the same
  loop-per-thread pattern every plugin uses) with a ``WireClient`` inside a
  reconnect/backoff loop — the backend may not be up yet, may restart, etc.;
- a ``RemoteFrontend`` that turns each update message into
  ``{key: RemoteContainer}`` batches for ``dispatcher.update``;
- the **single GUI-thread hop** between them: every received message is
  marshaled onto the GUI thread *before* ``RemoteFrontend`` touches any
  container the scene graph can see. This is the roadmap's design requirement
  for this seam (it's what retires the QBasicTimer off-thread startup burst in
  the remote architecture) — not an optimization.
- ``request_timeseries`` (timeseries-over-wire milestone): the GUI-thread ->
  wire-thread direction. Called from ``RemoteContainer.prepare_for_ts_
  connection`` (containers.py), it hops onto the wire thread via
  ``call_soon_threadsafe``, sends a request through the live ``WireClient``,
  awaits the matching response, then marshals the result back through the
  same ``_GuiMarshal`` used for received 'update' messages - so a caller on
  the GUI thread never touches the socket/asyncio loop directly either way.

Constructed on the GUI thread (dispatcher __init__ runs there), which pins the
marshal QObject's thread affinity correctly.
"""
import asyncio
import os
import threading
from time import monotonic
from typing import Callable, Dict, Optional, Tuple, TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, Signal, Slot

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.wire.client import WireClient
from LevityDash.lib.wire.frontend import RemoteFrontend
from LevityDash.lib.wire.messages import PluginState, build_computed_sync, build_plugin_command, decode_computed_sync_response

if TYPE_CHECKING:
	from LevityDash.lib.plugins.categories import CategoryItem
	from LevityDash.lib.plugins.dispatcher import PluginValueDirectory
	from LevityDash.lib.plugins.expressions import Expression

log = LevityPluginLog.getChild('Wire').getChild('Remote')

__all__ = ['RemoteConnection']

_RECONNECT_MAX_SECONDS = 30

#: How long without a heartbeat before the backend is treated as stale. The
#: backend beats every _HEARTBEAT_INTERVAL (lib/backend.py); this allows two
#: missed beats plus slack, so a single dropped/late beat is not reported as a
#: fault. A stale connection is NOT the same as a closed one - the socket can
#: stay open while the backend's Qt loop is wedged, which is exactly the case
#: an aiohttp-level ping cannot detect and this watchdog can.
_HEARTBEAT_STALE_AFTER = 16.0


def _batchInterval() -> float:
	"""Seconds between GUI-thread applications of received updates (``LEVITY_WIRE_BATCH``; 0 applies each at once).

	A board that shows a reading to a decimal does not change faster than it can be read, but every update walks
	the widgets bound to its key and can repaint a card. A burst (a plugin publishing a dozen keys, one after
	another) therefore lands as one batch, and a key that moved twice in the interval is applied once."""
	try:
		return max(0.0, float(os.environ.get('LEVITY_WIRE_BATCH', '1.0')))
	except ValueError:
		return 1.0


class _GuiMarshal(QObject):
	"""Queues a callable onto the thread this object was created on (the GUI
	thread) via a queued signal - same shape as shared.py's _MainThreadCall,
	owned here so the wire layer controls its affinity explicitly.

	Also carries ``connectionStateChanged``: Qt's queued-connection
	cross-thread delivery is already proven safe by ``_invoke`` (emitted from
	the wire thread, delivered on this object's GUI-thread affinity), so a
	second Signal on the same QObject reuses that guarantee rather than
	needing its own marshal.
	"""

	_invoke = Signal(object)
	connectionStateChanged = Signal(str)  # 'connecting' | 'connected' | 'disconnected'
	pluginsChanged = Signal(dict)  # {name: PluginState}

	def __init__(self):
		super().__init__()
		self._invoke.connect(self._run, Qt.ConnectionType.QueuedConnection)

	@Slot(object)
	def _run(self, fn: Callable):
		fn()

	def invoke(self, fn: Callable):
		self._invoke.emit(fn)


class RemoteConnection:
	def __init__(self, dispatcher: 'PluginValueDirectory', url: str):
		self.url = url
		self._frontend = RemoteFrontend(
			on_update=dispatcher.update,
			ts_request_fn=self.request_timeseries,
			on_plugin_status=self._on_plugin_status,
			on_heartbeat=self._on_heartbeat,
		)
		self._marshal = _GuiMarshal()  # created here -> GUI-thread affinity
		self._batchEvery = _batchInterval()
		# Updates waiting for the next flush, keyed by source name then key: a container dict is the whole current
		# state of its key, so the newest one replaces an older one. Touched on the wire thread only.
		self._pending: Dict[str, dict] = {}
		self._flushAt = float('-inf')
		self._flushScheduled = False
		self._stop = threading.Event()
		self._client: Optional[WireClient] = None
		self._loop: Optional[asyncio.AbstractEventLoop] = None
		self._thread = threading.Thread(target=self._run, name='WireClientThread', daemon=True)
		self.connectionStateChanged = self._marshal.connectionStateChanged
		# Plain-attribute "last known state", not just the fire-and-forget
		# Signal: the wire thread starts connecting immediately, so a late
		# observer (e.g. a UI indicator built well after this constructor
		# returns) needs to read where things already stand rather than only
		# ever seeing whatever transition happens to fire *after* it
		# subscribes. Written from the wire thread, read from the GUI thread -
		# a single str attribute swap is atomic enough under the GIL without
		# a lock.
		self.state = 'connecting'
		#: Latest per-plugin health, and the Signal that fires when it changes.
		#: Same plain-attribute-plus-Signal pairing as `state` above, for the
		#: same reason: an observer built after the fact needs to read where
		#: things stand, not only see later transitions.
		self.plugins: Dict[str, PluginState] = {}
		self.pluginsChanged = self._marshal.pluginsChanged
		# monotonic(), not wall clock - staleness is an elapsed-time question
		# and must not be skewed by an NTP step or a DST change.
		self._lastHeartbeat: Optional[float] = None
		self._heartbeatSeq: Optional[int] = None
		# Computed keys this frontend needs (lib/plugins/computed.py). The
		# refcounts are GUI-thread state; _computedTexts is the snapshot the
		# wire thread sends, replaced whole (one attribute swap) on each
		# change, so the wire thread never reads a dict mid-mutation.
		self._computed: Dict['CategoryItem', list] = {}
		self._computedTexts: Tuple[str, ...] = ()
		self._computedSyncQueued = False
		self._thread.start()
		log.info(f'mode=remote: connecting to backend at {url}')

	# -- client thread ------------------------------------------------------

	def _on_message(self, message: dict) -> None:
		# client thread -> GUI thread, exactly once, at the seam
		if self._batchEvery <= 0 or message.get('type') != 'update' or self._loop is None:
			self._marshal.invoke(lambda: self._frontend.handle_message(message))
			return
		try:
			name = message['source']['name']
			pending = self._pending.get(name)
			if pending is None:
				self._pending[name] = message
			else:
				# Source info is the newest; the updates are the older ones with the newer laid over them.
				pending['source'] = message['source']
				pending['updates'].update(message['updates'])
		except Exception:  # noqa: BLE001 - an odd message goes through untouched
			self._marshal.invoke(lambda: self._frontend.handle_message(message))
			return
		if self._flushScheduled:
			return
		self._flushScheduled = True
		# The first update after a quiet spell goes at once; the rest wait out the interval.
		self._loop.call_later(max(0.0, self._flushAt + self._batchEvery - monotonic()), self._flushPending)

	def _flushPending(self) -> None:
		self._flushScheduled = False
		self._flushAt = monotonic()
		messages, self._pending = list(self._pending.values()), {}
		if not messages:
			return

		def apply() -> None:
			for message in messages:
				self._frontend.handle_message(message)

		self._marshal.invoke(apply)

	def _run(self) -> None:
		loop = asyncio.new_event_loop()
		self._loop = loop
		asyncio.set_event_loop(loop)
		try:
			loop.run_until_complete(self._connect_loop())
		finally:
			loop.close()

	def _set_state(self, state: str) -> None:
		self.state = state
		self._marshal.connectionStateChanged.emit(state)

	async def _connect_loop(self) -> None:
		backoff = 1
		while not self._stop.is_set():
			self._set_state('connecting')
			client = WireClient(self.url, self._on_message)
			self._client = client
			try:
				await client.connect()
				log.info(f'connected to backend at {self.url}')
				self._set_state('connected')
				# A new connection may be a new backend process that knows
				# nothing of this frontend's expressions: send them again.
				if self._computedTexts:
					self._queue_computed_sync()
				backoff = 1
				await client.wait_closed()
				log.warning('backend connection closed')
				self._set_state('disconnected')
			except Exception as e:
				log.warning(f'backend connection failed ({e!r}); retrying in {backoff}s')
				self._set_state('disconnected')
			finally:
				self._client = None
				try:
					await client.close()
				except Exception:
					pass
			if self._stop.is_set():
				break
			await asyncio.sleep(backoff)
			backoff = min(backoff * 2, _RECONNECT_MAX_SECONDS)

	# -- control plane (GUI thread: both callbacks arrive via _marshal) ------

	def _on_plugin_status(self, states: Dict[str, PluginState]) -> None:
		self.plugins = states
		self._marshal.pluginsChanged.emit(states)

	def _on_heartbeat(self, seq: int, uptime: float) -> None:
		# A sequence that goes backwards means a different backend process is
		# answering - it restarted while the socket happened to survive, or a
		# second backend took the port. Worth surfacing: the plugin snapshot
		# we're holding belongs to the old process.
		if self._heartbeatSeq is not None and seq < self._heartbeatSeq:
			log.warning(f'backend heartbeat sequence went backwards ({self._heartbeatSeq} -> {seq}); backend likely restarted')
			self.plugins = {}
			self._marshal.pluginsChanged.emit(self.plugins)
		self._heartbeatSeq = seq
		self._lastHeartbeat = monotonic()

	@property
	def secondsSinceHeartbeat(self) -> Optional[float]:
		"""Seconds since the last heartbeat, or None if none has arrived yet."""
		if self._lastHeartbeat is None:
			return None
		return monotonic() - self._lastHeartbeat

	@property
	def backendAlive(self) -> bool:
		"""Whether the backend is both connected and beating.

		Distinct from ``state == 'connected'``: a wedged backend keeps its
		socket open, so the transport looks healthy while nothing is actually
		being served. Callers wanting "can I trust this data" want this.
		"""
		if self.state != 'connected':
			return False
		since = self.secondsSinceHeartbeat
		# None => connected but no beat yet; treat as alive during the first
		# interval rather than flapping to 'stale' on every fresh connection.
		return since is None or since < _HEARTBEAT_STALE_AFTER

	# -- GUI thread ---------------------------------------------------------

	def request_timeseries(self, message: dict, on_response: Callable[[Optional[dict]], None]) -> None:
		"""Issue a ts_request on the wire thread; ``on_response`` fires on the
		GUI thread exactly once with the ts_response dict, or ``None`` on
		failure/no connection - the single GUI-thread hop this seam requires
		(same ``_marshal`` already used for ordinary 'update' messages)."""
		if self._loop is None:
			# connection thread hasn't reached _run yet (started() not called
			# out) - vanishingly unlikely given __init__ starts the thread
			# immediately, but fail soft rather than crash the caller.
			on_response(None)
			return

		def submit() -> None:
			client = self._client
			if client is None:
				self._marshal.invoke(lambda: on_response(None))
				return

			async def _do() -> None:
				try:
					# A series is hundreds of points; an underclocked backend needs longer than 10s.
					response = await client.request(message, timeout=60.0)
				except Exception as e:
					log.warning(f'timeseries request {message.get("id")} failed: {e!r}')
					response = None
				self._marshal.invoke(lambda: on_response(response))

			asyncio.ensure_future(_do())

		self._loop.call_soon_threadsafe(submit)

	def send_plugin_command(self, name: str, command: str, on_response: Callable[[Optional[dict]], None]) -> None:
		"""Issue a 'plugin_command' (start/stop/restart) on the wire thread;
		``on_response`` fires on the GUI thread exactly once with the
		'plugin_command_response' dict, or ``None`` on failure/no connection -
		the single GUI-thread hop this seam requires (same ``_marshal`` used for
		'update' and ts_request). Mirrors ``request_timeseries`` so both
		control-plane directions share one marshaling idiom."""
		if self._loop is None:
			on_response(None)
			return

		message = build_plugin_command(name=name, command=command)

		def submit() -> None:
			client = self._client
			if client is None:
				self._marshal.invoke(lambda: on_response(None))
				return

			async def _do() -> None:
				try:
					response = await client.request(message)
				except Exception as e:
					log.warning(f'plugin_command {message.get("id")} ({name}/{command}) failed: {e!r}')
					response = None
				self._marshal.invoke(lambda: on_response(response))

			asyncio.ensure_future(_do())

		self._loop.call_soon_threadsafe(submit)

	# -- computed keys (GUI thread) -----------------------------------------

	def acquire_expression(self, expression: 'Expression') -> None:
		"""Count one more user of ``expression``; the first one asks the
		backend to compute it. Results arrive as ordinary updates from the
		'Computed' source."""
		entry = self._computed.get(expression.key)
		if entry is not None:
			entry[1] += 1
			return
		self._computed[expression.key] = [expression, 1]
		self._computed_changed()

	def release_expression(self, expression: 'Expression') -> None:
		"""Count one fewer user; the last one tells the backend to stop."""
		entry = self._computed.get(expression.key)
		if entry is None:
			return
		entry[1] -= 1
		if entry[1] <= 0:
			del self._computed[expression.key]
			self._computed_changed()

	def _computed_changed(self) -> None:
		self._computedTexts = tuple(sorted(expression.text for expression, _ in self._computed.values()))
		# With no loop yet, the sync on connect sends the snapshot.
		if self._loop is not None:
			try:
				self._loop.call_soon_threadsafe(self._queue_computed_sync)
			except RuntimeError:
				pass  # the loop has closed: this connection is shutting down

	# -- computed keys (wire thread) ----------------------------------------

	def _queue_computed_sync(self) -> None:
		# Coalesces: a dashboard load acquires many expressions in one burst,
		# and every change before the send goes out rides in the same message,
		# because the send reads the newest snapshot.
		if self._computedSyncQueued:
			return
		self._computedSyncQueued = True
		asyncio.ensure_future(self._send_computed_sync())

	async def _send_computed_sync(self) -> None:
		self._computedSyncQueued = False
		client = self._client
		if client is None or self.state != 'connected':
			return  # the sync on connect covers it
		message = build_computed_sync(expressions=self._computedTexts)
		try:
			response = await client.request(message)
		except Exception as e:
			log.warning(f'computed_sync {message["id"]} failed: {e!r}')
			return
		ok, rejected, error = decode_computed_sync_response(response)
		if not ok:
			log.error(f'backend refused computed_sync: {error}')
		for text, reason in rejected.items():
			log.error(f'backend rejected computed value {text!r}: {reason}')

	def stop(self) -> None:
		self._stop.set()
