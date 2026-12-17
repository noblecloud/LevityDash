"""What the sky service (`skyservice.py`) and its client (`skyclient.py`) share: where the socket and the frame files live, the
message framing and the frame ring. No Qt, no LevityDash import: the service reads this before it decides which config to use, and
the supervisor reads `serviceDir` without importing the app.

Messages, both ways: a 4 byte big-endian length, that many bytes of JSON, then ``header['n']`` raw bytes (`pack`, `Reader`).

Client to service
    ``hello {protocol, backend, pid, session}``         first message; the service answers ``hello``. ``session`` is a stable name
                                                         for the window (user and dashboard file): a client that comes back with
                                                         it gets its own sky, ground and last picture back; two windows never share
                                                         one (a key held by a live client of another pid is made unique)
    ``sky {id, pixels, data, alpha, groundKey, ground}`` a cloud frame; with ``ground: true`` the payload is the ground
                                                         (RGBA8888 premultiplied, pixels[0] x pixels[1]) the service keeps under
                                                         ``groundKey`` and asks for again (``need-ground``) only if it lost it
    ``trails {id, window, scale, segments, box}``       one contrail picture
    ``ground-cpu {on}``                                 composite the ground on the CPU (the black-sky fallback of `gl`)
Service to client
    ``hello {protocol, pid, backend, warm, info, groundKey, last, session}``
                                                        ``warm``: this session already has a picture (a reconnect: no fresh start).
                                                        ``last``: this session's newest cloud frame, as a ``frame`` (written into
                                                        the ring again for this hello), or null. ``session`` is the key as kept
    ``started {info}``                                  the engine is up (a cold start; after ``hello`` with warm false)
    ``frame {kind, id, path, slot, frameId, w, h, nbytes, timings}``
                                                        a picture is in the ring; ``kind`` is ``sky`` or ``trails``
    ``need-ground {id}`` | ``busy {kind, id}``          the request was not drawn; ask again
    ``failed {reason}``                                 the engine is unusable (the client gives the cloud sky up)

Frames travel through a ring of file-backed shared memory per stream (`FrameRing`: `sky`, `trails`; three slots each). A slot
is a 16 byte header holding the frame's id (zero while it is being written, so a reader that finds another id, before or after
copying, drops the frame) and then the RGBA8888 premultiplied pixels. A frame too big for the slots makes a new, larger file (a
new generation, its path in every ``frame`` message); the old one is unlinked, and a client that still has it mapped reads it
to the end.
"""
from __future__ import annotations

import json
import mmap
import os
import struct
import sys
import tempfile
from pathlib import Path

__all__ = ['PROTOCOL', 'serviceDir', 'socketName', 'lockPath', 'pack', 'Reader', 'FrameRing', 'FrameReader', 'servicePath', 'wgpuServicePath', 'serviceCommand']

PROTOCOL = 2  # 2: sessions (hello carries a `session` key; each keeps its own ground, accumulated sky and last picture)
SLOTS = 3
HEADER = 16  # a slot's header: frame id (u64), then 8 bytes spare
FILE_HEADER = 64
_SLOT = struct.Struct('<Q')
_SUN_PATH_LIMIT = 100  # macOS allows 104 bytes in a socket path, Linux 108


def serviceDir() -> Path:
	"""The folder of the socket, the lock and the frame files: `LEVITY_SKY_SERVICE_DIR`, else `<user cache dir>/sky`. The user
	cache dir is the app's own (`appdirs`, the way the supervisor finds its config), so no import of LevityDash. A path too long for
	a Unix socket falls back to a folder in the temp dir named for the user."""
	override = os.environ.get('LEVITY_SKY_SERVICE_DIR')
	if override:
		folder = Path(override).expanduser()
	else:
		try:
			from appdirs import AppDirs
			folder = Path(AppDirs(appname='LevityDash', appauthor='LevityDash.app').user_cache_dir) / 'sky'
		except Exception:  # noqa: BLE001 - no appdirs: the temp dir
			folder = Path(tempfile.gettempdir()) / 'levity-sky'
	if len(str(folder / 'sky.sock')) > _SUN_PATH_LIMIT:
		folder = Path('/tmp') / f'levity-sky-{os.getuid() if hasattr(os, "getuid") else "user"}'
	folder.mkdir(parents=True, exist_ok=True)
	try:
		folder.chmod(0o700)
	except OSError:
		pass
	return folder


def socketName() -> str:
	"""The local socket's path (`QLocalServer`/`QLocalSocket` take a path with a separator as it is)."""
	return str(serviceDir() / 'sky.sock')


def lockPath() -> Path:
	return serviceDir() / 'sky.lock'


def servicePath() -> Path:
	return Path(__file__).with_name('skyservice.py')


def wgpuServicePath() -> Path:
	"""The Rust service (`tools/skyrender`, `skyserve`): `LEVITY_SKYRENDER_BIN`, else the release build in the repository."""
	override = os.environ.get('LEVITY_SKYRENDER_BIN')
	return Path(override).expanduser() if override else Path(__file__).resolve().parents[7] / 'tools' / 'skyrender' / 'target' / 'release' / 'skyserve'


def serviceCommand(backend: str = 'rhi', idle: float = 0.0) -> list[str]:
	"""The command that starts the service: the file run as a script with `-P`, so no package of this folder shadows anything and
	`LevityDash` is imported only after the script has set its environment. With `LEVITY_SKY_BACKEND=wgpu` it is the Rust service
	(`wgpuServicePath`) instead; it speaks this same protocol."""
	if os.environ.get('LEVITY_SKY_BACKEND', '').strip().lower() == 'wgpu':
		command = [str(wgpuServicePath())]
		return command + ['--idle-exit', str(int(idle))] if idle > 0 else command
	command = [sys.executable, '-P', str(servicePath()), '--backend', backend]
	if idle > 0:
		command += ['--idle-exit', str(int(idle))]
	return command


