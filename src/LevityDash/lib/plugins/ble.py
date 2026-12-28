"""Shared BLE scanning.

``LifecyclePlugin`` used to live here; it is in ``lifecycle.py`` and importable from here as before.

``BLEPlugin`` + ``SharedScanner``
	One ``BleakScanner`` for the whole process, routing each advertisement to
	whichever plugin instances claim it. Mirrors Home Assistant's Bluetooth
	platform, where the scanner is shared infrastructure and each device gets
	its own coordinator, rather than each integration running a scanner and
	each device fighting over it.

Nothing here is Govee-specific: no payload parsing, no model knowledge, no
config format. That is policy and belongs to the plugin.
"""
import asyncio
import os
import sys
from abc import abstractmethod
from threading import Lock
from typing import Any, Callable, ClassVar, Dict, Optional, Set, TYPE_CHECKING

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.lifecycle import LifecyclePlugin
from LevityDash.lib.plugins.web.reconnect import Backoff

if TYPE_CHECKING:
	from bleak import BleakScanner

log = LevityPluginLog.getChild('BLE')

__all__ = ['LifecyclePlugin', 'BLEPlugin', 'BluetoothUnavailable', 'SharedScanner', 'shared_scanner', 'explainScanFailure']


class BluetoothUnavailable(Exception):
	"""The radio cannot scan right now. The message says why, in plain words."""


def explainScanFailure(error: BaseException) -> str:
	"""Say in one line why a scan could not start.

	bleak raises a different type on each platform (and a bare
	`FileNotFoundError` on Linux with no BlueZ), so this reads the text too.
	"""
	text = str(error).lower()
	if isinstance(error, PermissionError) or any(w in text for w in ('permission', 'not authorized', 'unauthorized', 'denied')):
		return 'Bluetooth permission denied (on macOS: System Settings > Privacy & Security > Bluetooth)'
	if any(w in text for w in ('powered off', 'turned off', 'not turned on', 'disabled', 'radio')):
		return 'Bluetooth is turned off'
	if isinstance(error, FileNotFoundError) or any(w in text for w in ('no bluetooth adapter', 'no adapter', 'not available', 'bluez', 'dbus')):
		return 'no Bluetooth adapter found'
	return f'Bluetooth could not start ({type(error).__name__}: {error})'


