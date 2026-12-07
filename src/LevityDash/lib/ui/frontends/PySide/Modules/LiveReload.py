"""Watches the files a running dashboard is made of and applies a change without a restart.

Opt-in: `[Display] live-reload = true` in `config.toml` (read at start). Three kinds of file:

- the open dashboard (`.levity`), applied by `CentralPanel.liveReload`, which checks it first and goes back to the
  last good version if it does not build;
- what a dashboard is built from, `vars.yaml` and the user's `themes/` and `presets/` folders, which rebuild it;
- `config.toml`, read again (`Config.reloadFromDisk`, parsed before anything changes). A change to a section that
  items read when they are built rebuilds the dashboard; a section only read at start (`RESTART_SECTIONS`) is named
  in the log as needing a restart, and nothing else happens for it.

Editors save by truncating, by writing a temporary file and renaming it over, or both, and QFileSystemWatcher drops a
path when the file it named is replaced. So the parent folders are watched too, every path is added again after each
event, and a burst of events is one check (`DEBOUNCE_MS`). Our own saves (`CentralPanel._save`, `userConfig.save`)
trigger a check that finds the text it already has and does nothing.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer

from LevityDash.lib.config import userConfig
from .. import UILogger

log = UILogger.getChild(__name__)

__all__ = ['LiveReload', 'enabled', 'install', 'RESTART_SECTIONS']

DEBOUNCE_MS = 400

#: Config sections whose values are read once, at start. A change there is reported, not applied.
RESTART_SECTIONS = frozenset({'Backend', 'History', 'Logging', 'QtOptions', 'Debug', 'Plugins', 'Units', 'UnitDefaults', 'UnitProperties'})


def enabled() -> bool:
	try:
		return userConfig.getboolean('Display', 'live-reload', fallback=False)
	except (ValueError, KeyError):
		return False


def _fingerprint(paths) -> dict[str, tuple[int, int]]:
	"""`{file: (mtime_ns, size)}` for every file under the given files and folders."""
	found: dict[str, tuple[int, int]] = {}
	for root in paths:
		root = Path(root)
		files = [root] if root.is_file() else sorted(root.glob('*.yaml')) if root.is_dir() else []
		for file in files:
			try:
				stat = file.stat()
			except OSError:
				continue
			found[str(file)] = (stat.st_mtime_ns, stat.st_size)
	return found


class LiveReload(QObject):
	def __init__(self, dashboard):
		super().__init__()
		self.dashboard = dashboard
		self._watcher = QFileSystemWatcher(self)
		self._timer = QTimer(self)
		self._timer.setSingleShot(True)
		self._timer.setInterval(DEBOUNCE_MS)
		self._timer.timeout.connect(self.check)
		self._watcher.fileChanged.connect(self._schedule)
		self._watcher.directoryChanged.connect(self._schedule)
		self._config = Path(userConfig.path.path)
		self._deps = _fingerprint(self._dependencies())
		self._watchAll()
		log.info(f'live reload is on: {self._describePaths()}')

	# ------------------------------------------------------------------ what is watched

	def _dashboardFile(self) -> Path | None:
		return self.dashboard._path(self.dashboard.filePath)

	def _dependencies(self) -> list[Path]:
		root = Path(userConfig.userPath.path)
		return [root / 'vars.yaml', root / 'themes', root / 'presets']

	def _watched(self) -> set[Path]:
		files = [self._config, *self._dependencies()]
		if (dashboard := self._dashboardFile()) is not None:
			files.append(dashboard)
		paths = set()
		for file in files:
			if file.exists():
				paths.add(file)
			# the folder: a rename over the file, or a file created later, shows up there
			if file.parent.is_dir():
				paths.add(file.parent)
		return paths

	def _describePaths(self) -> str:
		names = sorted({p.name for p in (self._dashboardFile(), self._config) if p is not None})
		return ', '.join(names) + ', vars.yaml, themes/, presets/'

	def _watchAll(self) -> None:
		wanted = {str(p) for p in self._watched()}
		have = set(self._watcher.files()) | set(self._watcher.directories())
		if gone := have - wanted:
			self._watcher.removePaths(sorted(gone))
		if new := wanted - have:
			self._watcher.addPaths(sorted(new))

	# ------------------------------------------------------------------ reacting

	def _schedule(self, *_):
		self._timer.start()

	def check(self) -> None:
		"""Look at everything once. Never raises: a reload problem is a log line, and the board stays as it is."""
		try:
			self._checkAll()
		except Exception:  # noqa: BLE001
			log.exception('live reload check failed')
		finally:
			# a replaced file is a new file to the watcher
			self._watchAll()

	def _checkAll(self) -> None:
		force = False
		fingerprint = _fingerprint(self._dependencies())
		if fingerprint != self._deps:
			self._deps = fingerprint
			log.info('a variable, theme or preset file changed')
			force = True
		changed = self._reloadConfig()
		if changed is not None:
			force = True
		self.dashboard.liveReload(force=force)

	def _reloadConfig(self):
		"""Read `config.toml` again; the sections that changed, or None when nothing did or the file is bad."""
		try:
			changed = userConfig.reloadFromDisk()
		except Exception as error:  # noqa: BLE001 - a TOML typo, a half-written file
			if getattr(self, '_lastConfigError', None) != str(error):
				log.error(f'config.toml was not applied, it does not read ({error}); the running settings stay')
			self._lastConfigError = str(error)
			return None
		self._lastConfigError = None
		if not changed:
			return None
		restart = sorted(s for s in changed if s in RESTART_SECTIONS)
		live = sorted(s for s in changed if s not in RESTART_SECTIONS)
		if restart:
			log.warning(f'config.toml changed in {", ".join(restart)}; that is only read at start, so it needs a restart')
		if not live:
			return None
		log.info(f'config.toml changed in {", ".join(live)}; rebuilding the dashboard')
		return {k: v for k, v in changed.items() if k in live}


def install(dashboard) -> LiveReload | None:
	"""Start watching for `dashboard` (the `CentralPanel`) if `[Display] live-reload` is on. Keeps itself alive on the panel."""
	if not enabled() or getattr(dashboard, '_liveReload', None) is not None:
		return getattr(dashboard, '_liveReload', None)
	dashboard._liveReload = LiveReload(dashboard)
	return dashboard._liveReload
