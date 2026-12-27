"""Frontend-side stand-ins for the plugin-layer classes that
`MultiSourceContainer` reconciliation and display widgets read directly:
`observation.Container` -> `RemoteContainer`, `plugin.Plugin` -> `RemoteSource`,
`plugin.utils.Publisher` -> `RemotePublisher`.

These hold state pushed over the wire (or, in loopback mode, copied
in-process from a real `Container`) rather than owning live plugin
connections. Per the CONFIRMED seam (see the revival plan, Phase 4): value
approximation (`nowFromTimeseries`) already happened backend-side by the
time a push arrives, so `.value`/`.now`/`.realtime`/`.nowFromTimeseries` all
just return the one value that was pushed - the frontend never resolves an
approximation itself, it only reconciles *which source's* pushed value to
show (that logic lives unchanged in `MultiSourceContainer`, operating on
these stand-ins instead of real `Container`s).

Scope note: `.hourly`/`.daily` still return `None` (no daily/hourly wire
support yet). `.timeseries`/`.timeseriesAll` are now backed by
`RemoteTimeSeries` (the timeseries-over-wire milestone) - populated once
`RemoteContainer.prepare_for_ts_connection` gets a response back from the
backend; `None` until then, exactly like a real `Container` before its
first `.timeseries.update()`. Once populated, the series is fetched again
whenever the backend pushes an update for the same (source, key) - see
`RemoteContainer._update`.
"""
from datetime import datetime, timedelta
from time import monotonic
from typing import Any, Callable, Dict, Hashable, List, NamedTuple, Optional, Set, Type

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.plugins.observation import RealtimeSource, TimeSeriesItem
from LevityDash.lib.plugins.utils import ChannelSignal, GuardedRequest, Request
from LevityDash.lib.utils.various import NoValue

# NOTE: messages.py imports ContainerFlags/RemoteContainer from this module -
# build_ts_request/decode_ts_response are imported lazily inside the methods
# that use them (RemoteSource.request_timeseries, Container.prepare_for_ts_
# connection) to avoid a circular import at module load time.

log = LevityPluginLog.getChild('Wire')

__all__ = ['ContainerFlags', 'RemoteObservationValue', 'RemotePublisher', 'RemoteSource', 'RemoteContainer', 'RemoteTimeSeries']

_DEFAULT_MIN_PERIOD = timedelta(hours=-3)
_DEFAULT_MAX_PERIOD = timedelta(hours=3)


class ContainerFlags(NamedTuple):
	"""The is*-flag snapshot pushed alongside a value. Backend computes
	these once (they follow from the plugin's observation periods, see
	Container.isRealtime/.isForecast/etc.) rather than recomputing them
	frontend-side from data it doesn't have."""
	isRealtime: bool = False
	isRealtimeApproximate: bool = False
	isForecast: bool = False
	isTimeseries: bool = False
	isDaily: bool = False
	isDailyForecast: bool = False
	isDailyOnly: bool = False
	isTimeseriesOnly: bool = True


class _RemoteValueSource:
	"""Stand-in for the ObservationDict a pushed value came from (what
	`ObservationValue.source` returns live). Widget code (Realtime.py's stale
	label, `__updateTimeOffsetLabel`) reads exactly two things off it:
	``isinstance(source, RealtimeSource)`` to pick the staleness threshold,
	and ``.period`` as that threshold for polled sources. Remote mode can't
	know the backend's poll period, so polled values reuse the same 15-minute
	fallback streaming sources get - if the label needs live parity there,
	the period has to cross the wire, not be guessed here."""

	period = timedelta(minutes=15)

	def __init__(self, name: str):
		self.name = name


@RealtimeSource.register
class _RemoteRealtimeValueSource(_RemoteValueSource):
	"""The streaming variant - registered so ``isinstance(source, RealtimeSource)``
	holds, exactly as it would for a live WeatherFlow/Govee value. Chosen per
	update from the container's wire-pushed ``isRealtime`` flag."""


