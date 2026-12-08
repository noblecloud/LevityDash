"""Frames drawn ahead of time on worker threads, so the GUI thread only blits one.

A `Flipbook` holds `count` pictures of something that turns or cycles (a radar sweep). `make(i)` runs on the global
thread pool and returns `(QImage, QPointF)`, the picture and where its top left goes; it must read only plain values it
was handed (a `QImage` and a `QPainter` on it are safe off the GUI thread, scene items are not). Until every frame is
done `frame()` answers None and the caller draws live as before; a book is dropped and rebuilt when its `key` changes.
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QObject, QPointF, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage

__all__ = ['Flipbook']

#: A book over this many bytes is not baked: the live draw is cheaper than the memory.
MAX_BYTES = 64 * 1024 * 1024


class _Done(QObject):
	finished = Signal(object)  # the book's generation


class _Job(QRunnable):
	def __init__(self, book: 'Flipbook', generation: int, indices: range):
		super().__init__()
		self.book, self.generation, self.indices = book, generation, indices
		self.setAutoDelete(True)

	def run(self) -> None:
		book = self.book
		for i in self.indices:
			if book._generation != self.generation:
				return  # replaced: stop early
			try:
				frame = book._make(i)
			except Exception:  # noqa: BLE001 - a bad frame leaves the book unfinished; callers keep drawing live
				book._failed = True
				return
			book._frames[i] = frame
		book._left_lock_done(self.generation)


class Flipbook(QObject):
	def __init__(self, count: int, make: Callable[[int], tuple], parent=None):
		super().__init__(parent)
		self.count = count
		self._make = make
		self._frames: list = [None] * count
		self._generation = 0
		self._key = None
		self._failed = False
		self._jobs = 0
		self._pending = 0
		self.ready = False
		self._done = _Done()
		self._done.finished.connect(self._finish)

	def start(self, key, make: Optional[Callable[[int], tuple]] = None, estimateBytes: int = 0) -> None:
		"""Bake the frames for `key` unless that is already the book (or being baked). `make` replaces the frame maker."""
		if key == self._key:
			return
		self._key = key
		self._generation += 1
		self._frames = [None] * self.count
		self._failed = False
		self.ready = False
		if make is not None:
			self._make = make
		if estimateBytes > MAX_BYTES:
			return
		pool = QThreadPool.globalInstance()
		threads = max(1, min(pool.maxThreadCount() - 1, 4))
		step = -(-self.count // threads)
		generation = self._generation
		self._pending = 0
		for a in range(0, self.count, step):
			self._pending += 1
			pool.start(_Job(self, generation, range(a, min(a + step, self.count))))

	def _left_lock_done(self, generation: int) -> None:
		# A worker finished its slice (called off the GUI thread; decrement is under the GIL).
		self._pending -= 1
		if self._pending <= 0:
			self._done.finished.emit(generation)

	def _finish(self, generation) -> None:
		if generation == self._generation and not self._failed and all(f is not None for f in self._frames):
			self.ready = True

	def frame(self, i: int):
		"""`(QImage, QPointF)` for frame `i` (modulo the count), or None while the book is not complete."""
		if not self.ready:
			return None
		return self._frames[i % self.count]
