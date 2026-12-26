"""`type: outlook`: the next two days: the temperature as a lit line over a wash of its own light, rain as a curtain.

```yaml
- {type: outlook, geometry: {x: 3%, y: 57%, width: 38%, height: 39%}}
```

- `key`: a temperature (`environment.temperature.temperature`)
- `rain`: a precipitation rate (`environment.precipitation.precipitation`)
- `past`: hours behind now shown, dimmed (5)
- `hours`: hours ahead (43)

Cover the whole slab with it. Where data is missing the line breaks; no label is drawn over another, one that will not fit
is left out.
"""
from datetime import datetime, timedelta
from math import sin, sqrt
from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, withAlpha
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.forecastdata import (
	fahrenheit, heat, millimetres, Samples, shown, tint,
)

__all__ = ['Outlook']

PAD = 26
FIRST = 40
#: The clock is rounded to this many seconds, so the wash and the line are remade a few times an hour, not every paint.
STEP = 300
#: Wash pixels per design unit: it is blurred, so half is plenty.
WASH = 0.5
TRACE = .05


def _blur(a: np.ndarray, sigma: float) -> np.ndarray:
	"""A separable gaussian over a 2D array, its edges held."""
	radius = max(1, int(sigma * 3))
	kernel = np.exp(-np.arange(-radius, radius + 1) ** 2 / (2 * sigma * sigma))
	kernel /= kernel.sum()
	for axis in (0, 1):
		pad = [(0, 0), (0, 0)]
		pad[axis] = (radius, radius)
		# above and below is bare glass; left and right the light carries on past the picture
		padded = np.pad(a, pad, mode='constant' if axis == 0 else 'edge')
		windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * radius + 1, axis=axis)
		a = windows @ kernel
	return a


class Outlook(Instrument, tag='outlook'):
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._key = 'environment.temperature.temperature'
		self._rain = 'environment.precipitation.precipitation'
		self._past = 5.0
		self._hours = 43.0
		self._version = 0
		self._data = None
		self._model = None
		super().__init__(*args, **kwargs)
		# the clock only moves the picture on; `changed` would throw the data away every minute
		self._tick.timeout.disconnect()
		self._tick.timeout.connect(self._moved)

	def _moved(self):
		Instrument.changed(self)

	def connectReadings(self) -> None:
		self.follow('temperature', self._key)
		self.follow('rain', self._rain)

	def changed(self, *args):
		self._data = None
		self._version += 1
		super().changed()

	def _reconnect(self):
		self.connectReadings()
		self.changed()

	def data(self):
		"""(temperature shown, temperature F, rain mm/h)."""
		if self._data is None:
			series = self.series('temperature')
			self._data = Samples(series, shown), Samples(series, fahrenheit), Samples(self.series('rain'), millimetres, onTheHour=True)
		return self._data

	def model(self, rect: QRectF) -> 'Model':
		now = self.now().timestamp() // STEP * STEP
		key = (rect.getRect(), now, self._version, theme.active().name, self.day)
		if self._model is None or self._model.key != key:
			self._model = Model(self, rect, now, key)
		return self._model

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		# the line's segments are shorter than the pen is wide, where round joins leave small knots: both lines bevel
		m = self.model(rect)
		painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
		if m.wash is not None:
			painter.drawImage(m.washRect, m.wash)
		for bar, fade, alpha in m.curtain:
			painter.setOpacity(alpha)
			painter.fillRect(bar, fade)
		painter.setOpacity(1.0)
		if m.fade is not None:
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.setPen(QPen(m.fade, 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.BevelJoin))
			painter.drawPath(m.ahead)

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		m = self.model(rect)
		if m.empty:
			return
		painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.setPen(QPen(self.ink(.34), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.BevelJoin))
		painter.drawPath(m.behind)
		for x, tall, major in m.ticks:
			painter.fillRect(QRectF(x - .6, rect.bottom() - 54 * m.k, 1.2, (8 if tall else 5) * m.k), self.ink(.5 if tall else .18))
		if m.now is not None:
			x = m.now.x()
			painter.fillRect(QRectF(x - .6, rect.top() + (FIRST + 16) * m.k, 1.2, rect.height() - (FIRST + 72) * m.k), self.ink(.30))
		colours = {'strong': self.ink(.96), 'muted': self.token('muted')}
		for label in m.labels:
			self.text(painter, label.words, label.x, label.baseline, label.size, label.weight, colours[label.color], label.align)
		if m.now is not None:
			# the bead's face and rim are the reference's literals: it has to read on any line colour
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(self.ink(.14))
			painter.drawEllipse(m.now, 13, 13)
			painter.setBrush(QColor('#ffffff' if self.day else '#f6fffd'))
			painter.setPen(QPen(QColor('#2b3638' if self.day else '#0b1212'), 2))
			painter.drawEllipse(m.now, 6.5, 6.5)

	# -- settings --

	@StateProperty(key='key', default='environment.temperature.temperature', allowNone=False, after=_reconnect)
	def readingKey(self) -> str:
		return self._key

	@readingKey.setter
	def readingKey(self, value: str):
		self._key = value

	@StateProperty(key='rain', default='environment.precipitation.precipitation', allowNone=False, after=_reconnect)
	def rainKey(self) -> str:
		return self._rain

	@rainKey.setter
	def rainKey(self, value: str):
		self._rain = value

	@StateProperty(key='past', default=5.0, allowNone=False, after=changed)
	def pastHours(self) -> float:
		return self._past

	@pastHours.setter
	def pastHours(self, value: float):
		self._past = max(0.0, float(value))

	@StateProperty(key='hours', default=43.0, allowNone=False, after=changed)
	def hoursAhead(self) -> float:
		return self._hours

	@hoursAhead.setter
	def hoursAhead(self, value: float):
		self._hours = max(6.0, float(value))


