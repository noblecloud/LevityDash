"""One slow timer shared by every retro item that moves (flicker, breathing, a flip).

A static retro display runs no timer at all. When something needs to move, the item subscribes
here; the one timer ticks a few frames a second, calls the visible subscribers, and stops as soon
as none is visible (a hidden board costs nothing). Items unsubscribe on delete.
"""
from __future__ import annotations

import time
import weakref
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Qt

__all__ = ['SharedClock', 'sharedClock', 'TICK_SECONDS']

#: One tick every 160 ms (~6 fps): enough for flicker and breathing, cheap on an old laptop.
TICK_SECONDS = 0.16


class SharedClock(QObject):
	def __init__(self, interval: int = int(TICK_SECONDS * 1000)):
		super().__init__()
		self.interval = max(40, int(interval))
		self.phase = 0.0
		self.time = 0.0
		self.ticks = 0
		self._items = weakref.WeakSet()
		self._timer = QTimer(self)
		self._timer.setInterval(self.interval)
		self._timer.setTimerType(Qt.TimerType.CoarseTimer)
		self._timer.timeout.connect(self._tick)

	def subscribe(self, item) -> None:
		self._items.add(item)
		self.refresh()

	def unsubscribe(self, item) -> None:
		self._items.discard(item)
		self.refresh()

	@property
	def active(self) -> bool:
		return self._timer.isActive()

	@property
	def subscribers(self) -> int:
		return len(self._items)

	def refresh(self) -> None:
		"""Start while at least one subscribed item is visible; stop when none is."""
		visible = False
		for item in list(self._items):
			try:
				if item._tickVisible():
					visible = True
					break
			except RuntimeError:
				self._items.discard(item)
		if visible and not self._timer.isActive():
			self._timer.start()
		elif not visible and self._timer.isActive():
			self._timer.stop()

	def _tick(self) -> None:
		self.time = time.monotonic()
		self.phase = (self.time * 2 * 3.141592653589793 / 4.0) % (2 * 3.141592653589793)
		self.ticks += 1
		visible = 0
		for item in list(self._items):
			try:
				if not item._tickVisible():
					continue
				visible += 1
				item._tick(self.time)
			except RuntimeError:
				self._items.discard(item)
		if not visible and self._timer.isActive():
			self._timer.stop()


_clock: Optional[SharedClock] = None


def sharedClock() -> SharedClock:
	global _clock
	if _clock is None:
		_clock = SharedClock()
	return _clock