class RemoteObservationValue:
	"""Stand-in for `observation.ObservationValue`. Holds an already
	backend-converted value (a real unitcorn Measurement, a datetime, or
	a plain scalar) - no schema, no unit conversion, no rawValue/value
	distinction, since the backend already did that work before pushing.

	`icon_alias`, when set, means the pushed value is the plain alias string
	for an icon-type key (e.g. 'clear-day') rather than a resolved Icon -
	Icon objects carry a QFont and are not wire-safe, so icon resolution
	(`getIcon()`, a Qt-touching call) happens here, lazily, frontend-side -
	never on the backend.
	"""

	__slots__ = ('_value', '_timestamp', '_metadata', '_icon_alias', '_source')

	def __init__(self, value: Any, timestamp=None, metadata: Optional[dict] = None, icon_alias: Optional[str] = None, source: Optional[_RemoteValueSource] = None):
		self._value = value
		self._timestamp = timestamp
		self._metadata = metadata if metadata is not None else {}
		self._icon_alias = icon_alias
		self._source = source

	@property
	def source(self) -> Optional[_RemoteValueSource]:
		return self._source

	@property
	def value(self) -> Any:
		if self._icon_alias is not None:
			from LevityDash.lib.ui.icons import getIcon
			return getIcon(self._icon_alias)
		return self._value

	@property
	def rawValue(self) -> Any:
		return self._value

	@property
	def timestamp(self):
		return self._timestamp

	@property
	def isValid(self) -> bool:
		return self._value is not None and self._value is not NoValue

	@property
	def isCleared(self) -> bool:
		return self._value is NoValue

	@property
	def metadata(self) -> dict:
		return self._metadata

	@property
	def isIcon(self) -> bool:
		return self._metadata.get('type') == 'icon'

	@property
	def icon(self):
		return self.value if self.isIcon else None

	def __getitem__(self, item):
		if isinstance(item, str) and item.startswith('@'):
			value = self.value
			result = getattr(value, item[1:], None)
			if result is not None:
				return result
			raise AttributeError(item)
		if item in self._metadata:
			return self._metadata[item]
		return getattr(self, item)

	def __str__(self):
		return str(self.value)

	def __format__(self, format_spec: str):
		# Delegates to the underlying value's own __format__ (unitcorn
		# Measurements implement precision/unit formatting themselves).
		# Does not replicate ObservationValue's 'human' relative-date DSL -
		# a documented simplification, not a correctness gap: timestamp
		# values still format via unitcorn's own Time type.
		value = self.value
		spec = format_spec.replace('human', '').strip(':')
		try:
			return format(value, spec)
		except (TypeError, ValueError):
			return str(value)

	def __repr__(self):
		return f'RemoteObservationValue({self._value!r})'


class RemotePublisher:
	"""Stand-in for `plugins.utils.Publisher`. Owns the per-key
	`ChannelSignal`s for one `RemoteSource`, mirroring how a real `Plugin`'s
	`Publisher` owns them - so `RemoteContainer.channel` and
	`RemoteSource.publisher.disconnectChannel(...)` (both are called by
	widget code, see Realtime.py's connect/disconnect pair) behave
	identically to the real thing."""

	def __init__(self, source: 'RemoteSource'):
		self.source = source
		self.__channels: Dict[CategoryItem, ChannelSignal] = {}

	def connectChannel(self, key: CategoryItem, slot: Callable) -> bool | ChannelSignal:
		channel = self.__channels.get(key, None)
		if channel is None:
			channel = self.__channels[key] = ChannelSignal(self.source, key)
		return channel if channel.connectSlot(slot) else False

	def disconnectChannel(self, key: CategoryItem, slot: Callable) -> bool:
		channel = self.__channels.get(key, None)
		if channel is not None:
			return channel.disconnectSlot(slot)
		return False


class _RemoteConfig:
	"""Stand-in for the slice of `PluginConfig` that reconciliation reads:
	`defaultFor` (source-priority tie-breaking) and `['enabled']`."""

	def __init__(self, defaultFor: Optional[Set[str]] = None, enabled: bool = True, priority: float = 0, maxAge: Optional[timedelta] = None):
		self.defaultFor = defaultFor or set()
		self.priority = priority
		self.maxAge = maxAge
		self._enabled = enabled

	def __getitem__(self, key):
		if key == 'enabled':
			return self._enabled
		raise KeyError(key)


