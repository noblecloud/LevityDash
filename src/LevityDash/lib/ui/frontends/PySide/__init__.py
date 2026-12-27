from PySide6.QtWidgets import QApplication

from ... import UILogger

qtLogger = UILogger.getChild('Qt')


def isNewInstance() -> bool:
	"""Whether this process was started with `--new-instance` (a second window, not the first one)."""
	return bool(getattr(getattr(LevityDashboard, 'parsed_args', None), 'new_instance', False))


def screenshotPort(port: int, newInstance: bool, index: int | None = None) -> int:
	"""The port the debug screenshot server may use.

	A second instance gets none, unless it is window `index` (counting from 0) of a workspace: that one takes
	`port + index`, a port anyone can work out, and the first window's server forwards `?window=` to it.
	"""
	if not newInstance:
		return port
	return port + index if port and index else 0


def plainIcon(path: str) -> 'QIcon':
	"""The icon file at `path` as plain pixels with no colour profile.

	macOS makes the Dock icon from it, and building that image with a file's own profile has crashed the process (SIGTRAP in
	QImage::toCGImage, 12-24).
	"""
	from PySide6.QtGui import QColorSpace, QIcon, QImage, QPixmap
	source, icon = QIcon(path), QIcon()
	for size in source.availableSizes():
		image = source.pixmap(size, 1.0).toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
		image.setColorSpace(QColorSpace())
		icon.addPixmap(QPixmap.fromImage(image))
	return icon


class LevityDashApp(QApplication):

	main_window: 'LevityMainWindow'

	def init_app(self):
		from LevityDash.lib.utils.shared import preventAppNap
		preventAppNap()
		self.setQuitOnLastWindowClosed(True)
		# One theme per process, decided before the first dashboard decodes a `$token`: a workspace's `theme:`,
		# else the first window's dashboard theme, which every other window then follows.
		from . import workspace
		workspace.applyTheme()
		self.main_window = LevityMainWindow()
		if not self.property('ownIcon'):  # Studio has one
			QApplication.setWindowIcon(plainIcon((LevityDashboard.resources / 'ui-elements' / 'icon.icns').as_posix()))
		QApplication.setApplicationName('LevityDashboard')
		QApplication.setApplicationDisplayName('LevityDash')
		QApplication.setApplicationVersion(LevityDashboard.__version__)
		QApplication.setOrganizationName('LevityDash')
		QApplication.setOrganizationDomain('LevityDash.app')
		# First of all: nothing paints from the moment the quit starts. `plugins.stop` waits on threads and can pump events; the paint that
		# was queued meanwhile reached items the interpreter was already freeing (the crash of 12-24 18:07, QGraphicsView::paintEvent).
		from . import itemLifetime
		connectSignal(self.aboutToQuit, itemLifetime.beginQuit)
		self.lastWindowClosed.connect(itemLifetime.beginQuit)
		connectSignal(self.aboutToQuit, LevityDashboard.plugins.stop)
		# Last, once the plugins have stopped writing to them: stop the view
		# painting while the view still exists. The items are Python objects,
		# freed by refcount in whatever order the interpreter reaches them; a
		# paint delivered into that window is the SIGSEGV at shutdown.
		connectSignal(self.aboutToQuit, self._detachView)
		connectSignal(self.aboutToQuit, self._finishWorkspace)
		# `close` over the control socket closes this window, deferred past the reply the client is owed.
		from PySide6.QtCore import QTimer
		from .control import setCloseWindow, setFocusWindow

		setCloseWindow(lambda: QTimer.singleShot(0, self.main_window.close))
		setFocusWindow(lambda: QTimer.singleShot(0, self._bringForward))
		from LevityDash.lib.config import userConfig
		if userConfig.getOrSet('QtOptions', 'keepAwake', False, userConfig.getboolean):
			from LevityDash.lib.utils.keepawake import startKeepAwake, stopKeepAwake
			if startKeepAwake():
				connectSignal(self.aboutToQuit, stopKeepAwake)

	def start(self):
		self.init_app()
		QTimer.singleShot(10, LevityDashboard.load_dashboard)

		keyboardModifiers = self.queryKeyboardModifiers()
		from LevityDash.lib.plugins.dispatcher import backend_mode
		if backend_mode() == 'remote':
			# remote-is-attach-only: data comes from the standalone backend's
			# wire connection; local plugins stay loaded but never started
			qtLogger.info('mode=remote: local plugins are not started; data comes from the backend connection')
		elif LevityDashboard.plugin_config['Options'].getboolean('enabled'):
			if keyboardModifiers & Qt.AltModifier:
				print('Alt is pressed, plugin auto start disabled')
				return
			connectSignal(self.main_window.view.loadingFinished, self.start_plugins)

		self.main_window.show()
		self._startScreenshotServer()
		self._startControlServer()
		return self.exec_()

	def _detachView(self):
		"""Stop the view painting before the app goes.

		Qt paints what the view holds; the interpreter frees the items behind
		it in an order Qt never chose. A paint delivered into that window is the
		SIGSEGV at shutdown, so the view is detached from the scene while the
		view itself is still intact. Nothing is deleted here - the view never
		owned the scene.
		"""
		from . import itemLifetime
		itemLifetime.detachView(getattr(self.main_window, 'view', None))

	def _finishWorkspace(self):
		"""On quit: write this window's geometry back, and, as the primary, ask the windows it started to close.

		The children are asked *first*: each writes its own entry on the way out, so the file's last write has
		every window in it. A window that will not close within 3 s is left running and named in the log.
		"""
		from . import control, workspace

		if control.socketId() is None:
			# Only the process that spawned the children closes them; a child has none.
			workspace.closeChildren()
		try:
			workspace.saveFromWindow(self.main_window)
		except Exception as e:  # noqa: BLE001 - a write-back that fails must never hold up quitting
			qtLogger.warning(f'workspace geometry not written back: {e}')

	def _bringForward(self):
		"""Un-minimise, raise and activate the window: what `focus` does."""
		window = self.main_window
		board = getattr(window, 'quickBoard', None)
		if board is not None and not board.fellBack:
			board.quick.raise_()   # the Quick window is the one on screen; the board's own window is hidden
			board.quick.requestActivate()
			return
		if window.isMinimized():
			window.showNormal()
		window.raise_()
		window.activateWindow()

	def _startControlServer(self):
		"""Own the local socket that lets `levitydash --dashboard PATH` show a file in this window.

		Not owning it is not fatal: a socket left behind by a crashed instance is removed before listening,
		and a machine where `/tmp` is not writable simply has no handoff.
		"""
		from LevityDash.lib.utils.shared import connectSignal
		from .control import socketPath
		from .control_server import ControlServer
		self._controlServer = ControlServer(self)
		if not self._controlServer.listen():
			qtLogger.warning(f'dashboard handoff is off: could not listen on {socketPath()}')
			self._controlServer = None
			return
		connectSignal(self.aboutToQuit, self._controlServer.close)
		qtLogger.info(f'dashboard handoff listening on {socketPath()}')

	def _startScreenshotServer(self):
		from LevityDash.lib.config import userConfig
		try:
			port = int(userConfig.getOrSet('Debug', 'screenshot-port', 0, userConfig.getint))
			newInstance = isNewInstance()
			from . import workspace
			index = workspace.windowIndex()
			base = port
			if port and newInstance and not index:
				qtLogger.warning(f'screenshots: not started in a second instance - port {port} stays the first window\'s')
			port = screenshotPort(port, newInstance, index)
			if port:
				from .screenshot import start
				active = workspace.active()
				ids = [window.id for window in active.windows] if active is not None else []
				self._screenshotServer = start(self.main_window, port, base=base, index=index or 0, ids=ids)
				qtLogger.warning(f'screenshots: http://127.0.0.1:{port}/screenshot')
		except Exception as e:  # noqa: BLE001 - a debug aid must never stop the display
			qtLogger.error(f'screenshot server not started: {e}')

	def start_plugins(self):
		self.main_window.view.loadingFinished.disconnect(self.start_plugins)
		QTimer.singleShot(10, LevityDashboard.plugins.start)
		# The backend does this for mode=remote; here the plugins run in this process
		from LevityDash.lib.config import userConfig
		from LevityDash.lib.plugins.patrol import Patrol, policyFromConfig
		self.patrol = Patrol(LevityDashboard.plugins, policyFromConfig(userConfig, qtLogger), qtLogger)