class Label:
	def __init__(self, words, x, baseline, size, weight, color, align, width):
		self.words, self.x, self.baseline, self.size, self.weight, self.color, self.align = words, x, baseline, size, weight, color, align
		left = x - {'left': 0, 'center': width / 2, 'right': width}[align]
		#: capitals and digits only: nothing here hangs below the line by more than a fraction
		self.box = QRectF(left, baseline - size * .74, width, size * .80)


class Model:
	"""Everything the outlook draws for one size, one moment and one set of data."""

	def __init__(self, item: Outlook, rect: QRectF, now: float, key):
		self.key = key
		self.item = item
		self.rect = rect
		self.k = min(1.0, rect.height() / 350)
		self.nowStamp = now
		self.start = now - item._past * 3600
		self.end = now + item._hours * 3600
		self.values, self.degrees, self.rain = item.data()
		self.ticks, self.labels, self.curtain = [], [], []
		self.wash = self.washRect = self.fade = self.now = None
		self.behind, self.ahead = QPainterPath(), QPainterPath()
		self.empty = not len(self.values) and not len(self.rain)
		if self.empty:
			return
		self._smooth()
		self._lines()
		self._curtain()
		self._ticks()
		self._labels()

	def x(self, stamp):
		return self.rect.left() + (stamp - self.start) / (self.end - self.start) * self.rect.width()

	def y(self, value):
		lo, hi = self.range
		return self.bottom - ((value - lo) / (hi - lo) if hi > lo else .5) * (self.bottom - self.top)

	def _smooth(self):
		"""The line every quarter hour, each unbroken stretch smoothed on its own (and held at its ends)."""
		self.top = self.rect.top() + 106 * self.k
		self.bottom = self.rect.bottom() - 104 * self.k
		offsets = np.arange(-3.0, 3.01, .25)
		weights = np.exp(-offsets ** 2 / 1.3)
		weights /= weights.sum()
		stamps = np.asarray(self.values.stamps)
		shownValues, degrees = np.asarray(self.values.values), np.asarray(self.degrees.values)
		#: per stretch: (stamps, smoothed shown values, smoothed F)
		self.stretches = []
		for first, last in self.values.runs():
			a, b = max(first, self.start), min(last, self.end + 1800)
			if b <= a:
				continue
			# on the quarter hour, so the line does not crawl as the clock moves
			grid = np.arange(np.ceil(a / 900) * 900, b + 1, 900)
			grid = np.unique(np.concatenate(([a], grid, [self.nowStamp] if a < self.nowStamp < b else [], [b])))
			inside = (stamps >= first) & (stamps <= last)
			sample = np.clip(grid[:, None] + offsets * 3600, first, last)
			self.stretches.append((
				grid,
				np.interp(sample, stamps[inside], shownValues[inside]) @ weights,
				np.interp(sample, self.degrees.stamps, degrees) @ weights,
			))
		on = [v[(g >= self.start) & (g <= self.end)] for g, v, _ in self.stretches]
		on = np.concatenate(on) if on else np.array([])
		self.range = (float(on.min()), float(on.max())) if on.size else (0.0, 1.0)

	def smoothed(self, stamp) -> Optional[tuple[float, float]]:
		"""(shown, F) on the smooth line at `stamp`, or None where there is none."""
		for grid, values, degrees in self.stretches:
			if grid[0] <= stamp <= grid[-1]:
				return float(np.interp(stamp, grid, values)), float(np.interp(stamp, grid, degrees))
		return None

	def _lines(self):
		self.futures = []
		for grid, values, degrees in self.stretches:
			for path, keep in ((self.behind, grid <= self.nowStamp), (self.ahead, grid >= self.nowStamp)):
				points = [QPointF(self.x(t), self.y(v)) for t, v in zip(grid[keep], values[keep])]
				if len(points) < 2:
					continue
				path.moveTo(points[0])
				for point in points[1:]:
					path.lineTo(point)
				if path is self.ahead:
					self.futures.append((grid[keep], values[keep], degrees[keep]))
		if here := self.smoothed(self.nowStamp):
			self.now = QPointF(self.x(self.nowStamp), self.y(here[0]))
		if not self.futures:
			return
		first, last = self.futures[0][0][0], self.futures[-1][0][-1]
		last = min(last, self.end)
		if last <= first:
			return
		self.fade = QLinearGradient(self.x(first), 0, self.x(last), 0)
		self.colorStops = []
		for i in range(25):
			t = first + (last - first) * i / 24
			here = self.smoothed(t) or self.smoothed(min(self.futures, key=lambda f: abs(f[0][0] - t))[0][0])
			self.fade.setColorAt(i / 24, tint(here[1], self.item.day))
			self.colorStops.append((self.x(t), heat(here[1])))
		self._washImage()

	def _washImage(self):
		"""The line's own light falling under it: nine sheets of it stacked, then blurred, made small and scaled up."""
		margin = 24.0
		rect = self.rect
		width, height = int((rect.width() + 2 * margin) * WASH) + 2, int((rect.height() + 2 * margin) * WASH) + 2
		x = (np.arange(width) + .5) / WASH - margin + rect.left()
		y = (np.arange(height) + .5) / WASH - margin + rect.top()
		line = np.full(width, np.nan)
		reach = np.zeros(width)
		for grid, values, _ in self.futures:
			xs = np.array([self.x(t) for t in grid])
			ys = np.array([self.y(v) for v in values])
			# how much of each column the stretch covers, so its ends are not stair steps
			cover = np.clip(np.minimum(x + .5 / WASH, xs[-1]) - np.maximum(x - .5 / WASH, xs[0]), 0, 1 / WASH) * WASH
			inside = cover > reach
			line[inside] = np.interp(x[inside], xs, ys)
			reach = np.maximum(reach, cover)
		depth = y[:, None] - np.nan_to_num(line)[None, :]
		sheet = .040 if self.item.day else .030
		under = np.clip(depth * WASH + .5, 0, 1)
		clear = np.ones((height, width))
		for n in range(1, 10):
			foot = 3 + (n / 9) ** 1.6 * 105 * self.k
			clear *= 1 - sheet * under * np.clip((foot - depth) * WASH + .5, 0, 1)
		alpha = _blur((1 - clear) * reach[None, :], 7 * WASH)
		stops = np.array([s[0] for s in self.colorStops])
		rgb = np.array([s[1].getRgbF()[:3] for s in self.colorStops])
		column = np.stack([np.interp(x, stops, rgb[:, c]) for c in range(3)], axis=-1)
		pixels = np.empty((height, width, 4))
		pixels[..., :3] = column[None, :, :] * alpha[..., None]
		pixels[..., 3] = alpha
		data = np.ascontiguousarray((pixels * 255 + .5).astype(np.uint8))
		self.wash = QImage(data.data, width, height, width * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
		self.washRect = QRectF(rect.left() - margin, rect.top() - margin, width / WASH, height / WASH)

	def _curtain(self):
		water = self.item.token('water')
		clear = withAlpha(water, 0)
		foot = self.rect.bottom() - 62 * self.k
		midnight = datetime.fromtimestamp(self.nowStamp).replace(hour=0, minute=0, second=0).timestamp()
		t = self.nowStamp
		while t < self.end:
			rate = self.rain.hour(t)
			if rate is not None and rate >= TRACE:
				i = (t - midnight) / 3600
				tall = (10 + 66 * sqrt(min(1.0, rate / 9.4))) * (.74 + .26 * sin(i * 9.7) * sin(i * 23.1)) * self.k
				fade = QLinearGradient(0, foot - tall, 0, foot)
				fade.setColorAt(0, clear)
				fade.setColorAt(1, water)
				self.curtain.append((QRectF(self.x(t) - 1, foot - tall, 2, tall), fade, .45 + .50 * min(1.0, rate / 5)))
			t += .22 * 3600

	def _hourTimes(self):
		when = datetime.fromtimestamp(self.start).astimezone()
		when = when.replace(minute=0, second=0, microsecond=0)
		while when.timestamp() < self.end:
			if when.timestamp() >= self.start:
				yield when.timestamp(), datetime.fromtimestamp(when.timestamp()).hour
			when += timedelta(hours=1)

	def _add(self, words, x, baseline, size, weight, color, align='left') -> bool:
		"""Place a label unless it would touch another or leave the slab."""
		label = Label(words, x, baseline, size, weight, color, align, self.item.textWidth(words, size, weight))
		if label.box.left() < self.rect.left() + 4 or label.box.right() > self.rect.right() - 4:
			return False
		if label.box.top() < self.rect.top() + 4 or label.box.bottom() > self.rect.bottom() - 4:
			return False
		if any(label.box.adjusted(-6, -3, 6, 3).intersects(other.box) for other in self.labels):
			return False
		self.labels.append(label)
		return True

	def _ticks(self):
		k, rect, pad = self.k, self.rect, PAD * self.k
		for stamp, hour in self._hourTimes():
			x = self.x(stamp)
			if x < rect.left() + pad or x > rect.right() - pad:
				continue
			six = hour % 6 == 0
			self.ticks.append((x, six, hour % 12 == 0))
			if six:
				words = '12a' if hour == 0 else f'{hour}a' if hour < 12 else '12p' if hour == 12 else f'{hour - 12}p'
				self._add(words, x, rect.bottom() - (PAD - 4) * k, 15 * k, 500 if hour % 12 == 0 else 450, 'strong' if hour == 12 else 'muted', 'center')

	def _days(self):
		"""(day, its part of the slab as two stamps) for every local day in view."""
		today = datetime.fromtimestamp(self.nowStamp).date()
		day = datetime.fromtimestamp(self.start).date()
		while True:
			start = datetime.combine(day, datetime.min.time()).timestamp()
			end = datetime.combine(day + timedelta(days=1), datetime.min.time()).timestamp()
			if start >= self.end:
				return
			if day >= today:
				yield day, day == today, max(start, self.start), min(end, self.end)
			day += timedelta(days=1)

	def _labels(self):
		k, rect, pad = self.k, self.rect, PAD * self.k
		baseline = rect.top() + FIRST * k
		right = rect.right() - pad
		edge = rect.left() + pad
		for day, today, a, b in self._days():
			if not today and self.x(b) - self.x(a) <= 104:
				continue
			words = 'Today' if today else f'{day:%A}'
			x = max(rect.left() + pad if a <= self.start else self.x(a), edge)
			width = self.item.textWidth(words, 18 * k, 500)
			if x + width > right:
				continue
			if self._add(words, x, baseline, 18 * k, 500, 'strong' if today else 'muted'):
				edge = x + width + 20 * k
		if not len(self.values):
			return
		hourly = list(zip(self.values.stamps, self.values.values))
		soon = self.nowStamp + 4 * 3600
		for _, _, a, b in self._days():
			day = [(t, v) for t, v in hourly if max(a, soon) <= t < min(b, self.end - 2 * 3600)]
			if not day or b - a <= 9 * 3600:
				continue
			t, value = max(day, key=lambda p: p[1])
			if t >= self.end - 3.5 * 3600 or not self._turns(t, 1):
				continue
			self._temperature(f'{round(value)}°', t, 32 * k, 350, 'strong', right - 22 * k)
		low = [(t, v) for t, v in hourly if soon <= t < self.end - 5 * 3600 and self.smoothed(t) is not None]
		if low:
			t, value = min(low, key=lambda p: self.smoothed(p[0])[0])
			if self._turns(t, -1):
				# above the valley, or under it when something is already there
				if not self._temperature(f'{round(value)}°', t, 22 * k, 400, 'muted', right):
					self._temperature(f'{round(value)}°', t, 22 * k, 400, 'muted', right, under=True)

	def _turns(self, stamp: float, sign: int) -> bool:
		"""True at a real peak (`sign` 1) or valley (-1), not where the line is only passing the edge of a day."""
		near = [self.smoothed(stamp + i * 900) for i in range(-12, 13)]
		if any(here is None for here in near):
			return False
		heights = [sign * here[0] for here in near]
		# the smoothed line may turn a little before or after the hour itself, but not three hours away
		return max(heights[1:-1]) >= max(heights[0], heights[-1])

	def _temperature(self, words, stamp, size, weight, color, rightmost, under=False) -> bool:
		"""A reading by the line at `stamp`: clear of the line, of other labels and of the edges, or not at all."""
		k = self.k
		half = self.item.textWidth(words, size, weight) / 2
		x = min(max(self.x(stamp), self.rect.left() + PAD * k + half), min(rightmost, self.rect.right() - PAD * k - half))
		y = self.y(self.smoothed(stamp)[0])
		baseline = y + 30 * k if under else y - 16 * k
		top, bottom = baseline - size * .74 - 3, baseline + 4
		for grid, values, _ in self.stretches:
			for t, v in zip(grid, values):
				if abs(self.x(t) - x) <= half + 3 and top < self.y(v) < bottom:
					return False
		return self._add(words, x, baseline, size, weight, color, 'center')
