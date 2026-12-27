"""`type: dial`: a round picture of one reading, drawn the way that reading behaves.

```yaml
- type: dial
  style: ring                 # ring, sun, rain, wind, level, swell, specks, rays, flight
  key: environment.temperature.temperature
  geometry: {x: 2%, y: 5%, width: 20%, height: 40%}
  min: 10                     # value at the start of the arc; left out, a range that suits the style and the unit
  max: 100
  scale: $temperature         # colour by value: a theme scale or a gradient. Or one colour:
  color: accent
  fps: 12                     # pictures a second for the styles that move; 0 holds them still
```

- `ring`: a thick arc with the current value as a bead in a gap; today's low to high is the pale part (`range: false` fills from `min`).
- `sun`: 24 hours, midnight at the bottom: night is dots, daylight a band, the sun or the moon sits at now (`sunrise`, `sunset`).
- `rain`: the ring is the amount (`key`), and rain or snow falls inside it as hard as `rate` and `snow` say.
- `wind`: ticks lean in to where the wind comes from (`direction`), streaks blow through, and the pointer shakes with `gust`.
- `level`: liquid fills the circle to the value. For anything with a full and an empty: humidity, a battery, a tank, soil.
- `swell`: a scale whose ticks rise at the value and stay lit back to where it was `past` hours ago, warm falling, cool rising.
- `specks`: a ring, and specks inside that breathe, and get restless as the value climbs.
- `rays`: rays that grow with the value.
- `flight`: one aircraft (`aircraft: 1`) on its way past you: dots behind it are flown, the top of the arc is its closest point.

The picture leaves the middle free: write the number as an item of its own over it, or use a `dial-*` preset, which has both.
A moving dial stops while it is hidden, and rests when there is nothing to move (no rain, no wind, no sun).
"""
from __future__ import annotations

import math
import time
from datetime import timedelta
from typing import Any, Optional

import unitcorn as wu
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QConicalGradient, QLinearGradient, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF, QRadialGradient

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors.bound import BoundColor
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments._readings import Readings, _local, _number, isCelsius, readings, valueAt
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, mix, oneOf, withAlpha
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.lampscale import todayRange
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.sunarc import SUNRISE_KEY, SUNSET_KEY, asTime, daylight
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import number
from LevityDash.lib.ui.rainglass import fromRate

__all__ = ['Dial', 'STYLES', 'alongTrack', 'defaultRange']

STYLES = ('ring', 'sun', 'rain', 'wind', 'level', 'swell', 'specks', 'rays', 'flight')

#: Every style is drawn in a square of 240 with its centre at 0,0; the arc runs clockwise from the lower left.
SIZE, R, W = 240.0, 96.0, 15.0
TAU = math.tau
START, SPAN = TAU * .375, TAU * .75

#: The key a style reads when the file names none.
KEYS = {
	'ring': 'environment.temperature.temperature', 'rain': 'sum(environment.precipitation.precipitation, sofar)', 'wind': 'environment.wind.speed.speed',
	'level': 'environment.humidity.humidity', 'swell': 'environment.pressure.pressure', 'specks': 'environment.airQuality.index',
	'rays': 'environment.light.irradiance.irradiance',
}
RATE_KEY, SNOW_KEY = 'environment.precipitation.precipitation', 'environment.precipitation.snowfall'
GUST_KEY, DIRECTION_KEY = 'environment.wind.speed.gust', 'environment.wind.direction.direction'
#: The theme colour a style takes when the file names none, and the standard colour behind it.
COLORS = {'rays': ('sun', 'warn'), 'level': ('water', 'info'), 'rain': ('water', 'info'), 'wind': ('info', 'accent'), 'flight': ('info', 'accent')}

