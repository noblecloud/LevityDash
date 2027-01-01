import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property, partial, total_ordering
from weakref import WeakMethod
from typing import Callable, Coroutine, Dict, Iterable, List, Set, Type

from itertools import groupby
from PySide6.QtCore import Signal, Slot, QTimer
from rich.repr import auto as auto_rich_repr

from LevityDash import LevityDashboard
from LevityDash.lib.config import userConfig
from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.categories import CategoryEndpointDict, CategoryItem
from LevityDash.lib.plugins.observation import MeasurementTimeSeries, Observation, Container
from LevityDash.lib.plugins.plugin import AnySource, Plugin, SomePlugin
from LevityDash.lib.plugins.utils import Request, GuardedRequest, ChannelSignal, MutableSignal
from LevityDash.lib.utils.data import KeyData
from LevityDash.lib.utils.shared import clearCacheAttr, Period, singleShotSafe
from LevityDash.lib.wire.bridge import LoopbackBridge
from unitcorn import Measurement, auto as wu_auto

log = LevityPluginLog.getChild('Dispatcher')


@total_ordering
class _Earlier:
	"""A name that ranks higher the earlier it sorts, so two sources that tie on priority and `defaultFor` are always chosen
	in the same order, not by whichever answered first after a start (a stable sort keeps arrival order for ties)."""
	__slots__ = ('name',)

	def __init__(self, name: str):
		self.name = name

	def __eq__(self, other):
		return self.name == other.name

	def __lt__(self, other):
		return self.name > other.name


def _rank(source) -> tuple:
	"""Sort key for choosing between sources of one key; the larger wins.

	The source's ``priority`` (config ``priority``, else the plugin's ``sourcePriority``) first, so a
	user-trusted or accurate source beats a weak one; how many keys it claims in ``defaultFor`` only
	breaks ties, then the plugin's name (alphabetical), so the choice never depends on arrival order. Works for a plugin and for a ``RemoteSource``.
	"""
	config = source.config
	return float(getattr(config, 'priority', 0) or 0), len(config.defaultFor), _Earlier(str(getattr(source, 'name', '')))


def _isStale(container) -> bool:
	"""Whether a source's live reading has gone quiet for longer than its ``maxAge``, or the source said it has none now.

	Otherwise only a realtime reading from a source that sets a ``maxAge`` can be stale; a forecast never is.
	Anything that cannot be judged (no timestamp, odd value) counts as fresh, so a bug here can only
	leave the old behaviour in place.
	"""
	try:
		if container.isRealtime and getattr(container.now, 'isCleared', False) is True:
			return True
		maxAge = getattr(container.source.config, 'maxAge', None)
		if not maxAge or not container.isRealtime:
			return False
		stamp = container.now.timestamp
		if stamp is None:
			return False
		if stamp.tzinfo is None:
			stamp = stamp.astimezone()
		return datetime.now(tz=stamp.tzinfo) - stamp > maxAge
	except Exception:
		return False


def backend_mode() -> str:
	"""The resolved [Backend] mode: live (default) | loopback | remote.

	Single source of truth - the dispatcher wires itself with it at import
	time, and LevityDashApp.start consults it to skip local plugin auto-start
	in remote mode. Env var wins over config (see the comment in
	PluginValueDirectory.__init__ for why only on-disk/env values can work).
	"""
	return os.environ.get('LEVITYDASH_BACKEND_MODE') or userConfig.getOrSet('Backend', 'mode', 'live')