# -- framing -----------------------------------------------------------------------------------------------------------------


def pack(header: dict, payload: bytes | memoryview = b'') -> bytes:
	body = json.dumps(dict(header, n=len(payload)), separators=(',', ':')).encode()
	return struct.pack('>I', len(body)) + body + bytes(payload)


class Reader:
	"""Messages out of a byte stream that arrives in pieces: `feed(chunk)` returns the complete `(header, payload)` pairs."""

	def __init__(self):
		self._buffer = bytearray()

	def feed(self, chunk: bytes) -> list[tuple[dict, bytes]]:
		self._buffer += chunk
		out = []
		buffer = self._buffer
		position = 0
		while True:
			if len(buffer) - position < 4:
				break
			(size,) = struct.unpack_from('>I', buffer, position)
			if len(buffer) - position < 4 + size:
				break
			header = json.loads(bytes(buffer[position + 4:position + 4 + size]))
			total = 4 + size + header.get('n', 0)
			if len(buffer) - position < total:
				break
			out.append((header, bytes(buffer[position + 4 + size:position + total])))
			position += total
		if position:
			del buffer[:position]
		return out


# -- the frame ring ----------------------------------------------------------------------------------------------------------


class FrameRing:
	"""The writer (service) side of one stream's ring."""

	def __init__(self, name: str, folder: Path | None = None, slots: int = SLOTS):
		self.name = name
		self.folder = folder or serviceDir()
		self.slots = slots
		self.capacity = 0
		self.generation = 0
		self.path: Path | None = None
		self._file = None
		self._map: mmap.mmap | None = None
		self._next = 0
		self.frameId = 0

	def _open(self, capacity: int) -> None:
		self.close()
		self.generation += 1
		self.capacity = capacity
		self.path = self.folder / f'frames-{os.getpid()}-{self.name}-{self.generation}.bin'
		descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
		self._file = os.fdopen(descriptor, 'r+b')
		self._file.truncate(FILE_HEADER + self.slots * (HEADER + capacity))
		self._map = mmap.mmap(self._file.fileno(), 0)
		self._map[:FILE_HEADER] = struct.pack('<8sIII', b'LEVSKY1\0', self.slots, HEADER, capacity).ljust(FILE_HEADER, b'\0')

	def close(self) -> None:
		old = self.path
		if self._map is not None:
			self._map.close()
		if self._file is not None:
			self._file.close()
		self._map = self._file = None
		if old is not None:
			try:
				old.unlink()  # a client with it mapped keeps reading it
			except OSError:
				pass

	def write(self, pixels: memoryview | bytes) -> dict:
		"""Put one frame in the next slot: `{path, slot, frameId, nbytes}` for the notice."""
		size = len(pixels)
		if self._map is None or size > self.capacity:
			self._open(max(1 << 20, int(size * 1.25)))
		slot = self._next
		self._next = (self._next + 1) % self.slots
		self.frameId += 1
		offset = FILE_HEADER + slot * (HEADER + self.capacity)
		self._map[offset:offset + 8] = _SLOT.pack(0)  # being written: a reader drops what it finds
		self._map[offset + HEADER:offset + HEADER + size] = pixels
		self._map[offset:offset + 8] = _SLOT.pack(self.frameId)
		return {'path': str(self.path), 'slot': slot, 'frameId': self.frameId, 'nbytes': size}


class FrameReader:
	"""The client side: maps the files the service names, one per stream, and copies a frame out (one copy, into the QImage)."""

	def __init__(self):
		self._files: dict[str, tuple] = {}  # path -> (file, map, slots, capacity)

	def _mapping(self, path: str):
		entry = self._files.get(path)
		if entry is not None:
			return entry
		if len(self._files) > 8:
			self.close()  # a client that outlived many generations: start again
		file = open(path, 'rb')
		try:
			mapped = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
		except Exception:
			file.close()
			raise
		magic, slots, header, capacity = struct.unpack_from('<8sIII', mapped, 0)
		if magic != b'LEVSKY1\0':
			mapped.close()
			file.close()
			raise ValueError(f'{path} is not a sky frame file')
		entry = self._files[path] = (file, mapped, slots, capacity)
		return entry

	def release(self, keep: str) -> None:
		"""Let go of the older generations of `keep`'s stream (same service, backend and stream, another generation)."""
		prefix = keep.rsplit('-', 1)[0]
		for path in [p for p in self._files if p != keep and p.rsplit('-', 1)[0] == prefix]:
			self._close(path)

	def _close(self, path: str) -> None:
		file, mapped, *_ = self._files.pop(path)
		try:
			mapped.close()
		except BufferError:
			pass
		file.close()

	def read(self, path: str, slot: int, frameId: int, nbytes: int, copy) -> object | None:
		"""`copy(memoryview)` makes the caller's object from the pixels (a QImage `.copy()`); None when the slot no longer holds
		`frameId` (it was overwritten before or while reading)."""
		file, mapped, slots, capacity = self._mapping(path)
		offset = FILE_HEADER + slot * (HEADER + capacity)
		if nbytes > capacity or _SLOT.unpack_from(mapped, offset)[0] != frameId:
			return None
		view = memoryview(mapped)[offset + HEADER:offset + HEADER + nbytes]
		try:
			result = copy(view)
		finally:
			view.release()
		return result if _SLOT.unpack_from(mapped, offset)[0] == frameId else None

	def close(self) -> None:
		for path in list(self._files):
			self._close(path)
