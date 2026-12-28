"""Points on the map from plugins: things that happened somewhere, and things that move. Qt-free until someone subscribes.

A plugin hands over points under a key, `self.publishPoints('lightning.strikes', [{'lat': 1, 'lon': 2, 'time': t}])`
(`lib/plugins/api.py`), and an item reads them:

	strikes = openPoints('lightning.strikes')        # or 'Lightning:lightning.strikes' for one source alone
	strikes.points                                   # a tuple of dicts, oldest first
	strikes.subscribe(callback)                      # callback(strikes) on the GUI thread when something changed
	new, gone = strikes.changes()                    # what came and which ids went since the last call
	strikes.release()

A point is a dict with `lat`, `lon` (degrees) and `time` (epoch seconds), and may have `id`, `heading` (degrees), `speed`
(m/s), `altitude` (m), `radius` (m), `label`, `weight` and `extra` (a flat dict). `source` is filled in.

A point with an `id` is a tracked thing: a new one replaces the one before. A point without is an event and is only added.
Either is dropped `keep` seconds after its `time`, whether the plugin still runs or not, and `limit` drops the oldest.

It works the same in one process and with a separate backend: the backend sends `message`s and the frontend `apply`s them.

	{"type": "points", "source": "Lightning", "key": "lightning.strikes", "keep": 1800, "limit": 2000, "full": false,
	 "points": [{"lat": ..., "lon": ..., "time": ..., "n": 1798385121451}], "gone": ["id", ...]}

`full` replaces everything held for that key; a frontend gets that for every key when it connects. `n` numbers a point, so
that an event which comes twice, once in `full` and once by itself, is held once.
"""
import logging
import math
import threading
import time
from dataclasses import dataclass
from itertools import count
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

__all__ = ['Points', 'PointFeed', 'PointStore', 'cleanPoint', 'openPoints', 'store']

log = logging.getLogger('LevityDash.points')

_NUMBERS = ('heading', 'speed', 'altitude', 'radius', 'weight')
#: The most points one key may hold, whatever its `limit` says.
MAX_LIMIT = 20000


@dataclass(frozen=True)
class Points:
	"""What a plugin's key of points holds: its title, how many seconds a point is kept, and how many at most.

	`history=True` also saves points that have an `id`. Events are saved unless it is False, and come back after a restart.
	"""
	title: str = ''
	keep: float = 3600
	limit: int = 500
	history: Optional[bool] = None

	def __post_init__(self):
		if not self.keep > 0:
			raise ValueError(f'keep is how many seconds a point stays, more than 0, not {self.keep!r}')
		if not 1 <= self.limit <= MAX_LIMIT:
			raise ValueError(f'limit is how many points are held, 1 to {MAX_LIMIT}, not {self.limit!r}')


def _number(value: Any) -> Optional[float]:
	if isinstance(value, bool) or value is None:
		return None
	try:
		value = float(value)
	except (TypeError, ValueError):
		return None
	return value if math.isfinite(value) else None


def cleanPoint(point: Mapping[str, Any], now: float) -> Dict[str, Any]:
	"""`point` with only what a point has, each in its type. Raises ValueError when it has no place or its time is no time."""
	if not isinstance(point, Mapping):
		raise ValueError(f'a point is a dict, not {point!r:.60}')
	lat, lon = _number(point.get('lat')), _number(point.get('lon'))
	if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 360:
		raise ValueError('a point needs a lat (-90 to 90) and a lon (-180 to 180)')
	when = point.get('time')
	if when is None:
		when = now
	elif hasattr(when, 'timestamp'):
		when = when.timestamp()
	elif (when := _number(when)) is None or when > 1e11:
		raise ValueError(f'the time of a point is seconds since 1970, not {point["time"]!r:.60}')
	clean = {'lat': lat, 'lon': lon - 360 if lon > 180 else lon, 'time': when}
	if point.get('id') is not None:
		clean['id'] = str(point['id'])
	for name in _NUMBERS:
		if (value := _number(point.get(name))) is not None:
			clean[name] = value
	if point.get('label'):
		clean['label'] = str(point['label'])
	if isinstance(extra := point.get('extra'), Mapping):
		if extra := {str(n): v for n, v in extra.items() if isinstance(v, (str, bool, int)) or _number(v) is not None}:
			clean['extra'] = extra
	return clean


