"""A menu that switches the density (how much room type and spacing get) of the running dashboard."""
from typing import Any

from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu

from LevityDash.lib.ui import density, UILogger

log = UILogger.getChild('DensityMenu')

__all__ = ('DensityMenu',)


class DensityMenu(QMenu):
	"""``Density``: the densities of the theme in force, plus ``As written`` (the dashboard's or the config's own choice).

	A pick is a choice for this run (``density.select``): it is not written to the dashboard file, so a presence sensor or
	a schedule can change it all day without touching the file. The dashboard is built again, because sizes are read once.
	"""

	def __init__(self, parent=None, dashboard: Any = None):
		super().__init__('Density', parent)
		self._dashboard = dashboard
		self._group = QActionGroup(self)
		self._group.setExclusive(True)
		self.aboutToShow.connect(self.rebuild)
		self.rebuild()

	def rebuild(self):
		self.clear()
		for action in list(self._group.actions()):
			self._group.removeAction(action)
		current = density.override()
		for name, text in [(None, 'As written'), *((n, n.capitalize()) for n in density.available())]:
			action = self.addAction(text)
			action.setCheckable(True)
			action.setChecked(name == current)
			action.triggered.connect(lambda _=False, name=name: self.pick(name))
			self._group.addAction(action)

	def pick(self, name):
		if self._dashboard is not None:
			self._dashboard.setDensity(name)
		else:
			density.select(name)