class SharedScanner:
	"""One ``BleakScanner`` for the process, fanned out to many subscribers.

	Why shared: a ``BleakScanner`` is a system-wide resource. Two of them
	against the same adapter is at best redundant and at worst a lifecycle
	fight - which is exactly what a plugin-per-device design would have
	produced (N devices, N scanners, each stopping the others' discovery).
	Home Assistant solved this the same way: the Bluetooth platform owns the
	scanner, integrations subscribe.

	Subscribers are ``(predicate, callback)`` pairs. The scanner runs while at
	least one subscriber exists and stops when the last one leaves, so an
	all-devices-stopped state leaves no radio work running.
	"""

	_scanner: Optional['BleakScanner']
	_subscribers: Dict[Any, tuple[Callable[[Any, Any], bool], Callable[[Any, Any], None]]]

	def __init__(self):
		self._scanner = None
		self._subscribers = {}
		self._lock = Lock()
		self._starting = False
		self._pruneTask: Optional[asyncio.Task] = None
		#: Advertisements bleak handed to `dispatch` since start, and how many a subscriber took (the backend log reads both).
		self.advertisements = 0
		self.delivered = 0

	@property
	def running(self) -> bool:
		return self._scanner is not None

	@property
	def subscribers(self) -> Set[Any]:
		return set(self._subscribers)

	def subscribe(self, owner: Any, predicate: Callable[[Any, Any], bool], callback: Callable[[Any, Any], None]) -> None:
		"""Route advertisements matching ``predicate`` to ``callback``.

		``owner`` is any hashable handle used to unsubscribe later - in
		practice the plugin instance.
		"""
		with self._lock:
			self._subscribers[owner] = (predicate, callback)

	def unsubscribe(self, owner: Any) -> None:
		with self._lock:
			self._subscribers.pop(owner, None)

	def dispatch(self, device, data) -> int:
		"""Hand one advertisement to every subscriber that wants it.

		Returns the number of subscribers that accepted it. Public and
		synchronous on purpose: it is the seam BLE-free tests drive with
		stand-in devices, so the whole routing path is exercised without a
		radio (live BLE cannot run headless on macOS - the process SIGABRTs
		without ``NSBluetoothAlwaysUsageDescription``).
		"""
		self.advertisements += 1
		delivered = 0
		# Snapshot: a callback may unsubscribe (a device stopping mid-scan).
		for owner, (predicate, callback) in list(self._subscribers.items()):
			try:
				if not predicate(device, data):
					continue
			except Exception as e:
				log.error(f'{owner}: advertisement filter raised: {e}')
				continue
			delivered += 1
			try:
				callback(device, data)
			except Exception as e:
				log.error(f'{owner}: advertisement handler raised: {e}')
				log.exception(e)
		self.delivered += delivered
		return delivered

	async def start(self, **kwargs) -> None:
		"""Start the underlying scanner if it is not already running."""
		with self._lock:
			if self._scanner is not None or self._starting:
				return
			self._starting = True
		try:
			from bleak import BleakScanner

			scanner = BleakScanner(detection_callback=self.dispatch, **kwargs)
			await scanner.start()
			with self._lock:
				self._scanner = scanner
			self._pruneTask = asyncio.ensure_future(self._pruneLoop(scanner))
			log.info('Shared BLE scanner started')
			if plainAdvertisementsWanted() and installPlainAdvertisements(scanner):
				log.info('BLE: advertisements are copied to plain bytes before bleak reads them')
			if autoreleasePoolWanted() and installAutoreleasePool(scanner):
				log.info('BLE: each advertisement is handled inside its own autorelease pool')
		except Exception as e:
			reason = explainScanFailure(e)
			log.warning(f'Unable to start shared BLE scanner: {reason}')
			raise BluetoothUnavailable(reason) from e
		finally:
			with self._lock:
				self._starting = False

	#: Seconds between forgetting the devices the scanner has seen (see `forgetSeen`).
	PRUNE_EVERY = 60.0

	@staticmethod
	def seenCount(scanner) -> Optional[int]:
		"""How many devices bleak is holding on to (None where the backend keeps no such table)."""
		table = getattr(getattr(scanner, '_backend', None), 'seen_devices', None)
		return None if table is None else len(table)

	@staticmethod
	def forgetSeen(scanner) -> int:
		"""Empty bleak's table of the newest advertisement of every device it has heard.

		bleak never drops an entry, and on macOS each holds the platform's own advertisement objects. A device that changes its
		random address leaves a stale entry behind, so the table can only grow. Nothing here reads it (advertisements reach
		`dispatch` through the detection callback, with the device in hand), so this is housekeeping, not a proven fix for any
		growth: the table is as big as the number of addresses heard, not of advertisements."""
		table = getattr(getattr(scanner, '_backend', None), 'seen_devices', None)
		if not table:
			return 0
		count = len(table)
		table.clear()
		return count

	async def _pruneLoop(self, scanner) -> None:
		while True:
			await asyncio.sleep(self.PRUNE_EVERY)
			try:
				self.forgetSeen(scanner)
			except Exception as e:   # noqa: BLE001 - housekeeping must not stop the scan
				log.warning(f'BLE: could not empty the seen-devices table: {e!r}')

	async def stop(self, force: bool = False) -> None:
		"""Stop the scanner once no subscriber still wants it.

		``force`` stops regardless - app shutdown, where the subscriber list
		is torn down separately.
		"""
		with self._lock:
			if self._scanner is None:
				return
			if self._subscribers and not force:
				return
			scanner, self._scanner = self._scanner, None
		if self._pruneTask is not None:
			self._pruneTask.cancel()
			self._pruneTask = None
		try:
			await scanner.stop()
			log.info('Shared BLE scanner stopped')
		except Exception as e:
			log.error(f'Error stopping shared BLE scanner: {e}')


#: What the conversion did since start: advertisements with data copied out, advertisements with nothing to copy, values that could
#: not be converted (left as they were). The backend log reads it, so one reading shows whether the fix is working.
PLAIN_STATS = {'converted': 0, 'untouched': 0, 'failed_values': 0}
_failedKinds: set = set()


def _plainValue(value):
	"""`value` as bytes if it is a buffer (an NSData), else unchanged: strings, numbers, CBUUIDs, NSArrays and anything memoryview does not
	accept pass through. Returns (value, converted)."""
	if value is None or isinstance(value, (bytes, str, int, float)):
		return value, False
	try:
		view = memoryview(value)
	except TypeError:
		return value, False   # not a buffer: nothing to copy
	except Exception as e:   # noqa: BLE001 - a buffer that cannot be opened
		return _plainFailed(value, e)
	try:
		return bytes(view), True
	except Exception as e:   # noqa: BLE001 - one odd value must not undo the rest
		return _plainFailed(value, e)