@auto_rich_repr
class MultiSourceContainer(dict):
	key: CategoryItem
	period: Period
	value: Container
	_value: Container
	preferredSource: str
	timeOffset: timedelta
	relay: 'MultiSourceChannel'

	waitingForAnyRealtime: Dict[Plugin | SomePlugin, Set[Request]]
	waitingForTrueRealtime: Dict[Plugin | SomePlugin, Set[Request]]
	waitingForTimeseries: Dict[Plugin | SomePlugin, Set[Request]]
	waitingForDaily: Dict[Plugin | SomePlugin, Set[Request]]

	def __init__(self, key, value: Container = None, preferredSource: str = None, timeOffset: timedelta = None):
		self.waitingForAnyRealtime = defaultdict(set)
		self.waitingForTimeseries = defaultdict(set)
		self.waitingForTrueRealtime = defaultdict(set)
		self.waitingForDaily = defaultdict(set)
		self.rankListeners = []
		self.preferredSource = preferredSource
		self.key = key

		# Relay listens to container updates
		# data in > update > changed keys > plugin collects > relay updates > data out
		self.relay = MultiSourceChannel(self, key)
		self.timeOffset = timeOffset

		super(MultiSourceContainer, self).__init__(value if value else {})

	def __getitem__(self, item: str | Plugin) -> Container:
		# Duck-typed on `.name` rather than isinstance(Plugin): in mode=remote
		# a container's source is a RemoteSource (lib/wire/containers.py),
		# which stands in for a Plugin everywhere else but is not a subclass.
		# Without this, looking a container up by its own `.source` raised
		# KeyError, so anything round-tripping a source object - the Source
		# context menus, an explicit source= on a panel - silently found
		# nothing in remote mode.
		if not isinstance(item, str):
			item = getattr(item, 'name', item)
		return super(MultiSourceContainer, self).__getitem__(item)

	def __hash__(self):
		return hash((self.key, type(self)))

	def __contains__(self, item) -> bool:
		name = item if isinstance(item, str) else getattr(item, 'name', item)
		return super(MultiSourceContainer, self).__contains__(name) or any(i.name == name for i in self.plugins)

	def __rich_repr__(self):
		yield 'key', self.key.name
		if self.values():
			yield 'sources', list(self.keys())
			yield 'value', self.value
			yield 'isRealtime', self.isRealtime
			yield 'isForecast', self.isForecast
			yield 'isTimeseries', self.isTimeseries
			yield 'isDaily', self.isDaily
		else:
			yield 'sources', 'None'

	def __bool__(self) -> bool:
		return len(self) > 0

	@property
	def value(self) -> Container:
		if self.preferredSource and self.preferredSource in self.keys():
			value = self[self.preferredSource]
		else:
			clearCacheAttr(self, 'defaultContainer')
			value = self.defaultContainer
		return value

	@property
	def hourly(self) -> MeasurementTimeSeries | None:
		if self.value.source.hourly is not None and self.key in self.value.source.hourly:
			value = self.value.hourly
			return value
		else:
			containersWithHourly = [container for container in self.values()
				if hasattr(container, 'hourly')
				   and container.hourly is not None]
			try:
				return containersWithHourly[0].hourly
			except IndexError:
				return None

	@property
	def daily(self) -> MeasurementTimeSeries | None:
		if self.value.source.daily is not None and self.key in self.value.source.daily:
			value = self.value.daily
			return value
		else:
			containersWithDaily = [container for container in self.values()
				if hasattr(container, 'daily')
				   and container.daily is not None]
			try:
				return containersWithDaily[0].daily
			except IndexError:
				return None

	@property
	def timeseries(self) -> MeasurementTimeSeries | None:
		if self.value.source.hasTimeseriesFor(self.key):
			return self.value.timeseries
		return next((plugin[self.key].timeseries for plugin in self.plugins if plugin.hasTimeseriesFor(self.key)), None)

	@property
	def realtime(self) -> Observation | None:
		if self.timeseriesOnly:
			return self.nowFromTimeseries
		if self.value.source.hasRealtimeFor(self.key):
			return self.value.now
		return next((plugin[self.key].realtime for plugin in self.plugins if plugin.hasRealtimeFor(self.key)), None)

	def getRealtimeContainer(self, preferredSource: Plugin | SomePlugin = AnySource, strict=False) -> Container | None:
		"""
		Returns a container that has realtime source.  If a source is specified, it will try to return that
		source first, but will always fall back to any container with a realtime or approximate realtime source.
		If strict is True, it will only return containers that have True realtime sources.
		:param preferredSource: The preferred source to return.
		:param strict: If True, only return containers that have strict realtime sources.

		:return: A container with realtime data.
		"""

		try:
			return self[preferredSource if preferredSource is not AnySource else None or self.preferredSource]
		except KeyError:
			pass
		realtimeContainers = sorted(
			[container for container
				in self.values()
				if container.isRealtime
				   or (container.isRealtimeApproximate and not strict)],
			key=lambda c: (not _isStale(c), c.isRealtime, _rank(c.source)), reverse=True
		)
		try:
			return realtimeContainers[0]
		except IndexError:
			return None

	def getTimeseries(self, preferredSource: Plugin | SomePlugin = AnySource, strict=False, fetched=True) -> Container | None:
		"""
		Returns a container that has timeseries source.  If a source is specified, it will try to return that
		source first, but will always fall back to any container with a timeseries source.
		If strict is True, it will only return containers have forecast data.
		:param preferredSource: The preferred source to return.
		:param strict: If True, only return containers that have forcasting sources.

		:return: A container with timeseries data.
		"""

		# `c.timeseries is not None` matters only for RemoteContainer (mode=remote):
		# a real Container.timeseries is a cached_property that never returns
		# None - the first access always builds a (possibly still-empty)
		# MeasurementTimeSeries, populated lazily later by .list. A
		# RemoteContainer's .timeseries stays None until an explicit wire
		# fetch (prepare_for_ts_connection) completes, so without this guard
		# a flag-ready-but-not-yet-fetched RemoteContainer would be handed
		# back here and never actually trigger that fetch - Graph.py never
		# calls prepare_for_ts_connection itself, only
		# getPreferredSourceContainer does. This condition is always true for
		# a live Container, so live-mode behavior is unchanged.
		try:
			preferred = self[preferredSource if preferredSource is not AnySource else None or self.preferredSource]
			if (preferred.timeseries is not None or not fetched) and (preferred.isForecast or (not strict and preferred.isDaily) or self._historyOnly(preferred)):
				return preferred
		except KeyError:
			pass
		timeseriesContainers = sorted(
			[
				c for c in self.values()
				if (c.timeseries is not None or not fetched) and (c.isForecast or (c.isDaily and not strict) or self._historyOnly(c))
			],
			key=lambda c: (c.isForecast, _rank(c.source)), reverse=True
		)
		try:
			return timeseriesContainers[0]
		except IndexError:
			return None

	def _historyOnly(self, container) -> bool:
		"""A container whose only series is its recorded past (a Govee room sensor) stands in for a forecast when no
		source of this key has one. A key that does have a forecast keeps it: a station's log never wins over it."""
		return container.isTimeseries and not container.isForecast and not self.isForecast

	def getDaily(self, preferredSource: Plugin | SomePlugin = AnySource) -> Container | None:
		"""
		Returns a container that has a daily source.  If a source is specified, it will try to return that
		source first, but will always fall back to any container with a daily source.
		If strict is True, it will only return containers have daily data.

		:param preferredSource: The preferred source to return.

		:return: A container with daily data.
		"""

		try:
			preferred = self[preferredSource if preferredSource is not AnySource else None or self.preferredSource]
			if preferred.isDailyForecast:
				return preferred
		except KeyError:
			pass
		dailyContainers = sorted(
			[
				c for c in self.values()
				if c.isDaily
			],
			key=lambda c: (c.isDailyForecast, _rank(c.source)), reverse=True
		)
		try:
			return dailyContainers[0]
		except IndexError:
			return None

	@property
	def timeseriesOnly(self):
		return all(container.metadata.get('isTimeseriesOnly', False) for container in self.values())

	@property
	def nowFromTimeseries(self) -> Observation | None:
		if (default := self.defaultContainer).isTimeseriesOnly:
			return default.nowFromTimeseries
		return next((container.nowFromTimeseries for container in self.values() if container.isTimeseriesOnly), None)

	@property
	def plugins(self) -> List['Plugin']:
		return [value.source for value in self.values()]

	@property
	def title(self):
		if self.plugins and hasattr(self.value, 'title'):
			return self.value.title
		try:
			return self.default_source.schema[self.key].title
		except AttributeError:
			return str(self.key.name)

	@property
	def value_type(self) -> Type[Measurement]:
		if self:
			return self.value.value_type
		else:
			try:
				return type(self.default_source.schema[self.key].getConvertFunc()(0).localize)
			except Exception as e:
				#! TODO: Add option to search through all valid plugins
				#! and return the most common
				return Measurement

	@cached_property
	def default_source(self) -> Plugin | None:
		for plugin in self.valid_sources:
			for i in self.key[::-1]:
				if i in plugin.config.defaultFor:
					return plugin
		return next(iter(self.valid_sources), None)

	@property
	def valid_sources(self) -> List[Plugin]:
		_plugins = [i for i in LevityDashboard.plugins if self.key in i.schema]
		_plugins.sort(key=lambda p: (0 if not p.enabled else 2 if p.running else 1, _rank(p)), reverse=True)
		return _plugins

	@cached_property
	def defaultContainer(self) -> 'Container':
		if len(self) == 1:
			return list(self.values())[0]
		_plugins = [i for i in LevityDashboard.plugins if i.config['enabled'] and i.name in self]
		# A source that has gone quiet (a dead sensor) only answers when nothing fresher has the key.
		if (fresh := [i for i in _plugins if not _isStale(self[i.name])]) and len(fresh) < len(_plugins):
			_plugins = fresh
		for i in self.key[::-1]:
			claimed = [plugin for plugin in _plugins if i in plugin.config.defaultFor]
			if claimed:
				return self[max(claimed, key=_rank).name]
		for plugin in sorted(_plugins, key=_rank, reverse=True):
			if LevityDashboard.dispatcher[plugin.name] in self:
				return self[plugin.name]
		options = list(self.values())
		if len(options) == 1:
			return options[0]
		elif len(options) > 1:
			options = sorted(options, key=lambda x: (not _isStale(x), _rank(x.source)), reverse=True)
			return options[0]
		else:
			raise ValueError('No default container found for {}'.format(self.key))

	def checkAwaiting(self, container: Container):
		plugin = container.source
		# Ideal situation
		if container.isRealtime and (self.waitingForTrueRealtime[plugin] or self.waitingForTrueRealtime[AnySource]):
			log.verbose(f"{plugin.name} is ready with a strict realtime value for {self.key}", verbosity=1)
			for request in (*self.waitingForTrueRealtime.pop(plugin, []), *self.waitingForTrueRealtime.pop(AnySource, [])):
				log.verbose(f"Issuing callback for {request.requester!s}", verbosity=2)
				singleShotSafe(1, request.callback)

		# Less than an ideal situation
		if (container.isRealtime or container.isRealtimeApproximate) and (
			self.waitingForAnyRealtime[plugin] or self.waitingForAnyRealtime[AnySource]
		):
			log.verbose(f"{plugin!s} is ready with an approximate realtime value for {self.key.name}", verbosity=1)
			for request in (*self.waitingForAnyRealtime.pop(plugin, []), *self.waitingForAnyRealtime.pop(AnySource, [])):
				log.verbose(f"Issuing callback for {request.requester!s}", verbosity=2)
				if container.isTimeseriesOnly:
					container.prepare_for_ts_connection(request)
				else:
					singleShotSafe(1, request.callback)

		if requesters := (self.waitingForTimeseries[plugin] or self.waitingForTimeseries[AnySource]):
			if plugin[self.key].isForecast or self._historyOnly(plugin[self.key]):
				log.verbose(f"{plugin.name} timeseries is ready for {self.key}", verbosity=2)
				for request in (*self.waitingForTimeseries.pop(plugin, []), *self.waitingForTimeseries.pop(AnySource, [])):
					log.verbose(f"Issuing callback for {request.requester!s}", verbosity=2)
					container.prepare_for_ts_connection(request)
			elif plugin is not AnySource:
				plugin_container = self[plugin]

				for request in requesters:

					if isinstance(request, Request):
						request = GuardedRequest.from_request(request, guard = lambda container: container.isTimeseries)

					plugin_container.notifyOnRequirementsMet(request)

		if self.waitingForDaily[plugin] or self.waitingForDaily[AnySource]:
			if plugin[self.key].isDailyForecast:
				log.verbose(f"{plugin.name} daily is ready for {self.key}", verbosity=2)
				for request in (*self.waitingForDaily.pop(plugin, []), *self.waitingForDaily.pop(AnySource, [])):
					log.verbose(f"Issuing callback for {request.requester!s}", verbosity=2)
					container.prepare_for_ts_connection(request)

	RECHECK_AFTER = (3, 10, 30, 90, 240)
	"""Seconds after a consumer connects at which it looks again for a better ranked source, in case the event that
	announced that source came before the consumer was listening."""

	def onRankChange(self, callback: Callable, recheck: bool = True) -> None:
		"""Call `callback()` (on the GUI thread) each time a source of this key arrives or has new data, and a few times
		after connecting, so a consumer that took whichever source answered first moves to the ranked one once it is there.
		Held weakly: a consumer that is gone drops out by itself."""
		ref = WeakMethod(callback) if hasattr(callback, '__self__') else (lambda: callback)
		if any(known() == callback for known in self.rankListeners):
			return
		self.rankListeners.append(ref)
		if recheck:
			for seconds in self.RECHECK_AFTER:
				singleShotSafe(int(seconds * 1000), partial(self._timedCheck, ref, seconds))

	def describe(self) -> str:
		"""One line on how this key ranks its sources right now: for every container whether it is a forecast, daily,
		realtime and has a series, its priority, its `defaultFor` count; then what each accessor would return."""
		parts = []
		for name, c in self.items():
			try:
				config = c.source.config
				parts.append(
					f'{name}[forecast={c.isForecast} daily={c.isDaily} realtime={c.isRealtime} series={c.timeseries is not None} '
					f'priority={float(getattr(config, "priority", 0) or 0):g} defaultFor={len(config.defaultFor)}]'
				)
			except Exception as e:
				parts.append(f'{name}[unreadable: {e!r}]')

		def named(c):
			return getattr(getattr(c, 'source', None), 'name', None)

		try:
			picks = (
				f'timeseries={named(self.getTimeseries(AnySource, strict=True))} daily={named(self.getDaily(AnySource))} '
				f'realtime={named(self.getRealtimeContainer(AnySource))} preferredSource={self.preferredSource!r}'
			)
		except Exception as e:
			picks = f'picks unreadable: {e!r}'
		return f'{self.key}: ' + ' '.join(parts) + ' -> ' + picks

	def _timedCheck(self, ref, seconds):
		"""A re-check a few seconds after connecting. The first listener of each delay also logs how the key ranks its
		sources (WARNING, so a board that logs only warnings shows it), and the listener says why it stayed put."""
		if (callback := ref()) is None:
			return
		logged = self.__dict__.setdefault('_describedAt', set())
		if not logged:
			# One WARNING per key (the first re-check), so a board that logs only warnings still shows how each key ranks;
			# the later checks and each listener's "stayed put" line are DEBUG.
			logged.add(seconds)
			log.warning(f'source re-check after {seconds}s: {self.describe()} (later re-checks and listener detail at DEBUG)')
		elif log.isEnabledFor(20):   # DEBUG: the detail is there when asked for, without paying for `describe()` otherwise
			log.debug(f'source re-check after {seconds}s: {self.describe()}')
		self._callListener(ref, f'{seconds}s')

	@staticmethod
	def _callListener(ref, reason=None):
		if (callback := ref()) is not None:
			try:
				callback(reason)
			except Exception:
				log.debug('a source re-check failed', exc_info=True)

	def _notifyRankListeners(self):
		self.rankListeners = [ref for ref in self.rankListeners if ref() is not None]
		for ref in tuple(self.rankListeners):
			singleShotSafe(1, partial(self._callListener, ref))

	def addValue(self, plugin: Plugin, container: Container):
		self[plugin.name] = container
		self.relay.listen_to_container(container)
		clearCacheAttr(self, 'defaultContainer', 'default_source')
		log.verbose(f'Added {plugin.name} to {self.key}', verbosity=0)
		self.checkAwaiting(container)
		self._notifyRankListeners()

	def onUpdates(self, observations: Iterable[Observation]):
		containers = {obs.source[self.key] for obs in observations}
		for container in containers:
			self.checkAwaiting(container)
		self._notifyRankListeners()

	def toDict(self):
		state = {'key': str(self.key)}
		if self.preferredSource:
			state['preferredSource'] = self.preferredSource
		if self.period:
			state['period'] = self.period
		if self.timeOffset:
			state['startTime'] = self.timeOffset
		return state

	@property
	def valueChanged(self):
		return self.defaultContainer.valueChanged

	def getPreferredSourceContainer(self, requester, plugin: Plugin | SomePlugin, callback: Callable, timeseriesOnly: bool = False):
		log.verbose(f'{requester!s} requested {"timeseries" if timeseriesOnly else "approximate realtime value"} '
		          f'from {"any source" if (plugin is AnySource) else str(plugin)} for {self.key.name}', verbosity=2)
		# A qualifying container may already be here - in mode=remote a replayed
		# snapshot typically lands while panels are still registering their
		# waits, and without this check the request would hold until the
		# source's next publish (a full poll cycle). Mirror checkAwaiting's
		# fire conditions and short-circuit instead of queueing.
		ready = (lambda c: c.isForecast or self._historyOnly(c)) if timeseriesOnly else (lambda c: c.isRealtime or c.isRealtimeApproximate)
		if plugin is AnySource:
			# Rank by the same key getTimeseries/getRealtimeContainer/getDaily
			# use, so a source declaring itself default for more keys wins.
			# Previously this took whichever container merely came first in
			# insertion order, which meant a user's `defaultFor` config was
			# silently ignored on the one path Graph.py actually calls -
			# a graph could render PirateWeather while the config named
			# OpenMeteo, and the other three accessors disagreed with it.
			candidates = sorted(
				self.values(), key=lambda c: (not _isStale(c), _rank(c.source)), reverse=True
			)
		else:
			candidates = [self[plugin]] if plugin in self else []
		for container in candidates:
			if ready(container):
				request = Request(requester, callback)
				# A container that is not timeseries-only but has not fetched its
				# series (a RemoteContainer in mode=remote) still has to be asked:
				# calling back at once finds no series again, asks again, and so
				# on every millisecond for as long as the display runs.
				if container.isTimeseriesOnly or (timeseriesOnly and container.timeseries is None):
					container.prepare_for_ts_connection(request)
				else:
					singleShotSafe(1, request.callback)
				return
		if timeseriesOnly:
			self.waitingForTimeseries[plugin].add(Request(requester, callback))
		else:
			self.waitingForAnyRealtime[plugin].add(Request(requester, callback))

	def getTrueRealtimeContainer(self, requester, source: Plugin | SomePlugin, callback: Callable):
		log.verbose(f'{requester!s} requested true realtime value from '
		          f'{str(source) if source is not AnySource else "any source"} for {self.key.name}', verbosity=2)
		self.waitingForTrueRealtime[source].add(Request(requester, callback))

	def getDailyContainer(self, requester, source: Plugin | SomePlugin, callback: Callable):
		log.verbose(f'{requester!s} requested daily value from '
		          f'{str(source) if source is not AnySource else "any source"} for {self.key.name}', verbosity=2)
		self.waitingForDaily[source].add(Request(requester, callback))

	@property
	def hasPendingRealtime(self):
		return sum(len(i) for i in self.waitingForAnyRealtime.values())

	@property
	def hasPendingTrueRealtime(self):
		return sum(len(i) for i in self.waitingForTrueRealtime.values())

	@property
	def isRealtime(self):
		return any(container.isRealtime for container in self.values())

	@property
	def isRealtimeApproximate(self):
		return any(container.isRealtimeApproximate for container in self.values())

	@property
	def isTimeseries(self):
		return any(container.isTimeseries for container in self.values())

	@property
	def isForecast(self):
		return any(container.isForecast for container in self.values())

	@property
	def isDaily(self):
		return any(container.isDaily for container in self.values())

	@property
	def isDailyForecast(self):
		return any(container.isDailyForecast for container in self.values())

	@property
	def isTimeseriesOnly(self):
		return all(container.isTimeseries and not container.isRealtime for container in self.values())

	@property
	def isDailyOnly(self):
		return all(container.isDaily for container in self.values())