class _Set:
	"""The points one source has under one key."""

	def __init__(self, source: str, key: str, keep: float, limit: int):
		self.source, self.key, self.keep, self.limit = source, key, keep, limit
		self.points: Dict[Any, dict] = {}

	def add(self, name: Any, point: dict) -> bool:
		old = self.points.get(name)
		if old is not None and {k: v for k, v in old.items() if k != 'n'} == {k: v for k, v in point.items() if k != 'n'}:
			return False
		self.points[name] = point
		return True

	def tidy(self, now: float) -> None:
		for name in [name for name, point in self.points.items() if now - point['time'] >= self.keep]:
			del self.points[name]
		if (over := len(self.points) - self.limit) > 0:
			for name in sorted(self.points, key=lambda name: self.points[name]['time'])[:over]:
				del self.points[name]


class PointStore:
	"""Every point of this process, by source and key. Safe to call from any thread."""

	def __init__(self, clock: Callable[[], float] = time.time):
		self.clock = clock
		self._lock = threading.RLock()
		self._sets: Dict[Tuple[str, str], _Set] = {}
		# From the clock, so that a backend that was started again does not use the numbers of the one before.
		self._numbers = count(int(time.time() * 1000))
		self._listeners: List[Callable[[dict], None]] = []

	def declare(self, source: str, key: str, points: Points) -> None:
		with self._lock:
			held = self._set(source, key, points.keep, points.limit)
			held.keep, held.limit = points.keep, points.limit

	def _set(self, source: str, key: str, keep: float, limit: int) -> _Set:
		return self._sets.setdefault((source, key), _Set(source, key, keep, limit))

	def publish(self, source: str, key: str, points: Iterable[dict], gone: Iterable[Any] = ()) -> List[dict]:
		"""Add clean `points` and drop the ids in `gone`. Returns the points that are new or changed."""
		with self._lock:
			held, now, new = self._sets[(source, key)], self.clock(), []
			for point in points:
				if now - point['time'] >= held.keep:
					continue
				n = next(self._numbers)
				point = {**point, 'n': n}
				if held.add(point['id'] if 'id' in point else n, point):
					new.append(point)
			went = [id_ for id_ in map(str, gone) if held.points.pop(id_, None) is not None]
			held.tidy(now)
			if new or went:
				self._tell(self._message(held, new, went, full=False))
			return new

	@staticmethod
	def _message(held: _Set, points: List[dict], gone: List[str], full: bool) -> dict:
		return {'type': 'points', 'source': held.source, 'key': held.key, 'keep': held.keep, 'limit': held.limit, 'full': full,
			'points': points, 'gone': gone}

	def messages(self) -> List[dict]:
		"""Everything held, as one `full` message for each key: what a frontend that connects is sent."""
		with self._lock:
			now = self.clock()
			for held in self._sets.values():
				held.tidy(now)
			return [self._message(held, list(held.points.values()), [], full=True) for held in self._sets.values()]

	def apply(self, message: Mapping[str, Any]) -> None:
		"""Take in a message from a backend."""
		with self._lock:
			held = self._set(message['source'], message['key'], message['keep'], message['limit'])
			held.keep, held.limit = message['keep'], message['limit']
			if message.get('full'):
				held.points = {}
			for point in message.get('points') or ():
				held.add(point.get('id', point.get('n')), point)
			for id_ in message.get('gone') or ():
				held.points.pop(id_, None)
			held.tidy(self.clock())
			self._tell(message)

	def _tell(self, message: Mapping[str, Any]) -> None:
		for listener in list(self._listeners):
			try:
				listener(message)
			except Exception:  # noqa: BLE001 - one reader must not stop the others or the plugin
				log.exception('a reader of points failed')

	def listen(self, listener: Callable[[dict], None]) -> None:
		"""Call `listener(message)` for each change, on the thread it happens on."""
		with self._lock:
			self._listeners.append(listener)

	def unlisten(self, listener: Callable[[dict], None]) -> None:
		with self._lock:
			if listener in self._listeners:
				self._listeners.remove(listener)

	def read(self, key: str, source: Optional[str] = None) -> List[dict]:
		"""The points under `key` (of one source), oldest first, each with its `source`."""
		with self._lock:
			now = self.clock()
			found = [
				{**point, 'source': held.source} for held in self._sets.values()
				if held.key == key and source in (None, held.source)
				for point in held.points.values() if now - point['time'] < held.keep
			]
		return sorted(found, key=lambda point: (point['time'], point.get('n', 0)))

	def keys(self) -> List[Tuple[str, str]]:
		"""`(source, key)` of everything there are points for, or could be."""
		with self._lock:
			return sorted(self._sets)