#: 26 drops, streaks or flakes: place across, where in its fall it starts, how fast. The same ones every time.
_hash = lambda i, k: math.sin(i * 127.1 + k * 311.7) * 43758.5453 % 1
DROPS = [(_hash(i, 1) * 2 - 1, _hash(i, 2), .75 + .5 * _hash(i, 3)) for i in range(26)]
#: 19 specks in a hexagon: place, and which ring of it.
SPECKS = [(q + r / 2, r * .866, max(abs(q), abs(r), abs(q + r))) for q in range(-2, 3) for r in range(-2, 3) if abs(q + r) <= 2]
#: An airliner from above, nose up, one side; the other mirrors it.
PLANE = ((0, -13), (1.6, -11.6), (2.3, -8.6), (2.3, -4.2), (12.6, 2.6), (12.6, 5.2), (2.3, 2.2), (1.8, 7.6), (5, 10.2), (5, 12.2), (0, 10.9))


def clamp(x: float, low: float = 0.0, high: float = 1.0) -> float:
	return min(high, max(low, x))


def on(angle: float, radius: float) -> QPointF:
	return QPointF(math.cos(angle) * radius, math.sin(angle) * radius)


def compass(degrees: float) -> float:
	"""A compass bearing as a drawing angle: north up, clockwise."""
	return math.radians(degrees - 90)


def defaultRange(style: str, sample: Any, value: Optional[float] = None) -> tuple:
	"""The (min, max) of a style when the file names none, in the unit the reading is shown in."""
	if style == 'swell':
		size = abs(value or 0)
		return (29.5, 30.6) if 25 < size < 35 else (99.9, 103.6) if 85 < size < 115 else (749, 777) if 650 < size < 800 else (999, 1036)
	if style == 'rain':
		return (0, 25) if 'illi' in type(sample).__name__ else (0, 1)
	if style == 'ring':
		return (-12, 38) if isCelsius(sample) else (10, 100)
	return {'wind': (0, 40), 'level': (0, 100), 'specks': (0, 200), 'rays': (0, 1000), 'flight': (0, 15)}.get(style, (0, 100))


def asDepth(data: Readings) -> Readings:
	"""Rain in inches or millimetres: a bare length is read out in miles otherwise."""
	if not isinstance(data.sample, wu.Length):
		return data
	unit = 'inch' if any('Imperial' in c.__name__ for c in type(data.sample).__mro__) else 'mm'
	each = float(getattr(type(data.sample)(1000), unit)) / 1000
	return Readings(data.times, [v * each for v in data.values], None if data.now is None else data.now * each, getattr(data.sample, unit))


def fallRate(value: Any) -> float:
	"""A rain or snow rate in mm an hour; 0 for no reading."""
	if (rate := number(value)) is None:
		return 0.0
	return rate * 25.4 if str(getattr(value, 'unit', '') or '').startswith('in') else rate


def alongTrack(bearing: float, distance: float, heading: float) -> tuple:
	"""Where an aircraft is on its line past you: how far beyond its closest point (negative: still coming), and how close it gets."""
	turn = math.radians(bearing - heading)
	return distance * math.cos(turn), abs(distance * math.sin(turn))


