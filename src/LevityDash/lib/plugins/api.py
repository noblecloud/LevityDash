"""What a plugin is written with. A plugin imports this module and nothing else from LevityDash.

	from LevityDash.lib.plugins.api import Key, PollingPlugin

	class Power(PollingPlugin):
		keys = {'power.house.now': Key('W', 'House power')}
		settings = {'host': 'meter.local'}
		interval = 30

		async def fetch(self):
			data = await self.http.json(f'http://{self.setting("host")}/status')
			return {'power.house.now': data['watts']}

	__plugin__ = Power

- `Key` says what a key holds: its unit and its title.
- `Points` is a key that holds places on a map, published with `publishPoints`.
- `SourcePlugin` publishes plain `{key: value}`. Use it when the source speaks up by itself (a socket, a broker).
- `PollingPlugin` asks on a timer. It has the waiting, the time limit, the retries and the log lines.

`None` means "no reading now" and shows as such on a board. A value that does not fit its unit counts as `None` too, with
one line in the log, and never holds up the other keys. Guide: `docs/plugins/authoring.md`.
"""
import asyncio
import inspect
import math
import os
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import get_close_matches
from functools import cached_property
from pathlib import Path
from typing import Any, Awaitable, Callable, ClassVar, Coroutine, Dict, Iterable, List, Mapping, Optional, Tuple

import unitcorn as wu

from LevityDash.lib.addons import API_VERSION
from LevityDash.lib.config import userConfig
from LevityDash.lib.configfile import dumpToml
from LevityDash.lib.plugins import history
from LevityDash.lib.plugins.categories import CategoryItem, PERCENT_UNITS
from LevityDash.lib.plugins.lifecycle import LifecyclePlugin
from LevityDash.lib.plugins.observation import TimeSeriesItem
from LevityDash.lib.plugins.schema import Schema
from LevityDash.lib.plugins.schema.builder import buildSchema
from LevityDash.lib.plugins.shapes import shapeOf
from LevityDash.lib.plugins.utils import unitDict
from LevityDash.lib.plugins.web.http import Http, HttpError, redactUrl
from LevityDash.lib.plugins.web.pick import Missing, parsePath, pick
from LevityDash.lib.points import Points, cleanPoint, store as pointStore
from LevityDash.lib.utils import LOCAL_TIMEZONE

__all__ = ['API_VERSION', 'Key', 'SourcePlugin', 'PollingPlugin', 'Http', 'HttpError', 'redactUrl', 'Missing', 'parsePath', 'pick', 'Points']

#: Plain words for the three things that have no unit.
UNIT_WORDS = {'text': 'str', 'number': 'int', 'time': 'epoch'}
TRUE_WORDS = frozenset({'1', 'true', 'yes', 'on', 'open'})
FALSE_WORDS = frozenset({'0', 'false', 'no', 'off', 'closed'})
#: While a fetch keeps failing in the same way, one reminder this often (seconds).
REMIND_EVERY = 600.0


