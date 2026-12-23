"""macOS bits of the Quick glass layer, with no Qt or LevityDash imports so a devtool can load it alone."""
import sys


def hideMenuBarAndDock() -> bool:
	"""Hide the macOS menu bar and Dock for this app (`NSApp.presentationOptions`, no permission needed), so a frameless window
	covering the screen really covers it. Returns whether it was set; does nothing elsewhere."""
	if sys.platform != 'darwin':
		return False
	try:
		import ctypes
		import ctypes.util
		objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library('objc'))
		objc.objc_getClass.restype = ctypes.c_void_p
		objc.objc_getClass.argtypes = [ctypes.c_char_p]
		objc.sel_registerName.restype = ctypes.c_void_p
		objc.sel_registerName.argtypes = [ctypes.c_char_p]
		send = objc.objc_msgSend
		send.restype = ctypes.c_void_p
		send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
		app = send(objc.objc_getClass(b'NSApplication'), objc.sel_registerName(b'sharedApplication'))
		set_ = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)(('objc_msgSend', objc))
		set_(app, objc.sel_registerName(b'setPresentationOptions:'), (1 << 1) | (1 << 3))  # hide Dock | hide menu bar
		return True
	except Exception:  # noqa: BLE001 - cosmetic: the bar and Dock stay
		return False
