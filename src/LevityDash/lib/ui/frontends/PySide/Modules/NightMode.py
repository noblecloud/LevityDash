"""Runs night mode for a dashboard (``lib/ui/nightmode.py``): reads the sun or the clock, dims the scene, switches the theme."""
import time
from typing import Any, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from LevityDash.lib.ui import UILogger, nightmode
from LevityDash.lib.ui.colors import theme

log = UILogger.getChild('NightMode')

__all__ = ('NightMode',)

#: How often the clock and the dim are looked at, in milliseconds. The sun's reading comes in on its own.
INTERVAL = 30_000


class NightMode(QObject):
	"""One per dashboard. ``dashboard`` is the ``CentralPanel``: it is asked to rebuild itself when the theme changes."""

	reading = Signal(object)

	def __init__(self, dashboard: Any, spec: nightmode.NightSpec):
		super().__init__()
		self.dashboard = dashboard
		self.spec = spec
		self.elevation: Optional[float] = None
		self.level = 0.0
		# A reload keeps the night theme the last run set: carry on from it.
		self.state = nightmode.Hysteresis(theme.forced() is not None and theme.override() is None)
		self._binding = None
		self.reading.connect(self._read)
		if spec.bySun:
			self._bind()
		self.timer = QTimer(self)
		self.timer.setInterval(INTERVAL)
		self.timer.timeout.connect(self.update)
		self.timer.start()
		QTimer.singleShot(0, self.update)

	def _bind(self):
		from LevityDash.lib.stateful import Binding
		from LevityDash.lib.valuesource import openValueSource
		if (source := openValueSource(nightmode.SUN_KEY, 'night mode', 'night mode stays off until the sun is known')) is not None:
			self._binding = Binding(source, lambda reading: self.reading.emit(reading))

	def _read(self, reading):
		try:
			self.elevation = float(getattr(reading, 'value', reading))
		except (TypeError, ValueError):
			return
		self.update()

	def now(self) -> float:
		local = time.localtime()
		return local.tm_hour * 60 + local.tm_min + local.tm_sec / 60

	def update(self):
		try:
			level = nightmode.amount(self.spec, self.elevation, self.now())
		except Exception:
			log.exception('night mode could not tell how dark it is')
			return
		self.level = level
		scene = self.dashboard.scene()
		if scene is not None:
			scene.setNightDim(nightmode.dimFor(self.spec, level))
		night = self.state.update(level)
		if night == (theme.forced() is not None and theme.override() is None):
			return
		if theme.override() is not None:
			return  # somebody forced a theme for this run: leave it
		try:
			theme.set_night(self.spec.theme if night else None)
		except theme.ThemeError as error:
			log.error(f'{error}. Night mode keeps the day theme.')
			self.state.night = False
			return
		log.info(f'night mode: {"night" if night else "day"} theme ({level:.2f})')
		self.dashboard.clear()
		self.dashboard.reload()

	def stop(self):
		self.timer.stop()
		if self._binding is not None:
			self._binding.unlink()
			self._binding = None
		scene = self.dashboard.scene()
		if scene is not None:
			scene.setNightDim(0.0)
