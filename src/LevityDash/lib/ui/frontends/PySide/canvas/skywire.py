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

__all__ = ['PROTOCOL', 'serviceDir', 'socketName', 'lockPath', 'pack', 'Reader', 'FrameRing', 'FrameReader', 'servicePath', 'wgpuServicePath', 'serviceCommand', 'ENGINE_OPTIONS', 'QUALITIES', 'engineOptions', 'engineEnv', 'engineName', 'skySection']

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


#: The engine settings of `[Sky]`: name -> (default, environment variable of the child, what it is). All are read when the service starts, so a change
#: needs the sky service restarted (the supervisor restarts it with the frontend's next start; `LevityDash-run` reads the file again then).
ENGINE_OPTIONS = {
	'sky-engine': ('python', 'LEVITY_SKY_ENGINE', 'python (the Qt/Python service) or wgpu (tools/skyrender, skyserve); LEVITY_SKY_BACKEND=wgpu is the older name of the variable'),
	'engine-nice': (15, 'LEVITY_SKYRENDER_NICE', 'wgpu: priority (nice) of the service, 0 leaves it alone'),
	'engine-reproject': (0, 'LEVITY_SKYRENDER_REPROJECT', 'wgpu: march 1/4 (4) or 1/2 (2) of the pixels per frame and rebuild the rest from the last ones; 0 off'),
	'engine-reproject-blend': (0.25, 'LEVITY_SKYRENDER_REPROJECT_BLEND', 'wgpu: share of the new samples mixed into the reprojected pixels (0..1)'),
	'engine-bake-slices': (12, 'LEVITY_SKYRENDER_BAKE_SLICES', 'wgpu: light bake slices per frame (0: a rebake in one frame)'),
	'engine-chunks': (1, 'LEVITY_SKYRENDER_CHUNKS', 'wgpu: cut the frame march and the light bake into this many GPU submits, so the display gets its turn between them (1: one piece; the picture is the same)'),
	'engine-piece-ms': (0.0, 'LEVITY_SKYRENDER_PIECE_MS', 'wgpu: cut the frame march into pieces of about this many ms, as many as the frame needs, in place of engine-chunks (0 off; the picture is the same)'),
	'engine-yield-ratio': (0.0, 'LEVITY_SKYRENDER_YIELD_RATIO', 'wgpu: pause after each GPU piece, this many times its own duration (1.0: the display gets about half the GPU; 0 off)'),
	'engine-yield-ms': (0.0, 'LEVITY_SKYRENDER_YIELD_MS', 'wgpu: pause after each GPU piece, at least this many ms (0 off)'),
	'engine-log': (False, 'LEVITY_SKYRENDER_LOG', 'wgpu: log every frame, with its stage times'),
	'cloud-quality': ('high', 'LEVITY_CLOUD_QUALITY', 'wgpu: low | medium | high | ultra, the cost of the march (the Python service ignores it)'),
	'cloud-clumps': (1.5, 'LEVITY_CLOUD_CLUMPS', 'wgpu: how much the fringe of cumulus breaks into small semi-detached clumps (0 off, the smooth edge; 1.5 default; up to 4)'),
	'cloud-natural': (0.0, 'LEVITY_CLOUD_NATURAL', 'wgpu: 0 off; >0 builds cumulus from a Perlin-Worley base with a warp and an edge-weighted Worley carve (1.0 normal, up to 3); replaces cloud-clumps while on'),
	'cloud-puff': (11.0, 'LEVITY_CLOUD_PUFF', 'wgpu: with cloud-natural, how small the puffs of the cloud body are (2 big .. 30 tiny)'),
	'cloud-texture': (0.6, 'LEVITY_CLOUD_TEXTURE', 'wgpu: with cloud-natural, how strongly the whole cloud body breaks into denser and thinner lumps that light and shadow can catch (0..1)'),
	'cloud-form': (0.0, 'LEVITY_CLOUD_FORM', 'wgpu: 0 off; >0 keeps the usual cumulus and adds big soft folds, a little billow at the thin edges and darker creases inside the body (1.0 normal, up to 1.5); ignored while cloud-natural is on'),
	'cloud-form-size': (7.0, 'LEVITY_CLOUD_FORM_SIZE', 'wgpu: with cloud-form, how small the chunks are (1.5 big .. 12 tiny; the finest chunks are 2x and 3.7x this)'),
	'cloud-side': (False, 'LEVITY_CLOUD_SIDE', 'wgpu: true looks at the clouds from the side, upright, with cumulus, storms, stratocumulus and altocumulus built as heaps that shade each other (2 to 4 times the cost); cloud-side-tilt and cloud-side-span set the camera; replaces cloud-natural and cloud-form while on'),
	'cloud-side-smooth': (0.5, 'LEVITY_CLOUD_SIDE_SMOOTH', 'wgpu: with cloud-side, how smooth the clouds are (0 crisp and lumpy .. 1 soft; the big shapes stay)'),
	'cloud-side-edge': (0.8, 'LEVITY_CLOUD_SIDE_EDGE', 'wgpu: with cloud-side, how softly the edges of the clouds melt into the sky (0 crisp .. 1 soft .. 2 hazy; the shapes stay)'),
	'cloud-side-quality': ('light', 'LEVITY_CLOUD_SIDE_QUALITY', 'wgpu: with cloud-side, light | full. The same clouds; light takes fewer samples (about twice the cost of the usual clouds, full five times)'),
}
QUALITIES = ('low', 'medium', 'high', 'ultra')
SIDE_QUALITIES = ('light', 'full')
_TRUE = ('1', 'true', 'yes', 'on')
_FALSE = ('0', 'false', 'no', 'off')