store = PointStore()


class PointFeed:
	"""One reader of a key of points. Made by `openPoints`."""

	def __init__(self, key: str, source: Optional[str] = None, store: PointStore = store):
		self.key, self.source = key, source
		self._store = store
		self._callback: Optional[Callable[['PointFeed'], None]] = None
		self._hop = None
		self._waiting = False
		self._seen: Dict[Any, Any] = {}

	@property
	def points(self) -> Tuple[Dict[str, Any], ...]:
		"""The points now, oldest first. Yours to keep: they are copies."""
		return tuple({k: v for k, v in point.items() if k != 'n'} for point in self._store.read(self.key, self.source))

	def changes(self) -> Tuple[Tuple[Dict[str, Any], ...], Tuple[Tuple[str, str], ...]]:
		"""`(points, gone)` since the last call, or since the start: the points that are new or have moved, and the
		`(source, id)` of the tracked ones that are not there any more. An event that ran out of time is not named."""
		now = {(point['source'], point.get('id', point['n'])): point for point in self._store.read(self.key, self.source)}
		new = tuple({k: v for k, v in point.items() if k != 'n'} for name, point in now.items() if self._seen.get(name) != point['n'])
		gone = tuple(name for name in self._seen if name not in now and isinstance(name[1], str))
		self._seen = {name: point['n'] for name, point in now.items()}
		return new, gone

	def subscribe(self, callback: Callable[['PointFeed'], None]) -> None:
		"""Call `callback(feed)` on the GUI thread after points came or went. Changes close together come as one call.

		Nothing is called when a point only runs out of time: `points` leaves it out by itself. Call this on the GUI thread.
		"""
		if self._hop is None:
			self._hop = _makeHop(self._arrived)
			self._store.listen(self._changed)
		self._callback = callback

	def _changed(self, message: Mapping[str, Any]) -> None:
		if message['key'] == self.key and self.source in (None, message['source']) and not self._waiting:
			self._waiting = True
			if (hop := self._hop) is not None:
				hop.go.emit()

	def _arrived(self) -> None:
		self._waiting = False
		if self._callback is not None:
			self._callback(self)

	def release(self) -> None:
		"""Stop. The feed calls nothing after this."""
		self._store.unlisten(self._changed)
		self._callback = None
		if self._hop is not None:
			self._hop.deleteLater()
			self._hop = None


def _makeHop(run: Callable[[], None]):
	"""An object of the calling thread whose `go` runs `run` on that thread, from whatever thread it is emitted."""
	from PySide6.QtCore import QObject, Qt, Signal, Slot

	global _Hop
	if _Hop is None:
		class Hop(QObject):
			go = Signal()

			def __init__(self, run):
				super().__init__()
				self.run = run
				self.go.connect(self.arrive, Qt.ConnectionType.QueuedConnection)

			@Slot()
			def arrive(self):
				self.run()
		_Hop = Hop
	return _Hop(run)


_Hop = None


def openPoints(key: str) -> PointFeed:
	"""The points under `key`, from every source, or from one with `Source:key`. It may be opened before any are there."""
	source, colon, name = str(key).strip().rpartition(':')
	return PointFeed(name, source or None)