@dataclass(frozen=True)
class Key:
	"""What one key holds.

	`unit` is a unit from `lib/plugins/schema/units.py` (`'W'`, `'c'`, `'%'`, `'kWh'`), a pair for a rate
	(`('mi', 'hr')`), or `'text'`, `'number'` (no unit), `'time'` or `'bool'`. A percentage is the number a person reads,
	45.8 for 45.8 %; `fraction=True` is for a source that says 0.458.
	"""
	unit: str | Tuple[str, str]
	title: Optional[str] = None
	#: The kind of measurement, for a pair of units (`'wind'`, `'rate'`) or an icon. Worked out when left out.
	type: Optional[str] = None
	description: Optional[str] = None
	fraction: bool = False
	#: The values an on/off or status key can take.
	choices: Optional[Tuple[Any, ...]] = None
	_spec: dict = field(init=False, repr=False, compare=False, default_factory=dict)

	def __post_init__(self):
		unit, kind = self.unit, self.type
		if isinstance(unit, str):
			unit = UNIT_WORDS.get(unit, unit)
			if unit not in unitDict or unit == 'special':
				raise ValueError(f'{self.unit!r} is not a unit LevityDash knows{self._near(unit)}. For no unit use \'number\', for words \'text\'.')
			if shapeOf({'sourceUnit': unit}) == 'time':
				unit, kind = 'epoch', kind or 'datetime'
		else:
			unit = list(unit)
			if len(unit) != 2 or any(u not in unitDict for u in unit):
				raise ValueError(f'{self.unit!r} is not a pair of units LevityDash knows, such as (\'mi\', \'hr\')')
			if kind is None:
				if not (issubclass(unitDict[unit[0]], wu.Length) and issubclass(unitDict[unit[1]], wu.Time)):
					raise ValueError(f'{self.unit!r} needs a type, one of {", ".join(unitDict["special"])}')
				kind = 'rate'
			try:
				per = unitDict[unit[1]](1)
				str(unitDict['special'][kind][unitDict[unit[0]]: type(per)](1, getattr(per, 'value', per)))
			except Exception as e:
				raise ValueError(f'{self.unit!r} cannot be read as {kind!r}: {e}') from None
		spec = {'sourceUnit': unit, 'type': kind or 'measurement'}
		if self.fraction:
			if unit not in PERCENT_UNITS:
				raise ValueError(f'fraction is for a percentage, not {self.unit!r}')
			spec['kwargs'] = {'isPercentage': False}
		for name in ('title', 'description', 'choices'):
			if (value := getattr(self, name)) is not None:
				spec[name] = value
		self._spec.update(spec)

	@staticmethod
	def _near(unit: str) -> str:
		known = [u for u in unitDict if u != 'special'] + list(UNIT_WORDS)
		same = [u for u in known if u.lower() == unit.lower()] or get_close_matches(unit, known, n=3, cutoff=0.6)
		return f' (did you mean {", ".join(map(repr, same))}?)' if same else ''

	@property
	def spec(self) -> dict:
		"""The key as a schema entry."""
		return dict(self._spec)

	def __hash__(self):
		return hash((str(self.unit), self.title, self.type, self.fraction))


def _asKey(name: str, key: Any) -> Key:
	if isinstance(key, Key):
		return key
	if isinstance(key, str):
		return Key(key)
	if isinstance(key, Mapping):
		return Key(**key)
	raise TypeError(f'{name}: write Key(unit, title), not {key!r}')


class NoReading(ValueError):
	"""The value does not fit its key."""


def _asTime(value: Any) -> int:
	if isinstance(value, bool):
		raise NoReading
	if hasattr(value, 'timestamp'):
		return int(value.timestamp())
	if isinstance(value, str):
		try:
			value = float(value)
		except ValueError:
			return int(datetime.fromisoformat(value).timestamp())
	return int(value)


def fit(value: Any, shape: str) -> Any:
	"""`value` as its key's `shape` holds it. Raises `NoReading` when it cannot: a word on a number, a list, NaN."""
	if isinstance(value, (list, tuple, dict, set, bytes)):
		raise NoReading
	try:
		if shape == 'number':
			if isinstance(value, bool):
				return int(value)
			if isinstance(value, str):
				value = float(value.strip())
			if not math.isfinite(value):
				raise NoReading
			return value
		if shape == 'time':
			return _asTime(value)
	except (TypeError, ValueError, OverflowError, OSError):
		raise NoReading from None
	return value


def _asBool(value: Any) -> bool:
	if isinstance(value, str):
		word = value.strip().lower()
		if word in TRUE_WORDS or word in FALSE_WORDS:
			return word in TRUE_WORDS
		raise NoReading
	if isinstance(value, (bool, int, float)):
		return bool(value)
	raise NoReading


