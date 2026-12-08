"""Opt-in log of every time the GUI thread stops answering for a while, with what it was doing.

    LEVITY_STALLS=/tmp/levity-stalls.log LEVITY_STALL_MS=60 LevityDash

A timer on the GUI thread stamps a clock every 10 ms. A watcher thread notices when the stamp is older than
`LEVITY_STALL_MS` (default 60) and, until the GUI thread answers again, looks at its Python stack every 5 ms.
When the stall ends one block is appended to the file: the wall-clock time, how long it lasted, and the
innermost frames seen most often (inclusive: every frame of every sample counts once, so the cause of the stall
is the deepest frame with a large share). A stall inside Qt's C++ (a paint, a pixmap upload) shows as the Python
frame that called into it. Written for the clock melt (a handful of frames in a 0.9 s change): run it across a
minute tick and read the blocks that start at hh:mm:00.
"""
import os
import sys
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

__all__ = ('install',)


def _label(frame) -> str:
	code = frame.f_code
	parts = Path(code.co_filename).parts
	return f'{"/".join(parts[-2:])}:{getattr(code, "co_qualname", code.co_name)}:{frame.f_lineno}'


class Stalls:
	def __init__(self, path: str, threshold: float):
		self.path, self.threshold = path, threshold
		self.beat = time.perf_counter()
		self.main = threading.get_ident()
		self.timer = None

	def start(self):
		from PySide6.QtCore import QTimer
		self.timer = QTimer()
		self.timer.setInterval(10)
		self.timer.timeout.connect(self._beat)
		self.timer.start()
		threading.Thread(target=self._watch, name='stall-watch', daemon=True).start()

	def _beat(self):
		self.beat = time.perf_counter()

	def _watch(self):
		while True:
			time.sleep(0.01)
			if time.perf_counter() - self.beat < self.threshold:
				continue
			started = self.beat
			wall = datetime.now()
			seen: Counter = Counter()
			samples = 0
			leaf: Counter = Counter()
			while self.beat == started:
				frame = sys._current_frames().get(self.main)
				if frame is not None:
					samples += 1
					labels = []
					while frame is not None:
						labels.append(_label(frame))
						frame = frame.f_back
					seen.update(set(labels))
					leaf[labels[0]] += 1
				time.sleep(0.005)
			length = time.perf_counter() - started
			try:
				with open(self.path, 'a') as f:
					f.write(f'{wall:%H:%M:%S.%f}'[:-3] + f' stall {length * 1000:.0f} ms, {samples} samples\n')
					for label, n in seen.most_common(14):
						if '/app.py:exec' in label or label.endswith(':<module>'):
							continue
						f.write(f'    {n:4d} {label}\n')
					f.write('  innermost: ' + ', '.join(f'{n}x {l}' for l, n in leaf.most_common(4)) + '\n')
			except OSError:
				pass


def install():
	path = os.environ.get('LEVITY_STALLS', '').strip()
	if not path:
		return None
	try:
		threshold = float(os.environ.get('LEVITY_STALL_MS', '60')) / 1000
	except ValueError:
		threshold = 0.06
	stalls = Stalls(path, threshold)
	stalls.start()
	return stalls
