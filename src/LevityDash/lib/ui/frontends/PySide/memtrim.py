"""Give memory the allocator is only holding back to the system (opt-in: `LEVITY_MEM_TRIM=<seconds>`, off by default).

A long-running board keeps freed memory in its allocator's pools (glibc: arenas; macOS: malloc zones), so the resident size climbs while
what is live stays flat. Every N seconds on the GUI thread this asks the C library to return it: `malloc_trim(0)` on Linux,
`malloc_zone_pressure_relief(NULL, 0)` on macOS. It cannot touch Python's own 1 MiB arenas (those are freed only when empty); the
log line says how much resident memory each call gave back, so a run shows which side is growing (`LEVITY_MEMLOG` logs both).
"""
import ctypes
import logging
import os
import sys

from PySide6.QtCore import QObject, QTimer

log = logging.getLogger('LevityDash.memtrim')


def _rss() -> int:
	try:
		if sys.platform == 'darwin':
			import resource   # peak only: use `ps` for the current figure
			import subprocess
			return int(subprocess.run(['ps', '-o', 'rss=', '-p', str(os.getpid())], capture_output=True, text=True, timeout=5).stdout.strip() or 0) * 1024
		with open('/proc/self/statm') as f:
			return int(f.read().split()[1]) * os.sysconf('SC_PAGE_SIZE')
	except Exception:   # noqa: BLE001
		return 0


def _zones() -> str:
	"""macOS only: bytes the malloc zones have in use against bytes they hold."""
	if sys.platform != 'darwin':
		return ''
	try:
		class S(ctypes.Structure):
			_fields_ = [('blocks_in_use', ctypes.c_uint), ('size_in_use', ctypes.c_size_t), ('max_size_in_use', ctypes.c_size_t), ('size_allocated', ctypes.c_size_t)]
		libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
		stats = S()
		libc.malloc_zone_statistics.argtypes = [ctypes.c_void_p, ctypes.POINTER(S)]
		libc.malloc_zone_statistics(None, ctypes.byref(stats))
		return f'; malloc zones: {stats.size_in_use >> 20} MB in use of {stats.size_allocated >> 20} MB held ({stats.blocks_in_use} blocks)'
	except Exception:   # noqa: BLE001
		return ''


def trim() -> bool:
	"""One call; True when the platform has such a call."""
	try:
		if sys.platform == 'darwin':
			libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
			libc.malloc_zone_pressure_relief.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
			libc.malloc_zone_pressure_relief(None, 0)
			return True
		libc = ctypes.CDLL('libc.so.6')
		libc.malloc_trim(0)
		return True
	except Exception:   # noqa: BLE001
		return False


class MemTrim(QObject):
	def __init__(self, parent, every: float):
		super().__init__(parent)
		self.every = every
		self.timer = QTimer(self)
		self.timer.setInterval(int(every * 1000))
		self.timer.timeout.connect(self.run)
		self.timer.start()

	def run(self) -> None:
		before = _rss()
		if not trim():
			log.warning('memory trim is not available on this platform; stopping')
			self.timer.stop()
			return
		after = _rss()
		log.warning(f'memory trim: resident {before >> 20} MB -> {after >> 20} MB (gave back {(before - after) >> 20} MB){_zones()}')


def install(parent) -> 'MemTrim | None':
	try:
		every = float(os.environ.get('LEVITY_MEM_TRIM', '') or 0)
	except ValueError:
		every = 0.0
	return MemTrim(parent, every) if every > 0 else None
