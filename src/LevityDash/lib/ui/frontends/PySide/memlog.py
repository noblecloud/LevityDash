"""A memory log for long runs, in the app and in the bench (`LEVITY_MEMLOG=file.jsonl`).

Every `LEVITY_MEMLOG_EVERY` seconds (default 60) one JSON line of cheap counters: resident size, the C allocator (glibc's arena, or macOS's
malloc zones: bytes in use against bytes held), Python's own blocks and 1 MiB arenas, the Quick board's tiles / card faces / sprite
atlases and the scene's item count. Every `LEVITY_MEMLOG_DEEP` seconds (default 600, 0 = never) a deeper line is added: every live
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


def cheap(owner) -> dict:
	"""A line that costs a few milliseconds: counters only, no walk of the Python heap."""
	board, scene = _find(owner)
	out = {'t': round(time.time() - START), 'rss_mb': _rss() >> 20, 'py_blocks': sys.getallocatedblocks()}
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


def deep(owner) -> dict:
	"""The walk: every live Python object by type, the Qt pictures and paths Python holds, numpy bytes, QObjects. One pass over `gc.get_objects()`."""
	global _first
	import numpy
	from PySide6.QtCore import QObject
	from PySide6.QtGui import QImage, QPixmap, QPainterPath
	from PySide6.QtWidgets import QApplication
	started = time.perf_counter()
	objects = gc.get_objects()
	counts = Counter(type(o).__name__ for o in objects)
	images = [o for o in objects if isinstance(o, QImage)]
	pixmaps = [o for o in objects if isinstance(o, QPixmap)]
	arrays = [o for o in objects if isinstance(o, numpy.ndarray) and o.base is None]
	out = {'qimage': [len(images), sum(i.sizeInBytes() for i in images) >> 20], 'qpixmap': [len(pixmaps), sum(p.width() * p.height() * 4 for p in pixmaps) >> 20],
		'numpy': [len(arrays), sum(a.nbytes for a in arrays) >> 20], 'qpainterpath': sum(1 for o in objects if isinstance(o, QPainterPath)),
		'objects': len(objects)}
	app = QApplication.instance()
	if app is not None:
		out['qobjects'] = len(app.findChildren(QObject))
	if _first is None:
		_first = counts
		out['top'] = dict(counts.most_common(12))
	else:
		out['grew'] = {k: counts[k] - _first.get(k, 0) for k, _ in (counts - _first).most_common(12)}
	out['deep_ms'] = round((time.perf_counter() - started) * 1000)
	return out


def snapshot(owner=None, withDeep: bool = True) -> dict:
	out = cheap(owner)
	if withDeep:
		out.update(deep(owner))
	return out


def install(window, board=None):
	path = os.environ.get('LEVITY_MEMLOG')
	if not path:
		return None
	from PySide6.QtCore import QTimer
	every = float(os.environ.get('LEVITY_MEMLOG_EVERY', '60'))
	deepEvery = float(os.environ.get('LEVITY_MEMLOG_DEEP', '600'))
	timer = QTimer(window)
	timer.setInterval(int(every * 1000))
	last = [time.monotonic() - deepEvery + 120]   # the first deep line comes after two minutes, when the dashboard is built: it is the baseline for 'grew'

	def tick():
		now = time.monotonic()
		withDeep = deepEvery > 0 and now - last[0] >= deepEvery
		if withDeep:
			last[0] = now
		try:
			line = snapshot(window, withDeep)
		except Exception as error:   # noqa: BLE001
			line = {'error': repr(error)}
		with open(path, 'a') as f:
			f.write(json.dumps(line) + '\n')
	timer.timeout.connect(tick)
	timer.start()
	tick()
	return timer