def _warn(message: str) -> None:
	print(f'cloud sky: {message}', file=sys.stderr)


def engineOptions(sky=None, environ=None) -> dict:
	"""The engine settings, validated: `sky` is the `[Sky]` section (a mapping of strings or TOML values, or None), `environ` the environment
	(default `os.environ`); the environment outranks the file, as for every option. An unknown value warns and gives the default. `sky-engine` also
	hears the older `LEVITY_SKY_BACKEND` (`LEVITY_SKY_ENGINE` wins over it)."""
	sky = sky or {}
	environ = os.environ if environ is None else environ
	out = {}
	for name, (default, variable, _doc) in ENGINE_OPTIONS.items():
		raw = environ.get(variable)
		if name == 'sky-engine' and not (raw or '').strip():
			raw = environ.get('LEVITY_SKY_BACKEND')
		if raw is None or str(raw).strip() == '':
			raw = sky.get(name)
		if raw is None or str(raw).strip() == '':
			out[name] = default
			continue
		text = str(raw).strip().lower()
		try:
			if name == 'sky-engine':
				if text not in ('python', 'wgpu', 'rhi', 'gl'):
					raise ValueError
				text = 'wgpu' if text == 'wgpu' else 'python'
				out[name] = text
			elif name == 'cloud-quality':
				if text not in QUALITIES:
					raise ValueError
				out[name] = text
			elif name == 'cloud-side-quality':
				if text not in SIDE_QUALITIES:
					raise ValueError
				out[name] = text
			elif isinstance(default, bool):
				if text not in _TRUE + _FALSE:
					raise ValueError
				out[name] = text in _TRUE
			elif name == 'engine-reproject':
				value = int(float(text))
				if value not in (0, 1, 2, 4):
					raise ValueError
				out[name] = 4 if value == 1 else value
			elif name == 'engine-reproject-blend':
				out[name] = min(1.0, max(0.0, float(text)))
			elif name == 'engine-yield-ratio':
				out[name] = min(100.0, max(0.0, float(text)))
			elif name == 'cloud-form-size':
				out[name] = min(12.0, max(1.5, float(text)))
			elif name == 'cloud-form':
				out[name] = min(1.5, max(0.0, float(text)))
			elif name == 'cloud-puff':
				out[name] = min(30.0, max(2.0, float(text)))
			elif name == 'cloud-side-edge':
				out[name] = min(2.0, max(0.0, float(text)))
			elif name == 'cloud-side-smooth':
				out[name] = min(1.0, max(0.0, float(text)))
			elif name == 'cloud-texture':
				out[name] = min(1.0, max(0.0, float(text)))
			elif name == 'cloud-natural':
				out[name] = min(3.0, max(0.0, float(text)))
			elif name == 'cloud-clumps':
				out[name] = min(4.0, max(0.0, float(text)))
			elif name == 'engine-piece-ms':
				out[name] = min(1000.0, max(0.0, float(text)))
			elif name == 'engine-yield-ms':
				out[name] = min(2000.0, max(0.0, float(text)))
			elif name == 'engine-chunks':
				out[name] = min(256, max(1, int(float(text))))
			elif name == 'engine-nice':
				out[name] = min(19, max(0, int(float(text))))
			else:
				out[name] = max(0, int(float(text)))
		except ValueError:
			_warn(f'[Sky] {name} = {raw!r} is not valid ({ENGINE_OPTIONS[name][2]}); using {default}')
			out[name] = default
	return out


def skySection() -> dict:
	"""`[Sky]` of the app's config as a dict, or {} (no config yet): what the frontend hands `engineOptions` when nobody supervises it. Imports the app's
	config lazily, which this module otherwise never does."""
	try:
		from LevityDash.lib.config import userConfig
		return {name: userConfig.get('Sky', name, fallback=None) for name in ENGINE_OPTIONS}
	except Exception:  # noqa: BLE001 - no config: the defaults
		return {}


def engineName(sky=None, environ=None) -> str:
	"""`python` or `wgpu`: which service the sky child runs."""
	return engineOptions(sky, environ)['sky-engine']


def engineEnv(sky=None, environ=None) -> dict:
	"""The environment entries that carry the engine settings the *file* sets into the child's environment: only those the file sets and the environment
	does not already (the environment outranks the file and the child inherits it), so a board with no `[Sky]` engine settings starts its child exactly as before.
	Values are what the Rust service reads (`engine-log` as 1)."""
	sky = sky or {}
	environ = os.environ if environ is None else environ
	options = engineOptions(sky, environ)
	env = {}
	for name, (default, variable, _doc) in ENGINE_OPTIONS.items():
		if name == 'sky-engine' or environ.get(variable) not in (None, '') or sky.get(name) in (None, ''):
			continue
		value = options[name]
		env[variable] = ('1' if value else '0') if isinstance(value, bool) else str(value)
	return env


def serviceCommand(backend: str = 'rhi', idle: float = 0.0, engine: str | None = None) -> list[str]:
	"""The command that starts the service: the file run as a script with `-P`, so no package of this folder shadows anything and
	`LevityDash` is imported only after the script has set its environment. With `engine` 'wgpu' (`engineName`: `[Sky] sky-engine`,
	`LEVITY_SKY_ENGINE`, or the older `LEVITY_SKY_BACKEND=wgpu`) it is the Rust service (`wgpuServicePath`) instead; it speaks this same protocol."""
	if (engine or engineName()) == 'wgpu':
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