class MultiSourceChannel(ChannelSignal):
	"""
	Emits changed sub-containers.
	"""
	_source: MultiSourceContainer
	_pending = Dict[Container, Set['Observation']]

	def __init__(self, container: MultiSourceContainer, key):
		super(MultiSourceChannel, self).__init__(container, key)
		self._pending = defaultdict(set)

	def publish(self, observations: Set['Observation']):
		if isinstance(observations, set):
			containers = {key: set(values) for key, values in groupby(observations, lambda obs: obs.source[self.key])}
		else:
			containers = {observations.source[self.key]: {observations}}

		for container, observations in containers.items():
			self._pending[container].update(observations)
		if not self.muted and self._pending:
			self._emit()

	def __repr__(self):
		return f'Signal for MultiSourceContainer {self._key}'

	def _emit(self):
		self._signal.emit(self._source)
		self._source.onUpdates(self._pending)  # Send updated data to source container to check for awaiting requests
		self._pending.clear()

	def listen_to_container(self, container: 'Container'):
		container.channel.connectSlot(self.publish)


@dataclass
class MonitoredKey:
	key: CategoryItem = field()
	period: Period = field(init=False)
	source: str = field(init=False)
	value: MultiSourceContainer = field(init=False)
	requesters: set = field(init=False)
	attempts: int = field(init=False)

	def __post_init__(self):
		self.period = None
		self.source = None
		self.value = None
		self.requesters = set()
		self.attempts = 0

	@property
	def success(self) -> bool:
		return not self.requesters


