"""`type: zone-plot`: two readings together on one square against a target zone.

```yaml
- type: zone-plot
  x: {key: tank.temperature, range: [18, 34], zone: comfort, title: Temp}
  y: {key: tank.ph,          range: [6.0, 8.0], zone: [6.8, 7.4], title: pH}
  trail: {hours: 12, fade: true}
  shape: ellipse              # rect | ellipse | a list of [x, y] points
  heading: true               # arrow and an ETA when the trend leaves the zone
  detail: auto                # auto follows dashboard density; room | close forces a size
  stale-after: 15m
```
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

from LevityDash import LevityDashboard
from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openFeed, openValue
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.zoneplot.model import (
	NEAR, AxisError, AxisSpec, Shape, TrailSpec, axisRange, axisZone, etaSeconds, formatEta, formatValue,
	niceTicks, number, parseAxis, parseShape, parseTrail, resampleTrail, seconds, velocity, zoneState,
)
from LevityDash.lib.utils.shared import now as localNow
from LevityDash.lib.ui.value_change import ChangeSpec, parse as parseChange
from LevityDash.lib.wire.containers import ContainerFlags, RemoteSource
from qolkit import Unset

__all__ = ['ZonePlot', 'Snapshot']

log = LevityPluginLog.getChild('ZonePlot')

_DETAILS = ('auto', 'room', 'close')
#: A drift further out than this is not an ETA worth showing (six hours).
_ETA_HORIZON = 6 * 3600.0


@dataclass
class Snapshot:
	"""Everything the painter needs, worked out once when the data or a setting changes."""
	xAxis: Optional[AxisSpec] = None
	yAxis: Optional[AxisSpec] = None
	xValue: Optional[float] = None
	yValue: Optional[float] = None
	xZone: Optional[tuple[float, float]] = None
	yZone: Optional[tuple[float, float]] = None
	xRange: tuple[float, float] = (0.0, 1.0)
	yRange: tuple[float, float] = (0.0, 1.0)
	shape: Shape = field(default_factory=Shape)
	trail: list[tuple[float, float, float]] = field(default_factory=list)
	state: Optional[str] = None
	stale: bool = False
	staleAge: float = 0.0
	eta: Optional[float] = None
	vx: float = 0.0
	vy: float = 0.0
	missing: tuple[str, ...] = ('x', 'y')

	@property
	def both(self) -> bool:
		return self.missing == ()

	@property
	def one(self) -> bool:
		return len(self.missing) == 1


def _axisToDict(axis: Optional[AxisSpec]):
	if axis is None:
		return None
	out = {'key': axis.key}
	if axis.low is not None:
		out['range'] = [axis.low, axis.high]
	if axis.zone is not None:
		out['zone'] = axis.zone if axis.zone == 'comfort' else list(axis.zone)
	if axis.title:
		out['title'] = axis.title
	if axis.decimals is not None:
		out['decimals'] = axis.decimals
	return out


def _shapeToRaw(shape: Shape):
	if shape.kind == 'custom':
		return [[x, y] for x, y in shape.points]
	return shape.kind


def _trailToRaw(spec: Optional[TrailSpec]):
	if spec is None:
		return None
	if not spec.enabled:
		return False
	if spec.hours == 12.0 and spec.fade:
		return None
	return {'hours': spec.hours, 'fade': spec.fade}


class ZonePlot(Panel, tag='zone-plot'):
	"""Two readings plotted against each other with a shaded target zone."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._ready = False
		self._xAxis: Optional[AxisSpec] = None
		self._yAxis: Optional[AxisSpec] = None
		self._shape = Shape('rect')
		self._trailSpec = TrailSpec()
		self._trailSet = False
		self._trailRaw = None
		self._heading = False
		self._detail = 'auto'
		self._staleRaw = '15m'
		self._staleAfter: Optional[float] = 900.0
		self._feeds: dict = {}
		self._feedText: dict = {}
		self._zoneFeeds: dict = {}
		self._zoneText: dict = {}
		self._zoneValues: dict = {}
		self._snap: Optional[Snapshot] = None
		self._busy = False
		self._etaSource: Optional[RemoteSource] = None
		self._etaKey: Optional[CategoryItem] = None
		self._etaKeyName: Optional[str] = None
		self._publishedEta = _UNSET
		self._paintError = None
		self._changeRaw = None
		self._changeSpec: Optional[ChangeSpec] = None
		self._labels: Optional[tuple[str, ...]] = None
		self._lastValues: Optional[tuple[float, float]] = None
		self._anim: Optional[dict] = None
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._timer = QTimer()
		self._timer.setInterval(60_000)
		self._timer.timeout.connect(self._tick)
		self._timer.start()
		self._frameTimer = QTimer()
		self._frameTimer.setInterval(33)
		self._frameTimer.timeout.connect(self._frame)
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
		for timer in (getattr(self, '_timer', None), getattr(self, '_frameTimer', None)):
			if timer is not None:
				timer.stop()
		self._anim = None
		for feed in list(self._feeds.values()):
			try:
				feed.close()
			except Exception:  # noqa: BLE001
				pass
		self._feeds.clear()
		self._feedText.clear()
		for feed in list(self._zoneFeeds.values()):
			try:
				feed.close()
			except Exception:  # noqa: BLE001
				pass
		self._zoneFeeds.clear()
		self._zoneText.clear()

	def delete(self):
		self.release()
		super().delete()

	def _resized(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	def _tick(self):
		if getattr(self, '_ready', False):
			self._recompute()
			self.update()

	def _themeChanged(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	# -- data -------------------------------------------------------------------------------

	def _settingsChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._connect()
		self.update()

	def _feedChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._recompute()
		self.update()

	def _zoneChanged(self, side: str, index: int, value):
		if not getattr(self, '_ready', False):
			return
		slot = (side, index)
		if value in (None, Unset):
			self._zoneValues.pop(slot, None)
		else:
			num = number(value)
			if num is None:
				self._zoneValues.pop(slot, None)
			else:
				self._zoneValues[slot] = num
		self._recompute()
		self.update()

	def _connect(self):
		if not getattr(self, '_ready', False):
			return
		wanted = {}
		if self._xAxis is not None:
			wanted['x'] = self._xAxis.key
		if self._yAxis is not None:
			wanted['y'] = self._yAxis.key
		for name in list(self._feeds):
			if wanted.get(name) != self._feedText.get(name):
				try:
					self._feeds.pop(name).close()
				except Exception:  # noqa: BLE001
					pass
				self._feedText.pop(name, None)
		for name, text in wanted.items():
			if name in self._feeds:
				continue
			try:
				feed = openFeed(text, self._feedChanged)
			except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard
				log.warning(f'zone-plot {name} {text!r}: {error!r}; it shows no data')
				continue
			self._feeds[name] = feed
			self._feedText[name] = text
		# Zone limits written as expressions: one live value each.
		zone_wanted: dict = {}
		for side, axis in (('x', self._xAxis), ('y', self._yAxis)):
			if axis is None or not isinstance(axis.zone, (list, tuple)):
				continue
			for i, part in enumerate(axis.zone):
				if isinstance(part, str):
					zone_wanted[(side, i)] = part
		for slot in list(self._zoneFeeds):
			if slot not in zone_wanted or self._zoneText.get(slot) != zone_wanted[slot]:
				try:
					self._zoneFeeds.pop(slot).close()
				except Exception:  # noqa: BLE001
					pass
				self._zoneText.pop(slot, None)
				self._zoneValues.pop(slot, None)
		for slot, text in zone_wanted.items():
			if slot in self._zoneFeeds:
				continue
			try:
				feed = openValue(text, lambda value, slot=slot: self._zoneChanged(slot[0], slot[1], value))
			except Exception as error:  # noqa: BLE001
				log.warning(f'zone-plot zone {text!r}: {error!r}; the zone stays open')
				continue
			self._zoneFeeds[slot] = feed
			self._zoneText[slot] = text
		self._recompute()

	def _recompute(self):
		if getattr(self, '_busy', False):
			return
		self._busy = True
		try:
			snap = self._buildSnapshot()
			self._snap = snap
			self._noteLabels(snap)
			self._publishEta(snap.eta)
		except Exception as error:  # noqa: BLE001 - a bad reading must not take the dashboard down
			log.warning(f'zone-plot could not read its data: {error!r}', exc_info=True)
		finally:
			self._busy = False

	def _valueLines(self, snap: Snapshot) -> list[str]:
		lines = []
		xlo, xhi = snap.xRange
		ylo, yhi = snap.yRange
		if snap.xAxis is not None and snap.xValue is not None:
			lines.append(f'{snap.xAxis.title} {formatValue(snap.xValue, xhi - xlo, snap.xAxis)}')
		if snap.yAxis is not None and snap.yValue is not None:
			lines.append(f'{snap.yAxis.title} {formatValue(snap.yValue, yhi - ylo, snap.yAxis)}')
		return lines

	def _noteLabels(self, snap: Snapshot):
		"""Start a change animation when the two numbers at the dot change."""
		if not snap.both:
			self._labels = None
			self._lastValues = None
			self._anim = None
			if getattr(self, '_frameTimer', None) is not None:
				self._frameTimer.stop()
			return
		lines = tuple(self._valueLines(snap))
		if self._labels is not None and lines != self._labels and self._changeSpec is not None and self._changeSpec.style != 'none':
			old_values = self._lastValues or (snap.xValue, snap.yValue)
			self._anim = {'lines': self._labels, 'x': old_values[0], 'y': old_values[1], 'start': time.monotonic(), 'spec': self._changeSpec}
			if getattr(self, '_frameTimer', None) is not None and not self._frameTimer.isActive():
				self._frameTimer.start()
		self._labels = lines
		self._lastValues = (snap.xValue, snap.yValue)

	def _frame(self):
		if self._anim is None:
			self._frameTimer.stop()
			return
		if (time.monotonic() - self._anim['start']) >= self._anim['spec'].duration:
			self._anim = None
			self._frameTimer.stop()
		self.update()

	def _changeChanged(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	def _series(self, name: str) -> Series:
		feed = self._feeds.get(name)
		series = getattr(feed, 'series', None) if feed is not None else None
		return series if isinstance(series, Series) else Series()

	def _unit(self, series: Series) -> str:
		if getattr(series, 'unit', ''):
			return str(series.unit)
		if series.raw:
			for value in reversed(series.raw):
				unit = getattr(value, 'unit', None)
				if unit is not None:
					return str(unit)
				symbol = getattr(value, 'unit_symbol', None)
				if symbol:
					return str(symbol)
		return ''

	@staticmethod
	def _current(series: Series, now: float) -> Optional[float]:
		if series.now is not None:
			value = number(series.now)
			if value is not None:
				return value
		best = None
		best_time = -float('inf')
		for t, v in zip(series.times, series.values):
			stamp = seconds(t)
			if stamp <= now and stamp >= best_time:
				num = number(v)
				if num is not None:
					best, best_time = num, stamp
		return best

	@staticmethod
	def _latest(series: Series, now: float) -> Optional[float]:
		latest = None
		for t, v in zip(series.times, series.values):
			stamp = seconds(t)
			if stamp <= now and number(v) is not None:
				if latest is None or stamp > latest:
					latest = stamp
		return latest

	def _zoneValuesFor(self, side: str, axis: AxisSpec) -> dict:
		out = {}
		for (slot_side, i), value in self._zoneValues.items():
			if slot_side == side:
				out[(axis.key, i)] = value
		return out

	def _buildSnapshot(self) -> Snapshot:
		now_dt = localNow()
		now = seconds(now_dt)
		xaxis, yaxis = self._xAxis, self._yAxis
		xs = self._series('x') if xaxis is not None else Series()
		ys = self._series('y') if yaxis is not None else Series()
		xunit, yunit = self._unit(xs), self._unit(ys)
		xzone = axisZone(xaxis, xunit, self._zoneValuesFor('x', xaxis)) if xaxis is not None else None
		yzone = axisZone(yaxis, yunit, self._zoneValuesFor('y', yaxis)) if yaxis is not None else None
		xval = self._current(xs, now) if xaxis is not None else None
		yval = self._current(ys, now) if yaxis is not None else None
		missing = tuple(side for side, value in (('x', xval), ('y', yval)) if value is None)
		stale = False
		stale_age = 0.0
		if xval is not None and yval is not None:
			latest = max((t for t in (self._latest(xs, now), self._latest(ys, now)) if t is not None), default=None)
			if latest is not None and self._staleAfter:
				step = _median_gap(xs, ys)
				limit = max(float(self._staleAfter), step * 1.75 if step else 0.0)
				age = now - latest
				if age > limit:
					stale = True
					stale_age = age
		trail = []
		if not missing and self._trailSpec.enabled and xaxis is not None and yaxis is not None:
			trail = resampleTrail(xs, ys, now, self._trailSpec.hours)
			if trail and not stale:
				if trail[-1][0] < now - 0.5:
					trail.append((now, xval, yval))
		state = None
		if not missing:
			state = zoneState(xval, yval, self._shape, xzone, yzone, NEAR)
		vx = vy = 0.0
		eta = None
		if not missing and not stale and state in ('inside', 'near') and len(trail) >= 2:
			vx, vy = velocity(trail, now)
			eta = etaSeconds(xval, yval, vx, vy, self._shape, xzone, yzone, NEAR)
			if eta is not None and eta > _ETA_HORIZON:
				eta = None
		xrange = axisRange(xaxis, trail, 0, xzone, xval) if xaxis is not None else (0.0, 1.0)
		yrange = axisRange(yaxis, trail, 1, yzone, yval) if yaxis is not None else (0.0, 1.0)
		return Snapshot(
			xAxis=xaxis, yAxis=yaxis, xValue=xval, yValue=yval, xZone=xzone, yZone=yzone,
			xRange=xrange, yRange=yrange, shape=self._shape, trail=trail, state=state,
			stale=stale, staleAge=stale_age, eta=eta, vx=vx, vy=vy, missing=missing,
		)

	def snapshot(self) -> Snapshot:
		"""The current picture's data: values, zone, trail, state, staleness and ETA."""
		if self._snap is None:
			self._recompute()
		return self._snap or Snapshot()

	# -- publishing the ETA ----------------------------------------------------------------

	def _etaName(self) -> str:
		name = getattr(self, '_stateName', None) or getattr(self, '_name', None)
		return str(name) if name else 'zone-plot'

	def refresh(self):
		"""Read the series and settings again (after a test changes a feed or a setting)."""
		if getattr(self, '_ready', False):
			self._connect()
			self.update()

	def _publishEta(self, eta: Optional[float]):
		minutes = None if eta is None else float(eta) / 60.0
		previous = self._publishedEta
		if previous is not _UNSET:
			if minutes is None and previous is None:
				return
			if minutes is not None and previous is not None and abs(minutes - previous) < 1e-6:
				return
		try:
			key_name = f'{self._etaName()}.eta'
			if self._etaKey is None or self._etaKeyName != key_name:
				self._etaKey = CategoryItem(key_name)
				self._etaKeyName = key_name
			dispatcher = LevityDashboard.dispatcher
			existing = dispatcher.getContainer(self._etaKey, _MISSING)
			container = None
			if existing is not _MISSING and 'ZonePlot' in existing:
				container = existing['ZonePlot']
			if container is None:
				if self._etaSource is None:
					self._etaSource = RemoteSource('ZonePlot')
				container = self._etaSource.getOrCreate(self._etaKey)
			had = container.value is not None
			if minutes is None and not had:
				self._publishedEta = None
				return
			container._update(
				minutes,
				timestamp=localNow(),
				metadata={'type': 'computed'},
				flags=ContainerFlags(isRealtime=True, isTimeseriesOnly=False),
				title='Time to leave zone',
			)
			LevityDashboard.dispatcher.update({self._etaKey: container})
			self._publishedEta = minutes
		except Exception as error:  # noqa: BLE001 - publishing is a convenience, never a failure
			log.debug(f'zone-plot could not publish its ETA: {error!r}')

	# -- painting ---------------------------------------------------------------------------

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
				log.exception(f'zone-plot failed to paint: {error!r}')
		finally:
			painter.restore()

	def _plotRect(self, rect: QRectF, close: bool) -> QRectF:
		side = min(rect.width(), rect.height())
		if not close:
			plot_side = side * 0.86
			return QRectF(rect.center().x() - plot_side / 2, rect.center().y() - plot_side / 2, plot_side, plot_side)
		left, right, top, bottom = side * 0.16, side * 0.04, side * 0.08, side * 0.15
		avail_w, avail_h = rect.width() - left - right, rect.height() - top - bottom
		plot_side = max(8.0, min(avail_w, avail_h)) if min(avail_w, avail_h) > 8 else max(4.0, min(rect.width(), rect.height()) * 0.7)
		block_w, block_h = plot_side + left + right, plot_side + top + bottom
		x0 = rect.left() + max(0.0, (rect.width() - block_w) / 2) + left
		y0 = rect.top() + max(0.0, (rect.height() - block_h) / 2) + top
		return QRectF(x0, y0, plot_side, plot_side)

	@staticmethod
	def _token(active, name: str) -> QColor:
		try:
			return QColor(active.color(name).QColor)
		except Exception:  # noqa: BLE001 - a theme without the token falls back to its text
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

	def _map_point(self, snap: Snapshot, plot: QRectF, x: float, y: float) -> QPointF:
		xlo, xhi = snap.xRange
		ylo, yhi = snap.yRange
		fx = 0.5 if xhi == xlo else (x - xlo) / (xhi - xlo)
		fy = 0.5 if yhi == ylo else (y - ylo) / (yhi - ylo)
		fx = max(0.0, min(1.0, fx))
		fy = max(0.0, min(1.0, fy))
		return QPointF(plot.left() + fx * plot.width(), plot.bottom() - fy * plot.height())

	def _zonePath(self, snap: Snapshot, plot: QRectF) -> Optional[QPainterPath]:
		shape = snap.shape
		path = QPainterPath()
		if shape.kind == 'custom':
			if len(shape.points) < 3:
				return None
			points = [self._map_point(snap, plot, x, y) for x, y in shape.points]
			path.moveTo(points[0])
			for point in points[1:]:
				path.lineTo(point)
			path.closeSubpath()
			return path
		if snap.xZone is None or snap.yZone is None:
			return None
		xlo, xhi = snap.xZone
		ylo, yhi = snap.yZone
		p1 = self._map_point(snap, plot, xlo, ylo)
		p2 = self._map_point(snap, plot, xhi, yhi)
		zone = QRectF(p1, p2).normalized()
		if shape.kind == 'ellipse':
			path.addEllipse(zone)
		else:
			path.addRect(zone)
		return path

	def _paintInto(self, painter: QPainter, rect: QRectF, snap: Snapshot):
		active = theme.active()
		close = self._upClose()
		plot = self._plotRect(rect, close)
		side = plot.width()
		good = self._token(active, 'good')
		warn = self._token(active, 'warn')
		bad = self._token(active, 'bad')
		text = self._token(active, 'text')
		muted = self._token(active, 'muted')
		rule = self._token(active, 'rule')
		bg = self._token(active, 'background')
		accent = self._token(active, 'accent')
		zone_path = self._zonePath(snap, plot)
		both_missing = len(snap.missing) == 2

		# axes first, so the tick labels in the margins are never clipped by the plot's clip rect
		if close and not both_missing:
			self._drawAxes(painter, plot, snap, active, text, muted, rule, good, side)

		painter.save()
		painter.setClipRect(plot, Qt.ClipOperation.IntersectClip)
		if zone_path is not None and not both_missing:
			fill = QColor(good)
			fill.setAlphaF(0.15)
			painter.fillPath(zone_path, fill)
		if zone_path is not None:
			border = QColor(good)
			border.setAlphaF(0.55)
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.setPen(QPen(border, max(1.0, side * 0.008)))
			painter.drawPath(zone_path)
		if both_missing:
			painter.restore()
			return

		self._drawTrail(painter, plot, snap, active, text, side)
		self._drawMarker(painter, plot, snap, active, good, warn, bad, text, muted, bg, accent, side, close)
		if self._heading and snap.eta is not None and snap.state in ('inside', 'near'):
			self._drawHeading(painter, plot, snap, active, warn, bg, side, close)
		painter.restore()
		if close:
			self._drawTitles(painter, plot, snap, active, text, muted, side)

	def _drawAxes(self, painter, plot: QRectF, snap: Snapshot, active, text, muted, rule, good, side):
		pen = QPen(rule)
		pen.setWidthF(max(1.0, side * 0.004))
		edge = QColor(rule)
		edge.setAlphaF(0.7)
		pen.setColor(edge)
		painter.setPen(pen)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.drawRect(plot)
		tick_font = self._font(active, 'body', side * 0.037)
		metrics = QFontMetricsF(tick_font)
		painter.setFont(tick_font)
		tick_len = side * 0.022
		xlo, xhi = snap.xRange
		ylo, yhi = snap.yRange
		xspan, yspan = xhi - xlo, yhi - ylo
		for value in niceTicks(xlo, xhi, 4):
			px = plot.left() + ((value - xlo) / xspan if xspan else 0.0) * plot.width()
			if not (plot.left() - 1 <= px <= plot.right() + 1):
				continue
			painter.setPen(pen)
			painter.drawLine(QPointF(px, plot.bottom()), QPointF(px, plot.bottom() + tick_len))
			label = formatValue(value, xspan, snap.xAxis)
			width = metrics.horizontalAdvance(label)
			painter.setPen(QPen(muted))
			painter.drawText(QPointF(px - width / 2, plot.bottom() + tick_len + metrics.ascent() + side * 0.008), label)
		for value in niceTicks(ylo, yhi, 4):
			py = plot.bottom() - ((value - ylo) / yspan if yspan else 0.0) * plot.height()
			if not (plot.top() - 1 <= py <= plot.bottom() + 1):
				continue
			painter.setPen(pen)
			painter.drawLine(QPointF(plot.left() - tick_len, py), QPointF(plot.left(), py))
			label = formatValue(value, yspan, snap.yAxis)
			width = metrics.horizontalAdvance(label)
			painter.setPen(QPen(muted))
			painter.drawText(QPointF(plot.left() - tick_len - width - side * 0.012, py + metrics.ascent() / 2 - metrics.descent() / 2), label)
		# zone limits, named on the inside of the frame in the zone's colour
		zone_font = self._font(active, 'body', side * 0.034, QFont.Weight.DemiBold)
		zmetrics = QFontMetricsF(zone_font)
		painter.setFont(zone_font)
		good_pen = QPen(good)
		good_pen.setWidthF(max(1.0, side * 0.006))
		zone_labels = []
		if snap.xZone is not None:
			for value in snap.xZone:
				if xlo <= value <= xhi:
					zone_labels.append(('x', value))
		if snap.yZone is not None:
			for value in snap.yZone:
				if ylo <= value <= yhi:
					zone_labels.append(('y', value))
		for axis, value in zone_labels:
			if axis == 'x':
				px = plot.left() + ((value - xlo) / xspan if xspan else 0.0) * plot.width()
				painter.setPen(good_pen)
				painter.drawLine(QPointF(px, plot.bottom()), QPointF(px, plot.bottom() - tick_len * 1.2))
				label = formatValue(value, xspan, snap.xAxis)
				width = zmetrics.horizontalAdvance(label)
				x = min(max(plot.left() + 2, px - width / 2), plot.right() - width - 2)
				painter.setPen(QPen(good))
				painter.drawText(QPointF(x, plot.bottom() - side * 0.022), label)
			else:
				py = plot.bottom() - ((value - ylo) / yspan if yspan else 0.0) * plot.height()
				painter.setPen(good_pen)
				painter.drawLine(QPointF(plot.left(), py), QPointF(plot.left() + tick_len * 1.2, py))
				label = formatValue(value, yspan, snap.yAxis)
				height = zmetrics.height()
				y = min(max(plot.top() + height * 0.8, py + height * 0.35), plot.bottom() - 2)
				painter.setPen(QPen(good))
				painter.drawText(QPointF(plot.left() + side * 0.02, y), label)

	def _drawTitles(self, painter, plot: QRectF, snap: Snapshot, active, text, muted, side):
		x_title = snap.xAxis.title if snap.xAxis is not None else ''
		y_title = snap.yAxis.title if snap.yAxis is not None else ''
		title_font = self._font(active, 'body', side * 0.045, QFont.Weight.Medium)
		painter.setFont(title_font)
		painter.setPen(QPen(text))
		if x_title:
			metrics = QFontMetricsF(title_font)
			painter.drawText(
				QRectF(plot.left(), plot.bottom() + side * 0.095, plot.width(), metrics.height()),
				int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop), x_title,
			)
		if y_title:
			painter.save()
			painter.translate(plot.left() - side * 0.135, plot.center().y())
			painter.rotate(-90)
			metrics = QFontMetricsF(title_font)
			painter.drawText(
				QRectF(-plot.height() / 2, -metrics.height() / 2, plot.height(), metrics.height()),
				int(Qt.AlignmentFlag.AlignCenter), y_title,
			)
			painter.restore()

	def _drawTrail(self, painter, plot: QRectF, snap: Snapshot, active, text, side):
		points = snap.trail
		if len(points) < 2:
			return
		fade = self._trailSpec.fade
		base_alpha = 0.5 * (0.5 if snap.stale else 1.0)
		width = max(1.2, side * 0.012)
		colour = QColor(text)
		first_t, last_t = points[0][0], points[-1][0]
		span = max(1e-6, last_t - first_t)
		coords = [(t, self._map_point(snap, plot, x, y)) for t, x, y in points]
		if fade:
			for i in range(len(coords) - 1):
				t0, p0 = coords[i]
				t1, p1 = coords[i + 1]
				recency = max(0.0, min(1.0, (t1 - first_t) / span))
				colour.setAlphaF(base_alpha * (0.14 + 0.86 * recency) + 0.02)
				pen = QPen(colour, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
				painter.setPen(pen)
				painter.drawLine(p0, p1)
		else:
			colour.setAlphaF(base_alpha * 0.8)
			pen = QPen(colour, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
			painter.setPen(pen)
			for i in range(len(coords) - 1):
				painter.drawLine(coords[i][1], coords[i + 1][1])
		if self._upClose():
			# a small tick for every whole hour on the trail
			dot_colour = QColor(self._token(active, 'faint'))
			dot_colour.setAlphaF(base_alpha * 0.8)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(dot_colour)
			radius = max(1.0, side * 0.006)
			for t, point in coords:
				try:
					when = datetime.fromtimestamp(t)
				except Exception:  # noqa: BLE001
					continue
				if when.minute == 0 and when.second < 30:
					painter.drawEllipse(point, radius, radius)
			painter.setBrush(Qt.BrushStyle.NoBrush)

	def _drawMarker(self, painter, plot: QRectF, snap: Snapshot, active, good, warn, bad, text, muted, bg, accent, side, close):
		if len(snap.missing) == 2:
			return
		if len(snap.missing) == 1:
			missing = snap.missing[0]
			painter.save()
			pen = QPen(muted)
			pen.setWidthF(max(1.2, side * 0.009))
			pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			line_colour = QColor(muted)
			line_colour.setAlphaF(0.55)
			pen.setColor(line_colour)
			painter.setPen(pen)
			if missing == 'y':
				x = self._map_point(snap, plot, snap.xValue, 0.0).x()
				painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
				anchor = QPointF(x, plot.center().y())
			else:
				y = self._map_point(snap, plot, 0.0, snap.yValue).y()
				painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
				anchor = QPointF(plot.center().x(), y)
			painter.restore()
			missing_title = snap.yAxis.title if missing == 'y' and snap.yAxis is not None else snap.xAxis.title if snap.xAxis is not None else missing
			lines = [(f'no {missing_title}', muted)]
			if close:
				known_axis = snap.xAxis if missing == 'y' else snap.yAxis
				known_value = snap.xValue if missing == 'y' else snap.yValue
				if known_axis is not None and known_value is not None:
					span = (snap.xRange[1] - snap.xRange[0]) if missing == 'y' else (snap.yRange[1] - snap.yRange[0])
					lines.insert(0, (f'{known_axis.title} {formatValue(known_value, span, known_axis)}', text))
			size_px = side * (0.042 if close else 0.05)
			block = self._measureBlock(lines, size_px, active)
			tx = anchor.x() + side * 0.03 if missing == 'y' else anchor.x() - block['w'] / 2
			if missing == 'y' and tx + block['w'] > plot.right() - 2:
				tx = anchor.x() - block['w'] - side * 0.03
			ty = plot.top() + side * 0.03 if missing == 'y' else anchor.y() - block['h'] - side * 0.02
			if ty + block['h'] > plot.bottom() - 2:
				ty = plot.bottom() - block['h'] - 2
			tx = min(max(plot.left() + 2, tx), plot.right() - block['w'] - 2)
			self._drawBlock(painter, QPointF(tx, ty), lines, size_px, active, block)
			return
		# both readings: the dot
		point = self._map_point(snap, plot, snap.xValue, snap.yValue)
		state_colour = {'inside': good, 'near': warn, 'outside': bad}.get(snap.state, accent)
		dot_radius = side * (0.045 if close else 0.075)
		painter.save()
		if snap.stale:
			ring = QColor(state_colour)
			ring.setAlphaF(0.9)
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.setPen(QPen(ring, max(1.5, dot_radius * 0.45)))
			painter.drawEllipse(point, dot_radius * 0.8, dot_radius * 0.8)
		else:
			halo = QColor(state_colour)
			halo.setAlphaF(0.18)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(halo)
			painter.drawEllipse(point, dot_radius * 1.9, dot_radius * 1.9)
			outline = QColor(bg)
			painter.setPen(QPen(outline, max(1.0, dot_radius * 0.26)))
			painter.setBrush(state_colour)
			painter.drawEllipse(point, dot_radius, dot_radius)
		painter.restore()
		if not close:
			if snap.stale:
				return
			return
		# numbers at the dot, a compact badge beside it
		texts = self._valueLines(snap)
		if texts:
			lines = [(line, text) for line in texts]
			size_px = side * 0.043
			block = self._measureBlock(lines, size_px, active)
			origin = self._blockOrigin(point, block, snap, plot, dot_radius, side)
			anim = self._anim
			drawn = False
			if anim is not None:
				spec = anim['spec']
				progress = max(0.0, min(1.0, (time.monotonic() - anim['start']) / max(1e-3, spec.duration)))
				if progress >= 1.0:
					self._anim = None
					if self._frameTimer.isActive():
						self._frameTimer.stop()
				else:
					old_lines = [(line, text) for line in anim['lines']]
					old_block = self._measureBlock(old_lines, size_px, active)
					old_point = self._map_point(snap, plot, anim['x'], anim['y'])
					old_origin = self._blockOrigin(old_point, old_block, snap, plot, dot_radius, side)
					style = spec.style
					painter.save()
					if style == 'slide':
						dx = snap.xValue - anim['x']
						dy = snap.yValue - anim['y']
						rose = (dy if abs(dy) > abs(dx) else dx) >= 0
						direction = 1.0 if rose else -1.0
						painter.setOpacity(1.0 - progress)
						self._drawBlock(painter, QPointF(old_origin.x(), old_origin.y() - direction * progress * block['h']), old_lines, size_px, active, old_block)
						painter.setOpacity(progress)
						self._drawBlock(painter, QPointF(origin.x(), origin.y() + direction * (1.0 - progress) * block['h']), lines, size_px, active, block)
					elif style == 'pop':
						painter.setOpacity(1.0 - progress)
						self._drawBlock(painter, old_origin, old_lines, size_px, active, old_block)
						scale = 0.82 + 0.18 * progress
						cx, cy = origin.x() + block['w'] / 2, origin.y() + block['h'] / 2
						painter.translate(cx, cy)
						painter.scale(scale, scale)
						painter.translate(-cx, -cy)
						painter.setOpacity(progress)
						self._drawBlock(painter, origin, lines, size_px, active, block)
					else:
						# fade, flash, tint, glow and the rest arrive as a cross-fade
						painter.setOpacity(1.0 - progress)
						self._drawBlock(painter, old_origin, old_lines, size_px, active, old_block)
						painter.setOpacity(progress)
						self._drawBlock(painter, origin, lines, size_px, active, block)
					painter.restore()
					drawn = True
			if not drawn:
				self._drawBlock(painter, origin, lines, size_px, active, block)
		if snap.stale:
			tag = f'stale {self._ageText(snap.staleAge)}'
			size_px = side * 0.038
			block = self._measureBlock([(tag, muted)], size_px, active)
			self._drawBlock(painter, QPointF(plot.left() + side * 0.02, plot.top() + side * 0.02), [(tag, muted)], size_px, active, block)

	def _drawHeading(self, painter, plot: QRectF, snap: Snapshot, active, warn, bg, side, close):
		xlo, xhi = snap.xRange
		ylo, yhi = snap.yRange
		vx_px = snap.vx / (xhi - xlo) * plot.width() if xhi != xlo else 0.0
		vy_px = -snap.vy / (yhi - ylo) * plot.height() if yhi != ylo else 0.0
		length = math.hypot(vx_px, vy_px)
		if length <= 1e-9:
			return
		ux, uy = vx_px / length, vy_px / length
		centre = self._map_point(snap, plot, snap.xValue, snap.yValue)
		dot_radius = side * (0.045 if close else 0.075)
		start = QPointF(centre.x() + ux * dot_radius * 1.25, centre.y() + uy * dot_radius * 1.25)
		max_len = side * 0.2
		inset = side * 0.02
		end = QPointF(start.x() + ux * max_len, start.y() + uy * max_len)
		# keep the arrow inside the plot
		lo_x, hi_x, lo_y, hi_y = plot.left() + inset, plot.right() - inset, plot.top() + inset, plot.bottom() - inset
		t_limit = max_len
		if ux > 1e-9:
			t_limit = min(t_limit, (hi_x - start.x()) / ux)
		elif ux < -1e-9:
			t_limit = min(t_limit, (lo_x - start.x()) / ux)
		if uy > 1e-9:
			t_limit = min(t_limit, (hi_y - start.y()) / uy)
		elif uy < -1e-9:
			t_limit = min(t_limit, (lo_y - start.y()) / uy)
		t_limit = max(0.0, min(max_len, t_limit))
		if t_limit < dot_radius * 0.6:
			return
		end = QPointF(start.x() + ux * t_limit, start.y() + uy * t_limit)
		arrow_colour = QColor(warn)
		arrow_colour.setAlphaF(0.9)
		pen = QPen(arrow_colour)
		pen.setWidthF(max(1.5, side * 0.02))
		pen.setCapStyle(Qt.PenCapStyle.RoundCap)
		painter.setPen(pen)
		painter.drawLine(start, end)
		head = max(2.5, side * 0.045)
		px, py = -uy, ux
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(arrow_colour)
		path = QPainterPath()
		path.moveTo(end)
		path.lineTo(end.x() - ux * head + px * head * 0.6, end.y() - uy * head + py * head * 0.6)
		path.lineTo(end.x() - ux * head - px * head * 0.6, end.y() - uy * head - py * head * 0.6)
		path.closeSubpath()
		painter.drawPath(path)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		if close:
			label = formatEta(snap.eta)
			if label:
				size_px = side * 0.042
				font = self._font(active, 'body', size_px, QFont.Weight.DemiBold)
				metrics = QFontMetricsF(font)
				text_w = metrics.horizontalAdvance(label) + size_px * 0.9
				text_h = metrics.height() + size_px * 0.6
				self._drawBlock(
					painter, QPointF(plot.right() - side * 0.02 - text_w, plot.top() + side * 0.02),
					[(label, QColor(warn))], size_px, active,
					{'font': font, 'metrics': metrics, 'w': text_w, 'h': text_h, 'pad_x': size_px * 0.45, 'pad_y': size_px * 0.3, 'gap': size_px * 0.18},
				)

	def _blockOrigin(self, point: QPointF, block: dict, snap: Snapshot, plot: QRectF, dot_radius: float, side: float) -> QPointF:
		gap = dot_radius + side * 0.025
		left = point.x() - gap - block['w']
		right = point.x() + gap
		left_fits = left >= plot.left() + 2
		right_fits = right + block['w'] <= plot.right() - 2
		# put the badge on the side the heading arrow is not pointing toward
		if self._heading and snap.eta is not None and abs(snap.vx) > 1e-9:
			prefer_left = snap.vx > 0
		else:
			prefer_left = False
		if prefer_left and left_fits:
			x = left
		elif not prefer_left and right_fits:
			x = right
		elif left_fits:
			x = left
		else:
			x = right
		y = point.y() - block['h'] * 0.5
		x = min(max(plot.left() + 2, x), plot.right() - block['w'] - 2)
		y = min(max(plot.top() + 2, y), plot.bottom() - block['h'] - 2)
		return QPointF(x, y)

	@staticmethod
	def _ageText(seconds_: float) -> str:
		seconds_ = max(0.0, float(seconds_))
		if seconds_ < 90:
			return f'{int(seconds_)}s'
		if seconds_ < 90 * 60:
			return f'{int(seconds_ / 60)}m'
		if seconds_ < 48 * 3600:
			return f'{int(seconds_ / 3600)}h'
		return f'{int(seconds_ / 86400)}d'

	def _measureBlock(self, lines, size_px, active) -> dict:
		font = self._font(active, 'body', size_px, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		pad_x, pad_y, gap = size_px * 0.45, size_px * 0.3, size_px * 0.18
		widths = [metrics.horizontalAdvance(text) for text, _ in lines]
		w = max(widths) + 2 * pad_x
		h = metrics.height() * len(lines) + gap * max(0, len(lines) - 1) + 2 * pad_y
		return {'font': font, 'metrics': metrics, 'w': w, 'h': h, 'pad_x': pad_x, 'pad_y': pad_y, 'gap': gap}

	def _drawBlock(self, painter, top_left: QPointF, lines, size_px, active, block=None):
		block = block or self._measureBlock(lines, size_px, active)
		rect = QRectF(top_left.x(), top_left.y(), block['w'], block['h'])
		back = self._token(active, 'surface')
		back.setAlphaF(0.92)
		border = self._token(active, 'rule')
		border.setAlphaF(0.55)
		painter.save()
		painter.setPen(QPen(border, max(1.0, size_px * 0.05)))
		painter.setBrush(back)
		painter.drawRoundedRect(rect, size_px * 0.35, size_px * 0.35)
		painter.setFont(block['font'])
		metrics = block['metrics']
		y = rect.top() + block['pad_y'] + metrics.ascent()
		for text, colour in lines:
			painter.setPen(QPen(colour))
			painter.drawText(QPointF(rect.left() + block['pad_x'], y), text)
			y += metrics.height() + block['gap']
		painter.restore()

	# -- settings ---------------------------------------------------------------------------

	@StateProperty(key='x', default=None, allowNone=True, sortOrder=0, after=_settingsChanged)
	def xAxis(self) -> Optional[AxisSpec]:
		"""The horizontal reading: `{key, range: [low, high], zone: [low, high] | comfort, title, decimals}`. Its `zone` may be `comfort` to follow `[Comfort]` of the config."""
		return self._xAxis

	@xAxis.setter
	def xAxis(self, value):
		self._xAxis = value if value is None or isinstance(value, AxisSpec) else parseAxis('x', value)

	@xAxis.decode
	def xAxis(self, value):
		return None if value is None else parseAxis('x', value)

	@xAxis.encode
	def xAxis(value):
		return _axisToDict(value)

	@StateProperty(key='y', default=None, allowNone=True, sortOrder=1, after=_settingsChanged)
	def yAxis(self) -> Optional[AxisSpec]:
		"""The vertical reading, with the same keys as `x`: `{key, range, zone, title, decimals}`."""
		return self._yAxis

	@yAxis.setter
	def yAxis(self, value):
		self._yAxis = value if value is None or isinstance(value, AxisSpec) else parseAxis('y', value)

	@yAxis.decode
	def yAxis(self, value):
		return None if value is None else parseAxis('y', value)

	@yAxis.encode
	def yAxis(value):
		return _axisToDict(value)

	@StateProperty(key='trail', default=None, allowNone=True, sortOrder=2, after=_settingsChanged)
	def trail(self) -> Optional[TrailSpec]:
		"""A fading trail of where the pair has been: `{hours: 12, fade: true}`; `false` turns it off."""
		return self._trailSpec if self._trailSet else None

	@trail.setter
	def trail(self, value):
		self._trailRaw = value
		self._trailSpec = value if isinstance(value, TrailSpec) else parseTrail(value)
		self._trailSet = True

	@trail.decode
	def trail(self, value):
		return parseTrail(value)

	@trail.encode
	def trail(value):
		return _trailToRaw(value)

	@StateProperty(key='shape', default='rect', allowNone=False, sortOrder=3, after=_settingsChanged)
	def zoneShape(self) -> object:
		"""The zone's shape: `rect` (default), `ellipse`, or a list of `[x, y]` points for a custom polygon (in axis units)."""
		return _shapeToRaw(self._shape)

	@zoneShape.setter
	def zoneShape(self, value):
		self._shape = value if isinstance(value, Shape) else parseShape(value)

	@zoneShape.decode
	def zoneShape(self, value):
		return parseShape(value)

	@zoneShape.encode
	def zoneShape(value):
		return _shapeToRaw(value) if isinstance(value, Shape) else value

	@StateProperty(key='heading', default=False, allowNone=False, sortOrder=4, after=_settingsChanged)
	def heading(self) -> bool:
		"""Show an arrow along the trend and, up close, `about 40 min` when the pair is heading out of the zone."""
		return self._heading

	@heading.setter
	def heading(self, value):
		self._heading = bool(value) if not isinstance(value, str) else value.strip().lower() in ('1', 'true', 'yes', 'on')

	@heading.decode
	def heading(self, value):
		if isinstance(value, str):
			return value.strip().lower() in ('1', 'true', 'yes', 'on')
		return bool(value)

	@StateProperty(key='detail', default='auto', allowNone=False, sortOrder=5, after=_settingsChanged)
	def detailMode(self) -> str:
		"""`auto` (default) follows the dashboard's `density`; `room` draws the square, zone and dot only; `close` draws axes, numbers and the ETA."""
		return self._detail

	@detailMode.setter
	def detailMode(self, value):
		self._detail = str(value).strip().lower()

	@detailMode.decode
	def detailMode(self, value):
		mode = str(value).strip().lower()
		if mode not in _DETAILS:
			raise AxisError(f'detail is auto, room or close, not {value!r}')
		return mode

	@StateProperty(key='change-animation', default=None, allowNone=True, sortOrder=7, after=_changeChanged)
	def changeAnimation(self) -> object:
		"""How the two numbers at the dot arrive when they change: a change-animation style (`fade`, `slide`, `pop`, ...) or `none`; the first value after loading does not animate."""
		return self._changeRaw

	@changeAnimation.setter
	def changeAnimation(self, value):
		self._changeRaw = value
		self._changeSpec = None if value is None else parseChange(value)

	@changeAnimation.decode
	def changeAnimation(self, value):
		return value

	@StateProperty(key='stale-after', default='15m', allowNone=True, sortOrder=6, after=_settingsChanged)
	def staleAfter(self) -> Optional[str]:
		"""How long without a fresh sample before the dot turns hollow and the trail freezes, default `15m`; `null` or `0` never stales."""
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


_UNSET = object()
_MISSING = object()


def _median_gap(xs: Series, ys: Series) -> float:
	steps = []
	for series in (xs, ys):
		times = sorted(seconds(t) for t in series.times)
		gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
		if gaps:
			steps.append(gaps[len(gaps) // 2])
	return max(steps) if steps else 0.0
