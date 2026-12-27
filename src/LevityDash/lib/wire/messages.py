"""Container-level wire messages.

Sits one layer above codec.py (which handles individual *values*): encodes a
live ``Container``'s current read-surface into a JSON-safe dict (the
backend/publish side) and applies a received dict onto a ``RemoteContainer``
(the frontend/decode side).

This is the exact encode/decode pair ``LoopbackBridge`` used to inline. It's
pulled out here so the loopback bridge (both halves in-process), and — from
Phase 4.2 — the real ``WireServer`` (encode half) and ``WireClient`` (decode
half), all share one implementation and can't drift apart. The dict shape
produced by ``encode_container`` and consumed by ``apply_container_update`` is
the wire message contract.

Also defines the 'ts_request'/'ts_response' pair (build_ts_request/
encode_ts_response/decode_ts_response) - the frontend->backend->frontend
counterpart to 'update' messages above, which only ever flow backend->
frontend. See lib/wire/server.py's unicast reply path and client.py's
request/response correlation for how these actually cross the wire.
"""
from datetime import datetime, timedelta
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple, TYPE_CHECKING
from uuid import uuid4

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.utils.various import NoValue
from LevityDash.lib.wire.codec import WIRE_VERSION, decode_timeseries_values, encode_timeseries_values, decode_value, encode_value
from LevityDash.lib.wire.containers import ContainerFlags, RemoteContainer

if TYPE_CHECKING:
	from LevityDash.lib.plugins.observation import Container

log = LevityPluginLog.getChild('Wire').getChild('Messages')

__all__ = [
	'encode_container', 'apply_container_update', 'encode_update_message', 'parse_update_message',
	'build_ts_request', 'encode_ts_response', 'decode_ts_response',
	'PluginState', 'plugin_key_count', 'encode_plugin_status', 'parse_plugin_status',
	'encode_heartbeat', 'parse_heartbeat',
	'PLUGIN_COMMANDS', 'build_plugin_command', 'encode_plugin_command_response', 'decode_plugin_command_response',
	'build_computed_sync', 'encode_computed_sync_response', 'decode_computed_sync_response',
]

# The flag fields a container advertises across the wire (isRealtime,
# isForecast, ...) - read off the live Container by name on encode, rebuilt
# into a ContainerFlags on decode.
_FLAG_NAMES = ContainerFlags._fields


def encode_container(container: 'Container') -> Optional[dict]:
	"""Encode a live ``Container``'s current read-surface to a JSON-safe dict.

	Returns ``None`` when the container has no value yet (nothing to push).
	Raises on a genuinely un-encodable value - callers relay per-key and skip
	the offending key so one bad value can't sink a whole batch.
	"""
	observationValue = container.value
	if observationValue is None:
		return None

	metadata = container.metadata or {}
	icon_alias = None
	rawValue = observationValue.value
	cleared = bool(getattr(observationValue, 'isCleared', False))
	if rawValue is NoValue and not cleared:
		# A recorded log with no entries yet answers NoValue, a bare object(): nothing to push.
		return None
	if cleared:
		rawValue = None
	elif metadata.get('type') == 'icon':
		# Icon objects carry a QFont and aren't wire-safe - push the alias
		# string and let the frontend resolve it lazily (see containers.py's
		# RemoteObservationValue.icon_alias).
		try:
			icon_alias = metadata.mapAlias(observationValue.rawValue)
		except Exception as e:
			log.warning(f'{container.key}: failed to resolve icon alias for wire push: {e}')
		rawValue = None

	wireMetadata = {k: metadata[k] for k in ('title', 'type', 'iconType') if k in metadata}
	if (shape := getattr(metadata, 'shape', None)) is not None:
		wireMetadata['shape'] = shape
	return {
		'value': encode_value(rawValue) if rawValue is not None else None,
		'timestamp': encode_value(observationValue.timestamp) if isinstance(observationValue.timestamp, datetime) else None,
		'title': container.title,
		'metadata': wireMetadata,
		'icon_alias': icon_alias,
		'flags': {name: getattr(container, name) for name in _FLAG_NAMES},
		# The source said it has no reading now. An older frontend ignores this and reads the None in `value`.
		**({'cleared': True} if cleared else {}),
	}


