"""Small C kernels for the per-pixel work numpy does in many passes (glass faces).

The C source sits beside this file and is compiled once with the system C compiler (`cc`, which a Mac has with the
command line tools) into the user's cache folder, then loaded with `ctypes`, which releases the GIL for the whole call.
Nothing here is required: `lib()` answers None when there is no compiler, the build fails or `LEVITY_NATIVE=0`, and
every caller keeps its numpy path. numba is not an option (no Intel Mac wheels), and a compiled wheel would need a
build per platform.

The build runs on a background thread started by `warm()`, so a first face never waits for the compiler.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

__all__ = ['lib', 'warm', 'ready', 'rust', 'backend']

SOURCE = Path(__file__).with_name('kernels.c')
_state = {'lib': None, 'tried': False, 'thread': None}
_lock = threading.Lock()


def _enabled() -> bool:
	return os.environ.get('LEVITY_NATIVE', '1').lower() not in ('0', 'false', 'off', 'no')


def _cacheDir() -> Path:
	if sys.platform == 'darwin':
		base = Path.home() / 'Library' / 'Caches'
	else:
		base = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
	return base / 'LevityDash' / 'native'


def _build() -> Optional[ctypes.CDLL]:
	if not _enabled() or not SOURCE.exists():
		return None
	compiler = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
	if not compiler:
		return None
	if sys.platform == 'darwin' and not os.environ.get('CC'):
		# /usr/bin/cc is a stub without the command line tools, and running it opens an install dialog on the screen
		try:
			if subprocess.run(['xcode-select', '-p'], capture_output=True, timeout=10).returncode != 0:
				return None
		except (OSError, subprocess.SubprocessError):
			return None
	text = SOURCE.read_bytes()
	suffix = '.dylib' if sys.platform == 'darwin' else ('.dll' if sys.platform == 'win32' else '.so')
	target = _cacheDir() / f'kernels-{hashlib.sha1(text + compiler.encode()).hexdigest()[:12]}{suffix}'
	if not target.exists():
		target.parent.mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
			out = Path(tmp) / target.name
			# No -ffast-math and no -march=native: the same source must give the same pixels on every machine.
			command = [compiler, '-O3', '-fPIC', '-shared', '-std=c99', str(SOURCE), '-o', str(out), '-lm']
			done = subprocess.run(command, capture_output=True, timeout=120)
			if done.returncode != 0 or not out.exists():
				return None
			os.replace(out, target)
	library = ctypes.CDLL(str(target))
	_declare(library)
	return library


def _declare(library: ctypes.CDLL) -> None:
	f32 = ctypes.POINTER(ctypes.c_float)
	library.box_pass.restype = ctypes.c_int
	library.box_pass.argtypes = [f32, f32] + [ctypes.c_int] * 5
	library.glass_liquid.restype = None
	library.glass_liquid.argtypes = [
		ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,  # w, h, pad, bigW, bigH
		f32, f32,  # big, soft: bigH x bigW x 3
		f32, f32, f32, f32, f32, f32, f32, f32, f32,  # fx fy x ox oy into sdf rimLight hairline: h x w
		ctypes.POINTER(ctypes.c_double),  # parameters
		f32,  # out: h x w x 3
	]


def _run() -> None:
	try:
		_state['lib'] = _build()
	except Exception:  # noqa: BLE001 - no compiler, a read-only cache: numpy carries on
		_state['lib'] = None


def warm() -> None:
	"""Start building the kernels on a background thread (once)."""
	with _lock:
		if _state['tried']:
			return
		_state['tried'] = True
		thread = _state['thread'] = threading.Thread(target=_run, name='native-build', daemon=True)
		thread.start()


def lib() -> Optional[ctypes.CDLL]:
	"""The compiled kernels, or None (not built yet, or not available)."""
	if not _state['tried']:
		warm()
	return _state['lib']


def wait() -> Optional[ctypes.CDLL]:
	"""Like `lib()`, but waits for the build to finish (the first call after a cold start can take a second)."""
	library = lib()
	thread = _state['thread']
	if library is None and thread is not None:
		thread.join()
		library = _state['lib']
	return library


def ready() -> bool:
	return lib() is not None


_rust = {'tried': False, 'mod': None}


def rust():
	"""The `liquidglass` Rust extension (rust/liquidglass), or None: not installed, `LEVITY_RUST=0` or `LEVITY_NATIVE=0`."""
	if not _rust['tried']:
		_rust['tried'] = True
		if _enabled() and os.environ.get('LEVITY_RUST', '1').lower() not in ('0', 'false', 'off', 'no'):
			try:
				import liquidglass
				_rust['mod'] = liquidglass
			except Exception:  # noqa: BLE001 - not built for this platform: the C kernels or numpy carry on
				_rust['mod'] = None
	return _rust['mod']


def backend() -> str:
	"""Which implementation the glass kernels use now: 'rust', 'c' or 'numpy'."""
	if rust() is not None:
		return 'rust'
	return 'c' if lib() is not None else 'numpy'


def boxBlur(a, radius: int):
	"""`glass.boxBlur` in C, or None when the kernels are not there. `a` is H x W or H x W x C float32."""
	import numpy as np
	fast = rust()
	if fast is not None:
		return fast.box_blur(np.ascontiguousarray(a, dtype=np.float32), int(radius))
	library = lib()
	if library is None:
		return None
	a = np.ascontiguousarray(a, dtype=np.float32)
	shape = a.shape
	H, W = shape[:2]
	C = shape[2] if a.ndim == 3 else 1
	if C > 1 and H * W >= 40000:
		# The colours are independent and the call drops the GIL: one plane per thread.
		from concurrent.futures import ThreadPoolExecutor
		planes = [np.ascontiguousarray(a[..., c]) for c in range(C)]
		with ThreadPoolExecutor(C) as pool:
			done = list(pool.map(lambda plane: boxBlur(plane, radius), planes))
		if any(d is None for d in done):
			return None
		return np.stack(done, axis=-1)
	source, target = a.copy(), np.empty_like(a)
	ptr = lambda array: array.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
	for axis in (0, 1):
		for _ in range(3):
			if library.box_pass(ptr(source), ptr(target), H, W, C, axis, radius) != 0:
				return None
			source, target = target, source
	return source
