"""Keep a test window from taking the front (dev only).

`LEVITY_NO_FRONT=1`: on macOS the process becomes an accessory app (no Dock icon, no menu bar, never made the active application by
showing a window) and its windows are shown without activation, below other windows and without accepting focus, so the live board on
the same screen keeps its place. Set by `conformance.py` and `compare_live.py`; the Quick board reads the same variable.
"""
from __future__ import annotations

import os
import sys

__all__ = ['enabled', 'accessory', 'quiet']


def enabled() -> bool:
	return os.environ.get('LEVITY_NO_FRONT', '').lower() not in ('', '0', 'false', 'no')


def accessory() -> bool:
	"""macOS: `NSApp setActivationPolicy: Accessory`. Returns whether it was set."""
	if sys.platform != 'darwin':
		return False
	try:
		import ctypes
		import ctypes.util
		objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library('objc'))
		ctypes.cdll.LoadLibrary(ctypes.util.find_library('AppKit'))
		objc.objc_getClass.restype = ctypes.c_void_p
		objc.sel_registerName.restype = ctypes.c_void_p
		send = objc.objc_msgSend
		send.restype = ctypes.c_void_p
		send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
		app = send(objc.objc_getClass(b'NSApplication'), objc.sel_registerName(b'sharedApplication'))
		send.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long]
		send.restype = ctypes.c_bool
		return bool(send(app, objc.sel_registerName(b'setActivationPolicy:'), 1))
	except Exception:  # noqa: BLE001
		return False


def quiet(window) -> None:
	"""Flags and attributes for a widget or QWindow that must never be raised or focused. Call before it is shown."""
	from PySide6.QtCore import Qt
	flags = Qt.WindowType.WindowStaysOnBottomHint | Qt.WindowType.WindowDoesNotAcceptFocus
	if hasattr(window, 'setAttribute'):
		window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
		window.setWindowFlags(window.windowFlags() | flags)
	else:
		window.setFlags(window.flags() | flags)
