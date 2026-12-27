"""How long the GUI thread leaves its events waiting, and what it was doing meanwhile. A 5 ms timer ticks on the GUI thread; a thread beside it takes
the GUI thread's stack whenever a tick is overdue. `begin()` before a step, `report()` after it.

A late tick is not always a freeze: while Qt Quick animates, its frames can crowd the timer out. With the Quick window given, each gap also says how many
frames were shown in it and the longest wait for one."""
from __future__ import annotations

import collections
import sys
import threading
import time

IDLE = ('threading.py', 'selectors.py', 'queue.py', 'socket.py', 'subprocess.py', 'thread.py', 'pool.py')   # where a waiting thread sits


class Gaps:
	def __init__(self, over: float = 40.0, window=None):
		from PySide6.QtCore import QTimer, Qt
		self.over, self.gaps, self.stalls = over, [], []   # ms, ms each, [when, ms, Counter of stacks, Counter of what other threads ran]
		self.frames = collections.deque(maxlen=20000)   # when each was shown
		self._window, self._joined = window, None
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
			if late < self.over * 0.5 or (frame := (running := sys._current_frames()).get(self._gui)) is None:
				continue
			stack = []
			while frame is not None:
				stack.append(f'{frame.f_code.co_filename.rsplit("/", 1)[-1]}:{frame.f_lineno} {frame.f_code.co_name}')
				frame = frame.f_back
			if seen != last:
				seen = last
				self.stalls.append([last, late, collections.Counter(), collections.Counter()])
			self.stalls[-1][1] = late
			self.stalls[-1][2][tuple(stack)] += 1
			for ident, other in running.items():
				if ident not in (self._gui, threading.get_ident()) and other.f_code.co_filename.rsplit('/', 1)[-1] not in IDLE:
					self.stalls[-1][3][f'{other.f_code.co_filename.rsplit("/", 1)[-1]}:{other.f_lineno} {other.f_code.co_name}'] += 1

	def begin(self) -> None:
		"""Forgets what came before, the caller's own work included."""
		self.gaps.clear()
		self.stalls.clear()
		self.frames.clear()
		if self._window is not None and self._joined is None:
			from PySide6.QtCore import Qt
			self._joined = self._window.frameSwapped.connect(lambda: self.frames.append(time.perf_counter()), Qt.ConnectionType.DirectConnection)
		self.start = self.last = time.perf_counter()

	def rest(self) -> None:
		"""No Python on the render thread until the next `begin()`. Needed before `grabWindow`, which waits for that thread while it holds
		Python's lock."""
		if self._joined is not None:
			self._window.frameSwapped.disconnect(self._joined)
			self._joined = None
			time.sleep(0.05)   # a call on its way gets the lock and ends

	def worst(self, count: int = 3) -> list:
		return [round(g) for g in sorted(self.gaps)[-count:]]

	def report(self, count: int = 3) -> str:
		"""The longest gaps, each with the lines the GUI thread was seen in for a sixth of the time or more."""
		lines = []
		for when, late, stacks, others in sorted((s for s in list(self.stalls) if s[1] >= self.over), key=lambda s: -s[1])[:count]:
			line = f'  gap {late:.0f} ms at +{when - self.start:.2f} s, {sum(stacks.values())} looks'   # few looks: something held Python's lock
			if self.frames:
				# counted from the start of the gap: before it nothing may have asked for a frame (ice and plain text stand still)
				after = when + late / 1000
				inside = [t for t in list(self.frames) if when < t < after]
				around = [when, *inside, after]
				line += f', {len(inside)} frames shown in it, longest wait for one {max(b - a for a, b in zip(around, around[1:])) * 1000:.0f} ms'
			lines.append(line)
			total, share, order = sum(stacks.values()), collections.Counter(), {}
			for stack, times in stacks.items():
				for depth, line in enumerate(dict.fromkeys(reversed(stack))):
					share[line] += times
					order[line] = max(depth, order.get(line, 0))
			for line in sorted((l for l in share if share[l] * 6 >= total), key=lambda l: order[l]):
				if not line.startswith(('quick_board.py', '_boot.py')):
					lines.append(f'    {share[line] * 100 // total:3d}% {line}')
			for line, times in others.most_common(3):
				if times * 6 >= total:
					lines.append(f'    {times * 100 // total:3d}% (another thread) {line}')
		return '\n'.join(lines)

	def close(self) -> None:
		self.rest()
		self._stop.set()
		self.timer.stop()
