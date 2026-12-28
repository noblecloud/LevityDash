"""A memory log for long runs, in the app and in the bench (`LEVITY_MEMLOG=file.jsonl`).

Every `LEVITY_MEMLOG_EVERY` seconds (default 60) one JSON line of cheap counters: resident size, the C allocator (glibc's arena, or macOS's
malloc zones: bytes in use against bytes held), Python's own blocks and 1 MiB arenas, the Quick board's tiles / card faces / sprite
atlases and the scene's item count. Every `LEVITY_MEMLOG_DEEP` seconds (default 0 = never: the walk only runs when asked for) a deeper line is added: every live
Python object by type with the types that grew most since the first line, every QImage and QPixmap (count and bytes), numpy bytes,
QObjects under the application, QPainterPaths and text layouts held from Python. The deep walk takes the GUI thread for a fraction
of a second on a big process (its own `deep_ms` says how long), so it is rare."""
import ctypes, gc, json, os, sys, time
from collections import Counter

START = time.time()
_first: Counter | None = None


def _rss() -> int:
	try:
		if sys.platform == 'darwin':
			import subprocess
			return int(subprocess.run(['ps', '-o', 'rss=', '-p', str(os.getpid())], capture_output=True, text=True, timeout=5).stdout.strip() or 0) * 1024
		with open('/proc/self/statm') as f:
			return int(f.read().split()[1]) * os.sysconf('SC_PAGE_SIZE')
	except Exception:   # noqa: BLE001
		return 0


def _zones() -> dict:
	"""macOS: every malloc zone's bytes in use against bytes the zone holds (`malloc_zone_statistics(NULL)`): the gap is freed memory kept back."""
	try:
		class S(ctypes.Structure):
			_fields_ = [('blocks_in_use', ctypes.c_uint), ('size_in_use', ctypes.c_size_t), ('max_size_in_use', ctypes.c_size_t), ('size_allocated', ctypes.c_size_t)]
		libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
		stats = S()
		libc.malloc_zone_statistics.argtypes = [ctypes.c_void_p, ctypes.POINTER(S)]
		libc.malloc_zone_statistics(None, ctypes.byref(stats))
		return {'zone_in_use_mb': stats.size_in_use >> 20, 'zone_allocated_mb': stats.size_allocated >> 20, 'zone_blocks': stats.blocks_in_use}
	except Exception:   # noqa: BLE001
		return {}


