"""`type: heatmap`: a grid of days (weeks across, weekdays down) or weekdays by hour, coloured by a
daily/hourly aggregate from the history store.

```yaml
- type: heatmap
  geometry: {x: 4%, y: 30%, width: 92%, height: 38%}
  key: garden.watered            # per day
  days: 180
  value: max                     # sum | avg | max | min | count | last
  scale: $series-1               # a sequential ramp in one hue; `comfort` for a centred scale
  layout: calendar               # calendar | hour-by-day
  week-start: monday
  months: true                   # month labels
  today: outline
  empty: hollow                  # a day with no data
```

The item queries the history store in the background (`history.aggregateInBackground`: one query for
the whole range, cached per completed day by the store) and reads the key's live value for today. A
missing day is a hollow square; a zero day is the lowest colour; today, still in progress, is drawn
at reduced opacity until the day ends. No history at all draws an empty grid outline with
`collecting`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem
from unitcorn import Measurement

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import Gradient, oklch, theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openCurrent
from LevityDash.lib.utils import shared
from qolkit import Unset

from .model import (
	DEFAULT_DAYS, DEFAULT_FN, DEFAULT_LAYOUT, DEFAULT_SCALE, HeatmapError, CalendarGrid, HourGrid,
	parseDays, parseDetail, parseEmpty, parseLayout, parseScale, parseToday, parseValue, parseWeekStart,
	calendarGrid, formatDays, formatValue, hourGrid, monthLabels, numberOf, streaks, streaksFromDates,
	weekdayLetters, windowStart, zoneOf,
)

__all__ = ['Heatmap', 'Snapshot']

log = LevityPluginLog.getChild('Heatmap')

_RAMP_LOW_MIX = 0.28
_RAMP_STOPS = (0.0, 0.25, 0.5, 0.75, 1.0)


def _rgba(color: QColor) -> tuple[float, float, float, float]:
	return (color.redF(), color.greenF(), color.blueF(), color.alphaF())


def _mix(a, b, t: float):
	t = 0.0 if t <= 0.0 else 1.0 if t >= 1.0 else float(t)
	rgb = oklch.mix_oklab(a[:3], b[:3], t)
	return (*rgb, a[3] + (b[3] - a[3]) * t)


class _Scale:
	"""A sequential ramp (`$series-1`, data domain) or a fixed gradient (`$load`, custom stops)."""

	def __init__(self, stops, mode: str = 'fixed', low: float = 0.0, high: float = 1.0, gradient=None):
		self.stops = sorted(((float(t), tuple(float(c) for c in rgba)) for t, rgba in stops), key=lambda row: row[0])
		self.mode = mode
		self.low = low
		self.high = high
		self.gradient = gradient
		self._resolved: dict = {}

	def _sample(self, t: float) -> QColor:
		t = 0.0 if t <= 0.0 else 1.0 if t >= 1.0 else float(t)
		if not self.stops:
			return QColor('#808080')
		if t <= self.stops[0][0]:
			rgba = self.stops[0][1]
		elif t >= self.stops[-1][0]:
			rgba = self.stops[-1][1]
		else:
			rgba = self.stops[-1][1]
			for (p0, c0), (p1, c1) in zip(self.stops, self.stops[1:]):
				if p0 <= t <= p1:
					f = (t - p0) / ((p1 - p0) or 1.0)
					rgba = _mix(c0, c1, f)
					break
		return QColor.fromRgbF(
			min(1.0, max(0.0, rgba[0])), min(1.0, max(0.0, rgba[1])),
			min(1.0, max(0.0, rgba[2])), min(1.0, max(0.0, rgba[3])),
		)

	@classmethod
	def fromGradient(cls, gradient: Gradient) -> '_Scale':
		items = sorted(gradient.as_list, key=lambda stop: float(stop.value))
		if not items:
			return cls([(0.0, (0.5, 0.5, 0.5, 1.0))])
		values = [float(stop.value) for stop in items]
		low, high = min(values), max(values)
		if high <= low:
			rgba = _rgba(items[0].color.QColor)
			return cls([(0.0, rgba), (1.0, rgba)], mode='fixed', low=low, high=low + 1.0, gradient=gradient)
		stops = (((value - low) / (high - low), _rgba(stop.color.QColor)) for value, stop in zip(values, items))
		return cls(stops, mode='fixed', low=low, high=high, gradient=gradient)

	@classmethod
	def ramp(cls, token: str) -> '_Scale':
		active = theme.active()
		stops = []
		for t in _RAMP_STOPS:
			# `mix by` is how far the colour moves toward the background: low values sit near it.
			share = round(1.0 - (_RAMP_LOW_MIX + (1.0 - _RAMP_LOW_MIX) * t), 4)
			rgba = active.resolve({'color': token, 'mix': {'with': '$background', 'by': share}}, 'colors')
			stops.append((t, tuple(channel / 255.0 for channel in rgba)))
		return cls(stops, mode='ramp', low=0.0, high=1.0)

	def _for(self, raw) -> '_Scale':
		if self.gradient is None or not self.gradient.hasUnits or not isinstance(raw, Measurement):
			return self
		cls = type(raw)
		if cls not in self._resolved:
			try:
				resolved = self.gradient.resolve(cls)
				self._resolved[cls] = self.fromGradient(resolved) if len(resolved) else self
			except Exception:  # noqa: BLE001 - a unit the gradient cannot place falls back to the gradient's own stops
				self._resolved[cls] = self
		return self._resolved[cls]

	def _inOwnUnit(self, raw) -> Optional[Measurement]:
		"""A measurement in the gradient's own unit (the temperature preset is in Celsius when its stops are bare)."""
		if not isinstance(raw, Measurement) or self.gradient is None:
			return None
		own = getattr(self.gradient.itemCls, '__item__', None)
		if not (isinstance(own, type) and issubclass(own, Measurement)):
			return None
		if isinstance(raw, own):
			return raw
		try:
			return own(raw)
		except Exception:  # noqa: BLE001 - a unit that cannot convert falls back to the raw number
			return None

	def colour(self, raw, number: float, lo: float, hi: float) -> QColor:
		scale = self._for(raw)
		if scale.mode == 'ramp':
			t = (number - lo) / (hi - lo) if hi > lo else 0.0
		else:
			if scale.gradient is not None and not scale.gradient.hasUnits:
				converted = scale._inOwnUnit(raw)
				if converted is not None:
					number = float(converted)
			t = (number - scale.low) / (scale.high - scale.low) if scale.high > scale.low else 0.0
		return scale._sample(t)

	def samples(self, lo: float, hi: float, count: int = 5) -> list[QColor]:
		if not count:
			return []
		if count == 1:
			return [self._sample(0.0)]
		return [self._sample(i / (count - 1)) for i in range(count)]


