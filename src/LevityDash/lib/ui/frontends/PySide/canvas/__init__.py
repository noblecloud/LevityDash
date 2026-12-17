"""Optional GPU render tier: Qt Canvas Painter under a transparent `QGraphicsView`.

Selected with `[QtOptions] renderer = canvas` (default `qpainter`). Everything here is imported
lazily so a machine without `PySide6.QtCanvasPainter` (Qt < 6.11), or one that keeps QPainter,
never loads it. Canvas Painter is GPLv3/commercial; keep it an optional import.
"""
from functools import cache

__all__ = ['available', 'wanted', 'cloudsWanted', 'skyDriverWanted', 'cloudGpuWanted']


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


def _cloudsFlag() -> bool:
	"""`LEVITY_CLOUDS` (1/0) or `[Sky] clouds` in config.toml, read before the QApplication exists too."""
	import os
	env = os.environ.get('LEVITY_CLOUDS')
	if env is None:
		try:
			from LevityDash.lib.config import userConfig
			env = userConfig.get('Sky', 'clouds', fallback=None)
		except Exception:  # noqa: BLE001 - no config yet: off
			env = None
	return env is not None and str(env).strip().lower() in ('1', 'true', 'yes', 'on')


def cloudGpuWanted() -> bool:
	"""`LEVITY_CLOUD_GPU` (1/0) or `[Sky] cloud-gpu`: the clouds drawn in the own GL context (`cloudgpu.py`)."""
	import os
	env = os.environ.get('LEVITY_CLOUD_GPU')
	if env is None:
		try:
			from LevityDash.lib.config import userConfig
			env = userConfig.get('Sky', 'cloud-gpu', fallback=None)
		except Exception:  # noqa: BLE001
			env = None
	return env is not None and str(env).strip().lower() in ('1', 'true', 'yes', 'on')


def skyDriverWanted() -> bool:
	"""The widget-free sky (`skydriver.py`): `[Sky] clouds` with `cloud-gpu` (and `cloud-draw`) on, on the plain QPainter
	renderer. No QCanvasPainterWidget, no QT_WIDGETS_RHI, so it needs no Qt 6.11; whether the GL context exists is found out
	at the first frame, and a failure there leaves the plain ground sky."""
	import os
	if not (_cloudsFlag() and cloudGpuWanted() and cloudDrawWanted()):
		return False
	name = os.environ.get('LEVITY_RENDERER')
	if name is None:
		try:
			from LevityDash.lib.config import userConfig
			name = userConfig.get('QtOptions', 'renderer', fallback='qpainter')
		except Exception:  # noqa: BLE001
			name = 'qpainter'
	return str(name).strip().lower() not in ('canvas', 'skia')


def cloudsWanted() -> bool:
	"""`LEVITY_CLOUDS` (1/0) or `[Sky] clouds` in config.toml: the cloud sky layer (`cloudsky.py`) under the view.
	Read before the QApplication exists too (`_prepareRenderer`), since the layer needs QT_WIDGETS_RHI. False when the
	widget-free sky is wanted instead (`skyDriverWanted`)."""
	if not _cloudsFlag():
		return False
	if not cloudDrawWanted():
		return False  # `cloud-draw = false`: no GPU sky widget at all, the plain QPainter sky (stars and CPU glass included)
	if skyDriverWanted():
		return False  # `cloud-gpu`: the sky is the scene's background, drawn from the own GL context (`skydriver.py`)
	if not available():
		from LevityDash.lib.ui.frontends.PySide import qtLogger
		qtLogger.warning('[Sky] clouds needs PySide6 6.11+ (QtCanvasPainter); the sky is drawn without them')
		return False
	return True