class Poll:
	"""One question asked again and again: when to ask next, how long to wait after a failure, and what the log hears of it.

	A plugin gets one from `SourcePlugin.every`.
	"""

	def __init__(self, plugin: 'SourcePlugin', fetch: Callable, wait: Callable[[], float], *, name: Optional[str] = None,
			timeout: Callable[[], float], maxBackoff: Callable[[], float], onFailure: Optional[Callable[[Exception], None]] = None):
		self.plugin = plugin
		self.fetch = fetch
		self.wait = wait
		self.name = name
		self.timeout = timeout
		self.maxBackoff = maxBackoff
		self.onFailure = onFailure
		self.failures = 0
		self._logged: Dict[str, float] = {}

	@property
	def title(self) -> str:
		return f'{self.plugin.name}: {self.name}' if self.name else self.plugin.name

	async def forever(self) -> None:
		while True:
			await asyncio.sleep(await self.once())

	async def once(self) -> float:
		"""One fetch, published. Returns the seconds to wait before the next one."""
		plugin = self.plugin
		try:
			values = await self._ask()
			if values is not None:
				plugin.publish(values)
			wait = self.wait()
		except Exception as e:  # noqa: BLE001 - whatever a fetch raises, the next one still comes
			wait = self.retryWait(e)
			self._report(e, wait)
			if self.onFailure is not None:
				try:
					self.onFailure(e)
				except Exception as further:  # noqa: BLE001
					plugin.pluginLog.exception(further)
			return wait
		plugin.lastContact = datetime.now(timezone.utc)
		if self.failures:
			plugin.pluginLog.warning(f'{self.title}: working again after {self.failures} failed tries')
			self.failures = 0
			self._logged.clear()
		return wait

	async def _ask(self) -> Optional[Mapping[str, Any]]:
		timeout = self.timeout()
		try:
			async with asyncio.timeout(timeout):
				if inspect.iscoroutinefunction(self.fetch):
					return await self.fetch()
				answer = await asyncio.get_running_loop().run_in_executor(self.plugin._fetchThreads(), self.fetch)
				return await answer if inspect.isawaitable(answer) else answer  # a lambda around an `async def`
		except TimeoutError as e:
			raise (e if str(e) else TimeoutError(f'no answer in {timeout:g} s')) from None

	def retryWait(self, error: Exception) -> float:
		"""Twice as long after each failure, up to `maxBackoff`, and never sooner than the source itself asks."""
		usual = self.wait()
		wait = min(usual * 2 ** min(self.failures, 16), max(usual, self.maxBackoff()))
		return max(wait, getattr(error, 'retryAfter', None) or 0.0)

	def _report(self, error: Exception, wait: float) -> None:
		"""Say a new failure at once and one that repeats every ten minutes."""
		log, now = self.plugin.pluginLog, time.monotonic()
		self.failures += 1
		expected = isinstance(error, (HttpError, OSError))
		message = f'{error}' if expected and str(error) else f'{type(error).__name__}: {error}'
		last = self._logged.get(message)
		if last is None and len(self._logged) < 20:
			self._logged[message] = now
			log.error(f'{self.title}: {message}; trying again in {wait:.0f} s', exc_info=None if expected else error)
		elif now - max(self._logged.values()) > REMIND_EVERY:
			self._logged[message] = now
			log.warning(f'{self.title}: still failing ({self.failures} tries in a row): {message}')