class RemoteSource:
	"""Stand-in for `plugin.Plugin`. Carries just enough source identity/
	metadata for `MultiSourceContainer`'s reconciliation (source name,
	defaultFor, enabled/running) and for widgets that read `container.source`
	directly (`.name`, `.publisher.disconnectChannel`).

	Owns the `RemoteContainer` registry for this source and resolves
	`self[key] -> RemoteContainer`, which is also how a container's own
	channel-publish loop closes: `RemoteContainer.channel.publish({self})`
	relies on `MultiSourceChannel.publish` grouping by `obs.source[key]`
	(see `dispatcher.MultiSourceChannel.publish`) - a RemoteContainer
	stands in as its own "observation" for that lookup.
	"""

	def __init__(
		self, name: str, defaultFor: Optional[Set[str]] = None, enabled: bool = True, running: bool = True,
		priority: float = 0, maxAge: Optional[timedelta] = None, ts_request_fn: Optional[Callable[[dict, Callable], None]] = None,
	):
		self.name = name
		self.config = _RemoteConfig(defaultFor=defaultFor, enabled=enabled, priority=priority, maxAge=maxAge)
		self.running = running
		self.publisher = RemotePublisher(self)
		self._containers: Dict[CategoryItem, 'RemoteContainer'] = {}
		# The actual cross-thread request primitive (RemoteConnection.
		# request_timeseries) - None when there's no live connection (e.g. in
		# tests), in which case request_timeseries degrades to "no data"
		# synchronously rather than hanging.
		self._ts_request_fn = ts_request_fn

	@property
	def enabled(self) -> bool:
		return self.config['enabled']

	def request_timeseries(self, key: CategoryItem, min_period: Optional[timedelta], max_period: Optional[timedelta], on_response: Callable[[Optional[dict]], None]) -> None:
		if self._ts_request_fn is None:
			on_response(None)
			return
		from LevityDash.lib.wire.messages import build_ts_request  # deferred - see module note
		message = build_ts_request(source=self.name, key=str(key), min_period=min_period, max_period=max_period)
		self._ts_request_fn(message, on_response)

	# --- the slice of Plugin's observation-surface that MultiSourceContainer
	# reads during reconciliation (dispatcher.py's .realtime/.timeseries/
	# .hourly/.daily fallbacks) and the status bar's value path (app.py
	# StatusBarItem.value -> container.realtime). Timeseries don't cross the
	# wire yet (Phase 4.4), so those report unavailable.

	@property
	def hourly(self):
		return None

	@property
	def daily(self):
		return None

	def hasRealtimeFor(self, key) -> bool:
		container = self._containers.get(key)
		return container is not None and container.isRealtime

	def hasTimeseriesFor(self, key) -> bool:
		# Mirrors hasRealtimeFor's pattern: consult the flag the backend
		# already pushed for this container, rather than trying to replicate
		# the real Plugin.hasTimeseriesFor's endpoint-capability check (this
		# stand-in has no endpoint concept, only per-container flags).
		container = self._containers.get(key)
		return container is not None and container.isForecast

	def hasDailyFor(self, key) -> bool:
		container = self._containers.get(key)
		return container is not None and (container.isDaily or container.isDailyForecast)

	def getOrCreate(self, key: CategoryItem) -> 'RemoteContainer':
		container = self._containers.get(key)
		if container is None:
			container = self._containers[key] = RemoteContainer(self, key)
		return container

	def __getitem__(self, key: CategoryItem) -> 'RemoteContainer':
		return self._containers[key]

	def __contains__(self, key: CategoryItem) -> bool:
		return key in self._containers

	def __hash__(self):
		return hash(self.name)

	def __eq__(self, other):
		if isinstance(other, str):
			return self.name == other
		return isinstance(other, RemoteSource) and self.name == other.name

	def __repr__(self):
		return f'RemoteSource({self.name})'

	def __str__(self):
		return self.name