@dataclass
class Snapshot:
	"""Everything the painter needs, worked out once from the rows and settings."""
	layout: str = DEFAULT_LAYOUT
	calendar: Optional[CalendarGrid] = None
	hour: Optional[HourGrid] = None
	today: date = field(default_factory=date.today)
	loaded: bool = False
	collecting: bool = True
	lo: float = 0.0
	hi: float = 1.0
	current: int = 0
	longest: int = 0
	todayRaw: Any = None
	todayNumber: Optional[float] = None
	stale: bool = False
	staleAge: float = 0.0


@dataclass
class _Frame:
	grid: QRectF
	cell: float
	gap: float
	cols: int
	rows: int
	summary: QRectF
	legend: QRectF
	labelLeft: float
	labelTop: float


def _ageText(seconds: float) -> str:
	seconds = max(0.0, float(seconds))
	if seconds < 45:
		return 'just now'
	if seconds < 3600:
		return f'{max(1, int(round(seconds / 60)))} min ago'
	if seconds < 48 * 3600:
		return f'{int(round(seconds / 3600))} h ago'
	return f'{int(seconds / 86400)} d ago'


class Heatmap(Panel, tag='heatmap'):
	"""A grid of daily totals, or weekdays by hour, coloured from the history store."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._ready = False
		self._key = None
		self._days = DEFAULT_DAYS
		self._value = DEFAULT_FN
		self._layout = DEFAULT_LAYOUT
		self._weekStart = 0
		self._weekStartRaw = 'monday'
		self._months = True
		self._todayOutline = True
		self._todayRaw = 'outline'
		self._empty = 'hollow'
		self._detail = 'auto'
		self._staleRaw = '15m'
		self._staleAfter: Optional[float] = 900.0
		self._scaleSpec: Any = DEFAULT_SCALE
		self._scaleRaw: Any = DEFAULT_SCALE
		self._scale: Optional[_Scale] = None
		self._scaleNote: Optional[str] = None

		self._rows: list = []
		self._future = None
		self._generation = 0
		self._poll: Optional[QTimer] = None
		self._timer: Optional[QTimer] = None
		self._liveFeed = None
		self._liveRaw = None
		self._liveNumber: Optional[float] = None
		self._liveSeen: Optional[datetime] = None
		self._snap: Optional[Snapshot] = None
		self._paintError = None

		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._buildScale()
		self._timer = QTimer()
		self._timer.setInterval(60_000)
		self._timer.timeout.connect(self._tick)
		self._timer.start()
		self._poll = QTimer()
		self._poll.setInterval(50)
		self._poll.timeout.connect(self._pollFuture)
		self._ready = True
		self.signals.resized.connect(self._resized)
		theme.on_change(self._themeChanged, call_now=False)
		self._connect()

	# -- life -------------------------------------------------------------------------------

	@property
	def isEmpty(self) -> bool:
		# No data still draws the grid outline and `collecting`.
		return False

	def release(self):
		self._ready = False
		for timer in (getattr(self, '_timer', None), getattr(self, '_poll', None)):
			if timer is not None:
				timer.stop()
		self._future = None
		self._closeLive()

	def delete(self):
		self.release()
		super().delete()

	def _resized(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	def _themeChanged(self, *_):
		if getattr(self, '_ready', False):
			self._buildScale()
			self.update()

	def _tick(self):
		if not getattr(self, '_ready', False):
			return
		if self.scene() is None or not self.isVisible():
			return
		self._snap = None
		self._refresh()

	# -- data -------------------------------------------------------------------------------

	def _zone(self):
		try:
			from LevityDash.lib.plugins.history import _configuredZone
			value = _configuredZone()
		except Exception:  # noqa: BLE001
			value = None
		return zoneOf(value)

	def _closeLive(self):
		feed, self._liveFeed = self._liveFeed, None
		if feed is not None:
			try:
				feed.close()
			except Exception:  # noqa: BLE001
				pass

	def _connect(self):
		if not getattr(self, '_ready', False):
			return
		self._closeLive()
		self._liveRaw = None
		self._liveNumber = None
		self._liveSeen = None
		key = self._key
		if key:
			try:
				self._liveFeed = openCurrent(str(key), self._liveChanged)
			except Exception as error:  # noqa: BLE001 - a key with no source still draws its history
				log.debug(f'heatmap could not follow {key!r}: {error!r}')
		self._refresh()

	def _liveChanged(self, raw):
		if not getattr(self, '_ready', False):
			return
		self._liveRaw = raw
		self._liveNumber = numberOf(raw)
		self._liveSeen = shared.now()
		self._snap = None
		self.update()

	def _settingsChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._snap = None
		self.update()

	def _queryChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._connect()

	def _scaleChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._buildScale()
		self.update()

	def _buildScale(self):
		spec = self._scaleSpec
		fallback = None
		try:
			scale = self._scaleFor(spec)
			note = None
		except Exception as error:  # noqa: BLE001 - a bad scale must not take the dashboard down
			scale = None
			note = repr(error)
			if self._scaleNote != note:
				self._scaleNote = note
				log.warning(f'heatmap scale {spec!r}: {error}; using {DEFAULT_SCALE}')
			try:
				scale = _Scale.ramp(DEFAULT_SCALE)
			except Exception:
				scale = _Scale([(0.0, (0.25, 0.25, 0.25, 1.0)), (1.0, (1.0, 1.0, 1.0, 1.0))])
		self._scale = scale

	def _scaleFor(self, spec) -> _Scale:
		if isinstance(spec, str):
			text = spec.strip()
			if text.lower() in ('comfort', '$comfort', '[comfort]'):
				return _Scale.fromGradient(Gradient.decode('$temperature'))
			if text.startswith('$'):
				token = text[1:]
				active = theme.active()
				if token in active.names('scales'):
					return _Scale.fromGradient(Gradient.decode(text))
				if token in active.names('colors'):
					return _Scale.ramp(text)
				raise HeatmapError(f'unknown scale {spec!r}; use a colour token, a theme scale, `comfort` or stops')
			if text in Gradient.__presets__:
				return _Scale.fromGradient(Gradient.decode(text))
			if text in theme.active().names('scales'):
				return _Scale.fromGradient(Gradient.decode(text))
			raise HeatmapError(f'unknown scale {spec!r}; use a colour token, a theme scale, `comfort` or stops')
		if isinstance(spec, (dict, list, tuple)):
			gradient = Gradient.decode(spec)
			if gradient.hasUnits:
				return _Scale.fromGradient(gradient)
			# A mapping written in the board has a fixed domain from its own stops.
			return _Scale.fromGradient(gradient)
		raise HeatmapError(f'scale must be a colour token, a theme scale, `comfort` or stops, not {spec!r}')

	def refresh(self):
		"""Read the rows and live value again (after a test changes a feed or a setting)."""
		if getattr(self, '_ready', False):
			self._connect()
			self.update()

	def _refresh(self):
		if not getattr(self, '_ready', False):
			return
		key = self._key
		if not key:
			self._rows = []
			self._future = None
			self.update()
			return
		now = shared.now()
		zone = self._zone()
		try:
			today = now.astimezone(zone).date()
		except Exception:  # noqa: BLE001
			zone = timezone.utc
			today = now.date()
		start = windowStart(today, self._days, zone)
		bucket = '1h' if self._layout == 'hour-by-day' else '1d'
		self._generation += 1
		generation = self._generation
		try:
			future = aggregateInBackground(
				str(key), bucket, self._value, start, now, zone, now=now,
			)
		except Exception as error:  # noqa: BLE001 - a failed query leaves the grid collecting
			log.warning(f'heatmap could not query {key!r}: {error!r}')
			self._rows = []
			self._future = None
			self.update()
			return
		self._future = (generation, future)
		if self._poll is not None:
			self._poll.start()

	def _pollFuture(self):
		pending = self._future
		if pending is None:
			if self._poll is not None:
				self._poll.stop()
			return
		generation, future = pending
		if not future.done():
			return
		if self._poll is not None:
			self._poll.stop()
		self._future = None
		rows = []
		try:
			rows = future.result() or []
		except Exception as error:  # noqa: BLE001 - a bad query is reported once, never raised
			log.warning(f'heatmap query for {self._key!r} failed: {error!r}')
		if generation != self._generation or not getattr(self, '_ready', False):
			return
		self._rows = list(rows)
		self._snap = None
		self.update()

	def _snapshot(self) -> Snapshot:
		if self._snap is None:
			self._snap = self._computeSnapshot()
		return self._snap

	def _computeSnapshot(self) -> Snapshot:
		now = shared.now()
		zone = self._zone()
		try:
			today = now.astimezone(zone).date()
		except Exception:  # noqa: BLE001
			today = now.date()
		rows = self._rows
		if self._layout == 'hour-by-day':
			grid = hourGrid(rows, self._weekStart, zone)
			loaded = grid.hasData
			current, longest = streaksFromDates(grid.presentDays, today)
			numbers = grid.numbers
			todayRaw = self._liveRaw
			todayNumber = self._liveNumber
			if todayNumber is None and todayRaw is not None:
				todayNumber = numberOf(todayRaw)
			snap = Snapshot(
				layout='hour-by-day', hour=grid, today=today, loaded=loaded, collecting=not loaded,
				current=current, longest=longest, todayRaw=todayRaw, todayNumber=todayNumber,
			)
		else:
			grid = calendarGrid(rows, today, self._days, zone, self._weekStart)
			loaded = grid.hasData
			current, longest = streaks(grid)
			numbers = [cell.value for cell in grid.cells if cell.present]
			cell = grid.cellAt(today)
			if self._liveRaw is not None:
				todayRaw = self._liveRaw
				todayNumber = self._liveNumber if self._liveNumber is not None else numberOf(self._liveRaw)
			elif cell is not None and cell.present:
				todayRaw = cell.raw
				todayNumber = cell.value
			else:
				todayRaw = None
				todayNumber = None
			snap = Snapshot(
				layout='calendar', calendar=grid, today=today, loaded=loaded, collecting=not loaded,
				current=current, longest=longest, todayRaw=todayRaw, todayNumber=todayNumber,
			)
		if numbers:
			lo = min(0.0, min(numbers))
			hi = max(numbers)
			if hi <= lo:
				hi = lo + 1.0
			snap.lo, snap.hi = lo, hi
		if self._liveSeen is not None and self._staleAfter:
			try:
				age = max(0.0, (now - self._liveSeen).total_seconds())
			except Exception:  # noqa: BLE001
				age = 0.0
			if age >= self._staleAfter:
				snap.stale = True
				snap.staleAge = age
		return snap

	snapshot = _snapshot

	# -- painting helpers -------------------------------------------------------------------

	@staticmethod
	def _densityName():
		try:
			from LevityDash.lib.ui import density
			from LevityDash.lib.config import userConfig
			scene = self.scene()
			base = getattr(scene, 'base', None) if scene is not None else None
			board = getattr(base, 'density', None)
			config = userConfig.get('Display', 'density', fallback=None)
			return density.choose(board, config)
		except Exception:  # noqa: BLE001
			return None

	def _upClose(self) -> bool:
		if self._detail == 'close':
			return True
		if self._detail == 'room':
			return False
		return self._densityName() != 'room'

	@staticmethod
	def _token(active, name: str) -> QColor:
		try:
			return QColor(active.color(name).QColor)
		except Exception:  # noqa: BLE001
			try:
				return QColor(active.color('text').QColor)
			except Exception:  # noqa: BLE001
				return QColor('#ffffff')

	@staticmethod
	def _font(active, role: str, px: float, weight=QFont.Weight.Normal) -> QFont:
		font = QFont(active.font(role))
		font.setPixelSize(int(max(7, round(px))))
		font.setWeight(weight)
		return font

	def _frame(self, rect: QRectF, cols: int, rows: int, close: bool) -> _Frame:
		labelLeft = rect.width() * 0.045 if close else 0.0
		labelTop = rect.height() * 0.10 if close else 0.0
		legendH = rect.height() * 0.11 if close else 0.0
		summaryW = rect.width() * (0.20 if close else 0.24)
		area = QRectF(
			rect.left() + labelLeft, rect.top() + labelTop,
			max(1.0, rect.width() - labelLeft - summaryW),
			max(1.0, rect.height() - labelTop - legendH),
		)
		gapF = 0.17 if close else 0.22
		cell = min(
			area.width() / (cols + gapF * (cols - 1)),
			area.height() / (rows + gapF * (rows - 1)),
		)
		cell = max(1.0, cell)
		gap = cell * gapF
		gridW = cols * cell + (cols - 1) * gap
		gridH = rows * cell + (rows - 1) * gap
		grid = QRectF(
			area.left() + max(0.0, (area.width() - gridW) / 2),
			area.top() + max(0.0, (area.height() - gridH) / 2),
			gridW, gridH,
		)
		legend = QRectF(rect.left(), rect.bottom() - legendH, rect.width() - summaryW, legendH)
		summary = QRectF(rect.right() - summaryW, rect.top(), summaryW, rect.height())
		return _Frame(grid, cell, gap, cols, rows, summary, legend, labelLeft, labelTop)

	def paint(self, painter: QPainter, option=None, widget=None):
		rect = QRectF(self.marginRect)
		if rect.width() < 6 or rect.height() < 6:
			return
		try:
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			snap = self._snapshot()
			active = theme.active()
			close = self._upClose()
			self._paintInto(painter, rect, snap, active, close)
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if self._paintError != repr(error):
				self._paintError = repr(error)
				log.exception(f'heatmap failed to paint: {error!r}')
		finally:
			painter.restore()

	def _paintInto(self, painter: QPainter, rect: QRectF, snap: Snapshot, active, close: bool):
		calendar = snap.calendar
		hour = snap.hour
		grid = calendar if calendar is not None else hour
		if grid is None:
			return
		frame = self._frame(rect, grid.columns, grid.rows, close)
		text = self._token(active, 'text')
		muted = self._token(active, 'muted')
		rule = self._token(active, 'rule')
		accent = self._token(active, 'accent')

		if snap.collecting:
			self._drawEmptyGrid(painter, frame, calendar, active, close, rule, muted)
			return

		scale = self._scale or _Scale([(0.0, (0.3, 0.3, 0.3, 1.0)), (1.0, (1.0, 1.0, 1.0, 1.0))])
		if calendar is not None:
			self._drawCalendarCells(painter, frame, calendar, snap, scale, active, close, rule, muted)
			if close:
				self._drawMonthLabels(painter, frame, calendar, active, muted)
				self._drawWeekdayLabels(painter, frame, calendar.weekStart, active, muted)
			if self._todayOutline and snap.today is not None and (pos := calendar.position(snap.today)) is not None:
				self._drawTodayOutline(painter, frame, pos, accent)
		else:
			self._drawHourCells(painter, frame, hour, snap, scale, active, close, rule, muted)
			if close:
				self._drawHourLabels(painter, frame, active, muted)
				self._drawWeekdayLabels(painter, frame, hour.weekStart, active, muted)
		if close:
			self._drawLegend(painter, frame, snap, scale, active, muted)
			self._drawSummary(painter, frame, snap, active, close, text, muted, accent)
		else:
			self._drawStreak(painter, frame, snap, active, text, muted)

	def _cellRect(self, frame: _Frame, column: int, row: int) -> QRectF:
		x = frame.grid.left() + column * (frame.cell + frame.gap)
		y = frame.grid.top() + row * (frame.cell + frame.gap)
		return QRectF(x, y, frame.cell, frame.cell)

	def _drawCalendarCells(self, painter, frame, calendar: CalendarGrid, snap: Snapshot, scale: _Scale, active, close: bool, rule: QColor, muted: QColor):
		offset = calendar.firstColumnOffset
		radius = frame.cell * 0.22
		# grid through today at reduced opacity while the day is still in progress
		for index, cell in enumerate(calendar.cells):
			column = (offset + index) // 7
			row = (offset + index) % 7
			box = self._cellRect(frame, column, row)
			isToday = cell.day == snap.today
			if not cell.present:
				if self._empty == 'blank':
					continue
				pen = QPen(QColor(rule))
				pen.setColor(QColor(rule.red(), rule.green(), rule.blue(), 150))
				pen.setWidthF(max(1.0, frame.cell * 0.07))
				painter.setPen(pen)
				painter.setBrush(Qt.BrushStyle.NoBrush)
				painter.drawRoundedRect(box, radius, radius)
				continue
			colour = scale.colour(cell.raw, cell.value, snap.lo, snap.hi)
			if isToday:
				alpha = colour.alphaF() * (0.68 if not snap.stale else 0.34)
				colour.setAlphaF(alpha)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(colour)
			painter.drawRoundedRect(box, radius, radius)

	def _drawHourCells(self, painter, frame, hour: HourGrid, snap: Snapshot, scale: _Scale, active, close: bool, rule: QColor, muted: QColor):
		radius = frame.cell * 0.22
		for row in range(hour.rows):
			for column in range(hour.columns):
				value = hour.values[row][column]
				box = self._cellRect(frame, column, row)
				if value is None:
					if self._empty == 'blank':
						continue
					pen = QPen(QColor(rule))
					pen.setColor(QColor(rule.red(), rule.green(), rule.blue(), 150))
					pen.setWidthF(max(1.0, frame.cell * 0.07))
					painter.setPen(pen)
					painter.setBrush(Qt.BrushStyle.NoBrush)
					painter.drawRoundedRect(box, radius, radius)
					continue
				colour = scale.colour(hour.raws[row][column], value, snap.lo, snap.hi)
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(colour)
				painter.drawRoundedRect(box, radius, radius)

	def _drawTodayOutline(self, painter, frame, position: tuple[int, int], accent: QColor):
		column, row = position
		box = self._cellRect(frame, column, row)
		pad = max(1.0, frame.gap * 0.35)
		box = box.adjusted(-pad, -pad, pad, pad)
		pen = QPen(QColor(accent))
		pen.setWidthF(max(1.2, frame.cell * 0.09))
		painter.setPen(pen)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.drawRoundedRect(box, frame.cell * 0.28, frame.cell * 0.28)

	def _drawEmptyGrid(self, painter, frame, calendar: Optional[CalendarGrid], active, close: bool, rule: QColor, muted: QColor):
		radius = frame.cell * 0.22
		pen = QPen(QColor(rule))
		pen.setColor(QColor(rule.red(), rule.green(), rule.blue(), 190))
		pen.setWidthF(max(1.0, frame.cell * 0.07))
		painter.setPen(pen)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		if calendar is not None:
			offset = calendar.firstColumnOffset
			for index, _cell in enumerate(calendar.cells):
				box = self._cellRect(frame, (offset + index) // 7, (offset + index) % 7)
				painter.drawRoundedRect(box, radius, radius)
		else:
			for row in range(frame.rows):
				for column in range(frame.cols):
					painter.drawRoundedRect(self._cellRect(frame, column, row), radius, radius)
		word = 'collecting'
		size = max(8.0, min(frame.grid.height() * 0.28, frame.grid.width() * 0.10))
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		width = metrics.horizontalAdvance(word)
		pad_x = max(4.0, size * 0.5)
		pad_y = max(2.0, size * 0.22)
		chip = QRectF(
			frame.grid.center().x() - width / 2 - pad_x,
			frame.grid.center().y() - metrics.height() / 2 - pad_y,
			width + 2 * pad_x, metrics.height() + 2 * pad_y,
		)
		back = self._token(active, 'surface')
		back.setAlphaF(0.94)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(back)
		painter.drawRoundedRect(chip, size * 0.4, size * 0.4)
		painter.setFont(font)
		painter.setPen(QColor(self._token(active, 'text')))
		painter.drawText(chip, int(Qt.AlignmentFlag.AlignCenter), word)

	def _drawMonthLabels(self, painter, frame, calendar: CalendarGrid, active, muted: QColor):
		if not self._months:
			return
		size = max(8.0, min(frame.cell * 0.62, frame.labelTop * 0.66))
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		painter.setFont(font)
		painter.setPen(QColor(muted))
		for column, label in monthLabels(calendar):
			x = frame.grid.left() + column * (frame.cell + frame.gap)
			width = metrics.horizontalAdvance(label)
			y = frame.grid.top() - max(2.0, frame.labelTop * 0.26)
			painter.drawText(QPointF(x + min(0.0, frame.cell / 2 - width / 2), y), label)

	def _drawHourLabels(self, painter, frame, active, muted: QColor):
		step = 3 if (frame.cell + frame.gap) * 3 >= 18 else 6
		size = max(7.0, min(frame.cell * 0.58, frame.labelTop * 0.66))
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		painter.setFont(font)
		painter.setPen(QColor(muted))
		y = frame.grid.top() - max(2.0, frame.labelTop * 0.26)
		for hour in range(0, 24, step):
			label = str(hour)
			width = metrics.horizontalAdvance(label)
			x = frame.grid.left() + hour * (frame.cell + frame.gap) + frame.cell / 2 - width / 2
			painter.drawText(QPointF(x, y), label)

	def _drawWeekdayLabels(self, painter, frame, weekStart: int, active, muted: QColor):
		letters = weekdayLetters(weekStart)
		size = max(7.0, min(frame.cell * 0.58, 13.0))
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		painter.setFont(font)
		painter.setPen(QColor(muted))
		left = frame.grid.left()
		for row, letter in enumerate(letters):
			box = self._cellRect(frame, 0, row)
			text_width = metrics.horizontalAdvance(letter)
			x = left - frame.gap * 1.2 - text_width
			y = box.center().y() + metrics.ascent() / 2 - metrics.descent() / 2
			painter.drawText(QPointF(max(0.0, x), y), letter)

	def _drawLegend(self, painter, frame, snap: Snapshot, scale: _Scale, active, muted: QColor):
		legend = frame.legend
		if legend.height() < 4:
			return
		size = max(7.0, legend.height() * 0.50)
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		painter.setFont(font)
		less, more = 'less', 'more'
		less_w = metrics.horizontalAdvance(less)
		more_w = metrics.horizontalAdvance(more)
		swatch = max(4.0, min(legend.height() * 0.52, 12.0))
		gap = swatch * 0.35
		count = 5
		total = less_w + more_w + count * swatch + (count + 1) * gap
		x0 = frame.grid.left() + max(0.0, (frame.grid.width() - total) / 2)
		y_center = legend.top() + legend.height() * 0.48
		y_box = y_center - swatch / 2
		painter.setPen(QColor(muted))
		bottom = legend.top() + legend.height() * 0.5 + metrics.ascent() / 2 - metrics.descent() / 2
		painter.drawText(QPointF(x0, bottom), less)
		x = x0 + less_w + gap
		colours = scale.samples(snap.lo, snap.hi, count)
		painter.setPen(Qt.PenStyle.NoPen)
		for colour in colours:
			painter.setBrush(colour)
			painter.drawRoundedRect(QRectF(x, y_box, swatch, swatch), swatch * 0.22, swatch * 0.22)
			x += swatch + gap
		painter.setPen(QColor(muted))
		painter.drawText(QPointF(x, bottom), more)

	def _drawSummary(self, painter, frame, snap: Snapshot, active, close: bool, text: QColor, muted: QColor, accent: QColor):
		summary = frame.summary
		if summary.width() < 8:
			return
		left = summary.left() + summary.width() * 0.10
		width = max(1.0, summary.width() * 0.90)
		if not snap.loaded:
			return
		base = min(summary.width(), summary.height() * 1.6)
		label_size = max(8.0, min(base * 0.15, summary.height() * 0.095))
		value_size = max(12.0, min(base * 0.42, summary.height() * 0.24))
		label_font = self._font(active, 'body', label_size, QFont.Weight.Medium)
		value_font = self._font(active, 'display', value_size, QFont.Weight.DemiBold)
		label_metrics = QFontMetricsF(label_font)
		value_metrics = QFontMetricsF(value_font)
		y = summary.top() + summary.height() * 0.09
		# today
		painter.setFont(label_font)
		painter.setPen(QColor(muted))
		painter.drawText(QPointF(left, y + label_metrics.ascent()), 'today')
		y += label_metrics.height()
		painter.setFont(value_font)
		painter.setPen(QColor(text))
		value_text = formatValue(snap.todayRaw, snap.todayNumber) if (snap.todayNumber is not None or snap.todayRaw is not None) else '—'
		painter.drawText(QPointF(left, y + value_metrics.ascent()), value_text)
		y += value_metrics.height() * 1.05
		if snap.stale:
			small = self._font(active, 'body', max(7.0, label_size * 0.85), QFont.Weight.Medium)
			small_metrics = QFontMetricsF(small)
			painter.setFont(small)
			painter.setPen(QColor(muted))
			painter.drawText(QPointF(left, y + small_metrics.ascent()), f'stale {_ageText(snap.staleAge)}')
			y += small_metrics.height()
		y += summary.height() * 0.04
		# current streak
		available = max(1.0, summary.bottom() - y - summary.height() * 0.06)
		streak_size = max(8.0, min(base * 0.29, available * 0.30, label_size * 1.75))
		streak_font = self._font(active, 'display', streak_size, QFont.Weight.DemiBold)
		streak_metrics = QFontMetricsF(streak_font)
		current_text = formatDays(snap.current)
		if streak_metrics.horizontalAdvance(current_text) > width:
			streak_size = max(7.0, streak_size * width / max(1.0, streak_metrics.horizontalAdvance(current_text)))
			streak_font = self._font(active, 'display', streak_size, QFont.Weight.DemiBold)
			streak_metrics = QFontMetricsF(streak_font)
		painter.setFont(streak_font)
		painter.setPen(QColor(accent))
		painter.drawText(QPointF(left, y + streak_metrics.ascent()), current_text)
		y += streak_metrics.height() * 0.95
		longest_font = self._font(active, 'body', max(7.0, label_size * 0.95), QFont.Weight.Medium)
		longest_metrics = QFontMetricsF(longest_font)
		painter.setFont(longest_font)
		painter.setPen(QColor(muted))
		painter.drawText(QPointF(left, y + longest_metrics.ascent()), f'longest {formatDays(snap.longest)}')

	def _drawStreak(self, painter, frame, snap: Snapshot, active, text: QColor, muted: QColor):
		summary = frame.summary
		if summary.width() < 8 or not snap.loaded:
			return
		word = formatDays(snap.current)
		size = max(10.0, min(summary.height() * 0.27, summary.width() * 0.22))
		font = self._font(active, 'display', size, QFont.Weight.DemiBold)
		metrics = QFontMetricsF(font)
		while size > 9 and metrics.horizontalAdvance(word) > summary.width() * 0.92:
			size *= 0.9
			font = self._font(active, 'display', size, QFont.Weight.DemiBold)
			metrics = QFontMetricsF(font)
		painter.setFont(font)
		painter.setPen(QColor(text))
		width = metrics.horizontalAdvance(word)
		x = summary.center().x() - width / 2
		y = summary.center().y() + metrics.ascent() / 2 - metrics.descent() / 2
		painter.drawText(QPointF(x, y), word)

	# -- settings ---------------------------------------------------------------------------

	@StateProperty(key='key', default=None, allowNone=True, sortOrder=0, after=_queryChanged)
	def key(self) -> Optional[str]:
		"""The key whose history is drawn: each cell is one day (calendar) or one weekday and hour (hour-by-day)."""
		return self._key

	@key.setter
	def key(self, value):
		text = None if value is None else str(value).strip()
		self._key = text or None

	@key.decode
	def key(self, value):
		if value is None:
			return None
		text = str(value).strip()
		return text or None

	@StateProperty(key='days', default=180, allowNone=False, sortOrder=1, after=_queryChanged)
	def days(self) -> int:
		"""How many days back the grid draws, ending today; a key with less history draws only the days it has."""
		return self._days

	@days.setter
	def days(self, value):
		self._days = parseDays(value)

	@days.decode
	def days(self, value):
		return parseDays(value)

	@StateProperty(key='value', default='max', allowNone=False, sortOrder=2, after=_queryChanged)
	def valueFn(self) -> str:
		"""The aggregate per cell: `sum`, `avg`, `min`, `max`, `count` or `last`."""
		return self._value

	@valueFn.setter
	def valueFn(self, value):
		self._value = parseValue(value)

	@valueFn.decode
	def valueFn(self, value):
		return parseValue(value)

	@StateProperty(key='scale', default='$series-1', allowNone=False, sortOrder=3, after=_scaleChanged)
	def scale(self) -> str | dict | list:
		"""The colour scale: a colour token (`$series-1`, a sequential ramp in one hue over the data), a theme scale (`$load`), `comfort` (the temperature scale following `[Comfort]`), or stops `{0: ..., 100: ...}`."""
		return self._scaleRaw

	@scale.setter
	def scale(self, value):
		self._scaleRaw = value
		self._scaleSpec = parseScale(value)

	@scale.decode
	def scale(self, value):
		parseScale(value)
		return value

	@scale.encode
	def scale(value):
		return value

	@StateProperty(key='layout', default='calendar', allowNone=False, sortOrder=4, after=_queryChanged)
	def layout(self) -> str:
		"""`calendar` (weeks across, weekdays down, one square per day) or `hour-by-day` (weekdays down, hours 0 to 23 across)."""
		return self._layout

	@layout.setter
	def layout(self, value):
		self._layout = parseLayout(value)

	@layout.decode
	def layout(self, value):
		return parseLayout(value)

	@StateProperty(key='week-start', default='monday', allowNone=False, sortOrder=5, after=_queryChanged)
	def weekStart(self) -> str:
		"""The first weekday row: `monday` (default) or `sunday`."""
		return self._weekStartRaw

	@weekStart.setter
	def weekStart(self, value):
		self._weekStart = parseWeekStart(value)
		self._weekStartRaw = 'sunday' if self._weekStart == 6 else 'monday'

	@weekStart.decode
	def weekStart(self, value):
		parseWeekStart(value)
		return 'sunday' if str(value).strip().lower().startswith('sun') else 'monday'

	@StateProperty(key='months', default=True, allowNone=False, sortOrder=6, after=_settingsChanged)
	def months(self) -> bool:
		"""Show month labels above the calendar grid, up close only."""
		return self._months

	@months.setter
	def months(self, value):
		self._months = bool(value) if not isinstance(value, str) else value.strip().lower() in ('1', 'true', 'yes', 'on')

	@months.decode
	def months(self, value):
		if isinstance(value, str):
			return value.strip().lower() in ('1', 'true', 'yes', 'on')
		return bool(value)

	@StateProperty(key='today', default='outline', allowNone=False, sortOrder=7, after=_settingsChanged)
	def todayStyling(self) -> str:
		"""`outline` (default) rings today's square; `none` draws it bare."""
		return self._todayRaw

	@todayStyling.setter
	def todayStyling(self, value):
		self._todayOutline = parseToday(value)
		self._todayRaw = 'outline' if self._todayOutline else 'none'

	@todayStyling.decode
	def todayStyling(self, value):
		return 'outline' if parseToday(value) else 'none'

	@StateProperty(key='empty', default='hollow', allowNone=False, sortOrder=8, after=_settingsChanged)
	def empty(self) -> str:
		"""How a day with no data is drawn: `hollow` (the default outline) or `blank` (nothing)."""
		return self._empty

	@empty.setter
	def empty(self, value):
		self._empty = parseEmpty(value)

	@empty.decode
	def empty(self, value):
		return parseEmpty(value)

	@StateProperty(key='detail', default='auto', allowNone=False, sortOrder=9, after=_settingsChanged)
	def detailMode(self) -> str:
		"""`auto` (default) follows the dashboard's `density`; `room` draws the grid and one streak figure; `close` adds month labels, weekday letters, the legend, today's value and both streaks."""
		return self._detail

	@detailMode.setter
	def detailMode(self, value):
		self._detail = parseDetail(value)

	@detailMode.decode
	def detailMode(self, value):
		return parseDetail(value)

	@StateProperty(key='stale-after', default='15m', allowNone=True, sortOrder=10, after=_settingsChanged)
	def staleAfter(self) -> Optional[str]:
		"""How long without a fresh live reading before today's square dims, default `15m`; `null` or `0` never stales."""
		return self._staleRaw

	@staleAfter.setter
	def staleAfter(self, value):
		self._staleRaw = value
		if value in (None, ''):
			self._staleAfter = None
		else:
			seconds = parseSeconds(value, 900.0)
			self._staleAfter = seconds if seconds > 0 else None

	@staleAfter.decode
	def staleAfter(self, value):
		return value if value in (None, '') else value


# Imported at the bottom so tests can monkeypatch this module's query function without touching history.py.
from LevityDash.lib.plugins.history import aggregateInBackground  # noqa: E402