def _plainFailed(value, e):
	PLAIN_STATS['failed_values'] += 1
	kind = type(value).__name__
	if kind not in _failedKinds:
		_failedKinds.add(kind)
		log.warning(f'BLE: could not copy a {kind} out of an advertisement ({e!r}); it is passed as it is (reported once per kind)')
	return value, False


def plainAdvertisement(adv_data):
	"""A plain Python dict with `adv_data`'s keys and its NSData values turned to bytes (also inside the service-data dictionary); every
	other value is passed on unchanged, each judged on its own.

	bleak's macOS callback only reads these with `.get()`, truth tests, slices and `bytes()`, all of which bytes allows. The run 11
	backend log shows one NSData kept alive per advertisement, held by native references (no Python holder). On lev, 2,000 calls of
	slicing an NSData, `bytes(d)`, `bytes(d[2:])` and `d.bytes().tobytes()` each kept 2,000 objects and `bytes(memoryview(d))` none,
	so the data is copied out here before bleak touches it."""
	out, converted = {}, False
	for key, value in adv_data.items():
		if hasattr(value, 'items') and not isinstance(value, (bytes, str)):
			inner = {}
			for k, v in value.items():
				inner[k], did = _plainValue(v)
				converted = converted or did
			value = inner
		else:
			value, did = _plainValue(value)
			converted = converted or did
		out[str(key)] = value
	PLAIN_STATS['converted' if converted else 'untouched'] += 1
	return out


def plainAdvertisementsWanted() -> bool:
	"""On macOS by default; `LEVITY_BLE_PLAIN=0` (or off, false, no) leaves bleak's callback alone, any other value forces it on."""
	value = os.environ.get('LEVITY_BLE_PLAIN', '').strip().lower()
	if value in ('0', 'off', 'false', 'no'):
		return False
	return bool(value) or sys.platform == 'darwin'


def installPlainAdvertisements(scanner) -> bool:
	"""On macOS, make bleak's scanner callback receive `plainAdvertisement(...)` instead of the CoreBluetooth dictionary.

	Wraps the callback bleak registered with its central manager. Returns False, touching nothing, when the pieces are not as
	bleak 3.0 builds them (another platform, another bleak): the scan then runs as bleak made it."""
	try:
		backend = scanner._backend
		callbacks = backend._manager.callbacks
		original = callbacks[id(backend)]
	except Exception:   # noqa: BLE001 - not the CoreBluetooth backend, or bleak changed
		return False

	def callback(peripheral, adv_data, rssi):
		try:
			plain = plainAdvertisement(adv_data)
		except Exception as e:   # noqa: BLE001 - never lose an advertisement over the conversion
			log.warning(f'BLE: could not copy an advertisement out of CoreBluetooth ({e!r}); passing it as it is')
			plain = adv_data
		original(peripheral, plain, rssi)

	callbacks[id(backend)] = callback
	return True


#: Advertisements handled inside a pool, pools left, and handlers that raised (the pool is still left). The backend log reads it.
POOL_STATS = {'entered': 0, 'left': 0, 'raised': 0}


def autoreleasePoolWanted() -> bool:
	"""On for macOS; `LEVITY_BLE_POOL=0/off/false/no` turns it off, any other value forces it on."""
	value = os.environ.get('LEVITY_BLE_POOL', '').strip().lower()
	if value in ('0', 'off', 'false', 'no'):
		return False
	return bool(value) or sys.platform == 'darwin'


_poolFunctions: Optional[tuple] = None


def _objcPool():
	"""(push, pop) of libobjc's autorelease pool, called through ctypes, or None where there is no libobjc.

	No Python object stands for the pool: the token is a local of the handler. `objc.autorelease_pool()` made an NSAutoreleasePool *object* that
	the memory log's `gc.get_objects()` list could hold; when that list let go on the GUI thread after the Bluetooth thread had left the pool, the
	GUI thread popped a pool it did not make, and the backend died in objc_autoreleasePoolPop (run 14, 12-28). A pool must be popped by its own
	thread, in order."""
	global _poolFunctions
	if _poolFunctions is None:
		try:
			import ctypes
			lib = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
			push, pop = lib.objc_autoreleasePoolPush, lib.objc_autoreleasePoolPop
			push.restype, push.argtypes = ctypes.c_void_p, []
			pop.restype, pop.argtypes = None, [ctypes.c_void_p]
			_poolFunctions = (push, pop)
		except Exception:   # noqa: BLE001 - not macOS, or no such library
			_poolFunctions = ()
	return _poolFunctions or None