class RemoteTimeSeries:
	"""Frontend stand-in for `observation.MeasurementTimeSeries` (the
	timeseries-over-wire milestone). Holds a materialized snapshot built from a
	decoded ts_response's columnar arrays. The owning `RemoteContainer` swaps
	in a fresh snapshot (`_replace`) whenever the backend publishes that key
	again, and `.signals` fires so a connected graph redraws. There is still no
	re-fetch on pan/zoom - a follow-up.

	Reuses `TimeSeriesItem` (a plain value holder, no Qt/plugin coupling) and
	`ChannelSignal` (the same generic pub/sub primitive `RemoteContainer.channel`
	already reuses) rather than the real `MeasurementTimeSeries`, which
	subclasses `OrderedDict` and is deeply entangled with `Observation`/
	multi-source merge logic that doesn't exist wire-side.

	Matches exactly the surface `Graph.py` and the polar feed read off a real timeseries:
	`.signals` (context manager + connect/disconnectSlot), datetime slicing
	(`__getitem__`), `.first`, `.list`, `len()` (also covers the truthiness checks at
	`Graph.py`'s `if self.data.timeseries` sites - no separate `__bool__`
	needed), and a redraw-only `.refresh()`.
	"""

	__slots__ = ('source', 'key', '_items', 'signals')

	def __init__(self, source: 'RemoteSource', key: CategoryItem, items: List[TimeSeriesItem]):
		self.source = source
		self.key = key
		self._items = sorted(items, key=lambda i: i.timestamp)
		self.signals = ChannelSignal(source, key)

	def _replace(self, items: List[TimeSeriesItem]) -> None:
		# In place, never a new object: Graph.py keeps a reference to this
		# series and its slot is connected to *these* signals. A new object
		# would leave the graph drawing the old snapshot forever.
		self._items = sorted(items, key=lambda i: i.timestamp)
		self.signals.publish({self})

	def __getitem__(self, item):
		if isinstance(item, slice):
			lo = item.start.timestamp() if item.start is not None else float('-inf')
			hi = item.stop.timestamp() if item.stop is not None else float('inf')
			return [i for i in self._items if lo <= i.timestamp.timestamp() <= hi]
		raise TypeError(f'RemoteTimeSeries only supports datetime slicing, not {item!r}')

	def __iter__(self):
		return iter(self._items)

	def __len__(self):
		return len(self._items)

	@property
	def first(self) -> Optional[TimeSeriesItem]:
		return self._items[0] if self._items else None

	@property
	def list(self) -> List[TimeSeriesItem]:
		# MeasurementTimeSeries.list: the items in time order. The polar feed (Displays/polar/feed.py) reads the
		# series through it; without it a polar plot in mode=remote raised and drew nothing.
		return list(self._items)

	def refresh(self, callback: Optional[Callable] = None) -> None:
		# Never fetches. GraphItemData.refresh (Graph.py) calls this from the
		# graph's sync timer, once per pixel of elapsed time - about once a
		# minute on a mini-graph - to redraw as the clock advances. Fetching
		# here turned every redraw tick into a network round trip and a full
		# series rebuild on the backend. New data arrives by push instead; see
		# RemoteContainer._update.
		if callback is not None:
			callback()

	def __repr__(self):
		return f'RemoteTimeSeries({self.source.name}:{self.key.name}, {len(self._items)} points)'


#: Seconds before the first retry of a refetch that got no answer; doubles up to the maximum.
_REFETCH_RETRY_START = 15
_REFETCH_RETRY_MAX = 300
#: Seconds before a requester is called back after a timeseries request that left it with no series.
_EMPTY_TS_RETRY = 5
#: Fewest seconds between two refetches of one live sensor's series. A sensor pushes every few seconds,
#: and each refetch brings the whole window back and rebuilds every plot drawn from it.
_LIVE_REFETCH_INTERVAL = 30


