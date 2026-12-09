"""Optional GPU render tier: Qt Canvas Painter under a transparent `QGraphicsView`.

Selected with `[QtOptions] renderer = canvas` (default `qpainter`). Everything here is imported
lazily so a machine without `PySide6.QtCanvasPainter` (Qt < 6.11), or one that keeps QPainter,
never loads it. Canvas Painter is GPLv3/commercial; keep it an optional import.
"""
from functools import cache

__all__ = ['available', 'wanted', 'cloudsWanted']


@cache
def available() -> bool:
	try:
		import PySide6.QtCanvasPainter  # noqa: F401
	except ImportError:
		return False
	return True


def wanted(name: str) -> bool:
	"""True when the configured renderer is `canvas` and it can be used; warns and says no otherwise."""
	if str(name).strip().lower() != 'canvas':
		return False
	if not available():
		from LevityDash.lib.ui.frontends.PySide import qtLogger
		qtLogger.warning('renderer = canvas needs PySide6 6.11+ (QtCanvasPainter); using QPainter')
		return False
	return True


def cloudDrawWanted() -> bool:
	"""`LEVITY_CLOUD_DRAW` (1/0) or `[Sky] cloud-draw` (default on). Off drops the whole cloud layer widget: a QRhiWidget
	ends an offscreen frame and waits for the GPU on every repaint (67% of lev's main thread, 12-09), clouds drawn or not."""
	import os
	env = os.environ.get('LEVITY_CLOUD_DRAW')
	if env is None:
		try:
			from LevityDash.lib.config import userConfig
			env = userConfig.get('Sky', 'cloud-draw', fallback=None)
		except Exception:  # noqa: BLE001
			env = None
	return env is None or str(env).strip().lower() not in ('0', 'false', 'no', 'off')


def cloudsWanted() -> bool:
	"""`LEVITY_CLOUDS` (1/0) or `[Sky] clouds` in config.toml: the cloud sky layer (`cloudsky.py`) under the view.
	Read before the QApplication exists too (`_prepareRenderer`), since the layer needs QT_WIDGETS_RHI."""
	import os
	env = os.environ.get('LEVITY_CLOUDS')
	if env is None:
		try:
			from LevityDash.lib.config import userConfig
			env = userConfig.get('Sky', 'clouds', fallback=None)
		except Exception:  # noqa: BLE001 - no config yet: off
			env = None
	if env is None or str(env).strip().lower() not in ('1', 'true', 'yes', 'on'):
		return False
	if not cloudDrawWanted():
		return False  # `cloud-draw = false`: no GPU sky widget at all, the plain QPainter sky (stars and CPU glass included)
	if not available():
		from LevityDash.lib.ui.frontends.PySide import qtLogger
		qtLogger.warning('[Sky] clouds needs PySide6 6.11+ (QtCanvasPainter); the sky is drawn without them')
		return False
	return True