class PluginValueDirectory(MutableSignal):
	__plugins = 'Plugins'
	__singleton = None
	__signal = Signal(set)
	categories = None
	_values = {}
	_pending: Dict[CategoryItem, Set['Container']]
	__channels: Dict['CategoryItem', MultiSourceChannel] = {}
	__awaitingKey: Dict['CategoryItem', Set[Coroutine]] = defaultdict(set)
	name: str = 'PluginValueDirectory'

	def __new__(cls, *args, **kwargs):
		if cls.__singleton is None:
			cls.__singleton = super(PluginValueDirectory, cls).__new__(cls, *args, **kwargs)
			LevityDashboard.dispatcher = cls.__singleton
			LevityDashboard.get_container = cls.__singleton.getContainer
			LevityDashboard.get_channel = cls.__singleton.getChannel
		return cls.__singleton

	def __init__(self, manager: 'Plugins'):
		super(PluginValueDirectory, self).__init__()
		self._pending = defaultdict(set)
		self.__plugins = manager
		# [Backend] mode = live (default, unchanged behavior) | loopback |
		# remote. loopback proves the wire codec + RemoteContainer round-trip
		# in-process (Phase 4.1); remote attaches to an already-running
		# standalone backend (LevityDash-backend) over a WebSocket and leaves
		# local plugins unattached AND unstarted (see LevityDashApp.start) -
		# the bundle-is-live / remote-is-attach-only decision in the roadmap.
		#
		# PluginValueDirectory is constructed as a side effect of the first
		# `import LevityDash` (PluginsLoader's GlobalSingleton metaclass
		# instantiates it immediately at class-body-execution time), before
		# any application code gets a chance to run - so there is no
		# reliable window to flip this via in-memory config writes; only a
		# value already on disk, or this env var (mirroring the existing
		# LEVITYDASH_CONFIG_DEBUG convention), can actually reach it.
		mode = self.backend_mode = backend_mode()
		self.bridge = LoopbackBridge(self) if mode == 'loopback' else None
		self.remote = None
		if mode == 'remote':
			# Data arrives from the backend over the wire; RemoteConnection
			# marshals every message onto the GUI thread before it reaches
			# update() (the roadmap's single-hop requirement for this seam).
			from LevityDash.lib.wire.remote import RemoteConnection
			url = os.environ.get('LEVITYDASH_BACKEND_URL') or userConfig.getOrSet('Backend', 'url', 'ws://127.0.0.1:8667/ws')
			self.remote = RemoteConnection(self, url)
		else:
			for plugin in self.plugins:
				if plugin is AnySource:
					continue
				if self.bridge is not None:
					self.bridge.attach(plugin)
				else:
					plugin.publisher.connectSlot(self.keyAdded)
		self.categories = CategoryEndpointDict(self, self._values, None)

	def connect_plugin(self, plugin: Plugin) -> bool:
		if self.backend_mode == 'remote':
			# remote frontends never consume local plugins
			return True
		if self.bridge is not None:
			self.bridge.attach(plugin)
			return True
		return plugin.publisher.connectSlot(self.keyAdded)

	@property
	def new_keys_signal(self) -> Signal:
		return self.__signal

	@property
	def muted(self):
		return self._muted

	@MutableSignal.muted.setter
	def muted(self, value):
		MutableSignal.muted.fset(self, value)
		list(map(lambda x: x.setMute(value), self.__channels.values()))

	def _emit(self):
		self.__signal.emit(self._pending)
		self._pending.clear()

	def publish(self, data: Dict[CategoryItem, 'Container']):
		# Add to pending keys
		for key, value in data.items():
			self._pending[key].add(value)

		if not self.muted:
			# Publish to global channel
			self._emit()

	def keys(self) -> Iterable[CategoryItem]:
		return self._values.keys()

	def values(self):
		return self._values.values()

	def containers(self):
		return [i for i in self._values.values() if len(i)]

	def items(self):
		return self._values.items()

	def __hash__(self):
		return hash(str(self.__class__.__name__))

	@Slot(KeyData)
	def keyAdded(self, data: KeyData):
		# This is probably not the correct name for this slot...
		# It is called when a publisher has a new value not a new key
		keys = data.keys
		if isinstance(keys, dict):
			keys = set(*data.keys.values())
		values = {key: data.sender[key] for key in keys}
		self.update(values)
		for key in keys & set(self.__awaitingKey.keys()):
			raise NotImplementedError('Awaiting keys not implemented')

	def __getitem__(self, item):
		if item in self.__plugins:
			return self.__plugins[item]
		return self._values[item]

	def __getContainer(self, key) -> MultiSourceContainer:
		if (container := self._values.get(key, None)) is None:
			container = self._values[key] = MultiSourceContainer(key)
		return container

	def getContainer(self, key, default=None) -> MultiSourceContainer:
		return self._values.get(key, default) or self.__getContainer(key)

	def __setitem__(self, key, value):
		container = self.__getContainer(key)
		if value.source.name not in container:
			container.addValue(value.source, value)

	def update(self, values: dict[CategoryItem, Container]):
		# log.debug(f'Updating {values}')
		with self as signal:
			for key, value in values.items():
				self[key] = value
			self.publish(values)

	def getChannel(self, key: CategoryItem) -> ChannelSignal:
		if key not in self.__channels:
			container = self.__getContainer(key)
			channel = MultiSourceChannel(container, key)
			self.__channels[key] = channel
		return self.__channels[key]

	def notifyWhenKeyAdded(self, key: CategoryItem, callback: Coroutine):
		self.__awaitingKey[key].add(callback)

	@property
	def hasAwaiting(self) -> bool:
		return bool(sum(len(x) for x in self.__awaitingKeys.values()))

	def fromState(self, state: dict):
		for key in state:
			self._values[key] = state[key]

	@property
	def plugins(self) -> 'Plugins':
		return self.__plugins

	@property
	def all_valid_keys(self) -> Set[CategoryItem]:
		key_extractor = lambda x: set(x.schema.flatDict.keys())
		return set.union(*map(key_extractor, self.plugins))


__all__ = ("PluginValueDirectory", "MultiSourceContainer", "MultiSourceChannel")
