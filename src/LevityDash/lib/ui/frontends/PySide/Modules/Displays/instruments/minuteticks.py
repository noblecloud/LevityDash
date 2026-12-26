"""`type: minute-ticks`: sixty ticks for the hour, the one that is now lit."""
from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainter

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, withAlpha

__all__ = ['MinuteTicks']


class MinuteTicks(Instrument, tag='minute-ticks'):
	clockSeconds = 60

	def _x(self, rect: QRectF, i: int) -> float:
		return rect.left() + i / 59 * (rect.width() - 1.6)

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		minute = self.now().minute
		for i in range(60):
			if abs(i - minute) > 1:
				tall = i % 15 == 0
				painter.fillRect(QRectF(self._x(rect, i), rect.center().y() - 3, 1.5, 6), self.ink(.34 if i < minute else .24 if tall else .14))

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		minute, live = self.now().minute, self.token('live')
		for d, height, alpha in ((0, 12, 1.0), (-1, 7, .55), (1, 7, .55)):
			if 0 <= minute + d < 60:
				painter.fillRect(QRectF(self._x(rect, minute + d), rect.center().y() - height / 2, 1.8, height), withAlpha(live, alpha))