def apply_container_update(remoteContainer: RemoteContainer, incoming: dict) -> None:
	"""Apply a received wire message dict onto a frontend ``RemoteContainer``."""
	if incoming.get('cleared'):
		value = NoValue
	else:
		value = decode_value(incoming['value']) if incoming['value'] is not None else None
	remoteContainer._update(
		value=value,
		timestamp=decode_value(incoming['timestamp']) if incoming['timestamp'] is not None else None,
		metadata=incoming['metadata'],
		flags=ContainerFlags(**incoming['flags']),
		title=incoming['title'],
		icon_alias=incoming['icon_alias'],
	)


# --- envelope level: a full 'update' message wrapping per-key container dicts ---

def encode_update_message(*, name: str, defaultFor=None, enabled: bool = True, running: bool = True, priority: float = 0, maxAge=None, updates: dict) -> dict:
	"""Wrap already-encoded container dicts in a full 'update' wire message.

	``updates`` maps ``str(key) -> encode_container(container)``. Kept separate
	from encode_container so the per-key encode and the envelope stay independent
	(the server encodes each changed container, then wraps the batch here).
	"""
	return {
		'v': WIRE_VERSION,
		'type': 'update',
		'source': {
			'name': name,
			'defaultFor': sorted(defaultFor or ()),
			'enabled': bool(enabled),
			'running': bool(running),
			'priority': priority,
			'maxAge': maxAge.total_seconds() if maxAge is not None else None,
		},
		'updates': updates,
	}


def parse_update_message(message: dict) -> tuple[dict, dict]:
	"""Split an 'update' message into ``(source_info, {str(key): container_dict})``."""
	return message['source'], message['updates']


# --- timeseries request/response: the frontend->backend->frontend counterpart
# to the backend->frontend-only 'update' messages above ---

def build_ts_request(*, source: str, key: str, min_period: Optional[timedelta], max_period: Optional[timedelta]) -> dict:
	"""Build a 'ts_request' message asking a concrete source (never AnySource -
	dispatcher-side resolution already picked one, see dispatcher.py's
	getPreferredSourceContainer) for a columnar timeseries snapshot of one key.

	min_period/max_period mirror Container.timeseries' own construction
	(observation.py, default ±3h) rather than an explicit start/end - the
	wire protocol doesn't need to know about a Graph's viewport, which
	re-slices client-side out of whatever window it's handed either way.
	"""
	return {
		'v': WIRE_VERSION,
		'type': 'ts_request',
		'id': str(uuid4()),
		'source': source,
		'key': key,
		'minPeriod': min_period.total_seconds() if min_period is not None else None,
		'maxPeriod': max_period.total_seconds() if max_period is not None else None,
	}


def encode_ts_response(*, request_id: str, source: str, key: str, ok: bool, items: Optional[Sequence[Any]] = None, error: Optional[str] = None, fallback: Any = None) -> dict:
	"""Build the matching 'ts_response' - same `id` as the request it answers,
	so the client can correlate it (see client.py's pending-futures map)."""
	return {
		'v': WIRE_VERSION,
		'type': 'ts_response',
		'id': request_id,
		'ok': ok,
		'error': error,
		'source': source,
		'key': key,
		'timeseries': encode_timeseries_values(items, fallback=fallback) if (ok and items is not None) else None,
	}


def decode_ts_response(message: dict) -> Tuple[bool, List[Tuple[datetime, Any]], Optional[str]]:
	"""Decode a 'ts_response' into (ok, [(timestamp, value), ...], error).
	Always returns a (possibly empty) list - never raises - so callers don't
	need a separate empty/error branch beyond checking `ok`."""
	return message['ok'], decode_timeseries_values(message.get('timeseries')), message.get('error')


# --- control plane: plugin health + liveness -------------------------------
#
# Two message types, both backend->frontend broadcast, deliberately separate:
#
# 'heartbeat' is small and unconditional. It answers "is the backend process
# still alive and pumping?" even when no plugin has published for a while -
# which is the normal state for a weather backend on a slow poll interval, so
# silence on the update channel says nothing about health.
#
# 'plugin_status' is the per-plugin snapshot and is sent on change (plus once
# to each newly-connected client, replayed by WireServer). It is NOT a
# liveness signal: an unchanged status is not resent, so its absence is
# expected. Read staleness off the heartbeat, never off this.


