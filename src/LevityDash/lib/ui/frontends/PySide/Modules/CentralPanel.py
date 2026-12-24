import re
from copy import deepcopy
from datetime import datetime
from functools import cached_property
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile
from typing import Any, List

import yaml
from PySide6.QtCore import QRect, Qt, Slot
from PySide6.QtWidgets import QFileDialog, QGraphicsItem, QMessageBox
from time import perf_counter

from LevityDash import LevityDashboard
from LevityDash.lib.config import userConfig
from LevityDash.lib.EasyPath import EasyPathFile
from LevityDash.lib.log import debug
from LevityDash.lib.stateful import StatefulDumper, StateProperty
from LevityDash.lib import livereload, presets
from LevityDash.lib.variables import loadSharedVariables, resolveVariables, retemplate, variableDefinitions
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Menus import CentralPanelContextMenu
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.utils import BusyContext, ActionPool
from unitcorn import Time
from .. import UILogger as guiLog

log = guiLog.getChild(__name__)


class CentralPanel(Panel, tag="dashboard"):
	_keepInFrame = True

	__exclude__ = {'geometry', 'movable', 'resizable', 'locked', 'frozen'}

	__defaults__ = {
		'movable':    False,
		'resizable':  False,
		'locked':     True,
		'fillParent': True,
		'geometry':   {'fillParent': True},
		'margins':    ('0px', '0px', '0px', '0px'),
	}

	def prep_init(self, *args, **kwargs):
		self._set_state_items_ = set()
		self.statefulParent = None

	def __init__(self, parent: 'LevityScene'):
		self._parent = parent
		self._action_pool = ActionPool(self, trace='CentralPanel')
		self.__boundingRect = QRect(-2000, -2000, 6000, 6000)
		self._scene = parent
		super(CentralPanel, self).__init__(None)

		self.setAcceptedMouseButtons(Qt.AllButtons)

		# `--dashboard PATH`: show this file, whatever the config says, and never write the config. Set by
		# `main()` before the app is built; None means the configured dashboard, as before.
		override = getattr(LevityDashboard, 'dashboardOverride', None)
		defaultDashboardPath = Path(override) if override is not None else userConfig.dashboardPath
		try:
			if defaultDashboardPath is not None:
				if not defaultDashboardPath.exists() and override is None:
					# copy the file from _determine_default_dashboard to defaultDashboardPath
					defaultDashboardPath.parent.mkdir(parents=True, exist_ok=True)
					copyfile(str(self._determine_default_dashboard()), str(defaultDashboardPath))
				self.filePath = EasyPathFile(defaultDashboardPath)
			else:
				self.filePath = None
		except FileNotFoundError:
			self._determine_default_dashboard()
			self.filePath = None
		self.loadedFile: Any = None

		self.setFlag(QGraphicsItem.ItemStopsClickFocusPropagation, False)
		self.setFlag(QGraphicsItem.ItemStopsFocusHandling, False)
		self.setFlag(QGraphicsItem.ItemHasNoContents)
		self.resizeHandles.setVisible(False)
		self.resizeHandles.setEnabled(False)
		self.setFlag(self.GraphicsItemFlag.ItemClipsChildrenToShape, False)
		self.setFlag(self.GraphicsItemFlag.ItemClipsToShape, False)
		self.setFlag(self.GraphicsItemFlag.ItemIsFocusable, False)
		self.setFlag(self.GraphicsItemFlag.ItemIsMovable, False)
		self.setFlag(self.GraphicsItemFlag.ItemIsSelectable, False)
		LevityDashboard.CENTRAL_PANEL = self
		LevityDashboard.main_action_pool = self._action_pool

	@Slot()
	def onFileLoaded(self):
		print('FileLoaded')

	def _init_args_(self, *args, **kwargs):
		self._scene.addItem(self)
		super(CentralPanel, self)._init_args_(*args, **kwargs)
		self._parent = self.scene()

	@property
	def parent(self):
		return self.scene()

	@cached_property
	def window(self):
		return self.scene().views()[0]

	@cached_property
	def app(self):
		from PySide6.QtWidgets import QApplication
		return QApplication.instance()

	# def contextMenuEvent(self, event):
	# 	menu = self.contextMenu
	# 	menu.exec_(event.screenPos())

	def mousePresEvent(self, event):
		self.scene().clearSelection()
		super(CentralPanel, self).mousePresEvent(event)

	def itemChange(self, change, value):
		if change == QGraphicsItem.ItemPositionChange:
			return QGraphicsItem.itemChange(self, change, value)
		return super(CentralPanel, self).itemChange(change, value)

	@property
	def childPanels(self):
		return [i for i in self.childItems() if isinstance(i, Panel)]

	@StateProperty(singleVal=True, inheritFrom=Panel.items)
	def items(self) -> list[Panel]:
		...

	_theme: Any = None

	@StateProperty(default=None, allowNone=True, sortOrder=-1)
	def theme(self) -> str | dict | None:
		"""The colour theme: a name, or ``{extends: name, colors: {...}}``. Tokens such as ``$accent`` read from it."""
		return self._theme

	@theme.setter
	def theme(self, value: str | dict | None):
		self._theme = value
		theme.activate(value)

	@theme.decode
	def theme(self, value):
		if value is not None and not isinstance(value, (str, dict)):
			raise ValueError(f'theme is a theme name or a mapping, not {value!r}')
		return value

	def setTheme(self, name: str | None) -> bool:
		"""Make ``name`` the dashboard's theme and write it into the dashboard file as the root ``theme:``. ``None`` or the default theme removes the key.

		Goes through the normal save, so the rest of the file is written as a save writes it. An inline theme keeps its colours and fonts and takes ``name`` as its ``extends``.
		Returns False, with the theme as it was, if the file could not be written.
		"""
		if name == theme.DEFAULT_NAME:
			name = None
		previous = self._theme
		if isinstance(previous, dict) and name is not None:
			value = {**previous, 'extends': name}
		elif isinstance(previous, dict):
			value = {k: v for k, v in previous.items() if k != 'extends'} or None
		else:
			value = name
		if self.filePath is None:
			return False
		path = self._path(self.filePath)
		theme.set_override(None)
		self.theme = value
		if path is None:
			return False
		# A theme change writes the open file, so it follows the same rule as Save: only a file inside
		# `saves/dashboards/` is written. A reference file elsewhere keeps its own theme on disk; the pick
		# is in force for this run, and `ThemeMenu.pick` falls back to a run-only override when we say no.
		if not self.isConfigFile(path):
			log.info(f'theme {name!r} is in force for this run: {path} is outside saves/dashboards, so it was not written')
			return False
		if self._save(path.parent, path.name):
			return True
		self.theme = previous
		return False

	_night: Any = None
	_nightMode = None

	@StateProperty(default=None, allowNone=True, sortOrder=-1)
	def night(self) -> bool | dict | None:
		"""Switch to a night theme and dim after dark: `night: true`, or `{theme: ember, dim: 0.35, sun: [0, -8]}`, or by the clock `{from: '22:00', to: '06:30'}`. `lib/ui/nightmode.py`"""
		return self._night

	@night.setter
	def night(self, value):
		self._night = value
		if self._nightMode is not None:
			self._nightMode.stop()
			self._nightMode.deleteLater()
			self._nightMode = None
		if value:
			from LevityDash.lib.ui import nightmode
			from .NightMode import NightMode
			self._nightMode = NightMode(self, nightmode.decode(value, theme.decode(self._theme)))

	@night.decode
	def night(self, value):
		from LevityDash.lib.ui import nightmode
		nightmode.decode(value)  # raises with the reason for a bad one
		return value

	_density: Any = None

	@StateProperty(default=None, allowNone=True, sortOrder=-1)
	def density(self) -> str | None:
		"""How much room type and spacing get: a name from the theme's `densities:` (`room` for reading across a room, `near` for up close). Unset, the theme's `sizes:` are used as they are. `density.select(name)` at run time wins over this. `lib/ui/density.py`"""
		return self._density

	@density.setter
	def density(self, value: str | None):
		self._density = value

	@density.decode
	def density(self, value):
		if value is not None and not isinstance(value, str):
			raise ValueError(f'density is a name such as room or near, not {value!r}')
		return value

	_sky: bool = True

	@StateProperty(key='sky', default=True, allowNone=False, sortOrder=-1)
	def sky(self) -> bool:
		"""`sky: false` leaves the cloud sky (`[Sky] clouds`) off for this dashboard: the ground is the plain background and the sky service is asked for nothing. For a board whose items cover the whole window (a full-screen map), where the clouds would be drawn for nothing; the default is true."""
		return self._sky

	@sky.setter
	def sky(self, value: bool):
		self._sky = bool(value)
		self.scene().setSkyOff(not self._sky)

	@sky.decode
	def sky(self, value):
		if isinstance(value, str) and value.strip().lower() in ('true', 'false', 'on', 'off', 'yes', 'no'):
			return value.strip().lower() in ('true', 'on', 'yes')
		if not isinstance(value, bool):
			raise ValueError(f'sky is true or false, not {value!r}')
		return value

	_background: Any = None

	@StateProperty(key='background', default=None, allowNone=True, sortOrder=-1)
	def background(self) -> str | dict | list | None:
		"""The ground of the dashboard: a colour, a theme token (`$background`, or a scale such as `$sky` for a gradient), or a gradient written in place. `{gradient: $sky, angle: 160}` sets the direction. `lib/ui/colors/backdrop.py`"""
		return self._background

	@background.setter
	def background(self, value):
		self._background = value
		self.scene().backdropSpec = value

	_vars: Any = None
	_sharedVars: dict | None = None
	_written: Any = None
	_resolved: Any = None
	_usesPresets: bool = False
	_loaded: Any = None

	@StateProperty(key='vars', default=None, allowNone=True, sortOrder=-2)
	def variables(self) -> dict | None:
		"""Named values for the file: `vars: {hot: 90°F}`, used as `$hot`. Applied when the file loads (`lib/variables.py`); a save writes the `$name` uses back where the value is unchanged."""
		return self._vars

	@variables.setter
	def variables(self, value: dict | None):
		self._vars = value

	@cached_property
	def contextMenu(self):
		return CentralPanelContextMenu(self)

	def load(self, *_):
		try:
			path = Path(self._selectFile()[0])
		except IndexError:
			return
		self.filePath = EasyPathFile(path)
		self._load(self.filePath)

	def loadDefault(self):
		if self.filePath is None:
			path = Path(self._selectFile()[0])
			self.filePath = EasyPathFile(path)
		self._load(self.filePath)

	def reload(self):
		path = self._path(self.filePath)
		if path is not None and path.exists():
			self._load(path)
			return
		QMessageBox.warning(self.window, "No Dashboard", "There is currently no loaded dashboard to refresh")

	def loadItem(self):
		from LevityDash.lib.ui.frontends.PySide.Modules import PanelFromFile
		paths = self._selectFile(fileType="Item Files (*.levity *.yaml *.json)", startingDir='panels', multipleFiles=True)
		for p in paths:
			PanelFromFile(self, p)

	def _save(self, path: Path = None, fileName: str = None) -> bool:
		if path is None:
			path = userConfig.userPath.joinpath('saves', 'dashboards')
		if fileName is None:
			fileName = 'default.levity'

		if not path.exists():
			path.mkdir(parents=True)

		from .ErrorTile import ErrorTile
		if any(isinstance(i, ErrorTile) for i in self.scene().items()):
			log.error('Not saved: an item failed to load and a save would delete it from the file. Fix the file and reload.')
			return False

		with NamedTemporaryFile(delete=True, mode="w+", encoding='utf-8') as f:
			try:
				state = self.state
				yaml.dump(state, f, Dumper=StatefulDumper, default_flow_style=False, allow_unicode=True, sort_keys=False)
				if self._vars or self._sharedVars or self._usesPresets:
					self._restoreVariables(f)

				YAMLPreprocessor(f)
				copyfile(f.name, str(path.joinpath(fileName)))
				self._noteSharedSave(path.joinpath(fileName))
				log.info('Saved!')
				return True
			except Exception if not debug else DebugException as e:
				log.info('Failed')
				log.exception(e)
		return False

	def _noteSharedSave(self, path: Path) -> None:
		"""One line when a save lands on a file another live window has open.

		Two processes may Save the same file, and last write wins. The other window keeps showing its own copy
		until it reloads, which is worth a line in the log and nothing more: refusing the save would be worse.
		"""
		try:
			from ..control import otherWindowHasOpen
			if otherWindowHasOpen(path):
				log.warning(f'{path.name} is also open in another LevityDash window; this save wins, and that window keeps its own copy until it reloads')
		except Exception:  # noqa: BLE001 - a log line is never worth failing a save for
			log.debug('the shared-save check failed', exc_info=True)

	def _dumpedLive(self) -> Any:
		"""What a save would write now, read back as data: the same shape as the live tree. None if it cannot be made."""
		try:
			text = yaml.dump(self.state, Dumper=StatefulDumper, default_flow_style=False, allow_unicode=True, sort_keys=False)
			return type(self).__loader__(YAMLPreprocessor(text)).get_data()
		except Exception:
			log.exception('the loaded dashboard could not be dumped; a save compares presets with the file instead')
			return None

	def _restoreVariables(self, f) -> None:
		"""Rewrite the dumped file so `$name` stays where the value is as the file resolved it, and a preset use stays short (`lib/presets.py`).

		The dump is read back with the loader that read the file, so the live tree and the
		resolved one have the same shape. Never raises: on any failure the values stay.
		"""
		try:
			f.seek(0)
			live = type(self).__loader__(YAMLPreprocessor(f.read())).get_data()
			variables = variableDefinitions(self._vars, self._sharedVars)
			# With presets the baseline is what the app wrote right after loading, not the raw file: the two differ by
			# everything the app adds on a dump, and a preset's fields are compared against that.
			baseline = self._loaded if self._usesPresets and self._loaded is not None else self._resolved
			merged = retemplate(live, baseline, self._written, lambda item, written, base: presets.collapse(item, written, base, variables))
			text = yaml.dump(merged, Dumper=StatefulDumper, default_flow_style=False, allow_unicode=True, sort_keys=False)
			f.seek(0)
			f.truncate()
			f.write(text)
		except Exception:
			log.exception('a save could not restore the variable names; it wrote the values')

	def save(self):
		"""Save to the open file, when it lives in the config's `saves/dashboards/`.

		Anything else — a reference dashboard in the repo, a file opened from elsewhere — is Save As,
		pre-filled with the same name under `saves/dashboards/`. The open file is never rewritten in place
		outside the config folder: writing over `docs/design-references/…` from the menu bar is a surprise,
		and writing over `default.levity` when the loaded file is not it is a lost dashboard.
		"""
		path = self._path(self.filePath)
		if path is not None and self.isConfigFile(path):
			if not self._save(path.parent, path.name):
				QMessageBox.warning(self.window, 'Save Failed', f'Could not write {path}.')
			return
		self.saveAs(prefill=path)

	def saveAs(self, prefill: Path | None = None):
		dateString = datetime.now().strftime('dashboard.%Y.%m.%d.levity')
		path = userConfig.userPath.joinpath('saves', 'dashboards')

		path = path.joinpath(prefill.name if prefill is not None else dateString)
		dialog = QFileDialog(self.parentWidget(), 'Save Dashboard As...', str(path))
		dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
		dialog.setNameFilter("Dashboard Files (*.levity)")
		dialog.setViewMode(QFileDialog.ViewMode.Detail)
		if dialog.exec_():
			fileName = Path(dialog.selectedFiles()[0])
			path = fileName.parent
			fileName = dialog.selectedFiles()[0].split('/')[-1]
			self._save(path, fileName)

	@staticmethod
	def _path(filePath) -> Path | None:
		"""The file a `filePath` (a `Path`, an `EasyPathFile`, or None) names, as an absolute path."""
		if filePath is None:
			return None
		return Path(filePath.path if isinstance(filePath, EasyPathFile) else filePath).absolute()

	@staticmethod
	def isConfigFile(path: Path) -> bool:
		"""Whether `path` is a dashboard in the config's own `saves/dashboards/` folder — the files Save may write in place."""
		try:
			return Path(path).absolute().is_relative_to(userConfig.userPath['saves']['dashboards'].path.absolute())
		except (OSError, KeyError):
			return False

	def _determine_default_dashboard(self):
		plugins = LevityDashboard.plugins
		base = LevityDashboard.resources / 'example-config' / 'templates' / 'dashboards'
		if (wf := plugins.get('WeatherFlow', None)) is not None and wf.enabled:
			if (govee := plugins.get('Govee', None)) is not None and govee.enabled:
				return base / 'WeatherFlow-Govee.levity'
			return base / 'WeatherFlow.levity'
		if (om := plugins.get('OpenMeteo', None)) is not None and om.enabled:
			return base / 'OpenMeteo.levity'
		return base / 'Empty.levity'

	@staticmethod
	def _themeSizes(state) -> dict:
		"""The variables a theme gives a dashboard: its size tokens (with the chosen density laid over them) and its card styles (`$card`).

		A theme that cannot be read gives none; the load reports it when it activates the theme.
		"""
		try:
			from LevityDash.lib.ui import density
			spec = state.get('theme') if isinstance(state, dict) else None
			chosen = theme.forced() or theme.decode(spec)
			name = density.choose(state.get('density') if isinstance(state, dict) else None, userConfig.get('Display', 'density', fallback=None))
			return {**chosen.cards(), **density.sizes(chosen, name)}
		except Exception:
			return {}

	def setDensity(self, name: str | None):
		"""Choose a density for now and build the dashboard again from its file (sizes are read once, as a theme's tokens are)."""
		from LevityDash.lib.ui import density
		if density.select(name):
			self.clear()
			self.reload()

	def _parse(self, text: str) -> dict:
		"""Everything a load reads from the text of a dashboard, without touching the scene or `self`.

		Raises `yaml.YAMLError` for a file that does not parse. A live reload runs this first, so a typo never
		reaches the board; `_load` uses the same product, so the check and the load cannot disagree.
		"""
		loader = type(self).__loader__(YAMLPreprocessor(text))
		state = loader.get_data()
		if state is None:
			raise yaml.YAMLError("Failed to load dashboard")
		written = deepcopy(state)
		state = presets.expand(state)
		usesPresets = state != written
		from LevityDash.lib import locationtext
		sharedVars = {'location': locationtext.describe(), **self._themeSizes(state), **loadSharedVariables(userConfig.userPath)}
		state = resolveVariables(state, sharedVars)
		return {'state': state, 'written': written, 'usesPresets': usesPresets, 'sharedVars': sharedVars, 'resolved': deepcopy(state)}

	def _load(self, path: Path | EasyPathFile | None = None, interactive: bool = True, text: str | None = None):
		"""`_loadNow` with a flag that says the scene is being built (the screenshot port answers 'not ready' meanwhile)."""
		self.__dict__['loadingDepth'] = self.__dict__.get('loadingDepth', 0) + 1
		try:
			return self._loadNow(path, interactive, text)
		finally:
			self.__dict__['loadingDepth'] -= 1

	def _loadNow(self, path: Path | EasyPathFile | None = None, interactive: bool = True, text: str | None = None):
		"""Load a dashboard file.

		`interactive=False` is for a caller that has no user in front of it (the control socket): a missing
		file raises instead of opening a modal box that nothing would ever close.
		`text` loads that text as if it were the file's (the last good checkpoint, or text a live reload has
		already read and checked).
		"""
		if isinstance(path, EasyPathFile):
			path = path.path
		if path is None:
			self._determine_default_dashboard()
			path = userConfig.userPath.path.joinpath('saves', 'dashboards', 'default.levity')
		path = Path(path)
		if not path.exists():
			message = f"Dashboard file not found: {path}"
			log.error(message)
			if not interactive:
				raise FileNotFoundError(message)
			QMessageBox.critical(self.window, "Error", message)
			return
		name = path.name
		from LevityDash.lib.ui.colors import wallpaper
		wallpaper.searchFolders[:] = [path.parent, userConfig.userPath.path / 'images']
		self.scene().view.parentWidget().setWindowTitle(f"Levity Dashboard - {name}")
		log.debug(f"Loading dashboard from {str(path)}")

		self._loadFailed = False
		fromCheckpoint = False
		try:
			try:
				if text is None:
					text = path.read_text(encoding='utf-8')
				parsed = self._parse(text)
			except yaml.YAMLError as error:
				# A file that will not parse never replaces a board that is up. With nothing built yet (start-up)
				# the last file that did build is shown instead, and the log says so.
				checkpoint = None if self.childPanels else self._checkpoints().load(path)
				if checkpoint is None:
					raise
				log.error(f"{path.name} does not parse ({error}); showing the last good copy of it instead")
				text, fromCheckpoint = checkpoint.text, True
				parsed = self._parse(text)
			# Kept so a save can write the `$name` text back (see `_save`).
			self._vars = None
			self._written = parsed['written']
			state = parsed['state']
			self._usesPresets = parsed['usesPresets']
			self._sharedVars = parsed['sharedVars']
			# Loading consumes the dicts it is given, so the save keeps its own copies.
			self._resolved = parsed['resolved']
		except yaml.YAMLError as error:
			log.exception(f"Error loading dashboard: {path}\n{error}")
			if interactive:
				QMessageBox.critical(self.window, "Error", f"Error loading dashboard: {path}\n{error}")
			raise error
		self._loadedText = text
		self._loadedFromCheckpoint = fromCheckpoint

		if self.filePath is None or self.loadedFile != path:
			self.filePath = EasyPathFile(path)
			self.clear()
			self.loadedFile = EasyPathFile(path)
		start = perf_counter()
		self.scene().view.status = 'Loading'
		# The theme has to be live before the first item decodes a `$token`.
		self._theme = None
		self._background = None
		self._sky = True
		self.scene().setSkyOff(False)
		self.scene().backdropSpec = None
		try:
			theme.activate(state.get('theme') if isinstance(state, dict) else None)
		except theme.ThemeError as error:
			log.error(f'{error}. Using the default theme.')
			theme.activate(None)
		try:
			self.state = state
		except Exception as error:
			# A single item raising anywhere below here unwinds the whole load,
			# so the dashboard stops at whatever was built first. Left unreported
			# that looks like a layout bug rather than a crash - the reason the
			# 'just a big moon' symptom went undiagnosed for two months. The
			# notice has to match the size of the consequence.
			built = len(self.childPanels)
			# The root is a list in many dashboards and a mapping in others.
			expected = len(state.get('items', ()) if isinstance(state, dict) else state or ())
			log.critical(
				f"DASHBOARD LOAD FAILED: {path.name} is only partly built - "
				f"{built} of {expected} top-level item(s) made it onto the scene, and "
				f"the rest of the file was never read. The dashboard on screen is incomplete. "
				f"Cause below.",
				exc_info=error,
			)
			self._loadFailed = True
			self.scene().view.status = 'Load Failed'
			self.scene().view.loadingFinished.emit()
			if debug:
				raise
			return
		self._loaded = self._dumpedLive() if self._usesPresets else None
		self.scene().clearSelection()
		self.scene().view.status = 'Ready'
		self.scene().view.loadingFinished.emit()
		self._registerWithPrimary()
		log.debug(f'Loading Time: {Time.Second(perf_counter() - start):.2f}')
		if not fromCheckpoint and not self._errorTiles():
			self._rememberGood(path, text)

	# ------------------------------------------------------------ live reload

	_loadFailed = False
	_loadedText: str | None = None
	_loadedFromCheckpoint = False

	@staticmethod
	def _checkpoints() -> livereload.CheckpointStore:
		return livereload.CheckpointStore(LevityDashboard.paths.cache / 'compiled')

	def _errorTiles(self) -> int:
		from .ErrorTile import ErrorTile
		return sum(isinstance(i, ErrorTile) for i in self.scene().items())

	def _rememberGood(self, path: Path, text: str) -> None:
		"""Keep the text of a file that built cleanly, with its table of items, as the fallback for the next failure."""
		try:
			self._checkpoints().save(path, text, self._written)
		except Exception:  # noqa: BLE001 - a missing fallback is never worth a failed load
			log.debug('could not write the dashboard checkpoint', exc_info=True)

	def liveReload(self, force: bool = False) -> livereload.Change | None:
		"""Apply the dashboard file as it is now, but only if it is a change and only if it holds up.

		The text is read once it has stopped changing and parsed before the board is touched. If the build then
		leaves failures that were not there before (a failed load, a new error tile), the last good text is built
		again and the log says what was wrong. `force` applies even when the text is the one on screen (something it
		is built from changed). Returns what changed in the item table, or None when nothing was
		applied (unchanged, unreadable, rejected, or rolled back).
		"""
		path = self._path(self.filePath)
		if path is None:
			return None
		try:
			text = livereload.readStable(path)
		except livereload.ReloadError as error:
			log.error(f'Live reload skipped: {error}')
			return None
		if text is None or (text == self._loadedText and not force):
			return None
		try:
			parsed = self._parse(text)
		except Exception as error:  # noqa: BLE001 - whatever is wrong with the file, the board stays as it is
			log.error(f'Live reload rejected: {path.name} does not parse ({_firstLine(error)}); the board keeps showing the last good version')
			self._loadedText = text  # said once per save, not once per check
			return None
		before = livereload.index(self._written) if self._written is not None else []
		tilesBefore = self._errorTiles()
		previous = self._loadedText
		try:
			self._load(path, interactive=False, text=text)
		except Exception:  # noqa: BLE001
			log.exception('Live reload raised while building')
			self._loadFailed = True
		if self._loadFailed or self._errorTiles() > tilesBefore:
			good = previous if previous is not None else getattr(self._checkpoints().load(path), 'text', None)
			problem = 'the build failed' if self._loadFailed else f'{self._errorTiles() - tilesBefore} item(s) failed to build'
			if good is None:
				log.error(f'Live reload: {problem} and there is no earlier version to go back to')
				return None
			log.error(f'Live reload rolled back: {problem}. Fix {path.name}; the board is back on the last good version')
			self.clear()
			try:
				self._load(path, interactive=False, text=good)
			except Exception:  # noqa: BLE001
				log.exception('Live reload could not rebuild the last good version')
			self._loadedText = text  # the bad text is known and not tried again until it changes
			return None
		change = livereload.diff(before, livereload.index(self._written))
		log.info(f'Live reload: {path.name}, {livereload.describe(change)}')
		return change

	def _registerWithPrimary(self) -> None:
		"""A `--new-instance` window keeps the first instance's `status` true about what this one shows.

		Nothing to do in a normal launch: the primary's own window is the first entry of its own `status`. The
		info dict is built here, on the GUI thread, because it reads the window's title and screen.
		"""
		from ..control import announceSecondaryInBackground, socketId, windowInfo
		if not (id := socketId()):
			return
		announceSecondaryInBackground(windowInfo(self, id))

	def setDefault(self):
		userConfig.dashboardPath = self.loadedFile

	def loadFile(self, path: Path = None):
		path = path or self._selectFile()
		if path:
			if isinstance(path, (list, tuple)):
				path = path[0]
			self._load(path)

	def loadTemplate(self, templatePath: Path, filePath: Path = None):
		if filePath is None:
			dialog = QFileDialog(None, 'Save Template Dashboard As...', str(userConfig.userPath.joinpath('saves', 'dashboards', templatePath.name)))
			dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
			dialog.setNameFilter("Dashboard Files (*.levity)")
			dialog.setViewMode(QFileDialog.ViewMode.Detail)
			if dialog.exec_():
				try:
					filePath = Path(dialog.selectedFiles()[0])
				except IndexError:
					return

		# copy the file from the template's folder to the saves folder
		copyfile(str(templatePath.absolute()), str(filePath.absolute()))
		self._load(filePath)

	def _selectFile(self, fileType: str = "Dashboard Files (*.levity *.yaml)", startingDir: str = 'dashboards', multipleFiles: bool = False):
		path = userConfig.userPath.joinpath('saves', startingDir)
		dialog = QFileDialog(self.parentWidget(), 'Save Dashboard As...', str(path))
		dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
		dialog.setNameFilter(fileType)
		dialog.setViewMode(QFileDialog.ViewMode.Detail)
		dialog.setFileMode(QFileDialog.FileMode.ExistingFiles if multipleFiles else QFileDialog.FileMode.ExistingFile)
		if dialog.exec_():
			filePaths = [Path(p) for p in dialog.selectedFiles()]
			return filePaths
		return []

	@classmethod
	def representer(cls, dumper, data):
		return dumper.represent_list(data.state)

	@property
	def hierarchy(self) -> List['Panel']:
		return [self]

	def boundingRect(self):
		return self.__boundingRect

colorPreprocessIn = r"(?<=color\:)\s*?#*?(?P<color>[A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})", " \\g<color>"

colorPreprocessOut = r"(?<=color\:)\s*?#?(?P<color>[A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})", " #\\g<color>"


def YAMLPreprocessor(data):
	if not isinstance(data, str):
		file = data
		data.seek(0)
		data = file.read()
		file.flush()
		data = re.sub(*colorPreprocessOut, data, 0, re.MULTILINE)
		file.seek(0)
		file.write(data)
		file.truncate()
	else:
		data = re.sub(*colorPreprocessIn, data, 0, re.MULTILINE)
		return data


def _firstLine(error: BaseException) -> str:
	return (str(error).strip().splitlines() or [type(error).__name__])[0]


class DebugException(RuntimeError):
	pass
