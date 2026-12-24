"""How long the GUI thread leaves its events waiting, and what it was doing meanwhile. A 5 ms timer ticks on the GUI thread; a thread beside it takes
the GUI thread's stack whenever a tick is overdue. `begin()` before a step, `report()` after it."""
from __future__ import annotations

import collections
import sys
import threading
import time


class Gaps:
	def __init__(self, over: float = 40.0):
		from PySide6.QtCore import QTimer, Qt
		self.over, self.gaps, self.stalls = over, [], []   # ms, ms each, [when, ms, Counter of stacks]
		self.last = self.start = time.perf_counter()
		self._gui, self._stop = threading.get_ident(), threading.Event()
		self.timer = QTimer()
		self.timer.setTimerType(Qt.TimerType.PreciseTimer)
		self.timer.timeout.connect(self._tick)
		self.timer.start(5)
		threading.Thread(target=self._watch, daemon=True).start()

	def _tick(self) -> None:
		now = time.perf_counter()
		self.gaps.append((now - self.last) * 1000)
		self.last = now

	def _watch(self) -> None:
		seen = None
		while not self._stop.wait(0.005):
			last, late = self.last, (time.perf_counter() - self.last) * 1000
			if late < self.over * 0.5 or (frame := sys._current_frames().get(self._gui)) is None:
				continue
			stack = []
			while frame is not None:
				stack.append(f'{frame.f_code.co_filename.rsplit("/", 1)[-1]}:{frame.f_lineno} {frame.f_code.co_name}')
				frame = frame.f_back
			if seen != last:
				seen = last
				self.stalls.append([last, late, collections.Counter()])
			self.stalls[-1][1] = late
			self.stalls[-1][2][tuple(stack)] += 1

	def begin(self) -> None:
		"""Forgets what came before, the caller's own work included."""
		self.gaps.clear()
		self.stalls.clear()
		self.start = self.last = time.perf_counter()

	def worst(self, count: int = 3) -> list:
		return [round(g) for g in sorted(self.gaps)[-count:]]

	def report(self, count: int = 3) -> str:
		"""The longest gaps, each with the lines the GUI thread was seen in for a sixth of the time or more."""
		lines = []
		for when, late, stacks in sorted((s for s in list(self.stalls) if s[1] >= self.over), key=lambda s: -s[1])[:count]:
			lines.append(f'  gap {late:.0f} ms at +{when - self.start:.2f} s')
			total, share, order = sum(stacks.values()), collections.Counter(), {}
			for stack, times in stacks.items():
				for depth, line in enumerate(dict.fromkeys(reversed(stack))):
					share[line] += times
					order[line] = max(depth, order.get(line, 0))
			for line in sorted((l for l in share if share[l] * 6 >= total), key=lambda l: order[l]):
				if not line.startswith(('quick_board.py', '_boot.py')):
					lines.append(f'    {share[line] * 100 // total:3d}% {line}')
		return '\n'.join(lines)

	def close(self) -> None:
		self._stop.set()
		self.timer.stop()
