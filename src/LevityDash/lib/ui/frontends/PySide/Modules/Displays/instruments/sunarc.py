"""`type: sun-arc`: the day's sun on its arc over the horizon, with how long until it rises or sets.

```yaml
- type: sun-arc
  geometry: {x: 0, y: 0, width: 100%, height: 100%}   # the whole slab
  sunrise: environment.light.sunrise   # today's, a time or epoch seconds
  sunset: environment.light.sunset
  clock: 12                            # 12 (no am/pm) or 24
```

When neither key answers, the times come from the Astronomy plugin's reckoning for `[Location]`.
"""
from datetime import datetime, timedelta
from math import cos, pi
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen

from LevityDash.lib.config import userConfig
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import number

__all__ = ['SunArc', 'asTime', 'daylight', 'readout', 'clockText']

SUNRISE_KEY = 'environment.light.sunrise'
SUNSET_KEY = 'environment.light.sunset'


def asTime(value, zone=None) -> Optional[datetime]:
	"""An aware datetime from a datetime or epoch seconds (bare or a measurement); None for anything else."""
	if isinstance(value, datetime):
		return value.astimezone(zone)
	if (seconds := number(value)) is None or not 1e8 < seconds < 1e11:
		return None
	return datetime.fromtimestamp(seconds).astimezone(zone)


def daylight(rise: Optional[datetime], sunset: Optional[datetime], now: datetime):
	"""(sunrise, sunset) moved onto `now`'s date, or None. A source can be a day behind or ahead."""
	if rise is None or sunset is None:
		return None
	rise, sunset = (t.astimezone(now.tzinfo) for t in (rise, sunset))
	rise += timedelta(days=(now.date() - rise.date()).days)
	sunset += timedelta(days=(now.date() - sunset.date()).days)
	return (rise, sunset) if rise < sunset else None