class SourcePlugin(LifecyclePlugin, prototype=True):
	"""A plugin that publishes plain `{key: value}`.

	Say what it publishes in `keys`, override `onStart`/`onStop` (both async, both optional, no `super()` needed) and call
	`publish` whenever there is something new.
	"""

	#: What the class line may leave out: a source has live values, and no hourly or daily series of its own.
	_observations = {'realtime': True}

	#: `{key: Key(unit, title)}`, or `Points(title)` for places on a map. Keys that are only known once the plugin talks to
	#: its source go through `declare`.
	#: No value here: it would hide the method `Plugin.keys`, which `__init_subclass__` keeps clear.
	keys: ClassVar[Mapping[str, Key | Points]]
	_keys: ClassVar[Mapping[str, Key]] = {}
	_pointKeys: ClassVar[Mapping[str, Points]] = {}
	#: `{name: default}`: the plugin's settings. They make its config file and are read with `setting`.
	settings: ClassVar[Mapping[str, Any]] = {}
	#: The section of the config file the settings are in.
	settingsSection: ClassVar[str] = 'settings'
	#: Off until the person turns it on.
	enabledByDefault: ClassVar[bool] = False
	#: Seconds one fetch may take, whatever it is stuck in.
	timeout: float = 30
	#: The longest wait between tries while a source is failing. Never shorter than the usual wait.
	maxBackoff: float = 300

	def __init_subclass__(cls, **kwargs):
		super().__init_subclass__()
		# `keys` on a plugin is the method that lists what it has published, so the mapping moves out of its way.
		if isinstance(keys := cls.__dict__.get('keys'), Mapping):
			cls._pointKeys = {name: key for name, key in keys.items() if isinstance(key, Points)}
			cls._keys = {name: _asKey(name, key) for name, key in keys.items() if name not in cls._pointKeys}
			del cls.keys
		if '__defaultConfig__' not in cls.__dict__:
			cls.__defaultConfig__ = dumpToml([
				('plugin', {'enabled': str(cls.enabledByDefault)}),
				(cls.settingsSection, {name: ', '.join(map(str, value)) if isinstance(value, (list, tuple)) else str(value) for name, value in cls.settings.items()}),
			])

	def __init__(self):
		self._declared: Dict[str, Key] = dict(self._keys)
		self._points: Dict[str, Points] = {}
		self.schema = self._schemaSource()
		self._complained: Dict[str, str] = {}
		self._tasks: List[asyncio.Task] = []
		#: What `every` has started.
		self.polls: List[Poll] = []
		self._pool: Optional[ThreadPoolExecutor] = None
		self._scenarioKeys = self._readScenarioKeys()
		super().__init__()
		self._declarePoints(self._pointKeys)

	# -- keys ----------------------------------------------------------------

	def _schemaSource(self) -> dict:
		return buildSchema({name: key.spec for name, key in self._declared.items()})[0]

	def _readScenarioKeys(self) -> set:
		"""The keys a render's scenario sets. They are left to the scenario, so a picture is the same every time."""
		scenario = os.environ.get('LEVITYDASH_FIXTURE', '').strip()
		if not scenario:
			return set()
		from LevityDash.lib.plugins.builtin.Fixture import loadScenario
		try:
			return {key.partition('#')[0] for key in loadScenario(scenario)['keys']}
		except Exception:  # noqa: BLE001 - the Fixture reports a bad scenario
			return set()

	def _declarePoints(self, keys: Mapping[str, Points]) -> None:
		self._points.update(keys)
		for name, points in keys.items():
			pointStore.declare(self.name, name, points)

	def declare(self, keys: Mapping[str, Key | Points]) -> None:
		"""Add keys while running, or change what a key holds. What was declared before stays."""
		self._declarePoints({name: key for name, key in keys.items() if isinstance(key, Points)})
		keys = {name: key for name, key in keys.items() if not isinstance(key, Points)}
		new = {name: _asKey(name, key) for name, key in keys.items()}
		changed = {name for name, key in new.items() if self._declared.get(name) != key}
		if not changed:
			return
		reunited = [name for name in changed if (old := self._declared.get(name)) is not None and old.spec['sourceUnit'] != new[name].spec['sourceUnit']]
		self._declared.update(new)
		# A key added to a live schema is not seen (its indexes are built once), so the whole schema is replaced.
		self.schema = Schema(plugin=self, source=self._schemaSource(), category=self.name)
		for name in reunited:  # the stored reading is in the old unit
			for key in [k for k in self.realtime.keys() if k.withoutIdentity == CategoryItem(name)]:
				self.realtime.pop(key, None)
				self.containers.pop(key, None)

	# -- publishing ----------------------------------------------------------

	def publish(self, values: Mapping[str, Any], at: Optional[datetime] = None) -> None:
		"""Publish readings. `None` clears a key: the source has no reading for it now.

		A key may name one of several devices, `'home.temperature#attic'`; the part before the `#` is what `keys` declares.
		`at` is when the readings were taken, now when left out.
		"""
		# Made here rather than converted: `datetime` in the app is a subclass, and a plain one from a plugin is not taken.
		at = datetime.fromtimestamp(at.timestamp() if at is not None else time.time(), LOCAL_TIMEZONE)
		good, none = {}, []
		for name, value in values.items():
			base = name.partition('#')[0]
			if base in self._scenarioKeys:
				continue
			if (key := self._declared.get(base)) is None:
				self.complain(name, f'{name} is not one of its keys; add it to `keys` or call `declare`')
				continue
			item = CategoryItem(name)
			if value is None:
				none.append(item)
				continue
			try:
				value = _asBool(value) if key.spec['sourceUnit'] == 'bool' else fit(value, shapeOf(key.spec))
			except NoReading:
				self.complain(name, f'{name}: {value!r:.80} does not fit {key.unit!r}, so there is no reading')
				none.append(item)
				continue
			self._complained.pop(name, None)
			good[item] = TimeSeriesItem(value, at)
		if good:
			self.realtime.update({'timestamp': int(at.timestamp()), **good})
		if none:
			self.realtime.clearValues(*none, timestamp=at)

	def publishPoints(self, key: str, points: Iterable[Mapping[str, Any]], gone: Iterable[Any] = ()) -> None:
		"""Publish places for a map, under a key that `keys` declares as `Points`.

		A point is `{'lat': 40.7, 'lon': -74.0}` and may have `time` (epoch seconds or a datetime, now when left out), `id`,
		`heading` (degrees), `speed` (m/s), `altitude` and `radius` (m), `label`, `weight` and `extra`, a flat dict. With an
		`id` it replaces the point that had it; the same point again changes nothing. Without one it is an event and is always
		added, so a feed that repeats its events needs ids. `gone` are ids to take away before their time.
		"""
		if (kind := self._points.get(key)) is None:
			self.complain(key, f'{key} is not one of its keys of points; add it to `keys` as Points(...)')
			return
		if key in self._scenarioKeys:
			return
		now, good = pointStore.clock(), []
		for point in points:
			try:
				good.append(cleanPoint(point, now))
			except ValueError as e:
				self.complain(key, f'{key}: {e}')
		new = pointStore.publish(self.name, key, good, gone)
		if kind.history is not False:
			history.recordPoints(self, key, [point for point in new if kind.history or 'id' not in point])

	def complain(self, about: str, message: str) -> None:
		"""Log `message` as a warning, once: it is said again only after `about` (a key) has had a good value or another message."""
		if self._complained.get(about) != message:
			self._complained[about] = message
			self.pluginLog.warning(f'{self.name}: {message}')

	# -- settings ------------------------------------------------------------

	def setting(self, name: str, default: Any = None) -> Any:
		"""A setting from the config file, as the type its default has (`settings`, or `default`).

		`env:NAME` as the value reads the environment variable NAME, for a password that should not be in a file.
		"""
		default = self.settings.get(name) if default is None else default
		raw = self.config.get(self.settingsSection, name, raw=True, fallback=None) if self.config is not None else None
		if raw is None:
			return default
		raw = str(raw).strip()
		if raw.startswith('env:'):
			variable = raw[4:].strip()
			if (raw := os.environ.get(variable)) is None:
				self.complain(f'setting {name}', f'setting {name!r} asks for the environment variable {variable}, which is not set')
				return default
		try:
			if isinstance(default, bool):
				return _asBool(raw)
			if isinstance(default, int):
				number = float(raw)
				return int(number) if number.is_integer() else number
			if isinstance(default, float):
				return float(raw)
		except ValueError:
			self.complain(f'setting {name}', f'setting {name!r} should be like {default!r}; using that')
			return default
		if isinstance(default, (list, tuple)):
			return [part.strip() for part in raw.split(',') if part.strip()]
		return raw

	def settingsTable(self, section: str) -> Dict[str, Any]:
		"""A whole section of the config file as TOML has it, tables inside tables included, `{}` when it is not there.

		For a plugin that takes a list of things to watch, `[sources.router]`, `[sources.nas]`. Text that starts with `env:`
		is read from the environment, as in `setting`; one that is not set is logged and left out.
		"""
		path = getattr(self.config, 'path', None)
		path = Path(getattr(path, 'path', path)) if path is not None else None
		if path is None or not path.is_file() or path.suffix != '.toml':
			return {}
		with path.open('rb') as file:
			table = tomllib.load(file).get(section, {})
		if not isinstance(table, dict):
			raise ValueError(f'{path.name}: {section} must be a [{section}] section')
		return self._fromEnvironment(table, section)

	def _fromEnvironment(self, value: Any, where: str) -> Any:
		if isinstance(value, dict):
			read = {name: self._fromEnvironment(sub, f'{where}.{name}') for name, sub in value.items()}
			return {name: sub for name, sub in read.items() if sub is not None}
		if isinstance(value, list):
			return [sub for sub in (self._fromEnvironment(part, where) for part in value) if sub is not None]
		if isinstance(value, str) and value.startswith('env:'):
			variable = value[4:].strip()
			if (found := os.environ.get(variable)) is None:
				self.complain(f'setting {where}', f'{where} asks for the environment variable {variable}, which is not set')
			return found
		return value

	# -- asking on a timer -----------------------------------------------------

	def every(self, seconds: float, fetch: Callable, name: Optional[str] = None) -> Poll:
		"""Call `fetch` now and every `seconds` until the plugin stops, publishing the `{key: value}` it returns.

		Call it in `onStart`, once for each thing to ask; `name` says in the log which one failed. Each has its own retries,
		so one that is down does not hold up the others. A plugin with one thing to ask is a `PollingPlugin` instead.
		"""
		poll = Poll(self, fetch, lambda: float(seconds), name=name, timeout=lambda: self.timeout, maxBackoff=lambda: self.maxBackoff)
		self.polls.append(poll)
		self._keepRunning(poll.forever())
		return poll

	@property
	def refreshPeriod(self) -> Optional[timedelta]:
		"""How often something is heard at least: what the watchdog measures silence against."""
		return timedelta(seconds=min(poll.wait() for poll in self.polls)) if self.polls else None

	def _keepRunning(self, work: Coroutine) -> None:
		self._tasks.append(asyncio.ensure_future(work))

	def _fetchThreads(self) -> ThreadPoolExecutor:
		"""Threads of its own for a `fetch` that blocks: one stuck in name resolution, which a socket timeout does not
		cover, must not hold the loop or the threads others share."""
		if self._pool is None:
			self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix=f'{self.name}-fetch')
		return self._pool

	# -- what a source needs ---------------------------------------------------

	@cached_property
	def http(self) -> Http:
		"""This plugin's web client (`web/http.py`): `await self.http.json(url)`."""
		return Http(self)

	@property
	def location(self) -> Tuple[float, float]:
		"""The latitude and longitude from the main config."""
		return float(userConfig.lat), float(userConfig.lon)

	async def _tearDown(self) -> None:
		tasks, self._tasks, self.polls = self._tasks, [], []
		for task in tasks:
			task.cancel()
		pool, self._pool = self._pool, None  # a restart makes a new one
		if pool is not None:
			pool.shutdown(wait=False, cancel_futures=True)
		try:
			await super()._tearDown()
		finally:
			if (http := self.__dict__.pop('http', None)) is not None:
				await http.close()