class Dial(Instrument, tag='dial'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._style, self._key = 'ring', None
		self._min = self._max = None
		self._scale, self._colorName = None, None
		self._range, self._past, self._fps, self._aircraft = True, 3.0, 12.0, 1
		self._rate, self._snow, self._gust, self._direction = RATE_KEY, SNOW_KEY, GUST_KEY, DIRECTION_KEY
		self._sunrise, self._sunset = SUNRISE_KEY, SUNSET_KEY
		self._read = None
		self._paths: dict = {}
		self._swatches = None
		self._at, self._flow = time.monotonic(), 0.0
		self._motion = None
		super().__init__(*args, **kwargs)
		self._motion = QTimer()
		self._motion.setTimerType(Qt.TimerType.CoarseTimer)
		self._motion.timeout.connect(self._step)
		self._pace()

	# -- readings --

	def connectReadings(self) -> None:
		style, plane = self._style, f'aircraft.{self._aircraft}.'
		key = self._key or KEYS.get(style)
		self.follow('value', key)
		wanted = {
			'rate': style == 'rain' and self._rate, 'snow': style == 'rain' and self._snow,
			'gust': style == 'wind' and self._gust, 'direction': style == 'wind' and self._direction,
			'rise': style == 'sun' and self._sunrise, 'set': style == 'sun' and self._sunset,
			**{name: style == 'flight' and plane + name for name in ('bearing', 'distance', 'heading')},
		}
		for name, text in wanted.items():
			self.followNow(name, text or None)
		# an expression has no current value of its own; its series does
		self.followNow('now', key if key and all(c.isalnum() or c in '._#@:-' for c in key) else None)

	def _rekey(self):
		self.connectReadings()
		self.changed()

	def changed(self, *_):
		self._read = None
		self._paths.clear()
		self._swatches = None
		super().changed()
		self._pace()

	def _reading(self):
		if self._read is None:
			self._read = readings(self)
			if self._style == 'rain':
				self._read = asDepth(self._read)
		return self._read

	def _number(self, name: str) -> Optional[float]:
		return _number(_local(self.current(name)))

	def _limits(self) -> tuple:
		data = self._reading()
		low, high = defaultRange(self._style, data.sample, data.now)
		return low if self._min is None else self._min, high if self._max is None else self._max

	def _share(self, value: float) -> float:
		low, high = self._limits()
		return clamp((value - low) / (high - low)) if high != low else 0.0

	# -- motion --

	def _busy(self) -> bool:
		"""Whether this style has something to move right now."""
		match self._style:
			case 'rain':
				return max(fallRate(self.current('rate')), fallRate(self.current('snow'))) > 0
			case 'wind' | 'rays':
				return (self._reading().now or 0) > 0
			case 'level' | 'specks':
				return self._reading().now is not None
		return False

	def _pace(self) -> None:
		"""Run the timer only while there is movement to see."""
		if (timer := self._motion) is None:
			return
		if self._fps > 0 and self.isVisible() and self.scene() is not None and self._busy():
			if not timer.isActive() or timer.interval() != round(1000 / self._fps):
				self._at = time.monotonic()
				timer.start(round(1000 / self._fps))
		else:
			timer.stop()

	def _step(self) -> None:
		now = time.monotonic()
		dt, self._at = min(.25, now - self._at), now
		if not self.sceneBoundingRect().intersects(self.scene().sceneRect() if self.scene() is not None else QRectF()):
			return  # slid out of the window
		speed = 1.0
		if self._style == 'wind':
			speed = .1 + (self._reading().now or 0) * .03
		self._flow += dt * speed
		self.update()

	def itemChange(self, change, value):
		out = super().itemChange(change, value)
		if change in (self.GraphicsItemChange.ItemVisibleHasChanged, self.GraphicsItemChange.ItemSceneHasChanged) and self.__dict__.get('_motion') is not None:
			self._pace()
		return out

	def delete(self):
		if self._motion is not None:
			self._motion.stop()
		return super().delete()

	# -- colours --

	def _color(self) -> QColor:
		if self._colorName:
			return self.token(self._colorName, 'accent')
		name, standard = COLORS.get(self._style, ('accent', 'accent'))
		return self.token(name, standard)

	def _colors(self) -> list:
		"""The colour along the arc, at 25 places from min to max."""
		if self._swatches is not None:
			return self._swatches
		scale = self._scale or ('$aqi' if self._style == 'specks' and not self._colorName else None)
		color = self._color()
		if scale is None:
			pale = mix(color, QColor('#ffffff'), .38)
			self._swatches = [mix(pale, color, i / 24) for i in range(25)]
			return self._swatches
		bound, sample = BoundColor({'scale': scale, 'of': 'value'}), self._reading().sample
		low, high = self._limits()
		percent = any(c.__name__ == 'Percentage' for c in type(sample).__mro__)
		out = []
		for i in range(25):
			value = low + (high - low) * i / 24
			try:
				placed = bound.colorFor(type(sample)(value / 100 if percent else value) if sample is not None else value)
			except Exception:  # noqa: BLE001 - some units cannot be made from a bare number
				placed = bound.colorFor(value)
			out.append(QColor(placed.QColor) if placed is not None else color)
		self._swatches = out
		return out

	def _colorAt(self, share: float) -> QColor:
		colors = self._colors()
		at = clamp(share) * 24
		i = min(23, int(at))
		return mix(colors[i], colors[i + 1], at - i)

	def _sweep(self) -> QConicalGradient:
		"""The colours laid round the arc. Qt's cone turns the other way, so the stops run backwards."""
		lead = .12
		cone = QConicalGradient(0, 0, -math.degrees(START - lead))
		for i, color in enumerate(self._colors()):
			cone.setColorAt(1 - (lead + SPAN * i / 24) / TAU, color)
		cone.setColorAt(1, self._colors()[0])
		cone.setColorAt(0, self._colors()[0])
		return cone

	# -- marks --

	def _band(self, start: float, end: float, gap: Optional[float] = None, radius: float = R, width: float = W, hole: float = W / 2 + 4.6, cap=Qt.PenCapStyle.RoundCap) -> QPainterPath:
		"""A stretch of ring from one angle to another, with a round bite out of it at `gap` for a bead."""
		key = (start, end, gap, radius, width, hole)
		if (path := self._paths.get(key)) is None:
			line = QPainterPath()
			box = QRectF(-radius, -radius, 2 * radius, 2 * radius)
			line.arcMoveTo(box, -math.degrees(start))
			line.arcTo(box, -math.degrees(start), -math.degrees(max(1e-3, end - start)))
			stroker = QPainterPathStroker()
			stroker.setWidth(width)
			stroker.setCapStyle(cap)
			stroker.setCurveThreshold(.02)
			path = stroker.createStroke(line).simplified()
			if gap is not None:
				bite = QPainterPath()
				bite.addEllipse(on(gap, radius), hole, hole)
				path = path.subtracted(bite)
			self._paths[key] = path
		return path

	@staticmethod
	def _dot(painter: QPainter, at: QPointF, size: float, color: QColor) -> None:
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(color)
		painter.drawEllipse(at, size, size)

	@staticmethod
	def _line(painter: QPainter, a: QPointF, b: QPointF, width: float, color: QColor) -> None:
		painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		painter.drawLine(a, b)

	def _track(self, painter: QPainter, gap: Optional[float] = None) -> None:
		painter.fillPath(self._band(START, START + SPAN, gap), self.ink(.15))

	def _bead(self, painter: QPainter, share: float) -> None:
		self._dot(painter, on(START + SPAN * share, R), W / 2, self._colorAt(share))

	# -- painting --

	def _square(self, painter: QPainter, rect: QRectF) -> None:
		painter.translate(rect.center())
		k = min(rect.width(), rect.height()) / SIZE
		painter.scale(k, k)

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		"""What gives no light, and everything that moves: a wall would have to draw its glass again for each step."""
		self._square(painter, rect)
		if (part := getattr(self, f'_{self._style}Ink', None)) is not None:
			part(painter)

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		self._square(painter, rect)
		if (part := getattr(self, f'_{self._style}Light', None)) is not None:
			part(painter)

	def _ringLight(self, painter: QPainter) -> None:
		data = self._reading()
		if data.now is None:
			return self._track(painter)
		share = self._share(data.now)
		at = lambda s: START + SPAN * s
		span = todayRange(data.times, data.values, self.now()) if self._range else None
		cone = self._sweep()
		self._track(painter, at(share))
		if span is None:
			if share > 0:
				painter.fillPath(self._band(START, at(share), at(share)), cone)
		else:
			high, low = self._share(max(span[0], data.now)), self._share(min(span[1], data.now))
			painter.setOpacity(.42)
			painter.fillPath(self._band(at(low), at(high), at(share)), cone)
			painter.setOpacity(1)
			painter.fillPath(self._band(at(low), at(share), at(share)), cone)
		self._bead(painter, share)

	def _sunLight(self, painter: QPainter) -> None:
		now, r = self.now(), 104.0
		hour = now.hour + now.minute / 60 + now.second / 3600
		day = daylight(asTime(self.current('rise'), now.tzinfo), asTime(self.current('set'), now.tzinfo), now)
		rise, sunset = (t.hour + t.minute / 60 for t in day) if day else (24.0, 24.0)
		at = lambda q: TAU * q / 24 + TAU / 4
		for i in range(48):
			q = i / 2
			if rise - .35 < q < sunset + .35 or abs((q - hour + 12) % 24 - 12) < .62:
				continue
			self._dot(painter, on(at(q), r), 3.1 if q % 6 == 0 else 2, self.ink(.75 if q < hour else .3))
		up = clamp(min((hour - rise) * 60, (sunset - hour) * 60) / 20 + 1) if day else 0.0
		if day:
			gold = self._color() if self._colorName else self.token('sun', 'warn')
			low, noon = mix(gold, QColor('#ff5a2c'), .55), mix(gold, QColor('#ffffff'), .25)
			cone = QConicalGradient(0, 0, -90)
			middle = (rise + sunset) / 2
			for q, color in ((rise, low), (rise + 1.6, gold), (middle, noon), (sunset - 1.6, gold), (sunset, low)):
				cone.setColorAt(clamp(1 - q / 24), color)
			band = dict(gap=at(hour), radius=r, width=11, hole=17)
			painter.setOpacity(.32)
			painter.fillPath(self._band(at(rise), at(sunset), **band), cone)
			painter.setOpacity(1)
			if hour > rise:
				painter.fillPath(self._band(at(rise), at(min(hour, sunset)), **band), cone)
		centre = on(at(hour), r)
		if up > 0:
			glow = QRadialGradient(centre, 24)
			gold = self.token('sun', 'warn')
			for q in range(6):
				glow.setColorAt(.4 + q * .12, withAlpha(gold, .5 * up * (1 - q / 5) ** 2))
			self._dot(painter, centre, 24, glow)
			self._dot(painter, centre, 12, mix(self.ink(), mix(gold, QColor('#ffffff'), .12), up))
		if up < 1:
			moon = QPainterPath()
			moon.addEllipse(centre, 12, 12)
			shade = QPainterPath()
			shade.addEllipse(centre + QPointF(-5.5, -3), 11, 11)
			painter.setOpacity(1 - up)
			painter.fillPath(moon, self.token('moon'))
			painter.fillPath(moon.intersected(shade), self.token('moon-shade', 'muted'))
			painter.setOpacity(1)

	def _rainLight(self, painter: QPainter) -> None:
		now = self._reading().now
		if now is None:
			return self._track(painter)
		share = self._share(now)
		at = START + SPAN * share
		self._track(painter, at)
		if share > .002:
			painter.fillPath(self._band(START, at, at), self._sweep())
		self._bead(painter, share)

	def _rainInk(self, painter: QPainter) -> None:
		rate, snow = fallRate(self.current('rate')), fallRate(self.current('snow'))
		if (hard := fromRate(max(rate, snow))) <= 0:
			return
		inner, flakes = R - W / 2 - 5, snow > 0
		color = self.ink(.8) if flakes else mix(self._color(), QColor('#ffffff'), 0 if self.day else .3)
		for i, (x, y, v) in enumerate(DROPS[:math.ceil(hard * 22) + 4]):
			px = x * (inner - 4) + (math.sin(self._flow * 1.6 + i * 2) * 5 if flakes else 0)
			reach = math.sqrt(max(0.0, inner ** 2 - px ** 2))
			py = ((y + self._flow * v * (.18 if flakes else .9)) % 1) * 2 * inner - inner
			if flakes:
				size = 2.1 + v
				if abs(py) < reach - size:
					self._dot(painter, QPointF(px, py), size, color)
			else:
				top, end = max(-reach, py), min(reach, py + 11 * v + hard * 6)
				if end - top > 2:
					self._line(painter, QPointF(px, top), QPointF(px - 1.5, end), 2.2, withAlpha(color, .6 * v))

	def _wind(self) -> tuple:
		speed, gust, way = self._reading().now or 0.0, self._number('gust'), self._number('direction')
		shake = math.sin(self._flow * 7) * .6 + math.sin(self._flow * 16) * .3
		return speed, way, None if way is None else compass(way + shake * (1 + clamp(((gust or speed) - speed) / 25) * 7 if speed > 0 else 0))

	def _windInk(self, painter: QPainter) -> None:
		speed, way, pointer = self._wind()
		color = mix(self._color(), QColor('#ffffff'), 0 if self.day else .3)
		if way is not None and speed > 0:
			inner = R - 20
			painter.save()
			painter.rotate(math.degrees(compass(way)) + 180)
			for i, (_, start, v) in enumerate(DROPS[:9]):
				y = (i - 4) * 16.5 + math.sin(i * 9) * 5
				reach = math.sqrt(max(0.0, inner ** 2 - y ** 2))
				x = ((start + self._flow * (.6 + v * .5)) % 1) * 2.6 * inner - 1.3 * inner
				a, b = max(-reach, x), min(reach, x + 10 + speed * 2.4)
				if b - a > 2:
					self._line(painter, QPointF(a, y), QPointF(b, y), 2.2, withAlpha(color, .5 * clamp(speed / 9, .35)))
			painter.restore()
		for i in range(72):
			big, angle = i % 18 == 0, compass(i * 5)
			near = 0.0 if pointer is None else math.exp(-((((angle - pointer + TAU * 1.5) % TAU - TAU / 2) / .3) ** 2))
			shade = self.ink() if big else mix(self.ink(.6 if i % 6 == 0 else .3), color, near)
			length = (12 if big else 8) + near * (4 + min(speed, 40) * .45)
			self._line(painter, on(angle, R + 8), on(angle, R + 8 - length), 3.4 if big else 2.4, shade)
		if pointer is not None:
			tip = R - 24 - min(speed, 40) * .3
			painter.save()
			painter.rotate(math.degrees(pointer))
			red = self.token('bad')
			painter.setPen(QPen(red, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
			painter.setBrush(red)
			painter.drawPolygon(QPolygonF([QPointF(tip, 0), QPointF(tip + 13, -7), QPointF(tip + 13, 7)]))
			painter.restore()

	def _levelInk(self, painter: QPainter) -> None:
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.setPen(QPen(self.ink(.18), 3))
		painter.drawEllipse(QPointF(0, 0), R + 4, R + 4)
		if (now := self._reading().now) is None:
			return
		share, r = self._share(now), R - 1
		if share <= 0:
			return
		color, top = self._colorAt(share) if self._scale else self._color(), r * (1 - 2 * share)
		circle = QPainterPath()
		circle.addEllipse(QPointF(0, 0), r, r)
		still = clamp(min(share, 1 - share) * 12)  # no waves in a full or an empty one
		for k in (0, 1):
			surface = [QPointF(-r, r)]
			for i in range(-int(r), int(r) + 7, 6):
				wave = math.sin(i / 24 + self._flow * (1.1 if k else -.9) + k * 2) * 2.6 + math.sin(i / 11 - self._flow * 1.5)
				surface.append(QPointF(i, top + wave * still))
			surface.append(QPointF(r, r))
			liquid = QPainterPath()
			liquid.addPolygon(QPolygonF(surface))
			liquid.closeSubpath()
			depth = QLinearGradient(0, top - 10, 0, r)
			depth.setColorAt(0, withAlpha(color, .95) if k else withAlpha(mix(color, QColor('#ffffff'), .3), .5))
			depth.setColorAt(1, withAlpha(mix(color, QColor('#ffffff' if self.day else '#000000'), .4), .95))
			painter.fillPath(liquid.intersected(circle), depth)

	def _swell(self):
		data = self._reading()
		if data.now is None:
			return None, None, 0.0
		was = valueAt(data.times, data.values, self.now() - timedelta(hours=self._past)) if self._past > 0 else None
		return self._share(data.now), None if was is None else self._share(was), 0.0 if was is None else data.now - was

	def _swellTicks(self, painter: QPainter, lit: bool) -> None:
		here, was, change = self._swell()
		low, high = self._limits()
		slack = .015 * (high - low)
		tone = self.token('warn') if change < -slack else self.token('info', 'accent') if change > slack else self.ink()
		if self._colorName or self._scale:
			tone = self._colorAt(here or 0)
		for i in range(61):
			share = i / 60
			near = 0.0 if here is None else math.exp(-(((share - here) * SPAN / .17) ** 2))
			run = was is not None and min(here, was) - .005 <= share <= max(here, was) + .005
			if (run or near > .3) is not lit:
				continue
			angle = START + SPAN * share
			color = withAlpha(tone, 1 if run else near) if lit else self.ink(.7 if i % 10 == 0 else .3)
			self._line(painter, on(angle, R + 9), on(angle, R - near * 17), 2.6 + near * 1.8, color)

	def _swellInk(self, painter: QPainter) -> None:
		self._swellTicks(painter, False)

	def _swellLight(self, painter: QPainter) -> None:
		self._swellTicks(painter, True)

	def _specksLight(self, painter: QPainter) -> None:
		now = self._reading().now
		if now is None:
			return self._track(painter)
		share = self._share(now)
		painter.fillPath(self._band(START, START + SPAN, START + SPAN * share), self._sweep())
		self._bead(painter, share)

	def _specksInk(self, painter: QPainter) -> None:
		if (now := self._reading().now) is None:
			return
		restless, t = self._share(now) * 5, self._flow
		for i, (x, y, ring) in enumerate(SPECKS):
			breath = .5 + .5 * math.sin(t * 1.9 - ring * 1.15)
			at = QPointF(x * 9.5 + math.sin(t * 3.1 + i * 7) * restless, y * 9.5 - 48 + math.cos(t * 2.7 + i * 5) * restless)
			self._dot(painter, at, 1.3 + breath * 1.7, self.ink(.3 + .7 * breath))

	def _raysInk(self, painter: QPainter) -> None:
		share = self._share(self._reading().now or 0)
		color = mix(self.ink(.45), self._color(), share * 6)
		for i in range(36):
			angle = i / 36 * TAU - TAU / 4
			shimmer = 1 + .1 * math.sin(self._flow * 1.9 + i * 1.7) + .07 * math.sin(self._flow * 3.2 - i * 2.3)
			length = share * 36 * (.72 if i % 2 else 1) * shimmer
			self._line(painter, on(angle, 74), on(angle, 74.01 + length), 5, color)

	def _flightLight(self, painter: QPainter) -> None:
		bearing, distance, heading = (number(self.current(name)) for name in ('bearing', 'distance', 'heading'))
		share = None
		if None not in (bearing, distance, heading):
			_, far = self._limits()
			share = clamp((alongTrack(bearing, distance, heading)[0] / far + 1) / 2)
		color = mix(self._color(), QColor('#ffffff'), 0 if self.day else .25)
		for i in range(33):
			at = i / 32
			if share is not None and abs(at - share) * SPAN < .15:
				continue
			flown = share is not None and at < share
			self._dot(painter, on(START + SPAN * at, R), 3.4 if flown else 2.8, color if flown else self.ink(.32))
		if share is not None:
			angle = START + SPAN * share
			painter.save()
			painter.translate(on(angle, R))
			painter.rotate(math.degrees(angle) + 180)
			painter.scale(1.32, 1.32)
			painter.setPen(QPen(self.ink(), .8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
			painter.setBrush(self.ink())
			painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in PLANE] + [QPointF(-x, y) for x, y in reversed(PLANE[1:-1])]))
			painter.restore()

	# -- settings --

	@StateProperty(key='style', default='ring', allowNone=False, sortOrder=0, after=_rekey)
	def style(self) -> str:
		return self._style

	@style.setter
	def style(self, value: str):
		self._style = oneOf('style', str(value).lower(), STYLES)

	@StateProperty(key='key', default=None, after=_rekey)
	def key(self) -> Optional[str]:
		"""The reading, a key or an expression; each style has one of its own when unset."""
		return self._key

	@key.setter
	def key(self, value: Optional[str]):
		self._key = value

	@StateProperty(key='min', default=None, after=Instrument.changed)
	def minimum(self) -> Optional[float]:
		return self._min

	@minimum.setter
	def minimum(self, value: Optional[float]):
		self._min = None if value is None else float(value)

	@StateProperty(key='max', default=None, after=Instrument.changed)
	def maximum(self) -> Optional[float]:
		return self._max

	@maximum.setter
	def maximum(self, value: Optional[float]):
		self._max = None if value is None else float(value)

	@StateProperty(key='scale', default=None, after=Instrument.changed)
	def scale_(self) -> str | dict:
		"""Colour by value: a theme scale (`$temperature`) or a gradient."""
		return self._scale

	@scale_.setter
	def scale_(self, value: Any):
		if value is not None:
			BoundColor({'scale': value, 'of': 'value'})  # a misspelt scale fails here, with its reason
		self._scale = value

	@StateProperty(key='color', default=None, after=Instrument.changed)
	def colorName(self) -> Optional[str]:
		"""A theme colour's name; each style has one of its own when unset."""
		return self._colorName

	@colorName.setter
	def colorName(self, value: Optional[str]):
		self._colorName = None if value is None else str(value).lstrip('$')

	@StateProperty(key='range', default=True, allowNone=False, after=Instrument.changed)
	def range_(self) -> bool:
		"""`ring`: show today's low to high. False fills the ring from `min`."""
		return self._range

	@range_.setter
	def range_(self, value: bool):
		self._range = bool(value)

	@StateProperty(key='past', default=3.0, allowNone=False, after=Instrument.changed)
	def past(self) -> float:
		"""`swell`: how many hours back the lit run reaches; 0 for none."""
		return self._past

	@past.setter
	def past(self, value: float):
		self._past = max(0.0, float(value))

	@StateProperty(key='fps', default=12.0, allowNone=False, after=Instrument.changed)
	def fps(self) -> float:
		return self._fps

	@fps.setter
	def fps(self, value: float):
		self._fps = clamp(float(value), 0.0, 60.0)

	@StateProperty(key='aircraft', default=1, allowNone=False, after=_rekey)
	def aircraft(self) -> int:
		"""`flight`: which aircraft, 1 being the nearest."""
		return self._aircraft

	@aircraft.setter
	def aircraft(self, value: int):
		self._aircraft = max(1, int(value))

	@StateProperty(key='rate', default=RATE_KEY, after=_rekey)
	def rate(self) -> Optional[str]:
		return self._rate

	@rate.setter
	def rate(self, value: Optional[str]):
		self._rate = value

	@StateProperty(key='snow', default=SNOW_KEY, after=_rekey)
	def snow(self) -> Optional[str]:
		return self._snow

	@snow.setter
	def snow(self, value: Optional[str]):
		self._snow = value

	@StateProperty(key='gust', default=GUST_KEY, after=_rekey)
	def gust(self) -> Optional[str]:
		return self._gust

	@gust.setter
	def gust(self, value: Optional[str]):
		self._gust = value

	@StateProperty(key='direction', default=DIRECTION_KEY, after=_rekey)
	def direction(self) -> Optional[str]:
		return self._direction

	@direction.setter
	def direction(self, value: Optional[str]):
		self._direction = value

	@StateProperty(key='sunrise', default=SUNRISE_KEY, after=_rekey)
	def sunrise(self) -> Optional[str]:
		return self._sunrise

	@sunrise.setter
	def sunrise(self, value: Optional[str]):
		self._sunrise = value

	@StateProperty(key='sunset', default=SUNSET_KEY, after=_rekey)
	def sunset(self) -> Optional[str]:
		return self._sunset

	@sunset.setter
	def sunset(self, value: Optional[str]):
		self._sunset = value
