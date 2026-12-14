"""Opt-in memory diagnostic, for a leak on a display we can only reach by relaying instructions.

    LEVITY_MEMWATCH=/some/dir LevityDash          # LEVITY_MEMWATCH_EVERY=300 seconds between files

Starts `tracemalloc` (8 frames) and a GUI-thread timer that writes `memwatch-<pid>-<dashboard stem>-<n>.txt`: RSS and the traced
total; the 30 tracemalloc groups (by traceback) that grew most since the first snapshot (numpy registers its buffers, so arrays
show); gc object counts by type against the first snapshot (top 40); the bytes of every live QImage and QPixmap; every numpy
array's total and the 10 largest with their referrers; the 10 largest QImages with theirs. The first file is the baseline.
Unset, nothing is imported or started. tracemalloc slows the app down: it is for a diagnostic run only.
"""
import gc
import os
import sys
import tracemalloc
from collections import Counter
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer

TOP_STATS = 30
TOP_TYPES = 40
TOP_BIG = 10
FRAMES = 8
MAX_REFERRERS = 8


def rss() -> int:
	"""Resident set size in bytes (0 if unknown)."""
	try:
		with open('/proc/self/statm') as f:
			return int(f.read().split()[1]) * os.sysconf('SC_PAGE_SIZE')
	except (OSError, ValueError, IndexError):
		pass
	try:
		import resource
		peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
		return peak if sys.platform == 'darwin' else peak * 1024  # a peak, not the current size, where /proc is missing
	except Exception:
		return 0


def _mb(n: float) -> str:
	return f'{n / 1048576:.2f} MB'


def _trim(name: str) -> str:
	name = name.replace('\\', '/')
	for marker in ('/site-packages/', '/src/'):
		if marker in name:
			return name.split(marker, 1)[1]
	return name


def _referrers(obj, skip) -> str:
	names = Counter()
	for ref in gc.get_referrers(obj):
		if any(ref is x for x in skip) or type(ref).__name__ == 'frame':
			continue
		names[type(ref).__name__] += 1
	return ', '.join(f'{n}x{c}' if c > 1 else n for n, c in names.most_common(MAX_REFERRERS)) or 'none'


def _qimageBytes(image) -> int:
	try:
		return int(image.sizeInBytes())
	except Exception:
		return 0


def _qpixmapBytes(pixmap) -> int:
	try:
		return pixmap.width() * pixmap.height() * pixmap.depth() // 8
	except Exception:
		return 0


