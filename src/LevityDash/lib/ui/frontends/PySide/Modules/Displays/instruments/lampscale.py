"""`type: lamp-scale`: a vertical scale in a slab with a lamp glowing inside the glass at the current temperature.

```yaml
- type: lamp-scale
  geometry: {x: 0, y: 0, width: 100%, height: 100%}   # the whole slab, so the glow can fill it
  key: environment.temperature.temperature
  span: today      # High and Low are of today's samples, local midnight to midnight
  above: 9         # room over the high, degrees F (converted when shown in C)
  below: 25        # room under the low
  labels: true     # the High and Low marks
  inset: 26        # space right of the scale
```

The big number and the words are separate items. The lamp's colour is the theme's `temperature` scale.
"""
from datetime import datetime, timedelta
from math import ceil, exp
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRadialGradient

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments._readings import isCelsius, readings
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, mix, withAlpha

__all__ = ['LampScale', 'heatColor', 'placeLabels', 'todayRange']

TEMPERATURE_KEY = 'environment.temperature.temperature'

#: board.js's ramp, for a theme whose `temperature` scale is not a table of stops
RAMP = ((10, '#7a8cff'), (32, '#8cc8ff'), (44, '#a9dcea'), (52, '#e6e4d6'), (60, '#ffd9a3'), (72, '#ffb765'), (86, '#ff7f4a'), (100, '#ff4a33'))


def _themeRamp() -> tuple:
	"""The theme's temperature stops as (degrees F, colour). Mixed in sRGB here, as the picture was, not as a Gradient."""
	try:
		spec = theme.active().scale('temperature')
		stops = []
		for key, color in spec.items():
			text = str(key).strip().replace('º', '°')
			if not text[0].isdigit() and text[0] != '-':
				continue
			celsius = text.upper().endswith('C')
			value = float(text.rstrip('°CcFf '))
			stops.append((value * 9 / 5 + 32 if celsius else value, QColor(str(color))))
		if len(stops) > 1 and all(c.isValid() for _, c in stops):
			return tuple(sorted(stops, key=lambda s: s[0]))
	except Exception:  # noqa: BLE001 - a theme without the scale
		pass
	return tuple((v, QColor(c)) for v, c in RAMP)


def heatColor(fahrenheit: float, stops: Optional[tuple] = None) -> QColor:
	stops = stops or _themeRamp()
	if fahrenheit <= stops[0][0]:
		return QColor(stops[0][1])
	for (a, ca), (b, cb) in zip(stops, stops[1:]):
		if fahrenheit <= b:
			return mix(ca, cb, (fahrenheit - a) / (b - a))
	return QColor(stops[-1][1])


def todayRange(times: list, values: list, now: datetime) -> Optional[tuple]:
	"""(high, low) of the samples of `now`'s local day, or None."""
	day = now.date()
	today = [v for t, v in zip(times, values) if t.astimezone(now.tzinfo).date() == day]
	return (max(today), min(today)) if today else None


def placeLabels(high: float, low: float, gap: float, top: float, bottom: float) -> tuple:
	"""Where the High and Low labels sit (y grows downward): their own marks, pushed apart to `gap` when closer."""
	a, b = high, low
	if b - a < gap:
		middle = (a + b) / 2
		a, b = middle - gap / 2, middle + gap / 2
	if a < top:
		a, b = top, max(b, top + gap)
	if b > bottom:
		a, b = min(a, bottom - gap), bottom
	return a, b


