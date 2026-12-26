"""`type: week-range`: each day's low to high as a bar, all on one scale so the days can be compared.

```yaml
- {type: week-range, geometry: {x: 43%, y: 57%, width: 14%, height: 39%}}
```

- `key`: a temperature (`environment.temperature.temperature`)
- `days`: rows, today first (6)

Cover the whole slab with it. Highs and lows are those of each local day in the series; a day without data leaves its row
empty.
"""
from datetime import datetime, time, timedelta

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QLinearGradient, QPainter

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.forecastdata import fahrenheit, Samples, shown, tint

__all__ = ['WeekRange']

PAD = 26
FIRST = 40


class WeekRange(Instrument, tag='week-range'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._key = 'environment.temperature.temperature'
		self._days = 6
		self._cache = None
		super().__init__(*args, **kwargs)

	def connectReadings(self) -> None:
		self.follow('temperature', self._key)

	def changed(self, *args):
		self._cache = None
		super().changed()

	def _reconnect(self):
		self.connectReadings()
		self.changed()

	def rows(self) -> list:
		"""Per day from today: (name, low, high, low F, high F), or None where there is no data."""
		now = self.now()
		key = now.date()
		if self._cache is None or self._cache[0] != key:
			series = self.series('temperature')
			values, degrees = Samples(series, shown), Samples(series, fahrenheit)
			rows = []
			for d in range(self._days):
				day = now.date() + timedelta(days=d)
				start = datetime.combine(day, time()).astimezone().timestamp()
				end = datetime.combine(day + timedelta(days=1), time()).astimezone().timestamp()
				have = [v for _, v in values.between(start, end)]
				warm = [v for _, v in degrees.between(start, end)]
				name = 'Today' if d == 0 else f'{day:%a}'
				rows.append((name, min(have), max(have), min(warm), max(warm)) if have else None)
			self._cache = key, rows
		return self._cache[1]

	def layout(self, rect: QRectF) -> list[dict]:
		"""Where each row's words and bar go, in design units."""
		rows = self.rows()
		have = [r for r in rows if r]
		if not have:
			return []
		k = min(1.0, rect.height() / 350, rect.width() / 202)
		pad, size, small = PAD * k, 18 * k, 15 * k
		low, high = min(r[1] for r in have), max(r[2] for r in have)
		step = (rect.height() - (FIRST + PAD - 4) * k) / max(1, self._days - 1) - k
		widest = max(self.textWidth(r[0], size, 500) for r in have)
		start = rect.left() + max(88 * k, pad + widest + 12 * k)
		end = rect.right() - pad - 40 * k

		def place(t):
			return start + (end - start) * ((t - low) / (high - low) if high > low else .5)

		out = []
		for d, row in enumerate(rows):
			if not row:
				continue
			name, lo, hi, loF, hiF = row
			y = rect.top() + FIRST * k + d * step
			highText, lowText = f'{round(hi)}°', f'{round(lo)}°'
			highRight = rect.right() - pad + 5 * k
			limit = highRight - self.textWidth(highText, size, 500) - 4 * k - self.textWidth(lowText, small)
			out.append(dict(
				name=name, today=d == 0, y=y, k=k, size=size, small=small, nameX=rect.left() + pad,
				track=(start, end), bar=(place(lo), place(hi)), colors=(loF, hiF),
				high=highText, highRight=highRight, low=lowText, lowX=min(place(lo) - 3 * k, limit), lowY=y + 14 * k,
			))
		return out

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		muted, strong = self.token('muted'), self.ink(.96)
		painter.setPen(Qt.PenStyle.NoPen)
		for row in self.layout(rect):
			k, y, (start, end) = row['k'], row['y'], row['track']
			painter.setBrush(self.ink(.10))
			painter.drawRoundedRect(QRectF(start - 2, y - 8.5 * k, end - start + 4, 5 * k), 2.5 * k, 2.5 * k)
			today = row['today']
			self.text(painter, row['name'], row['nameX'], y, row['size'], 500 if today else 450, strong if today else muted)
			self.text(painter, row['high'], row['highRight'], y, row['size'], 500, strong, 'right')
			self.text(painter, row['low'], row['lowX'], row['lowY'], row['small'], 450, muted)

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		painter.setPen(Qt.PenStyle.NoPen)
		for row in self.layout(rect):
			k, y, (a, b), (loF, hiF) = row['k'], row['y'], row['bar'], row['colors']
			fade = QLinearGradient(a, 0, max(b, a + .1), 0)
			fade.setColorAt(0, tint(loF, self.day))
			fade.setColorAt(1, tint(hiF, self.day))
			painter.setBrush(fade)
			painter.drawRoundedRect(QRectF(a - 2.5 * k, y - 8.5 * k, b - a + 5 * k, 5 * k), 2.5 * k, 2.5 * k)

	@StateProperty(key='key', default='environment.temperature.temperature', allowNone=False, after=_reconnect)
	def readingKey(self) -> str:
		return self._key

	@readingKey.setter
	def readingKey(self, value: str):
		self._key = value

	@StateProperty(key='days', default=6, allowNone=False, after=changed)
	def dayCount(self) -> int:
		return self._days

	@dayCount.setter
	def dayCount(self, value: int):
		self._days = min(14, max(1, int(value)))