def _footprint() -> dict:
	"""The figure that counts when a lot is swapped out. macOS: `proc_pid_rusage` (RUSAGE_INFO_V2): `phys_footprint` is what Activity Monitor calls memory,
	resident and page-ins beside it. Linux: swapped-out bytes from /proc."""
	try:
		if sys.platform == 'darwin':
			class Info(ctypes.Structure):
				_fields_ = [('uuid', ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in (
					'user_time', 'system_time', 'pkg_idle_wkups', 'interrupt_wkups', 'pageins', 'wired_size', 'resident_size', 'phys_footprint',
					'proc_start_abstime', 'proc_exit_abstime', 'child_user_time', 'child_system_time', 'child_pkg_idle_wkups', 'child_interrupt_wkups',
					'child_pageins', 'child_elapsed_abstime', 'diskio_bytesread', 'diskio_byteswritten')]
			libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
			info = Info()
			if libc.proc_pid_rusage(os.getpid(), 2, ctypes.byref(info)) != 0:
				return {}
			return {'footprint_mb': info.phys_footprint >> 20, 'resident_ri_mb': info.resident_size >> 20, 'pageins': info.pageins}
		with open('/proc/self/status') as f:
			for line in f:
				if line.startswith('VmSwap:'):
					return {'swap_mb': int(line.split()[1]) >> 10}
	except Exception:   # noqa: BLE001
		pass
	return {}


def _mallinfo() -> dict:
	if sys.platform == 'darwin':
		return _zones()
	try:
		class M(ctypes.Structure):
			_fields_ = [(n, ctypes.c_size_t) for n in ('arena', 'ordblks', 'smblks', 'hblks', 'hblkhd', 'usmblks', 'fsmblks', 'uordblks', 'fordblks', 'keepcost')]
		libc = ctypes.CDLL('libc.so.6')
		libc.mallinfo2.restype = M
		m = libc.mallinfo2()
		return {'arena_mb': m.arena >> 20, 'mmap_mb': m.hblkhd >> 20, 'in_use_mb': m.uordblks >> 20, 'free_in_arena_mb': m.fordblks >> 20}
	except Exception:   # noqa: BLE001
		return {}


def _arenas() -> dict:
	"""Python's own allocator (`sys._debugmallocstats`, which prints to fd 2): 1 MiB arenas, and how much of them is in use or free."""
	import re, tempfile
	try:
		with tempfile.TemporaryFile('w+') as f:
			keep = os.dup(2)
			try:
				os.dup2(f.fileno(), 2)
				sys._debugmallocstats()
			finally:
				os.dup2(keep, 2)
				os.close(keep)
			f.seek(0)
			text = f.read()
		def grab(label):
			m = re.search(label + r'\s*=\s*([\d,]+)', text)
			return int(m.group(1).replace(',', '')) if m else None
		return {'py_arenas': grab('# arenas allocated current'), 'py_arena_mb': (grab('# arenas allocated current') or 0), 'py_used_mb': (grab('# bytes in allocated blocks') or 0) >> 20,
			'py_free_mb': (grab('# bytes in available blocks') or 0) >> 20}
	except Exception:   # noqa: BLE001
		return {}


def _find(owner):
	"""(the Quick board or None, the scene or None) from the view or the main window the log was installed on."""
	board = getattr(owner, 'quickBoard', None)
	if board is None:
		try:
			board = getattr(owner.window(), 'quickBoard', None)
		except Exception:   # noqa: BLE001
			board = None
	scene = None
	try:
		scene = owner.scene() if hasattr(owner, 'scene') else owner.view.scene()
	except Exception:   # noqa: BLE001
		pass
	return board, scene


def _frontend() -> bool:
	"""Whether the PySide frontend package is already loaded (the backend loads this file by path and must not pull it in)."""
	return 'LevityDash.lib.ui.frontends.PySide' in sys.modules


def _pictureBytes(value, depth: int = 0) -> tuple:
	"""(pictures, bytes) of the QImages and QPixmaps in `value` (a picture, or a dict, list or tuple of them, two levels down)."""
	from PySide6.QtGui import QImage, QPixmap
	if isinstance(value, QImage):
		return 1, value.sizeInBytes()
	if isinstance(value, QPixmap):
		return 1, value.width() * value.height() * 4
	if depth >= 2:
		return 0, 0
	if isinstance(value, dict):
		value = list(value.values())[:3000]
	elif isinstance(value, (list, tuple)):
		value = value[:3000]
	else:
		return 0, 0
	count = size = 0
	for v in value:
		c, b = _pictureBytes(v, depth + 1)
		count += c
		size += b
	return count, size


def deepBytes(value, seen: set | None = None, depth: int = 0) -> int:
	"""Bytes of the numpy arrays, QImages and QPixmaps reachable from `value` through containers and object attributes (each counted once)."""
	import numpy as np
	from PySide6.QtGui import QImage, QPixmap
	seen = set() if seen is None else seen
	if id(value) in seen or depth > 8:
		return 0
	seen.add(id(value))
	if isinstance(value, np.ndarray):
		return 0 if value.base is not None else value.nbytes
	if isinstance(value, QImage):
		return value.sizeInBytes()
	if isinstance(value, QPixmap):
		return value.width() * value.height() * 4
	if isinstance(value, dict):
		kids = list(value.values())
	elif isinstance(value, (list, tuple, set)):
		kids = list(value)
	elif hasattr(value, '__dict__') and not isinstance(value, type) and not callable(value):
		kids = list(vars(value).values())
	else:
		return 0
	return sum(deepBytes(k, seen, depth + 1) for k in kids)


def caches(owner) -> dict:
	"""Who holds pictures: every scene item's own dicts and lists of QImage/QPixmap (card faces, moon pictures, radar frames, goo and orbit
	flipbooks, text looks ...), summed by `Class.attribute`, the biggest eight; the module-level caches of the beam styles, the orbit sets still
	referenced (live and stopped), and the pixmap cache limit."""
	_board, scene = _find(owner)
	out: dict = {}
	held: dict = {}
	if scene is not None:
		for item in scene.items():
			attrs = getattr(item, '__dict__', None)
			if not attrs:
				continue
			for name, value in list(attrs.items()):
				if not isinstance(value, (dict, list, tuple)) or not value:
					continue
				try:
					count, size = _pictureBytes(value)
				except Exception:   # noqa: BLE001
					continue
				if count:
					key = f'{type(item).__name__}.{name}'
					c, b = held.get(key, (0, 0))
					held[key] = (c + count, b + size)
	top = sorted(held.items(), key=lambda kv: -kv[1][1])[:8]
	out['pictures_by_holder'] = {k: [c, b >> 20] for k, (c, b) in top}
	out['pictures_held_mb'] = sum(b for _c, b in held.values()) >> 20
	try:
		if not _frontend():
			raise ImportError
		from LevityDash.lib.ui.frontends.PySide import texteffect
		sets = list(texteffect.ORBIT_SETS)
		out['orbit_sets'] = [len(sets), sum(1 for m in sets if m is not None and not m.stop.is_set())]
		out['orbit_set_mb'] = [deepBytes(m) >> 20 for m in sets if m is not None][:8]
	except Exception:   # noqa: BLE001
		pass
	try:
		if not _frontend():
			raise ImportError
		from LevityDash.lib.ui.frontends.PySide.Modules.beam import styles
		sizes = {}
		for name in dir(styles):
			if name.endswith('_cache') and isinstance(getattr(styles, name), dict):
				c, b = _pictureBytes(getattr(styles, name))
				sizes[name] = [len(getattr(styles, name)), b >> 20]
		out['beam_caches'] = {k: v for k, v in sizes.items() if v[0]}
	except Exception:   # noqa: BLE001
		pass
	try:
		from LevityDash.lib.ui import glass
		out['glass_sdf'] = [len(glass._SDF), deepBytes(glass._SDF) >> 20]
		out['glass_geometry'] = [len(glass._GEOMETRY), deepBytes(list(glass._GEOMETRY.values())) >> 20]
		out['glass_rim'] = [len(glass._RIM), deepBytes(list(glass._RIM.values())) >> 20]
		out['glass_stats'] = dict(glass.GEOMETRY_STATS)
	except Exception:   # noqa: BLE001
		pass
	try:
		from LevityDash.lib.ui import ferrofluid
		out['ferrofluid_cache'] = [ferrofluid._digit.cache_info().currsize, ferrofluid._match.cache_info().currsize]
	except Exception:   # noqa: BLE001
		pass
	try:
		if not _frontend():
			raise ImportError
		from LevityDash.lib.ui.frontends.PySide import gooicon
		out['gooicon_made'] = [len(gooicon._made), deepBytes(gooicon._made) >> 20]
	except Exception:   # noqa: BLE001
		pass
	try:
		from PySide6.QtGui import QPixmapCache
		out['pixmap_cache_limit_kb'] = QPixmapCache.cacheLimit()
	except Exception:   # noqa: BLE001
		pass
	return out


def _name(owner) -> str:
	"""The dashboard file the window shows (two windows, two processes, one log name each)."""
	try:
		scene = owner.scene() if hasattr(owner, 'scene') else owner.view.scene()
		return os.path.splitext(os.path.basename(str(scene.base.filePath)))[0] or 'window'
	except Exception:   # noqa: BLE001
		return 'window'


def cheap(owner) -> dict:
	"""A line that costs a few milliseconds: counters only, no walk of the Python heap."""
	board, scene = _find(owner)
	out = {'t': round(time.time() - START), 'pid': os.getpid(), 'window': _name(owner), 'rss_mb': _rss() >> 20, 'py_blocks': sys.getallocatedblocks()}
	out.update(_footprint())
	out.update(_mallinfo())
	out.update(_arenas())
	if board is not None:
		out['tiles'] = [len(board._tiles), sum(v[1].sizeInBytes() for v in board._tiles.values()) >> 20]
		faces = board.facesProvider.images
		out['faces'] = [len(faces), sum(i.sizeInBytes() for i in faces.values() if hasattr(i, 'sizeInBytes')) >> 20]
		out['sprites'] = sum(1 for k in faces if str(k).startswith('sprite-'))
	if scene is not None:
		out['scene_items'] = len(scene.items())
	return out


def _numpyBytes(objects) -> list:
	"""[arrays, MB] of the numpy arrays reachable from tracked containers. numpy arrays are not tracked by the garbage collector themselves, so
	`gc.get_objects()` never lists them: look inside the dicts, lists and tuples that hold them. Counts each array that owns its data once."""
	import numpy
	nd = numpy.ndarray
	seen: dict = {}
	for o in objects:
		kind = type(o)
		if kind is nd:   # the few the collector does track (object arrays)
			if o.base is None:
				seen[id(o)] = o.nbytes
			continue
		if kind is not dict and kind is not list and kind is not tuple:
			continue
		# `gc.get_referents` walks the container the way the collector does and skips a NULL slot: iterating a tuple that
		# `gc.get_objects()` returned half built (one was found in a plain script) segfaults.
		for v in gc.get_referents(o):
			if type(v) is nd and v.base is None:
				seen[id(v)] = v.nbytes
	return [len(seen), sum(seen.values()) >> 20]


_deepCount = 0


def _sum(items, size) -> int:
	"""Sum size(item), skipping a wrapper whose C++ object is gone (a RuntimeError) instead of losing the whole line."""
	total = 0
	for item in items:
		try:
			total += size(item)
		except Exception:   # noqa: BLE001
			pass
	return total


CHUNK = 40000   # objects looked at between two yields: about 15 ms on a Mac, so the board never stops for the whole walk


def _holders(objects, name: str, samples: int = 2, depth: int = 3) -> dict:
	"""How many `name` objects there are and, for the newest few, who holds them: refcount, how many of those references the
	garbage collector can see (fewer than the refcount: something outside Python's objects holds it, such as a C registry or
	a native buffer), and the chain of holders ('dict{a,b} < Foo.attr ...'). Each level is one scan of the heap, so it is kept small."""
	found = [o for o in objects if type(o).__name__ == name]
	newest = found[-samples:]
	mine = {id(objects), id(found), id(newest)}   # this function's own lists are not holders
	frame = type(sys._getframe())

	def holdersOf(target) -> list:
		return [h for h in gc.get_referrers(target) if id(h) not in mine and not isinstance(h, frame) and type(h).__name__ not in ('list_iterator', 'tuple_iterator', 'cell', 'generator') and not (type(h) is list and len(h) > 5000)]   # the walk's own slices and locals are not holders

	chains = []
	for obj in newest:
		referrers = holdersOf(obj)
		mine.add(id(referrers))
		chain, nodes = [], referrers
		for _ in range(depth):
			if not nodes:
				break
			node = nodes[0]
			label = type(node).__name__
			if isinstance(node, dict):
				label += '{' + ','.join(str(k)[:20] for k in list(node)[:4]) + '}'
			elif isinstance(node, (list, tuple)):
				label += f'[{len(node)}]'
			elif hasattr(node, '__qualname__'):
				label += ' ' + str(node.__qualname__)
			chain.append(label)
			nodes = holdersOf(node)
			mine.add(id(nodes))
		chains.append({'refcount': sys.getrefcount(obj) - 3, 'seen_by_gc': len(referrers), 'chain': ' < '.join(chain)})
	return {'count': len(found), 'holders': chains}


def deepInterval() -> float:
	"""Seconds between deep walks: `LEVITY_MEMLOG_DEEP`, and 0 (never) when it is unset or not a number. The walk holds every live object and
	costs seconds; it runs only when someone asks for it (run 15's backend died in it with the variable unset, when it defaulted to 600)."""
	try:
		return max(0.0, float(os.environ.get('LEVITY_MEMLOG_DEEP') or 0))
	except ValueError:
		return 0.0


def liveObjects() -> list:
	"""`gc.get_objects()` without pyobjc's NSAutoreleasePool objects. A pool belongs to the thread that made it and must be popped there; a walk
	that keeps the list across event-loop turns could be the last holder when the owning thread lets go, and would pop it on the GUI thread
	(the backend's SIGSEGV in objc_autoreleasePoolPop, run 14). Nothing makes a pool object any more (`plugins/ble.py` pushes and pops through
	libobjc), this keeps any other one out of the list too."""
	return [o for o in gc.get_objects() if type(o).__name__ != 'NSAutoreleasePool']


def deepSteps(owner):
	"""The walk, as a generator that yields after each slice of work and returns the line: every live Python object by type, the Qt pictures
	and paths Python holds, numpy bytes, QObjects. `deep` runs it at once; the app runs a slice per timer tick."""
	global _first, _deepCount
	from PySide6.QtCore import QObject
	from PySide6.QtGui import QImage, QPixmap, QPainterPath
	from PySide6.QtWidgets import QApplication
	started = time.perf_counter()
	busy = 0.0
	mark = time.perf_counter()
	objects = liveObjects()
	counts: Counter = Counter()
	images, pixmaps, paths = [], [], 0
	for i in range(0, len(objects), CHUNK):
		part = objects[i:i + CHUNK]
		counts.update(type(o).__name__ for o in part)
		images += [o for o in part if isinstance(o, QImage)]
		pixmaps += [o for o in part if isinstance(o, QPixmap)]
		paths += sum(1 for o in part if isinstance(o, QPainterPath))
		busy += time.perf_counter() - mark
		yield
		mark = time.perf_counter()
	_deepCount += 1
	out = {'qimage': [len(images), _sum(images, lambda i: i.sizeInBytes()) >> 20], 'qpixmap': [len(pixmaps), _sum(pixmaps, lambda p: p.width() * p.height() * 4) >> 20],
		'qpainterpath': paths, 'objects': len(objects)}
	if _deepCount % 3 == 1:   # the walk through every container costs more than the rest of the deep line: every third time
		t1 = time.perf_counter()
		seen: list = [0, 0]
		for i in range(0, len(objects), CHUNK):
			one = _numpyBytes(objects[i:i + CHUNK])   # an array held by containers in two slices is counted in both: a little high, never missed
			seen[0] += one[0]
			seen[1] += one[1]
			busy += time.perf_counter() - mark
			yield
			mark = time.perf_counter()
		out['numpy'] = seen
		out['numpy_ms'] = round((time.perf_counter() - t1) * 1000)
	app = QApplication.instance()
	if app is not None:
		out['qobjects'] = len(app.findChildren(QObject))
	if _first is None:
		_first = counts
		out['top'] = dict(counts.most_common(12))
	else:
		out['grew'] = {k: counts[k] - _first.get(k, 0) for k, _ in (counts - _first).most_common(12)}
	out.update(caches(owner))
	if (names := os.environ.get('LEVITY_MEMLOG_WHO')):   # a type that keeps growing: who holds the newest few (debugging only, a walk of the referrers)
		out['who'] = {name: _holders(objects, name) for name in names.split(',')}
	out['deep_ms'] = round((time.perf_counter() - started) * 1000)
	out['deep_busy_ms'] = round((busy + time.perf_counter() - mark) * 1000)
	return out


def deep(owner) -> dict:
	"""`deepSteps` run to the end at once."""
	steps = deepSteps(owner)
	while True:
		try:
			next(steps)
		except StopIteration as done:
			return done.value


def snapshot(owner=None, withDeep: bool = True) -> dict:
	out = cheap(owner)
	if withDeep:
		out.update(deep(owner))
	return out


def install(window, board=None, extra=None):
	path = os.environ.get('LEVITY_MEMLOG')
	if not path:
		return None
	root, ext = os.path.splitext(path)
	path = f'{root}-{os.getpid()}{ext or ".jsonl"}'   # one file per process: the map window is a second frontend
	from PySide6.QtCore import QTimer
	every = float(os.environ.get('LEVITY_MEMLOG_EVERY', '60'))
	deepEvery = deepInterval()
	timer = QTimer(window)
	timer.setInterval(int(every * 1000))
	last = [time.monotonic() - deepEvery + 120]   # the first deep line comes after two minutes, when the dashboard is built: it is the baseline for 'grew'

	def write(line):
		with open(path, 'a') as f:
			f.write(json.dumps(line) + '\n')

	running = []

	def step(steps, line):
		"""One slice of the deep walk, then the next one 20 ms later: the GUI thread gets its turn between them."""
		try:
			next(steps)
		except StopIteration as done:
			line.update(done.value)
			running.clear()
			write(line)
			return
		except Exception as error:   # noqa: BLE001
			line['error'] = repr(error)
			running.clear()
			write(line)
			return
		QTimer.singleShot(20, lambda: step(steps, line))

	def tick():
		now = time.monotonic()
		withDeep = deepEvery > 0 and now - last[0] >= deepEvery and not running
		if withDeep:
			last[0] = now
		try:
			line = snapshot(window, False)
			if extra is not None:
				line.update(extra())
		except Exception as error:   # noqa: BLE001
			line = {'error': repr(error)}
		if withDeep and 'error' not in line:
			running.append(1)
			step(deepSteps(window), line)   # the line is written when the walk ends
		else:
			write(line)
	timer.timeout.connect(tick)
	timer.start()
	tick()
	return timer