def readout(rise: datetime, sunset: datetime, now: datetime):
	"""([(number, unit letters), ...], words, is the sun up)."""
	if now < rise:
		left, words, up = rise - now, 'until sunrise', False
	elif now < sunset:
		left, words, up = sunset - now, 'of sun left', True
	else:
		left, words, up = rise + timedelta(days=1) - now, 'until sunrise', False
	hours, minutes = divmod(max(0, int(left.total_seconds() // 60)), 60)
	parts = [(str(hours), 'h'), (str(minutes), 'm')] if hours else [(str(minutes), 'min')]
	return parts, words, up


def clockText(when: datetime, clock: int = 12) -> str:
	hour = when.hour if clock == 24 else (when.hour % 12 or 12)
	return f'{hour}:{when.minute:02d}'


def _hours(when: datetime) -> float:
	return when.hour + when.minute / 60 + when.second / 3600


class SunArc(Instrument, tag='sun-arc'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._sunrise, self._sunset = SUNRISE_KEY, SUNSET_KEY
		self._clock = 12
		self._reckoned = None
		super().__init__(*args, **kwargs)

	def connectReadings(self) -> None:
		self.followNow('rise', self._sunrise)
		self.followNow('set', self._sunset)

	def _rekey(self):
		self.connectReadings()
		self.changed()

	def _reckon(self, now: datetime):
		if self._reckoned is None or self._reckoned[0] != now.date():
			try:
				from LevityDash.lib.plugins.builtin.Astronomy import _sunTimes
				times = _sunTimes(float(userConfig.lat), float(userConfig.lon), now)
			except Exception:  # noqa: BLE001 - no location, no ephem
				times = (None, None)
			self._reckoned = now.date(), times
		return self._reckoned[1]

	def _state(self):
		"""(now, (rise, sunset) or None), all in the configured zone."""
		now = self.now()
		try:
			zone = userConfig.tz
		except Exception:  # noqa: BLE001
			zone = None
		if zone is not None:
			now = now.astimezone(zone)
		rise, sunset = asTime(self.current('rise'), now.tzinfo), asTime(self.current('set'), now.tzinfo)
		if rise is None or sunset is None:
			rise, sunset = self._reckon(now)
		return now, daylight(rise, sunset, now)

	def _layout(self, painter: QPainter, rect: QRectF):
		"""Shrink for a slab smaller than the reference's, then the horizon, the hour axis and the sun's curve."""
		k = max(.01, min(1.0, rect.width() / 260, rect.height() / 170))
		painter.scale(k, k)
		area = QRectF(rect.x() / k, rect.y() / k, rect.width() / k, rect.height() / k)
		horizon = area.top() + area.height() * .68
		tall = area.height() / 188

		def x(hour):
			return area.left() + 14 + hour / 24 * (area.width() - 28)

		return area, horizon, tall, x

	@staticmethod
	def _curve(times, horizon: float, tall: float):
		rise, sunset = (_hours(t) for t in times)
		middle, cz = (rise + sunset) / 2, cos((sunset - rise) / 24 * pi)
		cz = max(-.98, min(.98, cz))

		def y(hour):
			e = cos((hour - middle) / 12 * pi) - cz
			return horizon - (e / (1 - cz) * 50 if e > 0 else e / (1 + cz) * 42) * tall

		return rise, sunset, y

	@staticmethod
	def _arc(x, y, rise, sunset) -> QPainterPath:
		path = QPainterPath()
		for i in range(91):
			q = rise + (sunset - rise) * i / 90
			point = QPointF(x(q), y(q))
			path.lineTo(point) if i else path.moveTo(point)
		return path

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		area, horizon, tall, x = self._layout(painter, rect)
		now, times = self._state()
		painter.fillRect(QRectF(area.left(), horizon - .5, area.width(), 1), self.ink(.30))
		if times is None:
			return
		rise, sunset, y = self._curve(times, horizon, tall)
		parts, words, up = readout(*times, now)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(self.ink(.34))
		for i in range(49):
			q = i / 2
			if q < rise - .2 or q > sunset + .2:
				painter.drawEllipse(QPointF(x(q), y(q)), 1.15, 1.15)
		if not (up or self.day):
			painter.strokePath(self._arc(x, y, rise, sunset), QPen(self.ink(.30), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
		h = _hours(now)
		bead = QPointF(x(h), y(h))
		painter.setBrush(self.ink(.08))
		painter.setPen(QPen(self.token('warm') if up else self.ink(.6), 1.3))
		painter.drawEllipse(bead, 14, 14)
		if not up:
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(self.ink(.8))
			painter.drawEllipse(bead, 4.5, 4.5)

		self._readout(painter, area, parts, words)
		for when, hour in ((times[0], rise), (times[1], sunset)):
			text = clockText(when, self._clock)
			half = self.textWidth(text, 15, 500) / 2
			at = max(area.left() + 4 + half, min(area.right() - 4 - half, x(hour)))
			self.text(painter, text, at, area.bottom() - 22, 15, 500, self.ink(.66 if self.day else .62), 'center')

	def _readout(self, painter: QPainter, area: QRectF, parts, words: str) -> None:
		baseline = area.top() + 52
		at = area.left() + 25
		for value, unit in parts:
			at += self.text(painter, value, at, baseline, 36, 350, self.ink(.96)) + 2
			at += self.text(painter, unit, at, baseline, 18, 450, self.ink(.96)) + 8
		right = area.right() - 26
		if right - self.textWidth(words, 18, 450) < at + 2:
			baseline += 22  # a narrow slab: the words go under the number
		self.text(painter, words, right, baseline, 18, 450, self.ink(.66 if self.day else .62), 'right')

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		area, horizon, tall, x = self._layout(painter, rect)
		now, times = self._state()
		if times is None:
			return
		rise, sunset, y = self._curve(times, horizon, tall)
		up = readout(*times, now)[2]
		if not (up or self.day):
			return
		arc = self._arc(x, y, rise, sunset)
		under = QPainterPath(arc)
		under.closeSubpath()
		wash = QLinearGradient(0, horizon - 50 * tall, 0, horizon)
		# the reference's own sunlight: warmer than the `warm` token, and gone at the horizon
		wash.setColorAt(0, QColor(255, 178, 96, 115))
		wash.setColorAt(1, QColor(255, 170, 90, 0))
		painter.fillPath(under, wash)
		painter.strokePath(arc, QPen(self.token('warm'), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
		h = _hours(now)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QColor('#ff9d2e' if self.day else '#fff3dc'))  # the reference's sun
		painter.drawEllipse(QPointF(x(h), y(h)), 6.5, 6.5)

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

	@StateProperty(key='clock', default=12, allowNone=False, after=Instrument.changed)
	def clock(self) -> int:
		return self._clock

	@clock.setter
	def clock(self, value: int):
		self._clock = 24 if int(value) == 24 else 12