def _prepareRenderer():
	"""Canvas Painter draws through QRhi, which a widget only gets when QT_WIDGETS_RHI is set before the
	QApplication exists (on macOS the layer is otherwise blank white and logs `QRhiWidget: No QRhi`)."""
	import os
	name = os.environ.get('LEVITY_RENDERER')
	if name is None:
		try:
			from LevityDash.lib.config import userConfig
			name = userConfig.get('QtOptions', 'renderer', fallback='qpainter')
		except Exception:  # noqa: BLE001 - a config problem shows up later, where it is reported properly
			name = 'qpainter'
	clouds = os.environ.get('LEVITY_CLOUDS')
	if clouds is None:
		try:
			from LevityDash.lib.config import userConfig
			clouds = userConfig.get('Sky', 'clouds', fallback=None)
		except Exception:  # noqa: BLE001
			clouds = None
	try:
		from LevityDash.lib.ui.frontends.PySide.canvas import cloudDrawWanted
		from LevityDash.lib.ui.frontends.PySide.canvas import skyDriverWanted
		if not cloudDrawWanted() or skyDriverWanted():
			clouds = None  # no cloud widget (cloud-draw off, or the widget-free sky): no QRhi needed for it
	except Exception:  # noqa: BLE001
		pass
	if str(name).strip().lower() == 'canvas' or str(clouds).strip().lower() in ('1', 'true', 'yes', 'on'):
		os.environ.setdefault('QT_WIDGETS_RHI', '1')


_prepareRenderer()
LevityDashAppInstance = LevityDashApp()


from LevityDash import LevityDashboard
LevityDashboard.app = LevityDashAppInstance
LevityDashboard.main_thread = LevityDashAppInstance.thread()

from . import utils
from .app import *
from . import Modules

__all__ = ['Modules', 'LevityMainWindow']