class LampScale(Instrument, tag='lamp-scale'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._key = TEMPERATURE_KEY
		self._span = 'today'
		self._above, self._below = 9.0, 25.0
		self._labels, self._inset = True, 26.0
		super().__init__(*args, **kwargs)

	def connectReadings(self) -> None:
		self.follow('value', self._key)
		self.followNow('now', self._key)

	def _rekey(self):
		self.connectReadings()
		self.changed()

	def _layout(self, painter: QPainter, rect: QRectF):
		"""Shrink the painter for a slab smaller than the reference's, and place the scale in what that leaves."""
		k = max(.01, min(1.0, rect.width() / 220, rect.height() / 320))
		painter.scale(k, k)
		area = QRectF(rect.x() / k, rect.y() / k, rect.width() / k, rect.height() / k)
		data = readings(self)
		celsius = isCelsius(data.sample)
		# degrees F per shown degree: every constant of the picture was drawn in F
		perF = 9 / 5 if celsius else 1.0
		span = todayRange(data.times, data.values, self.now())
		now = data.now
		if span is not None and now is not None:
			span = max(span[0], now), min(span[1], now)
		known = [v for v in (*(span or ()), now) if v is not None]
		if known:
			bottom, top = min(known) - self._below / perF, max(known) + self._above / perF
		else:
			bottom, top = 0.0, 60.0 / perF
		ya, yb = area.top() + 34, area.bottom() - 30
		x1 = area.right() - self._inset

		def y(value):
			return yb + (value - bottom) / max(1e-6, top - bottom) * (ya - yb)

		return area, data, span, (bottom, top), y, x1, perF, celsius

	def _colors(self, value: float, celsius: bool):
		fahrenheit = value * 9 / 5 + 32 if celsius else value
		# the literals are the reference's: a lamp leans to candlelight at night, and its core to white
		col = mix(heatColor(fahrenheit), QColor('#ffd9a8'), 0 if self.day else .45)
		return col, mix(col, QColor('#ffffff'), .45)

	def _radius(self) -> float:
		if (parent := self.parentItem()) is not None and isinstance(radius := getattr(parent, 'radius', None), (int, float)):
			return float(radius)
		return 34.0

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		area, data, _, (bottom, top), y, x1, perF, celsius = self._layout(painter, rect)
		now = data.now
		if now is None:
			return
		col, pale = self._colors(now, celsius)
		at = QPointF(x1 - 9, y(now))
		day = self.day
		radius = min(self._radius(), area.width() / 2, area.height() / 2)
		face = QPainterPath()
		face.addRoundedRect(area, radius, radius)
		painter.save()
		painter.setClipPath(face, Qt.ClipOperation.IntersectClip)
		size = min(area.width() / 259.5, area.height() / 458)
		for r, strength in ((230, .34), (92, .42)) if day else ((300, .30), (130, .30), (46, .50)):
			hue = mix(col, QColor('#f2a24e'), .45) if day else pale if strength > .4 else col
			glow = QRadialGradient(at, r * size)
			for i in range(11):
				u = i / 10
				glow.setColorAt(u, withAlpha(hue, strength * (1 - u) ** 2.4))
			painter.fillRect(area, glow)
		painter.restore()
		lit = mix(col, QColor('#c8641e'), .62) if day else mix(pale, QColor('#ffffff'), .5)
		painter.setPen(Qt.PenStyle.NoPen)
		for value, big in self._ticks(bottom, top, celsius):
			k = exp(-((value - now) * perF) ** 2 / 5)
			if k > .04:
				length = 18 if big else 10
				painter.setBrush(withAlpha(lit, k))
				painter.drawRoundedRect(QRectF(x1 - length, y(value) - 1.1, length, 2.2), 1.1, 1.1)

	@staticmethod
	def _ticks(bottom: float, top: float, celsius: bool):
		"""(value, is a tall one): every degree F, or every half degree C."""
		step, big = (.5, 5) if celsius else (1.0, 10)
		for i in range(ceil(bottom / step), int(top // step) + 1):
			value = i * step
			yield value, value % big == 0

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		area, data, span, (bottom, top), y, x1, perF, celsius = self._layout(painter, rect)
		now = data.now
		for value, big in self._ticks(bottom, top, celsius):
			k = 0 if now is None else exp(-((value - now) * perF) ** 2 / 5)
			length = 18 if big else 10
			painter.fillRect(QRectF(x1 - length, y(value) - .7, length, 1.4), self.ink((.5 if big else .22) * (1 - k)))
		if not self._labels or span is None:
			return
		high, low = span
		placed = placeLabels(y(high), y(low), 21, area.top() + 24, area.bottom() - 12)
		for value, name, at in ((high, 'High', placed[0]), (low, 'Low', placed[1])):
			width = self.text(painter, f'{round(value)}°', x1 - 27, at + 6, 18, 500, self.ink(.96), 'right')
			self.text(painter, name, x1 - 27 - width - 6, at + 6, 15, 450, self.ink(.66 if self.day else .62), 'right')
			# The mark stays at its value even where the lamp is: the words end left of the longest lit tick, so only
			# this short rule can cross one, as in the picture.
			painter.fillRect(QRectF(x1 - 18, y(value) - .9, 18, 1.8), self.ink(.96))

	@StateProperty(key='key', default=TEMPERATURE_KEY, after=_rekey)
	def key(self) -> Optional[str]:
		return self._key

	@key.setter
	def key(self, value: Optional[str]):
		self._key = value

	@StateProperty(key='span', default='today', allowNone=False, after=Instrument.changed)
	def span(self) -> str:
		return self._span

	@span.setter
	def span(self, value: str):
		self._span = value

	@span.decode
	def span(self, value) -> str:
		if value != 'today':
			raise ValueError(f'span is today, not {value!r}')
		return value

	@StateProperty(key='above', default=9.0, allowNone=False, after=Instrument.changed)
	def above(self) -> float:
		return self._above

	@above.setter
	def above(self, value: float):
		self._above = max(0.0, float(value))

	@StateProperty(key='below', default=25.0, allowNone=False, after=Instrument.changed)
	def below(self) -> float:
		return self._below

	@below.setter
	def below(self, value: float):
		self._below = max(0.0, float(value))

	@StateProperty(key='labels', default=True, allowNone=False, after=Instrument.changed)
	def labels(self) -> bool:
		return self._labels

	@labels.setter
	def labels(self, value: bool):
		self._labels = bool(value)

	@StateProperty(key='inset', default=26.0, allowNone=False, after=Instrument.changed)
	def inset(self) -> float:
		return self._inset

	@inset.setter
	def inset(self, value: float):
		self._inset = max(0.0, float(value))
