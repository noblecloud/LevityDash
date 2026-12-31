"""The glyph atlas: every cell's lit and ghost picture baked once, cached by bytes, blitted after.

A retro display is mostly fixed pictures. For one kind, table, cell size, look, light (theme) and
flaw setting, a glyph's lit picture and its unlit/ghost picture are the same every time. The atlas
keeps them as `QImage`s keyed by the bytes of that description and builds a missing one on a worker
thread; the item paints live until the picture lands, then only blits. The cache is LRU by bytes.

The key is plain data (`canonical`), so the same look on two items of a board shares one picture.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Callable, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QRectF, Qt, Signal
from PySide6.QtGui import QImage, QPainter

from .model import canonical

__all__ = ['GlyphAtlas', 'atlas', 'renderPicture', 'MAX_ATLAS_BYTES']

#: Bytes of glyph pictures kept for every retro item together.
MAX_ATLAS_BYTES = 24 * 1024 * 1024


def renderPicture(width: int, height: int, draw: Callable[[QPainter, QRectF], None]) -> QImage:
	"""A transparent picture `width` x `height` with `draw(painter, rect)` painted on it.

	Safe off the GUI thread: it only touches the image and its own painter.
	"""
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
	finished = Signal(object)   # (key, image or None)


class _Job(QRunnable):
	def __init__(self, atlas: 'GlyphAtlas', key: bytes, width: int, height: int,
	             draw: Callable[[QPainter, QRectF], None]):
		super().__init__()
		self.atlas, self.key, self.width, self.height, self.draw = atlas, key, width, height, draw
		self.setAutoDelete(True)

	def run(self) -> None:
		image = None
		try:
			image = renderPicture(self.width, self.height, self.draw)
		except Exception:  # noqa: BLE001 - a picture that fails leaves the live draw to carry on
			image = None
		self.atlas._done.finished.emit((self.key, image))


class GlyphAtlas:
	"""An LRU cache of `QImage`s keyed by the bytes of what they show."""

	def __init__(self, maxBytes: int = MAX_ATLAS_BYTES):
		self.maxBytes = int(maxBytes)
		self._lock = threading.Lock()
		self._images: 'OrderedDict[bytes, QImage]' = OrderedDict()
		self._bytes = 0
		self._pending: dict = {}          # key -> [callbacks]
		self._done = _Done()
		self._done.finished.connect(self._land, Qt.ConnectionType.QueuedConnection)
		self.hits = 0
		self.misses = 0
		self.builds = 0
		self.failures = 0

	@staticmethod
	def keyFor(kind: str, tableId: str, glyph: Optional[str], state: str, width: int, height: int,
	           style: dict, flaws: dict, upClose: bool, themeName: Optional[str]) -> bytes:
		return canonical(kind, tableId, glyph or '', state, int(width), int(height), style, flaws, bool(upClose), themeName)

	@property
	def bytes(self) -> int:
		return self._bytes

	@property
	def count(self) -> int:
		with self._lock:
			return len(self._images)

	@property
	def pending(self) -> int:
		with self._lock:
			return len(self._pending)

	def get(self, key: bytes) -> Optional[QImage]:
		with self._lock:
			image = self._images.get(key)
			if image is None:
				self.misses += 1
				return None
			self._images.move_to_end(key)
			self.hits += 1
			return image

	def _store(self, key: bytes, image: QImage) -> None:
		with self._lock:
			if key in self._images:
				old = self._images.pop(key)
				self._bytes -= old.width() * old.height() * 4
			self._images[key] = image
			self._bytes += image.width() * image.height() * 4
			self.builds += 1
			while self._bytes > self.maxBytes and self._images:
				_, dropped = self._images.popitem(last=False)
				self._bytes -= dropped.width() * dropped.height() * 4

	def request(self, key: bytes, width: int, height: int, draw: Callable[[QPainter, QRectF], None],
	            callback: Optional[Callable[[], None]] = None) -> Optional[QImage]:
		"""The cached picture, or None with `draw` queued on the pool (and `callback` when it lands).

		`draw(painter, rect)` paints one cell's picture; it runs on a worker, so it may only use the
		plain values it was handed. One build per key; extra callers wait for it.
		"""
		image = self.get(key)
		if image is not None:
			return image
		with self._lock:
			waiting = self._pending.get(key)
			if waiting is not None:
				if callback is not None and callback not in waiting:
					waiting.append(callback)
				return None
			self._pending[key] = [callback] if callback is not None else []
		QThreadPool.globalInstance().start(_Job(self, key, int(width), int(height), draw))
		return None

	def _land(self, payload) -> None:
		key, image = payload
		with self._lock:
			callbacks = self._pending.pop(key, [])
		if image is None:
			self.failures += 1
		else:
			self._store(key, image)
		for callback in callbacks:
			try:
				callback()
			except Exception:  # noqa: BLE001 - a dead item's update must not stop the atlas
				pass

	def clear(self) -> None:
		with self._lock:
			self._images.clear()
			self._bytes = 0


#: The one atlas every retro item shares.
_atlas: Optional[GlyphAtlas] = None
_atlas_lock = threading.Lock()


def atlas() -> GlyphAtlas:
	global _atlas
	with _atlas_lock:
		if _atlas is None:
			_atlas = GlyphAtlas()
		return _atlas