class PluginState(NamedTuple):
	"""One plugin's health as seen from the frontend."""

	name: str
	enabled: bool
	running: bool
	keyCount: int
	#: When the backend last saw this plugin publish, or None if never. Sourced
	#: from RemoteBackend's own view of publishes rather than from Plugin
	#: internals - the backend already sees every publish, and nothing on
	#: Plugin tracks this today.
	lastPublish: Optional[datetime] = None
	#: The backend watchdog's verdict (`ok`, `quiet` or `silent`; see lib/plugins/watchdog.py), or '' when it has none
	#: (the watchdog is off, the plugin is stopped, or the backend is older).
	health: str = ''


def plugin_key_count(plugin: Any) -> int:
	"""How many keys a plugin currently exposes.

	``Plugin`` defines no ``__len__`` (the ``__len__`` nearby in plugin.py
	belongs to its observation-class dict, not the plugin), so ``len(plugin)``
	raises TypeError - which an over-broad except silently reported as 0 for
	every plugin, including busy ones. ``keys()`` is the real published
	surface; the fallbacks keep lightweight test stand-ins working.
	"""
	for source in (
		lambda: len(plugin.keys()),
		lambda: len(plugin.containers),
		lambda: len(plugin),
	):
		try:
			return int(source())
		except Exception:
			continue
	return 0


def encode_plugin_status(*, plugins: Sequence[Any], lastPublish: Optional[dict] = None, health: Optional[dict] = None) -> dict:
	"""Build a 'plugin_status' message from live plugin objects.

	Attributes are read duck-typed (``name``/``enabled``/``running``, and
	``len()`` for the key count) so tests can pass stand-ins without
	constructing a real ``Plugin`` - the same approach ``tests/wire`` already
	takes for containers.
	"""
	lastPublish = lastPublish or {}
	health = health or {}
	entries = []
	for plugin in plugins:
		name = getattr(plugin, 'name', None)
		if name is None:
			continue
		keyCount = plugin_key_count(plugin)
		published = lastPublish.get(name)
		entries.append({
			'name': name,
			'enabled': bool(getattr(plugin, 'enabled', False)),
			'running': bool(getattr(plugin, 'running', False)),
			'keyCount': keyCount,
			'lastPublish': encode_value(published) if isinstance(published, datetime) else None,
			'health': health.get(name) or '',
		})
	return {
		'v': WIRE_VERSION,
		'type': 'plugin_status',
		'plugins': sorted(entries, key=lambda e: e['name']),
	}


def parse_plugin_status(message: dict) -> Dict[str, PluginState]:
	"""Decode a 'plugin_status' message into ``{name: PluginState}``.

	Never raises on a malformed entry - a plugin the frontend can't understand
	is skipped rather than sinking the whole snapshot, matching the per-key
	resilience the update path already relays with.
	"""
	states: Dict[str, PluginState] = {}
	for entry in message.get('plugins') or ():
		try:
			published = entry.get('lastPublish')
			states[entry['name']] = PluginState(
				name=entry['name'],
				enabled=bool(entry.get('enabled', False)),
				running=bool(entry.get('running', False)),
				keyCount=int(entry.get('keyCount') or 0),
				lastPublish=decode_value(published) if published is not None else None,
				health=str(entry.get('health') or ''),
			)
		except Exception as e:
			log.warning(f'skipping malformed plugin_status entry {entry!r}: {e!r}')
	return states


def encode_heartbeat(*, seq: int, uptime: float) -> dict:
	"""Build a 'heartbeat'. ``seq`` increments per beat so a frontend can spot
	a backend restart (the sequence going backwards) as distinct from a
	reconnect, and ``uptime`` is seconds since the backend started."""
	return {
		'v': WIRE_VERSION,
		'type': 'heartbeat',
		'seq': int(seq),
		'uptime': float(uptime),
	}


def decode_heartbeat(message: dict) -> Tuple[int, float]:
	"""Decode a 'heartbeat' into ``(seq, uptime)``."""
	return int(message.get('seq') or 0), float(message.get('uptime') or 0.0)


# Legacy alias kept because existing callers (frontend.py) import parse_heartbeat.
def parse_heartbeat(message: dict) -> Tuple[int, float]:
	return decode_heartbeat(message)


