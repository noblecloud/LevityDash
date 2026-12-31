"""`type: timeline`: a strip of time with dated events laid out as blocks.

```yaml
- type: timeline
  geometry: {x: 2%, y: 74%, width: 96%, height: 16%}
  window: {hours: 12, offset: -1}       # an hour of past, eleven ahead
  time-axis: main-graph                 # optional: share a named graph's hours
  lanes: auto                           # overlapping events stack in lanes
  sources:
    - {prefix: cal, color: $series-1}               # slots cal.N.start, .end, .title, .kind, .all_day
    - {ranges: 'environment.precipitation.precipitation > 0.2', color: $info, title: Rain}
    - {daylight: true, color: $faint}
  now: {line: true, label: false}
```

The item reads numbered event slots (one `CurrentFeed` per field, opened for the slots the
source's `<prefix>.count` says are filled), series conditions through the polar feed's derived
series, and sunrise/sunset for daylight. It packs overlaps into lanes, clips events to the
window, paints blocks, titles, the now line and the axis, and dims stale or ended blocks. The
arithmetic lives in `model.py`; this file owns the feeds and the painter.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openCurrent, openFeed, openValue
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.timeline.model import (
	Cluster, Event, SLOT_FIELDS, Snapshot, SourceSpec, SUNRISE_KEY, SUNSET_KEY, TimelineError,
	asText, clipAllDay, clipTimed, collapse, countKey, daylightRanges, flag, formatAge, formatIn,
	hourTicks, moment, nextEvent, pack, parseLanes, parseNow, parseOrientation, parseShare,
	parseSlots, parseSources, parseWindow, runsFromFlags, slot, slotEvent, tickLabel,
)
from LevityDash.lib.ui.icons import placeholderIcon
from LevityDash.lib.utils.shared import LOCAL_TIMEZONE, now as localNow
from qolkit import Unset

__all__ = ['Timeline']

log = LevityPluginLog.getChild('Timeline')

_DETAILS = ('auto', 'room', 'close')
_DEFAULT_WINDOW = {'hours': 12, 'offset': -1}
_DEFAULT_NOW = {'line': True, 'label': False}


class Timeline(Panel, tag='timeline'):
	"""A horizontal or vertical strip of time with dated events drawn as blocks."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._ready = False
		self._connecting = False
		self._busy = False

		# settings, parsed and raw-as-written
		self._windowRaw = dict(_DEFAULT_WINDOW)
		self._windowSpec = parseWindow(_DEFAULT_WINDOW)
		self._orientationRaw = 'auto'
		self._orientation = 'auto'
		self._detail = 'auto'
		self._lanesRaw = 'auto'
		self._lanes = 'auto'
		self._sourcesRaw: list[dict] = []
		self._sourcesSpec: list[SourceSpec] = []
		self._nowRaw = dict(_DEFAULT_NOW)
		self._nowSpec = parseNow(_DEFAULT_NOW)
		self._slotsMax = 24
		self._staleRaw = '15m'
		self._staleAfter: Optional[float] = 900.0
		self._emptyRaw: Optional[str] = 'Nothing planned'
		self._minBlockRaw = '1.5%'
		self._minBlock = 0.015
		self._nowColorRaw = '$accent'

		# feeds and the values they answer with
		self._slotCounts: dict = {}
		self._slotAgeFeeds: dict = {}
		self._slotFeeds: dict = {}
		self._slotCountValues: dict = {}
		self._slotAgeValues: dict = {}
		self._slotValues: dict = {}
		self._rangeFeeds: dict = {}
		self._dayFeeds: dict = {}
		self._dayValues: dict = {'sunrise': None, 'sunset': None}

		self._snap: Optional[Snapshot] = None
		self._paintError = None
		self._axisGraph = None
		self._axisWatched = False
		self._axisWarned = False

		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._timer = QTimer()
		self._timer.setInterval(30_000)
		self._timer.timeout.connect(self._tick)
		self._timer.start()
		self._ready = True
		self.signals.resized.connect(self._resized)
		theme.on_change(self._themeChanged, call_now=False)
		self._connect()

	# -- life -------------------------------------------------------------------------------

	@property
	def isEmpty(self) -> bool:
		return False

	def release(self):
		self._ready = False
		timer = getattr(self, '_timer', None)
		if timer is not None:
			timer.stop()
		self._closeFeeds()

	def delete(self):
		self.release()
		super().delete()

	def _resized(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	def _tick(self):
		if not getattr(self, '_ready', False):
			return
		if self.scene() is None or not self.isVisible():
			return
		self._recompute()
		self.update()

	def _themeChanged(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	# -- feeds ------------------------------------------------------------------------------

	def _closeFeeds(self):
		seen = set()
		for group in (self._slotCounts, self._slotAgeFeeds, self._slotFeeds, self._rangeFeeds, self._dayFeeds):
			for feed in list(group.values()):
				if id(feed) in seen:
					continue
				seen.add(id(feed))
				try:
					feed.close()
				except Exception:  # noqa: BLE001
					pass
			group.clear()
		self._slotCountValues.clear()
		self._slotAgeValues.clear()
		self._slotValues.clear()
		self._dayValues = {'sunrise': None, 'sunset': None}

	def _openCurrent(self, key: str, callback):
		feed = openCurrent(key, callback)
		value = feed.get()
		if value is Unset:
			value = None
		callback(value)
		return feed

	def _settingsChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._connect()
		self.update()

	def _sourcesChanged(self, *_):
		self._settingsChanged()

	def _feedChanged(self, *_):
		if not getattr(self, '_ready', False) or self._connecting:
			return
		self._recompute()
		self.update()

	def _countChanged(self, prefix: str, value):
		self._slotCountValues[prefix] = None if value is Unset else value
		n = _intCount(self._slotCountValues[prefix])
		if n is not None:
			self._ensureSlots(prefix, n)
		self._feedChanged()

	def _ageChanged(self, prefix: str, value):
		if value is None or value is Unset:
			self._slotAgeValues.pop(prefix, None)
		else:
			try:
				seconds = float(value)
			except (TypeError, ValueError):
				seconds = None
			if seconds is None:
				self._slotAgeValues.pop(prefix, None)
			else:
				self._slotAgeValues[prefix] = max(0.0, seconds)
		self._feedChanged()

	def _slotChanged(self, key: tuple, value):
		if value is Unset:
			value = None
		if value is None:
			self._slotValues.pop(key, None)
		else:
			self._slotValues[key] = value
		self._feedChanged()

	def _dayChanged(self, side: str, value):
		self._dayValues[side] = None if value is Unset else value
		self._feedChanged()

	def _ensureSlots(self, prefix: str, count: int):
		limit = max(0, min(int(count), self._slotsMax))
		for n in range(1, limit + 1):
			for field in SLOT_FIELDS:
				key = (prefix, n, field)
				if key in self._slotFeeds:
					continue
				source_key = slot(prefix, n, field)
				self._slotFeeds[key] = self._openCurrent(source_key, lambda value, key=key: self._slotChanged(key, value))

	def _connect(self):
		if not getattr(self, '_ready', False):
			return
		self._connecting = True
		self._closeFeeds()
		try:
			for spec in self._sourcesSpec:
				if spec.kind == 'slots':
					prefix = spec.prefix
					self._slotCounts[prefix] = self._openCurrent(countKey(prefix), lambda value, p=prefix: self._countChanged(p, value))
					try:
						self._slotAgeFeeds[prefix] = openValue(
							f'reading_age({countKey(prefix)})', lambda value, p=prefix: self._ageChanged(p, value)
						)
					except Exception as error:  # noqa: BLE001 - a bad expression must not abort the dashboard
						log.warning(f'timeline stale age {prefix!r}: {error!r}')
			for i, spec in enumerate(self._sourcesSpec):
				if spec.kind == 'ranges':
					try:
						self._rangeFeeds[i] = openFeed(spec.ranges, self._feedChanged)
					except Exception as error:  # noqa: BLE001
						log.warning(f'timeline ranges {spec.ranges!r}: {error!r}; it draws nothing')
			if any(spec.kind == 'daylight' for spec in self._sourcesSpec):
				for side, key in (('sunrise', SUNRISE_KEY), ('sunset', SUNSET_KEY)):
					self._dayFeeds[side] = self._openCurrent(key, lambda value, s=side: self._dayChanged(s, value))
		finally:
			self._connecting = False
		self._recompute()
		self.update()

	def refresh(self):
		"""Re-open the feeds and read the settings again (after a test changes data or a setting)."""
		if getattr(self, '_ready', False):
			self._connect()

	# -- time axis --------------------------------------------------------------------------

	def applyTimeAxis(self):
		"""A timeline with `time-axis: <graph>` shares that graph's hours instead of centring on one time."""
		if not getattr(self, '_ready', False):
			return
		self._bindAxis()
		self._recompute()
		self.update()

	def _bindAxis(self):
		spec = getattr(self, '_timeAxis', None)
		if not spec:
			return None
		if isinstance(spec, str):
			spec = {'graph': spec}
		graph = getattr(self, '_axisGraph', None)
		if graph is not None:
			return graph
		scene = self.scene()
		if scene is None:
			return None
		name = spec.get('graph')
		graph = next((item for item in scene.items() if hasattr(item, 'timeToX') and getattr(item, 'stateName', None) == name), None)
		if graph is None:
			if not getattr(self, '_axisWarned', False):
				self._axisWarned = True
				log.warning(f'time-axis: no graph named {name!r}')
			return None
		self._axisGraph = graph
		if not self._axisWatched:
			try:
				graph.watchAxis(self._axisMoved)
				self._axisWatched = True
			except Exception:  # noqa: BLE001
				pass
		return graph

	def _axisMoved(self):
		self._feedChanged()

	def _windowFor(self, now: float):
		graph = self._bindAxis() if getattr(self, '_timeAxis', None) else None
		if graph is not None and getattr(graph, 'leftTime', None) is not None:
			try:
				left = float(graph.leftTime.timestamp())
				pps = float(graph.pixelsPerSecond)
				width_attr = getattr(graph, 'width', None)
				width = float(width_attr() if callable(width_attr) else width_attr)
				if pps > 0 and width > 0:
					return left, left + width / pps
			except Exception:  # noqa: BLE001 - a graph may not have placed its axis yet
				pass
		start = now + self._windowSpec.offset * 3600.0
		return start, start + self._windowSpec.hours * 3600.0

	# -- snapshot ---------------------------------------------------------------------------

	def _recompute(self):
		if not getattr(self, '_ready', False) or getattr(self, '_busy', False):
			return
		self._busy = True
		try:
			self._snap = self._buildSnapshot()
		except Exception as error:  # noqa: BLE001 - a bad reading must not take the dashboard down
			log.warning(f'timeline could not read its data: {error!r}', exc_info=True)
		finally:
			self._busy = False

	def _buildSnapshot(self) -> Snapshot:
		now_epoch = float(localNow().timestamp())
		w0, w1 = self._windowFor(now_epoch)
		if w1 <= w0:
			w1 = w0 + 1.0

		events: list[Event] = []
		all_day: list[Event] = []
		loaded_sources = 0
		has_event_source = False
		slot_age_values: list[float] = []

		for index, spec in enumerate(self._sourcesSpec):
			if spec.kind == 'slots':
				has_event_source = True
				prefix = spec.prefix
				count = _intCount(self._slotCountValues.get(prefix))
				if count is not None:
					loaded_sources += 1
					if prefix in self._slotAgeValues:
						slot_age_values.append(self._slotAgeValues[prefix])
					limit = min(count, self._slotsMax)
					for n in range(1, limit + 1):
						values = {field: self._slotValues.get((prefix, n, field)) for field in SLOT_FIELDS}
						event = slotEvent(prefix, n, values, spec.color, spec.title)
						if event is None:
							continue
						if event.allDay:
							all_day.append(event)
						else:
							events.append(event)
			elif spec.kind == 'ranges':
				has_event_source = True
				feed = self._rangeFeeds.get(index)
				series = getattr(feed, 'series', None) if feed is not None else None
				times = getattr(series, 'times', None) or ()
				if series is not None and len(times) > 0:
					loaded_sources += 1
					values = getattr(series, 'values', ())
					flags = [flag(value) for value in values]
					for start, end in runsFromFlags(times, flags):
						events.append(Event(
							start=start, end=end, title=spec.title, kind='', color=spec.color,
							source=f'ranges:{index}', allDay=False, index=0,
						))
			elif spec.kind == 'daylight':
				sunrise = moment(self._dayValues.get('sunrise'))
				sunset = moment(self._dayValues.get('sunset'))
				if sunrise is not None and sunset is not None:
					loaded_sources += 1

		has_daylight = any(spec.kind == 'daylight' for spec in self._sourcesSpec)
		daylight: list[tuple[float, float]] = []
		if has_daylight:
			sunrise = moment(self._dayValues.get('sunrise'))
			sunset = moment(self._dayValues.get('sunset'))
			if sunrise is not None and sunset is not None:
				daylight = daylightRanges(sunrise, sunset, w0, w1)

		loaded = True if not self._sourcesSpec else loaded_sources > 0

		next_ev = nextEvent(events, now_epoch)
		all_day_clipped = clipAllDay(all_day, w0, w1, now_epoch)
		if next_ev is None and all_day_clipped:
			next_ev = all_day_clipped[0]
			next_in = None
		elif next_ev is not None and next_ev.start is not None:
			next_in = max(0.0, float(next_ev.start) - now_epoch)
		else:
			next_in = None

		clipped = clipTimed(events, w0, w1)
		lanes_list = pack(clipped, self._lanes)
		lanes = len(lanes_list) if lanes_list else 0

		stale = False
		stale_age = 0.0
		if loaded and self._staleAfter and slot_age_values:
			stale_age = max(slot_age_values)
			if stale_age >= self._staleAfter:
				stale = True
			else:
				stale_age = 0.0

		empty = bool(loaded and has_event_source and not clipped and not all_day_clipped)

		return Snapshot(
			now=now_epoch, windowStart=w0, windowEnd=w1, events=clipped, allDay=all_day_clipped,
			daylight=daylight, lanes=lanes, loaded=loaded, stale=stale, staleAge=stale_age,
			nextEvent=next_ev, nextIn=next_in, empty=empty,
		)

	def snapshot(self) -> Snapshot:
		if self._snap is None:
			self._recompute()
		return self._snap or Snapshot()

	# -- painting ---------------------------------------------------------------------------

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
		font.setPixelSize(int(max(6, round(px))))
		font.setWeight(weight)
		return font

	def _colour(self, active, raw, fallback: str = 'accent') -> QColor:
		text = str(raw or '').strip()
		try:
			if text.startswith('$') and len(text) > 1:
				return QColor(active.color(text[1:]).QColor)
			if text:
				colour = QColor(text)
				if colour.isValid():
					return colour
		except Exception:  # noqa: BLE001
			pass
		return self._token(active, fallback)

	def _densityName(self):
		try:
			from LevityDash.lib.ui import density
			from LevityDash.lib.config import userConfig
			scene = self.scene()
			base = getattr(scene, 'base', None) if scene is not None else None
			dashboard = getattr(base, 'density', None)
			config = userConfig.get('Display', 'density', fallback=None)
			return density.choose(dashboard, config)
		except Exception:  # noqa: BLE001
			return None

	def _upClose(self) -> bool:
		if self._detail == 'close':
			return True
		if self._detail == 'room':
			return False
		return self._densityName() != 'room'

	def _isHorizontal(self, rect: QRectF) -> bool:
		if self._orientation == 'horizontal':
			return True
		if self._orientation == 'vertical':
			return False
		return rect.width() >= rect.height()

	def paint(self, painter: QPainter, option=None, widget=None):
		rect = QRectF(self.marginRect)
		if rect.width() < 6 or rect.height() < 6:
			return
		try:
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			self._paintInto(painter, rect, self.snapshot())
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if self._paintError != repr(error):
				self._paintError = repr(error)
				log.exception(f'timeline failed to paint: {error!r}')
		finally:
			painter.restore()

	def _paintInto(self, painter: QPainter, rect: QRectF, snap: Snapshot):
		active = theme.active()
		if not snap.loaded:
			self._drawPlaceholder(painter, rect, active)
			return
		close = self._upClose()
		horizontal = self._isHorizontal(rect)
		now_colour = self._colour(active, self._nowColorRaw, 'accent')

		pad = min(rect.width(), rect.height()) * 0.015
		inner = rect.adjusted(pad, pad, -pad, -pad)
		strip = QRectF()
		header = QRectF()
		top = inner.top()
		has_strip = close and bool(snap.allDay)
		tick_h = inner.height() * 0.16 if close and horizontal else 0.0
		tick_w = inner.width() * 0.16 if close and not horizontal else 0.0
		if not close:
			header_h = inner.height() * 0.32
			if header_h > 0:
				header = QRectF(inner.left(), inner.top(), inner.width(), header_h)
				top = inner.top() + header_h
		elif has_strip:
			strip_h = min(inner.height() * 0.11, inner.width() * 0.07)
			strip = QRectF(inner.left() + tick_w, inner.top(), max(1.0, inner.width() - tick_w), strip_h)
			top = inner.top() + strip_h + inner.height() * 0.015

		ticks = QRectF()
		if close:
			if horizontal:
				plot = QRectF(inner.left(), top, inner.width(), max(1.0, inner.bottom() - tick_h - top))
				ticks = QRectF(inner.left(), plot.bottom(), inner.width(), tick_h)
			else:
				plot = QRectF(inner.left() + tick_w, top, max(1.0, inner.width() - tick_w), max(1.0, inner.bottom() - top))
				ticks = QRectF(inner.left(), top, tick_w, plot.height())
		else:
			plot = QRectF(inner.left(), top, inner.width(), max(1.0, inner.bottom() - top))
		if plot.width() < 2 or plot.height() < 2:
			return

		span = snap.windowEnd - snap.windowStart
		min_px = max(2.0, (plot.width() if horizontal else plot.height()) * self._minBlock)
		tick_list = hourTicks(snap.windowStart, snap.windowEnd, max_ticks=7, tz=LOCAL_TIMEZONE) if close else []

		painter.save()
		painter.setClipRect(plot)

		# daylight behind everything
		daylight_colour = self._daylightColour(active)
		if snap.daylight:
			fill = QColor(daylight_colour)
			fill.setAlphaF(0.32)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(fill)
			for start, end in snap.daylight:
				if horizontal:
					x0 = self._timeX(start, plot, snap)
					x1 = self._timeX(end, plot, snap)
					if x1 > x0:
						painter.drawRect(QRectF(x0, plot.top(), x1 - x0, plot.height()))
				else:
					y0 = self._timeY(start, plot, snap)
					y1 = self._timeY(end, plot, snap)
					if y1 > y0:
						painter.drawRect(QRectF(plot.left(), y0, plot.width(), y1 - y0))

		# the past is dimmed behind the blocks; the now line itself keeps going
		now_frac = max(0.0, min(1.0, (snap.now - snap.windowStart) / span if span else 0.0))
		if now_frac > 0:
			shade = self._token(active, 'surface')
			shade.setAlphaF(0.28)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(shade)
			if horizontal:
				painter.drawRect(QRectF(plot.left(), plot.top(), plot.width() * now_frac, plot.height()))
			else:
				painter.drawRect(QRectF(plot.left(), plot.top(), plot.width(), plot.height() * now_frac))

		# faint grid and the baseline (the axis stays in every state)
		rule = self._token(active, 'rule')
		grid_pen = QPen(QColor(rule.red(), rule.green(), rule.blue(), 50))
		grid_pen.setWidthF(1.0)
		painter.setPen(grid_pen)
		for tick in tick_list:
			stamp = tick.timestamp()
			if horizontal:
				x = self._timeX(stamp, plot, snap)
				painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
			else:
				y = self._timeY(stamp, plot, snap)
				painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
		axis_colour = QColor(rule)
		axis_colour.setAlphaF(0.75)
		axis_pen = QPen(axis_colour)
		axis_pen.setWidthF(max(1.0, min(plot.width(), plot.height()) * 0.006))
		painter.setPen(axis_pen)
		if horizontal:
			painter.drawLine(QPointF(plot.left(), plot.bottom()), QPointF(plot.right(), plot.bottom()))
		else:
			painter.drawLine(QPointF(plot.left(), plot.top()), QPointF(plot.left(), plot.bottom()))

		if snap.empty and self._emptyRaw and not close:
			pass  # drawn in the header below, outside the clip, so it sits over the quiet strip

		self._drawBlocks(painter, plot, snap, active, close, horizontal, min_px)
		self._drawNow(painter, plot, snap, active, close, horizontal, now_colour)
		painter.restore()

		if has_strip:
			self._drawAllDay(painter, strip, snap, active, close)
		if close:
			self._drawTicks(painter, plot, ticks, snap, active, horizontal, tick_list)
			if snap.empty and self._emptyRaw:
				self._drawEmpty(painter, plot, active)
		if not close:
			if snap.nextEvent is not None:
				self._drawNext(painter, header, snap, active)
			elif snap.empty and self._emptyRaw:
				self._drawEmpty(painter, header if header.height() > 0 else plot, active)
		if snap.stale:
			self._drawStale(painter, rect, snap, active)

	def _daylightColour(self, active) -> QColor:
		for spec in self._sourcesSpec:
			if spec.kind == 'daylight':
				return self._colour(active, spec.color, 'faint')
		return self._token(active, 'faint')

	def _timeX(self, epoch: float, plot: QRectF, snap: Snapshot) -> float:
		graph = getattr(self, '_axisGraph', None)
		if graph is not None and getattr(graph, 'leftTime', None) is not None:
			try:
				left = float(graph.leftTime.timestamp())
				when = graph.leftTime + timedelta(seconds=epoch - left)
				graph_x = graph.timeToX(when)
				scene_x = graph.mapToScene(QPointF(graph_x, 0)).x()
				return self.mapFromScene(QPointF(scene_x, 0)).x()
			except Exception:  # noqa: BLE001 - fall back to the item's own box
				pass
		span = snap.windowEnd - snap.windowStart
		frac = (epoch - snap.windowStart) / span if span else 0.0
		return plot.left() + frac * plot.width()

	def _timeY(self, epoch: float, plot: QRectF, snap: Snapshot) -> float:
		span = snap.windowEnd - snap.windowStart
		frac = (epoch - snap.windowStart) / span if span else 0.0
		return plot.top() + frac * plot.height()

	def _drawBlocks(self, painter: QPainter, plot: QRectF, snap: Snapshot, active, close: bool, horizontal: bool, min_px: float):
		if not snap.events:
			return
		lanes = max(1, snap.lanes)
		span = snap.windowEnd - snap.windowStart
		by_lane: dict[int, list[Event]] = {}
		for event in snap.events:
			by_lane.setdefault(event.lane, []).append(event)
		for lane_index in range(lanes):
			lane_events = by_lane.get(lane_index, [])
			drawables = collapse(lane_events, span, self._minBlock)
			for drawable in drawables:
				if horizontal:
					lane_h = plot.height() / lanes
					y = plot.top() + lane_index * lane_h
					inset = lane_h * 0.09
					lane_rect = QRectF(plot.left(), y + inset, plot.width(), max(1.0, lane_h - 2 * inset))
					x0 = self._timeX(drawable.start, plot, snap)
					x1 = self._timeX(drawable.end, plot, snap)
					width = max(min_px, x1 - x0)
					lane_cross = lane_rect.height()
				else:
					lane_w = plot.width() / lanes
					x = plot.left() + lane_index * lane_w
					inset = lane_w * 0.09
					lane_rect = QRectF(x + inset, plot.top(), max(1.0, lane_w - 2 * inset), plot.height())
					y0 = self._timeY(drawable.start, plot, snap)
					y1 = self._timeY(drawable.end, plot, snap)
					width = max(min_px, y1 - y0)
					lane_cross = lane_rect.width()
				if isinstance(drawable, Cluster):
					if horizontal:
						rect = QRectF(x0, lane_rect.top(), width, lane_rect.height())
					else:
						rect = QRectF(lane_rect.left(), y0, lane_rect.width(), width)
					self._drawCluster(painter, rect, drawable, snap, active, close, horizontal, lane_cross)
					continue
				if horizontal:
					block = QRectF(x0, lane_rect.top(), width, lane_rect.height())
				else:
					block = QRectF(lane_rect.left(), y0, lane_rect.width(), width)
				self._drawBlock(painter, block, lane_rect, drawable, snap, active, close, horizontal, lane_cross)

	def _blockFade(self, snap: Snapshot, end: Optional[float]) -> float:
		fade = 1.0
		if snap.stale:
			fade *= 0.55
		if (end if end is not None else 0.0) <= snap.now:
			fade *= 0.42
		return fade

	def _drawBlock(self, painter: QPainter, rect: QRectF, lane_rect: QRectF, event: Event, snap: Snapshot, active, close: bool, horizontal: bool, lane_cross: float):
		if rect.width() < 0.5 or rect.height() < 0.5:
			return
		colour = self._colour(active, event.color, 'accent')
		fade = self._blockFade(snap, event.end)
		fill = QColor(colour)
		fill.setAlphaF(0.24 * fade + 0.04)
		border = QColor(colour)
		border.setAlphaF(0.9 * fade + 0.05)
		radius = min(rect.width(), rect.height()) * 0.18
		painter.setBrush(fill)
		painter.setPen(QPen(border, max(1.0, min(rect.width(), rect.height()) * 0.035)))
		painter.drawRoundedRect(rect, radius, radius)

		if close:
			# start and end ticks on the block's edges
			pen = QPen(border, max(1.2, rect.height() * 0.045 if horizontal else rect.width() * 0.045))
			pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			painter.setPen(pen)
			if horizontal:
				extend = rect.height() * 0.12
				top = max(lane_rect.top(), rect.top() - extend)
				bottom = min(lane_rect.bottom(), rect.bottom() + extend)
				for x in (rect.left() + 0.5, rect.right() - 0.5):
					painter.drawLine(QPointF(x, top), QPointF(x, bottom))
			else:
				extend = rect.width() * 0.12
				left = max(lane_rect.left(), rect.left() - extend)
				right = min(lane_rect.right(), rect.right() + extend)
				for y in (rect.top() + 0.5, rect.bottom() - 0.5):
					painter.drawLine(QPointF(left, y), QPointF(right, y))

			title = event.title
			if title:
				pad = min(rect.width(), rect.height()) * 0.12
				text_colour = self._token(active, 'text')
				text_colour.setAlphaF(max(0.15, (0.92 if event.end is None or event.end > snap.now else 0.62) * (0.75 if snap.stale else 1.0)))
				available = rect.width() - 2 * pad
				if available > 4:
					font = self._font(active, 'body', max(8.0, min(rect.height() * 0.40, rect.width() * 0.28)), QFont.Weight.Medium)
					metrics = QFontMetricsF(font)
					elided = metrics.elidedText(title, Qt.TextElideMode.ElideRight, available)
					if elided.strip(' .…'):
						painter.setFont(font)
						painter.setPen(text_colour)
						baseline = rect.center().y() + metrics.ascent() / 2 - metrics.descent() / 2
						painter.drawText(QPointF(rect.left() + pad, baseline), elided)

	def _drawCluster(self, painter: QPainter, rect: QRectF, cluster: Cluster, snap: Snapshot, active, close: bool, horizontal: bool, lane_cross: float):
		if rect.width() < 0.5 or rect.height() < 0.5:
			return
		fade = self._blockFade(snap, cluster.end)
		muted = self._token(active, 'muted')
		fill = self._token(active, 'surface')
		fill.setAlphaF(0.88)
		border = QColor(muted)
		border.setAlphaF(0.75 * fade + 0.1)
		radius = min(rect.width(), rect.height()) * 0.25
		painter.setBrush(fill)
		painter.setPen(QPen(border, max(1.0, min(rect.width(), rect.height()) * 0.05)))
		painter.drawRoundedRect(rect, radius, radius)
		if close:
			text_colour = self._token(active, 'muted')
			text_colour.setAlphaF(0.95 * fade + 0.05)
			size = max(7.0, (rect.height() if horizontal else rect.width()) * 0.46)
			font = self._font(active, 'body', size, QFont.Weight.DemiBold)
			painter.setFont(font)
			painter.setPen(text_colour)
			painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), cluster.title)

	def _drawAllDay(self, painter: QPainter, strip: QRectF, snap: Snapshot, active, close: bool):
		events = snap.allDay
		if not events or strip.height() < 2:
			return
		n = len(events)
		gap = strip.width() * 0.008
		width = max(1.0, (strip.width() - gap * max(0, n - 1)) / n)
		font = self._font(active, 'body', max(7.0, strip.height() * 0.52), QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		text_colour = self._token(active, 'text')
		if snap.stale:
			text_colour.setAlphaF(0.65)
		painter.save()
		painter.setClipRect(strip)
		x = strip.left()
		for event in events:
			rect = QRectF(x, strip.top() + strip.height() * 0.1, width, strip.height() * 0.8)
			colour = self._colour(active, event.color, 'accent')
			fade = 1.0 if event.start is None or (event.end is not None and event.end > snap.now) else 0.62
			if snap.stale:
				fade *= 0.7
			fill = QColor(colour)
			fill.setAlphaF(0.24 * fade + 0.02)
			border = QColor(colour)
			border.setAlphaF(0.85 * fade + 0.05)
			painter.setBrush(fill)
			painter.setPen(QPen(border, max(1.0, strip.height() * 0.045)))
			painter.drawRoundedRect(rect, rect.height() * 0.32, rect.height() * 0.32)
			title = event.title
			if close and title:
				available = rect.width() - rect.height() * 0.4
				if available > 4:
					elided = metrics.elidedText(title, Qt.TextElideMode.ElideRight, available)
					painter.setFont(font)
					painter.setPen(text_colour)
					painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), elided)
			x += width + gap
		painter.restore()

	def _drawNow(self, painter: QPainter, plot: QRectF, snap: Snapshot, active, close: bool, horizontal: bool, now_colour: QColor):
		if not self._nowSpec.line and not self._nowSpec.label:
			return
		if snap.now < snap.windowStart or snap.now > snap.windowEnd:
			return
		line_colour = QColor(now_colour)
		line_colour.setAlphaF(0.9)
		if self._nowSpec.line:
			pen = QPen(line_colour)
			pen.setWidthF(max(1.5, min(plot.width(), plot.height()) * 0.006))
			painter.setPen(pen)
			if horizontal:
				x = self._timeX(snap.now, plot, snap)
				x = max(plot.left(), min(plot.right(), x))
				painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
			else:
				y = self._timeY(snap.now, plot, snap)
				y = max(plot.top(), min(plot.bottom(), y))
				painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
		if self._nowSpec.label:
			size = max(8.0, min(plot.width(), plot.height()) * 0.05)
			font = self._font(active, 'body', size, QFont.Weight.DemiBold)
			metrics = QFontMetricsF(font)
			label = 'now'
			width = metrics.horizontalAdvance(label)
			pad = max(2.0, size * 0.35)
			height = metrics.height() + pad * 0.6
			if horizontal:
				x = max(plot.left(), min(plot.right(), self._timeX(snap.now, plot, snap)))
				if x + pad + width > plot.right():
					tx = x - pad - width
				else:
					tx = x + pad
				text_y = plot.top() + metrics.ascent() + size * 0.2
			else:
				y = max(plot.top(), min(plot.bottom(), self._timeY(snap.now, plot, snap)))
				tx = plot.left() + size * 0.3
				text_y = y - size * 0.35
			chip = QRectF(tx - pad, text_y - metrics.ascent() - pad * 0.3, width + 2 * pad, height)
			back = self._token(active, 'surface')
			back.setAlphaF(0.9)
			painter.setBrush(back)
			painter.setPen(QPen(line_colour, max(1.0, size * 0.08)))
			painter.drawRoundedRect(chip, size * 0.3, size * 0.3)
			painter.setFont(font)
			painter.setPen(line_colour)
			painter.drawText(QPointF(tx, text_y), label)

	def _drawTicks(self, painter: QPainter, plot: QRectF, ticks: QRectF, snap: Snapshot, active, horizontal: bool, tick_list: list[datetime]):
		rule = self._token(active, 'rule')
		muted = self._token(active, 'muted')
		text = self._token(active, 'text')
		size = max(7.0, (ticks.height() if horizontal else min(ticks.width() * 0.24, plot.height() * 0.045)) * 0.46) if horizontal else max(7.0, min(ticks.width() * 0.24, plot.height() * 0.045))
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		pen = QPen(rule)
		pen.setWidthF(max(1.0, min(plot.width(), plot.height()) * 0.005))
		painter.setPen(pen)
		tick_len = (ticks.height() if horizontal else ticks.width()) * 0.30
		for tick in tick_list:
			stamp = tick.timestamp()
			label = tickLabel(tick)
			day = tick.hour == 0 and tick.minute == 0
			colour = text if day else muted
			painter.setFont(font)
			if horizontal:
				x = self._timeX(stamp, plot, snap)
				x = max(plot.left(), min(plot.right(), x))
				painter.setPen(pen)
				painter.drawLine(QPointF(x, plot.bottom()), QPointF(x, plot.bottom() + tick_len))
				width = metrics.horizontalAdvance(label)
				painter.setPen(colour)
				painter.drawText(QPointF(x - width / 2, plot.bottom() + tick_len + metrics.ascent() + size * 0.25), label)
			else:
				y = self._timeY(stamp, plot, snap)
				y = max(plot.top(), min(plot.bottom(), y))
				painter.setPen(pen)
				painter.drawLine(QPointF(plot.left() - tick_len, y), QPointF(plot.left(), y))
				width = metrics.horizontalAdvance(label)
				height = metrics.height()
				painter.setPen(colour)
				painter.drawText(QPointF(plot.left() - tick_len - width - size * 0.3, y + metrics.ascent() / 2 - metrics.descent() / 2), label)

	def _drawNext(self, painter: QPainter, header: QRectF, snap: Snapshot, active):
		event = snap.nextEvent
		if event is None:
			return
		title = event.title or event.kind
		if not title or header.height() < 4:
			return
		pad = header.height() * 0.12
		title_font = self._font(active, 'display', max(8.0, header.height() * 0.46), QFont.Weight.DemiBold)
		title_metrics = QFontMetricsF(title_font)
		available = max(1.0, header.width() - 2 * pad)
		elided = title_metrics.elidedText(title, Qt.TextElideMode.ElideRight, available)
		painter.setFont(title_font)
		painter.setPen(self._token(active, 'text'))
		y = header.top() + pad + title_metrics.ascent()
		painter.drawText(QPointF(header.left() + pad, y), elided)
		if event.allDay:
			sub = 'all day'
		else:
			sub = formatIn(snap.nextIn)
		if sub:
			sub_font = self._font(active, 'body', max(7.0, header.height() * 0.24), QFont.Weight.Medium)
			painter.setFont(sub_font)
			painter.setPen(self._token(active, 'muted'))
			sub_metrics = QFontMetricsF(sub_font)
			painter.drawText(QPointF(header.left() + pad, y + title_metrics.descent() + sub_metrics.ascent() + pad * 0.4), sub)

	def _drawEmpty(self, painter: QPainter, area: QRectF, active):
		text = self._emptyRaw
		if not text or area.width() < 4 or area.height() < 4:
			return
		size = max(8.0, min(area.width(), area.height()) * 0.11)
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		painter.setFont(font)
		painter.setPen(self._token(active, 'muted'))
		painter.drawText(area, int(Qt.AlignmentFlag.AlignCenter), str(text))

	def _drawStale(self, painter: QPainter, rect: QRectF, snap: Snapshot, active):
		text = f'synced {formatAge(snap.staleAge)}'
		size = max(7.0, min(rect.width(), rect.height()) * 0.10)
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		pad = max(2.0, min(rect.width(), rect.height()) * 0.02)
		painter.setFont(font)
		painter.setPen(self._token(active, 'muted'))
		width = metrics.horizontalAdvance(text)
		painter.drawText(QPointF(rect.right() - pad - width, rect.top() + pad + metrics.ascent()), text)

	def _drawPlaceholder(self, painter: QPainter, rect: QRectF, active):
		try:
			icon = placeholderIcon()
		except Exception:  # noqa: BLE001
			icon = None
		colour = self._token(active, 'muted')
		colour.setAlphaF(0.7)
		size = max(10.0, min(rect.width(), rect.height()) * 0.2)
		painter.save()
		if icon is not None and getattr(icon, 'isVector', False):
			path = icon.painterPath(size)
			bounds = path.boundingRect()
			painter.translate(rect.center() - bounds.center())
			painter.fillPath(path, colour)
		elif icon is not None:
			font = QFont(icon.font)
			font.setPixelSize(int(max(8, size)))
			painter.setFont(font)
			painter.setPen(colour)
			painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), str(icon))
		else:
			font = self._font(active, 'body', size)
			painter.setFont(font)
			painter.setPen(colour)
			painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), '…')
		painter.restore()

	# -- settings ---------------------------------------------------------------------------

	@StateProperty(key='window', default={'hours': 12, 'offset': -1}, allowNone=False, sortOrder=0, after=_settingsChanged)
	def window(self) -> dict:
		"""The time span drawn: `{hours: 12, offset: -1}` is one hour of the past and eleven ahead."""
		return self._windowRaw

	@window.setter
	def window(self, value):
		spec = parseWindow(value)
		self._windowSpec = spec
		self._windowRaw = {'hours': spec.hours, 'offset': spec.offset}

	@window.decode
	def window(self, value):
		return value

	@window.encode
	def window(value):
		return value if not isinstance(value, dict) else dict(value)

	@StateProperty(key='orientation', default='auto', allowNone=False, sortOrder=1, after=_settingsChanged)
	def orientation(self) -> str:
		"""`horizontal` (a wide strip), `vertical` (a side column), or `auto` (default; follows the box's shape)."""
		return self._orientationRaw

	@orientation.setter
	def orientation(self, value):
		self._orientation = parseOrientation(value)
		self._orientationRaw = self._orientation

	@orientation.decode
	def orientation(self, value):
		return parseOrientation(value)

	@StateProperty(key='detail', default='auto', allowNone=False, sortOrder=2, after=_settingsChanged)
	def detail(self) -> str:
		"""`auto` (default) follows the dashboard's `density`; `room` draws blocks and the now line with the next event; `close` adds titles, ticks and the all-day strip."""
		return self._detail

	@detail.setter
	def detail(self, value):
		mode = str(value).strip().lower()
		if mode not in _DETAILS:
			raise TimelineError(f'detail is auto, room or close, not {value!r}')
		self._detail = mode

	@detail.decode
	def detail(self, value):
		mode = str(value).strip().lower()
		if mode not in _DETAILS:
			raise TimelineError(f'detail is auto, room or close, not {value!r}')
		return mode

	@StateProperty(key='lanes', default='auto', allowNone=True, sortOrder=3, after=_settingsChanged)
	def lanes(self) -> str | int:
		"""`auto` (default; overlapping events stack into as many lanes as needed) or a whole number of lanes."""
		return self._lanesRaw

	@lanes.setter
	def lanes(self, value):
		self._lanes = parseLanes(value)
		self._lanesRaw = value

	@lanes.decode
	def lanes(self, value):
		return value

	@StateProperty(key='sources', default=[], allowNone=False, sortOrder=4, after=_sourcesChanged)
	def sources(self) -> list:
		"""What to draw: `{prefix, color}` reads numbered event slots; `{ranges, color, title}` turns a series condition into blocks; `{daylight: true, color}` shades sunrise to sunset."""
		return self._sourcesRaw

	@sources.setter
	def sources(self, value):
		specs = parseSources(value)
		self._sourcesSpec = specs
		self._sourcesRaw = [spec.toDict() for spec in specs]

	@sources.decode
	def sources(self, value):
		return value

	@StateProperty(key='now', default={'line': True, 'label': False}, allowNone=False, sortOrder=5, after=_settingsChanged)
	def nowLine(self) -> dict:
		"""`{line: true, label: false}`: the now line and its word."""
		return self._nowRaw

	@nowLine.setter
	def nowLine(self, value):
		spec = parseNow(value)
		self._nowSpec = spec
		self._nowRaw = {'line': spec.line, 'label': spec.label}

	@nowLine.decode
	def nowLine(self, value):
		return value

	@StateProperty(key='slots', default=24, allowNone=False, sortOrder=6, after=_settingsChanged)
	def slots(self) -> int:
		"""Most numbered event slots read per prefix, from 1 to `slots`."""
		return self._slotsMax

	@slots.setter
	def slots(self, value):
		self._slotsMax = parseSlots(value)

	@slots.decode
	def slots(self, value):
		return parseSlots(value)

	@StateProperty(key='stale-after', default='15m', allowNone=True, sortOrder=7, after=_settingsChanged)
	def staleAfter(self) -> str:
		"""How long without a fresh publish before blocks dim and the synced age shows, default `15m`; `null` or `0` never stales."""
		return self._staleRaw

	@staleAfter.setter
	def staleAfter(self, value):
		self._staleRaw = value
		if value in (None, ''):
			self._staleAfter = None
		else:
			seconds_ = parseSeconds(value, 900.0)
			self._staleAfter = seconds_ if seconds_ > 0 else None

	@staleAfter.decode
	def staleAfter(self, value):
		return value if value in (None, '') else value

	@StateProperty(key='empty', default='Nothing planned', allowNone=True, sortOrder=8, after=_settingsChanged)
	def empty(self) -> Optional[str]:
		"""The muted words shown when there are no events in the window; `null` shows none."""
		return self._emptyRaw

	@empty.setter
	def empty(self, value):
		self._emptyRaw = None if value is None else str(value)

	@empty.decode
	def empty(self, value):
		return value

	@StateProperty(key='minBlock', default='1.5%', allowNone=False, sortOrder=9, after=_settingsChanged)
	def minBlock(self) -> str:
		"""Blocks narrower than this share of the strip merge into a `+N` count; a lone sliver stays."""
		return self._minBlockRaw

	@minBlock.setter
	def minBlock(self, value):
		self._minBlock = parseShare(value)
		self._minBlockRaw = value

	@minBlock.decode
	def minBlock(self, value):
		return value

	@StateProperty(key='nowColor', default='$accent', allowNone=False, sortOrder=10, after=_settingsChanged)
	def nowColor(self) -> str:
		"""Colour of the now line and its label."""
		return self._nowColorRaw

	@nowColor.setter
	def nowColor(self, value):
		self._nowColorRaw = str(value)

	@nowColor.decode
	def nowColor(self, value):
		return str(value)


def _intCount(value) -> Optional[int]:
	if value is None or value is Unset:
		return None
	if isinstance(value, bool):
		return None
	try:
		number = float(value)
	except (TypeError, ValueError):
		return None
	if number != number:  # NaN
		return None
	return max(0, int(number))
