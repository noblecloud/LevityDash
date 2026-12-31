"""Pair flipbooks: the frames of one character change, baked once per pair and cached by bytes.

A change from glyph A to glyph B (a nixie cross-fade, a split flap folding through its cards, a
drum rolling) is a short sequence of pictures. The sequence depends only on the pair, the cell
size, the look and the flaws, so it is baked on the worker pool the first time the value asks for
it and played after as one blit a frame. A clock's sixty digit pairs are a fixed set kept warm.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Callable, List, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QRectF, Qt, Signal
from PySide6.QtGui import QImage, QPainter

from .model import canonical

__all__ = ['PairFlipbook', 'flipbooks', 'MAX_FLIPBOOK_BYTES']

#: Bytes of change frames kept for every retro item together.
MAX_FLIPBOOK_BYTES = 16 * 1024 * 1024


def _renderFrame(width: int, height: int, draw: Callable[[QPainter, QRectF], None]) -> QImage:
	image = QImage(max(1, int(width)), max(1, int(height)), QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(Qt.GlobalColor.transparent)
	painter = QPainter(image)
	try:
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		draw(painter, QRectF(0, 0, image.width(), image.height()))
	finally:
		painter.end()
	return image


class _Done(QObject):
	finished = Signal(object)   # (key, frames or None)


class _Job(QRunnable):
	def __init__(self, book: 'PairFlipbook', key: bytes, count: int, width: int, height: int,
	             drawFrame: Callable[[QPainter, QRectF, int], None]):
		super().__init__()
		self.book, self.key, self.count, self.width, self.height, self.drawFrame = book, key, count, width, height, drawFrame
		self.setAutoDelete(True)

	def run(self) -> None:
		frames = None
		try:
			frames = [_renderFrame(self.width, self.height, lambda p, r, i=i: self.drawFrame(p, r, i))
			          for i in range(self.count)]
		except Exception:  # noqa: BLE001 - a failed bake leaves live drawing in place
			frames = None
		self.book._done.finished.emit((self.key, frames))


class PairFlipbook:
	def __init__(self, maxBytes: int = MAX_FLIPBOOK_BYTES):
		self.maxBytes = int(maxBytes)
		self._lock = threading.Lock()
		self._frames: 'OrderedDict[bytes, List[QImage]]' = OrderedDict()
		self._bytes = 0
		self._pending: dict = {}
		self._done = _Done()
		self._done.finished.connect(self._land, Qt.ConnectionType.QueuedConnection)
		self.hits = 0
		self.misses = 0
		self.builds = 0
		self.failures = 0

	@staticmethod
	def keyFor(kind: str, tableId: str, oldGlyph: Optional[str], oldState: str, newGlyph: Optional[str],
	           newState: str, count: int, width: int, height: int, style: dict, flaws: dict,
	           upClose: bool, themeName: Optional[str]) -> bytes:
		return canonical(kind, tableId, oldGlyph or '', oldState, newGlyph or '', newState, int(count),
		                 int(width), int(height), style, flaws, bool(upClose), themeName)

	@property
	def bytes(self) -> int:
		return self._bytes

	@property
	def count(self) -> int:
		with self._lock:
			return len(self._frames)

	@property
	def pending(self) -> int:
		with self._lock:
			return len(self._pending)

	def get(self, key: bytes) -> Optional[List[QImage]]:
		with self._lock:
			frames = self._frames.get(key)
			if frames is None:
				self.misses += 1
				return None
			self._frames.move_to_end(key)
			self.hits += 1
			return frames

	def _store(self, key: bytes, frames: List[QImage]) -> None:
		size = sum(f.width() * f.height() * 4 for f in frames)
		with self._lock:
			if key in self._frames:
				old = self._frames.pop(key)
				self._bytes -= sum(f.width() * f.height() * 4 for f in old)
			self._frames[key] = frames
			self._bytes += size
			self.builds += 1
			while self._bytes > self.maxBytes and self._frames:
				_, dropped = self._frames.popitem(last=False)
				self._bytes -= sum(f.width() * f.height() * 4 for f in dropped)

	def request(self, key: bytes, count: int, width: int, height: int,
	            drawFrame: Callable[[QPainter, QRectF, int], None],
	            callback: Optional[Callable[[], None]] = None) -> Optional[List[QImage]]:
		"""The cached frames, or None with the bake queued (and `callback` on landing).

		`drawFrame(painter, rect, i)` draws frame `i` of `count`; it runs on a worker.
		"""
		frames = self.get(key)
		if frames is not None:
			return frames
		with self._lock:
			waiting = self._pending.get(key)
			if waiting is not None:
				if callback is not None and callback not in waiting:
					waiting.append(callback)
				return None
			self._pending[key] = [callback] if callback is not None else []
		QThreadPool.globalInstance().start(_Job(self, key, max(2, int(count)), int(width), int(height), drawFrame))
		return None

	def _land(self, payload) -> None:
		key, frames = payload
		with self._lock:
			callbacks = self._pending.pop(key, [])
		if frames is None:
			self.failures += 1
		else:
			self._store(key, frames)
		for callback in callbacks:
			try:
				callback()
			except Exception:  # noqa: BLE001 - a dead item's update must not stop the book
				pass

	def clear(self) -> None:
		with self._lock:
			self._frames.clear()
			self._bytes = 0


_book: Optional[PairFlipbook] = None
_book_lock = threading.Lock()


def flipbooks() -> PairFlipbook:
	global _book
	with _book_lock:
		if _book is None:
			_book = PairFlipbook()
		return _book