class RemoteContainer:
	"""Stand-in for `observation.Container` - see the module docstring for
	the scope this covers and the rationale for what it doesn't (yet)."""

	def __init__(self, source: RemoteSource, key: CategoryItem):
		self.source = source
		self.key = key
		self._value: Optional[RemoteObservationValue] = None
		self._flags = ContainerFlags()
		self._title: Optional[str] = None
		self._awaitingRequirements: Dict[Hashable, GuardedRequest] = {}
		self._timeseries: Optional[RemoteTimeSeries] = None
		# The window the last prepare_for_ts_connection asked for, reused by
		# every refetch so a refresh never shrinks what the graph can show.
		self._tsPeriod: tuple = (_DEFAULT_MIN_PERIOD, _DEFAULT_MAX_PERIOD)
		# At most one refetch in flight. A push that lands mid-flight marks
		# the series stale and one more fetch follows, rather than stacking
		# requests on a slow backend.
		self._tsRefetching = False
		self._tsStale = False
		self._tsRetries = 0
		# When the last refetch started, and whether one is already waiting out `_LIVE_REFETCH_INTERVAL`.
		self._tsLastRefetch = float('-inf')
		self._tsDeferred = False
		self.__hash_key = CategoryItem(key, source=[source.name])

	def _update(
		self,
		value: Any,
		timestamp=None,
		metadata: Optional[dict] = None,
		flags: Optional[ContainerFlags] = None,
		title: Optional[str] = None,
		icon_alias: Optional[str] = None,
	):
		"""Called by the wire bridge (loopback or, later, a real socket
		client) when a new value arrives for this (source, key)."""
		if flags is not None:
			self._flags = flags
		source_cls = _RemoteRealtimeValueSource if self._flags.isRealtime else _RemoteValueSource
		self._value = RemoteObservationValue(value, timestamp=timestamp, metadata=metadata, icon_alias=icon_alias, source=source_cls(self.source.name))
		if title is not None:
			self._title = title
		self.channel.publish({self})
		self._checkAwaiting()
		# The backend publishes a key only when an observation update carries
		# it (observation.py, ObservationTimeSeries.__post_update) - for a
		# forecast, once per successful fetch. So a push is the signal that the
		# series changed, and the only trigger for a refetch. Without it the
		# series fetched when the graph first connected was the only one it
		# ever saw, and a long-running display ran off the end of its forecast.
		if self._timeseries is not None:
			self._scheduleRefetch()

	@property
	def channel(self) -> ChannelSignal:
		return self.source.publisher.connectChannel(self.key, self._noop_slot)

	def _noop_slot(self, *_):
		# RemoteContainer has no cache of its own to invalidate on update
		# (no live hourly/daily/timeseries yet, see module docstring) - this
		# slot exists only so `.channel` lazily creates the ChannelSignal
		# the same way Container.channel does, keeping the two classes'
		# connect/disconnect behavior identical for widget code.
		pass

	def _guardMet(self, request: GuardedRequest) -> bool:
		# observation.Container hands a guard what its parameter is named for;
		# the realtime guards in Realtime.py take `sources` and iterate it.
		signature = request.guard_signature
		if 'sources' in signature:
			return bool(request.guard([self._value.source] if self._value is not None else []))
		if 'plugin' in signature:
			return bool(request.guard(self.source))
		return bool(request.guard(self))

	def _checkAwaiting(self):
		if not self._awaitingRequirements:
			return
		for request in list(self._awaitingRequirements.values()):
			try:
				guarded = not self._guardMet(request)
			except Exception as e:
				log.warning(f'{self.log_repr}: awaiting-request guard raised {e!r}, treating as unmet')
				continue
			if not guarded:
				try:
					request.callback()
				except Exception as e:
					log.error(f'Failed to call callback for {request.requester}: {e}')
				else:
					self._awaitingRequirements.pop(request.requester, None)

	def notifyOnRequirementsMet(self, requester: Hashable = None, guard: Callable = None, callback: Callable = None, guarded_request: GuardedRequest = None):
		# Signature normalization mirrors observation.Container's exactly -
		# dispatcher.checkAwaiting calls this positionally with a bare
		# GuardedRequest, so the stand-in has to accept every shape the real
		# one does.
		signature = {}
		if requester is not None:
			signature['requester'] = requester
		if guard is not None:
			signature['guard'] = guard
		if callback is not None:
			signature['callback'] = callback
		if guarded_request is not None:
			signature['guarded_request'] = guarded_request

		match signature:
			case {'requester': GuardedRequest() as request, **rest} | {'guarded_request': GuardedRequest() as request, **rest}:
				if guard := rest.get('guard', None):
					request = request.with_guard(guard)
			case {'requester': Request() as request, **rest} | {'guarded_request': Request() as request, **rest}:
				if guard := rest.get('guard', None):
					request = GuardedRequest.from_request(request, guard)
			case {'requester': requester, 'callback': callback, 'guard': guard}:
				request = GuardedRequest(**signature)
			case _:
				raise TypeError(f'Invalid signature: {signature}')

		if self._value is not None:
			try:
				met = self._guardMet(request)
			except Exception:
				met = False
			if met:
				request.callback()
				return
		self._awaitingRequirements[request.requester] = request

	def prepare_for_ts_connection(self, request: Request):
		# The timeseries-over-wire counterpart to Container.prepare_for_ts_
		# connection (observation.py): issues a real request instead of firing
		# back immediately. request.callback() only fires once a response
		# (or a definitive "no connection") comes back, exactly like the live
		# path only calls back once MeasurementTimeSeries.update() finishes.
		def on_response(response: Optional[dict]) -> None:
			self._applyTsResponse(response)
			if self._timeseries is None and not self.isTimeseriesOnly:
				# Nothing came back (no points yet, or no connection). The requester
				# asks again when called back, so calling back at once makes it a
				# request loop; wait instead.
				from LevityDash.lib.utils.shared import singleShotSafe  # deferred - Qt-side helper
				singleShotSafe(_EMPTY_TS_RETRY * 1000, request.callback)
				return
			request.callback()

		# Several items share this container (a graph and a polar plot on one key), so the window only
		# grows: one asking for less than another used to shrink every later refetch to its own span.
		minPeriod, maxPeriod = self._resolve_ts_period(request)
		self._tsPeriod = (min(self._tsPeriod[0], minPeriod), max(self._tsPeriod[1], maxPeriod))
		self.source.request_timeseries(self.key, *self._tsPeriod, on_response)

	def _applyTsResponse(self, response: Optional[dict]) -> None:
		from LevityDash.lib.wire.messages import decode_ts_response  # deferred - see module note

		if response is None:
			log.debug(f'{self.log_repr}: no ts_response (no connection or request failed)')
			return
		ok, points, error = decode_ts_response(response)
		if not ok:
			log.warning(f'{self.log_repr}: ts_request failed: {error}')
			return
		if not points:
			return
		items = [TimeSeriesItem.load_raw(value, timestamp) for timestamp, value in points]
		if self._timeseries is None:
			self._timeseries = RemoteTimeSeries(self.source, self.key, items)
		else:
			self._timeseries._replace(items)
			log.info(f'{self.log_repr}: timeseries refetched, {len(items)} points, last at {self._timeseries._items[-1].timestamp:%m/%d %H:%M}')

	def _scheduleRefetch(self) -> None:
		"""Refetch now, or once the live-sensor interval is up.

		A forecast pushes once per fetch, minutes apart, so it refetches at once. A live sensor pushes every
		few seconds; its pushes inside the interval share one refetch at the end of it."""
		wait = _LIVE_REFETCH_INTERVAL - (monotonic() - self._tsLastRefetch) if self._flags.isRealtime else 0
		if wait <= 0:
			self._refetchTimeseries()
			return
		if self._tsDeferred:
			return
		self._tsDeferred = True
		from LevityDash.lib.utils.shared import singleShotSafe  # deferred - Qt-side helper

		def run() -> None:
			self._tsDeferred = False
			self._refetchTimeseries()

		singleShotSafe(int(wait * 1000) + 1, run)

	def _refetchTimeseries(self) -> None:
		if self._tsRefetching:
			self._tsStale = True
			return
		self._tsRefetching = True
		self._tsStale = False
		self._tsLastRefetch = monotonic()

		def on_response(response: Optional[dict]) -> None:
			try:
				self._applyTsResponse(response)
			finally:
				self._tsRefetching = False
			if response is None:
				# A push is the only trigger, so a request that timed out (a slow
				# backend) or met a dropped connection would leave the old forecast
				# until the next push, which can be a quarter hour or more away.
				self._retryRefetch()
				return
			self._tsRetries = 0
			if self._tsStale:
				self._scheduleRefetch()

		self.source.request_timeseries(self.key, *self._tsPeriod, on_response)

	def _retryRefetch(self) -> None:
		from LevityDash.lib.utils.shared import singleShotSafe  # deferred - Qt-side helper
		delay = min(_REFETCH_RETRY_START * 2 ** self._tsRetries, _REFETCH_RETRY_MAX)
		self._tsRetries += 1
		log.warning(f'{self.log_repr}: timeseries refetch got no answer, trying again in {delay}s (attempt {self._tsRetries})')
		singleShotSafe(delay * 1000, self._refetchTimeseries)

	@staticmethod
	def _resolve_ts_period(request: Request) -> tuple:
		# Duck-typed capability query: a requester (e.g. Graph.py's
		# GraphItemData) can expose `.wireTimeseriesPeriod -> (min, max)` to
		# get a fetch matching its own configured timeframe instead of the
		# generic default - without RemoteContainer/RemoteSource ever
		# importing Graph.py or anything UI-specific. `request.requester` is
		# otherwise only ever used for identity (hashing/logging, see
		# dispatcher.py/utils.py's Request), so this is a deliberate, narrow
		# extension of that contract, not a pre-existing one.
		period = getattr(request.requester, 'wireTimeseriesPeriod', None)
		if period is None:
			return _DEFAULT_MIN_PERIOD, _DEFAULT_MAX_PERIOD
		try:
			minPeriod, maxPeriod = period
			if not isinstance(minPeriod, timedelta) or not isinstance(maxPeriod, timedelta):
				raise TypeError
			return minPeriod, maxPeriod
		except (TypeError, ValueError) as e:
			log.warning(f'requester {request.requester!r} provided an invalid wireTimeseriesPeriod {period!r} ({e!r}), using the default window')
			return _DEFAULT_MIN_PERIOD, _DEFAULT_MAX_PERIOD

	@property
	def log_repr(self) -> str:
		return f'RemoteContainer({self.source.name}:{self.key.name})'

	def __repr__(self):
		return f'RemoteContainer({self.source.name}:{self.key[-1]} {self.value})'

	def __str__(self):
		return str(self.value) if self.value is not None else ''

	def __hash__(self):
		return hash(self.__hash_key)

	def __eq__(self, other):
		return hash(self) == hash(other)

	def toDict(self):
		return {'key': self.key, 'value': self.value}

	@property
	def title(self) -> str:
		if self._title is not None:
			return self._title
		value = self.value
		if value is not None and hasattr(value.value, 'title'):
			return value.value.title
		return str(self.key).title()

	@property
	def value(self) -> Optional[RemoteObservationValue]:
		return self._value

	@property
	def now(self) -> Optional[RemoteObservationValue]:
		return self._value

	realtime = now

	@property
	def nowFromTimeseries(self) -> Optional[RemoteObservationValue]:
		return self._value

	@property
	def hourly(self):
		return None

	@property
	def daily(self):
		return None

	@property
	def timeseries(self) -> Optional[RemoteTimeSeries]:
		return self._timeseries

	# Same snapshot - no separate "all history" fetch this milestone (a
	# follow-up); the columnar response already covers the requested window.
	timeseriesAll = timeseries

	@property
	def metadata(self) -> dict:
		return self._value.metadata if self._value is not None else {}

	@property
	def value_type(self) -> Type:
		try:
			if self._value.value is NoValue:
				raise ValueError('no reading to take the type from')
			return type(self._value.value)
		except Exception:
			from unitcorn import Measurement
			return Measurement

	@property
	def isRealtime(self) -> bool:
		return self._flags.isRealtime

	@property
	def isRealtimeApproximate(self) -> bool:
		return self._flags.isRealtimeApproximate

	@property
	def isForecast(self) -> bool:
		return self._flags.isForecast

	@property
	def isTimeseries(self) -> bool:
		return self._flags.isTimeseries

	@property
	def isDaily(self) -> bool:
		return self._flags.isDaily

	@property
	def isDailyForecast(self) -> bool:
		return self._flags.isDailyForecast

	@property
	def isDailyOnly(self) -> bool:
		return self._flags.isDailyOnly

	@property
	def isTimeseriesOnly(self) -> bool:
		return self._flags.isTimeseriesOnly
