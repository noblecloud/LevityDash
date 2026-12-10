"""App side of skyrender: start the renderer, set parameters, take the newest finished frame as a QImage.

No PySide needed to import this module's ring logic; `latest_image()` wraps the mapped pixels in a QImage
without copying (valid until the next call), so the GUI thread's whole cost for the sky is one drawImage.
"""
import mmap
import os
import struct
import subprocess
import tempfile
import time

MAGIC = 0x31594B53
HEADER, SLOT_HEAD = 128, 32


class SkyRing:
	def __init__(self, binary, width=960, height=540, slots=3, fps=1.0, path=None, env=None, verbose=False):
		self.path = path or os.path.join(tempfile.gettempdir(), f'levity-sky-{os.getpid()}.ring')
		args = [binary, '--shm', self.path, '--width', str(width), '--height', str(height), '--slots', str(slots), '--fps', str(fps)]
		if verbose:
			args.append('--verbose')
		self.proc = subprocess.Popen(args, env={**os.environ, **(env or {})})
		deadline = time.time() + 60
		while not (os.path.exists(self.path) and os.path.getsize(self.path) > HEADER):
			if time.time() > deadline or self.proc.poll() is not None:
				raise RuntimeError('skyrender did not start')
			time.sleep(0.02)
		self.f = open(self.path, 'r+b')
		self.mm = mmap.mmap(self.f.fileno(), 0)
		self.width, self.height, self.slots, self.frame_bytes = struct.unpack_from('<4I', self.mm, 4)
		self.slot_size = SLOT_HEAD + self.frame_bytes
		self._pseq = 0
		self._last_seq = {}

	def set_params(self, data, time0=0.0, rate=1.0, fps=None):
		"""data = 16 floats (data1..data4; data4.w is overwritten by the renderer's clock)."""
		self._pseq += 2
		struct.pack_into('<Q', self.mm, 24, self._pseq - 1)  # odd: writing
		struct.pack_into('<16f', self.mm, 32, *data)
		struct.pack_into('<ff', self.mm, 96, time0, rate)
		if fps is not None:
			struct.pack_into('<f', self.mm, 104, fps)
		struct.pack_into('<Q', self.mm, 24, self._pseq)

	def stats(self):
		written, ms = struct.unpack_from('<Qd', self.mm, 112)
		return written, ms

	def latest(self):
		"""(memoryview of RGBA pixels, sky_time, wall_unix, frame number) for the newest complete slot, or None."""
		written, _ = self.stats()
		for n in (written, written - 1):  # newest, then the one before if the newest is mid-write
			if n < 1:
				return None
			o = HEADER + ((n - 1) % self.slots) * self.slot_size
			seq, = struct.unpack_from('<Q', self.mm, o)
			if seq % 2 == 0:
				t, wall = struct.unpack_from('<dd', self.mm, o + 8)
				view = memoryview(self.mm)[o + SLOT_HEAD:o + SLOT_HEAD + self.frame_bytes]
				return view, t, wall, n
		return None

	def latest_image(self):
		from PySide6.QtGui import QImage
		got = self.latest()
		if got is None:
			return None
		view, t, wall, seq = got
		return QImage(view, self.width, self.height, self.width * 4, QImage.Format.Format_RGBA8888_Premultiplied), t, wall, seq

	def close(self):
		struct.pack_into('<I', self.mm, 108, 1)
		try:
			self.proc.wait(timeout=5)
		except subprocess.TimeoutExpired:
			self.proc.kill()
		try:
			self.mm.close()
		except BufferError:
			pass
		self.f.close()
		try: os.unlink(self.path)
		except OSError: pass