class PollingPlugin(SourcePlugin, prototype=True):
	"""A source that is asked every `interval` seconds.

	Override `fetch`. What it returns is published. When it raises, the plugin says so once, waits longer each time, and
	says so once more when the source is back.
	"""

	#: Seconds between two fetches. An `interval` in the plugin's settings wins over it.
	interval: float = 60
	#: The shortest `interval` a config may ask for.
	minInterval: ClassVar[float] = 1
	#: Nothing is fetched until the main config has a location.
	requiresLocation: ClassVar[bool] = False

	def __init__(self):
		super().__init__()
		self._waitingForLocation = False
		self._poll = Poll(self, self.fetch, lambda: self.nextWait(), timeout=lambda: self.timeout,
			maxBackoff=lambda: self.maxBackoff, onFailure=lambda e: self.onFailure(e))

	def fetch(self) -> Mapping[str, Any] | None | Awaitable[Mapping[str, Any] | None]:
		"""Ask the source, and return `{key: value}` (or None when it has published by itself).

		Write it as `async def`, or as a plain `def` when it has to block: that one runs on a thread of the plugin's own.
		"""
		raise NotImplementedError(f'{type(self).__name__} has no fetch()')

	def onFailure(self, error: Exception) -> None:
		"""Called after each failed fetch. The last readings stay unless this says otherwise."""

	def nextWait(self) -> float:
		"""Seconds until the next fetch. Override it when the wait depends on what the last one found."""
		return self.pollInterval

	@property
	def pollInterval(self) -> float:
		"""`interval`, or what the config says instead."""
		interval = self.interval
		if isinstance(inspect.getattr_static(type(self), 'interval', None), (int, float)):
			interval = self.setting('interval', float(interval))
		return max(float(self.minInterval), float(interval))

	@property
	def refreshPeriod(self) -> timedelta:
		return timedelta(seconds=self.pollInterval)

	async def _bringUp(self) -> None:
		await super()._bringUp()
		self._keepRunning(self._pollForever())

	async def _pollForever(self) -> None:
		while True:
			await asyncio.sleep(await self.poll())

	async def poll(self) -> float:
		"""One fetch, published. Returns the seconds to wait before the next one."""
		if self.requiresLocation and not userConfig.locationKnown:
			if not self._waitingForLocation:
				self._waitingForLocation = True
				self.pluginLog.error(f'{self.name}: not fetching, the location is unknown. Set latitude, longitude and timezone under [Location] in the config.')
			return self.nextWait()
		self._waitingForLocation = False
		return await self._poll.once()
