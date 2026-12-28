"""Opt-in sampling profiler for the live display (no py-spy needed).

    LEVITY_SAMPLE=/tmp/levity-sample LEVITY_SAMPLE_SECONDS=60 LEVITY_SAMPLE_DELAY=45 LevityDash

Only the primary window samples; `LEVITY_SAMPLE_CHILDREN=1` makes child windows (`--new-instance`, the map) sample too, into `<path>-<window id>`.

`LEVITY_SAMPLE_WINDOWS=N` samples N consecutive windows of `LEVITY_SAMPLE_SECONDS`, written to `<path>-1.txt` ... `-N.txt`, each with its local start time.

After `LEVITY_SAMPLE_DELAY` seconds (default 45, so the dashboard's load is not counted), for the given time, a thread looks at every Python thread's stack about every 10 ms and counts them, then writes
``<path>.txt`` (the main thread's time by innermost function and by inclusive function, how the sampled time
divides between threads, per-thread CPU seconds from the OS) and ``<path>.folded`` (collapsed stacks, one per line, for a
flame graph). A stack whose innermost Python frame is the event loop is time spent inside Qt, in its C++ painting or
waiting: it is reported as ``<qt: event loop>``, and the CPU share next to it says which. Costs about 1% of a core.
"""
import os
import sys
import threading
import time
from collections import Counter
from pathlib import Path

INTERVAL = 0.01


def _label(frame) -> str:
	code = frame.f_code
	name = getattr(code, 'co_qualname', code.co_name)
	parts = Path(code.co_filename).parts
	where = '/'.join(parts[-2:]) if len(parts) > 1 else code.co_filename
	return f'{where}:{name}'


def _stack(frame) -> tuple:
	out = []
	while frame is not None:
		out.append(_label(frame))
		frame = frame.f_back
	return tuple(reversed(out))


class Sampler(threading.Thread):

	def __init__(self, path: str, seconds: float, delay: float = 0.0, windows: int = 1):
		super().__init__(name='levity-sampler', daemon=True)
		self.path = Path(path).expanduser()
		self.seconds = seconds
		self.delay = delay
		self.windows = max(1, int(windows))   # consecutive windows of `seconds`, each written to `<path>-<n>` (one is written to `<path>`)
		self.basePath = self.path
		self.stacks: Counter = Counter()
		self.threads: Counter = Counter()
		self.mainId = threading.main_thread().ident

	def run(self):
		time.sleep(max(0.0, self.delay))
		for window in range(1, self.windows + 1):
			self.stacks, self.threads = Counter(), Counter()
			self.path = self.basePath if self.windows == 1 else Path(f'{self.basePath}-{window}')
			self.startedAt = time.strftime('%H:%M:%S')
			started = time.monotonic()
			cpu0 = self._threadCpu()
			wall0 = time.monotonic()
			own = self.ident
			while time.monotonic() - started < self.seconds:
				for ident, frame in sys._current_frames().items():
					if ident == own:
						continue
					name = 'main' if ident == self.mainId else str(ident)
					stack = _stack(frame)
					self.threads[name] += 1
					self.stacks[(name, stack)] += 1
				time.sleep(INTERVAL)
			self._write(self._threadCpu(), cpu0, time.monotonic() - wall0)

	@staticmethod
	def _threadCpu() -> dict:
		try:
			import psutil
			return {t.id: t.user_time + t.system_time for t in psutil.Process().threads()}
		except Exception:  # noqa: BLE001
			return {}

	def _write(self, cpu1: dict, cpu0: dict, wall: float):
		total = sum(self.threads.values()) or 1
		main = {s: n for (t, s), n in self.stacks.items() if t == 'main'}
		mainTotal = sum(main.values()) or 1
		selfs, incl = Counter(), Counter()
		for stack, n in main.items():
			top = stack[-1] if stack else '?'
			selfs[top] += n
			for label in set(stack):
				incl[label] += n
		lines = [f'window started {getattr(self, "startedAt", "?")} (local time), sampled {wall:.0f} s, {total} stack samples, main thread {mainTotal}', '']
		cpus = sorted(((cpu1[k] - cpu0.get(k, 0.0), k) for k in cpu1), reverse=True)
		lines.append(f'per-thread CPU over the window (seconds, % of one core), total {sum(c for c, _ in cpus):.1f} s = {100 * sum(c for c, _ in cpus) / max(wall, 1e-9):.0f}%')
		lines += [f'  thread {k}: {c:.2f} s ({100 * c / max(wall, 1e-9):.0f}%)' for c, k in cpus[:12]]
		lines += ['', 'samples per Python thread: ' + ', '.join(f'{k}={v}' for k, v in self.threads.most_common(12)), '']
		lines.append('main thread, innermost Python frame (self):')
		lines += [f'  {100 * n / mainTotal:5.1f}%  {label}' for label, n in selfs.most_common(30)]
		lines += ['', 'main thread, inclusive (frame anywhere on the stack):']
		lines += [f'  {100 * n / mainTotal:5.1f}%  {label}' for label, n in incl.most_common(45)]
		others = Counter()
		for (t, stack), n in self.stacks.items():
			if t != 'main':
				others[(t, stack[-1] if stack else '?')] += n
		lines += ['', 'other threads, innermost frame:']
		lines += [f'  {n:6d}  {t}  {label}' for (t, label), n in others.most_common(25)]
		try:
			self.path.parent.mkdir(parents=True, exist_ok=True)
			Path(f'{self.path}.txt').write_text('\n'.join(lines) + '\n')
			with open(f'{self.path}.folded', 'w') as f:
				for (t, stack), n in self.stacks.items():
					f.write(f'{t};' + ';'.join(stack) + f' {n}\n')
		except OSError:
			pass


def pathFor(path: str, child: bool, windowId: str | None, children: bool) -> str | None:
	"""Where this process writes its samples: `path` for the primary window; None for a child window (`--new-instance`, such as the
	map) unless `LEVITY_SAMPLE_CHILDREN` is on, then `<dir>/<name>-<window id>` (lev-map-1.txt). Without this a child inherits
	`LEVITY_SAMPLE` and writes the same files at the same time as the primary."""
	if not child:
		return path
	if not children:
		return None
	parent = Path(path)
	return str(parent.with_name(f'{parent.name}-{windowId or "child"}'))


def install():
	"""Start a `Sampler` when `LEVITY_SAMPLE` names an output path; returns it or None. Only the primary window by default."""
	path = os.environ.get('LEVITY_SAMPLE', '').strip()
	if not path:
		return None
	try:
		from LevityDash.lib.ui.frontends.PySide import isNewInstance
		from LevityDash.lib.ui.frontends.PySide.control import socketId
		child, windowId = isNewInstance(), socketId()
	except Exception:  # noqa: BLE001 - arguments not readable: treat as the primary window
		child, windowId = False, None
	path = pathFor(path, child, windowId or (f'w{os.getpid()}' if child else None), os.environ.get('LEVITY_SAMPLE_CHILDREN', '').strip().lower() in ('1', 'true', 'yes', 'on'))
	if path is None:
		return None
	try:
		seconds = float(os.environ.get('LEVITY_SAMPLE_SECONDS', '60'))
	except ValueError:
		seconds = 60.0
	try:
		delay = float(os.environ.get('LEVITY_SAMPLE_DELAY', '45'))
	except ValueError:
		delay = 45.0
	try:
		windows = int(os.environ.get('LEVITY_SAMPLE_WINDOWS', '1'))
	except ValueError:
		windows = 1
	sampler = Sampler(path, seconds, delay, windows)
	sampler.start()
	return sampler
