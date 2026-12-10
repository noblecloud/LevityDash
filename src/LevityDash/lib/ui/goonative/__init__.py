"""Compiled kernels for the goo text effect, with a numpy/scipy twin for each.

The C source next to this file (`kernels.c`) is built once with the system C compiler into a per-user cache and
loaded with ctypes (which drops the GIL during a call), so it needs no Python extension build, works on every
Python version, and costs nothing where there is no compiler: `edt`, `boxBlur` and friends then run the numpy and
scipy way. `LEVITY_GOO_NATIVE=0` forces the twins."""
from __future__ import annotations

import ctypes
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

import numpy as np

__all__ = ['available', 'edt', 'boxBlur', 'dome', 'normalIndex', 'shade', 'compose', 'pixmap', 'convolve', 'gaussian']

_SOURCE = Path(__file__).with_name('kernels.c')
_lock = threading.Lock()
_lib: Optional[ctypes.CDLL] = None
_tried = False


def _cacheDir() -> Path:
	base = os.environ.get('LEVITY_NATIVE_CACHE')
	if base:
		return Path(base)
	if sys.platform == 'darwin':
		return Path.home() / 'Library' / 'Caches' / 'LevityDash' / 'native'
	return Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'levitydash' / 'native'


def _build() -> Optional[Path]:
	compiler = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
	if compiler is None or not _SOURCE.exists():
		return None
	if sys.platform == 'darwin' and not os.environ.get('CC'):
		# /usr/bin/cc is a stub without the command line tools, and running it opens an install dialog on the screen
		try:
			if subprocess.run(['xcode-select', '-p'], capture_output=True, timeout=10).returncode != 0:
				return None
		except (OSError, subprocess.SubprocessError):
			return None
	source = _SOURCE.read_bytes()
	tag = hashlib.sha1(source + compiler.encode() + platform.machine().encode()).hexdigest()[:10]
	suffix = '.dylib' if sys.platform == 'darwin' else '.dll' if sys.platform == 'win32' else '.so'
	target = _cacheDir() / f'goo-{tag}{suffix}'
	if target.exists():
		return target
	target.parent.mkdir(parents=True, exist_ok=True)
	with tempfile.TemporaryDirectory() as scratch:
		out = Path(scratch) / target.name
		command = [compiler, '-O3', '-shared', '-fPIC', '-std=c99', str(_SOURCE), '-o', str(out), '-lm']
		try:
			subprocess.run(command, check=True, capture_output=True, timeout=120)
		except (OSError, subprocess.SubprocessError):
			return None
		shutil.move(str(out), target)   # a whole file or none: two processes building at once cannot half-write it
	return target


def _load() -> Optional[ctypes.CDLL]:
	global _lib, _tried
	if _tried:
		return _lib
	with _lock:
		if _tried:
			return _lib
		try:
			if os.environ.get('LEVITY_GOO_NATIVE', '1') != '0' and (path := _build()) is not None:
				lib = ctypes.CDLL(str(path))
				ptr = ctypes.c_void_p
				lib.goo_edt.argtypes = [ptr, ctypes.c_int, ctypes.c_int, ptr, ptr]
				lib.goo_edt.restype = None
				lib.goo_boxblur.argtypes = [ptr, ctypes.c_int, ctypes.c_int, ctypes.c_int]
				lib.goo_boxblur.restype = None
				f32, u16 = ptr, ptr
				lib.goo_dome.argtypes = [ptr, ptr, ctypes.c_size_t, ctypes.c_float, ctypes.c_float]
				lib.goo_dome.restype = None
				lib.goo_normal_index.argtypes = [ptr, ctypes.c_int, ctypes.c_int, ctypes.c_int, ptr]
				lib.goo_normal_index.restype = None
				lib.goo_shade.argtypes = [ptr, ptr, ctypes.c_int, ctypes.c_int, ptr, ptr, ptr, ptr]
				lib.goo_shade.restype = None
				lib.goo_compose.argtypes = [ptr, ptr, ptr, ptr, ptr, ctypes.c_size_t, ctypes.c_float, ptr, ctypes.c_float, ctypes.c_int, ptr, ptr]
				lib.goo_compose.restype = None
				lib.goo_pixmap.argtypes = [ptr, ctypes.c_int, ctypes.c_int, ctypes.c_int, ptr]
				lib.goo_pixmap.restype = None
				lib.goo_conv1d.argtypes = [ptr, ptr, ctypes.c_int, ctypes.c_int, ptr, ctypes.c_int, ctypes.c_int, ctypes.c_int]
				lib.goo_conv1d.restype = None
				_lib = lib
		except Exception:  # noqa: BLE001 - whatever went wrong, the numpy twins do the work
			_lib = None
		_tried = True
	return _lib


def warm() -> None:
	"""Build (the first time) and load the kernels on a background thread, so the first goo does not wait for the compiler."""
	if not _tried:
		threading.Thread(target=_load, name='goo-native-warm', daemon=True).start()


def available() -> bool:
	return _load() is not None