# --- control plane: plugin start/stop/restart commands ------------------
#
# The frontend->backend half of the control plane (the read-only health half -
# heartbeat + plugin_status - is above). A 'plugin_command' is a unicast request
# like 'ts_request' (same id-correlation shape, see client.py): the frontend asks
# the backend to start/stop/restart one plugin, and the backend replies with a
# 'plugin_command_response' carrying ok/error. It is NOT broadcast and NOT
# replayed - a command is a one-shot imperative, not state to be observed.
#
# The command set is intentionally small and composes with Plugin's existing
# abstract surface (start/stop; no restart exists on Plugin, so the backend
# resolver composes stop()+start()). 'enable'/'disable' would touch persisted
# config and are deliberately out of scope for this slice.

#: The commands a 'plugin_command' may carry. Kept as a tuple of str so the
#: server can whitelist request types without importing this module's internals.
PLUGIN_COMMANDS = ('start', 'stop', 'restart')


def build_plugin_command(*, name: str, command: str) -> dict:
	"""Build a 'plugin_command' asking the backend to run ``command`` on the
	plugin named ``name``.

	``command`` must be one of ``PLUGIN_COMMANDS``; the backend also validates
	this and replies with ``ok=False`` for an unknown command rather than
	raising, so an older/newer client can't crash the connection.
	"""
	return {
		'v': WIRE_VERSION,
		'type': 'plugin_command',
		'id': str(uuid4()),
		'name': name,
		'command': command,
	}


def encode_plugin_command_response(*, request_id: str, name: str, ok: bool, error: Optional[str] = None) -> dict:
	"""Build the matching 'plugin_command_response' - same `id` as the command
	it answers, so the client can correlate it (see client.py's pending-futures
	map, identical to ts_response)."""
	return {
		'v': WIRE_VERSION,
		'type': 'plugin_command_response',
		'id': request_id,
		'name': name,
		'ok': bool(ok),
		'error': error,
	}


def decode_plugin_command_response(message: dict) -> Tuple[bool, Optional[str]]:
	"""Decode a 'plugin_command_response' into ``(ok, error)``. Always returns a
	(bool, str|None) pair - never raises - so callers don't need a separate
	error branch beyond checking ``ok``."""
	return bool(message.get('ok', False)), message.get('error')


# --- computed keys: which expressions a frontend needs -----------------------
#
# A frontend loads the .levity file, so only it knows which expressions the
# dashboard uses (docs/tasks/value-sources.md). 'computed_sync' tells the
# backend, and the backend publishes each result under its computed key through
# the ordinary 'update' path, with the source 'Computed'.
#
# The message carries the frontend's *whole* set, not a change. That makes it
# idempotent: the frontend sends it again after every reconnect (the backend
# may have restarted and forgotten everything), and a repeated or reordered
# message cannot leave a count wrong. The backend keeps one set per connection
# and drops it when the connection closes, so a frontend that goes away stops
# costing computations. The same id-correlated reply as 'plugin_command'
# reports the expressions the backend could not parse.


def build_computed_sync(*, expressions: Sequence[str]) -> dict:
	"""Build a 'computed_sync' carrying every expression text this frontend
	currently needs. An empty list releases everything."""
	return {
		'v': WIRE_VERSION,
		'type': 'computed_sync',
		'id': str(uuid4()),
		'expressions': sorted(set(expressions)),
	}


def encode_computed_sync_response(*, request_id: str, ok: bool, rejected: Optional[Dict[str, str]] = None, error: Optional[str] = None) -> dict:
	"""Build the matching 'computed_sync_response'. ``rejected`` maps each
	expression text the backend refused to the reason; the rest are live."""
	return {
		'v': WIRE_VERSION,
		'type': 'computed_sync_response',
		'id': request_id,
		'ok': bool(ok),
		'error': error,
		'rejected': dict(rejected or {}),
	}


def decode_computed_sync_response(message: dict) -> Tuple[bool, Dict[str, str], Optional[str]]:
	"""Decode a 'computed_sync_response' into ``(ok, rejected, error)``. Never
	raises."""
	rejected = message.get('rejected')
	return bool(message.get('ok', False)), dict(rejected) if isinstance(rejected, dict) else {}, message.get('error')
