"""`type: forecast-phrase`: one line of words made from the forecast. The wording is in `lib/phrases.py`.

```yaml
- {type: forecast-phrase, line: headline, geometry: {x: 25%, y: 37%, width: 30%, height: 6%}}
```

- `line`: `headline` ("Rain by 11 tonight"), `detail` ("Heaviest around 3 am"), `gusts` ("Gusts 34, southeast") or
  `sky` ("Cloudy") (`headline`)
- `size`: design units (32 for headline, 18 otherwise); long text shrinks to fit the width
- `weight`: 100 to 900 (450)
- `align`: left | center | right (left)
- `color`: a theme token (`text`, `muted`, ...) or a `#rrggbb` (text; muted for detail and gusts)
- `rain`, `cover`, `temperature`, `gust`, `direction`: the keys read

The text sits so its capitals are centred on the item's height.
"""
from typing import Optional

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFontMetricsF, QPainter

from LevityDash.lib import phrases
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.forecastdata import (
	celsius, fraction, millimetres, Samples, shown,
)

__all__ = ['ForecastPhrase']

LINES = ('headline', 'detail', 'gusts', 'sky')
KEYS = {
	'rain': 'environment.precipitation.precipitation',
	'cover': 'environment.clouds.cover.cover',
	'temperature': 'environment.temperature.temperature',
	'gust': 'environment.wind.speed.gust',
	'direction': 'environment.wind.direction.direction',
}
NEEDS = {'headline': ('rain', 'cover', 'temperature'), 'detail': ('rain', 'temperature'), 'gusts': ('gust', 'direction'), 'sky': ('cover',)}


class ForecastPhrase(Instrument, tag='forecast-phrase'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._line = 'headline'
		self._size: Optional[float] = None
		self._weight = 450
		self._align = 'left'
		self._color: Optional[str] = None
		self._keys = dict(KEYS)
		self._words = None
		super().__init__(*args, **kwargs)

	def connectReadings(self) -> None:
		for name, key in self._keys.items():
			self.follow(name, key if name in NEEDS[self._line] else None)

	def changed(self, *args):
		self._words = None
		super().changed()

	def _reconnect(self):
		self.connectReadings()
		self.changed()

	def words(self) -> str:
		now = self.now()
		stamp = now.replace(second=0, microsecond=0)
		if self._words is None or self._words[0] != stamp:
			self._words = stamp, self._phrase(now)
		return self._words[1]

	def _phrase(self, now) -> str:
		if self._line == 'gusts':
			gust = Samples(self.series('gust'), shown).hour(now.timestamp())
			bearing = Samples(self.series('direction'), lambda s, i: float(s.values[i])).hour(now.timestamp())
			return phrases.gusts(gust, bearing)
		cover = Samples(self.series('cover'), fraction)
		if self._line == 'sky':
			value = cover.at(now.timestamp())
			return phrases.sky(cover.hour(now.timestamp()) if value is None else value)
		forecast = phrases.Forecast(
			now,
			rain=Samples(self.series('rain'), millimetres).pairs(),
			cover=cover.pairs(),
			temperature=Samples(self.series('temperature'), celsius).pairs(),
		)
		if not forecast.hours:
			return ''
		return (phrases.headline if self._line == 'headline' else phrases.detail)(forecast)

	@property
	def _points(self) -> float:
		return self._size if self._size is not None else 32.0 if self._line == 'headline' else 18.0

	def _textColor(self) -> QColor:
		token = self._color or ('muted' if self._line in ('detail', 'gusts') else 'text')
		if token.startswith('#'):
			return QColor(token)
		return self.ink(.96) if token == 'text' else self.token(token)

	def layout(self, rect: QRectF) -> tuple[str, float, float, float, float]:
		"""(words, size, x, baseline, letter spacing) in design units."""
		words, size = self.words(), self._points
		spacing = -.3 if size >= 28 else 0.0
		if words:
			width = self.textWidth(words, size, self._weight, spacing)
			if width > rect.width():
				shrink = rect.width() / width
				size, spacing = size * shrink, spacing * shrink
		cap = QFontMetricsF(self.font(size, self._weight)).capHeight() * size / 100
		x = {'left': rect.left(), 'center': rect.center().x(), 'right': rect.right()}[self._align]
		return words, size, x, rect.center().y() + cap / 2, spacing

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		words, size, x, baseline, spacing = self.layout(rect)
		if words:
			self.text(painter, words, x, baseline, size, self._weight, self._textColor(), self._align, spacing)

	# -- settings --

	@StateProperty(key='line', default='headline', allowNone=False, after=_reconnect)
	def lineName(self) -> str:
		return self._line

	@lineName.setter
	def lineName(self, value: str):
		self._line = value

	@lineName.decode
	def lineName(self, value) -> str:
		if value not in LINES:
			raise ValueError(f'line is one of {", ".join(LINES)}, not {value!r}')
		return value

	@StateProperty(key='size', default=None, after=changed)
	def textSize(self) -> Optional[float]:
		return self._size

	@textSize.setter
	def textSize(self, value):
		self._size = None if value is None else max(1.0, float(value))

	@StateProperty(key='weight', default=450, allowNone=False, after=changed)
	def textWeight(self) -> int:
		return self._weight

	@textWeight.setter
	def textWeight(self, value: int):
		self._weight = min(900, max(100, int(value)))

	@StateProperty(key='align', default='left', allowNone=False, after=changed)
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

	@StateProperty(key='color', default=None, after=changed)
	def textColor(self) -> Optional[str]:
		return self._color

	@textColor.setter
	def textColor(self, value: Optional[str]):
		self._color = value

	@StateProperty(key='rain', default=KEYS['rain'], after=_reconnect)
	def rainKey(self) -> str:
		return self._keys['rain']

	@rainKey.setter
	def rainKey(self, value: str):
		self._keys['rain'] = value

	@StateProperty(key='cover', default=KEYS['cover'], after=_reconnect)
	def coverKey(self) -> str:
		return self._keys['cover']

	@coverKey.setter
	def coverKey(self, value: str):
		self._keys['cover'] = value

	@StateProperty(key='temperature', default=KEYS['temperature'], after=_reconnect)
	def temperatureKey(self) -> str:
		return self._keys['temperature']

	@temperatureKey.setter
	def temperatureKey(self, value: str):
		self._keys['temperature'] = value

	@StateProperty(key='gust', default=KEYS['gust'], after=_reconnect)
	def gustKey(self) -> str:
		return self._keys['gust']

	@gustKey.setter
	def gustKey(self, value: str):
		self._keys['gust'] = value

	@StateProperty(key='direction', default=KEYS['direction'], after=_reconnect)
	def directionKey(self) -> str:
		return self._keys['direction']

	@directionKey.setter
	def directionKey(self, value: str):
		self._keys['direction'] = value
