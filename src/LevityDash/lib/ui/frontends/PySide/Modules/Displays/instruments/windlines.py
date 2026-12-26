"""`type: wind-lines`: two woven bundles of thin lines across the slab, swinging wider as the gusts rise.

```yaml
- {type: wind-lines, geometry: {x: 59%, y: 33%, width: 14%, height: 21%}}
```

- `key`: a wind speed (`environment.wind.speed.gust`)
- `full`: the speed in mph at which the lines swing their widest (30)

Cover the whole slab with it. With no reading it draws nothing.
"""
from math import sin

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QLinearGradient, QPainter, QPainterPath, QPen

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, withAlpha
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.forecastdata import milesPerHour, Samples

__all__ = ['WindLines']


class WindLines(Instrument, tag='wind-lines'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._key = 'environment.wind.speed.gust'
		self._full = 30.0
		self._samples = None
		self._paths = None
		super().__init__(*args, **kwargs)

	def connectReadings(self) -> None:
		self.follow('gust', self._key)

	def changed(self, *args):
		self._samples = None
		super().changed()

	def _reconnect(self):
		self.connectReadings()
		self.changed()

	def speed(self):
		"""The gust now, in mph, or None."""
		if self._samples is None:
			self._samples = Samples(self.series('gust'), milesPerHour)
		stamp = self.now().timestamp()
		value = self._samples.at(stamp)
		return self._samples.hour(stamp) if value is None else value

	def _lines(self, rect: QRectF, speed: float) -> list[QPainterPath]:
		key = (rect.getRect(), round(speed, 1), self._full)
		if self._paths is None or self._paths[0] != key:
			amplitude = min(1.0, max(.22, speed / self._full)) * 36 * min(1.0, rect.height() / 188)
			cy = rect.top() + rect.height() * .60
			paths = []
			for side in (1, -1):
				for k in range(15):
					path = QPainterPath()
					for i in range(71):
						t = i / 70
						phase = t * 4.6 + k * .10 * side + (2.0 if side < 0 else 0)
						swing = amplitude * (.2 + .8 * abs(t - .60) ** 1.2 * 1.6 ** 1.2) * (1 - k * .03) * side * .8
						point = QPointF(rect.left() + t * rect.width(), cy + sin(phase) * swing)
						path.lineTo(point) if i else path.moveTo(point)
					paths.append(path)
			self._paths = key, paths
		return self._paths[1]

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		speed = self.speed()
		if speed is None:
			return
		live = self.token('live')
		fade = QLinearGradient(rect.left(), 0, rect.right(), 0)
		fade.setColorAt(0, withAlpha(live, 0xcc / 255))
		fade.setColorAt(.6, withAlpha(live, 0xaa / 255))
		fade.setColorAt(1, withAlpha(live, 0))
		painter.setOpacity(painter.opacity() * (.55 if self.day else .42))
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.setPen(QPen(fade, .9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
		for path in self._lines(rect, speed):
			painter.drawPath(path)

	@StateProperty(key='key', default='environment.wind.speed.gust', allowNone=False, after=_reconnect)
	def readingKey(self) -> str:
		return self._key

	@readingKey.setter
	def readingKey(self, value: str):
		self._key = value

	@StateProperty(key='full', default=30.0, allowNone=False, after=changed)
	def fullSpeed(self) -> float:
		return self._full

	@fullSpeed.setter
	def fullSpeed(self, value: float):
		self._full = max(1.0, float(value))
