"""WireServer — the backend half of the process split (Phase 4.2).

An aiohttp WebSocket server that broadcasts encoded container-update messages
(the dicts from ``messages.encode_container``, wrapped in an envelope) to every
connected frontend, and replays the latest state to a newly-connected one so a
late joiner isn't blank.

This is the transport counterpart to ``LoopbackBridge``'s send half: loopback
hands the encoded dict straight to the decode half in-process; the WireServer
puts it on a real socket instead.

Frontend->backend messages ('ts_request', the timeseries-over-wire milestone)
are dispatched through the optional ``on_request`` hook rather than handled
here directly — this class stays ignorant of message-shape specifics beyond
"it's JSON"; response-shaping (including error cases) lives in the handler
(lib/wire/backend.py) and messages.py.
"""
import json
from itertools import count
from typing import Awaitable, Callable, Dict, List, Optional, Set

from aiohttp import WSMsgType, web

from LevityDash.lib.log import LevityPluginLog

log = LevityPluginLog.getChild('Wire').getChild('Server')

_unencodable: Set[str] = set()


def _unencodableAsNull(value):
	"""json.dumps' fallback: a value with no JSON form goes out as null, logged once per type.

	A bare sentinel that slipped into a message used to raise here, which dropped the frontend, and the same message
	was replayed to it on reconnect, so it was dropped again every few seconds and the display stayed blank."""
	name = type(value).__qualname__
	if name not in _unencodable:
		_unencodable.add(name)
		log.error(f'a wire message held a {name} ({value!r}) with no JSON form; sent as null')
	return None


def _dumps(message: dict) -> str:
	return json.dumps(message, default=_unencodableAsNull)

__all__ = ['WireServer']


class WireServer:
	def __init__(
		self, host: str = '127.0.0.1', port: int = 0, path: str = '/ws',
		on_request: Optional[Callable[[dict], Awaitable[dict]]] = None,
	):
		# port=0 lets the OS pick a free port; the bound port is resolved in
		# start() so tests (and eventually a spawned frontend) can read it back.
		self.host = host
		self.port = port
		self.path = path
		# Handles a parsed frontend->backend request dict, returns the
		# finished response dict. Settable post-construction too (see
		# lib/backend.py, where the handler needs a RemoteBackend that isn't
		# built yet at server-construction time).
		self.on_request = on_request
		# Called with a connection id when that client's socket closes, so a
		# handler holding per-connection state (computed_sync) can drop it.
		self.on_disconnect: Optional[Callable[[int], None]] = None
		# What a client that connects is sent besides the latest updates: finished messages, made at that moment.
		self.snapshot: Optional[Callable[[], List[dict]]] = None
		self._clients: Set[web.WebSocketResponse] = set()
		self._connectionIds = count(1)
		# One cumulative 'update' per source, replayed to new clients: the newest
		# envelope with every key's latest container merged in. Updates are
		# incremental (changed keys only), and a key such as the daily forecast
		# is published once per fetch, so keeping only the last batch left a
		# frontend that connected late without sunrise, sunset and the daily totals.
		self._latest: Dict[str, dict] = {}
		# Most recent 'plugin_status', replayed alongside _latest on connect.
		# Heartbeats are deliberately NOT retained - replaying a stale one
		# would assert liveness the backend hasn't actually demonstrated.
		self._latestStatus: Optional[dict] = None
		self._app = web.Application()
		self._app.router.add_get(path, self._handle_ws)
		self._runner: Optional[web.AppRunner] = None
		self._site: Optional[web.TCPSite] = None

	@property
	def url(self) -> str:
		return f'ws://{self.host}:{self.port}{self.path}'

	async def start(self) -> None:
		self._runner = web.AppRunner(self._app)
		await self._runner.setup()
		self._site = web.TCPSite(self._runner, self.host, self.port)
		await self._site.start()
		if self.port == 0:
			# resolve the OS-assigned port off the actual bound socket
			for sock in self._site._server.sockets:
				self.port = sock.getsockname()[1]
				break
		log.info(f'WireServer listening on {self.url}')

	async def stop(self) -> None:
		for ws in list(self._clients):
			await ws.close()
		self._clients.clear()
		if self._runner is not None:
			await self._runner.cleanup()
			self._runner = None
			self._site = None

	async def _safe_send(self, ws: web.WebSocketResponse, payload: str) -> bool:
		"""Send an already-serialized payload to one connection, dropping it
		from ``_clients`` on failure (a dead/closing socket) rather than
		raising - shared by broadcast's fan-out and the unicast ts_response
		reply below. Takes a pre-serialized string, not a dict, so broadcast
		can still serialize once and reuse it across every client."""
		try:
			await ws.send_str(payload)
			return True
		except Exception as e:
			log.warning(f'dropping client after send failure: {e!r}')
			self._clients.discard(ws)
			return False

	async def broadcast(self, message: dict) -> None:
		match message.get('type'):
			case 'update' if (name := message.get('source', {}).get('name')) is not None:
				kept = self._latest.get(name)
				merged = {**(kept['updates'] if kept else {}), **message.get('updates', {})}
				self._latest[name] = {**message, 'updates': merged}
			case 'plugin_status':
				# Replayed to late joiners for the same reason updates are: the
				# backend only re-sends this on *change*, so a frontend that
				# connects during a quiet period would otherwise show no plugins
				# at all until something happened to toggle.
				self._latestStatus = message
		if not self._clients:
			return
		payload = _dumps(message)
		for ws in list(self._clients):
			await self._safe_send(ws, payload)

	async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
		ws = web.WebSocketResponse(heartbeat=30)
		await ws.prepare(request)
		self._clients.add(ws)
		connection = next(self._connectionIds)
		# replay current snapshot so a late-joining frontend starts populated
		for message in self._latest.values():
			await self._safe_send(ws, _dumps(message))
		if self._latestStatus is not None:
			await self._safe_send(ws, _dumps(self._latestStatus))
		for message in self.snapshot() if self.snapshot is not None else ():
			await self._safe_send(ws, _dumps(message))
		try:
			async for msg in ws:
				if msg.type == WSMsgType.TEXT:
					await self._handle_incoming(ws, msg.data, connection)
				elif msg.type == WSMsgType.ERROR:
					log.warning(f'client socket error: {ws.exception()!r}')
					break
		finally:
			self._clients.discard(ws)
			if self.on_disconnect is not None:
				try:
					self.on_disconnect(connection)
				except Exception as e:
					log.error(f'on_disconnect handler raised for connection {connection}: {e!r}')
		return ws

	async def _handle_incoming(self, ws: web.WebSocketResponse, raw: str, connection: int = 0) -> None:
		try:
			incoming = json.loads(raw)
		except Exception as e:
			log.warning(f'failed to parse client message: {e!r}')
			return
		# Frontend->backend request types that expect a unicast reply keyed by
		# id (ts_request, plugin_command, computed_sync). Anything else is
		# ignored rather than erroring, so an older/newer client can't crash
		# this connection.
		if incoming.get('type') not in ('ts_request', 'plugin_command', 'computed_sync'):
			return
		# Which socket sent it, for handlers that keep per-connection state.
		# Set here rather than trusted from the client.
		incoming['connection'] = connection
		if self.on_request is None:
			log.warning(f'{incoming.get("type")} {incoming.get("id")} received but no handler is wired up')
			return
		try:
			response = await self.on_request(incoming)
		except Exception as e:
			log.error(f'on_request handler raised for {incoming.get("id")}: {e!r}')
			return
		await self._safe_send(ws, _dumps(response))
