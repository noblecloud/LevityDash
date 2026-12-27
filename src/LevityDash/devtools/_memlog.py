"""Dev only: a cheap memory log for long runs (`LEVITY_MEMLOG=file.jsonl`, every `LEVITY_MEMLOG_EVERY` seconds, default 60).

`memwatch.py` takes minutes on a 3 GB process (referrer scans under tracemalloc); this writes one JSON line a tick with what tells
Python memory from Qt pictures from the allocator: RSS, Python's own blocks (`sys.getallocatedblocks`), glibc's arena and mmap
bytes, the Quick board's held tiles / card faces / sprite atlases, every live QImage and QPixmap (count and bytes) and the object
count by type for the types that grew most since the first line."""
import ctypes, gc, json, os, sys, time
from collections import Counter

START = time.time()
_first: Counter | None = None


def _rss() -> int:
	try:
		with open('/proc/self/statm') as f:
			return int(f.read().split()[1]) * os.sysconf('SC_PAGE_SIZE')
	except Exception:   # noqa: BLE001
		return 0


def _mallinfo() -> dict:
	try:
		class M(ctypes.Structure):
			_fields_ = [(n, ctypes.c_size_t) for n in ('arena', 'ordblks', 'smblks', 'hblks', 'hblkhd', 'usmblks', 'fsmblks', 'uordblks', 'fordblks', 'keepcost')]
		libc = ctypes.CDLL('libc.so.6')
		libc.mallinfo2.restype = M
		m = libc.mallinfo2()
		return {'arena_mb': m.arena >> 20, 'mmap_mb': m.hblkhd >> 20, 'in_use_mb': m.uordblks >> 20, 'free_in_arena_mb': m.fordblks >> 20}
	except Exception:   # noqa: BLE001
		return {}


def snapshot(board=None) -> dict:
	global _first
	from PySide6.QtGui import QImage, QPixmap
	out = {'t': round(time.time() - START), 'rss_mb': _rss() >> 20, 'py_blocks': sys.getallocatedblocks()}
	out.update(_mallinfo())
	if board is not None:
		out['tiles'] = [len(board._tiles), sum(v[1].sizeInBytes() for v in board._tiles.values()) >> 20]
		faces = board.facesProvider.images
		out['faces'] = [len(faces), sum(i.sizeInBytes() for i in faces.values() if hasattr(i, 'sizeInBytes')) >> 20]
		out['sprites'] = [sum(1 for k in faces if str(k).startswith('sprite-'))]
	gc.collect()
	objects = gc.get_objects()
	counts = Counter(type(o).__name__ for o in objects)
	images = [o for o in objects if isinstance(o, QImage)]
	pixmaps = [o for o in objects if isinstance(o, QPixmap)]
	out['qimage'] = [len(images), sum(i.sizeInBytes() for i in images) >> 20]
	out['qpixmap'] = [len(pixmaps), sum(p.width() * p.height() * 4 for p in pixmaps) >> 20]
	out['objects'] = len(objects)
	if _first is None:
		_first = counts
	else:
		out['grew'] = {k: counts[k] - _first.get(k, 0) for k, _ in (counts - _first).most_common(12)}
	return out


def install(window, board=None):
	path = os.environ.get('LEVITY_MEMLOG')
	if not path:
		return None
	from PySide6.QtCore import QTimer
	timer = QTimer(window)
	timer.setInterval(int(float(os.environ.get('LEVITY_MEMLOG_EVERY', '60')) * 1000))

	def tick():
		try:
			line = snapshot(getattr(window, 'quickBoard', None))
		except Exception as error:   # noqa: BLE001
			line = {'error': repr(error)}
		with open(path, 'a') as f:
			f.write(json.dumps(line) + '\n')
	timer.timeout.connect(tick)
	timer.start()
	tick()
	return timer
