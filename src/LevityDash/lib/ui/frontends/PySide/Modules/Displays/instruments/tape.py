"""`type: tape` and `type: trend-word`: a sliding scale under a fixed pointer, and the word for where it is going.

```yaml
- type: tape
  geometry: {x: 0, y: 64%, width: 100%, height: 24%}
  key: environment.pressure.pressure
  step: 0.02       # value between two ticks, in the shown unit (default by unit: inHg 0.02, hPa 1, mmHg 1, kPa 0.1)
  major: 0.1       # value between two tall ticks (inHg 0.1, hPa 5, mmHg 5, kPa 0.5)
  spacing: 7       # design units between two ticks
  hours: 3         # the change drawn as a dimmer lit line, over this long

- type: trend-word
  geometry: {x: 60%, y: 30%, width: 33%, height: 14%}
  key: environment.pressure.pressure
  hours: 3
  threshold: 0.02  # changes smaller than this are steady (default by unit, about 0.02 inHg)
  size: 15         # type size, design units
  align: right
```

The tape draws the scale only; the number and its name are separate items.
"""
from datetime import timedelta
from typing import Optional, Tuple

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments._readings import readings, unitName, valueAt
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, withAlpha

__all__ = ['Tape', 'TrendWord', 'trendWord', 'unitDefaults']

PRESSURE_KEY = 'environment.pressure.pressure'

#: unit class -> (step, major, threshold)
UNITS = {
	'InchOfMercury':      (.02, .1, .02),
	'Hectopascal':        (1.0, 5.0, .7),
	'Millibar':           (1.0, 5.0, .7),
	'MillimeterOfMercury': (1.0, 5.0, .5),
	'Kilopascal':         (.1, .5, .07),
	'Pascal':             (100.0, 500.0, 70.0),
	'PoundsPerSquareInch': (.01, .05, .01),
}


def unitDefaults(sample, value: Optional[float]) -> Tuple[float, float, float]:
	"""(step, major, threshold) for the unit of `sample`; a bare number is told apart by its size."""
	if (found := UNITS.get(unitName(sample))) is not None:
		return found
	if value is not None and value > 500:
		return UNITS['Hectopascal']
	return UNITS['InchOfMercury']


def trendWord(change: Optional[float], threshold: float) -> str:
	if change is None:
		return ''
	if abs(change) < threshold:
		return 'steady'
	return 'falling' if change < 0 else 'rising'


class _Trending(Instrument, tag='trending'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._key = PRESSURE_KEY
		self._hours = 3.0
		super().__init__(*args, **kwargs)

	def connectReadings(self) -> None:
		self.follow('value', self._key)
		self.followNow('now', self._key)

	def _rekey(self):
		self.connectReadings()
		self.changed()

	def _read(self):
		"""(readings, change over `hours` or None)."""
		data = readings(self)
		before = valueAt(data.times, data.values, self.now() - timedelta(hours=self._hours))
		change = None if data.now is None or before is None else data.now - before
		return data, change

	@StateProperty(key='key', default=PRESSURE_KEY, after=_rekey)
	def key(self) -> Optional[str]:
		return self._key

	@key.setter
	def key(self, value: Optional[str]):
		self._key = value

	@StateProperty(key='hours', default=3.0, allowNone=False, after=Instrument.changed)
	def hours(self) -> float:
		return self._hours

	@hours.setter
	def hours(self, value: float):
		self._hours = max(.1, float(value))


class Tape(_Trending, tag='tape'):

	def __init__(self, *args, **kwargs):
		self._step = self._major = None
		self._spacing = 7.0
		super().__init__(*args, **kwargs)

	def _scale(self, data):
		step, major, _ = unitDefaults(data.sample, data.now)
		return self._step or step, self._major or major

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		data, _ = self._read()
		middle, by, half = rect.center().x(), rect.center().y(), rect.width() * .5 - 6
		if half <= 0:
			return
		step, major = self._scale(data)
		value = data.now
		reach = int(half / self._spacing) + 1
		for i in range(-reach, reach + 1):
			if value is None:
				x, big = middle + i * self._spacing, False
			else:
				v = (round(value / step) + i) * step
				x = middle + (v - value) / step * self._spacing
				big = abs(v / major - round(v / major)) * major < step / 2
			fade = 1 - ((x - middle) / half) ** 2
			if fade <= 0:
				continue
			tall = min(16 if big else 8, rect.height())
			painter.fillRect(QRectF(x - .7, by - tall / 2, 1.4, tall), self.ink((.6 if big else .26) * fade))

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		data, change = self._read()
		if data.now is None:
			return
		middle, by = rect.center().x(), rect.center().y()
		live = self.token('live')
		step, _ = self._scale(data)
		if change is not None:
			then = max(rect.left() + 6, min(rect.right() - 6, middle - change / step * self._spacing))
			painter.fillRect(QRectF(min(then, middle), by - 1, abs(then - middle), 2), withAlpha(live, .45))
		tall = min(32.0, rect.height())
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(live)
		painter.drawRoundedRect(QRectF(middle - 1.4, by - tall / 2, 2.8, tall), 1.4, 1.4)

	@StateProperty(key='step', default=None, after=Instrument.changed)
	def step(self) -> Optional[float]:
		return self._step

	@step.setter
	def step(self, value: Optional[float]):
		self._step = None if value is None else abs(float(value)) or None

	@StateProperty(key='major', default=None, after=Instrument.changed)
	def major(self) -> Optional[float]:
		return self._major

	@major.setter
	def major(self, value: Optional[float]):
		self._major = None if value is None else abs(float(value)) or None

	@StateProperty(key='spacing', default=7.0, allowNone=False, after=Instrument.changed)
	def spacing(self) -> float:
		return self._spacing

	@spacing.setter
	def spacing(self, value: float):
		self._spacing = max(2.0, float(value))


class TrendWord(_Trending, tag='trend-word'):

	def __init__(self, *args, **kwargs):
		self._threshold = None
		self._textSize = 15.0
		self._align = 'right'
		super().__init__(*args, **kwargs)

	@property
	def word(self) -> str:
		data, change = self._read()
		threshold = self._threshold if self._threshold is not None else unitDefaults(data.sample, data.now)[2]
		return trendWord(change, threshold)

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		if not (word := self.word):
			return
		size = min(self._textSize, rect.height())
		x = {'left': rect.left(), 'center': rect.center().x()}.get(self._align, rect.right())
		self.text(painter, word, x, rect.center().y() + size * .35, size, 500, self.ink(.96), self._align)

	@StateProperty(key='threshold', default=None, after=Instrument.changed)
	def threshold(self) -> Optional[float]:
		return self._threshold

	@threshold.setter
	def threshold(self, value: Optional[float]):
		self._threshold = None if value is None else abs(float(value))

	@StateProperty(key='size', default=15.0, allowNone=False, after=Instrument.changed)
	def textSize(self) -> float:
		return self._textSize

	@textSize.setter
	def textSize(self, value: float):
		self._textSize = max(4.0, float(value))

	@StateProperty(key='align', default='right', allowNone=False, after=Instrument.changed)
	def textAlign(self) -> str:
		return self._align

	@textAlign.setter
	def textAlign(self, value: str):
		self._align = value

	@textAlign.decode
	def textAlign(self, value) -> str:
		if value not in ('left', 'center', 'right'):
			raise ValueError(f'align is left, center or right, not {value!r}')
		return value
