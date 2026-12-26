"""`type: rain-wave`: the next day and a half of rain as a waveform, lit where it rains, a faint dot where it is dry.

```yaml
- {type: rain-wave, geometry: {x: 25%, y: 45%, width: 30%, height: 7%}}
```

- `key`: a precipitation rate (`environment.precipitation.precipitation`)
- `hours`: how far ahead it reaches (36)
- `labels`: Now, noon and midnight, and the total under it (true)

A missing hour draws nothing.
"""
from math import cos, sin, sqrt

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, withAlpha
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.forecastdata import inches, millimetres, Samples

__all__ = ['RainWave']

BARS = 112
TRACE = .05


class RainWave(Instrument, tag='rain-wave'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._key = 'environment.precipitation.precipitation'
		self._hours = 36
		self._labels = True
		self._cache = None
		super().__init__(*args, **kwargs)

	def connectReadings(self) -> None:
		self.follow('rain', self._key)

	def changed(self, *args):
		self._cache = None
		super().changed()

	def _reconnect(self):
		self.connectReadings()
		self.changed()

	def samples(self) -> Samples:
		if self._cache is None:
			self._cache = Samples(self.series('rain'), millimetres, onTheHour=True)
		return self._cache

	def _bars(self, rect: QRectF):
		"""(x, rate or None, jitter) for each bar."""
		rain, start = self.samples(), self.now().timestamp()
		for i in range(BARS):
			t = i / (BARS - 1)
			jitter = .55 + .45 * abs(sin(i * 1.93) * cos(i * .71))
			yield rect.left() + t * rect.width(), rain.hour(start + t * self._hours * 3600), jitter

	def _middle(self, rect: QRectF) -> tuple[float, float]:
		"""The wave's centre line and how much it is shrunk to fit."""
		need = 62.0 if self._labels else 44.0
		k = min(1.0, rect.height() / need)
		if not self._labels:
			return rect.center().y(), k
		# centred in whatever height is left above the labels
		return rect.top() + max(23 * k, (rect.height() - 40 * k) / 2 + 1), k

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		cy, k = self._middle(rect)
		water = self.token('water')
		painter.setPen(Qt.PenStyle.NoPen)
		for x, rate, jitter in self._bars(rect):
			if rate is None or rate <= TRACE:
				continue
			half = (5 + 17 * sqrt(min(1.0, rate / 9.4))) * jitter * k
			painter.setBrush(withAlpha(water, .55 + .45 * min(1.0, rate / 5)))
			painter.drawRoundedRect(QRectF(x - 1.1, cy - half, 2.2, half * 2), 1.1, 1.1)

	def total(self) -> str:
		"""The water due over `hours`, from the hour we are in."""
		rain = self.samples()
		now = self.now().replace(minute=0, second=0, microsecond=0).timestamp()
		# every hour the wave reaches into, the last one in part
		values = [v for _, v in rain.between(now, self.now().timestamp() + self._hours * 3600)]
		if not values:
			return ''
		total = sum(values)
		if inches():
			return f'{total / 25.4:.1f} in'
		return f'{total:.0f} mm' if total >= 10 else f'{total:.1f} mm'

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		if not len(self.samples()):
			return
		cy, k = self._middle(rect)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(self.ink(.24))
		for x, rate, _ in self._bars(rect):
			if rate is not None and rate <= TRACE:
				painter.drawRoundedRect(QRectF(x - 1, cy - 1.6, 2, 3.2), 1, 1)
		painter.setBrush(self.ink(.96))
		painter.drawRoundedRect(QRectF(rect.left() - 1.2, cy - 17 * k, 2.4, 34 * k), 1.2, 1.2)
		if not self._labels:
			return
		base = min(rect.bottom() - 4, cy + 36 * k)
		muted = self.token('muted')
		x0, x1 = rect.left(), rect.right()
		self.text(painter, 'Now', x0, base, 15, 500, muted)
		total = self.total()
		width = self.textWidth(total, 15, 500)
		self.text(painter, total, x1, base, 15, 500, self.ink(.96), 'right')
		now = self.now()
		hour = now.hour + now.minute / 60
		ahead = 12 - hour % 12
		while ahead <= self._hours:
			word = 'midnight' if round(hour + ahead) % 24 == 0 else 'noon'
			x = x0 + ahead / self._hours * rect.width()
			half = self.textWidth(word, 15) / 2
			if x > x0 + max(75.0, self.textWidth('Now', 15) + half + 8) and x < x1 - max(90.0, width + half + 8):
				self.text(painter, word, x, base, 15, 450, muted, 'center')
			ahead += 12

	@StateProperty(key='key', default='environment.precipitation.precipitation', allowNone=False, after=_reconnect)
	def readingKey(self) -> str:
		return self._key

	@readingKey.setter
	def readingKey(self, value: str):
		self._key = value

	@StateProperty(key='hours', default=36, allowNone=False, after=changed)
	def hoursAhead(self) -> int:
		return self._hours

	@hoursAhead.setter
	def hoursAhead(self, value: int):
		self._hours = max(1, int(value))

	@StateProperty(key='labels', default=True, allowNone=False, after=changed)
	def showLabels(self) -> bool:
		return self._labels

	@showLabels.setter
	def showLabels(self, value: bool):
		self._labels = bool(value)
