"""`type: tick-ring`: a ring of fine ticks, lit up to the current value.

```yaml
- type: tick-ring
  key: indoor.humidity.humidity#bedroom
  geometry: {x: 45%, y: 10%, width: 14%, height: 80%}
  min: 0          # value at the first tick
  max: 100        # value at the last
  ticks: 72
  length: 10      # tick length, design units
  sweep: 270      # degrees covered, open at the bottom
  color: water    # theme colour of the lit ticks
  bead: true      # a dot at the current value, just inside the ring
  tail: 0.3       # strength of the first lit tick; the last is full
```

The ring fills the item (radius is half the short side). Text in the middle is a separate item.
"""
from math import cos, radians, sin
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPen

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments._readings import readings
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, withAlpha

__all__ = ['TickRing', 'ringTicks']


def ringTicks(value: Optional[float], low: float, high: float, count: int, sweep: float = 270.0):
	"""(angle in degrees, clockwise from 3 o'clock; share of the lit run or None) for every tick, and the value's angle."""
	start = 90 + (360 - sweep) / 2
	step = sweep / (count if sweep >= 360 else max(1, count - 1))
	share = None
	if value is not None and high != low:
		share = max(0.0, min(1.0, (value - low) / (high - low)))
	ticks = []
	for i in range(count):
		f = i * step / sweep
		lit = None
		if share is not None and share > 0 and f <= share:
			lit = f / share
		ticks.append((start + i * step, lit))
	return ticks, None if share is None else start + share * sweep


class TickRing(Instrument, tag='tick-ring'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._key = None
		self._min, self._max = 0.0, 100.0
		self._count, self._length, self._sweep, self._tail = 72, 10.0, 270.0, 0.3
		self._colorName, self._bead = 'water', True
		super().__init__(*args, **kwargs)

	def connectReadings(self) -> None:
		self.follow('value', self._key)
		self.followNow('now', self._key)

	def _rekey(self):
		self.connectReadings()
		self.changed()

	def _ring(self, rect: QRectF):
		radius = min(rect.width(), rect.height()) / 2
		length = min(self._length, radius * .3)
		value = readings(self).now
		ticks, angle = ringTicks(value, self._min, self._max, self._count, self._sweep)
		return rect.center(), radius, length, ticks, angle

	def _draw(self, painter, centre, radius, length, angle, color):
		c, s = cos(radians(angle)), sin(radians(angle))
		pen = QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
		painter.setPen(pen)
		painter.drawLine(QPointF(centre.x() + c * (radius - length), centre.y() + s * (radius - length)),
		                 QPointF(centre.x() + c * radius, centre.y() + s * radius))

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		centre, radius, length, ticks, _ = self._ring(rect)
		for angle, lit in ticks:
			if lit is None:
				self._draw(painter, centre, radius, length, angle, self.ink(.20))

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		centre, radius, length, ticks, at = self._ring(rect)
		color = self.token(self._colorName, 'accent')
		for angle, lit in ticks:
			if lit is not None:
				self._draw(painter, centre, radius, length, angle, withAlpha(color, self._tail + (1 - self._tail) * lit))
		if self._bead and at is not None:
			r = max(0.0, radius - length - 9)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(color)
			painter.drawEllipse(QPointF(centre.x() + cos(radians(at)) * r, centre.y() + sin(radians(at)) * r), 3.4, 3.4)

	@StateProperty(key='key', default=None, after=_rekey)
	def key(self) -> Optional[str]:
		return self._key

	@key.setter
	def key(self, value: Optional[str]):
		self._key = value

	@StateProperty(key='min', default=0.0, allowNone=False, after=Instrument.changed)
	def minimum(self) -> float:
		return self._min

	@minimum.setter
	def minimum(self, value: float):
		self._min = float(value)

	@StateProperty(key='max', default=100.0, allowNone=False, after=Instrument.changed)
	def maximum(self) -> float:
		return self._max

	@maximum.setter
	def maximum(self, value: float):
		self._max = float(value)

	@StateProperty(key='ticks', default=72, allowNone=False, after=Instrument.changed)
	def tickCount(self) -> int:
		return self._count

	@tickCount.setter
	def tickCount(self, value: int):
		self._count = min(720, max(2, int(value)))

	@StateProperty(key='length', default=10.0, allowNone=False, after=Instrument.changed)
	def tickLength(self) -> float:
		return self._length

	@tickLength.setter
	def tickLength(self, value: float):
		self._length = max(0.0, float(value))

	@StateProperty(key='sweep', default=270.0, allowNone=False, after=Instrument.changed)
	def sweepDegrees(self) -> float:
		return self._sweep

	@sweepDegrees.setter
	def sweepDegrees(self, value: float):
		self._sweep = min(360.0, max(10.0, float(value)))

	@StateProperty(key='color', default='water', allowNone=False, after=Instrument.changed)
	def colorName(self) -> str:
		return self._colorName

	@colorName.setter
	def colorName(self, value: str):
		self._colorName = str(value).lstrip('$')

	@StateProperty(key='bead', default=True, allowNone=False, after=Instrument.changed)
	def bead(self) -> bool:
		return self._bead

	@bead.setter
	def bead(self, value: bool):
		self._bead = bool(value)

	@StateProperty(key='tail', default=0.3, allowNone=False, after=Instrument.changed)
	def tail(self) -> float:
		return self._tail

	@tail.setter
	def tail(self, value: float):
		self._tail = min(1.0, max(0.0, float(value)))