class MemWatch(QObject):
	def __init__(self, view, directory: str, every: float):
		super().__init__(view)
		self.view = view
		self.directory = Path(directory).expanduser()
		self.directory.mkdir(parents=True, exist_ok=True)
		self.every = every
		self.n = 0
		self._baseStats = None
		self._baseTypes: Optional[Counter] = None
		if not tracemalloc.is_tracing():
			tracemalloc.start(FRAMES)
		self.timer = QTimer(self)
		self.timer.setInterval(int(max(every, 0) * 1000))
		self.timer.timeout.connect(self.write)
		self.timer.start()

	def stem(self) -> str:
		try:
			path = self.view.scene().base.filePath
			return Path(str(path)).stem or 'dashboard'
		except Exception:
			return 'dashboard'

	def write(self) -> Optional[Path]:
		"""One file. Never raises: a diagnostic must not take the display down."""
		try:
			text = self.report()
		except Exception as e:
			import traceback
			text = f'memwatch failed: {e!r}\n{traceback.format_exc()}'
		self.n += 1
		path = self.directory / f'memwatch-{os.getpid()}-{self.stem()}-{self.n}.txt'
		try:
			path.write_text(text)
		except OSError:
			return None
		return path

	def report(self) -> str:
		out = []
		if not tracemalloc.is_tracing():
			tracemalloc.start(FRAMES)
		current, peak = tracemalloc.get_traced_memory()
		first = self._baseStats is None
		snap = tracemalloc.take_snapshot().filter_traces((tracemalloc.Filter(False, __file__, all_frames=True),))
		out.append(f'memwatch file {self.n + 1}, pid {os.getpid()}, dashboard {self.stem()}'
		           + (' (baseline: the diffs below are against this file)' if first else ''))
		out.append(f'RSS {_mb(rss())}   tracemalloc total {_mb(current)} (peak {_mb(peak)})')

		out.append(f'\n== tracemalloc: top {TOP_STATS} by growth since the first snapshot (traceback, {FRAMES} frames) ==')
		if first:
			self._baseStats = snap
		stats = snap.compare_to(self._baseStats, 'traceback')
		stats.sort(key=lambda s: s.size_diff, reverse=True)
		for s in stats[:TOP_STATS]:
			out.append(f'{s.size_diff / 1024:+10.1f} KB  now {s.size / 1024:.1f} KB  count {s.count_diff:+d} (now {s.count})')
			for frame in reversed(list(s.traceback)):  # the allocating line first
				out.append(f'      {_trim(frame.filename)}:{frame.lineno}')

		objects = gc.get_objects()
		types = Counter(type(o).__name__ for o in objects)
		if self._baseTypes is None:
			self._baseTypes = types
		out.append(f'\n== gc objects by type: top {TOP_TYPES} by count growth ({len(objects)} objects) ==')
		diff = sorted(((types[k] - self._baseTypes.get(k, 0), k) for k in types), reverse=True)
		for d, k in diff[:TOP_TYPES]:
			out.append(f'{d:+9d}  {k}  (now {types[k]})')

		images, pixmaps, arrays = [], [], []
		try:
			from PySide6.QtGui import QImage, QPixmap
		except ImportError:
			QImage = QPixmap = ()
		try:
			import numpy
			ndarray = numpy.ndarray
		except ImportError:
			ndarray = ()
		for o in objects:
			if QImage and isinstance(o, QImage):
				images.append(o)
			elif QPixmap and isinstance(o, QPixmap):
				pixmaps.append(o)
			elif ndarray and isinstance(o, ndarray):
				arrays.append(o)
		if ndarray:
			# A numeric ndarray is not gc-tracked, so `get_objects` never lists it: find them through what holds them.
			seen = {id(a) for a in arrays}
			for o in objects:
				if isinstance(o, (str, bytes, int, float)):
					continue
				for ref in gc.get_referents(o):
					if isinstance(ref, ndarray) and id(ref) not in seen:
						seen.add(id(ref))
						arrays.append(ref)
		del objects

		out.append('\n== Qt pictures ==')
		out.append(f'QImage: {len(images)} live, {_mb(sum(map(_qimageBytes, images)))}')
		out.append(f'QPixmap: {len(pixmaps)} live, {_mb(sum(map(_qpixmapBytes, pixmaps)))}')
		out.append(f'numpy ndarray: {len(arrays)} live, {_mb(sum(a.nbytes for a in arrays))}')

		out.append(f'\n== {TOP_BIG} largest ndarrays (shape dtype, referrer types) ==')
		bigArrays = sorted(arrays, key=lambda a: a.nbytes, reverse=True)[:TOP_BIG]
		for a in bigArrays:
			out.append(f'{_mb(a.nbytes):>10}  {a.shape} {a.dtype}  base={type(a.base).__name__}  <- {_referrers(a, (arrays, bigArrays))}')

		out.append(f'\n== {TOP_BIG} largest QImages (size format, referrer types) ==')
		bigImages = sorted(images, key=_qimageBytes, reverse=True)[:TOP_BIG]
		for im in bigImages:
			try:
				fmt = im.format().name
			except Exception:
				fmt = '?'
			out.append(f'{_mb(_qimageBytes(im)):>10}  {im.width()}x{im.height()} {fmt}  <- {_referrers(im, (images, bigImages))}')
		return '\n'.join(out) + '\n'


def install(view) -> Optional[MemWatch]:
	"""A `MemWatch` for `view` when `LEVITY_MEMWATCH` names a directory, else None."""
	directory = os.environ.get('LEVITY_MEMWATCH', '').strip()
	if not directory:
		return None
	try:
		every = float(os.environ.get('LEVITY_MEMWATCH_EVERY', '300'))
	except ValueError:
		every = 300.0
	return MemWatch(view, directory, every)