def installAutoreleasePool(scanner) -> bool:
	"""Run bleak's whole per-advertisement handler (`did_discover_peripheral`: the peripheral's UUIDString(), the advertisement
	dictionary's enumerators, every callback after it) inside an autorelease pool.

	CoreBluetooth calls the delegate on a libdispatch queue, bleak then hops to the asyncio loop thread with `call_soon_threadsafe`,
	and that thread never drains a pool: every autoreleased NSString, enumerator and NSData made while handling an advertisement
	stays in the thread's pool for good (heap on lev: +1 enumerator and +3 strings per advertisement, autorelease pages growing).
	Whatever we keep must be a Python copy by the time the pool drains: `plainAdvertisement` makes bytes, strings are str.
	The pool is pushed and popped by the same thread in the same call, with the token in a local, also when the handler raises.
	Returns False, touching nothing, when libobjc or bleak's pieces are not as expected."""
	try:
		functions = _objcPool()
		manager = scanner._backend._manager
		original = manager.did_discover_peripheral
	except Exception:   # noqa: BLE001
		return False
	if functions is None:
		return False
	push, pop = functions

	def discovered(*args, **kwargs):
		token = push()
		POOL_STATS['entered'] += 1
		try:
			return original(*args, **kwargs)
		except BaseException:
			POOL_STATS['raised'] += 1
			raise
		finally:
			pop(token)
			POOL_STATS['left'] += 1

	try:
		manager.did_discover_peripheral = discovered
	except Exception:   # noqa: BLE001
		return False
	return True


#: Process-wide scanner. Module-level rather than a classvar so non-Govee BLE
#: plugins share the same radio instead of each owning one.
shared_scanner = SharedScanner()


class BLEPlugin(LifecyclePlugin):
	"""A passive BLE plugin: subscribes to the shared scanner, never connects.

	"Passive" is Home Assistant's distinction and worth keeping: these devices
	broadcast advertisements and are never connected to, so there is no
	session to keep alive, reconnect, or lose. That makes the lifecycle a
	subscription, not a connection.
	"""

	#: Overridden per plugin; passed to the shared scanner on first start.
	scannerKwargs: ClassVar[dict] = {}

	@abstractmethod
	def wants(self, device, data) -> bool:
		"""Whether this instance should receive ``device``'s advertisement."""
		raise NotImplementedError

	@abstractmethod
	def handleAdvertisement(self, device, data) -> None:
		"""Consume an advertisement this instance claimed."""
		raise NotImplementedError

	@property
	def scanner(self) -> SharedScanner:
		return shared_scanner

	#: None while the scanner is up; the reason while it is not.
	bluetoothProblem: Optional[str] = None
	_scanRetry: Optional[asyncio.Task] = None

	async def onStart(self) -> None:
		shared_scanner.subscribe(self, self.wants, self.handleAdvertisement)
		try:
			await shared_scanner.start(**type(self).scannerKwargs)
		except BluetoothUnavailable as e:
			# The plugin stays up, so the rest of the dashboard is untouched,
			# and tries again: an adapter can be plugged in or permission granted later.
			self.bluetoothProblem = str(e)
			self.pluginLog.warning(f'{self.name}: {e}; will keep trying')
			self._scanRetry = asyncio.ensure_future(self._retryScan())

	async def _retryScan(self, backoff: Optional[Backoff] = None) -> None:
		backoff = backoff or Backoff(initial=30, maximum=600)
		while True:
			await asyncio.sleep(backoff.next())
			try:
				await shared_scanner.start(**type(self).scannerKwargs)
			except BluetoothUnavailable as e:
				self.bluetoothProblem = str(e)
				continue
			self.bluetoothProblem = None
			self.pluginLog.info(f'{self.name}: Bluetooth is available, scanning')
			return

	async def onStop(self) -> None:
		if self._scanRetry is not None:
			self._scanRetry.cancel()
			self._scanRetry = None
		shared_scanner.unsubscribe(self)
		# Only actually stops if this was the last subscriber, so one device
		# stopping does not blind the others.
		await shared_scanner.stop()