def edt(mask) -> np.ndarray:
	"""scipy's `distance_transform_edt(mask)` as float32: the distance from each True pixel to the nearest False one."""
	lib = _load()
	mask = np.asarray(mask)
	if lib is None or mask.ndim != 2 or mask.all():
		from scipy.ndimage import distance_transform_edt
		return distance_transform_edt(mask).astype(np.float32)
	H, W = mask.shape
	flags = np.ascontiguousarray(mask, dtype=np.uint8) if mask.dtype != np.bool_ else np.ascontiguousarray(mask).view(np.uint8)
	work = np.empty((H, W), np.float32)
	out = np.empty((H, W), np.float32)
	lib.goo_edt(flags.ctypes.data, H, W, work.ctypes.data, out.ctypes.data)
	return out


def boxBlur(a, radius: float) -> np.ndarray:
	"""`raised._blur`: three box passes of half-width `max(1, int(radius))` down the columns and three along the rows."""
	r = max(1, int(radius))
	lib = _load()
	if lib is None:
		from LevityDash.lib.ui.raised import _blurNumpy
		return _blurNumpy(a, radius)
	out = np.ascontiguousarray(a, dtype=np.float32).copy()
	lib.goo_boxblur(out.ctypes.data, out.shape[0], out.shape[1], r)
	return out


def _f32(a) -> np.ndarray:
	return np.ascontiguousarray(a, dtype=np.float32)


def dome(inside, size: float, relief: float) -> np.ndarray:
	"""The dome's height field from each pixel's depth into the blob (`_gooNormals`' first half)."""
	inside = _f32(inside)
	out = np.empty_like(inside)
	_load().goo_dome(inside.ctypes.data, out.ctypes.data, inside.size, size, relief)
	return out


def normalIndex(z, n: int) -> np.ndarray:
	"""Each pixel's normal as an index (iy * n + ix) into an n-by-n table of (nx, ny)."""
	z = _f32(z)
	out = np.empty(z.shape, np.uint16)
	_load().goo_normal_index(z.ctypes.data, z.shape[0], z.shape[1], n, out.ctypes.data)
	return out


def shade(z, rgb, params, tone, light) -> np.ndarray:
	"""`_gooShade` for the whole picture from its height field `z`: params are lx ly lz amount darkAmount gloss shine rim tintMix."""
	z, rgb = _f32(z), _f32(rgb)
	p, t, l = _f32(params), _f32(tone), _f32(light)
	out = np.empty(rgb.shape, np.float32)
	_load().goo_shade(z.ctypes.data, rgb.ctypes.data, z.shape[0], z.shape[1], p.ctypes.data, t.ctypes.data, l.ctypes.data, out.ctypes.data)
	return out


def compose(blob, cast, rgb, table, index, castScale: float, shadowColour, alpha: float, split: bool):
	"""`_gooCompose`: (body, ground or None) as premultiplied float RGBA. `rgb` is H*W*3, or `table` rows picked by `index`."""
	blob = _f32(blob)
	H, W = blob.shape
	body = np.empty((H, W, 4), np.float32)
	ground = np.empty((H, W, 4), np.float32) if split and cast is not None else None
	cast = None if cast is None else _f32(cast)
	rgb = None if rgb is None else _f32(rgb)
	table = None if table is None else _f32(table)
	sc = _f32(shadowColour)
	ptr = lambda a: None if a is None else a.ctypes.data   # noqa: E731
	_load().goo_compose(blob.ctypes.data, ptr(cast), ptr(rgb), ptr(table), ptr(index), blob.size, castScale, sc.ctypes.data, alpha,
	                    1 if split else 0, body.ctypes.data, ptr(ground))
	if split and ground is None:
		ground = np.zeros((H, W, 4), np.float32)
	return body, ground


def pixmap(out, ss: int) -> np.ndarray:
	"""Premultiplied float RGBA, averaged down by `ss` and quantised: an (H/ss, W/ss, 4) uint8 array."""
	out = _f32(out)
	hh, w = out.shape[0] // ss, out.shape[1] // ss
	rgba = np.empty((hh, w, 4), np.uint8)
	_load().goo_pixmap(out.ctypes.data, hh, w, ss, rgba.ctypes.data)
	return rgba


def convolve(a, kernel, axis: int, mode: str = 'reflect') -> np.ndarray:
	"""`scipy.ndimage.convolve1d` of a 2D image with a symmetric kernel along `axis`; `mode` is 'reflect' or 'constant'."""
	lib = _load()
	a = np.asarray(a)
	if lib is None or a.ndim != 2 or mode not in ('reflect', 'constant'):
		from scipy.ndimage import convolve1d
		return convolve1d(a, kernel, axis=axis, mode=mode)
	a, k = _f32(a), _f32(kernel)
	out = np.empty_like(a)
	lib.goo_conv1d(a.ctypes.data, out.ctypes.data, a.shape[0], a.shape[1], k.ctypes.data, (k.size - 1) // 2, axis, 0 if mode == 'reflect' else 1)
	return out


def gaussian(a, sigma: float) -> np.ndarray:
	"""`scipy.ndimage.gaussian_filter(a, sigma)` (the same kernel, out to four sigma) for a 2D image."""
	if _load() is None or np.ndim(a) != 2 or sigma <= 0:
		from scipy.ndimage import gaussian_filter
		return gaussian_filter(a, sigma)
	r = int(4.0 * sigma + 0.5)
	x = np.arange(-r, r + 1, dtype=np.float64)
	k = np.exp(-0.5 * x * x / (sigma * sigma))
	k /= k.sum()
	return convolve(convolve(a, k, 0), k, 1)
