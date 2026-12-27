"""Compiled kernels for the goo text effect, with a numpy/scipy twin for each.

The C is in `lib/native/kernels.c`, built and loaded by `lib/native` (one shared library, ctypes, which drops the GIL
during a call); this module declares the goo kernels and wraps them. Where there is no compiler `edt`, `boxBlur` and
friends run the numpy and scipy way. `LEVITY_GOO_NATIVE=0` forces the twins here, `LEVITY_NATIVE=0` everywhere."""
from __future__ import annotations

import ctypes
import os
import threading
from typing import Optional

import numpy as np

from LevityDash.lib import native as _shared

__all__ = ['available', 'edt', 'boxBlur', 'dome', 'normalIndex', 'shade', 'compose', 'pixmap', 'convolve', 'gaussian']

_lock = threading.Lock()
_lib: Optional[ctypes.CDLL] = None
_tried = False


def _load() -> Optional[ctypes.CDLL]:
	global _lib, _tried
	if _tried:
		return _lib
	with _lock:
		if _tried:
			return _lib
		try:
			if os.environ.get('LEVITY_GOO_NATIVE', '1') != '0' and (lib := _shared.wait()) is not None:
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
	"""Start building the shared kernels in the background, so the first goo does not wait for the compiler."""
	_shared.warm()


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
	# the C reads `blob.size` entries of every input and trusts the caller: a short array is a read past its end (a segfault, or worse,
	# on lev), so every input is checked here and a bad one is an error the caller can see
	if (cast is not None and np.size(cast) != blob.size) or (rgb is not None and np.size(rgb) != 3 * blob.size) or (rgb is None and table is None):
		raise ValueError(f'goo compose: inputs do not match the {H}x{W} blob')
	if table is not None:
		if index is None or np.size(index) != blob.size or np.asarray(index).dtype != np.uint16:
			raise ValueError('goo compose: the index must be uint16 and as big as the blob')
		table = _f32(table)
		if table.ndim != 2 or table.shape[1] != 3 or int(np.max(index, initial=0)) >= table.shape[0]:
			raise ValueError('goo compose: the index points past the table')
		index = np.ascontiguousarray(index)
	body = np.empty((H, W, 4), np.float32)
	ground = np.empty((H, W, 4), np.float32) if split and cast is not None else None
	cast = None if cast is None else _f32(cast)
	rgb = None if rgb is None else _f32(rgb)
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
